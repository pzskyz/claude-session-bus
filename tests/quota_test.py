"""Test web/quota.py (đọc đuôi nhật ký quota, nhận reset, bảng theo ngày, cache) và phần hiển thị trong csbweb.

Không cần Redis. Mỗi ca dùng file log giả trong thư mục tạm riêng. Chạy: python3 tests/quota_test.py
"""
import datetime, os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "web"))
import quota  # noqa: E402
import csbweb  # noqa: E402

TZ = datetime.timezone(datetime.timedelta(hours=7))
TMP = tempfile.mkdtemp(prefix="quota-test-")
CASES = []


def case(name):
    def deco(fn):
        CASES.append((name, fn))
        return fn
    return deco


def at(day, hh=12, mm=0, ss=0):
    """Giờ VN (+07) của ngày tháng 11/2026."""
    return datetime.datetime(2026, 11, day, hh, mm, ss, tzinfo=TZ)


def line(t, week, five="None"):
    return f"{t.isoformat()} tuần {week}% · 5h {five}%\n"


def write(name, lines):
    path = os.path.join(TMP, name)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("".join(lines))
    return path


def local_day(t):
    return t.astimezone().date()   # bảng ngày theo giờ máy (máy đội chạy +07)


@case("dòng 'tuần None%' và dòng sai dạng bị bỏ; số mới nhất là dòng hợp lệ cuối")
def _():
    p = write("none.log", [line(at(21, 10), 7), "rác không phải dòng quota\n", line(at(21, 11), 8, 3),
                           line(at(21, 12), "None"), "2026-11-21Txx tuần 50% · 5h 1%\n", line(at(21, 13), "None")])
    t, v = quota.latest(p)
    return v == 8 and t == at(21, 11) and [x[1] for x in quota.read_tail(p, 10**6)] == [7, 8]


@case("file thiếu ⇒ nav_latest/page_data None; header 'Quota tuần —'; trang /quota không lỗi")
def _():
    p = os.path.join(TMP, "khong-co.log")
    os.environ["CSB_WEB_QUOTA_LOG"] = p
    try:
        quota.clear_cache()
        nav, page = csbweb.quota_nav(), csbweb.quota_page()
        return (quota.nav_latest(p) is None and quota.page_data(p) is None and "Quota tuần —" in nav
                and "chưa đọc được số" in page)
    finally:
        del os.environ["CSB_WEB_QUOTA_LOG"]


@case("file rỗng / toàn None% ⇒ None, không ném lỗi")
def _():
    a = write("empty.log", [])
    b = write("allnone.log", [line(at(21, 10, i), "None") for i in range(30)])
    return quota.latest(a) is None and quota.latest(b) is None and quota.page_data(b)["latest"] is None


@case("đọc đuôi bằng seek: chỉ dòng đầy đủ sau điểm cắt, dòng đầu bị cắt dở bị bỏ")
def _():
    lines = [line(at(21, 10, i), 10 + i) for i in range(20)]
    p = write("cut.log", lines)
    n = len(lines[-1].encode()) * 5 + 7          # cắt giữa dòng thứ 6 tính từ cuối
    vals = [v for _, v in quota.read_tail(p, n)]
    return vals == [25, 26, 27, 28, 29]


@case("64 KB cuối toàn None% ⇒ thử lại 1 MB và vẫn ra số")
def _():
    lines = [line(at(21, 9), 42)] + [line(at(21, 10, i % 60, i % 60), "None") for i in range(3000)]
    p = write("nonetail.log", lines)
    return os.path.getsize(p) > quota.NAV_TAIL_BYTES and quota.latest(p)[1] == 42


@case("reset = giảm HƠN 20 điểm: 95→0 và 41→20 là reset; 40→20 và 48→46 thì không")
def _():
    pts = [(at(19, 23), 95), (at(20, 0, 12), 0), (at(20, 1), 41), (at(20, 2), 20), (at(20, 3), 40), (at(20, 4), 20),
           (at(20, 5), 48), (at(20, 6), 46)]
    rs = quota.find_resets(pts)
    return [(t, a, b) for t, a, b in rs] == [(at(20, 0, 12), 95, 0), (at(20, 2), 41, 20)]


@case("bảng ngày: số cuối ngày, tăng so với ngày có số trước; ngày không có số ⇒ None; ngày reset = trước + sau reset")
def _():
    p = write("daily.log", [
        line(at(16, 9), 30),                      # trước cửa sổ (cửa sổ 4 ngày: 18–21): mốc cho ngày đầu
        line(at(18, 9), 31), line(at(18, 20), 40),
        line(at(18, 21), "None"),
        # 19/11: không có số
        line(at(20, 0, 0, 5), 0),                 # reset ngay đầu ngày 20 (40 → 0)
        line(at(20, 12), 6),
        line(at(21, 10), 9), line(at(21, 11), 8),  # dao động nhỏ (giảm 1) không phải reset
    ])
    rows = quota.daily(quota.read_tail(p, 10**6), days=4, today=local_day(at(21, 12)))
    got = [(r["day"].day, r["last"], r["inc"], len(r["resets"])) for r in rows]
    return got == [(18, 40, 10, 0), (19, None, None, 0), (20, 6, 6, 1), (21, 8, 2, 0)]


@case("ngày có reset giữa ngày: tăng = (số trước reset − số cuối hôm trước) + (số cuối ngày − số sau reset)")
def _():
    pts = [(at(19, 22), 80), (at(20, 0, 30), 85), (at(20, 0, 31), 1), (at(20, 23), 7)]
    rows = quota.daily(pts, days=2, today=local_day(at(20, 23)))
    return rows[1]["inc"] == (85 - 80) + (7 - 1) and rows[1]["resets"][0][1:] == (85, 1)


@case("ngày đầu cửa sổ không có mốc trước ⇒ tăng = None (không bịa)")
def _():
    rows = quota.daily([(at(21, 10), 9)], days=2, today=local_day(at(21, 12)))
    return rows[1]["last"] == 9 and rows[1]["inc"] is None


@case("page_data: reset gần nhất + 7 ngày = reset kế tiếp; chia đôi chỉ đọc từ ngày trước cửa sổ (file lớn)")
def _():
    lines, v = [], 0
    start = datetime.datetime(2026, 10, 1, tzinfo=TZ)
    for i in range(51 * 24 * 12):                 # 51 ngày, 5 phút một dòng (+ dòng None xen kẽ)
        t = start + datetime.timedelta(minutes=5 * i)
        if t.weekday() == 4 and t.hour == 0 and t.minute == 5:
            v = 0                                  # reset 00:05 thứ Sáu
        elif i % 12 == 0:
            v = min(v + 1, 100)
        lines.append(line(t, v))
        lines.append(line(t, "None"))
    p = write("big.log", lines)
    today = local_day(datetime.datetime(2026, 11, 20, 12, tzinfo=TZ))
    d = quota.page_data(p, today=today)
    full = quota.read_tail(p, 10**9)
    want = quota.daily(full, 14, today)
    lr = d["last_reset"]
    return (lr[0] == datetime.datetime(2026, 11, 20, 0, 5, tzinfo=TZ) and d["next_reset"] == lr[0] + datetime.timedelta(days=7)
            and d["days"] == want and d["bytes"] < os.path.getsize(p) * 0.4 and d["oldest"].date() < today - datetime.timedelta(days=13))


@case("cache header 60 s: đổi file trong TTL vẫn số cũ; quá TTL thì số mới")
def _():
    p = write("cache.log", [line(at(21, 10), 11)])
    quota.clear_cache()
    a = quota.nav_latest(p, now=1000.0)
    with open(p, "a", encoding="utf-8") as fh:
        fh.write(line(at(21, 11), 12))
    b = quota.nav_latest(p, now=1059.0)
    c = quota.nav_latest(p, now=1061.0)
    return a[1] == 11 and b[1] == 11 and c[1] == 12


@case("màu header: <60 xanh, ≥60 vàng, ≥85 đỏ; giờ HH:MM, khác ngày thì dd/mm HH:MM")
def _():
    now = datetime.datetime.now().astimezone()
    old = now - datetime.timedelta(days=2)
    return ([csbweb.quota_class(x) for x in (59, 60, 84, 85, 100)] == ["p-ok", "p-warn", "p-warn", "p-bad", "p-bad"]
            and csbweb.quota_when(now) == now.strftime("%H:%M") and csbweb.quota_when(old) == old.strftime("%d/%m %H:%M"))


@case("mọi trang có mục 'Quota tuần N% (HH:MM)' dẫn /quota; trang đăng nhập KHÔNG có")
def _():
    now = datetime.datetime.now().astimezone().replace(microsecond=0)
    p = write("hdr.log", [line(now - datetime.timedelta(minutes=3), 87)])
    os.environ["CSB_WEB_QUOTA_LOG"] = p
    try:
        quota.clear_cache()
        h = csbweb.page("x", "<p>y</p>", "/tasks").decode()
        lg = csbweb.page("Đăng nhập", "", show_quota=False).decode()
        hh = (now - datetime.timedelta(minutes=3)).strftime("%H:%M")
        return (f"<span class='pill p-bad'>Quota tuần 87% ({hh})</span>" in h and "href=/quota" in h
                and "Quota" not in lg and h.index("Quota tuần") < h.index(">Thoát<"))
    finally:
        del os.environ["CSB_WEB_QUOTA_LOG"]


@case("trang /quota: escape đường dẫn lạ, có câu 'không gồm worker dùng tài khoản khác', bảng 14 hàng, ghi chú reset")
def _():
    d = os.path.join(TMP, "<script>x")
    os.makedirs(d, exist_ok=True)
    now = datetime.datetime.now().astimezone().replace(microsecond=0)
    p = os.path.join(d, "q.log")
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(line(now - datetime.timedelta(days=1, hours=1), 90) + line(now - datetime.timedelta(hours=1), 2))
    os.environ["CSB_WEB_QUOTA_LOG"] = p
    try:
        quota.clear_cache()
        h = csbweb.quota_page()
        return ("<script>" not in h and "&lt;script&gt;" in h and "không gồm</b> worker dùng tài khoản khác" in h
                and h.count("<tr><td>") == 14 and "(90% → 2%)" in h and "Reset kế tiếp (ước)" in h)
    finally:
        del os.environ["CSB_WEB_QUOTA_LOG"]


fails = []
for name, fn in CASES:
    try:
        ok = bool(fn())
    except Exception as ex:   # một ca lỗi không chặn các ca sau
        ok = False
        name += f" [{type(ex).__name__}: {ex}]"
    print(("PASS " if ok else "FAIL ") + name)
    if not ok:
        fails.append(name)
print("RESULT", "PASS" if not fails else "FAIL", f"({len(CASES) - len(fails)}/{len(CASES)})")
sys.exit(1 if fails else 0)
