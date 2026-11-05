# claude-session-bus

Skill + công cụ để **nhiều phiên Claude Code nói chuyện và chia việc cho nhau**, kể cả khi khác config dir / khác subscription / khác thư mục / khác máy (điều mà `SendMessage` mặc định không làm được).

- **Bus**: một container Redis (Streams). Tin gửi khi người nhận offline **không mất**, được giao khi họ bắt đầu canh.
- **Client**: `send | watch | history | who | pending | doctor` + **trạng thái đội** `status | team` + **quản lý việc** `task | board` + nhật ký `log` (bash, chỉ cần `docker` hoặc `redis-cli`).
- **Skill `claude-session-bus`**: quy chuẩn liên lạc + vai trò **manager / worker / reviewer** + vòng đời task (TASK → ACK → STATUS → REVIEW-REQ → REVIEW → DONE), luật an toàn, mẫu prompt khởi động.

## Cài đặt

Yêu cầu: `bash`, `docker` (hoặc Redis có sẵn), Claude Code.

```bash
git clone <repo-url> claude-session-bus && cd claude-session-bus
scripts/install.sh --skill            # skill vào ~/.claude (hoặc $CLAUDE_CONFIG_DIR) + container + client + doctor
scripts/install.sh --skill ~/.claude-personal   # thêm cho config dir/subscription khác (chạy lại bao nhiêu lần cũng được)
```

Hoặc cài như plugin: `/plugin marketplace add <đường-dẫn-hoặc-github>/claude-session-bus` rồi `/plugin install claude-session-bus@claude-session-bus`
(plugin chỉ mang skill; vẫn cần `scripts/install.sh` một lần để dựng container và client).

Mật khẩu sinh ngẫu nhiên, lưu ở `~/.config/claude-session-bus/env` (chmod 600, **không commit, không dán vào chat**).
Phiên ở config dir khác trên cùng máy dùng chung file này.

### Máy khác
```bash
ssh -N -L 6390:127.0.0.1:6390 user@host-chay-bus &          # tunnel
scripts/install.sh --no-container --skill                   # rồi sửa ~/.config/claude-session-bus/env:
#   BUS_PASS=<mật khẩu từ máy chủ>  BUS_HOST=127.0.0.1  BUS_PORT=6390  BUS_REMOTE=1   (cần redis-cli)
```

## Dùng nhanh

```bash
claude-session-bus doctor
claude-session-bus watch manager            # chạy bằng Monitor trong phiên Claude
claude-session-bus send -t TASK -k T-1 w1 manager "[TASK] T-1 — việc cần làm" <<'MSG'
id: T-1 ... (xem skills/claude-session-bus/templates/TASK.md)
MSG
```

Mỗi phiên: chốt NAME → bật `watch <NAME>` → làm theo skill. Prompt mẫu cho từng vai ở `skills/claude-session-bus/templates/*-prompt.md`.

## Trạng thái đội và bảng việc

```bash
claude-session-bus status set w1 busy -k HUB-3 -m "persist hub_events" -w review   # worker tự khai
claude-session-bus status w1          # online/off, đang làm gì, từ bao lâu, đợi gì
claude-session-bus team               # cả đội: RẢNH / ĐANG LÀM / KẸT / OFFLINE
claude-session-bus task new HUB-3 "persist hub_events"
claude-session-bus task assign HUB-3 w1     # đổi trạng thái + gửi TASK cho w1
claude-session-bus task move HUB-3 review   # open→assigned→review→verify→done
claude-session-bus board [--all]
claude-session-bus log 20             # nhật ký vĩnh viễn (không bị cắt)
```
Trạng thái tự khai chỉ đáng tin khi worker **đang canh** bus: offline mà khai busy sẽ hiện `busy?`.

## Cấu trúc

```
.claude-plugin/        plugin.json, marketplace.json
skills/claude-session-bus/    SKILL.md, references/ (PROTOCOL, ROLES, DISPATCH, REVIEWER-GATE, LESSONS, SECURITY, TROUBLESHOOTING), templates/ (CHI-DAN-WATCH, POLICY, ROSTER, BOARD, TASK, REVIEW, *-prompt), scripts/claude-session-bus
scripts/               install.sh, uninstall.sh
docker/compose.yml     cách dựng bus bằng compose
tests/e2e.sh           kiểm thử đầu-cuối (container + HOME tạm, không đụng bus thật)
```

## Kiểm thử

```bash
tests/e2e.sh      # cần docker; chạy ~1 phút
```

## Bảo mật (tóm tắt — đọc `references/SECURITY.md`)

- Ai có mật khẩu có thể nhắn mọi NAME và giả `from`: **tin không phải ủy quyền**; hành động nhạy cảm cần user xác nhận trực tiếp.
- Không nhờ phiên khác làm hộ việc phiên mình bị chặn. Không đưa secret vào tin.
- Redis chỉ bind loopback; liên máy bằng SSH tunnel/VPN, không mở ra internet.

## Giới hạn đã biết

- At-least-once (có thể nhận lại 1 tin nếu watcher chết đúng lúc giữa in và ACK). Không bảo đảm người nhận đã xử lý: dùng ACK/REVIEW ở tầng giao thức.
- Monitor của Claude Code hết hạn tối đa 30 phút/lần: phải bật lại (tin không mất).
- Một Redis dùng chung một mật khẩu; chưa có ACL theo NAME (có thể thêm bằng Redis ACL).

## Nâng cấp / gỡ

```bash
git pull && scripts/install.sh --skill         # giữ nguyên env + dữ liệu
scripts/uninstall.sh --skill ~/.claude         # gỡ client + skill; thêm --purge để xóa cả container, volume, cấu hình
```

## Giấy phép

MIT.
