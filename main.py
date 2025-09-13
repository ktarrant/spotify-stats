import time
import json
import csv
from typing import List, Dict, Optional

import keyring
import spotipy
from spotipy.oauth2 import SpotifyOAuth
from spotipy.exceptions import SpotifyException

# ---------- Config ----------
SERVICE = "spotify-api"
REDIRECT_URI = "http://127.0.0.1:8888/callback"   # must exactly match your app settings
SCOPE = "user-library-read"                       # read Liked Songs
TOKEN_CACHE = ".spotipy_cache_liked"              # per-project token cache file
# ----------------------------

def get_credentials_from_keychain(service: str) -> Dict[str, str]:
    cid = keyring.get_password(service, "client_id")
    csec = keyring.get_password(service, "client_secret")
    if not cid or not csec:
        raise RuntimeError(
            "Spotify credentials not found in keychain. "
            "Run setup_spotify_keychain.py first."
        )
    return {"client_id": cid, "client_secret": csec}

def make_spotify_client() -> spotipy.Spotify:
    creds = get_credentials_from_keychain(SERVICE)
    oauth = SpotifyOAuth(
        client_id=creds["client_id"],
        client_secret=creds["client_secret"],
        redirect_uri=REDIRECT_URI,
        scope=SCOPE,
        cache_path=TOKEN_CACHE,
        open_browser=True,
        requests_timeout=30,
    )
    return spotipy.Spotify(auth_manager=oauth)

def fetch_all_liked_songs(sp: spotipy.Spotify, limit: int = 50) -> List[Dict]:
    """
    Returns a list of dicts:
      - added_at (ISO string or None)
      - song_name
      - artist_name (comma-joined)
      - album_name
      - track_id
      - track_uri
      - album_id
    Handles pagination and basic rate limiting.
    """
    items: List[Dict] = []
    offset = 0

    while True:
        try:
            page = sp.current_user_saved_tracks(limit=limit, offset=offset)
        except SpotifyException as e:
            # Handle rate limits (HTTP 429) with Retry-After
            if e.http_status == 429:
                wait_s = int(e.headers.get("Retry-After", "5"))
                time.sleep(wait_s)
                continue
            raise

        for entry in page.get("items", []):
            track = entry.get("track") or {}
            artists = track.get("artists") or []
            items.append({
                "added_at": entry.get("added_at"),
                "song_name": track.get("name"),
                "artist_name": ", ".join(a.get("name") for a in artists if a.get("name")),
                "album_name": (track.get("album") or {}).get("name"),
                "track_id": track.get("id"),
                "track_uri": track.get("uri"),
                "album_id": (track.get("album") or {}).get("id"),
            })

        fetched = len(page.get("items", []))
        total = page.get("total", 0)
        offset += fetched
        if fetched == 0 or offset >= total:
            break

    return items

def to_csv(rows: List[Dict], path: str) -> None:
    if not rows:
        with open(path, "w", newline="", encoding="utf-8") as f:
            f.write("")  # empty file
        return
    fieldnames = ["added_at", "song_name", "artist_name", "album_name", "track_id", "track_uri", "album_id"]
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

def to_json(rows: List[Dict], path: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=2)

def main(csv_path: Optional[str] = "liked_songs.csv", json_path: Optional[str] = None):
    sp = make_spotify_client()
    rows = fetch_all_liked_songs(sp)
    print(f"Collected {len(rows)} liked songs.")

    if csv_path:
        to_csv(rows, csv_path)
        print(f"➡️  CSV written to {csv_path}")
    if json_path:
        to_json(rows, json_path)
        print(f"➡️  JSON written to {json_path}")

if __name__ == "__main__":
    # Change output names here if you like
    main(csv_path="liked_songs.csv", json_path="liked_songs.json")
