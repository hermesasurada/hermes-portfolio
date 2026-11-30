from __future__ import annotations

# 순서 = 중요도(2026-11-30 사용자 지시) — 관심목록 '환율' 그룹 기본 순서가 이 순서를 따른다.
# 보유 노출이 큰 달러·엔·유로 → 한국 최대 교역국 위안 → 나머지는 세계 외환 거래 비중 순.
FX_TICKERS = (
    "USDKRW", "JPYKRW", "EURKRW", "CNYKRW",
    "GBPKRW", "CHFKRW", "AUDKRW", "CADKRW", "HKDKRW", "SGDKRW", "TWDKRW",
)
FX_NAMES = {
    "USDKRW": "달러/원",
    "EURKRW": "유로/원",
    "JPYKRW": "엔/원",
    "CNYKRW": "위안/원",
    "TWDKRW": "대만 달러/원",
    "GBPKRW": "파운드/원",
    "CHFKRW": "스위스 프랑/원",
    "CADKRW": "캐나다 달러/원",
    "AUDKRW": "호주 달러/원",
    "SGDKRW": "싱가포르 달러/원",
    "HKDKRW": "홍콩 달러/원",
}
FX_DEFAULT_RATES = {
    "USD": 1450.0,
    "EUR": 1700.0,
    "JPY": 9.3,
    "CNY": 205.0,
    "TWD": 47.0,
    "GBP": 1950.0,
    "CHF": 1800.0,
    "CAD": 1070.0,
    "AUD": 950.0,
    "SGD": 1130.0,
    "HKD": 185.0,
    "NOK": 140.0,
    "SEK": 150.0,
    "DKK": 225.0,
    "KRW": 1.0,
}
CRYPTO_MARKETS = {
    "BTC": {"name": "Bitcoin", "market": "KRW-BTC", "currency": "KRW"},
    "ETH": {"name": "이더리움", "market": "KRW-ETH", "currency": "KRW"},
    "SOL": {"name": "솔라나", "market": "KRW-SOL", "currency": "KRW"},
    "XRP": {"name": "리플", "market": "KRW-XRP", "currency": "KRW"},
    "DOGE": {"name": "도지코인", "market": "KRW-DOGE", "currency": "KRW"},
}

# 배당 조회 윈도우 — 과거 30일·미래 1년 (dividends/dividend_sources/dividend_schedule 공용)
DIVIDEND_LOOKBACK_DAYS = 30
DIVIDEND_LOOKAHEAD_DAYS = 365

KOREAN_SUFFIXES = (".KS", ".KQ")
LOCAL_MARKET_SUFFIXES = (".KS", ".KQ", ".T", ".TO", ".PA", ".DE", ".L", ".SW", ".AX", ".SI", ".HK")
KOREAN_ETF_BRANDS = (
    "KODEX", "TIGER", "RISE", "ACE", "SOL", "PLUS", "HANARO", "KIWOOM",
    "TIMEFOLIO", "TIME", "KOACT", "WON", "1Q", "FOCUS", "BNK", "TRUSTON",
    # Rebranded products can remain registered under their legacy names.
    "KBSTAR", "KINDEX", "ARIRANG", "KOSEF",
)
ETF_BRANDS = (*KOREAN_ETF_BRANDS, "ETF", "ETN", "QQQ")
# US ETF tickers that carry no obvious name token (used by asset_class).
US_ETF_TICKERS = frozenset(
    {
        "QLD", "TSLL", "TQQQ", "SQQQ", "SOXL", "SOXS", "SPY", "VOO", "VTI",
        "IVV", "QQQ", "DIA", "IWM", "ARKK", "ARKG", "SCHD",
        "1629.T", "200A.T",
    }
)
MARKET_INDEXES = {
    "SP500": {"name": "S&P 500", "symbol": "^GSPC", "currency": "USD", "region": "US"},
    "NASDAQ": {"name": "NASDAQ 종합", "symbol": "^IXIC", "currency": "USD", "region": "US"},
    "NASDAQ100": {"name": "NASDAQ 100", "symbol": "^NDX", "currency": "USD", "region": "US"},
    "DOW": {"name": "Dow", "symbol": "^DJI", "currency": "USD", "region": "US"},
    "RUSSELL2000": {"name": "Russell 2000", "symbol": "^RUT", "currency": "USD", "region": "US"},
    "KOSPI": {"name": "KOSPI", "symbol": "KS11", "currency": "KRW", "region": "KR"},
    # 코스닥(2026-11-30, td·xw·wm 지수 칩용) — 야후 ^KQ11. 코스피처럼 네이버·FDR 경로는 없다
    "KOSDAQ": {"name": "KOSDAQ", "symbol": "^KQ11", "currency": "KRW", "region": "KR"},
    "NIKKEI225": {"name": "Nikkei 225", "symbol": "^N225", "currency": "JPY", "region": "JP"},
    "SHANGHAI": {"name": "Shanghai Composite", "symbol": "000001.SS", "currency": "CNY", "region": "CN"},
    "HANGSENG": {"name": "Hang Seng", "symbol": "^HSI", "currency": "HKD", "region": "HK"},
    "TAIWAN": {"name": "Taiwan Weighted", "symbol": "^TWII", "currency": "TWD", "region": "TW"},
    "NIFTY50": {"name": "Nifty 50", "symbol": "^NSEI", "currency": "INR", "region": "IN"},
    "FTSE100": {"name": "FTSE 100", "symbol": "^FTSE", "currency": "GBP", "region": "GB"},
    "DAX": {"name": "DAX", "symbol": "^GDAXI", "currency": "EUR", "region": "DE"},
    "CAC40": {"name": "CAC 40", "symbol": "^FCHI", "currency": "EUR", "region": "FR"},
    "EUROSTOXX50": {"name": "Euro Stoxx 50", "symbol": "^STOXX50E", "currency": "EUR", "region": "EU"},
    # 원자재 선물(2026-12-01, td 9588 "금/은/구리 티커칩") — td·xw·wm 원자재 칩 시세용. 지수와 같은 경로로 수집한다.
    # region CMDTY는 거래 시간표(INDEX_REGION_SESSIONS)에 없어 거의 24시간 도는 선물을 장 마감으로 표시하지 않는다(주말만 휴장).
    "GOLD": {"name": "금 선물", "symbol": "GC=F", "currency": "USD", "region": "CMDTY"},
    "SILVER": {"name": "은 선물", "symbol": "SI=F", "currency": "USD", "region": "CMDTY"},
    "COPPER": {"name": "구리 선물", "symbol": "HG=F", "currency": "USD", "region": "CMDTY"},
}

# 외부 사이트 조회용 브라우저 User-Agent — 모듈마다 복제돼 있던 문자열의 정본
BROWSER_USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/125.0 Safari/537.36"
