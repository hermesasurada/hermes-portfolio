#!/bin/bash
# 대조 준비: 운영 DB·로고·증류 파일을 작업 폴더로 복사하고, 비교 기준이 될 커밋을 따로 체크아웃한다.
# usage: setup.sh [기준 커밋(기본 HEAD)]   — 코드를 고치기 전에 돌린다.
source "$(dirname "$0")/lib.sh"
base_commit=${1:-HEAD}
mkdir -p "$WORK/seed/.hermes/data" "$WORK/seed/.hermes/vault-enrich/unified" || exit 1
"$PY" - "$WORK" <<'PY'
import datetime, os, shutil, sqlite3, sys
work = sys.argv[1]
home = os.path.expanduser("~/.hermes")
source = sqlite3.connect("file:" + home + "/data/stock_history.db?mode=ro", uri=True)
target_path = work + "/seed/.hermes/data/stock_history.db"
if os.path.exists(target_path):
    os.remove(target_path)
target = sqlite3.connect(target_path)
source.backup(target)
last = target.execute("SELECT MAX(date) FROM daily_prices").fetchone()[0]
target.close(); source.close()
shutil.copytree(home + "/data/portfolio_v2", work + "/seed/.hermes/data/portfolio_v2", dirs_exist_ok=True)
for rel in ("vault-enrich/unified/company-events.latest.json", "vault-enrich/etf_holdings.json"):
    if os.path.exists(home + "/" + rel):
        shutil.copy2(home + "/" + rel, work + "/seed/.hermes/" + rel)
# 기준일 = 사본의 마지막 가격일과 오늘 중 늦은 날 다음에 오는 첫 월요일('오늘'이 데이터보다 앞서지 않게)
day = max(datetime.date.fromisoformat(last), datetime.date.today()) + datetime.timedelta(days=1)
while day.weekday() != 0:
    day += datetime.timedelta(days=1)
open(work + "/day.txt", "w").write(day.isoformat())
print("seed copied, last price", last, "frozen day", day)
PY
[ $? -eq 0 ] || exit 1
git -C "$REPO" worktree remove --force "$WORK/base" 2>/dev/null
git -C "$REPO" worktree prune
git -C "$REPO" worktree add --detach "$WORK/base" "$base_commit" >/dev/null || exit 1
echo "base: $(git -C "$WORK/base" log --oneline -1)"
echo "work: $WORK ($(du -sh "$WORK" | cut -f1))"
