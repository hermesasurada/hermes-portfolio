"""한국 상장 종목 일봉의 종가를 **실제 정규장 종가**로 맞춘다(2026-12-01 사용자 승인, 2026-12-22 방식 교체).

FinanceDataReader(네이버 차트)의 종가는 두 가지로 실제 종가가 아니다.
  ① 과거는 분배금·배당·유상증자·분할을 반영한 수정주가다.
  ② 한국거래소 애프터마켓(2026-09-14 개장, 20시까지)부터 개별주의 '종가'는 저녁 마지막 체결가다(ETF는 대상이 아니다).
그래서 종가만 다른 두 곳에서 받는다.
  - 네이버 일별 목록(m.stock): 과거 전체가 조정 없는 실제 가격이다. 9/14부터 개별주 종가는 여기서도 저녁 가격이지만,
    다음 거래일의 '전일 대비'가 정규장 종가 기준이라 되짚을 수 있다(다음 날이 분배락·권리락이면 기준가가 조정돼 못 쓴다).
  - 네이버 분봉: 최근 6거래일 정도만 남는다. 15:30 봉이 정규장 종가다 — 당일 저녁에는 이것뿐이다. ETF는 분배락이 지나면
    지난 분봉도 분배금만큼 깎아서 주므로(2026-12-28 21종목) ETF의 지난 날은 일별 목록에서 받는다.
야후 원래 종가(auto_adjust=False)는 대조와 단위 맞춤에 쓴다. 분할·큰 유상증자 앞 구간은 야후가 지금 주식 단위로 바꿔
주므로 그 배율(실제 ÷ 야후)로 나눠 같은 단위를 쓴다. 하루씩 밀린 날이 섞여 있어 야후 값을 그대로 쓰지는 않는다.
"""

from __future__ import annotations

import json
import statistics
import time
import urllib.request
from datetime import datetime

from .constants import KOREAN_SUFFIXES
from .paths import KST

AFTER_MARKET_START = "2026-09-14"
SESSION_CLOSE_READY = (15, 40)   # 이 시각부터 15:30 동시호가 봉이 확정돼 있다
MATCH_TOLERANCE = 1e-3           # 두 소스의 종가를 같다고 보는 차이
UNIT_WINDOW = 15                 # 단위 배율을 잴 때 앞뒤로 보는 거래일 수(야후가 6일 내리 틀린 구간이 있었다)
LIST_PAGE_SIZE = 60              # 목록 API가 받아 주는 최대
_HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://m.stock.naver.com/"}


def is_korean_ticker(ticker: str) -> bool:
    return str(ticker or "").upper().endswith(KOREAN_SUFFIXES)


def _get_json(url: str):
    with urllib.request.urlopen(urllib.request.Request(url, headers=_HEADERS), timeout=10) as response:
        return json.loads(response.read().decode("utf-8", "replace"))


def _number(value) -> float:
    return float(str(value).replace(",", ""))


def _same(a: float | None, b: float | None) -> bool:
    return bool(a and b and abs(a / b - 1.0) < MATCH_TOLERANCE)


def fetch_session_close(code: str, day: str) -> float | None:
    """그날 정규장 종가(15:30 동시호가 봉). 종가 거래가 없었거나 분봉이 이미 지워졌으면 None."""
    stamp = day.replace("-", "")
    bars = _get_json(f"https://api.stock.naver.com/chart/domestic/item/{code}/minute"
                     f"?startDateTime={stamp}1530&endDateTime={stamp}1539")
    prices = [float(bar["currentPrice"]) for bar in bars if str(bar.get("localDateTime", "")).startswith(stamp)]
    return prices[-1] if prices and prices[-1] > 0 else None


def fetch_listed_closes(code: str, since: str) -> dict[str, tuple[float, float]]:
    """네이버 일별 목록: 날짜 → (목록 종가, 전일 대비 기준가). since가 든 쪽까지 거슬러 받는다."""
    out: dict[str, tuple[float, float]] = {}
    page = 1
    while True:
        rows = _get_json(f"https://m.stock.naver.com/api/stock/{code}/price?pageSize={LIST_PAGE_SIZE}&page={page}")
        for row in rows:
            close = _number(row["closePrice"])
            out[str(row["localTradedAt"])[:10]] = (close, close - _number(row["compareToPreviousClosePrice"]))
        if len(rows) < LIST_PAGE_SIZE or min(out) <= since:
            return out
        page += 1
        time.sleep(0.05)


def _on_tick(price: float) -> bool:
    """실제로 체결될 수 있는 가격인가(호가 단위의 배수). 야후가 조정한 값은 거의 다 어긋난다."""
    step = 1 if price < 2000 else 5 if price < 5000 else 10 if price < 50000 else 50 if price < 200000 else 500
    return abs(price / step - round(price / step)) < 1e-9


def official_closes(listed: dict[str, tuple[float, float]], yahoo: dict[str, float]) -> dict[str, float]:
    """날짜 → 실제 정규장 종가(조정 없음). 애프터마켓 이후의 마지막 날은 되짚을 다음 날이 없어 뺀다."""
    days = sorted(listed)
    out: dict[str, float] = {}
    for index, day in enumerate(days):
        close = listed[day][0]
        if day >= AFTER_MARKET_START and not _same(close, yahoo.get(day)):
            if index + 1 == len(days):
                continue
            derived, reference = listed[days[index + 1]][1], yahoo.get(day)
            # 야후가 되짚은 값과도 다르면 다음 날 기준가가 조정된 날(권리락)이거나 야후 쪽 오류다.
            close = reference if reference and not _same(derived, reference) and _on_tick(reference) else derived
        out[day] = close
    return out


def unit_factors(actual: dict[str, float], yahoo: dict[str, float]) -> dict[str, float]:
    """날짜별 단위 배율 f(지금 주식 단위 종가 = 실제 종가 ÷ f). 야후가 바꾸지 않은 구간은 1.

    배율은 분할·유상증자 날에만 바뀌므로 앞뒤 며칠의 중앙값 가운데 그날 비율에 가까운 쪽을 쓴다 —
    경계에서도 제 구간을 고르고, 하루 밀린 야후 날은 이웃 값이 덮는다."""
    days = [day for day in sorted(actual) if yahoo.get(day)]
    ratios = [actual[day] / yahoo[day] for day in days]
    known: dict[str, float] = {}
    for i, day in enumerate(days):
        sides = [statistics.median(side) for side in (ratios[max(0, i - UNIT_WINDOW):i + 1], ratios[i:i + UNIT_WINDOW + 1])
                 if len(side) >= 3]
        factor = min(sides, key=lambda value: abs(value / ratios[i] - 1.0)) if sides else 1.0
        known[day] = 1.0 if abs(factor - 1.0) < MATCH_TOLERANCE else factor
    # 앞뒤 배율이 같은 짧은 구간은 단위가 바뀐 것이 아니라 야후 오류다(권리락 직전 며칠만 조정해 준 사례가 여럿이다).
    runs: list[list[str]] = []
    for day in days:
        if runs and _same(known[runs[-1][-1]], known[day]):
            runs[-1].append(day)
        else:
            runs.append([day])
    for before, run, after in zip(runs, runs[1:], runs[2:]):
        if len(run) <= UNIT_WINDOW and _same(known[before[-1]], known[after[0]]):
            known.update(dict.fromkeys(run, known[before[-1]]))
    out: dict[str, float] = {}
    factor = 1.0
    for day in sorted(actual, reverse=True):   # 야후에 없는 날은 바로 뒤 날짜의 배율
        factor = out[day] = known.get(day, factor)
    return out


def fetch_yahoo_kr_closes(tickers: list[str], period: str = "max", chunk_size: int = 40) -> dict[str, dict[str, float]]:
    """야후 원래 종가(auto_adjust=False) — 날짜 → 종가. 실패한 종목은 빈 사전."""
    import yfinance as yf

    out: dict[str, dict[str, float]] = {}
    for offset in range(0, len(tickers), chunk_size):
        chunk = tickers[offset: offset + chunk_size]
        try:
            frame = yf.download(chunk, period=period, auto_adjust=False, actions=False,
                                group_by="ticker", threads=True, progress=False)
        except Exception as exc:  # 한 묶음 실패가 다른 묶음을 막지 않는다
            print(f"[kr-raw] yahoo chunk failed ({len(chunk)}): {exc}")
            frame = None
        for ticker in chunk:
            closes: dict[str, float] = {}
            try:
                # group_by="ticker"는 한 종목만 받아도 (종목, 열) 두 단 열을 준다 — 단 수로 고른다.
                columns = getattr(frame, "columns", None)
                multi = getattr(columns, "nlevels", 1) > 1
                sub = frame[ticker] if multi and ticker in columns.get_level_values(0) else frame
                for stamp, value in sub["Close"].dropna().items():
                    if float(value) > 0:
                        closes[stamp.strftime("%Y-%m-%d")] = float(value)
            except Exception:
                closes = {}
            out[ticker] = closes
    return out


def rescale_row(row: dict, listed_close: float, close: float) -> dict:
    """행의 시·고·저를 listed_close(그 행의 종가와 같은 시점의 가격) 기준으로 되돌리고 종가를 바꾼다."""
    scale = listed_close / float(row["close"])
    new = dict(row)
    for key in ("open", "high", "low"):
        if new.get(key) is not None:
            new[key] = float(new[key]) * scale
    new["close"] = close
    if new.get("high") is not None:
        new["high"] = max(new["high"], close)
    if new.get("low") is not None:
        new["low"] = min(new["low"], close)
    return new


def raw_kr_history_rows(ticker: str, rows: list[dict]) -> list[dict]:
    """FDR 이력 행을 실제 가격으로. 실제 종가를 끝내 모르는 날은 뺀다(수정주가·저녁 가격을 섞지 않는다)."""
    if not rows or not is_korean_ticker(ticker):
        return rows
    code = ticker.split(".")[0]
    listed = fetch_listed_closes(code, min(str(row["date"]) for row in rows))
    yahoo = fetch_yahoo_kr_closes([ticker]).get(ticker, {})
    actual = official_closes(listed, yahoo)
    last = max(listed, default="")
    if last and last not in actual:
        close = latest_session_close(code, last, listed[last][0])
        if close:
            actual[last] = close
    factors = unit_factors(actual, yahoo)
    return [rescale_row(row, listed[day][0] / factors[day], actual[day] / factors[day])
            for row in rows if (day := str(row["date"])) in actual]


def session_close_pending(day: str, now: datetime | None = None) -> bool:
    """day의 정규장이 아직 끝나지 않았나(끝나기 전에는 현재가가 곧 그날 값이다)."""
    now = now or datetime.now(KST)
    return day == now.date().isoformat() and (now.hour, now.minute) < SESSION_CLOSE_READY


def latest_session_close(code: str, day: str, current: float) -> float | None:
    return current if session_close_pending(day) else fetch_session_close(code, day)


def daily_kr_rows(ticker: str, recent: list[dict], stored: set[str]) -> list[dict]:
    """일배치가 저장할 행: 마지막 거래일, 그 앞 거래일(종가만 다시 확인), DB에 없는 날.

    그 밖의 지난 행은 이미 실제 종가로 저장돼 있어 덮지 않는다 — FDR은 분배락 전 날짜를 깎아서 주고 개별주 종가는 저녁
    가격이다. 정규장 종가를 못 구한 행은 저장하지 않는다. 종가 거래가 없던 날(거래정지, 한산한 ETF)만 FDR 값을 쓴다."""
    code = ticker.split(".")[0]
    out = []
    for index, row in enumerate(recent):
        day, latest = str(row["date"]), index == len(recent) - 1
        if not latest and index != len(recent) - 2 and day in stored:
            continue
        if latest and session_close_pending(day):
            out.append(row)
            continue
        if latest or not _is_etf(ticker):
            close = fetch_session_close(code, day)
        else:   # ETF의 지난 분봉은 분배락 뒤 깎인 값이다. 목록 종가는 조정이 없고 ETF는 애프터마켓도 없다
            close = fetch_listed_closes(code, day).get(day, (None, None))[0]
        if close is None:
            if not latest:
                continue
            if row.get("volume") and not _is_etf(ticker):
                raise ValueError(f"정규장 종가 없음({day})")
            close = float(row["close"])
        if not latest and day in stored:
            out.append({"date": day, "close": close})
        else:
            out.append(rescale_row(row, float(row["close"]), close))
    return out


def _is_etf(ticker: str) -> bool:
    from .db import connect
    from .tickers import asset_class

    with connect() as conn:
        row = conn.execute("SELECT name FROM tickers WHERE ticker = ?", (ticker,)).fetchone()
    return asset_class(ticker, (row["name"] if row else "") or "") == "etf"
