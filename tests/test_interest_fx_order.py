"""관심목록 '환율' 그룹 기본 순서 = 중요도(FX_TICKERS 순서, 2026-11-30 사용자 지시)."""
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from portfolio_core import db
from portfolio_core.constants import FX_TICKERS
from portfolio_core.interest_watchlists import load_interest_watchlists


class FxOrderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_path = db.DB_PATH
        db.DB_PATH = Path(self.tmp.name) / "test.db"
        with sqlite3.connect(db.DB_PATH) as conn:
            db.ensure_base_tables(conn)
            db.ensure_interest_watchlist_tables(conn)
            conn.execute("INSERT INTO interest_watchlist_settings (key, value) VALUES ('initial_seeded', '1')")
            conn.executemany("INSERT INTO interest_watchlist_groups (id, name, sort_order, created_at) VALUES (?, ?, ?, '')",
                             [(1, "주요 지수", 10), (2, "환율", 20), (3, "미국", 30)])
            # 실제 DB에 남아 있던 옛 순서(유로·엔·달러…) + 목록 밖 통화(XYZKRW)
            stored = ["EURKRW", "XYZKRW", "JPYKRW", "USDKRW", "TWDKRW", "CNYKRW", "GBPKRW"]
            conn.executemany("INSERT INTO interest_watchlist_items (group_id, ticker, sort_order, created_at) VALUES (2, ?, ?, '')",
                             [(t, (i + 1) * 10) for i, t in enumerate(stored)])
            # 다른 그룹은 저장 순서를 그대로 둔다
            conn.executemany("INSERT INTO interest_watchlist_items (group_id, ticker, sort_order, created_at) VALUES (3, ?, ?, '')",
                             [("TSLA", 10), ("AAPL", 20)])

    def tearDown(self):
        db.DB_PATH = self.old_path
        self.tmp.cleanup()

    def test_fx_group_follows_importance(self):
        groups = {g["name"]: [i["ticker"] for i in g["items"]] for g in load_interest_watchlists()["groups"]}
        self.assertEqual(groups["환율"], ["USDKRW", "JPYKRW", "EURKRW", "CNYKRW", "GBPKRW", "TWDKRW", "XYZKRW"])
        self.assertEqual(groups["미국"], ["TSLA", "AAPL"])

    def test_importance_head(self):
        self.assertEqual(FX_TICKERS[:4], ("USDKRW", "JPYKRW", "EURKRW", "CNYKRW"))


if __name__ == "__main__":
    unittest.main()
