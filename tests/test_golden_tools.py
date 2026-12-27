"""전후 대조 도구(tests/golden) 자체의 안전장치(2026-12-27 검토 지적).

대조 도구가 "차이 없음"이라고 잘못 말하면 그 뒤의 확인이 전부 무의미해진다.
- 기준에만 있는 API 응답(없앤 경로, 중간에 끊긴 기록)을 실패로 치지 않았다.
- 화면 묶음이 중간에 죽으면 지난 실행의 스냅샷이 남아 그것과 대조할 수 있었다.
"""
import json
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

GOLDEN = Path(__file__).resolve().parent / "golden"


def write_api_record(folder: Path, responses: dict[str, str]) -> None:
    folder.mkdir(parents=True)
    index = {}
    for number, (url, body) in enumerate(responses.items()):
        key = f"k{number:03d}"
        index[key] = url
        (folder / f"{key}.json").write_text(body, encoding="utf-8")
    (folder / "_index.json").write_text(json.dumps(index), encoding="utf-8")


class DiffApiTests(unittest.TestCase):
    def run_diff(self, base: dict, new: dict | None, *allowed: str):
        with tempfile.TemporaryDirectory() as tmp:
            write_api_record(Path(tmp) / "base", base)
            if new is not None:
                write_api_record(Path(tmp) / "new", new)
            else:
                (Path(tmp) / "new").mkdir()
            done = subprocess.run([sys.executable, str(GOLDEN / "diff_api.py"), f"{tmp}/base", f"{tmp}/new", *allowed],
                                  capture_output=True, text=True)
        return done.returncode, done.stdout

    def test_same_records_pass(self):
        code, out = self.run_diff({"/api/a": "1", "/api/b": "2"}, {"/api/a": "1", "/api/b": "2"})
        self.assertEqual(code, 0, out)

    def test_response_missing_from_the_new_record_fails(self):
        code, out = self.run_diff({"/api/a": "1", "/api/b": "2"}, {"/api/a": "1"})
        self.assertEqual(code, 1, out)
        self.assertIn("only-in-base 1", out)
        self.assertIn("GONE /api/b", out)

    def test_missing_response_under_an_allowed_prefix_is_an_expected_change(self):
        code, out = self.run_diff({"/api/a": "1", "/api/b?x=1": "2"}, {"/api/a": "1"}, "/api/b")
        self.assertEqual(code, 0, out)
        self.assertIn("expected-change 1", out)
        self.assertIn("only-in-base 0", out)

    def test_record_without_an_index_fails(self):
        """기록이 중간에 끊기면 _index.json이 없다."""
        code, out = self.run_diff({"/api/a": "1"}, None)
        self.assertEqual(code, 1, out)
        self.assertIn("기록이 없습니다", out)


class ReplayServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        static = Path(self.tmp.name) / "static"
        static.mkdir()
        self.server = subprocess.Popen([sys.executable, str(GOLDEN / "replay_server.py"), str(static), str(self.port), self.tmp.name, "new"],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.server.wait)
        self.addCleanup(self.server.kill)
        for _ in range(50):
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.05)
        self.snaps = Path(self.tmp.name) / "snap_new"

    def post(self, path: str, body: bytes = b"{}"):
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=body, method="POST")
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status

    def names(self):
        return sorted(path.name for path in self.snaps.iterdir() if path.suffix == ".json")

    def test_starting_a_plan_removes_only_that_plans_earlier_snapshots(self):
        self.post("/__snap?name=L1__a&plan=lists-a")
        self.post("/__snap?name=L1__b&plan=lists-a")
        self.post("/__snap?name=__done_lists-a&plan=lists-a")
        self.post("/__snap?name=C1__x&plan=charts")
        self.assertEqual(self.names(), ["C1__x.json", "L1__a.json", "L1__b.json", "__done_lists-a.json"])
        # lists-a를 다시 시작하면 지난 기록과 완료 표시가 사라진다 — 이번 실행이 중간에 죽어도 지난 스냅샷과 대조되지 않는다
        self.post("/__start?plan=lists-a")
        self.assertEqual(self.names(), ["C1__x.json"])
        self.post("/__snap?name=L1__a&plan=lists-a")
        self.post("/__start?plan=lists-a")
        self.assertEqual(self.names(), ["C1__x.json"])

    def test_writes_to_the_application_stay_blocked(self):
        with self.assertRaises(urllib.error.HTTPError) as blocked:
            self.post("/api/transactions", b'{"ticker": "X"}')
        self.assertEqual(blocked.exception.code, 400)


if __name__ == "__main__":
    unittest.main()
