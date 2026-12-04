"""Fetch preview details (title, image, site) for every link in links.txt.

Runs on GitHub after each change to links.txt and writes assets/links.json,
which the website reads, and shelf/feed.xml, an RSS feed people can
subscribe to. Links already in links.json keep their details and
the date they were first added, so only new links are fetched.
Uses only Python's standard library.
"""
import html
import json
import re
import sys
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone
from email.utils import format_datetime
from xml.sax.saxutils import escape
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "links.txt"
OUTPUT = ROOT / "assets" / "links.json"
FEED = ROOT / "shelf" / "feed.xml"
SITE = "https://sgakhil.github.io"
UA = "Mozilla/5.0 (compatible; link-preview-bot; +https://sgakhil.github.io/)"


def parse_line(line):
    """'me: https://… | note'  →  {url, mine, note}; None for blanks and comments."""
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    mine = False
    if re.match(r"^me\s*:", line, re.I):
        mine, line = True, re.sub(r"^me\s*:\s*", "", line, flags=re.I)
    url, _, note = line.partition("|")
    tags = []
    def take(m):
        t = m.group(2).lower()
        if t not in tags:
            tags.append(t)
        return ""
    note = re.sub(r"(^|\s)#([^\W\d_][\w-]*)", take, note)  # #words in the note are tags
    url, note = url.strip(), note.strip()
    if not re.match(r"^https?://", url):
        return None
    return {"url": url, "mine": mine, "note": note, "tags": tags}


def parse_file(text):
    """Links, each with the > quote lines written under it."""
    entries = []
    for line in text.splitlines():
        t = line.strip()
        if t.startswith(">"):
            if entries:
                q, at = re.sub(r"^>+\s*", "", t), ""
                m = re.search(r"\s@\s*([^@]+)$", q)
                if m:
                    q, at = q[: m.start()].strip(), m.group(1).strip()
                q = re.sub(r'^["“]+|["”]+$', "", q).strip()
                if q:
                    entries[-1]["quotes"].append({"q": q, "at": at})
            continue
        e = parse_line(line)
        if e:
            e["quotes"] = []
            entries.append(e)
    return entries


def youtube_id(url):
    m = re.search(r"(?:youtube\.com/(?:watch\?(?:.*&)?v=|embed/|shorts/|live/)|youtu\.be/)([\w-]{11})", url)
    return m.group(1) if m else None


def get(url, limit=600_000):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en"})
    with urllib.request.urlopen(req, timeout=20) as r:
        charset = r.headers.get_content_charset() or "utf-8"
        return r.read(limit).decode(charset, "replace"), r.geturl()


class MetaParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.meta, self.title, self.icon, self._in_title = {}, "", None, False

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "meta":
            key = (a.get("property") or a.get("name") or "").lower()
            if key and "content" in a and key not in self.meta:
                self.meta[key] = a["content"].strip()
        elif tag == "title":
            self._in_title = True
        elif tag == "link" and "icon" in a.get("rel", "").lower() and not self.icon:
            self.icon = a.get("href")

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data


def clean(s, n=None):
    s = re.sub(r"\s+", " ", html.unescape(s or "")).strip()
    return (s[: n - 1].rstrip() + "…") if n and len(s) > n else s


def tidy_title(title, url):
    """'On Certainty - Wikipedia' -> 'On Certainty': drop a trailing site name."""
    host = re.sub(r"[^a-z0-9]", "", urllib.parse.urlparse(url).netloc.lower())
    m = re.match(r"^(.{4,}?)\s+[-|–—·:]\s+([^-|–—·:]{2,40})$", title or "")
    if m and re.sub(r"[^a-z0-9]", "", m.group(2).lower()) in host:
        return m.group(1).strip()
    return title


def site_name(url):
    host = urllib.parse.urlparse(url).netloc.lower()
    return re.sub(r"^www\.", "", host)


def fetch_details(url):
    vid = youtube_id(url)
    if vid:
        data, _ = get("https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(url, safe=""))
        o = json.loads(data)
        return {"kind": "video", "youtube": vid, "title": clean(o.get("title")),
                "site": "YouTube", "author": clean(o.get("author_name")),
                "image": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"}
    page, final = get(url)
    p = MetaParser()
    p.feed(page)
    m = p.meta
    image = m.get("og:image") or m.get("twitter:image") or ""
    icon = p.icon or "/favicon.ico"
    return {
        "kind": "video" if m.get("og:type", "").startswith("video") else "article",
        "title": clean(m.get("og:title") or m.get("twitter:title") or p.title, 160),
        "description": clean(m.get("og:description") or m.get("description") or m.get("twitter:description"), 220),
        "site": clean(m.get("og:site_name")) or site_name(final),
        "author": clean(m.get("author") or m.get("article:author")) if not m.get("author", "").startswith("http") else "",
        "image": urllib.parse.urljoin(final, image) if image else "",
        "icon": urllib.parse.urljoin(final, icon),
    }


def slug_title(url):
    """A readable title from the address itself, for sites that block preview fetching."""
    segs = [urllib.parse.unquote(x) for x in urllib.parse.urlparse(url).path.split("/") if x][::-1]
    seg = next((x for x in segs if re.search(r"[a-z]{3,}", x, re.I) and re.search(r"[-_]", x)), None) \
        or next((x for x in segs if re.search(r"[a-z]{4,}", x, re.I)), "")
    t = re.sub(r"\s+", " ", re.sub(r"[-_]+", " ", re.sub(r"\.(html?|php|aspx?)$", "", seg, flags=re.I))).strip()
    return t[:1].upper() + t[1:]


def rss_date(day):
    d = datetime.fromisoformat(day).replace(hour=12, tzinfo=timezone.utc)
    return format_datetime(d)


def write_feed(entries, items):
    """RSS 2.0, newest first. Dates come from when each link was first added,
    so the file only changes when the shelf does."""
    rows = []
    for e, it in zip(entries, items):
        title = it.get("title") or ("Video on YouTube" if it.get("youtube") else slug_title(e["url"])) or it.get("site") or e["url"]
        parts = []
        if e["note"]:
            parts.append(f"<p><em>{escape(e['note'])}</em></p>")
        for q in e.get("quotes", []):
            at = f" <small>({escape(q['at'])})</small>" if q["at"] else ""
            parts.append(f"<blockquote>“{escape(q['q'])}”{at}</blockquote>")
        if it.get("description"):
            parts.append(f"<p>{escape(it['description'])}</p>")
        author = it.get("author") if it.get("author") != it.get("site") else ""
        src = " · ".join(x for x in (it.get("site"), author) if x)
        if src:
            parts.append(f"<p>{escape(src)}</p>")
        rows.append((it["added"], f"""  <item>
    <title>{escape(title)}</title>
    <link>{escape(e['url'])}</link>
    <guid isPermaLink="false">{escape(e['url'])}</guid>
    <pubDate>{rss_date(it['added'])}</pubDate>
    <category>{'By me' if e['mine'] else 'Recommended'}</category>{''.join(f'''
    <category>{escape(t)}</category>''' for t in e.get('tags', []))}
    <description>{escape(''.join(parts))}</description>
  </item>"""))
    # newest first; links added the same day keep their order in links.txt
    rows = [r for _, r in sorted(enumerate(rows), key=lambda x: (x[1][0], -x[0]), reverse=True)]
    latest = max((it["added"] for it in items), default=date.today().isoformat())
    feed = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">
<channel>
  <title>Watch &amp; read · Akhil S. G.</title>
  <link>{SITE}/shelf/</link>
  <atom:link href="{SITE}/shelf/feed.xml" rel="self" type="application/rss+xml"/>
  <description>Recordings and writing of mine, and things I keep coming back to.</description>
  <language>en</language>
  <lastBuildDate>{rss_date(latest)}</lastBuildDate>
{chr(10).join(r[1] for r in rows)}
</channel>
</rss>
"""
    FEED.parent.mkdir(exist_ok=True)
    FEED.write_text(feed, encoding="utf-8")


def main():
    known = {}
    if OUTPUT.exists():
        known = {x["url"]: x for x in json.loads(OUTPUT.read_text(encoding="utf-8"))}
    entries = parse_file(SOURCE.read_text(encoding="utf-8"))
    out, fetched, failed = [], 0, []
    for e in entries:
        old = known.get(e["url"], {})
        item = {"url": e["url"], "added": old.get("added") or date.today().isoformat()}
        details = {k: v for k, v in old.items() if k not in ("url", "added", "mine", "note", "error")}
        if not details.get("title"):
            try:
                details = fetch_details(e["url"])
                fetched += 1
            except Exception as err:  # keep going; the site falls back to the bare link
                failed.append(f"{e['url']}: {err}")
                details = {"kind": "video" if youtube_id(e["url"]) else "article",
                           "site": "YouTube" if youtube_id(e["url"]) else site_name(e["url"]), "error": True}
                if youtube_id(e["url"]):
                    details.update(youtube=youtube_id(e["url"]),
                                   image=f"https://i.ytimg.com/vi/{youtube_id(e['url'])}/hqdefault.jpg")
        if details.get("title"):
            details["title"] = tidy_title(details["title"], e["url"])
        item.update({k: v for k, v in details.items() if v not in ("", None)})
        out.append(item)
    OUTPUT.parent.mkdir(exist_ok=True)
    OUTPUT.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    write_feed(entries, out)
    print(f"{len(out)} links, {fetched} fetched")
    for f in failed:
        print("could not fetch:", f, file=sys.stderr)


if __name__ == "__main__":
    main()
