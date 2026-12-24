"""Collect recent YouTube videos per topic and compute view growth. Writes data/trends.json."""
import json
import os
import urllib.parse
from datetime import datetime, timezone

# Edit this list to change your niches (English, for a foreign audience)
TOPICS = ["AI tools", "life hacks", "space facts", "money tips"]
PATH = "data/trends.json"


def search(topic):
    import yt_dlp
    # sp=EgQIAxAB  ->  uploaded this week, videos only
    url = ("https://www.youtube.com/results?search_query="
           + urllib.parse.quote_plus(topic) + "&sp=EgQIAxAB&hl=en&gl=US")
    opts = {"quiet": True, "extract_flat": True, "playlistend": 25, "skip_download": True}
    with yt_dlp.YoutubeDL(opts) as y:
        return y.extract_info(url, download=False).get("entries", [])


def update(old, found, now):
    """old: {id: video}, found: [(topic, entry)] -> new {id: video}."""
    out = dict(old)
    for topic, e in found:
        vid, views = e.get("id"), e.get("view_count")
        if not vid or views is None:
            continue
        prev = old.get(vid)
        item = {
            "id": vid, "topic": topic, "title": e.get("title") or "",
            "channel": e.get("channel") or e.get("uploader") or "",
            "views": views, "seen": now, "first_seen": prev["first_seen"] if prev else now,
            "vph": None, "accel": None,
        }
        if prev:
            hours = (now - prev["seen"]) / 3600
            if hours < 0.25:  # too soon to measure: keep the older reading
                continue
            item["vph"] = round(max(views - prev["views"], 0) / hours)
            if prev.get("vph") is not None:
                item["accel"] = item["vph"] - prev["vph"]
        out[vid] = item
    return {k: v for k, v in out.items() if now - v["seen"] < 3 * 86400}


def main():
    now = int(datetime.now(timezone.utc).timestamp())
    try:
        with open(PATH, encoding="utf-8") as f:
            old = {v["id"]: v for v in json.load(f)["videos"]}
    except (OSError, ValueError, KeyError):
        old = {}
    found = []
    for topic in TOPICS:
        try:
            found += [(topic, e) for e in search(topic)]
        except Exception as ex:
            print("Search failed:", topic, ex)
    if not found:
        raise SystemExit("No results (YouTube may be blocking this runner)")
    videos = update(old, found, now)
    os.makedirs("data", exist_ok=True)
    with open(PATH, "w", encoding="utf-8") as f:
        json.dump({"updated": now, "videos": list(videos.values())}, f, ensure_ascii=False)
    print("Saved", len(videos), "videos")


if __name__ == "__main__":
    main()
