from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date, timedelta

from . import company_events, etf_holdings
from .dates import shift_months, today_kst
from .db import connect
from .dividend_schedule import consolidated_dividend_events, event_schedule_date, load_dividend_plans, parse_date
from .earnings_history import collapse_near_earnings_events
from .tickers import asset_class, ticker_scope


def _default_logo(ticker: str, _name: str) -> dict[str, str | None]:
    return {"text": ticker[:2].upper(), "url": None}


def _include_schedule_ticker(ticker: str, name: str, category: str | None, currency: str | None) -> bool:
    """한국 ETF도 넣는다(2026-11-08 사용자 지시: 일정 팝업에서 전체/개별/ETF를 고른다). 지수·암호화폐는 뺀다."""
    return ticker_scope(ticker, name, category, currency) in {"kr_stock", "kr_etf", "overseas"}


def _ticker_kind(ticker: str, *names: str | None, etf_cache: dict | None = None) -> str:
    """일정 팝업의 개별/ETF 구분. 이름으로 안 잡히는 일본 ETF는 구성종목 수집 결과로 잡는다."""
    cache = etf_holdings._cache() if etf_cache is None else etf_cache
    if any(asset_class(ticker, name or "") == "etf" for name in names) or ticker in cache:
        return "etf"
    return "stock"


def _load_schedule_rows(conn, start: date, end: date) -> dict:
    """일정표가 쓰는 행 묶음. 스키마 보강은 시작 때와 실적 수집 때 한다 — GET은 INSERT OR IGNORE라도
    SQLite 쓰기 잠금을 잡지 않는다."""
    ticker_rows = conn.execute(
        """
        SELECT t.ticker,
               COALESCE(NULLIF(t.display_name, ''), t.name, t.ticker) AS name,
               t.name AS raw_name,
               t.category,
               t.currency,
               t.next_earnings_date,
               s.market_cap
        FROM tickers t
        LEFT JOIN ticker_stats_cache s ON s.ticker = t.ticker
        WHERE t.category IN ('kr', 'overseas')
          AND t.ticker IS NOT NULL
          AND TRIM(t.ticker) <> ''
        ORDER BY t.ticker
        """
    ).fetchall()
    window = (start.isoformat(), end.isoformat())
    return {
        "tickers": [
            row for row in ticker_rows
            if _include_schedule_ticker(row["ticker"], row["name"], row["category"], row["currency"])
        ],
        "owned": {
            str(row["ticker"]).upper()
            for row in conn.execute(
                """
                SELECT DISTINCT ticker
                FROM holdings
                WHERE COALESCE(qty, 0) > 0
                  AND ticker IS NOT NULL
                """
            ).fetchall()
        },
        "earnings": conn.execute(
            """
            SELECT e.ticker, e.earnings_date, e.source, e.observed_at
            FROM earnings_events e
            JOIN tickers t ON t.ticker = e.ticker
            WHERE t.category IN ('kr', 'overseas')
              AND date(e.earnings_date) BETWEEN ? AND ?
            ORDER BY date(e.earnings_date), e.ticker
            """,
            window,
        ).fetchall(),
        "dividends": conn.execute(
            """
            SELECT d.ticker, d.ex_date, d.pay_date, d.amount, d.currency,
                   d.source, d.fetched_at, d.declaration_date, d.record_date
            FROM dividend_events d
            JOIN tickers t ON t.ticker = d.ticker
            WHERE t.category IN ('kr', 'overseas')
              AND date(COALESCE(d.pay_date, d.ex_date)) BETWEEN ? AND ?
            ORDER BY date(COALESCE(d.pay_date, d.ex_date)), d.ticker
            """,
            window,
        ).fetchall(),
        "dividend_history": conn.execute(
            """
            SELECT d.ticker, d.ex_date, d.pay_date, d.amount, d.currency,
                   d.source, d.fetched_at, d.declaration_date, d.record_date
            FROM dividend_events d
            JOIN tickers t ON t.ticker = d.ticker
            WHERE t.category IN ('kr', 'overseas')
              AND d.amount IS NOT NULL
              AND d.amount > 0
            ORDER BY d.ticker, date(COALESCE(d.pay_date, d.ex_date))
            """
        ).fetchall(),
        "plans": load_dividend_plans(conn),   # 회사가 밝힌 인상 계획 — 추정 행 금액에만 쓴다
    }


def _schedule_ticker_meta(ticker_rows) -> dict[str, dict]:
    etf_cache = etf_holdings._cache()
    return {
        str(row["ticker"]).upper(): {
            "ticker": str(row["ticker"]).upper(),
            "name": row["name"] or row["ticker"],
            "currency": row["currency"],
            "market_cap_currency": row["currency"],
            "market_cap": row["market_cap"],
            "earnings_date": row["next_earnings_date"],
            "kind": _ticker_kind(str(row["ticker"]).upper(), row["raw_name"], row["name"], etf_cache=etf_cache),
        }
        for row in ticker_rows
    }


def _earnings_schedule(earnings_rows, ticker_meta: dict, owned: set[str], logo_hint) -> list[dict]:
    collapsed = collapse_near_earnings_events(
        [dict(row) for row in earnings_rows],
        {
            ticker: meta["earnings_date"]
            for ticker, meta in ticker_meta.items()
            if meta.get("earnings_date")
        },
    )
    earnings = []
    for event in collapsed:
        ticker = str(event["ticker"]).upper()
        meta = ticker_meta.get(ticker)
        if not meta:
            continue
        earnings.append(
            {
                **meta,
                "earnings_date": str(event["earnings_date"])[:10],
                "source": event["source"],
                "owned": ticker in owned,
                "logo": logo_hint(ticker, meta["name"]),
            }
        )
    earnings.sort(key=lambda row: (row["earnings_date"], row["ticker"]))
    return earnings


def _dividend_schedule(rows: dict, ticker_meta: dict, start: date, end: date, logo_hint) -> list[dict]:
    """배당은 기준일과 지급일을 나눠 싣는다(2026-11-08 사용자 지시). 기준일은 record_date, 없으면 ex_date.
    date는 예전 소비자를 위해 지급일(없으면 배당락일)을 그대로 둔다."""
    dividends = []
    for event in consolidated_dividend_events(rows["dividends"], rows["dividend_history"], rows["plans"]):
        schedule_date = event_schedule_date(event)
        base_date = parse_date(event.get("record_date") or event.get("ex_date"))
        in_range = [day for day in (schedule_date, base_date) if day and start <= day <= end]
        if not in_range:
            continue
        ticker = str(event["ticker"]).upper()
        meta = ticker_meta.get(ticker)
        if not meta:
            continue
        estimated_source = str(event.get("source") or "").startswith("estimated")
        dividends.append(
            {
                "date": schedule_date.isoformat() if schedule_date else None,
                "pay_date": event["pay_date"] and str(event["pay_date"])[:10],
                "base_date": base_date.isoformat() if base_date else None,
                "base_kind": "record" if event.get("record_date") else "ex",
                "ex_date": event.get("ex_date") and str(event["ex_date"])[:10],
                "ticker": ticker,
                "name": meta["name"],
                "kind": meta["kind"],
                "market_cap_currency": meta["market_cap_currency"],
                "market_cap": meta["market_cap"],
                "owned": ticker in rows["owned"],
                "estimated": bool(event.get("pay_date_estimated")),
                "base_estimated": bool(event.get("ex_date_estimated")) or estimated_source,
                "amount": event.get("amount"),
                "currency": event.get("currency"),
                "logo": logo_hint(ticker, meta["name"]),
            }
        )
    dividends.sort(key=lambda row: (row["date"] or row["base_date"], row["ticker"]))
    return dividends


def load_schedule(
    logo_hint_fn: Callable[[str, str], dict] | None = None,
) -> dict:
    """Return DB-backed earnings and dividend dates for the calendar modal."""
    logo_hint = logo_hint_fn or _default_logo
    today = today_kst()
    first_of_month = today.replace(day=1)
    start = shift_months(first_of_month, -12)
    end = shift_months(first_of_month, 13) - timedelta(days=1)

    with connect() as conn:
        rows = _load_schedule_rows(conn, start, end)
    ticker_meta = _schedule_ticker_meta(rows["tickers"])
    owned = rows["owned"]
    return {
        "today": today.isoformat(),
        "start": start.isoformat(),
        "end": end.isoformat(),
        "earnings": _earnings_schedule(rows["earnings"], ticker_meta, owned, logo_hint),
        "dividends": _dividend_schedule(rows, ticker_meta, start, end, logo_hint),
        "catalysts": _catalysts(ticker_meta, owned, start, end, logo_hint),
        "general": _general_events(start, end),
    }


def _calendar_day(event, start, end):
    """일정표에 올릴 증류 사건의 날짜. 실적 역주입분(portfolio_db)은 실적 일정과 겹쳐 빼고, 근거 감사가 캘린더에서 뺀
    사건(calendar_unsupported)과 판정이 끝난 사건(bucket resolved — 날짜가 실제 발생일이 아니라 원래 기한이라, 11-19에
    상장한 'Anthropic 상장'이 기한 11-26에 앞으로 올 일처럼 보였다, 2026-11-22)도 뺀다. 일 단위 날짜만."""
    if not isinstance(event, dict):
        return None
    if event.get("attribution") == company_events.PORTFOLIO_ATTRIBUTION or event.get("audit") == "calendar_unsupported":
        return None
    if event.get("bucket") == "resolved" or event.get("date_precision") != "day":
        return None
    day = parse_date(event.get("date"))
    return day if day and start <= day <= end else None


def _importance(event: dict) -> str | None:
    """증류가 매긴 일정 중요도(상·중·하, 2026-12-13). 없거나 다른 값이면 None — 아직 매기지 않은 일정."""
    value = event.get("importance")
    return value if value in ("상", "중", "하") else None


def _catalysts(ticker_meta: dict, owned: set[str], start, end, logo_hint) -> list[dict]:
    """증류 리포트의 기업별 촉매(제목만). 기업 팝업에서는 판정분이 '지난'에 남는다."""
    try:
        companies = company_events._cache().get("companies") or {}
    except Exception:
        return []
    rows = []
    for ticker, entry in companies.items() if isinstance(companies, dict) else ():
        if not isinstance(entry, dict):
            continue
        meta = ticker_meta.get(str(ticker).upper())
        if not meta:
            continue
        for event in entry.get("events") or []:
            if not isinstance(event, dict) or event.get("kind") != "catalyst":
                continue
            day = _calendar_day(event, start, end)
            if not day:
                continue
            rows.append({
                "date": day.isoformat(),
                "ticker": meta["ticker"],
                "name": meta["name"],
                "kind": meta["kind"],
                "market_cap_currency": meta["market_cap_currency"],
                "market_cap": meta["market_cap"],
                "owned": meta["ticker"] in owned,
                "title": company_events_plain(event.get("title")),
                "importance": _importance(event),
                "logo": logo_hint(meta["ticker"], meta["name"]),
            })
    rows.sort(key=lambda row: (row["date"], row["ticker"]))
    return rows


def _general_events(start, end) -> list[dict]:
    """증류 리포트의 '공통' 묶음(대상 기업이 없는 거시·정책·산업 촉매와 FOMC, 2026-11-22 사용자 지시).
    거르는 규칙은 기업 촉매와 같다. cluster는 출처 장(미국·금융·자본시장 등)."""
    try:
        general = company_events._cache().get("general") or {}
    except Exception:
        return []
    rows = []
    for event in general.get("events") or [] if isinstance(general, dict) else ():
        day = _calendar_day(event, start, end)
        if not day:
            continue
        source = event.get("source") if isinstance(event.get("source"), dict) else {}
        rows.append({
            "date": day.isoformat(),
            "title": company_events_plain(event.get("title")),
            "importance": _importance(event),
            # 거시 일정 행은 출처 이름을 갖는다('연준 일정'·'일본은행 일정', 2026-11-29). 없으면 옛 사본의 연준 행
            "cluster": (str(source.get("origin") or "연준 일정").removesuffix(" 일정") if event.get("kind") == "macro"
                        else str(source.get("cluster") or "")),
        })
    rows.sort(key=lambda row: (row["date"], row["title"]))
    return rows


def company_events_plain(text) -> str:
    """볼트 위키링크 [[대상|표시]] → 표시, [[대상]] → 대상"""
    text = re.sub(r"\[\[([^\]|]*)\|([^\]]*)\]\]", r"\2", str(text or ""))
    return re.sub(r"\[\[([^\]]*)\]\]", r"\1", text).strip()
