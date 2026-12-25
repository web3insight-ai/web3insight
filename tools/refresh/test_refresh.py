import datetime as dt
import gzip
import os
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import check_stars
import ingest
import refresh

DAY = dt.date(2026, 12, 24)  # a Thursday


def hours_until(last, count):
    return {ingest.hour_name(last - dt.timedelta(hours=h)) for h in range(count)}


class HoursTest(unittest.TestCase):
    FULL = hours_until(dt.datetime(2026, 12, 25, 0), 200)

    def test_a_day_counts_once_the_source_has_moved_past_it(self):
        self.assertEqual(refresh.check_hours(self.FULL, DAY), [])
        with self.assertRaises(refresh.NotYet):
            refresh.check_hours(self.FULL - {"2026-12-25-0"}, DAY)

    def test_an_hour_the_source_lost_is_reported_and_tolerated(self):
        self.assertEqual(refresh.check_hours(self.FULL - {"2026-12-23-16"}, DAY), ["2026-12-23-16"])

    def test_nine_absent_hours_are_too_many(self):
        nine = hours_until(dt.datetime(2026, 12, 20, 8), 9)
        with self.assertRaises(refresh.Refused):
            refresh.check_hours(self.FULL - nine, DAY)


class ReadTest(unittest.TestCase):
    def test_an_event_dated_long_before_its_file_counts_on_the_files_day(self):
        with tempfile.TemporaryDirectory() as folder:
            with gzip.open(Path(folder) / "2026-12-24-9.tsv.gz", "wt", encoding="utf-8") as out:
                out.write("1\tPushEvent\t\t7\tann\t5\t2026-12-21T23:10:00Z\n")  # a push, three days late
                out.write("2\tPullRequestEvent\tclosed\t8\tbob\t5\t2026-09-18T11:27:05Z\n")  # the pull request's own date
            self.assertEqual(
                list(refresh.read_events(Path(folder))),
                [("PushEvent", "7", 5, "2026-12-21"), ("PullRequestEvent", "8", 5, "2026-12-24")],
            )


class TallyTest(unittest.TestCase):
    def test_counts(self):
        events = [
            ("WatchEvent", "a", 1, "2026-12-17"),  # the day before the window
            ("WatchEvent", "a", 1, "2026-12-18"),  # its first day
            ("WatchEvent", "a", 1, "2026-12-20"),  # the same account again
            ("WatchEvent", "b", 1, "2026-12-24"),  # its last day
            ("WatchEvent", "c", 1, "2026-12-25"),  # the day after
            ("WatchEvent", "a", 9, "2026-12-20"),  # not a tracked repo
            ("PushEvent", "a", 1, "2026-12-17"),
            ("PushEvent", "a", 1, "2026-12-18"),
            ("PullRequestEvent", "a", 1, "2026-12-19"),
            ("PullRequestEvent", "b", 2, "2026-12-21"),
            ("IssueCommentEvent", "c", 2, "2026-12-21"),
            ("PushEvent", "z", 2, "2026-12-06"),  # in the week the source's coverage doubled
        ]
        stars, devs, contributors, weeks = refresh.tally(events, {1: ["ALL", "X"], 2: ["ALL"]}, DAY)
        self.assertEqual(stars, {1: 2})
        self.assertEqual(devs, {1: 1, 2: 1})
        self.assertEqual(contributors, {1: 1, 2: 2})
        self.assertEqual(
            weeks,
            {
                ("ALL", "2026-12-14"): 1,
                ("X", "2026-12-14"): 1,
                ("ALL", "2026-12-21"): 2,
            },
        )


def node(i, **over):
    return {
        "databaseId": i, "nameWithOwner": f"o/{i}", "stargazerCount": i, "forkCount": 1, "isArchived": False,
        "description": None, "issues": {"totalCount": 2}, "pullRequests": {"totalCount": 3},
    } | over


class GithubTest(unittest.TestCase):
    def test_a_batch_over_the_resource_limit_is_split_not_dropped(self):
        def ask(ids):
            if len(ids) > 3:
                return {"data": {"nodes": [None] * len(ids)}, "errors": [{"type": "RESOURCE_LIMITS_EXCEEDED"}]}
            return {"data": {"nodes": [node(i) for i in ids]}}

        self.assertEqual([n["databaseId"] for n in refresh.fetch_repos(list(range(1, 11)), ask)], list(range(1, 11)))

    def test_a_deleted_repo_is_left_out(self):
        answer = {"data": {"nodes": [node(1), None]}, "errors": [{"type": "NOT_FOUND"}]}
        self.assertEqual(len(refresh.fetch_repos([1, 2], lambda ids: answer)), 1)

    def test_an_outage_is_raised_not_taken_for_deleted_repos(self):
        with mock.patch.object(ingest.time, "sleep"), self.assertRaises(refresh.Refused):
            refresh.fetch_repos([1], lambda ids: {"errors": [{"type": "TRANSPORT"}]})
        gone = lambda ids: {"data": {"nodes": [None] * len(ids)}, "errors": [{"type": "NOT_FOUND"}]}
        with self.assertRaises(refresh.Refused):
            refresh.github_facts(list(range(100)), gone)


class FillTest(unittest.TestCase):
    def test_a_list_short_of_live_repos_is_filled_from_the_ecosystems_next_repos(self):
        # In each ecosystem the repos with the most stars are archived; the others have too few stars to be asked about at first.
        repos = {i: {"node_id": str(i), "stars": 500 if i <= 100 else 5, "ecos": ["ALL", "X"]} for i in range(1, 601)}
        repos.update({i: {"node_id": str(i), "stars": 500 if i <= 1150 else 5, "ecos": ["ALL", "Y"]} for i in range(1001, 1301)})
        repos.update({i: {"node_id": str(i), "stars": 9000, "ecos": ["ALL"]} for i in range(5001, 5201)})  # fills ALL
        archived = set(range(1, 101)) | set(range(1001, 1151))
        asked = []

        def ask(ids):
            asked.extend(int(i) for i in ids)
            return {"data": {"nodes": [node(int(i), isArchived=int(i) in archived) for i in ids]}}

        facts = refresh.lookup_all(repos, ["ALL", "X", "Y"], stars={}, devs={}, ask=ask)
        live = lambda low, high: [r for r in range(low, high) if r in facts and not facts[r]["archived"]]
        self.assertEqual(live(1, 601)[:200], list(range(101, 301)))  # X: a full list of its live repos
        self.assertEqual(live(1001, 1301), list(range(1151, 1301)))  # Y: every live repo it has
        self.assertEqual(len(asked), len(set(asked)))  # nobody is asked about twice
        self.assertEqual(max(i for i in asked if i <= 600), 350)  # and X is not asked about to its end


class RowsTest(unittest.TestCase):
    def test_only_repos_that_can_reach_a_list_are_looked_up(self):
        repos = {i: {"stars": 1000 - i, "ecos": ["ALL"]} for i in range(1, 251)}  # the top 250 of ALL
        repos.update({i: {"stars": 9, "ecos": ["ALL"]} for i in range(251, 301)})  # below them, under 10 stars
        repos[900] = {"stars": 0, "ecos": ["ALL", "X"]}  # the top of a small ecosystem
        repos[901] = {"stars": 0, "ecos": ["ALL"]}  # got a star this week
        repos[902] = {"stars": 0, "ecos": ["ALL"]}  # had developers this week
        repos[903] = {"stars": 10, "ecos": ["ALL"]}  # may have grown into a list since its stars were stored
        wanted = refresh.candidates(repos, ["ALL", "X"], stars={901: 1, 999: 5}, devs={902: 3})
        self.assertEqual(wanted, set(range(1, 251)) | {900, 901, 902, 903})

    def test_lists(self):
        repos = {i: {"node_id": str(i), "stars": i, "ecos": ["ALL"] + (["X"] if i == 1 else [])} for i in (1, 2, 3)}
        with mock.patch.object(refresh, "gh_graphql"):
            facts = refresh.github_facts(["1", "2", "3"], lambda ids: {"data": {"nodes": [node(1), node(2), node(3, isArchived=True)]}})
        rows = refresh.build_rows(
            repos, ["ALL", "X"], facts, {1: 50},
            stars={2: 7, 3: 9}, devs={1: 4, 3: 6}, contributors={1: 8, 2: 5}, weeks={("ALL", "2026-12-14"): 3, ("ALL", "2026-12-21"): 2},
        )
        lists = {(key, eco): data["list"] for key, eco, data in rows}
        self.assertEqual(
            lists["repo_star_rank_7d", "ALL"],
            [{"repo_id": 2, "repo_name": "o/2", "star_count": 2, "forks_count": 1, "open_issues_count": 5, "description": None, "star_growth_7d": 7}],
        )
        self.assertEqual(lists["repo_star_rank_7d", "X"], [])
        self.assertEqual([(r["repo_id"], r["dev_7_day"]) for r in lists["repo_dev_rank_7d", "ALL"]], [(3, 6), (1, 4)])
        self.assertEqual([(r["repo_id"], r["contributor_count"]) for r in lists["repo_star_rank", "ALL"]], [(2, 5), (1, 50)])
        self.assertEqual(
            lists["actor_week_total", "ALL"],
            [{"date": "2026-12-21T00:00:00+00:00", "total": 2}, {"date": "2026-12-14T00:00:00+00:00", "total": 3}],
        )


class StarCheckTest(unittest.TestCase):
    REPO = {"repo_name": "o/r", "star_growth_7d": 3}
    SINCE, UNTIL = "2026-12-18T00:00:00Z", "2026-12-24T23:59:59Z"

    def event(self, kind, actor, at):
        return {"type": kind, "actor": {"id": actor}, "created_at": at}

    def test_both_sides_are_counted_from_where_githubs_list_starts(self):
        events = [
            self.event("WatchEvent", 1, "2026-12-24T10:00:00Z"),
            self.event("WatchEvent", 2, "2026-12-23T10:00:00Z"),
            self.event("IssuesEvent", 9, "2026-12-22T00:00:00Z"),  # the oldest event that arrived at once
            self.event("PushEvent", 9, "2026-12-10T00:00:00Z"),  # arrived late: says nothing about the reach
        ]
        ours = [("2026-12-24T10:00:00Z", "1"), ("2026-12-23T10:00:00Z", "2"), ("2026-12-19T10:00:00Z", "3")]
        line, off = check_stars.compare(self.REPO, events, ours, self.SINCE, self.UNTIL)
        self.assertEqual(off, 0)
        self.assertIn("from 12-22T00:00", line)

    def test_a_star_the_files_lack_counts_against_them(self):
        events = [self.event("WatchEvent", n, "2026-12-20T00:00:00Z") for n in (1, 2, 3, 4)] + [self.event("ForkEvent", 9, "2026-12-01T00:00:00Z")]
        ours = [("2026-12-20T00:00:00Z", "1"), ("2026-12-20T00:00:00Z", "2"), ("2026-12-20T00:00:00Z", "3")]
        line, off = check_stars.compare(self.REPO, events, ours, self.SINCE, self.UNTIL)
        self.assertEqual(off, 0.25)
        self.assertIn("all 7 days", line)

    def test_a_list_that_begins_after_the_window_is_not_a_pass(self):
        events = [self.event("WatchEvent", 1, "2026-12-25T03:00:00Z"), self.event("IssuesEvent", 9, "2026-12-25T02:00:00Z")]
        line, off = check_stars.compare(self.REPO, events, [("2026-12-24T10:00:00Z", "1")], self.SINCE, self.UNTIL)
        self.assertGreater(off, check_stars.TOLERANCE)
        self.assertIn("not compared", line)


class RememberTest(unittest.TestCase):
    def test_a_count_outlives_the_repo_leaving_the_lists(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "contributors.json"
            self.assertEqual(refresh.remember(path, {1: 50, 2: 7}), {1: 50, 2: 7})
            self.assertEqual(refresh.remember(path, {2: 9, 3: 1}), {1: 50, 2: 9, 3: 1})
            self.assertEqual(refresh.remember(path, {2: 4}), {1: 50, 2: 9, 3: 1})


PG_BIN = next((p for p in ("/opt/homebrew/opt/postgresql@17/bin", os.path.dirname(shutil.which("initdb") or "")) if p and os.path.exists(f"{p}/initdb")), None)


@unittest.skipUnless(PG_BIN, "needs a local PostgreSQL")
class WriteTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix="w3i", dir="/tmp")  # a socket path has to be short
        subprocess.run([f"{PG_BIN}/initdb", "-D", f"{cls.dir}/d", "-U", "t", "--auth=trust", "-E", "UTF8", "--locale=C"], check=True, capture_output=True)
        subprocess.run([f"{PG_BIN}/pg_ctl", "-D", f"{cls.dir}/d", "-o", f"-k {cls.dir} -c listen_addresses=''", "-l", f"{cls.dir}/log", "-w", "start"], check=True, capture_output=True)
        cls.env = {"PGHOST": cls.dir, "PGUSER": "t", "PGDATABASE": "postgres", "PATH": f"{PG_BIN}:{os.environ['PATH']}"}

    @classmethod
    def tearDownClass(cls):
        subprocess.run([f"{PG_BIN}/pg_ctl", "-D", f"{cls.dir}/d", "-m", "immediate", "stop"], capture_output=True)
        shutil.rmtree(cls.dir)

    def setUp(self):
        self.work = Path(tempfile.mkdtemp(dir=self.dir))
        refresh.psql(self.env, """
drop schema if exists api cascade; create schema api;
create table api.caches (cache_key text not null, cache_data jsonb default '{}', eco_name text not null default 'ALL', created_at timestamptz not null, primary key (cache_key, eco_name));
insert into api.caches values ('k', '{"list": ["old"]}', 'A', '2026-02-07'), ('k', '{"list": ["old"]}', 'B', '2026-02-07'), ('other', '{"total": 1}', 'ALL', '2026-02-07');
""")

    def table(self):
        return refresh.psql(self.env, "set timezone='UTC'; select cache_key, eco_name, cache_data, created_at::date from api.caches order by 1, 2;").split()

    NEW = [("k", "A", {"list": ["né\"w, x\n"]}), ("k", "C", {"list": []})]

    def test_reading_keeps_ecosystems_that_still_have_a_repo(self):
        refresh.psql(self.env, """
drop schema if exists data cascade; create schema data;
create table data.repos (repo_id bigint primary key, api jsonb, upstream_marks jsonb);
create table data.ecosystems (name text, score int, active boolean);
insert into data.repos values (1, '{"node_id": "n1", "stargazers_count": 7}', '{"ALL": 1, "Top": 1}'), (2, '{"node_id": "n2"}', '{"ALL": 1, "Cached": 1, "Unlisted": 1}');
insert into data.ecosystems values ('Top', 5, true), ('Off', 9, false);
insert into api.caches values ('repo_star_rank', '{"list": [{"repo_id": 2, "contributor_count": "12"}]}', 'Cached', '2026-02-07'),
  ('repo_star_rank', '{"list": [{"repo_id": 9, "contributor_count": 3}]}', 'Emptied', '2025-07-03');
""")
        repos, ecos, contributors = refresh.read_database(self.env, self.work)
        self.assertEqual(ecos, ["ALL", "Cached", "Top"])  # not Emptied: no repo carries it; not Unlisted, not Off
        self.assertEqual(repos, {1: {"node_id": "n1", "stars": 7, "ecos": ["ALL", "Top"]}, 2: {"node_id": "n2", "stars": 0, "ecos": ["ALL", "Cached"]}})
        self.assertEqual(contributors, {2: 12, 9: 3})

    def test_writing_twice_leaves_one_set_of_rows(self):
        for _ in range(2):
            refresh.write_rows(self.env, self.NEW, self.work, "2026-12-25T04:00:00+00:00")
        self.assertEqual(
            refresh.psql(self.env, "select cache_key, eco_name, cache_data->'list'->>0 = E'né\"w, x\\n', created_at::date from api.caches order by 1, 2;").split(),
            ["k|A|t|2026-12-25", "k|B|f|2026-02-07", "k|C||2026-12-25", "other|ALL||2026-02-07"],
        )

    def test_one_bad_row_writes_none(self):
        before = self.table()
        with self.assertRaises(RuntimeError):
            refresh.write_rows(self.env, [*self.NEW, (None, "D", {})], self.work, "2026-12-25T04:00:00+00:00")
        self.assertEqual(self.table(), before)

    def test_a_run_killed_while_writing_writes_nothing(self):
        before = self.table()
        env = os.environ | self.env
        # Hold B so that the writer stops after it has already changed A.
        holder = subprocess.Popen(["psql", "-X", "-q"], stdin=subprocess.PIPE, env=env, text=True)
        holder.stdin.write("begin; update api.caches set created_at = now() where eco_name = 'B';\n")
        holder.stdin.flush()
        time.sleep(0.5)
        writer = subprocess.Popen(
            ["python3", "-c", "import refresh, sys, pathlib; refresh.write_rows({}, [('k','A',{'list':['new']}),('k','B',{'list':['new']})], pathlib.Path(sys.argv[1]), '2026-12-25T04:00:00+00:00')", str(self.work)],
            env=env, cwd=Path(refresh.__file__).parent, start_new_session=True,
        )
        waiting = "select count(*) from pg_stat_activity where wait_event_type = 'Lock';"
        for _ in range(50):
            if refresh.psql(self.env, waiting).strip() == "1":
                break
            time.sleep(0.1)
        else:
            self.fail("the writer never got to the locked row")
        os.killpg(writer.pid, signal.SIGKILL)
        writer.wait()
        holder.stdin.write("rollback;\n")
        holder.stdin.close()
        holder.wait()
        time.sleep(0.5)
        self.assertEqual(self.table(), before)


if __name__ == "__main__":
    unittest.main()
