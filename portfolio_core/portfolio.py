from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import datetime

from .constants import FX_TICKERS, MARKET_INDEXES
from .db import connect
from .market_calendar import change_session_note
from .paths import DB_PATH, KST
from .prices import build_market_snapshot, fx_updated_at, latest_prices, price_cache_updated_at, price_updated_at, price_view, price_fields
from .tickers import account_kind, account_label, account_scope, asset_class, normalize_tickers, ticker_currency, ticker_scope


def default_logo_hint(ticker: str, name: str) -> dict[str, str | None]:
    return {"kind": asset_class(ticker, name), "text": ticker[:2].upper(), "url": None}


def _quote_fields(ticker: str, view: dict) -> dict:
    """price_view 결과에서 보유 종목·종목 목록 응답이 똑같이 싣는 시세 필드."""
    record = view["price_record"]
    return {
        "current_price": view["current_price"],
        "price_date": record.get("date"),
        "previous_price": view["previous_price"],
        "previous_date": record.get("previous_date"),
        "change_session_note": change_session_note(ticker, record.get("date")),
        "change": view["change"],
        "change_pct": view["change_pct"],
        "change_krw_pct": view["change_krw_pct"],
        **price_fields(record),
        "previous_fx_rate": view["previous_fx_rate"],
    }


def ensure_account(members: dict[str, dict], row) -> dict:
    member = row["member"]
    account_id = str(row["account_id"])
    member_obj = members.setdefault(
        member,
        {"name": member, "value_krw": 0.0, "accounts": {}},
    )
    return member_obj["accounts"].setdefault(
        account_id,
        {
            "id": account_id,
            "member": member,
            "type": row["account_type"],
            "kind": account_kind(row["account_type"]),
            "scope": account_scope(row["account_type"]),
            "name": account_label(member, row["account_type"], row["account_name"]),
            "region": row["region"],
            "value_krw": 0.0,
            "holdings": [],
        },
    )


def _load_portfolio_rows(conn, requested_tickers: set[str], compact: bool):
    """계좌·보유·종목 행과 최신가. compact면 종목·가격을 보유·요청 종목과 환율·지수로 좁힌다."""
    account_rows = conn.execute(
        """
        SELECT
            a.member AS member,
            a.id AS account_id,
            a.account_type,
            a.name AS account_name,
            a.region
        FROM accounts a
        ORDER BY a.id
        """
    ).fetchall()
    holding_rows = conn.execute(
        """
        SELECT
            COALESCE(h.member, a.member) AS member,
            a.id AS account_id,
            a.account_type,
            a.name AS account_name,
            a.region,
            h.ticker,
            COALESCE(NULLIF(tk.display_name, ''), tk.name, h.name) AS holding_name,
            h.qty,
            h.avg_price,
            h.invested,
            h.currency,
            h.updated_at,
            tk.next_earnings_date
        FROM holdings h
        JOIN accounts a ON h.account_id = a.id
        LEFT JOIN tickers tk ON tk.ticker = h.ticker
        ORDER BY h.account_id, h.ticker
        """
    ).fetchall()
    selected_tickers = (
        {
            *(row["ticker"] for row in holding_rows if row["ticker"]),
            *requested_tickers,
            *FX_TICKERS,
            *MARKET_INDEXES.keys(),
        }
        if compact
        else set()
    )
    ticker_where = ""
    ticker_params: list[str] = []
    if selected_tickers:
        ticker_params = sorted(selected_tickers)
        ticker_where = f"AND UPPER(ticker) IN ({','.join('?' for _ in ticker_params)})"
    ticker_rows = conn.execute(
        f"""
        SELECT ticker, COALESCE(NULLIF(display_name, ''), name) AS name,
               currency, category, sector, next_earnings_date, earnings_updated_at
        FROM tickers
        WHERE ticker IS NOT NULL AND TRIM(ticker) <> ''
          {ticker_where}
        ORDER BY ticker
        """,
        ticker_params,
    ).fetchall()
    prices = latest_prices(conn, sorted(selected_tickers) if compact else None)
    return account_rows, holding_rows, ticker_rows, prices


def _holding_payload(row, account_kind_value: str, snapshot: dict, logo_hint) -> dict:
    """보유 한 줄 — 현재가·평가액(현지통화·원화)."""
    currency = row["currency"] or ticker_currency(row["ticker"])
    view = price_view(row["ticker"], currency, snapshot)
    current_price = view["current_price"]
    qty = float(row["qty"] or 0)
    value = qty * float(current_price) if current_price is not None else None
    rate = view["fx_rate"]
    name = row["holding_name"] or row["ticker"]
    return {
        "ticker": row["ticker"],
        "name": name,
        "qty": qty,
        "avg_price": row["avg_price"],
        "invested": row["invested"],
        "currency": currency,
        "account_kind": account_kind_value,
        "asset_class": asset_class(row["ticker"], name),
        "logo": logo_hint(row["ticker"], name),
        **_quote_fields(row["ticker"], view),
        "fx_rate": rate,
        "price_source": view["price_record"].get("source"),
        "value": value,
        "value_krw": value * rate if value is not None else None,
        "updated_at": row["updated_at"],
        "next_earnings_date": row["next_earnings_date"],
    }


def _ticker_payload(row, snapshot: dict, logo_hint) -> dict:
    """종목 목록(관심목록·검색) 한 줄."""
    currency = row["currency"] or ticker_currency(row["ticker"])
    name = row["name"] or row["ticker"]
    view = price_view(row["ticker"], currency, snapshot)
    return {
        "ticker": row["ticker"],
        "name": name,
        "currency": currency,
        "category": row["category"],
        "sector": row["sector"],
        "scope": ticker_scope(row["ticker"], name, row["category"], currency),
        **_quote_fields(row["ticker"], view),
        "next_earnings_date": row["next_earnings_date"],
        "earnings_updated_at": row["earnings_updated_at"],
        "logo": logo_hint(row["ticker"], name),
    }


def load_portfolio(
    us_extended: bool = False,
    logo_hint_fn: Callable[[str, str], dict[str, str | None]] | None = None,
    ticker_filter: Iterable[str] | None = None,
    compact: bool = False,
    wait_quotes: bool = True,
) -> dict:
    logo_hint = logo_hint_fn or default_logo_hint
    with connect() as conn:
        account_rows, holding_rows, ticker_rows, prices = _load_portfolio_rows(
            conn, set(normalize_tickers(ticker_filter)), compact)

    snapshot = build_market_snapshot(prices, ticker_rows, us_extended, wait_quotes=wait_quotes)
    prices = snapshot["prices"]

    members: dict[str, dict] = {}
    totals = {"value_krw": 0.0}
    for row in account_rows:
        ensure_account(members, row)
    for row in holding_rows:
        account_obj = ensure_account(members, row)
        holding = _holding_payload(row, account_obj["kind"], snapshot, logo_hint)
        account_obj["holdings"].append(holding)
        value_krw = holding["value_krw"]
        if value_krw is not None:
            account_obj["value_krw"] += value_krw
            members[row["member"]]["value_krw"] += value_krw
            totals["value_krw"] += value_krw
    for member in members.values():
        member["accounts"] = list(member["accounts"].values())

    return {
        "as_of": datetime.now(KST).isoformat(timespec="seconds"),
        "compact": compact,
        "db": str(DB_PATH),
        "fx": snapshot["rates"],
        "fx_updated": fx_updated_at(prices),
        "price_updated": price_updated_at(prices),
        "price_updated_at": price_cache_updated_at(),
        "us_market": snapshot["market_status"],
        "kr_market": snapshot.get("kr_market_status") or {},
        "quotes_pending": snapshot["quotes_pending"],   # 화면이 이 값을 보고 한 번 더 받는다
        "totals": totals,
        "members": list(members.values()),
        "tickers": [_ticker_payload(row, snapshot, logo_hint) for row in ticker_rows],
    }
