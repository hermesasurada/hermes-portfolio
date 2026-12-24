import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from portfolio_core.interest_watchlists import initial_group_name, watchlist_asset_types


class CountryMergeTests(unittest.TestCase):
    def test_asset_types_come_from_the_recorded_merge(self):
        """국가 그룹 병합(1회 실행, 완료) 기록에서 종목 유형을 읽는다 — ETF 표시가 개별주 그룹보다 우선."""
        record = {
            'original_groups': [{'id': 1, 'name': '미국 ETF'}, {'id': 2, 'name': '미국 개별주'}],
            'original_items': [{'ticker': 'DUP', 'group_id': 1}, {'ticker': 'MSFT', 'group_id': 2}, {'ticker': 'DUP', 'group_id': 2}],
            'asset_types': {'DUP': 'etf'},
        }
        self.assertEqual(watchlist_asset_types(record), {'MSFT': 'stock', 'DUP': 'etf'})

    def test_new_country_defaults_are_combined(self):
        self.assertEqual(initial_group_name('AAPL', 'Apple', 'us', 'USD'), '미국')
        self.assertEqual(initial_group_name('SPY', 'ETF', 'us', 'USD'), '미국')
        self.assertEqual(initial_group_name('005930.KS', '삼성전자', 'kr', 'KRW'), '한국')
        self.assertEqual(initial_group_name('1306.T', 'ETF', 'jp', 'JPY'), '일본')


if __name__ == '__main__':
    unittest.main()
