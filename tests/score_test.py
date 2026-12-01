"""Test web/score.py (bảng đếm WORKER-SCORE bước 2) bằng dữ liệu giả: mỗi quy tắc một ca."""
import os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "web"))
import score

NOW = 1_000_000.0
DAY = 86400
W = "w1@x"


def r(id_, frm, rcpt, typ, task, t, subj="", body=""):
    return (id_, frm, rcpt, typ, task, t, subj, body)


CASES = []


def case(name):
    def deco(fn):
        CASES.append((name, fn))
        return fn
    return deco


@case("TASK đầu tiên tính một lần cho worker; TASK lặp không đếm thêm")
def _():
    rows = [r(1, "m", W, "TASK", "T-1", NOW - 100), r(2, "m", W, "TASK", "T-1", NOW - 50)]
    s = score.count(rows, NOW, DAY)[W]
    return s["nhan"] == 1


@case("ACK trong cửa sổ được đếm; ACK sau 120 phút không tính vào trễ trung vị")
def _():
    rows = [r(1, "m", W, "TASK", "T-1", NOW - 10 * 3600),
            r(2, W, "m", "ACK", "T-1", NOW - 10 * 3600 + 120)]
    s = score.count(rows, NOW, DAY)[W]
    rows2 = [r(3, "m", W, "TASK", "T-2", NOW - 10 * 3600), r(4, W, "m", "ACK", "T-2", NOW - 10 * 3600 + 200 * 60)]
    s2 = score.count(rows2, NOW, DAY)[W]
    return s["acked"] == 1 and s2["acked"] == 1 and s2["ack_min"] == []


@case("KHÔNG ĐẠT không được tính là đạt; 'PASS ... đóng' thì có (xong nếu REVIEW ĐẠT)")
def _():
    rows = [r(1, "m", W, "TASK", "T-1", NOW - 900), r(2, "rv", W, "REVIEW", "T-1", NOW - 800, "T-1 KHÔNG ĐẠT"),
            r(3, "m", W, "TASK", "T-2", NOW - 900), r(4, "rv", W, "REVIEW", "T-2", NOW - 800, "T-2 ĐẠT: 139/139")]
    s = score.count(rows, NOW, DAY)[W]
    return s["xong"] == 1 and s["verdicts"] == [0.0, 1.0]


@case("CÓ ĐIỀU KIỆN = 0,6, không tính là ĐẠT")
def _():
    return score.verdict("T-1 CÓ ĐIỀU KIỆN") == 0.6 and score.verdict("ghi nhận") is None


@case("DONE của manager có 'gộp' ⇒ gộp; DONE của chính worker không tính gộp")
def _():
    rows = [r(1, "m", W, "TASK", "T-1", NOW - 900), r(2, "m", W, "DONE", "T-1", NOW - 500, "T-1 đã gộp abc1234"),
            r(3, "m", W, "TASK", "T-2", NOW - 900), r(4, W, "m", "DONE", "T-2", NOW - 500, "T-2 đã gộp")]
    s = score.count(rows, NOW, DAY)[W]
    return s["gop"] == 1 and s["xong"] == 2


@case("INFO THU HỒI/HUỶ gắn đúng mã việc của worker; chữ thường vẫn khớp")
def _():
    rows = [r(1, "m", W, "TASK", "T-1", NOW - 900), r(2, "m", "mgr", "INFO", "T-1", NOW - 500, "Thu hồi T-1 gửi lại"),
            r(3, "m", W, "TASK", "T-2", NOW - 900)]
    s = score.count(rows, NOW, DAY)[W]
    return s["thu_hoi"] == 1


@case("việc ngoài cửa sổ không đếm")
def _():
    rows = [r(1, "m", W, "TASK", "T-1", NOW - 30 * DAY)]
    return score.count(rows, NOW, DAY) == {}


@case("ước đọc được từ thân TASK: phút, giờ, dạng '~4 giờ'; không có ước ⇒ None")
def _():
    return (score.estimate_minutes("Ước 20p") == 20 and score.estimate_minutes("ước ~4 giờ") == 240
            and score.estimate_minutes("ước 1,5 giờ") == 90 and score.estimate_minutes("không có") is None)


@case("đúng hạn: thực/ước ≤1 ⇒ 1; ≤1,5 ⇒ 0,6; ≤2 ⇒ 0,3; hơn ⇒ 0")
def _():
    return [score.ontime_factor(a, 10) for a in (10, 15, 20, 21)] == [1.0, 0.6, 0.3, 0.0]


@case("thiếu đúng hạn ⇒ chia lại trọng số, ghi 'dung_han' trong thiếu; điểm trong 0..100")
def _():
    rows = [r(1, "m", W, "TASK", "T-1", NOW - 900), r(2, "rv", W, "REVIEW", "T-1", NOW - 800, "T-1 ĐẠT")]
    s = score.count(rows, NOW, DAY)[W]
    total, grade, parts, missing = score.score(s, 1)
    return parts["dung_han"] is None and "dung_han" in missing and 0 <= total <= 100


@case("bị nhắc: NHẮC từ manager gửi tới worker làm giảm ky_luat; reviewer bị lọc khi có roles")
def _():
    rows = [r(1, "m", W, "TASK", "T-1", NOW - 900), r(2, "m", W, "INFO", "", NOW - 500, "NHẮC [luật báo cáo] chưa ACK T-1"),
            r(3, "m", "rv1", "TASK", "T-9", NOW - 900)]
    ws = score.count(rows, NOW, DAY, roles={W: "worker", "rv1": "reviewer"})
    s = ws[W]
    return s["nudges"] == 1 and "rv1" not in ws


@case("ước 0 không làm crash: coi như không có ước, điểm vẫn tính được")
def _():
    rows = [r(1, "m", W, "TASK", "T-1", NOW - 900, "", "Ước 0 phút"), r(2, W, "m", "ACK", "T-1", NOW - 890),
            r(3, W, "m", "REVIEW-REQ", "T-1", NOW - 600), r(4, "rv", W, "REVIEW", "T-1", NOW - 500, "T-1 ĐẠT")]
    s = score.count(rows, NOW, DAY)[W]
    total, grade, parts, missing = score.score(s, 1)
    return score.estimate_minutes("ước 0 phút") is None and "dung_han" in missing and total is not None


@case("roster rỗng (None hoặc {}) ⇒ không lọc theo vai; có roster ⇒ lọc")
def _():
    rows = [r(1, "m", W, "TASK", "T-1", NOW - 900), r(2, "m", "rv1", "TASK", "T-2", NOW - 900)]
    all_ = score.count(rows, NOW, DAY, None)
    empty = score.count(rows, NOW, DAY, {})
    filt = score.count(rows, NOW, DAY, {W: "worker", "rv1": "reviewer"})
    return W in all_ and "rv1" in all_ and W in empty and "rv1" in empty and W in filt and "rv1" not in filt


@case("STATUS đủ dày (≤15p) ⇒ kỷ luật có thành phần STATUS; im >15p ⇒ không đạt thành phần đó")
def _():
    base = [r(1, "m", W, "TASK", "T-1", NOW - 3000), r(2, W, "m", "ACK", "T-1", NOW - 2990)]
    dense = base + [r(3, W, "m", "STATUS", "T-1", NOW - 2100), r(4, W, "m", "STATUS", "T-1", NOW - 1200), r(5, W, "m", "REVIEW-REQ", "T-1", NOW - 300)]
    gappy = base + [r(6, W, "m", "REVIEW-REQ", "T-1", NOW - 100)]
    s1 = score.count(dense, NOW, DAY)[W]
    s2 = score.count(gappy, NOW, DAY)[W]
    return s1["status_ok"] == [True] and s2["status_ok"] == [False]


@case("ghi điều chỉnh: trong ±15/cửa sổ; vượt thì từ chối và không ghi")
def _():
    import tempfile, os
    path = os.path.join(tempfile.mkdtemp(), "notes.sqlite")
    score.note_add(path, W, 10, "T-1 phát hiện khẳng định sai", "mgr", NOW)
    try:
        score.note_add(path, W, 6, "vượt", "mgr", NOW)
        return False
    except ValueError:
        pass
    total, _ = score.note_list(path, W, NOW)
    return total == 10 and score.note_add(path, W, -5, "bù", "mgr", NOW) > 0


@case("ghi đồng thời 8 tiến trình: tổng trong ±15 (BEGIN IMMEDIATE), lặp 10 vòng")
def _():
    import tempfile, os, subprocess
    here = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "web")
    code = ("import sys,time; sys.path.insert(0, sys.argv[1]); import score\n"
            "try:\n score.note_add(sys.argv[2], 'w9', 5, 'stress', 'mgr', time.time())\nexcept ValueError:\n pass\n")
    for _ in range(10):
        path = os.path.join(tempfile.mkdtemp(), "notes.sqlite")
        procs = [subprocess.Popen([sys.executable, "-I", "-c", code, here, path]) for _ in range(8)]
        for pr in procs:
            pr.wait()
        total, _rows = score.note_list(path, "w9", time.time())
        if not (0 <= total <= 15 and total % 5 == 0):
            return False
    return True


@case("CLI 'score --help' in usage và rc=0; 'score' không tham số vẫn rc=2")
def _():
    import subprocess as _sp
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "claude-session-bus")
    h = _sp.run(["bash", script, "score", "--help"], capture_output=True, text=True, timeout=30)
    n = _sp.run(["bash", script, "score"], capture_output=True, text=True, timeout=30)
    return h.returncode == 0 and "usage" in h.stdout and n.returncode == 2


fails = []
for name, fn in CASES:
    ok = bool(fn())
    print(("PASS " if ok else "FAIL ") + name)
    if not ok:
        fails.append(name)
print("RESULT", "PASS" if not fails else "FAIL", f"({len(CASES) - len(fails)}/{len(CASES)})")
sys.exit(1 if fails else 0)
