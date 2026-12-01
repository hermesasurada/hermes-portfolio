#!/usr/bin/env python3
"""한국 상장 종목 일봉의 수정주가 → 실제 종가 일괄 보정(2026-12-01 사용자 승인). 기본 dry-run.

  python3 scripts/repair_kr_raw_prices.py                 # 무엇이 바뀌는지와 체결가 대조만
  python3 scripts/repair_kr_raw_prices.py --apply         # DB 백업 뒤 한 트랜잭션으로 고친다
  --yahoo-json PATH : 미리 받아 둔 야후 종가(JSON {ticker: {date: [o,h,l,c,v,adj]}})를 쓴다(재실행용)

규칙은 portfolio_core/kr_raw_prices.py. 다시 돌리면 배율이 1에 가까워 바뀌는 행이 거의 없다.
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
from portfolio_core.kr_raw_prices import FACTOR_EPSILON, fetch_yahoo_kr_closes, kr_ex_dates, segment_factors
from portfolio_core.paths import DB_PATH


def load_yahoo(path: str | None, tickers: list[str]) -> dict[str, dict[str, float]]:
    if path:
        raw = json.load(open(path))
        return {t: {d: (v[3] if isinstance(v, list) else float(v)) for d, v in raw.get(t, {}).items()} for t in tickers}
    return fetch_yahoo_kr_closes(tickers)


def plan(conn: sqlite3.Connection, yahoo: dict[str, dict[str, float]]) -> dict:
    changes: dict[str, list[tuple]] = {}
    summary = []
    for ticker in sorted(yahoo):
        rows = conn.execute(
            "SELECT date, open, high, low, close, adj_close FROM daily_prices WHERE ticker = ? AND close > 0 ORDER BY date",
            (ticker,),
        ).fetchall()
        if not rows:
            continue
        db_closes = {r["date"]: float(r["close"]) for r in rows}
        factors = segment_factors(db_closes, yahoo.get(ticker, {}), kr_ex_dates(conn, ticker))
        updates = []
        for r in rows:
            f = factors.get(r["date"], 1.0)
            if abs(f - 1.0) <= FACTOR_EPSILON:
                continue
            div = lambda v: None if v is None else float(v) / f  # noqa: E731
            updates.append((div(r["open"]), div(r["high"]), div(r["low"]), float(r["close"]) / f,
                            r["adj_close"] if r["adj_close"] is not None else float(r["close"]), ticker, r["date"]))
        if updates:
            changes[ticker] = updates
            summary.append((ticker, len(updates), round(min(factors.values()), 4)))
    return {"changes": changes, "summary": summary}


def trade_accuracy(conn: sqlite3.Connection, closes: dict[tuple[str, str], float]) -> str:
    errs = []
    for d, t, p in conn.execute("SELECT trade_date, ticker, price FROM transactions WHERE ticker LIKE '%.KS' OR ticker LIKE '%.KQ'"):
        close = closes.get((t, d))
        if close:
            errs.append(abs(p / close - 1))
    if not errs:
        return "대조할 거래 없음"
    return (f"n={len(errs)} 중앙값 {statistics.median(errs) * 100:.2f}% · 3% 초과 {sum(e > .03 for e in errs)}건"
            f" · 8% 초과 {sum(e > .08 for e in errs)}건")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--yahoo-json")
    args = parser.parse_args()

    ro = sqlite3.connect(DB_PATH.as_uri() + "?mode=ro", uri=True)
    ro.row_factory = sqlite3.Row
    tickers = [r[0] for r in ro.execute("SELECT ticker FROM tickers WHERE ticker LIKE '%.KS' OR ticker LIKE '%.KQ' ORDER BY ticker")]
    yahoo = load_yahoo(args.yahoo_json, tickers)
    result = plan(ro, yahoo)
    before = {(t, r["date"]): float(r["close"]) for t in tickers
              for r in ro.execute("SELECT date, close FROM daily_prices WHERE ticker = ?", (t,))}
    after = dict(before)
    for ticker, rows in result["changes"].items():
        for _o, _h, _l, close, _adj, _t, day in rows:
            after[(ticker, day)] = close
    print(f"대상 {len(tickers)}종목, 고칠 종목 {len(result['changes'])}개 · 행 {sum(len(v) for v in result['changes'].values())}개")
    print("체결가 대조 — 지금:", trade_accuracy(ro, before))
    print("체결가 대조 — 고친 뒤:", trade_accuracy(ro, after))
    for ticker, n, fmin in sorted(result["summary"], key=lambda x: x[2])[:15]:
        print(f"  {ticker}: {n}행, 최소 배율 {fmin}")
    ro.close()
    if not args.apply:
        print("dry-run — DB는 바뀌지 않았다(--apply로 적용)")
        return 0

    folder = DB_PATH.parent / "backups" / ("kr-raw-prices-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        folder.mkdir(parents=True, exist_ok=False, mode=0o700)
        src = sqlite3.connect(DB_PATH.as_uri() + "?mode=ro", uri=True)
        dst = sqlite3.connect(folder / "before.db")
        try:
            src.backup(dst)
            if dst.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise RuntimeError("backup integrity check failed")
        finally:
            dst.close()
            src.close()
        updated = 0
        for rows in result["changes"].values():
            updated += conn.executemany(
                "UPDATE daily_prices SET open = ?, high = ?, low = ?, close = ?, adj_close = ? WHERE ticker = ? AND date = ?",
                rows,
            ).rowcount
    (folder / "summary.json").write_text(json.dumps(result["summary"], ensure_ascii=False), encoding="utf-8")
    print("백업:", folder)
    print("고친 행:", updated)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
