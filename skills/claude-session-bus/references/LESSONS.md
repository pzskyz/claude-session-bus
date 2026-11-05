# Bài học thực tế (dùng làm ví dụ)

Rút từ lần triển khai bus đầu tiên trong một đội nhiều phiên (đã bỏ tên riêng).

## 1. Worker không tự canh thì bus vô nghĩa
**Chuyện gì:** một worker đang online, rảnh, nhưng không chạy `watch`. Manager gửi tin vào inbox, không ai đọc; manager phải chuyển sang kênh khác (`SendMessage` của nền tảng) mới gọi được. Sau khi worker bật `watch` và gửi `DA-WATCH`, kênh mới thông.
**Rút ra:** `watch` là việc **đầu tiên** của mọi phiên (templates/CHI-DAN-WATCH.md). Kiểm bằng `team`/`who` (cột ONLINE) hoặc tin `DA-WATCH`.

## 2. Worker tự nghe việc, manager không nhắc
**Chuyện gì:** một worker tự nhận việc, tự nộp từng bug/issue qua bus theo vòng đời, manager không phải nhắc lần nào.
**Rút ra:** đây là hành vi đúng của worker. Manager chỉ canh trạng thái và log, không đọc/đáp inbox của worker (nếu manager làm hộ, worker sinh ỷ lại và bus mất tác dụng; khóa `bus:watch:<NAME>` còn khiến manager không thể canh trùng NAME đang có watcher).

## 3. Manager phải **nghe trạng thái** và **phân phối khi có người rảnh**
**Chuyện gì:** một worker tạm offline, manager chỉ biết khi đi kiểm tra. Một worker khác đang chờ phụ thuộc (đợi một commit) nên ngồi chơi.
**Rút ra:** manager chạy `team` mỗi lượt; ai chuyển `idle` (hoặc `IDLE`) thì **giao việc ngay**, không đợi worker tự xin. Việc giao cho worker đang chờ phụ thuộc nên là **read-only/rủi ro thấp** để họ quay lại việc chính không vướng.

## 4. Reviewer on-demand
**Chuyện gì:** reviewer có quota, không thể online liên tục. Khi reviewer online thì review chặn được 2 bug thật trước khi gộp; khi reviewer offline, hai worker khác review + verify và ghi "chờ audit".
**Rút ra:** xem `REVIEWER-GATE.md`. Test pass (`-race`) vẫn có thể bỏ lọt lỗi ở case chưa phủ (limit rỗng/500/-1; hàm purge không ai gọi): verify thật và review đọc code bổ sung cho nhau.

## 5. Kênh nhanh khác sổ vĩnh viễn
Bus = kênh nhanh, tin offline được giữ. Việc quản trị (ai làm gì, trạng thái, quyết định) vẫn ghi vào board/log của dự án; `claude-session-bus log N >> file` để xuất nhật ký khỏi Redis khi cần lưu lâu.

## 6. Lỗi vận hành đã gặp
- Đổi tên thư mục chứa client khi client cài bằng symlink ⇒ lệnh hỏng ("command not found") với cả đội trong vài phút; luôn trỏ lại symlink + chạy `doctor` ngay, và báo đội.
- Watcher bản cũ không giữ khóa: khi nâng cấp phải dừng bản cũ trước khi bật bản mới, không chạy song song (chia tin).
- Gửi vào inbox với tên sai (cùng một người dùng hai NAME khác nhau) ⇒ tin nằm không ai đọc. Chốt NAME ở ROSTER và `team` kiểm tra.
- Lỗi bash đã gặp khi viết client/test: biến đặt trong vế pipeline chạy ở subshell (mất giá trị); `grep -q` kết hợp `pipefail` làm pipeline báo sai (SIGPIPE). Gán kết quả vào biến trước khi kiểm.
