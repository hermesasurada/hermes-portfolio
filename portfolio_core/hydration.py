from __future__ import annotations

import math

from .collectors import fetch_history_rows, fetch_kr_earnings_date, fetch_yahoo_earnings_date
from .corporate_actions import refresh_stock_splits
from .db import connect, ensure_ticker_metadata_columns
from .dividend_history import refresh_dividend_growth_cache
from .dividend_refresh import refresh_dividend_events
from .fundamentals import fetch_fundamentals
from .logos import cache_logo
from .price_store import infer_category, save_daily_prices, update_earnings_dates
from .technical_stats import refresh_technical_stats_cache
from .ticker_lookup import normalize_lookup_ticker
from .tickers import asset_class


def fetch_new_ticker_history(ticker: str, category: str, period: str = "10y") -> tuple[list[dict], str | None]:
    """신규 종목의 배당 이력 → 일봉 이력. (일봉 행, 배당 수집 오류)를 돌려준다.

    등록(hydrate_ticker)과 일배치 백필이 함께 쓴다. 순서가 중요하다 — 한국 종목은 배당락일을 알아야 FDR 수정주가를
    실제 종가로 되돌리고(kr_raw_prices), 신규 ETF의 배당 포함 수익률도 배당이 먼저 있어야 첫 계산부터 맞다."""
    dividend_error = None
    if category in ("kr", "overseas"):
        try:
            refresh_dividend_events([ticker], use_feed=False)
        except Exception as exc:
            dividend_error = str(exc)
    return fetch_history_rows(category, ticker, period=period), dividend_error


def hydrate_ticker(ticker: str, years: int = 10) -> dict:
    ticker = normalize_lookup_ticker(ticker)
    result = {
        "ticker": ticker,
        "history_rows": 0,
        "dividends": False,
        "stats": False,
        "earnings": None,
        "logo": None,
        "error": None,
    }
    with connect() as conn:
        ensure_ticker_metadata_columns(conn)
        meta = conn.execute("SELECT name, category FROM tickers WHERE ticker = ?", (ticker,)).fetchone()
    name = (meta["name"] if meta and meta["name"] else "")
    category = infer_category(ticker, meta["category"] if meta else None)
    try:
        # 분할 이력을 가격 저장·지표 계산보다 먼저 받아야 신규 종목의 일봉 보정과
        # 총수익·추세 캐시가 첫 계산부터 분할을 반영한다.
        result["stock_splits"] = refresh_stock_splits([ticker], force=True).get(ticker, 0)
    except Exception as exc:
        result["stock_splits_error"] = str(exc)

    try:
        rows, dividend_error = fetch_new_ticker_history(ticker, category, period=f"{years}y")
        if dividend_error:
            result["dividends_error"] = dividend_error
        else:
            result["dividends"] = category in ("kr", "overseas")
        source = "fdr-history" if category == "kr" else "upbit-history" if category == "crypto" else "yf-history"
        if rows:
            result["history_rows"] = save_daily_prices(ticker, rows, source)
            last_date = rows[-1]["date"] if isinstance(rows[-1], dict) else rows[-1][0]
            result["last_date"] = last_date
            result["technical_stats"] = refresh_technical_stats_cache([ticker])
    except Exception as exc:
        result["error"] = f"history: {exc}"

    try:
        with connect() as conn:
            fetch_fundamentals(conn, [ticker])
        result["stats"] = True
    except Exception as exc:
        result["stats_error"] = str(exc)

    if category in ("kr", "overseas"):
        try:
            result["dividend_growth"] = refresh_dividend_growth_cache([ticker])
        except Exception as exc:
            result["dividend_growth_error"] = str(exc)

    try:
        if category == "overseas":
            earnings = fetch_yahoo_earnings_date(ticker)
        elif category == "kr" and asset_class(ticker, name or "") == "stock":
            earnings = fetch_kr_earnings_date(ticker)   # 야후 우선, 없을 때만 Investing.com
        else:
            earnings = None
        update_earnings_dates([(ticker, earnings)])
        result["earnings"] = earnings
    except Exception as exc:
        result["earnings_error"] = str(exc)

    try:
        result["logo"] = cache_logo(ticker, name=name)
    except Exception as exc:
        result["logo_error"] = str(exc)

    return result


def estimate_hydration_minutes(count: int) -> int:
    return max(1, math.ceil(count * 0.6))
