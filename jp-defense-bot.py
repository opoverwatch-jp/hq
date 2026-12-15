#!/usr/bin/env python3
"""
kaigai-watch-bot: overseas incident watcher (world edition)

Collects new items from public feeds/APIs, dedupes them, appends them to a
daily JSONL log, builds a grouped markdown digest, and (when a Discord
webhook URL is configured) posts high-priority items immediately and can
post the digest.

Categories: quake / disaster / defense / incident (terror & major crime) / cyber

Stdlib only. Run:
  python3 bot.py poll            # one collection pass
  python3 bot.py digest          # build today's digest markdown
  python3 bot.py digest --post   # build and post digest to Discord

Config (env):
  DISCORD_WEBHOOK_URL  Discord webhook for alerts/digest (optional)
  WATCHBOT_HOME        data dir (default: ./data next to this script)
"""
import difflib
import json
import os
import re
import sys
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta

JST = timezone(timedelta(hours=9))
BASE = os.environ.get(
    "WATCHBOT_HOME",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"),
)
import subprocess

UA_BOT = {"User-Agent": "kaigai-watch-bot/1.0 (+personal research)"}
UA_BROWSER = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
              "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
              "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
              "Accept-Language": "en-US,en;q=0.9,ja;q=0.8"}
UA = UA_BROWSER  # used for Discord posts

# ---------------------------------------------------------------- sources
RSS_SOURCES = [
    # name, category, url — from Mat's NetNewsWire OPML (2026-11-23)
    # 官報は旧サイト閉鎖・新サイト(kanpo.go.jp)にフィードなし → v1では対象外
    ("防衛省", "gov", "https://www.mod.go.jp/rss/index.xml"),
    ("防衛装備庁", "gov", "https://www.mod.go.jp/atla/rss.xml"),
    ("e-Gov調達", "proc", "https://www.e-gov.go.jp/rss/index.xml"),
    ("JAXA", "rd", "https://www.jaxa.jp/rss/press_j.rdf"),
    # 防衛研究所(NIDS)のRSSは廃止(404)のためGoogleニュースで代替
    ("GN:防衛研究所", "rd", "https://news.google.com/rss/search?q=%E9%98%B2%E8%A1%9B%E7%A0%94%E7%A9%B6%E6%89%80&hl=ja&gl=JP&ceid=JP:ja"),
    ("日本無線", "corp", "https://www.jrc.co.jp/news/rss.xml"),
    ("三菱重工", "corp", "https://www.mhi.com/jp/rss/mhi_news.xml"),
    # 防衛省・装備庁がBot対策で取れない場合の補完（報道ベース）
    ("GN:防衛省・自衛隊", "gov", "https://news.google.com/rss/search?q=%E9%98%B2%E8%A1%9B%E7%9C%81+OR+%E8%87%AA%E8%A1%9B%E9%9A%8A+OR+%E9%98%B2%E8%A1%9B%E8%A3%85%E5%82%99%E5%BA%81&hl=ja&gl=JP&ceid=JP:ja"),
    # 新着一覧がJS描画でRSSもない企業の補完（報道・リリース配信ベース）
    ("GN:三菱電機", "corp", "https://news.google.com/rss/search?q=%E4%B8%89%E8%8F%B1%E9%9B%BB%E6%A9%9F+%E3%83%8B%E3%83%A5%E3%83%BC%E3%82%B9%E3%83%AA%E3%83%AA%E3%83%BC%E3%82%B9&hl=ja&gl=JP&ceid=JP:ja"),
    ("GN:NEC", "corp", "https://news.google.com/rss/search?q=NEC+%E3%83%97%E3%83%AC%E3%82%B9%E3%83%AA%E3%83%AA%E3%83%BC%E3%82%B9&hl=ja&gl=JP&ceid=JP:ja"),
    ("GN:SUBARU", "corp", "https://news.google.com/rss/search?q=SUBARU+%E3%83%97%E3%83%AC%E3%82%B9%E3%83%AA%E3%83%AA%E3%83%BC%E3%82%B9&hl=ja&gl=JP&ceid=JP:ja"),
    ("GN:新明和工業", "corp", "https://news.google.com/rss/search?q=%E6%96%B0%E6%98%8E%E5%92%8C%E5%B7%A5%E6%A5%AD&hl=ja&gl=JP&ceid=JP:ja"),
    ("GN:富士通", "corp", "https://news.google.com/rss/search?q=%E5%AF%8C%E5%A3%AB%E9%80%9A+%E3%83%97%E3%83%AC%E3%82%B9%E3%83%AA%E3%83%AA%E3%83%BC%E3%82%B9&hl=ja&gl=JP&ceid=JP:ja"),
    ("GA:高速滑空弾/研究", "alert", "https://www.google.com/alerts/feeds/04594658918976859615/12957396165309274270"),
    ("GA:高速滑空弾/能力向上", "alert", "https://www.google.com/alerts/feeds/04594658918976859615/7654062422745080113"),
    ("GA:式/装備/防衛", "alert", "https://www.google.com/alerts/feeds/04594658918976859615/17720280980492930349"),
    ("GA:短SAM/能力向上", "alert", "https://www.google.com/alerts/feeds/04594658918976859615/17720280980492929836"),
    ("GA:中SAM/能力向上", "alert", "https://www.google.com/alerts/feeds/04594658918976859615/12957396165309275460"),
    ("GA:防衛装備庁/NEC", "alert", "https://www.google.com/alerts/feeds/04594658918976859615/5971586891493401808"),
    ("GA:防衛装備庁/試作", "alert", "https://www.google.com/alerts/feeds/04594658918976859615/14391188699552650085"),
    ("GA:防衛装備庁/新明和工業", "alert", "https://www.google.com/alerts/feeds/04594658918976859615/5971586891493404611"),
    ("GA:防衛装備庁/日本アビオニクス", "alert", "https://www.google.com/alerts/feeds/04594658918976859615/3618646342607838758"),
    ("GA:防衛装備庁/日本無線", "alert", "https://www.google.com/alerts/feeds/04594658918976859615/11733348509099707283"),
]

# Page-watch sources: companies whose official RSS is discontinued.
# Poll the news index page and treat newly appearing article links as items.
# First run seeds silently (marks everything seen, emits nothing).
PAGE_SOURCES = [
    # name, category, index page, article-href pattern
    # (NEC/SUBARU/新明和/三菱電機の新着一覧はJS描画で静的取得できないため
    #  Googleニュース検索フィードで代替する — RSS_SOURCES側を参照)
    ("川崎重工", "corp", "https://www.khi.co.jp/pressrelease/", r"/pressrelease/detail/"),
    ("IHI", "corp", "https://www.ihi.co.jp/all_news/", r"/all_news/20\d{2}/"),
    ("日本アビオニクス", "corp", "https://www.avio.co.jp/news/", r"/news/"),
    ("日立製作所", "corp", "https://www.hitachi.com/ja-jp/press/", r"/ja-jp/press/articles/20\d{2}/"),
]

# Incident keyword filter (applied to title+summary of general news feeds)
INCIDENT_KEYWORDS = [
    "terror", "terrorist", "bomb", "explos", "shooting", "gunman", "gunmen",
    "stabbing", "hostage", "militant", "airstrike", "air strike",
    "missile strike", "drone strike", "suicide attack", "car bomb",
    "isis", "islamic state", "al-qaeda", "al qaeda", "hamas", "hezbollah",
    "mass shooting", "attack kills", "attack killed", "ambush",
]
# Cyber filter for general tech-news feeds (CISA passes unfiltered)
CYBER_KEYWORDS = [
    "ransomware", "data breach", "zero-day", "zero day", "critical vulnerability",
    "hacked", "hackers", "cyberattack", "cyber attack", "malware", "apt",
    "supply chain attack", "ddos", "exploit",
]
FILTERED = {}
TITLE_FILTERED = {}


def keep_gdacs(item):
    """GDACS fires green notifications for everything; keep Orange/Red
    alerts and Green earthquakes of M6.0+ only."""
    t = item["title"]
    if re.match(r"(?i)^(orange|red)\b", t):
        return True
    m = re.search(r"(?i)earthquake \(Magnitude ([0-9.]+)M", t)
    return bool(m and float(m.group(1)) >= 6.0)

USGS_URL = "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/4.5_day.geojson"
QUAKE_ALERT_MIN = 6.0  # M6+ posted immediately

# ---------------------------------------------------------------- helpers

def now_jst():
    return datetime.now(JST)


def fetch(url, timeout=40, allow_html=False):
    """Fetch with two UA profiles, then a curl fallback (some WAFs accept
    one client and reject another; a failed source is retried next poll)."""
    last_err = None
    for headers in (UA_BOT, UA_BROWSER):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read()
            if not allow_html and \
                    body.lstrip().lower().startswith(b"<!doctype html"):
                raise ValueError("got HTML instead of feed")
            return body
        except Exception as e:
            last_err = e
    try:
        out = subprocess.run(
            ["curl", "-sL", "--max-time", str(timeout),
             "-A", UA_BROWSER["User-Agent"], url],
            capture_output=True, timeout=timeout + 10)
        if out.returncode == 0 and out.stdout and (allow_html or
                not out.stdout.lstrip().lower().startswith(b"<!doctype html")):
            return out.stdout
    except Exception as e:
        last_err = e
    raise last_err if last_err else RuntimeError("fetch failed")


def strip_tags(text):
    if not text:
        return ""
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def state_path():
    return os.path.join(BASE, "seen.json")


def load_seen():
    try:
        with open(state_path(), encoding="utf-8") as f:
            return {k: set(v) for k, v in json.load(f).items()}
    except Exception:
        return {}


def save_seen(seen):
    os.makedirs(BASE, exist_ok=True)
    trimmed = {k: sorted(v)[-10000:] for k, v in seen.items()}
    with open(state_path(), "w", encoding="utf-8") as f:
        json.dump(trimmed, f, ensure_ascii=False)


def log_items(items):
    if not items:
        return
    os.makedirs(BASE, exist_ok=True)
    path = os.path.join(BASE, f"items-{now_jst():%Y-%m-%d}.jsonl")
    with open(path, "a", encoding="utf-8") as f:
        for it in items:
            f.write(json.dumps(it, ensure_ascii=False) + "\n")


def discord_post(content):
    url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if not url:
        return False
    body = json.dumps({"content": content[:1900]}).encode("utf-8")
    req = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json", **UA}
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status in (200, 204)
    except Exception as e:
        print(f"[warn] discord post failed: {e}", file=sys.stderr)
        return False

# ---------------------------------------------------------------- parsers

def parse_feed(xml_bytes):
    """Parse RSS 2.0 or Atom into a list of dicts."""
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        # Many real-world feeds contain bare & or control chars; sanitize
        # and retry once before giving up on the source.
        text = xml_bytes.decode("utf-8", "replace")
        text = re.sub(r"&(?!(amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)",
                      "&amp;", text)
        text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
        root = ET.fromstring(text.encode("utf-8"))
    items = []
    # Atom
    ns = {"a": "http://www.w3.org/2005/Atom"}
    entries = root.findall(".//a:entry", ns)
    if entries:
        for e in entries:
            title = (e.findtext("a:title", default="", namespaces=ns) or "").strip()
            link = ""
            for lnk in e.findall("a:link", ns):
                if lnk.get("rel") in (None, "alternate"):
                    link = lnk.get("href", "")
                    break
            uid = (e.findtext("a:id", default="", namespaces=ns) or link).strip()
            date = (
                e.findtext("a:published", default="", namespaces=ns)
                or e.findtext("a:updated", default="", namespaces=ns)
            )
            summary = strip_tags(e.findtext("a:summary", default="", namespaces=ns))
            items.append({"id": uid, "title": title, "link": link,
                          "date": date, "summary": summary[:300]})
        return items
    # RSS 2.0 / RDF
    for it in root.findall(".//item"):
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        uid = (it.findtext("guid") or link or title).strip()
        date = (it.findtext("pubDate") or it.findtext(
            "{http://purl.org/dc/elements/1.1/}date") or "")
        summary = strip_tags(it.findtext("description") or "")
        items.append({"id": uid, "title": title, "link": link,
                      "date": date.strip(), "summary": summary[:300]})
    return items


def parse_usgs(raw):
    data = json.loads(raw)
    items = []
    for feat in data.get("features", []):
        p = feat.get("properties", {})
        mag = p.get("mag") or 0
        t = datetime.fromtimestamp((p.get("time") or 0) / 1000, JST)
        items.append({
            "id": feat.get("id", ""),
            "title": p.get("title", ""),
            "link": p.get("url", ""),
            "date": t.isoformat(),
            "summary": f"M{mag} / {p.get('place','')} / 津波フラグ: "
                       f"{'あり' if p.get('tsunami') else 'なし'} / "
                       f"{t:%Y-%m-%d %H:%M JST}",
            "mag": mag,
        })
    return items

from html.parser import HTMLParser
from urllib.parse import urljoin


class _LinkExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self._href = None
        self._text = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._text = []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            text = re.sub(r"\s+", " ", "".join(self._text)).strip()
            self.links.append((self._href, text))
            self._href = None


def url_date(link):
    """Publication date embedded in a URL path, e.g.
    /pressrelease/detail/20101022_1.html. Returns 'YYYY-MM-DD' or ''.
    Future dates are ignored (usually event dates)."""
    m = (re.search(r"/(20\d{2})(\d{2})(\d{2})(?:[_\-./]|$)", link or "")
         or re.search(r"/(20\d{2})/(\d{2})/(\d{2})/", link or "")
         or re.search(r"[-_](20\d{2})(\d{2})(\d{2})[-_.]", link or ""))
    if not m:
        return ""
    try:
        d = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                     tzinfo=JST)
    except ValueError:
        return ""
    if d > now_jst() + timedelta(days=1):
        return ""
    return d.strftime("%Y-%m-%d")


def parse_page(html_bytes, base_url, pattern):
    p = _LinkExtractor()
    p.feed(html_bytes.decode("utf-8", "replace"))
    items, seen_href = [], set()
    for href, text in p.links:
        if not href:
            continue
        full = urljoin(base_url, href)
        if full in seen_href or len(text) < 12:
            continue
        if not re.search(pattern, full):
            continue
        seen_href.add(full)
        items.append({"id": full, "title": text, "link": full,
                      "date": url_date(full), "summary": ""})
    return items

# ---------------------------------------------------------------- poll

def prune_old_items(days=90):
    """Delete items-YYYY-MM-DD.jsonl files older than `days` days.
    seen.json entries carry no timestamps, so only files are pruned."""
    try:
        cutoff = (now_jst() - timedelta(days=days)).strftime("%Y-%m-%d")
        for name in os.listdir(BASE):
            m = re.match(r"items-(\d{4}-\d{2}-\d{2})\.jsonl$", name)
            if m and m.group(1) < cutoff:
                try:
                    os.remove(os.path.join(BASE, name))
                except OSError:
                    pass
    except Exception:
        pass


def poll():
    prune_old_items()
    seen = load_seen()
    new_items = []
    alerts = []
    for name, category, url in RSS_SOURCES:
        try:
            raw = fetch(url)
            items = parse_feed(raw)
        except Exception as e:
            print(f"[warn] {name}: fetch/parse failed: {e}", file=sys.stderr)
            continue
        known = seen.setdefault(name, set())
        keywords = FILTERED.get(name)
        title_keywords = TITLE_FILTERED.get(name)
        emitted = 0
        for it in items:
            if not it["title"] or it["id"] in known:
                continue
            if name == "GDACS" and not keep_gdacs(it):
                known.add(it["id"])
                continue
            if title_keywords and not any(
                    k in it["title"].lower() for k in title_keywords):
                known.add(it["id"])
                continue
            if keywords:
                hay = (it["title"] + " " + it["summary"]).lower()
                if not any(k in hay for k in keywords):
                    known.add(it["id"])  # mark filtered-out as seen
                    continue
            if emitted >= 25:
                continue  # cap per poll; the rest stays unseen for next poll
            known.add(it["id"])
            emitted += 1
            rec = {"source": name, "category": category,
                   "found_at": now_jst().isoformat(), **it}
            new_items.append(rec)
            if name == "GDACS" and re.search(
                    r"red|orange", it["title"] + it["summary"], re.I):
                alerts.append(rec)
    # Page-watch sources (no RSS): new article links on the index page.
    for name, category, url, pattern in PAGE_SOURCES:
        first_run = name not in seen
        try:
            items = parse_page(fetch(url, allow_html=True), url, pattern)
        except Exception as e:
            print(f"[warn] {name}: page fetch/parse failed: {e}",
                  file=sys.stderr)
            continue
        known = seen.setdefault(name, set())
        emitted = 0
        stale_before = (now_jst() - timedelta(days=30)).strftime("%Y-%m-%d")
        for it in items:
            if it["id"] in known:
                continue
            # Archive links on an index page (e.g. Kawasaki Heavy's
            # press-release page lists releases back to 2010) must never
            # be emitted as new, even if seen-trimming evicted them.
            if it["date"] and it["date"] < stale_before:
                known.add(it["id"])
                continue
            if first_run:
                known.add(it["id"])
                continue  # seed silently on first run
            if emitted >= 25:
                continue  # cap per poll; the rest stays unseen for next poll
            known.add(it["id"])
            emitted += 1
            new_items.append({"source": name, "category": category,
                              "found_at": now_jst().isoformat(), **it})
    save_seen(seen)
    log_items(new_items)
    for rec in alerts:
        discord_post(f"🚨 [{rec['category']}] {rec['title']}\n{rec['link']}")
    print(f"poll done: {len(new_items)} new items, {len(alerts)} alerts")
    return new_items

# ---------------------------------------------------------------- digest

CAT_LABELS = [
    ("gov", "🏛 官庁・制度・予算"),
    ("proc", "📋 調達・契約・公告"),
    ("rd", "🔬 将来装備・研究開発"),
    ("corp", "🏢 企業動向"),
    ("alert", "🔎 キーワード監視（Googleアラート）"),
]



def brief_header(name, date_str, level, count):
    when = "\u30e2\u30fc\u30cb\u30f3\u30b0" if now_jst().hour < 12 else "\u30a4\u30d6\u30cb\u30f3\u30b0"
    return [f"# \U0001f4cb {when}\u30fb\u30a4\u30f3\u30c6\u30ea\u30b8\u30a7\u30f3\u30b9\u30fb\u30d6\u30ea\u30fc\u30d5\uff5c{name} {date_str}\uff08{count}\u4ef6\uff09",
            f"**OP. OVERWATCH \uff0f \u8105\u5a01\u30ec\u30d9\u30eb\uff1a {level[0]}\uff08{level[1]}\uff09**", ""]

def threat_level(items):
    if len(items) >= 500:
        return ("SUBSTANTIAL", "\u3084\u3084\u8b66\u6212")
    if items:
        return ("MODERATE", "\u4e2d")
    return ("LOW", "\u4f4e")



def _norm_title(t):
    t = re.sub(r"\s+", "", t or "")
    t = re.sub(r"[\u300c\u300d\u300e\u300f\u3010\u3011\uff08\uff09()\uff3b\uff3d\[\]\u30fb,\u3001\u3002:\uff1a;\uff1b!\uff01?\uff1f\"\u201c\u201d\u2018\u2019|\uff5c-]", "", t)
    for w in ("\u30cb\u30e5\u30fc\u30b9\u30ea\u30ea\u30fc\u30b9", "\u30d7\u30ec\u30b9\u30ea\u30ea\u30fc\u30b9", "\u682a\u5f0f\u4f1a\u793e", "\u6709\u9650\u4f1a\u793e"):
        t = t.replace(w, "")
    return t.lower()


def _cluster(items):
    reps, norms, counts = [], [], []
    seen_links = set()
    link_dup = 0
    for it in items:
        if it["link"] in seen_links:
            link_dup += 1
            continue
        seen_links.add(it["link"])
        nt = _norm_title(it["title"])
        hit = -1
        for k, rn in enumerate(norms):
            mx = max(len(nt), len(rn), 1)
            if min(len(nt), len(rn)) / mx < 0.6:
                continue
            if difflib.SequenceMatcher(None, nt, rn).ratio() >= 0.78:
                hit = k
                break
        if hit >= 0:
            counts[hit] += 1
        else:
            reps.append(it)
            norms.append(nt)
            counts.append(0)
    return list(zip(reps, counts)), link_dup

_NOISE_WORDS = ("\u682a\u4fa1", "\u63b2\u793a\u677f", "\u30d5\u30a1\u30a4\u30ca\u30f3\u30b9", "\u591c\u9593PTS", "\u682a\u5f0f\u60c5\u5831", "\u682a\u4e3b\u512a\u5f85", "\u6c7a\u7b97\u77ed\u4fe1")
_DEF_WORDS = ("\u9632\u885b", "\u81ea\u885b\u968a", "\u9632\u885b\u7701", "\u8b77\u885b\u8266", "\u6f5c\u6c34\u8266", "\u6226\u95d8\u6a5f", "\u30df\u30b5\u30a4\u30eb", "\u88c5\u5099", "\u8abf\u9054", "\u30ec\u30fc\u30c0\u30fc", "\u54e8\u6212\u6a5f", "\u99c6\u9010\u8266", "\u30a4\u30fc\u30b8\u30b9", "\u5f3e\u85ac", "\u7121\u4eba\u6a5f", "\u5b87\u5b99", "\u96fb\u5b50\u6226", "\u8fce\u6483", "\u57fa\u5730")
_SRC_CAP = 8
_CAT_CAP = {"gov": 30, "proc": 30, "rd": 30, "corp": 40, "alert": 20}

def build_digest(date_str=None):
    date_str = date_str or f"{now_jst():%Y-%m-%d}"
    path = os.path.join(BASE, f"items-{date_str}.jsonl")
    items = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    items.append(json.loads(line))
    total = len(items)
    kept = [i for i in items if not any(w in i["title"] for w in _NOISE_WORDS)]
    noise_n = total - len(kept)
    clustered, link_dup = _cluster(kept)
    dup_n = link_dup + sum(c for _, c in clustered)
    shown = []
    over_n = 0
    groups = {}
    for cat, label in CAT_LABELS:
        group = [(it, c) for it, c in clustered if it.get("category") == cat]
        group.sort(key=lambda x: 0 if any(w in x[0]["title"] for w in _DEF_WORDS) else 1)
        src_count = {}
        picked = []
        for it, c in group:
            if src_count.get(it["source"], 0) >= _SRC_CAP or len(picked) >= _CAT_CAP.get(cat, 30):
                over_n += 1 + c
                continue
            src_count[it["source"]] = src_count.get(it["source"], 0) + 1
            picked.append((it, c))
        if picked:
            groups[cat] = picked
            shown.extend(picked)
    lines = brief_header("\u56fd\u5185\u9632\u885b\u7523\u696d", date_str, threat_level(items), len(shown))
    for cat, label in CAT_LABELS:
        if cat not in groups:
            continue
        picked = groups[cat]
        lines.append(f"## {label} \u2014 {len(picked)}\u4ef6")
        for it, c in picked:
            mark = f"\uff08\u985e\u4f3c{c}\u4ef6\uff09" if c else ""
            lines.append(f"- [{it['title']}]({it['link']})\uff08{it['source']}\uff09{mark}")
        lines.append("")
    lines.append(f"\u203b \u7cbe\u67fb\u6e08\u307f\uff1a\u53ce\u96c6{total}\u4ef6 \u2192 \u63b2\u8f09{len(shown)}\u4ef6\uff08\u91cd\u8907{dup_n}\u4ef6\u3092\u7d71\u5408\u3001\u5bfe\u8c61\u5916{noise_n}\u4ef6\u30fb\u4e0a\u9650\u8d85\u904e{over_n}\u4ef6\u3092\u9664\u5916\uff09")
    out = os.path.join(BASE, f"digest-{date_str}.md")
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return out, "\n".join(lines), len(shown)


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return
    cmd = sys.argv[1]
    if cmd == "poll":
        poll()
    elif cmd == "digest":
        out, text, n = build_digest()
        print(f"digest written: {out} ({n} items)")
        if "--post" in sys.argv:
            # post in chunks under Discord's 2000-char limit
            chunk = ""
            for line in text.splitlines():
                if len(chunk) + len(line) + 1 > 1900:
                    discord_post(chunk)
                    chunk = ""
                chunk += line + "\n"
            if chunk.strip():
                discord_post(chunk)
    else:
        print(f"unknown command: {cmd}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
