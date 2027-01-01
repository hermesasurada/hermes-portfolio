from __future__ import annotations

import threading
from typing import Iterable

from .constants import FX_TICKERS, MARKET_INDEXES
from .db import connect
from .hydration import estimate_hydration_minutes, hydrate_ticker
from .interest_auto_group import auto_assign_interest_groups
from .interest_watchlists import load_interest_watchlists
from .logos import logo_stem
from .paths import LOGO_DIR
from .price_store import infer_category
from .ticker_lookup import (
    lookup_ticker,
    normalize_lookup_ticker,
    ticker_region,
)
from .tickers import display_name, ticker_currency

# 수집 대상에서 종목을 뗄 때 함께 지울 시세·배당·캐시 테이블.
TICKER_DATA_TABLES = (
    "daily_prices",
    "dividend_events",
    "ticker_dividend_cache",
    "stock_splits",
    "ticker_split_cache",
    "earnings_events",
    "ticker_stats_cache",
    "ticker_technical_stats_cache",
    "ticker_live_quotes",
    "ticker_extended_quotes",
    "interest_watchlist_items",
)


def upsert_ticker(item: dict) -> dict:
    ticker = normalize_lookup_ticker(item.get("ticker") or "")
    if not ticker:
        raise ValueError("종목코드를 입력해야 합니다.")
    resolved = {
        **lookup_ticker(ticker),
        **{k: v for k, v in item.items() if k in {"name", "currency", "category", "region"} and v},
        "ticker": ticker,
    }
    category = infer_category(ticker, resolved.get("category"))
    currency = str(resolved.get("currency") or ticker_currency(ticker)).upper()
    region = str(resolved.get("region") or ticker_region(ticker, category)).upper()
    name = str(resolved.get("name") or ticker).strip()
    disp = display_name(name, ticker)
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO tickers (ticker, name, region, currency, added_date, category, display_name, quote_type)
            VALUES (?, ?, ?, ?, DATE('now'), ?, ?, ?)
            ON CONFLICT(ticker) DO UPDATE SET
                name = COALESCE(NULLIF(excluded.name, ''), tickers.name),
                region = COALESCE(NULLIF(excluded.region, ''), tickers.region),
                currency = COALESCE(NULLIF(excluded.currency, ''), tickers.currency),
                category = COALESCE(NULLIF(excluded.category, ''), tickers.category),
                quote_type = COALESCE(NULLIF(excluded.quote_type, ''), tickers.quote_type),
                display_name = COALESCE(NULLIF(tickers.display_name, ''), excluded.display_name)
            """,
            (ticker, name, region, currency, category, disp, resolved.get("quote_type")),
        )
        conn.commit()
    return {"ticker": ticker, "name": name, "currency": currency, "category": category, "region": region,
            "country": resolved.get("country"), "quote_type": resolved.get("quote_type")}


def interest_group_note(tickers: list[str], groups: dict[str, str]) -> str:
    """등록 안내 끝에 붙는 관심목록 배정 결과 한 줄(배정 안 된 종목은 '기타')."""
    if not tickers:
        return ""
    placed = [f"{ticker} → {groups[ticker]}" for ticker in tickers if ticker in groups]
    left = [ticker for ticker in tickers if ticker not in groups]
    parts = []
    if placed:
        parts.append("관심목록: " + ", ".join(placed))
    if left:
        parts.append(", ".join(left) + "은(는) 분류가 애매해 '기타'에 둡니다")
    return " " + " · ".join(parts) + "."


def watchlist_items(items: object) -> list[dict]:
    """`tickers` 값 정리: 항목은 `{"ticker": …}` 사전 또는 티커 문자열. 그 밖의 모양은 ValueError(=400) —
    문자열 항목이 `.get`에서 터져 500으로 나가던 것(2026-12-12 수동 호출)을 막는다."""
    if not isinstance(items, (list, tuple)):
        raise ValueError("tickers는 목록이어야 합니다.")
    cleaned: list[dict] = []
    for item in items:
        if isinstance(item, str):
            item = {"ticker": item}
        if not isinstance(item, dict):
            raise ValueError("tickers 항목은 종목코드 문자열이거나 {\"ticker\": …} 객체여야 합니다.")
        cleaned.append(item)
    return cleaned


def add_watchlist_async(items: Iterable[dict | str]) -> dict:
    """Register tickers immediately, then hydrate them (history/fundamentals/
    earnings/logo) in a background thread so the request returns right away. (#2)"""
    added = [upsert_ticker(item) for item in watchlist_items(items)]
    # 관심목록 자동 배정(2026-11-27 사용자 지시) — 애매하면 넣지 않아 '기타'에 남는다
    groups = auto_assign_interest_groups(added)
    tickers = [item["ticker"] for item in added]

    def _worker(target: list[str]) -> None:
        for ticker in target:
            try:
                hydrate_ticker(ticker)
            except Exception as exc:  # noqa: BLE001 — background best-effort
                print(f"[watchlist] background hydration failed for {ticker}: {exc}")

    if tickers:
        threading.Thread(
            target=_worker, args=(tickers,), name="watchlist-hydrate", daemon=True
        ).start()

    eta = estimate_hydration_minutes(len(tickers))
    return {
        "ok": True,
        "tickers": added,
        "async": True,
        "eta_minutes": eta,
        "interest_groups": groups,
        "message": f"종목 데이터 동기화에 시간이 소요됩니다. 약 {eta}분 뒤 새로고침해 확인하세요." + interest_group_note(tickers, groups),
    }


def purge_ticker_collected_data(conn, ticker: str) -> None:
    for table in TICKER_DATA_TABLES:
        conn.execute(f"DELETE FROM {table} WHERE UPPER(ticker) = ?", (ticker,))


def delete_ticker_logo(ticker: str) -> None:
    stem = logo_stem(ticker)
    for ext in ("png", "svg"):
        path = LOGO_DIR / f"{stem}.{ext}"
        if path.is_file():
            path.unlink()


def _protected_collection_reason(ticker: str, category: str | None) -> str | None:
    if ticker in FX_TICKERS or str(category or "").lower() == "fx":
        return "환율"
    if ticker in MARKET_INDEXES or str(category or "").lower() == "index":
        return "지수"
    return None


def purge_untracked_collected_data(tickers: Iterable[str]) -> int:
    """주어진 종목 중 tickers·보유·거래 어디에도 없는 것의 시세·배당 잔여분을 지운다.

    대상을 인자로 못 박는다. 전체를 훑으면 종목 하나를 제외하는 조작이 무관한
    종목의 이력까지 지울 수 있다 — 어떤 종목이 일시적으로 tickers에서 빠져 있기만
    해도(마이그레이션·티커 변경 중) 수년치 일봉이 통째로 날아간다.
    """
    scope = {str(ticker).strip().upper() for ticker in tickers if str(ticker or "").strip()}
    if not scope:
        return 0
    with connect() as conn:
        kept = {
            str(row["ticker"]).strip().upper()
            for row in conn.execute(
                "SELECT ticker FROM tickers WHERE ticker IS NOT NULL AND TRIM(ticker) <> ''"
            )
            if row["ticker"]
        }
        kept.update(FX_TICKERS)
        kept.update(MARKET_INDEXES.keys())
        for table in ("holdings", "transactions"):
            for row in conn.execute(f"SELECT ticker FROM {table} WHERE ticker IS NOT NULL"):
                kept.add(str(row["ticker"]).strip().upper())
        orphans = sorted(scope - kept)
        for ticker in orphans:
            purge_ticker_collected_data(conn, ticker)
        conn.commit()
    return len(orphans)


def _unregister_block_reason(conn, ticker: str) -> str | None:
    """수집 대상에서 뺄 수 없는 이유(없으면 None). 삭제와 사전 확인(check)이 같은 판정을 쓴다."""
    protected = _protected_collection_reason(ticker, None)
    if protected:
        return f"{protected} 종목은 수집 대상에서 제외할 수 없습니다."
    row = conn.execute(
        "SELECT ticker, COALESCE(category, '') AS category FROM tickers WHERE UPPER(ticker) = ?",
        (ticker,),
    ).fetchone()
    if not row:
        return "수집 대상에서 종목을 찾지 못했습니다."
    protected = _protected_collection_reason(ticker, row["category"])
    if protected:
        return f"{protected} 종목은 수집 대상에서 제외할 수 없습니다."
    if conn.execute("SELECT 1 FROM interest_watchlist_items WHERE UPPER(ticker) = ?", (ticker,)).fetchone():
        return "관심그룹에 들어 있는 종목은 기타에서만 제외할 수 있습니다."
    if conn.execute("SELECT 1 FROM holdings WHERE UPPER(ticker) = ? AND qty > 0", (ticker,)).fetchone():
        return "보유 중인 종목은 수집 대상에서 제외할 수 없습니다."
    tx = conn.execute(
        "SELECT COUNT(*) AS n, MIN(trade_date) AS first, MAX(trade_date) AS last FROM transactions WHERE UPPER(ticker) = ?",
        (ticker,),
    ).fetchone()
    if tx and tx["n"]:
        span = tx["first"] if tx["first"] == tx["last"] else f"{tx['first']}~{tx['last']}"
        return (f"거래 이력 {tx['n']}건({span})이 있어 수집 대상에서 제외할 수 없습니다. "
                "거래내역의 현재가·수익률과 차트 매매 표시가 이 종목 시세를 쓰기 때문입니다. "
                "거래내역에서 해당 거래를 지우면 제외할 수 있습니다.")
    return None


def unregister_collected_ticker(payload: dict) -> dict:
    """기타 관심목록의 종목을 수집 대상에서 빼고 시세·배당 이력을 삭제한다.
    payload['check']가 참이면 지우지 않고 막힌 이유만 돌려준다({"blocked": 이유|None}, 2026-10-25)."""
    ticker = normalize_lookup_ticker(payload.get("ticker") or "")
    if not ticker:
        raise ValueError("종목을 선택해야 합니다.")
    with connect() as conn:
        reason = _unregister_block_reason(conn, ticker)
        if payload.get("check"):
            return {"ticker": ticker, "blocked": reason}
        if reason:
            raise ValueError(reason)
        purge_ticker_collected_data(conn, ticker)
        conn.execute("DELETE FROM holdings WHERE UPPER(ticker) = ?", (ticker,))
        conn.execute("DELETE FROM tickers WHERE UPPER(ticker) = ?", (ticker,))
        conn.commit()
    delete_ticker_logo(ticker)
    purge_untracked_collected_data([ticker])
    return load_interest_watchlists()
