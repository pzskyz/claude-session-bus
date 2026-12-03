#!/usr/bin/env python3
"""ledger — sổ việc/câu hỏi chờ sếp chốt: lưu SQLite riêng, dùng chung cho web (csbweb) và CLI.

Không ghi vào stream bus, không dùng chung file chỉ mục FTS. Thư mục 0700, file 0600.
Mỗi lần ghi tăng `version`. Chỉ thư viện chuẩn.

CLI (qua `claude-session-bus ledger ...`):
  list [--status boss|team|done] [--json]   get ID   set ID --json FILE|-   update ID --json FILE|-
  answers   (mục chưa done có câu trả lời chưa xử lý)   import FILE   handled ID   (đánh dấu đã xử lý)
  ask new --owner TÊN --q TEXT | answer ID --by TÊN | note ID --by TÊN | allow ID --names a,b | followup | close | unseen | list | get | overdue   (sếp hỏi — owner trả lời)
"""
import json, os, re, sqlite3, sys, threading, time

LEDGER_DIR = os.path.expanduser(os.environ.get("CSB_LEDGER_DIR", "~/.local/share/claude-session-bus/ledger"))
LEDGER_DB = os.path.join(LEDGER_DIR, "ledger.sqlite")
STATUSES = ("boss", "team", "done")
MAX_ANSWER = 4000
_LOCK = threading.Lock()


# Ký tự gây giả dòng/đảo chiều khi in ra terminal/Monitor: C0 (trừ \n \t), DEL, C1 (gồm NEL), U+200E/F, U+2028/9, U+202A–E, U+2066–9.
_UNSAFE = re.compile("[\x00-\x08\x0b-\x1f\x7f\x80-\x9f\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]")


def one_line(v):
    """Giá trị in trên MỘT dòng: mọi ký tự điều khiển/xuống dòng/Unicode đổi chiều thành khoảng trắng."""
    return re.sub(r"\s+", " ", _UNSAFE.sub(" ", str(v if v is not None else ""))).strip()


def block(v, prefix="  | "):
    """Giá trị nhiều dòng: loại ký tự nguy hiểm và thụt TỪNG dòng bằng tiền tố cố định (không dòng nào bắt đầu ở cột 0)."""
    text = _UNSAFE.sub(" ", str(v if v is not None else "")).replace("\r", " ")
    return "\n".join(prefix + line for line in text.split("\n"))


def safe_json(obj):
    """JSON dễ đọc nhưng mọi ký tự nguy hiểm (json không tự thoát C1/U+2028/bidi) được thoát thành \\uXXXX."""
    return re.sub(r"[\x7f\x80-\x9f\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]",
                  lambda m: "\\u%04x" % ord(m.group()), json.dumps(obj, ensure_ascii=False, indent=1))


def now_text():
    return time.strftime("%d/%m %H:%M")


def set_wal(db):
    """Đặt WAL khi hai tiến trình (web local + tailscale, CLI) cùng mở một tệp: đợi khoá tới busy_timeout, thử lại nếu bị khoá."""
    for _ in range(40):
        try:
            if (db.execute("PRAGMA journal_mode").fetchone() or ("",))[0].lower() == "wal":
                return
            db.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.OperationalError as ex:
            if "locked" not in str(ex) and "busy" not in str(ex):
                raise
            time.sleep(0.25)
    raise sqlite3.OperationalError("không đặt được WAL: tệp sổ bị khoá quá lâu")


def connect():
    old = os.umask(0o077)
    try:
        os.makedirs(LEDGER_DIR, mode=0o700, exist_ok=True)
        os.chmod(LEDGER_DIR, 0o700)
        db = sqlite3.connect(LEDGER_DB, timeout=10, isolation_level=None)   # tự quản lý transaction (BEGIN IMMEDIATE)
    finally:
        os.umask(old)
    set_wal(db)
    db.execute("CREATE TABLE IF NOT EXISTS items(id TEXT PRIMARY KEY, data TEXT NOT NULL, "
               "version INTEGER NOT NULL DEFAULT 1, updated_at TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS boss_asks(id TEXT PRIMARY KEY, n INTEGER NOT NULL, question TEXT NOT NULL, "
               "asked_at TEXT NOT NULL, asked_ts REAL NOT NULL DEFAULT 0, asked_via TEXT NOT NULL, owner TEXT NOT NULL, status TEXT NOT NULL, "
               "answer TEXT, answered_at TEXT, answered_by TEXT, history TEXT NOT NULL DEFAULT '[]', "
               "followups TEXT NOT NULL DEFAULT '[]', version INTEGER NOT NULL DEFAULT 1, updated_at TEXT NOT NULL, "
               "channel TEXT NOT NULL DEFAULT 'ccam-platform', allow TEXT NOT NULL DEFAULT '[]', notes TEXT NOT NULL DEFAULT '[]')")
    _migrate_asks(db)
    for suffix in ("", "-wal", "-shm"):
        try:
            os.chmod(LEDGER_DB + suffix, 0o600)
        except OSError:
            pass
    return db


# Mặc định cho dữ liệu cũ (trước BUS-ASK-ROUTING): mọi câu/mục thuộc chu-chu của kênh ccam-platform.
DEFAULT_OWNER = "chu-chu@ccam-platform"
DEFAULT_CHANNEL = "ccam-platform"
# Cột thêm cho boss_asks (ADD COLUMN, hằng số mặc định nên bản đọc cũ vẫn chạy: nó chọn cột tường minh và bỏ qua cột thừa).
_ASK_NEW_COLUMNS = (("channel", "TEXT NOT NULL DEFAULT 'ccam-platform'"), ("allow", "TEXT NOT NULL DEFAULT '[]'"),
                    ("notes", "TEXT NOT NULL DEFAULT '[]'"))


def chan_of(name):
    """Kênh của một tên phiên: phần sau '@'; tên trơn thuộc kênh 'default' (cùng quy ước client bash)."""
    return name.split("@", 1)[1] if "@" in name else "default"


def _migrate_asks(db):
    """Nâng DB cũ: sao lưu một lần rồi thêm cột channel/allow/notes và đổi owner 'boss-web' (web cũ) thành chu-chu.

    Chỉ chạy khi DB còn thiếu cột (DB mới đã tạo đủ cột). Sao lưu bằng API backup của SQLite (đúng cả khi đang có -wal),
    file 0600 cạnh ledger.sqlite. ALTER nằm trong BEGIN IMMEDIATE và kiểm lại cột bên trong khóa, nên nhiều tiến trình
    (web, watch, CLI) cùng mở lần đầu vẫn chỉ nâng một lần.
    """
    have = {r[1] for r in db.execute("PRAGMA table_info(boss_asks)")}
    if all(c[0] in have for c in _ASK_NEW_COLUMNS):
        return
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = f"{LEDGER_DB}.bak-{stamp}"
    if not os.path.exists(backup):
        old = os.umask(0o077)
        try:
            dst = sqlite3.connect(backup)
            try:
                db.backup(dst)
            finally:
                dst.close()
        finally:
            os.umask(old)
        os.chmod(backup, 0o600)
    with _LOCK:
        db.execute("BEGIN IMMEDIATE")
        try:
            have = {r[1] for r in db.execute("PRAGMA table_info(boss_asks)")}
            for name, ddl in _ASK_NEW_COLUMNS:
                if name not in have:
                    db.execute(f"ALTER TABLE boss_asks ADD COLUMN {name} {ddl}")
            db.execute("UPDATE boss_asks SET owner=? WHERE owner='boss-web'", (DEFAULT_OWNER,))
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise


def _row(r):
    data = json.loads(r[1])
    data["id"], data["version"], data["updated_at"] = r[0], r[2], r[3]
    data.setdefault("channel", DEFAULT_CHANNEL)
    data.setdefault("owner", DEFAULT_OWNER)
    return data


def valid_id(i):
    return isinstance(i, str) and 0 < len(i) <= 40 and all(c.isalnum() or c in "._-" for c in i)


def list_items(db, status=None, channel=None):
    out = [_row(r) for r in db.execute("SELECT id,data,version,updated_at FROM items")]
    if status:
        out = [x for x in out if x.get("status") == status]
    if channel:
        out = [x for x in out if x.get("channel") == channel]
    return sorted(out, key=lambda x: (x.get("n") if isinstance(x.get("n"), int) else 10**9, x["id"]))


def get(db, item_id):
    r = db.execute("SELECT id,data,version,updated_at FROM items WHERE id=?", (item_id,)).fetchone()
    return _row(r) if r else None


def _clean(data):
    if not isinstance(data, dict):
        raise ValueError("dữ liệu phải là đối tượng JSON")
    data = {k: v for k, v in data.items() if k not in ("id", "version", "updated_at")}
    st = data.get("status")
    if st is not None and st not in STATUSES:
        raise ValueError(f"status phải thuộc {STATUSES}")
    return data


_KEEP_ON_SET = ("answer", "answered_at", "answer_handled")


def _txn(db, fn):
    """Chạy fn trong BEGIN IMMEDIATE: khoá ghi giữ từ lúc ĐỌC tới lúc GHI, nên CLI và web (hai tiến trình) không ghi đè nhau."""
    with _LOCK:
        db.execute("BEGIN IMMEDIATE")
        try:
            out = fn()
            db.execute("COMMIT")
            return out
        except BaseException:
            db.execute("ROLLBACK")
            raise


def _load(db, item_id):
    r = db.execute("SELECT id,data,version,updated_at FROM items WHERE id=?", (item_id,)).fetchone()
    return _row(r) if r else None


def set_item(db, item_id, data):
    """Tạo/thay mục. Nhập lại KHÔNG xoá câu trả lời của sếp: answer/answered_at/answer_handled cũ được giữ trừ khi data truyền rõ."""
    if not valid_id(item_id):
        raise ValueError("id không hợp lệ")
    data = _clean(data)

    def run():
        cur = _load(db, item_id)
        if cur:
            for k in _KEEP_ON_SET:
                if k in cur and k not in data:
                    data[k] = cur[k]
        ver = (cur["version"] + 1) if cur else 1
        db.execute("INSERT OR REPLACE INTO items VALUES(?,?,?,?)", (item_id, json.dumps(data, ensure_ascii=False), ver, now_text()))
        return ver
    return _txn(db, run)


def update_item(db, item_id, patch):
    """Gộp field vào mục có sẵn trong MỘT transaction đọc–ghi; field không truyền (kể cả answer) giữ nguyên. Trả version mới."""
    patch = _clean(patch)

    def run():
        cur = _load(db, item_id)
        if cur is None:
            raise KeyError(item_id)
        merged = {k: v for k, v in cur.items() if k not in ("id", "version", "updated_at")}
        merged.update(patch)
        ver = cur["version"] + 1
        db.execute("UPDATE items SET data=?, version=?, updated_at=? WHERE id=?",
                   (json.dumps(merged, ensure_ascii=False), ver, now_text(), item_id))
        return ver
    return _txn(db, run)


def answer(db, item_id, text):
    """Ghi câu trả lời của sếp (chức năng ghi DUY NHẤT của web). Kiểm 'đã chốt' và ghi trong cùng transaction. Trả về mục sau khi ghi."""
    text = (text or "").strip()
    if not text or len(text) > MAX_ANSWER:
        raise ValueError(f"câu trả lời phải có 1–{MAX_ANSWER} ký tự")

    def run():
        cur = _load(db, item_id)
        if cur is None:
            raise KeyError(item_id)
        if cur.get("status") == "done":
            raise ValueError("mục đã chốt, không nhận trả lời mới")
        merged = {k: v for k, v in cur.items() if k not in ("id", "version", "updated_at")}
        merged.update({"answer": text, "answered_at": now_text(), "answer_handled": False})
        db.execute("UPDATE items SET data=?, version=?, updated_at=? WHERE id=?",
                   (json.dumps(merged, ensure_ascii=False), cur["version"] + 1, now_text(), item_id))
    _txn(db, run)
    return get(db, item_id)


def pending_answers(db):
    return [x for x in list_items(db) if x.get("status") != "done" and x.get("answer") and not x.get("answer_handled")]


def import_file(db, path):
    data = json.load(open(path, encoding="utf-8"))
    n = 0
    for it in data:
        set_item(db, it["id"], it["data"])
        n += 1
    return n


# ---- Sếp hỏi — đội trả lời (BUS-WEB-BOSS-ANSWERS) ----
# Một câu sếp hỏi = một dòng boss_asks. Mọi thao tác đọc–ghi chạy trong BEGIN IMMEDIATE (như items).
# Trạng thái: open (chưa trả lời) → answered (đội đã trả lời, sếp chưa mở) → seen (sếp đã mở) ↔ closed (sếp đóng).
# Câu trả lời ghi lại được nhiều lần: bản cũ vào `history`, không mất. Câu hỏi tiếp của sếp vào `followups`.
ASK_STATUSES = ("open", "answered", "seen", "closed")
ASK_VIA = ("chat", "web")
MAX_QUESTION = 2000
ASK_ID_PREFIX = "a"


def _ask_row(r):
    cols = ("id", "n", "question", "asked_at", "asked_ts", "asked_via", "owner", "status", "answer", "answered_at",
            "answered_by", "history", "followups", "version", "updated_at", "channel", "allow", "notes")
    out = dict(zip(cols, r))
    out["history"] = json.loads(out["history"] or "[]")
    out["followups"] = json.loads(out["followups"] or "[]")
    out["allow"] = json.loads(out["allow"] or "[]")
    out["notes"] = json.loads(out["notes"] or "[]")
    return out


_ASK_SELECT = "SELECT id,n,question,asked_at,asked_ts,asked_via,owner,status,answer,answered_at,answered_by,history,followups,version,updated_at,channel,allow,notes FROM boss_asks"


def ask_get(db, ask_id):
    r = db.execute(_ASK_SELECT + " WHERE id=?", (ask_id,)).fetchone()
    return _ask_row(r) if r else None


def ask_list(db, open_only=False, channel=None):
    rows = [_ask_row(r) for r in db.execute(_ASK_SELECT + " ORDER BY n DESC")]
    if open_only:
        rows = [x for x in rows if x["status"] in ("open", "answered")]
    if channel:
        rows = [x for x in rows if x["channel"] == channel]
    return rows


def _ask_check_text(text, limit, what):
    text = (text or "").strip()
    if not text or len(text) > limit:
        raise ValueError(f"{what} phải có 1–{limit} ký tự")
    return text


def _check_name(name, what):
    if not (isinstance(name, str) and 0 < len(name) <= 80 and not _UNSAFE.search(name) and not any(c.isspace() for c in name)):
        raise ValueError(f"{what} không hợp lệ (tên phiên, không khoảng trắng)")
    return name


def ask_new(db, question, via="chat", owner=None, allow=()):
    """Tạo câu hỏi sếp mới (status open) giao cho `owner`. Trả về id dạng a01, a02…

    `owner` bắt buộc: chỉ owner (hoặc người trong `allow`) được ghi câu trả lời; kênh của câu = kênh của owner.
    Việc phân giải đích (--to/--channel/roster) do client bash và web làm; ở đây chỉ kiểm tên hợp lệ.
    """
    question = _ask_check_text(question, MAX_QUESTION, "câu hỏi")
    if via not in ASK_VIA:
        raise ValueError(f"asked_via phải thuộc {ASK_VIA}")
    if not owner:
        raise ValueError("thiếu đích: ask new --to TÊN | --channel KÊNH (câu hỏi phải có người trả lời)")
    _check_name(owner, "owner")
    allow = [_check_name(n, "allow") for n in allow]
    channel = chan_of(owner)

    def run():
        n = db.execute("SELECT COALESCE(MAX(n),0)+1 FROM boss_asks").fetchone()[0]
        ask_id = f"{ASK_ID_PREFIX}{n:02d}"
        db.execute("INSERT INTO boss_asks(id,n,question,asked_at,asked_ts,asked_via,owner,status,version,updated_at,channel,allow) "
                   "VALUES(?,?,?,?,?,?,?, 'open', 1, ?, ?, ?)",
                   (ask_id, n, question, now_text(), time.time(), via, owner, now_text(), channel, json.dumps(allow)))
        return ask_id
    return _txn(db, run)


def ask_answer(db, ask_id, text, by):
    """Owner (hoặc người trong allow) ghi/sửa câu trả lời. Bản cũ (nếu có) vào history. Trạng thái → answered.

    `by` là tên phiên đã xác thực (client lấy từ hồ sơ phiên). Người khác bị từ chối bằng PermissionError; họ dùng ask_note.
    """
    text = _ask_check_text(text, MAX_ANSWER, "câu trả lời")
    _check_name(by, "by")

    def run():
        cur = ask_get(db, ask_id)
        if cur is None:
            raise KeyError(ask_id)
        if by != cur["owner"] and by not in cur["allow"]:
            raise PermissionError(f"{ask_id} giao cho {cur['owner']}: chỉ người đó (hoặc người được sếp thêm --allow) trả lời; "
                                  f"{by} góp ý bằng: ask note {ask_id}")
        if cur["status"] == "closed":
            raise ValueError("câu hỏi đã đóng, mở câu hỏi mới để hỏi tiếp")
        if cur["followups"] and "answer" not in cur["followups"][-1]:
            # Câu hỏi tiếp chưa có trả lời: câu trả lời này gắn vào đúng câu hỏi tiếp, KHÔNG thay câu trả lời gốc.
            fol = cur["followups"][:-1] + [dict(cur["followups"][-1], answer=text, answered_at=now_text(), answered_by=by)]
            db.execute("UPDATE boss_asks SET followups=?, status='answered', version=?, updated_at=? WHERE id=?",
                       (json.dumps(fol, ensure_ascii=False), cur["version"] + 1, now_text(), ask_id))
            return
        history = cur["history"]
        if cur["answer"]:
            history = history + [{"at": cur["answered_at"], "by": cur["answered_by"], "answer": cur["answer"]}]
        db.execute("UPDATE boss_asks SET answer=?, answered_at=?, answered_by=?, history=?, status='answered', "
                   "version=?, updated_at=? WHERE id=?",
                   (text, now_text(), by, json.dumps(history, ensure_ascii=False), cur["version"] + 1, now_text(), ask_id))
    _txn(db, run)
    return ask_get(db, ask_id)


def ask_note(db, ask_id, text, by):
    """Người không phải owner góp ý: ghi vào notes {by,at,text}; KHÔNG đổi trạng thái hay câu trả lời."""
    text = _ask_check_text(text, MAX_ANSWER, "góp ý")
    _check_name(by, "by")

    def run():
        cur = ask_get(db, ask_id)
        if cur is None:
            raise KeyError(ask_id)
        notes = cur["notes"] + [{"by": by, "at": now_text(), "text": text}]
        db.execute("UPDATE boss_asks SET notes=?, version=?, updated_at=? WHERE id=?",
                   (json.dumps(notes, ensure_ascii=False), cur["version"] + 1, now_text(), ask_id))
    _txn(db, run)
    return ask_get(db, ask_id)


def ask_allow(db, ask_id, names):
    """Thêm người được trả lời (ngoài owner). Gọi qua CLI chỉ khi CSB_BOSS=1 (quyết định của sếp)."""
    names = [_check_name(n, "allow") for n in names]

    def run():
        cur = ask_get(db, ask_id)
        if cur is None:
            raise KeyError(ask_id)
        merged = cur["allow"] + [n for n in names if n not in cur["allow"]]
        db.execute("UPDATE boss_asks SET allow=?, version=?, updated_at=? WHERE id=?",
                   (json.dumps(merged), cur["version"] + 1, now_text(), ask_id))
    _txn(db, run)
    return ask_get(db, ask_id)


def ask_followup(db, ask_id, text):
    """Sếp hỏi tiếp trên cùng mục: thêm vào followups, mục quay về open để đội trả lời tiếp."""
    text = _ask_check_text(text, MAX_QUESTION, "câu hỏi tiếp")

    def run():
        cur = ask_get(db, ask_id)
        if cur is None:
            raise KeyError(ask_id)
        if cur["status"] == "closed":
            raise ValueError("câu hỏi đã đóng")
        fol = cur["followups"] + [{"at": now_text(), "text": text}]
        db.execute("UPDATE boss_asks SET followups=?, status='open', version=?, updated_at=? WHERE id=?",
                   (json.dumps(fol, ensure_ascii=False), cur["version"] + 1, now_text(), ask_id))
    _txn(db, run)
    return ask_get(db, ask_id)


def ask_mark(db, ask_id, status):
    """seen (sếp mở mục đã trả lời) hoặc closed (sếp đóng). Không lùi trạng thái: seen chỉ áp lên answered."""
    if status not in ("seen", "closed"):
        raise ValueError("chỉ seen hoặc closed")

    def run():
        cur = ask_get(db, ask_id)
        if cur is None:
            raise KeyError(ask_id)
        if status == "seen" and cur["status"] != "answered":
            return
        if status == "closed" and cur["status"] == "closed":
            return
        db.execute("UPDATE boss_asks SET status=?, version=?, updated_at=? WHERE id=?",
                   (status, cur["version"] + 1, now_text(), ask_id))
    _txn(db, run)
    return ask_get(db, ask_id)


def ask_unseen(db, ask_id):
    """Đưa seen → answered khi đánh dấu sai (ví dụ người mở không phải sếp). Chỉ áp lên seen; ghi version mới, giữ nguyên nội dung."""
    def run():
        cur = ask_get(db, ask_id)
        if cur is None:
            raise KeyError(ask_id)
        if cur["status"] != "seen":
            raise ValueError(f"chỉ đưa về answered từ seen (hiện {cur['status']})")
        db.execute("UPDATE boss_asks SET status='answered', version=?, updated_at=? WHERE id=?",
                   (cur["version"] + 1, now_text(), ask_id))
    _txn(db, run)
    return ask_get(db, ask_id)


def ask_overdue(db, minutes=15, me=None, chan=None, live=None):
    """Câu sếp hỏi còn open quá `minutes` phút chưa có câu trả lời.

    Không có `me`: mọi câu (xem tay). Có `me` (watch của phiên đó): chỉ câu có owner = me; thêm câu của kênh `chan` mà owner
    KHÔNG nằm trong `live` (tập tên watcher đang sống) khi `chan` được truyền (chỉ manager kênh truyền), để câu gửi người
    offline không mồ côi mãi. Đích danh người offline vẫn là owner: họ nhận khi vào lại.
    """
    cutoff = time.time() - minutes * 60
    out = [x for x in ask_list(db) if x["status"] == "open" and x["asked_ts"] < cutoff]
    if me is None:
        return out
    live = live or set()
    return [x for x in out if x["owner"] == me or (chan is not None and x["channel"] == chan and x["owner"] not in live)]


def _read_text(arg):
    return sys.stdin.read() if arg == "-" else open(arg, encoding="utf-8").read()


def _read_json(arg):
    return json.load(sys.stdin if arg == "-" else open(arg, encoding="utf-8"))


def cli(argv):
    db = connect()
    cmd = argv[0] if argv else "help"
    rest = argv[1:]
    try:
        if cmd == "list":
            st = rest[rest.index("--status") + 1] if "--status" in rest else None
            items = list_items(db, st)
            if "--json" in rest:
                print(safe_json(items))
            else:
                for x in items:
                    ans = " [CÓ TRẢ LỜI CHƯA XỬ LÝ]" if x.get("answer") and not x.get("answer_handled") and x.get("status") != "done" else ""
                    print(f"{one_line(x['id'])}\t{one_line(x.get('status', '?'))}\tv{x['version']}\t{one_line(x.get('title'))[:100]}{ans}")
        elif cmd == "get":
            x = get(db, rest[0])
            if not x:
                print("không có mục", rest[0], file=sys.stderr); return 1
            print(safe_json(x))
        elif cmd in ("set", "update"):
            item_id = rest[0]
            src = rest[rest.index("--json") + 1]
            data = _read_json(src)
            ver = set_item(db, item_id, data) if cmd == "set" else update_item(db, item_id, data)
            print(f"{cmd} {item_id} → v{ver}")
        elif cmd == "answers":
            for x in pending_answers(db):
                print(f"{one_line(x['id'])}\t{one_line(x.get('answered_at'))}\t{one_line(x.get('title'))[:80]}\n{block(x.get('answer'))}")
        elif cmd == "handled":
            update_item(db, rest[0], {"answer_handled": True}); print("đã đánh dấu xử lý", rest[0])
        elif cmd == "ask":
            sub = rest[0] if rest else ""
            args = rest[1:]
            opt = lambda name, default=None: args[args.index(name) + 1] if name in args else default
            if sub == "new":
                allow = [n for n in (opt("--allow") or "").split(",") if n]
                ask_id = ask_new(db, opt("--q") or sys.stdin.read(), opt("--via", "chat"), opt("--owner"), allow)
                print(ask_id)
            elif sub == "answer":
                text = _read_text(opt("--file", "-"))
                x = ask_answer(db, args[0], text, opt("--by"))
                print(f"đã ghi {x['id']} (lần {len(x['history']) + 1}, v{x['version']})")
            elif sub == "note":
                x = ask_note(db, args[0], _read_text(opt("--file", "-")), opt("--by"))
                print(f"đã ghi góp ý {x['id']} ({len(x['notes'])} góp ý, trạng thái giữ {x['status']})")
            elif sub == "allow":
                if os.environ.get("CSB_BOSS") != "1":
                    print("lỗi: ask allow chỉ do sếp quyết định (cần CSB_BOSS=1)", file=sys.stderr); return 1
                x = ask_allow(db, args[0], [n for n in (opt("--names") or "").split(",") if n])
                print(f"{x['id']} owner={x['owner']} allow={','.join(x['allow']) or '-'}")
            elif sub == "followup":
                ask_followup(db, args[0], opt("--q") or sys.stdin.read()); print("đã ghi câu hỏi tiếp", args[0])
            elif sub == "unseen":
                x = ask_unseen(db, args[0]); print(f"{x['id']} → {x['status']} (v{x['version']})")
            elif sub == "close":
                ask_mark(db, args[0], "closed"); print("đã đóng", args[0])
            elif sub == "list":
                for x in ask_list(db, "--open" in args, opt("--channel")):
                    print(f"{one_line(x['id'])}\t{one_line(x['status'])}\t{one_line(x['asked_at'])}\t{one_line(x['owner'])}\t{one_line(x['question'])[:100]}")
            elif sub == "get":
                x = ask_get(db, args[0])
                if not x:
                    print("không có câu", args[0], file=sys.stderr); return 1
                print(safe_json(x))
            elif sub == "overdue":
                if "--list-owners" in args:   # cho client kiểm sống: owner khác của câu quá hạn trong kênh --chan
                    chan = opt("--chan")
                    for o in sorted({x["owner"] for x in ask_overdue(db) if x["channel"] == chan and x["owner"] != opt("--me")}):
                        print(one_line(o))
                    return 0
                live = {n for n in (opt("--live") or "").split(",") if n}
                for x in ask_overdue(db, me=opt("--me"), chan=opt("--chan"), live=live):
                    print(f"NHẮC: {one_line(x['id'])} (hỏi {one_line(x['owner'])}) chưa có trả lời: {one_line(x['question'])[:120]}")
            else:
                print("ask: new --owner TÊN --q TEXT [--allow a,b] | answer ID --by TÊN --file FILE|- | note ID --by TÊN --file FILE|- | allow ID --names a,b (CSB_BOSS=1) | followup ID --q TEXT | close ID | unseen ID | list [--open] [--channel K] | get ID | overdue [--me T --chan K --live a,b]"); return 1
        elif cmd == "import":
            print("đã nhập", import_file(db, rest[0]), "mục")
        else:
            print(__doc__); return 1 if cmd != "help" else 0
    except (IndexError, ValueError, KeyError, PermissionError, json.JSONDecodeError, OSError) as ex:
        print(f"lỗi: {type(ex).__name__}: {ex}", file=sys.stderr); return 1
    return 0


if __name__ == "__main__":
    sys.exit(cli(sys.argv[1:]))
