#!/usr/bin/env bash
# Cài claude-session-bus: container Redis + client + (tuỳ chọn) skill.
#   scripts/install.sh [--skill [DIR]] [--no-container] [--port N] [--container NAME]
#     --skill [DIR]    chép skill vào DIR/skills/claude-session-bus (mặc định $CLAUDE_CONFIG_DIR hoặc ~/.claude); lặp được nhiều lần
#     --no-container   chỉ cài client/skill (dùng bus ở máy khác: sửa ~/.config/claude-session-bus/env, BUS_REMOTE=1)
# Biến môi trường: CSB_CONTAINER (claude-session-bus) CSB_PORT (6390) CSB_VOLUME (claude-session-bus-data)
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONTAINER="${CSB_CONTAINER:-claude-session-bus}"; PORT="${CSB_PORT:-6390}"; VOLUME="${CSB_VOLUME:-claude-session-bus-data}"
CFG_DIR="$HOME/.config/claude-session-bus"; ENV_FILE="$CFG_DIR/env"
BIN_DIR="$HOME/.local/bin"
DO_CONTAINER=1; SKILL_DIRS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --no-container) DO_CONTAINER=0 ;;
    --port) PORT=$2; shift ;;
    --container) CONTAINER=$2; shift ;;
    --skill) if [ $# -gt 1 ] && [[ "$2" != --* ]]; then SKILL_DIRS+=("$2"); shift; else SKILL_DIRS+=("${CLAUDE_CONFIG_DIR:-$HOME/.claude}"); fi ;;
    -h|--help) sed -n '2,8p' "$0"; exit 0 ;;
    *) echo "tham số lạ: $1" >&2; exit 1 ;;
  esac; shift
done

echo "== 1/4 cấu hình"
mkdir -p "$CFG_DIR"; chmod 700 "$CFG_DIR"
if [ ! -f "$ENV_FILE" ]; then
  pass=$(head -c 32 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 32)
  umask 077
  { echo "BUS_PASS=$pass"; echo "BUS_HOST=127.0.0.1"; echo "BUS_PORT=$PORT"
    [ $DO_CONTAINER = 1 ] && echo "BUS_CONTAINER=$CONTAINER"; } > "$ENV_FILE"
  echo "   đã tạo $ENV_FILE (chmod 600, mật khẩu ngẫu nhiên — đừng commit/dán)"
else
  echo "   giữ nguyên $ENV_FILE"
fi
chmod 600 "$ENV_FILE"
# shellcheck disable=SC1090
. "$ENV_FILE"

echo "== 2/4 container Redis"
if [ $DO_CONTAINER = 1 ]; then
  command -v docker >/dev/null || { echo "Cần docker (hoặc dùng --no-container với Redis có sẵn)" >&2; exit 1; }
  if docker ps -a --format '{{.Names}}' | grep -qx "$CONTAINER"; then
    docker start "$CONTAINER" >/dev/null 2>&1 || true; echo "   container $CONTAINER đã có"
  else
    docker run -d --name "$CONTAINER" --restart unless-stopped \
      -p "127.0.0.1:${BUS_PORT:-$PORT}:6379" -v "$VOLUME:/data" redis:7-alpine \
      redis-server --requirepass "$BUS_PASS" --appendonly yes --maxmemory 128mb --maxmemory-policy noeviction >/dev/null
    echo "   đã chạy $CONTAINER (127.0.0.1:${BUS_PORT:-$PORT}, volume $VOLUME)"
  fi
  for _ in $(seq 1 20); do
    docker exec "$CONTAINER" redis-cli -a "$BUS_PASS" --no-auth-warning PING 2>/dev/null | grep -q PONG && break; sleep 0.5
  done
else
  echo "   bỏ qua (--no-container)"
fi

echo "== 3/4 skill + client"
mkdir -p "$BIN_DIR"
CLIENT_SRC="$HERE/skills/claude-session-bus/scripts/claude-session-bus"
for d in "${SKILL_DIRS[@]:-}"; do
  [ -n "$d" ] || continue
  mkdir -p "$d/skills"; rm -rf "$d/skills/claude-session-bus"; cp -a "$HERE/skills/claude-session-bus" "$d/skills/claude-session-bus"
  echo "   skill → $d/skills/claude-session-bus"
  CLIENT_SRC="$d/skills/claude-session-bus/scripts/claude-session-bus"
done
ln -sfn "$CLIENT_SRC" "$BIN_DIR/claude-session-bus"
echo "   client → $BIN_DIR/claude-session-bus"
case ":$PATH:" in *":$BIN_DIR:"*) ;; *) echo "   LƯU Ý: thêm $BIN_DIR vào PATH" ;; esac

echo "== 4/4 kiểm tra"
"$BIN_DIR/claude-session-bus" doctor
echo
echo "Xong. Mỗi phiên Claude: chốt NAME rồi chạy Monitor 'claude-session-bus watch <NAME>'."
echo "Cài plugin thay vì copy: /plugin marketplace add <đường-dẫn-hoặc-github>/claude-session-bus ; /plugin install claude-session-bus@claude-session-bus"
