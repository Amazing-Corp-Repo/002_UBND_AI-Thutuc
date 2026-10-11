"""Approved-source text index. No network fetches, bundled corpus, or model memory."""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import re
from urllib.parse import urlsplit
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, AwareDatetime, model_validator
from .engine import store


class SourceEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    revision: int = Field(gt=0, le=2147483647, strict=True)
    allowed: bool = Field(strict=True)
    approved: bool = Field(default=False, strict=True)
    public: bool = Field(default=False, strict=True)
    active: bool = Field(default=False, strict=True)
    title: str = Field(default="", max_length=255)
    text: str = Field(default="", max_length=200000)
    public_url: str | None = Field(default=None, max_length=2000)
    valid_until: AwareDatetime | None = None

    @model_validator(mode="after")
    def eligible(self):
        if self.allowed:
            if not (self.approved and self.public and self.active):
                raise ValueError("Nguồn phải được duyệt, công khai và còn hoạt động")
            if self.valid_until is None:
                raise ValueError("Cần valid_until để giới hạn thời gian tin cậy bản đồng bộ")
        if self.public_url:
            p = urlsplit(self.public_url)
            if p.scheme != "https" or not p.hostname or p.username or p.password or p.query or p.fragment:
                raise ValueError("public_url phải là HTTPS công khai, không chứa credentials/query/fragment")
        return self


def init():
    with closing(store.conn()) as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS sos_sources (
          id TEXT PRIMARY KEY, revision INTEGER NOT NULL, fingerprint TEXT NOT NULL,
          title TEXT NOT NULL, public_url TEXT, status TEXT NOT NULL,
          valid_until TEXT, updated_at TEXT NOT NULL, message TEXT NOT NULL);
        CREATE VIRTUAL TABLE IF NOT EXISTS sos_source_chunks USING fts5(
          source_id UNINDEXED, revision UNINDEXED, ordinal UNINDEXED, title UNINDEXED, body UNINDEXED, search_text,
          tokenize='unicode61 remove_diacritics 2');
        CREATE TABLE IF NOT EXISTS sos_catalog (id INTEGER PRIMARY KEY CHECK(id=1), epoch INTEGER NOT NULL);
        INSERT OR IGNORE INTO sos_catalog VALUES (1,0);
        """)
        c.commit()


def now():
    return datetime.now(timezone.utc)


def status(source_id):
    r = store._run("SELECT id,revision,title,status,valid_until,updated_at,message FROM sos_sources WHERE id=?", (source_id,), one=True)
    if not r:
        raise HTTPException(404, "Không tìm thấy nguồn")
    out = dict(r)
    if out["status"] == "ready" and datetime.fromisoformat(out["valid_until"]) <= now():
        out.update(status="expired", message="Hết thời hạn xác nhận quyền sử dụng; cần đồng bộ lại")
    return out


def sync(source_id, event):
    from system3.data.textutil import fold
    stamp = now()
    if event.allowed and not 0 < (event.valid_until - stamp).total_seconds() <= 86400:
        raise HTTPException(422, "valid_until phải trong tương lai và không quá 24 giờ")
    fingerprint = hashlib.sha256(event.model_dump_json().encode()).hexdigest()
    with closing(store.conn()) as c:
        c.execute("BEGIN IMMEDIATE")
        old = c.execute("SELECT * FROM sos_sources WHERE id=?", (source_id,)).fetchone()
        if old and event.revision < old["revision"]:
            raise HTTPException(409, "Sự kiện cũ; không được khôi phục nguồn bằng phiên bản thấp hơn")
        if old and event.revision == old["revision"]:
            if fingerprint != old["fingerprint"]:
                raise HTTPException(409, "Cùng revision nhưng payload khác")
            return status(source_id)
        # Retire old chunks atomically, even when new approved text is empty/error.
        c.execute("DELETE FROM sos_source_chunks WHERE source_id=?", (source_id,))
        state = "revoked" if not event.allowed else "ready" if event.text.strip() and event.title.strip() else "error"
        message = {"ready": "Đã lập chỉ mục", "revoked": "Đã thu hồi", "error": "Không có văn bản/tiêu đề; bản cũ đã bị vô hiệu hóa"}[state]
        c.execute("INSERT OR REPLACE INTO sos_sources VALUES (?,?,?,?,?,?,?,?,?)",
                  (source_id, event.revision, fingerprint, event.title, event.public_url, state,
                   event.valid_until.astimezone(timezone.utc).isoformat() if event.allowed else None, stamp.isoformat(), message))
        if state == "ready":
            for i, start in enumerate(range(0, len(event.text), 1200)):
                c.execute("INSERT INTO sos_source_chunks VALUES (?,?,?,?,?,?)",
                          (source_id, event.revision, i, event.title, event.text[start:start+1500], fold(event.title + " " + event.text[start:start+1500])) )
        c.execute("UPDATE sos_catalog SET epoch=epoch+1 WHERE id=1")
        c.commit()
    return status(source_id)


def epoch():
    return store._run("SELECT epoch FROM sos_catalog WHERE id=1", one=True)[0]


def citations_valid(blocks):
    for b in blocks:
        for source in b.get("sources", []):
            r = store._run("SELECT revision,status,valid_until FROM sos_sources WHERE id=?", (source.get("id"),), one=True)
            if not r or r["revision"] != source.get("revision") or r["status"] != "ready" or datetime.fromisoformat(r["valid_until"]) <= now():
                return False
    return True


_STOP = set("toi ban minh em anh chi cho hoi ve can gi nao la va cua cac duoc xin hay muon".split())


def synthesize_with_llm(question: str, blocks: list[dict]) -> str | None:
    """Sử dụng LLM (Ollama Qwen) để tóm tắt và trả lời ngắn gọn, chuẩn xác dựa trên văn bản đã duyệt."""
    if not blocks:
        return None
    try:
        import os
        import json
        import urllib.request

        context_parts = []
        for i, b in enumerate(blocks, 1):
            context_parts.append(f"--- Đoạn {i} (Nguồn: {b['title']}) ---\n{b['text'][:1200]}")
        context = "\n\n".join(context_parts)

        system_msg = (
            "Bạn là chuyên viên pháp lý và thủ tục hành chính công của UBND phường Tăng Nhơn Phú.\n"
            "Nhiệm vụ của bạn là giải đáp câu hỏi của công dân dựa trên các văn bản và trích dẫn được cung cấp.\n"
            "Nguyên tắc trả lời bắt buộc:\n"
            "1. Trả lời trực tiếp, rõ ràng, đúng trọng tâm câu hỏi của công dân (ngắn gọn, tối đa 3-4 câu).\n"
            "2. Khi công dân hỏi kiểm tra văn bản (ví dụ: 'có nghị định/văn bản X không?'):\n"
            "   - Hãy xác nhận rõ ràng: 'Có, Nghị định [số hiệu] là [nêu rõ tên hoặc nội dung/lĩnh vực của văn bản]'.\n"
            "   - Nếu văn bản X là văn bản sửa đổi, bổ sung hoặc có liên quan đến văn bản khác được nhắc tới, hãy giải thích rõ mối quan hệ đó.\n"
            "   - Tuyệt đối không trả lời phủ định vô lý kiểu 'đây không phải văn bản bạn đang hỏi'.\n"
            "3. Giữ thái độ thân thiện, lịch sự, chuẩn mực hành chính công."
        )
        user_prompt = (
            f"DƯỚI ĐÂY LÀ CÁC ĐOẠN VĂN BẢN TRÍCH DẪN:\n"
            f"{context}\n\n"
            f"CÂU HỎI CỦA CÔNG DÂN:\n"
            f"\"{question}\"\n\n"
            f"Hãy trả lời câu hỏi của công dân một cách chính xác, đúng trọng tâm và dễ hiểu:"
        )

        model = os.environ.get("LLM_MODEL", "qwen2.5:3b")
        host = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")

        req_data = json.dumps({
            "model": model,
            "messages": [
                {"role": "system", "content": system_msg},
                {"role": "user", "content": user_prompt}
            ],
            "stream": False,
            "options": {"temperature": 0.2, "num_predict": 300}
        }).encode("utf-8")

        req = urllib.request.Request(
            f"{host}/api/chat",
            data=req_data,
            headers={"Content-Type": "application/json"}
        )

        with urllib.request.urlopen(req, timeout=30.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            ans = (data.get("message", {}).get("content") or "").strip()
            if ans:
                return ans
    except Exception as e:
        print("[LLM Error]:", e)
    return None


def answer(text):
    from system3.data.textutil import fold
    words = list(dict.fromkeys(w for w in re.findall(r"[a-z0-9]+", fold(text)) if len(w) > 1 and w not in _STOP))[:32]
    blocks = []
    if words:
        query = " OR ".join('"' + w + '"' for w in words)
        rows = store._run("SELECT f.source_id,s.revision,f.ordinal,f.body,s.title,s.public_url FROM sos_source_chunks f "
                          "JOIN sos_sources s ON s.id=f.source_id AND s.revision=CAST(f.revision AS INTEGER) "
                          "WHERE sos_source_chunks MATCH ? AND s.status='ready' AND s.valid_until>? "
                          "ORDER BY bm25(sos_source_chunks) LIMIT 3", (query, now().isoformat()), many=True)
        for r in rows:
            blocks.append({"title": r["title"], "text": r["body"], "sources": [{"id": r["source_id"],
                          "revision": r["revision"], "title": r["title"], "url": r["public_url"], "chunk": r["ordinal"]}]})
    
    if blocks:
        synthesized = synthesize_with_llm(text, blocks)
        final_answer = synthesized if synthesized else "\n\n".join(b["title"] + "\n" + b["text"] for b in blocks)
        engine_name = "ollama" if synthesized else "approved_excerpts"
    else:
        final_answer = "Chưa có thông tin phù hợp trong tài liệu được phép sử dụng. Vui lòng liên hệ cán bộ để được hướng dẫn."
        engine_name = "approved_excerpts"

    return dict(kind="source_excerpt" if blocks else "no_source", answer=final_answer, blocks=blocks, clarify=None,
                engine=engine_name, catalog_revision=epoch())


def count_ready():
    return store._run("SELECT COUNT(*) FROM sos_sources WHERE status='ready' AND valid_until>?", (now().isoformat(),), one=True)[0]
