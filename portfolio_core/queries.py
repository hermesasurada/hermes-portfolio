from __future__ import annotations

import json
import sqlite3
from datetime import date
from typing import Iterable

from .market_calendar import _exchange_session


TICKER_SEARCH_ALIASES = {
    "AAPL": ("애플",),
    "ABNB": ("에어비앤비",),
    "ADI": ("아날로그디바이시스",),
    "AMAT": ("어플라이드머티어리얼즈", "어플라이드 머티리얼즈"),
    "AMD": ("에이엠디",),
    "AMZN": ("아마존",),
    "ANET": ("아리스타네트웍스", "아리스타"),
    "APH": ("암페놀",),
    "ARM": ("암",),
    "ASML": ("에이에스엠엘",),
    "AVGO": ("브로드컴",),
    "BA": ("보잉",),
    "BLK": ("블랙록",),
    "BX": ("블랙스톤",),
    "CAT": ("캐터필러",),
    "COHR": ("코히런트",),
    "COST": ("코스트코",),
    "CRWD": ("크라우드스트라이크",),
    "CRWV": ("코어위브",),
    "CSCO": ("시스코",),
    "DE": ("디어", "존디어"),
    "DELL": ("델",),
    "DIS": ("디즈니",),
    "DPZ": ("도미노피자", "도미노"),
    "EME": ("엠코어",),
    "ENPH": ("엔페이즈",),
    "ENR.DE": ("Siemens Energy", "지멘스에너지"),   # 2026-12 Omterra로 브랜드 변경 — 옛 이름으로도 찾게
    "F": ("포드",),
    "FIX": ("컴포트시스템즈",),
    "FSLR": ("퍼스트솔라",),
    "GD": ("제너럴다이내믹스",),
    "GE": ("지이", "GE에어로스페이스"),
    "GEV": ("GE버노바", "지이버노바"),
    "GLW": ("코닝",),
    "GM": ("제너럴모터스",),
    "GOOGL": ("구글", "알파벳"),
    "GS": ("골드만삭스",),
    "HON": ("허니웰",),
    "HOOD": ("로빈후드",),
    "HWM": ("하우멧", "하우멧에어로스페이스"),
    "INTC": ("인텔",),
    "IRDM": ("이리듐",),
    "ISRG": ("인튜이티브서지컬",),
    "JNJ": ("존슨앤존슨",),
    "JPM": ("제이피모건", "JP모건"),
    "KLAC": ("KLA", "케이엘에이"),
    "KO": ("코카콜라",),
    "LLY": ("일라이릴리", "릴리"),
    "LMT": ("록히드마틴",),
    "LRCX": ("램리서치",),
    "MA": ("마스터카드",),
    "MAR": ("메리어트",),
    "MCD": ("맥도날드",),
    "MEDP": ("메드페이스",),
    "META": ("메타", "페이스북"),
    "MMM": ("쓰리엠", "3M"),
    "MP": ("MP머티리얼즈",),
    "MRK": ("머크",),
    "MRVL": ("마벨", "마벨테크놀로지"),
    "MS": ("모건스탠리",),
    "MSFT": ("마이크로소프트",),
    "MU": ("마이크론",),
    "NBIS": ("네비우스",),
    "NKE": ("나이키",),
    "NOC": ("노스롭그루먼",),
    "NVDA": ("엔비디아",),
    "ORCL": ("오라클",),
    "PANW": ("팔로알토", "팔로알토네트웍스"),
    "PEP": ("펩시", "펩시코"),
    "PG": ("프록터앤갬블", "P&G"),
    "PH": ("파커하니핀",),
    "PL": ("플래닛랩스",),
    "PLTR": ("팔란티어",),
    "PWR": ("콴타서비스",),
    "PYPL": ("페이팔",),
    "QCOM": ("퀄컴",),
    "RACE": ("페라리",),
    "RKLB": ("로켓랩",),
    "RTX": ("RTX", "레이시온"),
    "SOFI": ("소파이",),
    "SPCX": ("스페이스엑스",),
    "SYM": ("심보틱",),
    "TSLA": ("테슬라",),
    "TSM": ("TSMC", "티에스엠씨", "대만반도체"),
    "TXN": ("텍사스인스트루먼트",),
    "UBER": ("우버",),
    "UNH": ("유나이티드헬스",),
    "V": ("비자",),
    "VRT": ("버티브",),
    "WM": ("웨이스트매니지먼트",),
    "WMT": ("월마트",),
    "XOM": ("엑슨모빌",),
}


def dividend_status_total_failure(status: str | None) -> bool:
    """모든 배당 소스가 실패했을 때만 실제 수집 실패로 본다.

    상태는 ``yahoo0+stockanalysis_error(HTTPError)+polygon0``처럼 소스별
    결과를 ``+``로 잇는다. 한 소스라도 정상 응답(데이터 0건 포함)이면 다른
    보조 소스의 부분 실패는 사용자 알림 대상이 아니다.
    """
    results = [part.strip() for part in str(status or "").split("+") if part.strip()]
    return bool(results) and all("_error" in result for result in results)


def clean_account_ids(account_ids: Iterable[str] | None) -> list[int]:
    return [int(value) for value in (account_ids or []) if str(value).strip()]


STALE_PRICE_DAYS = 4             # 전체 최신일보다 이만큼(달력일) 넘게 뒤처지면 후보
STALE_EXCHANGE_HOLIDAY_DAYS = 12  # 거래소 전체가 함께 멈춘 건 이만큼까진 휴장으로 본다


def _exchange_group(ticker: str) -> str:
    session = _exchange_session(ticker)
    if session:
        return session[0]   # 거래소 타임존 — 상하이·선전(.SS·.SZ)이 한 묶음
    upper = str(ticker or "").upper()
    return upper.rsplit(".", 1)[-1] if "." in upper else upper


def stale_price_rows(last_rows) -> list:
    """가격 정체 종목. 전체 최신일보다 4일 넘게 뒤처졌더라도, 같은 거래소 종목이 모두 같이
    멈춰 있으면 거래소 휴장으로 보고 빼낸다 — 중국 국경절(10/1~7)에 상하이·선전 5종목이
    9/30에 멈춘 걸 정체로 경보했다(2026-10-07). 거래소 전체가 12일 넘게 멈추면 휴장으로
    보기엔 길어서(춘절·국경절도 9일 안팎) 다시 정체로 알린다. 휴장 달력이 없는 거래소도
    다른 종목의 시세로 휴장을 판단할 수 있다."""
    rows = [row for row in last_rows if row["last_date"]]
    if not rows:
        return []
    days = {row["ticker"]: date.fromisoformat(str(row["last_date"])[:10]) for row in rows}
    latest = max(days.values())
    group_latest: dict[str, date] = {}
    for ticker, day in days.items():
        group = _exchange_group(ticker)
        group_latest[group] = max(group_latest.get(group, day), day)
    stale = []
    for row in rows:
        day = days[row["ticker"]]
        if (latest - day).days <= STALE_PRICE_DAYS:
            continue
        group_day = group_latest[_exchange_group(row["ticker"])]
        behind_peers = (group_day - day).days > STALE_PRICE_DAYS
        exchange_too_long = (latest - group_day).days > STALE_EXCHANGE_HOLIDAY_DAYS
        if behind_peers or exchange_too_long:
            stale.append(row)
    return stale


def load_collection_diagnostics(conn: sqlite3.Connection) -> dict:
    """수집 상태 진단 — 기존 DB 흔적만 노출(새 수집 없음). 조용히 삼켜지던 실패를
    화면에 보이게 하기 위함."""
    dividend_rows = conn.execute(
        "SELECT ticker, status FROM ticker_dividend_cache WHERE status LIKE '%_error%' ORDER BY ticker"
    ).fetchall()
    dividend_errors = [row for row in dividend_rows if dividend_status_total_failure(row["status"])]
    last_rows = conn.execute(
        """
        SELECT t.ticker, MAX(p.date) AS last_date
        FROM tickers t
        JOIN daily_prices p ON p.ticker = t.ticker
        WHERE t.category IN ('overseas', 'kr', 'crypto')
        GROUP BY t.ticker
        ORDER BY last_date
        """
    ).fetchall()
    stale = stale_price_rows(last_rows)
    run_names = (
        "price",
        "price:overseas",
        "price:kr",
        "price:crypto",
        "price-daily",
        "price-daily:overseas",
        "price-daily:kr",
        "dividends",
    )
    run_rows = {
        row["name"]: row
        for row in conn.execute(
            f"""
            SELECT name, updated_at, item_count, meta_json
            FROM collector_runs
            WHERE name IN ({",".join("?" for _ in run_names)})
            """,
            run_names,
        ).fetchall()
    }

    def _run_payload(name: str, include_meta: bool = False) -> dict | None:
        row = run_rows.get(name)
        if row is None:
            return None
        payload: dict = {"updated_at": row["updated_at"], "item_count": row["item_count"]}
        if include_meta:
            try:
                payload["meta"] = json.loads(row["meta_json"]) if row["meta_json"] else None
            except (TypeError, json.JSONDecodeError):
                payload["meta"] = None
        return payload

    return {
        "dividend_errors": [{"ticker": row["ticker"], "status": row["status"]} for row in dividend_errors],
        "stale_prices": [{"ticker": row["ticker"], "last_date": row["last_date"]} for row in stale],
        "price_run": _run_payload("price"),
        "daily_price_run": _run_payload("price-daily"),
        "price_runs": {
            scope: _run_payload(f"price:{scope}", include_meta=True)
            for scope in ("overseas", "kr", "crypto")
        },
        "daily_price_runs": {
            scope: _run_payload(f"price-daily:{scope}", include_meta=True)
            for scope in ("overseas", "kr")
        },
        "dividend_run": _run_payload("dividends", include_meta=True),
    }


def load_ticker_directory(conn: sqlite3.Connection) -> list[dict]:
    """DB에 등록된 전체 종목(티커·이름) — 비교 검색 자동완성용. DB 전용."""
    rows = conn.execute(
        """
        SELECT ticker, COALESCE(NULLIF(display_name, ''), name) AS name
        FROM tickers
        WHERE ticker IS NOT NULL AND TRIM(ticker) <> ''
        ORDER BY ticker
        """
    ).fetchall()
    return [
        {
            "ticker": row["ticker"],
            "name": row["name"] or row["ticker"],
            "aliases": list(TICKER_SEARCH_ALIASES.get(str(row["ticker"]).upper(), ())),
        }
        for row in rows
    ]


def account_filter_clause(account_ids: list[int], alias: str = "a") -> tuple[str, list[object]]:
    if not account_ids:
        return "", []
    placeholders = ",".join("?" for _ in account_ids)
    return f"WHERE {alias}.id IN ({placeholders})", list(account_ids)


def load_holding_rows(
    conn: sqlite3.Connection,
    account_ids: list[int] | None = None,
    positive_only: bool = False,
) -> list[sqlite3.Row]:
    params: list[object] = []
    conditions: list[str] = []
    if account_ids:
        placeholders = ",".join("?" for _ in account_ids)
        conditions.append(f"a.id IN ({placeholders})")
        params.extend(account_ids)
    if positive_only:
        conditions.append("COALESCE(h.qty, 0) > 0")
    where_sql = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    return conn.execute(
        f"""
        SELECT
            h.account_id,
            COALESCE(h.member, a.member) AS member,
            a.account_type,
            a.name AS account_name,
            a.region,
            h.ticker,
            h.qty,
            h.avg_price,
            h.invested,
            h.updated_at,
            COALESCE(h.currency, tk.currency, '') AS currency,
            COALESCE(NULLIF(tk.display_name, ''), tk.name, h.name, h.ticker) AS name
        FROM holdings h
        JOIN accounts a ON a.id = h.account_id
        LEFT JOIN tickers tk ON tk.ticker = h.ticker
        {where_sql}
        ORDER BY h.account_id, h.ticker
        """,
        params,
    ).fetchall()
