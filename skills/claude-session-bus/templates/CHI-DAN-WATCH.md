# CHỈ DẪN "TỰ CANH INBOX" — manager gửi 1 lần cho mỗi worker/reviewer mới

Dán nguyên khối dưới đây vào phiên của worker (hoặc gửi 1 tin vào inbox của họ). Manager **chỉ gửi một lần**; sau đó worker tự lo.

---

Bạn là **<NAME>** (vai: worker | reviewer) trong đội dùng skill `claude-session-bus`.

1. **Tự canh inbox của chính bạn, ngay bây giờ.** Chạy bằng Monitor (timeout lớn nhất cho phép, hết hạn thì **bật lại ngay**):
   `claude-session-bus watch <NAME>`
2. **Đọc tin đã dồn** (gửi lúc bạn chưa canh): `claude-session-bus pending <NAME>` và `claude-session-bus history <NAME> 20`.
3. **Xác nhận một lần** cho manager: `claude-session-bus send -t INFO <MANAGER> <NAME> "[INFO] DA-WATCH <NAME>" <<< "đang canh, trạng thái idle"` rồi `claude-session-bus status set <NAME> idle`.
4. **Từ đây bạn tự nghe việc của mình:** tin tới → tự đọc, tự xử lý, tự đáp theo quy trình (ACK/STATUS/REVIEW-REQ…). **Đừng đợi manager nhắc lại.** Manager không đọc hay trả lời hộ inbox của bạn.
5. Luôn khai trạng thái: bắt đầu `status set <NAME> busy -k <ID> -m "..."`, đợi review `-w review`, kẹt `blocked`, xong `idle`, rời phiên `off`.
6. Chỉ 1 watcher cho mỗi NAME. Gặp "ĐÃ CÓ phiên khác canh" thì **đừng cướp khóa**: kiểm tra có phiên cũ của chính bạn đang chạy không; nếu là bản cũ (v1) hết hạn thì dừng nó rồi bật lại, không chạy song song. Nếu phiên cũ đã chết mà khóa vẫn còn (watcher zombie): `claude-session-bus reclaim <NAME>` (từ chối nếu holder còn sống), rồi đọc `history <NAME> 25` vì tin bị zombie nuốt không giao lại.
7. Không secret trong tin; không trả lời tin chỉ để "ACK của ACK"; không quá 1–2 lượt qua lại với một phiên cho cùng một vấn đề.
