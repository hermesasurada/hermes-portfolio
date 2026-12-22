#!/usr/bin/env python3
"""한국 상장 종목 일봉 종가를 실제 정규장 종가로 일괄 보정(2026-12-22 사용자 승인). 기본 dry-run.

  python3 scripts/repair_kr_raw_prices.py --since 2026-09-01          # 무엇이 바뀌는지만
  python3 scripts/repair_kr_raw_prices.py --since 2026-09-01 --apply  # DB 백업 뒤 한 트랜잭션으로 고친다
  --ticker T          : 이 종목만(여러 번 가능). 전 기간(--since 생략)은 종목당 최대 50쪽을 받으므로 종목을 정해 쓴다
  --sources-json PATH : 미리 받아 둔 값 {"listed": {종목: {날짜: [목록 종가, 전일 대비]}}, "yahoo": {종목: {날짜: 종가}}}

실제 종가는 portfolio_core/kr_raw_prices.py의 네이버 일별 목록. 고치는 행은 둘뿐이다.
  - 애프터마켓 개장(2026-09-14) 뒤: 정규장 종가와 다른 행
  - 그 전: DB만 0.2% 넘게 다르고 실제 종가(분할 뒤 단위)와 야후가 서로 맞는 구간의 행. 야후가 없는 날과 거래정지일은 고치지 않는다
유상증자·분사 앞처럼 야후도 DB도 조정된 구간은 그대로 둔다 — 실제 가격으로 바꾸면 차트에 가짜 급락이 생긴다.
세 값이 모두 다른 행은 고치지 않고 '보류'로 센다. 몇 번을 돌려도 결과가 같다.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import statistics
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from portfolio_core.db import connect
from portfolio_core.kr_raw_prices import (
    AFTER_MARKET_START, MATCH_TOLERANCE, fetch_listed_closes, fetch_yahoo_kr_closes, official_closes, rescale_row,
    unit_factors,
)
from portfolio_core.paths import DB_PATH

EXACT = 1e-4
VISIBLE = 2e-3   # 애프터마켓 전 행은 이보다 작은 차이를 고치지 않는다


def load_sources(path: str | None, tickers: list[str], since: str) -> tuple[dict, dict]:
    if path:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        listed = {t: {d: (v[0], v[0] - v[1]) for d, v in raw["listed"].get(t, {}).items()} for t in tickers}
        return listed, {t: raw["yahoo"].get(t, {}) for t in tickers}
    return {t: fetch_listed_closes(t.split(".")[0], since) for t in tickers}, fetch_yahoo_kr_closes(tickers)


def plan(conn: sqlite3.Connection, ticker: str, listed: dict, yahoo: dict[str, float], since: str, today: str) -> tuple[list, list]:
    """(고칠 행, 보류한 날짜). 고칠 행 = (open, high, low, close, ticker, date)."""
    actual = official_closes(listed, yahoo)
    factors = unit_factors(actual, yahoo)
    splits = conn.execute("SELECT split_date, ratio FROM stock_splits WHERE ticker = ?", (ticker,)).fetchall()
    changes, held = [], []
    for row in conn.execute(
        "SELECT date, open, high, low, close, adj_close, volume FROM daily_prices WHERE ticker = ? AND close > 0 AND date >= ? AND date < ? ORDER BY date",
        (ticker, since, today),
    ).fetchall():
        day, close = row["date"], float(row["close"])
        if day not in actual:
            continue
        target, reference = actual[day] / factors[day], yahoo.get(day)
        if day >= AFTER_MARKET_START:
            if abs(close / target - 1) <= EXACT:
                continue
        else:
            if abs(close / target - 1) <= VISIBLE or (reference and abs(close / reference - 1) <= VISIBLE):
                continue
            unit = 1.0
            for split_date, ratio in splits:
                unit *= float(ratio) if day < split_date else 1.0
            # 단위가 분할 비율과 다르면(유상증자가 섞인 구간) 받은 그대로의 FDR 값(adj_close)도 같은 값일 때만 고친다.
            received = row["adj_close"] and abs(float(row["adj_close"]) / target - 1) <= VISIBLE
            if not received and (row["volume"] == 0 or not reference or abs(factors[day] / unit - 1) > 2 * MATCH_TOLERANCE):
                held.append(day)
                continue
        fixed = rescale_row(dict(row), listed[day][0] / factors[day], target)
        changes.append((fixed["open"], fixed["high"], fixed["low"], fixed["close"], ticker, day))
    return changes, held


def trade_accuracy(conn: sqlite3.Connection, changes: dict[str, list[tuple]]) -> str:
    """고칠 날짜의 실제 체결가가 그날 저가~고가 안에 드는 건수(고치기 전 → 뒤)."""
    fixed = {(row[4], row[5]): row for rows in changes.values() for row in rows}
    before = after = total = 0
    for day, ticker, price in conn.execute("SELECT trade_date, ticker, price FROM transactions"):
        row = fixed.get((ticker, day))
        old = conn.execute("SELECT low, high FROM daily_prices WHERE ticker = ? AND date = ?", (ticker, day)).fetchone()
        if not row or not old or old["low"] is None or row[2] is None:
            continue
        total += 1
        before += old["low"] * .999 <= price <= old["high"] * 1.001
        after += row[2] * .999 <= price <= row[1] * 1.001
    return f"체결 {total}건 중 저가~고가 안: {before} → {after}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--ticker", action="append")
    parser.add_argument("--since", default="1900-01-01")
    parser.add_argument("--sources-json")
    args = parser.parse_args()

    ro = sqlite3.connect(DB_PATH.as_uri() + "?mode=ro", uri=True)
    ro.row_factory = sqlite3.Row
    names = {r["ticker"]: r["name"] for r in ro.execute(
        "SELECT ticker, COALESCE(NULLIF(display_name, ''), name) AS name FROM tickers WHERE ticker LIKE '%.KS' OR ticker LIKE '%.KQ' ORDER BY ticker")}
    if args.ticker:
        wanted = {t.strip().upper() for t in args.ticker}
        names = {t: n for t, n in names.items() if t.upper() in wanted}
    listed, yahoo = load_sources(args.sources_json, list(names), args.since)
    today = datetime.now().strftime("%Y-%m-%d")   # 오늘 행은 수집기 몫
    changes: dict[str, list[tuple]] = {}
    held: dict[str, list[str]] = {}
    for ticker in names:
        rows, skipped = plan(ro, ticker, listed[ticker], yahoo[ticker], args.since, today)
        if rows:
            changes[ticker] = rows
        if skipped:
            held[ticker] = skipped
    summary = []
    for ticker, rows in changes.items():
        old = dict(ro.execute("SELECT date, close FROM daily_prices WHERE ticker = ?", (ticker,)).fetchall())
        for label, part in (("이전", [r for r in rows if r[5] < AFTER_MARKET_START]), ("애프터마켓 뒤", [r for r in rows if r[5] >= AFTER_MARKET_START])):
            if part:
                gaps = [old[r[5]] / r[3] - 1 for r in part]
                summary.append((ticker, names[ticker], label, len(part), part[0][5], part[-1][5],
                                round(statistics.median(gaps) * 100, 2), round(max(gaps, key=abs) * 100, 2)))
    print(f"대상 {len(names)}종목, 고칠 종목 {len(changes)}개 · 행 {sum(map(len, changes.values()))}개")
    print(trade_accuracy(ro, changes))
    for item in sorted(summary, key=lambda x: (x[2], -abs(x[6]))):
        print("  {0} {1} [{2}] {3}행 {4}~{5} 중앙 {6}% 최대 {7}%".format(*item))
    for ticker, skipped in held.items():
        print(f"  보류 {ticker} {names[ticker]}: {len(skipped)}행 {skipped[0]}~{skipped[-1]}")
    ro.close()
    if not args.apply:
        print("dry-run — DB는 바뀌지 않았다(--apply로 적용)")
        return 0

    folder = DB_PATH.parent / "backups" / ("kr-raw-prices-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    folder.mkdir(parents=True, exist_ok=False, mode=0o700)
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        src = sqlite3.connect(DB_PATH.as_uri() + "?mode=ro", uri=True)
        dst = sqlite3.connect(folder / "before.db")
        try:
            src.backup(dst)
            if dst.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise RuntimeError("backup integrity check failed")
        finally:
            dst.close()
            src.close()
        updated = sum(conn.executemany(
            "UPDATE daily_prices SET open = ?, high = ?, low = ?, close = ? WHERE ticker = ? AND date = ?", rows,
        ).rowcount for rows in changes.values())
    (folder / "summary.json").write_text(json.dumps({"changes": summary, "held": held}, ensure_ascii=False), encoding="utf-8")
    print("백업:", folder)
    print("고친 행:", updated)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
