#!/usr/bin/env bash
# apply-skill-patch.sh — áp bản vá SKILL.md (hành vi client v2.9) vào các bản skill đã cài. Mặc định CHỈ xem trước (patch --dry-run).
#   apply-skill-patch.sh [--yes]      CSB_SKILL_DIRS="dir1 dir2" để đổi danh sách (mặc định: ~/.claude và ~/.claude-personal)
# Chạy CÙNG LÚC hoặc TRƯỚC rollout.sh --yes (điều kiện của opus-reviewer): agent cần biết `profile save` là bắt buộc trước khi send.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); YES=0; [ "${1:-}" = --yes ] && YES=1
DIRS=${CSB_SKILL_DIRS:-"$HOME/.claude/skills/claude-session-bus:claude $HOME/.claude-personal/skills/claude-session-bus:claude-personal"}
rc=0
for e in $DIRS; do d=${e%%:*}; n=${e##*:}; P=$HERE/skill-patches/SKILL.$n.patch
  [ -f "$d/SKILL.md" ] && [ -f "$P" ] || { echo "[skill] bỏ qua $d (thiếu SKILL.md hoặc bản vá $P)"; continue; }
  if grep -q 'Thay đổi hành vi từ client v2.9' "$d/SKILL.md"; then echo "[skill] $d: đã có mục v2.9, bỏ qua"; continue; fi
  if ! patch --dry-run -s "$d/SKILL.md" "$P" >/dev/null 2>&1; then echo "[skill] $d: bản vá KHÔNG áp được (SKILL.md đã đổi?) — cần tạo lại bản vá" >&2; rc=1; continue; fi
  if [ "$YES" = 1 ]; then cp -p "$d/SKILL.md" "$d/SKILL.md.bak-$(date +%Y%m%d-%H%M%S)" && patch -s "$d/SKILL.md" "$P" && echo "[skill] $d: đã áp (bản sao lưu SKILL.md.bak-*)" || rc=1
  else echo "[skill] $d: áp được (xem trước; thêm --yes để áp)"; fi
done
exit $rc
