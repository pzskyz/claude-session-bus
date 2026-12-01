#!/usr/bin/env python3
"""Đếm việc của worker theo cửa sổ (BUS-WEB-WORKER-SCORE, bước 2: bảng đếm — chưa có điểm tổng).

Chỉ đọc bảng msg của chỉ mục web (SQLite). Không ghi gì. Chỉ thư viện chuẩn.
Cách đếm (theo spec + chu-chu duyệt):
  nhan   : số TASK đầu tiên gửi cho worker trong cửa sổ (mỗi mã việc một lần)
  acked  : việc có ACK của worker trong 120 phút sau TASK (ngoài 120 phút coi như worker lúc offline — xấp xỉ, ghi rõ)
  xong   : việc có DONE (từ worker hoặc manager) HOẶC có REVIEW ĐẠT gửi cho worker
  gop    : DONE của manager có 'gộp' trong tiêu đề
  thu_hoi: INFO 'THU HỒI'/'HUỶ' gắn đúng mã việc của worker
Phân loại verdict dùng chung với luật đóng việc: 'KHÔNG ĐẠT' trước, rồi 'CÓ ĐIỀU KIỆN', rồi 'ĐẠT'.
"""
import re, sqlite3, statistics, sys, threading, time
from collections import defaultdict
from datetime import datetime

STATUS_MAX_GAP_SEC = 15 * 60  # STATUS mỗi ≤15 phút khi busy (spec mục 3)
NOTE_LIMIT = 15               # tổng điều chỉnh manager mỗi cửa sổ: ±15 (spec mục 4)
ACK_OFFLINE_MIN = 120  # ACK trễ hơn ngưỡng này không tính vào trễ ACK (xấp xỉ luật 'worker offline')
RECALL_RE = re.compile(r"THU\s*HỒI|HUỶ|HUY\b", re.I)
GOP_RE = re.compile(r"gộp", re.I)


EST_RE = re.compile(r"ước\s*~?\s*(\d+(?:[.,]\d+)?)\s*(giờ|gio|h|phút|phut|p)\b", re.I)
NUDGE_RE = re.compile(r"NHẮC|chưa\s*ACK|THU\s*HỒI", re.I)
WEIGHTS = {"chat_luong": 35, "dung_han": 25, "ky_luat": 20, "san_luong": 20}


def estimate_minutes(text):
    """Ước trong thân TASK: 'Ước 20p', 'ước ~4 giờ', 'ước 15 phút'. Không có ⇒ None (thành phần đúng hạn bị bỏ)."""
    m = EST_RE.search(text or "")
    if not m:
        return None
    n = float(m.group(1).replace(",", "."))
    unit = m.group(2).lower()
    minutes = n * 60 if unit.startswith("g") or unit == "h" else n
    return minutes if minutes > 0 else None  # ước 0 là ước vô nghĩa: coi như không có ước (tránh chia cho 0)


def ontime_factor(actual_min, est_min):
    """Đúng hạn: thực/ước ≤1 ⇒ 1; ≤1,5 ⇒ 0,6; ≤2 ⇒ 0,3; còn lại ⇒ 0 (spec mục 3)."""
    if est_min is None or est_min <= 0:
        return None
    ratio = actual_min / est_min
    if ratio <= 1:
        return 1.0
    if ratio <= 1.5:
        return 0.6
    if ratio <= 2:
        return 0.3
    return 0.0


def verdict(subj):
    h = subj or ""
    if re.search(r"KHÔNG\s*ĐẠT", h, re.I):
        return 0.0
    if re.search(r"CÓ\s*ĐIỀU\s*KIỆN", h, re.I):
        return 0.6
    if re.search(r"\bĐẠT\b", h):
        return 1.0
    return None


def epoch(ts):
    try:
        return datetime.fromisoformat(ts).timestamp()
    except (TypeError, ValueError):
        return None


def load(db_path, now=None):
    """Đọc msg từ tệp bằng kết nối riêng, chỉ đọc (WAL cho phép đọc song song với máy chủ ghi)."""
    c = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=30)
    try:
        return load_conn(c)
    finally:
        c.close()


def load_conn(db):
    """Đọc msg từ kết nối có sẵn (trang web dùng chung kết nối chỉ mục)."""
    out = []
    for r in db.execute("SELECT id, frm, rcpt, type, task, ts, subj, body FROM msg"):
        t = epoch(r[5])
        if t is not None:
            out.append((r[0], r[1] or "", r[2] or "", r[3] or "", r[4] or "", t, r[6] or "", r[7] or ""))
    return out


def count(rows, now, window_sec, roles=None):
    """Trả dict worker → số liệu. Tách thuần để test được với dữ liệu giả.
    roles: {tên: vai} (từ roster). None hoặc {} ⇒ không lọc; có dữ liệu ⇒ chỉ tính vai 'worker'.
    Tra cứu qua chỉ mục (loại, mã việc) để không quét toàn bộ tin cho từng việc (quadratic)."""
    cut = now - window_sec
    rows = [r for r in rows if r[5] >= cut]
    by = defaultdict(list)
    for r in rows:
        by[(r[3], r[4])].append(r)
    # việc được giao: TASK đầu tiên tới một worker, theo mã việc
    assigned = {}
    for r in sorted((r for r in rows if r[3] == "TASK" and r[4] and r[2]), key=lambda x: x[5]):
        assigned.setdefault(r[4], (r[2], r[5], r[7]))
    workers = {}
    for task, (w, t0, body) in assigned.items():
        if roles and roles.get(w) != "worker":
            continue
        s = workers.setdefault(w, {"nhan": 0, "acked": 0, "ack_min": [], "ack3": 0, "est": [], "real": [], "nudges": 0,
                                   "xong": 0, "gop": 0, "thu_hoi": 0, "verdicts": [], "tasks": [], "status_ok": []})
        s["nhan"] += 1
        s["tasks"].append(task)
        est = estimate_minutes(body)
        acks_all = [r[5] for r in by[("ACK", task)] if r[1] == w and r[5] >= t0]
        ack0 = min(acks_all, default=None)
        if ack0 is not None:
            done_or_rr = [r[5] for r in by[("DONE", task)] + by[("REVIEW-REQ", task)] if r[1] == w]
            stop = min((t for t in done_or_rr if t >= ack0), default=now)
            pts = sorted([ack0] + [r[5] for r in by[("STATUS", task)] if r[1] == w and ack0 <= r[5] <= stop] + [stop])
            gaps = [b - a for a, b in zip(pts, pts[1:])]
            s["status_ok"].append(max(gaps) <= STATUS_MAX_GAP_SEC)
        if est is not None:
            s["est"].append((task, est))
        # thời gian thật: ACK → DONE/REVIEW-REQ đầu tiên của worker cho việc này (chu-chu duyệt)
        if ack0 is not None:
            end = min((t for t in done_or_rr if t >= ack0), default=None)
            if end is not None:
                s["real"].append((task, (end - ack0) / 60))
        if acks_all:
            s["acked"] += 1
            d = (ack0 - t0) / 60
            if d <= 3:
                s["ack3"] += 1
            if d <= ACK_OFFLINE_MIN:
                s["ack_min"].append(d)
        dones = [r for r in by[("DONE", task)] if r[5] >= t0]
        revs = [r for r in by[("REVIEW", task)] if r[2] == w and r[5] >= t0 and verdict(r[6]) is not None]
        if dones or any(verdict(r[6]) == 1.0 for r in revs):
            s["xong"] += 1
        if any(GOP_RE.search(r[6]) for r in dones if r[1] != w):
            s["gop"] += 1
        if any(RECALL_RE.search(r[6]) for r in by[("INFO", task)]):
            s["thu_hoi"] += 1
        if revs:
            s["verdicts"].append(verdict(revs[0][6]))
    for w, s in workers.items():
        s["nudges"] = sum(1 for r in rows if r[2] == w and r[3] in ("INFO", "ALERT") and r[1] != w and NUDGE_RE.search((r[6] or "") + " " + (r[7] or "")))
    return workers


def score(s, median_xong, adjust=0):
    """Điểm 0–100 + thành phần. Thiếu dữ liệu thì bỏ thành phần đó và chia lại trọng số (ghi trong 'thiếu')."""
    parts, missing = {}, []
    v = s["verdicts"]
    parts["chat_luong"] = sum(v) / len(v) if v else None
    if s["est"] and s["real"]:
        real = dict(s["real"])
        f = [x for x in (ontime_factor(real[k], e) for k, e in s["est"] if k in real) if x is not None]
        parts["dung_han"] = sum(f) / len(f) if f else None
    else:
        parts["dung_han"] = None
    if s["nhan"]:
        comps = [s["ack3"] / s["nhan"]]
        if s.get("status_ok"):
            comps.append(sum(s["status_ok"]) / len(s["status_ok"]))
        parts["ky_luat"] = max(0.0, sum(comps) / len(comps) - min(0.5, 0.05 * s["nudges"]))
    else:
        parts["ky_luat"] = None
    if median_xong and s["xong"] is not None:
        parts["san_luong"] = min(1.0, 0.5 * s["xong"] / median_xong)
    else:
        parts["san_luong"] = None
    have = {k: x for k, x in parts.items() if x is not None}
    for k in WEIGHTS:
        if k not in have:
            missing.append(k)
    wsum = sum(WEIGHTS[k] for k in have)
    total = round(100 * sum(WEIGHTS[k] * x for k, x in have.items()) / wsum) if wsum else None
    if total is not None:
        total = max(0, min(100, total + adjust))
    grade = None if total is None else ("A" if total >= 85 else "B" if total >= 70 else "C" if total >= 55 else "D")
    return total, grade, parts, missing


NOTE_DB_DEFAULT = "~/.local/share/claude-session-bus/score-notes.sqlite"


def note_db_path(path=None):
    import os
    return os.path.expanduser(path or os.environ.get("CSB_SCORE_DB") or NOTE_DB_DEFAULT)


def _note_conn(path):
    c = sqlite3.connect(path, timeout=30)
    c.execute("CREATE TABLE IF NOT EXISTS score_note (id INTEGER PRIMARY KEY, worker TEXT NOT NULL, delta INTEGER NOT NULL, "
              "reason TEXT NOT NULL, by_name TEXT NOT NULL, at REAL NOT NULL)")
    return c


def note_add(path, worker, delta, reason, by_name, now, days=7):
    """Ghi điều chỉnh. Từ chối nếu tổng trong cửa sổ vượt ±15. Trả id hoặc ném ValueError."""
    if not reason.strip():
        raise ValueError("thiếu lý do")
    if delta == 0 or abs(delta) > NOTE_LIMIT:
        raise ValueError("điều chỉnh phải khác 0 và trong ±15")
    c = _note_conn(path)
    c.isolation_level = None  # tự quản transaction: BEGIN IMMEDIATE giữ khoá ghi suốt SUM + INSERT
    try:
        c.execute("BEGIN IMMEDIATE")
        try:
            cur = c.execute("SELECT COALESCE(SUM(delta),0) FROM score_note WHERE worker=? AND at>=?", (worker, now - days * 86400)).fetchone()[0]
            if abs(cur + delta) > NOTE_LIMIT:
                raise ValueError(f"vượt giới hạn ±{NOTE_LIMIT} trong {days} ngày (hiện {cur:+d})")
            cur = c.execute("INSERT INTO score_note(worker, delta, reason, by_name, at) VALUES (?,?,?,?,?)",
                            (worker, delta, reason.strip(), by_name, now))
            c.execute("COMMIT")
        except BaseException:
            c.execute("ROLLBACK")
            raise
        return cur.lastrowid
    finally:
        c.close()


def note_list(path, worker, now, days=7):
    """Điều chỉnh gần đây của worker: (tổng, [(delta, reason, by, at)])."""
    import os
    if not os.path.exists(path):
        return 0, []
    c = _note_conn(path)
    try:
        rows = c.execute("SELECT delta, reason, by_name, at FROM score_note WHERE worker=? AND at>=? ORDER BY at DESC", (worker, now - days * 86400)).fetchall()
    finally:
        c.close()
    return sum(r[0] for r in rows), rows


_CACHE = {"t": 0.0, "key": None, "val": None}
_CACHE_LOCK = threading.Lock()  # một luồng tính, các luồng khác chờ rồi dùng kết quả (không tính chồng)


def cached_scores(db_path, roles, days=7, ttl=60, notes_path=None):
    """Điểm cả đội, tính lại tối đa mỗi `ttl` giây (spec: không tính lại mỗi lần /team.json).
    db_path: đường dẫn chỉ mục; đọc bằng kết nối riêng, không dùng chung kết nối của máy chủ (không cần DB_LOCK)."""
    key = (days, tuple(sorted((roles or {}).items())))
    with _CACHE_LOCK:
        now = time.time()
        if _CACHE["key"] == key and now - _CACHE["t"] <= ttl:
            return _CACHE["val"]
        rows = load(db_path)
        ws = count(rows, now, days * 86400, roles)
        med = statistics.median([st["xong"] for st in ws.values()]) if ws else 0
        npath = note_db_path(notes_path)
        out = {}
        for w, st in ws.items():
            adj, _ = note_list(npath, w, now, days)
            adj = max(-NOTE_LIMIT, min(NOTE_LIMIT, adj))
            out[w] = (score(st, med, adj), st)
        _CACHE.update(t=now, key=key, val=out)
        return out


def table(workers):
    """Bảng đếm + điểm. Median sản lượng tính trên các worker trong bảng."""
    med = statistics.median([s["xong"] for s in workers.values()]) if workers else 0
    lines = ["worker | nhận | ACK | ACK% | ACK≤3p | trễ ACK trung vị (p) | xong | gộp | thu hồi | bị nhắc | điểm | hạng | thiếu"]
    for w, s in sorted(workers.items(), key=lambda kv: -kv[1]["nhan"]):
        pct = round(100 * s["acked"] / s["nhan"]) if s["nhan"] else 0
        med_ack = round(statistics.median(s["ack_min"]), 1) if s["ack_min"] else "—"
        total, grade, _parts, missing = score(s, med)
        lines.append(f"{w} | {s['nhan']} | {s['acked']} | {pct} | {s['ack3']} | {med_ack} | {s['xong']} | {s['gop']} | "
                     f"{s['thu_hoi']} | {s['nudges']} | {total if total is not None else '—'} | {grade or '—'} | {','.join(missing) or '-'}")
    return "\n".join(lines)


def roles_from_web(base="http://127.0.0.1:28950"):
    """Vai từ /team.json (đăng nhập bằng mật khẩu web đọc từ file, không in ra). Lỗi ⇒ None (bảng không lọc vai)."""
    try:
        import http.cookiejar, json, os, urllib.request
        cj = http.cookiejar.CookieJar()
        op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
        pw = open(os.path.expanduser("~/.config/claude-session-bus/web.pass"), encoding="utf-8").read().strip()
        op.open(urllib.request.Request(base + "/login", data=("p=" + pw).encode()), timeout=10)
        data = json.load(op.open(base + "/team.json?ch=all&all=1", timeout=10))
        return {r["name"]: r["role"] for r in data["rows"]}
    except Exception:
        return None


def _main_note(argv):
    """score.py note NAME +N|-N "lý do" — người ghi lấy từ CSB_SCORE_BY (CLI đã kiểm vai manager)."""
    import os
    if len(argv) != 3:
        print('usage: score note NAME +N|-N "lý do"', file=sys.stderr)
        return 2
    name, delta_s, reason = argv
    try:
        delta = int(delta_s)
    except ValueError:
        print("điều chỉnh phải là số nguyên ±N", file=sys.stderr)
        return 2
    by = os.environ.get("CSB_SCORE_BY") or "?"
    try:
        nid = note_add(note_db_path(), name, delta, reason, by, time.time())
    except ValueError as e:
        print(f"score note từ chối: {e}", file=sys.stderr)
        return 3
    print(f"ghi điều chỉnh #{nid}: {name} {delta:+d} bởi {by}")
    return 0


if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "note":
    sys.exit(_main_note(sys.argv[2:]))

if __name__ == "__main__":
    db = sys.argv[1]
    days = float(sys.argv[2]) if len(sys.argv) > 2 else 7
    ws = count(load(db), time.time(), days * 86400, roles_from_web())
    print(table(ws))
    if len(sys.argv) > 3:
        print(sorted(ws.get(sys.argv[3], {}).get("tasks", [])))
