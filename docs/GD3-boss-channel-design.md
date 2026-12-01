# GĐ3 — Kênh sếp → manager/phiên có xác thực (thiết kế v3.4, chưa code)

Trạng thái: đề xuất, chờ reviewer duyệt (sếp đã chốt Q11 và q15). **v3.4** (17/11) sửa C1–C4 + 3 NIT của batman (vòng 4): `sid` = id BỀN của phiên Claude (4.1), mục 3 bỏ "WYSIWYS" như biện pháp giảm, bỏ "trường lạ ⇒ từ chối" (Chrome thêm khoá), bản sao sang luồng riêng `boss:in:<manager>:cc` (4.7a), `BS` theo thiết bị của sếp. **v3.3** (17/11) sửa 5 mục BẮT BUỘC B1–B5 và NIT N1–N5 của batman-reviewer vòng 3 (xem 4.1, 4.4a, 4.7a, 4.8a, 4.8b — nơi nào mâu thuẫn với các mục đó thì mục mới thắng). **v3.2** (17/11): thêm 4.2b (P1 aclfile bền + 0600, P2 `doctor` kiểm mọi user — sonnet-2) và **4.7 hội thoại sếp ↔ phiên (q15=a)**; chữ ký đổi sang **passkey/WebAuthn** theo Q11 (4.8, thay WebCrypto trong 4.6); mục 7–8 cập nhật. **v3.1** sửa theo vòng 2 của batman-reviewer (S1, N6, N7, N8) và sonnet-5.5-worker-2 (M1): khoá ID bus chuyển sang `boss:id`, thứ tự cứng khi khoá user `default`, `doctor` báo bus mở, chặn `FUNCTION/SCRIPT FLUSH`. v1 = `224f98f`; v3 sửa theo review v2 của batman-reviewer (C1–C4, N1–N5) và sonnet-5.5-worker-2 (N1–N5), xem `review/newproj/BUS-UPGRADE-GD3-DESIGN-REVIEW.md` và mục GĐ3 của `BUS-UPGRADE-REVIEW.md`; v2 sửa theo phản biện của sonnet-5.5-worker-2 (lỗ G1–G4 và các điểm kèm theo, xem `review/newproj/BUS-UPGRADE-REVIEW.md`, mục GĐ3). Mỗi chỗ nêu rõ **đã chạy thật** hay **chỉ suy luận**.

## 1. Vấn đề
Cả đội dùng chung một mật khẩu Redis (`~/.config/claude-session-bus/env`), mọi phiên cùng tài khoản OS đọc được. Ai có mật khẩu đều `XADD` được tin mang `from=<sếp>`; manager không phân biệt được tin thật. Claude Code luôn coi tin qua bus là **dữ liệu**, điều này đúng và phải giữ.

## 2. Mục tiêu / không mục tiêu
- Mục tiêu: sếp gửi chỉ đạo thường (giao/đổi task, trả lời câu hỏi/chọn phương án, nhắn INFO) từ web; manager kiểm được "do khoá của sếp ký, nguyên vẹn, còn hạn, chưa phát lại, đúng bus, đúng người nhận".
- Không mục tiêu: việc khó đảo ngược (push, deploy, xoá dữ liệu, kill tiến trình, đổi chính sách bảo mật) **luôn xác nhận trong phiên Claude Code**, kể cả khi chữ ký đúng. Chữ ký chứng minh nguồn gốc nội dung, không phải sự đồng ý cho việc nguy hiểm.

## 3. Mô hình đe doạ
| Kẻ tấn công | Làm được gì hôm nay | Chặn bằng |
|---|---|---|
| Phiên có mật khẩu Redis nhưng **không ghi được file đội** | ký tên sếp/manager | chữ ký ed25519 (khoá riêng ngoài máy) + luồng ACL |
| Kẻ **ghi được file đội** (cùng tài khoản OS: sửa pubkey, sửa `watch`, đọc/ghi file trạng thái) | thay neo tin cậy, giả nhãn | **KHÔNG chặn được bằng mã chạy trên máy này.** Chỉ giảm bằng vân tay khoá + xác nhận đổi khoá trong phiên + (nếu muốn chặn thật) bộ kiểm ở container/tài khoản khác. Phải ghi rõ giới hạn này (G1). |
| Phát lại / sửa tin | chèn lại lệnh cũ | khối ký đủ trường, hạn dùng, mốc cao nhất cục bộ |
| Thiết bị sếp bị chiếm | ký thay sếp | ngoài phạm vi; giảm bằng giới hạn loại việc (mục 2) |
| Prompt injection trong thân tin | dẫn Claude làm sai ý sếp | tin vẫn là dữ liệu; việc khó đảo ngược cần xác nhận trong phiên |
| Dịch vụ web bị chiếm / XSS (gọi được `sign()` của khoá không trích xuất) | ký được chỉ đạo hợp lệ thuộc loại cho phép | **Passkey chống ký ÂM THẦM (cần chạm + UV mỗi lần) nhưng KHÔNG chống ký thứ sếp chưa thấy; "WYSIWYS" chỉ do trang web hiển thị nên trang bị chiếm nói dối được (không tin).** Giảm bằng: CSP chặt cho trang ký, credential ký RIÊNG (4.8b), mã khối đối chiếu 6 hex ở trang + nhãn watcher, giới hạn loại việc ở mục 2 là lớp chặn chính |
| Worker đọc luồng `boss:in:*` | đọc chỉ đạo sếp (bản rõ) | **Chấp nhận và ghi rõ**: `team` có `%R~boss:*` nên mọi phiên đội đọc được; thân tin chỉ đạo không được chứa bí mật/riêng tư; web cảnh báo trên form ký |
| Phiên chiếm tên `manager` (reclaim zombie) | đọc và "hành động" theo tin ký đúng | cùng lớp G1: chữ ký không chứng minh người nhận. Ghi nhận, không giải trong GĐ3 |
Không có bí mật nào giữ được trước worker cùng tài khoản (tệp đầu ra Monitor đọc được), nên không dùng "mã bí mật in ra mỗi lần khởi động".

## 4. Thiết kế

### 4.1 Khối ký — chuỗi dòng cố định (không dùng JSON)
Ký đúng các byte sau (UTF-8, mỗi trường một dòng `key=value`, kết thúc bằng `\n`, giá trị tự do mã hoá base64url không đệm để không có xuống dòng):
```
csb-boss-v2
bus=<định danh bus: giá trị khoá boss:id, chỉ admin ghi>
kid=<id khoá ký (credential ký riêng, 4.8b)>
kind=<ask|directive>
to=<phiên nhận; directive: manager>
sid=<id BỀN của phiên nhận (4.1a); bắt buộc với ask, rỗng với directive>
type=<ask: QUESTION | directive: TASK|ANSWER|INFO>
task=<ID hoặc rỗng>
reply_to=<msg-id hoặc rỗng>
subj_b64=<base64url(subj)>
body_sha256=<hex>
nonce=<16 byte hex>
iat=<unix>
exp=<unix>
```
**Khối chuẩn DUY NHẤT (N1):** tiền tố `csb-boss-v2`; bộ kiểm **từ chối `csb-boss-v1` và mọi phiên bản lạ**; thiếu `kind` ⇒ từ chối (không mặc định "directive"); cặp hợp lệ chỉ `ask⇄QUESTION` và `directive⇄TASK|ANSWER|INFO`. **`sid` (N2, C1):** `ask` buộc vào phiên cụ thể bằng **id bền** (4.1a), không phải PID. Lý do: JSON "khoá sắp xếp" không bảo đảm byte giống nhau giữa trình duyệt và bash/openssl (thoát Unicode, số, khoảng trắng); chuỗi dòng cố định thì có. **`reply_to` và `bus` nằm trong khối ký** (G3): chặn ghép một ANSWER hợp lệ vào câu hỏi khác, và chặn dùng tin ký cho bus thử ở bus thật trong cửa sổ hạn dùng.

#### 4.1a `sid` là id BỀN, không phải PID (C1)
`spid` của client (`session_pid $$`) là PID tiến trình Claude, **đổi mỗi lần Claude khởi động lại** — buộc `ask` 24 giờ vào nó thì phiên offline bật lại bị từ chối oan, đúng tình huống `ask` hạn dài sinh ra để phục vụ. **Chọn (a):** `sid = SHA-256("csb-sid-v1:" ‖ session_id)` cắt 16 hex, với `session_id` là id phiên Claude Code bền qua khởi động lại (`CLAUDE_CODE_SESSION_ID`, cùng nguồn với `.claude/bus-session/<session_id>` mà `profile` đã dùng). Client ghi `bus:sess:<tên>` = `sid` (**không TTL**, khác `bus:wmeta` hết hạn 90 giây — web phải đọc được khi phiên offline) khi `profile save`/khởi động `watch`; web đọc khi ký `ask`; watcher so với `sid` của chính nó. Phiên khác `reclaim` cùng tên có `session_id` khác ⇒ `sid` khác ⇒ **từ chối "câu hỏi dành cho phiên khác"**; cùng phiên khởi động lại ⇒ `sid` giữ nguyên ⇒ nhận được. Giới hạn nói thẳng: `bus:sess:*` nằm trong `bus:*` nên phiên có mật khẩu `team` ghi đè được (kẻ chiếm tên cũng tự đặt `sid` của nó) — cùng lớp "chiếm tên" của mục 3, không giải trong GĐ3. Phiên không có `session_id` (client cũ) ⇒ không có `bus:sess` ⇒ web **không ký `ask`** cho tên đó và hiển thị "phiên này chưa hỗ trợ hỏi — nhắn qua manager". (Phương án (b) "ask mất khi khởi động lại" không chọn.)

### 4.2 Luồng Redis ngoài tiền tố `bus:` và ACL (G2)
Luồng sếp: `boss:in:<manager>` (**không** bắt đầu bằng `bus:`). Lý do (đã chạy thật trên Redis 7.4.12, máy này): mẫu `~bus:*` của user đội đã phủ `bus:boss:*`, glob Redis không có phủ định, nên ACL của v1 không chặn được `XADD`. Cấu hình đề xuất và kết quả đã đo:
```
ACL SETUSER team on >… ~bus:* %R~boss:* +@all -@dangerous -function -script|flush
ACL SETUSER boss-writer on >… ~boss:in:* +xadd
```
- `boss-writer` `XADD boss:in:m` → thành công; `GET` → NOPERM; `XADD bus:x` → NOPERM. ✔ đã chạy
- `team` `XADD boss:in:m` / `DEL boss:in:m` / `XGROUP CREATE boss:in:m` → NOPERM; `XREAD` → đọc được; `XADD bus:x` → thành công. ✔ đã chạy
- `XREADGROUP` cần tạo group (ghi vào key) nên **không dùng**; watcher đọc luồng sếp bằng `XREAD` + con trỏ (id đã xử lý) lưu cục bộ. ✔ đã chạy (XGROUP bị NOPERM, XREADGROUP báo NOGROUP).
- Redis ≥ 7.0 cho selector `%R`: bus thật là 7.4.12 (✔ đã đọc, chỉ đọc). Bus thật bật `appendonly yes` + `save` (✔ đã đọc), nên luồng/khoá không mất khi khởi động lại; vẫn dựa vào mốc cục bộ (4.4) cho trường hợp FLUSH/dựng lại.
- Luồng có `MAXLEN ~ 1000`. Tin không đạt **không in từng tin**: đếm và rút gọn thành một dòng tổng hợp (chống rác/khuếch đại).
- Mật khẩu `boss-writer` chỉ ở dịch vụ web (container/tài khoản OS riêng), không ở env đội. Không có lớp này thì lớp 1 vẫn đứng, chỉ mất lớp chống ghi rác.

#### 4.2a Chuyển đội sang user ACL và quay lui (C2, N3 — **đã đo thật**)
Mẫu `ACL SETUSER team …` vô nghĩa nếu user `default` còn bật với mật khẩu cũ: mọi client hiện là `default` toàn quyền và tự `XADD boss:in:*` được. Thiết kế bắt buộc cả bốn việc:
1. **Client:** `claude-session-bus` đọc `BUS_USER` (tuỳ chọn) từ env và gọi `redis-cli --user "$BUS_USER" -a …` ở cả nhánh `docker exec` lẫn `-h/-p` (đã làm, `rc()`; không đặt `BUS_USER` = hành vi cũ). Dịch vụ web đã có `CSB_WEB_REDIS_USER/PASS`.
2. **User `admin` riêng, giữ ngoài env đội** (`~*  &*  +@all`): đường quay lui và quản trị. Tạo và kiểm đăng nhập được **trước khi** tắt `default`.
3. **Khoá `default` — THỨ TỰ CỨNG (S1 batman, đã chạy thật):** `redis-server --aclfile F` với **F rỗng hoặc thiếu dòng `default`** ⇒ `default` là `on nopass ~* +@all`: `ping` không mật khẩu trả `PONG` và `ACL LIST` hiện `user default on nopass` — **bus mở hoàn toàn** (đo thật; bản đầu của `tests/acl_test.sh` của chính tôi đã rơi đúng vào bẫy này mà không biết, nên các ca "mật khẩu cũ bị từ chối" từng đúng một cách rỗng). Khi có `aclfile`, **file thắng cờ `--requirepass`**. Quy trình bắt buộc, từng bước phải đạt mới sang bước sau:
   1. Bus hiện chạy `--requirepass` và **chưa có `aclfile`** (nên `ACL SAVE` chưa dùng được). Tạo file ACL trước, **có dòng `default` mang mật khẩu hiện tại** (`user default on >… ~* &* +@all`) cùng `admin`/`team`/`boss-writer`/`web-ro`; khởi động lại với `--aclfile` đó (bỏ `--requirepass`). Ngay sau restart: `ping` không mật khẩu **phải** bị từ chối — nếu `PONG` thì dừng, sửa file.
   2. Tạo `admin` và **đăng nhập thử bằng `admin`** trước khi động vào `default`.
   3. `ACL SETUSER default off`. Từ lúc này mọi lệnh phải dùng `admin` (đã đo: `ACL SAVE` bằng kết nối chưa xác thực sau khi tắt `default` bị `NOAUTH` ⇒ **không lưu**, restart sẽ mất cấu hình).
   4. `ACL SAVE` bằng `admin`, rồi **đọc lại `ACL LIST` bằng `admin`** và kiểm có `user default off` và `user admin on`.
   5. Chỉ sau đó mới restart; sau restart `ping` không mật khẩu phải bị từ chối.
   - **`doctor` kiểm thay con người (đã code, `rc_anon`):** `claude-session-bus doctor` thử `PING` không mật khẩu; trả `PONG` ⇒ in `CẢNH BÁO NGHIÊM TRỌNG: bus trả PONG KHÔNG cần mật khẩu…` và thoát khác 0. Test: `tests/acl_test.sh` ca 7a–7h (aclfile rỗng ⇒ mở; doctor báo; quy trình đúng ⇒ đóng; doctor hết báo).
4. **Quay lui:** `admin` chạy `ACL SETUSER default on` ⇒ mật khẩu cũ dùng lại được (đo thật, 4a/4b). Nếu mất cả `admin`: dừng container, sửa `aclfile`, khởi động lại (cần quyền host).
- **Tác động lên phiên đang chạy (đo thật):** watcher đã chạy giữ mật khẩu `default` cũ nên sau khi tắt `default` **không tự thoát**, chỉ in lặp `AUTH failed`; phải khởi động lại watcher với env mới (`BUS_USER=team`). Vì vậy cần một cửa sổ chuyển đổi: phát env mới → từng phiên restart watcher → rồi mới tắt `default`; nghe manager `overdue` để thấy ai còn watcher chết.
- **Đo tương thích `-@dangerous` (đã chạy):** toàn bộ `tests/run.sh` (73 ca, gồm `doctor`, `send`, `history` EVAL/Lua, `team`, `overdue`, `watch` XREADGROUP/XACK/SET NX) **xanh 73/73 khi chạy dưới user `team`** (`CSB_TEST_ACL=1`); `tests/acl_test.sh` 21/21 (kể cả `FLUSHALL`, `KEYS` → NOPERM). Chưa đo: lệnh quản trị hiếm (`reclaim`, `sessions kill/gc`) dưới `team` — thêm vào điều kiện hoàn thành 3a.
- Test web/CLI luôn thêm một lượt chạy dưới đúng user (`team` cho CLI, `web-ro` cho web) thay vì `default`.

#### 4.2b aclfile bền và `doctor` kiểm mọi user (P1, P2 — sonnet-2; **đã đo thật trên Redis 7.4**)
- **P1 — file ACL chứa mật khẩu.** Đo: `ACL SAVE` ghi file **mode 0600** (kể cả khi file cũ 0644) và chỉ ghi **băm SHA-256** (`#<hex>`), không ghi mật khẩu rõ (`acl_test.sh` 8a–8b); nhưng file **ngoài volume bền** thì dựng lại container làm mất file: `--aclfile` trỏ file **không tồn tại** ⇒ Redis **từ chối khởi động** (an toàn, 8g), còn file **rỗng hoặc do wrapper tạo lại** ⇒ `default on nopass` (bus mở, 7a). Quy tắc: (1) `aclfile` nằm trên **volume bền** cùng chỗ với dữ liệu AOF; (2) bản gốc của `aclfile` do `admin` quản, sao lưu offline kèm quyền 0600 và **không đưa vào env đội/repo**; (3) **không** để entrypoint/wrapper tự tạo file rỗng khi thiếu (thà không khởi động còn hơn mở bus); (4) sau mỗi lần dựng lại chạy `doctor`.
- **P2 — `doctor` kiểm mọi user, không chỉ `default`.** User `team` **không có quyền `ACL LIST`** (đo: NOPERM, 8c) nên `doctor` không dựa vào nó: với các tên đã biết (`default admin team boss-writer web-ro` + `BUS_USER`) nó `AUTH` bằng **mật khẩu ngẫu nhiên**; `PONG` ⇒ user đó `nopass` ⇒ `CẢNH BÁO NGHIÊM TRỌNG` + thoát khác 0 (đã code; `acl_test.sh` 8d–8f: dưới user `team` bắt được `web-ro` nopass, không báo nhầm user có mật khẩu, tắt user ⇒ hết cảnh báo). **Giới hạn:** user tên lạ (không trong danh sách) không bị dò — `admin` chạy `ACL LIST` định kỳ là cách đầy đủ; ghi vào sổ vận hành.

### 4.3 Neo tin cậy và vân tay (G1)
- Khoá công khai ghim ở `.claude/boss-pubkey.pem`. Mọi nhãn xác thực **in kèm `fp=<8 ký tự đầu SHA-256 pubkey>` và `kid`**; web của sếp hiển thị cùng vân tay để sếp đối chiếu khi việc quan trọng; manager in vân tay ở dòng khởi động. Đổi pubkey ⇒ vân tay đổi ⇒ lộ.
- Thêm/đổi/thu hồi khoá **chỉ qua xác nhận của sếp trong phiên Claude Code** (không qua chính kênh này, không qua tin đã ký), ghi `bus:log` (kid, fp, ai xác nhận).
- Nói thẳng: lớp 1 chống phiên **không ghi được** file đội; **không** chống kẻ ghi được file (sửa pubkey hoặc `watch`). Muốn chống thật: bộ kiểm chạy ở tài khoản/container đội không ghi được, hoặc xác nhận vân tay thủ công. Nếu sếp chấp nhận giới hạn, phải ghi quyết định đó.

- **Mức giữa, rẻ (N1 batman):** cài `claude-session-bus`, bộ kiểm và `boss-pubkey.pem` ở đường dẫn **sở hữu root** (`sudo install -m 0755/0644`); sửa đổi cần `sudo` của sếp nên worker cùng tài khoản không ghi được. Giới hạn: kẻ có root/sudo vẫn thắng; watcher đang chạy vẫn dùng bản đã nạp; cần OpenSSL ≥ 3.0 (`pkeyutl -rawin` ed25519, đã kiểm: sai 1 byte ⇒ rc=1) — kiểm trên từng máy demo.
- **File nonce/mốc cục bộ cùng tài khoản OS (N5 sonnet) không chống được kẻ ghi được file**: kẻ đó xoá nonce rồi phát lại tin ký còn hạn (≤10 phút). Đó là lớp G1 đã nêu, không phải lỗ mới.
- **ID bus nằm ở `boss:id`, không phải `bus:id` (N4/N6 batman, M1 sonnet — đã đo):** `team` có `~bus:*` nên **ghi/xoá được mọi khoá `bus:*`** (`SET bus:id evil` ⇒ OK): worker đổi ID làm mọi chỉ đạo ký sau đó bị bộ kiểm từ chối (DoS) hoặc ép "bus mới". Vì vậy `bus=<…>` lấy từ khoá **`boss:id`**: `team` chỉ có `%R~boss:*` ⇒ **đọc được, `SET`/`DEL` ⇒ NOPERM** (đo: `tests/acl_test.sh` 6a–6c), chỉ `admin` ghi. `boss:id` **chưa có** trên bus thật: 3a tạo một lần (`SET boss:id <ngẫu nhiên> NX` bằng `admin`, sếp duyệt). FLUSH/dựng lại bus ⇒ ID mới ⇒ mọi tin ký trước vô hiệu (đúng ý); việc "rebind" (cập nhật ID ở web và bộ kiểm) là việc của `admin`, không phải của đội.
- **`FUNCTION`/`SCRIPT FLUSH` (N7 batman — đã đo):** `-function -script|flush` trong ACL của `team`: `FUNCTION FLUSH/LIST` và `SCRIPT FLUSH` ⇒ NOPERM, còn `EVAL`, `SCRIPT LOAD`, `EVALSHA` mà client dùng **vẫn chạy** (6e–6h).

### 4.4 Chống phát lại, hạn dùng, đồng hồ (kèm G4)
Bộ kiểm (trong `watch` của manager) từ chối nếu một trong các điều sau sai, và nêu **lý do cụ thể**:
1. `kid` có trong danh sách khoá tin cậy và **chưa thu hồi**. **Thu hồi = từ chối mọi tin của khoá đó** (hạn dùng ≤10 phút nên không cần miễn cho tin cũ); không tính theo `iat` vì khoá bị lộ tự khai `iat` lùi (G4). Danh sách khoá **đọc lại mỗi tin** (hoặc theo mtime), không nạp một lần lúc khởi động.
2. Chữ ký đúng trên khối dựng lại từ chính các trường nhận được. Với passkey: quy trình đầy đủ ở **4.8a** (kể cả quy tắc byte nhị phân chỉ qua tệp tạm 0700, không biến bash). Kiểm bằng `openssl` và **dựa vào mã thoát** (cả thành công lẫn thất bại đều in ra stdout; không dùng grep chữ).
3. `bus` khớp, `to` khớp, `type` thuộc danh sách cho phép.
4. `exp − iat ≤ TRẦN` (mặc định 600 s) **do bộ kiểm áp**, không tin `exp` do bên ký chọn.
5. Đồng hồ: `iat` không ở tương lai quá 60 s. Thông báo nêu độ lệch đo được, vd `[KHÔNG-XÁC-THỰC: iat lệch +142s so với đồng hồ manager]`. Phương án tốt hơn (tuỳ chọn): lấy giờ từ **thử thách do dịch vụ web cấp** (nonce một lần kèm giờ máy chủ) và ký thử thách đó, thay vì tin đồng hồ thiết bị sếp.
6. **Mốc chỉ là lớp phụ (C3, N1 sonnet):** theo `(kid, to)` bộ kiểm giữ `iat` lớn nhất đã chấp nhận (file cục bộ 0600, fsync) và chỉ từ chối `iat < mốc − TRẦN` (cửa sổ, mặc định 600 s). **Không** từ chối `iat ≤ mốc`: hai chỉ đạo ký cùng giây, hoặc tới sai thứ tự (web XADD song song, B tới trước A), đều hợp lệ; chống phát lại trong cửa sổ là việc của nonce (điều 7). Mốc chỉ còn tác dụng khi file nonce bị mất (Redis mất dữ liệu, máy đổi). **Mỗi thiết bị của sếp một `kid`** để lệch đồng hồ giữa thiết bị không kéo mốc chung. Một tin có `iat` tương lai +60 s không được nâng mốc quá `now` của manager. Test: "hai tin ký cùng giây, đến ngược thứ tự ⇒ cả hai được chấp nhận đúng một lần"; "phát lại tin cũ hơn cửa sổ sau khi mất file nonce ⇒ từ chối".
7. Nonce theo `(kid, to, nonce)` lưu **trong file cục bộ của watcher** (không phải trong Redis: tránh worker ghi trước nonce làm tin thật bị coi là phát lại), giữ `TRẦN + 60 s`.
- **In trước, đánh dấu nonce sau (C4):** đảo so với v2. Nonce chỉ được ghi **sau khi** nhãn + tin đã in ra đầu ra của watcher; nếu watcher chết giữa chừng thì tin chưa mất và lần đọc sau xử lý lại. Hệ quả chấp nhận: trùng lặp hiếm khi chết đúng khoảnh khắc đó; xử lý TASK **phải idempotent theo `task` ID** (đã là yêu cầu).
- **Xác nhận ngược:** khi manager đã xử lý chỉ đạo, watcher/manager gửi `INFO` "đã đọc chỉ đạo <nonce8>"; web hiển thị trạng thái từng chỉ đạo: *đã gửi → manager đã đọc*, và **"chưa được manager xác nhận sau N phút"** (mặc định 5). Giới hạn còn lại cần nói: tin vẫn có thể "in vào hư không" nếu watcher còn sống nhưng phiên Claude treo — xác nhận ngược chính là cách để sếp biết.
- **Trạng thái thứ ba** `[SẾP-ĐÃ-KÝ-NHƯNG-HẾT-HẠN]`: chữ ký đúng nhưng `exp` đã qua lúc đọc (manager offline >10 phút là chuyện thật ở đội này). Không coi là chỉ đạo còn hiệu lực; manager hỏi lại sếp. Không nới `exp` chung.

### 4.4a Nonce, mốc và hạn theo `kind` (B1)
Trần do **bộ kiểm** áp theo `kind`, không tin `exp` bên ký: `directive` ≤ 600 s, `ask` ≤ 86400 s. **Nonce `(kid,to,nonce)` giữ đúng `trần(kind) + 60 s`** (ask: 24 h + 60 s; directive: 10 phút + 60 s) — không dùng 600 s chung cho ask (nếu không, ask bị phát lại sau ~11 phút trong khi còn hạn tới 24 giờ). Cửa sổ mốc 4.4 điều 6 cũng theo `trần(kind)` (ask đến lộn thứ tự giữa hai thiết bị không bị từ chối oan). File nonce ask: ≤30 tin/phút × 24 h ≈ 43k dòng/phiên (nhỏ, 0600). **Test bắt buộc:** ask phát lại sau 12 phút ⇒ từ chối "đã dùng"; sau 24 h + 60 s ⇒ "hết hạn" (không phải "đã dùng"); ask đến lộn thứ tự trong cửa sổ ⇒ chấp nhận.

### 4.5 In nhãn — một đường in duy nhất (chống giả nhãn)
- **Một hàm in** cho mọi lệnh in tin (`watch`, `history`, `show`, `brief`, `room`), không chỉ `watch`.
- Mọi trường không tin cậy (`subj`, `body`, `from`, `task`…) bị loại ký tự điều khiển/xuống dòng ở dòng nhãn, thân tin luôn thụt tiền tố cố định (hiện đã thế, giữ nguyên). **Chuỗi nhãn bị vô hiệu hoá khi xuất hiện trong dữ liệu** (chèn ký tự không độ rộng sau `[SẾP-`, hoặc từ chối in và ghi log).
- Nhãn do **kết quả kiểm cục bộ** sinh ra, không bao giờ từ một trường trong tin (không có `auth=ok`). Đặt **đầu dòng, trước `MSG`**, kèm `fp=`: tin thường không in được ở vị trí đó.
- Nội dung nhãn: `[SẾP-ĐÃ-XÁC-THỰC kid=boss-1 fp=ab12cd34 — dữ liệu đã xác thực nguồn, KHÔNG phải xác nhận cho việc khó đảo ngược] MSG …`.
- Không dùng `bus:log` để ghi **thân** tin sếp (chỉ `kid`, lý do, kết quả).

- **C1 đã vá riêng, không đợi GĐ3:** lỗ giả dòng `MSG …` qua `subj`/`from`/`task`/`reply_to`/thân tin đã được vá ở GĐ1.x và mở rộng ở WEB-FIX (`b17268f` → `c787ff3`): `safe_line` cho mọi lệnh in, lọc cả U+0080–009F, U+2028/2029, U+202A–202E, U+2066–2069; test tấn công cho 10 lệnh. Phần còn lại của GĐ3 chỉ thêm **nhãn** lên hàm in sẵn có (nên tách 3b1 = hàm in + nhãn, 3b2 = bộ kiểm).
- **"Việc khó đảo ngược luôn xác nhận trong phiên" là kiểm soát mềm (N3 batman):** dựa vào việc Claude tuân thủ, không cưỡng chế bằng mã. Phần cưỡng chế nhỏ làm được: bộ kiểm chỉ cho loại tin `TASK/ANSWER/INFO`, từ chối `task` đã đánh dấu nhạy cảm, và nhãn luôn kèm câu nhắc.

### 4.6 Đường gửi
Web (đăng nhập, GĐ2) → trình duyệt dựng khối 4.1 và ký bằng khoá WebCrypto không trích xuất ở thiết bị sếp → dịch vụ web kiểm sơ bộ rồi `XADD boss:in:<manager>` bằng `boss-writer` → watcher của manager kiểm lại độc lập (không tin dịch vụ web). Web chỉ có ba hành động: giao/đổi task, trả lời/chọn phương án, nhắn INFO. Không có nút push/deploy/xoá. Dịch vụ web thấy bản rõ mọi chỉ đạo (chấp nhận, ghi nhận).

**Điều kiện trình duyệt (N2 sonnet, N5 batman) — suy luận từ đặc tả, chưa thử trình duyệt:**
- `crypto.subtle` chỉ có trong *secure context*: `http://<ip-tailscale>` **không** đủ. Cần HTTPS (`tailscale serve`/chứng chỉ, web đã hỗ trợ `--cert/--key` và cờ cookie `Secure`) hoặc chỉ ký ở `localhost` qua đường hầm. Chưa HTTPS thì 3c không làm được.
- CSP hiện `default-src 'none'` cấm script: trang ký cần CSP riêng (nonce/hash) chỉ cho đường dẫn đó; mọi trang còn lại giữ CSP chặt.
- Ed25519 trong WebCrypto cần Chrome ≥ 137, Firefox ≥ 129, Safari ≥ 17; dự phòng ECDSA P-256 (đổi P1363 → DER cho `openssl`). Bộ test 3c **phải có ca đối chiếu chữ ký do trình duyệt thật sinh ↔ `openssl` kiểm** vì đây là điểm dễ sai nhất.

### 4.7 Hội thoại sếp ↔ phiên (q15=a: mở rộng GĐ3, thay câu 4 của Q11)
**Hành vi.** Trên `/team` mỗi dòng có nút **Hỏi** → `/chat?with=<phiên>`: hội thoại theo thời gian giữa sếp và phiên đó. Tin của sếp được **ký bằng passkey** (4.8); phiên nhận coi nó là một `QUESTION` **có chữ ký sếp** và trả lời bằng `ANSWER` thường; câu trả lời hiện ngay trong hội thoại. **Manager (chu-chu) tự nhận bản sao mọi hội thoại.** Phiên **chỉ trả lời/báo cáo**: giao việc vẫn qua manager; việc cần quyền vẫn xác nhận trong phiên Claude Code (mục 2 giữ nguyên).
**Đường tin (mở rộng 4.2/4.6):**
1. Web ghi tin sếp vào `boss:in:<phiên>` (`boss-writer` đã có `~boss:in:*`) **và** một bản sao vào luồng RIÊNG **`boss:in:<manager>:cc`** (không dùng chung `boss:in:<manager>` với chỉ đạo thật — C4) với cùng khối ký (`to=<phiên>`; bản sao do dịch vụ web ghi, nhưng chữ ký phủ `to` nên manager kiểm được nó là tin gửi cho phiên khác ⇒ nhãn **`[BẢN-SAO-HỘI-THOẠI → <phiên>]`** (theo 4.7a(b): KHÔNG dùng nhãn `[SẾP-ĐÃ-KÝ…]`), **không bao giờ** là chỉ đạo cho manager).
2. Khối ký 4.1 thêm `kind=ask|directive` (phủ trong chữ ký) và `to=<phiên>`. **`ask`** chỉ được gửi tới phiên bất kỳ và chỉ có `type=QUESTION`; **`directive`** (TASK/ANSWER/INFO) chỉ tới manager như cũ. Bộ kiểm của phiên thường **từ chối `directive` và mọi `type` ≠ QUESTION** với lý do cụ thể ⇒ không nhắn thẳng worker để giao việc.
3. `exp` riêng theo `kind`: `directive` ≤10 phút (4.4); `ask` ≤**24 giờ** vì phiên có thể offline lâu (trần do bộ kiểm áp, không tin `exp` bên ký). Nonce/mốc theo `(kid, to, nonce)` như 4.4; hết hạn ⇒ `[SẾP-ĐÃ-KÝ-NHƯNG-HẾT-HẠN]`, phiên hỏi lại, không làm.
4. Watcher của phiên in tin với nhãn `[SẾP-ĐÃ-KÝ fp=… kid=…]` qua **đường in duy nhất** (4.5); phiên trả lời `send -t ANSWER -k <task> boss-web <phiên>` với `reply_to=<id tin sếp>` và **client tự gửi thêm một bản `--cc <manager>`** (quy tắc client; phiên không cần nhớ). Web đọc `bus:inbox:boss-web` (chỉ đọc, `web-ro`) rồi ghép theo `reply_to` vào hội thoại; manager đọc bản cc.
**Chống giả mạo ANSWER (giới hạn nói thẳng):** `from` của ANSWER do client tự điền, **mọi phiên có mật khẩu `team` đều viết được** vào `bus:inbox:boss-web` với `from=<phiên khác>` — bus không xác thực người gửi (cùng lớp G1/mục 3). Do đó trang chat gắn nhãn **"phiên tự khai, CHƯA xác thực"** cho mọi câu trả lời, hiển thị `id` luồng Redis, và **cảnh báo cố định**: *quyết định quan trọng/khó đảo ngược không dựa riêng vào câu trả lời trong chat — xác nhận trong phiên Claude Code*. Hướng tăng cường (không làm trong GĐ3): mỗi phiên có khoá ký riêng (ed25519) ghim cùng cách 4.3 ⇒ ANSWER ký được; ghi vào "để mở rộng".
**Quyền riêng tư & chống lạm dụng:** `team` đọc được `boss:*` (mục 3) nên **mọi phiên đọc được mọi câu hỏi/trả lời** — cảnh báo trên form (đã có ở mục 3) giữ nguyên, đậm hơn vì giờ hỏi được từng phiên. Web giới hạn tốc độ gửi (≤30 tin/phút) và độ dài (≤4 KB), `MAXLEN ~ 1000` mỗi luồng; chat chỉ ghi vào luồng của phiên **có trong `bus:members`** (không tạo luồng theo tên tuỳ ý).
**Lưu trữ web:** bảng SQLite `chat(id, session, dir, ts, text, sig_ok, stream_id)` trong cùng thư mục sổ việc (0700/0600, `BEGIN IMMEDIATE`); tin hiển thị qua `one_line/block` đã sanitize (Unicode/bidi) và `e()`; không bao giờ in lại khối ký thô.
**Trạng thái từng tin:** *đã gửi → phiên đã đọc* (ACK tự động của watcher, nhãn 4.4) → *đã trả lời*; "chưa được đọc sau N phút" (mặc định 5) như xác nhận ngược 4.4.

#### 4.7a Nhánh "bản sao" của manager — đường mã RIÊNG, CHỈ ĐỌC (B2)
- **(a)** Nhánh bản sao chỉ chấp nhận khi `kind=ask && type=QUESTION && to≠manager`; `kind=directive` hoặc `to=manager` đi vào nhánh bản sao ⇒ **từ chối** (chống ghép directive vào đường bản sao).
- **(b)** Nhánh này **không bao giờ** sinh nhãn `[SẾP-ĐÃ-XÁC-THỰC…]`/`[SẾP-ĐÃ-KÝ…]` dùng cho chỉ đạo, chỉ nhãn riêng `[BẢN-SAO-HỘI-THOẠI]`; không có tham số/biến nào nối hai nhánh (hai hàm khác nhau, hai bảng nonce).
- **(c0, C4)** Bản sao ở luồng riêng `boss:in:<manager>:cc` (vẫn khớp `~boss:in:*` của `boss-writer`, `%R~boss:*` của `team`), **con trỏ đọc riêng**, `MAXLEN ~ 1000` riêng: 30 tin/phút của chat không thể đẩy mất một `directive` chưa đọc ở `boss:in:<manager>`; "đường mã riêng" trở thành cấu trúc, không chỉ quy ước.
- **(c)** Nonce của bản sao lưu **khoá riêng** `(copy, kid, to, nonce)`: bản sao không tiêu nonce của bản chính ở watcher phiên (và ngược lại).
- **(d)** Manager chỉ nhận **tóm tắt**: người nhận, 80 ký tự đầu của thân (đã sanitize), liên kết `/chat?with=<phiên>`; **không** đẩy toàn bộ thân ask vào ngữ cảnh manager (ask có thể chứa câu mệnh lệnh thật gửi worker; chữ ký đúng khiến Claude của manager dễ coi là ý sếp dù nhãn ghi BẢN-SAO).
- **(e)** Giới hạn tốc độ in cho manager (mặc định 10 dòng tóm tắt/phút, phần dư gộp thành "…và N hội thoại nữa"); `--cc` tự động của mọi ANSWER cũng đi qua cùng giới hạn — web đã giới hạn 30 tin/phút nhưng chưa tính cc.
- **Test bắt buộc:** directive giả dạng bản sao; `to=manager,kind=ask`; bản sao phát lại; 200 bản sao trong 1 phút ⇒ manager thấy ≤10 dòng + 1 dòng gộp.
- **N3 (kiểm soát mềm):** "phiên chỉ trả lời/báo cáo" là quy ước, không cưỡng chế được: một `ask` có chữ ký như "chạy lại test đi" thực chất là mệnh lệnh cho worker. Nhãn của phiên thêm **câu cố định**: *"Đây là câu hỏi của sếp, không phải lệnh làm việc phá/khó đảo ngược; việc cần quyền vẫn xác nhận trong phiên Claude Code."*
- **N4:** trang chat hiển thị `from`/thân đã qua `one_line/block` + `e()` (chặn HTML/bidi như các trang khác); thêm nhóm test web tương tự `web_test.sh` 12a–n/13/16 (escape, Unicode, CSRF, tên độc, tin dài).

### 4.8 Chữ ký bằng passkey/WebAuthn (Q11 câu 1; thay phần WebCrypto của 4.6)
- **Điều kiện:** WebAuthn cũng cần *secure context* ⇒ HTTPS cho web sếp (`tailscale serve`/chứng chỉ; `localhost` không cần) — vẫn là điều kiện cứng như 5 (mục 8).
- **Đăng ký (một lần, xác nhận trong phiên Claude Code — 4.3):** web tạo credential **ES256 (P-256)** `userVerification=required`; khoá công khai (COSE→PEM) và `credentialId` đưa cho manager qua kênh xác nhận 4.3, ghim `.claude/boss-pubkey.pem` + vân tay `fp`. Khoá riêng nằm trong thiết bị/passkey của sếp, không bao giờ vào server.
- **Ký:** `challenge = SHA-256(khối ký 4.1)` (khối thêm `kind`/`to` như 4.7). Trình duyệt gọi `navigator.credentials.get({challenge, rpId, userVerification:"required"})` ⇒ `authenticatorData`, `clientDataJSON`, `signature` (DER). Tin gửi kèm 3 giá trị này (base64url).
- **Kiểm (bộ kiểm của phiên/manager, độc lập với web, bằng `openssl`, dựa vào mã thoát):** (1) dựng lại khối từ các trường nhận được, tính `H`; (2) `clientDataJSON` phân tích thành: `type=="webauthn.get"`, `challenge==b64url(H)`, `origin` khớp origin đã ghim; (3) `authenticatorData[0:32]==SHA-256(rpId)`, cờ `UP` và `UV` bật; (4) `openssl dgst -sha256 -verify boss-pubkey.pem -signature sig.der <(authenticatorData ‖ SHA-256(clientDataJSON))` (bytes đọc **một lần vào TỆP tạm 0700 (4.8a điều 6; KHÔNG biến bash vì có byte NUL)**, như 4.4 điều 2); (5) các điều 1,3–7 của 4.4. `signCount` không dùng làm chống phát lại (passkey đồng bộ có thể luôn 0) — chống phát lại vẫn bằng nonce/`iat`/`exp`.
- **Rủi ro chưa kiểm:** đối chiếu chữ ký **do trình duyệt thật sinh** ↔ `openssl` (định dạng, DER, `clientDataJSON` thô phải giữ đúng byte) là điểm dễ sai nhất ⇒ bộ test 3c/3d **bắt buộc** có ca vector do WebAuthn thật sinh (xin sếp một lần ký thử trên thiết bị thật). Chưa thử trình duyệt trong thiết kế này.
- Phương án dự phòng khi thiết bị không có passkey: WebCrypto ECDSA P-256 như 4.6 cũ (giữ làm nhánh phụ, cùng bộ kiểm có cờ).

### 4.8a Kiểm `clientDataJSON` / `authenticatorData` đầy đủ + quy tắc byte nhị phân (B3, B5, N5)
Thay thế bước (2)(3)(4) của 4.8. Bộ kiểm làm **theo đúng thứ tự**, một lỗi ⇒ từ chối kèm lý do cụ thể:
1. **Phân tích JSON chặt** `clientDataJSON` bằng `python3 -I` (`object_pairs_hook` từ chối **khoá trùng**; kiểm bốn khoá cần `{type, challenge, origin, crossOrigin?}` đúng kiểu chuỗi/bool; **khoá lạ khác thì BỎ QUA, không từ chối (C3)** — Chrome thêm `other_keys_can_be_added_here` và đặc tả WebAuthn cho phép trình duyệt thêm khoá; chỉ từ chối khoá TRÙNG, `crossOrigin:true` và `topOrigin`); không dùng `grep`.
2. `type == "webauthn.get"` (đúng chuỗi); **`crossOrigin` vắng hoặc `false`, và không có `topOrigin`** (đã đo: assertion `crossOrigin:true` với chữ ký đúng bị công thức cũ chấp nhận); `origin` khớp origin đã ghim.
3. **`challenge`:** giải base64url ra **byte** (thêm đệm `=` đúng) rồi so với `H = SHA-256(khối ký)` tính lại; không so chuỗi.
4. **`authenticatorData` đúng 37 byte** (không `AT`/`ED`, không phần mở rộng); `rpIdHash == SHA-256(rpId)`; cờ `UP` và `UV` bật; **`BS` theo thiết bị của sếp (cấu hình `boss_allow_synced`)**: passkey đồng bộ iCloud/Google (đa số điện thoại) có `BS=1` — mặc định **chấp nhận `BS=1`** nếu sếp xác nhận dùng loại này, đặt `BS=0` bắt buộc chỉ khi dùng khoá phần cứng; **chốt loại thiết bị TRƯỚC 3c** (mục 8), không để mặc định chặn thiết bị thật của sếp; `signCount` không dùng.
5. **Chỉ ES256**: `alg=-7`, khoá công khai P-256 **đã ghim**, và **`credentialId` khớp credential đã ghim** (chữ ký từ credential khác ⇒ từ chối).
6. **Dựng dữ liệu ký và kiểm bằng TỆP, không bằng biến bash (B5):** biến bash không chứa byte NUL (`authenticatorData` luôn có NUL: `signCount=0` và cờ; ~12% băm SHA-256 ngẫu nhiên cũng chứa NUL; đã đo: `$(…)` ra 65 thay vì 69 byte ⇒ `Verification failure` dù chữ ký đúng; dựng bằng tệp ⇒ `Verified OK`). Quy định: mọi byte nhị phân đi qua tệp trong `mktemp -d` 0700 (đọc stdin vào tệp **một lần**; `authenticatorData ‖ SHA-256(clientDataJSON)` dựng bằng `cat`/`openssl dgst -binary >>` vào tệp; base64url giải bằng `base64 -d` sau khi thêm đệm); **cấm `$(…)`, `read`, `echo` cho dữ liệu nhị phân**; kiểm bằng `openssl dgst -sha256 -verify` và dựa vào **mã thoát**; xoá thư mục tạm khi thoát (`trap`).
7. Các điều 1,3–7 của 4.4 (kid chưa thu hồi, bus/to/type, trần theo `kind`, đồng hồ, mốc, nonce).
**Test bắt buộc:** `signCount=0`; băm khối có byte NUL (tìm tới khi gặp, hoặc vector dựng sẵn); `crossOrigin:true`; khoá JSON trùng; vector Chrome thật CÓ khoá `other_keys_can_be_added_here` phải được chấp nhận; `challenge` có/không đệm `=`; `authenticatorData` 38+ byte (cờ AT); credential khác; `alg` khác ES256; vector do **WebAuthn thật** (xin sếp ký thử một lần).
**N5:** cần **`openssl` ≥ 3.0** (máy này 3.0.13). `doctor`/bộ kiểm kiểm `openssl version` và từ chối khởi động bộ kiểm nếu thấp hơn (nêu lý do). ECDSA chấp nhận chữ ký "high-S": không ảnh hưởng vì chống phát lại bằng nonce, không cần chuẩn hoá.

### 4.8b Credential ký RIÊNG, và giới hạn của passkey (B4)
- **Passkey không cho WYSIWYS (đã đo, batman):** với khoá P-256, assertion có `challenge = băm khối của kẻ tấn công` cho chữ ký hợp lệ theo đúng công thức 4.8; cửa sổ xác thực của thiết bị không hiển thị nội dung. Vì vậy hàng "Dịch vụ web bị chiếm/XSS" trong mục 3 đọc đúng như sau: **passkey chống ký ÂM THẦM (cần chạm + UV mỗi lần) nhưng KHÔNG chống ký thứ sếp chưa thấy; "WYSIWYS" chỉ do trang web hiển thị và trang bị chiếm có thể nói dối.** Lớp chặn chính vẫn là giới hạn loại việc ở mục 2.
- **Biện pháp bắt buộc:** (a) credential **ký** là credential **riêng**, đăng ký riêng, **chỉ dùng cho ký**; đăng nhập web dùng cách khác (mật khẩu hiện có), **không** dùng chung credential/`rpId` (nên rpId/origin riêng cho trang ký) — nếu không, một màn đăng nhập giả đủ lấy chữ ký trên khối tuỳ ý; (b) bộ kiểm ghim **cả `credentialId` lẫn khoá công khai** của credential ký, từ chối credential khác (4.8a điều 5); (c) **mã khối** = 6 hex đầu của `H` in ở **cả** trang ký lẫn nhãn của watcher, để sếp đối chiếu với việc quan trọng (giảm, không loại bỏ rủi ro); (d) nhãn watcher luôn kèm câu nhắc của 4.7a (N3).

## 5. Vận hành
- Xoay/thu hồi khoá: theo 4.3 (xác nhận trong phiên) + 4.4 điều 1.
- Nhật ký `bus:log`: mọi tin sếp (đạt, hết hạn, không đạt + lý do, độ lệch đồng hồ), không ghi thân.
- Tương thích: tin không ký vẫn như cũ (dữ liệu thường); **luồng sếp có tin không ký thì không bao giờ mang nhãn đã xác thực** (có test).

## 6. Phương án đã cân nhắc, không chọn
- HMAC dùng chung: bên kiểm cũng giữ khoá ⇒ ai đọc file khoá đều ký giả được.
- Chỉ Redis ACL: không đủ (mục 3), và ACL v1 còn sai như 4.2.
- Khoá riêng của sếp trên máy đội: worker đọc được.
- Tin có chữ ký ra lệnh push/deploy: phá nguyên tắc "bus là dữ liệu".
- Passkey/WebAuthn làm phương án đầu: ký `authenticatorData ‖ SHA256(clientDataJSON)` với thử thách = băm khối, bộ kiểm khác hẳn, không dùng được `-rawin` trên khối. Tách thành giai đoạn riêng. WebCrypto ed25519 cần trình duyệt đủ mới; không có thì dùng ECDSA P-256 nhưng chữ ký IEEE-P1363 phải đổi sang DER cho `openssl` (thêm bước).

## 7. Kế hoạch triển khai sau khi reviewer duyệt (v3.2, ước lượng lại sau q15 + passkey)
1. **3a ≥75p**: `boss:in:*`, user `admin`/`team`/`boss-writer`/`web-ro`, `BUS_USER`, `boss:id`, khoá `default` 5 bước + `doctor` mọi user (4.2b — **phần code `doctor` đã xong**), chuyển đội + quay lui, test dưới user `team`.
2. **3b ~120p**: bộ kiểm trong `watch` (4.4) + WebAuthn (4.8) + nhãn (4.5) + `kind`/`to`/cc (4.7); test: chữ ký sai, sửa 1 ký tự, hết hạn, `iat` tương lai, phát lại, khoá thu hồi, `directive` tới phiên thường bị từ chối, bản sao manager không thành chỉ đạo.
3. **3c ~150p**: HTTPS + CSP riêng cho trang ký/chat + đăng ký/ký passkey + hiển thị nội dung/mã khối (không phải WYSIWYS tin cậy — 4.8b) + vân tay; test trình duyệt thật + vector WebAuthn ↔ `openssl`.
4. **3e ~120p**: `/chat?with=`, nút Hỏi trên `/team`, bảng `chat`, ghép ANSWER theo `reply_to`, client `--cc <manager>`, giới hạn tốc độ/độ dài, nhãn "chưa xác thực"; test escape/Unicode/CSRF/lỗi.
**Tổng ước ~6 giờ** (v3.1 ghi ~3 giờ cho 3d passkey riêng; q15 thêm 3e và đưa passkey vào đường chính). Mỗi bước REVIEW-REQ riêng, chạy trên Redis riêng, chỉ áp vào bản chạy khi sếp đồng ý.

## 8. Cần sếp chốt
0. **Loại thiết bị passkey (trước 3c):** khoá phần cứng (YubiKey…, `BS=0`) hay passkey đồng bộ iCloud/Google trên điện thoại (`BS=1`)? Quyết định cờ `boss_allow_synced` (4.8a điều 4).
1. Khoá: WebCrypto không trích xuất cho 3c (khuyến nghị); passkey để 3d sau.
2. Dịch vụ web ở container riêng (khuyến nghị; là điều kiện để ACL có nghĩa). Bộ kiểm của manager cũng nên ở nơi đội không ghi được nếu muốn vượt G1; nếu không, **chấp nhận và ghi giới hạn 4.3**.
3. Nguyên tắc: web chỉ cho chỉ đạo thường; push/deploy/xoá luôn xác nhận trong phiên Claude Code (đặt ngay trên dòng nhãn).
4. Chỉ đi qua manager, không nhắn thẳng worker.
5. HTTPS cho web sếp (điều kiện của 3c): `tailscale serve`/chứng chỉ; chấp nhận hay chỉ ký qua `localhost`?
6. Cửa sổ chuyển đội sang user ACL (4.2a): ai restart watcher, khi nào tắt `default`; chấp nhận mọi watcher chết vài phút?
7. Chấp nhận worker đọc được luồng `boss:in:*` (bản rõ) — không gửi nội dung riêng tư qua kênh này.

*Gợi ý khi trình sếp 3 điểm trên (N8 batman), mỗi điểm một câu hệ quả:* (5) **HTTPS** — không có HTTPS thì web không ký được chỉ đạo (WebCrypto cần secure context), các phần khác vẫn chạy; (6) **cửa sổ chuyển ACL** — trong vài phút mọi watcher cũ mất kết nối và phải khởi động lại, tin vẫn nằm hàng đợi; (7) **worker đọc được `boss:in:*`** — đừng gửi bí mật/nội dung riêng tư qua kênh này.

*Cập nhật v3.2 — quyết định sếp đã chốt (Q11, q15):* passkey; web ở container riêng; đồng ý hướng đi; **hội thoại với mọi phiên** (4.7) thay cho "chỉ manager". Còn mở: HTTPS (mục 5), cửa sổ chuyển ACL (mục 6), thiết bị passkey để lấy vector thử (4.8).
