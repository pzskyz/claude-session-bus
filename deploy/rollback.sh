#!/usr/bin/env bash
# rollback.sh — lùi rollout.sh: trả symlink về đúng đích cũ (nguyên tử), kiểm doctor.
#   rollback.sh [FILE_STATE]
# Không tham số: chọn lượt rollout ĐANG CÓ HIỆU LỰC = lượt có release mới chính là đích symlink hiện tại (F1: không chọn bừa
# "state mới nhất", nên lượt thất bại/đã lùi không làm lùi sai). Nếu symlink đã ở bản cũ của một lượt: in "không có gì để lùi", exit 0.
# Có thể lùi từng bước qua nhiều lượt (A rồi B ⇒ lùi về A, chạy lại ⇒ về bản gốc). Không xoá bản mới, không đụng dữ liệu bus/sổ.
set -uo pipefail
STATE=${CSB_STATE:-$HOME/.local/share/claude-session-bus/rollout}
LINK=${CSB_LINK:-$HOME/.local/bin/claude-session-bus}
SF=""; LOCKED=0
for a in "$@"; do case "$a" in --locked) LOCKED=1 ;; *) SF=$a ;; esac; done
die(){ echo "[rollback] LỖI: $*" >&2; exit 1; }
if [ "$LOCKED" = 0 ]; then
  mkdir -p "$STATE" && exec 9>"$STATE/.lock" && flock -n 9 || die "đang có một lượt rollout/rollback khác chạy (khoá $STATE/.lock)"
fi
get(){ sed -n "s/^$2=//p" "$1" | head -1; }
if [ -z "$SF" ]; then
  CUR=$(readlink "$LINK" 2>/dev/null || true); ALREADY=""
  while IFS= read -r f; do
    [ -n "$f" ] || continue
    [ "$(get "$f" link)" = "$LINK" ] || continue
    if [ "$CUR" = "$(get "$f" new_release)/scripts/claude-session-bus" ]; then SF=$f; break; fi
    [ -z "$ALREADY" ] && [ "$CUR" = "$(get "$f" old_target)" ] && ALREADY=$f
  done < <(ls -1t "$STATE"/rollout-*.state 2>/dev/null)
  if [ -z "$SF" ]; then
    [ -n "$ALREADY" ] && { echo "[rollback] $LINK đã ở bản cũ ($CUR, theo $ALREADY): không có gì để lùi."; exit 0; }
    echo "[rollback] LỖI: $LINK ($CUR) không trỏ vào bản phát hành nào của rollout.sh trong $STATE; không biết lùi về đâu (truyền FILE_STATE nếu chắc)." >&2; exit 3
  fi
fi
[ -f "$SF" ] || die "không thấy file trạng thái $SF"
LINK=$(get "$SF" link); OLD=$(get "$SF" old_target); OLDREAL=$(get "$SF" old_real); OLDVER=$(get "$SF" old_version)
[ -n "$LINK" ] && [ -n "$OLD" ] || die "$SF thiếu link/old_target"
[ -f "$OLDREAL" ] || { # file cũ biến mất: khôi phục từ bản sao lưu
  BK=$(ls -1t "$STATE"/backups/claude-session-bus.$OLDVER.*.bak 2>/dev/null | head -1)
  [ -n "$BK" ] || die "$OLDREAL mất và không có bản sao lưu"
  mkdir -p "$(dirname "$OLDREAL")" && cp -p "$BK" "$OLDREAL" && echo "[rollback] đã khôi phục $OLDREAL từ $BK"; }
CUR=$(readlink "$LINK" 2>/dev/null || true)
TMPL=$LINK.rb.$$
ln -s "$OLD" "$TMPL" && mv -Tf "$TMPL" "$LINK" || { rm -f "$TMPL"; die "đổi symlink thất bại"; }
echo "[rollback] $LINK: $CUR -> $(readlink "$LINK")"
sed -i 's/^status=.*/status=rolled-back/' "$SF" 2>/dev/null || true
out=$("$LINK" doctor 2>&1); if grep -q "OK  doctor v$OLDVER" <<<"$out"; then echo "[rollback] $(grep 'OK  doctor' <<<"$out")"; else
  echo "[rollback] CẢNH BÁO: doctor sau lùi không đạt:"; tail -3 <<<"$out"; exit 2; fi
echo "[rollback] XONG. Phiên/watcher đang chạy bản mới tiếp tục tới khi khởi động lại; phiên mới dùng bản cũ."
