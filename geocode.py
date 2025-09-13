#!/usr/bin/env python3
"""
Geocode unique 'started_where' values from artists_started.json and cache to CSV.

Usage:
  python geocode_started_where.py \
      --input artists_started.json \
      --cache started_where_geocache.csv

Optional flags:
  --min-delay 1.0          # seconds between requests (politeness; default 1.0)
  --retry-missing          # re-attempt entries currently cached as lat/lon = None
  --user-agent "you@domain.com - artist origins mapper"
"""

import argparse
import csv
import os
import sys
import time
import json
import tempfile
from pathlib import Path

import pandas as pd
from geopy.geocoders import Nominatim
from geopy.extra.rate_limiter import RateLimiter


def atomic_write_csv(path: Path, rows, fieldnames):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(path.parent), prefix=path.name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fieldnames)
            w.writeheader()
            w.writerows(rows)
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.remove(tmp_path)
        except Exception:
            pass
        raise


def load_cache(cache_path: Path):
    if not cache_path.exists():
        return {}
    df = pd.read_csv(cache_path)
    cache = {}
    for _, r in df.iterrows():
        cache[str(r["place"])] = (
            None if pd.isna(r["lat"]) else float(r["lat"]),
            None if pd.isna(r["lon"]) else float(r["lon"]),
        )
    return cache


def dump_cache(cache_path: Path, cache: dict):
    rows = [{"place": k, "lat": v[0], "lon": v[1]} for k, v in sorted(cache.items())]
    atomic_write_csv(cache_path, rows, fieldnames=["place", "lat", "lon"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True, type=Path, help="artists_started.json")
    ap.add_argument("--cache", required=True, type=Path, help="CSV cache file")
    ap.add_argument("--min-delay", type=float, default=1.0, help="Seconds between requests")
    ap.add_argument("--retry-missing", action="store_true",
                    help="Retry entries with lat/lon missing in cache")
    ap.add_argument("--user-agent", type=str, default="artist-origins-mapper (set your email/site)",
                    help="Nominatim requires a descriptive User-Agent")
    args = ap.parse_args()

    # Load artist data
    if not args.input.exists():
        print(f"Input not found: {args.input}", file=sys.stderr)
        sys.exit(1)

    artists_df = pd.read_json(args.input)
    places = (
        artists_df["started_where"]
        .dropna()
        .map(lambda s: s.strip())
        .replace("", pd.NA)
        .dropna()
        .unique()
        .tolist()
    )

    # Load cache
    cache = load_cache(args.cache)

    # Determine which places to resolve
    to_resolve = []
    for p in places:
        if p not in cache:
            to_resolve.append(p)
        elif args.retry-missing and (cache[p][0] is None or cache[p][1] is None):
            to_resolve.append(p)

    if not to_resolve:
        print("✅ Nothing to geocode; cache already covers all places.")
        print(f"Cache entries: {len(cache)}")
        return

    print(f"Found {len(places)} unique places, resolving {len(to_resolve)} new/empty entries.")
    print("Using Nominatim; please be polite and cache results. See https://operations.osmfoundation.org/policies/nominatim/")

    # Geocoder with rate limiter
    geolocator = Nominatim(user_agent=args.user_agent)
    geocode = RateLimiter(geolocator.geocode, min_delay_seconds=args.min_delay)

    # Resolve
    resolved = 0
    start = time.time()
    for i, place in enumerate(to_resolve, 1):
        try:
            loc = geocode(place)
            if loc:
                cache[place] = (loc.latitude, loc.longitude)
            else:
                cache[place] = (None, None)
        except Exception:
            cache[place] = (None, None)

        resolved += 1
        # Write partial cache periodically
        if resolved % 10 == 0:
            dump_cache(args.cache, cache)
            elapsed = time.time() - start
            print(f"… {resolved}/{len(to_resolve)} resolved in {elapsed:.1f}s (checkpoint saved)")

    # Final save
    dump_cache(args.cache, cache)
    elapsed = time.time() - start
    print(f"✅ Done. Resolved {resolved} entries in {elapsed:.1f}s")
    print(f"Cache written: {args.cache}  (total entries: {len(cache)})")


if __name__ == "__main__":
    main()
