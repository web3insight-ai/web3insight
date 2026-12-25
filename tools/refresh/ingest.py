#!/usr/bin/env python3
"""Stream OpenDigger's hourly GitHub event files, keep only the tracked repos' events.

Raw files (about 0.5 GB each) are filtered while they download and never touch
the disk. Each hour becomes one `<hour>.tsv.gz` that appears by rename only after
the whole file was read, so an hour is either complete or absent, and a rerun
picks up the absent ones.
"""

import argparse
import datetime as dt
import gzip
import http.client
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request
import zlib
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

SOURCE = "https://gharchive.open-digger.net"
FIRST_HOUR = dt.datetime(2026, 9, 6)  # the source has nothing older
PUBLISH_LAG = dt.timedelta(hours=2)
REPO_ID = b'"repo":{"id":'
ATTEMPTS = 4


class Missing(Exception):
    """The source has no file for this hour."""


class Broken(Exception):
    """The file could not be read to its end."""


class CountingReader(io.RawIOBase):
    def __init__(self, raw):
        self.raw = raw
        self.count = 0

    def readable(self):
        return True

    def readinto(self, buffer):
        n = self.raw.readinto(buffer) or 0
        self.count += n
        return n


def hour_name(hour):
    return f"{hour:%Y-%m-%d}-{hour.hour}"


def tracked_rows(lines, tracked, stats):
    for line in lines:
        stats["lines"] += 1
        # The top-level repo comes before the payload, so the first match is it.
        # Reading the id from the bytes skips parsing the 98% we throw away.
        start = line.find(REPO_ID)
        if start < 0:
            stats["no_repo"] += 1
            continue
        start += len(REPO_ID)
        if line[start : line.find(b",", start)] not in tracked:
            continue
        event = json.loads(line)
        stats["kept"] += 1
        yield "\t".join(
            (
                event["id"],
                event["type"],
                event["payload"].get("action") or "",
                str(event["actor"]["id"]),
                event["actor"]["login"],
                str(event["repo"]["id"]),
                event["created_at"],
            )
        )


def ingest_hour(name, tracked, out_dir, source=SOURCE):
    request = urllib.request.Request(
        f"{source}/{name}.json.gz", headers={"User-Agent": "hourly-archive-reader/1"}
    )
    target = out_dir / f"{name}.tsv.gz"
    partial = out_dir / f".{name}.{os.getpid()}.partial"
    stats = {"lines": 0, "kept": 0, "no_repo": 0}
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            expected = int(response.headers["content-length"])
            counter = CountingReader(response)
            raw = gzip.GzipFile(fileobj=io.BufferedReader(counter, 1 << 20))
            with gzip.open(partial, "wt", compresslevel=6, encoding="utf-8") as out:
                for row in tracked_rows(io.BufferedReader(raw, 1 << 20), tracked, stats):
                    out.write(row + "\n")
        # The files are many gzip members back to back: a download cut between two
        # members decompresses cleanly, only the byte count shows it.
        if counter.count != expected:
            raise Broken(f"{name}: got {counter.count} of {expected} bytes")
        if not stats["kept"]:
            raise Broken(f"{name}: none of {stats['lines']} events is on a tracked repo")
        os.replace(partial, target)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            raise Missing(name) from None
        raise Broken(f"{name}: HTTP {error.code}") from None
    except (OSError, EOFError, zlib.error, http.client.HTTPException, ValueError, KeyError) as error:
        raise Broken(f"{name}: {type(error).__name__}: {error}") from None
    finally:
        partial.unlink(missing_ok=True)
    return stats | {"bytes": expected}


_tracked = frozenset()


def _load(repos_file):
    global _tracked
    _tracked = frozenset(Path(repos_file).read_bytes().split())


def _work(name, out_dir, source):
    for attempt in range(1, ATTEMPTS + 1):
        try:
            return ingest_hour(name, _tracked, out_dir, source)
        except Broken:
            if attempt == ATTEMPTS:
                raise
            time.sleep(5 * attempt)


def ingest(since, until, repos_file, out_dir, workers, source=SOURCE):
    """Fill in the absent hours of [since, until), newest first. Returns (missing, broken)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    hours = []
    hour = max(since, FIRST_HOUR)
    while hour < until:
        if not (out_dir / f"{hour_name(hour)}.tsv.gz").exists():
            hours.append(hour_name(hour))
        hour += dt.timedelta(hours=1)
    missing, broken, done, size, began = [], [], 0, 0, time.time()
    with ProcessPoolExecutor(workers, initializer=_load, initargs=(repos_file,)) as pool:
        jobs = {pool.submit(_work, name, out_dir, source): name for name in reversed(hours)}
        for job in as_completed(jobs):
            try:
                stats = job.result()
            except Missing:
                missing.append(jobs[job])
                print(f"{jobs[job]} missing at the source", flush=True)
            except Broken as error:
                broken.append(jobs[job])
                print(f"BROKEN {error}", flush=True)
            else:
                done += 1
                size += stats["bytes"]
                rate = size / 1e6 / (time.time() - began)
                print(f"{jobs[job]} {json.dumps(stats)} [{done}/{len(hours)}, {rate:.0f} MB/s]", flush=True)
    return missing, broken


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repos", required=True, help="file with one tracked repo id per line")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--since", type=dt.datetime.fromisoformat, default=FIRST_HOUR, help="UTC")
    parser.add_argument("--until", type=dt.datetime.fromisoformat, help="UTC, exclusive")
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args()
    now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None, minute=0, second=0, microsecond=0)
    missing, broken = ingest(args.since, args.until or now - PUBLISH_LAG + dt.timedelta(hours=1), args.repos, args.out, args.workers)
    print(f"missing at the source: {sorted(missing)}; broken: {sorted(broken)}")
    sys.exit(1 if broken else 0)


if __name__ == "__main__":
    main()
