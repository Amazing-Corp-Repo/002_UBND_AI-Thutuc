"""Offline API integration tests using real SQLite/retrieval, no GPU or network."""
import asyncio
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from uuid import uuid4
from datetime import datetime, timezone, timedelta

TMP = tempfile.TemporaryDirectory()
os.environ.update(SOS_API_KEY="test-only-key-" + "x" * 32, SOS_RUNTIME_DIR=TMP.name,
                  SOS_SYNC_KEY="sync-only-test-key-" + "y" * 32, SOS_AI_MODE="rules", SOS_MAX_PENDING="2", S3_NO_WARMUP="1")
from fastapi.testclient import TestClient
import httpx
from sos_api.app import create_app


class APITest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global service
        cls.app = create_app()
        from sos_api import service
        cls.client = TestClient(cls.app)
        cls.client.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        TMP.cleanup()

    def headers(self, user="alice"):
        return {"X-API-Key": os.environ["SOS_API_KEY"], "X-SOS-User-Id": user}

    def ask(self, text="Đăng ký khai sinh cần giấy tờ gì?", **kw):
        payload = {"request_id": str(uuid4()), "text": text, **kw}
        response = self.client.post("/v1/chat", json=payload, headers=self.headers())
        self.assertEqual(response.status_code, 200, response.text)
        return payload, response.json()

    def test_auth_and_no_legacy_routes(self):
        c = self.client
        self.assertEqual(c.post("/v1/chat", json={"request_id": str(uuid4()), "text": "test"}).status_code, 401)
        self.assertEqual(c.get("/v1/conversations", headers={"X-API-Key": os.environ["SOS_API_KEY"]}).status_code, 422)
        for path in ["/", "/memory", "/config", "/conversations", "/s4/public", "/docs", "/static/test"]:
            self.assertEqual(c.get(path, headers=self.headers()).status_code, 404, path)
        self.assertEqual(c.get("/openapi.json").status_code, 401)
        self.assertEqual(c.get("/openapi.json", headers=self.headers()).status_code, 200)
        self.assertEqual(c.get("/health/ready", headers=self.headers()).status_code, 200)
        self.assertNotIn("torch", sys.modules)
        self.assertNotIn("system3.system4.server.hook", sys.modules)

    def test_owner_replay_and_history(self):
        payload, answer = self.ask()
        cid = answer["conversation_id"]
        self.assertTrue(answer["answer"] or answer["clarify"])
        self.assertNotIn("plan", answer)
        self.assertNotIn("trace", answer)
        replay = self.client.post("/v1/chat", json=payload, headers=self.headers())
        self.assertEqual(replay.json(), answer)
        conflict = self.client.post("/v1/chat", json={**payload, "text": "khác"}, headers=self.headers())
        self.assertEqual(conflict.status_code, 409)
        path = f"/v1/conversations/{cid}"
        for method, url in [("get", path + "/messages"), ("delete", path)]:
            self.assertEqual(getattr(self.client, method)(url, headers=self.headers("bob")).status_code, 404)
        forbidden = self.client.post("/v1/chat", headers=self.headers("bob"), json={
            "request_id": str(uuid4()), "text": "lệ phí?", "conversation_id": cid})
        self.assertEqual(forbidden.status_code, 404)
        history = self.client.get(path + "/messages", headers=self.headers()).json()["messages"]
        self.assertEqual(len(history), 2)
        self.assertTrue(all("plan" not in m and "trace" not in m for m in history))
        self.assertEqual(self.client.get("/v1/conversations", headers=self.headers("bob")).json()["conversations"], [])
        _, followup = self.ask("Còn lệ phí thì sao?", conversation_id=cid)
        self.assertEqual(followup["conversation_id"], cid)
        self.assertEqual(self.client.delete(path, headers=self.headers()).status_code, 200)
        self.assertEqual(self.client.get(path + "/messages", headers=self.headers()).status_code, 404)

    def test_validation_and_pii(self):
        for text in ["", "   ", "x" * 4001]:
            r = self.client.post("/v1/chat", headers=self.headers(), json={"request_id": str(uuid4()), "text": text})
            self.assertEqual(r.status_code, 422)
        _, answer = self.ask("Số CCCD 079123456789, tôi muốn đăng ký khai sinh")
        rows = self.client.get(f"/v1/conversations/{answer['conversation_id']}/messages", headers=self.headers()).text
        self.assertNotIn("079123456789", rows)

    def test_disconnect_does_not_release_running_worker(self):
        original = service.chat
        active = 0
        peak = 0
        started = threading.Event()
        def slow(*args):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            started.set()
            time.sleep(.15)
            active -= 1
            raise RuntimeError("synthetic failure")
        async def scenario():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test") as c:
                async def post():
                    return await c.post("/v1/chat", headers=self.headers(), json={"request_id": str(uuid4()), "text": "test"})
                first = asyncio.create_task(post())
                await asyncio.to_thread(started.wait, 2)
                first.cancel()
                try:
                    await first
                except asyncio.CancelledError:
                    pass
                second = asyncio.create_task(post())
                await asyncio.sleep(.01)
                full = await post()
                self.assertEqual(full.status_code, 503)
                self.assertEqual((await second).status_code, 500)
                self.assertEqual(self.app.state.pending, 0)
        service.chat = slow
        try:
            self.client.portal.call(scenario)
        finally:
            service.chat = original
        self.assertEqual(peak, 1)

    def test_second_process_is_rejected(self):
        code = "import asyncio; from sos_api.app import create_app; app=create_app(); asyncio.run(app.router.lifespan_context(app).__aenter__())"
        result = subprocess.run([sys.executable, "-c", code], env=dict(os.environ), capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"BlockingIOError", result.stderr)

    def test_approved_source_lifecycle(self):
        sid = str(uuid4())
        path = "/v1/sources/" + sid
        headers = {"X-Sync-Key": os.environ["SOS_SYNC_KEY"]}
        event = dict(revision=1, allowed=True, approved=True, public=True, active=True,
                     title="Quy trình zetaunique", text="zetaunique cần giấy khai sinh bản gốc.",
                     valid_until=(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat())
        self.assertEqual(self.client.put(path, json=event, headers=self.headers()).status_code, 401)
        _, empty = self.ask("zetaunique")
        self.assertEqual(empty["kind"], "no_source")
        denied = self.client.put(path, json={**event, "public": False}, headers=headers)
        self.assertEqual(denied.status_code, 422)
        self.assertEqual(self.client.put(path, json=event, headers=headers).json()["status"], "ready")
        self.assertEqual(self.client.put(path, json=event, headers=headers).status_code, 200)
        payload, answer = self.ask("zetaunique")
        self.assertEqual(answer["kind"], "source_excerpt")
        self.assertEqual(answer["blocks"][0]["sources"][0]["id"], sid)
        self.assertEqual(self.client.post("/v1/chat", json=payload, headers=self.headers()).status_code, 200)
        self.assertEqual(self.client.put(path, json={"revision": 2, "allowed": False}, headers=headers).json()["status"], "revoked")
        self.assertEqual(self.client.put(path, json=event, headers=headers).status_code, 409)
        self.assertEqual(self.client.post("/v1/chat", json=payload, headers=self.headers()).status_code, 409)
        _, revoked = self.ask("zetaunique", conversation_id=answer["conversation_id"])
        self.assertEqual(revoked["kind"], "no_source")
        history = self.client.get("/v1/conversations/" + answer["conversation_id"] + "/messages", headers=self.headers()).json()
        self.assertNotIn("bản gốc", str(history))
        error = self.client.put(path, json={**event, "revision": 3, "text": ""}, headers=headers)
        self.assertEqual(error.json()["status"], "error")
        _, unavailable = self.ask("zetaunique")
        self.assertEqual(unavailable["kind"], "no_source")
        updated = {**event, "revision": 4, "text": "zetaunique cần bản sao chứng thực."}
        self.assertEqual(self.client.put(path, json=updated, headers=headers).status_code, 200)
        new_payload, new = self.ask("zetaunique")
        self.assertIn("bản sao", new["answer"])
        self.assertNotIn("bản gốc", new["answer"])
        # Expiry also invalidates cached responses without a background cleanup job.
        service.store._run("UPDATE sos_sources SET valid_until=? WHERE id=?", ("2000-01-01T00:00:00+00:00", sid))
        self.assertEqual(self.client.post("/v1/chat", json=new_payload, headers=self.headers()).status_code, 409)
        _, expired = self.ask("zetaunique")
        self.assertEqual(expired["kind"], "no_source")
        self.assertEqual(self.client.get(path, headers=headers).json()["status"], "expired")

    def test_missing_key_fails_closed(self):
        env = dict(os.environ)
        env.pop("SOS_API_KEY")
        result = subprocess.run([sys.executable, "-c", "from sos_api.app import create_app; create_app()"], env=env, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"SOS_API_KEY", result.stderr)


if __name__ == "__main__":
    unittest.main()
