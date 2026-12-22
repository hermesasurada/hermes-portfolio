from __future__ import annotations

import fcntl
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .price_store import CATEGORIES, infer_category, update_collector_run


@contextmanager
def collector_lock(name: str):
    """Prevent overlapping cron runs for the same collector scope."""
    lock_path = Path(f"/tmp/hermes-portfolio-{name}.lock")
    with lock_path.open("w") as lock_file:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(f"Skipped: another {name} collector is still running")
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(lock_file, fcntl.LOCK_UN)


def parse_categories(values: list[str] | None) -> list[str]:
    if not values:
        return list(CATEGORIES)
    categories: list[str] = []
    for value in values:
        categories.extend(item.strip() for item in value.split(",") if item.strip())
    if "all" in categories:
        return list(CATEGORIES)
    unknown = sorted(set(categories) - set(CATEGORIES))
    if unknown:
        raise SystemExit(f"Unknown category: {', '.join(unknown)}")
    return sorted(set(categories), key=list(CATEGORIES).index)


PRICE_SCOPE_CATEGORIES = {
    "overseas": frozenset({"fx", "overseas", "index"}),
    "kr": frozenset({"kr"}),
    "crypto": frozenset({"crypto"}),
}

DAILY_PRICE_SCOPE_CATEGORIES = {
    "overseas": frozenset({"fx", "crypto", "overseas", "index"}),
    "kr": frozenset({"kr"}),
}


def run_scopes(categories: list[str], scope_categories: dict[str, frozenset[str]]) -> list[str]:
    """수집 카테고리 → 시장별 collector_runs 스코프 목록."""
    selected = set(categories)
    return [scope for scope, members in scope_categories.items() if selected & members]


def record_price_run(
    name: str,
    tickers: list[str],
    categories: list[str],
    scope_categories: dict[str, frozenset[str]],
    meta: dict,
) -> None:
    """가격 수집 결과를 단일 키(name)와 시장별 키(name:scope)에 남긴다. tickers는 저장한 종목.

    --ticker로 몇 종목만 돈 수동 실행에서는 부르지 않는다 — 배치 상태를 덮어 08:45 점검이 거짓 경보를 낸다
    (2026-12-01: 카테고리 없이 3종목을 받은 실행이 'price-daily:kr'을 0건으로 덮었다)."""
    update_collector_run(name, len(tickers), meta)
    scopes = run_scopes(categories, scope_categories)
    for scope in scopes:
        count = (
            len(tickers)
            if len(scopes) == 1
            else sum(1 for ticker in tickers if infer_category(ticker) in scope_categories[scope])
        )
        update_collector_run(f"{name}:{scope}", count, meta)


@contextmanager
def stage(name: str, errors: list[str]) -> Iterator[None]:
    """수집 단계 하나. 실패하면 한 줄 남기고 errors에 이름을 더한 뒤 다음 단계로 넘어간다."""
    try:
        yield
    except Exception as exc:
        errors.append(name)
        print(f"Stage failed: {name}: {type(exc).__name__}: {exc}")
