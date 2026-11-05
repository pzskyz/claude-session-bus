# Xử lý sự cố

| Triệu chứng | Nguyên nhân / cách xử lý |
|---|---|
| `Thiếu .../env` | chưa cài: chạy `scripts/install.sh` |
| `LỖI không kết nối được Redis` | container chết: `docker start claude-session-bus`; hoặc sai cổng/mật khẩu trong env |
| `ĐÃ CÓ phiên khác canh 'x'` | NAME trùng hoặc watcher cũ chưa hết TTL (≤90s). Đừng đoạt khóa; đợi hoặc đổi NAME |
| Monitor hết hạn (30 phút) | bật lại `watch`; tin trong lúc đó không mất, được xả khi canh lại |
| Gửi xong không thấy hồi đáp | `who` xem người nhận có canh không; `pending NAME` xem tồn đọng; không có thì báo manager/user (đừng spam) |
| Người nhận ở máy khác | tunnel + `BUS_REMOTE=1` + redis-cli trên máy đó |
| Hiển thị thiếu cột type/task | tin gửi bằng client cũ v1; vẫn đọc được |
| Muốn xóa sạch bus | `docker rm -f claude-session-bus && docker volume rm claude-session-bus-data` (mất toàn bộ tin) |
