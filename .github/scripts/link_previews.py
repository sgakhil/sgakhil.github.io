"""Fetch preview details (title, image, site) for every link in links.txt.

Runs on GitHub after each change to links.txt and writes assets/links.json,
which the website reads. Links already in links.json keep their details and
the date they were first added, so only new links are fetched.
Uses only Python's standard library.
"""
import html
import json
import re
import sys
import urllib.parse
import urllib.request
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "links.txt"
OUTPUT = ROOT / "assets" / "links.json"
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
    url, note = url.strip(), note.strip()
    if not re.match(r"^https?://", url):
        return None
    return {"url": url, "mine": mine, "note": note}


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


def main():
    known = {}
    if OUTPUT.exists():
        known = {x["url"]: x for x in json.loads(OUTPUT.read_text(encoding="utf-8"))}
    entries = [e for e in map(parse_line, SOURCE.read_text(encoding="utf-8").splitlines()) if e]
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
        item.update({k: v for k, v in details.items() if v not in ("", None)})
        out.append(item)
    OUTPUT.parent.mkdir(exist_ok=True)
    OUTPUT.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{len(out)} links, {fetched} fetched")
    for f in failed:
        print("could not fetch:", f, file=sys.stderr)


if __name__ == "__main__":
    main()
