#!/usr/bin/env bash
# rollout.sh — thay bản claude-session-bus đang chạy bằng một bản mới MỘT CÁCH CÓ THỂ LÙI (Q12).
#
# Cách làm: KHÔNG ghi đè file đang chạy (bash đọc script theo từng đoạn từ file; ghi đè giữa chừng làm hỏng watcher đang chạy).
# Bản mới nằm ở thư mục phát hành riêng; chỉ đổi symlink (nguyên tử). File/ symlink cũ được ghi lại để rollback.sh lùi.
#
#   rollout.sh --src DIR [--yes] [--no-smoke] [--dry-run]
#     --src DIR   thư mục chứa scripts/claude-session-bus và web/ (vd: git archive <commit> | tar -x -C DIR)
#     --dry-run   chỉ in kế hoạch + kiểm tiền điều kiện, không đổi gì        (mặc định nếu thiếu --yes)
#     --yes       thật sự đổi symlink (sau khi thử khói đạt)
#     --no-smoke  bỏ phiên thử (chỉ dùng khi không có Redis để thử)
#
# Biến môi trường (để thử với HOME/thư mục giả):
#   HOME, BUS_ENV (file env của bus; mặc định $HOME/.config/claude-session-bus/env)
#   CSB_LINK   symlink cần đổi        (mặc định $HOME/.local/bin/claude-session-bus)
#   CSB_STATE  thư mục lưu trạng thái + bản sao (mặc định $HOME/.local/share/claude-session-bus/rollout)
set -uo pipefail

SRC=""; YES=0; SMOKE=1
while [ $# -gt 0 ]; do case "$1" in
  --src) SRC=${2:?thiếu DIR}; shift 2 ;;
  --yes) YES=1; shift ;;
  --dry-run) YES=0; shift ;;
  --no-smoke) SMOKE=0; shift ;;
  -h|--help) sed -n '2,17p' "$0"; exit 0 ;;
  *) echo "tham số lạ: $1" >&2; exit 64 ;;
esac; done
[ -n "$SRC" ] || { echo "thiếu --src DIR" >&2; exit 64; }

LINK=${CSB_LINK:-$HOME/.local/bin/claude-session-bus}
STATE=${CSB_STATE:-$HOME/.local/share/claude-session-bus/rollout}
ENVF=${BUS_ENV:-$HOME/.config/claude-session-bus/env}
TS=$(date +%Y%m%d-%H%M%S)-$$
export CSB_DOCTOR_WAIT=${CSB_DOCTOR_WAIT:-30}   # doctor chờ watch tối đa 8 s mặc định; máy tải cao (build song song) làm đỏ giả
say(){ echo "[rollout] $*"; }
die(){ echo "[rollout] LỖI: $*" >&2; exit 1; }

# ---- 1. tiền điều kiện (không đổi gì)
NEWBIN=$SRC/scripts/claude-session-bus
[ -f "$NEWBIN" ] && [ -x "$NEWBIN" ] || die "không thấy $NEWBIN (chạy được)"
[ -f "$SRC/web/ledger.py" ] || die "thiếu $SRC/web/ledger.py (bản mới cần cả thư mục web/)"
bash -n "$NEWBIN" || die "bản mới lỗi cú pháp bash"
[ -L "$LINK" ] || die "$LINK không phải symlink (không dám đoán cách cài); dừng"
OLDTARGET=$(readlink "$LINK"); OLDREAL=$(readlink -f "$LINK")
[ -f "$OLDREAL" ] || die "symlink $LINK trỏ vào $OLDREAL không tồn tại"
[ -r "$ENVF" ] || die "thiếu $ENVF"
OLDVER=$(grep -m1 '^CSB_VERSION=' "$OLDREAL" | cut -d= -f2); NEWVER=$(grep -m1 '^CSB_VERSION=' "$NEWBIN" | cut -d= -f2)
OLDSHA=$(sha256sum "$OLDREAL" | cut -c1-16); NEWSHA=$(sha256sum "$NEWBIN" | cut -c1-16)
REL=$STATE/releases/${NEWVER:-unknown}-$NEWSHA
say "bản chạy : $OLDVER  ($OLDREAL, sha256 $OLDSHA…)  qua symlink $LINK -> $OLDTARGET"
say "bản mới  : $NEWVER  ($NEWBIN, sha256 $NEWSHA…)  sẽ cài vào $REL"
[ "$OLDSHA" = "$NEWSHA" ] && die "bản mới giống hệt bản đang chạy; không có gì để thay"
[ "$YES" = 1 ] || say "CHẾ ĐỘ XEM TRƯỚC (thiếu --yes): sẽ chỉ chạy bước thử khói, KHÔNG đổi symlink"

# ---- 2. khoá: một lượt rollout/rollback tại một thời điểm (F4); nhả khi thoát
mkdir -p "$STATE/backups" "$STATE/releases" || die "không tạo được $STATE"
chmod 700 "$STATE"
exec 9>"$STATE/.lock"; flock -n 9 || die "đang có một lượt rollout/rollback khác chạy (khoá $STATE/.lock)"
STATEFILE=$STATE/rollout-$TS.state
# F1: file trạng thái CHỈ được ghi sau khi thử khói đạt (ngay trước khi đổi symlink), nên lượt thất bại không để lại state mồ côi.
write_state() {
  cp -p "$OLDREAL" "$STATE/backups/claude-session-bus.$OLDVER.$TS.bak" || die "không sao lưu được bản cũ"
  { printf 'link=%s\nold_target=%s\nold_real=%s\nold_version=%s\nnew_release=%s\nnew_version=%s\nts=%s\nstatus=pending\n' \
      "$LINK" "$OLDTARGET" "$OLDREAL" "$OLDVER" "$REL" "$NEWVER" "$TS"; } > "$STATEFILE.tmp" && mv "$STATEFILE.tmp" "$STATEFILE" \
    || die "không ghi được $STATEFILE"
  say "đã sao lưu bản cũ -> $STATE/backups/ và ghi $STATEFILE"
}

# ---- 3. cài bản mới vào thư mục phát hành riêng (file cũ không bị đụng)
if [ -d "$REL" ]; then
  diff -rq "$SRC/scripts" "$REL/scripts" >/dev/null 2>&1 && diff -rq "$SRC/web" "$REL/web" >/dev/null 2>&1 \
    || die "$REL đã tồn tại với nội dung khác"
else
  [ "$YES" = 1 ] || { say "(xem trước) sẽ cài $SRC -> $REL"; REL=$SRC; }
  if [ "$YES" = 1 ]; then
    mkdir -p "$REL" && cp -r "$SRC/scripts" "$SRC/web" "$REL/" && chmod -R go-w "$REL" || die "cài vào $REL thất bại"
  fi
fi
NEW=$REL/scripts/claude-session-bus

# ---- 4. rc tối thiểu theo cùng env của bus (để dọn phiên thử, không phụ thuộc bản mới)
# shellcheck disable=SC1090
( . "$ENVF" ) >/dev/null 2>&1 || die "đọc $ENVF lỗi"
rcx(){ ( . "$ENVF"; u=(); [ -n "${BUS_USER:-}" ] && u=(--user "$BUS_USER")
  if [ -n "${BUS_CONTAINER:-}" ] && [ -z "${BUS_REMOTE:-}" ]; then docker exec -i "$BUS_CONTAINER" redis-cli "${u[@]}" -a "$BUS_PASS" --no-auth-warning "$@"
  else redis-cli -h "${BUS_HOST:-127.0.0.1}" -p "${BUS_PORT:-6390}" "${u[@]}" -a "$BUS_PASS" --no-auth-warning "$@"; fi ); }

# ---- 5. thử khói bằng MỘT phiên thử TÊN RIÊNG (không dùng tên thật nào của đội), cả hai chiều cũ/mới
smoke() { # smoke BIN LABEL — BIN là bản đang thử (đường phát hành trước đổi; $LINK sau đổi)
  local NEW=$1 LABEL=$2 T=rollouttest-$$-$RANDOM W; W=$(mktemp -d); local ok=1 out
  local SID=rollout-$TS-$$
  cleanup_smoke() { rcx DEL "bus:inbox:$T" "bus:status:$T" "bus:watch:$T" "bus:wmeta:$T" "bus:wbeat:$T" "bus:role:$T" >/dev/null 2>&1
    rcx HDEL bus:members "$T" >/dev/null 2>&1; rm -rf "$W"; }
  # Dọn cả khi bị giết giữa chừng (INT/TERM) hoặc thoát bất thường — trap RETURN không chạy trong các trường hợp đó (N1 sonnet-2).
  trap 'cleanup_smoke' EXIT; trap 'cleanup_smoke; exit 130' INT TERM
  ( cd "$W" && git init -q . ) || { say "SMOKE: không tạo được repo tạm"; return 1; }
  local E=(env -C "$W" BUS_ENV="$ENVF" CLAUDE_CODE_SESSION_ID="$SID" CSB_IN_CLAUDE=0 CSB_NAME="$T")
  chk(){ if [ "$2" = 0 ]; then say "SMOKE ok   : [$LABEL] $1"; else say "SMOKE ĐỎ   : [$LABEL] $1 :: $3"; ok=0; fi; }
  out=$("${E[@]}" "$NEW" doctor 2>&1); chk "doctor (bản mới)" $(grep -q "OK  doctor" <<<"$out" && echo 0 || echo 1) "$(tail -2 <<<"$out")"
  out=$("${E[@]}" "$NEW" profile save "$T" worker --channel default 2>&1); chk "profile save (bản mới)" $(grep -q "name=$T" <<<"$out" && echo 0 || echo 1) "$out"
  out=$("${E[@]}" "$NEW" profile show 2>&1); chk "profile show (bản mới) đúng tên thử" $(grep -q "$T" <<<"$out" && echo 0 || echo 1) "$out"
  out=$("${E[@]}" "$NEW" send -t INFO "$T" "$T" "rollout-new->new" <<<"thân tin mới→mới" 2>&1); chk "send (bản mới)" $(grep -q '^sent' <<<"$out" && echo 0 || echo 1) "$out"
  out=$("${E[@]}" "$OLDREAL" send -t INFO "$T" "$T" "rollout-old->new" <<<"thân tin cũ→mới" 2>&1); chk "tương thích: bản CŨ gửi được vào hòm thư" $(grep -q '^sent' <<<"$out" && echo 0 || echo 1) "$out"
  # Poll tới khi thấy CẢ HAI tin (tối đa ~30 s) thay vì chờ cố định: máy tải cao (build Go song song) từng làm khói đỏ giả khi chờ 4 s.
  CSB_NO_JOIN=1 timeout 40 "${E[@]}" "$NEW" watch "$T" > "$W/watch.out" 2>&1 & local wp=$!
  for _ in $(seq 60); do grep -q 'rollout-new->new' "$W/watch.out" && grep -q 'rollout-old->new' "$W/watch.out" && break; sleep 0.5; done
  kill $wp 2>/dev/null; wait $wp 2>/dev/null; out=$(cat "$W/watch.out")
  chk "watch (bản mới) nhận được tin của bản mới" $(grep -q 'rollout-new->new' <<<"$out" && echo 0 || echo 1) "$(head -c 300 <<<"$out")"
  chk "watch (bản mới) nhận được tin của bản CŨ" $(grep -q 'rollout-old->new' <<<"$out" && echo 0 || echo 1) "$(head -c 300 <<<"$out")"
  "${E[@]}" "$NEW" send -t INFO "$T" "$T" "rollout-new->old" <<<"x" >/dev/null 2>&1
  out=$("${E[@]}" "$OLDREAL" history "$T" 5 2>&1); chk "tương thích: bản CŨ đọc được (history) tin của bản mới" $(grep -q 'rollout-new->old' <<<"$out" && echo 0 || echo 1) "$(head -c 300 <<<"$out")"
  "${E[@]}" "$NEW" profile clear >/dev/null 2>&1
  cleanup_smoke; trap - EXIT INT TERM
  left=$(rcx EXISTS "bus:inbox:$T" "bus:watch:$T" "bus:status:$T"); [ "$left" = 0 ] && say "SMOKE ok   : đã dọn sạch phiên thử $T" || { say "SMOKE ĐỎ   : còn $left key của $T"; ok=0; }
  [ "$ok" = 1 ]
}
if [ "$SMOKE" = 1 ]; then smoke "$NEW" "trước đổi" || die "thử khói KHÔNG đạt — chưa đổi symlink"; else say "BỎ QUA thử khói (--no-smoke)"; fi
[ "$YES" = 1 ] || { say "xem trước xong: không đổi gì. Chạy lại với --yes để đổi."; exit 0; }

# ---- 6. ghi trạng thái (sau khói đạt) rồi đổi symlink nguyên tử
write_state
TMPL=$LINK.new.$$
ln -s "$NEW" "$TMPL" && mv -Tf "$TMPL" "$LINK" || { rm -f "$TMPL"; die "đổi symlink thất bại (symlink cũ còn nguyên)"; }
say "đã đổi: $LINK -> $(readlink "$LINK")"

# ---- 7. kiểm sau đổi: doctor + lại cả thử khói (send/history/watch...) QUA SYMLINK (F5); hỏng thì tự lùi
revert() { say "$1 — tự lùi"; sed -i 's/^status=.*/status=reverted/' "$STATEFILE"; CSB_STATE=$STATE "$(dirname "$0")/rollback.sh" "$STATEFILE" --locked || true; exit 1; }
post=$("$LINK" doctor 2>&1); grep -q "OK  doctor v$NEWVER" <<<"$post" || revert "kiểm sau đổi ĐỎ (doctor): $(tail -3 <<<"$post")"
say "kiểm sau đổi: $(grep 'OK  doctor' <<<"$post")"
if [ "$SMOKE" = 1 ]; then smoke "$LINK" "sau đổi, qua symlink" || revert "thử khói sau đổi (qua symlink) ĐỎ"; fi
sed -i 's/^status=.*/status=done/' "$STATEFILE"
cat <<MSG
[rollout] XONG.  Watcher/Monitor đang chạy giữ bản cũ tới khi khởi động lại (không bị hỏng: file cũ không bị ghi đè); phiên mới dùng bản mới.
[rollout] LÙI:   $(cd "$(dirname "$0")" && pwd)/rollback.sh $STATEFILE      (hoặc không tham số: tự chọn lượt rollout đang có hiệu lực)
MSG
