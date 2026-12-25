import datetime as dt
import gzip
import http.server
import json
import tempfile
import threading
import unittest
from pathlib import Path

import ingest


def event(i, repo, kind="WatchEvent", **payload):
    return json.dumps(
        {
            "id": str(i),
            "type": kind,
            "actor": {"id": 100 + i, "login": f"user{i}"},
            "repo": {"id": repo, "name": "o/r"},
            "payload": payload,
            "public": True,
            "created_at": "2026-12-24T11:59:00Z",
        },
        separators=(",", ":"),
    ).encode() + b"\n"


# Two gzip members back to back, as the source publishes them.
FIRST = gzip.compress(event(1, 7, action="started") + event(2, 8))
SECOND = gzip.compress(
    event(3, 7, "PullRequestEvent", action="opened", pull_request={"head": {"repo": {"id": 8}}})
    + event(4, 9, "PullRequestEvent", pull_request={"head": {"repo": {"id": 7}}})
)
WHOLE = FIRST + SECOND


class Source(http.server.BaseHTTPRequestHandler):
    files = {}

    def do_GET(self):
        sent = self.files.get(self.path)
        self.send_response(200 if sent is not None else 404)
        self.send_header("Content-Length", str(len(WHOLE) if sent is not None else 0))
        self.end_headers()
        self.wfile.write(sent or b"")

    def log_message(self, *args):
        pass


class IngestTest(unittest.TestCase):
    def setUp(self):
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Source)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.source = f"http://127.0.0.1:{self.server.server_port}"
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.out = Path(tmp.name)

    def run_hour(self, body, tracked=frozenset({b"7"})):
        Source.files = {"/h.json.gz": body}
        return ingest.ingest_hour("h", tracked, self.out, self.source)

    def test_keeps_only_events_whose_own_repo_is_tracked(self):
        stats = self.run_hour(WHOLE)
        self.assertEqual(
            gzip.decompress((self.out / "h.tsv.gz").read_bytes()).decode(),
            "1\tWatchEvent\tstarted\t101\tuser1\t7\t2026-12-24T11:59:00Z\n"
            "3\tPullRequestEvent\topened\t103\tuser3\t7\t2026-12-24T11:59:00Z\n",
        )
        self.assertEqual((stats["lines"], stats["kept"]), (4, 2))

    def test_a_cut_download_leaves_nothing_behind(self):
        for label, body in (
            ("inside a member", WHOLE[:-20]),
            ("exactly between two members", FIRST),
            ("nothing at all", b""),
        ):
            with self.subTest(label), self.assertRaises(ingest.Broken):
                self.run_hour(body)
            self.assertEqual(list(self.out.iterdir()), [], label)

    def test_an_hour_the_source_does_not_have(self):
        Source.files = {}
        with self.assertRaises(ingest.Missing):
            ingest.ingest_hour("h", frozenset({b"7"}), self.out, self.source)

    def test_a_format_change_is_an_error_not_an_empty_hour(self):
        with self.assertRaises(ingest.Broken):
            self.run_hour(WHOLE, frozenset({b"12345"}))
        self.assertEqual(list(self.out.iterdir()), [])

    def test_a_rerun_fetches_only_the_absent_hours(self):
        repos = self.out / "repos.txt"
        repos.write_text("7\n")
        hours = self.out / "hours"
        day = dt.datetime(2026, 12, 24)
        Source.files = {"/2026-12-24-0.json.gz": WHOLE}
        run = lambda: ingest.ingest(day, day + dt.timedelta(hours=2), repos, hours, 1, self.source)
        self.assertEqual(run(), (["2026-12-24-1"], []))
        first = (hours / "2026-12-24-0.tsv.gz").stat().st_mtime_ns
        Source.files = {"/2026-12-24-1.json.gz": WHOLE}
        self.assertEqual(run(), ([], []))
        self.assertEqual((hours / "2026-12-24-0.tsv.gz").stat().st_mtime_ns, first)


if __name__ == "__main__":
    unittest.main()
