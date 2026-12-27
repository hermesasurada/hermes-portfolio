"""record_api.py 기록 두 벌 대조. usage: diff_api.py <base_dir> <new_dir> [허용할 경로 접두사...]
허용 접두사(예: /api/schedule)로 시작하는 URL의 차이는 '의도한 변경'으로 따로 세고 실패로 치지 않는다."""
import filecmp
import json
import os
import sys

base, new = sys.argv[1:3]
allowed = tuple(sys.argv[3:])
base_index = json.load(open(os.path.join(base, "_index.json")))
new_index = json.load(open(os.path.join(new, "_index.json")))


def walk(x, y, path, out):
    if len(out) > 8:
        return
    if type(x) != type(y):
        out.append((path, repr(x)[:80], repr(y)[:80]))
    elif isinstance(x, dict):
        for k in sorted(set(x) | set(y)):
            if k not in x or k not in y:
                out.append((path + "." + k, "없음" if k not in x else "있음", "없음" if k not in y else "있음"))
            else:
                walk(x[k], y[k], path + "." + k, out)
    elif isinstance(x, list):
        if len(x) != len(y):
            out.append((path, f"len {len(x)}", f"len {len(y)}"))
        else:
            for i, (p, q) in enumerate(zip(x, y)):
                walk(p, q, f"{path}[{i}]", out)
    elif x != y:
        out.append((path, repr(x)[:80], repr(y)[:80]))


different, expected = [], []
for key, url in new_index.items():
    same = key in base_index and filecmp.cmp(os.path.join(base, key + ".json"), os.path.join(new, key + ".json"), shallow=False)
    if not same:
        (expected if allowed and url.startswith(allowed) else different).append(key)
print(f"compared {len(new_index)} urls, different {len(different)}, expected-change {len(expected)}, "
      f"only-in-base {len(set(base_index) - set(new_index))}")
for key in different[:10]:
    print("DIFF", new_index[key][:140])
    a = open(os.path.join(base, key + ".json"), encoding="utf-8").read() if key in base_index else ""
    b = open(os.path.join(new, key + ".json"), encoding="utf-8").read()
    try:
        out = []
        walk(json.loads(a), json.loads(b), "", out)
        for line in out:
            print("   ", line)
    except Exception:
        print("   ", a[:200], "|", b[:200])
sys.exit(1 if different else 0)
