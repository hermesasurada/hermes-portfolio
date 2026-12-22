from __future__ import annotations

import zlib
from datetime import date, datetime

from .db import connect, ensure_dividend_tables
from .dividend_sources import (
    POLYGON_FULL_REFRESH_DAYS,
    POLYGON_FULL_REFRESH_MAX_AGE_DAYS,
    _cache_due,
    _fetch_dividends,
    _kind_attempt_due,
    _kr_history_attempt_due,
    _now_text,
    _opendart_attempt_due,
    _polygon_api_key,
    _polygon_attempt_due,
    _polygon_candidate,
    _kr_dividend_candidate,
    _stockanalysis_attempt_due,
    fetch_polygon_recent_declarations,
    reset_source_timeouts,
)
from .dividend_pipeline import normalize_dividend_events
from .sa_dividends import PROVISIONAL_SOURCES, drop_superseded
from .dates import today_kst
from .listing_dates import before_listing, ensure_listing_dates, load_listing_dates
from .tickers import ticker_currency

DIVIDEND_HISTORY_YEARS = 10


def dividend_history_start() -> date:
    return date(today_kst().year - DIVIDEND_HISTORY_YEARS, 1, 1)


def _in_retention_window(event: dict) -> bool:
    schedule_text = event.get("record_date") or event.get("ex_date") or event.get("pay_date")
    try:
        return date.fromisoformat(str(schedule_text)) >= dividend_history_start()
    except (TypeError, ValueError):
        return False


def _polygon_full_refresh_due(ticker: str, full_fetched_at: str | None, today: date) -> bool:
    """Polygon 종목의 종목별 전체 재수집 차례인가 — 티커 해시로 요일을 나눠 하루 약 1/7씩 돈다.
    나이만 보면 같은 날 받은 종목들이 일주일 뒤 한꺼번에 몰린다(2026-12-13엔 전 종목이 같은 날 찍혀 있었다)."""
    if not full_fetched_at:
        return True
    try:
        fetched_day = datetime.strptime(full_fetched_at, "%Y-%m-%d %H:%M:%S").date()
    except ValueError:
        return True
    if (today - fetched_day).days > POLYGON_FULL_REFRESH_MAX_AGE_DAYS:
        return True
    slot = zlib.crc32(ticker.encode("utf-8")) % POLYGON_FULL_REFRESH_DAYS
    return slot == today.toordinal() % POLYGON_FULL_REFRESH_DAYS and _cache_due(full_fetched_at)


def _feed_changed_tickers(conn, feed: dict[str, list[dict]], tickers: list[str]) -> set[str]:
    """선언 피드의 배당이 DB에 Polygon 행으로 똑같이 들어 있지 않은 종목(새 선언·금액/날짜 정정·임시 행)."""
    wanted = [ticker for ticker in tickers if feed.get(ticker)]
    if not wanted:
        return set()
    placeholders = ",".join("?" for _ in wanted)
    stored = {
        (row["ticker"], row["ex_date"]): row
        for row in conn.execute(
            f"""
            SELECT ticker, ex_date, pay_date, amount, record_date, source
            FROM dividend_events
            WHERE ticker IN ({placeholders})
            """,
            wanted,
        ).fetchall()
    }
    start = dividend_history_start().isoformat()
    changed: set[str] = set()
    for ticker in wanted:
        for event in feed[ticker]:
            if str(event["ex_date"]) < start:
                continue
            row = stored.get((ticker, event["ex_date"]))
            same = (
                row is not None
                and row["source"] == "polygon"
                and row["amount"] is not None and event.get("amount") is not None
                and abs(float(row["amount"]) - float(event["amount"])) < 1e-6
                and (row["pay_date"] or None) == (event.get("pay_date") or None)
                and (row["record_date"] or None) == (event.get("record_date") or None)
            )
            if not same:
                changed.add(ticker)
                break
    return changed


def refresh_dividend_events(tickers: list[str], *, use_feed: bool = True) -> None:
    clean_tickers = sorted({ticker.strip().upper() for ticker in tickers if ticker and ticker.strip()})
    if not clean_tickers:
        return
    now = _now_text()
    reset_source_timeouts()
    # 미국(Polygon) 종목은 선언 피드로 매일 전 종목을 확인하고, 종목별 수집은 바뀐 종목과 그날 차례인 종목만 한다
    # (dividend_sources의 POLYGON_FEED_DAYS 설명). 피드를 못 받으면 예전처럼 전 종목을 종목별로 받는다.
    polygon_tickers = (
        [ticker for ticker in clean_tickers if _polygon_candidate(ticker)]
        if use_feed and _polygon_api_key()
        else []
    )
    feed: dict[str, list[dict]] | None = None
    if polygon_tickers:
        try:
            feed = fetch_polygon_recent_declarations()
        except Exception as exc:
            print(f"Polygon declaration feed failed ({type(exc).__name__}: {exc}); refreshing every ticker")
    feed_scope = set(polygon_tickers) if feed is not None else set()
    with connect() as conn:
        ensure_dividend_tables(conn)
        placeholders = ",".join("?" for _ in clean_tickers)
        rows = conn.execute(
            f"""
            SELECT c.ticker, c.fetched_at, c.status, c.full_fetched_at, tk.name
            FROM ticker_dividend_cache c
            LEFT JOIN tickers tk ON tk.ticker = c.ticker
            WHERE c.ticker IN ({placeholders})
            """,
            clean_tickers,
        ).fetchall()
        fetched = {row["ticker"]: row["fetched_at"] for row in rows}
        full_fetched = {row["ticker"]: row["full_fetched_at"] for row in rows}
        statuses = {row["ticker"]: row["status"] for row in rows}
        names = {row["ticker"]: row["name"] for row in rows}
        changed = _feed_changed_tickers(conn, feed, polygon_tickers) if feed else set()
        for row in conn.execute(
            f"""
            SELECT ticker, name
            FROM tickers
            WHERE ticker IN ({placeholders})
            """,
            clean_tickers,
        ).fetchall():
            names[row["ticker"]] = row["name"]
        today = today_kst()
        due = []
        confirmed = []   # 피드에 새 선언이 없고 전체 재수집 차례도 아닌 Polygon 종목 — 확인 시각만 갱신
        for ticker in clean_tickers:
            status = statuses.get(ticker)
            # 보조 소스(StockAnalysis) 실패만으로는 피드가 확인해 주는 미국 종목을 다시 받지 않는다 — 다음 요일 차례에
            # 함께 받는다. 실패할 때마다 due로 올리면 매일 그날 차례(1/7)가 더해져 빠지지 않는다(2026-12-22, 나스닥).
            if (
                (ticker not in feed_scope and _stockanalysis_attempt_due(ticker, status))
                or _kind_attempt_due(ticker, status)
                or _kr_history_attempt_due(ticker, status)
                or _polygon_attempt_due(ticker, status)
                or _opendart_attempt_due(ticker, status)
            ):
                due.append(ticker)
            elif ticker in feed_scope and fetched.get(ticker):
                if ticker in changed or _polygon_full_refresh_due(ticker, full_fetched.get(ticker), today):
                    due.append(ticker)
                elif _cache_due(fetched.get(ticker)):
                    confirmed.append(ticker)
            elif _cache_due(fetched.get(ticker)):
                due.append(ticker)
        if confirmed:
            conn.executemany(
                "UPDATE ticker_dividend_cache SET fetched_at = ? WHERE ticker = ?",
                [(now, ticker) for ticker in confirmed],
            )
            conn.commit()
        if feed is not None:
            print(
                f"Polygon declaration feed: {len(feed_scope)} tickers checked, {len(changed)} changed, "
                f"{len(confirmed)} unchanged, {len(due)} due in total"
            )

    if not due:
        return

    # 네트워크 조회는 DB 트랜잭션 밖에서 수행한다. 소스별 응답이 느릴 때
    # 수백 종목 전체가 끝날 때까지 SQLite 쓰기 잠금을 잡지 않도록, 조회가
    # 끝난 종목만 짧은 트랜잭션으로 즉시 저장한다.
    # 상장일은 종목당 한 번만 조회한다(확정되면 다시 묻지 않는다) — 티커를 물려받은 종목에서
    # 이전 종목의 배당을 거른다(listing_dates 모듈 설명).
    ensure_listing_dates(due)
    for ticker in due:
        raw_events, status = _fetch_dividends(ticker, names.get(ticker))
        events = normalize_dividend_events(ticker, raw_events)
        with connect() as conn:
            list_date = load_listing_dates(conn, [ticker]).get(ticker)
            if list_date:
                events = [event for event in events if not before_listing(event, list_date)]
                conn.execute(
                    "DELETE FROM dividend_events WHERE ticker = ? AND COALESCE(ex_date, record_date, pay_date) < ?",
                    (ticker, list_date),
                )
            # KR은 소스별 ex_date 관례가 달라(opendart=기준일-1영업일,
            # yf=ex) 근접 중복이 누적된다. _fetch_dividends가 이미 중복 억제한 완전한
            # 병합본을 주므로, 정상 수집된 경우 기존 이벤트를 통째로 교체한다.
            if _kr_dividend_candidate(ticker) and events and "_error" not in str(status or ""):
                conn.execute("DELETE FROM dividend_events WHERE ticker = ?", (ticker,))
            # SA 배당선언·wm 회사 공시로 먼저 넣은 임시 행(source='sa'·'wm')은 자체 수집이 같은 배당(배당락일 ±7일)을 가져오면 지운다 —
            # SA의 배당락일이 하루 어긋나도(WST) 사본이 남지 않게(sa_dividends 모듈 설명, 2026-10-28).
            if not _kr_dividend_candidate(ticker):        # sa·wm은 미국 달러 배당만 넣는다
                drop_superseded(conn, ticker, [e["ex_date"] for e in events
                                               if e.get("ex_date") and str(e.get("source") or "") not in PROVISIONAL_SOURCES])
            for event in events:
                if not event.get("ex_date") or not _in_retention_window(event):
                    continue
                conn.execute(
                    """
                    INSERT INTO dividend_events
                      (ticker, ex_date, pay_date, amount, currency, source, fetched_at,
                       declaration_date, record_date)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(ticker, ex_date) DO UPDATE SET
                        pay_date = COALESCE(excluded.pay_date, dividend_events.pay_date),
                        amount = COALESCE(excluded.amount, dividend_events.amount),
                        currency = COALESCE(excluded.currency, dividend_events.currency),
                        declaration_date = COALESCE(excluded.declaration_date, dividend_events.declaration_date),
                        record_date = COALESCE(excluded.record_date, dividend_events.record_date),
                        source = excluded.source,
                        fetched_at = excluded.fetched_at
                    """,
                    (
                        ticker,
                        event["ex_date"],
                        event.get("pay_date"),
                        event.get("amount"),
                        event.get("currency") or ticker_currency(ticker),
                        event.get("source") or "yf",
                        now,
                        event.get("declaration_date"),
                        event.get("record_date"),
                    ),
                )
            conn.execute(
                """
                INSERT INTO ticker_dividend_cache (ticker, fetched_at, status, full_fetched_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(ticker) DO UPDATE SET
                    fetched_at = excluded.fetched_at,
                    status = excluded.status,
                    full_fetched_at = excluded.full_fetched_at
                """,
                (ticker, now, status, now),
            )
            conn.commit()
