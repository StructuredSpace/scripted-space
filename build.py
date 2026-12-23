"""Build the Scripted Space website.

Usage:  python build.py            (needs Pillow: pip install pillow)
Reads:  config.json, pages/, newsletters/, assets/ and the podcast's RSS feed
Writes: public/ (the finished website) and data/ (a saved copy of the episode list and covers)

If the feed can't be reached, the saved copy is used, so the site never goes empty.
"""
import hashlib
import html
import io
import json
import os
import re
import shutil
import sys
import unicodedata
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from email.utils import format_datetime, parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
OUT = HERE / "public"
CONFIG = json.loads((HERE / "config.json").read_text(encoding="utf-8"))
SITE = (os.environ.get("SITE_URL") or CONFIG["site_url"]).rstrip("/")
ITUNES = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"
MONTHS = "January February March April May June July August September October November December".split()


def esc(text):
    return html.escape(str(text), quote=True)


def web(url):
    """Only let ordinary web addresses through."""
    return url if re.match(r"https?://", url or "") else ""


def download(url, limit=25_000_000):
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (podcast website builder)"})
    with urllib.request.urlopen(request, timeout=40) as reply:
        return reply.read(limit)


def nice_date(iso, year=True):
    d = date.fromisoformat(iso)
    return f"{d.day} {MONTHS[d.month - 1]}" + (f" {d.year}" if year else "")


def slugify(text):
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:60].strip("-") or "episode"


class Clean(HTMLParser):
    """Keep simple formatting and web links from the episode notes, and drop everything else."""
    KEEP = {"p", "br", "ul", "ol", "li", "strong", "em", "b", "i"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip, self.link = [], 0, 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif tag in self.KEEP:
            self.out.append(f"<{tag}>")
        elif tag == "a" and web(dict(attrs).get("href")):
            self.link += 1
            self.out.append(f'<a href="{esc(dict(attrs)["href"])}" rel="noopener nofollow">')

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        elif tag in self.KEEP and tag != "br":
            self.out.append(f"</{tag}>")
        elif tag == "a" and self.link:
            self.link -= 1
            self.out.append("</a>")

    def handle_data(self, data):
        if self.skip:
            return
        text = esc(data)
        if not self.link:  # turn bare addresses into links
            text = re.sub(r"https?://[^\s<]+[^\s<.,)!?;]", lambda m: f'<a href="{m[0]}" rel="noopener nofollow">{short(m[0])}</a>', text)
        self.out.append(text)


def short(url):
    return re.sub(r"^www\.", "", url.split("//", 1)[1].split("/", 1)[0])


def clean(notes):
    parser = Clean()
    parser.feed(notes)
    text = "".join(parser.out)
    text = re.sub(r"<p>(\s|&nbsp;|\xa0|<br>)*</p>", "", text)
    # Spotify turns lists into single lines that start with "-" or "1.": make them real lists again
    for tag, sign in (("ul", r"[-•]"), ("ol", r"\d{1,2}\.")):
        text = re.sub(rf"(?:<p>\s*{sign}\s+(?:(?!</p>).)+</p>\s*)+",
                      lambda m: f"<{tag}>" + re.sub(rf"<p>\s*{sign}\s+((?:(?!</p>).)+)</p>\s*", r"<li>\1</li>", m[0], flags=re.S) + f"</{tag}>", text, flags=re.S)
    return text


def plain(notes, limit=0):
    text = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"</p>|<br ?/?>", " ", notes)))
    text = re.sub(r"\s+", " ", text).strip()
    if limit and len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0].rstrip(",.;:") + "…"
    return text


# ---------- what goes on the site ----------

def seconds(text):
    total = 0
    for part in (text or "0").split(":"):
        total = total * 60 + int(float(part or 0))
    return total


def drop_instagram(notes):
    """There is no Instagram account any more, but old episode notes still point to one."""
    return re.sub(r"[^\n<>]*instagram[^\n<>]*(\n|(?=<)|$)", "", notes, flags=re.I)


def read_feed():
    saved = HERE / "data" / "episodes.json"
    try:
        channel = ET.fromstring(download(CONFIG["feed"])).find("channel")
        episodes, seen = [], set()
        for item in channel.findall("item"):
            sound = item.find("enclosure")
            title = " ".join((item.findtext("title") or "").split())
            if sound is None or not web(sound.get("url")) or not title:
                continue
            length = seconds(item.findtext(ITUNES + "duration"))
            if (title, length) in seen:  # the same episode was uploaded twice
                continue
            seen.add((title, length))
            day = parsedate_to_datetime(item.findtext("pubDate")).date().isoformat()
            cover = item.find(ITUNES + "image")
            episodes.append({"slug": f"{day}-{slugify(title)}", "title": title, "date": day, "seconds": length,
                             "audio": sound.get("url"), "cover": web(cover.get("href")) if cover is not None else "",
                             "link": web(item.findtext("link")), "notes": drop_instagram(item.findtext("description") or "")})
        if not episodes:
            raise ValueError("the feed has no episodes")
        episodes.sort(key=lambda e: e["date"], reverse=True)
        saved.write_text(json.dumps(episodes, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    except Exception as problem:
        if not saved.exists():
            raise SystemExit(f"Couldn't read the podcast feed, and there is no saved copy: {problem}")
        print(f"WARNING: couldn't read the feed ({problem}). Using the saved episode list.")
        episodes = json.loads(saved.read_text(encoding="utf-8"))
    return episodes


def save_picture(url, name, folder, sizes):
    """Shrink a picture once and keep it, so visitors never load it from someone else's computer."""
    mark = hashlib.sha1(url.encode()).hexdigest()[:8]
    names = [f"{name}-{mark}-{size}.webp" for size in sizes]
    if not all((folder / n).exists() for n in names):
        folder.mkdir(parents=True, exist_ok=True)
        picture = Image.open(io.BytesIO(download(url))).convert("RGB")
        for size, n in zip(sizes, names):
            copy = picture.copy()
            copy.thumbnail((size, size), Image.LANCZOS)
            copy.save(folder / n, quality=80, method=6)
    return names


def add_covers(episodes):
    for e in episodes:
        e["covers"] = None
        try:
            if e["cover"]:
                e["covers"] = save_picture(e["cover"], e["slug"], HERE / "data" / "covers", (240, 800))
        except Exception as problem:
            print(f"WARNING: no cover for {e['title']}: {problem}")
    wanted = {n for e in episodes for n in e["covers"] or []}
    for old in (HERE / "data" / "covers").glob("*.webp"):
        if old.name not in wanted:
            old.unlink()


def plain_title(title):
    """A YouTube title without its hashtags, extra spaces and the show's name in front."""
    short = re.sub(r"\s+", " ", re.sub(r"(?<!\S)#\w+", "", title)).strip(" -|")
    short = re.sub(rf"^{re.escape(CONFIG['name'])}\s*[-|:]\s*", "", short)
    return short or title


def read_videos():
    channel, saved, folder = CONFIG["youtube_channel_id"].strip(), HERE / "data" / "videos.json", HERE / "data" / "videos"
    if not re.fullmatch(r"UC[\w-]{22}", channel):
        return []
    atom, media, yt = "{http://www.w3.org/2005/Atom}", "{http://search.yahoo.com/mrss/}", "{http://www.youtube.com/xml/schemas/2015}"
    try:
        feed, videos = ET.fromstring(download(f"https://www.youtube.com/feeds/videos.xml?channel_id={channel}")), []
        for entry in feed.findall(atom + "entry")[:12]:
            number, link = entry.findtext(yt + "videoId"), entry.find(atom + "link").get("href")
            picture = entry.find(f"{media}group/{media}thumbnail")
            videos.append({"title": plain_title(entry.findtext(atom + "title")), "link": web(link), "date": entry.findtext(atom + "published")[:10],
                           "picture": save_picture(picture.get("url"), number, folder, (480,))[0]})
        saved.write_text(json.dumps(videos, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        return videos
    except Exception as problem:
        print(f"WARNING: couldn't read the YouTube channel ({problem}). Using the saved list.")
        return json.loads(saved.read_text(encoding="utf-8")) if saved.exists() else []


def inline(text):
    text = esc(text)
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2" rel="noopener">\1</a>', text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    return re.sub(r"(?<!\w)\*(?!\s)(.+?)\*(?!\w)", r"<em>\1</em>", text)


def read_newsletters():
    issues = []
    for file in sorted((HERE / "newsletters").glob("????-??-??.md"), reverse=True):
        text = file.read_text(encoding="utf-8")
        subject = re.search(r"\*\*Subject line:\*\*\s*(.+)", text)
        preview = re.search(r"\*\*Preview text:\*\*\s*(.+)", text)
        body = re.split(r"^---\s*$", text, maxsplit=1, flags=re.M)[-1].strip()
        parts = []
        for block in re.split(r"\n\s*\n", body):
            lines = [line.strip() for line in block.splitlines() if line.strip()]
            if lines and re.fullmatch(r"\*\*[^*]+\*\*", lines[0]):
                parts.append(f"<h2>{esc(lines.pop(0).strip('*'))}</h2>")
            elif lines and lines[0].startswith("#"):
                parts.append(f"<h2>{esc(lines.pop(0).lstrip('# '))}</h2>")
            if lines and all(line.startswith("- ") for line in lines):
                parts.append("<ul>" + "".join(f"<li>{inline(line[2:])}</li>" for line in lines) + "</ul>")
            elif lines:
                parts.append("<p>" + "<br>".join(inline(line) for line in lines) + "</p>")
        issues.append({"date": file.stem, "title": subject[1].strip() if subject else f"Newsletter, {nice_date(file.stem)}",
                       "preview": preview[1].strip() if preview else "", "body": "\n".join(parts)})
    return issues


# ---------- small pieces of page ----------

def minutes(total):
    return f"{max(1, round(total / 60))} min"


def play_data(e, root):
    cover = f"{root}covers/{e['covers'][0]}" if e["covers"] else f"{root}assets/logo/logo-96.webp"
    return (f'data-play="{e["slug"]}" data-src="{esc(e["audio"])}" data-title="{esc(e["title"])}" '
            f'data-cover="{cover}" data-page="{root}episodes/{e["slug"]}/" data-seconds="{e["seconds"]}"')


def play_button(e, root, words="", kind="round"):
    icon = '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path class="i-play" d="M7 4.5v15l12.5-7.5z"/><path class="i-pause" d="M6.5 5h4v14h-4zM13.5 5h4v14h-4z"/></svg>'
    label = f"<span>{esc(words)}</span>" if words else ""
    return f'<button type="button" class="play {kind}" {play_data(e, root)} aria-label="Play {esc(e["title"])}">{icon}{label}</button>'


def cover(e, root, size=1, lazy=True):
    source = f"{root}covers/{e['covers'][size]}" if e["covers"] else f"{root}assets/logo/logo-512.webp"
    side = 800 if size else 240
    return f'<img src="{source}" alt="" width="{side}" height="{side}"{" loading=lazy" if lazy else ""} decoding="async">'


def is_ai(e):
    return bool(re.search(r"voices? in this episode (are|is) AI", plain(e["notes"]), re.I))


def row(e, root):
    tag = '<span class="tag">AI voices</span>' if is_ai(e) else ""
    return (f'<li class="row" data-find="{esc((e["title"] + " " + plain(e["notes"], 400)).lower())}">'
            f'<a class="row-cover" href="{root}episodes/{e["slug"]}/" tabindex="-1" aria-hidden="true">{cover(e, root, 0)}</a>'
            f'<div class="row-text"><h3><a href="{root}episodes/{e["slug"]}/">{esc(e["title"])}</a></h3>'
            f'<p class="meta"><time datetime="{e["date"]}">{nice_date(e["date"])}</time> <span>{minutes(e["seconds"])}</span> {tag}</p></div>'
            f'{play_button(e, root)}</li>')


def first_sunday(after):
    for step in range(0, 62):
        d = after + timedelta(days=step)
        if d.weekday() == 6 and d.day <= 7:
            return d


def fill(text, values):
    def swap(match):
        if match[1] not in values:
            raise SystemExit(f"The page asks for {{{{{match[1]}}}}}, which doesn't exist")
        return str(values[match[1]])
    return re.sub(r"\{\{(\w+)\}\}", swap, text)


class Site:
    def __init__(self):
        self.layout = (HERE / "pages" / "_layout.html").read_text(encoding="utf-8")
        stamp = hashlib.sha1()
        for file in sorted((HERE / "assets").glob("*.*")):
            stamp.update(file.read_bytes())
        self.version, self.pages, self.videos = stamp.hexdigest()[:8], [], []

    def page(self, path, title, description, body, kind="", picture="", hidden=False):
        depth = 0 if not path or path.endswith(".html") else path.strip("/").count("/") + 1
        root = "../" * depth or "./"
        body = body.replace("{{root}}", root)
        address = f"{SITE}/{path}" if SITE else ""
        links = []
        if address and not hidden:
            image = f"{SITE}/{picture or 'assets/share.png'}"
            links = [f'<link rel="canonical" href="{esc(address)}">', f'<meta property="og:url" content="{esc(address)}">',
                     f'<meta property="og:image" content="{esc(image)}">', '<meta name="twitter:card" content="summary_large_image">']
        here = lambda name: ' aria-current="page"' if path.startswith(name) else ""
        values = {"root": root, "title": esc(title), "description": esc(description), "head": "\n".join(links), "body": body, "kind": kind,
                  "version": self.version, "name": esc(CONFIG["name"]), "host": esc(CONFIG["host"]),
                  "spotify": CONFIG["spotify"], "apple": CONFIG["apple"], "feed": CONFIG["feed"],
                  "watch_nav": f'<a href="{root}watch/"{here("watch")}>Watch</a>' if self.videos else "",
                  "youtube_foot": f'<li><a href="{esc(web(CONFIG["youtube_link"]))}" rel="noopener">YouTube</a></li>' if web(CONFIG["youtube_link"]) else "",
                  "at_episodes": here("episodes"), "at_newsletter": here("newsletter"), "at_about": here("about"),
                  "robots": '<meta name="robots" content="noindex">' if hidden else ""}
        file = OUT / path / "index.html" if not path.endswith(".html") else OUT / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(fill(self.layout, values), encoding="utf-8")
        if not hidden:
            self.pages.append(path)


def newsletter_feed(issues):
    items = "".join(
        f"<item><title>{esc(i['title'])}</title><link>{SITE}/newsletter/{i['date']}/</link><guid>{SITE}/newsletter/{i['date']}/</guid>"
        f"<pubDate>{format_datetime(datetime.fromisoformat(i['date']).replace(hour=7, tzinfo=timezone.utc))}</pubDate>"
        f"<description>{esc(i['body'])}</description></item>" for i in issues[:30])
    return (f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>{esc(CONFIG["name"])} newsletter</title>'
            f"<link>{SITE}/newsletter/</link><description>{esc(CONFIG['description'])}</description><language>en</language>{items}</channel></rss>")


def main():
    today = datetime.now(timezone.utc).date()
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir()
    (HERE / "data" / "covers").mkdir(parents=True, exist_ok=True)
    episodes = read_feed()
    add_covers(episodes)
    issues = read_newsletters()
    site = Site()
    videos = site.videos = read_videos()
    shutil.copytree(HERE / "assets", OUT / "assets")
    shutil.copytree(HERE / "data" / "covers", OUT / "covers")
    if videos:
        shutil.copytree(HERE / "data" / "videos", OUT / "videos")
    page = lambda name: (HERE / "pages" / name).read_text(encoding="utf-8")
    R = "{{root}}"

    latest = episodes[0]
    signup = ""
    if web(CONFIG["newsletter_signup"]):
        signup = f'<a class="button" href="{esc(CONFIG["newsletter_signup"])}" rel="noopener">Get it by email</a>'
    issue = issues[0] if issues else None
    letter = (f'<a class="letter" href="{R}newsletter/{issue["date"]}/"><span class="meta">{nice_date(issue["date"])}</span>'
              f'<strong>{esc(issue["title"])}</strong><span>{esc(issue["preview"])}</span><span class="go">Read this issue</span></a>') if issue else ""

    def video_list(some):
        return '<ul class="videos">' + "".join(
            f'<li><a href="{esc(v["link"])}" rel="noopener"><img src="{R}videos/{v["picture"]}" alt="" width="480" height="270" loading="lazy">'
            f'<strong>{esc(v["title"])}</strong><span class="meta">{nice_date(v["date"])}</span></a></li>' for v in some) + "</ul>"

    watch = ""
    if videos:
        channel = f'<a class="more" href="{esc(web(CONFIG["youtube_link"]) or "https://www.youtube.com/channel/" + CONFIG["youtube_channel_id"])}" rel="noopener">See the YouTube channel</a>'
        watch = (f'<section class="watch wrap"><h2>Watch</h2>{video_list(videos[:3])}'
                 f'<p><a class="more" href="{R}watch/">More videos</a></p></section>')
    values = {"root": R, "latest_title": esc(latest["title"]),
              "latest_button": play_button(latest, R, "Play the latest episode", "wide"),
              "latest_meta": f'{esc(latest["title"])}, {minutes(latest["seconds"])}', "latest_cover": cover(latest, R, 1, False),
              "latest_link": f"{R}episodes/{latest['slug']}/", "latest_date": nice_date(latest["date"]), "latest_iso": latest["date"],
              "latest_notes": esc(plain(latest["notes"].split("In this episode")[0], 330)), "latest_round": play_button(latest, R, "Play", "wide"),
              "rows": "".join(row(e, R) for e in episodes[1:5]), "count": len(episodes), "letter": letter, "signup": signup, "watch": watch,
              "spotify": CONFIG["spotify"], "apple": CONFIG["apple"], "sunday": nice_date(first_sunday(today).isoformat(), False), "sunday_iso": first_sunday(today).isoformat()}
    site.page("", CONFIG["name"], CONFIG["description"], fill(page("home.html"), values), "home")
    site.page("about/", f"About | {CONFIG['name']}", f"Who makes {CONFIG['name']}, why an AI reads the news, and why I talk once a month.", fill(page("about.html"), values), "about")

    years, listing = sorted({e["date"][:4] for e in episodes}, reverse=True), ""
    for year in years:
        listing += f'<section class="year"><h2>{year}</h2><ul class="rows">' + "".join(row(e, R) for e in episodes if e["date"].startswith(year)) + "</ul></section>"
    site.page("episodes/", f"Episodes | {CONFIG['name']}", f"All {len(episodes)} episodes of {CONFIG['name']}.", fill(page("episodes.html"), {**values, "listing": listing}), "episodes")

    for place, e in enumerate(episodes):
        around = ""
        if place + 1 < len(episodes):
            around += f'<a href="{R}episodes/{episodes[place + 1]["slug"]}/"><small>Before this</small>{esc(episodes[place + 1]["title"])}</a>'
        if place:
            around += f'<a class="next" href="{R}episodes/{episodes[place - 1]["slug"]}/"><small>After this</small>{esc(episodes[place - 1]["title"])}</a>'
        tag = '<span class="tag">AI voices</span>' if is_ai(e) else ""
        spotify = f'<a class="more" href="{esc(e["link"] or CONFIG["spotify"])}" rel="noopener">Open in Spotify</a>'
        site.page(f"episodes/{e['slug']}/", f"{e['title']} | {CONFIG['name']}", plain(e["notes"], 155), fill(page("episode.html"), {
            "root": R, "title": esc(e["title"]), "cover": cover(e, R, 1, False), "iso": e["date"], "date": nice_date(e["date"]), "length": minutes(e["seconds"]), "tag": tag,
            "button": play_button(e, R, "Play episode", "wide"), "spotify": spotify, "notes": clean(e["notes"]), "around": around}),
            "episode", f"covers/{e['covers'][1]}" if e["covers"] else "")

    issue_list = "".join(f'<li><a class="letter" href="{R}newsletter/{i["date"]}/"><span class="meta">{nice_date(i["date"])}</span><strong>{esc(i["title"])}</strong><span>{esc(i["preview"])}</span></a></li>' for i in issues)
    site.page("newsletter/", f"Newsletter | {CONFIG['name']}", "The same stories as the daily episode, to read in a few minutes.", fill(page("newsletter.html"), {**values, "issues": issue_list}), "newsletter")
    for i in issues:
        site.page(f"newsletter/{i['date']}/", f"{i['title']} | {CONFIG['name']}", i["preview"], fill(page("issue.html"), {
            "root": R, "title": esc(i["title"]), "iso": i["date"], "date": nice_date(i["date"]), "preview": esc(i["preview"]), "body": i["body"], "signup": signup}), "issue")
    if videos:
        site.page("watch/", f"Watch | {CONFIG['name']}", f"Videos from {CONFIG['name']}.", f'<div class="wrap page-top tight"><h1>Watch</h1></div><section class="watch wrap">{video_list(videos)}<p>{channel}</p></section>', "watch-page")
    lost = '<div class="wrap page-top lost"><h1>Lost in space</h1><p class="lead">There\'s no page at this address.</p><p><a class="button" href="{{root}}">Go to the homepage</a></p></div>'
    site.page("404.html", f"Page not found | {CONFIG['name']}", "This page doesn't exist.", lost, "missing", hidden=True)
    if SITE:  # the "not found" page can appear at any depth, so its links must be complete
        file = OUT / "404.html"
        file.write_text(re.sub(r'(href|src)="\./', rf'\1="{SITE}/', file.read_text(encoding="utf-8")), encoding="utf-8")
        (OUT / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + "".join(f"<url><loc>{esc(SITE)}/{esc(p)}</loc></url>" for p in site.pages) + "</urlset>", encoding="utf-8")
        (OUT / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {SITE}/sitemap.xml\n", encoding="utf-8")
    (OUT / "newsletter" / "feed.xml").write_text(newsletter_feed(issues), encoding="utf-8")
    (OUT / ".nojekyll").write_text("", encoding="utf-8")
    Image.open(HERE / "assets" / "logo" / "logo-96.webp").save(OUT / "favicon.ico", sizes=[(48, 48), (32, 32), (16, 16)])
    print(f"{len(episodes)} episodes, {len(issues)} newsletters, {len(videos)} videos, {len(site.pages)} pages. Newest: {episodes[0]['title']} ({episodes[0]['date']})")


if __name__ == "__main__":
    sys.exit(main())
