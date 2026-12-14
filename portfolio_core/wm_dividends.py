"""wm(website-monitor) 회사 배당 공시 → 임시 배당 이벤트(2026-11-23 사용자 지시 "wm에서 배당소식은 포트폴리오에 반영해줘.
sa에도 같은 로직이 있으니 동일 기준으로").

wm이 2시간마다 받는 회사 IR 보도자료('The Home Depot Declares Quarterly Dividend of $2.33')의 본문을 wm이 요약할 때
`dividend_texts`(wm DB)에 남겨 두고, 여기서 읽기 전용으로 열어 sa 배당선언(`sa_dividends`)과 **같은 기준**으로 넣는다:
- `source='wm'`(임시). 같은 종목 배당락일 ±7일 안에 다른 출처 행(자체 수집·sa)이 있으면 넣지 않는다.
- 자체 수집(`dividend_refresh`)이 그 배당을 가져오면 ±7일 안의 임시 행(sa·wm)을 지운다(`sa_dividends.drop_superseded`).
- 수집 종목·USD만(본문 `$…per share`/`N cents per share`, 'C$'는 뺀다), 제목에 금액이 있으면 본문 금액과 같아야 한다.
- 금액·지급일·배당락일 중 하나라도 못 읽으면 넣지 않는다.

sa와 다른 점은 보도자료 문장 꼴뿐이다. 보도자료는 배당락일을 거의 적지 않고 기준일(of record)만 적는데, 미국은 2024-05-28
T+1 결제 전환 뒤 배당락일 = 기준일이다(Polygon 값도 그렇다 — NOC·KLAC·HD 등 2026년 행 전부 ex_date = record_date).
본문에 'ex-dividend date'가 따로 있으면 그것을 쓴다. 선언일은 기사 게시일(published_date, 없으면 발견일).
wm DB는 읽기 전용으로만 연다. 고르기·보관은 wm `wm_dividends.py`가 한다.

**배당 인상 계획**(2026-12-15 사용자 지시 'wm 204786 이것도 포트폴리오 반영' — WM 'Planned 9.3% Dividend Increase'):
이사회가 내년 분기 배당 금액과 첫 지급 달만 밝히고 회차별 선언은 따로 하는 공시는 지급일·기준일이 없어 위 기준으로는
버려진다. 날짜를 지어 배당 이벤트로 넣지 않고 `dividend_plans`(종목·적용 시작 달·회차 금액)에 남긴다(`import_plans`).
배당 탭·일정의 **추정 행**만 이 금액을 쓰고(`dividend_schedule.estimated_events`), 적용 달 이후의 실제 배당이 수집되면
계획은 더 읽히지 않는다. 문장 꼴은 'planned quarterly dividend (rate) of $X per share' + 'first … dividend to be paid in
<Month> <Year>' 둘 다 있어야 한다.

  python3 -m portfolio_core.wm_dividends [--days 7] [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

from .db import connect, ensure_dividend_tables
from .dividend_sources import _now_text
from .sa_dividends import _DATE, _MONTHS, _parse_date, import_provisional_rows
from .tickers import ticker_currency

WM_DB_PATH = Path(os.environ.get(
    "WM_DB", Path.home() / "projects" / "website-monitor" / "data" / "website_monitor_v2.db"))
SOURCE = "wm"

# 'C$1.25 per share'(캐나다 달러)는 뺀다 — 앞에 영문자가 붙은 $는 받지 않는다.
_AMOUNT_RE = re.compile(
    r"(?<![A-Za-z])\$\s?(\d+(?:\.\d+)?)\s*(?:per\s+(?:common\s+)?share|/share|a\s+share)\b"
    r"|\b(\d+(?:\.\d+)?)\s+cents\s+per\s+(?:common\s+)?share\b", re.I)
_TITLE_AMOUNT_RE = re.compile(
    r"(?<![A-Za-z])\$\s?(\d+(?:\.\d+)?)(?!\s*(?:billion|million|bn|mn|[BMK]\b))|\b(\d+(?:\.\d+)?)\s+cents\b", re.I)
_PAY_RE = re.compile(r"\b(?:payable|be\s+paid|Payment\s+will\s+be\s+made)\s+(?:on\s+)?(?:or\s+about\s+)?" + _DATE, re.I)
_RECORD_RE = re.compile(r"\bof\s+record\b[^;]{0,60}?" + _DATE)
_EX_RE = re.compile(r"\bex-dividend\s+date\b[^.;]{0,30}?" + _DATE, re.I)
_DIVIDEND_WORD_RE = re.compile(r"\bdividend\b", re.I)
_LOOKBACK = 500      # 지급일 문장 앞에서 금액을 찾는 범위(3M: 금액 문장 다음 문장이 'The dividend is payable …')
_LOOKAROUND = 250    # 기준일을 찾는 범위(지급일 앞뒤 — 'to shareholders of record …'가 앞에 오는 꼴도 있다)


def _amount(m: re.Match) -> float:
    return float(m.group(1)) if m.group(1) else float(m.group(2)) / 100


def _title_amount(title: str) -> float | None:
    m = _TITLE_AMOUNT_RE.search(title or "")
    if not m:
        return None
    return float(m.group(1)) if m.group(1) else float(m.group(2)) / 100


def parse_release(title: str, body: str, article_day: date) -> dict | None:
    """보도자료 본문 → {amount, pay_date, record_date, ex_date, declaration_date}. 못 읽으면 None."""
    text = re.sub(r"\s+", " ", body or "")
    want = _title_amount(title)
    for pay_m in _PAY_RE.finditer(text):
        before = text[max(0, pay_m.start() - _LOOKBACK):pay_m.start()]
        first_div = _DIVIDEND_WORD_RE.search(before)
        if not first_div:
            continue
        amount_m = _AMOUNT_RE.search(before, first_div.start())   # '배당' 낱말 뒤 첫 주당 금액('to $0.2740 per share from $0.2715')
        if not amount_m:
            continue
        amount = _amount(amount_m)
        if amount <= 0 or (want is not None and abs(amount - want) > 1e-9):
            continue
        around = text[max(0, pay_m.start() - _LOOKAROUND):pay_m.end() + _LOOKAROUND]
        record_m = _RECORD_RE.search(around)
        ex_m = _EX_RE.search(around)
        pay = _parse_date(pay_m.group(1), article_day)
        record = _parse_date(record_m.group(1), article_day) if record_m else None
        ex = _parse_date(ex_m.group(1), article_day) if ex_m else record
        if not (pay and ex) or pay < ex:
            continue
        return {"amount": amount, "pay_date": pay, "ex_date": ex, "record_date": record,
                "declaration_date": article_day.isoformat()}
    return None


_PLAN_AMOUNT_RE = re.compile(
    r"\bplanned\s+quarterly\s+(?:cash\s+)?dividend(?:\s+rate)?\s+of\s+(?<![A-Za-z])\$\s?(\d+(?:\.\d+)?)\s*per\s+(?:common\s+)?share\b",
    re.I)
_PLAN_START_RE = re.compile(
    r"\bfirst\s+(?:increased\s+)?(?:quarterly\s+)?dividend\b[^.]{0,80}?\bpaid\s+in\s+([A-Z][a-z]{2,8})\.?\s+(20\d{2})\b")


def parse_plan(title: str, body: str, article_day: date) -> dict | None:
    """배당 인상 계획 보도자료 → {amount(회차당), effective_from('YYYY-MM-01'), announced_date}. 못 읽으면 None.
    제목에 'planned'가 있고 본문에 분기 금액과 첫 지급 달이 모두 있어야 한다. 첫 지급 달은 공시일 뒤 1년 안이어야 한다."""
    if not re.search(r"\bplanned\b", title or "", re.I) or not _DIVIDEND_WORD_RE.search(title or ""):
        return None
    text = re.sub(r"\s+", " ", body or "")
    amount_m, start_m = _PLAN_AMOUNT_RE.search(text), _PLAN_START_RE.search(text)
    if not (amount_m and start_m):
        return None
    month = _MONTHS.get(start_m.group(1)[:3].lower())
    amount = float(amount_m.group(1))
    if not month or amount <= 0:
        return None
    start = date(int(start_m.group(2)), month, 1)
    if not (article_day.replace(day=1) <= start <= article_day + timedelta(days=366)):
        return None
    return {"amount": amount, "effective_from": start.isoformat(), "announced_date": article_day.isoformat()}


def import_plans(days: int = 7, dry_run: bool = False) -> list[str]:
    """최근 N일 wm 배당 인상 계획을 `dividend_plans`에 넣는다(수집 종목·USD만). 돌려주는 값은 새로 넣거나 고친 계획 표시."""
    out: list[str] = []
    rows = _wm_rows(days)
    if not rows:
        return out
    with connect() as conn:
        ensure_dividend_tables(conn)
        tracked = {r[0] for r in conn.execute("SELECT ticker FROM tickers")}
        for row in rows:
            ticker = str(row["ticker"] or "").strip().upper()
            if ticker not in tracked or ticker_currency(ticker) != "USD":
                continue
            try:
                plan = parse_plan(row["title"], row["body"], _article_day(row))
            except (TypeError, ValueError):
                plan = None
            if not plan:
                continue
            old = conn.execute("SELECT amount, ref FROM dividend_plans WHERE ticker = ? AND effective_from = ?",
                               (ticker, plan["effective_from"])).fetchone()
            if old and abs(float(old["amount"]) - plan["amount"]) < 1e-9 and str(old["ref"]) == str(row["id"]):
                continue
            out.append(f"{ticker} {plan['effective_from'][:7]}부터 ${plan['amount']} (wm #{row['id']})")
            if dry_run:
                continue
            conn.execute(
                "INSERT INTO dividend_plans (ticker, effective_from, amount, currency, announced_date, source, ref, fetched_at) "
                "VALUES (?, ?, ?, 'USD', ?, ?, ?, ?) "
                "ON CONFLICT(ticker, effective_from) DO UPDATE SET amount = excluded.amount, "
                "announced_date = excluded.announced_date, source = excluded.source, ref = excluded.ref, "
                "fetched_at = excluded.fetched_at",
                (ticker, plan["effective_from"], plan["amount"], plan["announced_date"], SOURCE, str(row["id"]), _now_text()),
            )
        conn.commit()
    return out


def _wm_rows(days: int) -> list[sqlite3.Row]:
    if not WM_DB_PATH.is_file():
        return []
    since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    conn = sqlite3.connect(f"file:{WM_DB_PATH}?mode=ro", uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='dividend_texts'").fetchone():
            return []
        return conn.execute(
            "SELECT a.id, d.ticker, a.title, a.published_date, a.discovered_date, d.body "
            "FROM dividend_texts d JOIN articles a ON a.id = d.article_id "
            "WHERE a.deleted = 0 AND a.discovered_date >= ? ORDER BY a.id",
            (since,),
        ).fetchall()
    finally:
        conn.close()


def _article_day(row: sqlite3.Row) -> date:
    stamp = str(row["published_date"] or row["discovered_date"] or "")
    return date.fromisoformat(stamp[:10])


def import_recent(days: int = 7, dry_run: bool = False) -> dict:
    """최근 N일 wm 배당 공시를 임시 배당 이벤트로 넣는다. 다른 출처 행이 있는 배당은 건드리지 않는다.
    날짜 없는 인상 계획은 `dividend_plans`로(`import_plans`) — 결과의 `plans`."""
    stats = _import_events(days, dry_run)
    stats["plans"] = import_plans(days, dry_run)
    return stats


def _import_events(days: int, dry_run: bool) -> dict:
    return import_provisional_rows(
        SOURCE,
        _wm_rows(days),
        extract_ticker=lambda row: str(row["ticker"] or "").strip().upper(),
        parse_row=lambda row: parse_release(row["title"], row["body"], _article_day(row)),
        label_row=lambda ticker, event, row: f"{ticker} {event['ex_date']} ${event['amount']} (wm #{row['id']})",
        dry_run=dry_run,
    )


def main() -> None:
    ap = argparse.ArgumentParser(description="wm 회사 배당 공시 → 임시 배당 이벤트")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    print(json.dumps(import_recent(args.days, dry_run=args.dry_run), ensure_ascii=False))


if __name__ == "__main__":
    main()
