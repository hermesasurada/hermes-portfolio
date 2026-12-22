#!/usr/bin/env python3
"""한국 상장 종목 일봉의 수정주가 → 실제 종가 일괄 보정(2026-12-01 사용자 승인). 기본 dry-run.

  python3 scripts/repair_kr_raw_prices.py                 # 무엇이 바뀌는지와 체결가 대조만
  python3 scripts/repair_kr_raw_prices.py --apply         # DB 백업 뒤 한 트랜잭션으로 고친다
  --ticker T        : 이 종목만(여러 번 가능)
  --yahoo-json PATH : 미리 받아 둔 야후 종가(JSON {ticker: {date: [o,h,l,c,v,adj]}})를 쓴다(재실행용)

규칙은 portfolio_core/kr_raw_prices.py. 배율은 지금 종가가 아니라 **받은 그대로의 FDR 값**(adj_close, 없으면 종가)에서
다시 구한다 — 이미 잘못 나눈 종가와 실제 종가가 섞인 표에서 구하면 멀쩡한 최근 행까지 틀어진다(2026-12-22 143850.KS).
그래서 몇 번을 돌려도 결과가 같다. 야후 원래 종가와 0.5% 넘게 어긋난 달이 늘어나는 종목이 있으면 적용을 거부한다.
"""
from __future__ import annotations

import argparse
import collections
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
        fdr = {r["date"]: float(r["adj_close"] or r["close"]) for r in rows}
        factors = segment_factors(fdr, yahoo.get(ticker, {}), kr_ex_dates(conn, ticker), latest_is_raw=True)
        updates = []
        for r in rows:
            day, close = r["date"], float(r["close"])
            target = fdr[day] / factors.get(day, 1.0)
            scale = target / close
            if abs(scale - 1.0) <= FACTOR_EPSILON:
                continue
            mul = lambda v: None if v is None else float(v) * scale  # noqa: E731
            updates.append((mul(r["open"]), mul(r["high"]), mul(r["low"]), target, fdr[day], ticker, day))
        if updates:
            changes[ticker] = updates
            before = {r["date"]: float(r["close"]) for r in rows}
            after = {**before, **{u[6]: u[3] for u in updates}}
            summary.append((ticker, len(updates), round(min(factors.values()), 4),
                            months_off(before, yahoo.get(ticker, {})), months_off(after, yahoo.get(ticker, {}))))
    return {"changes": changes, "summary": summary}


def months_off(closes: dict[str, float], yahoo: dict[str, float], tolerance: float = 0.005) -> int:
    """야후 원래 종가와 월 중앙값이 tolerance 넘게 어긋난 달 수(하루씩 밀린 야후 날은 중앙값이 거른다)."""
    ratios: dict[str, list[float]] = collections.defaultdict(list)
    for day, close in closes.items():
        if yahoo.get(day):
            ratios[day[:7]].append(close / yahoo[day])
    return sum(1 for v in ratios.values() if len(v) >= 5 and abs(statistics.median(v) - 1) > tolerance)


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
    parser.add_argument("--ticker", action="append")
    parser.add_argument("--yahoo-json")
    args = parser.parse_args()

    ro = sqlite3.connect(DB_PATH.as_uri() + "?mode=ro", uri=True)
    ro.row_factory = sqlite3.Row
    tickers = [r[0] for r in ro.execute("SELECT ticker FROM tickers WHERE ticker LIKE '%.KS' OR ticker LIKE '%.KQ' ORDER BY ticker")]
    if args.ticker:
        wanted = {t.strip().upper() for t in args.ticker}
        tickers = [t for t in tickers if t.upper() in wanted]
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
    worse = [row[0] for row in result["summary"] if row[4] > row[3]]
    for ticker, n, fmin, off_before, off_after in sorted(result["summary"], key=lambda x: x[2]):
        print(f"  {ticker}: {n}행, 최소 배율 {fmin}, 야후와 0.5% 넘게 어긋난 달 {off_before} → {off_after}")
    ro.close()
    if worse:
        print(f"야후 종가와 더 멀어지는 종목: {', '.join(worse)}")
    if not args.apply:
        print("dry-run — DB는 바뀌지 않았다(--apply로 적용)")
        return 0
    if worse:
        print("적용하지 않았다 — --ticker로 나아지는 종목만 고른다")
        return 1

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
