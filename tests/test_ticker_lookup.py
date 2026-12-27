"""한국 종목 조회(2026-11-09): 네이버 상세 API가 404·네트워크 오류를 내도 예외를 올리지 않고 KRX 상장목록으로 넘어간다."""
import json
import unittest
import urllib.error
from unittest import mock

from portfolio_core import ticker_lookup


class TickerRegionTests(unittest.TestCase):
    def test_asia_exchange_suffixes(self):
        """홍콩·대만·중국 접미사는 US가 아니라 각 지역(2026-11-29 사용자 지시)."""
        for ticker, region in (("0388.HK", "HK"), ("2330.TW", "TW"), ("6488.TWO", "TW"),
                               ("688981.SS", "CN"), ("300750.SZ", "CN"), ("7203.T", "JP"),
                               ("SAN.PA", "EU"), ("RR.L", "EU"), ("RACE.MI", "EU"), ("ITX.MC", "EU"),
                               ("VOLV-B.ST", "EU"), ("EQNR.OL", "EU"), ("UBSG.SW", "EU"), ("NVDA", "US")):
            self.assertEqual(ticker_lookup.ticker_region(ticker, "overseas"), region, ticker)
        self.assertEqual(ticker_lookup.ticker_region("005930.KS", "kr"), "KR")


class KoreanLookupFallbackTests(unittest.TestCase):
    def test_naver_http_error_returns_none(self):
        error = urllib.error.HTTPError("https://stock.naver.com/x", 404, "Not Found", {}, None)
        with mock.patch.object(ticker_lookup.urllib.request, "urlopen", side_effect=error):
            self.assertIsNone(ticker_lookup.lookup_korean_ticker("0183J0.KS"))

    def test_lookup_ticker_falls_back_to_krx_listing(self):
        krx = {"ticker": "0183J0.KS", "name": "TIGER 미국우주테크", "currency": "KRW", "category": "kr", "region": "KR"}
        with mock.patch.object(ticker_lookup.urllib.request, "urlopen", side_effect=OSError("down")), \
             mock.patch.object(ticker_lookup, "lookup_krx_listing", return_value=krx), \
             mock.patch.object(ticker_lookup, "connect") as connect:
            connect.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = None
            self.assertEqual(ticker_lookup.lookup_ticker("0183J0.KS")["name"], "TIGER 미국우주테크")


class NameSearchTests(unittest.TestCase):
    """회사명으로 찾기(2026-12-27 — 'AstraZeneca'·'Astra' 입력이 '찾지 못했습니다'로 끝났다)."""

    def response(self, payload):
        body = mock.MagicMock()
        body.__enter__.return_value.read.return_value = json.dumps(payload).encode("utf-8")
        return body

    def test_candidates_keep_stocks_and_etfs_only(self):
        payload = {"quotes": [
            {"symbol": "AZN", "longname": "AstraZeneca PLC", "exchDisp": "NYSE", "quoteType": "EQUITY"},
            {"symbol": "azn.l", "shortname": "ASTRAZENECA PLC ORD", "exchDisp": "London", "quoteType": "EQUITY"},
            {"symbol": "AZN", "longname": "중복", "quoteType": "EQUITY"},
            {"symbol": "AZNX", "longname": "어떤 펀드", "quoteType": "MUTUALFUND"},
            {"symbol": "AZNH", "shortname": "Hedged ETF", "exchange": "PCX", "quoteType": "ETF"},
            {"longname": "티커 없음", "quoteType": "EQUITY"}, "깨진 항목",
        ]}
        with mock.patch.object(ticker_lookup.urllib.request, "urlopen", return_value=self.response(payload)) as urlopen:
            found = ticker_lookup.search_ticker_candidates(" Astra Zeneca ")
        self.assertEqual(found, [
            {"ticker": "AZN", "name": "AstraZeneca PLC", "exchange": "NYSE", "type": "주식"},
            {"ticker": "AZN.L", "name": "ASTRAZENECA PLC ORD", "exchange": "London", "type": "주식"},
            {"ticker": "AZNH", "name": "Hedged ETF", "exchange": "PCX", "type": "ETF"},
        ])
        self.assertIn("q=Astra%20Zeneca", urlopen.call_args.args[0].full_url)

    def test_candidates_are_capped_and_failures_are_empty(self):
        many = {"quotes": [{"symbol": f"T{i}", "quoteType": "EQUITY"} for i in range(20)]}
        with mock.patch.object(ticker_lookup.urllib.request, "urlopen", return_value=self.response(many)):
            self.assertEqual(len(ticker_lookup.search_ticker_candidates("t")), ticker_lookup.SEARCH_LIMIT)
        with mock.patch.object(ticker_lookup.urllib.request, "urlopen", side_effect=OSError("down")):
            self.assertEqual(ticker_lookup.search_ticker_candidates("astra"), [])
        with mock.patch.object(ticker_lookup.urllib.request, "urlopen", return_value=self.response(["not", "a", "dict"])):
            self.assertEqual(ticker_lookup.search_ticker_candidates("astra"), [])
        with mock.patch.object(ticker_lookup.urllib.request, "urlopen") as urlopen:
            self.assertEqual(ticker_lookup.search_ticker_candidates("  "), [])
            urlopen.assert_not_called()

    def test_long_plain_words_are_not_asked_as_tickers(self):
        """여섯 글자가 넘는 영문은 회사명 — 야후에 종목으로 묻지 않고 바로 '찾지 못했습니다'(화면이 이름 검색으로 넘긴다)."""
        with mock.patch.object(ticker_lookup, "lookup_yahoo_ticker") as yahoo, \
             mock.patch.object(ticker_lookup, "connect") as connect:
            connect.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = None
            with self.assertRaises(ValueError):
                ticker_lookup.lookup_ticker("AstraZeneca")
            yahoo.assert_not_called()
            yahoo.return_value = {"ticker": "ASTRA", "name": "x", "currency": "USD", "category": "overseas", "region": "US"}
            self.assertEqual(ticker_lookup.lookup_ticker("astra")["ticker"], "ASTRA")   # 다섯 글자까지는 티커로 묻는다
            yahoo.assert_called_once_with("ASTRA")


if __name__ == "__main__":
    unittest.main()
