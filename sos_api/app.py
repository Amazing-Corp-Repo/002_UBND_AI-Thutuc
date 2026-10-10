"""API-only entrypoint: python -m sos_api (one Linux process per runtime DB)."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
import hmac
import logging
import os
from pathlib import Path
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.security import APIKeyHeader
from .schemas import ChatRequest, ChatResponse

log = logging.getLogger("sos_api")


def create_app():
    key = os.environ.get("SOS_API_KEY", "")
    if len(key) < 32:
        raise RuntimeError("SOS_API_KEY must contain at least 32 characters")
    mode = os.environ.get("SOS_AI_MODE", "rules")
    if mode != "rules":
        raise RuntimeError("Approved-source mode currently supports SOS_AI_MODE=rules only")
    sync_key = os.environ.get("SOS_SYNC_KEY", "")
    if len(sync_key) < 32 or sync_key == key:
        raise RuntimeError("SOS_SYNC_KEY must be at least 32 characters and different from SOS_API_KEY")
    runtime = Path(os.environ.get("SOS_RUNTIME_DIR", "runtime/sos")).resolve()
    runtime.mkdir(parents=True, exist_ok=True)
    # Set these before importing the compatibility boundary; never read legacy DBs.
    os.environ["S3_DB_PATH"] = str(runtime / "conversations.db")
    os.environ["S3_USE_LLM"] = "0"
    os.environ["S3_PLANNER_MODE"] = "rules"
    os.environ["S3_PLANNER_LLM"] = "0"
    os.environ["S3_DEV"] = "0"
    from . import service
    from .engine import store
    if Path(store.DB_PATH).resolve() != runtime / "conversations.db":
        raise RuntimeError("Engine already initialized with another database; use a separate process")
    max_pending = int(os.environ.get("SOS_MAX_PENDING", "16"))
    if not 1 <= max_pending <= 100:
        raise RuntimeError("SOS_MAX_PENDING must be between 1 and 100")

    from . import knowledge
    from .knowledge import SourceEvent

    def check_data():
        return knowledge.count_ready()

    @asynccontextmanager
    async def lifespan(app):
        # SQLite + in-process queue: explicitly reject multiple Linux workers.
        import fcntl
        lock = open(runtime / "service.lock", "a")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            service.init()
            app.state.procedures = check_data()
            app.state.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sos-turn")
            app.state.pending = 0
            try:
                yield
            finally:
                # Never abandon a running thread and admit a replacement worker.
                app.state.pool.shutdown(wait=True, cancel_futures=True)
        finally:
            lock.close()

    app = FastAPI(title="SOS Administrative Procedures API", version="1.0.0",
                  lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    auth_header = APIKeyHeader(name="X-API-Key", auto_error=False)

    def authenticate(token: str | None = Depends(auth_header)):
        if token is None or not hmac.compare_digest(token.encode(), key.encode()):
            raise HTTPException(401, "Khóa dịch vụ không hợp lệ")

    def user_id(_: None = Depends(authenticate), x_sos_user_id: str = Header(min_length=1, max_length=128)):
        # Only SOS BE may supply this header, after verifying its own JWT.
        if not x_sos_user_id.strip() or any(ord(c) < 33 or ord(c) > 126 for c in x_sos_user_id):
            raise HTTPException(422, "X-SOS-User-Id không hợp lệ")
        return x_sos_user_id

    async def submit(fn, *args):
        if app.state.pending >= max_pending:
            raise HTTPException(503, "Hệ thống đang bận", headers={"Retry-After": "3"})
        app.state.pending += 1
        future = asyncio.get_running_loop().run_in_executor(app.state.pool, fn, *args)
        def release(done):
            app.state.pending -= 1
            # Consume an exception even if the HTTP client disconnected.
            if not done.cancelled():
                done.exception()
        future.add_done_callback(release)
        try:
            return await asyncio.shield(future)
        except HTTPException:
            raise
        except Exception:
            log.exception("SOS operation failed")
            raise HTTPException(500, "Không thể xử lý yêu cầu; vui lòng kiểm tra lịch sử trước khi thử lại") from None

    def authenticate_sync(x_sync_key: str | None = Header(default=None)):
        if x_sync_key is None or not hmac.compare_digest(x_sync_key.encode(), sync_key.encode()):
            raise HTTPException(401, "Khóa đồng bộ không hợp lệ")

    @app.put("/v1/sources/{source_id}", dependencies=[Depends(authenticate_sync)])
    async def sync_source(source_id: UUID, event: SourceEvent):
        return await submit(knowledge.sync, str(source_id), event)

    @app.get("/v1/sources/{source_id}", dependencies=[Depends(authenticate_sync)])
    async def source_status(source_id: UUID):
        return await submit(knowledge.status, str(source_id))

    @app.get("/health/live")
    def live():
        return {"ok": True}

    @app.get("/health/ready", dependencies=[Depends(authenticate)])
    async def ready():
        try:
            n = await asyncio.to_thread(check_data)
        except Exception:
            raise HTTPException(503, "Dữ liệu thủ tục chưa sẵn sàng") from None
        return {"ok": True, "ready_sources": n, "mode": mode, "pending": app.state.pending,
                "llm_required": False, "retrieval": "approved_excerpts"}

    @app.get("/openapi.json", dependencies=[Depends(authenticate)], include_in_schema=False)
    def schema():
        return app.openapi()

    @app.post("/v1/chat", response_model=ChatResponse)
    async def chat(body: ChatRequest, user: str = Depends(user_id)):
        return await submit(service.chat, user, body)

    @app.get("/v1/conversations")
    async def conversations(user: str = Depends(user_id), limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
        return await submit(service.conversations, user, limit, offset)

    @app.get("/v1/conversations/{cid}/messages")
    async def messages(cid: UUID, user: str = Depends(user_id), limit: int = Query(50, ge=1, le=100),
                       before: int = Query(9223372036854775807, gt=0, le=9223372036854775807)):
        return await submit(service.history, user, cid.hex, limit, before)

    @app.delete("/v1/conversations/{cid}")
    async def delete(cid: UUID, user: str = Depends(user_id)):
        return await submit(service.delete, user, cid.hex)

    return app
