#!/bin/bash
# 대조 정리: 기준 체크아웃을 걷고 작업 폴더(DB 사본·기록)를 지운다.
source "$(dirname "$0")/lib.sh"
pkill -f "$GOLDEN_DIR/replay_server.py" 2>/dev/null
git -C "$REPO" worktree remove --force "$WORK/base" 2>/dev/null
git -C "$REPO" worktree prune
case "$WORK" in
  */portfolio-golden) rm -rf "$WORK" && echo "removed $WORK" ;;
  *) echo "작업 폴더 이름이 portfolio-golden이 아니라 지우지 않았습니다: $WORK" ;;
esac
