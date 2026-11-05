#!/usr/bin/env bash
# Kiểm thử đầu-cuối trên container + HOME tạm (KHÔNG đụng cấu hình/bus thật của bạn).
#   tests/e2e.sh        cần docker. Thoát 0 nếu mọi mục PASS.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
T=$(mktemp -d); export HOME="$T/home"; mkdir -p "$HOME"
export CSB_CONTAINER="csb-e2e-$$" CSB_PORT=$((6400 + RANDOM % 500)) CSB_VOLUME="csb-e2e-vol-$$"
export PATH="$HOME/.local/bin:$PATH"
pass=0; fail=0
ok()  { echo "PASS  $1"; pass=$((pass+1)); }
bad() { echo "FAIL  $1"; fail=$((fail+1)); }
cleanup() { docker rm -f "$CSB_CONTAINER" >/dev/null 2>&1; docker volume rm "$CSB_VOLUME" >/dev/null 2>&1; pkill -f "claude-session-bus watch e2e" 2>/dev/null; rm -rf "$T"; }
trap cleanup EXIT

"$HERE/scripts/install.sh" --skill "$T/claude" >"$T/install.log" 2>&1 && ok "install.sh" || { bad "install.sh"; cat "$T/install.log"; exit 1; }
[ -f "$T/claude/skills/claude-session-bus/SKILL.md" ] && ok "skill được chép" || bad "skill được chép"
[ "$(stat -c %a "$HOME/.config/claude-session-bus/env")" = 600 ] && ok "env chmod 600" || bad "env chmod 600"
B=claude-session-bus

# 1. offline delivery + multiline + unicode + type/task/reply_to
$B send -t TASK -k T-1 e2ea e2eb "[TASK] T-1 — việc thử" <<<$'dòng 1\ndòng 2 ✓' >/dev/null
pd=$($B pending e2ea); case "$pd" in *"lag 1"*) ok "tin offline xếp hàng (pending)" ;; *) bad "tin offline xếp hàng: $pd" ;; esac
( timeout 10 $B watch e2ea >"$T/a.out" 2>&1 & ) ; sleep 3
grep -q '\[TASK\] task=T-1 from=e2eb' "$T/a.out" && grep -q 'dòng 2 ✓' "$T/a.out" && ok "xả tin offline khi canh lần đầu, giữ type/task/Unicode" || { bad "xả tin offline"; cat "$T/a.out"; }

# 2. tin mới khi đang canh + reply_to
id=$($B send -t QUESTION e2ea e2eb "[QUESTION] hỏi" <<<"?" | awk '{print $2}')
sleep 2; $B send -t ANSWER e2eb e2ea "[ANSWER] đáp" "$id" >/dev/null
grep -q "MSG $id" "$T/a.out" && ok "tin mới đến khi đang canh" || bad "tin mới đến khi đang canh"
( timeout 6 $B watch e2eb >"$T/b.out" 2>&1 & ); sleep 3
grep -q "reply_to=$id" "$T/b.out" && ok "reply_to giữ liên kết hội thoại" || { bad "reply_to"; cat "$T/b.out"; }

# 3. khóa 1 watcher/NAME
( timeout 8 $B watch e2ea >"$T/dup.out" 2>&1 ); sleep 1
$B watch e2ea >"$T/dup2.out" 2>&1 & dp=$!; sleep 3; kill $dp 2>/dev/null
( timeout 20 $B watch e2ea >"$T/hold.out" 2>&1 & ); sleep 2
$B watch e2ea >"$T/dup3.out" 2>&1 & dq=$!; sleep 3; kill $dq 2>/dev/null
grep -q "ĐÃ CÓ phiên khác canh" "$T/dup3.out" && ok "khóa watcher: watcher thứ hai bị từ chối" || { bad "khóa watcher"; cat "$T/dup3.out"; }
w=$($B who); grep -q '^e2ea' <<<"$w" && ok "who liệt kê watcher" || bad "who"

# 4. history giải mã
h=$($B history e2ea 5); grep -q 'hỏi' <<<"$h" && ok "history giải mã" || bad "history"

# 5. watcher chết giữa chừng → tin treo được nhận lại
docker exec "$CSB_CONTAINER" redis-cli -a "$(. "$HOME/.config/claude-session-bus/env"; echo $BUS_PASS)" --no-auth-warning DEL bus:watch:e2ea >/dev/null
pkill -f "claude-session-bus watch e2ea" 2>/dev/null; sleep 1
. "$HOME/.config/claude-session-bus/env"
S="bus:inbox:e2ec"; $B send -t INFO e2ec e2eb "[INFO] treo" <<<"x" >/dev/null
docker exec "$CSB_CONTAINER" redis-cli -a "$BUS_PASS" --no-auth-warning XREADGROUP GROUP g e2ec COUNT 1 STREAMS $S '>' >/dev/null  # đọc mà không ACK (giả lập chết)
( timeout 8 $B watch e2ec >"$T/c.out" 2>&1 & ); sleep 3
grep -q '\[INFO\]' "$T/c.out" && ok "tin treo (đọc chưa ACK) được giao lại" || { bad "giao lại tin treo"; cat "$T/c.out"; }

# 6. validate đầu vào
$B send -t BADtype x y "s" <<<"" >/dev/null 2>&1 && bad "từ chối TYPE sai" || ok "từ chối TYPE sai"
$B send -t INFO "Bad Name" y "s" <<<"" >/dev/null 2>&1 && bad "từ chối NAME sai" || ok "từ chối NAME sai"
$B doctor >/dev/null 2>&1 && ok "doctor" || bad "doctor"

# 7. Nhóm A: status/team
$B team add e2ew1 worker >/dev/null; $B team add e2emgr manager >/dev/null
$B status set e2ew1 busy -k T-9 -m "việc thử ✓" -w review >/dev/null
st=$($B status e2ew1); grep -q 'busy?' <<<"$st" && grep -q 'T-9' <<<"$st" && grep -q 'review' <<<"$st" && ok "status: busy khai nhưng OFFLINE bị đánh dấu busy?" || { bad "status offline"; echo "$st"; }
( timeout 25 $B watch e2ew1 >/dev/null 2>&1 & ); sleep 3
st=$($B status e2ew1); grep -qE 'yes +busy ' <<<"$st" && ok "status: online khi có watcher" || { bad "status online"; echo "$st"; }
tm=$($B team); grep -q 'ĐANG LÀM: e2ew1' <<<"$tm" && grep -q 'OFFLINE.*e2emgr' <<<"$tm" && ok "team: phân nhóm đang làm/offline" || { bad "team"; echo "$tm"; }
$B status set e2ew1 idle >/dev/null; tm=$($B team); grep -q 'RẢNH.*e2ew1' <<<"$tm" && ok "team: idle+online = rảnh" || { bad "team rảnh"; echo "$tm"; }
$B status set e2ew1 flying >/dev/null 2>&1 && bad "từ chối STATE sai" || ok "từ chối STATE sai"

# 8. Nhóm B: task/board
$B task new T-9 "mô tả có dấu ✓" >/dev/null && ok "task new" || bad "task new"
$B task new T-9 "trùng" >/dev/null 2>&1 && bad "từ chối task trùng ID" || ok "từ chối task trùng ID"
$B task assign T-9 e2ew1 | grep -q 'đã gửi TASK' && ok "task assign gửi TASK" || bad "task assign gửi TASK"
bd=$($B board); grep -qE 'T-9 +assigned +e2ew1\(on' <<<"$bd" && ok "board: assigned + trạng thái assignee" || { bad "board assigned"; echo "$bd"; }
grep -q 'không có task đang mở' <<<"$bd" && bad "board có task nhưng báo rỗng" || ok "board có task không báo rỗng"
$B task move T-9 review >/dev/null; bd=$($B board); grep -qE 'T-9 +review' <<<"$bd" && ok "task move review" || { bad "task move review"; echo "$bd"; }
$B task move T-9 flying >/dev/null 2>&1 && bad "từ chối STATUS task sai" || ok "từ chối STATUS task sai"
$B task "done" T-9 >/dev/null; bd=$($B board); grep -q 'T-9' <<<"$bd" && bad "board ẩn task done" || ok "board ẩn task done"
grep -q 'không có task đang mở' <<<"$bd" && ok "board rỗng báo không có task mở" || { bad "board rỗng"; echo "$bd"; }
bd=$($B board --all); grep -q 'T-9' <<<"$bd" && ok "board --all hiện task done" || bad "board --all"
lg=$($B log 30); grep -q 'task-assign T-9' <<<"$lg" && grep -q 'task-move T-9 review -> done' <<<"$lg" && ok "log nhật ký ghi task" || { bad "log"; echo "$lg"; }

echo "== $pass PASS, $fail FAIL"
[ $fail -eq 0 ]
