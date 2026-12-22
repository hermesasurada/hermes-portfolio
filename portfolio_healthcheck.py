#!/usr/bin/env python3
"""포트폴리오 수집 파이프라인 일일 점검 — no_agent cron이 stdout을 Telegram으로
전달한다. 실제 문제가 있을 때만 ⚠️ 요약을 출력하고, 정상일 때는 침묵한다.

점검 항목 (DB 흔적만 읽음 — load_collection_diagnostics 재사용. 야후를 부르는 것은 한국 종가 대조 하나뿐):
- 배당 수집 실패: 시도한 모든 소스가 실패한 경우만
- 펀더멘털·기술지표·배당·분할 캐시 최신성
- 실적일 수집 최신성
- 가격 정체: 전체 최신일 대비 4일 초과 뒤처진 종목
- 실시간·일배치 가격 수집 중단/0건: collector_runs 'price', 'price-daily'
- 배당 배치 소요 시간: 평소보다 크게 길어진 실행(dividend_run_problems)
- 한국 종가 대조: 최근 거래일의 DB 종가가 야후 원래 종가와 다른 날, 한 달 내내 어긋난 종목(kr_close_problems)
- 시세 소스 실패 누적: 최근 24시간에 수집을 못 한 분 단위 실행 수(quote_source_misses)
"""
from __future__ import annotations

import sqlite3
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from portfolio_core.db import connect
from portfolio_core.fundamentals import STATS_CACHE_VERSION
from portfolio_core.kr_raw_prices import fetch_yahoo_kr_closes
from portfolio_core.paths import KST
from portfolio_core.queries import load_collection_diagnostics
from portfolio_core.technical_stats import TECHNICAL_CACHE_VERSION
from portfolio_core.tickers import asset_class

PRICE_RUN_MAX_AGE_HOURS = 36  # 주말 고려 — 평일 수집이 이보다 오래 멈추면 이상 (구 단일 키 폴백용)
DAILY_PRICE_RUN_MAX_AGE_HOURS = 48
# 시장별 정상 휴장 공백을 반영한 중단 임계(시간):
# - crypto: 24/7 분 단위 → 12h
# - overseas 실시간: 월 00:00 ~ 토 09:59 KST (주말 공백 최대 ~39h) → 48h
# - kr 실시간: 평일 09:00 ~ 18:59 KST (금 18:59 → 월 08:45 = ~62h) → 72h
# - kr 일배치: 평일 20:00 KST (금 20:00 → 월 08:45 = ~61h) → 72h
# - overseas 일배치: 화~토 10:05 KST (토 10:05 → 화 08:45 = ~71h) → 84h
PRICE_RUN_SCOPES = (
    ("overseas", "해외", 48),
    ("kr", "한국", 72),
    ("crypto", "코인", 12),
)
DAILY_PRICE_RUN_SCOPES = (
    ("overseas", "해외", 84),
    ("kr", "한국", 72),
)
# 배당·분할 캐시는 매일 07:17 배치가 전 종목을 확인한다(캐시 기준 12시간, 미국 종목은 Polygon 선언 피드 대조).
# 08:45 점검 때 정상이면 2시간 이내이고, 하루가 통째로 빠지면 다음 날 점검(약 49시간)에서 걸린다.
# 예전 60시간은 '24시간 기준 탓에 하루 걸러 갱신'을 정상으로 받아 주던 값이다(2026-12-13 수정).
# 30시간 아래로 낮추면 피드 실패로 전 종목을 종목별로 받는 날(약 90분, 08:45를 넘김) 거짓 경보가 난다.
DAILY_CACHE_MAX_AGE_HOURS = 36
MARKET_CACHE_MAX_AGE_HOURS = 120  # 주말·휴장 뒤 첫 일배치 전까지 허용
# 시세 소스(야후·네이버)가 실패해 못 받은 분 단위 실행이 최근 24시간에 이만큼 쌓이면 알린다.
# 몇 분짜리 일시 오류는 평소에도 있어(2026-11-29~12-12 로그: 하루 0~16회) 알리지 않고, 12-10(49회) 같은 날만 걸린다.
QUOTE_MISS_ALERT_RUNS = 30


def _run_age_hours(updated_at: str | None) -> float | None:
    """collector_runs.updated_at은 ISO+타임존 형식 ('2026-06-11T11:00:29...+00:00')."""
    if not updated_at:
        return None
    try:
        ts = datetime.fromisoformat(updated_at)
    except ValueError:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=KST)
    return (datetime.now(KST) - ts).total_seconds() / 3600


def _issue_summary(label: str, rows: list[dict]) -> str:
    tickers = ", ".join(str(item["ticker"]) for item in rows[:8])
    more = f" 외 {len(rows) - 8}건" if len(rows) > 8 else ""
    return f"{label} {len(rows)}건: {tickers}{more}"


def _older_than(value: str | None, max_age_hours: float) -> bool:
    age = _run_age_hours(value)
    return age is None or age > max_age_hours


def _awaiting_first_daily_run(row: dict) -> bool:
    """신규 종목은 등록 후 다음 배당 배치까지 누락 경고를 유예한다."""
    if row.get("fetched_at"):
        return False
    try:
        added = date.fromisoformat(str(row.get("added_date") or ""))
    except ValueError:
        return False
    return (datetime.now(KST).date() - added).days <= 1


def _check_run_group(
    problems: list[str],
    label: str,
    legacy_key: str,
    scoped_runs: dict[str, dict | None],
    legacy_run: dict | None,
    scope_specs: tuple[tuple[str, str, float], ...],
    legacy_max_age_hours: float,
) -> None:
    present_scopes = [spec for spec in scope_specs if scoped_runs.get(spec[0]) is not None]
    if present_scopes:
        for scope, scope_label, max_age in present_scopes:
            run = scoped_runs[scope]
            age = _run_age_hours(run["updated_at"])
            if age is None or age > max_age:
                age_text = f"{age:.0f}시간 전" if age is not None else "시각 파싱 불가"
                problems.append(f"{label}({scope_label}) 중단 의심 — 마지막 실행 {age_text} ({run['updated_at']})")
            elif int(run["item_count"] or 0) == 0:
                problems.append(f"{label}({scope_label}) 결과 0건 ({run['updated_at']})")
            else:
                stage_errors = (run.get("meta") or {}).get("stage_errors") or []
                if stage_errors:
                    problems.append(
                        f"{label}({scope_label}) 단계 오류 {len(stage_errors)}건: {', '.join(map(str, stage_errors[:5]))}"
                    )
        # 일부 시장만 아직 첫 기록 전(배포 직후 전환기)이라면 구 단일 키 신선도도 함께 확인한다.
        if len(present_scopes) == len(scope_specs):
            return
    age = _run_age_hours(legacy_run["updated_at"]) if legacy_run else None
    if age is None:
        problems.append(f"{label} 기록 없음 (collector_runs: {legacy_key})")
    elif age > legacy_max_age_hours:
        problems.append(f"{label} 중단 의심 — 마지막 실행 {age:.0f}시간 전 ({legacy_run['updated_at']})")
    elif int(legacy_run["item_count"] or 0) == 0:
        problems.append(f"{label} 결과 0건 ({legacy_run['updated_at']})")


# 배당 배치는 정상일 때 20분 안팎이다. 2026-12-17부터 소스 하나가 응답을 멈춰 매일 약 11분씩 늘었는데(24 → 78분)
# 결과는 모두 성공이라 엿새 동안 드러나지 않았다. 선언 피드 실패로 전 종목을 받는 날(약 90분)도 알린다.
DIVIDEND_RUN_MAX_MINUTES = 40


def dividend_run_problems(run: dict | None) -> list[str]:
    seconds = ((run or {}).get("meta") or {}).get("elapsed_seconds")
    if not seconds or seconds <= DIVIDEND_RUN_MAX_MINUTES * 60:
        return []
    return [f"배당 수집이 {seconds / 60:.0f}분 걸림(기준 {DIVIDEND_RUN_MAX_MINUTES}분) — 응답이 느린 소스 확인 ({run['updated_at']})"]


# 한국 종가 대조(2026-12-22): 9/14 애프터마켓 개장 뒤 석 달 동안 저녁 가격이 종가로 저장됐는데 아무 점검에도 안 걸렸다.
# 야후도 한 종목이 며칠 틀리는 일이 있어(207940.KS 2026-09-22~10-01), ① 최근 일주일 안 같은 날 여러 종목이 어긋나거나
# ② 한 종목이 최근 한 달에 10거래일 넘게 어긋날 때만 알린다. ②는 새 종목 이력의 단위가 틀려 일배치 가격과
# 이어지지 않는 경우다(12-02·12-14 등록 ETF 7종목) — 이력이 한 달 안에 어긋나 있으면 등록 다음 날 걸린다.
KR_CLOSE_LOOKBACK_DAYS = 7
KR_CLOSE_TOLERANCE = 0.002
KR_CLOSE_ALERT_TICKERS = 4
KR_SEAM_LOOKBACK_DAYS = 28
KR_SEAM_ALERT_DAYS = 10


def kr_close_problems(conn: sqlite3.Connection, fetch=fetch_yahoo_kr_closes) -> list[str]:
    today = datetime.now(KST).date()
    rows = conn.execute(
        """
        SELECT p.ticker, p.date, p.close FROM daily_prices p JOIN tickers t ON t.ticker = p.ticker
        WHERE t.category = 'kr' AND p.close > 0 AND p.date >= ? AND p.date < ?
        """,
        ((today - timedelta(days=KR_SEAM_LOOKBACK_DAYS)).isoformat(), today.isoformat()),
    ).fetchall()
    if not rows:
        return []
    yahoo = fetch(sorted({row["ticker"] for row in rows}), period="1mo")
    if not any(yahoo.values()):
        return ["한국 종가 대조를 못 했다 — 야후 응답 없음"]
    recent = (today - timedelta(days=KR_CLOSE_LOOKBACK_DAYS)).isoformat()
    by_day: dict[str, list[str]] = {}
    by_ticker: dict[str, int] = {}
    for row in rows:
        reference = yahoo.get(row["ticker"], {}).get(row["date"])
        if reference and abs(float(row["close"]) / reference - 1) > KR_CLOSE_TOLERANCE:
            by_ticker[row["ticker"]] = by_ticker.get(row["ticker"], 0) + 1
            if row["date"] >= recent:
                by_day.setdefault(row["date"], []).append(row["ticker"])
    problems = [
        f"한국 종가가 야후와 다름 {day}: {len(tickers)}종목 ({', '.join(sorted(tickers)[:5])}{' 등' if len(tickers) > 5 else ''})"
        for day, tickers in sorted(by_day.items()) if len(tickers) >= KR_CLOSE_ALERT_TICKERS
    ]
    seams = [{"ticker": ticker} for ticker, days in sorted(by_ticker.items()) if days >= KR_SEAM_ALERT_DAYS]
    if seams:
        problems.append(_issue_summary(f"한국 종가 이력이 최근 한 달 {KR_SEAM_ALERT_DAYS}거래일 이상 야후와 다름", seams))
    return problems


def quote_miss_problems(conn: sqlite3.Connection) -> list[str]:
    since = (datetime.now(KST) - timedelta(hours=24)).strftime("%Y-%m-%d %H")
    try:
        rows = conn.execute(
            """
            SELECT source, SUM(misses) AS misses,
                   (SELECT last_error FROM quote_source_misses latest
                    WHERE latest.source = m.source AND latest.hour >= ?
                    ORDER BY latest.hour DESC LIMIT 1) AS last_error
            FROM quote_source_misses m
            WHERE hour >= ?
            GROUP BY source
            ORDER BY source
            """,
            (since, since),
        ).fetchall()
    except sqlite3.OperationalError:   # 수집기가 아직 표를 만들기 전
        return []
    return [
        f"시세 수집 실패({row['source']}) 최근 24시간 {int(row['misses'])}회 — 마지막 오류: {row['last_error'] or '-'}"
        for row in rows
        if int(row["misses"] or 0) >= QUOTE_MISS_ALERT_RUNS
    ]


def check() -> list[str]:
    with connect() as conn:
        diag = load_collection_diagnostics(conn)
        quote_misses = quote_miss_problems(conn)
        kr_closes = kr_close_problems(conn)
        fundamentals = [dict(row) for row in conn.execute(
            """
            SELECT t.ticker, t.name, s.version, s.fetched_at, s.source
            FROM tickers t
            LEFT JOIN ticker_stats_cache s ON s.ticker = t.ticker
            WHERE t.category IN ('kr', 'overseas')
            ORDER BY t.ticker
            """
        ).fetchall()]
        technicals = [dict(row) for row in conn.execute(
            """
            SELECT t.ticker, s.version, s.computed_at, s.price_count
            FROM tickers t
            LEFT JOIN ticker_technical_stats_cache s ON s.ticker = t.ticker
            WHERE t.category IN ('fx', 'crypto', 'overseas', 'kr', 'index')
            ORDER BY t.ticker
            """
        ).fetchall()]
        earnings = [dict(row) for row in conn.execute(
            """
            SELECT ticker, name, next_earnings_date, earnings_updated_at
            FROM tickers
            WHERE category IN ('kr', 'overseas')
            ORDER BY ticker
            """
        ).fetchall()]
        dividends = [dict(row) for row in conn.execute(
            """
            SELECT t.ticker, t.added_date, c.fetched_at, c.status
            FROM tickers t
            LEFT JOIN ticker_dividend_cache c ON c.ticker = t.ticker
            WHERE t.category IN ('kr', 'overseas')
            ORDER BY t.ticker
            """
        ).fetchall()]
        splits = [dict(row) for row in conn.execute(
            """
            SELECT t.ticker, t.added_date, c.fetched_at, c.status
            FROM tickers t
            LEFT JOIN ticker_split_cache c ON c.ticker = t.ticker
            WHERE t.category IN ('kr', 'overseas')
            ORDER BY t.ticker
            """
        ).fetchall()]

    problems: list[str] = []
    errors = diag["dividend_errors"]
    if errors:
        tickers = ", ".join(item["ticker"] for item in errors[:8])
        more = f" 외 {len(errors) - 8}건" if len(errors) > 8 else ""
        problems.append(f"배당 수집 실패 {len(errors)}건: {tickers}{more}")

    fundamental_issues = [
        row for row in fundamentals
        if row["version"] != STATS_CACHE_VERSION
        or row["source"] in (None, "unknown")
        or _older_than(row["fetched_at"], MARKET_CACHE_MAX_AGE_HOURS)
    ]
    if fundamental_issues:
        problems.append(_issue_summary("펀더멘털 캐시 지연/누락", fundamental_issues))

    technical_issues = [
        row for row in technicals
        if row["version"] != TECHNICAL_CACHE_VERSION
        or not row["price_count"]
        or _older_than(row["computed_at"], MARKET_CACHE_MAX_AGE_HOURS)
    ]
    if technical_issues:
        problems.append(_issue_summary("기술지표 캐시 지연/누락", technical_issues))

    stock_earnings = [
        row for row in earnings
        if asset_class(row["ticker"], row["name"] or "") == "stock"
    ]
    earnings_stale = [
        row for row in stock_earnings
        if _older_than(row["earnings_updated_at"], MARKET_CACHE_MAX_AGE_HOURS)
    ]
    if earnings_stale:
        problems.append(_issue_summary("실적일 조회 지연/누락", earnings_stale))

    dividend_stale = [
        row for row in dividends
        if not _awaiting_first_daily_run(row)
        and _older_than(row["fetched_at"], DAILY_CACHE_MAX_AGE_HOURS)
    ]
    if dividend_stale:
        problems.append(_issue_summary("배당 캐시 지연/누락", dividend_stale))

    split_issues = [
        row for row in splits
        if str(row["status"] or "").startswith("error:")
        or (
            not _awaiting_first_daily_run(row)
            and _older_than(row["fetched_at"], DAILY_CACHE_MAX_AGE_HOURS)
        )
    ]
    if split_issues:
        problems.append(_issue_summary("주식분할 캐시 지연/실패", split_issues))

    stale = diag["stale_prices"]
    if stale:
        tickers = ", ".join(item["ticker"] for item in stale[:8])
        more = f" 외 {len(stale) - 8}건" if len(stale) > 8 else ""
        problems.append(f"가격 정체(4일+) {len(stale)}건: {tickers}{more}")

    _check_run_group(
        problems,
        "가격 수집",
        "price",
        diag.get("price_runs") or {},
        diag["price_run"],
        PRICE_RUN_SCOPES,
        PRICE_RUN_MAX_AGE_HOURS,
    )
    _check_run_group(
        problems,
        "가격 일배치",
        "price-daily",
        diag.get("daily_price_runs") or {},
        diag["daily_price_run"],
        DAILY_PRICE_RUN_SCOPES,
        DAILY_PRICE_RUN_MAX_AGE_HOURS,
    )

    problems.extend(dividend_run_problems(diag["dividend_run"]))
    problems.extend(quote_misses)
    problems.extend(kr_closes)
    return problems


def main(_argv: list[str]) -> int:
    problems = check()
    today = datetime.now(KST).strftime("%Y-%m-%d")
    if problems:
        print(f"⚠️ 포트폴리오 수집 점검 ({today}) — {len(problems)}건")
        for line in problems:
            print(f"- {line}")
        print("\n상세: 대시보드 ? 버튼 → 수집 진단")
    # 정상일 때는 --heartbeat가 전달되더라도 침묵한다.
    # stdout이 비어 있어야 no_agent cron이 Telegram 메시지를 보내지 않는다.
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
