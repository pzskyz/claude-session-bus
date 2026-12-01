#!/usr/bin/env python3
"""Chuyển mục sổ r01 (trạng thái BE/FE) sang bảng sếp hỏi — chạy MỘT lần, có kiểm lặp.

Ánh xạ đã chu-chu duyệt (ANSWER 1794915051503-0):
  a01 câu hỏi  = nguyên văn câu sếp hỏi (17/11 17:13)
  a01 trả lời  = r01.problem (tóm tắt BE/FE)
  câu hỏi tiếp = r01.answer (lời sếp, 17/11 17:32)
  trả lời câu hỏi tiếp = r01.conclusion (kết luận mới nhất)
  r01 → status done, answer_handled true.

Dùng: python3 migrate_r01.py [--apply]     (mặc định chỉ in kế hoạch; CSB_LEDGER_DIR chọn sổ)
Chạy lại sau lỗi giữa chừng sẽ làm nốt phần còn thiếu (mỗi bước kiểm trạng thái trước).
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ledger

QUESTION = "ok, migrate fe và be đến đâu rồi?"


def plan(db):
    r01 = ledger.get(db, "r01")
    if r01 is None:
        raise SystemExit("không có mục r01 trong sổ")
    return r01


def _existing(db):
    for x in ledger.ask_list(db):
        if x["question"] == QUESTION:
            return x
    return None


def apply(db, r01):
    """Từng bước KIỂM TRẠNG THÁI rồi mới làm: chạy lại sau lỗi giữa chừng sẽ làm nốt phần còn thiếu, không nhân đôi.
    Không gộp một transaction vì mỗi thao tác ledger tự có transaction riêng; tính lặp lại được thay cho nguyên tử."""
    who = "manager"
    x = _existing(db)
    if x is None:
        ask_id = ledger.ask_new(db, QUESTION, "chat", who)
        x = ledger.ask_get(db, ask_id)
    a = x["id"]
    if not x["answer"] and r01.get("problem"):
        ledger.ask_answer(db, a, r01["problem"], who)
        x = ledger.ask_get(db, a)
    if not x["followups"] and r01.get("answer"):
        ledger.ask_followup(db, a, r01["answer"])
        x = ledger.ask_get(db, a)
    if x["followups"] and "answer" not in x["followups"][-1] and r01.get("conclusion"):
        ledger.ask_answer(db, a, r01["conclusion"], who)
        x = ledger.ask_get(db, a)
    if r01.get("status") != "done":
        ledger.update_item(db, "r01", {"status": "done", "answer_handled": True})
    return a


if __name__ == "__main__":
    db = ledger.connect()
    r01 = plan(db)
    print(f"KẾ HOẠCH: a01 ← '{QUESTION}'; trả lời ← problem ({len(r01.get('problem') or '')} ký tự); "
          f"câu hỏi tiếp ← answer ({len(r01.get('answer') or '')} ký tự); trả lời tiếp ← conclusion ({len(r01.get('conclusion') or '')} ký tự); r01 → done")
    if "--apply" in sys.argv:
        print("xong (làm lặp an toàn):", apply(db, r01))
    else:
        print("chưa ghi (thêm --apply để ghi)")
