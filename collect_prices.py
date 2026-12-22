#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from portfolio_core.collectors import (
    CollectedPrice,
    fetch_kr_earnings_date,
    fetch_price,
    fetch_yahoo_earnings_date,
    fetch_yahoo_prices_batch,
    yahoo_batch_target,
)
from portfolio_core.collect_common import (
    DAILY_PRICE_SCOPE_CATEGORIES,
    collector_lock,
    daily_price_run_scopes,
    parse_categories,
)
from portfolio_core.corporate_actions import refresh_stock_splits
from portfolio_core.db import connect, ensure_dividend_tables, initialize_schema
from portfolio_core.dividend_refresh import refresh_dividend_events
from portfolio_core.dividend_history import refresh_dividend_growth_cache
from portfolio_core.dividend_streaks import refresh_dividend_streaks
from portfolio_core.performance_snapshots import rebuild_account_snapshots
from portfolio_core.fundamentals import fetch_fundamentals
from portfolio_core.hydration import fetch_new_ticker_history
from portfolio_core.price_store import (
    earnings_update_due_tickers,
    history_backfill_status,
    infer_category,
    load_watch,
    load_ticker_profiles,
    repair_split_adjusted_daily_prices,
    save_daily_prices,
    update_earnings_dates,
    update_collector_run,
)
from portfolio_core.technical_stats import refresh_technical_stats_cache
from portfolio_core.tickers import asset_class

# 신규 추적 종목 과거 이력 자동 백필: 이력이 이 행수 미만이고 아직 백필한 적
# 없으면 1회 전체 이력을 받아 채운다. (crypto/stock 지표 계산용)
HISTORY_BACKFILL_MIN_ROWS = 60
HISTORY_BACKFILL_CATEGORIES = ("fx", "crypto", "overseas", "kr", "index")


def backfill_new_tickers(categories: list[str], tickers: list[str] | None) -> tuple[int, list[str]]:
    target_categories = [c for c in categories if c in HISTORY_BACKFILL_CATEGORIES]
    if not target_categories:
        return 0, []
    watch = load_watch(categories=target_categories, tickers=tickers)
    category_of: dict[str, str] = {}
    for category in target_categories:
        for ticker in watch.get(category, []):
            category_of.setdefault(ticker, category)
    if not category_of:
        return 0, []
    status = history_backfill_status(category_of.keys())
    rows_saved = 0
    backfilled: list[str] = []
    for ticker, category in category_of.items():
        count, already = status.get(ticker, (0, False))
        if already or count >= HISTORY_BACKFILL_MIN_ROWS:
            continue
        try:
            rows, dividend_error = fetch_new_ticker_history(ticker, category)
        except Exception as exc:
            print(f"  x {ticker} backfill: {exc}")
            continue
        if dividend_error:
            print(f"  x {ticker} backfill dividends: {dividend_error}")
        if not rows:
            continue
        source = "fdr-backfill" if category == "kr" else "upbit-backfill" if category == "crypto" else "yf-backfill"
        saved = save_daily_prices(ticker, rows, source)
        if saved:
            rows_saved += saved
            backfilled.append(ticker)
            print(f"  ↺ backfilled {ticker}: {saved} history rows")
    return rows_saved, backfilled


def collect_prices(
    categories: list[str],
    tickers: list[str] | None,
    history_start: str | None,
) -> tuple[list[CollectedPrice], list[str]]:
    watch = load_watch(categories=categories, tickers=tickers)
    fetched: list[CollectedPrice] = []
    errors: list[str] = []
    batch_targets: list[tuple[str, str, str]] = []
    batched_tickers: set[str] = set()

    for category in categories:
        for ticker in watch.get(category, []):
            target = yahoo_batch_target(category, ticker)
            if target is None:
                continue
            batch_targets.append(target)
            batched_tickers.add(ticker)

    if batch_targets:
        try:
            batch_fetched, batch_errors = fetch_yahoo_prices_batch(batch_targets)
            fetched.extend(batch_fetched)
            for result in batch_fetched:
                print(
                    f"  + {result.ticker}: {result.price:,.4f} "
                    f"{result.currency} ({result.price_date}, {result.source})"
                )
            # 배치가 값을 못 준 종목은 개별 요청으로 되돌린다. 예전에는 배치가
            # 통째로 예외일 때만 폴백해서, 부분 실패분은 그날 가격이 조용히
            # 누락됐다. 최종 성패는 아래 개별 루프가 errors에 기록한다.
            for ticker in batch_errors:
                print(f"  ↺ {ticker} (yahoo batch): no price — 개별 재시도")
                batched_tickers.discard(ticker)
        except Exception as exc:
            failed = [target[0] for target in batch_targets]
            print(f"  x Yahoo batch ({len(failed)} tickers): {exc}")
            print("  ↺ falling back to individual Yahoo requests")
            batched_tickers.clear()

    for category in categories:
        for ticker in watch.get(category, []):
            if ticker in batched_tickers:
                continue
            try:
                result = fetch_price(category, ticker, history_start=history_start)
            except Exception as exc:
                print(f"  x {ticker} ({category}): {exc}")
                errors.append(ticker)
                continue
            if result is None:
                print(f"  x {ticker} ({category}): no price")
                errors.append(ticker)
                continue
            fetched.append(result)
            print(f"  + {result.ticker}: {result.price:,.4f} {result.currency} ({result.price_date}, {result.source})")

    return fetched, errors


def collect_earnings_dates(
    categories: list[str],
    tickers: list[str] | None,
    max_age_hours: float,
    force: bool = False,
) -> tuple[list[tuple[str, str | None]], list[str]]:
    if "overseas" not in categories and "kr" not in categories:
        return [], []
    watch = load_watch(categories=["overseas", "kr"], tickers=tickers)
    overseas_tickers = watch.get("overseas", []) if "overseas" in categories else []
    kr_tickers = watch.get("kr", []) if "kr" in categories else []
    profiles = load_ticker_profiles(kr_tickers)
    kr_stock_tickers = [
        ticker
        for ticker in kr_tickers
        if asset_class(ticker, profiles.get(ticker.upper(), {}).get("name") or "") == "stock"
    ]
    selected_tickers = overseas_tickers + kr_stock_tickers
    due_tickers = selected_tickers if force else earnings_update_due_tickers(selected_tickers, max_age_hours=max_age_hours)
    skipped = len(selected_tickers) - len(due_tickers)
    if skipped > 0:
        print(f"  - skipped {skipped} fresh earnings dates")
    fetched: list[tuple[str, str | None]] = []
    errors: list[str] = []
    for ticker in due_tickers:
        try:
            if ticker.endswith((".KS", ".KQ")):
                earnings_date = fetch_kr_earnings_date(ticker)   # 야후 우선, 없을 때만 Investing.com
            else:
                earnings_date = fetch_yahoo_earnings_date(ticker)
        except urllib.error.HTTPError as exc:
            print(f"  x {ticker} earnings: HTTP {exc.code}")
            errors.append(ticker)
            if ticker.endswith((".KS", ".KQ")) and exc.code == 403:
                print("  x stopped Korean earnings refresh after Investing.com challenge")
                break
            continue        # 없으면 직전 종목의 실적일이 이 종목에 저장된다
        except Exception as exc:
            print(f"  x {ticker} earnings: {exc}")
            errors.append(ticker)
            continue
        fetched.append((ticker, earnings_date))
        print(f"  + {ticker} earnings: {earnings_date or '-'}")
    return fetched, errors


def load_dividend_tickers(tickers: list[str] | None = None) -> list[str]:
    # 추적 중인 전 배당대상 종목(보유+미보유) — 한국·해외 주식/ETF.
    # 지수·환율·BTC는 배당 개념이 없어 제외.
    wanted = {ticker.strip().upper() for ticker in tickers or [] if ticker and ticker.strip()}
    filter_sql = ""
    params: list[object] = []
    if wanted:
        placeholders = ",".join("?" for _ in wanted)
        filter_sql = f"AND UPPER(ticker) IN ({placeholders})"
        params.extend(sorted(wanted))
    with connect() as conn:
        ensure_dividend_tables(conn)
        rows = conn.execute(
            f"""
            SELECT DISTINCT UPPER(ticker) AS ticker
            FROM tickers
            WHERE ticker IS NOT NULL
              AND TRIM(ticker) <> ''
              AND category IN ('kr', 'overseas')
              {filter_sql}
            ORDER BY ticker
            """,
            params,
        ).fetchall()
    return [row["ticker"] for row in rows]


def collect_dividend_events(tickers: list[str] | None = None) -> int:
    dividend_tickers = load_dividend_tickers(tickers)
    if not dividend_tickers:
        return 0
    refresh_dividend_events(dividend_tickers)
    growth_count = refresh_dividend_growth_cache(dividend_tickers)
    print(f"Updated {growth_count} five-year dividend growth rates")
    streak_count = refresh_dividend_streaks()
    print(f"Updated {streak_count} dividend streaks")
    return len(dividend_tickers)


def collect_stock_splits(tickers: list[str] | None = None) -> int:
    split_tickers = load_dividend_tickers(tickers)
    if not split_tickers:
        return 0
    updated = refresh_stock_splits(split_tickers)
    for ticker, count in updated.items():
        print(f"  + {ticker} splits: {count}")
    repaired = repair_split_adjusted_daily_prices(split_tickers)
    for ticker, count in repaired.items():
        print(f"  ~ {ticker} split price repairs: {count}")
    return len(updated)


def collect_fundamentals(categories: list[str], tickers: list[str] | None = None) -> int:
    selected_categories = [category for category in categories if category in ("overseas", "kr")]
    if not selected_categories:
        return 0
    watch = load_watch(categories=selected_categories, tickers=tickers)
    selected = sorted({ticker for category in selected_categories for ticker in watch.get(category, [])})
    if not selected:
        return 0
    with connect() as conn:
        fetched = fetch_fundamentals(conn, selected, refresh_stale=True)
    return sum(1 for ticker in selected if fetched.get(ticker))


def main() -> int:
    parser = argparse.ArgumentParser(description="Collect portfolio prices into stock_history.db.")
    parser.add_argument(
        "--category",
        action="append",
        help="Category to update: fx, crypto, overseas, kr, index, all. Can be repeated or comma-separated.",
    )
    parser.add_argument("--ticker", action="append", help="Limit to a ticker. Can be repeated.")
    parser.add_argument(
        "--history-start",
        default=None,
        help="FDR start date for Korean stock history (default: recent 30 days).",
    )
    parser.add_argument("--skip-earnings", action="store_true", help="Do not update earnings dates.")
    parser.add_argument("--skip-fundamentals", action="store_true", help="Do not refresh fundamental statistics.")
    parser.add_argument("--skip-dividends", action="store_true", help="Do not update dividend event cache.")
    parser.add_argument("--skip-splits", action="store_true", help="Do not update stock split history.")
    parser.add_argument("--force-earnings", action="store_true", help="Refresh earnings dates even if recently updated.")
    # 일배치는 하루 한 번 비슷한 시각에 돈다. 기준이 24시간이면 직전 실행이 몇 분 늦게 끝난 것만으로
    # '아직 신선'으로 걸러져 하루 걸러 갱신됐다(2026-11-25: 전날 10:11 갱신 → 당일 10:05 실행이 전부 건너뜀).
    parser.add_argument("--earnings-max-age-hours", type=float, default=12, help="Refresh earnings dates older than this many hours.")
    parser.add_argument("--dividends-only", action="store_true", help="Only collect dividend events + splits (전 추적종목), skip prices/earnings. 가격 크론과 분리해 일배치로 돌릴 때 사용.")
    args = parser.parse_args()

    # Polygon 스로틀 등으로 수십 분까지 늘어질 수 있어 cron 주기와 겹치면
    # 같은 작업 2벌 + SQLite 쓰기 경합이 난다. flock으로 단일 실행 보장.
    lock_name = "dividends" if args.dividends_only else "prices"
    with collector_lock(lock_name) as acquired:
        if not acquired:
            return 0
        initialize_schema()
        return _run(args)


def _run(args: argparse.Namespace) -> int:
    # 배당/분할 전용 모드: 가격·실적 수집을 건너뛰고 전 추적종목 배당만 갱신.
    if args.dividends_only:
        stage_errors: list[str] = []
        split_count = 0
        dividend_count = 0
        try:
            split_count = collect_stock_splits(args.ticker)
        except Exception as exc:
            stage_errors.append("splits")
            print(f"Stage failed: splits: {type(exc).__name__}: {exc}")
        try:
            dividend_count = collect_dividend_events(args.ticker)
        except Exception as exc:
            stage_errors.append("dividends")
            print(f"Stage failed: dividends: {type(exc).__name__}: {exc}")
        if not args.ticker:   # 종목 지정 실행은 배치 상태 기록을 덮지 않는다(아래 price-daily 주석)
            update_collector_run(
                "dividends",
                dividend_count,
                {
                    "split_count": split_count,
                    "stage_errors": stage_errors,
                },
            )
        print(f"Dividends-only: checked {dividend_count} tickers, updated splits for {split_count}")
        return 1 if stage_errors else 0

    categories = parse_categories(args.category)
    fetched, errors = collect_prices(categories, args.ticker, args.history_start)

    stage_errors: list[str] = []
    saved_items: list[CollectedPrice] = []
    saved_tickers = 0
    row_count = 0
    for item in fetched:
        try:
            row_count += save_daily_prices(item.ticker, item.recent, item.source)
            saved_tickers += 1
            saved_items.append(item)
        except Exception as exc:
            stage_errors.append(f"save:{item.ticker}")
            print(f"Stage failed: save {item.ticker}: {type(exc).__name__}: {exc}")

    backfill_count = 0
    backfilled: list[str] = []
    try:
        backfill_count, backfilled = backfill_new_tickers(categories, args.ticker)
    except Exception as exc:
        stage_errors.append("backfill")
        print(f"Stage failed: backfill: {type(exc).__name__}: {exc}")
    if backfill_count:
        row_count += backfill_count
        print(f"Backfilled {len(backfilled)} new tickers / {backfill_count} history rows")

    technical_tickers = {item.ticker for item in fetched} | set(backfilled)
    if not args.skip_splits:
        try:
            split_count = collect_stock_splits(args.ticker)
            if split_count:
                print(f"Updated stock splits for {split_count} tracked tickers")
        except Exception as exc:
            stage_errors.append("splits")
            print(f"Stage failed: splits: {type(exc).__name__}: {exc}")
    if technical_tickers:
        try:
            technical_updated = refresh_technical_stats_cache(technical_tickers)
            if technical_updated:
                print(f"Updated {technical_updated} technical stats")
        except Exception as exc:
            stage_errors.append("technicals")
            print(f"Stage failed: technicals: {type(exc).__name__}: {exc}")
    if not args.skip_fundamentals:
        try:
            fundamentals_updated = collect_fundamentals(categories, args.ticker)
            if fundamentals_updated:
                print(f"Updated {fundamentals_updated} fundamentals")
        except Exception as exc:
            stage_errors.append("fundamentals")
            print(f"Stage failed: fundamentals: {type(exc).__name__}: {exc}")
    earnings_errors: list[str] = []
    if not args.skip_earnings:
        try:
            earnings_entries, earnings_errors = collect_earnings_dates(
                categories,
                args.ticker,
                args.earnings_max_age_hours,
                args.force_earnings,
            )
            updated_earnings = update_earnings_dates(earnings_entries)
            if updated_earnings:
                print(f"Updated {updated_earnings} earnings dates")
        except Exception as exc:
            stage_errors.append("earnings")
            print(f"Stage failed: earnings: {type(exc).__name__}: {exc}")
    if not args.skip_dividends:
        try:
            dividend_count = collect_dividend_events(args.ticker)
            if dividend_count:
                print(f"Checked dividend events for {dividend_count} tracked tickers")
        except Exception as exc:
            stage_errors.append("dividends")
            print(f"Stage failed: dividends: {type(exc).__name__}: {exc}")
    try:
        snapshot_rows = rebuild_account_snapshots()
        print(f"Rebuilt performance snapshots: {sum(snapshot_rows.values())} rows / {len(snapshot_rows)} accounts")
    except Exception as exc:
        stage_errors.append("performance-snapshots")
        print(f"Stage failed: performance-snapshots: {type(exc).__name__}: {exc}")
    run_meta = {
        "categories": categories,
        "fetch_errors": len(errors),
        "stage_errors": stage_errors,
    }
    # --ticker로 몇 종목만 돈 수동 실행은 배치 상태(collector_runs)를 기록하지 않는다. 카테고리 없이
    # 3종목을 받은 실행이 'price-daily:kr'을 0건으로 덮어 08:45 점검이 거짓 경보를 냈다(2026-12-01).
    daily_scopes = [] if args.ticker else daily_price_run_scopes(categories)
    if not args.ticker:
        update_collector_run("price-daily", saved_tickers, run_meta)
    for scope in daily_scopes:
        scope_count = (
            saved_tickers
            if len(daily_scopes) == 1
            else sum(
                1
                for item in saved_items
                if infer_category(item.ticker) in DAILY_PRICE_SCOPE_CATEGORIES[scope]
            )
        )
        update_collector_run(f"price-daily:{scope}", scope_count, run_meta)
    print(f"Updated {len(fetched)} tickers / {row_count} daily rows")
    all_errors = errors + [f"{ticker}:earnings" for ticker in earnings_errors]
    if all_errors:
        print(f"Failed {len(all_errors)} tickers: {', '.join(all_errors)}")
    if stage_errors:
        print(f"Failed stages: {', '.join(stage_errors)}")
    return 1 if stage_errors or (errors and not fetched) else 0


if __name__ == "__main__":
    raise SystemExit(main())
