#!/bin/bash
# 화면 대조. usage: screens.sh base <묶음...> | screens.sh check <묶음...> [--own 경로] [대조 옵션] | screens.sh audit
#   묶음: lists-a lists-b(목록·팝업, 스타일 포함) · charts(차트 조합) · touch(차트 조작) · smoke
#   base  — 기준 커밋의 정적 파일로 기록. API 응답은 처음 볼 때 운영 서버(8765)에서 받아 적어 두고 양쪽이 나눠 쓴다.
#   check — 작업 폴더의 정적 파일로 기록하고 기준과 대조. 대조 옵션(--allow·--expect·--strip·--mask)은 diff_screens.py 참고.
#           --own /api/schedule 처럼 주면 그 API는 새 화면 몫으로 따로 받는다(응답 모양을 화면과 함께 바꿨을 때).
#           새 화면 서버가 이미 떠 있으면 --own이 먹지 않으니 screens.sh stop 뒤에 돌린다.
#   diff  — 기록해 둔 두 벌을 다시 대조만 한다: screens.sh diff <L|C|X> [대조 옵션]
#   audit — 지금 화면의 잘린 글자·작은 터치 영역 조사(snap_new/__audit_<폭>.json)
# 머리 없는 Chrome을 쓴다. 묶음은 동시에 돌려도 된다(Chrome 프로필이 묶음마다 따로다).
source "$(dirname "$0")/lib.sh"
need_setup
[ -x "$CHROME" ] || { echo "Chrome이 없습니다: $CHROME (GOLDEN_CHROME으로 지정)" >&2; exit 2; }

serve() {   # 쪽(old|new) 정적폴더 포트 [따로 받을 API 경로] — 이미 떠 있으면 그대로 쓴다
  curl -s -o /dev/null "http://127.0.0.1:$3/__driver.html" && return
  GOLDEN_OWN="${4:-}" nohup "$PY" "$GOLDEN_DIR/replay_server.py" "$2" "$3" "$WORK" "$1" >"$WORK/server_$1.log" 2>&1 &
  for _ in 1 2 3 4 5 6 7 8 9 10; do sleep 0.3; curl -s -o /dev/null "http://127.0.0.1:$3/__driver.html" && return; done
  echo "replay server($1) did not start" >&2; exit 1
}
run_plan() {   # 쪽 포트 묶음
  local side=$1 port=$2 plan=$3 done_file="$WORK/snap_$1/__done_$3.json"
  rm -f "$done_file"
  "$CHROME" --headless=new --disable-gpu --no-first-run --no-default-browser-check \
    --disable-background-timer-throttling --disable-renderer-backgrounding --disable-backgrounding-occluded-windows \
    --window-size=2000,1250 --user-data-dir="$WORK/chrome_${side}_$plan" \
    "http://127.0.0.1:$port/__driver.html?plan=$plan" >"$WORK/chrome_${side}_$plan.log" 2>&1 &
  local pid=$!
  for _ in $(seq 1 5400); do
    [ -f "$done_file" ] && break
    kill -0 $pid 2>/dev/null || { echo "chrome exited early ($plan)"; break; }
    sleep 2
  done
  kill $pid 2>/dev/null; wait $pid 2>/dev/null
  rm -rf "$WORK/chrome_${side}_$plan"
  # 끝까지 돈 묶음만 성공이다. 브라우저가 죽었거나 시나리오가 중간에 멈추면 실패 — 그 기록으로 대조하면 안 된다.
  "$PY" -c "
import json, sys
try:
    d = json.load(open(sys.argv[1]))
except Exception:
    print(sys.argv[2] + ': no result (브라우저가 끝내지 못했다)'); sys.exit(1)
print(sys.argv[2], d['state'], d['count'], 'snapshots,', len(d['errors']), 'missing elements')
sys.exit(0 if d['state'] == 'finished' else 1)" "$done_file" "$plan"
}
prefix_of() { case "$1" in lists-*|smoke) echo L ;; charts) echo C ;; touch) echo X ;; esac; }

mode=${1:-}; shift
case "$mode" in
  base)
    serve old "$WORK/base/portfolio_static" $OLD_PORT
    rc=0
    for plan in "$@"; do run_plan old $OLD_PORT "$plan" || rc=1; done
    [ $rc -eq 0 ] || echo "끝나지 않은 묶음이 있습니다 — 기준 기록을 다시 만드세요" >&2
    exit $rc ;;
  check)
    plans=(); opts=(); own=""
    while [ $# -gt 0 ]; do
      case "$1" in
        --own) own=$2; shift 2 ;;
        --*) opts+=("$1" "$2"); shift 2 ;;
        *) plans+=("$1"); shift ;;
      esac
    done
    serve new "$REPO/portfolio_static" $NEW_PORT "$own"
    rc=0
    for plan in "${plans[@]}"; do run_plan new $NEW_PORT "$plan" || rc=1; done
    [ $rc -eq 0 ] || echo "끝나지 않은 묶음이 있습니다 — 아래 대조 결과와 상관없이 실패입니다" >&2
    for prefix in $(for plan in "${plans[@]}"; do prefix_of "$plan"; done | sort -u); do
      "$PY" "$GOLDEN_DIR/diff_screens.py" "$WORK/snap_old" "$WORK/snap_new" "$prefix" "${opts[@]}" || rc=1
    done
    exit $rc ;;
  diff)
    prefix=$1; shift
    "$PY" "$GOLDEN_DIR/diff_screens.py" "$WORK/snap_old" "$WORK/snap_new" "$prefix" "$@" ;;
  audit)
    serve new "$REPO/portfolio_static" $NEW_PORT
    run_plan new $NEW_PORT audit || exit 1 ;;
  stop) pkill -f "$GOLDEN_DIR/replay_server.py"; echo "replay servers stopped" ;;
  *) echo "usage: screens.sh base|check <lists-a lists-b charts touch smoke...> [--own 경로] [대조 옵션] | diff <L|C|X> [대조 옵션] | audit | stop" >&2; exit 2 ;;
esac
