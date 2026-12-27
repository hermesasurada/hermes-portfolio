from __future__ import annotations

from .dates import finite_float

import json
import re
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta
from html import unescape
from urllib.parse import quote
from typing import Any

from .constants import CRYPTO_MARKETS, MARKET_INDEXES, BROWSER_USER_AGENT
from .paths import KST
from .tickers import kr_ticker_code, normalize_yfinance_symbol, ticker_currency, yahoo_price_divisor

def fx_yahoo_symbol(ticker: str) -> str:
    """환율 티커(USDKRW) → 야후 심볼(USDKRW=X). 손수 사전은 두지 않는다(CNY·TWD 누락 사고 이력)."""
    return f"{ticker}=X"


YAHOO_INDEX_SYMBOL_OVERRIDES = {"KOSPI": "^KS11"}
INVESTING_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
    "Connection": "keep-alive",
    "DNT": "1",
    "Referer": "https://kr.investing.com/",
    "Upgrade-Insecure-Requests": "1",
    "User-Agent": BROWSER_USER_AGENT,
}


@dataclass(frozen=True)
class CollectedPrice:
    ticker: str
    price: float
    currency: str
    source: str
    price_date: str
    recent: list[dict[str, Any] | tuple[str, float]]


def history_price_divisor(stock, symbol: str) -> float:
    """방금 받은 yfinance 이력의 가격 단위(yahoo_price_divisor). 런던 종목만 응답의 통화를 읽는다."""
    if not symbol.upper().endswith(".L"):
        return 1.0
    return yahoo_price_divisor(symbol, (stock.history_metadata or {}).get("currency"))


def _rows_from_frame(frame, tail: int | None = None, divisor: float = 1.0) -> list[dict[str, Any]]:
    """pandas 일봉 프레임을 저장용 OHLC 행으로 정규화한다. 가격은 divisor로 나눈다(펜스 → 파운드)."""
    if frame is None or frame.empty or "Close" not in frame:
        return []
    selected = frame.tail(tail) if tail else frame
    rows: list[dict[str, Any]] = []
    for date, item in selected.iterrows():
        close = finite_float(item.get("Close"))
        if close is None or close <= 0:
            continue
        prices = {
            "open": finite_float(item.get("Open")),
            "high": finite_float(item.get("High")),
            "low": finite_float(item.get("Low")),
            "close": close,
            "adj_close": finite_float(item.get("Adj Close")),
        }
        if divisor != 1.0:
            prices = {key: value / divisor if value is not None else None for key, value in prices.items()}
        rows.append({"date": date.strftime("%Y-%m-%d"), "volume": finite_float(item.get("Volume")), **prices})
    return rows


def _upbit_candle_row(item: dict) -> dict[str, Any] | None:
    date_text = str(item.get("candle_date_time_kst") or "")[:10]
    close = finite_float(item.get("trade_price"))
    if not date_text or close is None or close <= 0:
        return None
    return {
        "date": date_text,
        "open": finite_float(item.get("opening_price")),
        "high": finite_float(item.get("high_price")),
        "low": finite_float(item.get("low_price")),
        "close": close,
        "volume": finite_float(item.get("candle_acc_trade_volume")),
        "adj_close": None,
    }


def recent_history_start(days: int = 30) -> str:
    return (datetime.now(KST).date() - timedelta(days=days)).strftime("%Y%m%d")


def fetch_kr_price(ticker: str, history_start: str | None = None) -> CollectedPrice | None:
    from FinanceDataReader import DataReader as fdr

    code = kr_ticker_code(ticker)
    df = fdr(code, history_start or recent_history_start())
    if df is None or df.empty or "Close" not in df:
        return None
    df = df.dropna(subset=["Close"])
    if df.empty:
        return None
    recent = _rows_from_frame(df, tail=7)
    # FDR 종가는 과거엔 수정주가, 개별주는 저녁(애프터마켓) 가격이라 정규장 종가로 바꾼다(kr_raw_prices, 2026-12-22).
    from .db import connect
    from .kr_raw_prices import daily_kr_rows

    with connect() as conn:
        stored = {row["date"] for row in conn.execute(
            "SELECT date FROM daily_prices WHERE ticker = ? AND date >= ?", (ticker, recent[0]["date"]))}
    recent = daily_kr_rows(ticker, recent, stored)
    return CollectedPrice(ticker, recent[-1]["close"], "KRW", "fdr", recent[-1]["date"], recent)


def fetch_history_rows(category: str, ticker: str, period: str = "10y") -> list[dict[str, Any]]:
    """장기 일별 OHLC — 신규 종목 및 캔들차트 과거 이력 백필용.

    일일 수집기는 해외 7일치 / KR history_start 이후만 받으므로, 새로 추가된
    종목은 RSI·볼린저·베타·기간수익률 계산에 필요한 과거가 비어버린다. 이 함수로
    가능한 전체 이력을 받아 채운다. (stock 보유 카테고리 overseas/kr 전용)
    """
    if category == "kr":
        from FinanceDataReader import DataReader as fdr

        code = kr_ticker_code(ticker)
        years = int(period[:-1]) if period.endswith("y") and period[:-1].isdigit() else 10
        start = f"{datetime.now(KST).year - years:04d}0101"
        df = fdr(code, start)
        if df is None or df.empty or "Close" not in df:
            return []
        df = df.dropna(subset=["Close"])
        # FDR 종가는 수정주가·저녁 가격 — 실제 정규장 종가로 바꾼다(kr_raw_prices). 못 받으면 예외로 끝내 다음 일배치가
        # 다시 받게 한다(틀린 값을 저장하면 행 수가 차서 다시 백필하지 않는다).
        from .kr_raw_prices import raw_kr_history_rows

        return raw_kr_history_rows(ticker, _rows_from_frame(df))

    if category == "crypto":
        meta = CRYPTO_MARKETS.get(str(ticker or "").strip().upper())
        if not meta:
            return []
        return fetch_crypto_history_rows(str(meta["market"]), days=3650)

    import yfinance as yf

    if category == "fx":
        symbol = fx_yahoo_symbol(ticker)
    elif category == "index":
        meta = MARKET_INDEXES.get(ticker)
        symbol = YAHOO_INDEX_SYMBOL_OVERRIDES.get(ticker) or (str(meta["symbol"]) if meta else ticker)
    else:
        symbol = normalize_yfinance_symbol(ticker) or ticker
    stock = yf.Ticker(symbol)
    hist = stock.history(period=period, auto_adjust=False)
    if hist is None or hist.empty or "Close" not in hist:
        return []
    return _rows_from_frame(hist, divisor=history_price_divisor(stock, symbol))


def fetch_yahoo_price(ticker: str, cache_ticker: str | None = None, currency: str | None = None) -> CollectedPrice | None:
    import yfinance as yf

    cache_ticker = cache_ticker or ticker
    currency = currency or ticker_currency(cache_ticker)
    stock = yf.Ticker(ticker)
    hist = stock.history(period="7d", auto_adjust=False)
    if hist is not None and not hist.empty and "Close" in hist:
        recent = _rows_from_frame(hist, tail=7, divisor=history_price_divisor(stock, ticker))
        if recent:
            price_date, price = recent[-1]["date"], recent[-1]["close"]
            return CollectedPrice(cache_ticker, price, currency, "yf", price_date, recent)

    info = stock.info or {}
    price = info.get("currentPrice") or info.get("regularMarketPrice") or info.get("regularMarketPreviousClose")
    if price:
        price = float(price) / yahoo_price_divisor(ticker, info.get("currency"))
        price_date = datetime.now(KST).strftime("%Y-%m-%d")
        return CollectedPrice(cache_ticker, price, currency, "yf", price_date, [(price_date, price)])
    return None


def yahoo_batch_target(category: str, ticker: str) -> tuple[str, str, str] | None:
    """배치 다운로드용 (저장 티커, Yahoo 심볼, 통화) 변환. None이면 호출부가 개별 요청으로 받는다."""
    if category == "overseas":
        if ticker.upper().endswith(".L"):
            return None   # 배치 응답에는 통화가 없어 펜스인지 알 수 없다 — 개별 요청(fetch_yahoo_price)은 안다
        return ticker, normalize_yfinance_symbol(ticker) or ticker, ticker_currency(ticker)
    if category == "fx":
        return ticker, fx_yahoo_symbol(ticker), "FX"
    if category == "index" and ticker != "KOSPI":
        meta = MARKET_INDEXES.get(ticker)
        if meta:
            symbol = YAHOO_INDEX_SYMBOL_OVERRIDES.get(ticker) or str(meta["symbol"])
            return ticker, symbol, str(meta["currency"])
    return None


def _download_symbol_frame(frame, symbol: str, single_symbol: bool):
    """yfinance 단일/복수 다운로드의 컬럼 레벨 차이를 흡수한다."""
    if frame is None or frame.empty:
        return None
    columns = frame.columns
    if getattr(columns, "nlevels", 1) == 1:
        return frame if "Close" in columns else None
    level_zero = set(columns.get_level_values(0))
    level_one = set(columns.get_level_values(1))
    if symbol in level_zero:
        return frame[symbol]
    if symbol in level_one:
        return frame.xs(symbol, axis=1, level=1)
    if single_symbol and "Close" in level_zero:
        return frame.droplevel(1, axis=1)
    return None


def fetch_yahoo_prices_batch(
    targets: list[tuple[str, str, str]],
    chunk_size: int = 100,
) -> tuple[list[CollectedPrice], list[str]]:
    """Yahoo 대상의 최근 일봉을 묶어서 병렬 다운로드한다."""
    import yfinance as yf

    unique_targets = {
        cache_ticker: (cache_ticker, symbol, currency)
        for cache_ticker, symbol, currency in targets
    }
    ordered = list(unique_targets.values())
    fetched: list[CollectedPrice] = []
    errors: list[str] = []
    for offset in range(0, len(ordered), chunk_size):
        chunk = ordered[offset : offset + chunk_size]
        symbols = [symbol for _, symbol, _ in chunk]
        try:
            frame = yf.download(
                symbols,
                period="1mo",
                auto_adjust=False,
                actions=False,
                group_by="ticker",
                threads=True,
                progress=False,
            )
        except Exception as exc:
            # 청크 단위로 격리 — 한 청크가 터져도 앞서 성공한 청크의 결과를
            # 버리지 않는다. 실패분은 호출부가 개별 요청으로 재시도한다.
            print(f"[prices] yahoo batch chunk failed ({len(symbols)} symbols): {exc}")
            errors.extend(cache_ticker for cache_ticker, _symbol, _currency in chunk)
            continue
        single_symbol = len(symbols) == 1
        for cache_ticker, symbol, currency in chunk:
            try:
                symbol_frame = _download_symbol_frame(frame, symbol, single_symbol)
                recent = _rows_from_frame(symbol_frame, tail=7)
            except Exception:
                recent = []
            if not recent:
                errors.append(cache_ticker)
                continue
            price_date, price = recent[-1]["date"], recent[-1]["close"]
            fetched.append(
                CollectedPrice(cache_ticker, price, currency, "yf-batch", price_date, recent)
            )
    return fetched, errors


def normalize_earnings_date(value) -> str | None:
    if not value:
        return None
    if isinstance(value, (list, tuple)):
        value = value[0] if value else None
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()[:10]
    text = str(value)
    return text[:10] if text else None


def fetch_yahoo_earnings_date(ticker: str) -> str | None:
    import yfinance as yf

    symbol = normalize_yfinance_symbol(ticker) or ticker
    calendar = yf.Ticker(symbol).calendar or {}
    return normalize_earnings_date(calendar.get("Earnings Date"))


def _date_from_korean_text(text: str) -> str | None:
    match = re.search(r"(\d{4})년\s*(\d{1,2})월\s*(\d{1,2})일", text)
    if not match:
        return None
    year, month, day = (int(part) for part in match.groups())
    return f"{year:04d}-{month:02d}-{day:02d}"


def fetch_investing_kr_earnings_date(ticker: str) -> str | None:
    code = kr_ticker_code(ticker)
    search_url = f"https://api.investing.com/api/search/v2/search?q={quote(code)}"
    headers = {**INVESTING_HEADERS, "Accept": "application/json"}
    req = urllib.request.Request(search_url, headers=headers)
    with urllib.request.urlopen(req, timeout=8) as resp:
        search = json.loads(resp.read().decode("utf-8"))

    quote_url = None
    for item in search.get("quotes") or []:
        if str(item.get("symbol") or "") != code:
            continue
        if item.get("exchange") != "Seoul" and item.get("flag") != "South_Korea":
            continue
        quote_url = item.get("url")
        break
    if not quote_url:
        return None

    earnings_url = f"https://kr.investing.com{quote_url}-earnings"
    req = urllib.request.Request(earnings_url, headers=INVESTING_HEADERS)
    with urllib.request.urlopen(req, timeout=10) as resp:
        body = resp.read().decode("utf-8", "ignore")
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", unescape(body)))

    faq_match = re.search(r"다음 실적[^?]{0,160}?(\d{4}년\s*\d{1,2}월\s*\d{1,2}일)", text)
    if faq_match:
        return _date_from_korean_text(faq_match.group(1))
    table_match = re.search(r"발표일\s+마감 기준.*?(\d{4}년\s*\d{1,2}월\s*\d{1,2}일)", text)
    if table_match:
        return _date_from_korean_text(table_match.group(1))
    return None


def fetch_kr_earnings_date(ticker: str) -> str | None:
    """한국 종목 다음 실적발표일. 야후 캘린더가 1순위(2026-10-23 확인: 삼성전자·SK하이닉스 등 제공),
    없을 때만 Investing.com을 본다 — Investing 검색 API가 한국 종목에 빈 결과만 돌려줘
    한국 실적일이 사실상 수집되지 않고 있었다(111종목 중 4건, 그나마 ETF 오분류)."""
    try:
        found = fetch_yahoo_earnings_date(ticker)
    except Exception:
        found = None
    if found:
        return found
    time.sleep(0.8)   # Investing.com 요청 간격
    return fetch_investing_kr_earnings_date(ticker)


def fetch_fx_price(label: str) -> CollectedPrice | None:
    symbol = fx_yahoo_symbol(label)
    return fetch_yahoo_price(symbol, cache_ticker=label, currency="FX")


def fetch_index_price(label: str, history_start: str | None = None) -> CollectedPrice | None:
    meta = MARKET_INDEXES.get(label)
    if not meta:
        return None
    if label == "KOSPI":
        # 야후 ^KS11을 먼저 쓴다 — 네이버 일봉과 값이 정확히 같다. FDR 'KS11'은 2026-09-17 이후로
        # 갱신이 멈췄고 그 마지막 행도 장중 값이라(6,724.34 vs 실제 6,715.41) 일봉 복구가 안 됐다.
        # history_start(백필)는 긴 기간이 필요해 FDR 경로를 유지한다.
        if not history_start:
            try:
                yahoo = fetch_yahoo_price(YAHOO_INDEX_SYMBOL_OVERRIDES["KOSPI"], cache_ticker=label, currency=meta["currency"])
            except Exception:
                yahoo = None
            if yahoo is not None and yahoo.recent and len(yahoo.recent) > 1:
                return CollectedPrice(label, yahoo.price, meta["currency"], "yf-index", yahoo.price_date, yahoo.recent)
        from FinanceDataReader import DataReader as fdr

        try:
            df = fdr(meta["symbol"], history_start or recent_history_start())
        except Exception:
            df = None
        if df is None or df.empty or "Close" not in df:
            return fetch_yahoo_price(
                YAHOO_INDEX_SYMBOL_OVERRIDES["KOSPI"],
                cache_ticker=label,
                currency=meta["currency"],
            )
        recent = _rows_from_frame(df.dropna(subset=["Close"]), tail=7)
        if not recent:
            return None
        price_date, price = recent[-1]["date"], recent[-1]["close"]
        return CollectedPrice(label, price, meta["currency"], "fdr-index", price_date, recent)
    return fetch_yahoo_price(meta["symbol"], cache_ticker=label, currency=meta["currency"])


def fetch_crypto_krw(ticker: str) -> CollectedPrice | None:
    ticker = str(ticker or "").strip().upper()
    meta = CRYPTO_MARKETS.get(ticker)
    if not meta:
        return None
    market = str(meta["market"])
    ctx = ssl.create_default_context()
    req = urllib.request.Request(
        f"https://api.upbit.com/v1/ticker?markets={market}",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, context=ctx, timeout=10) as resp:
        data = json.loads(resp.read())
    if not data:
        return None
    price = float(data[0].get("trade_price") or 0)
    if price <= 0:
        return None
    price_date = datetime.now(KST).strftime("%Y-%m-%d")
    recent = fetch_crypto_daily_rows(market)
    if recent and recent[-1]["date"] == price_date:
        recent[-1] = {
            **recent[-1],
            "high": max(float(recent[-1].get("high") or price), price),
            "low": min(float(recent[-1].get("low") or price), price),
            "close": price,
        }
    elif recent:
        recent.append({"date": price_date, "open": price, "high": price, "low": price, "close": price})
    else:
        recent = [{"date": price_date, "open": price, "high": price, "low": price, "close": price}]
    return CollectedPrice(ticker, price, str(meta["currency"]), "upbit", price_date, recent[-7:])


def fetch_crypto_daily_rows(market: str, count: int = 7) -> list[dict[str, Any]]:
    ctx = ssl.create_default_context()
    req = urllib.request.Request(
        f"https://api.upbit.com/v1/candles/days?market={market}&count={count}",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, context=ctx, timeout=10) as resp:
        data = json.loads(resp.read())
    rows = [row for item in data or [] if (row := _upbit_candle_row(item)) is not None]
    return sorted(rows, key=lambda row: row["date"])


def fetch_crypto_history_rows(market: str, days: int = 3650) -> list[dict[str, Any]]:
    """Upbit KRW daily candles for long-horizon crypto technical indicators."""
    ctx = ssl.create_default_context()
    rows: dict[str, dict[str, Any]] = {}
    to_dt: datetime | None = None
    remaining = max(1, int(days))
    while remaining > 0:
        count = min(200, remaining)
        url = f"https://api.upbit.com/v1/candles/days?market={market}&count={count}"
        if to_dt is not None:
            url += f"&to={quote(to_dt.strftime('%Y-%m-%dT%H:%M:%S'))}"
        req = urllib.request.Request(url, headers={"Content-Type": "application/json"})
        data = None
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, context=ctx, timeout=10) as resp:
                    data = json.loads(resp.read())
                break
            except urllib.error.HTTPError as exc:
                if exc.code != 429 or attempt == 3:
                    raise
                time.sleep(1.0 * (attempt + 1))
        time.sleep(0.15)
        if not data:
            break
        oldest_utc = None
        for item in data:
            candle = _upbit_candle_row(item)
            if candle is not None:
                rows[candle["date"]] = candle
            utc_text = str(item.get("candle_date_time_utc") or "")
            if utc_text:
                parsed = datetime.strptime(utc_text[:19], "%Y-%m-%dT%H:%M:%S")
                oldest_utc = parsed if oldest_utc is None else min(oldest_utc, parsed)
        if len(data) < count or oldest_utc is None:
            break
        to_dt = oldest_utc - timedelta(seconds=1)
        remaining -= len(data)
    return [rows[key] for key in sorted(rows)]


def fetch_price(category: str, ticker: str, history_start: str | None = None) -> CollectedPrice | None:
    if category == "kr":
        return fetch_kr_price(ticker, history_start)
    if category == "fx":
        return fetch_fx_price(ticker)
    if category == "index":
        return fetch_index_price(ticker, history_start)
    if category == "crypto":
        return fetch_crypto_krw(ticker)
    return fetch_yahoo_price(ticker)
