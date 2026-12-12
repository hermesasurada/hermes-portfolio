#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from portfolio_core.collect_common import (
    PRICE_SCOPE_CATEGORIES,
    collector_lock,
    parse_categories,
    price_run_scopes,
)
from portfolio_core.db import initialize_schema
from portfolio_core.price_store import (
    collector_run_due,
    infer_category,
    load_watch,
    save_daily_prices,
    update_collector_run,
)
from portfolio_core.snapshot_collector import collect_snapshots, source_failures
from portfolio_core.technical_stats import refresh_technical_stats_cache

TECHNICAL_REFRESH_SECONDS = 10 * 60


def main() -> int:
    parser = argparse.ArgumentParser(description="Collect low-request current-price snapshots.")
    parser.add_argument(
        "--category",
        action="append",
        help="Category to update: fx, crypto, overseas, kr, index, all.",
    )
    parser.add_argument("--ticker", action="append", help="Limit to a ticker. Can be repeated.")
    parser.add_argument("--skip-technicals", action="store_true")
    args = parser.parse_args()
    categories = parse_categories(args.category)
    technical_run_name = f"technical:{','.join(categories)}"

    lock_scope = f"quotes-{'-'.join(categories)}"
    with collector_lock(lock_scope) as acquired:
        if not acquired:
            return 0
        initialize_schema()
        fetched, errors = collect_snapshots(categories, args.ticker)
        cache_entries = []
        row_count = 0
        for item in fetched:
            row_count += save_daily_prices(item.ticker, item.recent, item.source)
            cache_entries.append((item.ticker, item.price, item.currency, item.source))
        # 받을 것도 실패한 것도 없으면(개장 전 한국 수집처럼 일부러 건너뛴 실행) 기록하지 않는다.
        # 'price' 행은 한국·해외·코인 수집기가 번갈아 덮어써서, 건너뛴 실행이 0건으로 덮으면
        # 08:45 점검이 '가격 수집 결과 0건'으로 거짓 경보를 냈다(2026-09-30). 실패는 errors로 남는다.
        # --ticker 수동 실행도 기록하지 않는다 — 배치 상태를 몇 종목 결과로 덮는다(2026-12-01, collect_prices와 같은 규칙).
        if (cache_entries or errors) and not args.ticker:
            meta = {"categories": categories, "errors": len(errors)}
            update_collector_run("price", len(cache_entries), meta)
            scopes = price_run_scopes(categories)
            for scope in scopes:
                scope_count = (
                    len(cache_entries)
                    if len(scopes) == 1
                    else sum(
                        1
                        for item in fetched
                        if infer_category(item.ticker) in PRICE_SCOPE_CATEGORIES[scope]
                    )
                )
                update_collector_run(f"price:{scope}", scope_count, meta)

        if not args.skip_technicals and collector_run_due(technical_run_name, TECHNICAL_REFRESH_SECONDS):
            watch = load_watch(categories=categories, tickers=args.ticker)
            technical_tickers = sorted({
                ticker
                for category in categories
                for ticker in watch.get(category, [])
            })
            updated = refresh_technical_stats_cache(technical_tickers)
            if not args.ticker:
                update_collector_run(technical_run_name, updated)
            print(f"Updated {updated} technical stats")

        print(f"Snapshot updated {len(fetched)} tickers / {row_count} rows")
        if errors:
            print(f"Missing {len(errors)} tickers: {', '.join(errors)}")
        # 소스가 통째로(또는 묶음 단위로) 실패했으면 다른 소스가 몇 종목 받았어도 실패로 끝낸다.
        # 예전엔 낮에 네이버가 코스피 한 건만 받아도 0으로 끝나, 야후 전 종목 누락 50회가 성공으로 기록됐다
        # (2026-11-29~12-10). 응답에서 몇 종목만 빠진 것은 야후의 평소 모습이라 실패로 치지 않는다.
        failures = source_failures()
        for failure in failures:
            print(f"Source failed: {failure}")
        return 1 if failures or (errors and not fetched) else 0


if __name__ == "__main__":
    raise SystemExit(main())
