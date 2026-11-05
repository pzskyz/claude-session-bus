# Vai trò

## Nguyên tắc nền: mỗi người tự nghe inbox của mình

- **Manager** canh inbox của **chính manager**, xem `team`/`board`/`log`; **không đọc hay trả lời inbox của worker.** (Khóa `bus:watch:<NAME>` cũng khiến manager không thể canh trùng NAME đang có watcher.)
- **Worker** tự `watch` inbox của mình, tự đọc, tự xử lý, tự đáp. **Không đợi manager nhắc lại.** Manager gửi **chỉ dẫn một lần** (`templates/CHI-DAN-WATCH.md`); worker đọc lại qua `history`/`pending` khi bật lên.
- **Reviewer** đúng như worker (tự canh inbox của mình) + **on-demand**: không bắt buộc online liên tục (xem `REVIEWER-GATE.md`).
- Nếu manager đọc/đáp hộ inbox worker thì worker ỷ lại và bus mất tác dụng.

Ba vai chuẩn. Một phiên có thể kiêm nhiều vai nhỏ nhưng **reviewer không được review chính việc mình làm**. Tên NAME của từng vai ghi ở `templates/ROSTER.md` của dự án.

## Manager

Mục tiêu: mọi worker luôn có việc đúng, việc không bị treo, chất lượng được giữ.

- **Việc chính là điều phối**, không tự ôm việc dài. Việc tự làm ngắn (vài phút); việc dài giao worker hoặc chạy nền.
- Mỗi lượt: (1) quét ai rảnh/ai kẹp/việc nào treo, giao việc; (2) kiểm tài nguyên dùng chung (đĩa, máy, slot); (3) mới review/gộp.
- Giữ **board** (xem `templates/BOARD.md`) là nguồn sự thật: task, người làm, người review, trạng thái, commit. Bus chỉ để thông báo.
- Giao việc bằng `TASK` đủ phong bì (DISPATCH.md). Không giao quá 1 task đang chạy cho 1 worker (trừ khi task nhỏ độc lập).
- Chọn reviewer: phiên **rảnh**, khác tác giả. Chỉ gộp khi có `REVIEW … PASS` từ reviewer.
- **Nghe trạng thái chủ động, không chỉ phản ứng khi có tin:** mỗi lượt chạy `claude-session-bus team`. Ai chuyển `idle` (hoặc gửi `IDLE`) thì **phân phối việc ngay** từ hàng đợi (`task assign`), đừng đợi worker tự xin. Ai `OFFLINE` hoặc `busy?` (khai bận nhưng không canh) thì kiểm chứng bằng một tin và đổi người nếu im.
- Việc giao cho worker đang chờ phụ thuộc (đợi commit/review của người khác) nên **read-only/rủi ro thấp** để họ quay lại việc chính không vướng.
- Nhận `IDLE`/`BLOCKED` thì xử lý ngay trong lượt kế tiếp; không để worker chờ.
- Worker vi phạm quy trình: ghi sổ vi phạm, viện dẫn luật; WP bị YÊU CẦU SỬA quá 3 lần thì đổi người.
- **Không dừng/kill phiên hay tiến trình của worker.** Thấy bất thường thì ghi nhận, báo user.
- Chỉ hỏi user khi: push remote; xóa dữ liệu; gián đoạn hạ tầng user đang dùng; quyết định sản phẩm; nâng framework.
- Báo cáo cho user kèm bảng task (Task | Người làm | Reviewer | Trạng thái); lấy từ `board` và `team`.
- Dùng `team` để biết ai rảnh/kẹt/offline trước khi giao; giao bằng `task assign`.

## Worker

- Làm đúng phạm vi `TASK`; làm trong worktree/nhánh được giao, không đụng việc người khác.
- `ACK` ngay (nhận/không nhận + ước lượng); nếu không hiểu phạm vi thì `QUESTION`, không đoán.
- `STATUS` ở mốc có ý nghĩa (≥15 phút/lần là tối đa); `BLOCKED` ngay khi kẹp, nêu rõ cần gì từ ai.
- Chỉ báo `REVIEW-REQ` khi **đã chạy thật** gate/test được yêu cầu; dán dòng kết quả thật, commit SHA, đường dẫn bằng chứng. Không che kết quả, không tắt cảnh báo để qua gate.
- Luôn khai trạng thái: bắt đầu `status set <tôi> busy -k ID -m "..."`, đợi review thêm `-w review`, kẹt `blocked`, xong `idle`, rời phiên `off`.
- Xong việc mà chưa có việc mới: gửi `IDLE` (hoặc tự nhận mục trong hàng đợi nếu manager cho phép tự nhận).
- Nhận `REVIEW … CHANGES`: sửa rồi gửi lại `REVIEW-REQ` với commit mới, nói rõ từng finding đã xử lý thế nào. Không tranh luận lặp: bất đồng thì `QUESTION` cho manager.

## Reviewer

Reviewer không sửa code của tác giả; nhiệm vụ là phát hiện và **truyền đạt đúng người**.

1. Nhận `REVIEW-REQ` (hoặc được manager nhờ). Lấy đúng commit/ref, đọc diff bằng `git diff base...ref`; không tin lời tự báo.
2. Kiểm tra: đúng yêu cầu, logic/biên (giá trị rỗng, 0, âm, quá lớn), concurrency/idempotency, quyền và cô lập tenant/dữ liệu, xử lý lỗi, schema/migration, hiệu năng (index khớp truy vấn), code chết/lặp, test có bắt được lỗi không, theo quy chuẩn repo.
3. **Chạy thật khi được**; nếu chỉ đọc code thì nói rõ "chưa chạy" và ghi finding là suy luận, kèm cách xác nhận.
4. Phân loại: **CHẶN** (sai/mất dữ liệu/bảo mật/crash), **NÊN SỬA**, **GỢI Ý**. Mỗi finding: file:dòng, kịch bản lỗi cụ thể, cách sửa/kiểm tra.
5. **Gửi kết quả `REVIEW` trực tiếp cho tác giả VÀ manager** (không chỉ báo user). Subject nêu kết luận: `[REVIEW] <ID> <commit> — ĐẠT` hoặc `— CHƯA ĐẠT: n bug chặn`.
6. Khi có commit sửa thì duyệt lại phần đã sửa; không lặp lại finding đã được xử lý.
7. Không gộp, không push, không đổi nhánh của người khác; ngoài phạm vi quyền của vai reviewer thì hỏi manager/user.
