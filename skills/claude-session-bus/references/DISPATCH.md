# Phân phối công việc (manager → worker → reviewer)

## Trạng thái task

```
QUEUED → ASSIGNED → ACKED → IN-PROGRESS → REVIEW-REQ → IN-REVIEW → (CHANGES → IN-PROGRESS)* → MERGED → DONE
                         ↘ BLOCKED (quay lại IN-PROGRESS khi gỡ)        ↘ REJECTED / REASSIGNED
```

Board (`templates/BOARD.md`) giữ trạng thái; mỗi chuyển trạng thái tương ứng một tin bus.

## Phong bì TASK (thân tin, manager → worker)

```
id:        <ID ngắn, duy nhất, ví dụ HUB-3>
title:     <một dòng>
repo/branch/worktree: <ở đâu làm; worker không làm ngoài đây>
base:      <commit/nhánh gốc>
scope:     <được sửa gì / KHÔNG được đụng gì>
acceptance:<tiêu chí đạt, kiểm được>
gate:      <lệnh test/lint phải chạy thật và dán kết quả>
priority:  P0|P1|P2     deadline: <tuỳ chọn>
reviewer:  <NAME hoặc "manager chọn người rảnh">
resources: <slot máy/DB/cổng nếu dùng chung>
notes:     <ràng buộc, tài liệu liên quan>
```

Subject: `[TASK] <ID> — <title>`, `-k <ID>`, `type TASK`.

## Bảng tin và hồi đáp

| TYPE | Từ → Tới | Khi nào | Phải hồi đáp? |
|---|---|---|---|
| TASK | manager → worker | giao việc | **ACK** (≤ vài phút) |
| ACK | worker → manager | nhận/không nhận, ước lượng | không |
| STATUS | worker → manager | mốc có ý nghĩa | không |
| BLOCKED | bất kỳ → manager | kẹp, cần gì từ ai | manager xử lý lượt kế |
| QUESTION | bất kỳ → bất kỳ | cần quyết định/thông tin | **ANSWER** |
| ANSWER | → người hỏi | trả lời, `reply_to` = id câu hỏi | không |
| REVIEW-REQ | worker → reviewer (+manager) | đã chạy thật gate, có commit | **REVIEW** |
| REVIEW | reviewer → tác giả **+ manager** | kết luận + finding | tác giả sửa rồi REVIEW-REQ lại |
| DONE | worker/manager → manager/board | sau khi gộp/xác nhận | không |
| IDLE | worker → manager | hết việc | manager giao việc hoặc cho tự nhận |
| INFO | bất kỳ | thông tin không cần hành động | không |
| ALERT | bất kỳ → manager | sự cố khẩn (mất dữ liệu, tài nguyên) | manager xử lý/báo user |

Chống ping-pong: không hồi đáp ACK/STATUS/DONE/INFO. Hai bên không trao đổi quá ~3 vòng cho một vấn đề; vượt thì manager quyết hoặc hỏi user.

## Chính sách giao việc

1. Mỗi worker ≤ 1 task đang chạy (task nhỏ độc lập có thể thêm). Manager tra `who` + board trước khi giao.
2. Chọn worker theo năng lực/lịch sử chất lượng và tải hiện tại; việc rủi ro cao giao người đáng tin hoặc kèm reviewer chỉ định.
3. **Tự nhận việc** chỉ khi manager cho phép (ghi ở ROSTER): worker rảnh lấy mục đầu hàng đợi, ghi tên trên board rồi gửi `ACK`. Trùng việc thì manager gạt lại.
4. **Review giao người rảnh**, khác tác giả. Không có ai rảnh và việc <5 phút thì manager tự review.
5. Worker không `ACK` trong thời hạn thỏa thuận (mặc định 10 phút khi đang canh) → manager gửi lại một lần; vẫn im thì coi là offline: `who` kiểm, đổi người và ghi board. Không kill/đổi phiên của họ.
6. Quá 3 lần `CHANGES` cho cùng task → manager đổi tác giả hoặc tách việc.
7. Xung đột tài nguyên dùng chung (máy, cổng, DB test): manager cấp **slot** trong board; việc nhạy tải chạy một mình.

## Review (chi tiết ROLES.md → Reviewer)

- `REVIEW-REQ` phải có: commit SHA, base, lệnh gate + dòng kết quả thật, đường dẫn bằng chứng.
- Reviewer trả `REVIEW` cho **tác giả và manager** cùng lúc. Kết luận ghi ở subject.
- Manager chỉ gộp khi có `REVIEW … ĐẠT` (hoặc chủ động chấp nhận rủi ro và ghi lý do vào board).

## Reviewer gate

Reviewer là worker on-demand, không bắt buộc online. Online thì review chặn trước khi gộp; offline thì hai worker khác review + verify và ghi "chờ audit". Chi tiết và điều kiện: `REVIEWER-GATE.md`.

## Vòng lặp nghe-và-phân-phối của manager

1. `claude-session-bus team` → ai RẢNH, ai KẸT, ai OFFLINE.
2. Có người rảnh và có việc trong hàng đợi → `task assign <ID> <NAME>` ngay.
3. Có người kẹt → xử lý `BLOCKED` trước khi giao việc mới.
4. `board` → task quá lâu không đổi trạng thái thì hỏi người làm (một tin) hoặc đổi người.
5. Ghi vào board/log của dự án; bus chỉ là kênh.

## Dùng lệnh task/board để chạy vòng đời

| Bước | Lệnh |
|---|---|
| Đăng việc | `task new ID "mô tả"` (open) |
| Giao | `task assign ID NAME` (assigned + gửi TASK) |
| Chờ review / verify | `task move ID review` / `task move ID verify` |
| Chốt | `task done ID` |
| Xem | `board`, `board --all`, `task show ID`, `log` |

## Việc nên có ở dự án (xem templates)

`ROSTER.md` (ai là NAME gì, làm gì, quyền tự nhận), `BOARD.md` (bảng task), sổ vi phạm tuỳ chọn, thư mục `evidence/` cho bằng chứng dài.
