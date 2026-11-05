# POLICY — chính sách riêng của dự án (sao chép vào repo, điền, ghi ở ROSTER)

## Reviewer gate
- Reviewer cổng chất lượng: `reviewer` (NAME trên bus).
- Reviewer online → gửi REVIEW-REQ và đợi REVIEW; chỉ gộp khi ĐẠT.
- Reviewer offline → đội tự review + verify; ghi "chờ audit reviewer" ở board; reviewer audit khi quay lại.
- Có quyền gộp: manager (ghi dòng `REVIEW <tên>: ĐẠT` hoặc lý do chấp nhận rủi ro).

## Tự nhận việc
- Worker rảnh được/không được tự nhận: ____ (ghi theo từng NAME ở ROSTER).

## Bus là kênh, board/log là sổ vĩnh viễn
- Bus (Redis Streams) = kênh nhanh, giữ tin offline. Việc quản trị (ai làm gì, quyết định, trạng thái) **vẫn ghi vào board/log của dự án**; không thay board bằng bus.
- Xuất nhật ký khi cần lưu lâu: `claude-session-bus log 1000 >> coordination/bus.log`.
- Không secret trong tin. Không trả lời qua lại giữa hai phiên quá 1–2 lượt cho cùng một vấn đề.
- Mỗi NAME chỉ 1 watcher (`bus:watch:<NAME>`). Nâng cấp client: dừng watcher cũ rồi bật lại, không chạy song song.

## Ai nghe inbox của ai
- Manager chỉ canh inbox của manager (và xem `team`/`board`/`log`). Worker/reviewer tự canh inbox của mình, không đợi nhắc. Chỉ dẫn gửi một lần: `templates/CHI-DAN-WATCH.md`.

## Liên lạc
- Việc cần user duyệt: push remote, xóa dữ liệu ghi hình, gián đoạn hạ tầng user đang dùng, quyết định sản phẩm, nâng framework.
- Không dừng/kill phiên hay tiến trình của worker. Thấy bất thường → ghi nhận + báo user.
- Nhật ký vĩnh viễn: `claude-session-bus log`; xuất định kỳ ra file nếu cần lưu lâu ngoài Redis.
