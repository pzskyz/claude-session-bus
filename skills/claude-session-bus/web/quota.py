"""quota — quota tuần của tài khoản Claude trên máy này, đọc từ nhật ký statusline (chỉ đọc PHẦN ĐUÔI, có cache).

Nguồn: ~/.claude/quota/history.log (ghi đè bằng env CSB_WEB_QUOTA_LOG), mỗi dòng dạng
    2026-11-21T19:31:54+07:00 tuần 9% · 5h None%
Dòng 'tuần None%' hoặc sai dạng bị bỏ. Reset tuần = số giảm HƠN RESET_DROP điểm so với dòng hợp lệ trước đó.
Không gọi Redis, không subprocess; file thiếu/hỏng ⇒ None (trang hiện "—"), lỗi không lọt ra ngoài cache.
"""
import datetime
import os
import re
import threading
import time

DEFAULT_LOG = "~/.claude/quota/history.log"
NAV_TAIL_BYTES = 64 * 1024            # mục trên thanh điều hướng: chỉ cần số mới nhất
NAV_TAIL_MAX = 1024 * 1024            # 64 KB toàn 'None%' (hiếm) ⇒ thử một lần với 1 MB rồi thôi
PAGE_TAIL_MAX = 16 * 1024 * 1024      # trang /quota: trần đọc. Đo 21/11: 6 MB cuối chỉ phủ ~9,3 ngày (dòng dày lên),
                                      # nên điểm bắt đầu tìm bằng chia đôi theo giờ, chỉ đọc cửa sổ 14 ngày + 1 ngày trước.
BISECT_STOP = 64 * 1024               # chia đôi dừng khi khoảng còn ≤ ngần này byte
NAV_TTL = 60.0
PAGE_TTL = 300.0
RESET_DROP = 20                       # giảm hơn ngần này điểm so với dòng trước ⇒ reset tuần
WEEK = datetime.timedelta(days=7)
LINE_RE = re.compile(r"^(\S+) tuần (\d{1,3})% ")
TS_RE = re.compile(rb"^(\d{4}-\d\d-\d\dT\S+) ")


def log_path():
    return os.path.expanduser(os.environ.get("CSB_WEB_QUOTA_LOG") or DEFAULT_LOG)


def _ts(s):
    """ISO-8601 → datetime giờ máy có múi (chuỗi không múi coi như giờ máy); hỏng ⇒ None."""
    try:
        return datetime.datetime.fromisoformat(s).astimezone()
    except ValueError:
        return None


def parse_lines(lines):
    """[(datetime giờ máy có múi, phần trăm)] theo thứ tự; bỏ dòng None%/sai dạng/giờ hỏng. lines: các dòng str.

    Nén: chuỗi dòng liên tiếp cùng số và cùng ngày chỉ giữ dòng ĐẦU và dòng CUỐI (statusline ghi lặp cùng một số hàng
    nghìn lần/ngày). Vẫn đúng: số mới nhất và giờ của nó, số cuối mỗi ngày, hai dòng liền nhau quanh mỗi lần giảm."""
    pts = []
    for raw in lines:
        m = LINE_RE.match(raw)
        if not m:
            continue
        dt = _ts(m.group(1))
        if dt is None:
            continue
        v = int(m.group(2))
        if (len(pts) >= 2 and pts[-1][1] == v == pts[-2][1]
                and pts[-1][0].date() == dt.date() == pts[-2][0].date()):
            pts[-1] = (dt, v)
        else:
            pts.append((dt, v))
    return pts


def read_from(path, start):
    """Đọc từ byte start tới cuối file theo từng dòng (không nạp cả khối); start > 0 ⇒ bỏ dòng đầu bị cắt dở."""
    with open(path, "rb") as fh:
        fh.seek(start)
        if start > 0:
            fh.readline()
        return parse_lines(raw.decode("utf-8", "replace") for raw in fh)


def read_tail(path, max_bytes):
    """Đọc tối đa max_bytes CUỐI file bằng seek (không đọc cả file). Lỗi I/O ném OSError."""
    return read_from(path, max(0, os.path.getsize(path) - max_bytes))


def _time_at(fh, off):
    """Giờ của dòng đầy đủ đầu tiên sau byte off (xét tối đa 50 dòng); không có ⇒ None."""
    fh.seek(off)
    if off:
        fh.readline()
    for _ in range(50):
        line = fh.readline()
        if not line:
            return None
        m = TS_RE.match(line)
        if m:
            t = _ts(m.group(1).decode("ascii", "replace"))
            if t is not None:
                return t
    return None


def offset_before(path, cutoff):
    """Byte bắt đầu đọc sao cho mọi dòng có giờ ≥ cutoff nằm sau nó (chia đôi; giờ trong file không giảm —
    đã kiểm trên file thật 21/11: 0 dòng ngược thứ tự). Đọc mỗi bước chỉ vài dòng."""
    with open(path, "rb") as fh:
        lo, hi = 0, fh.seek(0, os.SEEK_END)
        while hi - lo > BISECT_STOP:
            mid = (lo + hi) // 2
            t = _time_at(fh, mid)
            if t is None or t >= cutoff:
                hi = mid
            else:
                lo = mid
    return lo


def find_resets(pts):
    """[(lúc của dòng sau reset, % trước, % sau)] — số giảm hơn RESET_DROP điểm so với dòng hợp lệ ngay trước."""
    return [(t, a, b) for (_, a), (t, b) in zip(pts, pts[1:]) if a - b > RESET_DROP]


def daily(pts, days=14, today=None):
    """Bảng theo ngày (cũ → mới), days ngày tính tới today (ngày giờ máy).

    Mỗi hàng: day, last (số cuối ngày hoặc None), inc (tăng so với số cuối của ngày có số gần nhất trước đó; ngày có
    reset = phần tăng trước reset + phần tăng sau reset; None nếu thiếu mốc so sánh), resets [(lúc, trước, sau)]."""
    today = today or datetime.datetime.now().astimezone().date()
    first = today - datetime.timedelta(days=days - 1)
    resets = find_resets(pts)
    by_day, prev_last = {}, None
    for t, v in pts:
        d = t.date()
        if d < first:
            prev_last = v                  # số cuối trước cửa sổ: mốc so sánh cho ngày đầu
        elif d <= today:
            by_day[d] = v
    rows = []
    for i in range(days):
        d = first + datetime.timedelta(days=i)
        day_resets = [x for x in resets if x[0].date() == d]
        last = by_day.get(d)
        inc = None
        if last is not None:
            base, total = prev_last, 0
            for _, before, after in day_resets:
                if base is None:
                    total = None
                    break
                total += before - base
                base = after
            if total is not None and base is not None:
                inc = total + last - base
            prev_last = last
        rows.append({"day": d, "last": last, "inc": inc, "resets": day_resets})
    return rows


class _Cache:
    """Cache theo khoá với TTL; mỗi loại một khoá riêng để trang /quota (đọc nhiều MB) không chặn mục header."""

    def __init__(self, ttl):
        self.ttl, self.lock, self.val = ttl, threading.Lock(), {}

    def get(self, key, fn, now=None):
        now = time.time() if now is None else now
        with self.lock:
            hit = self.val.get(key)
            if hit and now - hit[0] < self.ttl:
                return hit[1]
            try:
                v = fn()
            except (OSError, ValueError, UnicodeError):
                v = None                    # file thiếu/hỏng ⇒ "—"; cũng cache để không đọc lại liên tục
            self.val[key] = (now, v)
            return v


_NAV = _Cache(NAV_TTL)
_PAGE = _Cache(PAGE_TTL)


def latest(path=None):
    """(datetime, %) của dòng hợp lệ mới nhất, hoặc None. Đọc 64 KB cuối, không có số thì 1 MB."""
    path = path or log_path()
    for n in (NAV_TAIL_BYTES, NAV_TAIL_MAX):
        pts = read_tail(path, n)
        if pts:
            return pts[-1]
        if os.path.getsize(path) <= n:
            break
    return None


def nav_latest(path=None, now=None):
    """Số mới nhất cho mục header, cache NAV_TTL giây."""
    path = path or log_path()
    return _NAV.get(path, lambda: latest(path), now)


def page_data(path=None, now=None, days=14, today=None):
    """Dữ liệu trang /quota (cache PAGE_TTL): resets, reset gần nhất, reset kế tiếp ước (= gần nhất + 7 ngày),
    bảng ngày, giờ dòng cũ nhất đã đọc, số byte đã đọc. Chỉ đọc từ ngày trước cửa sổ, tối đa PAGE_TAIL_MAX."""
    path = path or log_path()
    today = today or datetime.datetime.now().astimezone().date()

    def build():
        start_day = today - datetime.timedelta(days=days)          # thêm một ngày trước cửa sổ: mốc 'tăng' cho ngày đầu
        cutoff = datetime.datetime.combine(start_day, datetime.time()).astimezone()
        size = os.path.getsize(path)
        start = max(offset_before(path, cutoff), size - PAGE_TAIL_MAX)
        pts = read_from(path, start)
        resets = find_resets(pts)
        last_reset = resets[-1] if resets else None
        return {"resets": resets, "last_reset": last_reset,
                "next_reset": (last_reset[0] + WEEK) if last_reset else None,
                "days": daily(pts, days, today), "oldest": pts[0][0] if pts else None,
                "latest": pts[-1] if pts else None, "bytes": size - start}
    return _PAGE.get((path, days, today), build, now)


def clear_cache():
    for c in (_NAV, _PAGE):
        with c.lock:
            c.val.clear()
