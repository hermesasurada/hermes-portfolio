#!/bin/bash
# 조회 API 대조. usage: api.sh base | api.sh check [허용할 경로 접두사...]
#   base  — 기준 커밋 코드로 다섯 시각(한국 장중=전체, 주말·미국 장중·미국 장외·한국 애프터마켓=가벼운 묶음)을 기록
#   check — 작업 폴더 코드로 같은 기록을 만들고 기준과 대조. 접두사(예: /api/schedule)를 주면 그 경로의 차이는 허용
source "$(dirname "$0")/lib.sh"
need_setup
record_one() {   # 쪽(base|new) 코드폴더 이름 고정시각 [환경변수...]
  local side=$1 code=$2 label=$3 frozen=$4; shift 4
  fresh_home
  env "$@" "$PY" -W ignore "$GOLDEN_DIR/record_api.py" "$code" "$WORK/home" "$WORK/api_${side}_$label" "$frozen" 2>>"$WORK/api_$side.err" | tail -1
}
record() {       # 쪽 코드폴더
  : > "$WORK/api_$1.err"
  record_one "$1" "$2" t1 "$(utc_time 01:30:00)" GOLDEN_SLOT=kr-open
  record_one "$1" "$2" t0 "$(weekend_time)" GOLDEN_SLOT=weekend GOLDEN_NOWAIT=1 GOLDEN_LIGHT=1
  record_one "$1" "$2" t2 "$(utc_time 15:30:00)" GOLDEN_SLOT=us-open GOLDEN_LIGHT=1
  record_one "$1" "$2" t3 "$(utc_time 22:00:00)" GOLDEN_SLOT=us-after GOLDEN_LIGHT=1
  record_one "$1" "$2" t4 "$(utc_time 08:00:00)" GOLDEN_SLOT=kr-after GOLDEN_LIGHT=1
}
case "${1:-}" in
  base) rm -rf "$WORK"/api_base_t*; record base "$WORK/base" ;;
  check)
    shift
    rm -rf "$WORK"/api_new_t*; copy_repo new_api; record new "$WORK/new_api"
    rc=0
    for t in t1 t0 t2 t3 t4; do
      echo "== $t"; "$PY" "$GOLDEN_DIR/diff_api.py" "$WORK/api_base_$t" "$WORK/api_new_$t" "$@" || rc=1
    done
    exit $rc ;;
  *) echo "usage: api.sh base | api.sh check [허용할 경로 접두사...]" >&2; exit 2 ;;
esac
