"""화면 스냅샷 두 벌 대조: DOM 문자열, 요소별 계산된 스타일 해시, 위치.
usage: diff_screens.py <snap_old> <snap_new> [이름 접두사] [--allow 정규식] [--expect 정규식] [--strip 정규식]... [--mask 정규식]...

달라진 요소를 '묶음'(가장 가까운 id 조상 ~ 그 요소, 형제 번호는 뗌)으로 모아 무엇이 몇 화면에서 달라졌는지 보여 준다.
DOM 문자열은 id가 있는 요소마다 조각으로 나눠 달라진 조각의 id를 'html:#id' 묶음으로 센다.

  --allow   스냅샷 이름이 맞으면 그 화면의 차이는 의도한 변경
  --expect  묶음 이름이 맞으면 그 요소의 차이는 의도한 변경(예: '#detailTableWrap|#chartStats')
  --strip   두 DOM 문자열에서 지우고 비교(새로 넣은 마크업)
  --mask    두 DOM 문자열에서 가리고 비교(일부러 바꾼 값)

요소는 경로로 짝을 맞춘다(id가 있는 조각의 형제 번호는 뗀다) — 앞에 요소 하나가 끼어들어도 나머지가 밀려 보이지 않는다.
태그 사이 공백만 다른 것은 'whitespace-only'로 따로 센다(그려지는 것은 같다).
의도하지 않은 차이나 한쪽에만 있는 스냅샷이 있으면 종료 코드 1."""
import collections
import difflib
import json
import os
import re
import sys

args = sys.argv[1:]


def take(name, many=False):
    found = []
    while name in args:
        i = args.index(name)
        found.append(re.compile(args[i + 1]))
        del args[i:i + 2]
    return found if many else (found[-1] if found else None)


allow, expect = take("--allow"), take("--expect")
strips, masks = take("--strip", many=True), take("--mask", many=True)
a, b = args[:2]
prefix = args[2] if len(args) > 2 else ""
CHUNK = re.compile(r'(?=<[a-zA-Z][^<>]*\sid=")')
CHUNK_ID = re.compile(r'<[^<>]*?\sid="([^"]*)"')


def names_in(folder):
    return {n for n in os.listdir(folder) if n.endswith(".json") and not n.startswith("__") and n.startswith(prefix)}


def clean_html(html):
    for pattern in strips:
        html = pattern.sub("", html)
    for pattern in masks:
        html = pattern.sub("·", html)
    return html


def family(path):
    """가장 가까운 id 조상 + 끝의 두 조각. 형제 번호와 긴 숫자는 뗀다."""
    parts = [re.sub(r":\d+$", "", part) for part in path.split(">")]
    ids = [i for i, part in enumerate(parts) if "#" in part]
    start = ids[-1] if ids else 0
    tail = parts[start + 1:][-2:]
    return re.sub(r"\d{2,}", "N", " > ".join([parts[start], *tail]))


def elements(snap):
    seen, out = collections.Counter(), {}
    for path, style, rect in zip(snap.get("paths", []), snap.get("styles", []), snap.get("rects", [])):
        key = re.sub(r"(#[^>:]+):\d+", r"\1", path)
        seen[key] += 1
        out[(key, seen[key])] = (path, style, rect)
    return out


def element_diffs(x, y):
    """[(묶음, 종류, 경로, 옛 위치, 새 위치)] — 종류: style·size·move·added·removed"""
    ox, oy = elements(x), elements(y)
    out = []
    for key in ox.keys() | oy.keys():
        if key not in oy:
            out.append((family(ox[key][0]), "removed", ox[key][0], ox[key][2], ""))
        elif key not in ox:
            out.append((family(oy[key][0]), "added", oy[key][0], "", oy[key][2]))
        else:
            (path, style, rect), (_, style2, rect2) = ox[key], oy[key]
            if style != style2:
                out.append((family(path), "style", path, rect, rect2))
            if rect != rect2:
                size = rect.split(",")[2:] != rect2.split(",")[2:]
                out.append((family(path), "size" if size else "move", path, rect, rect2))
    return out


def html_diffs(old, new):
    """달라진 조각의 id 묶음 [(묶음, 'html', id, 옛 조각 앞머리, 새 조각 앞머리)]"""
    if old == new:
        return []
    ca, cb = CHUNK.split(old), CHUNK.split(new)
    out = []

    def note(chunk_a, chunk_b):
        chunk = chunk_a or chunk_b
        match = CHUNK_ID.match(chunk)
        name = match.group(1) if match else "(문서 머리)"
        i = next((i for i, (p, q) in enumerate(zip(chunk_a, chunk_b)) if p != q), min(len(chunk_a), len(chunk_b)))
        out.append(("html:#" + re.sub(r"\d{2,}", "N", name), "html", name, chunk_a[max(0, i - 60):i + 100], chunk_b[max(0, i - 60):i + 100]))

    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, ca, cb, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        left, right = ca[i1:i2], cb[j1:j2]
        for k in range(max(len(left), len(right))):
            p, q = (left[k] if k < len(left) else ""), (right[k] if k < len(right) else "")
            if p != q:
                note(p, q)
    return out


names, other = sorted(names_in(a)), names_in(b)
missing = sorted(set(names) ^ other)
compared = identical = 0
whitespace_only, expected_snaps, bad_snaps = [], [], []
unexpected = collections.defaultdict(lambda: {"kinds": collections.Counter(), "snaps": set(), "example": None})
intended = collections.defaultdict(lambda: {"kinds": collections.Counter(), "snaps": set()})
for name in names:
    if name not in other:
        continue
    compared += 1
    x = json.load(open(os.path.join(a, name)))
    y = json.load(open(os.path.join(b, name)))
    if x == y:
        identical += 1
        continue
    diffs = element_diffs(x, y)
    html_x, html_y = (re.sub(r">\s+<", "><", clean_html(s["html"])) for s in (x, y))
    diffs += html_diffs(html_x, html_y)
    if not diffs:
        if x["html"] == y["html"]:
            identical += 1
        elif clean_html(x["html"]) == clean_html(y["html"]):
            expected_snaps.append(name)     # --strip·--mask로 가린 것만 달랐다
        else:
            whitespace_only.append(name)
        continue
    whole = bool(allow and allow.search(name))
    bad = False
    for fam, kind, path, old, new in diffs:
        if whole or (expect and expect.search(fam)):
            intended[fam]["kinds"][kind] += 1
            intended[fam]["snaps"].add(name)
            continue
        bad = True
        entry = unexpected[fam]
        entry["kinds"][kind] += 1
        entry["snaps"].add(name)
        if entry["example"] is None:
            entry["example"] = (name, kind, path, old, new)
    (bad_snaps if bad else expected_snaps).append(name)


def line(fam, entry):
    kinds = " ".join(f"{kind} {count}" for kind, count in sorted(entry["kinds"].items()))
    return f"{fam}  [{kinds}]  {len(entry['snaps'])} snapshots"


for fam, entry in sorted(unexpected.items(), key=lambda item: -len(item[1]["snaps"]))[:40]:
    print("DIFF", line(fam, entry))
    name, kind, path, old, new = entry["example"]
    print(f"     e.g. {name} {kind} {path}\n          {old!r}\n       -> {new!r}")
if len(unexpected) > 40:
    print(f"DIFF … and {len(unexpected) - 40} more families")
if intended:
    print("intended changes:")
    for fam, entry in sorted(intended.items(), key=lambda item: -len(item[1]["snaps"]))[:30]:
        print("  ", line(fam, entry))
    if len(intended) > 30:
        print(f"   … and {len(intended) - 30} more families")
print(f"compared {compared} snapshots, identical {identical}, different {len(bad_snaps)}, expected-change {len(expected_snaps)}, "
      f"whitespace-only {len(whitespace_only)}, only-one-side {len(missing)} {missing[:5]}")
sys.exit(1 if bad_snaps or missing else 0)
