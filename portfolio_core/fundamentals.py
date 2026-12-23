from __future__ import annotations

from .dates import finite_float

import html
import json
import re
import sqlite3
import urllib.request
from datetime import datetime
from functools import lru_cache
from urllib.parse import quote

from .constants import FX_TICKERS
from .paths import KST
from .tickers import asset_class, display_name, is_korean_stock_ticker, kr_ticker_code, normalize_yfinance_symbol

STATS_CACHE_SECONDS = 30 * 60
STATS_CACHE_VERSION = 8
PB_SANITY_MAX = 300  # P/B가 이 값 초과면 데이터 오류로 간주(공란)

YFINANCE_PROFILE_FIELDS = {
    "gross_margin": "grossMargins",
    "operating_margin": "operatingMargins",
    "ebitda_margin": "ebitdaMargins",
    "profit_margin": "profitMargins",
    "return_on_assets": "returnOnAssets",
    "return_on_equity": "returnOnEquity",
    "revenue_growth": "revenueGrowth",
    "earnings_growth": "earningsGrowth",
    "earnings_quarterly_growth": "earningsQuarterlyGrowth",
    "debt_to_equity": "debtToEquity",
    "free_cash_flow": "freeCashflow",
    "payout_ratio": "payoutRatio",
    "short_percent_float": "shortPercentOfFloat",
    "short_percent_shares": "sharesPercentSharesOut",
    "short_ratio": "shortRatio",
    "insider_ownership": "heldPercentInsiders",
    "institutional_ownership": "heldPercentInstitutions",
    # 2026-11-21 추가(사용자 승인) — 매일 저장하던 야후 원본에 이미 있던 값이라 추가 조회가 없다.
    "ev_to_ebitda": "enterpriseToEbitda",
    "price_to_sales": "priceToSalesTrailing12Months",
    "peg_ratio": "trailingPegRatio",
    "current_ratio": "currentRatio",
    "expense_ratio": "netExpenseRatio",   # ETF 운용보수(% 단위 그대로, 0.18 = 0.18%)
}

CROSS_CURRENCY_INPUTS_KEY = "_cross_currency_inputs"


def dividend_yield_from_run_rate(annualized_run_rate, current_price) -> float | None:
    """연환산 주당배당과 현재가로 배당수익률(%)을 계산한다."""
    annualized = finite_float(annualized_run_rate)
    price = finite_float(current_price)
    if annualized is None or annualized <= 0 or price is None or price <= 0:
        return None
    return annualized / price * 100


def history_backed_dividend_yield(
    conn: sqlite3.Connection,
    ticker: str,
    current_price=None,
) -> float | None:
    """시세 원천이 배당값을 비우면 수집된 배당이력으로 보완한다(2026-10-30부터 해외도).

    배당이력의 귀속연도·지급주기·특별배당 판정은 dividends 모듈의 기존
    연환산 로직을 그대로 사용한다. 따라서 단순히 최근 지급액을 4배 하는
    것보다 연배당·반기배당과 확정된 향후 배당을 정확히 반영한다.
    """
    price = finite_float(current_price)
    if price is None or price <= 0:
        try:
            row = conn.execute(
                """
                SELECT close
                FROM daily_prices
                WHERE ticker = ? AND close IS NOT NULL AND close > 0
                ORDER BY date DESC
                LIMIT 1
                """,
                (ticker,),
            ).fetchone()
        except sqlite3.Error:
            row = None
        price = finite_float(row["close"]) if row else None
    if price is None or price <= 0:
        return None
    try:
        # 배당이력이 필요한 누락 종목에만 로드한다(dividend_history → dividend_refresh → … 무거운 import 지연).
        from .dividend_history import load_dividend_history

        summary = load_dividend_history(ticker).get("summary") or {}
    except (KeyError, TypeError, ValueError, sqlite3.Error):
        return None
    return dividend_yield_from_run_rate(summary.get("annualized_run_rate"), price)


MONTHLY_ETF_YIELD_DIVERGENCE = 2.0   # 야후 후행 배당율이 최근 12개월 분배 기준의 2배 넘게 어긋나면 이력값


def monthly_distribution_history_yield(
    conn: sqlite3.Connection, ticker: str, name: str | None, current_price=None, etf: bool | None = None,
) -> float | None:
    """월분배 ETF는 분배금이 몇 달 만에 크게 바뀌는데 야후 dividendYield는 후행이다
    (BITO 28.6% 표시, 최근 12개월 실제 1.3% — 2026-10-30). 이력 run-rate를 돌려준다(월분배 ETF만)."""
    if not (etf if etf is not None else asset_class(ticker, name or "") == "etf"):
        return None
    try:
        from .dividend_history import load_dividend_history

        summary = load_dividend_history(ticker).get("summary") or {}
    except (KeyError, TypeError, ValueError, sqlite3.Error):
        return None
    if summary.get("frequency") != 12:
        return None
    price = finite_float(current_price)
    if price is None or price <= 0:
        row = conn.execute(
            "SELECT close FROM daily_prices WHERE ticker = ? AND close > 0 ORDER BY date DESC LIMIT 1", (ticker,),
        ).fetchone()
        price = finite_float(row["close"]) if row else None
    return dividend_yield_from_run_rate(summary.get("annualized_run_rate"), price)


def apply_history_dividend_yield(
    conn: sqlite3.Connection,
    ticker: str,
    data: dict,
    current_price=None,
    name: str | None = None,
    collected: bool = False,
    etf: bool | None = None,
) -> dict:
    """collected=True(방금 수집해 저장하는 길)에서만 해외 종목의 이력 폴백·월분배 ETF 보정을 한다 —
    읽기 경로(/api/stats)는 배당 없는 종목 수백 개의 배당이력을 매 요청마다 읽을 수 없다. 한국 종목의
    네이버 결측 폴백은 예전대로 읽기 경로에서도 동작한다."""
    current = finite_float(data.get("dividend_yield"))
    # 야후는 레버리지·단일종목 ETF의 분배를 0으로 주는 일이 잦다(TSL 이력 43%, UBRL 19%) — ETF의 0은 결측으로 본다
    # (name은 한글 노출명칭일 수 있어 브랜드 판정이 안 된다 — 수집부가 야후 quoteType으로 판정한 etf를 넘긴다)
    is_etf = etf if etf is not None else asset_class(ticker, name or "") == "etf"
    if current == 0 and collected and not is_korean_stock_ticker(ticker) and is_etf:
        current = None
    if current is not None:
        if not collected or is_korean_stock_ticker(ticker):
            return data
        history = monthly_distribution_history_yield(conn, ticker, name, current_price, etf=is_etf)
        if history is None or history <= 0:
            return data
        ratio = max(current, history) / min(current, history) if min(current, history) > 0 else float("inf")
        if ratio <= MONTHLY_ETF_YIELD_DIVERGENCE:
            return data
        result = dict(data)
        result["dividend_yield"] = history
        return result
    if not collected and not is_korean_stock_ticker(ticker):
        return data
    derived = history_backed_dividend_yield(conn, ticker, current_price)
    if derived is None:
        return data
    result = dict(data)
    result["dividend_yield"] = derived
    return result


def _yfinance_info(raw: dict | str | None) -> dict:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError, json.JSONDecodeError):
            raw = {}
    if not isinstance(raw, dict):
        raw = {}
    return raw.get("info") if isinstance(raw.get("info"), dict) else raw


def yfinance_dividend_yield(raw: dict | str | None) -> float | None:
    """Yahoo 배당률을 정규화하고 거래·재무통화 혼합 오류를 제거한다.

    해외기업의 신규 미국 상장 종목은 거래가격은 USD인데 기존 본주 배당금은
    재무통화로 남는 경우가 있다. 이때 연간배당금이 거래가격보다 커지는 명백한
    단위 불일치는 Yahoo가 계산한 배당률도 신뢰하지 않는다(SKHY 회귀 사례).
    """
    info = _yfinance_info(raw)
    dividend_yield = info.get("dividendYield")
    if dividend_yield is None:
        dividend_yield = info.get("trailingAnnualDividendYield")

    trading_currency = str(info.get("currency") or "").strip().upper()
    financial_currency = str(info.get("financialCurrency") or "").strip().upper()
    annual_rate = finite_float(info.get("trailingAnnualDividendRate"))
    trading_price = finite_float(
        info.get("currentPrice")
        or info.get("regularMarketPrice")
        or info.get("regularMarketPreviousClose")
        or info.get("previousClose")
    )
    if (
        trading_currency
        and financial_currency
        and trading_currency != financial_currency
        and annual_rate is not None
        and trading_price is not None
        and trading_price > 0
        and annual_rate > trading_price
    ):
        return None
    return finite_float(dividend_yield)


@lru_cache(maxsize=2048)
def _yfinance_profile_metrics_str(raw: str) -> tuple[tuple[str, object], ...]:
    return tuple(_yfinance_profile_metrics_dict(_yfinance_info(raw)).items())


def _yfinance_profile_metrics_dict(info: dict) -> dict:
    result = {
        field: finite_float(info.get(source_field))
        for field, source_field in YFINANCE_PROFILE_FIELDS.items()
    }
    financial_currency = str(info.get("financialCurrency") or "").strip().upper()
    result["financial_currency"] = financial_currency or None
    # 순현금 = 현금 − 총부채(재무통화). 둘 중 하나라도 없으면 계산하지 않는다.
    cash, debt = finite_float(info.get("totalCash")), finite_float(info.get("totalDebt"))
    result["net_cash"] = cash - debt if cash is not None and debt is not None else None
    # 캐시의 과거 배당률도 raw_json을 기준으로 다시 검증해 즉시 교정한다.
    result["dividend_yield"] = yfinance_dividend_yield(info)
    # 거래통화 ≠ 재무통화(ADR 등)면 야후 P/S·EV/EBITDA는 시총(거래통화)을 매출·EBITDA(재무통화)로 그대로 나눈 값이다.
    # 버리고, 환산할 재료만 남겨 yfinance_profile_metrics가 환율로 다시 계산한다.
    trading_currency = str(info.get("currency") or "").strip().upper()   # 런던의 GBp(펜스)도 GBP — 시총은 파운드다
    if trading_currency and financial_currency and trading_currency != financial_currency:
        result["price_to_sales"] = result["ev_to_ebitda"] = None
        result[CROSS_CURRENCY_INPUTS_KEY] = (
            trading_currency, financial_currency, finite_float(info.get("marketCap")),
            finite_float(info.get("totalRevenue")), finite_float(info.get("ebitda")), debt, cash,
        )
    return result


def _cross_currency_valuation(inputs: tuple, rates: dict[str, float]) -> dict:
    """시총을 재무통화로 환산해 P/S와 EV/EBITDA((시총 + 총부채 − 현금) ÷ EBITDA)를 계산한다.

    환율을 수집하지 않는 통화(덴마크 크로네 등)나 재료가 빠진 지표는 None.
    """
    trading, financial, market_cap, revenue, ebitda, debt, cash = inputs
    if not market_cap or not rates.get(trading) or not rates.get(financial):
        return {}
    cap = market_cap * rates[trading] / rates[financial]
    result = {}
    if revenue and revenue > 0:
        result["price_to_sales"] = cap / revenue
    if ebitda and debt is not None and cash is not None:
        result["ev_to_ebitda"] = (cap + debt - cash) / ebitda
    return result


def _stats_fx_rates(conn: sqlite3.Connection) -> dict[str, float]:
    from .prices import fx_rates, latest_prices

    try:
        return fx_rates(latest_prices(conn, list(FX_TICKERS)))
    except sqlite3.Error:
        return {}


def yfinance_profile_metrics(raw: dict | str | None, rates: dict[str, float] | None = None) -> dict:
    """관심목록 전용 기업 프로필 지표를 yfinance info에서 정규화한다.

    캐시의 raw_json(문자열)과 신규 수집 직후 info(dict)를 모두 받아 기존
    캐시도 재수집 없이 바로 사용할 수 있게 한다. rates(통화→원)를 주면 거래통화와
    재무통화가 다른 기업의 P/S·EV/EBITDA를 환산해 채우고, 없으면 비운다.
    """
    if isinstance(raw, str):
        result = dict(_yfinance_profile_metrics_str(raw))
    else:
        result = _yfinance_profile_metrics_dict(_yfinance_info(raw))
    inputs = result.pop(CROSS_CURRENCY_INPUTS_KEY, None)
    if inputs and rates:
        result.update(_cross_currency_valuation(inputs, rates))
    return result


def stats_cache_expires_today() -> bool:
    return datetime.now(KST).weekday() < 5


def load_stats_cache_items(
    conn: sqlite3.Connection,
    tickers: list[str],
    now_ts: float,
    fresh_only: bool = True,
) -> dict[str, dict]:
    clean = sorted({ticker for ticker in tickers if ticker})
    if not clean:
        return {}
    marks = ",".join("?" for _ in clean)
    rows = conn.execute(
        f"""
        SELECT ticker, version, fetched_ts, source, market_cap, aum, dividend_yield, dividend_growth_5y,
               dividend_streak_years, dividend_streak_floor, dividend_growth_streak_years,
               trailing_pe, forward_pe, price_to_book, next_earnings_date, raw_json
        FROM ticker_stats_cache
        WHERE ticker IN ({marks})
        """,
        clean,
    ).fetchall()
    result: dict[str, dict] = {}
    rates = _stats_fx_rates(conn)
    for row in rows:
        if int(row["version"] or 0) != STATS_CACHE_VERSION or row["source"] == "unknown":
            continue
        if fresh_only and stats_cache_expires_today() and now_ts - float(row["fetched_ts"] or 0) >= STATS_CACHE_SECONDS:
            continue
        item = {
            "market_cap": finite_float(row["market_cap"]),
            "aum": finite_float(row["aum"]),
            "dividend_yield": finite_float(row["dividend_yield"]),
            "dividend_growth_5y": finite_float(row["dividend_growth_5y"]),
            "dividend_streak_years": finite_float(row["dividend_streak_years"]),
            "dividend_streak_floor": int(row["dividend_streak_floor"] or 0),
            "dividend_growth_streak_years": finite_float(row["dividend_growth_streak_years"]),
            "trailing_pe": normalize_pe(row["trailing_pe"]),
            "forward_pe": normalize_pe(row["forward_pe"]),
            "price_to_book": normalize_pe(row["price_to_book"]),
            "next_earnings_date": row["next_earnings_date"],
        }
        if row["source"] == "naver":
            item.update(naver_profile_metrics(row["raw_json"]))
        if row["source"] == "yfinance":
            stored_yield = item["dividend_yield"]
            item.update(yfinance_profile_metrics(row["raw_json"], rates))
            # 수집 시점에 이력으로 바로잡은 배당율(월분배 ETF 후행치 교정·야후 0/결측 폴백)은 raw 재검증이
            # 덮어쓰면 안 된다 — raw 값이 없거나 0이거나 저장값과 2배 넘게 다르면 저장값을 쓴다(2026-10-30).
            raw_yield = item["dividend_yield"]
            if stored_yield is not None and (
                not raw_yield or max(stored_yield, raw_yield) / min(stored_yield, raw_yield) > MONTHLY_ETF_YIELD_DIVERGENCE
            ):
                item["dividend_yield"] = stored_yield
        result[row["ticker"]] = item
    return result


def save_stats_cache_item(conn: sqlite3.Connection, ticker: str, source: str, data: dict, raw: dict | None = None) -> None:
    conn.execute(
        """
        INSERT INTO ticker_stats_cache
          (ticker, version, fetched_ts, fetched_at, source, market_cap, aum, dividend_yield, trailing_pe, forward_pe, price_to_book, next_earnings_date, raw_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(ticker) DO UPDATE SET
          version = excluded.version,
          fetched_ts = excluded.fetched_ts,
          fetched_at = excluded.fetched_at,
          source = excluded.source,
          market_cap = excluded.market_cap,
          aum = excluded.aum,
          dividend_yield = excluded.dividend_yield,
          trailing_pe = excluded.trailing_pe,
          forward_pe = excluded.forward_pe,
          price_to_book = excluded.price_to_book,
          next_earnings_date = excluded.next_earnings_date,
          raw_json = excluded.raw_json
        """,
        (
            ticker,
            STATS_CACHE_VERSION,
            datetime.now().timestamp(),
            datetime.now(KST).isoformat(timespec="seconds"),
            source,
            finite_float(data.get("market_cap")),
            finite_float(data.get("aum")),
            finite_float(data.get("dividend_yield")),
            normalize_pe(data.get("trailing_pe")),
            normalize_pe(data.get("forward_pe")),
            normalize_pe(data.get("price_to_book")),
            data.get("next_earnings_date"),
            json.dumps(raw or {}, ensure_ascii=False, default=str),
        ),
    )


def parse_number(text: str | None) -> float | None:
    if text is None:
        return None
    cleaned = re.sub(r"[^0-9.\-]", "", html.unescape(str(text)))
    if cleaned in {"", "-", ".", "-."}:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def normalize_pe(value) -> float | None:
    number = finite_float(value)
    if number is None:
        return None
    return number if number > 0 else None


def naver_sector(raw: dict | None) -> str:
    """네이버 종목 상세 응답의 KRX 업종명(upJongName). ETF 등 없으면 빈 문자열."""
    if not isinstance(raw, dict) or raw.get("type") == "EF":   # ETF는 업종이 '기타'로 와서 저장하지 않는다
        return ""
    return str(raw.get("upJongName") or "").strip()


def store_ticker_sector(conn: sqlite3.Connection, ticker: str, sector: str) -> None:
    """섹터는 정적 속성이라 tickers에 저장한다. 빈 값은 기존 값을 지우지 않는다."""
    if not sector:
        return
    conn.execute(
        "UPDATE tickers SET sector = ? WHERE ticker = ? AND COALESCE(sector, '') <> ?",
        (sector, ticker, sector),
    )


def store_ticker_name(conn: sqlite3.Connection, ticker: str, name: str) -> None:
    """이름이 빈 종목만 채운다(등록 때 야후 조회가 실패해 빈 채로 남은 6종목, 2026-12-13).
    이미 있는 이름과 사용자가 고친 노출명칭(display_name)은 건드리지 않는다."""
    if not name:
        return
    conn.execute(
        "UPDATE tickers SET name = ? WHERE ticker = ? AND TRIM(COALESCE(name, '')) = ''",
        (name, ticker),
    )
    conn.execute(
        "UPDATE tickers SET display_name = ? WHERE ticker = ? AND TRIM(COALESCE(display_name, '')) = ''",
        (display_name(name, ticker), ticker),
    )


# 한국 종목은 시총·P/E·P/B·배당을 네이버에서 받고, 수익성·성장·재무·보유율은 야후에서 보완한다(2026-11-21 사용자 승인 —
# 네이버 경로만 쓰던 탓에 한국 개별주의 이 지표들이 전부 비어 있었다). 야후 info는 네이버 원본 안 "yahoo_info"에 담는다.
# 한국 ETF의 운용보수(총보수 %)는 네이버 ETF 기본정보의 totalFee — 원본 안 "etf_total_fee".
NAVER_RAW_YAHOO_KEY = "yahoo_info"
NAVER_RAW_ETF_FEE_KEY = "etf_total_fee"


def fetch_naver_etf_total_fee(ticker: str) -> float | None:
    code = kr_ticker_code(ticker)
    url = f"https://m.stock.naver.com/api/etf/{quote(code)}/basic"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=8) as resp:
        obj = json.loads(resp.read().decode("utf-8"))
    return finite_float(obj.get("totalFee"))


@lru_cache(maxsize=2048)
def _naver_profile_metrics_str(raw: str) -> tuple[tuple[str, object], ...]:
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        return ()
    return tuple(_naver_profile_metrics_dict(parsed).items())


def _naver_profile_metrics_dict(raw: object) -> dict:
    if not isinstance(raw, dict):
        return {}
    result: dict = {}
    yahoo = raw.get(NAVER_RAW_YAHOO_KEY)
    if isinstance(yahoo, dict) and yahoo:
        result.update(yfinance_profile_metrics(yahoo))
        result.pop("dividend_yield", None)
    fee = finite_float(raw.get(NAVER_RAW_ETF_FEE_KEY))
    if fee is not None:
        result["expense_ratio"] = fee
    return result


def naver_profile_metrics(raw: dict | str | None) -> dict:
    """네이버 원본에 함께 담아 둔 야후 info·ETF 보수에서 보조 지표를 꺼낸다(배당율은 네이버 값을 쓴다)."""
    if isinstance(raw, str):
        return dict(_naver_profile_metrics_str(raw))
    return _naver_profile_metrics_dict(raw)


def fetch_naver_fundamentals(ticker: str) -> tuple[dict, dict]:
    code = kr_ticker_code(ticker)
    url = f"https://stock.naver.com/api/domestic/detail/{quote(code)}/detail?codeType=KRX"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=8) as resp:
        obj = json.loads(resp.read().decode("utf-8"))
    if obj.get("type") == "EF":
        return {
            "market_cap": None,
            "aum": parse_number(obj.get("marketSum")),
            "dividend_yield": None,
            "trailing_pe": None,
            "forward_pe": None,
            "next_earnings_date": None,
        }, obj
    now_price = parse_number(obj.get("nowPrice"))
    dividend_amount = parse_number(obj.get("dividendAmount"))
    dividend_yield = dividend_amount / now_price * 100 if dividend_amount is not None and now_price not in (None, 0) else None
    return {
        "market_cap": parse_number(obj.get("marketSum")),
        "aum": None,
        "dividend_yield": dividend_yield,
        "trailing_pe": normalize_pe(parse_number(obj.get("per"))),
        "forward_pe": normalize_pe(parse_number(obj.get("estimatedPer"))),
        "price_to_book": normalize_pe(parse_number(obj.get("pbr"))),  # PBR = P/B
        "next_earnings_date": None,
    }, obj


def fetch_fundamentals(conn: sqlite3.Connection, tickers: list[str], refresh_stale: bool = True) -> dict[str, dict]:
    earnings_by_ticker: dict[str, str | None] = {}
    ticker_meta: dict[str, dict] = {}
    for row in conn.execute(
        """
        SELECT ticker, next_earnings_date,
               COALESCE(NULLIF(display_name, ''), name, ticker) AS name,
               category, currency
        FROM tickers
        WHERE ticker IS NOT NULL AND TRIM(ticker) <> ''
        """
    ).fetchall():
        tk = row["ticker"]
        earnings_by_ticker[tk] = row["next_earnings_date"]
        ticker_meta[tk] = {
            "name": row["name"] or tk,
            "category": row["category"],
            "currency": row["currency"],
        }
    now_ts = datetime.now().timestamp()
    # Read-only API requests (refresh_stale=False) serve cached rows regardless of TTL,
    # so one query suffices instead of scanning ticker_stats_cache twice.
    stale_items = load_stats_cache_items(conn, tickers, now_ts, fresh_only=False)
    cached_items = load_stats_cache_items(conn, tickers, now_ts) if refresh_stale else stale_items
    result: dict[str, dict] = {}
    for ticker in tickers:
        cached = cached_items.get(ticker)
        if cached:
            cached = apply_history_dividend_yield(conn, ticker, cached, name=ticker_meta.get(ticker, {}).get("name"))
            cached["next_earnings_date"] = earnings_by_ticker.get(ticker)
            result[ticker] = cached
            continue
        stale = stale_items.get(ticker)
        if stale:
            stale = apply_history_dividend_yield(conn, ticker, stale, name=ticker_meta.get(ticker, {}).get("name"))
            stale["next_earnings_date"] = earnings_by_ticker.get(ticker)
            if not refresh_stale:
                result[ticker] = stale
                continue
        elif not refresh_stale:
            item = {"next_earnings_date": earnings_by_ticker.get(ticker)}
            result[ticker] = apply_history_dividend_yield(conn, ticker, item)
            continue
        data: dict = {}
        source = "unknown"
        raw: dict | None = None
        fetched = False
        collected_etf: bool | None = None
        try:
            if is_korean_stock_ticker(ticker):
                data, raw = fetch_naver_fundamentals(ticker)
                source = "naver"
                fetched = True
                # 보조 원천은 실패해도 네이버 값은 살린다.
                try:
                    if raw.get("type") == "EF":
                        raw[NAVER_RAW_ETF_FEE_KEY] = fetch_naver_etf_total_fee(ticker)
                    else:
                        import yfinance as yf

                        symbol = normalize_yfinance_symbol(ticker)
                        raw[NAVER_RAW_YAHOO_KEY] = (yf.Ticker(symbol).info or {}) if symbol else {}
                except Exception as exc:
                    print(f"[stats] supplementary fundamentals failed for {ticker}: {exc}")
                data.update(naver_profile_metrics(raw))
                # 한국 종목의 업종은 네이버 응답의 upJongName(KRX 업종명). 2026-10-28까지 yfinance 경로만 저장해
                # 한국 전 종목의 섹터가 비어 있었다(증류 점수표 섹터 결측 61건).
                store_ticker_sector(conn, ticker, naver_sector(raw))
            else:
                symbol = normalize_yfinance_symbol(ticker)
                if symbol:
                    import yfinance as yf

                    info = yf.Ticker(symbol).info or {}
                    dividend_yield = yfinance_dividend_yield(info)
                    info_name = info.get("longName") or info.get("shortName") or info.get("displayName")
                    meta_name = ticker_meta.get(ticker, {}).get("name")
                    quote_type = str(info.get("quoteType") or "").upper()
                    is_etf = quote_type == "ETF" or asset_class(ticker, info_name or meta_name or "") == "etf"
                    collected_etf = is_etf
                    aum = None
                    if is_etf:
                        aum = finite_float(info.get("totalAssets"))
                        if aum is None:
                            aum = finite_float(info.get("netAssets"))
                    # yfinance는 거래통화 != 재무통화(ADR·해외기업)일 때 주당순자산
                    # (bookValue)을 잘못 환산해 P/B가 비현실적으로 폭발한다
                    # (예: ASML 1500, TSM 65). 통화 불일치/이상치는 신뢰 불가 → 공란.
                    price_to_book = normalize_pe(info.get("priceToBook"))
                    trading_ccy = info.get("currency")
                    financial_ccy = info.get("financialCurrency")
                    if price_to_book is not None and trading_ccy and financial_ccy and trading_ccy != financial_ccy:
                        price_to_book = None
                    if price_to_book is not None and price_to_book > PB_SANITY_MAX:
                        price_to_book = None
                    data = {
                        "market_cap": finite_float(info.get("marketCap")),
                        "aum": aum,
                        "dividend_yield": finite_float(dividend_yield),
                        "trailing_pe": normalize_pe(info.get("trailingPE")),
                        "forward_pe": normalize_pe(info.get("forwardPE")),
                        "price_to_book": price_to_book,
                        "next_earnings_date": earnings_by_ticker.get(ticker),
                    }
                    data.update(yfinance_profile_metrics(info, _stats_fx_rates(conn)))
                    source = "yfinance"
                    raw = {"info": info}
                    fetched = True
                    # GICS 섹터는 정적 속성이라 tickers에 저장 (관심목록 섹터 컬럼·필터용)
                    store_ticker_sector(conn, ticker, str(info.get("sector") or "").strip())
                    store_ticker_name(conn, ticker, str(info_name or "").strip())
        except Exception as exc:
            print(f"[stats] fundamentals failed for {ticker}: {exc}")
            if stale:
                result[ticker] = stale
                continue
        if fetched:
            data["next_earnings_date"] = earnings_by_ticker.get(ticker)
            current_price = parse_number(raw.get("nowPrice")) if source == "naver" and raw else None
            data = apply_history_dividend_yield(
                conn, ticker, data, current_price, name=ticker_meta.get(ticker, {}).get("name"),
                collected=True, etf=collected_etf,
            )
            save_stats_cache_item(conn, ticker, source, data, raw)
            # 펀더멘털 네트워크 조회는 종목 수에 따라 오래 걸린다. 종목별로
            # 커밋해 분 단위 가격 스냅샷의 SQLite 쓰기를 장시간 막지 않는다.
            conn.commit()
        result[ticker] = data
    conn.commit()
    return result
