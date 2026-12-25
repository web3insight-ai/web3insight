#!/usr/bin/env python3
"""Compare the dashboard's weekly star list with GitHub's own record of the same stars.

For each given rank of the live list: the accounts that starred the repo according
to GitHub's event list for it, against the accounts in the filtered hours, over the
part of the list's 7 days that GitHub's 300 newest events reach back to.
"""

import argparse
import datetime as dt
import gzip
import json
import subprocess
import sys
import urllib.request
from pathlib import Path

LIST = "https://api.web3insight.ai/v1/repos/top/7d?eco_name=ALL"
# GitHub lists events in the order they arrive and pushes arrive days late, so only
# the kinds that arrive at once tell how far back the list reaches.
PROMPT = {"WatchEvent", "ForkEvent", "IssuesEvent", "IssueCommentEvent", "PullRequestReviewEvent"}
TOLERANCE = 0.1


def github_events(repo_id):
    events = []
    for page in (1, 2, 3):  # GitHub serves no more than 300
        done = subprocess.run(
            ["gh", "api", f"repositories/{repo_id}/events?per_page=100&page={page}"], capture_output=True, text=True, timeout=120
        )
        got = json.loads(done.stdout or "null")
        if not isinstance(got, list):
            sys.exit(f"GitHub gave no events for repo {repo_id}: {done.stderr.strip()[:200]}")
        if not got:
            break
        events += got
    return events


def our_stars(hours_dir, repo_ids):
    stars = {repo_id: [] for repo_id in repo_ids}
    for path in hours_dir.glob("*.tsv.gz"):
        with gzip.open(path, "rt", encoding="utf-8") as rows:
            for row in rows:
                _, kind, _, actor, _, repo, created = row.rstrip("\n").split("\t")
                if kind == "WatchEvent" and int(repo) in stars:
                    stars[int(repo)].append((created[:19] + "Z", actor))
    return stars


def compare(repo, events, ours, since, until):
    """(line, off): both sides counted from where GitHub's list starts, or from the window's start."""
    start = max(since, min((e["created_at"] for e in events if e["type"] in PROMPT), default=until))
    if start > until:
        # Nothing on either side: zero against zero would read as a perfect match.
        return f"{repo['repo_name']:<40} list {repo['star_growth_7d']:>5}  GitHub's list begins {start[5:16]}, after the 7 days: not compared", float("inf")
    theirs = {str(e["actor"]["id"]) for e in events if e["type"] == "WatchEvent" and start <= e["created_at"] <= until}
    mine = {actor for created, actor in ours if start <= created <= until}
    off = abs(len(mine) - len(theirs)) / max(len(theirs), 1)
    span = "all 7 days" if start == since else f"from {start[5:16]}"
    return f"{repo['repo_name']:<40} list {repo['star_growth_7d']:>5}  {span:<17} files {len(mine):>4}  github {len(theirs):>4}  {100 * off:.1f}% apart", off


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True, help="the directory refresh.py keeps its hours in")
    parser.add_argument("--day", type=dt.date.fromisoformat, help="last day of the list's window, UTC; default: the day refresh.py wrote")
    parser.add_argument("ranks", type=int, nargs="+", help="positions in the live list, from 1")
    args = parser.parse_args()
    day = args.day or dt.date.fromisoformat((args.data / "written-day").read_text().strip())
    since, until = f"{day - dt.timedelta(days=6)}T00:00:00Z", f"{day}T23:59:59Z"
    with urllib.request.urlopen(LIST, timeout=60) as response:
        ranked = json.load(response)["list"]
    picked = [ranked[rank - 1] for rank in args.ranks]
    ours = our_stars(args.data / "hours", [repo["repo_id"] for repo in picked])
    worst = 0
    for rank, repo in zip(args.ranks, picked):
        line, off = compare(repo, github_events(repo["repo_id"]), ours[repo["repo_id"]], since, until)
        print(f"#{rank:<4}{line}")
        worst = max(worst, off)
    sys.exit(1 if worst > TOLERANCE else 0)


if __name__ == "__main__":
    main()
