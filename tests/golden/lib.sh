# 대조 도구 공용 설정 — 다른 스크립트가 source 한다.
GOLDEN_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO=$(cd "$GOLDEN_DIR/../.." && pwd)
# 작업 폴더에는 운영 DB 사본과 기록이 쌓인다(수 GB, 계좌 금액 포함) — 저장소 밖에 둔다.
WORK=${GOLDEN_WORK:-${TMPDIR:-/tmp}/portfolio-golden}
PY=${PORTFOLIO_PYTHON:-/opt/homebrew/bin/python3}
CHROME=${GOLDEN_CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}
OLD_PORT=8801
NEW_PORT=8802

need_setup() {
  [ -f "$WORK/seed/.hermes/data/stock_history.db" ] && [ -d "$WORK/base" ] && [ -f "$WORK/day.txt" ] || {
    echo "먼저 tests/golden/setup.sh 를 돌리세요(작업 폴더: $WORK)" >&2; exit 2; }
  DAY=$(cat "$WORK/day.txt")
}

# 기록 중에도 작업 폴더를 고칠 수 있게 '고친 코드'는 사본에서 돌린다. $1 = 사본 이름
copy_repo() {
  rm -rf "$WORK/$1"; mkdir -p "$WORK/$1"
  rsync -a --exclude .git --exclude __pycache__ --exclude tests "$REPO/" "$WORK/$1/"
}

# 씨앗 홈을 같은 경로에 새로 복사한다(경로가 응답에 들어가므로 양쪽이 같아야 한다). 파일 시각도 그대로.
fresh_home() {
  rm -rf "$WORK/home"; cp -Rp "$WORK/seed" "$WORK/home"
}

# 고정 시각: 기준일(day.txt, 평일)의 한국 장중·미국 장중·미국 장외·한국 애프터마켓, 그리고 그 전 토요일
utc_time() { echo "${DAY}T$1+00:00"; }
weekend_time() { "$PY" -c "import datetime,sys; d=datetime.date.fromisoformat(sys.argv[1]); d-=datetime.timedelta(days=(d.weekday()+2)%7 or 7); print(f'{d}T00:30:00+00:00')" "$DAY"; }
