"""Test migrate_r01.apply: lỗi giữa chừng rồi chạy lại ⇒ kết quả giống chạy một lần; chạy thêm không nhân đôi."""
import os, sys, tempfile
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "web")
sys.path.insert(0, ROOT)
import ledger, migrate_r01 as m


def fresh():
    os.environ["CSB_LEDGER_DIR"] = tempfile.mkdtemp()
    ledger.LEDGER_DIR = os.environ["CSB_LEDGER_DIR"]
    ledger.LEDGER_DB = os.path.join(ledger.LEDGER_DIR, "ledger.sqlite")
    db = ledger.connect()
    ledger.set_item(db, "r01", {"status": "boss", "title": "T", "problem": "PROB", "answer": "LOI SEP", "conclusion": "KL MOI"})
    return db


def snap(db):
    xs = [a for a in ledger.ask_list(db) if a["question"] == m.QUESTION]
    r = ledger.get(db, "r01")
    if not xs:
        return (0, None, None, None, r["status"])
    x = xs[0]
    return (len(xs), x["answer"], [f.get("answer") for f in x["followups"]], x["followups"][0]["text"] if x["followups"] else None, r["status"])


def run_with_crash(patch_name, orig_attr_owner, n_calls_before_crash=0):
    db = fresh()
    orig = getattr(orig_attr_owner, patch_name)
    state = {"n": 0}
    def boom(*a, **k):
        state["n"] += 1
        if state["n"] > n_calls_before_crash:
            raise RuntimeError("mô phỏng lỗi giữa chừng")
        return orig(*a, **k)
    setattr(orig_attr_owner, patch_name, boom)
    try:
        m.apply(db, ledger.get(db, "r01"))
    except RuntimeError:
        pass
    finally:
        setattr(orig_attr_owner, patch_name, orig)
    mid = snap(db)
    m.apply(db, ledger.get(db, "r01"))
    after = snap(db)
    m.apply(db, ledger.get(db, "r01"))
    again = snap(db)
    return mid, after, again


ref = fresh(); m.apply(ref, ledger.get(ref, "r01")); ONE = snap(ref)
ok_all = True
# ca 1: lỗi ngay sau ask_followup (bước trả lời tiếp chưa làm)
mid1, after1, again1 = run_with_crash("ask_answer", ledger, n_calls_before_crash=1)
# ca 2: lỗi ở update_item (r01 chưa done)
mid2, after2, again2 = run_with_crash("update_item", ledger, n_calls_before_crash=0)
for name, mid, after, again in (("ca1 sau followup", mid1, after1, again1), ("ca2 cuối", mid2, after2, again2)):
    good = mid != ONE and after == ONE and again == ONE and ONE[0] == 1 and ONE[4] == "done"   # mid != ONE: lỗi thật sự xảy ra
    print(name, "=", "OK" if good else "FAIL", after, again)
    ok_all = ok_all and good
print("một lần:", ONE)
print("RESULT", "PASS" if ok_all else "FAIL")
sys.exit(0 if ok_all else 1)
