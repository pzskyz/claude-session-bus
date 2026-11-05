# POLICY — chính sách riêng của dự án (sao chép vào repo, điền, ghi ở ROSTER)

## Reviewer gate
- Reviewer cổng chất lượng: `reviewer` (NAME trên bus).
- Reviewer online → gửi REVIEW-REQ và đợi REVIEW; chỉ gộp khi ĐẠT.
- Reviewer offline → đội tự review + verify; ghi "chờ audit reviewer" ở board; reviewer audit khi quay lại.
- Có quyền gộp: manager (ghi dòng `REVIEW <tên>: ĐẠT` hoặc lý do chấp nhận rủi ro).

## Tự nhận việc
- Worker rảnh được/không được tự nhận: ____ (ghi theo từng NAME ở ROSTER).

## Liên lạc
- Việc cần user duyệt: push remote, xóa dữ liệu ghi hình, gián đoạn hạ tầng user đang dùng, quyết định sản phẩm, nâng framework.
- Không dừng/kill phiên hay tiến trình của worker. Thấy bất thường → ghi nhận + báo user.
- Nhật ký vĩnh viễn: `claude-session-bus log`; xuất định kỳ ra file nếu cần lưu lâu ngoài Redis.
