# AI-Thutuc — API tài liệu được SOS cho phép sử dụng

Dịch vụ API độc lập cho SOS backend. Bản này triển khai phần tiếp nhận, tra cứu và thu hồi nguồn; không sửa DB hay code SOS BE/FE.

## Hành vi hiện tại

- Khởi động với kho tài liệu rỗng. Không đọc snapshot thủ tục trong source, không tự kết nối DB SOS.
- SOS backend gửi văn bản đã được cán bộ cho phép, đã duyệt, công khai và còn hiệu lực qua API đồng bộ riêng.
- Tra cứu SQLite FTS5 và trả tối đa ba đoạn nguyên văn có ID/phiên bản nguồn. Chưa có LLM diễn đạt, tìm kiếm ngữ nghĩa, OCR/PDF hay suy luận theo ngữ cảnh hội thoại. `SOS_AI_MODE=rules` là mode duy nhất được chấp nhận.
- “Học” ở đây là lập chỉ mục tài liệu, không huấn luyện model. Khi chưa có nguồn phù hợp, API báo chưa có thông tin.
- Thu hồi/thay phiên bản xóa chỉ mục cũ; nguồn hết thời hạn đồng bộ không được truy xuất. Cache trả lời và lịch sử trợ lý được kiểm tra lại trước khi trả qua API.

## Khởi động trên Linux

```bash
cp .env.example .env
python3 -c 'import secrets; print(secrets.token_urlsafe(32)); print(secrets.token_urlsafe(32))'
# Điền hai khóa khác nhau vào SOS_API_KEY và SOS_SYNC_KEY trong .env.
docker compose up -d --build
curl http://127.0.0.1:8300/health/live
```

Container không chứa UI/System 4/snapshot. SQLite và hội thoại lưu trong volume `sos-runtime`. Chạy một process; khóa file ngăn nhiều worker cùng runtime. Không chạy `server/main.py` legacy.

Cổng mặc định chỉ bind localhost. SOS trong container phải dùng Docker network chung với AI và gọi `http://ai-api:8300`, không dùng localhost của container SOS. Không cần domain cho kết nối nội bộ. Chưa thay đổi network hoặc dịch vụ trên VPS.

Chạy trực tiếp với Python 3.12:

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
export SOS_API_KEY='KHOA_NGAU_NHIEN_IT_NHAT_32_KY_TU'
export SOS_SYNC_KEY='KHOA_DONG_BO_KHAC_IT_NHAT_32_KY_TU'
export SOS_RUNTIME_DIR="$PWD/runtime/sos"
python -m sos_api
```

## API

| Endpoint | Header xác thực | Công dụng |
|---|---|---|
| `PUT /v1/sources/{uuid}` | `X-Sync-Key` | Đồng bộ/thay phiên bản/thu hồi nguồn |
| `GET /v1/sources/{uuid}` | `X-Sync-Key` | Trạng thái nguồn |
| `POST /v1/chat` | `X-API-Key`, `X-SOS-User-Id` | Tra cứu tài liệu được phép |
| `GET /v1/conversations` | Hai header chat | Hội thoại của người gọi |
| `GET /v1/conversations/{uuid}/messages` | Hai header chat | Lịch sử có kiểm tra nguồn |
| `DELETE /v1/conversations/{uuid}` | Hai header chat | Xóa hội thoại của người gọi |
| `GET /health/live` | Không | Process còn chạy |
| `GET /health/ready` | `X-API-Key` | DB sẵn sàng và số nguồn còn sử dụng được |
| `GET /openapi.json` | `X-API-Key` | Schema đầy đủ |

Khóa chỉ lưu ở backend. SOS BE tự xác thực người dùng rồi tạo `X-SOS-User-Id`; không chuyển tiếp header tùy ý từ trình duyệt. Khóa chat không có quyền đồng bộ nguồn.

```bash
curl http://127.0.0.1:8300/v1/chat \
  -H "X-API-Key: $SOS_API_KEY" \
  -H 'X-SOS-User-Id: sos-user-123' \
  -H 'Content-Type: application/json' \
  -d '{"request_id":"b0a39e15-73f5-40f2-9d8a-861d1d92fa7b","text":"Đăng ký khai sinh cần giấy tờ gì?"}'
```

Phản hồi `kind=source_excerpt` hoặc `no_source`, `answer`, `blocks` kèm nguồn, `engine=approved_excerpts`, ID hội thoại/tin nhắn và `catalog_revision`. Gửi `conversation_id` để lưu lượt tiếp theo cùng hội thoại. Mỗi câu hỏi cần đầy đủ nội dung vì chưa phân giải câu hỏi nối tiếp. Các trường legacy `procedure_id`/`reply_to` không chọn nguồn hay tạo ngữ cảnh truy xuất ở bản này.

Retry mạng dùng cùng `request_id` và body. `409` nếu body thay đổi, lượt trước gián đoạn, hoặc nguồn đã đổi/hết hạn: kiểm tra lịch sử rồi tạo lượt mới. `401` sai khóa; `404` không tồn tại/không thuộc người gọi; `422` payload sai; `503` đầy hàng đợi. Readiness với 0 nguồn vẫn thành công: service chạy được nhưng chưa có tài liệu để trả lời.

Chi tiết đồng bộ và các phần SOS cần bổ sung: [docs/SOS_SOURCE_SYNC.md](docs/SOS_SOURCE_SYNC.md).

## Vận hành

- Một worker, hàng đợi tối đa 16 tác vụ (`SOS_MAX_PENDING`). Disconnect không giải phóng worker còn chạy. Đồng bộ và chat dùng chung hàng đợi; cần đo tải và giới hạn tốc độ nạp tài liệu.
- Compose giới hạn CPU/RAM khởi điểm; đây không phải cam kết thông lượng. VPS đang vận hành phải thử riêng với dữ liệu và tải thực trước khi mở cho người dân. Không có model/GPU ở bản này.
- Giới hạn body/rate theo người dùng và hạn mức đồng bộ tại SOS BE/gateway; dung lượng kho và lịch sử chưa có quota/retention tự động.
- PII masking chỉ che một số mẫu CCCD/SĐT trong câu hỏi. Cán bộ phải kiểm duyệt nội dung tài liệu công khai; API không tự xác minh quyết định duyệt tại DB SOS.
- Thu hồi không xóa được nội dung đã hiển thị trước đó. Lịch sử cũ vẫn tồn tại trong SQLite/backup nhưng API ẩn câu trả lời không còn hợp lệ. Thay đổi bất kỳ nguồn nào hiện vô hiệu cache/lịch sử trợ lý của cả catalog, thiên về an toàn nhưng có thể gây hỏi lại nhiều.
- Backup: dừng riêng AI và sao lưu volume, giữ image/commit tương ứng. Không dùng `down -v` khi nâng cấp. Không rollback sang bản đọc snapshot sau khi đã áp dụng chính sách nguồn được duyệt.

## Kiểm thử và cấu trúc

```bash
pip install -r requirements-test.txt
python -m unittest discover -s tests/api -v
```

CI chạy test offline, build Docker và smoke test. `sos_api/app.py` xử lý HTTP/auth/hàng đợi; `knowledge.py` quản lý nguồn/index; `service.py` quản lý hội thoại; `engine.py` chỉ tái sử dụng store và che PII legacy. Không cần dựng DB snapshot để chạy test hay API.

Hướng dẫn cũ chỉ để đối chiếu ở [README-legacy.md](README-legacy.md), dependencies cũ ở `requirements-legacy.txt`.
