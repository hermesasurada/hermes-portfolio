"""SA(Seeking Alpha) 배당선언·배당인상 기사 → 임시 배당 이벤트(2026-10-28 사용자 지시).

sa-news 서비스가 받아 두는 'X declares $0.52 dividend'·'X raises dividend by 16.4% to $0.78' 기사는 미국 발표 직후(한국 새벽)에 들어온다. 포트폴리오의
자체 배당 수집(하루 한 번 07:17, 미국은 Polygon 권위)보다 대개 하루쯤 빠르다(2026-10-28 실측: WFC·ETN·CTAS·WMB가
SA에 02~04시에 들어왔는데 07:17 수집의 Polygon에는 아직 없었다). 그 사이를 SA 값으로 채운다.

규칙 — 자체 수집이 언제 오든 결국 자체 값만 남는다:
- SA 행은 `source='sa'`(임시). 같은 종목에 배당락일 ±7일 안의 자체 수집 행이 이미 있으면 넣지 않는다.
- 자체 수집(`dividend_refresh`)이 그 배당을 가져오면 ±7일 안의 `sa` 행을 지운다 — SA 편집자가 배당락일을 하루
  틀리게 적은 경우(WST: SA 11-09, Polygon 11-10)에도 키(종목, 배당락일)가 갈라진 사본이 남지 않게.
- 미국 달러 배당만(본문의 `$…/share`·`$…/ADS`, 수집 종목의 통화가 USD). 유로·대만달러 배당과 한국 종목은 뺀다.
- 금액·지급일·배당락일 중 하나라도 못 읽으면 넣지 않는다. 제목 금액과 본문 금액이 다르면 넣지 않는다.
  예외(2026-12-09 사용자 승인): 한국어 본문에 배당락일이 없고 기준일만 있으면 배당락일 = 기준일(미국 T+1 결제,
  2024-05-28부터 정기 배당은 같은 날). 제목에 금액이 없는 인상 기사('boosts dividend')는 본문 'A에서 B로'의 B.
- SA DB는 읽기 전용으로만 연다. sa 서비스 쪽은 고치지 않는다.

  python3 -m portfolio_core.sa_dividends [--days 7] [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .db import connect, ensure_dividend_tables
from .dividend_sources import _now_text
from .tickers import ticker_currency

SA_DB_PATH = Path(os.environ.get("SA_NEWS_DB", Path.home() / "projects" / "sa-news" / "sa_news.db"))
SOURCE = "sa"
# 임시 배당 출처 — 자체 수집이 같은 배당을 가져오면 지운다(wm 회사 배당 공시 2026-11-23, `wm_dividends`).
PROVISIONAL_SOURCES = ("sa", "wm")
MATCH_WINDOW_DAYS = 7

_MONTHS = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), start=1)}
_DATE = r"([A-Z][a-z]{2,8}\.?\s+\d{1,2}(?:,\s*\d{4})?)"
# 'declares $0.52/share' · 'declares a $0.18/share'(GM·KKR·MSFT, 2026-12-08 — 관사 'a'를 못 읽어 빠졌다)
_AMOUNT_RE = re.compile(r"\bdeclares\s+(?:an?\s*)?\$(\d+(?:\.\d+)?)/(?:share|ADS)\b", re.I)
_TITLE_AMOUNT_RE = re.compile(r"\bdeclares\s+\$(\d+(?:\.\d+)?)(?:/(?:share|ADS))?\b", re.I)
# 배당인상 기사(2026-10-28 사용자 지시) — 'Visa raises dividend by 16.4% to $0.78', 'raises quarterly dividend to $1.65'.
# 본문은 배당선언 기사와 같은 'declares $0.78/share … Payable … ex-div …' 줄이라 제목 금액만 'to $X'에서 읽는다.
_RAISE_VERBS = r"(?:raises|lifts|boosts|hikes|increases|ups)"
_TITLE_RAISE_RE = re.compile(
    r"\b" + _RAISE_VERBS + r"\s+(?:its\s+)?(?:quarterly\s+|monthly\s+|semi-?annual\s+|annual\s+)?dividend\b"
    r"[^$]*?\bto\s+\$(\d+(?:\.\d+)?)\b", re.I)
# 'Payable Dec. 17' · 'payable on December 17, 2026'(HSBC). 날짜 없는 'payable on ADSs'·요약 줄의 잘린 'payable Dec.'는
# 날짜 꼴이 아니라 건너뛰고 다음 것을 찾는다.
_PAY_RE = re.compile(r"\bPayable\s+(?:on\s+)?" + _DATE, re.I)
_RECORD_RE = re.compile(r"\bof record\s+(?:on\s+)?" + _DATE)
_EX_RE = re.compile(r"\bex-div(?:idend)?(?:\s+date)?:?\s+" + _DATE, re.I)
# HSBC처럼 상장지마다 배당락일이 다르면 미국 ADS 날짜('November 6, 2026, for ADSs')를 쓴다
_EX_ADS_RE = re.compile(_DATE + r",?\s+for\s+ADSs\b")
# 본문의 마크다운 링크 '[$1.](url)[00/share …](url)'(DIS) — 글자만 남긴다
_MD_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_PUBLISHED_RE = re.compile(r"\b" + _DATE + r",\s*\d{1,2}:\d{2}\s*[AP]M\s+ET\b")


def _parse_date(text: str, ref: date) -> str | None:
    m = re.match(r"([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2})(?:,\s*(\d{4}))?", text.strip())
    if not m or m.group(1).lower() not in _MONTHS:
        return None
    month, day = _MONTHS[m.group(1).lower()], int(m.group(2))
    year = int(m.group(3)) if m.group(3) else ref.year
    try:
        value = date(year, month, day)
        # 연도 없는 날짜: 기사보다 두 달 넘게 앞서면 다음 해(12월 기사의 'Payable Jan. 4')
        if not m.group(3) and (value - ref).days < -60:
            value = date(year + 1, month, day)
    except ValueError:
        return None
    return value.isoformat()


def _plain(text: str) -> str:
    return _MD_LINK_RE.sub(r"\1", text or "").replace("[", "").replace("]", "")


def parse_declaration(title: str, text: str, article_day: date, published: str = "") -> dict | None:
    """배당선언 기사 본문 → {amount, pay_date, record_date, ex_date, declaration_date}. 못 읽으면 None.

    `published`: 본문 밖의 발행 시각('Oct 15, 2026, 2:43 PM ET' — Grok 결과 JSON). 본문에 없을 때 선언일로 쓴다."""
    body = _plain(text)
    title_m = _TITLE_AMOUNT_RE.search(title or "") or _TITLE_RAISE_RE.search(title or "")
    amount_m = _AMOUNT_RE.search(body)
    if not amount_m and title_m and _HANGUL_RE.search(body):
        return _parse_korean(float(title_m.group(1)), body, article_day, published)
    if not amount_m and not title_m and _TITLE_RAISE_ONLY_RE.search(title or "") and _HANGUL_RE.search(body):
        raised = _ko_raised_amount(body)
        return _parse_korean(raised, body, article_day, published) if raised else None
    pay_m, ex_m = _PAY_RE.search(body), _EX_ADS_RE.search(body) or _EX_RE.search(body)
    if not (amount_m and title_m and pay_m and ex_m):
        return None
    amount = float(amount_m.group(1))
    if abs(amount - float(title_m.group(1))) > 1e-9 or amount <= 0:
        return None
    # 발행 시각은 링크를 걷기 전 글에서 찾는다(걷으면 'ET[Cisco…'가 'ETCisco'로 붙어 못 읽는다, sa 11711)
    published_m = _PUBLISHED_RE.search(text or "") or _PUBLISHED_RE.search(published or "")
    declared = _parse_date(published_m.group(1), article_day) if published_m else None
    ref = date.fromisoformat(declared) if declared else article_day
    record_m = _RECORD_RE.search(body)
    event = {
        "amount": amount,
        "pay_date": _parse_date(pay_m.group(1), ref),
        "ex_date": _parse_date(ex_m.group(1), ref),
        "record_date": _parse_date(record_m.group(1), ref) if record_m else None,
        "declaration_date": declared or article_day.isoformat(),
    }
    if not (event["pay_date"] and event["ex_date"]) or event["pay_date"] < event["ex_date"]:
        return None
    return event


# ── Grok 봇 한국어 본문(2026-12-08) ──
# Grok 봇은 SA 기사를 한국어로 옮겨 넘겼다: '주당 0.53달러의 분기 배당 … 지급일은 12월 15일, 기준일은 12월 1일,
# 배당락일도 12월 1일이다' · '기준일과 배당락일은 모두 12월 1일'. 영어 본문 규칙을 못 읽어 6건이 모두 빠졌다.
# 금액은 제목 금액이 본문에 그대로 있는지만 본다(인상 기사는 본문에 직전 금액도 함께 나온다).
_HANGUL_RE = re.compile(r"[가-힣]")
_KO_DATE = r"[^0-9。.\n]{0,40}?(?:(\d{4})년\s*)?(\d{1,2})월\s*(\d{1,2})일"
_KO_PAY_RE = re.compile(r"지급일" + _KO_DATE)
_KO_EX_RE = re.compile(r"배당락일" + _KO_DATE)
_KO_RECORD_RE = re.compile(r"기준일" + _KO_DATE)


# 제목에 금액이 없는 인상 기사(LLY 'authorizes $30B stock buyback program; boosts dividend', 2026-12-09) —
# 새 금액은 본문의 '분기 배당금을 주당 $1.73에서 $1.99로'에만 있다. 배당을 말하는 문장 안의 'A에서 B로'가 하나일 때만 쓴다.
_TITLE_RAISE_ONLY_RE = re.compile(r"\b" + _RAISE_VERBS + r"\s+(?:its\s+)?(?:quarterly\s+|monthly\s+)?dividend\b", re.I)
_KO_MONEY = r"(?:\$\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*달러)"
_KO_FROM_TO_RE = re.compile(_KO_MONEY + r"\s*에서\s*" + _KO_MONEY + r"\s*로")
# 'Y년 M월 D일에 M월 D일 장 마감 시점의 주주들에게 지급된다' — 지급일·기준일을 '지급일'·'기준일' 낱말 없이 문장으로 쓴 꼴
_KO_ANY_DATE_RE = re.compile(r"(?:(\d{4})년\s*)?(\d{1,2})월\s*(\d{1,2})일")
_KO_HOLDER_RE = re.compile(r"(?:(\d{4})년\s*)?(\d{1,2})월\s*(\d{1,2})일\s*(?:장\s*마감\s*)?(?:시점|기준|현재)?\s*(?:의\s*)?(?:명부\s*상의?\s*)?주주")


def _ko_raised_amount(body: str) -> float | None:
    found = set()
    for sentence in re.split(r"(?<=[.。])\s+|\n+", body):
        if "배당" not in sentence:
            continue
        for m in _KO_FROM_TO_RE.finditer(sentence):
            found.add(float(m.group(3) or m.group(4)))
    return found.pop() if len(found) == 1 else None


def _ko_sentence_dates(body: str, ref: date) -> tuple[str | None, str | None]:
    """'…에 … 주주들에게 지급' 문장 → (지급일, 기준일). 그 문장에 날짜가 정확히 둘(주주 앞 날짜 + 나머지)일 때만."""
    for sentence in re.split(r"(?<=[.。])\s+|\n+", body):
        if "지급" not in sentence or "주주" not in sentence:
            continue
        holder = _KO_HOLDER_RE.search(sentence)
        dates = list(_KO_ANY_DATE_RE.finditer(sentence))
        if not holder or len(dates) != 2:
            continue
        pay = next(m for m in dates if m.start() != holder.start())
        return _ko_date(pay, ref), _ko_date(holder, ref)
    return None, None


def _ko_date(m: re.Match | None, ref: date) -> str | None:
    if not m:
        return None
    year = int(m.group(1)) if m.group(1) else ref.year
    try:
        value = date(year, int(m.group(2)), int(m.group(3)))
        if not m.group(1) and (value - ref).days < -60:
            value = date(year + 1, value.month, value.day)
    except ValueError:
        return None
    return value.isoformat()


def _parse_korean(amount: float, body: str, article_day: date, published: str) -> dict | None:
    if amount <= 0:
        return None
    num = f"{amount:.2f}".rstrip("0").rstrip(".")
    variants = {num, f"{amount:.2f}", f"{amount:.3f}".rstrip("0")}
    if not any(re.search(r"(?:\$\s*" + re.escape(v) + r"(?!\d)|(?<![\d.])" + re.escape(v) + r"\s*달러)", body)
               for v in variants):
        return None
    published_m = _PUBLISHED_RE.search(published or "")
    declared = _parse_date(published_m.group(1), article_day) if published_m else None
    ref = date.fromisoformat(declared) if declared else article_day
    event = {
        "amount": amount,
        "pay_date": _ko_date(_KO_PAY_RE.search(body), ref),
        "ex_date": _ko_date(_KO_EX_RE.search(body), ref),
        "record_date": _ko_date(_KO_RECORD_RE.search(body), ref),
        "declaration_date": declared or article_day.isoformat(),
    }
    if not event["pay_date"] and not event["record_date"]:
        event["pay_date"], event["record_date"] = _ko_sentence_dates(body, ref)
    if not event["ex_date"] and event["record_date"]:
        event["ex_date"] = event["record_date"]        # 미국 T+1: 정기 배당의 배당락일 = 기준일(2026-12-09 사용자 승인)
    if not (event["pay_date"] and event["ex_date"]) or event["pay_date"] < event["ex_date"]:
        return None
    return event


_RAISE_SQL = "(" + " OR ".join(f"original_title LIKE '%{v} %dividend%'" for v in
                                  ("raises", "lifts", "boosts", "hikes", "increases", "ups")) + ")"


def _sa_rows(days: int) -> list[sqlite3.Row]:
    if not SA_DB_PATH.is_file():
        return []
    since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    conn = sqlite3.connect(f"file:{SA_DB_PATH}?mode=ro", uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(articles)")}
        grok = "grok_result_json" if "grok_result_json" in cols else "NULL AS grok_result_json"
        return conn.execute(
            "SELECT id, ticker, original_title, email_time_et, source_text, " + grok + " FROM articles "
            "WHERE (original_title LIKE '%declares%dividend%' OR " + _RAISE_SQL + ") AND email_time_et >= ? "
            "AND COALESCE(source_text, '') != '' ORDER BY id",
            (since,),
        ).fetchall()
    finally:
        conn.close()


def _article_day_et(stamp: str) -> date:
    """SA 수신 시각('2026-10-28 02:40 KST') → 미국 동부 날짜. 본문에 발행 시각 줄이 없을 때(sa_api 본문) 선언일로 쓴다."""
    text = stamp.replace("KST", "").strip()
    try:
        moment = datetime.strptime(text[:16], "%Y-%m-%d %H:%M").replace(tzinfo=ZoneInfo("Asia/Seoul"))
    except ValueError:
        return date.fromisoformat(text[:10])
    return moment.astimezone(ZoneInfo("America/New_York")).date()


def _window(ex_date: str) -> tuple[str, str]:
    day = date.fromisoformat(ex_date)
    return ((day - timedelta(days=MATCH_WINDOW_DAYS)).isoformat(),
            (day + timedelta(days=MATCH_WINDOW_DAYS)).isoformat())


def import_provisional_rows(
    source: str,
    rows: list[sqlite3.Row],
    *,
    extract_ticker,
    parse_row,
    label_row,
    dry_run: bool = False,
) -> dict:
    """임시 배당 출처(sa·wm) 공통 반영기. 자체 수집·타 출처 행이 ±7일 안에 있으면 건드리지 않는다."""
    stats = {"articles": len(rows), "parsed": 0, "inserted": 0, "updated": 0, "covered": 0, "skipped": 0, "events": []}
    if not rows:
        return stats
    now = _now_text()
    with connect() as conn:
        ensure_dividend_tables(conn)
        tracked = {r[0] for r in conn.execute("SELECT ticker FROM tickers")}
        for row in rows:
            ticker = extract_ticker(row)
            if ticker not in tracked or ticker_currency(ticker) != "USD":
                stats["skipped"] += 1
                continue
            try:
                event = parse_row(row)
            except ValueError:
                event = None
            if not event:
                stats["skipped"] += 1
                continue
            stats["parsed"] += 1
            lo, hi = _window(event["ex_date"])
            near = conn.execute(
                "SELECT ex_date, source FROM dividend_events WHERE ticker = ? AND ex_date BETWEEN ? AND ?",
                (ticker, lo, hi),
            ).fetchall()
            if any(r["source"] != source for r in near):
                stats["covered"] += 1          # 자체 수집이나 다른 임시 출처가 이미 넣었다
                continue
            label = label_row(ticker, event, row)
            if dry_run:
                stats["events"].append(label)
                continue
            # 같은 출처의 정정 기사: 이전 행을 지우고 새로 쓴다(배당락일이 바뀌었을 수 있다)
            removed = conn.execute(
                "DELETE FROM dividend_events WHERE ticker = ? AND source = ? AND ex_date BETWEEN ? AND ?",
                (ticker, source, lo, hi),
            ).rowcount
            conn.execute(
                """
                INSERT INTO dividend_events
                  (ticker, ex_date, pay_date, amount, currency, source, fetched_at, declaration_date, record_date)
                VALUES (?, ?, ?, ?, 'USD', ?, ?, ?, ?)
                ON CONFLICT(ticker, ex_date) DO NOTHING
                """,
                (ticker, event["ex_date"], event["pay_date"], event["amount"], source, now,
                 event["declaration_date"], event["record_date"]),
            )
            stats["updated" if removed else "inserted"] += 1
            if not removed:
                stats["events"].append(label)
        conn.commit()
    return stats


def import_recent(days: int = 7, dry_run: bool = False) -> dict:
    """최근 N일 SA 배당선언을 임시 배당 이벤트로 넣는다. 자체 수집 행이 있는 배당은 건드리지 않는다."""
    return import_provisional_rows(
        SOURCE,
        _sa_rows(days),
        extract_ticker=lambda row: str(row["ticker"] or "").split(",")[0].strip().upper(),
        parse_row=lambda row: parse_declaration(
            row["original_title"],
            row["source_text"],
            _article_day_et(str(row["email_time_et"])),
            _grok_published(row["grok_result_json"]),
        ),
        label_row=lambda ticker, event, row: f"{ticker} {event['ex_date']} ${event['amount']} (sa #{row['id']})",
        dry_run=dry_run,
    )


def _grok_published(raw) -> str:
    """Grok 결과 JSON의 발행 시각('Oct 15, 2026, 2:43 PM ET'). 없거나 깨졌으면 빈 문자열."""
    try:
        return str((json.loads(raw) or {}).get("published") or "") if raw else ""
    except (TypeError, ValueError, AttributeError):
        return ""


def drop_superseded(conn, ticker: str, ex_dates: list[str]) -> int:
    """자체 수집이 가져온 배당(배당락일 목록)의 ±7일 안 임시 행(sa·wm)을 지운다. 지운 행 수."""
    removed = 0
    for ex_date in ex_dates:
        try:
            lo, hi = _window(ex_date)
        except (TypeError, ValueError):
            continue
        cur = conn.execute(
            "DELETE FROM dividend_events WHERE ticker = ? AND source IN (?, ?) AND ex_date BETWEEN ? AND ?",
            (ticker, *PROVISIONAL_SOURCES, lo, hi),
        )
        removed += max(0, int(getattr(cur, "rowcount", 0) or 0))
    return removed


def main() -> None:
    ap = argparse.ArgumentParser(description="SA 배당선언 기사 → 임시 배당 이벤트")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    stats = import_recent(args.days, dry_run=args.dry_run)
    print(json.dumps(stats, ensure_ascii=False))


if __name__ == "__main__":
    main()
