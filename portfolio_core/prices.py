from __future__ import annotations

from .tickers import normalize_tickers

import sqlite3
from datetime import datetime

from .constants import FX_DEFAULT_RATES, FX_TICKERS
from .db import connect
from .paths import KST
from .kr_live_quotes import apply_kr_live_prices
from .us_live_quotes import apply_us_live_prices, us_market_status


def latest_prices(conn: sqlite3.Connection, tickers: list[str] | None = None) -> dict[str, dict]:
    clean_tickers = normalize_tickers(tickers)
    # Seek one row per ticker, not MAX(date) over every historical price. The
    # unfiltered path also walks distinct index keys (including orphan tickers),
    # so callers do not need metadata or a cache to keep the result complete.
    params: list[object] = list(clean_tickers)
    if clean_tickers:
        wanted_sql = "VALUES " + ",".join("(?)" for _ in clean_tickers)
    else:
        wanted_sql = """
            SELECT MIN(ticker) FROM daily_prices INDEXED BY idx_daily_prices_ticker_date_desc
            UNION ALL
            SELECT (
                SELECT MIN(ticker) FROM daily_prices INDEXED BY idx_daily_prices_ticker_date_desc
                WHERE ticker > wanted.ticker
            )
            FROM wanted WHERE wanted.ticker IS NOT NULL
        """
    rows = conn.execute(
        f"""
        WITH RECURSIVE wanted(ticker) AS ({wanted_sql}), latest AS (
            SELECT dp.ticker, dp.date, dp.close, dp.source
            FROM wanted w
            JOIN daily_prices dp ON dp.rowid = (
                SELECT p.rowid FROM daily_prices p INDEXED BY idx_daily_prices_ticker_date_desc
                WHERE p.ticker = w.ticker AND p.close IS NOT NULL
                ORDER BY p.date DESC LIMIT 1
            )
        )
        SELECT
            l.ticker,
            l.date,
            l.close,
            l.source,
            previous.date AS previous_date,
            previous.close AS previous_close,
            prior.date AS prior_date,
            prior.close AS prior_close
        FROM latest l
        LEFT JOIN daily_prices previous
          ON previous.rowid = (
            SELECT p.rowid
            FROM daily_prices AS p INDEXED BY idx_daily_prices_ticker_date_desc
            WHERE p.ticker = l.ticker
              AND p.close IS NOT NULL
              AND p.date < l.date
              AND ABS(p.close - l.close) > MAX(ABS(l.close) * 0.000001, 0.0001)
            ORDER BY p.date DESC
              LIMIT 1
          )
        LEFT JOIN daily_prices prior
          ON prior.rowid = (
            SELECT p.rowid
            FROM daily_prices AS p INDEXED BY idx_daily_prices_ticker_date_desc
            WHERE p.ticker = l.ticker
              AND p.close IS NOT NULL
              AND p.date < l.date
            ORDER BY p.date DESC
            LIMIT 1
          )
        ORDER BY l.ticker
        """,
        params,
    ).fetchall()
    prices: dict[str, dict] = {}
    for row in rows:
        prices[row["ticker"]] = {
            "price": row["close"],
            "date": row["date"],
            "source": row["source"],
            "previous_price": row["previous_close"],
            "previous_date": row["previous_date"],
            "prior_price": row["prior_close"],
            "prior_date": row["prior_date"],
        }
    return prices


PRICE_FIELD_KEYS = (
    "regular_price", "regular_previous_price", "regular_change", "regular_change_pct",
    "extended_price", "extended_base_price", "extended_change", "extended_change_pct", "extended_source",
)


def price_fields(record: dict | None) -> dict:
    """정규장·연장 가격 필드 묶음 — 보유·종목·차트 응답이 같은 키를 싣는다(세 벌로 복제돼 보유 쪽엔
    regular_change가 빠지는 등 드리프트가 있었다, 2026-10-11 통합). 연장 세션 상태는 옛 키 market_state도 받는다."""
    record = record or {}
    fields = {key: record.get(key) for key in PRICE_FIELD_KEYS}
    fields["extended_market_state"] = record.get("extended_market_state") or record.get("market_state")
    return fields


def build_market_snapshot(
    prices: dict[str, dict],
    ticker_rows: list,
    include_extended: bool = False,
    market_status: dict | None = None,
    wait_quotes: bool = True,
) -> dict:
    """wait_quotes=False면 외부 시세를 기다리지 않고 가진 값으로 답한다. 받는 중인 종목이 있으면 quotes_pending."""
    status = market_status or us_market_status()
    pending: list[str] | None = None if wait_quotes else []
    live_meta = apply_us_live_prices(prices, ticker_rows, include_extended, status, pending=pending)
    # 한국 개별주는 NXT 프리·애프터마켓을 같은 연장 필드로 채운다(ETF는 미상장).
    kr_meta = apply_kr_live_prices(prices, ticker_rows, include_extended, pending=pending)
    return {
        "prices": prices,
        "rates": fx_rates(prices),
        "previous_rates": fx_previous_rates(prices),
        "market_status": {**status, **live_meta},
        "kr_market_status": kr_meta,
        "quotes_pending": bool(pending),
    }


def price_view(
    ticker: str,
    currency: str,
    snapshot: dict,
) -> dict:
    prices = snapshot["prices"]
    rates = snapshot["rates"]
    previous_rates = snapshot["previous_rates"]
    current = prices.get(ticker, {})
    current_price = current.get("price")
    previous_price = current.get("previous_price")
    regular_price = current.get("regular_price")
    regular_previous_price = current.get("regular_previous_price")
    change = None
    change_pct = None
    change_krw_pct = None
    if current_price is not None and previous_price not in (None, 0):
        change = float(current_price) - float(previous_price)
        change_pct = change / float(previous_price) * 100
    if regular_price is not None and regular_previous_price not in (None, 0):
        change = float(regular_price) - float(regular_previous_price)
        change_pct = change / float(regular_previous_price) * 100

    rate = rates.get(currency, 1.0)
    previous_rate = previous_rates.get(currency, rate)
    change_price = regular_price if regular_price is not None else current_price
    change_previous = regular_previous_price if regular_previous_price is not None else previous_price
    if change_price is not None and change_previous not in (None, 0) and previous_rate not in (None, 0):
        previous_krw_price = float(change_previous) * float(previous_rate)
        current_krw_price = float(change_price) * float(rate)
        if currency != "KRW" and previous_krw_price:
            change_krw_pct = (current_krw_price - previous_krw_price) / previous_krw_price * 100

    return {
        "price_record": current,
        "current_price": current_price,
        "previous_price": previous_price,
        "change": change,
        "change_pct": change_pct,
        "change_krw_pct": change_krw_pct,
        "fx_rate": rate,
        "previous_fx_rate": previous_rate,
    }


def _fx_pairs() -> tuple[tuple[str, str], ...]:
    # FX_TICKERS 기반 (USDKRW→USD …). 새 통화 추가 시 자동 반영.
    return tuple((ticker[:-3], ticker) for ticker in FX_TICKERS if ticker.endswith("KRW"))


def fx_rates(prices: dict[str, dict]) -> dict[str, float]:
    return {
        currency: float(prices.get(ticker, {}).get("price") or FX_DEFAULT_RATES[currency])
        for currency, ticker in _fx_pairs()
    } | {
        "KRW": FX_DEFAULT_RATES["KRW"],
    }


def fx_previous_rates(prices: dict[str, dict]) -> dict[str, float]:
    return {
        currency: float(
            prices.get(ticker, {}).get("prior_price")
            or prices.get(ticker, {}).get("previous_price")
            or prices.get(ticker, {}).get("price")
            or FX_DEFAULT_RATES[currency]
        )
        for currency, ticker in _fx_pairs()
    } | {
        "KRW": FX_DEFAULT_RATES["KRW"],
    }


def fx_updated_at(prices: dict[str, dict]) -> str | None:
    dates = [
        prices.get(key, {}).get("date")
        for key in FX_TICKERS
        if prices.get(key, {}).get("date")
    ]
    return max(dates) if dates else None


def price_updated_at(prices: dict[str, dict]) -> str | None:
    dates = [
        info.get("date")
        for ticker, info in prices.items()
        if ticker not in FX_TICKERS and info.get("date")
    ]
    return max(dates) if dates else None


def price_cache_updated_at() -> str | None:
    try:
        with connect() as conn:
            row = conn.execute(
                """
                SELECT updated_at
                FROM collector_runs
                WHERE name = 'price'
                """
            ).fetchone()
    except sqlite3.OperationalError:
        return None
    raw = row["updated_at"] if row else None
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=KST)
        return dt.astimezone(KST).strftime("%Y-%m-%d %H:%M KST")
    except ValueError:
        return raw
