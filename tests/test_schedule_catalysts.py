"""일정표 촉매(2026-11-22): 판정이 끝난 촉매는 원래 기한에 다시 나오지 않는다(ANT 상장 11-19 → 기한 11-26 표시 사고).
증류 '공통' 묶음(거시·정책·FOMC)도 같은 규칙으로 싣는다."""
import unittest
from datetime import date
from unittest import mock

from portfolio_core import company_events, schedule

META = {"ANT": {"ticker": "ANT", "name": "Anthropic", "kind": "stock", "market_cap_currency": "USD", "market_cap": 1}}


def ev(title, when, **extra):
    return {"kind": "catalyst", "date": when, "date_precision": "day", "bucket": "upcoming",
            "attribution": "extracted", "title": title, **extra}


class ScheduleCatalystTests(unittest.TestCase):
    def rows(self, events):
        data = {"companies": {"ANT": {"events": events}}}
        with mock.patch.object(company_events, "_cache", return_value=data):
            return schedule._catalysts(META, date(2026, 11, 1), date(2026, 12, 31))

    def test_rows_carry_only_the_ticker(self):
        """종목 정보(이름·시총·로고)는 응답의 tickers에 한 번만 싣는다(2026-12-27) — 행에는 티커만."""
        rows = self.rows([ev("연산 계약 개시", "2026-11-30", importance="중")])
        self.assertEqual(rows, [{"date": "2026-11-30", "ticker": "ANT", "title": "연산 계약 개시", "importance": "중"}])

    def test_resolved_catalyst_is_excluded(self):
        rows = self.rows([
            ev("Anthropic 상장", "2026-11-26", bucket="resolved", status="충족"),
            ev("Microsoft–Anthropic 연산 계약 개시", "2026-11-30"),
        ])
        self.assertEqual([r["title"] for r in rows], ["Microsoft–Anthropic 연산 계약 개시"])

    def test_existing_filters_kept(self):
        rows = self.rows([
            ev("실적", "2026-11-20", attribution="portfolio_db"),
            ev("감사 제외", "2026-11-21", audit="calendar_unsupported"),
            ev("월 단위", "2026-11-01", date_precision="month"),
            ev("기한 경과 미판정", "2026-11-10", bucket="overdue_unresolved"),
        ])
        self.assertEqual([r["title"] for r in rows], ["기한 경과 미판정"])

    def test_general_events_use_same_rules(self):
        data = {"general": {"name": "공통", "events": [
            ev("11월 PMI", "2026-11-23", source={"cluster": "미국"}),
            {"kind": "macro", "date": "2026-12-09", "date_precision": "day", "bucket": "upcoming",
             "attribution": "fed_calendar", "title": "FOMC 성명 발표", "importance": "상"},
            {"kind": "macro", "date": "2026-12-18", "date_precision": "day", "bucket": "upcoming",
             "attribution": "boj_calendar", "title": "일본은행 금융정책결정회의 결과 발표",
             "source": {"scope": "macro", "origin": "일본은행 일정"}},
            ev("판정 끝", "2026-11-24", bucket="resolved", status="충족"),
            ev("미정", None, date_precision="unknown", bucket="undated"),
            ev("범위 밖", "2027-03-01"),
        ]}}
        with mock.patch.object(company_events, "_cache", return_value=data):
            rows = schedule._general_events(date(2026, 11, 1), date(2026, 12, 31))
        self.assertEqual(rows, [
            {"date": "2026-11-23", "title": "11월 PMI", "importance": None, "cluster": "미국"},
            {"date": "2026-12-09", "title": "FOMC 성명 발표", "importance": "상", "cluster": "연준"},
            {"date": "2026-12-18", "title": "일본은행 금융정책결정회의 결과 발표", "importance": None, "cluster": "일본은행"},
        ])

    def test_importance_passes_through_only_known_grades(self):
        """중요도 상·중·하(2026-12-13): 그대로 싣고, 없거나 모르는 값은 None(아직 매기지 않은 일정)."""
        rows = self.rows([
            ev("상 일정", "2026-11-20", importance="상"),
            ev("하 일정", "2026-11-21", importance="하"),
            ev("등급 없음", "2026-11-22"),
            ev("모르는 값", "2026-11-23", importance="high"),
        ])
        self.assertEqual([(r["title"], r["importance"]) for r in rows],
                         [("상 일정", "상"), ("하 일정", "하"), ("등급 없음", None), ("모르는 값", None)])


if __name__ == "__main__":
    unittest.main()
