from __future__ import annotations

import json
import re
import threading
import time
import urllib.request
from datetime import date, timedelta
from urllib.parse import quote

from .constants import CRYPTO_MARKETS, MARKET_INDEXES
from .db import connect
from .price_store import infer_category
from .tickers import kr_ticker_code, normalize_yfinance_symbol, ticker_currency

_KRX_LISTING_CACHE: dict = {"df": None, "ts": 0.0}
_KRX_LISTING_TTL = 6 * 3600
_KRX_LISTING_LOCK = threading.Lock()


def _recent_krx_listing_cache():
    import pandas as pd

    base_url = "https://raw.githubusercontent.com/FinanceData/fdr_krx_data_cache/refs/heads/master/data/listing/krx"
    for days_ago in range(1, 11):
        target = date.today() - timedelta(days=days_ago)
        try:
            return pd.read_csv(
                f"{base_url}/{target.isoformat()}.csv",
                dtype={"Code": str, "Dept": str, "ChangeCode": str, "MarketId": str},
            )
        except Exception:
            continue
    return None


def _krx_listing_df():
    with _KRX_LISTING_LOCK:
        now = time.time()
        cached = _KRX_LISTING_CACHE["df"]
        if cached is None or now - _KRX_LISTING_CACHE["ts"] > _KRX_LISTING_TTL:
            from FinanceDataReader import StockListing

            try:
                cached = StockListing("KRX")
            except Exception:
                cached = _recent_krx_listing_cache()
            _KRX_LISTING_CACHE.update({"df": cached, "ts": now})
        return cached


def lookup_krx_listing(query: str) -> dict | None:
    text = str(query or "").strip()
    if not text:
        return None
    compact = re.sub(r"\s+", "", text).upper()
    try:
        frame = _krx_listing_df()
    except Exception:
        return None
    if frame is None or frame.empty:
        return None
    code_column = "Code" if "Code" in frame.columns else "Symbol"
    if code_column not in frame.columns or "Name" not in frame.columns:
        return None
    rows = frame.copy()
    rows["_code"] = rows[code_column].astype(str).str.zfill(6)
    rows["_name"] = rows["Name"].astype(str)
    matched = rows[rows["_code"] == kr_ticker_code(compact)]
    if matched.empty:
        matched = rows[rows["_name"].str.upper() == compact]
    if matched.empty:
        matched = rows[rows["_name"].str.contains(text, case=False, regex=False, na=False)]
    if matched.empty:
        return None
    row = matched.iloc[0]
    market_id = str(row.get("MarketId") or row.get("Market") or "")
    suffix = ".KQ" if market_id.upper() in {"KSQ", "KOSDAQ"} else ".KS"
    return {
        "ticker": f"{str(row['_code']).zfill(6)}{suffix}",
        "name": str(row["_name"]),
        "currency": "KRW",
        "category": "kr",
        "region": "KR",
    }


def resolve_kr_suffix(code: str) -> str:
    listing = lookup_krx_listing(code)
    resolved = (listing or {}).get("ticker")
    return resolved if resolved and resolved.endswith((".KS", ".KQ")) else f"{code}.KS"


def normalize_lookup_ticker(value: str) -> str:
    ticker = re.sub(r"\s+", "", str(value or "")).upper()
    return resolve_kr_suffix(ticker) if re.fullmatch(r"\d{6}", ticker) else ticker


# 유럽 거래소(.PA·.DE 밖 — 런던·밀라노·마드리드·스톡홀름·오슬로·빈·스위스 등, 2026-11-29 사용자 지시)
_EUROPE_SUFFIXES = (".PA", ".DE", ".L", ".MI", ".MC", ".ST", ".OL", ".VI", ".SW", ".AS", ".BR", ".CO", ".HE",
                    ".IR", ".LS", ".WA")
# 홍콩·대만·중국 거래소(2026-11-29 사용자 지시 — 그 전엔 아래 규칙에 없어 전부 US로 저장됐다)
_ASIA_SUFFIX_REGION = ((".HK", "HK"), (".TWO", "TW"), (".TW", "TW"), (".SS", "CN"), (".SZ", "CN"))


def ticker_region(ticker: str, category: str) -> str:
    if category == "kr":
        return "KR"
    if ticker.upper().endswith(_EUROPE_SUFFIXES):
        return "EU"
    if ticker.endswith(".T"):
        return "JP"
    upper = ticker.upper()
    for suffix, region in _ASIA_SUFFIX_REGION:
        if upper.endswith(suffix):
            return region
    if category == "index":
        return MARKET_INDEXES.get(ticker, {}).get("region") or "US"
    return "US"


def lookup_registered_name(query: str) -> dict | None:
    compact = re.sub(r"\s+", "", str(query or "")).upper()
    if not compact:
        return None
    with connect() as conn:
        row = conn.execute(
            """
            SELECT ticker, name, currency, category, region
            FROM tickers
            WHERE REPLACE(UPPER(name), ' ', '') = ?
               OR REPLACE(UPPER(name), ' ', '') LIKE ?
            ORDER BY CASE WHEN REPLACE(UPPER(name), ' ', '') = ? THEN 0 ELSE 1 END,
                     LENGTH(name), ticker
            LIMIT 1
            """,
            (compact, f"%{compact}%", compact),
        ).fetchone()
    if not row:
        return None
    category = infer_category(row["ticker"], row["category"])
    return {
        "ticker": row["ticker"],
        "name": row["name"] or row["ticker"],
        "currency": row["currency"] or ticker_currency(row["ticker"]),
        "category": category,
        "region": row["region"] or ticker_region(row["ticker"], category),
    }


def lookup_korean_ticker(ticker: str) -> dict | None:
    code = kr_ticker_code(ticker)
    url = f"https://stock.naver.com/api/domestic/detail/{quote(code)}/detail?codeType=KRX"
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    # 없는 코드는 네이버가 404를 준다. 실패는 None으로 넘겨 호출부(lookup_ticker)가 KRX 상장목록으로
    # 폴백하게 한다 — 예외를 올리면 폴백 없이 관심종목 등록 전체가 500으로 끝난다(2026-11-09).
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            obj = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError) as exc:
        print(f"[ticker_lookup] naver detail failed for {code}: {exc}")
        return None
    name = obj.get("stockName") or obj.get("stockEndType") or obj.get("itemName") or obj.get("itemname")
    if not name:
        return None
    return {"ticker": ticker, "name": str(name), "currency": "KRW", "category": "kr", "region": "KR"}


def lookup_yahoo_ticker(ticker: str) -> dict | None:
    import yfinance as yf

    symbol = normalize_yfinance_symbol(ticker) or ticker
    info = yf.Ticker(symbol).info or {}
    name = info.get("longName") or info.get("shortName") or info.get("displayName")
    if not name:
        return None
    currency = info.get("currency") or ticker_currency(ticker)
    category = infer_category(ticker)
    return {
        "ticker": ticker,
        "name": str(name),
        "currency": str(currency).upper(),
        "category": category,
        "region": ticker_region(ticker, category),
        # country는 그룹 자동 배정용, quote_type은 이름과 무관하게 ETF를 구분하도록 보존한다.
        "country": info.get("country") or None,
        "quote_type": info.get("quoteType") or None,
    }


# 회사명으로 찾기(2026-12-27): 티커로 못 찾은 입력('AstraZeneca')을 야후 검색에 넣어 후보를 보여 준다.
YAHOO_SEARCH_URL = "https://query1.finance.yahoo.com/v1/finance/search"
SEARCH_QUOTE_TYPES = {"EQUITY": "주식", "ETF": "ETF"}
SEARCH_LIMIT = 6


def search_ticker_candidates(query: str) -> list[dict]:
    """회사명 → 종목 후보 [{ticker, name, exchange, type}]. 주식·ETF만, 최대 SEARCH_LIMIT개.
    검색이 실패하면 빈 목록이다 — 후보가 없으면 호출한 쪽이 원래의 '찾지 못했습니다'를 그대로 낸다."""
    text = str(query or "").strip()
    if not text:
        return []
    url = f"{YAHOO_SEARCH_URL}?q={quote(text)}&quotesCount=10&newsCount=0&listsCount=0"
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(request, timeout=6) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError) as exc:
        print(f"[ticker_lookup] yahoo search failed for {text!r}: {exc}")
        return []
    candidates: list[dict] = []
    seen: set[str] = set()
    for item in (payload.get("quotes") or []) if isinstance(payload, dict) else []:
        if not isinstance(item, dict):
            continue
        symbol = str(item.get("symbol") or "").strip().upper()
        kind = SEARCH_QUOTE_TYPES.get(str(item.get("quoteType") or "").upper())
        if not symbol or symbol in seen or not kind:
            continue
        seen.add(symbol)
        candidates.append({
            "ticker": symbol,
            "name": str(item.get("longname") or item.get("shortname") or symbol),
            "exchange": str(item.get("exchDisp") or item.get("exchange") or ""),
            "type": kind,
        })
        if len(candidates) >= SEARCH_LIMIT:
            break
    return candidates


def lookup_ticker(value: str) -> dict:
    raw_value = str(value or "").strip()
    ticker = normalize_lookup_ticker(value)
    if not ticker:
        raise ValueError("종목코드를 입력해야 합니다.")
    if not re.fullmatch(r"[A-Z0-9.^-]+", ticker):
        found = lookup_registered_name(raw_value) or lookup_krx_listing(raw_value)
        if found:
            return found
        raise ValueError(f"{raw_value} 종목을 찾지 못했습니다.")
    if ticker in MARKET_INDEXES:
        meta = MARKET_INDEXES[ticker]
        return {"ticker": ticker, "name": meta["name"], "currency": meta["currency"], "category": "index", "region": meta["region"]}
    if ticker in CRYPTO_MARKETS:
        meta = CRYPTO_MARKETS[ticker]
        return {"ticker": ticker, "name": meta["name"], "currency": meta["currency"], "category": "crypto", "region": "KR"}
    with connect() as conn:
        row = conn.execute(
            "SELECT ticker, name, currency, category, region FROM tickers WHERE UPPER(ticker) = ?",
            (ticker,),
        ).fetchone()
    if row and row["name"]:
        category = infer_category(row["ticker"], row["category"])
        return {
            "ticker": row["ticker"],
            "name": row["name"],
            "currency": row["currency"] or ticker_currency(row["ticker"]),
            "category": category,
            "region": row["region"] or ticker_region(row["ticker"], category),
        }
    if ticker.endswith((".KS", ".KQ")):
        found = lookup_korean_ticker(ticker) or lookup_krx_listing(ticker)
    elif re.fullmatch(r"[A-Z]{6,}", ticker):
        # 여섯 글자가 넘는 영문은 티커가 아니라 회사명이다('ASTRAZENECA') — 야후에 종목으로 묻지 않는다
        # (없는 종목 조회는 느리고 오류 기록만 남긴다). 호출한 쪽이 이름 검색으로 넘긴다.
        found = None
    else:
        found = lookup_yahoo_ticker(ticker)
    if not found:
        raise ValueError(f"{ticker} 종목명을 찾지 못했습니다.")
    return found


def is_registered_ticker(ticker: str) -> bool:
    symbol = str(ticker or "").strip().upper()
    if not symbol:
        return False
    with connect() as conn:
        return conn.execute("SELECT 1 FROM tickers WHERE UPPER(ticker) = ? LIMIT 1", (symbol,)).fetchone() is not None
