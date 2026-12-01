"""성과 스냅샷용 과거 배당 수입 — 계좌가 받은 세후 배당을 지급일의 현금 수입으로 만든다.

2026-12-01 사용자 지시. 그전 성과는 가격 수익률뿐이었다: 배당락일 주가 하락은 손실로
잡히는데 받은 배당은 어디에도 없어서, 배당을 출금하든(입출금 출금은 원금 회수로 처리)
다시 사든(매수는 현금→주식 교환) 배당 수익 자체가 빠졌다.

실제 입금 기록은 없으므로 **공시된 일정대로 들어왔다고 가정**한다.
  - 수량: 배당락일 전날까지의 보유분(성과 스냅샷과 같은 역산 포지션 + 그 전 거래).
  - 금액: 주당 배당금 × 수량 × (1 − 세율). 세율은 배당 화면과 같다(dividends._tax_rate).
    미조정 소스의 분할 전 배당은 원장 단위(분할 후)에 맞춰 나눈다(split_adjusted_amount).
  - 날짜: 지급일. 없으면 일본은 추정 지급일, 한국 월분배 ETF는 익월 2영업일, 그 외는 배당락일.
  - 이중 저장된 같은 배당은 화면과 같은 규칙으로 거른다(dedupe_dividend_event_rows).
아직 지급일이 오지 않은 배당과 기준일(anchor) 전에 배당락이 지난 배당은 넣지 않는다.
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from datetime import date

from .corporate_actions import dedupe_dividend_event_rows, entitlement_date, split_adjusted_amount
from .dividend_schedule import apply_jp_pay_date, apply_monthly_kr_pay_date, monthly_distribution_tickers
from .dividends import _tax_rate
from .tickers import ticker_currency


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def account_dividend_payments(
    conn: sqlite3.Connection,
    account_id: int,
    anchor: str,
    today: str,
    opening: dict[str, float],
    trades: list,
) -> list[tuple[str, float, str]]:
    """(지급일, 세후 금액 — 배당 통화, 통화) 목록. 지급일순.

    opening은 기준일의 역산 포지션, trades는 기준일 이후 거래(trade_date·ticker·side·qty)다 —
    build_account_series가 평가에 쓰는 것과 같은 값을 받아 수량이 평가와 어긋나지 않게 한다.
    """
    tickers = sorted(opening)
    if not tickers or not _table_exists(conn, "dividend_events"):
        return []
    account_columns = {row["name"] for row in conn.execute("PRAGMA table_info(accounts)").fetchall()}
    account_type = None
    if "account_type" in account_columns:
        row = conn.execute("SELECT account_type FROM accounts WHERE id = ?", (account_id,)).fetchone()
        account_type = row["account_type"] if row else None

    trades_by_ticker: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for trade in trades:
        signed = float(trade["qty"]) * (1 if trade["side"] == "BUY" else -1)
        trades_by_ticker[str(trade["ticker"]).upper()].append((str(trade["trade_date"]), signed))

    placeholders = ",".join("?" for _ in tickers)
    event_columns = {row["name"] for row in conn.execute("PRAGMA table_info(dividend_events)").fetchall()}
    optional = [column if column in event_columns else f"NULL AS {column}" for column in ("record_date", "declaration_date")]
    event_rows = [
        dict(row) for row in conn.execute(
            f"""
            SELECT ticker, ex_date, pay_date, {optional[0]}, {optional[1]}, amount, currency, source
            FROM dividend_events
            WHERE ticker IN ({placeholders}) AND amount IS NOT NULL AND amount > 0
            ORDER BY ticker, ex_date
            """,
            tickers,
        ).fetchall()
    ]
    splits_by_ticker: dict[str, list[dict]] = defaultdict(list)
    if _table_exists(conn, "stock_splits"):
        for row in conn.execute(
            f"SELECT ticker, split_date, ratio, source FROM stock_splits WHERE ticker IN ({placeholders}) ORDER BY split_date",
            tickers,
        ):
            splits_by_ticker[str(row["ticker"]).upper()].append(dict(row))
    monthly_tickers = monthly_distribution_tickers(event_rows)

    events_by_ticker: dict[str, list[dict]] = defaultdict(list)
    for event in event_rows:
        events_by_ticker[str(event["ticker"]).upper()].append(event)

    payments: list[tuple[str, float, str]] = []
    for ticker, events in events_by_ticker.items():
        splits = splits_by_ticker.get(ticker, [])
        events.sort(key=lambda event: entitlement_date(event) or date.min)
        for event in dedupe_dividend_event_rows(events, splits):
            ex_day = str(event["ex_date"] or "")[:10]
            entitled_on = entitlement_date(event)
            if not ex_day or entitled_on is None or ex_day < anchor:
                continue
            candidate = dict(event)
            apply_jp_pay_date(candidate)
            apply_monthly_kr_pay_date(candidate, monthly_tickers)
            pay_day = str(candidate.get("pay_date") or "")[:10]
            if not pay_day or pay_day < ex_day:   # 배당락일보다 앞선 지급일은 믿지 않는다
                pay_day = ex_day
            if pay_day > today:
                continue
            qty = opening.get(ticker, 0.0) + sum(signed for day, signed in trades_by_ticker.get(ticker, []) if day < ex_day)
            if qty <= 1e-9:
                continue   # 배당락일에 들고 있지 않았다
            # display=True: 분사 조정계수는 적용하지 않는다 — 원장 수량은 분사로 바뀌지 않고 실제 지급액이 필요하다.
            amount, _factor = split_adjusted_amount(float(event["amount"]), entitled_on, event["source"], splits, display=True)
            currency = str(event["currency"] or ticker_currency(ticker)).upper()
            net = qty * amount * (1 - _tax_rate(currency, account_type) / 100)
            if net > 0:
                payments.append((pay_day, net, currency))
    payments.sort()
    return payments
