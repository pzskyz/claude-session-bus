# csbweb — web chỉ đọc cho claude-session-bus

Chạy: `BUS_ENV=<env> python3 web/csbweb.py [--port 8765]` (mặc định 127.0.0.1; Tailscale cần `CSB_WEB_ALLOW_REMOTE=1 --host <ip>`).
Mật khẩu web: `CSB_WEB_PASSWORD` hoặc file `~/.config/claude-session-bus/web.pass` (tự tạo 0600 lần đầu).
Trang: `/team` (watcher sống/chết + giờ tắt, LAST-ACTIVE), `/tasks`, `/task/<ID>` (dòng thời gian + SHA), `/search?q=` (SQLite FTS5), `/msg` (tin nguyên văn).
Chỉ đọc Redis (GET/HGETALL/SCAN/XRANGE/XINFO/ZRANGE); chỉ ghi SQLite cục bộ (`~/.local/share/claude-session-bus/web.sqlite`, chỉ là bản sao để tìm kiếm).
`--sync-only` xuất stream sang SQLite rồi thoát. Test: `tests/web_test.sh`.

Thêm (GĐ2-debt): `/log` (500 sự kiện mới nhất của `bus:log`, lọc người/sự kiện); `/team` liệt kê kênh theo dữ liệu thật.
Giới hạn chỉ mục SQLite: `CSB_WEB_KEEP_DAYS` (mặc định 90) và `CSB_WEB_MAX_MB` (mặc định 200, số thực); vượt thì xoá tin cũ nhất, dựng lại FTS, VACUUM.
`--prune` chạy xoay vòng thủ công. Chỉ xoá bản sao tìm kiếm; Redis không đổi. Chỉ mục bản cũ (contentless) tự được chuyển khi chạy lần đầu.

## Bảo mật và vận hành (WEB-FIX)
- **User Redis chỉ-đọc cho web (khuyến nghị):** tạo `ACL SETUSER web-ro on >MẬT_KHẨU +@read +xinfo -@dangerous ~bus:* ~boss:*`, rồi chạy web với `CSB_WEB_REDIS_USER=web-ro CSB_WEB_REDIS_PASS=…`. Không đặt thì web dùng tài khoản của đội (mã vẫn chỉ gọi lệnh đọc, nhưng Redis không ép buộc).
- **HTTP trên Tailscale:** mặc định chỉ 127.0.0.1. Bind ra ngoài cần `CSB_WEB_ALLOW_REMOTE=1` và chỉ dùng trong tailnet tin cậy (WireGuard mã hoá đường truyền, không có TLS đầu-cuối); muốn HTTPS thêm `--cert FILE --key FILE` (cookie tự có cờ `Secure`).
- Đăng nhập: sai ≥5 lần trong 5 phút ⇒ 429, khoá 30·2^(k-5) giây (tối đa 15 phút), toàn cục. `/logout` thu hồi mọi phiên (đổi khoá ký cookie; khởi động lại cũng mất phiên).
- Chỉ mục SQLite: thư mục 0700, file 0600 (kể cả -wal/-shm). Nội dung tin hiển thị cho mọi người đã đăng nhập: đừng dán bí mật vào tin bus.
- `--prune` chạy `VACUUM` trên file có thể đang được server dùng ⇒ dừng web trước khi chạy tay (sau mỗi lần đồng bộ server tự xoay vòng).
- Nợ còn lại: `sync_index` chạy trong yêu cầu và giữ khoá (lần đầu có thể chậm); chưa đồng bộ nền theo chu kỳ.

## Sổ việc (`/ledger`) — vận hành và giới hạn

- Dữ liệu: SQLite riêng `~/.local/share/claude-session-bus/ledger/ledger.sqlite` (thư mục 0700, file 0600), tách khỏi chỉ mục tìm kiếm. CLI: `claude-session-bus ledger list|get|set|update|answers|handled|import`.
- **Không mất dữ liệu giữa tiến trình:** mọi ghi (CLI `set/update`, web trả lời) chạy trong `BEGIN IMMEDIATE`, đọc–ghi một transaction; `update` chỉ gộp field được truyền, không đụng `answer`. `set`/`import` lại **giữ** `answer`, `answered_at`, `answer_handled` của mục cũ trừ khi dữ liệu mới truyền rõ các field đó.
- **Đầu ra CLI đã làm sạch** (manager đọc `ledger answers` mỗi vòng): giá trị một dòng bị đổi ký tự điều khiển/xuống dòng/Unicode đổi chiều thành khoảng trắng; câu trả lời nhiều dòng thụt từng dòng bằng `  | `; `get`/`list --json` thoát `\uXXXX` các ký tự mà `json` không tự thoát (C1, U+2028/9, bidi).
- **Quyền Redis của tiến trình web (giới hạn đã biết):** bus thật chưa có ACL (GĐ3, bước 3a), nên web và tiến trình con `send` dùng chung tài khoản của đội: **web có quyền ghi bus** dù mã web chỉ gọi lệnh đọc, và đường ghi duy nhất là tin `INFO` báo manager khi sếp trả lời. Chưa giảm được nếu chưa có user ACL; khi có thì dùng `CSB_WEB_REDIS_USER=web-ro` cho đọc và một user chỉ-XADD riêng cho `send`. Đến lúc đó, không bind ngoài localhost/tailnet.
- Chỉ mục tìm kiếm đồng bộ ở **luồng nền** (`CSB_WEB_SYNC_SEC`, mặc định 5 s); request chỉ đọc SQLite nên không còn chờ Redis.
- Test: `tests/ledger_test.sh` (không cần Redis; `LEDGER_PY=<file>` để chạy trên bản khác), `tests/web_test.sh` nhóm 9.

## Trang Đội và trang Việc (WEB-UI-V3)
- **Cập nhật thời gian thực:** `/team` tự gọi `/team.json` mỗi 5 giây (15 giây khi tab ẩn) bằng `/static/app.js` (JS tự viết, không CDN, không inline, không `innerHTML`; CSP `script-src 'self'; connect-src 'self'`). Đồng hồ "đã làm", giờ tương đối và màu tỉ lệ chạy từng giây ở client. Tắt JS: bảng vẫn dựng sẵn và `<noscript>` làm mới trang mỗi 15 giây. Cần **Python ≥ 3.12** (f-string lồng cùng loại dấu nháy).
- **Trạng thái SUY TỪ TIN, không tin `status set`:** việc K đang **mở** với phiên N khi N nhận `TASK` hoặc `REVIEW-REQ` có `task=K` trong 48 giờ gần nhất và: N **chưa** gửi `DONE`/`REVIEW`/`REVIEW-REQ` cho K sau đó; chưa có `INFO` chứa chữ `HUỶ K` (gửi tới hoặc từ N) — **luật đóng thủ công khi việc chuyển người**; hash `bus:task:K` chưa `status=done` (`claude-session-bus task done K`). Tin không có `task=K` không tạo việc; việc nhận quá 48 giờ coi là bỏ quên. Mốc bắt đầu = `ack_at` của việc, thiếu thì ACK của N, thiếu nữa thì lúc nhận. Ước = chữ "ước 40p / 2h / 1,5 giờ" trong ACK (ưu tiên) hoặc TASK.
- **Các cách ĐÓNG việc mở (BUS-WEB-OPEN-INFER-FIX, 17/11):** ngoài luật trên, việc K đóng khi (1) N **nhận** `DONE` có `task=K` (manager gộp xong); (2) N khai `idle` **sau** khi nhận (`bus:status.since` của trạng thái idle) — tin nhận trước mốc đó không còn là việc mở, và phiên idle từ lâu chỉ liệt kê tin nhận trong 30 phút gần nhất (`IDLE_PENDING_SEC`); (3) với `REVIEW-REQ`: N gửi bất kỳ `REVIEW`/`INFO`/`ANSWER` cùng `task=K`, hoặc **ai đó** gửi `DONE` cùng `task=K` sau đó; (4) N gửi `INFO` cùng `task=K` có tiêu đề chứa "xong/hoàn tất/hoàn thành/đã gộp/PASS/ĐẠT/DONE" (đóng cả `TASK`). (5) **việc bị thay thế:** `TASK K` đóng khi sau đó phiên ACK/STATUS cho task khác và không còn tin nào (gửi hay nhận) mang `task=K` từ đó; (6) mốc hết hạn 6 giờ (`OPEN_HORIZON_SEC`, trước là 48 giờ); (7) việc đang khai (`status set busy -k K`) luôn hiện và đứng đầu, không bị các luật đóng ở trên loại. Giới hạn nói thẳng: đây là suy đoán theo thói quen của đội; việc thật sự đã xong nhưng không có tin nào mang `task=K` thì hết hạn sau 6 giờ.
- **Cờ:** tự khai `idle` mà có việc mở ⇒ nhãn "đang làm (suy từ tin)" + cờ "khai sai: idle"; tự khai `busy` quá 30 phút mà không có việc mở ⇒ "khai busy không có việc". Ô ước tô xanh <1,5×, vàng ≥1,5×, đỏ ≥2×; cột "Tin cuối" tô vàng >15 phút, đỏ >20 phút (luật STATUS ≤15 phút). "Trễ" = tỉ lệ ≥2× hoặc tin cuối >20 phút khi đang làm; số này hiện trên tiêu đề tab, cùng số câu chờ sếp.
- **`/tasks`:** bấm tiêu đề cột để sắp xếp (trễ nhất, mới cập nhật, bắt đầu, đã làm, tỉ lệ, người nhận, trạng thái; tăng/giảm); lọc theo trạng thái (đang mở/đang làm/chờ review/kẹt/xong/trễ >1,5×/>2×), người nhận, người giao, kênh, thời gian, chữ trong mã/tiêu đề. Mặc định: việc đang mở, trễ nhất trước. Trạng thái nằm trên URL (form GET, chạy cả khi tắt JS); có JS thì lọc tức thì không tải lại. Tham số ngoài allowlist bị bỏ về mặc định; chữ tự do cắt 80 ký tự và được escape.

## Sao lưu chỉ mục (WAL)
`web.sqlite` chạy chế độ WAL (kèm `web.sqlite-wal`, `-shm`, `.lock`). **Không sao chép thô** tệp khi dịch vụ đang chạy: bản sao có thể "malformed" (đã gặp 17/11). Dùng API sao lưu: `python3 -c "import sqlite3;s=sqlite3.connect('file:web.sqlite?mode=ro',uri=True);s.backup(sqlite3.connect('copy.sqlite'))"`. Hai dịch vụ web (local + tailscale) phải chạy cùng một máy; chỉ một tiến trình đồng bộ mỗi lượt (flock `web.sqlite.lock`).

## Điểm worker (web/score.py, WORKER-SCORE)

Chỉ đọc bảng `msg` của chỉ mục; không ghi gì. Kiểm: `python3 tests/score_test.py`; xem bảng: `python3 web/score.py <web.sqlite> <số_ngày>`.

Đếm (cửa sổ N ngày):
- **nhận**: TASK đầu tiên gửi cho worker, mỗi mã việc một lần.
- **ACK**: có ACK của worker sau TASK. Trễ ACK chỉ tính khi ≤ 120 phút; ACK ≤ 3 phút ghi riêng.
- **xong**: có DONE (từ worker hoặc manager) hoặc REVIEW ĐẠT gửi cho worker.
- **gộp**: DONE của manager có chữ "gộp".
- **thu hồi**: INFO có THU HỒI / HUỶ gắn đúng mã việc (không phân biệt hoa thường).
- **bị nhắc**: INFO/ALERT gửi tới worker có NHẮC / chưa ACK / thu hồi.
- Chỉ tính vai `worker` theo /team.json (reviewer và manager bị loại).

Điểm 0–100, trọng số: chất lượng 35 (ĐẠT=1, CÓ ĐIỀU KIỆN=0,6, KHÔNG ĐẠT=0, lấy review đầu tiên); đúng hạn 25 (thời gian thật ACK→DONE/REVIEW-REQ đầu, so với ước trong TASK: ≤1⇒1, ≤1,5⇒0,6, ≤2⇒0,3, hơn⇒0); kỷ luật 20 (tỉ lệ ACK ≤3 phút, trừ 0,05 cho mỗi lần bị nhắc, tối đa 0,5); sản lượng 20 (xong / trung vị đội × 0,5, tối đa 1).
Thiếu dữ liệu thành phần nào thì bỏ và chia lại trọng số; bảng liệt kê "thiếu". Hiện chỉ khoảng 15% TASK có ước, nên đúng hạn thường thiếu. Chưa tính: nhịp STATUS mỗi 15 phút (chưa có).
Hạng: A ≥ 85, B ≥ 70, C ≥ 55, D dưới 55.

Nợ WORKER-SCORE-TEAM-CARD: thẻ điểm trên /team đã bỏ khỏi bản triển khai (18a đỏ 12–13 yêu cầu /team trả 000 khi thẻ bật, nguyên nhân chưa rõ). Giả thuyết cần kiểm: thẻ có gọi Redis/subprocess không timeout hoặc chiếm lock của handler đơn luồng khi 18a gửi song song; DB nhanh không có nghĩa handler nhanh. Làm lại sau khi đo được thời gian từng bước trong handler /team.

Ghi chú bảo mật `score note`: kiểm vai manager trong `cmd_score` (scripts/claude-session-bus) dựa trên `bus:members` và hồ sơ phiên. Đây là kiểm tra theo quy ước của bus cục bộ, KHÔNG phải ranh giới bảo mật: ai đặt được `CSB_NAME` của manager đều qua được. Chấp nhận với bus cục bộ; không dùng làm kiểm soát quyền cho dữ liệu nhạy cảm.

## Quota tuần (`/quota`, QUOTA-CARD)

- Nguồn: `~/.claude/quota/history.log` do statusline ghi (ghi đè bằng `CSB_WEB_QUOTA_LOG`). Dòng `tuần None%` hoặc sai dạng bị bỏ. Số là quota tuần của **tài khoản Claude trên máy chạy web**, không gồm worker dùng tài khoản khác.
- Header mọi trang đã đăng nhập: "Quota tuần N% (HH:MM)" (đo khác ngày thì `dd/mm HH:MM`), xanh < 60%, vàng ≥ 60%, đỏ ≥ 85%; dẫn tới `/quota`. Đọc 64 KB cuối file (không có số thì 1 MB), cache 60 s, không Redis, không subprocess (không thêm việc nặng vào `/team`, xem nợ WORKER-SCORE-TEAM-CARD). File thiếu/hỏng ⇒ "Quota tuần —", trang vẫn 200. Trang đăng nhập không hiện mục này.
- `/quota`: số hiện tại; reset gần nhất (số giảm **hơn 20 điểm** so với lần đo trước) và reset kế tiếp ước = gần nhất + 7 ngày; bảng 14 ngày (số cuối ngày, tăng so với ngày có số trước; ngày có reset = phần tăng trước + sau reset, ghi chú giờ reset). Chỉ đọc từ 00:00 ngày trước cửa sổ tới cuối file: điểm bắt đầu tìm bằng chia đôi theo giờ (giờ trong file không giảm), trần 16 MB; cache 5 phút. Đo 21/11: 6 MB cuối chỉ phủ ~9,3 ngày nên không dùng đuôi cố định 6 MB; lượt dựng ~0,2 s, đọc ~9 MB, RSS ~11 MB (đọc theo dòng, nén dòng lặp).
- Test: `python3 tests/quota_test.py` (không cần Redis), `tests/web_test.sh` nhóm 22.
