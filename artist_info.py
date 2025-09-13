import json, time, csv, sys, os, tempfile, signal
from pathlib import Path
from typing import Dict, Optional, Tuple, List
import requests
import pandas as pd
from tqdm import tqdm
from collections import Counter

# ====== Inputs / Outputs ======
LIKED_JSON = Path("liked_songs.json")
OUT_CSV    = Path("artists_started.csv")
OUT_JSON   = Path("artists_started.json")

# Checkpoint config
CHECKPOINT_PATH = Path("artists_started.checkpoint.json")
CHECKPOINT_EVERY = 1  # write after every N processed artists (1 = safest, slower I/O)
# ==============================

# --- API endpoints & settings ---
MB_BASE = "https://musicbrainz.org/ws/2"
WD_SPARQL = "https://query.wikidata.org/sparql"
UA = {"User-Agent": "LikedSongsOrigin/1.0 (contact: you@example.com)"}  # add a real contact
MB_SLEEP = 1.1  # polite rate limit (>= 1 req/sec)

# ---------- Utilities ----------
def atomic_write_text(path: Path, text: str) -> None:
    """Write text atomically to prevent corrupt files on crash/interrupt."""
    tmp_fd, tmp_path = tempfile.mkstemp(dir=str(path.parent), prefix=path.name, text=True)
    try:
        with os.fdopen(tmp_fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp_path, path)  # atomic on POSIX
    except Exception:
        try:
            os.remove(tmp_path)
        except Exception:
            pass
        raise

def load_checkpoint() -> Dict[str, Dict]:
    if CHECKPOINT_PATH.exists():
        try:
            return json.loads(CHECKPOINT_PATH.read_text(encoding="utf-8"))
        except Exception:
            print("⚠️  Checkpoint exists but could not be read; starting fresh.", file=sys.stderr)
    return {}

def save_checkpoint(ckpt: Dict[str, Dict]) -> None:
    atomic_write_text(CHECKPOINT_PATH, json.dumps(ckpt, ensure_ascii=False, indent=2))

def unique_artists_from_liked(path: Path) -> List[Tuple[str, Optional[str]]]:
    """
    Returns list of (artist_name, spotify_artist_id).
    If you didn't save artist IDs in the liked export, spotify_artist_id will be None.
    """
    data = json.loads(path.read_text(encoding="utf-8"))
    seen = {}
    for row in data:
        names = [x.strip() for x in (row.get("artist_name") or "").split(",") if x.strip()]
        for name in names:
            key = (name, None)  # replace None with real ID if you exported it
            seen[key] = True
    return list(seen.keys())

def artist_key(name: str, sp_id: Optional[str]) -> str:
    """Stable key for checkpoint dict."""
    return f"{name}||{sp_id or ''}"

# --- MusicBrainz lookup by name ---
def mb_search_artist(name: str) -> Optional[Dict]:
    params = {"query": f'artist:"{name}"', "fmt": "json", "limit": 1}
    r = requests.get(f"{MB_BASE}/artist", params=params, headers=UA, timeout=25)
    r.raise_for_status()
    js = r.json()
    if js.get("artists"):
        return js["artists"][0]
    return None

def parse_mb_artist(a: Dict) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    typ = a.get("type")
    started_when = None
    started_where = None
    ls = a.get("life-span") or {}
    if ls.get("begin"):
        started_when = ls["begin"]
    ba = a.get("begin-area") or {}
    if ba.get("name"):
        started_where = ba["name"]
    if not started_where and a.get("area") and a["area"].get("name"):
        started_where = a["area"]["name"]
    return typ, started_when, started_where

# --- Wikidata fallback (inception + location of formation) ---
def wd_lookup_band(name: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    query = f"""
    SELECT ?item ?itemLabel ?typeLabel ?inception ?locLabel WHERE {{
      VALUES ?type {{ wd:Q215380 wd:Q5 }}  # musical group or human (solo artist)
      ?item wdt:P31 ?type .
      ?item rdfs:label "{name}"@en .
      OPTIONAL {{ ?item wdt:P571 ?inception . }}
      OPTIONAL {{ ?item wdt:P740 ?loc . ?loc rdfs:label ?locLabel FILTER(LANG(?locLabel)="en") }}
      SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}
    }}
    LIMIT 1
    """
    r = requests.get(WD_SPARQL, params={"query": query, "format": "json"}, timeout=25, headers=UA)
    r.raise_for_status()
    b = r.json()["results"]["bindings"]
    if not b:
        return None, None, None
    row = b[0]
    type_label = row.get("typeLabel", {}).get("value")
    started_when = row.get("inception", {}).get("value")
    started_where = row.get("locLabel", {}).get("value")
    return type_label, started_when, started_where

# Graceful Ctrl-C: ensure we save before exiting
_interrupt_flag = {"stop": False}
def _handle_sigint(signum, frame):
    _interrupt_flag["stop"] = True
    print("\n🛑 Interrupt received; finishing current artist and saving checkpoint...", flush=True)
signal.signal(signal.SIGINT, _handle_sigint)

def main():
    if not LIKED_JSON.exists():
        print(f"Missing {LIKED_JSON}. Run the liked-songs export first.", file=sys.stderr)
        sys.exit(1)

    artists = unique_artists_from_liked(LIKED_JSON)
    checkpoint = load_checkpoint()  # key -> result dict
    counts = Counter()

    # Count how many are already done to initialize tqdm nicely
    already_done = sum(1 for (name, sp_id) in artists if artist_key(name, sp_id) in checkpoint)

    with tqdm(total=len(artists), desc="Fetching artist origins", initial=already_done) as pbar:
        processed_since_save = 0

        for (name, sp_id) in artists:
            k = artist_key(name, sp_id)
            if k in checkpoint:
                # already processed; just advance the bar
                pbar.update(1)
                continue

            typ = started_when = started_where = source = None

            # 1) MusicBrainz
            mb = None
            try:
                mb = mb_search_artist(name)
                time.sleep(MB_SLEEP)  # rate limit
            except requests.HTTPError:
                pass

            if mb:
                typ, started_when, started_where = parse_mb_artist(mb)
                source = "musicbrainz"

            # 2) Wikidata fallback
            if not (started_when or started_where):
                try:
                    wtyp, wwhen, wwhere = wd_lookup_band(name)
                    if wtyp or wwhen or wwhere:
                        typ = typ or wtyp
                        started_when = started_when or wwhen
                        started_where = started_where or wwhere
                        source = "musicbrainz+wikidata" if mb else "wikidata"
                except requests.HTTPError:
                    pass

            result = {
                "artist_name": name,
                "spotify_artist_id": sp_id,
                "type": typ,
                "started_when": started_when,
                "started_where": started_where,
                "source": source or "unknown",
            }
            checkpoint[k] = result
            counts[result["source"]] += 1
            pbar.update(1)
            processed_since_save += 1

            # Save checkpoint periodically or if user hit Ctrl-C
            if processed_since_save >= CHECKPOINT_EVERY or _interrupt_flag["stop"]:
                save_checkpoint(checkpoint)
                processed_since_save = 0
                if _interrupt_flag["stop"]:
                    # write partial outputs for convenience, then exit
                    rows = list(checkpoint.values())
                    df = pd.DataFrame(rows).sort_values(["artist_name"])
                    df.to_csv(OUT_CSV, index=False)
                    atomic_write_text(OUT_JSON, df.to_json(orient="records", indent=2))
                    print(f"\n💾 Partial results saved to {OUT_CSV} and {OUT_JSON}")
                    sys.exit(0)

    # All done — write final artifacts
    save_checkpoint(checkpoint)
    rows = list(checkpoint.values())
    df = pd.DataFrame(rows).sort_values(["artist_name"])
    df.to_csv(OUT_CSV, index=False)
    atomic_write_text(OUT_JSON, df.to_json(orient="records", indent=2))

    print(f"\nWrote {len(df)} artists → {OUT_CSV} and {OUT_JSON}")
    # Quick summary
    print("Source summary:", counts)

if __name__ == "__main__":
    main()
