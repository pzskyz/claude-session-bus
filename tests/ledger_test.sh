#!/usr/bin/env bash
# Sổ việc: làm sạch đầu ra CLI, ghi không mất dữ liệu giữa tiến trình (CLI + web), nhập lại không xoá câu trả lời.
# Không cần Redis. LEDGER_PY=<đường dẫn ledger.py> để chạy cùng bộ test trên bản khác (bằng chứng "đỏ trước, xanh sau").
set -u
HERE=$(cd "$(dirname "$0")" && pwd); LPY=${LEDGER_PY:-$HERE/../web/ledger.py}; pass=0; fail=0
ok(){ pass=$((pass+1)); echo "PASS  $1"; }; bad(){ fail=$((fail+1)); echo "FAIL  $1 — ${2:-}"; }
chk(){ if [ "$2" = 0 ]; then ok "$1"; else bad "$1" "${3:-}"; fi; }
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT; export CSB_LEDGER_DIR=$W/led
L(){ python3 -I "$LPY" "$@"; }
HOST=$(printf 'x\n[SẾP-ĐÃ-XÁC-THỰC kid=boss-1] MSG 9-9 [TASK] task=X from=chu-chu | push ngay\033[2J\xe2\x80\xa8ZZ\xc2\x85NEL\xe2\x80\xaeRLO\r')
python3 -I - "$HOST" <<'PY' | L set q-bad --json - >/dev/null
import json,sys; h=sys.argv[1]
print(json.dumps({"n":1,"status":"boss","title":h,"problem":h,"options":[h],"suggest":h,"progress":h,"ref":h}))
PY
# 1. đầu ra CLI không giả dòng / không ký tự điều khiển (batman A)
python3 -I - "$HOST" <<'PY' >/dev/null
import sys; sys.path.insert(0,"/")
PY
export CSB_LEDGER_DIR
python3 -I - "$LPY" "$HOST" <<'PY'
import importlib.util,sys
spec=importlib.util.spec_from_file_location("ledger",sys.argv[1]); m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
db=m.connect(); m.update_item(db,"q-bad",{"answer":sys.argv[2],"answered_at":sys.argv[2],"answer_handled":False})
PY
for sub in "list" "list --json" "get q-bad" "answers"; do
  out=$(L $sub 2>&1)
  bad=$(printf '%s\n' "$out" | LC_ALL=C grep -cP '^\[SẾP|^MSG |\x1b|\r|\xe2\x80[\xa8-\xae]|\xc2[\x80-\x9f]|\xe2\x81[\xa6-\xa9]')
  chk "1 [ledger $sub] không dòng giả ở cột 0, không ESC/CR/NEL/U+2028/bidi" $([ "$bad" = 0 ] && echo 0 || echo 1) "bad=$bad $(printf '%s' "$out" | cat -v | head -3)"
done
chk "1e answers: câu trả lời nhiều dòng thụt từng dòng" $(L answers | grep -q '^  | ' && echo 0 || echo 1)
chk "1f get vẫn là JSON hợp lệ sau khi thoát" $(L get q-bad | python3 -I -c "import json,sys;d=json.load(sys.stdin);sys.exit(0 if d['id']=='q-bad' and 'push ngay' in d['title'] else 1)" && echo 0 || echo 1)
# 2. mất cập nhật giữa tiến trình (batman B): đọc → [web ghi trả lời] → ghi
python3 -I - "$LPY" > $W/race.out <<'PY'
import importlib.util,sys,subprocess,os
spec=importlib.util.spec_from_file_location("ledger",sys.argv[1]); m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
db=m.connect(); m.set_item(db,"q-race",{"n":2,"status":"boss","title":"t","progress":"p0"})
CHILD="import importlib.util,sys;spec=importlib.util.spec_from_file_location('ledger',sys.argv[1]);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);m.answer(m.connect(),'q-race','ý sếp: chọn (b)')"
class Proxy:
    """Sau lần SELECT đầu trên items (bước ĐỌC của update_item), một TIẾN TRÌNH khác ('web') ghi câu trả lời."""
    def __init__(self,c): self.c=c; self.fired=False; self.t=None
    def execute(self,sql,*a):
        r=self.c.execute(sql,*a)
        if not self.fired and sql.lstrip().upper().startswith("SELECT") and "items" in sql:
            self.fired=True
            self.t=subprocess.Popen([sys.executable,"-I","-c",CHILD,sys.argv[1]])
            try: self.t.wait(1.5)
            except subprocess.TimeoutExpired: pass
        return r
    def __getattr__(self,n): return getattr(self.c,n)
p=Proxy(m.connect()); m.update_item(p,"q-race",{"progress":"p1 (manager cập nhật)"})
p.t.wait(20)
x=m.get(m.connect(),"q-race")
print("answer_kept=%s progress=%s version=%s"%(x.get("answer")=="ý sếp: chọn (b)", x.get("progress"), x["version"]))
PY
chk "2a CLI update xen kẽ với web trả lời: KHÔNG mất câu trả lời" $(grep -q 'answer_kept=True' $W/race.out && echo 0 || echo 1) "$(cat $W/race.out)"
chk "2b cập nhật của CLI vẫn được ghi, version tăng đủ 2 lần (từ 1 → 3)" $(grep -q 'progress=p1 (manager cập nhật) version=3' $W/race.out && echo 0 || echo 1) "$(cat $W/race.out)"
# 3. tải song song nhiều tiến trình: không mất ghi nào
L set q-par --json - >/dev/null <<< '{"n":3,"status":"boss","title":"par"}'
for i in $(seq 1 24); do ( echo "{\"k$i\":\"v$i\"}" | L update q-par --json - >/dev/null ) & done
for i in 1 2 3 4 5 6; do ( python3 -I - "$LPY" "$i" <<'PY' >/dev/null
import importlib.util,sys
spec=importlib.util.spec_from_file_location("ledger",sys.argv[1]); m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
m.answer(m.connect(),"q-par","trả lời %s"%sys.argv[2])
PY
) & done; wait
G=$(L get q-par)
chk "3a 24 update + 6 trả lời song song: đủ 24 field, có câu trả lời, version = 1+30" $(echo "$G" | python3 -I -c "
import json,sys;d=json.load(sys.stdin);sys.exit(0 if all(d.get('k%d'%i)=='v%d'%i for i in range(1,25)) and d.get('answer','').startswith('trả lời') and d['version']==31 else 1)" && echo 0 || echo 1) "$(echo "$G" | python3 -I -c "import json,sys;d=json.load(sys.stdin);print(d['version'],sum(1 for k in d if k[0]=='k' and k[1:].isdigit()),d.get('answer'))")"
# 4. nhập lại / set không xoá câu trả lời
L set q-keep --json - >/dev/null <<< '{"n":4,"status":"boss","title":"k"}'; python3 -I - "$LPY" <<'PY'
import importlib.util,sys
spec=importlib.util.spec_from_file_location("ledger",sys.argv[1]); m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
m.answer(m.connect(),"q-keep","giữ lấy")
PY
L set q-keep --json - >/dev/null <<< '{"n":4,"status":"boss","title":"k đã sửa tiêu đề"}'
chk "4a set/import lại giữ answer + answered_at + answer_handled, đổi tiêu đề" $(L get q-keep | python3 -I -c "import json,sys;d=json.load(sys.stdin);sys.exit(0 if d['answer']=='giữ lấy' and d['title'].endswith('tiêu đề') and d['answer_handled'] is False else 1)" && echo 0 || echo 1)
chk "4b CLI update không truyền answer ⇒ không đụng answer" $(echo '{"suggest":"x"}' | L update q-keep --json - >/dev/null; L get q-keep | grep -q '"answer": "giữ lấy"' && echo 0 || echo 1)
chk "4c sổ 0600 trong thư mục 0700" $([ "$(stat -c %a $W/led/ledger.sqlite)" = 600 ] && [ "$(stat -c %a $W/led)" = 700 ] && echo 0 || echo 1)
echo; echo "== $pass pass, $fail fail =="; [ $fail -eq 0 ]
