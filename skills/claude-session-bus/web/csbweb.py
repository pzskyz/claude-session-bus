#!/usr/bin/env python3
"""csbweb — read-only web view of claude-session-bus (team, tasks, full-text search).

Only reads Redis (GET/HGETALL/HMGET/SCAN/XRANGE/XLEN/ZRANGE); never writes to it.
Binds 127.0.0.1 by default and requires a login (password from CSB_WEB_PASSWORD or
~/.config/claude-session-bus/web.pass, created 0600 on first run). The Redis password
is never rendered. Message bodies are mirrored into a local SQLite FTS5 index.
"""
import contextlib
import fcntl
import base64, datetime, hashlib, hmac, html, http.server, json, os, re, secrets, socket, sqlite3
import subprocess, sys, threading, time, urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # python -I bỏ thư mục script khỏi sys.path
import ledger  # noqa: E402  (sổ việc: SQLite riêng, dùng chung với CLI)
import quota  # noqa: E402  (quota tuần từ ~/.claude/quota/history.log: chỉ đọc đuôi file, có cache; không Redis)

ENV_FILE = os.environ.get("BUS_ENV", os.path.expanduser("~/.config/claude-session-bus/env"))
DB_PATH = os.environ.get("CSB_WEB_DB", os.path.expanduser("~/.local/share/claude-session-bus/web.sqlite"))
PASS_FILE = os.path.expanduser("~/.config/claude-session-bus/web.pass")
SESSION_TTL = 8 * 3600
MAX_MB = float(os.environ.get("CSB_WEB_MAX_MB", "200"))      # trần dung lượng file SQLite
KEEP_DAYS = int(os.environ.get("CSB_WEB_KEEP_DAYS", "90"))  # giữ tin trong chỉ mục tối đa ngần ấy ngày
SHA_RE = re.compile(r"\b[0-9a-f]{7,40}\b")


def load_env(path):
    env = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip("'\"")
    return env


class Redis:
    """Minimal RESP2 client (one connection per call; read-only use)."""

    def __init__(self, host, port, password, user=""):
        self.host, self.port, self.password, self.user = host, int(port), password, user

    def _read(self, f):
        line = f.readline()
        if not line:
            raise ConnectionError("redis closed")
        t, rest = line[:1], line[1:-2]
        if t == b"+":
            return rest.decode()
        if t == b"-":
            raise RuntimeError(rest.decode())
        if t == b":":
            return int(rest)
        if t == b"$":
            n = int(rest)
            if n < 0:
                return None
            data = f.read(n + 2)[:-2]
            return data.decode("utf-8", "replace")
        if t == b"*":
            n = int(rest)
            return None if n < 0 else [self._read(f) for _ in range(n)]
        raise ValueError("bad RESP")

    def call(self, *args):
        with socket.create_connection((self.host, self.port), timeout=5) as s:
            f = s.makefile("rwb")
            auth = (["AUTH", self.user, self.password] if self.user else ["AUTH", self.password]) if self.password else []
            for cmd in (auth, list(args)):
                if not cmd:
                    continue
                out = b"*%d\r\n" % len(cmd)
                for a in cmd:
                    a = str(a).encode()
                    out += b"$%d\r\n%s\r\n" % (len(a), a)
                f.write(out)
                f.flush()
                res = self._read(f)
            return res

    def scan(self, pattern):
        cur, keys = "0", []
        while True:
            cur, batch = self.call("SCAN", cur, "MATCH", pattern, "COUNT", 500)
            keys += batch
            if cur == "0":
                return sorted(set(keys))

    def hgetall(self, key):
        flat = self.call("HGETALL", key) or []
        return dict(zip(flat[::2], flat[1::2]))

    def hgetall_many(self, keys):
        """HGETALL cho nhiều khoá trên MỘT kết nối (pipeline): 5000 việc = 1 kết nối thay vì 5000."""
        if not keys:
            return []
        with socket.create_connection((self.host, self.port), timeout=10) as sk:
            f = sk.makefile("rwb")
            cmds = ([["AUTH", self.user, self.password] if self.user else ["AUTH", self.password]] if self.password else []) + [["HGETALL", k] for k in keys]
            out = b""
            for cmd in cmds:
                out += b"*%d\r\n" % len(cmd)
                for a in cmd:
                    a = str(a).encode()
                    out += b"$%d\r\n%s\r\n" % (len(a), a)
            f.write(out)
            f.flush()
            res = [self._read(f) for _ in cmds]
        if self.password:
            res = res[1:]
        return [dict(zip((x or [])[::2], (x or [])[1::2])) for x in res]


def b64d(s):
    try:
        return base64.b64decode(s or "").decode("utf-8", "replace")
    except Exception:
        return ""


def age(ts, now=None):
    try:
        d = int((now or time.time()) - int(ts))
    except (TypeError, ValueError):
        return "-"
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if d >= size:
            return f"{d // size}{unit}"
    return f"{max(d, 0)}s"


# ───────── SQLite FTS mirror ─────────
def set_wal(db):
    """Đặt WAL an toàn khi hai máy chủ cùng khởi động (batman v6: 'database is locked' ở PRAGMA journal_mode=WAL làm một máy chủ chết).
    Đọc chế độ trước (không cần khoá ghi); đã WAL thì thôi; chưa thì thử lại khi bị khoá, tối đa ~10 s."""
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
    raise sqlite3.OperationalError("không đặt được WAL: tệp chỉ mục bị khoá quá lâu")


def db_open():
    # Chỉ mục chứa toàn bộ thân tin: thư mục 0700, file 0600 (kể cả -wal/-shm), không phụ thuộc umask của người chạy.
    d = os.path.dirname(DB_PATH)
    os.makedirs(d, mode=0o700, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    old_umask = os.umask(0o077)
    try:
        db = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30)
    finally:
        os.umask(old_umask)
    for suffix in ("", "-wal", "-shm"):
        try:
            os.chmod(DB_PATH + suffix, 0o600)
        except OSError:
            pass
    # Hai dịch vụ web (local + tailscale) dùng CHUNG tệp này: chế độ journal mặc định khoá cả tệp khi ghi nên đọc của trang và ghi của
    # luồng đồng bộ chặn nhau (13:52–15:09 17/11: OperationalError mỗi 5 s ở cả hai). WAL cho đọc không chặn ghi; chờ khoá tới 30 s.
    set_wal(db)
    db.execute("CREATE TABLE IF NOT EXISTS msg(stream TEXT, id TEXT, frm TEXT, rcpt TEXT, type TEXT, task TEXT, "
               "ts TEXT, subj TEXT, body TEXT, PRIMARY KEY(stream,id))")
    # FTS ngoài-nội-dung (content='msg'): không nhân đôi dung lượng và 'rebuild' được sau khi xoá tin cũ.
    old = db.execute("SELECT sql FROM sqlite_master WHERE name='msg_fts'").fetchone()
    if old and "content='msg'" not in old[0]:   # bản cũ (contentless) → tạo lại rồi dựng lại từ bảng msg
        db.execute("DROP TABLE msg_fts"); old = None
    db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS msg_fts USING fts5(subj, body, frm, rcpt, task, content='msg', content_rowid='rowid')")
    if old is None:
        db.execute("INSERT INTO msg_fts(msg_fts) VALUES('rebuild')")
    db.execute("CREATE TABLE IF NOT EXISTS cursor(stream TEXT PRIMARY KEY, last TEXT)")
    db.execute("CREATE INDEX IF NOT EXISTS msg_frm_ts ON msg(frm, ts)")
    db.execute("CREATE INDEX IF NOT EXISTS msg_rcpt_ts ON msg(rcpt, ts)")   # 'tin cuối' của từng phiên (trang Đội)
    db.commit()
    return db


DB_LOCK = threading.Lock()


def sync_index(r, db):
    """Mirror new inbox messages into SQLite (incremental by stream id). Returns count added."""
    added = 0
    with DB_LOCK:
        for key in r.scan("bus:inbox:*"):
            row = db.execute("SELECT last FROM cursor WHERE stream=?", (key,)).fetchone()
            last = row[0] if row else "0-0"
            while True:
                rng = r.call("XRANGE", key, f"({last}" if last != "0-0" else "-", "+", "COUNT", 200) or []
                if not rng:
                    break
                for mid, flat in rng:
                    f = dict(zip(flat[::2], flat[1::2]))
                    subj, body = b64d(f.get("subj")), b64d(f.get("body"))
                    cur = db.execute("INSERT OR IGNORE INTO msg VALUES(?,?,?,?,?,?,?,?,?)",
                                     (key, mid, f.get("from", ""), f.get("to", ""), f.get("type", ""),
                                      f.get("task", ""), f.get("ts", ""), subj, body))
                    if cur.rowcount:
                        db.execute("INSERT INTO msg_fts(rowid,subj,body,frm,rcpt,task) VALUES(?,?,?,?,?,?)",
                                   (cur.lastrowid, subj, body, f.get("from", ""), f.get("to", ""), f.get("task", "")))
                        added += 1
                    last = mid
                if len(rng) < 200:
                    break
            db.execute("INSERT OR REPLACE INTO cursor VALUES(?,?)", (key, last))
        db.commit()
    if added:
        prune_index(db)
    return added


SYNC_SEC = float(os.environ.get("CSB_WEB_SYNC_SEC", "5"))


@contextlib.contextmanager
def index_writer_lock():
    """flock không chặn trên DB_PATH+'.lock': giữ được ⇒ yield True; tiến trình khác đang đồng bộ ⇒ yield False."""
    fd = os.open(DB_PATH + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True
    finally:
        os.close(fd)   # đóng fd nhả luôn khoá


def index_loop(r, db, interval=None):
    """Đồng bộ chỉ mục ở luồng nền (không còn trong request): trang chỉ đọc SQLite, độ trễ ≤ interval giây.
    Lỗi Redis/SQLite chỉ ghi log chung rồi thử lại vòng sau; không in chi tiết kết nối."""
    interval = SYNC_SEC if interval is None else interval
    while True:
        try:
            with index_writer_lock() as mine:
                if mine:   # chỉ MỘT tiến trình web đồng bộ mỗi lượt; tiến trình kia bỏ lượt (không tranh khoá ghi, không nạp đôi)
                    sync_index(r, db)
        except Exception as ex:
            # Chỉ tên lỗi và thông điệp SQLite (vd 'database is locked'); không in chi tiết kết nối Redis.
            msg = str(ex) if isinstance(ex, sqlite3.Error) else ""
            sys.stderr.write(f"sync_index lỗi: {type(ex).__name__} {msg}\n".replace("\n ", " ").rstrip() + "\n")
        time.sleep(interval)


def db_size_mb():
    try:
        return (os.path.getsize(DB_PATH) + (os.path.getsize(DB_PATH + "-wal") if os.path.exists(DB_PATH + "-wal") else 0)) / 1e6
    except OSError:
        return 0.0


def prune_index(db, max_mb=None, keep_days=None):
    """Xoay vòng chỉ mục: xoá tin cũ hơn keep_days; nếu file vẫn quá max_mb thì xoá dần tin cũ nhất. Trả số tin đã xoá.
    Chỉ xoá bản sao tìm kiếm; Redis không bị đụng, và con trỏ đồng bộ giữ nguyên nên tin đã xoá không bị nạp lại."""
    max_mb = MAX_MB if max_mb is None else max_mb
    keep_days = KEEP_DAYS if keep_days is None else keep_days
    ms = "CAST(substr(id,1,instr(id,'-')-1) AS INTEGER)"
    removed = 0
    with DB_LOCK:
        if keep_days > 0:
            cut = int((time.time() - keep_days * 86400) * 1000)
            removed += db.execute(f"DELETE FROM msg WHERE {ms} < ?", (cut,)).rowcount
        db.commit()
        if removed:
            db.execute("INSERT INTO msg_fts(msg_fts) VALUES('rebuild')"); db.commit(); db.execute("VACUUM")
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        while db_size_mb() > max_mb:
            n = db.execute("SELECT COUNT(*) FROM msg").fetchone()[0]
            if n == 0:
                break
            step = max(n // 10, 1)   # bỏ ~10% tin cũ nhất mỗi vòng
            db.execute(f"DELETE FROM msg WHERE rowid IN (SELECT rowid FROM msg ORDER BY {ms} LIMIT ?)", (step,))
            removed += step
            db.commit(); db.execute("INSERT INTO msg_fts(msg_fts) VALUES('rebuild')"); db.commit(); db.execute("VACUUM")
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")   # WAL: VACUUM chỉ ghi vào -wal; không checkpoint thì db_size_mb không giảm và vòng xoá hết sạch tin
    return removed


# ───────── pages ─────────
CSS = """:root{--bg:#f4f6f8;--fg:#1b1f24;--mut:#667085;--line:#dde2e8;--ok:#1a7f37;--bad:#c0392b;--warn:#9a6700;--card:#fff;--soft:#eef1f5;--acc:#2f6fed;
--okbg:#e3f5e8;--badbg:#fdeaea;--warnbg:#fff4d6;--busybg:#e6efff}
@media(prefers-color-scheme:dark){:root{--bg:#101316;--fg:#e6e9ec;--mut:#98a2ad;--line:#2b3138;--ok:#4cc26a;--bad:#ff7b6b;--warn:#e3b341;--card:#181c20;--soft:#20252b;--acc:#7aa5ff;
--okbg:#16301f;--badbg:#3a1d1d;--warnbg:#3a2f12;--busybg:#1b2a47}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif}
nav{position:sticky;top:0;z-index:5;display:flex;gap:4px;padding:8px 16px;background:var(--card);border-bottom:1px solid var(--line);align-items:center;flex-wrap:wrap}
nav b{margin-right:12px;letter-spacing:.5px}nav a{color:var(--fg);text-decoration:none;padding:6px 12px;border-radius:8px}
nav a:hover{background:var(--soft)}nav a.on{background:var(--acc);color:#fff;font-weight:600}nav a.qnav{margin-left:auto;padding:4px 6px}
main{padding:20px 16px 48px;max-width:1240px;margin:auto}h2{margin:0 0 4px;font-size:22px}h3{margin:22px 0 8px;font-size:16px}
a{color:var(--acc)}small{font-weight:400}
.tbl{overflow-x:auto;background:var(--card);border:1px solid var(--line);border-radius:12px;margin-top:12px}
table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:10px 14px;border-bottom:1px solid var(--line);vertical-align:top}
tr:last-child td{border-bottom:0}th{color:var(--mut);font-weight:600;font-size:12px;text-transform:uppercase;letter-spacing:.4px;background:var(--soft);white-space:nowrap}
tbody tr:hover td{background:var(--soft)}
.live{color:var(--ok)}.dead{color:var(--bad)}.warn{color:var(--warn)}.mut{color:var(--mut)}
.badge{display:inline-block;min-width:20px;padding:0 6px;border-radius:999px;background:var(--bad);color:#fff;font-size:12px;font-weight:700;text-align:center}
textarea{font:inherit;width:100%;padding:8px 12px;border-radius:8px;border:1px solid var(--line);background:var(--card);color:var(--fg)}
.filters{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:12px 0}.filters select,.filters input{padding:6px 10px}th a{color:inherit;text-decoration:none}
.item{margin:2px 0}.item a{font-weight:600}
.pill{display:inline-block;padding:2px 10px;border-radius:999px;font-size:12px;font-weight:600;white-space:nowrap}
.p-ok{background:var(--okbg);color:var(--ok)}.p-bad{background:var(--badbg);color:var(--bad)}.p-warn{background:var(--warnbg);color:var(--warn)}
.p-busy{background:var(--busybg);color:var(--acc)}.p-idle{background:var(--soft);color:var(--mut)}
.bar{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:10px 0}.bar a.chip,.bar span.chip{padding:4px 12px;border:1px solid var(--line);border-radius:999px;text-decoration:none;color:var(--fg);background:var(--card);font-size:13px}
.bar .chip.on{background:var(--acc);border-color:var(--acc);color:#fff}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:12px 0}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 14px}.card .k{color:var(--mut);font-size:12px;text-transform:uppercase}.card .v{font-size:20px;font-weight:600}
.card.over15{border-color:var(--warn);background:var(--warnbg)}.card.over2{border-color:var(--bad);background:var(--badbg)}
.tl{border-left:2px solid var(--line);margin-left:6px;padding-left:16px}.tl>div{position:relative;margin:0 0 14px;background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 14px}
.tl>div:before{content:"";position:absolute;left:-23px;top:16px;width:10px;height:10px;border-radius:50%;background:var(--acc)}
pre{white-space:pre-wrap;word-break:break-word;background:var(--soft);padding:12px;border-radius:8px;overflow:auto;margin:6px 0}
input,button{font:inherit;padding:8px 12px;border-radius:8px;border:1px solid var(--line);background:var(--card);color:var(--fg)}button{background:var(--acc);border-color:var(--acc);color:#fff;cursor:pointer}
form.s{display:flex;gap:8px;margin:12px 0;flex-wrap:wrap}form.s input[type=text]{flex:1;min-width:160px}
.pw{white-space:pre-wrap;margin:0 0 6px}details{border:1px solid var(--line);border-radius:8px;padding:6px 10px;margin:6px 0;background:var(--card)}summary{cursor:pointer}
h4{margin:10px 0 2px;color:var(--mut);font-size:12px;text-transform:uppercase}mark{background:var(--warnbg);color:inherit}code{background:var(--soft);padding:1px 6px;border-radius:4px}
@media(max-width:700px){main{padding:12px 12px 40px}th,td{padding:8px 10px}.hide-m{display:none}nav a{padding:6px 9px}h2{font-size:19px}}"""


APP_JS = r"""(function () {
  'use strict';
  var root = document.getElementById('team');
  var offset = 0, PILLS = ['p-ok', 'p-bad', 'p-warn', 'p-busy', 'p-idle'];
  function two(n) { return n < 10 ? '0' + n : String(n); }
  function dur(sec) {
    sec = Math.max(0, Math.floor(sec));
    var h = Math.floor(sec / 3600), m = Math.floor(sec % 3600 / 60);
    if (h) { return h + ' giờ ' + two(m) + ' phút'; }
    return m ? m + ' phút' : sec + ' giây';
  }
  function rel(sec) {
    sec = Math.floor(sec);
    if (sec < 0) { return 'vừa xong'; }
    if (sec < 60) { return sec + ' giây trước'; }
    if (sec < 3600) { return Math.floor(sec / 60) + ' phút trước'; }
    if (sec < 86400) { return Math.floor(sec / 3600) + ' giờ trước'; }
    return Math.floor(sec / 86400) + ' ngày trước';
  }
  function nowSec() { return (Date.now() + offset) / 1000; }
  function ratioClass(q) { return q >= 2 ? 'p-bad' : q >= 1.5 ? 'p-warn' : 'p-ok'; }
  function tickAll() {
    var n = nowSec(), i, el, t0, q;
    var ticks = document.querySelectorAll('.tick');
    for (i = 0; i < ticks.length; i++) {
      el = ticks[i]; t0 = Number(el.getAttribute('data-t0'));
      el.textContent = el.getAttribute('data-mode') === 'rel' ? rel(n - t0) : dur(n - t0);
    }
    var ratios = document.querySelectorAll('.ratio');
    for (i = 0; i < ratios.length; i++) {
      el = ratios[i]; t0 = Number(el.getAttribute('data-t0')); q = (n - t0) / Number(el.getAttribute('data-est'));
      el.className = 'pill ratio ' + ratioClass(q);
      el.textContent = dur(Number(el.getAttribute('data-est'))) + ' · ' + q.toFixed(1) + '×';
    }
  }
  function cell(tr, cls) { var td = document.createElement('td'); if (cls) { td.className = cls; } tr.appendChild(td); return td; }
  function pill(text, cls) {
    var s = document.createElement('span');
    s.className = 'pill ' + (PILLS.indexOf(cls) >= 0 ? cls : 'p-idle'); s.textContent = text; return s;
  }
  function dash(td) { var s = document.createElement('span'); s.className = 'mut'; s.textContent = '—'; td.appendChild(s); }
  function tickSpan(t0, mode) {
    var s = document.createElement('span'); s.className = 'tick';
    s.setAttribute('data-t0', String(Math.round(t0))); s.setAttribute('data-mode', mode); return s;
  }
  function itemEl(i) {
    var div = document.createElement('div'), a = document.createElement('a'), k = document.createElement('span'), sp;
    div.className = 'item'; div.title = i.subj || '';
    a.href = '/task?id=' + encodeURIComponent(i.key); a.textContent = i.key; div.appendChild(a);
    k.className = 'mut'; k.textContent = ' ' + i.kind; div.appendChild(k);
    if (i.start) {
      div.appendChild(document.createTextNode(' · đã làm ')); div.appendChild(tickSpan(i.start, 'dur'));
      if (i.est) {
        sp = document.createElement('span'); sp.className = 'pill ratio';
        sp.setAttribute('data-t0', String(Math.round(i.start))); sp.setAttribute('data-est', String(Math.round(i.est)));
        div.appendChild(document.createTextNode(' ')); div.appendChild(sp);
      } else {
        sp = document.createElement('span'); sp.className = 'mut'; sp.textContent = ' không ghi ước'; div.appendChild(sp);
      }
    }
    return div;
  }
  function row(d) {
    var tr = document.createElement('tr'), td, b, div, sp, age, i;
    td = cell(tr); b = document.createElement('b'); b.textContent = d.name; td.appendChild(b);
    cell(tr, 'hide-m').textContent = d.role;
    td = cell(tr); td.appendChild(pill(d.label, d.cls));
    if (d.flag) { td.appendChild(document.createTextNode(' ')); td.appendChild(pill(d.flag, 'p-warn')); }
    td = cell(tr);
    if (!d.items.length) { dash(td); }
    for (i = 0; i < d.items.length; i++) { td.appendChild(itemEl(d.items[i])); }
    if (d.more) { div = document.createElement('div'); div.className = 'mut'; div.textContent = '… và ' + d.more + ' việc nữa'; td.appendChild(div); }
    div = document.createElement('div'); div.className = 'mut'; div.textContent = d.title; td.appendChild(div);
    td = cell(tr);
    if (d.last_at) {
      sp = document.createElement('span'); age = nowSec() - d.last_at;
      sp.className = 'lastmsg' + (d.working && age > 1200 ? ' p-bad' : d.working && age > 900 ? ' p-warn' : '');
      if (d.last_type) { sp.appendChild(document.createTextNode(d.last_type + ' ')); }
      sp.appendChild(tickSpan(d.last_at, 'rel')); td.appendChild(sp);
    } else { dash(td); }
    cell(tr, 'hide-m').textContent = d.watcher;
    cell(tr, 'hide-m').textContent = d.unread;
    td = cell(tr); b = document.createElement('a'); b.className = 'askbtn'; b.setAttribute('data-to', d.name);
    b.href = '/asks?to=' + encodeURIComponent(d.name); b.textContent = 'Hỏi'; td.appendChild(b);
    return tr;
  }
  function render(data) {
    offset = data.now * 1000 - Date.now();
    var body = document.getElementById('rows'), frag = document.createDocumentFragment(), i;
    for (i = 0; i < data.rows.length; i++) { frag.appendChild(row(data.rows[i])); }
    body.replaceChildren(frag);
    if (typeof data.title === 'string') { document.title = data.title; }
    tickAll();
  }
  var note = document.getElementById('live'), failed = 0;
  function say(t) { if (note) { note.textContent = t; } }
  function poll() {
    var qs = 'ch=' + encodeURIComponent(root.getAttribute('data-ch') || 'all') + (root.getAttribute('data-all') === '1' ? '&all=1' : '');
    var ctl = new AbortController(), timer = setTimeout(function () { ctl.abort(); }, 4000);
    fetch('/team.json?' + qs, { credentials: 'same-origin', cache: 'no-store', signal: ctl.signal, redirect: 'manual' })
      .then(function (r) { clearTimeout(timer); if (r.type === 'opaqueredirect' || r.status === 401) { location.href = '/login'; throw 0; } return r.json(); })
      .then(function (d) { failed = 0; render(d); say('cập nhật tự động · ' + new Date().toLocaleTimeString()); })
      .catch(function (e) { if (e !== 0) { failed++; say('mất kết nối (' + failed + ')'); } })
      .then(function () { setTimeout(poll, document.hidden ? 15000 : 5000); });
  }
  function tasksInit() {
    var form = document.getElementById('tasksf'), wrap = document.getElementById('tasks-wrap'), timer = null;
    if (!form || !wrap) { return; }
    var seq = 0, ctl = null;
    function load(url) {
      var mine = ++seq;                       // chỉ yêu cầu MỚI NHẤT được phép ghi đè bảng và URL (không bị yêu cầu chậm ghi đè)
      if (ctl) { ctl.abort(); }
      ctl = new AbortController();
      fetch(url, { credentials: 'same-origin', cache: 'no-store', redirect: 'manual', signal: ctl.signal })
        .then(function (r) { if (r.type === 'opaqueredirect') { location.href = '/login'; throw 0; } return r.text(); })
        .then(function (t) {
          var doc = new DOMParser().parseFromString(t, 'text/html'), nw = doc.getElementById('tasks-wrap'), kids = [], i;
          if (!nw || mine !== seq) { return; }
          // An toàn của importNode dựa vào: máy chủ đã escape mọi giá trị + CSP script-src 'self' (không 'unsafe-inline'); không nới CSP khi sửa chỗ này.
          for (i = 0; i < nw.childNodes.length; i++) { kids.push(document.importNode(nw.childNodes[i], true)); }
          wrap.replaceChildren.apply(wrap, kids);
          var h = doc.querySelector('h2'), cur = document.querySelector('main h2');
          if (h && cur) { cur.textContent = h.textContent; }
          history.replaceState(null, '', url); tickAll();
        })
        .catch(function () { /* giữ nguyên bảng cũ nếu lỗi mạng */ });
    }
    function urlNow() { return '/tasks?' + new URLSearchParams(new FormData(form)).toString(); }
    form.addEventListener('input', function () { clearTimeout(timer); timer = setTimeout(function () { load(urlNow()); }, 400); });
    form.addEventListener('submit', function (ev) { ev.preventDefault(); load(urlNow()); });
    wrap.addEventListener('click', function (ev) {
      var a = ev.target.closest ? ev.target.closest('a[data-sort]') : null;
      if (!a) { return; }
      ev.preventDefault();
      var q = new URL(a.href, location.origin).searchParams;
      form.elements.sort.value = q.get('sort') || 'late'; form.elements.dir.value = q.get('dir') || 'desc';
      load(urlNow());
    });
  }
  // Nút "Hỏi" ở mỗi hàng của /team: mở hộp thoại gửi câu hỏi tới đúng người đó (không JS: liên kết /asks?to=TÊN).
  var askdlg = document.getElementById('askdlg');
  if (root && askdlg && askdlg.showModal) {
    root.addEventListener('click', function (ev) {
      var a = ev.target.closest ? ev.target.closest('a.askbtn') : null;
      if (!a) { return; }
      ev.preventDefault();
      askdlg.querySelector('input[name=owner]').value = a.getAttribute('data-to');
      askdlg.querySelector('#askto').textContent = a.getAttribute('data-to');
      askdlg.showModal();
    });
    var askcancel = askdlg.querySelector('button.askcancel');
    if (askcancel) { askcancel.addEventListener('click', function () { askdlg.close(); }); }
  }
  setInterval(tickAll, 1000);
  tasksInit();
  if (root) { setTimeout(poll, 5000); }
})();
"""


QUOTA_WARN, QUOTA_BAD = 60, 85   # mức tô màu quota tuần: ≥60% vàng, ≥85% đỏ


def quota_class(pct):
    return "p-bad" if pct >= QUOTA_BAD else "p-warn" if pct >= QUOTA_WARN else "p-ok"


def quota_when(dt, now=None):
    """'HH:MM' nếu đo hôm nay, khác ngày thì 'dd/mm HH:MM' (để số cũ không trông như số mới)."""
    today = datetime.datetime.fromtimestamp(now or time.time()).astimezone().date()
    return dt.strftime("%H:%M") if dt.date() == today else dt.strftime("%d/%m %H:%M")


def quota_nav(active=""):
    """Mục 'Quota tuần N% (HH:MM)' trên thanh điều hướng của mọi trang đã đăng nhập. Rẻ: đọc 64 KB cuối file,
    cache 60 s (quota.nav_latest), không Redis, không subprocess; mọi lỗi ⇒ 'Quota tuần —', không làm hỏng trang."""
    try:
        q = quota.nav_latest()
    except Exception as ex:   # phòng thủ: header không bao giờ được làm trang 500
        sys.stderr.write(f"quota_nav {type(ex).__name__}\n")
        q = None
    on = " on" if active == "/quota" else ""
    tip = "quota tuần của tài khoản Claude trên máy này (không gồm worker dùng tài khoản khác)"
    if q is None:
        return f"<a class='qnav{on}' href=/quota title='{e(tip)}'><span class='pill p-idle'>Quota tuần —</span></a>"
    dt, pct = q
    tip += " · đo lúc " + dt.strftime("%Y-%m-%d %H:%M:%S")
    return (f"<a class='qnav{on}' href=/quota title='{e(tip)}'><span class='pill {quota_class(pct)}'>"
            f"Quota tuần {e(pct)}% ({e(quota_when(dt))})</span></a>")


def page(title, body, active="", badge=0, refresh=False, script=False, show_quota=True):
    """Khung trang; badge = số câu đang chờ sếp, hiện cạnh 'Sổ việc' (0 ⇒ ẩn). show_quota=False cho trang chưa đăng nhập."""
    links = (("/team", "Đội"), ("/tasks", "Việc"), ("/search", "Tìm kiếm"), ("/log", "Nhật ký"), ("/ledger", "Sổ việc"), ("/asks", "Sếp hỏi"), ("/scores", "Điểm"))
    nav = "".join(f'<a href="{h}"{" class=on" if h == active else ""}>{t}{(" <span class=badge>%d</span>" % badge) if badge and h == "/ledger" else ""}</a>'
                  for h, t in links)
    nav += (quota_nav(active) if show_quota else "") + '<a href="/logout">Thoát</a>'
    return (f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<meta name=color-scheme content='light dark'><title>{html.escape(title)}</title>{'<noscript><meta http-equiv=refresh content=15></noscript>' if refresh else ''}<style>{CSS}</style><nav><b>bus</b>{nav}</nav><main>{body}</main>{'<script src=/static/app.js defer></script>' if script else ''}").encode()


def rel_text(t, now=None):
    d = int((now or time.time()) - t)
    if d < 0:
        return "vừa xong"
    if d < 60:
        return f"{d} giây trước"
    if d < 3600:
        return f"{d // 60} phút trước"
    if d < 86400:
        return f"{d // 3600} giờ trước"
    return f"{d // 86400} ngày trước"


def rel(ts, now=None):
    """Giờ tương đối ('12 phút trước') kèm giờ tuyệt đối khi rê chuột; ts là epoch hoặc ISO-8601."""
    t = to_epoch(ts)
    if t is None:
        return '<span class=mut>—</span>'
    return f"<span title='{e(time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(t)))}'>{rel_text(t, now)}</span>"


def to_epoch(ts):
    if ts in (None, "", "-"):
        return None
    try:
        return float(ts)
    except (TypeError, ValueError):
        pass
    try:
        import datetime
        return datetime.datetime.fromisoformat(str(ts)).timestamp()
    except ValueError:
        return None


def dur(sec):
    """Độ dài khoảng thời gian thân thiện: '1 giờ 05 phút'."""
    sec = int(max(sec, 0))
    h, m = sec // 3600, sec % 3600 // 60
    if h:
        return f"{h} giờ {m:02d} phút"
    return f"{m} phút" if m else f"{sec} giây"


# Mỗi khoảng trắng bị chặn {0,4}: regex trước đây có ba \s* liền nhau ⇒ O(N²) trên thân tin dài (ReDoS, batman).
EST_RE = re.compile(r"ước(?: {0,4}lượng)?[ \t]{0,4}[:~≈]?[ \t]{0,4}(\d{1,4}(?:[.,]\d{1,2})?)[ \t]{0,2}(p|phút|h|giờ)\b", re.I)
EST_SCAN_CHARS = 2000   # chỉ quét đầu tin: ước lượng nằm ở câu đầu; thân tin không bị cắt khi index


def find_estimate(texts):
    """Ước lượng (giây) từ chữ 'ước ~90p' / 'ước 2h' trong các tin (ACK trước); None nếu không có."""
    for t in texts:
        m = EST_RE.search((t or "")[:EST_SCAN_CHARS])
        if m:
            v = float(m.group(1).replace(",", "."))
            return v * (3600 if m.group(2).lower() in ("h", "giờ") else 60)
    return None


def e(x):
    return html.escape(str(x if x is not None else ""))


LATE_WARN_SEC, LATE_BAD_SEC = 15 * 60, 20 * 60   # luật báo cáo: STATUS ≤15 phút khi đang làm
PILLS = ("p-ok", "p-bad", "p-warn", "p-busy", "p-idle")


def ratio_class(ratio):
    return "p-bad" if ratio >= 2 else "p-warn" if ratio >= 1.5 else "p-ok"


OPEN_HORIZON_SEC = 6 * 3600       # việc nhận quá 6 giờ mà chưa đóng bị coi là bỏ quên, không tính "đang mở"
IDLE_PENDING_SEC = 30 * 60        # phiên khai idle: tin nhận quá ngần này mà không có đóng rõ ràng thì coi là đã xử lý xong, không liệt kê
STALE_BUSY_SEC = 30 * 60          # tự khai busy mà không có việc mở quá ngần này ⇒ cờ "khai busy không có việc"
FINISHED_RE = re.compile(r"\b(xong|hoàn tất|hoàn thành|đã gộp|PASS|ĐẠT|DONE)\b", re.I)   # tiêu đề INFO báo kết thúc việc
NOT_FINISHED_RE = re.compile(r"chưa|không|chờ|còn|nếu|thiếu|kẹt|lỗi|điều kiện|cần sửa|\?", re.I)   # phủ định/chờ/điều kiện trong cùng tiêu đề ⇒ KHÔNG phải kết thúc (batman)
# Kết thúc MỘT PHẦN: tiến độ x/y của phần/bước ("phần 1/3") hoặc "xong phần|bước N" không có chữ hoàn tất/cuối. "PASS 139/139" là KẾT QUẢ, không phải tiến độ.
PARTIAL_RE = re.compile(r"(phần|bước)\s*\d+\s*/\s*\d+|\bxong\s+\d+\s*/\s*\d+|\bxong\s+(phần|bước)\s*\d+(?!.*(hoàn tất|hoàn thành|cuối))|\b(hoàn thành|xong)\s+(phần|bước)\b(?!.*(hoàn tất|cuối|toàn bộ|hết))", re.I)   # 'hoàn thành phần B1' (không số) cũng là một phần


def announces_finish(subj):
    """Tiêu đề INFO có báo việc đã kết thúc không: có từ kết thúc ở 80 ký tự đầu và không có từ phủ định/chờ/điều kiện."""
    head = (subj or "")[:80]
    return bool(FINISHED_RE.search(head)) and not NOT_FINISHED_RE.search(head) and not PARTIAL_RE.search(head)
CANCEL_RE = re.compile(r"HUỶ\s+([A-Za-z0-9][\w.\-]*[A-Za-z0-9])")   # "HUỶ R-B: lý do" ⇒ R-B (không lấy dấu : . - ở cuối)


def open_items(r, db, name, now, declared_task="", declared_since=None, idle_since=None):
    """Việc đang mở của một phiên, SUY TỪ TIN (không tin `status set` tự khai).

    Luật (ghi trong web/README.md): một khoá việc K đang mở với phiên N khi N nhận TASK hoặc REVIEW-REQ mang task=K trong
    48 giờ gần nhất và sau đó N chưa gửi DONE/REVIEW/REVIEW-REQ cho K, chưa có INFO chứa "HUỶ K" (gửi tới hoặc từ N), và
    hash bus:task:K chưa ở trạng thái done (`task done K`). Cũng ĐÓNG khi: N NHẬN DONE task=K (manager gộp xong); N khai idle
    SAU khi nhận (idle_since: idle ⇒ không còn việc mở); với REVIEW-REQ, N gửi bất kỳ REVIEW/INFO/ANSWER cùng task=K (kết luận review). Mốc bắt đầu = ACK của N, thiếu thì lúc nhận. Ước = chữ
    "ước 40p" trong ACK/việc. Tin không có task=K không tạo việc."""
    with DB_LOCK:
        got = db.execute("SELECT task,type,ts,subj,body FROM msg WHERE rcpt=? AND type IN ('TASK','REVIEW-REQ') AND task!='' ORDER BY ts DESC LIMIT 400", (name,)).fetchall()
        sent = db.execute("SELECT task,type,ts,subj FROM msg WHERE frm=? AND task!='' AND type IN ('DONE','REVIEW','REVIEW-REQ','ACK','INFO','ANSWER','STATUS') ORDER BY ts DESC LIMIT 800", (name,)).fetchall()
        done_in = db.execute("SELECT task,ts FROM msg WHERE rcpt=? AND type='DONE' AND task!='' ORDER BY ts DESC LIMIT 400", (name,)).fetchall()
        last_touch = dict(db.execute("SELECT task,max(ts) FROM msg WHERE (frm=? OR rcpt=?) AND task!='' AND ts>? GROUP BY task", (name, name, time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now - OPEN_HORIZON_SEC)))).fetchall())
        done_any = db.execute("SELECT task,ts FROM msg WHERE type='DONE' AND task!='' ORDER BY ts DESC LIMIT 1500").fetchall()
        cancels = db.execute("SELECT subj,body,ts FROM msg WHERE type='INFO' AND (rcpt=? OR frm=?) AND (subj LIKE '%HUỶ%' OR body LIKE '%HUỶ%') ORDER BY ts DESC LIMIT 100", (name, name)).fetchall()
    closed_at, acked_at, cancelled, verdict_at = {}, {}, {}, {}
    work_at = {}                                   # ACK/STATUS phiên đã gửi theo từng task: dấu hiệu "đang làm việc khác"
    touch = {k: to_epoch(v) or 0 for k, v in last_touch.items()}
    for key, typ, ts, sj in sent:
        t = to_epoch(ts) or 0
        if typ in ("ACK", "STATUS"):
            work_at[key] = max(work_at.get(key, 0), t)
        if typ == "INFO" and announces_finish(sj):   # worker báo 'xong' bằng INFO (không có DONE): đóng cả TASK
            closed_at[key] = max(closed_at.get(key, 0), t)
        if typ in ("INFO", "ANSWER", "REVIEW"):   # kết luận/ghi chú của người nhận: chỉ đóng việc review (không đóng TASK)
            verdict_at[key] = max(verdict_at.get(key, 0), t)
        d = acked_at if typ == "ACK" else closed_at if typ in ("DONE", "REVIEW", "REVIEW-REQ") else None   # STATUS: d=None
        if d is not None:
            d[key] = max(d.get(key, 0), t)
    for key, ts in done_in:                        # manager gửi DONE cho phiên sau khi gộp
        closed_at[key] = max(closed_at.get(key, 0), to_epoch(ts) or 0)
    merged_at = {}                                 # DONE task=K của BẤT KỲ ai: việc K đã xong ở đội; manager nhận REVIEW-REQ không tự gửi gì cho K
    for key, ts in done_any:
        merged_at[key] = max(merged_at.get(key, 0), to_epoch(ts) or 0)
    for subj, body, ts in cancels:
        for key in CANCEL_RE.findall((subj or "") + " " + (body or "")):
            cancelled[key] = max(cancelled.get(key, 0), to_epoch(ts) or 0)
    items, seen = [], set()
    for key, typ, ts, subj, body in got:          # mới nhất trước
        t = to_epoch(ts)
        if key in seen or t is None or now - t > OPEN_HORIZON_SEC:
            continue
        seen.add(key)
        if key != declared_task and (closed_at.get(key, 0) >= t or cancelled.get(key, 0) >= t):
            continue
        if key != declared_task and typ == "REVIEW-REQ" and max(verdict_at.get(key, 0), merged_at.get(key, 0)) >= t:
            continue
        if key != declared_task:                  # việc đang khai (status -k) luôn hiện; còn lại có thể bị thay thế
            others = max((v for k2, v in work_at.items() if k2 != key), default=0)
            if others > t and others > touch.get(key, 0) and typ == "TASK":
                continue                          # sau đó phiên ACK/STATUS việc KHÁC và không còn tin nào về K ⇒ K bị thay thế
        unacked_task = typ == "TASK" and acked_at.get(key, 0) < t   # TASK chưa ACK vẫn hiện dù phiên khai idle (cờ 'khai sai: idle' cần đúng ca này)
        if idle_since and key != declared_task and not unacked_task and t <= idle_since:        # khai idle sau khi nhận ⇒ phiên không còn việc mở từ tin cũ hơn mốc đó
            continue
        if idle_since and key != declared_task and not unacked_task and now - t > IDLE_PENDING_SEC:   # idle từ lâu (manager không khai lại): chỉ tin vừa nhận mới còn là "chờ xử lý"
            continue
        if r.call("HGET", f"bus:task:{key}", "status") == "done":
            continue
        hack = to_epoch(r.call("HGET", f"bus:task:{key}", "ack_at")) if typ == "TASK" else None   # mốc ACK do CLI ghi (đúng người nhận việc)
        start = hack or (acked_at.get(key) if acked_at.get(key, 0) >= t else t)   # thiếu thì ACK sau khi nhận; chưa ACK thì lúc nhận
        with DB_LOCK:
            ack = db.execute("SELECT subj,body FROM msg WHERE frm=? AND task=? AND type='ACK' ORDER BY ts DESC LIMIT 1", (name, key)).fetchone()
        est = find_estimate([((ack[1] or "")[:EST_SCAN_CHARS] + " " + (ack[0] or "")) if ack else "", (body or "")[:EST_SCAN_CHARS] + " " + (subj or "")])
        items.append({"key": key, "kind": typ + (" · chưa ACK" if unacked_task else ""), "subj": (subj or "")[:90], "start": start, "est": est, "declared": False})
    items.sort(key=lambda i: i["key"] != declared_task)   # việc đang khai đứng đầu (sort ổn định: còn lại giữ thứ tự mới nhất trước)
    if declared_task and declared_task not in seen:    # tự khai busy kèm việc mà bus không có tin ⇒ vẫn hiện, đánh dấu tự khai
        t = to_epoch(r.call("HGET", f"bus:task:{declared_task}", "ack_at")) or to_epoch(declared_since)
        items.append({"key": declared_task, "kind": "tự khai", "subj": "", "start": t, "est": None, "declared": True})
    return items


def team_data(r, db, ch, show_all=False):
    """Dữ liệu trang Đội dạng thuần (dict) — dùng cho cả HTML dựng sẵn (không JS) lẫn /team.json (JS cập nhật)."""
    now = time.time()
    members = r.hgetall("bus:members")
    watching = {k[len("bus:watch:"):] for k in r.scan("bus:watch:*")}
    everyone = sorted(set(members) | watching)
    chan = lambda n: n.split("@", 1)[1] if "@" in n else "default"
    names = [n for n in everyone if ch == "all" or chan(n) == ch or n in watching]
    if not show_all:
        names = [n for n in names if n in watching]   # mặc định chỉ watcher đang sống
    rows, late = [], 0
    for n in names:
        st = r.hgetall(f"bus:status:{n}")
        beat = r.call("GET", f"bus:wbeat:{n}")
        live = n in watching
        state = st.get("state", "?")
        declared_task = "" if st.get("task", "") in ("", "-") else st.get("task", "")
        items = open_items(r, db, n, now, declared_task if state == "busy" else "", st.get("since"),
                           to_epoch(st.get("since")) if state == "idle" else None) if live else []
        flag = ""
        if not live:
            label, cls = ("watcher chết", "p-bad") if beat else ("không canh", "p-idle")
        elif state == "blocked":
            label, cls = "kẹt", "p-bad"
        elif items:
            label, cls = ("chờ review", "p-warn") if st.get("wait") in ("review", "verify") else ("đang làm", "p-busy")
            if state != "busy":
                label += " (suy từ tin)"
                flag = f"khai sai: {state}"
        elif state == "busy":
            label, cls = "đang làm", "p-busy"
            since = to_epoch(st.get("since"))
            if since and now - since > STALE_BUSY_SEC:
                flag = "khai busy không có việc"
        elif state == "idle":
            label, cls = "rảnh", "p-ok"
        else:
            label, cls = state, "p-idle"
        watcher = ("watcher sống" if live else (f"watcher tắt {age(beat, now)} trước" if beat else "không canh"))
        working = live and (bool(items) or state == "busy")
        last_at = to_epoch(st.get("report_at"))
        last_type = ""
        if last_at:
            with DB_LOCK:
                row = db.execute("SELECT type FROM msg WHERE frm=? ORDER BY ts DESC LIMIT 1", (n,)).fetchone()
            last_type = row[0] if row else ""
        over2 = any(i["start"] and i["est"] and (now - i["start"]) / i["est"] >= 2 for i in items)
        is_late = bool(working and (over2 or (last_at and now - last_at > LATE_BAD_SEC)))
        late += is_late
        try:
            pend = r.call("XINFO", "GROUPS", f"bus:inbox:{n}")
            pd = dict(zip(pend[0][::2], pend[0][1::2])) if pend else {}
            unread = f"{pd.get('lag', 0)}+{pd.get('pending', 0)}"
        except Exception:
            unread = "-"
        rows.append({"name": n, "role": members.get(n, "?"), "live": live, "label": label, "cls": cls, "flag": flag,
                     "watcher": watcher, "title": b64d(st.get("title"))[:90], "working": working, "items": items[:6],
                     "more": max(len(items) - 6, 0), "last_type": last_type, "last_at": last_at,
                     "active_at": to_epoch(st.get("active_at")), "since": to_epoch(st.get("since")), "unread": unread, "late": is_late})
    return {"now": now, "ch": ch, "all": show_all, "rows": rows, "late": late,
            "chans": sorted({chan(n) for n in everyone})}


def team_title(late, badge):
    t = "Đội" + (f" — {late} trễ" if late else "")
    return f"({badge}) {t}" if badge else t


def tick(t0, mode):
    """Ô đồng hồ: văn bản dựng sẵn, app.js cập nhật từng giây từ data-t0 (epoch giây)."""
    if t0 is None:
        return '<span class=mut>—</span>'
    now = time.time()
    txt = rel_text(t0, now) if mode == "rel" else dur(now - t0)
    return f"<span class=tick data-t0='{t0:.0f}' data-mode={mode}>{e(txt)}</span>"


def item_html(i, now):
    link = f"<a href='/task?id={urllib.parse.quote(i['key'])}'>{e(i['key'])}</a>"
    done = f" · đã làm {tick(i['start'], 'dur')}" if i["start"] else ""
    ratio = ""
    if i["start"] and i["est"]:
        q = (now - i["start"]) / i["est"]
        ratio = (f" <span class='pill {ratio_class(q)} ratio' data-t0='{i['start']:.0f}' data-est='{i['est']:.0f}'>"
                 f"{e(dur(i['est']))} · {q:.1f}×</span>")
    elif i["start"]:
        ratio = " <span class=mut>không ghi ước</span>"
    return f"<div class=item title='{e(i['subj'])}'>{link} <span class=mut>{e(i['kind'])}</span>{done}{ratio}</div>"


def team_row_html(d, now):
    lastcls = ""
    if d["working"] and d["last_at"]:
        a_ = now - d["last_at"]
        lastcls = " p-bad" if a_ > LATE_BAD_SEC else " p-warn" if a_ > LATE_WARN_SEC else ""
    last = (f"{e(d['last_type'])} " if d["last_type"] else "") + tick(d["last_at"], "rel") if d["last_at"] else '<span class=mut>—</span>'
    work = "".join(item_html(i, now) for i in d["items"]) or '<span class=mut>—</span>'
    if d["more"]:
        work += f"<div class=mut>… và {d['more']} việc nữa</div>"
    flag = f" <span class='pill p-warn'>{e(d['flag'])}</span>" if d["flag"] else ""
    return (f"<tr><td><b>{e(d['name'])}</b></td><td class=hide-m>{e(d['role'])}</td><td><span class='pill {d['cls']}'>{e(d['label'])}</span>{flag}</td>"
            f"<td>{work}<div class=mut>{e(d['title'])}</div></td>"
            f"<td><span class='lastmsg{lastcls}'>{last}</span></td><td class=hide-m>{e(d['watcher'])}</td>"
            f"<td class=hide-m>{e(d['unread'])}</td>"
            f"<td><a class=askbtn data-to='{e(d['name'])}' href='/asks?to={urllib.parse.quote(d['name'])}'>Hỏi</a></td></tr>")


def team_page(r, db, ch, show_all=False, csrf=""):
    d = team_data(r, db, ch, show_all)
    now = d["now"]
    rows = "".join(team_row_html(x, now) for x in d["rows"])
    allq = "&all=1" if show_all else ""
    sel = "".join(f'<a class="chip{" on" if c == ch else ""}" href="/team?ch={urllib.parse.quote(c)}{allq}">{e(c)}</a>' for c in ["all"] + d["chans"])
    chq = f"?ch={urllib.parse.quote(ch)}" if ch != "all" else ""
    allchq = f"?all=1&ch={urllib.parse.quote(ch)}" if ch != "all" else "?all=1"
    tog = (f'<a class="chip on" href="/team{chq}">chỉ watcher sống</a>' if show_all else f'<a class=chip href="/team{allchq}">hiện tất cả</a>')
    empty = "" if rows else "<tr><td colspan=8 class=mut>không có phiên nào phù hợp</td></tr>"
    return (f"<div id=team data-ch='{e(ch)}' data-all='{1 if show_all else 0}'><h2>Đội <small class=mut>{len(d['rows'])} phiên {'(tất cả)' if show_all else 'đang sống'} · kênh: {e(ch)}"
            f" · <span id=live class=mut>cập nhật tự động</span></small></h2>"
            f"<div class=bar>{sel} <span class=mut>|</span> {tog}</div><div class=tbl><table><thead><tr><th>Tên<th class=hide-m>Vai<th>Trạng thái"
            f"<th>Việc đang mở (suy từ tin)<th>Tin cuối<th class=hide-m>Watcher<th class=hide-m>Chưa đọc<th>Hỏi</tr></thead><tbody id=rows>{rows}{empty}</tbody></table></div>"
            f"<dialog id=askdlg><form method=post action=/asks/new><input type=hidden name=csrf value='{e(csrf)}'><input type=hidden name=owner value=''>"
            f"<p>Hỏi <b id=askto></b></p><textarea name=question rows=4 maxlength={ledger.MAX_QUESTION} placeholder='Sếp hỏi gì…' required></textarea>"
            f"<p><button>Gửi</button> <button type=button class=askcancel>Hủy</button></p></form></dialog></div>", d["late"])


def _roles_from(r):
    """Vai theo roster bus:members (manager/worker/reviewer); roster rỗng ⇒ None (không lọc theo vai)."""
    return {n: v for n, v in (r.hgetall("bus:members") or {}).items()} or None


def scores_page(r, db):
    import score as _score  # noqa: E402  (web/score.py cạnh csbweb.py)
    res = _score.cached_scores(DB_PATH, _roles_from(r))
    rows = []
    for w, ((total, grade, parts, missing), s) in sorted(res.items(), key=lambda kv: -kv[1][1]["nhan"]):
        rows.append(f"<tr><td><a href='/worker/{urllib.parse.quote(w)}'>{e(w)}</a></td><td>{s['nhan']}</td><td>{s['xong']}</td>"
                    f"<td>{s['gop']}</td><td>{s['thu_hoi']}</td><td>{s['nudges']}</td><td><b>{total if total is not None else '—'}</b> {e(grade or '')}</td>"
                    f"<td class=mut>{e(', '.join(missing) or '—')}</td></tr>")
    body = ("<h2>Điểm worker <small class=mut>7 ngày · công thức: web/README.md (Điểm worker)</small></h2>"
            "<div class=tbl><table><thead><tr><th>Worker<th>Nhận<th>Xong<th>Gộp<th>Thu hồi<th>Bị nhắc<th>Điểm<th>Thiếu</tr></thead>"
            f"<tbody>{''.join(rows) or '<tr><td colspan=8 class=mut>chưa có việc</td></tr>'}</tbody></table></div>")
    return body


def worker_page(r, db, name):
    import score as _score  # noqa: E402
    res = _score.cached_scores(DB_PATH, _roles_from(r))
    if name not in res:
        return f"<h2>{e(name)}</h2><p class=mut>chưa có việc nào trong 7 ngày (hoặc không phải worker)</p>"
    (total, grade, parts, missing), s = res[name]
    lab = {"chat_luong": "Chất lượng (35)", "dung_han": "Đúng hạn (25)", "ky_luat": "Kỷ luật báo cáo (20)", "san_luong": "Sản lượng (20)"}
    comp = "".join(f"<tr><td>{lab[k]}</td><td>{'—' if v is None else round(v, 2)}</td></tr>" for k, v in parts.items())
    tasks = "".join(f"<li>{e(t)}</li>" for t in s["tasks"][-10:][::-1])
    return (f"<h2>{e(name)}</h2><p>Điểm <b>{total if total is not None else '—'}</b> {e(grade or '')} · nhận {s['nhan']} · ACK {s['acked']} · "
            f"ACK≤3p {s['ack3']} · xong {s['xong']} · gộp {s['gop']} · thu hồi {s['thu_hoi']} · bị nhắc {s['nudges']}</p>"
            f"<h3>Thành phần</h3><div class=tbl><table><tbody>{comp}</tbody></table></div>"
            f"<p class=mut>Thiếu: {e(', '.join(missing) or '—')}</p><h3>10 việc gần nhất</h3><ul>{tasks}</ul>")


WEEKDAY_VI = ("Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ nhật")


def quota_page(now=None):
    """Trang /quota: số hiện tại, reset gần nhất/kế tiếp (ước), bảng 14 ngày. Dữ liệu từ quota.page_data (cache 5 phút,
    chỉ đọc từ ngày trước cửa sổ tới cuối file); số hiện tại lấy từ cache header (60 s) cho mới hơn."""
    now = now or time.time()
    try:
        cur, d = quota.nav_latest(), quota.page_data()
    except Exception as ex:   # phòng thủ: lỗi đọc/tính không được làm trang 500
        sys.stderr.write(f"quota_page {type(ex).__name__}\n")
        cur, d = None, None
    note = ("<p class=mut>Số là quota tuần của <b>tài khoản Claude trên máy này</b> (statusline ghi vào "
            f"<code>{e(quota.log_path().replace(os.path.expanduser('~'), '~', 1))}</code>), "
            "<b>không gồm</b> worker dùng tài khoản khác. Reset tuần nhận ra khi số giảm hơn "
            f"{quota.RESET_DROP} điểm so với lần đo trước; mốc kế tiếp = reset gần nhất + 7 ngày (ước).</p>")
    if d is None and cur is None:
        return "<h2>Quota tuần</h2>" + note + "<p class=mut>— chưa đọc được số (file thiếu hoặc hỏng).</p>"
    cards = []
    if cur:
        dt, pct = cur
        cls = " over2" if pct >= QUOTA_BAD else " over15" if pct >= QUOTA_WARN else ""
        cards.append(f"<div class='card{cls}'><div class=k>Hiện tại</div><div class=v>{e(pct)}%</div>"
                     f"<div class=mut>đo lúc {e(dt.strftime('%d/%m %H:%M:%S'))} · {e(rel_text(dt.timestamp(), now))}</div></div>")
    else:
        cards.append("<div class=card><div class=k>Hiện tại</div><div class=v>—</div></div>")
    lr = d and d["last_reset"]
    if lr:
        t, before, after = lr
        cards.append(f"<div class=card><div class=k>Reset gần nhất</div><div class=v style='font-size:16px'>{e(WEEKDAY_VI[t.weekday()])} "
                     f"{e(t.strftime('%d/%m %H:%M'))}</div><div class=mut>{e(before)}% → {e(after)}%</div></div>")
        nx = d["next_reset"]
        left = nx.timestamp() - now
        sub = f"còn {e(dur(left))}" if left < 86400 else f"còn {int(left // 86400)} ngày {int(left % 86400 // 3600)} giờ"
        if left < 0:
            sub = "đã qua mốc ước nhưng chưa thấy số giảm"
        cards.append(f"<div class=card><div class=k>Reset kế tiếp (ước)</div><div class=v style='font-size:16px'>{e(WEEKDAY_VI[nx.weekday()])} "
                     f"{e(nx.strftime('%d/%m %H:%M'))}</div><div class=mut>{sub}</div></div>")
    else:
        cards.append("<div class=card><div class=k>Reset gần nhất</div><div class=v>—</div><div class=mut>không thấy trong phần đã đọc</div></div>")
    rows = []
    for x in reversed(d["days"] if d else []):
        day = x["day"]
        last = f"{x['last']}%" if x["last"] is not None else "—"
        inc = "—" if x["inc"] is None else (f"+{x['inc']}" if x["inc"] >= 0 else f"−{-x['inc']}")
        notes = "; ".join(f"reset {t.strftime('%H:%M')} ({b}% → {a}%)" for t, b, a in x["resets"])
        if x["last"] is None:
            notes = notes or "không có số đo"
        lcls = f"pill {quota_class(x['last'])}" if x["last"] is not None else "mut"
        rows.append(f"<tr><td>{e(WEEKDAY_VI[day.weekday()])} {e(day.strftime('%d/%m'))}</td><td><span class='{lcls}'>{e(last)}</span></td>"
                    f"<td>{e(inc)}</td><td class=mut>{e(notes)}</td></tr>")
    span = ""
    if d and d.get("oldest"):
        span = (f"<p class=mut>Bảng dựng từ {e(str(round(d['bytes'] / 1e6, 1)).replace('.', ','))} MB cuối file (dòng cũ nhất đã đọc: "
                f"{e(d['oldest'].strftime('%d/%m %H:%M'))}); cập nhật tối đa 5 phút một lần. 'Tăng' = số cuối ngày trừ số cuối "
                "của ngày có số trước đó; ngày có reset = phần tăng trước reset + phần tăng sau reset.</p>")
    return ("<h2>Quota tuần</h2>" + note + f"<div class=cards>{''.join(cards)}</div>"
            "<h3>14 ngày gần nhất</h3><div class=tbl><table><thead><tr><th>Ngày<th>Số cuối ngày<th>Tăng so với ngày trước<th>Ghi chú</tr></thead>"
            f"<tbody>{''.join(rows) or '<tr><td colspan=4 class=mut>—</td></tr>'}</tbody></table></div>{span}")


def log_page(r, actor="", event=""):
    rows = []
    for mid, flat in (r.call("XREVRANGE", "bus:log", "+", "-", "COUNT", 500) or []):
        f = dict(zip(flat[::2], flat[1::2]))
        if actor and actor.lower() not in f.get("actor", "").lower() and actor.lower() not in f.get("target", "").lower():
            continue
        if event and event.lower() not in f.get("event", "").lower():
            continue
        rows.append(f"<tr><td>{e(f.get('ts'))}</td><td>{e(f.get('actor'))}</td><td>{e(f.get('event'))}</td>"
                    f"<td>{e(f.get('target'))}</td><td>{e(b64d(f.get('details'))[:200])}</td></tr>")
    form = (f"<form class=s method=get action=/log><input type=text name=actor value='{e(actor)}' placeholder='người/đích'>"
            f"<input type=text name=event value='{e(event)}' placeholder='sự kiện (vd status, task, from-override)'><button>Lọc</button></form>")
    return f"<h2>Nhật ký</h2><p class=mut>500 sự kiện mới nhất của bus:log</p>{form}<div class=tbl><table><tr><th>Lúc<th>Ai<th>Sự kiện<th>Đích<th>Chi tiết</tr>{''.join(rows)}</table></div>"


def _para(v):
    """Văn bản nhiều dòng → khối pre-wrap đã escape; list → <ul>."""
    if isinstance(v, list):
        return "<ul>" + "".join(f"<li>{e(x)}</li>" for x in v) + "</ul>"
    return f"<div class=pw>{e(v)}</div>" if v not in (None, "") else "<span class=mut>—</span>"


def ledger_page(db_led, csrf, ok="", ch=""):
    groups = (("boss", "Chờ sếp trả lời"), ("team", "Đội đang bàn"), ("done", "Đã chốt"))
    all_items = ledger.list_items(db_led)
    items = [x for x in all_items if not ch or x["channel"] == ch]
    body = ["<h2>Sổ việc</h2>"]
    chans = sorted({x["channel"] for x in all_items})
    if len(chans) > 1 or ch:
        body.append("<div class=bar>" + " ".join(f"<a class='chip{' on' if c == ch else ''}' href='/ledger{'?ch=' + urllib.parse.quote(c) if c != ch else ''}'>{e(c)}</a>" for c in chans) + "</div>")
    if ok:
        body.append(f"<p class=live>Đã ghi câu trả lời cho {e(ok)} và báo manager.</p>")
    for st, label in groups:
        sel = [x for x in items if x.get("status") == st]
        body.append(f"<h3>{e(label)} <span class=mut>({len(sel)})</span></h3>")
        for x in sel:
            iid = x["id"]
            flag = ""
            if x.get("answer") and st != "done":
                flag = " <b class=warn>[đã trả lời" + ("" if x.get("answer_handled") else ", manager chưa xử lý") + "]</b>"
            parts = [f"<details id='{e(iid)}'><summary><b>#{e(x.get('n', ''))}</b> {e(x.get('title', ''))}{flag} <span class=mut>{e(x.get('asked', ''))} · v{e(x['version'])} · {e(x['owner'])} · kênh {e(x['channel'])}</span></summary>"]
            for key, lab in (("problem", "Vấn đề"), ("options", "Phương án"), ("suggest", "Gợi ý của manager"), ("progress", "Tiến độ (team)")):
                parts.append(f"<h4>{lab}</h4>{_para(x.get(key))}")
            if x.get("answer"):
                parts.append(f"<h4>Sếp trả lời <span class=mut>{e(x.get('answered_at', ''))}</span></h4>{_para(x.get('answer'))}")
            if x.get("conclusion"):
                parts.append(f"<h4>Kết luận{' <span class=mut>' + e(x.get('closed')) + '</span>' if x.get('closed') else ''}</h4>{_para(x.get('conclusion'))}")
            if x.get("ref"):
                parts.append(f"<h4>Chi tiết</h4>{_para(x.get('ref'))}")
            if st != "done":
                parts.append(f"<form method=post action=/ledger/answer class=ans><input type=hidden name=id value='{e(iid)}'>"
                             f"<input type=hidden name=csrf value='{e(csrf)}'><textarea name=answer rows=4 maxlength={ledger.MAX_ANSWER} "
                             f"placeholder='Câu trả lời của sếp…' required></textarea><button>Gửi</button></form>")
            parts.append("</details>")
            body.append("".join(parts))
    return "".join(body)


ASK_LABEL = {"open": "Chưa trả lời", "answered": "Đã trả lời", "seen": "Sếp đã xem", "closed": "Đã đóng"}


def roster_choices(r):
    """Người có thể được hỏi: [{name, role, chan, live}] từ roster bus:members cộng watcher đang sống, theo kênh rồi tên."""
    members = r.hgetall("bus:members")
    watching = {k[len("bus:watch:"):] for k in r.scan("bus:watch:*")}
    chan = lambda n: n.split("@", 1)[1] if "@" in n else "default"
    return [{"name": n, "role": members.get(n) or "?", "chan": chan(n), "live": n in watching}
            for n in sorted(set(members) | watching, key=lambda n: (chan(n), n))]


OFFLINE_NOTE = "offline — sẽ nhận khi vào lại"


def owner_state(choices, name):
    """Chữ trạng thái của người được hỏi: 'live' hoặc OFFLINE_NOTE (tin xếp hàng trên bus, câu open)."""
    return "live" if any(c["name"] == name and c["live"] for c in choices) else OFFLINE_NOTE


def notify_bus(mtype, subj, body, to=None):
    """Gửi một tin bus từ trang web (QUESTION/INFO) tới `to` (mặc định CSB_LEDGER_NOTIFY); chạy nền, lỗi chỉ log chung."""
    to = to or os.environ.get("CSB_LEDGER_NOTIFY", "manager")
    binp = os.environ.get("CSB_BIN") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "claude-session-bus")

    def run():
        try:
            res = subprocess.run([binp, "send", "-t", mtype, "-k", "BOSS-ASK", "--exact", to, "boss-web", subj.replace("\n", " ")[:200]],
                                 input=body.encode(), timeout=30, capture_output=True,
                                 env={**os.environ, "BUS_ENV": ENV_FILE, "CSB_SEND_QUIET": "1", "CSB_IN_CLAUDE": "0"})
            if res.returncode:
                sys.stderr.write(f"notify_bus rc={res.returncode}: {res.stderr.decode('utf-8', 'replace')[:200]}\n")
        except Exception as ex:
            sys.stderr.write(f"notify_bus lỗi {type(ex).__name__}\n")
    threading.Thread(target=run, daemon=True).start()


def asks_list_page(db_led, csrf, ok="", choices=(), to="", ch=""):
    rows = ledger.ask_list(db_led, channel=ch or None)
    parts = ["<h2>Sếp hỏi — người được hỏi trả lời</h2>"]
    if ok:
        parts.append(f"<p class=live>Đã ghi: {e(ok)}</p>")
    # Ô chọn người được hỏi: nhóm theo kênh, mỗi dòng "tên — vai — live/offline". KHÔNG chọn sẵn (trừ ?to=): thiếu đích ⇒ máy chủ từ chối.
    groups, opts = {}, []
    for c in choices:
        groups.setdefault(c["chan"], []).append(c)
    for chan_name, members in groups.items():
        inner = "".join(f"<option value='{e(c['name'])}'{' selected' if c['name'] == to else ''}>{e(c['name'])} — {e(c['role'])} — "
                        f"{'live' if c['live'] else e(OFFLINE_NOTE)}</option>" for c in members)
        opts.append(f"<optgroup label='kênh {e(chan_name)}'>{inner}</optgroup>")
    parts.append(f"<form method=post action=/asks/new><input type=hidden name=csrf value='{e(csrf)}'>"
                 f"<p><label>Hỏi ai: <select name=owner required><option value=''>— chọn người được hỏi —</option>{''.join(opts)}</select></label></p>"
                 f"<textarea name=question rows=3 maxlength={ledger.MAX_QUESTION} placeholder='Sếp hỏi gì…' required></textarea>"
                 f"<button>Hỏi mới</button></form>")
    chans = sorted({x["channel"] for x in ledger.ask_list(db_led)})
    if chans:
        parts.append("<div class=bar>" + " ".join(f"<a class='chip{' on' if c == ch else ''}' href='/asks{'?ch=' + urllib.parse.quote(c) if c != ch else ''}'>{e(c)}</a>" for c in chans) + "</div>")
    if not rows:
        parts.append("<p class=mut>Chưa có câu hỏi nào.</p>")
    for x in rows:
        flag = f" <b class=warn>[{e(ASK_LABEL[x['status']])}]</b>" if x["status"] in ("open", "answered") else f" <span class=mut>[{e(ASK_LABEL[x['status']])}]</span>"
        parts.append(f"<p><a href='/asks/{e(x['id'])}'><b>#{x['n']}</b> {e(x['question'][:160])}</a>{flag} "
                     f"<span class=mut>{e(x['asked_at'])} · {e(x['asked_via'])} · hỏi {e(x['owner'])} · kênh {e(x['channel'])}</span></p>")
    return "".join(parts)


def ask_detail_page(x, csrf, state=""):
    allow = f" · được thêm: {e(', '.join(x['allow']))}" if x["allow"] else ""
    parts = [f"<h2>Câu {e(x['id'])}: {e(x['question'][:120])}</h2>",
             f"<p class=mut>Hỏi {e(x['asked_at'])} qua {e(x['asked_via'])} · trạng thái: {e(ASK_LABEL[x['status']])} · v{x['version']}</p>",
             f"<p>Hỏi <b>{e(x['owner'])}</b> <span class=mut>(kênh {e(x['channel'])}{' · ' + e(state) if state else ''}{allow})</span></p>",
             f"<h3>Câu hỏi</h3>{_para(x['question'])}"]
    parts.append("<h3>Câu trả lời của đội</h3>" + (
        f"<p class=mut>{e(x.get('answered_at') or '')} · {e(x.get('answered_by') or '')}</p>{_para(x['answer'])}" if x["answer"]
        else "<p class=mut>Chưa có câu trả lời.</p>"))
    for h in reversed(x["history"]):
        parts.append(f"<details><summary class=mut>Bản trước · {e(h.get('at', ''))} · {e(h.get('by', ''))}</summary>{_para(h.get('answer'))}</details>")
    for n_ in x["notes"]:
        parts.append(f"<details><summary class=mut>Góp ý của {e(n_.get('by', ''))} · {e(n_.get('at', ''))} (không phải câu trả lời)</summary>{_para(n_.get('text'))}</details>")
    for f_ in x["followups"]:
        parts.append(f"<h4>Sếp hỏi tiếp <span class=mut>{e(f_.get('at', ''))}</span></h4>{_para(f_.get('text'))}")
        if f_.get("answer"):
            parts.append(f"<h4>Đội trả lời câu hỏi tiếp <span class=mut>{e(f_.get('answered_at', ''))} · {e(f_.get('answered_by', ''))}</span></h4>{_para(f_.get('answer'))}")
    if x["status"] != "closed":
        parts.append(f"<form method=post action=/asks/followup><input type=hidden name=id value='{e(x['id'])}'>"
                     f"<input type=hidden name=csrf value='{e(csrf)}'><textarea name=question rows=3 maxlength={ledger.MAX_QUESTION} "
                     f"placeholder='Hỏi tiếp…' required></textarea><button>Hỏi tiếp</button></form>"
                     f"<form method=post action=/asks/close><input type=hidden name=id value='{e(x['id'])}'>"
                     f"<input type=hidden name=csrf value='{e(csrf)}'><button>Đóng câu này</button></form>")
    parts.append("<p><a href='/asks'>← Danh sách</a></p>")
    return "".join(parts)


TASK_FILTERS = {"st": ("open", "doing", "review", "blocked", "done", "late15", "late2", "all"),
                "when": ("all", "today", "24h", "7d"),
                "sort": ("late", "updated", "start", "elapsed", "ratio", "assignee", "status"),
                "dir": ("desc", "asc")}
TASK_DEFAULTS = {"st": "open", "when": "all", "sort": "late", "dir": "desc"}
TASK_SORT_LABEL = {"late": "trễ nhất", "updated": "mới cập nhật", "start": "bắt đầu", "elapsed": "đã làm bao lâu",
                   "ratio": "tỉ lệ so với ước", "assignee": "người nhận", "status": "trạng thái"}
TASK_ST_LABEL = {"open": "đang mở", "doing": "đang làm", "review": "chờ review", "blocked": "kẹt", "done": "xong",
                 "late15": "trễ >1,5×", "late2": "trễ >2×", "all": "tất cả"}
WHEN_SEC = {"today": None, "24h": 86400, "7d": 7 * 86400}


def task_params(q):
    """Chuẩn hoá tham số URL của /tasks: giá trị ngoài allowlist bị bỏ (về mặc định); chữ tự do cắt độ dài."""
    p = {}
    for k, allowed in TASK_FILTERS.items():
        v = (q.get(k) or [""])[0]
        p[k] = v if v in allowed else TASK_DEFAULTS[k]
    for k in ("who", "by", "ch", "text"):
        p[k] = (q.get(k) or [""])[0].strip()[:80]
    return p


def task_status_key(stt):
    return "done" if stt == "done" else "review" if stt in ("review", "verify") else "blocked" if stt == "blocked" else "doing"


_TASK_SNAP = {"at": 0.0, "val": None}
TASK_SNAP_TTL = 2.0       # gõ phím liên tục không làm lặp HGETALL + quét SQLite: dùng chung ảnh chụp 2 giây
TASK_ROW_CAP = 300        # tối đa số hàng hiển thị; phần còn lại báo "còn k việc" (thu hẹp bộ lọc)
TASK_SLOTS = threading.BoundedSemaphore(6)   # tối đa 6 yêu cầu /tasks tính cùng lúc (ThreadingHTTPServer không tự giới hạn)
_TASK_SNAP_LOCK = threading.Lock()


def _task_snapshot(r, db, now):
    with _TASK_SNAP_LOCK:
        if _TASK_SNAP["val"] is not None and now - _TASK_SNAP["at"] < TASK_SNAP_TTL:
            return _TASK_SNAP["val"]
        ids = r.call("ZRANGE", "bus:tasks", 0, -1) or []
        hashes = r.hgetall_many([f"bus:task:{i}" for i in ids])
        with DB_LOCK:
            msgs = db.execute("SELECT task,type,subj,substr(body,1,?) FROM msg WHERE type IN ('ACK','TASK') AND task!='' ORDER BY ts", (EST_SCAN_CHARS,)).fetchall()
        texts = {}
        for key, typ, subj, body in msgs:
            texts.setdefault(key, {"ACK": [], "TASK": []})[typ].append((body or "") + " " + (subj or ""))
        _TASK_SNAP.update(at=now, val=(ids, hashes, texts))
        return _TASK_SNAP["val"]


def tasks_data(r, db, p, now=None):
    now = now or time.time()
    ids, hashes, texts = _task_snapshot(r, db, now)
    rows = []
    for tid, t in zip(ids, hashes):
        if not t:
            continue
        stt = t.get("status", "")
        sk = task_status_key(stt)
        assignee, creator = t.get("assignee", ""), t.get("creator", "")
        start = to_epoch(t.get("ack_at")) or to_epoch(t.get("assigned_at")) or to_epoch(t.get("created"))
        updated = to_epoch(t.get("updated")) or to_epoch(t.get("assigned_at")) or to_epoch(t.get("created"))
        end = (updated if sk == "done" else now)
        elapsed = max(end - start, 0) if start and end else None
        tx = texts.get(tid, {"ACK": [], "TASK": []})
        est = find_estimate(tx["ACK"][-1:] + tx["TASK"][:1])
        ratio = (elapsed / est) if (elapsed is not None and est) else None
        desc = (b64d(t.get("desc")) or t.get("desc", "")).strip().splitlines()
        rows.append({"id": tid, "status": stt, "sk": sk, "assignee": assignee, "creator": creator,
                     "ch": assignee.split("@", 1)[1] if "@" in assignee else "default", "start": start, "updated": updated,
                     "elapsed": elapsed, "est": est, "ratio": ratio, "title": (desc[0] if desc else "")[:140]})
    def keep(x):
        st = p["st"]
        if st == "open" and x["sk"] == "done" or st in ("doing", "review", "blocked", "done") and x["sk"] != st:
            return False
        if st == "late15" and not (x["sk"] != "done" and (x["ratio"] or 0) >= 1.5) or st == "late2" and not (x["sk"] != "done" and (x["ratio"] or 0) >= 2):
            return False
        if p["who"] and p["who"].lower() not in x["assignee"].lower() or p["by"] and p["by"].lower() not in x["creator"].lower():
            return False
        if p["ch"] and x["ch"] != p["ch"]:
            return False
        if p["when"] != "all":
            lim = (time.mktime(time.localtime(now)[:3] + (0, 0, 0, 0, 0, -1)) if p["when"] == "today" else now - WHEN_SEC[p["when"]])
            if not x["updated"] or x["updated"] < lim:
                return False
        if p["text"] and p["text"].lower() not in (x["id"] + " " + x["title"]).lower():
            return False
        return True
    rows = [x for x in rows if keep(x)]
    key = {"late": lambda x: (x["ratio"] if x["ratio"] is not None else -1, x["elapsed"] or 0),
           "updated": lambda x: x["updated"] or 0, "start": lambda x: x["start"] or 0,
           "elapsed": lambda x: x["elapsed"] if x["elapsed"] is not None else -1,
           "ratio": lambda x: x["ratio"] if x["ratio"] is not None else -1,
           "assignee": lambda x: x["assignee"].lower(), "status": lambda x: x["status"]}[p["sort"]]
    rows.sort(key=key, reverse=(p["dir"] == "desc"))
    return rows


def tasks_href(p, **over):
    q = {**p, **over}
    keep = {k: v for k, v in q.items() if v and v != TASK_DEFAULTS.get(k)}
    return "/tasks" + ("?" + urllib.parse.urlencode(keep) if keep else "")


def task_row_html(x, now):
    cls = {"done": "p-ok", "doing": "p-busy", "review": "p-warn", "blocked": "p-bad"}[x["sk"]]
    ratio = '<span class=mut>—</span>'
    if x["ratio"] is not None:
        if x["sk"] == "done":
            ratio = f"<span class='pill {ratio_class(x['ratio'])}'>{e(dur(x['est']))} · {x['ratio']:.1f}×</span>"
        else:
            ratio = (f"<span class='pill {ratio_class(x['ratio'])} ratio' data-t0='{x['start']:.0f}' data-est='{x['est']:.0f}'>"
                     f"{e(dur(x['est']))} · {x['ratio']:.1f}×</span>")
    if x["elapsed"] is None:
        el = '<span class=mut>—</span>'
    elif x["sk"] == "done":
        el = e(dur(x["elapsed"]))
    else:
        el = tick(x["start"], "dur")
    return (f"<tr><td><a href='/task?id={urllib.parse.quote(x['id'])}'><b>{e(x['id'])}</b></a></td><td><span class='pill {cls}'>{e(TASK_ST_LABEL.get(x['sk'], x['sk']))}</span></td>"
            f"<td>{e(x['assignee'] or '—')}</td><td class=hide-m>{e(x['creator'] or '—')}</td><td class=hide-m>{e(x['ch'])}</td>"
            f"<td class=hide-m>{rel(x['start'])}</td><td>{el}</td><td>{ratio}</td><td class=hide-m>{rel(x['updated'])}</td><td>{e(x['title'])}</td></tr>")


def tasks_page(r, db, q):
    p = task_params(q)
    now = time.time()
    with TASK_SLOTS:
        rows = tasks_data(r, db, p, now)
    total = len(rows)
    rows = rows[:TASK_ROW_CAP]
    def sel(name, label, options):
        opts = "".join(f"<option value='{e(v)}'{' selected' if p[name] == v else ''}>{e(t)}</option>" for v, t in options)
        return f"<label class=mut>{e(label)} <select name={name}>{opts}</select></label>"
    chans = sorted({"default" if "@" not in n else n.split("@", 1)[1] for n in (r.hgetall("bus:members") or {})})
    form = (f"<form id=tasksf class=filters method=get action=/tasks>"
            + sel("st", "Trạng thái", [(k, TASK_ST_LABEL[k]) for k in TASK_FILTERS["st"]])
            + sel("when", "Thời gian", [("all", "mọi lúc"), ("today", "hôm nay"), ("24h", "24 giờ"), ("7d", "7 ngày")])
            + sel("ch", "Kênh", [("", "mọi kênh")] + [(c, c) for c in chans])
            + f"<input type=text name=who value='{e(p['who'])}' placeholder='người nhận'><input type=text name=by value='{e(p['by'])}' placeholder='người giao'>"
            + f"<input type=search name=text value='{e(p['text'])}' placeholder='mã việc hoặc chữ trong tiêu đề'>"
            + f"<input type=hidden name=sort value='{e(p['sort'])}'><input type=hidden name=dir value='{e(p['dir'])}'><button>Lọc</button> <a href=/tasks>đặt lại</a></form>")
    def th(label, col, cls=""):
        nxt = "asc" if (p["sort"] == col and p["dir"] == "desc") else "desc"
        arrow = (" ▼" if p["dir"] == "desc" else " ▲") if p["sort"] == col else ""
        return f"<th{' class=' + cls if cls else ''}><a data-sort=1 href='{e(tasks_href(p, sort=col, dir=nxt))}'>{e(label)}{arrow}</a></th>"
    head = ("<tr><th>Mã" + th("Trạng thái", "status") + th("Người nhận", "assignee") + "<th class=hide-m>Người giao<th class=hide-m>Kênh"
            + th("Bắt đầu", "start", "hide-m") + th("Đã làm", "elapsed") + th("Ước · tỉ lệ", "ratio") + th("Cập nhật", "updated", "hide-m") + "<th>Tiêu đề</tr>")
    body = "".join(task_row_html(x, now) for x in rows) or "<tr><td colspan=10 class=mut>không có việc nào khớp bộ lọc</td></tr>"
    if total > len(rows):
        body += f"<tr><td colspan=10 class=mut>… còn {total - len(rows)} việc nữa — thu hẹp bộ lọc để xem (hiển thị tối đa {TASK_ROW_CAP})</td></tr>"
    return (f"<h2>Việc <small class=mut>{total} việc · lọc: {e(TASK_ST_LABEL[p['st']])} · sắp theo: {e(TASK_SORT_LABEL[p['sort']])} {'giảm' if p['dir'] == 'desc' else 'tăng'}</small></h2>"
            f"<p class=mut>Bấm tiêu đề cột để sắp xếp; mặc định việc đang mở, trễ nhất lên đầu. Bộ lọc nằm trên URL nên chia sẻ được.</p>{form}"
            f"<div id=tasks-wrap><div class=tbl><table><thead>{head}</thead><tbody>{body}</tbody></table></div></div>")


def task_page(r, db, tid):
    t = r.hgetall(f"bus:task:{tid}")
    now = time.time()
    with DB_LOCK:
        msgs = db.execute("SELECT id,frm,rcpt,type,ts,subj,body,stream FROM msg WHERE task=? ORDER BY ts, id", (tid,)).fetchall()
    seen, uniq = set(), []
    for m in msgs:
        k = (m[1], m[2], m[3], m[4], m[5], hashlib.sha256(m[6].encode("utf-8", "replace")).hexdigest())   # cùng tin ở nhiều hòm thư (room/CC): gộp theo nội dung đầy đủ; hai tin khác thân cùng giây không bị gộp
        if k not in seen:
            seen.add(k); uniq.append(m)
    if not t and not uniq:
        return "<h2>Không thấy việc</h2><p class=mut>Không có việc hoặc tin nào gắn mã này.</p>"
    first = {}
    for mid, frm, rcpt, typ, ts, subj, body, stream in uniq:
        first.setdefault(typ, (frm, rcpt, ts, subj, body))
    task_msg = first.get("TASK")
    done_msg = first.get("DONE")
    start = to_epoch(t.get("ack_at")) or to_epoch(t.get("assigned_at"))
    if start is None and first.get("ACK"):
        start = to_epoch(first["ACK"][2])
    if start is None and task_msg:
        start = to_epoch(task_msg[2])
    finished = t.get("status") == "done" or bool(done_msg)
    end = (to_epoch(done_msg[2]) if done_msg else to_epoch(t.get("updated"))) if finished else now
    est = find_estimate([first["ACK"][4] + " " + first["ACK"][3] if first.get("ACK") else "",
                         (task_msg[4] + " " + task_msg[3]) if task_msg else ""])
    cards = []
    if start is not None and end is not None:
        el = max(end - start, 0)
        cls = ""
        note = ""
        if est:
            ratio = el / est
            cls = " over2" if ratio >= 2 else " over15" if ratio >= 1.5 else ""
            note = f"<div class=mut>ước {dur(est)} · {ratio:.1f}×</div>"
        label = "Đã làm (xong)" if finished else "Đã làm tới giờ"
        cards.append(f"<div class='card{cls}'><div class=k>{label}</div><div class=v>{dur(el)}</div>{note}</div>")
    else:
        cards.append("<div class=card><div class=k>Đã làm</div><div class=v>—</div><div class=mut>chưa có mốc ACK/TASK</div></div>")
    stt = t.get("status", "?")
    cards.append(f"<div class=card><div class=k>Trạng thái</div><div class=v>{e(stt)}</div></div>")
    assignee = t.get("assignee") or (task_msg[1] if task_msg else "")
    giver = t.get("creator") or (task_msg[0] if task_msg else "")
    cards.append(f"<div class=card><div class=k>Người giao → nhận</div><div class=v style='font-size:15px'>{e(giver or '—')} → {e(assignee or '—')}</div></div>")
    cards.append(f"<div class=card><div class=k>Bắt đầu</div><div class=v style='font-size:15px'>{rel(start, now) if start else '—'}</div></div>")
    full = b64d(t.get("desc")) or t.get("desc", "")
    if task_msg and len(task_msg[4]) > len(full):
        full = task_msg[4]   # nội dung TASK gốc đầy đủ (mô tả bảng việc có thể ngắn hơn)
    ev = []
    for mid, frm, rcpt, typ, ts, subj, body, stream in uniq:
        shas = sorted(set(SHA_RE.findall(subj + " " + body)))
        link = f"/msg?s={urllib.parse.quote(stream)}&id={urllib.parse.quote(mid)}"
        ev.append(f"<div><b>{e(typ)}</b> {e(frm)} → {e(rcpt)} <span class=mut>· {rel(ts, now)}</span><br>{e(subj)}"
                  + (f"<br>SHA: {' '.join('<code>%s</code>' % e(x) for x in shas)}" if shas else "")
                  + (f"<details><summary>thân tin ({len(body)} ký tự)</summary><pre>{e(body)}</pre><a href='{link}'>mở trang riêng</a></details>" if body else "") + "</div>")
    raw = " · ".join(f"{e(k)}={e(v)}" for k, v in t.items() if k != "desc")   # mọi trường của hash việc (đã escape)
    return (f"<h2>{e(tid)}</h2><details><summary>trường kỹ thuật của việc</summary><p class=mut>{raw or '—'}</p></details><div class=cards>{''.join(cards)}</div><h3>Nội dung việc</h3><pre>{e(full) or '—'}</pre>"
            f"<h3>Dòng thời gian ({len(uniq)} tin)</h3><div class=tl>{''.join(ev) or '<span class=mut>chưa có tin gắn việc này (chỉ index tin trong hòm thư)</span>'}</div>")


def search_page(db, q):
    form = f"<form class=s method=get action=/search><input type=text name=q value='{e(q)}' placeholder='từ khoá, task, tên...' autofocus><button>Tìm</button></form>"
    if not q.strip():
        return "<h2>Tìm kiếm</h2>" + form
    # quote each token so user input cannot form FTS5 operators
    fts = " ".join('"' + tok.replace('"', '""') + '"' for tok in q.split())
    try:
        with DB_LOCK:
            rows = db.execute("SELECT m.stream,m.id,m.frm,m.rcpt,m.type,m.task,m.ts,m.subj,"
                              "snippet(msg_fts,1,'[[',']]',' … ',24) FROM msg_fts f JOIN msg m ON m.rowid=f.rowid "
                              "WHERE msg_fts MATCH ? ORDER BY m.ts DESC LIMIT 100", (fts,)).fetchall()
    except sqlite3.Error as ex:
        return "<h2>Tìm kiếm</h2>" + form + f"<p class=dead>lỗi truy vấn: {e(ex)}</p>"
    out = "".join(f"<tr><td>{e(ts)}</td><td>{e(typ)}</td><td>{e(frm)} → {e(rcpt)}</td><td>{e(task)}</td><td>{e(subj)}<br><span class=mut>{e(snip).replace('[[', '<mark>').replace(']]', '</mark>')}</span></td>"
                  f"<td><a href='/msg?s={urllib.parse.quote(stream)}&id={urllib.parse.quote(mid)}'>xem</a></td></tr>"
                  for stream, mid, frm, rcpt, typ, task, ts, subj, snip in rows)
    return f"<h2>Tìm kiếm</h2>{form}<p class=mut>{len(rows)} kết quả</p><div class=tbl><table><tr><th>Lúc<th>Loại<th>Từ → Đến<th>Task<th>Nội dung<th></tr>{out}</table></div>"


def msg_page(db, stream, mid):
    with DB_LOCK:
        row = db.execute("SELECT frm,rcpt,type,task,ts,subj,body FROM msg WHERE stream=? AND id=?", (stream, mid)).fetchone()
    if not row:
        return "<p>không thấy tin</p>"
    frm, rcpt, typ, task, ts, subj, body = row
    return (f"<h2>{e(typ)}: {e(subj)}</h2><p class=mut>{e(frm)} → {e(rcpt)} · {e(ts)} · task {e(task)} · id {e(mid)}</p>"
            f"<pre>{e(body)}</pre><p class=mut>[hết tin: {len(body)} ký tự]</p>")


def notify_manager(item):
    """Báo manager qua bus (INFO) khi sếp trả lời; chạy nền, lỗi chỉ log chung (không in mật khẩu/env)."""
    to = os.environ.get("CSB_LEDGER_NOTIFY", "manager")
    binp = os.environ.get("CSB_BIN") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "claude-session-bus")
    subj = f"[INFO] Sổ việc: sếp vừa trả lời {item['id']}: {str(item.get('title', ''))[:80]}".replace("\n", " ")
    body = f"id={item['id']} v{item['version']}. Xem: claude-session-bus ledger answers (sau khi xử lý: ledger handled {item['id']})."

    def run():
        try:
            res = subprocess.run([binp, "send", "-t", "INFO", "-k", "LEDGER", "--exact", to, "boss-web", subj],
                           input=body.encode(), timeout=30, capture_output=True,
                           env={**os.environ, "BUS_ENV": ENV_FILE, "CSB_SEND_QUIET": "1", "CSB_IN_CLAUDE": "0"})
            if res.returncode:
                sys.stderr.write(f"notify rc={res.returncode}: {res.stderr.decode('utf-8', 'replace')[:200]}\n")
        except Exception as ex:
            sys.stderr.write(f"notify lỗi: {type(ex).__name__}\n")
    threading.Thread(target=run, daemon=True).start()


_BADGE = {"at": 0.0, "n": 0}
BADGE_TTL = 5.0


def boss_badge():
    """Số câu chờ sếp, cache BADGE_TTL giây để mỗi request không mở SQLite; lỗi sổ không làm hỏng trang."""
    now = time.time()
    if now - _BADGE["at"] < BADGE_TTL:
        return _BADGE["n"]
    try:
        db = ledger.connect()
        try:
            _BADGE["n"] = len(ledger.list_items(db, "boss"))
        finally:
            db.close()
    except Exception as ex:
        sys.stderr.write(f"badge {type(ex).__name__}\n")
        _BADGE["n"] = 0
    _BADGE["at"] = now
    return _BADGE["n"]


class App(http.server.BaseHTTPRequestHandler):
    server_version = "csbweb"
    r = None; db = None; secret = secrets.token_bytes(32); password = ""
    secure_cookie = False
    fails = []          # thời điểm các lần đăng nhập sai gần đây (toàn cục, không theo IP: máy nghe chỉ localhost/tailnet)
    fails_lock = threading.Lock()

    def log_message(self, *a):  # keep request lines (no cookies/query secrets are logged)
        sys.stderr.write("%s %s\n" % (self.command, self.path.split("?")[0]))

    def _sig(self, exp):
        return hmac.new(self.secret, str(exp).encode(), hashlib.sha256).hexdigest()

    def _csrf(self):
        m = re.search(r"csb=(\d+)\.([0-9a-f]{64})", self.headers.get("Cookie", ""))
        return hmac.new(self.secret, b"csrf:" + (m.group(2).encode() if m else b""), hashlib.sha256).hexdigest()

    def _same_origin(self):
        host = self.headers.get("Host", "")
        for h in ("Origin", "Referer"):
            v = self.headers.get(h)
            if v:
                return urllib.parse.urlparse(v).netloc == host
        return True   # không có cả hai: dựa vào SameSite=Strict + token

    def _authed(self):
        ck = self.headers.get("Cookie", "")
        m = re.search(r"csb=(\d+)\.([0-9a-f]{64})", ck)
        return bool(m and int(m.group(1)) > time.time() and hmac.compare_digest(m.group(2), self._sig(m.group(1))))

    def _send(self, code, body, ctype="text/html; charset=utf-8", extra=()):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _redirect(self, to, extra=()):
        self.send_response(303); self.send_header("Location", to)
        for k, v in extra:
            self.send_header(k, v)
        self.send_header("Content-Length", "0"); self.end_headers()

    def _login_form(self, msg=""):
        return page("Đăng nhập", f"<h2>Đăng nhập</h2><p class=dead>{e(msg)}</p><form method=post action=/login>"
                    "<input type=password name=p placeholder='mật khẩu' autofocus><button>Vào</button></form>", show_quota=False)

    def do_POST(self):
        if self.path == "/ledger/answer":
            return self._ledger_answer()
        if self.path in ("/asks/new", "/asks/followup", "/asks/close"):
            return self._asks_post(self.path)
        if self.path != "/login":
            return self._send(404, b"not found", "text/plain")
        try:
            n = max(0, min(int(self.headers.get("Content-Length") or 0), 4096))
        except ValueError:
            n = 0
        with App.fails_lock:   # khoá luỹ tiến toàn cục: ≥5 lần sai trong 5 phút ⇒ 429 trong 30·2^(k-5) giây (tối đa 15 phút)
            now = time.time()
            App.fails[:] = [t for t in App.fails if now - t < 300]
            if len(App.fails) >= 5:
                wait = min(30 * 2 ** (len(App.fails) - 5), 900) - (now - App.fails[-1])
                if wait > 0:
                    return self._send(429, self._login_form(f"quá nhiều lần sai, thử lại sau {int(wait) + 1}s"), extra=[("Retry-After", str(int(wait) + 1))])
        form = urllib.parse.parse_qs(self.rfile.read(n).decode("utf-8", "replace"))
        given = (form.get("p") or [""])[0]
        if hmac.compare_digest(hashlib.sha256(given.encode()).digest(), hashlib.sha256(self.password.encode()).digest()):
            exp = int(time.time()) + SESSION_TTL
            return self._redirect("/team", [("Set-Cookie", f"csb={exp}.{self._sig(exp)}; HttpOnly; SameSite=Strict; Path=/; Max-Age={SESSION_TTL}" + ("; Secure" if App.secure_cookie else ""))])
        with App.fails_lock:
            App.fails.append(time.time())
        time.sleep(1)
        self._send(401, self._login_form("sai mật khẩu"))

    def _asks_post(self, path):
        if not self._authed():
            return self._redirect("/login")
        try:
            n = max(0, min(int(self.headers.get("Content-Length") or 0), 16384))
        except ValueError:
            n = 0
        form = urllib.parse.parse_qs(self.rfile.read(n).decode("utf-8", "replace"))
        token = (form.get("csrf") or [""])[0]
        if not self._same_origin() or not hmac.compare_digest(token, self._csrf()):
            return self._send(403, page("Từ chối", "<p class=dead>Yêu cầu bị từ chối (CSRF/nguồn gốc).</p>"))
        db_led = ledger.connect()
        text = (form.get("question") or [""])[0]
        try:
            if path == "/asks/new":
                owner = (form.get("owner") or [""])[0].strip()
                choices = roster_choices(self.r)
                if not owner:
                    raise ValueError("chọn người được hỏi (hỏi ai thì người ấy trả lời)")
                if owner not in {c["name"] for c in choices}:
                    raise ValueError("người được hỏi không có trong roster bus")
                ask_id = ledger.ask_new(db_led, text, "web", owner)
                notify_bus("QUESTION", f"[QUESTION] Sếp hỏi {ask_id} (qua web)", f"id={ask_id}. Câu hỏi giao cho {owner}: chỉ {owner} trả lời. "
                           f"Trả lời: claude-session-bus ask answer {ask_id} --file -", to=owner)
                return self._redirect(f"/asks/{ask_id}")
            ask_id = (form.get("id") or [""])[0]
            if path == "/asks/followup":
                cur = ledger.ask_followup(db_led, ask_id, text)
                notify_bus("QUESTION", f"[QUESTION] Sếp hỏi tiếp {ask_id}", f"id={ask_id}. Trả lời: claude-session-bus ask answer {ask_id} --file -",
                           to=cur["owner"] if cur else None)
            else:
                ledger.ask_mark(db_led, ask_id, "closed")
        except KeyError:
            return self._send(404, page("Không thấy", "<p>không có câu này</p>"))
        except ValueError as ex:
            return self._send(400, page("Lỗi", f"<p class=dead>{e(ex)}</p>"))
        self._redirect(f"/asks/{urllib.parse.quote(ask_id)}")

    def _ledger_answer(self):
        if not self._authed():
            return self._redirect("/login")
        try:
            n = max(0, min(int(self.headers.get("Content-Length") or 0), 16384))
        except ValueError:
            n = 0
        form = urllib.parse.parse_qs(self.rfile.read(n).decode("utf-8", "replace"))
        token = (form.get("csrf") or [""])[0]
        if not self._same_origin() or not hmac.compare_digest(token, self._csrf()):
            return self._send(403, page("Từ chối", "<p class=dead>Yêu cầu bị từ chối (CSRF/nguồn gốc).</p>"))
        item_id = (form.get("id") or [""])[0]
        led_db = ledger.connect()   # mỗi request một kết nối (SQLite không dùng chéo luồng)
        try:
            item = ledger.answer(led_db, item_id, (form.get("answer") or [""])[0])
        except KeyError:
            return self._send(404, page("Không thấy", "<p>không có mục này</p>"))
        except ValueError as ex:
            return self._send(400, page("Lỗi", f"<p class=dead>{e(ex)}</p>"))
        notify_manager(item)
        self._redirect(f"/ledger?ok={urllib.parse.quote(item_id)}#{urllib.parse.quote(item_id)}")

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        if u.path == "/logout":
            App.secret = secrets.token_bytes(32)   # đăng xuất = thu hồi mọi phiên (cookie không trạng thái nên đổi khoá ký)
            return self._redirect("/login", [("Set-Cookie", "csb=; Max-Age=0; Path=/")])
        if u.path == "/login":
            return self._send(200, self._login_form())
        if u.path == "/healthz":
            return self._send(200, b"ok", "text/plain")
        if not self._authed():
            return self._redirect("/login")
        try:
            if u.path == "/static/app.js":
                return self._send(200, APP_JS.encode(), "application/javascript; charset=utf-8")
            if u.path == "/team.json":
                d = team_data(self.r, self.db, (q.get("ch") or ["all"])[0][:40], (q.get("all") or [""])[0] == "1")
                d["title"] = team_title(d["late"], boss_badge())
                return self._send(200, json.dumps(d, ensure_ascii=True).encode(), "application/json")
            refresh, late, script = False, 0, False
            if u.path in ("/", "/team"):
                (body, late), act = team_page(self.r, self.db, (q.get("ch") or ["all"])[0][:40], (q.get("all") or [""])[0] == "1", self._csrf()), "/team"
                refresh = True
            elif u.path == "/tasks":
                body, act = tasks_page(self.r, self.db, q), "/tasks"; script = True
            elif u.path == "/task":
                body, act = task_page(self.r, self.db, (q.get("id") or [""])[0][:80]), "/tasks"
            elif u.path.startswith("/task/"):
                body, act = task_page(self.r, self.db, urllib.parse.unquote(u.path[6:])), "/tasks"
            elif u.path == "/log":
                body, act = log_page(self.r, (q.get("actor") or [""])[0][:60], (q.get("event") or [""])[0][:40]), "/log"
            elif u.path == "/ledger":
                body, act = ledger_page(ledger.connect(), self._csrf(), (q.get("ok") or [""])[0][:40], (q.get("ch") or [""])[0][:80]), "/ledger"
            elif u.path == "/scores":
                body, act = scores_page(self.r, self.db), "/scores"
            elif u.path.startswith("/worker/"):
                body, act = worker_page(self.r, self.db, urllib.parse.unquote(u.path[len("/worker/"):])[:80]), "/scores"
            elif u.path == "/asks":
                body, act = asks_list_page(ledger.connect(), self._csrf(), (q.get("ok") or [""])[0][:40], roster_choices(self.r),
                                           (q.get("to") or [""])[0][:80], (q.get("ch") or [""])[0][:80]), "/asks"
            elif u.path.startswith("/asks/"):
                ask_id = urllib.parse.unquote(u.path[len("/asks/"):])
                led = ledger.connect()
                x = ledger.ask_get(led, ask_id)
                if x is None:
                    return self._send(404, page("Không thấy", "<p>không có câu này</p>"))
                if x["status"] == "answered":
                    x = ledger.ask_mark(led, ask_id, "seen")   # sếp mở mục ⇒ seen
                body, act = ask_detail_page(x, self._csrf(), owner_state(roster_choices(self.r), x["owner"])), "/asks"
            elif u.path == "/quota":
                body, act = quota_page(), "/quota"
            elif u.path == "/search":
                body, act = search_page(self.db, (q.get("q") or [""])[0]), "/search"
            elif u.path == "/msg":
                body, act = msg_page(self.db, (q.get("s") or [""])[0], (q.get("id") or [""])[0]), "/search"
            else:
                return self._send(404, page("404", "<p>không có trang này</p>"))
            badge = boss_badge()
            self._send(200, page(team_title(late, badge) if refresh else (f"({badge}) bus" if badge else "bus"), body, act, badge, refresh, script or refresh))
        except Exception as ex:  # log full error server-side; client sees a generic message (no Redis details)
            sys.stderr.write(f"error {type(ex).__name__}: {ex}\n")
            self._send(500, page("lỗi", "<p class=dead>lỗi máy chủ — xem log csbweb</p>"))


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1"); ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--cert", help="PEM chứng chỉ (bật HTTPS + cờ Secure cho cookie)"); ap.add_argument("--key", help="PEM khoá riêng")
    ap.add_argument("--prune", action="store_true", help="xoá tin cũ/vượt trần dung lượng khỏi chỉ mục rồi thoát")
    ap.add_argument("--sync-only", action="store_true", help="export Redis streams to SQLite then exit")
    a = ap.parse_args()
    env = load_env(ENV_FILE)
    host, port = env.get("BUS_HOST", "127.0.0.1"), env.get("BUS_PORT", "6390")
    # Web dùng user ACL riêng chỉ-đọc nếu có (khuyến nghị 'web-ro'); mặc định rơi về tài khoản của đội để tương thích.
    r = Redis(host, port, os.environ.get("CSB_WEB_REDIS_PASS") or env.get("BUS_PASS", ""),
              os.environ.get("CSB_WEB_REDIS_USER", ""))
    db = db_open()
    if a.prune:
        print("đã xoá", prune_index(db), "tin; còn", round(db_size_mb(), 1), "MB"); return
    if a.sync_only:
        print("đã thêm", sync_index(r, db), "tin"); return
    pw = os.environ.get("CSB_WEB_PASSWORD", "")
    if not pw:
        if not os.path.exists(PASS_FILE):
            os.makedirs(os.path.dirname(PASS_FILE), exist_ok=True)
            fd = os.open(PASS_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as fh:
                fh.write(secrets.token_urlsafe(18) + "\n")
            print(f"đã tạo mật khẩu web ở {PASS_FILE} (0600)", file=sys.stderr)
        pw = open(PASS_FILE, encoding="utf-8").read().strip()
    App.r, App.db, App.password = r, db, pw
    ledger.connect().close()   # tạo thư mục/file sổ với quyền đúng ngay khi khởi động
    if a.host not in ("127.0.0.1", "localhost", "::1") and not os.environ.get("CSB_WEB_ALLOW_REMOTE"):
        sys.exit("từ chối bind ngoài localhost; Tailscale: đặt CSB_WEB_ALLOW_REMOTE=1 và --host <IP tailscale>")
    try:
        sync_index(r, db)   # nạp lần đầu đồng bộ để trang không trống ngay sau khi khởi động
    except Exception as ex:
        sys.stderr.write(f"sync_index lần đầu lỗi: {type(ex).__name__}\n")
    threading.Thread(target=index_loop, args=(r, db), daemon=True).start()
    srv = http.server.ThreadingHTTPServer((a.host, a.port), App)
    if a.cert and a.key:
        import ssl
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.load_cert_chain(a.cert, a.key)
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True); App.secure_cookie = True
    elif a.host not in ("127.0.0.1", "localhost", "::1"):
        print("CẢNH BÁO: bind ngoài localhost bằng HTTP thường — mật khẩu/cookie không có TLS đầu-cuối; chỉ dùng trong tailnet tin cậy hoặc thêm --cert/--key", file=sys.stderr)
    print(f"csbweb http://{a.host}:{a.port} (chỉ đọc)", file=sys.stderr)
    srv.serve_forever()


if __name__ == "__main__":
    main()
