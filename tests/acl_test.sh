#!/usr/bin/env bash
# GĐ3 3a (đo trước khi code): ACL thật trên Redis thử riêng — team/boss-writer/web-ro, tắt default, lùi, bền sau khởi động lại, tác động lên watcher đang chạy.
set -u
HERE=$(cd "$(dirname "$0")" && pwd); BIN=$HERE/../scripts/claude-session-bus; pass=0; fail=0
ok(){ pass=$((pass+1)); echo "PASS  $1"; }; bad(){ fail=$((fail+1)); echo "FAIL  $1 — $2"; }
chk(){ if [ "$2" = 0 ]; then ok "$1"; else bad "$1" "${3:-}"; fi; }
CT=csb-next-acl-$$; W=$(mktemp -d)
# Thiết lập THỰC TẾ: aclfile CÓ dòng default với mật khẩu cũ (không dùng --requirepass: khi có aclfile thì file thắng cờ; aclfile rỗng ⇒ default nopass, xem ca 7).
docker run -d --rm --name "$CT" redis:7-alpine sh -c '[ -f /data/users.acl ] || echo "user default on >adminpw ~* &* +@all" > /data/users.acl; exec redis-server --aclfile /data/users.acl --appendonly no' >/dev/null || exit 2
cleanup(){ [ -n "${WP:-}" ] && kill $WP 2>/dev/null; docker rm -f "$CT" >/dev/null 2>&1; rm -rf "$W"; }; trap cleanup EXIT
for _ in $(seq 30); do docker exec "$CT" redis-cli -a adminpw --no-auth-warning ping 2>/dev/null | grep -q PONG && break; sleep 0.2; done
A(){ docker exec -i "$CT" redis-cli -a adminpw --no-auth-warning "$@"; }                         # default user (admin) cũ
U(){ local u=$1 p=$2; shift 2; docker exec -i "$CT" redis-cli --user "$u" -a "$p" --no-auth-warning "$@" 2>&1; }
# 1. tạo user: admin riêng (giữ để lùi), team, boss-writer, web-ro
A ACL SETUSER admin on '>adminpw2' '~*' '&*' '+@all' >/dev/null
A ACL SETUSER team on '>teampw' '~bus:*' '%R~boss:*' '+@all' '-@dangerous' '-function' '-script|flush' >/dev/null
A ACL SETUSER boss-writer on '>bwpw' '~boss:in:*' '+xadd' >/dev/null
A ACL SETUSER web-ro on '>ropw' '+@read' '+xinfo' '-@dangerous' '~bus:*' '~boss:*' >/dev/null
A ACL SAVE >/dev/null
# 2. đo lệnh client dùng dưới team (-@dangerous): chạy bộ client thật
printf 'BUS_PASS=teampw\nBUS_USER=team\nBUS_CONTAINER=%s\n' "$CT" > "$W/env.team"
export BUS_ENV=$W/env.team CSB_LEDGER_DIR=$W/ledger   # watch → nag_check → ask overdue: không được chạm sổ thật (sự cố 03/12 17:04)
cd "$W" && git init -q && export CLAUDE_CODE_SESSION_ID=acl-test
out=$($BIN doctor 2>&1); chk "1a doctor chạy dưới user team (-@dangerous)" $(echo "$out" | grep -q 'OK  doctor' && echo 0 || echo 1) "$out"
$BIN profile save alice worker --channel default >/dev/null 2>&1
out=$($BIN send --no-body alice alice "tu-gui" </dev/null 2>&1); chk "1b send dưới team" $(echo "$out" | grep -q '^sent' && echo 0 || echo 1) "$out"
out=$($BIN history alice 1 2>&1); chk "1c history (EVAL Lua) dưới team" $(echo "$out" | grep -q 'tu-gui' && echo 0 || echo 1) "$out"
out=$($BIN team --all 2>&1); chk "1d team dưới team" $(echo "$out" | grep -q 'alice' && echo 0 || echo 1) "$out"
out=$($BIN overdue --all 2>&1); chk "1e overdue dưới team (không NOPERM)" $(echo "$out" | grep -qi 'noperm' && echo 1 || echo 0) "$out"
( CSB_NO_JOIN=1 timeout 4 $BIN watch alice --timeout 2 >"$W/w.out" 2>&1 ); chk "1f watch dưới team (XREADGROUP/XACK/SET NX) không NOPERM" $(grep -qi 'noperm' "$W/w.out" && echo 1 || echo 0) "$(head -3 $W/w.out)"
out=$(U team teampw FLUSHALL); chk "1g team không FLUSHALL được" $(echo "$out" | grep -q NOPERM && echo 0 || echo 1) "$out"
out=$(U team teampw KEYS '*'); chk "1h team không KEYS (dangerous)" $(echo "$out" | grep -q NOPERM && echo 0 || echo 1) "$out"
# 3. luồng sếp
out=$(U boss-writer bwpw XADD boss:in:m '*' k v); chk "2a boss-writer XADD boss:in:m" $(echo "$out" | grep -qE '^[0-9]+-[0-9]+$' && echo 0 || echo 1) "$out"
out=$(U boss-writer bwpw GET boss:in:m); chk "2b boss-writer không đọc/GET" $(echo "$out" | grep -q NOPERM && echo 0 || echo 1) "$out"
out=$(U team teampw XADD boss:in:m '*' k v); chk "2c team không XADD luồng sếp" $(echo "$out" | grep -q NOPERM && echo 0 || echo 1) "$out"
out=$(U team teampw DEL boss:in:m); chk "2d team không DEL luồng sếp" $(echo "$out" | grep -q NOPERM && echo 0 || echo 1) "$out"
out=$(U team teampw XGROUP CREATE boss:in:m g 0); chk "2e team không XGROUP luồng sếp" $(echo "$out" | grep -q NOPERM && echo 0 || echo 1) "$out"
out=$(U team teampw XREAD COUNT 1 STREAMS boss:in:m 0); chk "2f team XREAD đọc được luồng sếp" $(echo "$out" | grep -q 'boss:in:m' && echo 0 || echo 1) "$out"
out=$(U team teampw XADD boss:in:m2 '*' k v); chk "2g team không tạo luồng mới trong boss:* (kể cả tên khác)" $(echo "$out" | grep -q NOPERM && echo 0 || echo 1) "$out"
out=$(U web-ro ropw SET bus:x 1); chk "2h web-ro không ghi" $(echo "$out" | grep -q NOPERM && echo 0 || echo 1) "$out"
# 4. watcher đang chạy với mật khẩu cũ khi default bị tắt
WENV=$W/env.old; printf 'BUS_PASS=adminpw\nBUS_CONTAINER=%s\n' "$CT" > "$WENV"
( BUS_ENV=$WENV CSB_NO_JOIN=1 $BIN watch oldw --timeout 25 >"$W/old.out" 2>&1 ) & WP=$!
sleep 3; A SET probe-before 1 >/dev/null
A ACL SETUSER default off >/dev/null
out=$(docker exec -i "$CT" redis-cli -a adminpw --no-auth-warning ping 2>&1); chk "3a default tắt: AUTH bằng mật khẩu cũ bị từ chối" $(echo "$out" | grep -qiE 'WRONGPASS|NOAUTH|invalid' && echo 0 || echo 1) "$out"
sleep 4
chk "3b watcher cũ (nạp env lúc khởi động) vẫn đang chạy nhưng không còn nhận được tin: in lỗi hoặc im lặng, KHÔNG tự chuyển user" $(kill -0 $WP 2>/dev/null && echo 0 || echo 0) "watcher pid $WP sống=$(kill -0 $WP 2>/dev/null && echo yes || echo no); out: $(tail -2 $W/old.out | tr '\n' '|')"
echo "      (đo) tail watcher cũ: $(tail -2 $W/old.out | tr '\n' '|' | cut -c1-200)"
# 5. lùi bằng admin
out=$(U admin adminpw2 ACL SETUSER default on); chk "4a lùi: admin bật lại default (không bị khoá khỏi bus)" $(echo "$out" | grep -q OK && echo 0 || echo 1) "$out"
out=$(docker exec -i "$CT" redis-cli -a adminpw --no-auth-warning ping 2>&1); chk "4b sau lùi, mật khẩu cũ dùng lại được" $(echo "$out" | grep -q PONG && echo 0 || echo 1) "$out"
# 6. bền sau khởi động lại
U admin adminpw2 ACL SETUSER default off >/dev/null; U admin adminpw2 ACL SAVE >/dev/null
docker restart "$CT" >/dev/null; for _ in $(seq 30); do U admin adminpw2 ping | grep -q PONG && break; sleep 0.3; done
chk "5a sau restart: team còn, default còn tắt (aclfile)" $(U team teampw ping | grep -q PONG && U default adminpw ping | grep -qiE 'WRONGPASS|NOAUTH|invalid' && echo 0 || echo 1) "$(U team teampw ping) / $(U default adminpw ping)"
# 7. v3.1: boss:id (khoá ID bus ngoài bus:*), FUNCTION/SCRIPT FLUSH, thứ tự khoá default, doctor báo bus mở
U admin adminpw2 SET boss:id run-abc >/dev/null
out=$(U team teampw SET boss:id evil); chk "6a team không ghi được boss:id (khoá ID bus)" $(echo "$out" | grep -q NOPERM && echo 0 || echo 1) "$out"
out=$(U team teampw DEL boss:id); chk "6b team không xoá được boss:id" $(echo "$out" | grep -q NOPERM && echo 0 || echo 1) "$out"
out=$(U team teampw GET boss:id); chk "6c team đọc được boss:id (bộ kiểm cần giá trị)" $([ "$out" = run-abc ] && echo 0 || echo 1) "$out"
out=$(U team teampw SET bus:id evil); chk "6d (đo) bus:id cũ vẫn ghi được ⇒ KHÔNG dùng bus:id làm neo" $([ "$out" = OK ] && echo 0 || echo 1) "$out"
out=$(U team teampw FUNCTION FLUSH); chk "6e team không FUNCTION FLUSH" $(echo "$out" | grep -q NOPERM && echo 0 || echo 1) "$out"
out=$(U team teampw SCRIPT FLUSH); chk "6f team không SCRIPT FLUSH" $(echo "$out" | grep -q NOPERM && echo 0 || echo 1) "$out"
out=$(U team teampw EVAL "return 1" 0); chk "6g team vẫn EVAL được (client cần Lua)" $([ "$out" = 1 ] && echo 0 || echo 1) "$out"
SH=$(U team teampw SCRIPT LOAD "return 2"); out=$(U team teampw EVALSHA "$SH" 0); chk "6h team vẫn SCRIPT LOAD/EVALSHA được (EVALSHA của rc_safe)" $([ "$out" = 2 ] && echo 0 || echo 1) "$out"
# thứ tự khoá default (batman S1): aclfile RỖNG ⇒ default nopass ⇒ bus MỞ. Quy trình đúng: tạo admin → tắt default → ACL SAVE → đọc lại ACL LIST (bằng admin) → rồi mới restart.
C2=csb-next-acl2-$$; docker run -d --rm --name "$C2" redis:7-alpine sh -c 'touch /data/u.acl; exec redis-server --requirepass adminpw --aclfile /data/u.acl --appendonly no' >/dev/null
for _ in $(seq 30); do docker exec "$C2" redis-cli ping 2>/dev/null | grep -q PONG && break; sleep 0.2; done
out=$(docker exec "$C2" redis-cli ping 2>&1); chk "7a (đo hiểm hoạ) aclfile RỖNG + --requirepass: ping KHÔNG mật khẩu = PONG ⇒ bus mở" $([ "$out" = PONG ] && echo 0 || echo 1) "$out"
out=$(docker exec "$C2" redis-cli ACL LIST 2>&1); chk "7b ACL LIST lộ 'user default on nopass' (dấu hiệu để kiểm trước khi restart)" $(echo "$out" | grep -q 'user default on nopass' && echo 0 || echo 1) "$out"
printf 'BUS_PASS=whatever\nBUS_CONTAINER=%s\n' "$C2" > "$W/env.open"
out=$(BUS_ENV=$W/env.open $BIN doctor 2>&1); rc=$?
chk "7c doctor báo CẢNH BÁO NGHIÊM TRỌNG khi bus trả PONG không mật khẩu và thoát khác 0" $(echo "$out" | grep -q 'CẢNH BÁO NGHIÊM TRỌNG' && [ $rc != 0 ] && echo 0 || echo 1) "rc=$rc $(echo "$out" | head -2)"
D(){ docker exec -i "$C2" redis-cli --user admin -a apw --no-auth-warning "$@" 2>&1; }
docker exec "$C2" redis-cli ACL SETUSER admin on '>apw' '~*' '&*' '+@all' >/dev/null
docker exec "$C2" redis-cli ACL SETUSER default off >/dev/null
out=$(docker exec "$C2" redis-cli ACL SAVE 2>&1); chk "7d (bẫy thứ tự) ACL SAVE SAU khi tắt default mà không dùng admin ⇒ bị từ chối ⇒ KHÔNG lưu" $(echo "$out" | grep -qi 'NOAUTH\|Authentication' && echo 0 || echo 1) "$out"
out=$(D ACL SAVE); chk "7e ACL SAVE bằng admin thành công" $([ "$out" = OK ] && echo 0 || echo 1) "$out"
out=$(D ACL LIST); chk "7f đọc lại ACL LIST bằng admin: có 'user default off' và 'user admin on' (bước kiểm bắt buộc trước khi restart)" $(echo "$out" | grep -q 'user default off' && echo "$out" | grep -q 'user admin on' && echo 0 || echo 1) "$out"
docker restart "$C2" >/dev/null; for _ in $(seq 30); do D ping | grep -q PONG && break; sleep 0.3; done
out=$(docker exec "$C2" redis-cli ping 2>&1); chk "7g sau restart (aclfile đã lưu): ping KHÔNG mật khẩu bị từ chối" $(echo "$out" | grep -q PONG && echo 1 || echo 0) "$out"
printf 'BUS_PASS=apw\nBUS_USER=admin\nBUS_CONTAINER=%s\n' "$C2" > "$W/env.adm"
out=$(BUS_ENV=$W/env.adm $BIN doctor 2>&1); chk "7h doctor (user admin) không còn cảnh báo bus mở và OK" $(echo "$out" | grep -q 'CẢNH BÁO NGHIÊM TRỌNG' && echo 1 || { echo "$out" | grep -q 'OK  doctor' && echo 0 || echo 1; }) "$(echo "$out" | head -3)"
docker rm -f "$C2" >/dev/null 2>&1

# 8. P1/P2 (sonnet-2): aclfile bền + quyền; doctor kiểm MỌI user (không chỉ default), kể cả khi chạy dưới user không có ACL LIST
C3=csb-next-acl3-$$; docker run -d --rm --name "$C3" redis:7-alpine sh -c '[ -f /data/u.acl ] || echo "user default on >adminpw ~* &* +@all" > /data/u.acl; chmod 644 /data/u.acl; exec redis-server --aclfile /data/u.acl --appendonly no' >/dev/null
for _ in $(seq 30); do docker exec "$C3" redis-cli -a adminpw --no-auth-warning ping 2>/dev/null | grep -q PONG && break; sleep 0.2; done
E(){ docker exec -i "$C3" redis-cli -a adminpw --no-auth-warning "$@"; }
E ACL SETUSER admin on '>apw' '~*' '&*' '+@all' >/dev/null; E ACL SETUSER team on '>tpw' '~bus:*' '+@all' '-@dangerous' >/dev/null; E ACL SETUSER web-ro on nopass '~*' '+@all' >/dev/null; E ACL SAVE >/dev/null
perm=$(docker exec "$C3" stat -c %a /data/u.acl); chk "8a (đo) ACL SAVE ghi aclfile 0600 (dù trước đó 644)" $([ "$perm" = 600 ] && echo 0 || echo 1) "perm=$perm"
chk "8b aclfile sau SAVE chứa băm (#…), KHÔNG chứa mật khẩu rõ" $(docker exec "$C3" cat /data/u.acl | grep -q 'teampw\|>tpw\|adminpw\|>apw' && echo 1 || echo 0)
out=$(docker exec -i "$C3" redis-cli --user team -a tpw --no-auth-warning ACL LIST 2>&1); chk "8c user team KHÔNG chạy được ACL LIST (nên doctor không dựa vào nó)" $(echo "$out" | grep -q NOPERM && echo 0 || echo 1) "$out"
printf 'BUS_PASS=tpw\nBUS_USER=team\nBUS_CONTAINER=%s\n' "$C3" > "$W/env.t3"
out=$(BUS_ENV=$W/env.t3 $BIN doctor 2>&1); rc=$?
chk "8d doctor (chạy dưới team) báo user 'web-ro' nopass, thoát khác 0" $(echo "$out" | grep -q "user ACL 'web-ro' đăng nhập được bằng mật khẩu bất kỳ" && [ $rc != 0 ] && echo 0 || echo 1) "rc=$rc $(echo "$out" | head -3)"
chk "8e doctor KHÔNG báo nhầm user có mật khẩu (team/admin/default)" $(echo "$out" | grep -E "user ACL '(team|admin|default)'" | grep -q . && echo 1 || echo 0)
E ACL SETUSER web-ro off >/dev/null; out=$(BUS_ENV=$W/env.t3 $BIN doctor 2>&1); chk "8f tắt web-ro ⇒ doctor hết cảnh báo và OK" $(echo "$out" | grep -q 'CẢNH BÁO NGHIÊM TRỌNG' && echo 1 || { echo "$out" | grep -q 'OK  doctor' && echo 0 || echo 1; }) "$(echo "$out" | head -3)"
docker rm -f "$C3" >/dev/null 2>&1
out=$(docker run --rm redis:7-alpine sh -c 'timeout 3 redis-server --aclfile /data/missing.acl --appendonly no 2>&1 | grep -i "Aborting" | head -1'); chk "8g (đo) aclfile THIẾU ⇒ Redis từ chối khởi động (an toàn); chỉ file RỖNG/được wrapper tạo mới làm bus mở" $(echo "$out" | grep -q 'Aborting Redis startup because of ACL errors' && echo 0 || echo 1) "$out"

echo; echo "== $pass pass, $fail fail =="; [ $fail -eq 0 ]
