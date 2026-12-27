from __future__ import annotations

import re

from .constants import CRYPTO_MARKETS, ETF_BRANDS, FX_TICKERS, KOREAN_SUFFIXES, MARKET_INDEXES, US_ETF_TICKERS

# 노출명칭에서 떼어낼 법인격·구조 수식어 (해외 종목명 끝에 붙는 것들).
_NAME_LEGAL_SUFFIXES = {
    "inc", "incorporated", "corp", "corporation", "co", "company", "ltd", "limited",
    "plc", "pbc", "llc", "llp", "lp", "nv", "sa", "ag", "spa", "se", "kgaa", "ab",
    "oyj", "asa", "holding", "holdings", "group",
}
_NAME_CONNECTORS = {"&", "and"}

# 자동 클리너로는 못 만드는 노출명칭 예외 (티커 기준). 정식명이 너무 길거나
# 통칭이 다른 경우. 신규 추가·백필에서도 이 값이 우선한다.
DISPLAY_NAME_OVERRIDES = {
    "DE": "John Deere",                 # 정식명 'Deere & Company'
    "P911.DE": "Porsche",               # 정식명 'Dr. Ing. h.c. F. Porsche AG'
}


def display_name(name: str | None, ticker: str | None = None) -> str:
    """정식 종목명 → 노출명칭. 티커 오버라이드가 있으면 그것을, 없으면 끝에 붙는
    법인격 수식어(Inc·Corp·PBC·N.V.·Co.,Ltd. 등)와 선행 'The'를 제거한다."""
    if ticker:
        override = DISPLAY_NAME_OVERRIDES.get(str(ticker).strip().upper())
        if override:
            return override
    raw = (name or "").strip()
    if not raw:
        return raw
    words = re.sub(r"^[Tt]he\s+", "", raw).split()
    while len(words) > 1:
        tail = re.sub(r"[.,]", "", words[-1]).lower()   # 내부·끝 점/콤마 제거 후 비교
        if tail in _NAME_LEGAL_SUFFIXES or tail in _NAME_CONNECTORS or words[-1] in _NAME_CONNECTORS:
            words.pop()
        else:
            break
    cleaned = re.sub(r"\s*[&,]+\s*$", "", " ".join(words)).strip()
    return cleaned or raw


def normalize_tickers(tickers) -> list[str]:
    """티커 목록 정리: 공백 제거·대문자·중복 제거·정렬. 모듈마다 복제돼 있던 set-comprehension의 정본."""
    return sorted({str(ticker).strip().upper() for ticker in (tickers or []) if ticker and str(ticker).strip()})


def yahoo_price_divisor(symbol: str, source_currency: str | None) -> float:
    """야후 가격·배당을 저장 단위로 바꿀 때 나눌 값. 런던은 펜스(GBp)로 줘서 100, 나머지는 1.

    접미사로 정하지 않는다 — .L에는 파운드(VUSA.L)·달러(CSPX.L)로 거래되는 종목도 있다. .L인데 통화 표시가 없으면
    ValueError: 어느 단위인지 모르는 값을 저장하면 100배 틀린 가격이 섞인다(2026-12-27)."""
    currency = str(source_currency or "").strip()
    if currency == "GBp" or currency.upper() == "GBX":
        return 100.0
    if not currency and str(symbol or "").upper().endswith(".L"):
        raise ValueError(f"{symbol}: 야후 응답에 통화 단위가 없어 펜스인지 파운드인지 알 수 없습니다.")
    return 1.0


def ticker_currency(ticker: str) -> str:
    if ticker in CRYPTO_MARKETS:
        return "KRW"
    if ticker.endswith(KOREAN_SUFFIXES):
        return "KRW"
    # .MI/.MC/.OL/.ST를 몰라 USD로 돌려줬고, 그 값이 yfinance 배당 행의 통화로 저장돼
    # ENEL·IBE·LDO(EUR)·KOG(NOK)·SAAB(SEK) 배당 80행이 USD로 적혔다(2026-10-30).
    if ticker.endswith((".PA", ".DE", ".MI", ".MC", ".AS", ".BR", ".HE", ".LS", ".VI", ".IR", ".F")):
        return "EUR"
    if ticker.endswith(".OL"):
        return "NOK"
    if ticker.endswith(".ST"):
        return "SEK"
    if ticker.endswith(".CO"):
        return "DKK"
    if ticker.endswith(".L"):
        return "GBP"
    if ticker.endswith(".SW"):
        return "CHF"
    if ticker.endswith(".TO"):
        return "CAD"
    if ticker.endswith(".AX"):
        return "AUD"
    if ticker.endswith(".SI"):
        return "SGD"
    if ticker.endswith(".HK"):
        return "HKD"
    if ticker.endswith(".T"):
        return "JPY"
    if ticker.endswith(".TW"):
        return "TWD"
    if ticker.endswith((".SZ", ".SS")):
        return "CNY"
    return "USD"


def is_korean_stock_ticker(ticker: str) -> bool:
    return ticker.endswith(KOREAN_SUFFIXES)


def kr_ticker_code(ticker: str) -> str:
    """'005930.KS' → '005930'. KRX 단축코드(6자리 영숫자)만 남긴다."""
    code = str(ticker or "").strip().upper()
    for suffix in KOREAN_SUFFIXES:
        code = code.removesuffix(suffix)
    return code


def is_us_stock_ticker(ticker: str, currency: str | None) -> bool:
    if currency != "USD":
        return False
    if ticker in FX_TICKERS:
        return False
    if ticker in MARKET_INDEXES:
        return False
    return "." not in ticker


def normalize_yfinance_symbol(ticker: str) -> str | None:
    if ticker in CRYPTO_MARKETS:
        return f"{ticker}-KRW"
    if ticker in FX_TICKERS:
        return None
    if ticker in MARKET_INDEXES:
        return MARKET_INDEXES[ticker]["symbol"]
    return ticker


def account_label(member: str, account_type: str, account_name: str | None) -> str:
    if account_name:
        return account_name
    labels = {
        "overseas": "해외주식",
        "pension_kr": "연금저축",
        "retirement_kr": "퇴직연금",
        "kr_individual": "한국개별주",
        "bitcoin": "비트코인",
    }
    return labels.get(account_type, f"{member} {account_type}")


def account_kind(account_type: str) -> str:
    return "pension" if account_type in {"pension_kr", "retirement_kr"} else "general"


def account_scope(account_type: str) -> str | None:
    """Which security family an account may hold. Single source of truth shared
    by transaction validation and the API/frontend. (#5)"""
    if account_type == "overseas":
        return "overseas"
    if account_type == "kr_individual":
        return "kr_stock"
    if account_type in {"pension_kr", "retirement_kr"}:
        return "kr_etf"
    if account_type == "bitcoin":
        return "crypto"
    return None


def ticker_scope(ticker: str, name: str, category: str | None, currency: str | None) -> str | None:
    upper_ticker = ticker.upper()
    if upper_ticker in CRYPTO_MARKETS or category == "crypto":
        return "crypto"
    if category == "index":
        return None
    if category == "kr" or upper_ticker.endswith(KOREAN_SUFFIXES) or currency == "KRW":
        return "kr_etf" if asset_class(upper_ticker, name) == "etf" else "kr_stock"
    return "overseas"


def asset_class(ticker: str, name: str) -> str:
    if ticker in CRYPTO_MARKETS:
        return "crypto"
    upper_name = (name or "").upper()
    upper_ticker = ticker.upper()
    # 영문 조각 바로 뒤에 한글이 붙으면 회사명 일부다 — 'BNK금융지주'의 BNK를 BNK자산운용 ETF 브랜드로
    # 오인해 ETF로 분류했다(2026-10-23, 실적일 수집 제외·연금계좌 범위 오판). ETF는 'BNK 미국…'처럼 띈다.
    name_tokens = {
        match.group(0)
        for match in re.finditer(r"[A-Z0-9]+", upper_name)
        if not re.match(r"[가-힣]", upper_name[match.end():match.end() + 1])
    }
    if upper_ticker in US_ETF_TICKERS or any(token in name_tokens for token in ETF_BRANDS):
        return "etf"
    return "stock"
