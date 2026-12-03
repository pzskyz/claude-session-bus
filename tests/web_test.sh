#!/usr/bin/env bash
# GĐ2 web tests — Redis thử riêng mỗi lần chạy + csbweb trên 127.0.0.1:<cổng ngẫu nhiên>. Không đụng bus thật.
set -u
HERE=$(cd "$(dirname "$0")" && pwd); pass=0; fail=0
ok(){ pass=$((pass+1)); echo "PASS  $1"; }; bad(){ fail=$((fail+1)); echo "FAIL  $1 — $2"; }
chk(){ if [ "$2" = 0 ]; then ok "$1"; else bad "$1" "${3:-}"; fi; }
# Container Redis riêng cho mỗi lần chạy (cổng host ngẫu nhiên, chỉ 127.0.0.1).
CT=csb-next-w-$$
docker run -d --rm --name "$CT" -p 127.0.0.1::6379 redis:7-alpine redis-server --requirepass testpass >/dev/null || { echo "không tạo được Redis thử"; exit 2; }
RPORT=$(docker port "$CT" 6379/tcp | head -1 | sed 's/.*://')
rcx(){ docker exec -i "$CT" redis-cli -a testpass --no-auth-warning "$@"; }
for _ in $(seq 30); do rcx ping 2>/dev/null | grep -q PONG && break; sleep 0.2; done
W=$(mktemp -d); freeport(){ python3 -I -c "import socket;s=socket.socket();s.bind(('127.0.0.1',0));print(s.getsockname()[1])"; }
PORT=$(freeport); P2=$(freeport); P3=$(freeport); U=http://127.0.0.1:$PORT   # cổng ngẫu nhiên: nhiều lượt test chạy song song không đụng nhau
printf 'BUS_PASS=testpass\nBUS_HOST=127.0.0.1\nBUS_PORT=%s\n' "$RPORT" > "$W/env"
export BUS_ENV=$W/env CSB_WEB_DB=$W/web.sqlite CSB_WEB_PASSWORD='pw-test-123' CSB_LEDGER_DIR=$W/led CSB_LEDGER_NOTIFY=boss-mgr@ccam BUS_CONTAINER=$CT
# Nhật ký quota giả (nhóm 22): không đọc ~/.claude/quota/history.log thật. Hôm qua 88% → reset 00:05 hôm nay → 3%, dòng None% cuối.
export CSB_WEB_QUOTA_LOG=$W/quota.log
{ echo "$(date -d 'yesterday 10:00' -Iseconds) tuần 80% · 5h 1%"; echo "$(date -d 'yesterday 23:00' -Iseconds) tuần 88% · 5h 2%"
  echo "$(date -d 'today 00:05' -Iseconds) tuần 0% · 5h None%"; echo "$(date -d 'today 00:06' -Iseconds) tuần 3% · 5h None%"
  echo "$(date -d 'today 00:07' -Iseconds) tuần None% · 5h None%"; } > "$CSB_WEB_QUOTA_LOG"
cleanup(){ cp "$W/srv.log" /tmp/dbg-srv.log 2>/dev/null; if [ "${fail:-0}" -gt 0 ]; then D=/tmp/csb-web-test-fail-$(date +%H%M%S); mkdir -p $D; for f in srv sh1 sh2 ro tls; do [ -f "$W/$f.log" ] && tail -n 200 "$W/$f.log" > $D/$f.log; done; { uptime; df -h /; docker ps --format '{{.Names}} {{.Status}}' | head -20; } > $D/machine.txt 2>&1; echo "[web_test] có $fail lỗi: log máy chủ + tình trạng máy lưu ở $D" >&2; fi; [ -n "${SP:-}" ] && kill $SP 2>/dev/null; rm -rf "$W"; docker rm -f "$CT" >/dev/null 2>&1; }; trap cleanup EXIT
rcx FLUSHALL >/dev/null
NOW=$(date +%s)
# dữ liệu mẫu: tin có SHA, tin chứa HTML/XSS, tin có toán tử FTS, task, status, watcher sống, watcher chết
b64(){ printf %s "$1" | base64 -w0; }
add(){ rcx XADD "bus:inbox:$1" '*' from "$2" to "$1" type "$3" task "$4" subj "$(b64 "$5")" body "$(b64 "$6")" ts "$(date -Is)" reply_to "" >/dev/null; }
add mgr@ccam alice@ccam TASK T-1 "giao việc T-1" "làm đi"
add mgr@ccam alice@ccam REVIEW-REQ T-1 "xong SHA abc1234" "commit deadbeef12 và log test PASS"
add mgr@ccam eve@ccam INFO "" '<script>alert(1)</script> xss' 'body có <img src=x onerror=alert(2)> và "quote" AND NOT OR'
add alice@ccam mgr@ccam ACK T-1 "đã nhận" "ok"
rcx HSET bus:members mgr@ccam manager alice@ccam worker dead@ccam worker plainone worker >/dev/null
rcx HSET bus:status:alice@ccam state busy task T-1 since $((NOW-300)) active_at $((NOW-20)) updated $NOW >/dev/null
rcx HSET bus:status:dead@ccam state busy task T-9 since $((NOW-9000)) active_at $((NOW-8000)) updated $NOW >/dev/null
rcx SET bus:wbeat:dead@ccam $((NOW-1500)) >/dev/null
rcx SET bus:watch:alice@ccam "$(hostname -s):1" EX 300 >/dev/null
rcx SET bus:watch:mgr@ccam "$(hostname -s):1" EX 300 >/dev/null
rcx HSET bus:task:T-1 assignee alice@ccam status review assigned_at $((NOW-600)) desc "$(b64 'việc thử T-1')" >/dev/null; rcx ZADD bus:tasks $NOW T-1 >/dev/null
SNAP_BEFORE=$(rcx --scan --pattern '*' | sort | paste -sd,); LEN_BEFORE=$(rcx XLEN bus:inbox:mgr@ccam)
CSB_WEB_SYNC_SEC=1 python3 -I "$HERE/../web/csbweb.py" --port $PORT >"$W/srv.log" 2>&1 & SP=$!
for i in $(seq 30); do curl -s -o /dev/null $U/healthz && break; sleep 0.3; done
J=$W/cj
code(){ curl -s -o /dev/null -w '%{http_code}' "$@"; }
chk "1a chưa đăng nhập: /team chuyển hướng /login" $([ "$(code $U/team)" = 303 ] && echo 0 || echo 1)
chk "1b /search và /task/T-1 cũng bị chặn" $([ "$(code $U/search?q=x)" = 303 ] && [ "$(code $U/task/T-1)" = 303 ] && echo 0 || echo 1)
chk "1c sai mật khẩu → 401" $([ "$(code -d 'p=sai' $U/login)" = 401 ] && echo 0 || echo 1)
chk "1d đúng mật khẩu → 303 + cookie HttpOnly SameSite" $(curl -s -D- -o /dev/null -c $J -d 'p=pw-test-123' $U/login | grep -qi 'Set-Cookie: csb=.*HttpOnly.*SameSite=Strict' && echo 0 || echo 1)
chk "1e cookie giả bị từ chối" $([ "$(code -b 'csb=9999999999.0000000000000000000000000000000000000000000000000000000000000000' $U/team)" = 303 ] && echo 0 || echo 1)
T=$(curl -s -b $J $U/team)
chk "2a /team mặc định chỉ liệt kê watcher SỐNG (alice có, dead không)" $(echo "$T" | grep -q 'alice@ccam' && echo "$T" | grep -q 'watcher sống' && ! echo "$T" | grep -q 'dead@ccam' && echo 0 || echo 1)
TA=$(curl -s -b $J "$U/team?all=1")
chk "2a2 /team?all=1 hiện cả phiên offline: dead + 'watcher tắt 25m trước'" $(echo "$TA" | grep -q 'dead@ccam' && echo "$TA" | grep -q 'watcher tắt 25m trước' && echo 0 || echo 1)
chk "2b /team?ch=ccam-platform lọc kênh (vẫn thấy người có watcher)" $([ "$(code -b $J "$U/team?ch=ccam-platform")" = 200 ] && echo 0 || echo 1)
chk "3a /tasks có T-1 và người làm" $(curl -s -b $J $U/tasks | grep -q 'T-1.*review\|review.*alice@ccam' && echo 0 || echo 1)
TP=$(curl -s -b $J $U/task/T-1)
chk "3b dòng thời gian TASK→REVIEW-REQ→ACK kèm SHA" $(echo "$TP" | grep -q 'TASK' && echo "$TP" | grep -q 'REVIEW-REQ' && echo "$TP" | grep -q '<code>abc1234</code>' && echo "$TP" | grep -q '<code>deadbeef12</code>' && echo 0 || echo 1) "$(echo "$TP" | head -c 300)"
S=$(curl -s -b $J "$U/search?q=deadbeef12")
chk "4a tìm toàn văn theo nội dung thân tin" $(echo "$S" | grep -q 'xong SHA abc1234' && echo 0 || echo 1)
S=$(curl -s -b $J "$U/search?q=%3Cscript%3E")
chk "4b XSS: <script> trong dữ liệu được escape" $(curl -s -b $J "$U/search?q=alert" | grep -q '<script>alert' && echo 1 || echo 0)
M=$(curl -s -b $J "$U/search?q=quote")
ID=$(echo "$M" | sed -n "s/.*href='\/msg?s=\([^&]*\)&id=\([^']*\)'.*/\1 \2/p" | head -1)
MP=$(curl -s -b $J "$U/msg?s=$(echo $ID | cut -d' ' -f1)&id=$(echo $ID | cut -d' ' -f2)")
chk "4c trang tin nguyên văn, img onerror bị escape" $(echo "$MP" | grep -q '&lt;img src=x onerror' && ! echo "$MP" | grep -q '<img' && echo 0 || echo 1) "$(echo "$MP" | head -c 300)"
chk "4d toán tử FTS (AND NOT OR, dấu nháy) không gây lỗi 500" $([ "$(code -b $J "$U/search?q=%22+AND+NOT+OR+NEAR%28%22")" = 200 ] && echo 0 || echo 1)
chk "5a không lộ mật khẩu Redis ở bất kỳ trang nào" $(for p in team tasks task/T-1 "search?q=a"; do curl -s -b $J "$U/$p"; done | grep -q testpass && echo 1 || echo 0)
chk "5b log máy chủ không có mật khẩu Redis/web/cookie" $(grep -q 'testpass\|pw-test-123\|csb=' "$W/srv.log" && echo 1 || echo 0)
chk "5c header an toàn (CSP, nosniff, no-store)" $(curl -s -D- -o /dev/null -b $J $U/team | grep -qi 'Content-Security-Policy' && curl -s -D- -o /dev/null -b $J $U/team | grep -qi 'nosniff' && echo 0 || echo 1)
chk "5d bind ngoài localhost bị từ chối" $(python3 -I "$HERE/../web/csbweb.py" --host 0.0.0.0 --port 18766 2>&1 | grep -q 'từ chối bind' && echo 0 || echo 1)
chk "5e server chỉ nghe 127.0.0.1" $(ss -ltn | grep ":$PORT " | grep -q '127.0.0.1' && echo 0 || echo 1)
SNAP_AFTER=$(rcx --scan --pattern '*' | sort | paste -sd,)
chk "6a chỉ đọc: tập key Redis không đổi sau mọi request" $([ "$SNAP_BEFORE" = "$SNAP_AFTER" ] && echo 0 || echo 1) "$SNAP_BEFORE | $SNAP_AFTER"
chk "6b chỉ đọc: XLEN hòm thư không đổi" $([ "$LEN_BEFORE" = "$(rcx XLEN bus:inbox:mgr@ccam)" ] && echo 0 || echo 1)
add mgr@ccam alice@ccam INFO T-1 "tin-moi-sau" "tu-khoa-doc-nhat-zzq"
chk "6c đồng bộ nền: tin mới xuất hiện trong tìm kiếm trong vài giây (không cần request kích hoạt)" $(for _ in $(seq 8); do sleep 0.5; curl -s -b $J "$U/search?q=zzq" | grep -q 'tin-moi-sau' && { echo 0; exit; }; done; echo 1)
RT=$(curl -s -o /dev/null -w '%{time_total}' -b $J "$U/search?q=zzq"); chk "6c2 request tìm kiếm không phải chờ đồng bộ (<1s)" $(python3 -I -c "print(0 if $RT<1 else 1)") "t=$RT"

# ---- 7. nợ GĐ2: trang log, kênh động, xoay vòng SQLite
rcx XADD bus:log '*' ts "$(date -Is)" actor alice@ccam event from-override target eve@ccam details "$(b64 'to=bob reason=thu')" >/dev/null
L=$(curl -s -b $J "$U/log")
chk "7a /log hiển thị sự kiện bus:log đã giải mã" $(echo "$L" | grep -q 'from-override' && echo "$L" | grep -q 'reason=thu' && echo 0 || echo 1) "$(echo "$L" | head -c 200)"
chk "7b /log lọc theo sự kiện" $(curl -s -b $J "$U/log?event=khong-co-su-kien-nay" | grep -q '<td>from-override</td>' && echo 1 || echo 0)
chk "7c /log escape HTML trong chi tiết" $(rcx XADD bus:log '*' ts x actor a event e target t details "$(b64 '<b>x</b>')" >/dev/null; curl -s -b $J "$U/log" | grep -q '<b>x</b>' && echo 1 || echo 0)
T=$(curl -s -b $J "$U/team")
chk "7d /team liệt kê kênh theo dữ liệu thật (ccam, default) thay cho danh sách cố định" $(echo "$T" | grep -q 'team?ch=ccam"' && echo "$T" | grep -q 'team?ch=default' && ! echo "$T" | grep -q 'ch=ccam-platform' && echo 0 || echo 1) "$(echo "$T" | grep -o 'team?ch=[a-z-]*' | sort -u | paste -sd' ')"
chk "7e /team?ch=ccam chỉ còn người kênh ccam (hoặc có watcher)" $(curl -s -b $J "$U/team?ch=ccam" | grep -q 'alice@ccam' && echo 0 || echo 1)
# xoay vòng: DB riêng
R=$W/rot.sqlite; BODY=$(python3 -c "print('x'*3000)")
for i in $(seq 300); do rcx XADD bus:inbox:rot '*' from a to rot type INFO task "" subj "$(b64 "tin $i")" body "$(b64 "$BODY $i keyword$i")" ts "$(date -Is)" reply_to "" >/dev/null; done
rcx XADD bus:inbox:rot 1000000000000-1 from a to rot type INFO task "" subj "$(b64 'tin-cu-2001')" body "$(b64 'rat-cu-oldkeyword')" ts 2001 reply_to "" >/dev/null
OUT=$(CSB_WEB_DB=$R python3 -I "$HERE/../web/csbweb.py" --sync-only 2>&1)
chk "7f đồng bộ DB riêng" $(echo "$OUT" | grep -q 'đã thêm' && echo 0 || echo 1) "$OUT"
chk "7g tin cũ hơn KEEP_DAYS đã bị xoá khỏi chỉ mục ngay khi đồng bộ" $(sqlite3 "$R" "select count(*) from msg where subj='tin-cu-2001'" 2>/dev/null | grep -q '^0$' || python3 -I -c "import sqlite3,sys;sys.exit(0 if sqlite3.connect('$R').execute(\"select count(*) from msg where subj='tin-cu-2001'\").fetchone()[0]==0 else 1)" && echo 0 || echo 1)
BEFORE=$(python3 -I -c "import sqlite3;print(sqlite3.connect('$R').execute('select count(*) from msg').fetchone()[0])"); SZ0=$(stat -c %s $R)
OUT=$(CSB_WEB_DB=$R CSB_WEB_MAX_MB=0.4 python3 -I "$HERE/../web/csbweb.py" --prune 2>&1)
AFTER=$(python3 -I -c "import sqlite3;print(sqlite3.connect('$R').execute('select count(*) from msg').fetchone()[0])"); SZ1=$(stat -c %s $R)
chk "7h vượt trần: xoá tin cũ nhất, file ≤ trần 0,4MB" $([ "$AFTER" -lt "$BEFORE" ] && [ "$SZ1" -le 400000 ] && echo 0 || echo 1) "msg $BEFORE→$AFTER size $SZ0→$SZ1 $OUT"
chk "7i tin mới nhất còn tìm được sau xoay vòng (FTS dựng lại đúng)" $(python3 -I -c "
import sqlite3,sys
d=sqlite3.connect('$R'); n=d.execute(\"select subj from msg order by cast(substr(id,1,instr(id,'-')-1) as integer) desc limit 1\").fetchone()[0]
k=n.split()[-1]; r=d.execute('select count(*) from msg_fts where msg_fts match ?',('keyword'+k,)).fetchone()[0]
sys.exit(0 if r==1 else 1)" && echo 0 || echo 1)
OUT=$(CSB_WEB_DB=$R CSB_WEB_MAX_MB=0.4 python3 -I "$HERE/../web/csbweb.py" --sync-only 2>&1)
chk "7j đồng bộ lại không nạp lại tin đã xoay vòng" $(echo "$OUT" | grep -q 'đã thêm 0' && echo 0 || echo 1) "$OUT"

# ---- 8. WEB-FIX: S1 escape tên trường; S2 user ACL chỉ-đọc; S3 quyền file; Secure/TLS; logout; Content-Length; khoá luỹ tiến
rcx HSET bus:task:T-1 '<i id=injk>KEYINJ</i>' v >/dev/null
chk "8a S1: tên trường hash bus:task:* được escape (không chèn được thẻ)" $(curl -s -b $J $U/task/T-1 | grep -q '<i id=injk>' && echo 1 || echo 0)
chk "8b S1: tên trường hiện dạng đã escape" $(curl -s -b $J $U/task/T-1 | grep -q '&lt;i id=injk&gt;' && echo 0 || echo 1)
DBD=$(dirname "$CSB_WEB_DB")
chk "8c S3: file SQLite 0600" $([ "$(stat -c %a "$CSB_WEB_DB")" = 600 ] && echo 0 || echo 1) "$(stat -c %a "$CSB_WEB_DB")"
D2=$W/newdir/idx; ( umask 022; CSB_WEB_DB=$D2/web.sqlite python3 -I "$HERE/../web/csbweb.py" --sync-only >/dev/null 2>&1 )
chk "8d S3: thư mục chỉ mục mới tạo 0700 kể cả khi umask 022" $([ "$(stat -c %a "$D2")" = 700 ] && [ "$(stat -c %a "$D2/web.sqlite")" = 600 ] && echo 0 || echo 1) "$(stat -c %a "$D2" "$D2/web.sqlite" | paste -sd' ')"
# S2: user ACL chỉ-đọc cho web
rcx ACL SETUSER web-ro on '>webpw' '+@read' '+xinfo' '-@dangerous' '~bus:*' '~boss:*' >/dev/null
WROUT=$(docker exec -i "$CT" redis-cli --user web-ro -a webpw --no-auth-warning SET bus:x 1 2>&1 | head -1)
chk "8e S2: web-ro không ghi được (NOPERM)" $(echo "$WROUT" | grep -q NOPERM && echo 0 || echo 1) "$WROUT"
CSB_WEB_REDIS_USER=web-ro CSB_WEB_REDIS_PASS=webpw CSB_WEB_DB=$W/ro.sqlite python3 -I "$HERE/../web/csbweb.py" --port $P2 >"$W/ro.log" 2>&1 & SP2=$!
for i in $(seq 30); do curl -s -o /dev/null http://127.0.0.1:$P2/healthz && break; sleep 0.3; done
J2=$W/cj2; curl -s -o /dev/null -c $J2 -d 'p=pw-test-123' http://127.0.0.1:$P2/login
ALLOK=0; for pg in team tasks task/T-1 "search?q=alert" log; do [ "$(code -b $J2 http://127.0.0.1:$P2/$pg)" = 200 ] || { ALLOK=1; echo "trang $pg lỗi"; }; done
chk "8f S2: mọi trang hoạt động dưới user web-ro (không NOPERM)" $ALLOK "$(tail -3 $W/ro.log)"
chk "8g S2: log web-ro không chứa lỗi NOPERM" $(grep -q NOPERM "$W/ro.log" && echo 1 || echo 0) "$(grep NOPERM $W/ro.log | head -2)"
kill $SP2 2>/dev/null
# TLS + cờ Secure
openssl req -x509 -newkey rsa:2048 -nodes -keyout $W/k.pem -out $W/c.pem -days 1 -subj /CN=localhost >/dev/null 2>&1
python3 -I "$HERE/../web/csbweb.py" --port $P3 --cert $W/c.pem --key $W/k.pem >"$W/tls.log" 2>&1 & SP3=$!
for i in $(seq 30); do curl -sk -o /dev/null https://127.0.0.1:$P3/healthz && break; sleep 0.3; done
chk "8h HTTPS: cookie có cờ Secure" $(curl -sk -D- -o /dev/null -d 'p=pw-test-123' https://127.0.0.1:$P3/login | grep -qi 'Set-Cookie:.*; Secure' && echo 0 || echo 1)
kill $SP3 2>/dev/null
chk "8i HTTP thường localhost: cookie không đòi Secure (vẫn dùng được)" $(curl -s -D- -o /dev/null -d 'p=pw-test-123' $U/login | grep -qi 'Set-Cookie:.*; Secure' && echo 1 || echo 0)
# logout thu hồi mọi phiên
OLD=$(cat $J | grep csb | awk '{print $7}')
curl -s -o /dev/null -b $J $U/logout
chk "8j logout thu hồi mọi phiên (cookie cũ → 303)" $([ "$(code -b "csb=$OLD" $U/team)" = 303 ] && echo 0 || echo 1)
curl -s -o /dev/null -c $J -d 'p=pw-test-123' $U/login
# Content-Length âm không treo
chk "8k Content-Length âm không treo (≤5s)" $([ "$(code --max-time 5 -H 'Content-Length: -5' -d 'p=x' $U/login)" != 000 ] && echo 0 || echo 1)
# khoá luỹ tiến
for i in 1 2 3 4 5; do code -d 'p=sai' $U/login >/dev/null; done
chk "8l khoá luỹ tiến: sau 5 lần sai → 429 (kể cả mật khẩu đúng)" $([ "$(code -d 'p=pw-test-123' $U/login)" = 429 ] && echo 0 || echo 1)

# ---- 9. Sổ việc: CLI, /ledger, trả lời có/không CSRF, escape, báo manager, chỉ ghi sổ
CLI=$HERE/../scripts/claude-session-bus
EXPORT=${LEDGER_EXPORT:-}
if [ -f "$EXPORT" ]; then OUTI=$($CLI ledger import "$EXPORT" 2>&1); chk "9a CLI import dữ liệu thật" $(echo "$OUTI" | grep -q 'đã nhập 34' && echo 0 || echo 1) "$OUTI"; else bad "9a" "thiếu $EXPORT"; fi
printf '%s' '{"n":900,"status":"boss","asked":"17/11 12:00","title":"<script>alert(1)</script> Q-XSS","problem":"dong1\n<img src=x onerror=alert(2)>","options":["(a) <b>x</b>","(b) y"],"suggest":"gợi ý","ref":"r"}' | $CLI ledger set q-xss --json - >/dev/null
printf '%s' '{"n":901,"status":"done","title":"Đã chốt thử","conclusion":"KL"}' | $CLI ledger set q-done --json - >/dev/null
LP=$(curl -s -b $J $U/ledger)
chk "9b /ledger có đủ 3 nhóm" $(echo "$LP" | grep -q 'Chờ sếp trả lời' && echo "$LP" | grep -q 'Đội đang bàn' && echo "$LP" | grep -q 'Đã chốt' && echo 0 || echo 1)
chk "9c /ledger hiển thị mục nhập từ export (q01) và mục thử" $(echo "$LP" | grep -q "id='q01'" && echo "$LP" | grep -q 'Q-XSS' && echo 0 || echo 1)
chk "9d /ledger escape XSS (title/problem/options)" $(echo "$LP" | grep -qE '<script>alert|<img src=x|<b>x</b>' && echo 1 || echo 0)
chk "9e /ledger chưa đăng nhập → chuyển hướng" $([ "$(code $U/ledger)" = 303 ] && echo 0 || echo 1)
CSRF=$(echo "$LP" | grep -o "name=csrf value='[0-9a-f]*'" | head -1 | sed "s/.*value='//;s/'//")
chk "9f trang có token CSRF" $([ ${#CSRF} = 64 ] && echo 0 || echo 1) "len=${#CSRF}"
chk "9g POST không CSRF → 403, không ghi" $([ "$(code -b $J -d 'id=q-xss&answer=khong-csrf' $U/ledger/answer)" = 403 ] && ! $CLI ledger get q-xss | grep -q khong-csrf && echo 0 || echo 1)
chk "9h POST CSRF sai → 403" $([ "$(code -b $J -d 'id=q-xss&answer=sai&csrf=deadbeef' $U/ledger/answer)" = 403 ] && echo 0 || echo 1)
chk "9i POST khác nguồn (Origin lạ) dù token đúng → 403" $([ "$(code -b $J -H 'Origin: http://evil.example' --data-urlencode 'id=q-xss' --data-urlencode 'answer=tu-evil' --data-urlencode "csrf=$CSRF" $U/ledger/answer)" = 403 ] && echo 0 || echo 1)
chk "9j chưa đăng nhập POST → không ghi" $([ "$(code -d "id=q-xss&answer=x&csrf=$CSRF" $U/ledger/answer)" = 303 ] && ! $CLI ledger get q-xss | grep -q '"answer"' && echo 0 || echo 1)
V0=$($CLI ledger get q-xss | python3 -I -c "import json,sys;print(json.load(sys.stdin)['version'])")
chk "9k POST đúng CSRF+nguồn → 303" $([ "$(code -b $J -H "Origin: $U" --data-urlencode 'id=q-xss' --data-urlencode 'answer=Chọn (b) <đã duyệt>' --data-urlencode "csrf=$CSRF" $U/ledger/answer)" = 303 ] && echo 0 || echo 1)
G=$($CLI ledger get q-xss)
chk "9l câu trả lời ghi đúng, version tăng, answer_handled=false, có answered_at" $(echo "$G" | python3 -I -c "
import json,sys;d=json.load(sys.stdin);sys.exit(0 if d['answer']=='Chọn (b) <đã duyệt>' and d['version']==$V0+1 and d['answer_handled'] is False and d['answered_at'] else 1)" && echo 0 || echo 1) "$G"
chk "9m ledger answers liệt kê mục chưa xử lý" $($CLI ledger answers | grep -q 'q-xss' && echo 0 || echo 1)
chk "9n trang hiển thị câu trả lời đã escape + cờ manager chưa xử lý" $(P=$(curl -s -b $J $U/ledger); echo "$P" | grep -q 'Chọn (b) &lt;đã duyệt&gt;' && echo "$P" | grep -q 'manager chưa xử lý' && echo 0 || echo 1)
sleep 2
NI=$(rcx XRANGE bus:inbox:boss-mgr@ccam - + | tr '\n' ' ')
NS=$(echo "$NI" | sed -n 's/.* subj \([A-Za-z0-9+\/=]*\) .*/\1/p' | head -1 | base64 -d 2>/dev/null)
chk "9o báo manager qua bus INFO kèm id + tiêu đề (không kèm nội dung trả lời)" $(echo "$NI" | grep -q 'type INFO' && echo "$NS" | grep -q 'q-xss' && echo "$NS" | grep -q 'Q-XSS' && ! echo "$NS$NI" | grep -q 'duyệt' && echo 0 || echo 1) "NS=$NS"
$CLI ledger handled q-xss >/dev/null
chk "9p handled ⇒ không còn trong answers" $($CLI ledger answers | grep -q 'q-xss' && echo 1 || echo 0)
chk "9q mục done không nhận trả lời (400)" $([ "$(code -b $J -H "Origin: $U" --data-urlencode 'id=q-done' --data-urlencode 'answer=x' --data-urlencode "csrf=$CSRF" $U/ledger/answer)" = 400 ] && echo 0 || echo 1)
chk "9r id lạ → 404" $([ "$(code -b $J -H "Origin: $U" --data-urlencode 'id=khong-co' --data-urlencode 'answer=x' --data-urlencode "csrf=$CSRF" $U/ledger/answer)" = 404 ] && echo 0 || echo 1)
chk "9s câu trả lời rỗng/quá dài → 400" $([ "$(code -b $J -H "Origin: $U" --data-urlencode 'id=q-xss' --data-urlencode 'answer= ' --data-urlencode "csrf=$CSRF" $U/ledger/answer)" = 400 ] && echo 0 || echo 1)
echo '{"suggest":"gợi ý mới","progress":["a","b"]}' | $CLI ledger update q-xss --json - >/dev/null
G=$($CLI ledger get q-xss)
chk "9t CLI update gộp field, giữ answer" $(echo "$G" | python3 -I -c "import json,sys;d=json.load(sys.stdin);sys.exit(0 if d['suggest']=='gợi ý mới' and d['answer'] and d['title'] else 1)" && echo 0 || echo 1)
chk "9u CLI list --status lọc đúng" $([ "$($CLI ledger list --status done | grep -c .)" -ge 22 ] && echo 0 || echo 1) "$($CLI ledger list --status done | grep -c .)"
chk "9v CLI từ chối status lạ" $(echo '{"status":"xyz"}' | $CLI ledger update q-xss --json - 2>&1 | grep -q 'lỗi' && echo 0 || echo 1)
chk "9w sổ 0600 trong thư mục 0700, tách khỏi chỉ mục FTS" $([ "$(stat -c %a $W/led/ledger.sqlite)" = 600 ] && [ "$(stat -c %a $W/led)" = 700 ] && [ "$W/led/ledger.sqlite" != "$CSB_WEB_DB" ] && echo 0 || echo 1)
chk "9x sổ không nằm trong Redis (trả lời không ghi key bus:ledger*)" $([ -z "$(rcx --scan --pattern '*ledger*')" ] && echo 0 || echo 1)
chk "9y /ledger?ok= phản chiếu đã escape" $(curl -s -b $J "$U/ledger?ok=%3Cscript%3E" | grep -q '<script>' && echo 1 || echo 0)

# ---- 12. WEB-UI-V2: trang /task?id=, đã làm bao lâu, màu vượt ước, giờ tương đối, badge sổ việc, lọc live
add mgr@ccam bob@ccam TASK T-2 "việc T-2" "Nội dung đầy đủ T-2 dòng 1
dòng 2 <b>không escape</b> nhánh feat/x-1 sha 1234abcd"
add bob@ccam mgr@ccam ACK T-2 "[ACK] ước 40p" "nhận, ước 40p"
rcx HSET bus:task:T-2 assignee bob@ccam status doing assigned_at $((NOW-5500)) ack_at $((NOW-5400)) creator mgr@ccam desc "$(b64 'ngắn')" >/dev/null; rcx ZADD bus:tasks $NOW T-2 >/dev/null
rcx HSET bus:task:T-3 assignee bob@ccam status doing assigned_at $((NOW-600)) ack_at $((NOW-600)) creator mgr@ccam desc "$(b64 'T-3')" >/dev/null; rcx ZADD bus:tasks $NOW T-3 >/dev/null
rcx HSET bus:task:T-4 assignee bob@ccam status done assigned_at $((NOW-7200)) ack_at $((NOW-7200)) updated $((NOW-3600)) creator mgr@ccam desc "$(b64 'T-4')" >/dev/null; rcx ZADD bus:tasks $NOW T-4 >/dev/null
for _ in $(seq 20); do curl -s -b $J "$U/task?id=T-2" | grep -q 'ước 40p' && break; sleep 0.5; done
P2=$(curl -s -b $J "$U/task?id=T-2")
chk "12a /task?id= hiện nội dung TASK gốc đầy đủ (nhiều dòng, escape)" $(echo "$P2" | grep -q 'dòng 2 &lt;b&gt;không escape&lt;/b&gt;' && ! echo "$P2" | grep -q '<b>không escape' && echo 0 || echo 1)
chk "12b người giao → người nhận" $(echo "$P2" | grep -q 'mgr@ccam → bob@ccam' && echo 0 || echo 1)
chk "12c đã làm 1 giờ 30 phút so với ước 40p, vượt 2× ⇒ thẻ over2" $(echo "$P2" | grep -q 'card over2' && echo "$P2" | grep -q '1 giờ 30 phút' && echo "$P2" | grep -q 'ước 40 phút' && echo 0 || echo 1)
chk "12d dòng thời gian có TASK và ACK, giờ tương đối kèm giờ tuyệt đối (title)" $(echo "$P2" | grep -q '<b>TASK</b>' && echo "$P2" | grep -q '<b>ACK</b>' && echo "$P2" | grep -qE "title='[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9:]{8}'" && echo 0 || echo 1)
chk "12e SHA/nhánh nhắc trong tin hiện dạng code" $(echo "$P2" | grep -q '<code>1234abcd</code>' && echo 0 || echo 1)
P3=$(curl -s -b $J "$U/task?id=T-3")
chk "12f việc không có ước: có thẻ thời gian, không tô màu" $(echo "$P3" | grep -q '10 phút' && ! echo "$P3" | grep -q 'card over' && echo 0 || echo 1)
P4=$(curl -s -b $J "$U/task?id=T-4")
chk "12g việc đã xong: tính tới lúc xong (1 giờ 00 phút), nhãn 'xong'" $(echo "$P4" | grep -q '1 giờ 00 phút' && echo "$P4" | grep -q 'Đã làm (xong)' && echo 0 || echo 1)
chk "12h id không tồn tại: 200 + thông báo, không lỗi 500" $([ "$(code -b $J "$U/task?id=KHONG-CO")" = 200 ] && curl -s -b $J "$U/task?id=KHONG-CO" | grep -q 'Không thấy việc' && echo 0 || echo 1)
chk "12i id chứa HTML bị escape trong trang" $(curl -s -b $J "$U/task?id=%3Cscript%3Ex" | grep -q '<script>x' && echo 1 || echo 0)
chk "12j /tasks và /team liên kết sang /task?id=" $(curl -s -b $J $U/tasks | grep -q "href='/task?id=T-2'" && curl -s -b $J $U/team | grep -q "href='/task?id=T-1'" && echo 0 || echo 1)
chk "12k đường dẫn cũ /task/T-1 vẫn dùng được" $([ "$(code -b $J $U/task/T-1)" = 200 ] && echo 0 || echo 1)
chk "12l khung mới: nav cố định, meta viewport, chế độ tối theo hệ thống" $(curl -s -b $J $U/team | grep -q 'prefers-color-scheme:dark' && curl -s -b $J $U/team | grep -q 'position:sticky' && curl -s -b $J $U/team | grep -q 'width=device-width' && echo 0 || echo 1)
chk "12m CSP: script-src 'self' (không inline/CDN), phần còn lại giữ chặt; trang chỉ nạp /static/app.js" $(curl -s -D- -o /dev/null -b $J $U/team | grep -qi "Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'" && [ "$(curl -s -b $J $U/team | grep -o '<script[^>]*>' | sort -u)" = "<script src=/static/app.js defer>" ] && ! curl -s -b $J $U/team | grep -qi 'https\?://\|onclick=\|javascript:' && echo 0 || echo 1)
NB=$(curl -s -b $J $U/team | grep -o "Sổ việc <span class=badge>[0-9]*</span>")
chk "12n badge cạnh 'Sổ việc' = số câu chờ sếp, có trên mọi trang" $(echo "$NB" | grep -q '<span class=badge>[1-9]' && curl -s -b $J $U/tasks | grep -q 'class=badge' && curl -s -b $J $U/log | grep -q 'class=badge' && echo 0 || echo 1) "$NB"

# 12o. batman: ReDoS trong find_estimate — thân TASK 90 KB (base64 < 128 KB: giới hạn một tham số dòng lệnh) toàn dấu cách sau "ước" phải mở /task trong < 3 s (trước sửa: ~40 s)
python3 -I -c "print('ước'+' '*90000+'x')" > "$W/evil.txt"
add bob@ccam eve@ccam TASK T-5 "việc T-5" "$(cat $W/evil.txt)"
rcx HSET bus:task:T-5 assignee eve@ccam status doing assigned_at $((NOW-60)) ack_at $((NOW-60)) desc "$(b64 T-5)" >/dev/null; rcx ZADD bus:tasks $NOW T-5 >/dev/null
INDEXED=1; for _ in $(seq 40); do curl -s -m 30 -b $J "$U/search?q=T-5" | grep -q 'việc T-5' && { INDEXED=0; break; }; sleep 0.5; done
T0=$(date +%s.%N); PG=$(curl -s -m 25 -b $J "$U/task?id=T-5"); T1=$(date +%s.%N)
chk "12o tin 90 KB toàn dấu cách đã được index và /task trả lời nhanh (không ReDoS)" $([ $INDEXED = 0 ] && echo "$PG" | grep -q '<b>TASK</b>' && python3 -I -c "import sys;sys.exit(0 if $T1-$T0<3 else 1)" && echo 0 || echo 1) "indexed=$INDEXED mất $(python3 -I -c "print(round($T1-$T0,2))") s"

# 12p/12q/12r. NIT batman: hai STATUS khác thân cùng giây/subj không bị gộp; cột Watcher ẩn trên mobile; badge có cache nhưng cập nhật sau ≤ TTL
TS=$(date -Is); for B in "thân-một-khác" "thân-hai-khác"; do rcx XADD bus:inbox:mgr@ccam '*' from bob@ccam to mgr@ccam type STATUS task T-6 subj "$(b64 "[STATUS] cùng subj")" body "$(b64 "$B")" ts "$TS" reply_to "" >/dev/null; done
rcx HSET bus:task:T-6 assignee bob@ccam status doing assigned_at $((NOW-60)) desc "$(b64 T-6)" >/dev/null; rcx ZADD bus:tasks $NOW T-6 >/dev/null
for _ in $(seq 20); do curl -s -b $J "$U/task?id=T-6" | grep -q 'Dòng thời gian (2 tin)' && break; sleep 0.5; done
chk "12p hai STATUS cùng subj/giây, khác thân: timeline giữ cả 2" $(curl -s -b $J "$U/task?id=T-6" | grep -q 'Dòng thời gian (2 tin)' && echo 0 || echo 1)
chk "12q cột Watcher của /team có class hide-m (không tràn ngang trên mobile)" $(curl -s -b $J $U/team | grep -q '<th class=hide-m>Watcher' && echo 0 || echo 1)

# ---- 13. WEB-UI-V3: cột Đã làm/Ước/Tin cuối, tô màu, /team.json, app.js, tiêu đề, không rò kết nối
# add TO FROM ...: TASK đi mgr→người làm, ACK đi người làm→mgr
add carol@ccam mgr@ccam TASK T-7 "việc T-7" "x"; add mgr@ccam carol@ccam ACK T-7 "[ACK] ước 60p" "ước 60p"
add dan@ccam mgr@ccam TASK T-8 "việc T-8" "x"; add mgr@ccam dan@ccam ACK T-8 "[ACK] ước 60p" "ước 60p"
add bob@ccam mgr@ccam TASK T-2 "việc T-2" "x"; add mgr@ccam bob@ccam ACK T-2 "[ACK] ước 40p" "ước 40p"
add mgr@ccam bob@ccam STATUS T-2 "[STATUS] đang làm" "x"
for n in bob carol dan; do rcx SET bus:watch:$n@ccam "$(hostname -s):1" EX 600 >/dev/null; done
rcx HSET bus:members bob@ccam worker carol@ccam worker dan@ccam worker '<i id=nm>@ccam' worker >/dev/null
rcx SET 'bus:watch:<i id=nm>@ccam' "$(hostname -s):1" EX 600 >/dev/null
rcx HSET bus:status:bob@ccam state busy task T-2 since $((NOW-5400)) report_at $((NOW-1300)) active_at $((NOW-10)) title "$(b64 'việc <b>bob</b>')" >/dev/null
rcx HSET bus:task:T-7 assignee carol@ccam status doing assigned_at $((NOW-2900)) ack_at $((NOW-2880)) >/dev/null
rcx HSET bus:status:carol@ccam state busy task T-7 since $((NOW-2880)) report_at $((NOW-120)) active_at $((NOW-5)) >/dev/null
rcx HSET bus:task:T-8 assignee dan@ccam status doing assigned_at $((NOW-5720)) ack_at $((NOW-5700)) >/dev/null
rcx ZADD bus:tasks $NOW T-7 $NOW T-8 >/dev/null
rcx HSET bus:status:dan@ccam state busy task T-8 since $((NOW-5700)) report_at $((NOW-1000)) wait review active_at $((NOW-5)) >/dev/null
rcx HSET bus:status:'<i id=nm>@ccam' state blocked task - since $((NOW-100)) report_at $((NOW-50)) >/dev/null
for _ in $(seq 20); do curl -s -b $J "$U/team.json" | grep -q 'ước' ; curl -s -b $J "$U/team.json" | python3 -I -c "import json,sys;d=json.load(sys.stdin);sys.exit(0 if any(r['name']=='dan@ccam' and r['est'] for r in d['rows']) else 1)" && break; sleep 0.5; done
TJ=$(curl -s -b $J "$U/team.json")
pj(){ echo "$TJ" | python3 -I -c "
import json,sys
raw=sys.stdin.read()
try:
    d=json.loads(raw)
except Exception:
    print('KHÔNG PHẢI JSON /team.json — đầu thân:', raw[:300].replace(chr(10),' ')); sys.exit(1)
r={x['name']:x for x in d['rows']}
$1"; }
chk "13a /team.json hợp lệ, Content-Type JSON, cần đăng nhập" $([ "$(code $U/team.json)" = 303 ] && curl -s -D- -o /dev/null -b $J $U/team.json | grep -qi 'Content-Type: application/json' && pj "sys.exit(0 if 'now' in d and 'rows' in d else 1)" && echo 0 || echo 1)
chk "13b bob: ước 40p, đã làm ≥90p ⇒ tỉ lệ ≥2 ⇒ ô Ước p-bad; tin cuối >20p ⇒ trễ" $(curl -s -b $J $U/team | grep -o "pill p-bad ratio[^>]*data-est='2400'" | grep -q . && pj "sys.exit(0 if r['bob@ccam']['late'] and r['bob@ccam']['items'][0]['est']==2400 else 1)" && echo 0 || echo 1)
chk "13c carol: 48p/60p = 0,8× ⇒ p-ok; dan: 95p/60p = 1,6× ⇒ p-warn" $(P=$(curl -s -b $J $U/team); echo "$P" | grep -q "pill p-ok ratio[^>]*data-est='3600'" && echo "$P" | grep -q "pill p-warn ratio[^>]*data-est='3600'" && echo 0 || echo 1)
chk "13d nhãn trạng thái: đang làm / chờ review / kẹt / rảnh" $(pj "sys.exit(0 if r['carol@ccam']['label']=='đang làm' and r['dan@ccam']['label']=='chờ review' and r['<i id=nm>@ccam']['label']=='kẹt' and r['alice@ccam']['label']=='đang làm' else 1)" && echo 0 || echo 1)
chk "13e cột Tin cuối: loại tin + tuổi; tô vàng/đỏ theo 15p/20p (dan 1000s ⇒ vàng)" $(P=$(curl -s -b $J $U/team); echo "$P" | grep -q "lastmsg p-warn" && echo "$P" | grep -q "lastmsg p-bad" && echo 0 || echo 1)
chk "13f ô Đã làm có data-t0 để đồng hồ chạy từng giây" $(curl -s -b $J $U/team | grep -q "class=tick data-t0='[0-9]*' data-mode=dur" && echo 0 || echo 1)
chk "13g XSS: tên/tiêu đề độc được escape trong HTML; trong JSON giữ nguyên chuỗi (client dùng textContent)" $(P=$(curl -s -b $J $U/team); ! echo "$P" | grep -q '<i id=nm>' && echo "$P" | grep -q '&lt;i id=nm&gt;' && ! echo "$P" | grep -q '<b>bob</b>' && pj "sys.exit(0 if '<i id=nm>@ccam' in r else 1)" && echo 0 || echo 1)
APP=$(curl -s -b $J $U/static/app.js)
chk "13h /static/app.js: cần đăng nhập, JS đúng loại, KHÔNG innerHTML/eval/document.write/outerHTML" $([ "$(code $U/static/app.js)" = 303 ] && curl -s -D- -o /dev/null -b $J $U/static/app.js | grep -qi 'Content-Type: application/javascript' && ! echo "$APP" | grep -qE 'innerHTML|outerHTML|insertAdjacentHTML|eval\(|new Function|document\.write' && echo 0 || echo 1)
chk "13i tiêu đề tab '(badge) Đội — n trễ' (HTML và JSON)" $(curl -s -b $J $U/team | grep -o '<title>[^<]*' | grep -q '^<title>([0-9]*) Đội — [0-9]* trễ' && pj "sys.exit(0 if d['title'].startswith('(') and 'trễ' in d['title'] else 1)" && echo 0 || echo 1) "$(curl -s -b $J $U/team | grep -o '<title>[^<]*')"
chk "13j fallback không JS: <noscript> refresh 15 s; bảng vẫn dựng sẵn" $(P=$(curl -s -b $J $U/team); echo "$P" | grep -q '<noscript><meta http-equiv=refresh content=15></noscript>' && echo "$P" | grep -q 'bob@ccam' && echo 0 || echo 1)
chk "13k trang không dùng JS (nhật ký) không nạp script" $(! curl -s -b $J $U/log | grep -q '<script' && echo 0 || echo 1)
FD0=$(ls /proc/$SP/fd | wc -l); for _ in $(seq 60); do curl -s -o /dev/null -b $J "$U/team.json?all=1"; done; sleep 1; FD1=$(ls /proc/$SP/fd | wc -l)
chk "13l 60 lượt poll /team.json không rò kết nối (fd không tăng quá 3)" $([ $((FD1-FD0)) -le 3 ] && echo 0 || echo 1) "fd $FD0→$FD1"
chk "13m /team.json?all=1 gồm cả phiên offline; mặc định chỉ sống" $(curl -s -b $J "$U/team.json?all=1" | grep -q 'dead@ccam' && ! echo "$TJ" | grep -q 'dead@ccam' && echo 0 || echo 1)

# ---- 14. Chrome thật (CDP): JS chạy, đồng hồ từng giây, poll thay dòng, không lỗi/CSP; bỏ qua nếu không có Chrome hoặc node
CHROME=$(command -v google-chrome || command -v chromium || command -v chromium-browser); NODE=$(command -v node)
if [ -n "$CHROME" ] && [ -n "$NODE" ]; then
  CK=$(awk '$6=="csb"{print $7}' $J)
  BR=$(timeout 90 "$NODE" "$HERE/browser_check.js" "$U" "$CK" "$CHROME" 2>&1)
  chk "14a Chrome thật: đồng hồ đếm từng giây, poll thay dòng bảng, tiêu đề, không lỗi JS/CSP" $(echo "$BR" | grep -q '"ok":true' && echo 0 || echo 1) "$BR"
  chk "14b Chrome thật: chỉ nạp /static/app.js, không script inline" $(echo "$BR" | grep -q '"scripts":"/static/app.js|0"' && echo 0 || echo 1) "$BR"
  BT=$(timeout 120 "$NODE" "$HERE/browser_check.js" "$U" "$CK" "$CHROME" tasks 2>&1)
  chk "14d Chrome thật: /tasks lọc tức thì không tải lại, URL cập nhật, sắp xếp bằng tiêu đề, yêu cầu chậm tới SAU không ghi đè (B1)" $(echo "$BT" | grep -q '"ok":true' && echo 0 || echo 1) "$BT"
  for _ in $(seq 20); do [ -z "$(ps -eo args | grep '[c]sb-bc-')" ] && break; sleep 0.5; done   # Chrome thoát chậm: chờ tới 10 s (batman v4)
  chk "14c không sót Chrome của lượt này" $([ -z "$(ps -eo args | grep '[c]sb-bc-')" ] && echo 0 || echo 1)
else echo "SKIP  14 (không có Chrome hoặc node) — không tính là đạt"; fi

# ---- 15. Trạng thái SUY TỪ TIN: việc mở = TASK/REVIEW-REQ nhận mà chưa DONE/REVIEW/HUỶ; tự khai sai thì cờ
for k in R-A R-B R-C; do add opus@ccam mgr@ccam REVIEW-REQ $k "[REVIEW-REQ] $k" "xem $k"; done
add mgr@ccam opus@ccam REVIEW R-A "[REVIEW] R-A ĐẠT" "ok"
rcx HSET bus:members opus@ccam reviewer >/dev/null; rcx SET bus:watch:opus@ccam "$(hostname -s):1" EX 600 >/dev/null
rcx HSET bus:status:opus@ccam state idle since $((NOW-4000)) >/dev/null
# chờ ĐÚNG điều kiện (opus 15a): R-A đã đóng bởi REVIEW, R-C còn mở — không chỉ chờ chuỗi 'R-C' xuất hiện
for _ in $(seq 40); do curl -s -b $J "$U/team.json" | python3 -I -c "import json,sys;d=json.load(sys.stdin);k=[i['key'] for x in d['rows'] if x['name']=='opus@ccam' for i in x['items']];sys.exit(0 if sorted(k)==['R-B','R-C'] else 1)" && break; sleep 0.5; done
TJ=$(curl -s -b $J "$U/team.json")
chk "15a opus nhận 3 REVIEW-REQ, gửi 1 REVIEW ⇒ còn 2 việc mở (R-B, R-C), không có R-A" $(pj "sys.exit(0 if sorted(i['key'] for i in r['opus@ccam']['items'])==['R-B','R-C'] else 1)" && echo 0 || echo 1)
chk "15b tự khai idle nhưng có việc mở ⇒ 'đang làm (suy từ tin)' + cờ 'khai sai: idle'" $(pj "o=r['opus@ccam'];sys.exit(0 if o['label']=='đang làm (suy từ tin)' and o['flag']=='khai sai: idle' else 1)" && curl -s -b $J $U/team | grep -q 'khai sai: idle' && echo 0 || echo 1)
add opus@ccam mgr@ccam INFO "" "HUỶ R-B: đã chuyển người" "đóng thủ công"
for _ in $(seq 20); do curl -s -b $J "$U/team.json" | python3 -I -c "import json,sys;d=json.load(sys.stdin);sys.exit(0 if len([i for x in d['rows'] if x['name']=='opus@ccam' for i in x['items']])==1 else 1)" && break; sleep 0.5; done
TJ=$(curl -s -b $J "$U/team.json")
chk "15c INFO 'HUỶ R-B' đóng việc R-B ⇒ còn R-C" $(pj "sys.exit(0 if [i['key'] for i in r['opus@ccam']['items']]==['R-C'] else 1)" && echo 0 || echo 1)
rcx HSET bus:task:R-C status done >/dev/null
TJ=$(curl -s -b $J "$U/team.json")
chk "15d bus:task:R-C status=done (task done) ⇒ hết việc mở, idle thật ⇒ nhãn 'rảnh', không cờ" $(pj "o=r['opus@ccam'];sys.exit(0 if o['items']==[] and o['label']=='rảnh' and o['flag']=='' else 1)" && echo 0 || echo 1)
rcx HSET bus:status:eve@ccam state busy since $((NOW-4000)) >/dev/null; rcx SET bus:watch:eve@ccam "$(hostname -s):1" EX 600 >/dev/null; rcx HSET bus:members eve@ccam worker >/dev/null
TJ=$(curl -s -b $J "$U/team.json")
chk "15e tự khai busy >30p mà không có việc mở ⇒ cờ 'khai busy không có việc'" $(pj "e=r['eve@ccam'];sys.exit(0 if e['flag']=='khai busy không có việc' and e['items']==[] else 1)" && echo 0 || echo 1)
chk "15f nhiều việc mở: hiện tất cả, mới nhất trước (alice có T-1)" $(pj "sys.exit(0 if r['alice@ccam']['items'] and r['alice@ccam']['items'][0]['key']=='T-1' else 1)" && echo 0 || echo 1)

# ---- 19. BUS-WEB-OPEN-INFER-FIX (sếp 17/11): việc mở suy từ tin phải đóng theo cách đội thật sự đóng việc
mk(){ rcx HSET bus:members "$1" "$2" >/dev/null; rcx SET "bus:watch:$1" "$(hostname -s):1" EX 600 >/dev/null; [ -n "${3:-}" ] && rcx HSET "bus:status:$1" state "$3" since "${4:-$NOW}" >/dev/null; }
addold(){ rcx XADD "bus:inbox:$1" '*' from "$2" to "$1" type "$3" task "$4" subj "$(b64 "$5")" body "$(b64 "x")" ts "$(date -Is -d "$6")" reply_to "" >/dev/null; }
tj(){ for _ in $(seq 20); do TJ=$(curl -s -b $J "$U/team.json"); echo "$TJ" | grep -q "$1" && break; sleep 0.5; done; }
keys(){ pj "print(' '.join(sorted(i['key'] for i in r['$1']['items'])))"; }
mk idl@ccam worker; for k in X-1 X-2; do add idl@ccam mgr@ccam TASK $k "[TASK] $k" "làm $k"; done
sleep 1; for k in X-1 X-2; do add mgr@ccam idl@ccam ACK $k "ACK $k" "nhận"; done
sleep 2; rcx HSET bus:status:idl@ccam state idle since $(date +%s) >/dev/null; sleep 1; tj 'idl@ccam'; sleep 6
TJ=$(curl -s -b $J "$U/team.json")
chk "19a khai idle sau khi nhận 2 TASK ⇒ không còn việc mở, nhãn 'rảnh', không cờ" $(pj "o=r['idl@ccam'];sys.exit(0 if o['items']==[] and o['label']=='rảnh' and o['flag']=='' else 1)" && echo 0 || echo 1) "$(keys idl@ccam)"
add idl@ccam mgr@ccam TASK X-3 "[TASK] X-3" "việc mới sau idle"; sleep 6; TJ=$(curl -s -b $J "$U/team.json")
chk "19b TASK nhận SAU lần khai idle vẫn mở (chỉ X-3)" $([ "$(keys idl@ccam)" = "X-3" ] && echo 0 || echo 1) "$(keys idl@ccam)"
add idl@ccam mgr@ccam DONE X-3 "[DONE] X-3 đã gộp" "gộp xong"; sleep 6; TJ=$(curl -s -b $J "$U/team.json")
chk "19c NHẬN DONE task=X-3 (manager gộp) ⇒ đóng X-3" $([ -z "$(keys idl@ccam)" ] && echo 0 || echo 1) "$(keys idl@ccam)"
mk rv@ccam reviewer busy $NOW; for k in Y-1 Y-2 Y-3; do add rv@ccam wk@ccam REVIEW-REQ $k "[REVIEW-REQ] $k" "xem"; done
add wk@ccam rv@ccam INFO Y-1 "Y-1 verdict ok" "ok"; add wk@ccam rv@ccam ANSWER Y-2 "Y-2 trả lời" "ok"
sleep 6; TJ=$(curl -s -b $J "$U/team.json")
chk "19d reviewer: INFO/ANSWER cùng task=K đóng REVIEW-REQ; Y-3 chưa trả lời còn mở" $([ "$(keys rv@ccam)" = "Y-3" ] && echo 0 || echo 1) "$(keys rv@ccam)"
mk wk2@ccam worker busy $NOW; add wk2@ccam mgr@ccam TASK Z-1 "[TASK] Z-1" "a"; add wk2@ccam mgr@ccam TASK Z-2 "[TASK] Z-2" "b"
add mgr@ccam wk2@ccam INFO Z-1 "Z-1 xong: kết quả đo" "ok"; add mgr@ccam wk2@ccam INFO Z-2 "Z-2 đang làm tiếp" "chưa"
sleep 6; TJ=$(curl -s -b $J "$U/team.json")
chk "19e worker báo INFO 'xong' (không DONE) đóng TASK Z-1; INFO không chữ kết thúc không đóng Z-2" $([ "$(keys wk2@ccam)" = "Z-2" ] && echo 0 || echo 1) "$(keys wk2@ccam)"
mk mg2@ccam manager idle $((NOW-86400)); add mg2@ccam wk3@ccam REVIEW-REQ W-1 "[REVIEW-REQ] W-1" "xin gộp"; add wk3@ccam zz@ccam DONE W-1 "[DONE] W-1" "đã gộp"
addold mg2@ccam wk3@ccam REVIEW-REQ K-old "[REVIEW-REQ] K-old" "2 giờ trước" "-2 hours"; add mg2@ccam wk3@ccam REVIEW-REQ K-new "[REVIEW-REQ] K-new" "vừa nhận"
sleep 6; TJ=$(curl -s -b $J "$U/team.json")
chk "19f manager idle từ lâu: REVIEW-REQ có DONE cùng task của người khác (W-1) và tin cũ >30p (K-old) không liệt kê; tin mới (K-new) còn" $([ "$(keys mg2@ccam)" = "K-new" ] && echo 0 || echo 1) "$(keys mg2@ccam)"

# 19g/19h (chu-chu: phiên busy thật chỉ làm 1 việc): việc bị THAY THẾ + việc đang khai luôn hiện đầu
mk wk4@ccam worker busy $NOW; rcx HSET bus:status:wk4@ccam task Q-2 >/dev/null
add wk4@ccam mgr@ccam TASK Q-1 "[TASK] Q-1" "a"; sleep 1; add mgr@ccam wk4@ccam ACK Q-1 "ACK Q-1" "nhận"; sleep 1
add wk4@ccam mgr@ccam TASK Q-3 "[TASK] Q-3" "c"; add mgr@ccam wk4@ccam ACK Q-3 "ACK Q-3" "nhận"; sleep 1
add wk4@ccam mgr@ccam TASK Q-2 "[TASK] Q-2" "b"; add mgr@ccam wk4@ccam ACK Q-2 "ACK Q-2" "nhận"; sleep 1
add wk4@ccam mgr@ccam INFO Q-3 "Q-3 thêm thông tin" "vẫn còn tin về Q-3 sau ACK Q-2"
add wk4@ccam mgr@ccam TASK Q-9 "[TASK] Q-9" "d"; add mgr@ccam wk4@ccam REVIEW-REQ Q-9 "[REVIEW-REQ] Q-9" "đã gửi review"
rcx HSET bus:status:wk4@ccam task Q-9 >/dev/null
sleep 6; TJ=$(curl -s -b $J "$U/team.json")
chk "19g TASK bị thay thế (Q-1: ACK Q-2/Q-3 sau đó, không còn tin về Q-1) đóng; Q-3 còn tin sau ACK Q-2 thì giữ" $(pj "k=[i['key'] for i in r['wk4@ccam']['items']];sys.exit(0 if 'Q-1' not in k and 'Q-3' in k else 1)" && echo 0 || echo 1) "$(keys wk4@ccam)"
chk "19h việc đang khai (status -k Q-9) luôn hiện và đứng đầu dù đã gửi REVIEW-REQ" $(pj "k=[i['key'] for i in r['wk4@ccam']['items']];sys.exit(0 if k and k[0]=='Q-9' else 1)" && echo 0 || echo 1) "$(pj "print([i['key'] for i in r['wk4@ccam']['items']])")"

# 19i/19j (batman): INFO phủ định không đóng việc; TASK chưa ACK vẫn hiện dù phiên khai idle; 19h ghim thứ tự (khai K CŨ hơn việc khác)
mk wk5@ccam worker busy $NOW
for k in N-1 N-2 N-3 N-4; do add wk5@ccam mgr@ccam TASK $k "[TASK] $k" "việc $k"; done
add mgr@ccam wk5@ccam INFO N-1 "N-1 chưa xong, đang kẹt" "chưa"; add mgr@ccam wk5@ccam INFO N-2 "N-2 KHÔNG ĐẠT: sai 2 chỗ" "chưa"; add mgr@ccam wk5@ccam INFO N-3 "N-3 xong: đã đo" "xong"
rcx HSET bus:status:wk5@ccam task N-1 >/dev/null
sleep 6; TJ=$(curl -s -b $J "$U/team.json")
chk "19i INFO 'chưa xong'/'KHÔNG ĐẠT' KHÔNG đóng (N-1, N-2 còn), 'xong: đã đo' đóng N-3; việc đang khai N-1 (cũ nhất) đứng đầu" $(pj "k=[i['key'] for i in r['wk5@ccam']['items']];sys.exit(0 if k[0]=='N-1' and 'N-2' in k and 'N-3' not in k else 1)" && echo 0 || echo 1) "$(pj "print([i['key'] for i in r['wk5@ccam']['items']])")"
mk wk6@ccam worker idle $((NOW-5)); sleep 1; add wk6@ccam mgr@ccam TASK U-1 "[TASK] U-1" "chưa ACK"; rcx HSET bus:status:wk6@ccam state idle since $(( $(date +%s) + 3 )) >/dev/null
sleep 6; TJ=$(curl -s -b $J "$U/team.json")
chk "19j TASK chưa ACK nhận trước lần khai idle vẫn hiện, nhãn 'TASK · chưa ACK' (cờ 'khai sai: idle' còn)" $(pj "o=r['wk6@ccam'];sys.exit(0 if [i['key'] for i in o['items']]==['U-1'] and o['items'][0]['kind']=='TASK · chưa ACK' and o['flag']=='khai sai: idle' else 1)" && echo 0 || echo 1) "$(pj "print(r['wk6@ccam']['items'], r['wk6@ccam']['flag'])")"

# 19k/19l (batman v4): kết quả có x/y ('PASS 139/139') phải ĐÓNG việc; tiến độ phần 'xong phần 1/3' thì KHÔNG
mk wk7@ccam worker busy $NOW
for k in P-1 P-2 P-3; do add wk7@ccam mgr@ccam TASK $k "[TASK] $k" "việc $k"; done
sleep 1; for k in P-1 P-2 P-3; do add mgr@ccam wk7@ccam ACK $k "ACK $k" "nhận"; done
add mgr@ccam wk7@ccam INFO P-1 "R-1 PASS 139/139" "kết quả"
add mgr@ccam wk7@ccam INFO P-2 "xong phần 1/3" "tiến độ"
add mgr@ccam wk7@ccam INFO P-3 "DONE: bước 3 hoàn tất" "xong"
sleep 6; TJ=$(curl -s -b $J "$U/team.json")
chk "19k 'PASS 139/139' và 'DONE: bước 3 hoàn tất' đóng việc; 'xong phần 1/3' còn mở" $(pj "k=[i['key'] for i in r['wk7@ccam']['items']];sys.exit(0 if k==['P-2'] else 1)" && echo 0 || echo 1) "$(pj "print([i['key'] for i in r['wk7@ccam']['items']])")"

# 19m (nợ opus/chu-chu): 'hoàn thành phần X' KHÔNG số/không hoàn tất ⇒ KHÔNG đóng; 'hoàn thành bước cuối' và 'hoàn thành phần B1 hoàn tất' ⇒ đóng
mk wk8@ccam worker busy $NOW
for k in V-1 V-2 V-3 V-4; do add wk8@ccam mgr@ccam TASK $k "[TASK] $k" "việc $k"; done
sleep 1; for k in V-1 V-2 V-3 V-4; do add mgr@ccam wk8@ccam ACK $k "ACK $k" "nhận"; done
add mgr@ccam wk8@ccam INFO V-1 "hoàn thành phần B1" "tiến độ"
add mgr@ccam wk8@ccam INFO V-2 "hoàn thành bước cuối" "kết quả"
add mgr@ccam wk8@ccam INFO V-3 "xong phần B2" "tiến độ"
add mgr@ccam wk8@ccam INFO V-4 "hoàn thành phần B1 hoàn tất" "kết quả"
sleep 6; TJ=$(curl -s -b $J "$U/team.json")
chk "19m 'hoàn thành phần B1' và 'xong phần B2' còn mở; 'hoàn thành bước cuối' và 'hoàn thành phần B1 hoàn tất' đóng" $(pj "k=sorted(i['key'] for i in r['wk8@ccam']['items']);sys.exit(0 if k==['V-1','V-3'] else 1)" && echo 0 || echo 1) "$(pj "print(sorted(i['key'] for i in r['wk8@ccam']['items']))")"

# ---- 16. /tasks: sắp xếp + lọc trên URL (allowlist), mặc định việc mở trễ nhất trước, escape
rows(){ curl -s -b $J "$U/tasks$1" | grep -o "task?id=[^']*'><b>" | sed "s/task?id=//; s/'><b>//" | paste -sd' '; }
D=$(rows "")
chk "16a mặc định: việc mở, không có việc đã xong, trễ nhất (T-2: 2,25×) đứng đầu" $([ "${D%% *}" = T-2 ] && ! echo " $D " | grep -q ' T-4 ' && echo 0 || echo 1) "$D"
chk "16b st=done chỉ có việc xong (T-4), không có việc mở" $(X=$(rows "?st=done"); echo " $X " | grep -q ' T-4 ' && ! echo " $X " | grep -q ' T-2 ' && echo 0 || echo 1) "$(rows '?st=done')"
chk "16c st=late2 chỉ T-2; st=late15 gồm T-2 và T-8 (1,6×) nhưng không T-7 (0,8×)" $(A=$(rows "?st=late2"); B=$(rows "?st=late15"); [ "$A" = "T-2" ] && echo " $B " | grep -q ' T-2 ' && echo " $B " | grep -q ' T-8 ' && ! echo " $B " | grep -q ' T-7 ' && echo 0 || echo 1) "late2=$(rows '?st=late2') late15=$(rows '?st=late15')"
chk "16d lọc người nhận who=carol ⇒ chỉ T-7" $([ "$(rows '?who=carol')" = "T-7" ] && echo 0 || echo 1) "$(rows '?who=carol')"
chk "16e lọc chữ: text=T-8 ⇒ T-8; lọc người giao by=mgr@ccam ⇒ chỉ việc có creator đó" $([ "$(rows '?text=T-8')" = "T-8" ] && rows '?by=mgr@ccam' | grep -q 'T-2' && ! rows '?by=mgr@ccam' | grep -q 'T-1' && echo 0 || echo 1)
chk "16f sắp theo người nhận tăng dần: alice (T-1) trước bob (T-2); giảm dần thì ngược lại" $(A=" $(rows '?sort=assignee&dir=asc') "; Z=" $(rows '?sort=assignee&dir=desc') "; python3 -I -c "import sys;a,z=sys.argv[1].split(),sys.argv[2].split();sys.exit(0 if a.index('T-1')<a.index('T-2') and z.index('T-2')<z.index('T-1') else 1)" "$A" "$Z" && echo 0 || echo 1)
chk "16g tham số lạ bị bỏ (allowlist): st=evil sort=';drop' dir=up ⇒ như mặc định" $([ "$(rows '?st=evil&sort=%3Bdrop&dir=up&when=x')" = "$D" ] && echo 0 || echo 1)
chk "16h XSS trong tham số: giá trị được escape trong ô nhập, không chèn thẻ" $(P=$(curl -s -b $J "$U/tasks?who=%3Cscript%3Ex%3C/script%3E&text=%22%3E%3Cimg%20src=x%20onerror=1%3E"); ! echo "$P" | grep -q '<script>x' && ! echo "$P" | grep -q '<img src=x' && echo "$P" | grep -q 'value=.&lt;script&gt;' && echo 0 || echo 1)
chk "16i bộ lọc là form GET; tiêu đề cột có liên kết giữ sort/dir trên URL" $(P=$(curl -s -b $J "$U/tasks?st=all&sort=elapsed&dir=asc"); echo "$P" | grep -q 'method=get action=/tasks' && echo "$P" | grep -q "data-sort=1 href='/tasks?[^']*sort=ratio" && echo "$P" | grep -q "st=all" && echo 0 || echo 1)
chk "16j when=24h giữ việc cập nhật gần đây; when=today hợp lệ" $(rows "?st=all&when=24h" | grep -q 'T-4' && [ "$(code -b $J "$U/tasks?when=today")" = 200 ] && echo 0 || echo 1)
chk "16k không có việc khớp ⇒ thông báo, không lỗi 500" $(curl -s -b $J "$U/tasks?text=khong-co-viec-nao" | grep -q 'không có việc nào khớp' && echo 0 || echo 1)
chk "16l kênh: ch=ccam chỉ việc của người kênh ccam" $(rows '?ch=ccam' | grep -q 'T-1' && echo 0 || echo 1)

# ---- 17. batman V3: giới hạn hàng /tasks, CSP khoá, yêu cầu chậm không ghi đè bảng (Chrome)
python3 -I -c "
import sys
for i in range(350): print('HSET bus:task:BULK-%d assignee bulk@ccam status doing assigned_at %d ack_at %d creator mgr@ccam desc bulk' % (i, $NOW-100, $NOW-100)); print('ZADD bus:tasks %d BULK-%d' % ($NOW, i))
" | docker exec -i "$CT" redis-cli -a testpass --no-auth-warning >/dev/null
sleep 3
PB=$(curl -s -b $J "$U/tasks?who=bulk")
chk "17a /tasks cắt tối đa 300 hàng và báo 'còn k việc nữa'" $([ "$(echo "$PB" | grep -o "task?id=BULK-" | wc -l)" = 300 ] && echo "$PB" | grep -q 'còn 50 việc nữa' && echo "$PB" | grep -q '350 việc' && echo 0 || echo 1) "$(echo "$PB" | grep -o '… còn [0-9]* việc')"
SCSP=$(curl -s -D- -o /dev/null -b $J $U/team | grep -i '^Content-Security-Policy:' | grep -io 'script-src[^;]*')
chk "17b CSP script-src không có 'unsafe-inline'/'unsafe-eval'; có base-uri 'none' và frame-ancestors 'none'" $(! echo "$SCSP" | grep -qi "unsafe-inline\|unsafe-eval" && curl -s -D- -o /dev/null -b $J $U/ledger | grep -qi "base-uri 'none'; frame-ancestors 'none'" && echo 0 || echo 1) "$SCSP"
T0=$(date +%s.%N); PIDS=""; for _ in 1 2 3 4 5; do curl -s -m 30 -o /dev/null -b $J "$U/tasks?st=all" & PIDS="$PIDS $!"; done; wait $PIDS; T1=$(date +%s.%N)   # chỉ chờ 5 curl (wait trần chờ cả máy chủ nền)
chk "17c 5 yêu cầu /tasks song song (350+ việc) xong < 10 s (pipeline HGETALL + ảnh chụp dùng chung)" $(python3 -I -c "import sys;sys.exit(0 if $T1-$T0<10 else 1)" && echo 0 || echo 1) "$(python3 -I -c "print(round($T1-$T0,2))") s"

# ---- 18. Hai dịch vụ web dùng CHUNG một tệp chỉ mục (sự cố 17/11: sync_index OperationalError mỗi 5 s ở cả hai)
SH=$W/shared.sqlite; SPORT1=$(freeport); SPORT2=$(freeport)
CSB_WEB_SYNC_SEC=1 CSB_WEB_DB=$SH python3 -I "$HERE/../web/csbweb.py" --port $SPORT1 >"$W/sh1.log" 2>&1 & SH1=$!
CSB_WEB_SYNC_SEC=1 CSB_WEB_DB=$SH python3 -I "$HERE/../web/csbweb.py" --port $SPORT2 >"$W/sh2.log" 2>&1 & SH2=$!
for i in $(seq 40); do curl -s -o /dev/null http://127.0.0.1:$SPORT1/healthz && curl -s -o /dev/null http://127.0.0.1:$SPORT2/healthz && break; sleep 0.3; done
JS1=$W/cs1; JS2=$W/cs2; curl -s -o /dev/null -c $JS1 -d 'p=pw-test-123' http://127.0.0.1:$SPORT1/login; curl -s -o /dev/null -c $JS2 -d 'p=pw-test-123' http://127.0.0.1:$SPORT2/login
for i in $(seq 150); do add shared-$((i%5)) tester INFO SH-$i "chung $i" "nội dung chung $i"; done
BAD=0; for round in 1 2 3 4 5 6; do
  for PRT in $SPORT1 $SPORT2; do for pg in team tasks "search?q=chung" team.json; do
    c=$(curl -s -m 20 -o /dev/null -w '%{http_code}' -b $([ $PRT = $SPORT1 ] && echo $JS1 || echo $JS2) "http://127.0.0.1:$PRT/$pg"); [ "$c" = 200 ] || { BAD=$((BAD+1)); echo "$round $PRT $pg -> $c" >> "$W/18a-fails.txt"; }; done; done
  sleep 1; done
sleep 3
chk "18a hai máy chủ chung một tệp: mọi trang 200 trong lúc đồng bộ" $([ $BAD = 0 ] && echo 0 || echo 1) "$BAD yêu cầu lỗi: $(head -n 12 "$W/18a-fails.txt" 2>/dev/null | tr '\n' ';')"
chk "18b không có 'sync_index lỗi' (kể cả 'database is locked') ở cả hai log" $(grep -q 'sync_index lỗi' "$W/sh1.log" "$W/sh2.log" && echo 1 || echo 0) "$(grep -h 'sync_index lỗi' $W/sh1.log $W/sh2.log | head -2) | $(uptime | sed 's/.*load/load/') | $(df -h / | tail -1 | awk '{print "đĩa "$5}')"
chk "18c chỉ mục đủ 150 tin chung, không nạp đôi" $([ "$(python3 -I -c "import sqlite3;print(sqlite3.connect('$SH').execute(\"select count(*) from msg where task like 'SH-%'\").fetchone()[0])")" = 150 ] && echo 0 || echo 1)
chk "18d tệp chỉ mục ở chế độ WAL" $([ "$(python3 -I -c "import sqlite3;print(sqlite3.connect('$SH').execute('pragma journal_mode').fetchone()[0])")" = wal ] && echo 0 || echo 1)
kill $SH1 $SH2 2>/dev/null
SCOREPAGE=$(curl -s -b $J $U/scores); chk "21a /scores hiện bảng điểm worker (wk8 có việc trong bộ dữ liệu)" $(echo "$SCOREPAGE" | grep -q "Điểm worker" && echo "$SCOREPAGE" | grep -q "wk8@ccam" && echo 0 || echo 1)
chk "21b /scores chưa đăng nhập ⇒ chuyển hướng" $([ "$(code $U/scores)" = 303 ] && echo 0 || echo 1)
WP=$(curl -s -b $J "$U/worker/wk8@ccam"); chk "21c /worker/wk8@ccam có thành phần điểm và không lộ lỗi" $(echo "$WP" | grep -q 'Thành phần' && echo "$WP" | grep -q 'Thiếu' && echo 0 || echo 1)
chk "21d /worker/<tên lạ> ⇒ thông báo, không 500" $([ "$(code -b $J "$U/worker/khong-co@x")" = 200 ] && echo 0 || echo 1)
# ---- 22. Quota tuần (QUOTA-CARD): mục header trên mọi trang + trang /quota; file thiếu không làm hỏng trang
QP=$(curl -s -b $J $U/quota)
chk "22a /quota: số hiện tại 3%, reset 88% → 0%, reset kế tiếp (ước), câu 'không gồm worker dùng tài khoản khác'" $(echo "$QP" | grep -q '<div class=v>3%</div>' && echo "$QP" | grep -q '(88% → 0%)' && echo "$QP" | grep -q 'Reset kế tiếp (ước)' && echo "$QP" | grep -q 'không gồm</b> worker dùng tài khoản khác' && echo 0 || echo 1) "$(echo "$QP" | head -c 400)"
chk "22b /quota chưa đăng nhập ⇒ chuyển hướng; trang đăng nhập không lộ quota" $([ "$(code $U/quota)" = 303 ] && ! curl -s $U/login | grep -q 'Quota' && echo 0 || echo 1)
HDROK=0; for pg in team tasks search log ledger asks scores quota; do curl -s -b $J "$U/$pg" | grep -q "<a class='qnav[^']*' href=/quota[^>]*><span class='pill p-ok'>Quota tuần 3% (00:06)</span></a>" || { HDROK=1; echo "  thiếu mục quota ở /$pg"; }; done
chk "22c mục 'Quota tuần 3% (00:06)' có trên mọi trang đã đăng nhập" $HDROK
# máy chủ phụ trỏ tới file quota KHÔNG tồn tại (không đụng máy chủ chính)
QPORT=$(freeport); QU=http://127.0.0.1:$QPORT; QJ=$W/cjq
CSB_WEB_QUOTA_LOG=$W/khong-co-quota.log CSB_WEB_SYNC_SEC=60 python3 -I "$HERE/../web/csbweb.py" --port $QPORT >"$W/q.log" 2>&1 & QSP=$!
for i in $(seq 30); do curl -s -o /dev/null $QU/healthz && break; sleep 0.3; done
curl -s -o /dev/null -c $QJ -d 'p=pw-test-123' $QU/login
chk "22d file quota thiếu ⇒ /team và /quota vẫn 200, header 'Quota tuần —'" $([ "$(code -b $QJ $QU/team)" = 200 ] && [ "$(code -b $QJ $QU/quota)" = 200 ] && curl -s -b $QJ $QU/tasks | grep -q 'Quota tuần —' && echo 0 || echo 1)
kill $QSP 2>/dev/null
# ---- 20. Sếp hỏi — đội trả lời (BUS-WEB-BOSS-ANSWERS): CLI ask, /asks, CSRF, escape, seen, đóng, lịch sử, báo bus
# BUS-ASK-ROUTING: câu hỏi phải có đích (owner = boss-mgr@ccam, live, manager); chỉ owner trả lời ⇒ CSB_NAME của phiên test = owner.
mk boss-mgr@ccam manager; export CSB_NAME=boss-mgr@ccam
A1=$($CLI ledger ask new --to boss-mgr@ccam --q "Trạng thái tích hợp platform-be và platform-fe?" --via web 2>/dev/null)   # stdout = id; stderr có dòng "→ giao cho …"
chk "20a CLI ask new tạo a01" $([ "$A1" = a01 ] && echo 0 || echo 1) "$A1"
chk "20b CLI ask list --open thấy a01" $($CLI ledger ask list --open | grep -q '^a01' && echo 0 || echo 1)
chk "20c /asks chưa đăng nhập → chuyển hướng" $([ "$(code $U/asks)" = 303 ] && echo 0 || echo 1)
AP=$(curl -s -b $J $U/asks)
ACSRF=$(echo "$AP" | grep -o "name=csrf value='[0-9a-f]*'" | head -1 | sed "s/.*value='//;s/'//")
chk "20d /asks hiện câu hỏi và form Hỏi mới có CSRF" $(echo "$AP" | grep -q 'Trạng thái tích hợp' && [ ${#ACSRF} = 64 ] && echo 0 || echo 1)
$CLI ledger ask answer a01 --file - <<<'BE: 3 PR đã gộp. <script>alert(9)</script> <b>x</b>' >/dev/null 2>&1
chk "20e CLI answer ghi được" $($CLI ledger ask get a01 | grep -q '"status": "answered"' && echo 0 || echo 1)
chk "20f POST /asks/new không CSRF → 403, không tạo mục" $([ "$(code -b $J -d 'question=khong-csrf' $U/asks/new)" = 403 ] && ! $CLI ledger ask list | grep -q khong-csrf && echo 0 || echo 1)
chk "20g POST /asks/new khác nguồn dù CSRF đúng → 403" $([ "$(code -b $J -H 'Origin: http://evil.example' --data-urlencode 'question=tu-evil' --data-urlencode "csrf=$ACSRF" $U/asks/new)" = 403 ] && echo 0 || echo 1)
D20H=$(curl -s -b $J $U/asks/a01); C20H=$(code -b $J $U/asks/a01); S20H=$($CLI ledger ask get a01 | grep '"status"')
chk "20h mở /asks/a01 → 200, đánh dấu seen, escape XSS, không có <script> thật" $([ "$C20H" = 200 ] && echo "$D20H" | grep -q 'BE: 3 PR' && ! echo "$D20H" | grep -q '<script>alert(9)' && echo "$S20H" | grep -q '"seen"' && echo 0 || echo 1) "code=$C20H status=[$S20H]"
chk "20i POST /asks/new đúng CSRF+nguồn → 303, tạo a02" $([ "$(code -b $J -H "Origin: $U" --data-urlencode 'owner=boss-mgr@ccam' --data-urlencode 'question=Chốt phương án B?' --data-urlencode "csrf=$ACSRF" $U/asks/new)" = 303 ] && $CLI ledger ask get a02 | grep -q 'Chốt phương án B' && echo 0 || echo 1)
chk "20j POST /asks/followup → open + có câu hỏi tiếp" $([ "$(code -b $J -H "Origin: $U" --data-urlencode 'id=a01' --data-urlencode 'question=FE còn màn nào?' --data-urlencode "csrf=$ACSRF" $U/asks/followup)" = 303 ] && $CLI ledger ask get a01 | python3 -I -c "import json,sys;d=json.load(sys.stdin);sys.exit(0 if d['status']=='open' and d['followups'][0]['text']=='FE còn màn nào?' else 1)" && echo 0 || echo 1)
$CLI ledger ask answer a01 --file - <<<'Bản 2: FE còn 2 màn.' >/dev/null 2>&1
chk "20k trả lời khi có câu hỏi tiếp chưa trả lời ⇒ gắn vào câu hỏi tiếp, giữ câu trả lời gốc" $($CLI ledger ask get a01 | python3 -I -c "import json,sys;d=json.load(sys.stdin);sys.exit(0 if d['answer']=='Bản 2: FE còn 2 màn.' or d['answer'].startswith('BE') and d['followups'][0].get('answer')=='Bản 2: FE còn 2 màn.' else 1)" && echo 0 || echo 1)
chk "20l POST /asks/close → closed; sau đó trả lời bị từ chối (exit≠0)" $([ "$(code -b $J -H "Origin: $U" --data-urlencode 'id=a02' --data-urlencode "csrf=$ACSRF" $U/asks/close)" = 303 ] && $CLI ledger ask get a02 | grep -q '"status": "closed"' && ! $CLI ledger ask answer a02 --file - <<<'x' >/dev/null 2>&1 && echo 0 || echo 1)
sleep 2
chk "20m mỗi câu mới/hỏi tiếp báo bus QUESTION tới manager (boss-mgr@ccam)" $($CLI history boss-mgr@ccam 10 2>/dev/null | grep -q 'Sếp hỏi a02' && echo 0 || echo 1)

$CLI ledger ask new --to boss-mgr@ccam --q "Câu mới chưa quá hạn?" --via web >/dev/null 2>&1
rcx_ask(){ python3 -I -c "import sqlite3,os,time;c=sqlite3.connect(os.environ['CSB_LEDGER_DIR']+'/ledger.sqlite');c.execute('UPDATE boss_asks SET asked_ts=? WHERE id=?',(time.time()-1800,'a03'));c.commit()"; }
rcx_ask
$CLI ledger ask new --to boss-mgr@ccam --q "Câu vừa hỏi, chưa quá hạn" --via web >/dev/null 2>&1
chk "20n ask overdue: câu open quá 15p (a03) được nhắc; câu vừa hỏi (a04) không" $($CLI ledger ask overdue | grep -q 'NHẮC: a03' && ! $CLI ledger ask overdue | grep -q 'a04' && echo 0 || echo 1) "$($CLI ledger ask overdue)"

chk "20o trả lời câu hỏi tiếp gắn vào followup, không thay câu trả lời gốc" $(S=$(mktemp -d); CSB_LEDGER_DIR=$S $CLI ledger ask new --to boss-mgr@ccam --q "Gốc?" >/dev/null 2>&1; CSB_LEDGER_DIR=$S $CLI ledger ask answer a01 --file - <<<'Gốc A' >/dev/null 2>&1; CSB_LEDGER_DIR=$S $CLI ledger ask followup a01 --q "Tiếp?" >/dev/null 2>&1; CSB_LEDGER_DIR=$S $CLI ledger ask answer a01 --file - <<<'Trả lời tiếp' >/dev/null 2>&1; CSB_LEDGER_DIR=$S $CLI ledger ask get a01 | python3 -I -c "import json,sys;d=json.load(sys.stdin);sys.exit(0 if d['answer']=='Gốc A' and d['followups'][0]['answer']=='Trả lời tiếp' and d['status']=='answered' else 1)" && echo 0 || echo 1) "gốc/tiếp"
chk "20p migrate_r01: lỗi giữa chừng rồi chạy lại ⇒ giống chạy một lần; chạy thêm không nhân đôi" $(python3 -I "$HERE/migrate_r01_test.py" >/dev/null 2>&1 && echo 0 || echo 1)
chk "20q ask unseen: seen → answered (sửa đánh dấu sai), answered → báo lỗi; alias 'ask list' chạy qua CLI" $(S=$(mktemp -d); export CSB_LEDGER_DIR=$S; $CLI ledger ask new --to boss-mgr@ccam --q "Thử unseen" >/dev/null 2>&1; $CLI ledger ask answer a01 --file - <<<'x' >/dev/null 2>&1; CSB_LEDGER_DIR=$S $CLI ledger ask unseen a01 >/dev/null 2>&1; A=$(CSB_LEDGER_DIR=$S $CLI ledger ask get a01 | python3 -I -c "import json,sys;print(json.load(sys.stdin)['status'])" ); B=$(CSB_LEDGER_DIR=$S $CLI ask list | grep -c '^a01'); [ "$A" = answered ] && [ "$B" = 1 ] && ! CSB_LEDGER_DIR=$S $CLI ledger ask unseen a01 >/dev/null 2>&1 && echo 0 || echo 1) "unseen/alias"
unset CSB_NAME
# 18x (batman v6): HAI máy chủ khởi động ĐỒNG THỜI trên tệp mới và trên tệp đã WAL — cả hai phải lên, không lỗi khoá
for mode in new wal; do
  X18=$W/x18-$mode.sqlite
  if [ $mode = wal ]; then python3 -I -c "import sqlite3;c=sqlite3.connect('$X18');c.execute('pragma journal_mode=WAL');c.execute('create table if not exists z(x)');c.commit()"; fi
  XP1=$(freeport); XP2=$(freeport)
  CSB_WEB_DB=$X18 python3 -I "$HERE/../web/csbweb.py" --port $XP1 >"$W/x18a-$mode.log" 2>&1 & XA=$!
  CSB_WEB_DB=$X18 python3 -I "$HERE/../web/csbweb.py" --port $XP2 >"$W/x18b-$mode.log" 2>&1 & XB=$!
  UP=0; for i in $(seq 80); do c1=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:$XP1/healthz); c2=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:$XP2/healthz); [ "$c1$c2" = 200200 ] && { UP=1; break; }; sleep 0.25; done
  kill $XA $XB 2>/dev/null; wait $XA $XB 2>/dev/null
  chk "18x-$mode hai máy chủ đồng thời trên tệp $mode đều 200, không lỗi khoá" $([ $UP = 1 ] && ! grep -q 'locked\|Traceback' "$W/x18a-$mode.log" "$W/x18b-$mode.log" && echo 0 || echo 1) "$(tail -n 3 "$W/x18a-$mode.log" "$W/x18b-$mode.log" | tr '\n' ' ' | cut -c1-300)"
done

# 18y (chu-chu v7, tất định): kết nối A giữ RESERVED (BEGIN IMMEDIATE + ghi) ⇒ db_open ở B phải đợi busy_timeout rồi THÀNH CÔNG khi A nhả.
# Mã cũ (PRAGMA journal_mode=WAL trực tiếp) ném 'database is locked' ngay (đo: 0,0 s). Đo độc lập, không dựa vào tải máy.
Y18=$W/y18.sqlite; rm -f $Y18*
R18=$(CSB_WEB_DB=$Y18 python3 -I - "$HERE/../web" <<'PY18'
import os, sys, subprocess, time, sqlite3
p = os.environ["CSB_WEB_DB"]
sqlite3.connect(p).execute("create table if not exists t(x)")
holder = subprocess.Popen([sys.executable, "-I", "-c", f"""
import sqlite3,time
c=sqlite3.connect({p!r},isolation_level=None); c.execute('BEGIN IMMEDIATE'); c.execute('INSERT INTO t VALUES(1)')
print('held',flush=True); time.sleep(3); c.execute('COMMIT')"""], stdout=subprocess.PIPE, text=True)
holder.stdout.readline()
sys.path.insert(0, sys.argv[1])
import csbweb
t0 = time.time()
try:
    csbweb.db_open(); print("OK", round(time.time()-t0, 2))
except Exception as e:
    print("ERR", type(e).__name__, e, round(time.time()-t0, 2))
holder.wait()
PY18
)
chk "18y db_open đợi khoá RESERVED rồi thành công (không ném 'database is locked')" $(case "$R18" in OK*) echo 0;; *) echo 1;; esac) "$R18"



# ---- 23. BUS-ASK-ROUTING-1203: hỏi ai thì người ấy trả lời (web: ô chọn + nút Hỏi; CLI: --to/--channel; nhắc; danh tính người trả lời)
# mkw: watcher THẬT (tiến trình có cmdline "… watch TÊN", cha còn sống) để watcher_verdict trả 'live' như ngoài đời; offa: có trong roster, KHÔNG có watcher.
WPIDS=()
mkw(){ rcx HSET bus:members "$1" "$2" >/dev/null; bash -c 'exec -a "csb watch '"$1"'" sleep 900' & WPIDS+=($!); rcx SET "bus:watch:$1" "$(hostname -s):$!" EX 900 >/dev/null; }
mkw mgra@cha manager; mkw mgrb@chb manager; mkw wka@cha worker; rcx HSET bus:members offa@cha worker >/dev/null; sleep 0.3
AP=$(curl -s -b $J $U/asks); AC=$(echo "$AP" | grep -o "name=csrf value='[0-9a-f]*'" | head -1 | sed "s/.*value='//;s/'//")
chk "23a /asks có ô chọn owner (bắt buộc, không chọn sẵn), nhóm theo kênh, mỗi dòng tên — vai — live/offline" $(echo "$AP" | grep -q '<select name=owner required><option value=..>— chọn người được hỏi' && echo "$AP" | grep -q "optgroup label='kênh cha'" && echo "$AP" | grep -q "mgra@cha</option>\|mgra@cha — manager — live" && echo "$AP" | grep -q 'offa@cha — worker — offline — sẽ nhận khi vào lại' && ! echo "$AP" | grep -q ' selected' && echo 0 || echo 1)
N0=$($CLI ledger ask list | wc -l)
chk "23b POST /asks/new thiếu owner ⇒ 400, không tạo câu" $([ "$(code -b $J -H "Origin: $U" --data-urlencode 'question=thiếu đích' --data-urlencode "csrf=$AC" $U/asks/new)" = 400 ] && [ "$($CLI ledger ask list | wc -l)" = "$N0" ] && echo 0 || echo 1)
chk "23c POST /asks/new owner không có trong roster ⇒ 400" $([ "$(code -b $J -H "Origin: $U" --data-urlencode 'owner=ngau-nhien@x' --data-urlencode 'question=lạ' --data-urlencode "csrf=$AC" $U/asks/new)" = 400 ] && [ "$($CLI ledger ask list | wc -l)" = "$N0" ] && echo 0 || echo 1)
LOC=$(curl -s -o /dev/null -D - -b $J -H "Origin: $U" --data-urlencode 'owner=offa@cha' --data-urlencode 'question=Hỏi người offline?' --data-urlencode "csrf=$AC" $U/asks/new | grep -i '^location:' | tr -d '\r' | sed 's/.*asks\///')
chk "23d hỏi đích danh người OFFLINE vẫn được (303); câu open, owner = offa, kênh cha; trang chi tiết ghi 'offline — sẽ nhận khi vào lại'" $(X=$($CLI ledger ask get "$LOC"); echo "$X" | grep -q '"owner": "offa@cha"' && echo "$X" | grep -q '"channel": "cha"' && echo "$X" | grep -q '"status": "open"' && curl -s -b $J "$U/asks/$LOC" | grep -q 'offline — sẽ nhận khi vào lại' && echo 0 || echo 1) "loc=$LOC"
sleep 2
chk "23e tin QUESTION tới ĐÚNG owner (offa xếp hàng trên bus), không gửi tới boss-mgr" $($CLI history offa@cha 10 2>/dev/null | grep -q "Sếp hỏi $LOC" && ! $CLI history boss-mgr@ccam 20 2>/dev/null | grep -q "Sếp hỏi $LOC" && echo 0 || echo 1) "loc=$LOC off=[$($CLI history offa@cha 10 2>&1 | tail -3 | cut -c1-160 | tr "\n" "|")] boss=[$($CLI history boss-mgr@ccam 20 2>&1 | grep -c "Sếp hỏi $LOC")]"
chk "23f /asks?to=NAME chọn sẵn đúng người; /asks?ch=cha chỉ liệt kê câu của kênh cha" $(curl -s -b $J "$U/asks?to=wka@cha" | grep -q "value='wka@cha' selected" && curl -s -b $J "$U/asks?ch=cha" | grep -q 'Hỏi người offline' && ! curl -s -b $J "$U/asks?ch=cha" | grep -q 'Trạng thái tích hợp' && echo 0 || echo 1)
TP=$(curl -s -b $J $U/team)
chk "23g /team: mỗi hàng nút Hỏi trỏ /asks?to=TÊN + hộp thoại có CSRF, owner ẩn, gửi /asks/new" $(echo "$TP" | grep -q "<a class=askbtn data-to='wka@cha' href='/asks?to=wka%40cha'>Hỏi</a>" && echo "$TP" | grep -q '<dialog id=askdlg><form method=post action=/asks/new>' && echo "$TP" | grep -q 'name=owner value=' && echo 0 || echo 1)
$CLI ledger set rq1 --json - >/dev/null <<<'{"n":1,"status":"boss","title":"việc không kênh"}'
chk "23h /ledger: mục cũ nhận kênh/owner mặc định (chu-chu@ccam-platform · kênh ccam-platform)" $(curl -s -b $J $U/ledger | grep -q 'chu-chu@ccam-platform · kênh ccam-platform' && echo 0 || echo 1)
# CLI: phân giải đích
chk "23i CLI --to tên không có trong roster ⇒ từ chối" $(! $CLI ask new --to khong-ai@x --q "q" >/dev/null 2>&1 && echo 0 || echo 1)
chk "23j CLI --channel cha ⇒ manager live duy nhất của kênh (mgra@cha)" $(I=$($CLI ask new --channel cha --q "kênh A?" 2>/dev/null); $CLI ask get "$I" | grep -q '"owner": "mgra@cha"' && echo 0 || echo 1)
chk "23k CLI --to @manager:chb tương đương --channel chb" $(I=$($CLI ask new --to @manager:chb --q "kênh B?" 2>/dev/null); $CLI ask get "$I" | grep -q '"owner": "mgrb@chb"' && echo 0 || echo 1)
chk "23l CLI --channel không có manager live ⇒ từ chối + gợi ý chọn đích danh (không đoán)" $(O=$($CLI ask new --channel chz --q "q" 2>&1); [ $? -ne 0 ] && echo "$O" | grep -q 'họn đích danh' && echo 0 || echo 1)
chk "23m CLI không đích khi bus có >1 manager live ⇒ từ chối" $(! $CLI ask new --q "không đích" >/dev/null 2>&1 && echo 0 || echo 1)
chk "23n CLI --to người offline ⇒ cho gửi, nói 'offline — sẽ nhận khi vào lại'" $(O=$($CLI ask new --to offa@cha --q "q off" 2>&1 >/dev/null); echo "$O" | grep -q 'offline — sẽ nhận khi vào lại' && echo 0 || echo 1)
chk "23n2 CLI ask new có hồ sơ phiên ⇒ gửi QUESTION tới owner (xếp hàng khi offline); owner nhận tin" $(CSB_NAME=wka@cha $CLI ask new --to offa@cha --q "tin xếp hàng?" >/dev/null 2>&1; sleep 1; [ "$($CLI history offa@cha 20 2>/dev/null | grep -c 'Câu hỏi giao cho offa@cha')" -ge 1 ] && echo 0 || echo 1) "$($CLI history offa@cha 5 2>&1 | tail -2 | cut -c1-200 | tr '\n' '|')"
mkw mgra2@cha manager; sleep 0.3   # ngoài $(...) để tiến trình canh có cha còn sống ('live')
chk "23o CLI --channel cha có 2 manager live ⇒ từ chối liệt kê" $(O=$($CLI ask new --channel cha --q "q" 2>&1); [ $? -ne 0 ] && echo "$O" | grep -q 'manager live' && echo 0 || echo 1)
kill "${WPIDS[-1]}" 2>/dev/null; rcx DEL bus:watch:mgra2@cha >/dev/null
# danh tính người trả lời: lấy từ hồ sơ phiên (CSB_NAME), không tin --by
AQ=$($CLI ask new --to mgra@cha --q "ai trả lời?" 2>/dev/null)
chk "23p người khác owner dùng 'ask answer' ⇒ bị từ chối (exit≠0), answered_by không đổi" $(! CSB_NAME=wka@cha $CLI ask answer "$AQ" --by mgra@cha --file - <<<'mạo danh' >/dev/null 2>&1 && $CLI ask get "$AQ" | grep -q '"status": "open"' && echo 0 || echo 1)
chk "23q owner (theo hồ sơ phiên) trả lời được; --by tay bị bỏ qua (ghi theo hồ sơ)" $(CSB_NAME=mgra@cha $CLI ask answer "$AQ" --by ai-do@x --file - <<<'ok' >/dev/null 2>&1 && $CLI ask get "$AQ" | grep -q '"answered_by": "mgra@cha"' && echo 0 || echo 1)
chk "23r --as-other cần lý do + --by, ghi nhật ký (log) rồi mới cho trả lời" $(! CSB_NAME=wka@cha $CLI ask answer "$AQ" --as-other "mgr nghỉ" --file - <<<'x' >/dev/null 2>&1 && CSB_NAME=wka@cha $CLI ask answer "$AQ" --as-other "mgr nghỉ" --by mgra@cha --file - <<<'thay mgr' >/dev/null 2>&1 && $CLI ask get "$AQ" | grep -q '"answered_by": "mgra@cha"' && $CLI log 20 2>/dev/null | grep -q 'ask-as-other' && echo 0 || echo 1)
chk "23s người khác góp ý bằng 'ask note' (ghi tên theo hồ sơ), không đổi trạng thái" $(AQ2=$($CLI ask new --to mgra@cha --q "góp ý?" 2>/dev/null); CSB_NAME=wka@cha $CLI ask note "$AQ2" --file - <<<'ý mình' >/dev/null 2>&1 && $CLI ask get "$AQ2" | python3 -I -c "import json,sys;d=json.load(sys.stdin);sys.exit(0 if d['status']=='open' and d['notes'][0]['by']=='wka@cha' else 1)" && echo 0 || echo 1)
# nhắc đúng người
python3 -I -c "import sqlite3,os,time;c=sqlite3.connect(os.environ['CSB_LEDGER_DIR']+'/ledger.sqlite');c.execute(\"UPDATE boss_asks SET asked_ts=? WHERE status='open'\",(time.time()-3600,));c.commit()"
chk "23t overdue --me: mgrb chỉ nhận câu của mình (không nhận câu của mgra/offa)" $(O=$($CLI ask overdue --me mgrb@chb); echo "$O" | grep -q 'hỏi mgrb@chb' && ! echo "$O" | grep -q 'hỏi mgra@cha' && ! echo "$O" | grep -q 'hỏi offa@cha' && echo 0 || echo 1)
chk "23u overdue manager kênh cha (--chan): thêm câu owner offa (không live); câu của mgra (live) không bị nhắc hai lần, owner live khác kênh không nhắc" $(O=$($CLI ask overdue --me mgra2@cha --chan cha); echo "$O" | grep -q 'hỏi offa@cha' && ! echo "$O" | grep -q 'hỏi mgra@cha' && ! echo "$O" | grep -q 'hỏi mgrb@chb' && echo 0 || echo 1)
# bus-wide đúng 1 manager live ⇒ cho hỏi không đích
for k in $(rcx --scan --pattern 'bus:watch:*'); do case "$k" in bus:watch:mgra@cha) ;; *) rcx DEL "$k" >/dev/null ;; esac; done
chk "23v không đích nhưng bus có ĐÚNG 1 manager live ⇒ giao cho manager đó" $(I=$($CLI ask new --q "một manager" 2>/dev/null); $CLI ask get "$I" | grep -q '"owner": "mgra@cha"' && echo 0 || echo 1)
kill "${WPIDS[@]}" 2>/dev/null

echo; echo "== $pass pass, $fail fail =="; [ $fail -eq 0 ]
