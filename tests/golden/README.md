# 전후 대조 도구

리팩토링처럼 **동작을 바꾸지 않아야 하는 변경**을 확인한다. 운영 DB 사본과 고정 시각, 가짜 외부 응답으로
고치기 전 코드와 고친 코드를 같은 조건에서 돌려 결과를 통째로 비교한다. `tests/run_all.sh`에는 들어 있지 않다
(수 분~수십 분, 운영 DB 사본이 필요하다).

기능을 바꾸는 변경에도 쓴다 — 바뀌어야 할 곳을 `허용`으로 넘기면 그 밖에서 달라진 것만 실패로 나온다.

## 순서

```bash
tests/golden/setup.sh            # 1) 고치기 전에: DB·로고 사본을 뜨고 지금 커밋을 기준으로 체크아웃
tests/golden/api.sh base         # 2) 기준 기록 (조회 API, 약 6분)
tests/golden/collect.sh base     #    기준 기록 (수집·쓰기, 약 5분)
tests/golden/screens.sh base lists-a lists-b charts touch   # 기준 기록 (화면, 묶음마다 10~40분 — 따로 띄워 동시에 돌려도 된다)
# 3) 코드를 고친다
tests/golden/api.sh check        # 4) 대조 — different 0 이어야 한다
tests/golden/collect.sh check
tests/golden/screens.sh check lists-a lists-b charts touch
tests/golden/teardown.sh         # 5) 정리(사본과 기록 삭제)
```

- 일부러 바꾼 곳은 허용한다: `api.sh check /api/schedule`, `collect.sh check quotes-crypto`,
  `screens.sh check lists-a --expect '#detailTableWrap|#holdings'`. 출력의 `expected-change`가 그 건수다.
- 화면은 달라진 요소를 묶음(가장 가까운 id 조상 ~ 그 요소)으로 모아 보여 준다. 묶음 이름을 보고 의도한 것이면 `--expect`에
  더하고 `screens.sh diff L --expect '…'`로 대조만 다시 한다(기록은 다시 하지 않는다). 옵션:
  `--expect`(묶음 이름) · `--allow`(스냅샷 이름) · `--strip`(새로 넣은 마크업을 DOM 문자열에서 지움) · `--mask`(일부러 바꾼 값을 가림).
- API 응답 모양을 화면과 함께 바꿨으면 `screens.sh check … --own /api/schedule`: 그 API만 새 화면 몫으로 따로 받는다
  (옛 화면은 기록해 둔 옛 응답, 새 화면은 지금 운영 서버의 새 응답 — 운영 서버가 새 코드로 떠 있어야 한다).
- 화면을 기록하는 동안 작업 폴더의 `portfolio_static/`과 `tests/golden/driver.js`·`screens.sh`를 고치지 않는다(새 화면 서버가
  작업 폴더 파일을 그대로 내보내고, bash는 실행 중인 스크립트 파일을 다시 읽는다).
- 작업 폴더는 `$GOLDEN_WORK`(기본 `$TMPDIR/portfolio-golden`). 운영 DB 사본과 계좌 금액이 든 기록이 수 GB 쌓이므로
  저장소 밖에 두고, 끝나면 `teardown.sh`로 지운다.
- 기준 커밋을 바꾸려면 `setup.sh <커밋>`을 다시 돌리고 기준 기록을 다시 만든다.

- 기록이 덜 된 채로 통과하지 않는다: 기준에만 있는 API 응답(없앤 경로, 중간에 끊긴 기록)은 실패, 수집 기록 파일이 안 생기면 실패,
  화면 묶음은 시작할 때 그 묶음의 지난 스냅샷을 지우고 끝까지 돌지 못하면(브라우저 종료·시나리오 중단) 실패다.
  이 안전장치는 `tests/test_golden_tools.py`가 확인한다(`run_all.sh`에 들어 있다).

## 무엇을 비교하나

| 스크립트 | 돌리는 것 | 비교하는 것 |
|---|---|---|
| `api.sh` | GET 경로 전부(종목·계좌·기간 조합 약 7,500개)를 한국 장중에, 주요 경로를 주말·미국 장중·미국 장외·한국 애프터마켓에 | 응답 JSON(키 순서 포함) |
| `collect.sh` | 분 단위 수집(성공·일시 실패·차단·물러남), 일배치(한국·해외·배당 전용), 아침 점검, 가격 보정(분할 단절·튐 시험 종목), 쓰기 API | 단계마다 반환값·출력·전 테이블 체크섬 |
| `screens.sh` | 머리 없는 Chrome으로 폭 8종 + 다크의 목록·팝업, 차트 종류·보조지표·기간·단위 조합, 차트 가리킴·구간 끌기·마커·터치 | DOM, 계산된 스타일, 위치 |

## 알아 둘 것

- **대역으로 바꾸는 이름을 없애면 대조가 안 된다.** `record_collect.py` 머리에 목록이 있다(야후 묶음 시세, 네이버 폴링,
  배당 소스 조회 등). 리팩토링으로 이름을 바꾸면 기준 쪽과 고친 쪽 모두에서 통하는 이름으로 대역을 걸어야 한다.
- 시각은 `freeze.py`가 `datetime`을 바꿔 고정한다. SQL의 `CURRENT_TIMESTAMP`는 고정되지 않아 결과에서 가린다.
- 화면 기록은 전환 효과와 스크롤이 끝난 뒤에 찍는다(`driver.js`의 `settle`). 그래도 원래 코드가 실행마다 다르게 그리는 곳은
  차이로 나온다 — 같은 쪽을 두 번 돌려 흔들리는지 확인한다(성과 화면의 첫 그림 높이가 그랬다. 2026-12-27에 원인을 고쳤다).
- 상속되는 CSS 변수(`--ticker-name-width` 등)를 바꾸면 그 아래 모든 요소의 스타일이 달라졌다고 나온다(계산된 스타일에 변수가 들어 있다).
- 화면 쪽 API 응답은 처음 볼 때 운영 서버(8765)에서 받아 `api_cache`에 적고 양쪽이 나눠 쓴다. 쓰기 요청은 막는다.
- `screens.sh audit`은 대조가 아니라 조사다: 잘린 글자, 좁은 화면의 작은 터치 영역(28px 미만), 10px 미만 글자, 가로 넘침.
