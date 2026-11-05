# Reviewer gate (cổng chất lượng, on-demand)

Reviewer là **một worker đặc biệt**: tự canh inbox của mình như mọi worker, nhưng **không bắt buộc online liên tục** (có thể giới hạn quota, chỉ bật khi cần). Dòng việc không được phụ thuộc vào việc reviewer có mặt.

## Quy tắc cổng

| Tình huống | Làm gì |
|---|---|
| Reviewer **online** (`team`/`who` thấy đang canh) | Tác giả gửi `REVIEW-REQ` cho reviewer (+manager). Đội verify. **Chỉ gộp khi có `REVIEW … ĐẠT`** từ reviewer. |
| Reviewer **offline** | Không chặn. **Hai worker khác** (khác tác giả) review + verify. Board ghi **"chờ audit <reviewer>"**; manager mới gộp, kèm bằng chứng của hai người. |
| Reviewer quay lại | Chạy `claude-session-bus pending <tên>` và `history <tên> 20` để đọc lại toàn bộ `REVIEW-REQ` đã dồn, rồi audit các việc đã gộp theo "chờ audit". |
| Audit phát hiện lỗi sau khi đã gộp | Reviewer gửi `REVIEW … CHƯA ĐẠT` cho **tác giả và manager**; manager mở task sửa (`task new`) và theo dõi trên `board`. |

## Điều kiện để gate có nghĩa

- Reviewer **không** review việc của chính mình.
- Reviewer chỉ nói "đã chạy" với phần thực sự đã chạy; phần chỉ đọc code ghi rõ **"chưa chạy"** (ROLES.md → Reviewer).
- Người verify (chạy test thật) và người review (đọc logic) có thể là hai người; cả hai kết quả đều ghi vào board trước khi gộp.
- Reviewer không gộp/push, không sửa hộ code tác giả.

## Vì sao không bắt reviewer online

Ép online làm dòng việc tắc khi reviewer hết quota. Thay vào đó, bus giữ tin (`pending`/`history`), board ghi "chờ audit", và audit bù khi reviewer quay lại: chất lượng được giữ mà không chặn đội.
