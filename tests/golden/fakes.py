"""대조 기록 공용 — 실시간 시세의 가짜 응답. 값은 DB 사본의 마지막 종가에서 티커 해시로 정해져 실행마다 같다.
외부 호출 없이 장중·장외·실패 경로를 태우기 위한 것이라 시세로서의 뜻은 없다."""
import hashlib
import sqlite3
import urllib.error
from zoneinfo import ZoneInfo

from freeze import KST


def H(text, n=4):
    return int(hashlib.md5(text.encode()).hexdigest()[:n], 16)


def bump(symbol, salt):
    """티커마다 정해진 ±3% 안의 배율."""
    return 1 + ((H(symbol + salt) % 600) - 300) / 10000


def last_closes(db_path):
    conn = sqlite3.connect(db_path)
    rows = conn.execute(
        "SELECT d.ticker, d.close FROM daily_prices d JOIN (SELECT ticker, MAX(date) m FROM daily_prices "
        "WHERE close IS NOT NULL GROUP BY ticker) x ON x.ticker = d.ticker AND x.m = d.date WHERE d.close IS NOT NULL")
    out = {str(ticker).upper(): float(close) for ticker, close in rows}
    conn.close()
    return out


def us_market_state(frozen):
    eastern = frozen.astimezone(ZoneInfo("America/New_York"))
    minutes = eastern.hour * 60 + eastern.minute
    return "REGULAR" if 570 <= minutes < 960 else "PRE" if minutes < 570 else "POST"


def yahoo_batch(frozen, last, mode=None):
    """us_live_quotes.yahoo_quote_batch 대역. mode["mode"]: ok | transient(연결 실패) | blocked(429)."""
    state = us_market_state(frozen)
    stamp = int(frozen.timestamp())
    mode = mode if mode is not None else {"mode": "ok"}

    def fake(symbols, chunk_size=120):
        if mode["mode"] == "transient":
            raise urllib.error.URLError("fake dns failure")
        if mode["mode"] == "blocked":
            raise urllib.error.HTTPError("https://fake", 429, "Too Many Requests", {}, None)
        out = {}
        for n, symbol in enumerate(dict.fromkeys(symbols)):
            key = symbol.upper()
            if H(key, 2) % 17 == 0:
                continue   # 일부는 시세 없음(누락 경로)
            close = last.get(key) or (100 + H(key) % 900)
            regular = round(close * bump(key, "r"), 4)
            row = {"symbol": key, "marketState": state, "regularMarketPrice": regular, "regularMarketPreviousClose": close,
                   "regularMarketOpen": round(close * 1.001, 4), "regularMarketDayHigh": round(max(regular, close) * 1.004, 4),
                   "regularMarketDayLow": round(min(regular, close) * 0.996, 4), "regularMarketVolume": 1000 + n,
                   "preMarketPrice": round(close * bump(key, "p"), 4), "postMarketPrice": round(regular * bump(key, "a"), 4),
                   "regularMarketTime": stamp}
            if H(key + "o", 2) % 9 == 0:
                row["regularMarketOpen"] = round(regular * 1.2, 4)   # 범위 밖 시가(묵은 시가 경로)
            if H(key + "x", 2) % 13 == 0:
                row.pop("regularMarketDayHigh")                       # 시·고·저 불완전
            out[key] = row
        return out

    return fake


def nxt_fetch(frozen, last):
    """kr_live_quotes._fetch_one 대역."""
    trade_time = frozen.astimezone(KST).strftime("%Y%m%d%H%M%S")

    def fake(code):
        close = last.get(code + ".KS") or last.get(code + ".KQ")
        if close is None or H(code, 2) % 11 == 0:
            return None
        return {"nowPrice": f"{round(close * bump(code, 'n')):,}", "marketStatus": "OPEN", "tradeTime": trade_time}

    return fake


def install_live_quotes(frozen, last, mode=None):
    """웹·수집 양쪽의 실시간 시세 조회를 대역으로 바꾼다(서비스 코드를 import한 뒤에 부른다)."""
    from portfolio_core import kr_live_quotes, snapshot_collector, us_live_quotes

    batch = yahoo_batch(frozen, last, mode)
    us_live_quotes.yahoo_quote_batch = batch
    us_live_quotes.schedule_us_live_fallback = lambda *_args, **_kwargs: None
    snapshot_collector.yahoo_quote_batch = batch
    kr_live_quotes._fetch_one = nxt_fetch(frozen, last)
