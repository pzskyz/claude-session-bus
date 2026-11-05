#!/usr/bin/env bash
# Gỡ client + skill (không xóa container/dữ liệu trừ khi có --purge).
#   scripts/uninstall.sh [--skill DIR]... [--purge]
set -euo pipefail
PURGE=0; SKILL_DIRS=()
while [ $# -gt 0 ]; do
  case "$1" in --purge) PURGE=1 ;; --skill) SKILL_DIRS+=("$2"); shift ;; *) echo "tham số lạ: $1" >&2; exit 1 ;; esac; shift
done
rm -f "$HOME/.local/bin/claude-session-bus"
for d in "${SKILL_DIRS[@]:-}"; do [ -n "$d" ] && rm -rf "$d/skills/claude-session-bus"; done
if [ $PURGE = 1 ]; then
  CONTAINER="${CSB_CONTAINER:-claude-session-bus}"; VOLUME="${CSB_VOLUME:-claude-session-bus-data}"
  docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
  docker volume rm "$VOLUME" >/dev/null 2>&1 || true
  rm -rf "$HOME/.config/claude-session-bus"
  echo "đã xóa container, volume và cấu hình (mất toàn bộ tin)"
else
  echo "đã gỡ client/skill. Container + dữ liệu + cấu hình giữ nguyên (thêm --purge để xóa)."
fi
