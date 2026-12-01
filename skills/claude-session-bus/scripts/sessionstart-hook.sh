#!/usr/bin/env bash
# SessionStart hook cho claude-session-bus.
# Chạy nhanh khi phiên Claude khởi động:
#   - doctor + 1 dòng profile (saved name/role/online)
#   - CẢNH BÁO nếu profile show (pid riêng) lệch git-user hoặc file chung .claude/bus-name
#     → chặn Claude mượn tên vai khác (gốc hỗn loạn đội nhiều manager+worker)
# Không chặn, không ghi file, không phỏng đoán danh tính.
# Đặt trong settings.json → hooks.SessionStart.
set -u
REPO="${CLAUDE_PROJECT_DIR:-$(pwd)}"
CMD="$(command -v claude-session-bus 2>/dev/null || true)"
if [ -z "$CMD" ]; then
  exit 0
fi

doc_first="$("$CMD" doctor 2>&1 | head -1 || true)"
prof="$("$CMD" profile show 2>&1 || true)"

# Trích name/role từ profile show (pid riêng = căn cứ đúng)
pname="$(printf '%s\n' "$prof" | sed -n 's/^name=//p' | head -1)"
prole="$(printf '%s\n' "$prof" | sed -n 's/^role=//p' | head -1)"

# Hai nguồn dễ gây mượn tên nhầm
gituser="$(git -C "$REPO" config user.name 2>/dev/null || true)"
busname_common="$(sed -n 's/^name=//p' "$REPO/.claude/bus-name" 2>/dev/null | head -1 || true)"

warn=""
if [ -n "$pname" ] && [ -n "$gituser" ] && [ "$pname" != "$gituser" ]; then
  warn="⚠️ profile=$pname nhưng git-user=$gituser → theo profile, KHÔNG xưng $gituser. "
fi
if [ -n "$pname" ] && [ -n "$busname_common" ] && [ "$pname" != "$busname_common" ]; then
  warn="${warn}⚠️ profile=$pname nhưng .claude/bus-name=$busname_common (bị phiên khác ghi đè) → theo profile. "
fi

# Dòng online ngắn để thấy ai đang live
online="$("$CMD" profile suggest 2>&1 | sed -n 's/^online=//p' | head -1 || true)"

base="[$doc_first] name=$pname role=$prole git-user=$gituser bus-name=$busname_common online=${online:-(none)}"
msg="${warn}${base}"
msg_esc="${msg//\\/\\\\}"
msg_esc="${msg_esc//\"/\\\"}"

printf '{"systemMessage":"[claude-session-bus] %s"}' "$msg_esc"
