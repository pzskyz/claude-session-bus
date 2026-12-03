# ask — hỏi ai thì người ấy trả lời (BUS-ASK-ROUTING-1203)

Câu sếp hỏi (`ask`, trang web **Sếp hỏi**) luôn có **một người được hỏi (owner)**. Chỉ owner (hoặc người sếp thêm `--allow`) ghi câu trả lời; người khác góp ý. Việc phân giải đích nằm ở client bash (có roster Redis và hồ sơ phiên); `web/ledger.py` chỉ lưu và kiểm owner/allow.

## CLI

| Lệnh | Tác dụng |
|---|---|
| `ask new --to TÊN --q TEXT` | Hỏi đích danh. TÊN phải có trong roster (`bus:members`) hoặc từng khai trạng thái. Người đó **offline vẫn gửi được**: câu `open`, nhận khi vào lại; lệnh in "→ giao cho TÊN: offline — sẽ nhận khi vào lại". |
| `ask new --channel KÊNH --q TEXT` (hoặc `--to @manager:KÊNH`) | Phân giải manager **live** duy nhất của kênh. Không có hoặc nhiều hơn một ⇒ **từ chối** và gợi ý chọn đích danh (không đoán). |
| `ask new --q TEXT` (không đích) | Chỉ khi toàn bus có **đúng một** manager live; ngược lại từ chối. |
| `ask answer ID --file F\|-` | Ghi câu trả lời. `answered_by` = tên trong **hồ sơ phiên** (`CSB_NAME` hoặc `profile`), **không** lấy từ `--by`. Người không phải owner/allow bị từ chối (exit 1). Thay mặt người khác: `--as-other "lý do" --by TÊN` (ghi nhật ký `ask-as-other`). |
| `ask note ID --file F\|-` | Góp ý có tên; **không** đổi trạng thái và không phải câu trả lời. |
| `ask allow ID --names a,b` | Thêm người được trả lời; chỉ khi `CSB_BOSS=1` (quyết định của sếp). Cũng có `ask new ... --allow a,b`. |
| `ask overdue [--me TÊN [--chan KÊNH]]` | Không `--me`: mọi câu open quá 15 phút (xem tay). Có `--me`: chỉ câu owner = TÊN; `--chan` (manager kênh) thêm câu của kênh mà owner **không live**. `watch` tự gọi dạng này, nên không còn "mọi manager nhận mọi câu". |
| `ask list [--open] [--channel K]` | Có cột owner. |

`ledger ask ...` đi qua cùng chính sách (alias).

## Web

- **/asks**: ô **Hỏi ai** (bắt buộc, không chọn sẵn): danh sách theo kênh, mỗi dòng "tên — vai — live | offline — sẽ nhận khi vào lại". Máy chủ từ chối (400) khi thiếu owner hoặc owner không có trong roster. Tin QUESTION báo bus tới **đúng owner** (xếp hàng nếu offline). `/asks?to=TÊN` chọn sẵn; `/asks?ch=KÊNH` lọc theo kênh.
- **/team**: mỗi thành viên có nút **Hỏi** (hộp thoại gửi thẳng cho người đó; không JS thì liên kết `/asks?to=TÊN`).
- **/ledger** (sổ việc): mỗi mục hiện owner · kênh; lọc `?ch=KÊNH`. Mục cũ không có trường này được hiểu là `chu-chu@ccam-platform` / `ccam-platform`.

## Dữ liệu và migration

`boss_asks` thêm cột `channel` (mặc định `ccam-platform`), `allow` (JSON list), `notes` (JSON list). DB cũ được nâng **một lần** khi mở bằng mã mới: sao lưu `ledger.sqlite.bak-<thời điểm>` (API backup của SQLite, 0600) → `ALTER TABLE ADD COLUMN` trong `BEGIN IMMEDIATE` → owner `boss-web` (web cũ) đổi thành `chu-chu@ccam-platform`. Mã **cũ** vẫn đọc/ghi DB đã nâng (chọn cột tường minh, cột mới có mặc định) nên **lùi bản không cần lùi DB**. Mục sổ việc (`items`, JSON) không đổi schema: thiếu `channel`/`owner` thì đọc ra mặc định.

## Giới hạn đã biết

- `ask new` từ CLI không tự gửi tin bus tới owner (web thì có); owner thấy câu qua `ask overdue`/`watch` sau 15 phút hoặc người hỏi báo riêng.
- Tên phiên trên bus chỉ gồm chữ thường, số, `_`, `-` (và `@kênh`); tên khác bị `send` từ chối.
- Liveness của người được hỏi dùng cùng phán quyết với `send`/`team` (`watcher_verdict`); trang web coi "có khóa canh" là live (đúng như trang Đội).
