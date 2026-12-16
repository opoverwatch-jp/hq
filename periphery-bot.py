#!/usr/bin/env python3
# periphery-bot: 周辺事態ウォッチ
#  中国・ロシアの日本周辺における軍事動向 (統合幕僚監部発表の報道経由)、
#  北朝鮮ミサイル、台湾周辺のPLA活動 (台湾国防部発表の数値) を監視する。
#  情報源は Google News RSS (防衛省サイトはBot遮断のため一次発表の報道で捕捉)。
#  poll: 収集 + 重要事案の即時アラート / digest: 朝夕ブリーフ (OP. OVERWATCH形式)
import difflib
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
SEEN_FILE = os.path.join(DATA, "seen.json")
TAIWAN_FILE = os.path.join(DATA, "taiwan.jsonl")
ALERTED_FILE = os.path.join(DATA, "alerted.json")
JST = timezone(timedelta(hours=9))
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"

_TRANSLATE_LIMIT = 50
_translate_count = 0
_translate_failures = 0

# (key, category, lang, query)
FEEDS = [
    ("js_china", "china", "ja", "統合幕僚監部 中国海軍艦艇の動向"),
    ("strait_cn", "china", "ja", "中国海軍 海峡 通過 防衛省"),
    ("russia", "russia", "ja", "ロシア軍 日本周辺 防衛省 艦艇 航空機"),
    ("airspace", "airspace", "ja", "領空侵犯 スクランブル 防衛省"),
    ("nk_missile", "nk", "ja", "北朝鮮 ミサイル 発射"),
    ("nk_mod", "nk", "ja", "北朝鮮 ミサイル 防衛省 発表 EEZ"),
    ("taiwan_news", "taiwan", "en", "Taiwan tracks Chinese naval ships military aircraft"),
    ("taiwan_news2", "taiwan", "en", '"Taiwan tracks" "Chinese ships"'),
    ("taiwan_news3", "taiwan", "en", '"Chinese ships tracked around Taiwan"'),
    ("taiwan_ex", "taiwan", "ja", "台湾 中国軍 演習 中間線"),
]

CAT_LABEL = {
    "china": "🇨🇳 中国の動向",
    "russia": "🇷🇺 ロシアの動向",
    "nk": "🇰🇵 北朝鮮",
    "taiwan": "🇹🇼 台湾周辺",
    "airspace": "✈️ 領空・空域",
}

LEVELS = [
    ("LOW", "低"), ("MODERATE", "中"), ("SUBSTANTIAL", "やや警戒"),
    ("ELEVATED", "警戒"), ("SEVERE", "重大"), ("CRITICAL", "危機的"),
]


def load_env():
    env = {}
    path = os.path.join(BASE, ".env")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    env[k.strip()] = v.strip()
    return env


def fetch(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode("utf-8", errors="replace")
    except Exception:
        out = subprocess.run(
            ["curl", "-sL", "--max-time", str(timeout), "-A", UA, url],
            capture_output=True, text=True,
        )
        if out.returncode == 0 and out.stdout:
            return out.stdout
        raise


def gn_url(query, lang):
    q = urllib.parse.quote(query)
    if lang == "ja":
        return f"https://news.google.com/rss/search?q={q}&hl=ja&gl=JP&ceid=JP:ja"
    return f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"


def strip_tags(s):
    s = re.sub(r"<[^>]+>", "", s or "")
    s = (s.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<")
          .replace("&gt;", ">").replace("&quot;", '"').replace("&#39;", "'"))
    return re.sub(r"\s+", " ", s).strip()


def _rss_tag(block, name):
    m = re.search("<" + name + ">(.*?)</" + name + ">", block, re.S)
    if not m:
        return ""
    v = m.group(1).strip()
    cdata_open = "<!" + "[CDATA["
    if v.startswith(cdata_open):
        v = v[len(cdata_open):-3]
    return strip_tags(v)


def parse_rss(xml_text):
    items = []
    for block in re.findall(r"<item>(.*?)</item>", xml_text, re.S):
        title = _rss_tag(block, "title")
        link = _rss_tag(block, "link")
        pub = _rss_tag(block, "pubDate")
        src = ""
        ms = re.search(r"<source[^>]*>(.*?)</source>", block, re.S)
        if ms:
            src = strip_tags(ms.group(1))
        if title and link:
            items.append({"title": title, "link": link, "pub": pub, "source": src})
    return items


def parse_pubdate(s):
    try:
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(JST)
    except Exception:
        return None


def translate_ja(text):
    global _translate_count, _translate_failures
    if _translate_count >= _TRANSLATE_LIMIT or not text:
        return ""
    try:
        url = "https://api.mymemory.translated.net/get?q=" + urllib.parse.quote(text[:450]) + "&langpair=en|ja&de=jw3@muse.ai"
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=8) as r:
            d = json.loads(r.read().decode("utf-8", errors="replace"))
        _translate_count += 1
        if d.get("quotaFinished"):
            _translate_failures += 1
            return ""
        t = d.get("responseData", {}).get("translatedText", "")
        if not t or "MYMEMORY WARNING" in t:
            _translate_failures += 1
            return ""
        return t if t.upper() != text.upper() else ""
    except Exception:
        _translate_failures += 1
        return ""


def load_seen():
    if os.path.exists(SEEN_FILE):
        with open(SEEN_FILE, encoding="utf-8") as f:
            return json.load(f)
    return {"seeded": False, "keys": []}


def save_seen(seen):
    os.makedirs(DATA, exist_ok=True)
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(seen, f, ensure_ascii=False, indent=1)


def post_discord(webhook, content):
    for i in range(0, len(content), 1900):
        chunk = content[i:i + 1900]
        req = urllib.request.Request(
            webhook,
            data=json.dumps({"content": chunk}).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": UA},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=20) as r:
            r.read()
        time.sleep(1)


def norm_key(title):
    t = re.sub(r"[\s　・:：|｜\-―—「」『』（）()【】\[\]]", "", title.lower())
    return t[:60]


# fix4: taiwan ships-only headlines record aircraft=0; extraction runs on
# every fetched headline (seen or not) so a headline first seen before a
# regex fix is still recorded on a later poll (backfill within 21 days).
TAIWAN_SHIPS_RE = re.compile(
    r"(\d+)\s+Chinese\s+(?:naval\s+|navy\s+)?(?:ships|vessels)\b", re.I)
TAIWAN_SHIPS_BARE_RE = re.compile(
    r"(\d+)\s+(?:naval\s+|navy\s+)?(?:ships|vessels)\b", re.I)
TAIWAN_AIRCRAFT_RE = re.compile(
    r"(\d+)\s+(?:Chinese\s+)?(?:military\s+|PLA\s+)?aircraft\b", re.I)
TAIWAN_DRONE_RE = re.compile(r"(\d+)\s+(?:Chinese\s+)?(?:PLA\s+)?drones?\b", re.I)


def extract_taiwan_numbers(title):
    t = title or ""
    low = t.lower()
    # Daily MND-report context only; avoids unrelated ship/aircraft news.
    if "taiwan" not in low:
        return None
    if not ("track" in low or "around taiwan" in low or "detected" in low):
        return None
    ships = TAIWAN_SHIPS_RE.search(t)
    aircraft_m = TAIWAN_AIRCRAFT_RE.search(t)
    drone_m = TAIWAN_DRONE_RE.search(t)
    aircraft = None
    if aircraft_m or drone_m:
        aircraft = (int(aircraft_m.group(1)) if aircraft_m else 0) + \
            (int(drone_m.group(1)) if drone_m else 0)
    if ships and aircraft is not None:
        return {"vessels": int(ships.group(1)), "aircraft": aircraft}
    if ships:
        # Ships-only headline (e.g. "Taiwan tracks 8 Chinese ships",
        # "9 Chinese ships tracked around Taiwan", "..., no military
        # aircraft"): MND detected no aircraft that day.
        return {"vessels": int(ships.group(1)), "aircraft": 0}
    if aircraft is not None:
        # Aircraft-first headline with bare ship count:
        # "Taiwan tracks 23 Chinese military aircraft and 10 ships"
        bare = TAIWAN_SHIPS_BARE_RE.search(t, aircraft_m.end() if aircraft_m else 0)
        if bare:
            return {"aircraft": aircraft, "vessels": int(bare.group(1))}
    return None


def load_taiwan():
    rows = []
    if os.path.exists(TAIWAN_FILE):
        with open(TAIWAN_FILE, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    rows.append(json.loads(line))
    return rows


def save_taiwan_numbers(date_iso, nums):
    rows = load_taiwan()
    for r in rows:
        if r["date"] == date_iso:
            if r.get("aircraft", 0) == 0 and nums.get("aircraft", 0) > 0:
                r.update(nums)
                break
            return False
    else:
        rows.append({"date": date_iso, **nums})
    rows = sorted(rows, key=lambda r: r["date"])[-90:]
    os.makedirs(DATA, exist_ok=True)
    with open(TAIWAN_FILE, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return True


def alert_kind(item):
    t = item["title"]
    cat = item["cat"]
    if cat == "nk" and "ミサイル" in t and "発射" in t:
        return "🚨 北朝鮮ミサイル"
    if cat == "airspace" and "領空侵犯" in t:
        return "🚨 領空侵犯"
    if cat == "taiwan" and any(k in t for k in ("封鎖", "上陸", "侵攻")):
        return "🚨 台湾有事関連"
    if cat in ("china", "russia") and "空母" in t and any(k in t for k in ("海峡", "通過", "日本周辺")):
        return "🚨 空母の動向"
    return None


def load_alerted():
    try:
        with open(ALERTED_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_alerted(alerted):
    os.makedirs(DATA, exist_ok=True)
    with open(ALERTED_FILE, "w", encoding="utf-8") as f:
        json.dump(alerted, f, ensure_ascii=False, indent=1)


def alert_suppressed(alerted, kind, now, hours=6):
    """Same-topic alert suppression: follow-ups within `hours` of the last
    alert of the same kind are not posted (they still go to the digest)."""
    last = alerted.get(kind)
    if not last:
        return False
    try:
        last_dt = datetime.fromisoformat(last)
    except ValueError:
        return False
    return (now - last_dt) < timedelta(hours=hours)


def prune_old_items(days=90):
    """Delete items-YYYY-MM-DD.jsonl files older than `days` days.
    seen.json entries carry no timestamps, so only files are pruned.
    Other data files (e.g. taiwan.jsonl, alerted.json) are never touched."""
    try:
        cutoff = (datetime.now(JST) - timedelta(days=days)).strftime("%Y-%m-%d")
        for name in os.listdir(DATA):
            m = re.match(r"items-(\d{4}-\d{2}-\d{2})\.jsonl$", name)
            if m and m.group(1) < cutoff:
                try:
                    os.remove(os.path.join(DATA, name))
                except OSError:
                    pass
    except Exception:
        pass


def poll():
    prune_old_items()
    env = load_env()
    webhook = env.get("DISCORD_WEBHOOK_URL", "")
    seen = load_seen()
    known = set(seen["keys"])
    now = datetime.now(JST)
    today = now.strftime("%Y-%m-%d")
    new_items = []
    taiwan_today = None

    for key, cat, lang, query in FEEDS:
        try:
            items = parse_rss(fetch(gn_url(query, lang)))
        except Exception as e:
            print(f"{key}: fetch error {e}")
            continue
        if cat == "taiwan" and lang == "en":
            for it in items:
                nums = extract_taiwan_numbers(it["title"])
                if not nums:
                    continue
                dt = parse_pubdate(it["pub"])
                if not dt or not (now - timedelta(days=21) <= dt <= now + timedelta(days=1)):
                    continue
                d = dt.strftime("%Y-%m-%d")
                if save_taiwan_numbers(d, nums) and d >= (now - timedelta(days=1)).strftime("%Y-%m-%d"):
                    taiwan_today = {"date": d, **nums}
        got = 0
        for it in items[:25]:
            it["cat"] = cat
            it["feed"] = key
            dt = parse_pubdate(it["pub"])
            it["dt"] = dt.isoformat() if dt else ""
            k = norm_key(it["title"])
            if k in known:
                continue
            known.add(k)
            got += 1
            if cat == "taiwan" and lang == "en":
                ja = translate_ja(it["title"])
                if ja:
                    it["title_ja"] = ja
            new_items.append(it)
        print(f"{key}: {got} new")

    if new_items:
        os.makedirs(DATA, exist_ok=True)
        with open(os.path.join(DATA, f"items-{today}.jsonl"), "a", encoding="utf-8") as f:
            for it in new_items:
                f.write(json.dumps(it, ensure_ascii=False) + "\n")

    posted = 0
    if seen["seeded"] and webhook:
        alerted = load_alerted()
        for it in new_items:
            kind = alert_kind(it)
            if kind:
                dt = parse_pubdate(it["pub"])
                fresh = dt and (now - dt) < timedelta(hours=6)
                if fresh and not alert_suppressed(alerted, kind, now):
                    title = it.get("title_ja") or it["title"]
                    post_discord(webhook, f"{kind}\n**{title}**\n{it['link']}")
                    alerted[kind] = now.isoformat()
                    posted += 1
        save_alerted(alerted)
        if taiwan_today and taiwan_today["aircraft"] >= 30:
            post_discord(webhook,
                         f"🚨 **台湾周辺 PLA活動の急増**（{taiwan_today['date']}）\n"
                         f"航空機 {taiwan_today['aircraft']}機・艦艇 {taiwan_today['vessels']}隻（台湾国防部発表）")
            posted += 1

    if not seen["seeded"]:
        seen["seeded"] = True
        print("seeded (first run, no posts)")
    seen["keys"] = sorted(known)[-4000:]
    save_seen(seen)
    if _translate_failures > 0:
        print(f"[translate] failures={_translate_failures} (quota or network)")
    print(f"poll done: {len(new_items)} new items, posted={posted}")


# ---------- digest ----------

def load_items(days=1):
    now = datetime.now(JST)
    items = []
    for d in range(days):
        day = (now - timedelta(days=d)).strftime("%Y-%m-%d")
        path = os.path.join(DATA, f"items-{day}.jsonl")
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        items.append(json.loads(line))
    return items


def cluster(items):
    groups = []
    for it in items:
        t = norm_key(it.get("title_ja") or it["title"])
        placed = False
        for g in groups:
            if difflib.SequenceMatcher(None, t, g["norm"]).ratio() >= 0.78:
                g["count"] += 1
                placed = True
                break
        if not placed:
            groups.append({"norm": t, "item": it, "count": 1})
    return groups


def _fresh(it, hours=36):
    dt = parse_pubdate(it.get("pub", ""))
    if not dt:
        return False
    return (datetime.now(JST) - dt) < timedelta(hours=hours)


def threat_level(items, tw_rows):
    titles = " ".join(it["title"] for it in items)
    lv = 1  # MODERATE
    if any(_fresh(it) and any(k in it["title"] for k in ("EEZ内", "領海内", "上空を通過", "領空侵犯")) for it in items):
        lv = 5
    elif any(it["cat"] == "nk" and "発射" in it["title"] and _fresh(it) for it in items):
        lv = 4
    elif (tw_rows and tw_rows[-1]["aircraft"] >= 40) or "共同飛行" in titles or "爆撃機" in titles:
        lv = 3
    elif items or (tw_rows and tw_rows[-1]["aircraft"] >= 15):
        lv = 2
    return LEVELS[min(lv, 5)]


def digest(post=False):
    env = load_env()
    webhook = env.get("DISCORD_WEBHOOK_URL", "")
    now = datetime.now(JST)
    items = load_items(days=1)
    tw = load_taiwan()
    lv_en, lv_ja = threat_level(items, tw)
    kind = "モーニング" if now.hour < 12 else "イブニング"
    date_s = now.strftime("%Y-%m-%d")

    by_cat = {}
    for it in items:
        by_cat.setdefault(it["cat"], []).append(it)

    shown = 0
    sections = []
    for cat in ("china", "russia", "nk", "taiwan", "airspace"):
        lst = by_cat.get(cat, [])
        if not lst:
            continue
        groups = cluster(lst)[:10]
        lines = [f"### {CAT_LABEL[cat]}"]
        for g in groups:
            it = g["item"]
            title = it.get("title_ja") or it["title"]
            suffix = f"（類似{g['count']}件）" if g["count"] > 1 else ""
            lines.append(f"- {title}{suffix}\n  {it['link']}")
            shown += 1
        sections.append("\n".join(lines))

    tw_line = "台湾：本日の数値なし"
    if tw:
        last = tw[-1]
        week = tw[-7:]
        mx = max(r["aircraft"] for r in week)
        tw_line = (f"台湾周辺PLA活動（{last['date']}発表）：航空機 {last['aircraft']}機・艦艇 {last['vessels']}隻"
                   f"（直近7日最大：航空機 {mx}機）")

    points = []
    if any(it["cat"] == "nk" and "発射" in it["title"] for it in items):
        points.append("北朝鮮ミサイル発射あり")
    if any("領空侵犯" in it["title"] for it in items):
        points.append("領空侵犯事案あり")
    if by_cat.get("china"):
        points.append(f"中国関連 {len(by_cat['china'])}件")
    if tw:
        points.append(f"台湾 航空機{tw[-1]['aircraft']}機/艦艇{tw[-1]['vessels']}隻")
    if not points:
        points.append("特記事項なし")

    total = len(items)
    out = [f"# 📋 {kind}・インテリジェンス・ブリーフ｜周辺事態 {date_s}（{total}件）",
           f"**OP. OVERWATCH ／ 脅威レベル： {lv_en}（{lv_ja}）**",
           "📌 要点：" + "／".join(points),
           f"📊 {tw_line}",
           ""]
    out += sections if sections else ["本日収集分はありません。"]
    out += ["", f"※ 精査済み：収集{total}件 → 掲載{shown}件"]
    text = "\n".join(out)
    print(text)
    if post and webhook:
        post_discord(webhook, text)
        print("posted to discord")


def show():
    for key, cat, lang, query in FEEDS:
        try:
            items = parse_rss(fetch(gn_url(query, lang)))
            print(f"== {key} ({cat}): {len(items)} items")
            for it in items[:3]:
                print(f"   - {it['title'][:80]}")
                if cat == "taiwan" and lang == "en":
                    print(f"     numbers: {extract_taiwan_numbers(it['title'])}")
        except Exception as e:
            print(f"== {key}: ERROR {e}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "poll"
    if cmd == "poll":
        poll()
    elif cmd == "digest":
        digest(post="--post" in sys.argv)
    elif cmd == "show":
        show()
    else:
        print(f"unknown command: {cmd}")
        sys.exit(1)
