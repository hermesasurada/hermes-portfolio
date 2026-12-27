#!/bin/bash
# 수집·쓰기 경로 대조. usage: collect.sh base | collect.sh check [허용할 단계 이름...]
#   두 시각(미국 장중, 한국 장 마감 무렵)으로 수집기·점검·가격 보정·쓰기 API를 돌려 단계별 출력과 전 테이블을 대조한다.
source "$(dirname "$0")/lib.sh"
need_setup
record() {   # 쪽(base|new) 코드폴더
  local side=$1 code=$2 label frozen
  for slot in "t2 15:30:00" "t5 06:45:00"; do
    label=${slot%% *}; frozen=$(utc_time "${slot##* }")
    fresh_home
    "$PY" -W ignore "$GOLDEN_DIR/record_collect.py" "$code" "$WORK/home" "$WORK/collect_${side}_$label.json" "$frozen" 2>"$WORK/collect_${side}_$label.err" | tail -1
  done
}
case "${1:-}" in
  base) record base "$WORK/base" ;;
  check)
    shift
    copy_repo new_collect; record new "$WORK/new_collect"
    rc=0
    for t in t2 t5; do
      echo "== $t"; "$PY" "$GOLDEN_DIR/diff_collect.py" "$WORK/collect_base_$t.json" "$WORK/collect_new_$t.json" "$@" || rc=1
    done
    exit $rc ;;
  *) echo "usage: collect.sh base | collect.sh check [허용할 단계 이름...]" >&2; exit 2 ;;
esac
