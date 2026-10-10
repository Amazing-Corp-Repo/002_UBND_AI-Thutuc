# Hợp đồng nguồn SOS → AI

## Phạm vi đã làm

AI nhận văn bản qua HTTP; không có tài khoản DB SOS, không đọc file riêng tư hoặc tải URL. Chỉ API tiếp nhận/tra cứu được triển khai trong repo này. Connector SOS, outbox/retry, trích PDF/OCR và UI trạng thái là công việc tích hợp tiếp theo.

Qua kiểm tra nhánh staging của 002-UBND-BE: route `ai-learn/:id` gọi `thu-vien.service.js:aiLearn`, hiện đổi `ai_da_hoc`/`thoi_gian_ai_hoc`, chưa gửi tài liệu sang AI. Không được coi cờ hiện tại là bằng chứng đã lập chỉ mục thành công.

## Quyền và dữ liệu

SOS là nguồn quyết định quyền. Connector cần trạng thái riêng cho “cán bộ cho phép”, phiên bản đồng bộ tăng đơn điệu và trạng thái pending/ready/revoking/error. Chỉ hiển thị đã sẵn sàng khi AI xác nhận đúng phiên bản. Không suy ra sự đồng ý từ việc tài liệu công khai.

| Payload AI | Điều kiện SOS phải kiểm tra |
|---|---|
| `source_id` trong URL | UUID ổn định của `thu_vien_tai_lieu` |
| `allowed` | Cán bộ có quyền đã bật sử dụng cho AI |
| `approved=true` | `trang_thai=DA_DUYET` |
| `public=true` | `pham_vi=CONG_KHAI` |
| `active=true` | `is_active`, không `is_delete`, đang có hiệu lực |
| `title` | `tieu_de` đã kiểm duyệt |
| `text` | Plain text từ nội dung/sections/file hiện hành được duyệt; không gửi HTML thô |
| `revision` | Số nguyên tăng mỗi thay đổi, thu hồi hoặc gia hạn; không dùng riêng số phiên bản file |
| `valid_until` | Thời hạn quyền của bản đồng bộ; không quá 24h và không vượt ngày hết hiệu lực tài liệu |
| `public_url` | Tùy chọn: link HTTPS công khai, không token/query; không gửi đường dẫn file riêng tư |

API tin các xác nhận từ backend giữ `SOS_SYNC_KEY`. Đây không phải kiểm tra quyền trực tiếp trong SOS. Mỗi môi trường dùng volume/khóa riêng. Không trộn staging và production.

## Gửi nguồn

`PUT /v1/sources/2ecf542e-d5a2-43d8-b387-9c2645e39328`, header `X-Sync-Key: <SOS_SYNC_KEY>`:

```json
{
  "revision": 1,
  "allowed": true,
  "approved": true,
  "public": true,
  "active": true,
  "title": "Tên tài liệu đã được duyệt",
  "text": "Nội dung văn bản đã được duyệt...",
  "valid_until": "2026-10-10T15:00:00Z"
}
```

Thay timestamp ví dụ bằng thời điểm tương lai không quá 24h tính từ lúc gửi. Có thể chọn lease 1h và gia hạn định kỳ trước khi hết hạn. Gia hạn phải tăng revision và gửi lại toàn bộ văn bản; cần dự trù chi phí reindex. Lease là giới hạn độ cũ khi mất kết nối, không thay thế thu hồi ngay.

Phản hồi có `id`, `revision`, `status`, `valid_until`, `updated_at`, `message`. `ready`: đã lập chỉ mục; `error`: thiếu văn bản/tiêu đề, chỉ mục phiên bản cũ đã bỏ; `revoked`: đã thu hồi; `expired`: hết hạn. HTTP 200 không luôn đồng nghĩa ready.

Cùng revision/payload được retry idempotent trong thời hạn hợp lệ. Cùng revision khác payload hoặc revision thấp hơn trả 409. Payload sai (422) không thay đổi trạng thái đang lưu; connector phải xử lý lỗi, không đánh dấu đã đồng bộ.

## Thu hồi và cập nhật an toàn

```json
{"revision": 2, "allowed": false}
```

Thu hồi được chấp nhận cả khi nguồn chưa tồn tại, tạo tombstone chặn sự kiện learn cũ đến trễ. Sau ACK revoked, các lượt xử lý mới không dùng nguồn đó. Request trả lời đã chạy trước thu hồi hoặc dữ liệu đã gửi ra client không thể thu hồi ngược.

Khi đổi nội dung, bỏ duyệt, xóa, hết hiệu lực hoặc chuyển nội bộ: gửi thu hồi trước, xác nhận thành công, rồi xử lý/nạp phiên bản mới nếu còn được phép. Dùng revision tiếp theo cho bản mới. Trích file lỗi thì giữ trạng thái bị thu hồi; không tiếp tục phục vụ bản cũ.

SOS nên ghi quyết định và sự kiện vào outbox cùng transaction DB, worker gửi theo thứ tự từng nguồn, retry cùng payload. Lúc unlearn, UI báo đang thu hồi cho đến khi AI ACK; không báo hoàn tất chỉ vì đổi cờ trong DB. Nếu cần đảm bảo chặn ngay cả khi AI mất kết nối, SOS phải tạm chặn truy vấn chatbot trong giai đoạn chưa xác nhận thu hồi, hoặc bổ sung kiểm tra quyền trực tuyến. API hiện không biết thay đổi chưa được SOS gửi tới.

## Giới hạn hiện tại

Văn bản tối đa 200.000 ký tự/nguồn; không âm thầm cắt tài liệu dài. Không nhận PDF/DOCX, không OCR hay tự đọc DB. Cần worker trích xuất có giới hạn tài nguyên và kiểm tra phiên bản ở bước tích hợp sau. Không gửi toàn bộ hồ sơ công dân.

Truy xuất từ khóa có thể trả đoạn chỉ khớp một phần, chưa đánh giá chất lượng trên bộ câu hỏi nghiệp vụ. Phản hồi là trích đoạn nguyên văn, chưa phải chatbot LLM hoàn chỉnh. Frontend phải escape/sanitize nội dung tài liệu trước khi render; liên kết chỉ là metadata do SOS cung cấp, AI không kiểm chứng website đích.
