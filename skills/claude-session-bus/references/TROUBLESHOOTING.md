# Xử lý sự cố

| Triệu chứng | Nguyên nhân / cách xử lý |
|---|---|
| `Thiếu .../env` | chưa cài: chạy `scripts/install.sh` |
| `LỖI không kết nối được Redis` | container chết: `docker start claude-session-bus`; hoặc sai cổng/mật khẩu trong env |
| `ĐÃ CÓ phiên khác canh 'x'` | NAME trùng, hoặc **watcher zombie** (phiên đã chết nhưng tiến trình `watch` mồ côi vẫn làm mới khóa mãi và NUỐT tin). Chạy `claude-session-bus who` xem phán quyết holder (`live`/`orphan`/`detached`/`dead`/`remote`) rồi `claude-session-bus reclaim x`: tự lấy khi holder chết/mồ côi, từ chối khi còn sống; chỉ `reclaim x --force` khi chắc phiên đó đã bỏ. Tin zombie đã nuốt KHÔNG giao lại: đọc `history x 25` hoặc `watch x --history N` |
| `profile save` exit 6 | channel đã có manager live (luật 1 manager/project): nối tiếp đúng tên đó, hoặc `reclaim` nếu nó là zombie; `--second-manager` chỉ khi người dùng chủ động |
| `task assign` TỪ CHỐI: chưa bắt tay | người nhận JOIN=chờ-welcome/chưa-echo: chờ họ `joined`, hoặc `welcome <NAME> <TÊN>` nếu không ai chào; `--force` khi người dùng đồng ý |
| `ALERT [bắt tay]` | không ai live chạy client ≥2.7 để tự chào: manager chạy `claude-session-bus welcome <NAME> <TÊN_MANAGER>` |
| `sessions` cờ MANAGER-THỪA | 2 manager live cùng channel: hỏi người dùng giữ ai; phiên còn lại `status set off` rồi thoát watch |
| `who` ghi `[detached]` | watcher cha là systemd/init (chạy tách rời cố ý hoặc mồ côi). Không tự kill: hỏi chủ phiên; `reclaim` từ chối trừ khi `--force` |
| Worktree bị `locked` (git) | Ngoài bus: `git worktree list` thấy `locked`; chỉ `git worktree unlock <path>` khi không tiến trình nào có cwd ở đó (`fuser -v <path>`) |
| Monitor hết hạn (30 phút) | bật lại `watch`; tin trong lúc đó không mất, được xả khi canh lại |
| Gửi xong không thấy hồi đáp | `who` xem người nhận có canh không; `pending NAME` xem tồn đọng; không có thì báo manager/user (đừng spam) |
| Người nhận ở máy khác | tunnel + `BUS_REMOTE=1` + redis-cli trên máy đó |
| Hiển thị thiếu cột type/task | tin gửi bằng client cũ v1; vẫn đọc được |
| Muốn xóa sạch bus | `docker rm -f claude-session-bus && docker volume rm claude-session-bus-data` (mất toàn bộ tin) |
