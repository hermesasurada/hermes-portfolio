"""지수·환율은 가상 '기타'에 들어가지 않는다(2026-12-02 사용자 지시 — 11-30 KOSDAQ이 기타에 떨어졌다)."""
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from portfolio_core import db
from portfolio_core.interest_watchlists import load_interest_watchlists


class SpecialOrphanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_path = db.DB_PATH
        db.DB_PATH = Path(self.tmp.name) / "test.db"
        with sqlite3.connect(db.DB_PATH) as conn:
            db.ensure_base_tables(conn)
            db.ensure_interest_watchlist_tables(conn)
            conn.execute("INSERT INTO interest_watchlist_settings (key, value) VALUES ('initial_seeded', '1')")
            conn.executemany("INSERT INTO interest_watchlist_groups (id, name, sort_order, created_at) VALUES (?, ?, ?, '')",
                             [(1, "주요 지수", 10), (3, "미국", 30)])
            conn.execute("INSERT INTO interest_watchlist_items (group_id, ticker, sort_order, created_at) VALUES (1, 'SP500', 10, '')")
            conn.executemany("INSERT OR REPLACE INTO tickers (ticker, name, category) VALUES (?, ?, ?)",
                             [("SP500", "S&P 500", "index"), ("KOSDAQ", "KOSDAQ", "index"),
                              ("USDKRW", "달러", "fx"), ("ZZZ", "새 종목", "overseas")])

    def tearDown(self):
        db.DB_PATH = self.old_path
        self.tmp.cleanup()

    def test_orphan_index_and_fx_go_to_their_groups_not_others(self):
        groups = {g["name"]: [i["ticker"] for i in g["items"]] for g in load_interest_watchlists()["groups"]}
        self.assertEqual(groups["주요 지수"], ["SP500", "KOSDAQ"])
        self.assertEqual(groups["환율"], ["USDKRW"])            # 그룹이 없으면 만든다
        self.assertEqual(groups["기타"], ["ZZZ"])               # 일반 종목만 기타에 남는다
        # 다시 읽어도 중복 배정 없음
        again = {g["name"]: [i["ticker"] for i in g["items"]] for g in load_interest_watchlists()["groups"]}
        self.assertEqual(again["주요 지수"], ["SP500", "KOSDAQ"])


if __name__ == "__main__":
    unittest.main()
