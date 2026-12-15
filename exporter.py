#!/usr/bin/env python3
"""HQ exporter: aggregate watcher-bot items into one JSON and push to GitHub Pages repo.

Runs on matjp-sandbox via cron (every 10 min). Reads each bot's
data/items-YYYY-MM-DD.jsonl (today + yesterday), normalizes fields,
writes hq.json, and PUTs it to the GitHub Contents API only when changed.
Token comes from ~/hq-exporter/.env (GITHUB_TOKEN), never printed.
"""
import base64
import hashlib
import json
import os
import re
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

JST = timezone(timedelta(hours=9))
HOME = os.path.expanduser("~")
BASE = os.path.join(HOME, "hq-exporter")
REPO = "opoverwatch-jp/hq"
PATH_IN_REPO = "hq.json"
MAX_ITEMS = 30

STREAMS = [
    ("kaigai", "海外有事", "kaigai-bot"),
    ("jp-defense", "国内防衛産業", "jp-defense-bot"),
    ("cyber", "サイバー監視", "cyber-bot"),
    ("military", "ミリタリー", "military-bot"),
    ("jp-disaster", "日本防災", "jp-disaster-bot"),
    ("periphery", "周辺事態", "periphery-bot"),
    ("kokunai", "国内重大事件", "kokunai-bot"),
]


def load_env():
    env = {}
    p = os.path.join(BASE, ".env")
    if os.path.exists(p):
        for line in open(p, encoding="utf-8"):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


def parse_date(v):
    """Parse RSS pubDate / ISO date to JST isoformat, or ''."""
    if not v:
        return ""
    v = str(v).strip()
    try:
        d = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        try:
            d = parsedate_to_datetime(v)
        except (TypeError, ValueError):
            return ""
    if d.tzinfo is None:
        d = d.replace(tzinfo=JST)
    return d.astimezone(JST).isoformat()


def url_date(link):
    """Publication date embedded in a URL path, e.g.
    /pressrelease/detail/20101022_1.html or /news/2026/12/15/x.
    Returns JST isoformat or ''. Future dates are ignored (they are
    usually event dates, not publication dates)."""
    if not link:
        return ""
    m = (re.search(r"/(20\d{2})(\d{2})(\d{2})(?:[_\-./]|$)", link)
         or re.search(r"/(20\d{2})/(\d{2})/(\d{2})/", link)
         or re.search(r"[-_](20\d{2})(\d{2})(\d{2})[-_.]", link))
    if not m:
        return ""
    try:
        d = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                     tzinfo=JST)
    except ValueError:
        return ""
    if d > datetime.now(JST) + timedelta(days=1):
        return ""
    return d.isoformat()


def read_items(bot_dir, days=2):
    now = datetime.now(JST)
    items = []
    for d in range(days):
        day = (now - timedelta(days=d)).strftime("%Y-%m-%d")
        path = os.path.join(HOME, bot_dir, "data", f"items-{day}.jsonl")
        if not os.path.exists(path):
            continue
        for line in open(path, encoding="utf-8"):
            line = line.strip()
            if not line:
                continue
            try:
                it = json.loads(line)
            except ValueError:
                continue
            title = it.get("title_ja") or it.get("title") or ""
            if not title:
                continue
            # real publication date: feed date, else date embedded in URL
            # (page-watch items have no date field; without this, old
            # archive links re-surfaced by a bot look brand new)
            pub = parse_date(it.get("date", "")) or url_date(it.get("link", ""))
            # drop stale items whose real publication date is old
            # (e.g. company press-release feeds re-surfacing old releases)
            if pub and pub < (now - timedelta(days=30)).isoformat():
                continue
            dt = it.get("dt") or pub or it.get("found_at") or ""
            items.append({
                "title": title,
                "link": it.get("link", ""),
                "source": it.get("source", ""),
                "dt": dt,
                "cat": it.get("cat") or it.get("category") or "",
            })
    # newest first, dedupe by title
    items.sort(key=lambda x: x["dt"], reverse=True)
    seen = set()
    out = []
    for it in items:
        if it["title"] in seen:
            continue
        seen.add(it["title"])
        out.append(it)
        if len(out) >= MAX_ITEMS:
            break
    return out


def read_taiwan():
    path = os.path.join(HOME, "periphery-bot", "data", "taiwan.jsonl")
    rows = []
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass
    rows.sort(key=lambda r: r.get("date", ""))
    return rows[-14:]


def build():
    now = datetime.now(JST)
    streams = {}
    for key, label, bot_dir in STREAMS:
        items = read_items(bot_dir)
        if len(items) < 5:
            items = read_items(bot_dir, days=7)
        streams[key] = {
            "label": label,
            "updated_at": items[0]["dt"] if items else None,
            "items": items,
        }
    return {
        "generated_at": now.isoformat(),
        "streams": streams,
        "taiwan": read_taiwan(),
    }


def push(content_bytes, token):
    api = f"https://api.github.com/repos/{REPO}/contents/{PATH_IN_REPO}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "hq-exporter",
    }
    sha = None
    req = urllib.request.Request(api, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            sha = json.load(r).get("sha")
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
    body = {
        "message": "hq.json update " + datetime.now(JST).strftime("%Y-%m-%d %H:%M"),
        "content": base64.b64encode(content_bytes).decode(),
    }
    if sha:
        body["sha"] = sha
    req = urllib.request.Request(
        api, data=json.dumps(body).encode(), headers=headers, method="PUT")
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.status


def main():
    os.makedirs(BASE, exist_ok=True)
    data = build()
    # hash without generated_at so unchanged content does not push
    stable = json.dumps({k: v for k, v in data.items() if k != "generated_at"},
                        ensure_ascii=False, sort_keys=True)
    digest = hashlib.sha256(stable.encode()).hexdigest()
    hash_file = os.path.join(BASE, "last-hash.txt")
    last = ""
    if os.path.exists(hash_file):
        last = open(hash_file).read().strip()
    out_path = os.path.join(BASE, "hq.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    if digest == last and "--force" not in sys.argv:
        print("unchanged, skip push")
        return
    token = load_env().get("GITHUB_TOKEN", "")
    if not token:
        print("no GITHUB_TOKEN, wrote local hq.json only")
        return
    status = push(open(out_path, "rb").read(), token)
    with open(hash_file, "w") as f:
        f.write(digest)
    counts = {k: len(v["items"]) for k, v in data["streams"].items()}
    print(f"pushed status={status} counts={counts}")


if __name__ == "__main__":
    main()
