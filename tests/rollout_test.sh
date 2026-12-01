#!/usr/bin/env bash
# deploy/rollout.sh + rollback.sh trên HOME GIẢ + Redis thử riêng. KHÔNG đụng symlink/bus thật.
# "Bản cũ đang chạy" = scripts/claude-session-bus ở commit 198432e (v2.8.2, đúng bản đang chạy khi viết test).
set -u
HERE=$(cd "$(dirname "$0")" && pwd); REPO=$HERE/..; pass=0; fail=0
ok(){ pass=$((pass+1)); echo "PASS  $1"; }; bad(){ fail=$((fail+1)); echo "FAIL  $1 — ${2:-}"; }
chk(){ if [ "$2" = 0 ]; then ok "$1"; else bad "$1" "${3:-}"; fi; }
CT=csb-next-rollout-$$; W=$(mktemp -d)
docker run -d --rm --name "$CT" redis:7-alpine redis-server --requirepass testpass --appendonly no >/dev/null || exit 2
WP=""; cleanup(){ [ -n "$WP" ] && kill $WP 2>/dev/null; docker rm -f "$CT" >/dev/null 2>&1; rm -rf "$W"; }; trap cleanup EXIT
for _ in $(seq 30); do docker exec "$CT" redis-cli -a testpass --no-auth-warning ping 2>/dev/null | grep -q PONG && break; sleep 0.2; done
rcx(){ docker exec -i "$CT" redis-cli -a testpass --no-auth-warning "$@"; }
FH=$W/home; mkdir -p $FH/.claude-personal/skills/claude-session-bus/scripts $FH/.local/bin $FH/.config/claude-session-bus
OLDF=$FH/.claude-personal/skills/claude-session-bus/scripts/claude-session-bus
git -C "$REPO" show 198432e:scripts/claude-session-bus > $OLDF; chmod +x $OLDF
ln -s $OLDF $FH/.local/bin/claude-session-bus
printf 'BUS_PASS=testpass\nBUS_CONTAINER=%s\n' "$CT" > $FH/.config/claude-session-bus/env
SRC=$W/src; mkdir -p $SRC; git -C "$REPO" archive HEAD scripts web | tar -x -C $SRC
export HOME=$FH BUS_ENV=$FH/.config/claude-session-bus/env CSB_IN_CLAUDE=0
LINK=$FH/.local/bin/claude-session-bus; STATE=$FH/.local/share/claude-session-bus/rollout
OLDSHA=$(sha256sum $OLDF | cut -c1-64)
R(){ "$REPO/deploy/rollout.sh" "$@"; }

# 0. một watcher của bản CŨ đang chạy (Monitor của một phiên thật) trước khi thay
( CSB_NO_JOIN=1 $LINK watch livewatcher --timeout 1800 > $W/live.out 2>&1 ) & WP=$!
sleep 2

# 1. xem trước (thiếu --yes): thử khói chạy, KHÔNG đổi gì
KEYS0=$(rcx --scan --pattern '*' | sort | paste -sd,)
out=$(R --src $SRC 2>&1); rc=$?
KEYS1=$(rcx --scan --pattern '*' | sort | paste -sd,)
chk "1a dry-run: exit 0" $rc "rc=$rc"
chk "1b dry-run: symlink giữ nguyên" $([ "$(readlink $LINK)" = "$OLDF" ] && echo 0 || echo 1)
chk "1c dry-run: không có file trạng thái/bản sao lưu" $([ -z "$(ls $STATE/rollout-*.state 2>/dev/null)" ] && [ -z "$(ls $STATE/backups 2>/dev/null)" ] && echo 0 || echo 1)
chk "1d thử khói đủ các ý: doctor/profile/send/watch/tương thích hai chiều/dọn" $(for k in 'doctor (bản mới)' 'profile save' 'profile show' 'send (bản mới)' 'bản CŨ gửi được' 'nhận được tin của bản mới' 'nhận được tin của bản CŨ' 'bản CŨ đọc được' 'đã dọn sạch'; do grep -q "SMOKE ok   : .*$k" <<<"$out" || { echo 1; exit; }; done; echo 0) "$(grep SMOKE <<<"$out" | head -12)"
chk "1e thử khói không để lại key nào ngoài bus:log (nhật ký vĩnh viễn: team-add + profile-save của tên thử); không rò bus:wbeat của doctor (F3)" $([ "$(echo "$KEYS1" | tr ',' '\n' | grep -vx 'bus:log' | grep -vxF -f <(echo "$KEYS0" | tr ',' '\n') | wc -l)" = 0 ] && [ "$(rcx HKEYS bus:members | grep -c rollouttest)" = 0 ] && echo 0 || echo 1) "trước=[$KEYS0] sau=[$KEYS1]"

# 2. --yes
out=$(R --src $SRC --yes 2>&1); rc=$?
chk "2a --yes: exit 0" $rc "rc=$rc $(tail -3 <<<"$out")"
chk "2b symlink trỏ vào thư mục phát hành mới" $(readlink $LINK | grep -q "$STATE/releases/2.9.0-dev-" && echo 0 || echo 1) "$(readlink $LINK)"
chk "2c qua symlink: doctor chạy bản mới" $($LINK doctor 2>&1 | grep -q 'OK  doctor v2.9.0-dev' && echo 0 || echo 1)
chk "2d file bản CŨ không bị đụng (sha256 y nguyên)" $([ "$(sha256sum $OLDF | cut -c1-64)" = "$OLDSHA" ] && echo 0 || echo 1)
chk "2e có bản sao lưu + file trạng thái; thư mục trạng thái 0700" $([ -n "$(ls $STATE/backups/*.bak 2>/dev/null)" ] && [ -n "$(ls $STATE/rollout-*.state 2>/dev/null)" ] && [ "$(stat -c %a $STATE)" = 700 ] && echo 0 || echo 1)
chk "2f in lệnh lùi" $(grep -q 'rollback.sh .*rollout-.*\.state' <<<"$out" && echo 0 || echo 1)
chk "2g bản mới có đủ web/ledger.py và lệnh ledger chạy qua symlink" $($LINK ledger list >/dev/null 2>&1; [ $? -le 1 ] && echo 0 || echo 1)
chk "2h watcher CŨ đang chạy từ trước vẫn nhận tin sau khi thay (không hỏng)" $($LINK send -t INFO livewatcher livewatcher "sau-khi-thay" <<<"x" >/dev/null 2>&1; for _ in $(seq 40); do grep -q "sau-khi-thay" $W/live.out && break; sleep 0.5; done; grep -q 'sau-khi-thay' $W/live.out && echo 0 || echo 1) "$(tail -c 300 $W/live.out)"
chk "2i chạy lại với bản giống hệt: từ chối" $(R --src $SRC --yes 2>&1 | grep -q 'giống hệt\|đã tồn tại' && echo 0 || echo 1)

# 3. rollback
out=$("$REPO/deploy/rollback.sh" 2>&1); rc=$?
chk "3a rollback: exit 0, symlink về đích cũ, doctor bản cũ" $([ $rc = 0 ] && [ "$(readlink $LINK)" = "$OLDF" ] && echo "$out" | grep -q 'OK  doctor v2.8.2' && echo 0 || echo 1) "rc=$rc $out"
out=$("$REPO/deploy/rollback.sh" 2>&1); chk "3b rollback chạy lại vẫn an toàn (idempotent)" $([ $? = 0 ] && [ "$(readlink $LINK)" = "$OLDF" ] && echo 0 || echo 1) "$out"
chk "3c bản mới vẫn còn trong releases/ (không xoá)" $([ -d "$(ls -d $STATE/releases/* | head -1)" ] && echo 0 || echo 1)
# 3d: file bản cũ biến mất sau rollout ⇒ rollback khôi phục từ bản sao lưu rồi lùi symlink
rm -rf $STATE/releases/*; R --src $SRC --yes >/dev/null 2>&1; rm -f $OLDF
out=$("$REPO/deploy/rollback.sh" 2>&1); rc=$?
chk "3d file cũ mất: rollback khôi phục từ bản sao lưu, symlink về đích cũ, doctor bản cũ" $([ $rc = 0 ] && [ -x $OLDF ] && [ "$(sha256sum $OLDF | cut -c1-64)" = "$OLDSHA" ] && [ "$(readlink $LINK)" = "$OLDF" ] && echo 0 || echo 1) "rc=$rc $out"

# 4. lỗi: bản mới hỏng khi thử khói ⇒ KHÔNG đổi symlink
BAD=$W/bad; cp -r $SRC $BAD; sed -i 's|^cmd_doctor() {|cmd_doctor() { echo "LỖI giả lập"; return 1|' $BAD/scripts/claude-session-bus
rm -rf $STATE/releases/*; $LINK >/dev/null 2>&1
out=$(R --src $BAD --yes 2>&1); rc=$?
chk "4a thử khói đỏ: exit khác 0, symlink KHÔNG đổi" $([ $rc != 0 ] && [ "$(readlink $LINK)" = "$OLDF" ] && echo 0 || echo 1) "rc=$rc link=$(readlink $LINK)"
chk "4b thử khói đỏ vẫn dọn sạch phiên thử" $([ -z "$(rcx --scan --pattern '*rollouttest*')" ] && echo 0 || echo 1)

# 5. lỗi sau khi đổi: tự lùi (script mới chạy đúng khi gọi bằng đường dẫn phát hành nhưng hỏng khi gọi qua symlink)
BAD2=$W/bad2; cp -r $SRC $BAD2; sed -i 's|^cmd_doctor() {|cmd_doctor() { case "$0" in */.local/bin/*) echo "hỏng qua symlink"; return 1 ;; esac|' $BAD2/scripts/claude-session-bus
rm -rf $STATE/releases/*
out=$(R --src $BAD2 --yes 2>&1); rc=$?
chk "5a hỏng sau đổi ⇒ tự lùi: exit khác 0, symlink về đích cũ" $([ $rc != 0 ] && [ "$(readlink $LINK)" = "$OLDF" ] && echo "$out" | grep -q 'tự lùi' && echo 0 || echo 1) "rc=$rc link=$(readlink $LINK) $(tail -4 <<<"$out")"

# 6. tiền điều kiện
chk "6a LINK không phải symlink: từ chối" $(CSB_LINK=$OLDF R --src $SRC --yes 2>&1 | grep -q 'không phải symlink' && echo 0 || echo 1)
chk "6b thiếu --src: lỗi" $([ "$(R 2>&1 >/dev/null; echo $?)" != 0 ] && echo 0 || echo 1)
chk "6c thiếu web/ trong bản mới: từ chối" $(mkdir -p $W/nw/scripts && cp $SRC/scripts/claude-session-bus $W/nw/scripts/ && R --src $W/nw --yes 2>&1 | grep -q 'thiếu .*ledger.py' && echo 0 || echo 1)
# 7. F1: rollout thất bại không để state mồ côi; rollback không tham số lùi về BẢN GỐC
rm -rf $STATE/releases/* $STATE/rollout-*.state; "$REPO/deploy/rollback.sh" >/dev/null 2>&1; ln -sfn $OLDF $LINK
R --src $SRC --yes >/dev/null 2>&1                                         # rollout A thành công
chk "7a rollout A thành công (link vào releases/)" $(readlink $LINK | grep -q releases/ && echo 0 || echo 1)
BADB=$W/badB; cp -r $SRC $BADB; sed -i 's|^cmd_doctor() {|cmd_doctor() { echo "LỖI giả lập B"; return 1|' $BADB/scripts/claude-session-bus; echo "# B" >> $BADB/scripts/claude-session-bus
R --src $BADB --yes >/dev/null 2>&1                                        # rollout B đỏ khói
out=$("$REPO/deploy/rollback.sh" 2>&1); rc=$?
chk "7b A ok → B đỏ khói → rollback.sh không tham số về BẢN GỐC (không phải A)" $([ $rc = 0 ] && [ "$(readlink $LINK)" = "$OLDF" ] && echo 0 || echo 1) "rc=$rc link=$(readlink $LINK) $out"
chk "7c rollback.sh chạy lại khi đã ở bản gốc: exit 0, không đổi, không báo lùi giả" $("$REPO/deploy/rollback.sh" >/dev/null 2>&1; [ $? = 0 ] && [ "$(readlink $LINK)" = "$OLDF" ] && echo 0 || echo 1)
# 8. F4: không chạy đồng thời
mkdir -p $STATE; ( flock 9; sleep 6 ) 9>$STATE/.lock & LP=$!; sleep 1
out=$(R --src $SRC --yes 2>&1); rc=$?
chk "8a rollout khi đang có lượt khác giữ khoá: từ chối, không đổi symlink" $([ $rc != 0 ] && echo "$out" | grep -q 'đang có' && [ "$(readlink $LINK)" = "$OLDF" ] && echo 0 || echo 1) "rc=$rc $out"
out=$("$REPO/deploy/rollback.sh" 2>&1); rc=$?
chk "8b rollback khi đang có lượt khác giữ khoá: từ chối" $([ $rc != 0 ] && echo "$out" | grep -q 'đang có' && echo 0 || echo 1) "rc=$rc $out"
wait $LP
# 9. F5: kiểm SAU đổi gồm send/history qua symlink (hỏng chỉ ở send qua symlink ⇒ tự lùi)
BAD3=$W/bad3; cp -r $SRC $BAD3; sed -i 's|^cmd_send() {|cmd_send() { case "$0" in */.local/bin/*) echo "send hỏng qua symlink"; return 1 ;; esac|' $BAD3/scripts/claude-session-bus
grep -q 'send hỏng qua symlink' $BAD3/scripts/claude-session-bus || bad "9 chuẩn bị" "không chèn được lỗi vào cmd_send"
out=$(R --src $BAD3 --yes 2>&1); rc=$?
chk "9a hỏng chỉ ở send qua symlink (doctor vẫn ổn) ⇒ tự lùi, symlink về đích cũ" $([ $rc != 0 ] && [ "$(readlink $LINK)" = "$OLDF" ] && echo "$out" | grep -q 'tự lùi' && echo 0 || echo 1) "rc=$rc link=$(readlink $LINK) DÒNG: $(grep -E 'SMOKE ĐỎ|tự lùi|LỖI|rollout\] kiểm' <<<"$out" | cut -c1-220 | paste -sd'|')"
chk "9b sau tự lùi không để lại key phiên thử" $([ -z "$(rcx --scan --pattern '*rollouttest*')" ] && echo 0 || echo 1)

# 10. bản vá SKILL.md (điều kiện opus c): áp thử trên BẢN SAO của SKILL.md thật
SK=$W/skills; mkdir -p $SK/claude $SK/claude-personal
cp $HOME/.claude/skills/claude-session-bus/SKILL.md $SK/claude/SKILL.md; cp $HOME/.claude-personal/skills/claude-session-bus/SKILL.md $SK/claude-personal/SKILL.md
SKD="$SK/claude:claude $SK/claude-personal:claude-personal"
out=$(CSB_SKILL_DIRS="$SKD" "$REPO/deploy/apply-skill-patch.sh" 2>&1); chk "10a xem trước: áp được, không đổi file" $(echo "$out" | grep -c 'áp được' | grep -q 2 && ! grep -q 'Thay đổi hành vi từ client v2.9' $SK/claude/SKILL.md && echo 0 || echo 1) "$out"
out=$(CSB_SKILL_DIRS="$SKD" "$REPO/deploy/apply-skill-patch.sh" --yes 2>&1); chk "10b --yes: áp cả hai bản, có bản sao lưu" $(grep -q 'profile save' $SK/claude/SKILL.md && grep -q 'Thay đổi hành vi từ client v2.9' $SK/claude-personal/SKILL.md && [ -n "$(ls $SK/claude/SKILL.md.bak-* 2>/dev/null)" ] && echo 0 || echo 1) "$out"
out=$(CSB_SKILL_DIRS="$SKD" "$REPO/deploy/apply-skill-patch.sh" --yes 2>&1); chk "10c áp lần hai: bỏ qua (không nhân đôi)" $([ "$(grep -c 'Thay đổi hành vi từ client v2.9' $SK/claude/SKILL.md)" = 1 ] && echo "$out" | grep -q 'đã có mục' && echo 0 || echo 1) "$out"

# 11. N1/N2 (sonnet-2): bị giết giữa thử khói vẫn dọn; rollout bị giết sau đổi (state còn pending) vẫn lùi được không tham số
ln -sfn $OLDF $LINK; rm -rf $STATE/releases/* $STATE/rollout-*.state
( R --src $SRC >/dev/null 2>&1 ) & RP=$!
for _ in $(seq 120); do [ -n "$(rcx --scan --pattern '*rollouttest*')" ] && break; sleep 0.25; done
KEYS_DURING=$(rcx --scan --pattern '*rollouttest*' | wc -l)
pkill -TERM -P $RP 2>/dev/null; kill -TERM $RP 2>/dev/null; sleep 3; pkill -TERM -f "deploy/rollout.sh --src $SRC" 2>/dev/null; sleep 3
chk "11a bị TERM giữa thử khói: có key thử lúc đó, sau khi chết không còn key rollouttest-* và symlink không đổi" $([ "$KEYS_DURING" -gt 0 ] && [ -z "$(rcx --scan --pattern '*rollouttest*')" ] && [ "$(readlink $LINK)" = "$OLDF" ] && echo 0 || echo 1) "during=$KEYS_DURING còn=$(rcx --scan --pattern '*rollouttest*' | paste -sd,) link=$(readlink $LINK)"
rm -rf $STATE/releases/*; R --src $SRC --yes >/dev/null 2>&1
sed -i 's/^status=.*/status=pending/' $STATE/rollout-*.state
out=$("$REPO/deploy/rollback.sh" 2>&1); chk "11b state còn 'pending' (rollout chết sau đổi trước kiểm): rollback không tham số vẫn lùi về bản gốc" $([ $? = 0 ] && [ "$(readlink $LINK)" = "$OLDF" ] && echo 0 || echo 1) "$out"

echo; echo "== $pass pass, $fail fail =="; [ $fail -eq 0 ]
