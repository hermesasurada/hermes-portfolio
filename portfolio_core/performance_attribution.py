"""성과 손익 분해 — 기간 손익을 주가 효과와 환율 효과로 나눈다(2026-12-18 사용자 지시).

기간 손익 P = 보유 평가액 + 누적 거래 현금 + 누적 세후 배당(입출금 제외 — 넣고 뺀 돈은 손익이 아니다).
  주가 효과 = 시작일 환율로 고정해 다시 계산한 손익 변화(그 사이 매매·배당도 시작일 환율로)
  환율 효과 = 실제 손익 변화 − 주가 효과
고정환율은 저장 스냅샷의 기준일 환율이 아니라 **구간 시작일 환율**이라 계산을 다시 돌린다(계좌당 0.02초 안팎).

원화로 거래되는 해외 ETF(연금·퇴직 계좌의 미국 지수 ETF 등)는 회계상 원화 자산이지만 가격에 환율이 들어 있다.
구성종목 통화 비중(etf_currency_exposure, 지금 구성 기준 추정)만큼을 환율 효과로 옮긴 값을 따로 싣는다(`fx_etf`).

시작일은 기간 첫날(base=start) 또는 기간 안에서 선택 계좌 합계 손익이 가장 컸던 날(base=peak).
"""

from __future__ import annotations

import sqlite3

from .charts import performance_date_bounds
from .db import connect, ensure_value_snapshot_table
from .etf_holdings import etf_currency_exposure
from .performance_snapshots import FX_TICKER_FOR, build_account_series
from .queries import account_filter_clause, clean_account_ids

ATTRIBUTION_BASES = ("start", "peak")


def _profit(row: dict | None, fixed: bool = False) -> float:
    if not row:
        return 0.0
    suffix = "_fixed" if fixed else ""
    return (float(row.get(f"holdings_value{suffix}_krw") or 0.0)
            + float(row.get(f"trade_cash{suffix}_krw") or 0.0)
            + float(row.get(f"dividend{suffix}_krw") or 0.0))


def _row_at(rows: list[dict], day: str) -> dict | None:
    """그날 이하 마지막 행(휴장일은 직전 거래일 값). 계좌가 그 전에 없었으면 None."""
    found = None
    for row in rows:
        if row["date"] > day:
            break
        found = row
    return found


def attribution_dates(per_account: dict[int, dict[str, float]], start: str | None, end: str | None,
                      base: str) -> tuple[str | None, str | None]:
    """(시작일, 끝날). per_account = {계좌: {날짜: 손익}} — 날짜 합집합 위에서 계좌마다 이월해 더한다.

    모든 계좌에 값이 생긴 날부터 본다(성과 차트와 같은 규칙 — 그 전 합계는 일부 계좌만 담는다).
    """
    series = [values for values in per_account.values() if values]
    if not series:
        return None, None
    coverage = max(min(values) for values in series)
    days = sorted({day for values in series for day in values
                   if day >= coverage and (not start or day >= start) and (not end or day <= end)})
    if not days:
        return None, None
    if base != "peak":
        return days[0], days[-1]
    carried: dict[int, float] = {}
    ordered = {account: sorted(values) for account, values in per_account.items()}
    cursor = {account: 0 for account in per_account}
    best_day, best_total = days[0], None
    for day in days:
        for account, dates in ordered.items():
            index = cursor[account]
            while index < len(dates) and dates[index] <= day:
                carried[account] = per_account[account][dates[index]]
                index += 1
            cursor[account] = index
        total = sum(carried.values())
        if best_total is None or total > best_total:   # 같은 값이면 앞날
            best_day, best_total = day, total
    return best_day, days[-1]


def _fx_moves(conn: sqlite3.Connection, currencies: set[str], start: str, end: str) -> list[dict]:
    out = []
    for currency in sorted(currencies - {"KRW"}):
        ticker = FX_TICKER_FOR.get(currency, f"{currency}KRW")
        rates = []
        for day in (start, end):
            row = conn.execute(
                "SELECT close FROM daily_prices WHERE ticker = ? AND date <= ? AND close IS NOT NULL ORDER BY date DESC LIMIT 1",
                (ticker, day),
            ).fetchone()
            rates.append(float(row["close"]) if row else None)
        if rates[0] and rates[1]:
            out.append({"currency": currency, "start": rates[0], "end": rates[1], "change": rates[1] / rates[0] - 1})
    return out


def _sum_rows(rows: list[dict]) -> dict:
    keys = ("start_value", "end_value", "pnl", "price", "fx", "fx_direct", "fx_etf", "net_flow")
    total = {key: sum(row[key] for row in rows) for key in keys}
    total["pnl_pct"] = total["pnl"] / total["start_value"] if total["start_value"] else None
    total["price_pct"] = total["price"] / total["start_value"] if total["start_value"] else None
    total["fx_pct"] = total["fx"] / total["start_value"] if total["start_value"] else None
    return total


def load_performance_attribution(
    account_ids: list[str] | None = None,
    *,
    range_key: str | None = None,
    start: str | None = None,
    end: str | None = None,
    base: str = "start",
) -> dict:
    base = base if base in ATTRIBUTION_BASES else "start"
    start_date, end_date = performance_date_bounds(range_key, start, end)
    cleaned = clean_account_ids(account_ids)
    account_filter, params = account_filter_clause(cleaned)
    with connect() as conn:
        ensure_value_snapshot_table(conn)
        accounts = conn.execute(
            f"SELECT a.id, a.member, a.name, a.currency FROM accounts a {account_filter} ORDER BY a.id", params,
        ).fetchall()
        ids = [int(row["id"]) for row in accounts]
        if not ids:
            return {"base": base, "start": None, "end": None, "accounts": [], "members": [], "total": None, "fx": []}
        placeholders = ",".join("?" for _ in ids)
        # 시작일 찾기는 저장 스냅샷으로(손익은 고정환율 기준일과 무관하다).
        per_account: dict[int, dict[str, float]] = {account_id: {} for account_id in ids}
        for row in conn.execute(
            f"""SELECT account_id, date, holdings_value_krw + trade_cash_krw + COALESCE(dividend_krw, 0) AS profit
                FROM account_value_snapshots WHERE account_id IN ({placeholders})""",
            ids,
        ):
            per_account[int(row["account_id"])][row["date"]] = float(row["profit"] or 0.0)
        base_day, end_day = attribution_dates(per_account, start_date, end_date, base)
        if not base_day:
            return {"base": base, "start": None, "end": None, "accounts": [], "members": [], "total": None, "fx": []}

        krw_tickers = [row["ticker"] for row in conn.execute(
            f"""SELECT ticker FROM holdings WHERE account_id IN ({placeholders}) AND UPPER(COALESCE(currency, 'KRW')) = 'KRW'
                UNION SELECT ticker FROM transactions WHERE account_id IN ({placeholders})
                  AND UPPER(COALESCE(currency, 'KRW')) = 'KRW' AND trade_date >= ?""",
            [*ids, *ids, base_day],
        )]
        exposure = etf_currency_exposure(krw_tickers)
        currencies = {str(row["currency"] or "KRW").upper() for row in conn.execute(
            f"""SELECT currency FROM holdings WHERE account_id IN ({placeholders})
                UNION SELECT currency FROM transactions WHERE account_id IN ({placeholders}) AND trade_date >= ?""",
            [*ids, *ids, base_day],
        )} | {currency for weights in exposure.values() for currency in weights}

        rows = []
        series_cache: dict = {}   # 계좌마다 두 번씩 계산한다 — 같은 종목·환율 이력은 한 번만 읽는다
        for account in accounts:
            account_id = int(account["id"])
            direct = build_account_series(conn, account_id, fixed_rate_date=base_day, series_cache=series_cache)
            looked = build_account_series(conn, account_id, fixed_rate_date=base_day, exposure=exposure,
                                          series_cache=series_cache) if exposure else direct
            d0, d1 = _row_at(direct, base_day), _row_at(direct, end_day)
            l0, l1 = _row_at(looked, base_day), _row_at(looked, end_day)
            pnl = _profit(d1) - _profit(d0)
            price_direct = _profit(d1, True) - _profit(d0, True)
            price = _profit(l1, True) - _profit(l0, True)
            start_value = float((d0 or {}).get("holdings_value_krw") or 0.0)
            row = {
                "account_id": account_id,
                "member": account["member"],
                "name": account["name"],
                "currency": account["currency"],
                "start_value": start_value,
                "end_value": float((d1 or {}).get("holdings_value_krw") or 0.0),
                "pnl": pnl,
                "price": price,
                "fx": pnl - price,
                "fx_direct": pnl - price_direct,
                "fx_etf": price_direct - price,
                "net_flow": float((d1 or {}).get("flow_krw") or 0.0) - float((d0 or {}).get("flow_krw") or 0.0),
            }
            row["pnl_pct"] = pnl / start_value if start_value else None
            row["price_pct"] = price / start_value if start_value else None
            row["fx_pct"] = row["fx"] / start_value if start_value else None
            rows.append(row)

        members = []
        for member in dict.fromkeys(row["member"] for row in rows):
            member_rows = [row for row in rows if row["member"] == member]
            members.append({"member": member, "count": len(member_rows), **_sum_rows(member_rows)})
        return {
            "base": base,
            "start": base_day,
            "end": end_day,
            "accounts": rows,
            "members": members,
            "total": _sum_rows(rows),
            "fx": _fx_moves(conn, currencies, base_day, end_day),
            "etf_exposure": bool(exposure),
        }
