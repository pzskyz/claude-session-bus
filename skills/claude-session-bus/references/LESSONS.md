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
- `rc` bọc `docker exec -i` nên NUỐT stdin: gọi `rc` trong thân vòng `while read ... done < <(...)` làm vòng chạy đúng 1 vòng. Đọc danh sách vào mảng trước rồi `for`, và thêm `</dev/null` cho `rc`. Chạy `tests/e2e.sh` nền cũng phải `< /dev/null` (nếu không, `send` không có here-string sẽ treo chờ stdin).
- Lỗi bash đã gặp khi viết client/test: biến đặt trong vế pipeline chạy ở subshell (mất giá trị); `grep -q` kết hợp `pipefail` làm pipeline báo sai (SIGPIPE). Gán kết quả vào biến trước khi kiểm.

## 7. Tách thực thể khi thêm hậu tố channel
**Chuyện gì:** skill để "repo hiện tại" làm mặc định và tự gắn `@channel` cho phiên mới. Một worker đang làm việc dưới tên trơn gọi lại skill ở phiên mới → thành thực thể thứ hai (`worker@repo`): hai inbox, hai hồ sơ; tin gửi cho tên trơn không tới phiên mới; worker từ chối trách nhiệm ("tôi là biến thể @repo"); manager (tên trơn) thành offline đối với worker `@repo`.
**Rút ra:** khi đã có roster tên trơn, **nối tiếp đúng tên cũ là mặc định**; `@channel` chỉ cho người mới ở repo khác và phải hỏi "cùng người hay người mới?". Ràng buộc đặt ở client (`profile save` exit 4/5, `team` cảnh báo trùng gốc), không chỉ trông vào Claude làm đúng chỉ dẫn. Khi thiết kế mặc định cho tính năng mới, kiểm tra nó có phá dữ liệu/định danh đang chạy không.

## 8. Phiên tự nhận persona thay vì hỏi
**Chuyện gì:** nhiều phiên trong cùng một repo mở đầu `/claude-session-bus` bằng "Chào sếp, tôi là <persona>", bỏ qua câu hỏi chốt danh tính. Nguồn persona: tài liệu repo/memory/ngữ cảnh phiên cũ được nạp sẵn, mạnh hơn một đoạn cấm trong SKILL.md.
**Rút ra:** đưa nhắc nhở vào **output của lệnh** ngay tại điểm quyết định (`doctor` in "NHẮC…", `profile suggest` in `ACTION_REQUIRED=`), không chỉ trong SKILL.md. Phiên đã ở sẵn trong một persona vẫn có thể lờ đi: người dùng cần đóng phiên và mở phiên mới sạch khi gặp.

## 9. Luật báo cáo phải do công cụ nhắc, không chỉ ghi trong văn bản
**Chuyện gì:** worker làm xong không báo, manager phải đi hỏi từng người; luật "ACK ≤3p, STATUS ≤15p" viết trong tài liệu nhưng không ai nhớ.
**Rút ra:** đưa luật vào client: `send` ghi mốc báo cáo (`report_at`, `ack_at`), `watch` tự in `NHẮC [luật báo cáo]` cho người canh khi quá hạn, `overdue` cho manager liệt kê người chưa ACK/im lặng/rảnh lâu, `send -t REVIEW-REQ` cảnh báo khi thiếu SHA. Ngưỡng đặt bằng biến môi trường.

## 10. Watcher zombie giữ khóa và nuốt tin
**Chuyện gì:** phiên của một worker chết (đóng/crash) nhưng tiến trình `watch` do Monitor sinh ra bị mồ côi (cha thành `systemd --user`, stdout là file Monitor đã xóa) và vẫn `EXPIRE` khóa `bus:watch:NAME` mỗi vòng. Hệ quả kép: (1) phiên mới đồng tên bị từ chối vì khóa không bao giờ hết (chỉ còn cách đổi tên, vd `dpbb2`); (2) mọi TASK/ALERT gửi cho NAME bị zombie đọc, in vào file đã xóa rồi XACK ⇒ `pending 0`, "đã đọc" nhưng không ai thấy; manager thấy "idle 88m không ack". Đo được bằng `ps -o ppid`, `ls -l /proc/<pid>/fd/1 → (deleted)`.
**Rút ra:** khóa phải gắn với sự sống của tiến trình/phiên, không chỉ TTL tự làm mới. Client (v2.6): watcher tự thoát khi mồ côi và trả khóa; không đọc/ACK tin khi đã mất khóa (tin ở lại hàng treo); nhả khóa chỉ khi còn là của mình; `who` hiện phán quyết holder; `reclaim` tự lấy khi chết/mồ côi, từ chối khi sống, `--force` mới cướp (và watcher cũ tự thoát). `doctor` cảnh báo zombie. Lưu ý: tin đã bị zombie nuốt không giao lại, phải đọc `history`.

- **06/11 — gửi nhầm zombie:** `coco` (watcher `detached`, không còn phiên Claude) đứng cạnh `co-co-manager` (live); worker gửi `coco` vẫn báo "sent" nhưng không ai đọc. Từ v2.7: `sessions` gắn cờ ZOMBIE, WELCOME ghi tên manager live, luật 1 manager/project. Gửi manager bằng tên trong WELCOME.
- **06/11 — vào phòng chưa thông luồng:** tao-thao/baby3 vào mà không ai biết (vai `?`, sai hồ sơ). Từ v2.7: bắt tay HELLO→WELCOME→JOINED; chưa `ready` thì không được giao TASK.
