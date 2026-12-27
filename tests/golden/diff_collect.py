"""record_collect.py 기록 두 벌 대조. usage: diff_collect.py <base.json> <new.json> [허용할 단계 이름...]
허용한 단계의 차이는 '의도한 변경'으로 따로 세고 실패로 치지 않는다."""
import json
import sys

a = json.load(open(sys.argv[1]))
b = json.load(open(sys.argv[2]))
allowed = set(sys.argv[3:])
bad = expected = 0
if len(a) != len(b):
    print("step count differs", len(a), len(b))
    bad += 1
for x, y in zip(a, b):
    if x == y:
        continue
    if x["step"] in allowed:
        expected += 1
        continue
    bad += 1
    print("DIFF step", x["step"])
    if x["result"] != y["result"]:
        i = next((i for i, (p, q) in enumerate(zip(x["result"], y["result"])) if p != q), min(len(x["result"]), len(y["result"])))
        print("   result @%d: %r | %r" % (i, x["result"][max(0, i - 60):i + 80], y["result"][max(0, i - 60):i + 80]))
    if x["stdout"] != y["stdout"]:
        la, lb = x["stdout"].splitlines(), y["stdout"].splitlines()
        j = next((j for j, (p, q) in enumerate(zip(la, lb)) if p != q), min(len(la), len(lb)))
        print("   stdout line %d: %r | %r (lines %d/%d)" % (j, la[j] if j < len(la) else None, lb[j] if j < len(lb) else None, len(la), len(lb)))
    if x["changed"] != y["changed"]:
        keys = sorted(set(x["changed"]) | set(y["changed"]))
        print("   tables:", [k for k in keys if x["changed"].get(k) != y["changed"].get(k)])
print(f"compared {len(a)} steps, different {bad}, expected-change {expected}")
sys.exit(1 if bad else 0)
