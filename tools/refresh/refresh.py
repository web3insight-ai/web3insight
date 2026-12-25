#!/usr/bin/env python3
"""Recompute the dashboard's weekly lists and star counts, write them to api.caches.

Reads the filtered hours that ingest.py keeps, asks GitHub for today's repo
numbers, and replaces the affected api.caches rows in one transaction. Meant to
run a few times a day: once a day's rows are written, later runs do nothing.
"""

import argparse
import csv
import datetime as dt
import fcntl
import gzip
import json
import os
import subprocess
import sys
import urllib.parse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import ingest

DAY = dt.timedelta(days=1)
# Until 2026-12-02 23:00 UTC the source carried about half of GitHub's events (every kind of event
# doubles in that hour's file), so weekly totals start with the first whole week after it.
FIRST_WEEK = "2026-12-07"
MAX_GAP_HOURS = 8  # of the 168 in the window; the source itself loses an hour now and then
LIST_SIZE = 200
WEEKS = 8
DEVELOPER_EVENTS = {"PullRequestEvent", "PushEvent"}
GITHUB_BATCH = 50  # 100 repos with issue counts run into GitHub's resource limit
MAX_GONE = 0.1  # deleted or private; 2 to 3% in December 2026


class NotYet(Exception):
    """The source has not published the whole day."""


class Refused(Exception):
    """The numbers look wrong; nothing was written."""


# --- the window -------------------------------------------------------------


def check_hours(have, day):
    """`have`: hour names on disk. Raises unless the 7 days ending with `day` are usable."""
    midnight = dt.datetime.combine(day + DAY, dt.time())
    after = [midnight + dt.timedelta(hours=h) for h in range(3)]
    # A later file proves the source moved past the day, so what is absent stays absent.
    if not any(ingest.hour_name(h) in have for h in after):
        raise NotYet(f"no file after {day} yet")
    window = [midnight - dt.timedelta(hours=h) for h in range(1, 169)]
    gaps = [ingest.hour_name(h) for h in window if ingest.hour_name(h) not in have]
    if len(gaps) > MAX_GAP_HOURS:
        raise Refused(f"{len(gaps)} of 168 hours are absent: {gaps[-1]} .. {gaps[0]}")
    return gaps


def read_events(hours_dir):
    for path in sorted(hours_dir.glob("*.tsv.gz")):
        file_day = path.name.rpartition("-")[0]
        oldest = (dt.date.fromisoformat(file_day) - 3 * DAY).isoformat()
        with gzip.open(path, "rt", encoding="utf-8") as rows:
            for row in rows:
                _, kind, _, actor, _, repo, created = row.rstrip("\n").split("\t")
                # Pushes reach the files up to three days late with their own date. About 4% of pull request
                # events (closed, labeled, assigned) carry the day the pull request was opened instead,
                # months back: anything older than three days counts on its file's day.
                yield kind, actor, int(repo), created[:10] if created[:10] >= oldest else file_day


def tally(events, ecos_of, day):
    """One pass over the events; every count is of distinct accounts."""
    first, last = (day - 6 * DAY).isoformat(), day.isoformat()
    monday = {}
    stars, devs, contributors, weeks = (defaultdict(set) for _ in range(4))
    for kind, actor, repo, date in events:
        if date > last or repo not in ecos_of:
            continue
        in_window = date >= first
        if kind == "WatchEvent":
            if in_window:
                stars[repo].add(actor)
            continue
        if kind in DEVELOPER_EVENTS:
            contributors[repo].add(actor)
            if in_window:
                devs[repo].add(actor)
        if date not in monday:
            d = dt.date.fromisoformat(date)
            monday[date] = (d - d.weekday() * DAY).isoformat()
        if monday[date] >= FIRST_WEEK:
            for eco in ecos_of[repo]:
                weeks[eco, monday[date]].add(actor)
    count = lambda sets: {key: len(actors) for key, actors in sets.items()}
    return count(stars), count(devs), count(contributors), count(weeks)


# --- GitHub -----------------------------------------------------------------

QUERY = """query($ids:[ID!]!){nodes(ids:$ids){... on Repository{
databaseId nameWithOwner stargazerCount forkCount isArchived description
issues(states:OPEN){totalCount} pullRequests(states:OPEN){totalCount}}}}"""


def gh_graphql(ids):
    body = json.dumps({"query": QUERY, "variables": {"ids": ids}})
    done = subprocess.run(["gh", "api", "graphql", "--input", "-"], input=body, capture_output=True, text=True, timeout=120)
    try:
        return json.loads(done.stdout)
    except ValueError:
        return {"errors": [{"type": "TRANSPORT", "message": done.stderr.strip()[:200]}]}


def fetch_repos(ids, ask=gh_graphql, attempts=4):
    """Repo facts by node id. A repo GitHub does not know is left out; any other error is retried, then raised."""
    for _ in range(attempts):
        answer = ask(ids)
        errors = [e for e in answer.get("errors", []) if e.get("type") != "NOT_FOUND"]
        if not errors and answer.get("data"):
            return [node for node in answer["data"]["nodes"] if node]
        if len(ids) > 1 and any(e.get("type") == "RESOURCE_LIMITS_EXCEEDED" for e in errors):
            half = len(ids) // 2
            return fetch_repos(ids[:half], ask) + fetch_repos(ids[half:], ask)
        ingest.time.sleep(20)
    raise Refused(f"GitHub kept failing: {errors[:1] or answer}")


def lookup(node_ids, ask=gh_graphql):
    batches = [node_ids[i : i + GITHUB_BATCH] for i in range(0, len(node_ids), GITHUB_BATCH)]
    with ThreadPoolExecutor(3) as pool:
        nodes = [n for batch in pool.map(lambda b: fetch_repos(b, ask), batches) for n in batch]
    return {
        n["databaseId"]: {
            "repo_name": n["nameWithOwner"],
            "star_count": n["stargazerCount"],
            "forks_count": n["forkCount"],
            # The REST field this replaces counts pull requests as issues too.
            "open_issues_count": n["issues"]["totalCount"] + n["pullRequests"]["totalCount"],
            "description": n["description"],
            "archived": n["isArchived"],
        }
        for n in nodes
    }


def github_facts(node_ids, ask=gh_graphql):
    facts = lookup(node_ids, ask)
    if len(facts) < len(node_ids) * (1 - MAX_GONE):
        raise Refused(f"GitHub knows only {len(facts)} of {len(node_ids)} repos")
    return facts


# --- the lists --------------------------------------------------------------


def candidates(repos, ecos, stars, devs):
    """Repos worth asking GitHub about: anything that could end up in a list."""
    wanted = set(stars) | set(sorted(devs, key=lambda r: (-devs[r], r))[: LIST_SIZE * 2])
    by_eco = defaultdict(list)
    for repo_id, repo in repos.items():
        # The stored star counts date from February 2026: a repo that had 10 then may be in a list now.
        if repo["stars"] >= 10:
            wanted.add(repo_id)
        for eco in repo["ecos"]:
            by_eco[eco].append(repo_id)
    for eco in ecos:
        wanted.update(sorted(by_eco[eco], key=lambda r: (-repos[r]["stars"], r))[: LIST_SIZE + 50])
    return wanted & repos.keys()


def unfilled(repos, ecos, facts, asked):
    """More repos to ask about, for every ecosystem that has fewer than a full list of live repos so far."""
    live, rest = defaultdict(int), defaultdict(list)
    for repo_id, repo in repos.items():
        for eco in repo["ecos"]:
            if repo_id in facts:
                live[eco] += not facts[repo_id]["archived"]
            elif repo_id not in asked:
                rest[eco].append(repo_id)
    more = set()
    for eco in ecos:
        short = LIST_SIZE - live[eco]
        if short > 0:
            more.update(sorted(rest[eco], key=lambda r: (-repos[r]["stars"], r))[: short + 50])
    return more


def lookup_all(repos, ecos, stars, devs, ask=gh_graphql):
    """Facts for every repo a list can hold. Archived and deleted repos leave a star list short,
    so the next repos of that ecosystem are asked for until the list is full or none is left."""
    node_ids = lambda wanted: [repos[r]["node_id"] for r in sorted(wanted)]
    asked = candidates(repos, ecos, stars, devs)
    facts = github_facts(node_ids(asked), ask)
    while more := unfilled(repos, ecos, facts, asked):
        facts |= lookup(node_ids(more), ask)
        asked |= more
    return {r: f for r, f in facts.items() if r in repos}


def build_rows(repos, ecos, facts, old_contributors, stars, devs, contributors, weeks):
    """[(cache_key, eco_name, cache_data)] in the shape rank.service and total.service write."""

    def ranked(counts, among, archived_too=False):
        rows = [r for r in counts if r in among and r in facts and (archived_too or not facts[r]["archived"])]
        return sorted(rows, key=lambda r: (-counts[r], r))[:LIST_SIZE]

    def entry(repo_id, *fields, **counts):
        return {"repo_id": repo_id, **{f: facts[repo_id][f] for f in ("repo_name", "star_count", "forks_count", "open_issues_count", *fields)}, **counts}

    now_stars = {r: f["star_count"] for r, f in facts.items()}
    members = defaultdict(set)
    for repo_id in facts:
        for eco in repos[repo_id]["ecos"]:
            members[eco].add(repo_id)
    latest = defaultdict(list)
    for eco, week in sorted(weeks, reverse=True):
        latest[eco].append({"date": f"{week}T00:00:00+00:00", "total": weeks[eco, week]})

    rows = [("repo_dev_rank_7d", "ALL", [entry(r, "description", dev_7_day=devs[r]) for r in ranked(devs, members["ALL"], archived_too=True)])]
    for eco in ecos:
        # An ecosystem without a new star gets an empty list, not last week's.
        rows.append(("repo_star_rank_7d", eco, [entry(r, "description", star_growth_7d=stars[r]) for r in ranked(stars, members[eco])]))
        rows.append(("repo_star_rank", eco, [entry(r, contributor_count=max(old_contributors.get(r, 0), contributors.get(r, 0))) for r in ranked(now_stars, members[eco])]))
        rows.append(("actor_week_total", eco, latest[eco][:WEEKS]))
    return [(key, eco, {"list": entries}) for key, eco, entries in rows]


def check_rows(rows):
    lists = {(key, eco): data["list"] for key, eco, data in rows}
    for key in ("repo_star_rank", "repo_star_rank_7d", "repo_dev_rank_7d"):
        if len(lists[key, "ALL"]) != LIST_SIZE:
            raise Refused(f"{key} has {len(lists[key, 'ALL'])} rows instead of {LIST_SIZE}")
    if not lists["actor_week_total", "ALL"]:
        raise Refused("no weekly totals")


# --- the database -----------------------------------------------------------


def pg_env(env_file, host):
    """PG* variables from the api's DATABASE_URL, so that psql gets no secret on its command line."""
    for line in Path(env_file).read_text().splitlines():
        name, _, value = line.partition("=")
        if name.strip() == "DATABASE_URL":
            url = urllib.parse.urlsplit(value.strip().strip("\"'"))
            return {
                "PGHOST": host or url.hostname,
                "PGPORT": str(url.port or 5432),
                "PGUSER": urllib.parse.unquote(url.username),
                "PGPASSWORD": urllib.parse.unquote(url.password or ""),
                "PGDATABASE": url.path.lstrip("/"),
                "PGCONNECT_TIMEOUT": "20",
            }
    raise SystemExit(f"no DATABASE_URL in {env_file}")


def psql(env, script):
    done = subprocess.run(
        ["psql", "-X", "-q", "-A", "-t", "-v", "ON_ERROR_STOP=1", "-f", "-"],
        input=script, env=os.environ | env, capture_output=True, text=True, timeout=1800,
    )
    if done.returncode:
        raise RuntimeError(f"psql: {done.stderr.strip()[:500]}")
    return done.stdout


def read_database(env, work):
    psql(env, f"""
set statement_timeout = '10min';
begin isolation level repeatable read read only;
\\copy (select repo_id, api->>'node_id', coalesce((api->>'stargazers_count')::int, 0), (select json_agg(k) from jsonb_object_keys(upstream_marks) k) from data.repos) to '{work}/repos.csv' csv
\\copy (select name from data.ecosystems where active order by score desc, name limit 300) to '{work}/top.csv' csv
\\copy (select distinct eco_name from api.caches where cache_key in ('repo_star_rank', 'actor_week_total')) to '{work}/cached.csv' csv
\\copy (select r->>'repo_id', max((r->>'contributor_count')::int) from api.caches, jsonb_array_elements(cache_data->'list') r where cache_key = 'repo_star_rank' group by 1) to '{work}/contributors.csv' csv
commit;
""")
    read = lambda name: csv.reader(open(work / name, encoding="utf-8", newline=""))
    ecos = {"ALL"} | {row[0] for name in ("top.csv", "cached.csv") for row in read(name)}
    repos = {
        int(repo_id): {"node_id": node_id, "stars": int(stars), "ecos": [e for e in json.loads(marks) if e in ecos]}
        for repo_id, node_id, stars, marks in read("repos.csv")
    }
    # A cached ecosystem that no repo carries any more keeps its rows: there is nothing to compute them from.
    ecos = sorted(ecos & {eco for repo in repos.values() for eco in repo["ecos"]})
    return repos, ecos, {int(r): int(c or 0) for r, c in read("contributors.csv")}


def remember(path, counts):
    """All-time contributor counts cannot be computed again (the events before 2026-09-06 are gone), so the
    highest count seen for a repo is kept on disk: a repo that leaves the lists and comes back keeps it."""
    if path.exists():
        for repo, count in json.loads(path.read_text()).items():
            counts[int(repo)] = max(counts.get(int(repo), 0), count)
    partial = path.with_suffix(".partial")
    partial.write_text(json.dumps(counts))
    os.replace(partial, path)
    return counts


def write_rows(env, rows, work, stamp):
    with open(work / "rows.csv", "w", encoding="utf-8", newline="") as out:
        csv.writer(out).writerows((key, eco, json.dumps(data, ensure_ascii=False)) for key, eco, data in rows)
    # One transaction: a run that dies here leaves every row as it was.
    psql(env, f"""
set statement_timeout = '10min';
begin;
create temp table fresh (cache_key text, eco_name text, cache_data jsonb) on commit drop;
\\copy fresh from '{work}/rows.csv' csv
insert into api.caches (cache_key, eco_name, cache_data, created_at)
  select cache_key, eco_name, cache_data, '{stamp}'::timestamptz from fresh
  on conflict (cache_key, eco_name) do update set cache_data = excluded.cache_data, created_at = excluded.created_at;
commit;
""")


# --- a run ------------------------------------------------------------------


def run(args):
    today = dt.datetime.now(dt.timezone.utc).date()
    day = args.day or today - DAY
    done_file = args.data / "written-day"
    written = done_file.read_text().strip() if done_file.exists() else ""
    if written >= day.isoformat() and not args.force:
        print(f"{day} is already written")
        return
    hours, work = args.data / "hours", args.data / "work"
    work.mkdir(parents=True, exist_ok=True)
    midnight = dt.datetime.combine(day + DAY, dt.time())
    env = pg_env(args.env_file, args.db_host)
    repos, ecos, old_contributors = read_database(env, work)
    old_contributors = remember(args.data / "contributors.json", old_contributors)
    (args.data / "repo_ids.txt").write_text("".join(f"{r}\n" for r in repos))

    # Every absent hour since the source began is asked for again, so a hole closes once the source has the file.
    _, broken = ingest.ingest(ingest.FIRST_HOUR, midnight + dt.timedelta(hours=3), args.data / "repo_ids.txt", hours, 3)
    if broken:
        raise Refused(f"files that would not download: {broken}")
    try:
        gaps = check_hours({p.name.removesuffix(".tsv.gz") for p in hours.glob("*.tsv.gz")}, day)
    except NotYet as reason:
        if written < (day - DAY).isoformat():
            raise  # a day behind already: worth an alert
        print(f"{reason}, trying again later")
        return
    counts = tally(read_events(hours), {r: repo["ecos"] for r, repo in repos.items()}, day)
    print(f"{day}: hours the source lacks: {gaps}", flush=True)
    rows = build_rows(repos, ecos, lookup_all(repos, ecos, *counts[:2]), old_contributors, *counts)
    check_rows(rows)
    if args.dry_run:
        (work / "rows.json").write_text(json.dumps(rows, ensure_ascii=False))
        print(f"dry run: {len(rows)} rows in {work}/rows.json")
        return
    write_rows(env, rows, work, dt.datetime.now(dt.timezone.utc).isoformat())
    done_file.write_text(day.isoformat())
    print(f"wrote {len(rows)} rows for the 7 days ending {day}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--env-file", required=True, help="holds the api's DATABASE_URL")
    parser.add_argument("--db-host", help="overrides the host in DATABASE_URL")
    parser.add_argument("--day", type=dt.date.fromisoformat, help="last day of the window, UTC; default yesterday")
    parser.add_argument("--force", action="store_true", help="write a day again")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    with open(args.data / "lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("another run is at work")
            return
        run(args)


if __name__ == "__main__":
    try:
        main()
    except (Refused, NotYet, RuntimeError, subprocess.TimeoutExpired) as error:
        sys.exit(f"{type(error).__name__}: {error}")
