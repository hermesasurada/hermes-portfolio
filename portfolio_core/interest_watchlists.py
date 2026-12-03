from __future__ import annotations

from datetime import datetime
import json

from .constants import FX_TICKERS
from .db import connect
from .paths import KST
from .tickers import asset_class, ticker_currency


INITIAL_GROUPS = (
    ("주요 지수", 10),
    ("환율", 20),
    ("디지털자산", 30),
    ("한국", 40),
    ("미국", 60),
    ("일본", 80),
    ("유럽 종목", 90),
    ("기타 해외", 100),
)


def now_text() -> str:
    return datetime.now(KST).isoformat(timespec="seconds")


# 가상 "기타" 그룹 — 항상 최하위, 삭제·이름변경 불가(실제 DB 행 아님).
# 가격수집 대상(tickers 테이블)인데 어느 그룹에도 없는 종목을 모은다.
# id=0이라 모든 변경 API의 group_id<=0 가드에 자동으로 막힌다.
OTHERS_GROUP_ID = 0
OTHERS_GROUP_NAME = "기타"
SPECIAL_GROUP_BY_CATEGORY = {
    "index": "주요 지수",
    "fx": "환율",
}
# 즐겨찾기 그룹 — 목록 종목명 옆 별(★)로만 넣고 빼는 고정 그룹(2026-10-30 사용자 지시).
# 삭제·이름변경 불가, 없으면 첫 별 클릭 때 만든다.
FAVORITE_GROUP_NAME = "찐관심"


def is_favorite_group(group_name: str | None) -> bool:
    return str(group_name or "").casefold() == FAVORITE_GROUP_NAME.casefold()


def initial_group_name(ticker: str, name: str, category: str | None, currency: str | None) -> str:
    category = str(category or "").lower()
    currency = str(currency or ticker_currency(ticker)).upper()
    if category == "index":
        return "주요 지수"
    if category == "fx":
        return "환율"
    if category == "crypto":
        return "디지털자산"
    if category == "kr" or ticker.endswith((".KS", ".KQ")):
        return "한국"
    if currency == "JPY":
        return "일본"
    if currency == "EUR":
        return "유럽 종목"
    if currency == "USD":
        return "미국"
    return "기타 해외"


def ensure_group_by_name(conn, name: str) -> int:
    row = conn.execute(
        "SELECT id FROM interest_watchlist_groups WHERE name = ? COLLATE NOCASE",
        (name,),
    ).fetchone()
    if row:
        return int(row["id"])
    order_map = dict(INITIAL_GROUPS)
    sort_order = order_map.get(name)
    if sort_order is None:
        sort_order = conn.execute(
            "SELECT COALESCE(MAX(sort_order), 0) + 10 FROM interest_watchlist_groups"
        ).fetchone()[0]
    cursor = conn.execute(
        """
        INSERT INTO interest_watchlist_groups (name, sort_order, created_at)
        VALUES (?, ?, ?)
        """,
        (name, sort_order, now_text()),
    )
    return int(cursor.lastrowid)


def insert_interest_item_if_missing(conn, group_id: int, ticker: str) -> bool:
    if conn.execute(
        "SELECT 1 FROM interest_watchlist_items WHERE group_id = ? AND ticker = ?",
        (group_id, ticker),
    ).fetchone():
        return False
    next_order = conn.execute(
        """
        SELECT COALESCE(MAX(sort_order), 0) + 10
        FROM interest_watchlist_items
        WHERE group_id = ?
        """,
        (group_id,),
    ).fetchone()[0]
    conn.execute(
        """
        INSERT INTO interest_watchlist_items (group_id, ticker, sort_order, created_at)
        VALUES (?, ?, ?, ?)
        """,
        (group_id, ticker, next_order, now_text()),
    )
    return True


def sync_special_interest_items(items: list[dict]) -> int:
    targets = [
        (
            str(item.get("ticker") or "").strip().upper(),
            SPECIAL_GROUP_BY_CATEGORY.get(str(item.get("category") or "").lower()),
        )
        for item in items
    ]
    targets = [(ticker, group_name) for ticker, group_name in targets if ticker and group_name]
    if not targets:
        return 0
    added = 0
    with connect() as conn:
        for ticker, group_name in targets:
            group_id = ensure_group_by_name(conn, group_name)
            if insert_interest_item_if_missing(conn, group_id, ticker):
                added += 1
        conn.commit()
    return added


def place_special_orphans(conn) -> int:
    """지수·환율이 어느 그룹에도 없으면 제 그룹(주요 지수·환율)에 넣는다 — 가상 '기타'로 새지 않게(2026-12-02 사용자 지시).
    코드가 지수·환율을 tickers에 새로 심을 때(`ensure_market_index_tickers`, 11-30 KOSDAQ) 그룹 배정이 빠져 기타에 떨어졌다.
    지수·환율은 관심목록에서 지울 수 없으므로(`delete_interest_item`) 사용자 선택을 되돌리는 일은 없다."""
    rows = conn.execute(
        """
        SELECT ticker, LOWER(category) AS category FROM tickers
        WHERE LOWER(COALESCE(category, '')) IN ('index', 'fx')
          AND UPPER(ticker) NOT IN (SELECT UPPER(ticker) FROM interest_watchlist_items)
        ORDER BY ticker
        """
    ).fetchall()
    for row in rows:
        insert_interest_item_if_missing(conn, ensure_group_by_name(conn, SPECIAL_GROUP_BY_CATEGORY[row["category"]]), row["ticker"])
    return len(rows)


def protected_group_required_category(group_name: str | None) -> str | None:
    for category, name in SPECIAL_GROUP_BY_CATEGORY.items():
        if str(group_name or "").casefold() == name.casefold():
            return category
    return None


def seed_initial_interest_watchlists(conn) -> None:
    seeded = conn.execute(
        "SELECT value FROM interest_watchlist_settings WHERE key = 'initial_seeded'"
    ).fetchone()
    if seeded:
        return

    created_at = now_text()
    group_ids: dict[str, int] = {}
    for name, sort_order in INITIAL_GROUPS:
        cursor = conn.execute(
            """
            INSERT INTO interest_watchlist_groups (name, sort_order, created_at)
            VALUES (?, ?, ?)
            """,
            (name, sort_order, created_at),
        )
        group_ids[name] = int(cursor.lastrowid)

    rows = conn.execute(
        """
        SELECT ticker, name, category, currency
        FROM tickers
        WHERE ticker IS NOT NULL AND TRIM(ticker) <> ''
        ORDER BY ticker
        """
    ).fetchall()
    item_orders: dict[int, int] = {}
    for row in rows:
        group_name = initial_group_name(
            row["ticker"],
            row["name"] or row["ticker"],
            row["category"],
            row["currency"],
        )
        group_id = group_ids[group_name]
        item_orders[group_id] = item_orders.get(group_id, 0) + 10
        conn.execute(
            """
            INSERT INTO interest_watchlist_items (group_id, ticker, sort_order, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (group_id, row["ticker"], item_orders[group_id], created_at),
        )

    conn.execute(
        """
        INSERT INTO interest_watchlist_settings (key, value)
        VALUES ('initial_seeded', ?)
        """,
        (created_at,),
    )


COUNTRY_MERGE_KEY = "country_lists_merged_v1"


def merge_country_interest_groups(conn) -> dict:
    """Explicit one-time maintenance, never triggered by a page read.

    Caller owns the transaction. Retain the first group's ID/order, append each
    original list in order, deduplicate tickers and retain the original snapshot.
    """
    saved = conn.execute("SELECT value FROM interest_watchlist_settings WHERE key = ?", (COUNTRY_MERGE_KEY,)).fetchone()
    if saved:
        return json.loads(saved["value"])
    groups = [dict(r) for r in conn.execute("SELECT * FROM interest_watchlist_groups ORDER BY sort_order, id")]
    items = [dict(r) for r in conn.execute("SELECT * FROM interest_watchlist_items ORDER BY sort_order, ticker")]
    result = {"aliases": {}, "asset_types": {}, "original_groups": [], "original_items": [], "merged_at": now_text()}
    # Keep explicit existing ETF membership even when display names omit ETF.
    etf_ids = {g["id"] for g in groups if "ETF" in g["name"].upper()}
    result["asset_types"] = {i["ticker"]: "etf" for i in items if i["group_id"] in etf_ids}
    for country in ("미국", "한국", "일본"):
        names = {country, f"{country} 개별주", f"{country} ETF", f"{country} 종목"}
        selected = [g for g in groups if g["name"] in names]
        if not selected:
            continue
        target = next((g for g in selected if g["name"] == country), selected[0])
        ids = {g["id"] for g in selected}
        original = [i for i in items if i["group_id"] in ids]
        result["original_groups"].extend(selected)
        result["original_items"].extend(original)
        ordered = {}
        for group in selected:
            for item in original:
                if item["group_id"] == group["id"]:
                    ordered.setdefault(item["ticker"], item)
        for gid in ids:
            conn.execute("DELETE FROM interest_watchlist_items WHERE group_id = ?", (gid,))
            if gid != target["id"]:
                conn.execute("DELETE FROM interest_watchlist_groups WHERE id = ?", (gid,))
                result["aliases"][str(gid)] = target["id"]
        conn.execute("UPDATE interest_watchlist_groups SET name = ?, sort_order = ? WHERE id = ?",
                     (country, selected[0]["sort_order"], target["id"]))
        for order, item in enumerate(ordered.values(), 1):
            conn.execute("INSERT INTO interest_watchlist_items (group_id, ticker, sort_order, created_at) VALUES (?, ?, ?, ?)",
                         (target["id"], item["ticker"], order * 10, item["created_at"]))
    conn.execute("INSERT INTO interest_watchlist_settings (key, value) VALUES (?, ?)",
                 (COUNTRY_MERGE_KEY, json.dumps(result, ensure_ascii=False)))
    return result


def watchlist_asset_types(migration: dict) -> dict:
    stock_groups = {g["id"] for g in migration.get("original_groups", []) if g["name"].endswith(" 개별주")}
    types = {i["ticker"]: "stock" for i in migration.get("original_items", []) if i["group_id"] in stock_groups}
    # Explicit ETF membership takes precedence over accidental duplicate entries.
    types.update(migration.get("asset_types", {}))
    return types


def explicit_asset_types() -> dict[str, str]:
    """관심목록의 개별주/ETF 구분(옛 '○○ ETF'·'○○ 개별주' 그룹 소속) — {ticker: 'etf'|'stock'}.
    이름 추정(asset_class)보다 우선한다. 일본 ETF는 영문명에 'ETF'가 없어(Exchange Traded Fd) 이름으로는 개별주로 잡힌다."""
    with connect() as conn:
        row = conn.execute("SELECT value FROM interest_watchlist_settings WHERE key = ?", (COUNTRY_MERGE_KEY,)).fetchone()
    try:
        return watchlist_asset_types(json.loads(row["value"]) if row else {})
    except (TypeError, ValueError):
        return {}


def load_interest_watchlists() -> dict:
    with connect() as conn:
        seed_initial_interest_watchlists(conn)
        place_special_orphans(conn)
        migration = conn.execute("SELECT value FROM interest_watchlist_settings WHERE key = ?", (COUNTRY_MERGE_KEY,)).fetchone()
        migration = json.loads(migration["value"]) if migration else {}
        asset_types = watchlist_asset_types(migration)
        groups = conn.execute(
            """
            SELECT id, name
            FROM interest_watchlist_groups
            ORDER BY sort_order, id
            """
        ).fetchall()
        items = conn.execute(
            """
            SELECT
                i.group_id,
                i.ticker,
                t.name AS original_name,
                COALESCE(NULLIF(t.display_name, ''), t.name, i.ticker) AS name,
                COALESCE(t.currency, '') AS currency,
                COALESCE(t.category, '') AS category,
                t.added_date
            FROM interest_watchlist_items i
            LEFT JOIN tickers t ON t.ticker = i.ticker
            ORDER BY i.group_id, i.sort_order, i.ticker
            """
        ).fetchall()
        # 가격수집 대상(tickers)인데 어느 그룹에도 없는 종목 = "기타" (지수·환율은 기타에 두지 않는다 — 위 place_special_orphans)
        others = conn.execute(
            """
            SELECT
                t.ticker,
                t.name AS original_name,
                COALESCE(NULLIF(t.display_name, ''), t.name, t.ticker) AS name,
                COALESCE(t.currency, '') AS currency,
                COALESCE(t.category, '') AS category,
                t.added_date
            FROM tickers t
            WHERE t.ticker IS NOT NULL AND TRIM(t.ticker) <> ''
              AND LOWER(COALESCE(t.category, '')) NOT IN ('index', 'fx')
              AND UPPER(t.ticker) NOT IN (
                  SELECT UPPER(ticker) FROM interest_watchlist_items
              )
            ORDER BY t.category, t.ticker
            """
        ).fetchall()
        conn.commit()

    by_group: dict[int, list[dict]] = {}
    for row in items:
        by_group.setdefault(int(row["group_id"]), []).append(
            {
                "ticker": row["ticker"],
                "name": row["name"],
                "currency": row["currency"] or ticker_currency(row["ticker"]),
                "category": row["category"] or None,
                "asset_class": asset_types.get(row["ticker"]) or asset_class(row["ticker"], row["original_name"] or row["name"]),
                # 수집 종목으로 처음 등록한 날(관심목록 맨 끝 열, 2026-12-03 사용자 지시)
                "added_date": row["added_date"],
            }
        )
    fx_rank = {ticker: index for index, ticker in enumerate(FX_TICKERS)}
    for row in groups:
        # '환율' 그룹은 종목 순서를 옮길 수 없어 기본 순서 = 중요도(FX_TICKERS 순서, 2026-11-30 사용자 지시).
        # 목록에 없는 통화는 뒤에 원래 순서대로.
        if row["name"] == SPECIAL_GROUP_BY_CATEGORY["fx"] and int(row["id"]) in by_group:
            by_group[int(row["id"])].sort(key=lambda item: fx_rank.get(str(item["ticker"]).upper(), len(fx_rank)))
    result_groups = [
        {
            "id": int(row["id"]),
            "name": row["name"],
            **({"favorite": True} if is_favorite_group(row["name"]) else {}),
            "items": by_group.get(int(row["id"]), []),
        }
        for row in groups
    ]
    # "기타"는 항상 최하위에 강제 추가 (삭제·이름변경·이동 불가).
    result_groups.append(
        {
            "id": OTHERS_GROUP_ID,
            "name": OTHERS_GROUP_NAME,
            "fixed": True,
            "items": [
                {
                    "ticker": row["ticker"],
                    "name": row["name"],
                    "currency": row["currency"] or ticker_currency(row["ticker"]),
                    "category": row["category"] or None,
                    "asset_class": asset_types.get(row["ticker"]) or asset_class(row["ticker"], row["original_name"] or row["name"]),
                    "added_date": row["added_date"],
                }
                for row in others
            ],
        }
    )
    return {"groups": result_groups, "group_aliases": migration.get("aliases", {})}


def create_interest_group(payload: dict) -> dict:
    name = str(payload.get("name") or "").strip()
    if not name:
        raise ValueError("그룹명을 입력해야 합니다.")
    if len(name) > 40:
        raise ValueError("그룹명은 40자 이내로 입력해야 합니다.")
    with connect() as conn:
        duplicate = conn.execute(
            "SELECT 1 FROM interest_watchlist_groups WHERE name = ? COLLATE NOCASE",
            (name,),
        ).fetchone()
        if duplicate:
            raise ValueError("같은 이름의 그룹이 이미 있습니다.")
        next_order = conn.execute(
            "SELECT COALESCE(MAX(sort_order), 0) + 10 FROM interest_watchlist_groups"
        ).fetchone()[0]
        conn.execute(
            """
            INSERT INTO interest_watchlist_groups (name, sort_order, created_at)
            VALUES (?, ?, ?)
            """,
            (name, next_order, now_text()),
        )
        conn.commit()
    return load_interest_watchlists()


def rename_interest_group(payload: dict) -> dict:
    group_id = int(payload.get("group_id") or 0)
    name = str(payload.get("name") or "").strip()
    if group_id <= 0:
        raise ValueError("이름을 변경할 그룹이 올바르지 않습니다.")
    if not name:
        raise ValueError("그룹명을 입력해야 합니다.")
    if len(name) > 40:
        raise ValueError("그룹명은 40자 이내로 입력해야 합니다.")
    with connect() as conn:
        group = conn.execute(
            "SELECT name FROM interest_watchlist_groups WHERE id = ?",
            (group_id,),
        ).fetchone()
        if not group:
            raise ValueError("그룹을 찾지 못했습니다.")
        if is_favorite_group(group["name"]):
            raise ValueError(f"{FAVORITE_GROUP_NAME} 그룹은 이름을 바꿀 수 없습니다.")
        duplicate = conn.execute(
            """
            SELECT 1
            FROM interest_watchlist_groups
            WHERE name = ? COLLATE NOCASE AND id <> ?
            """,
            (name, group_id),
        ).fetchone()
        if duplicate:
            raise ValueError("같은 이름의 그룹이 이미 있습니다.")
        conn.execute(
            "UPDATE interest_watchlist_groups SET name = ? WHERE id = ?",
            (name, group_id),
        )
        conn.commit()
    return load_interest_watchlists()


def reorder_interest_groups(payload: dict) -> dict:
    raw_ids = payload.get("group_ids")
    if not isinstance(raw_ids, list):
        raise ValueError("그룹 순서가 올바르지 않습니다.")
    try:
        group_ids = [int(group_id) for group_id in raw_ids]
    except (TypeError, ValueError) as exc:
        raise ValueError("그룹 순서가 올바르지 않습니다.") from exc
    if not group_ids or len(group_ids) != len(set(group_ids)):
        raise ValueError("그룹 순서가 올바르지 않습니다.")
    with connect() as conn:
        existing_ids = {
            int(row["id"])
            for row in conn.execute("SELECT id FROM interest_watchlist_groups").fetchall()
        }
        if set(group_ids) != existing_ids:
            raise ValueError("전체 관심그룹 순서가 필요합니다.")
        for index, group_id in enumerate(group_ids, start=1):
            conn.execute(
                "UPDATE interest_watchlist_groups SET sort_order = ? WHERE id = ?",
                (index * 10, group_id),
            )
        conn.commit()
    return load_interest_watchlists()


def delete_interest_group(payload: dict) -> dict:
    group_id = int(payload.get("group_id") or 0)
    if group_id <= 0:
        raise ValueError("삭제할 그룹이 올바르지 않습니다.")
    with connect() as conn:
        group = conn.execute(
            "SELECT name FROM interest_watchlist_groups WHERE id = ?",
            (group_id,),
        ).fetchone()
        if not group:
            raise ValueError("그룹을 찾지 못했습니다.")
        if protected_group_required_category(group["name"]):
            raise ValueError("지수/환율 그룹은 삭제할 수 없습니다.")
        if is_favorite_group(group["name"]):
            raise ValueError(f"{FAVORITE_GROUP_NAME} 그룹은 삭제할 수 없습니다.")
        conn.execute("DELETE FROM interest_watchlist_items WHERE group_id = ?", (group_id,))
        conn.execute("DELETE FROM interest_watchlist_groups WHERE id = ?", (group_id,))
        conn.commit()
    return load_interest_watchlists()


def add_interest_item(payload: dict) -> dict:
    group_id = int(payload.get("group_id") or 0)
    ticker = str(payload.get("ticker") or "").strip().upper()
    if group_id <= 0 or not ticker:
        raise ValueError("그룹과 종목을 선택해야 합니다.")
    with connect() as conn:
        group = conn.execute(
            "SELECT name FROM interest_watchlist_groups WHERE id = ?",
            (group_id,),
        ).fetchone()
        if not group:
            raise ValueError("그룹을 찾지 못했습니다.")
        ticker_row = conn.execute(
            "SELECT ticker, COALESCE(category, '') AS category FROM tickers WHERE UPPER(ticker) = ?",
            (ticker,),
        ).fetchone()
        if not ticker_row:
            raise ValueError("가격수집 대상에 등록된 종목만 추가할 수 있습니다.")
        required_category = protected_group_required_category(group["name"])
        ticker_category = str(ticker_row["category"] or "").lower()
        if required_category and ticker_category != required_category:
            target_name = SPECIAL_GROUP_BY_CATEGORY[required_category]
            raise ValueError(f"{target_name} 그룹에는 해당 유형의 항목만 추가할 수 있습니다.")
        if conn.execute(
            "SELECT 1 FROM interest_watchlist_items WHERE group_id = ? AND ticker = ?",
            (group_id, ticker),
        ).fetchone():
            raise ValueError("이미 이 그룹에 포함된 종목입니다.")
        next_order = conn.execute(
            """
            SELECT COALESCE(MAX(sort_order), 0) + 10
            FROM interest_watchlist_items
            WHERE group_id = ?
            """,
            (group_id,),
        ).fetchone()[0]
        conn.execute(
            """
            INSERT INTO interest_watchlist_items (group_id, ticker, sort_order, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (group_id, ticker, next_order, now_text()),
        )
        conn.commit()
    return load_interest_watchlists()


def set_favorite_item(payload: dict) -> dict:
    """별 토글 — favorite=true면 찐관심에 넣고 false면 뺀다. 이미 그 상태면 그대로 둔다."""
    ticker = str(payload.get("ticker") or "").strip().upper()
    favorite = payload.get("favorite")
    if not ticker or not isinstance(favorite, bool):
        raise ValueError("종목과 즐겨찾기 상태가 필요합니다.")
    with connect() as conn:
        ticker_row = conn.execute(
            "SELECT ticker, COALESCE(category, '') AS category FROM tickers WHERE UPPER(ticker) = ?",
            (ticker,),
        ).fetchone()
        if favorite:
            if not ticker_row:
                raise ValueError("가격수집 대상에 등록된 종목만 추가할 수 있습니다.")
            if str(ticker_row["category"] or "").lower() in {"index", "fx"}:
                raise ValueError("지수/환율 항목은 즐겨찾기할 수 없습니다.")
            insert_interest_item_if_missing(conn, ensure_group_by_name(conn, FAVORITE_GROUP_NAME), ticker_row["ticker"])
        else:
            conn.execute(
                """
                DELETE FROM interest_watchlist_items
                WHERE UPPER(ticker) = ? AND group_id IN (
                    SELECT id FROM interest_watchlist_groups WHERE name = ? COLLATE NOCASE
                )
                """,
                (ticker, FAVORITE_GROUP_NAME),
            )
        conn.commit()
    return load_interest_watchlists()


def delete_interest_item(payload: dict) -> dict:
    group_id = int(payload.get("group_id") or 0)
    ticker = str(payload.get("ticker") or "").strip().upper()
    if group_id <= 0 or not ticker:
        raise ValueError("삭제할 종목이 올바르지 않습니다.")
    with connect() as conn:
        row = conn.execute(
            """
            SELECT
                g.name AS group_name,
                COALESCE(t.category, '') AS category
            FROM interest_watchlist_items i
            JOIN interest_watchlist_groups g ON g.id = i.group_id
            LEFT JOIN tickers t ON UPPER(t.ticker) = UPPER(i.ticker)
            WHERE i.group_id = ? AND UPPER(i.ticker) = ?
            """,
            (group_id, ticker),
        ).fetchone()
        if not row:
            raise ValueError("관심목록에서 종목을 찾지 못했습니다.")
        if protected_group_required_category(row["group_name"]) or str(row["category"] or "").lower() in {"index", "fx"}:
            raise ValueError("지수/환율 항목은 삭제할 수 없습니다.")
        cursor = conn.execute(
            "DELETE FROM interest_watchlist_items WHERE group_id = ? AND ticker = ?",
            (group_id, ticker),
        )
        if cursor.rowcount == 0:
            raise ValueError("관심목록에서 종목을 찾지 못했습니다.")
        conn.commit()
    return load_interest_watchlists()
