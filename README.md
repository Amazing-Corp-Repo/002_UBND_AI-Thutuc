# AI-Thutuc — API chatbot thủ tục hành chính cho SOS

Dịch vụ **Python API độc lập**, triển khai từ repo này. SOS backend sẽ gọi qua mạng nội bộ; không thay đổi repo SOS BE/FE trong bản tái cấu trúc này.

## Phạm vi

- Giữ engine Strict: tra cứu 1.350 thủ tục trong snapshot, trả lời có nguồn, hỏi làm rõ và nhớ ngữ cảnh hội thoại.
- API mới không chạy UI, đăng ký/đăng nhập, admin panel, upload, Friendly mode, scraper hoặc vector database.
- Runtime chỉ cần FastAPI, Uvicorn, Pydantic, Ollama client. Không cài Torch/Transformers/Qdrant/bcrypt/Office/PDF parsers.
- Mặc định `SOS_AI_MODE=rules`: trả lời dựa trên dữ liệu bằng luật, **không gọi LLM, không cần GPU**. Chọn `ollama` để dùng model diễn đạt câu trả lời; vẫn có fallback theo engine hiện có.
- Không tích hợp trực tiếp DB của SOS. Dữ liệu hiện là snapshot trong repo; phải xác minh độ cập nhật/phạm vi thủ tục trước khi dùng chính thức.

## Chạy trên server Linux bằng Docker

```bash
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(32))"
# Dán khóa vừa tạo vào SOS_API_KEY trong .env (không commit file này).
docker compose up -d --build
curl http://127.0.0.1:8300/health/live
```

Docker build dựng DB tra cứu từ snapshot. Image cuối không chứa UI, System 4, dữ liệu nghiên cứu hay snapshot JSONL gốc. Hội thoại lưu trong volume `sos-runtime`; không dùng DB legacy.

Cổng mặc định chỉ bind `127.0.0.1`. Nếu SOS nằm trong container, kết nối hai service bằng Docker network riêng và dùng `http://ai-api:8300`; nếu khác server, cấu hình mạng riêng/TLS và firewall. **Không đưa service key xuống frontend.**

## Chạy không Docker (Linux, Python 3.12)

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
export SOS_API_KEY='THAY_BANG_KHOA_NGAU_NHIEN_IT_NHAT_32_KY_TU'
export SOS_RUNTIME_DIR="$PWD/runtime/sos"
export S3_DATA_DB="$PWD/runtime/procedures.db"
python run_server.py -m system3.data.build
python -m sos_api
```

Chỉ chạy **một process**, không thêm `--workers`. App dùng khóa file Linux để từ chối hai process cùng runtime. Entrypoint sản xuất là `python -m sos_api`; `python run_server.py` cũng chuyển vào API mới. **Không chạy** `server/main.py` (web legacy).

## Hợp đồng API

Tất cả `/v1/*` cần hai header:

- `X-API-Key`: khóa nội bộ của dịch vụ.
- `X-SOS-User-Id`: ID lấy từ phiên đã được SOS BE xác thực; không lấy trực tiếp từ request body/client header của người dùng cuối.

| Method | Endpoint | Công dụng |
|---|---|---|
| POST | `/v1/chat` | Gửi câu hỏi / tiếp tục hội thoại |
| GET | `/v1/conversations?limit=20&offset=0` | Hội thoại của người đang gọi |
| GET | `/v1/conversations/{id}/messages?limit=50&before={message_id}` | Lịch sử; phân trang lùi bằng ID |
| DELETE | `/v1/conversations/{id}` | Xóa hội thoại thuộc người gọi |
| GET | `/health/live` | Process đang hoạt động, không cần khóa |
| GET | `/health/ready` | Kiểm tra DB tra cứu; cần service key |
| GET | `/openapi.json` | OpenAPI; cần service key |

Ví dụ (biến môi trường `SOS_API_KEY` đã được export):

```bash
curl http://127.0.0.1:8300/v1/chat \
  -H "X-API-Key: $SOS_API_KEY" \
  -H 'X-SOS-User-Id: sos-user-123' \
  -H 'Content-Type: application/json' \
  -d '{"request_id":"b0a39e15-73f5-40f2-9d8a-861d1d92fa7b","text":"Đăng ký khai sinh cần giấy tờ gì?"}'
```

Phản hồi có `request_id`, `conversation_id`, `message_id`, `kind`, `answer`, `blocks` (nội dung + nguồn), `clarify` (câu hỏi và lựa chọn), `engine`. Không trả plan/trace. Xem kiểu chính xác trong `sos_api/schemas.py` và OpenAPI.

Lượt tiếp theo: gửi `conversation_id` vừa nhận và `request_id` **mới**. Trả lời câu hỏi làm rõ: gửi thêm `reply_to` bằng `message_id` của tin trợ lý cùng hội thoại. Chọn thủ tục cụ thể: `procedure_id`.

Khi retry do mất kết nối, giữ **cùng request_id và cùng body**: dịch vụ trả kết quả đã lưu thay vì ghi thêm lượt. Tác vụ vẫn có thể hoàn tất sau khi client timeout. `409` nghĩa là ID bị dùng lại với nội dung khác, hoặc lượt trước bị gián đoạn/lỗi trước khi hoàn tất; xem lịch sử trước khi tạo lượt mới. Không tự retry POST bằng ID mới. Sau khi xóa hội thoại, bộ nhớ retry của hội thoại đó cũng bị xóa.

`401`: sai khóa; `404`: không tồn tại/không thuộc người gọi; `422`: input sai; `503`: đầy hàng đợi (Retry-After); `500`: lỗi nội bộ đã được ẩn khỏi response.

## Cấu trúc runtime

| Thư mục | Trách nhiệm |
|---|---|
| `sos_api/app.py` | Xác thực service, HTTP, lifecycle, hàng đợi hữu hạn |
| `sos_api/schemas.py` | Request/response API |
| `sos_api/service.py` | Hội thoại, ownership, idempotency, gọi engine |
| `sos_api/engine.py` | Adapter import engine cũ, không import web app |
| `server/{planner,policy,answer}` + `orchestrator.py` | Nghiệp vụ hỏi đáp Strict được giữ để tránh đổi hành vi |
| `retrieval/`, `data/` | Tìm kiếm, ngữ cảnh, dựng dữ liệu thủ tục |
| `tests/api/` | Test API offline, phân quyền, retry, ngắt kết nối |

Code UI/System 4 vẫn được lưu trong Git để đối chiếu, nhưng **không có trong production image và không được import bởi API mới**. Thư viện legacy chuyển sang `requirements-legacy.txt`; hướng dẫn cũ ở [README-legacy.md](README-legacy.md). Adapter là ranh giới chuyển tiếp; chưa đổi toàn bộ import nội bộ hoặc thuật toán retrieval trong PR này.

## Vận hành và kiểm thử

- `SOS_MAX_PENDING` (1–100, mặc định 16) giới hạn số tác vụ đang chạy/chờ; một worker dùng chung cho ghi/đọc/xóa hội thoại. Client ngắt kết nối không giải phóng worker trước khi tác vụ kết thúc.
- Không có hard-kill thread khi timeout. Trong mode Ollama, lời gọi model có timeout của engine; khi process buộc dừng, request chưa hoàn tất trả 409 ở lần retry sau.
- `SOS_AI_MODE=ollama`, `OLLAMA_HOST`, `LLM_MODEL` cấu hình model chạy **ngoài** API container. Không tự tải model. Readiness báo DB sẵn sàng, không cam kết model sẵn sàng vì engine có fallback.
- Đặt rate limit theo user/IP ở SOS BE hoặc reverse proxy; API key chỉ xác thực BE, không thay thế rate limit người dùng.
- Engine che một số mẫu CCCD/SĐT trước khi lưu/gọi model; **không phải bộ khử toàn bộ dữ liệu cá nhân**. Hạn chế gửi thông tin nhạy cảm. Lịch sử hiện giữ đến khi xóa, chưa có retention job.
- Backup: dừng API rồi backup volume `sos-runtime` (bao gồm DB/WAL nếu có); lưu commit/image tương ứng. Restore vào volume riêng, chạy kiểm tra trước khi thay hệ thống đang hoạt động. Không dùng `docker compose down -v` để nâng cấp.
- Giữ image/commit trước để rollback ứng dụng; hai bảng `sos_owners`, `sos_requests` chỉ được thêm vào DB API riêng. Không chạy migration trên DB SOS hoặc DB legacy.

```bash
pip install -r requirements-test.txt
S3_DATA_DB=/tmp/sos-test-data.db python run_server.py -m system3.data.build
S3_DATA_DB=/tmp/sos-test-data.db python -m unittest discover -s tests/api -v
```

Cần kiểm thử riêng model thật và tải đồng thời trên server đích trước khi mở tích hợp. Bộ test offline không đo chất lượng/độ trễ GPU.
