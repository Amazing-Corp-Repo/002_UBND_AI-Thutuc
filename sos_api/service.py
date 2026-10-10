"""Serialized conversation operations; all identifiers are scoped to SOS user."""
from contextlib import closing
import hashlib
import json
from fastapi import HTTPException
from .engine import store, mask_pii
from . import knowledge


def init():
    store.init_db()
    with closing(store.conn()) as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS sos_owners (
          conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
          user_id TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS sos_owner_user ON sos_owners(user_id);
        CREATE TABLE IF NOT EXISTS sos_requests (
          user_id TEXT NOT NULL, request_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
          conversation_id TEXT REFERENCES conversations(id) ON DELETE CASCADE,
          response TEXT, PRIMARY KEY(user_id,request_id));
        """)
        c.commit()
    knowledge.init()


def own(user, cid):
    row = store._run("SELECT 1 FROM sos_owners WHERE conversation_id=? AND user_id=?", (cid, user), one=True)
    if not row:
        raise HTTPException(404, "Không tìm thấy hội thoại")


def chat(user, body):
    request_id = str(body.request_id)
    fingerprint = hashlib.sha256(body.model_dump_json().encode()).hexdigest()
    previous = store._run("SELECT * FROM sos_requests WHERE user_id=? AND request_id=?", (user, request_id), one=True)
    if previous:
        if previous["fingerprint"] != fingerprint:
            raise HTTPException(409, "request_id đã được dùng cho nội dung khác")
        if previous["response"]:
            result = json.loads(previous["response"])
            if result.get("catalog_revision") != knowledge.epoch() or not knowledge.citations_valid(result.get("blocks", [])):
                raise HTTPException(409, "Nguồn đã thay đổi; gửi request_id mới để tra cứu lại")
            return result
        raise HTTPException(409, "Lượt trước chưa hoàn tất; kiểm tra lịch sử trước khi gửi lượt mới")
    cid = body.conversation_id.hex if body.conversation_id else None
    if cid:
        own(user, cid)
    else:
        if body.reply_to:
            raise HTTPException(422, "reply_to cần conversation_id")
        cid = store.ensure_conversation(None)
        store._run("INSERT INTO sos_owners VALUES (?,?)", (cid, user))
    messages = store.get_messages(cid)
    previous_message = next((m for m in messages if m["id"] == body.reply_to and m["role"] == "assistant"), None)
    if body.reply_to and previous_message is None:
        raise HTTPException(422, "reply_to phải là tin trả lời trong hội thoại này")
    # Mask supported identifiers before either persistence or model use.
    text = mask_pii(body.text)
    store._run("INSERT INTO sos_requests(user_id,request_id,fingerprint,conversation_id) VALUES (?,?,?,?)",
               (user, request_id, fingerprint, cid))
    store.add_message(cid, "user", text)
    store.set_title_if_new(cid, text)
    result = knowledge.answer(text)
    mid = store.add_message(cid, "assistant", result["answer"], result["kind"],
                            payload={"blocks": result["blocks"], "clarify": None,
                                     "catalog_revision": result["catalog_revision"]})
    out = dict(request_id=request_id, conversation_id=cid, message_id=mid, **result)
    store._run("UPDATE sos_requests SET response=? WHERE user_id=? AND request_id=?",
               (json.dumps(out, ensure_ascii=False), user, request_id))
    return out


def conversations(user, limit, offset):
    return {"conversations": [dict(r) for r in store._run(
        "SELECT c.id,c.title,c.created_at FROM conversations c JOIN sos_owners o ON o.conversation_id=c.id "
        "WHERE o.user_id=? ORDER BY c.rowid DESC LIMIT ? OFFSET ?", (user, limit, offset), many=True)]}


def history(user, cid, limit, before):
    own(user, cid)
    rows = store._run("SELECT id,role,content,kind,created_at,sources_json FROM messages "
                      "WHERE conversation_id=? AND id<? ORDER BY id DESC LIMIT ?",
                      (cid, before, limit), many=True)
    out = []
    for row in reversed(rows):
        item = dict(row)
        item.update(json.loads(item.pop("sources_json") or "{}"))
        if item["role"] == "assistant" and (item.get("catalog_revision") != knowledge.epoch() or not knowledge.citations_valid(item.get("blocks", []))):
            item.update(content="Nguồn đã thay đổi hoặc bị thu hồi; vui lòng hỏi lại.", blocks=[], clarify=None, kind="source_changed")
        out.append(item)
    return {"conversation_id": cid, "messages": out}


def delete(user, cid):
    own(user, cid)
    store.delete_conversation(cid)
    return {"ok": True}
