# Danh tính, memory và cách xưng danh

Nguyên tắc cứng để không miss context / nhầm vai trò giữa các phiên Claude Code dùng chung bus.

## Vấn đề đã xảy ra

Memory Claude Code **chung cho cả máy + project**, không cách ly theo session. Ghi "session này = tên X" thì phiên Y đọc lại cũng thấy và dễ xưng nhầm. Đã xảy ra:

- 07/11: phiên pid 218504 đọc `.claude/bus-name` (file chung, bị phiên pid 388614 ghi đè thành `dpbb`) + `who` + `git user` → ký 2 tin STATUS nhầm là `dpbb`; thực tế hồ sơ riêng `bus-name.d/218504` = `zcode-worker`.
- 10/11: phiên pid 3666033 đọc file chung + `who` (đều ghi `zcode-worker`) → kết luận sai identity, kill 3 cron manager; thực tế `bus-name.d/3666033` = `co-co-manager` role=manager.

File chung `.claude/bus-name` bị phiên nào `profile save` sau cùng ghi đè — **không phải căn cứ danh tính**. `who` / `git user` / memory `session-name-*` cũng không.

## Bảng phân loại

| Loại | Cất ở đâu | Phạm vi | Cách dùng |
|---|---|---|---|
| **Danh tính phiên (tên/vai/bus)** | `claude-session-bus profile show` + `.claude/bus-name.d/<pid>` | Riêng theo pid | **Căn cứ duy nhất.** Trước khi ký tin / xưng tên → chạy `profile show`, theo kết quả |
| **Memory "phiên X từng làm Y"** | memory chung, gắn `originSessionId`, header `LỊCH SỬ` | Lịch sử tham chiếu | Tra "ai/phiên nào đã làm Y", **KHÔNG** áp dụng cho "tôi tên gì" |
| **Quy ước chào/ký** | memory kiểu `greet-with-name` | Theo profile show | Chào bằng tên sếp đặt cho **CHÍNH** hội thoại này (xác nhận qua profile show) |
| **Quy trình / luật / quyết định sếp** | memory type=feedback/project | Chung, đúng cho tất cả phiên | Áp cho mọi phiên |
| **Quy ước vai trò (manager/worker/reviewer)** | `role` trong `profile show` | Theo role | Áp theo role hiện tại, **không** theo memory `session-name-*` |

## Nguyên tắc cứng

1. **Danh tính = `profile show` (theo pid), không phải memory.** Memory Claude Code chung máy+project, không cách ly session. Căn cứ duy nhất: `claude-session-bus profile show` (đọc hồ sơ riêng `.claude/bus-name.d/<pid phiên Claude>`) hoặc NAME người dùng chốt ở lệnh `/claude-session-bus`. File `~/.claude/bus-name` (chung, bị ghi đè), `who`, `git user`, tên thư mục, tên persona, memory `session-name-*` đều **không** đáng tin cho danh tính.

2. **KHÔNG ghi memory mới dạng "session này = tên X".** Tên = `profile show` là đủ. Muốn lưu "phiên X đã làm việc Y" → ghi dạng LỊCH SỬ (gắn `originSessionId` + header `LỊCH SỬ`), **không** kèm câu "dùng tên này khi nhận task" / "mở đầu câu bằng X".

3. **Memory `session-name-*` = lịch sử, không xưng tên.** Khi thấy memory kiểu "[Tên phiên: X]" → coi là bản lịch sử (ai đã làm gì), **không** áp dụng "mở đầu câu bằng X" cho phiên hiện tại trừ khi `profile show` xác nhận đúng tên đó.

4. **Cách chào đúng:** mở đầu câu trả lời gửi user bằng tên sếp đặt cho **CHÍNH hội thoại này**, xác nhận bằng `profile show`. Không chào bằng tên memory lịch sử (vd không phải mọi phiên manager đều chào "Cô cô Manager chào sếp" — chỉ phiên nào `profile show` trả `co-co-manager` mới vậy, và chỉ khi sếp đã đặt tên đó cho hội thoại hiện tại).

5. **Quy ước vai trò áp theo `role` trong profile show**, không theo memory. Vd quy ước "toàn quyền điều phối, giao luôn, verify phụ" — áp cho phiên nào `profile show` trả `role=manager`, không phải phiên nào đọc memory `session-name-co-co-manager`.

## Khi nào kiểm tra lại `profile show`

- Đầu phiên, trước khi vào vai / ký tin nhắn đầu tiên.
- Trước khi gửi tin bus (đặc biệt STATUS/REVIEW-REQ có chữ ký `FROM`).
- Khi thấy kết quả `who` / `.claude/bus-name` / `git user` khác tên mình dự định ký.
- Khi resume / khởi động lại session (pid đổi, hồ sơ riêng theo pid mới).
- Khi memory gợi ý "bạn là X" nhưng cảm thấy không khớp ngữ cảnh → kiểm profile show để chắc.

`profile show` rẻ (1 lệnh, đọc file local), không tốn quota — cứ kiểm khi nghi.

## Chống ghi đè nhầm

`profile save` viết cả file chung `.claude/bus-name` **và** hồ sơ riêng `.claude/bus-name.d/<pid>`. `profile show`/`suggest` ưu tiên hồ sơ riêng nên file chung bị phiên khác ghi đè cũng không đổi danh tính phiên mình. Vẫn nên:

- Không chạy `profile save` cho tên/phạm vi không phải mình (đừng "sửa hộ" tên người khác).
- Gặp `CẢNH BÁO hồ sơ` từ `watch` (name/repo lệch, vai `?`, tách tên trơn) → sửa hồ sơ mình trước khi làm việc.
- Muốn đổi vai/name trong cùng session → `--change-role` / `--new-person`, không xoá file người khác.

## Liên kết

- `references/ROLE-START.md` — chuỗi khởi động theo vai.
- `references/ROLES.md` — quyền, ranh giới từng vai.
- `references/LESSONS.md` — bài học thực tế (gồm các sự cố identity đã xảyra).
- Memory tham chiếu (project, không phải của skill): `memory-chung-rieng`, `bus-identity-use-profile-show`, `identity-isolation-no-borrowing`, `greet-with-name`.
