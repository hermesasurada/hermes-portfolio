"""한국 상장 종목 일봉을 **실제 종가**로 맞춘다(2026-12-01 사용자 승인).

FinanceDataReader(네이버)는 한국 종목의 과거 종가를 분배금·배당·분사 반영 **수정주가**로 준다.
받는 날마다 과거 전체를 다시 깎으므로, 커버드콜 ETF는 몇 해 전 종가가 실제의 0.75배까지 내려가 있었다.
그대로 두면 ① 매수일 평가액이 실제 매수 금액보다 작아 가짜 손실이 나고 ② 성과에 배당을 따로 더하는
순간(performance_dividends) 분배금이 두 번 들어간다.

야후 원래 종가(auto_adjust=False)는 실제 체결가와 잘 맞지만(992건 중앙값 0.29%) 한국 종목은 하루씩
밀린 날이 섞여 있어 그대로 쓰지 않는다. 대신 **수정 배율만** 야후에서 구한다:
  배율 f = (DB 종가 ÷ 야후 종가)의 구간별 중앙값. 구간은 배당락일로 나눈다(수정 배율은 배당락일에만 바뀐다).
  실제 종가 = DB 종가 ÷ f. 날짜 정렬은 원래 DB(네이버) 그대로다.
같은 방법으로 되돌린 값은 실제 체결가와 중앙값 0.29%로 맞았다(되돌리기 전 1.90%, 8% 넘게 어긋난 168건 → 2건).
"""

from __future__ import annotations

import bisect
import sqlite3
import statistics
from datetime import date
from typing import Iterable

from .constants import KOREAN_SUFFIXES
from .corporate_actions import dedupe_dividend_event_rows, entitlement_date

MIN_SEGMENT_SAMPLES = 3      # 구간 배율을 믿는 최소 겹침 날짜 수
FACTOR_EPSILON = 1e-4        # 이보다 1에 가까우면 고치지 않는다


def is_korean_ticker(ticker: str) -> bool:
    return str(ticker or "").upper().endswith(KOREAN_SUFFIXES)


def kr_ex_dates(conn: sqlite3.Connection, ticker: str) -> list[str]:
    """배당락일 목록(이중 저장은 화면과 같은 규칙으로 걸러낸다)."""
    try:
        rows = [dict(row) for row in conn.execute(
            """
            SELECT ticker, ex_date, pay_date, record_date, declaration_date, amount, currency, source
            FROM dividend_events WHERE ticker = ? AND amount IS NOT NULL AND amount > 0
            """,
            (ticker,),
        )]
    except sqlite3.OperationalError:
        return []
    rows.sort(key=lambda event: entitlement_date(event) or date.min)
    return sorted({str(event["ex_date"])[:10] for event in dedupe_dividend_event_rows(rows) if event.get("ex_date")})


def segment_factors(
    db_closes: dict[str, float],
    yahoo_closes: dict[str, float],
    ex_dates: Iterable[str],
    *,
    latest_is_raw: bool = False,
) -> dict[str, float]:
    """날짜별 수정 배율 f(DB 종가 = 실제 종가 × f). 배당락일로 나눈 구간마다 DB/야후 비율의 중앙값.

    겹치는 날이 적은 구간은 가장 가까운 뒤 구간(없으면 앞 구간) 배율을 쓴다 — 수정 배율은 뒤로 갈수록 1에
    가까워지므로 뒤 구간이 더 보수적이다. 겹치는 날이 하나도 없으면 1.0(고치지 않음).

    latest_is_raw: FDR에서 막 받은(또는 받은 그대로 남긴) 값이면 참 — 마지막 배당락일 뒤는 깎이지 않은 실제
    종가이므로 그 구간 배율을 1로 못 박는다. 배당락일을 하나도 모르는 종목은 전 기간이 한 구간이라 아무것도
    고치지 않는다(2026-12-22: 배당보다 가격을 먼저 받은 신규 ETF 7종목이 전 기간 배율 하나로 나뉘어 과거가
    최대 9% 부풀고, 이어 붙인 날 가짜 급락이 생겼다).
    """
    bounds = sorted(set(ex_dates))
    segment = lambda day: bisect.bisect_right(bounds, day)  # noqa: E731 — 배당락일 당일부터 새 구간
    samples: dict[int, list[float]] = {}
    for day, close in db_closes.items():
        raw = yahoo_closes.get(day)
        if close and raw and close > 0 and raw > 0:
            samples.setdefault(segment(day), []).append(close / raw)
    medians = {key: statistics.median(values) for key, values in samples.items() if len(values) >= MIN_SEGMENT_SAMPLES}
    if latest_is_raw and db_closes:
        medians[segment(max(db_closes))] = 1.0
    ordered = sorted(medians)
    out: dict[str, float] = {}
    for day in db_closes:
        key = segment(day)
        factor = medians.get(key)
        if factor is None:
            later = [k for k in ordered if k > key]
            earlier = [k for k in ordered if k < key]
            factor = medians[later[0]] if later else medians[earlier[-1]] if earlier else 1.0
        out[day] = factor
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


def unadjust_rows(rows: list[dict], factors: dict[str, float]) -> list[dict]:
    """일봉 행(open·high·low·close)을 배율로 나눠 실제 가격으로. 원래(수정) 종가는 adj_close에 남긴다."""
    fixed = []
    for row in rows:
        factor = factors.get(str(row.get("date")), 1.0)
        if abs(factor - 1.0) <= FACTOR_EPSILON:
            fixed.append(row)
            continue
        new = dict(row)
        for key in ("open", "high", "low", "close"):
            if new.get(key) is not None:
                new[key] = float(new[key]) / factor
        if new.get("adj_close") is None and row.get("close") is not None:
            new["adj_close"] = float(row["close"])
        fixed.append(new)
    return fixed


def raw_kr_history_rows(conn: sqlite3.Connection | None, ticker: str, rows: list[dict],
                        yahoo_closes: dict[str, float] | None = None) -> list[dict]:
    """FDR 이력 행을 실제 가격으로 되돌린다. 야후를 못 받으면 원래 행을 그대로 돌려준다(로그만)."""
    if not rows or not is_korean_ticker(ticker):
        return rows
    if yahoo_closes is None:
        yahoo_closes = fetch_yahoo_kr_closes([ticker]).get(ticker, {})
    if not yahoo_closes:
        print(f"[kr-raw] {ticker}: yahoo closes unavailable — keeping FDR rows as-is")
        return rows
    ex_dates = kr_ex_dates(conn, ticker) if conn is not None else []
    db_closes = {str(row["date"]): float(row["close"]) for row in rows if row.get("close")}
    return unadjust_rows(rows, segment_factors(db_closes, yahoo_closes, ex_dates, latest_is_raw=True))


def drop_rows_before_latest_ex_date(conn: sqlite3.Connection | None, ticker: str, rows: list[dict], today: str) -> list[dict]:
    """일배치(최근 7일 재저장)용: 창 안에 배당락일이 있으면 그 전 날짜 행은 버린다.

    FDR은 배당락일 전 날짜를 깎아서 주므로, 이미 실제 종가로 저장된 지난 행을 덮어쓰면 안 된다.
    배당락일 당일과 그 뒤 행만 남긴다(그날부터는 깎이지 않은 실제 값이다)."""
    if not rows or conn is None or not is_korean_ticker(ticker):
        return rows
    first = min(str(row["date"]) for row in rows)
    window = [day for day in kr_ex_dates(conn, ticker) if first < day <= today]
    if not window:
        return rows
    latest = max(window)
    return [row for row in rows if str(row["date"]) >= latest]
