"""Weekly scraper: turns public internship/event pages into one JSON feed (no paid API).

Run:
  python scrape.py                     # default keywords + cities
  python scrape.py --pages 3           # Internshala pages per keyword (more internships)
  python scrape.py --debug             # also saves raw HTML so you can fix selectors
  python scrape.py --details 40        # also fetch detail pages to grab "Apply by" deadlines

Sources (all free, public listing pages / endpoints):
  Internshala  - internships (24 keywords x N pages)
  Amazon Jobs  - internship postings in India
  AllEvents.in - workshops, hackathons, tech events, bootcamps, career fairs per city
  Eventbrite   - workshops per city (blocks GitHub's servers: local runs only)
  Devpost      - open online hackathons
  MLH          - MLH-season hackathons that are in India or online
  Codeforces   - upcoming rated contests
  CTFtime      - upcoming security CTFs
"""
import argparse
import base64
import json
import pathlib
import re
import time
from datetime import date, datetime, timezone

import httpx
from bs4 import BeautifulSoup

UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/126.0 Safari/537.36",
    "Accept-Language": "en-IN,en;q=0.9",
}
OUT = pathlib.Path("data/feed.json")
PAUSE = 0.6  # seconds between requests - keep the run at human-browsing pace

DEFAULT_KEYWORDS = [
    "python", "web development", "data science", "machine learning", "marketing",
    "graphic design", "android", "content writing", "hr", "finance",
    "digital marketing", "business development", "operations", "ui ux", "data entry",
    "mechanical engineering", "electrical engineering", "civil engineering", "mba",
    "law", "teaching", "video editing", "sales", "computer science",
]
DEFAULT_CITIES = ["hyderabad", "bangalore", "delhi", "mumbai", "pune", "chennai", "online"]
ALLEVENTS_SLUGS = {"pune": "puneindia"}
ALLEVENTS_CATEGORIES = [
    ("workshops", "Workshop"), ("hackathons", "Hackathon"), ("tech", "Tech Event"),
    ("bootcamps", "Bootcamp"), ("career-fairs", "Career Fair"),
]
AMAZON_LOGO = ("https://upload.wikimedia.org/wikipedia/commons/thumb/a/a9/"
               "Amazon_logo.svg/640px-Amazon_logo.svg.png")


def get(url, tag="", debug=False, as_json=False):
    time.sleep(PAUSE)
    r = httpx.get(url, headers={**UA, "Accept": "application/json" if as_json else "text/html"},
                  timeout=30, follow_redirects=True)
    r.raise_for_status()
    if as_json:
        return r.json()
    if debug:
        pathlib.Path(f"debug_{tag}.html").write_text(r.text, encoding="utf-8")
    return BeautifulSoup(r.text, "html.parser")


def clean(s):
    return re.sub(r"\s+", " ", s or "").strip()


def text(card, sel):
    el = card.select_one(sel)
    return clean(el.get_text()) if el else ""


MONTHS = {m.lower(): i for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July",
     "August", "September", "October", "November", "December"], 1)}
MONTHS.update({m[:3].lower(): i for m, i in list(MONTHS.items())})
MONTHS["sept"] = 9


def parse_date(raw):
    """Parses 'Oct 30, 2026', '30 Oct 2026', '2026-10-30' etc. -> date or None."""
    if not raw:
        return None
    s = clean(raw)
    s = re.sub(r"^(Mon|Tue|Tues|Wed|Thu|Thur|Thurs|Fri|Sat|Sun)[a-z]*,\s*", "", s, flags=re.I)
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        pass
    m = re.match(r"([A-Za-z]{3,9})\.?\s+(\d{1,2}),?\s+(\d{4})", s)
    if m and m.group(1).lower() in MONTHS:
        return date(int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2)))
    m = re.match(r"(\d{1,2})\.?\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})", s)
    if m and m.group(2).lower() in MONTHS:
        return date(int(m.group(3)), MONTHS[m.group(2).lower()], int(m.group(1)))
    return None


def is_expired(deadline=None, end=None):
    """True only when we can confidently parse a date and it is in the past."""
    today = date.today()
    for d in (end, deadline):
        if d is not None and d < today:
            return True
    return False


def interleave(groups):
    """Round-robin merge so the feed mixes keywords/cities instead of blocks."""
    out = []
    for i in range(max((len(g) for g in groups), default=0)):
        for g in groups:
            if i < len(g):
                out.append(g[i])
    return out


def _day(value):
    s = str(value or "")
    return s[:10] if re.match(r"\d{4}-\d{2}-\d{2}", s) else None


# --- Internships -------------------------------------------------------------------

def internshala(keyword, pages=1):
    """Returns one list per page so the caller can interleave pages across keywords."""
    slug = keyword.replace(" ", "-")
    result = []
    for page in range(1, pages + 1):
        url = (f"https://internshala.com/internships/keywords-{slug}/"
               if page == 1
               else f"https://internshala.com/internships/keywords-{slug}/page-{page}/")
        soup = get(url, tag=f"internshala_{slug}_{page}")
        cards = soup.select("div.individual_internship")
        if not cards:
            break  # ran past the last page
        items = []
        for card in cards:
            a = card.select_one("a.job-title-href")
            if not a:
                continue
            loc = clean(" ".join(x.get_text(" ") for x in card.select(".item_link"))) or \
                  text(card, ".row-1-item.locations")
            body = clean(card.get_text())
            m = re.search(r"\b\d+\s*(?:Month|Week)s?\b", body)
            logo_img = card.select_one("img[src*='logo'], img[data-src*='logo'], img")
            logo = (logo_img.get("src") or logo_img.get("data-src") or "").strip() if logo_img else ""
            if not logo or "placeholder_logo" in logo:
                logo = None
            elif logo.startswith("/"):
                logo = "https://internshala.com" + logo
            items.append({
                "type": "internship",
                "title": clean(a.get_text()),
                "company": text(card, ".company-name"),
                "location": loc,
                "link": "https://internshala.com" + a.get("href", ""),
                "duration": m.group(0) if m else None,
                "stipend": text(card, ".stipend") or None,
                "deadline": None,
                "logo": logo,
                "source": "internshala",
            })
        result.append(items)
    return result


def fetch_deadlines(items, limit=40):
    """Optionally open each detail page and regex out the 'Apply by' date."""
    done = 0
    for it in items:
        if done >= limit or it["source"] != "internshala":
            continue
        done += 1
        try:
            page = get(it["link"], tag="detail")
            m = re.search(r"[Aa]pply by\s*:?\s*([A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})", page.get_text())
            if m:
                it["deadline"] = clean(m.group(1))
        except Exception:
            pass
    return items


def amazon(pages=6):
    """Amazon's search ignores `loc_query`. Putting the country into the query
    and keeping only IN-country postings is what actually returns India roles;
    results come 10 at a time, stepped through with `offset`."""
    items = []
    for page in range(pages):
        offset = "" if page == 0 else f"&offset={page * 10}"
        data = get("https://www.amazon.jobs/en/search.json?result_type=recent&sort_by=relevance"
                   f"&base_query=internship+India{offset}", as_json=True)
        jobs = data.get("jobs", []) or []
        if not jobs:
            break
        items += _amazon_items(jobs)
    seen, unique = set(), []  # a posting can repeat across pages
    for it in items:
        if it["link"] not in seen:
            seen.add(it["link"])
            unique.append(it)
    return unique


def _amazon_items(jobs):
    items = []
    for job in jobs:
        title = clean(job.get("title") or "")
        path = job.get("job_path") or ""
        if not path or (job.get("country_code") or "")[:2] != "IN":  # "IN" or "IND"
            continue
        if "intern" not in title.lower() and not job.get("is_intern"):
            continue
        city = clean(job.get("city") or "")
        link = "https://www.amazon.jobs" + path if path.startswith("/") else path
        items.append({
            "type": "internship",
            "title": title.title(),
            "company": "Amazon",
            "location": city or "India",
            "link": link,
            "duration": job.get("job_schedule_type") or None,
            "stipend": None,
            "deadline": None,
            "logo": AMAZON_LOGO,
            "source": "amazon",
        })
    return items


# --- Events ------------------------------------------------------------------------

def _unwrap_cdn(url):
    """AllEvents serves some banners as `<cdn>/aHR0...avif`: a base64-wrapped copy
    of the original image that phones cannot decode. Unwrap it to the source."""
    if not url:
        return url
    m = re.search(r"aHR0[A-Za-z0-9_=-]{24,}", url)
    if not m:
        return url
    seg = m.group(0)
    try:
        decoded = base64.urlsafe_b64decode(seg + "=" * (-len(seg) % 4)).decode("utf-8", "ignore")
        return decoded if decoded.startswith("http") else url
    except Exception:
        return url

def _allevents_image(card):
    """Banner URL. AllEvents wraps the original image in a base64 CDN URL that is
    served as AVIF (not decodable in-app) - unwrap it back to the source JPEG/PNG."""
    banner = card.select_one("[class*=banner]")
    m = re.search(r"url\(([^)]+)\)", banner.get("style", "") if banner else "")
    url = m.group(1).strip("'\" ") if m else None
    if url:
        return _unwrap_cdn(url)
    img = card.select_one("img[src]")
    src = (img.get("src") or "").strip() if img else ""
    return _unwrap_cdn(src) if src.startswith("http") and "placeholder" not in src else None


def allevents(city, category):
    """Events for one city + category. Cards are <li.event-card> with data-* attrs."""
    slug = ALLEVENTS_SLUGS.get(city, city)
    soup = get(f"https://allevents.in/{slug}/{category}", tag=f"allevents_{slug}_{category}")
    items = []
    for card in soup.select("li.event-card"):
        link = card.get("data-link") or ""
        title = card.get("data-name") or ""
        a = card.select_one("a[href]")
        if not link and a:
            link = a.get("href", "")
        if not title:
            t = card.select_one("h3, h2, .title")
            title = clean(t.get_text()) if t else ""
        if not (link and title):
            continue
        price = text(card, "[class*=price]").lower()
        is_free = True if "free" in price else (False if re.search(r"(inr|₹|\d)", price) else None)
        items.append({
            "type": "event",
            "title": title,
            "company": text(card, "[class*=organizer], [class*=venue]") or None,
            "location": city.title() if city != "online" else "Online",
            "link": link,
            "duration": text(card, "[class*=date]") or None,
            "stipend": None,
            "deadline": None,
            "logo": _allevents_image(card),
            "is_free": is_free,
            "category": category,
            "source": "allevents",
        })
    return items


def eventbrite(city):
    """Eventbrite server-renders a schema.org ItemList - parse it directly.
    (Eventbrite blocks GitHub's datacenter IPs, so this source only works locally.)"""
    url = ("https://www.eventbrite.com/d/online/workshops--all/" if city == "online"
           else f"https://www.eventbrite.com/d/india--{city}/workshops--all/")
    soup = get(url, tag=f"eventbrite_{city}")
    items = []
    for s in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(s.string)
        except Exception:
            continue
        if not (isinstance(data, dict) and data.get("@type") == "ItemList"):
            continue
        for entry in data.get("itemListElement", []):
            ev = entry.get("item") or {}
            link, title = ev.get("url") or "", clean(ev.get("name") or "")
            if not (link and title):
                continue
            online = "OnlineEventAttendanceMode" in str(ev.get("eventAttendanceMode", ""))
            start, end = _day(ev.get("startDate")), _day(ev.get("endDate"))
            items.append({
                "type": "event",
                "title": title,
                "company": (ev.get("organizer") or {}).get("name") or "Organizer",
                "location": "Online" if online else ((ev.get("location") or {}).get("name") or city.title()),
                "link": link,
                "duration": f"{start} to {end}" if start and end else start,
                "stipend": None,
                "deadline": None,
                "logo": ev.get("image"),
                "is_free": ev.get("isAccessibleForFree"),
                "category": "Workshop",
                "source": "eventbrite",
            })
    return items


def devpost():
    data = get("https://devpost.com/api/hackathons?status%5B%5D=open&order_by=-deadline&per_page=50",
               as_json=True)
    items = []
    for h in data.get("hackathons", []) or []:
        title, link = clean(h.get("title") or ""), h.get("url") or ""
        if not (title and link):
            continue
        loc = (h.get("displayed_location") or {}).get("location") or "Online"
        thumb = (h.get("thumbnail_url") or "").strip()
        start, end = _day(h.get("start_date")), _day(h.get("end_date"))
        items.append({
            "type": "event",
            "title": title,
            "company": h.get("organization_name") or "Devpost",
            "location": "Online" if "online" in str(loc).lower() else str(loc),
            "link": link,
            "duration": f"{start} to {end}" if start and end else start,
            "stipend": None,
            "deadline": _day(h.get("submissions_close_at") or h.get("registration_close_date")),
            "logo": "https:" + thumb if thumb.startswith("//") else (thumb or None),
            "is_free": None,
            "category": "Hackathon",
            "source": "devpost",
        })
    return items


def codeforces():
    data = get("https://codeforces.com/api/contest.list?gym=false", as_json=True)
    if data.get("status") != "OK":
        return []
    items = []
    for c in data.get("result", [])[:40]:
        if c.get("phase") != "BEFORE":
            continue
        start = datetime.fromtimestamp(c["startTimeSeconds"], tz=timezone.utc)
        if start.date() < date.today():
            continue
        items.append({
            "type": "event",
            "title": clean(c.get("name") or ""),
            "company": "Codeforces",
            "location": "Online",
            "link": f"https://codeforces.com/contests/{c['id']}",
            "duration": start.date().isoformat(),
            "stipend": None,
            "deadline": start.date().isoformat(),
            "logo": None,
            "is_free": True,
            "category": "Coding Contest",
            "source": "codeforces",
        })
        if len(items) >= 15:
            break
    return items


def mlh():
    """Major League Hacking season calendar. Each card is a schema.org Event, so
    the data is read straight from its microdata. Keeps India + online events."""
    year = date.today().year
    items, seen = [], set()
    for season in (str(year), str(year + 1)):
        try:
            soup = get(f"https://mlh.io/seasons/{season}/events", tag=f"mlh_{season}")
        except Exception as e:
            print(f"mlh[{season}] failed: {str(e)[:70]}")
            continue
        for card in soup.select('a[itemtype="https://schema.org/Event"]'):

            def prop(name):
                el = card.select_one(f'[itemprop="{name}"]')
                if not el:
                    return None
                for attr in ("content", "datetime", "src", "href"):
                    if el.get(attr):
                        return el[attr].strip()
                return clean(el.get_text()) or None

            # The only itemProp="name" in a card belongs to the hidden place
            # block; the event's own title is the card heading.
            title_el = card.select_one("h4")
            title = clean(title_el.get_text()) if title_el else ""
            link = prop("url") or ""
            if not (title and link) or link in seen:
                continue
            online = "Online" in (prop("eventAttendanceMode") or "")
            country = (prop("addressCountry") or "").upper()
            place_el = card.select_one('[itemprop="location"] [itemprop="name"]')
            place = clean(place_el.get_text()) if place_el else ""
            if not (online or country == "IN" or re.search(r"\bindia\b", place.lower())):
                continue
            start, end = _day(prop("startDate")), _day(prop("endDate"))
            seen.add(link)
            items.append({
                "type": "event",
                "title": title,
                "company": "MLH",
                "location": "Online" if online else (place or "India"),
                "link": link,
                "duration": f"{start} to {end}" if start and end else start,
                "stipend": None,
                "deadline": None,
                "logo": prop("image"),
                "is_free": {"true": True, "false": False}.get((prop("isAccessibleForFree") or "").lower()),
                "category": "Hackathon",
                "source": "mlh",
            })
    return items


def ctftime():
    """Upcoming security CTFs from CTFtime's public API (next 120 days)."""
    now = int(datetime.now(tz=timezone.utc).timestamp())
    data = get(f"https://ctftime.org/api/v1/events/?limit=50&start={now}&finish={now + 120 * 86400}",
               as_json=True)
    items = []
    for ev in data if isinstance(data, list) else []:
        title, link = clean(ev.get("title") or ""), ev.get("ctftime_url") or ""
        if not (title and link):
            continue
        organizers = ev.get("organizers") or []
        start, end = _day(ev.get("start")), _day(ev.get("finish"))
        items.append({
            "type": "event",
            "title": title,
            "company": clean(organizers[0].get("name")) if organizers else "CTFtime",
            "location": clean(ev.get("location") or "") or "Online",
            "link": link,
            "duration": f"{start} to {end}" if start and end else start,
            "stipend": None,
            "deadline": None,
            "logo": ev.get("logo") or None,
            "is_free": True,
            "category": "CTF",
            "source": "ctftime",
        })
        if len(items) >= 40:
            break
    return items


# --- Main --------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", type=int, default=2, help="Internshala pages per keyword")
    ap.add_argument("--details", type=int, default=0)
    ap.add_argument("--debug", action="store_true")
    args = ap.parse_args()

    items = []

    # Internships: interleave across keywords so the top of the feed is varied.
    keyword_pages = []
    for kw in DEFAULT_KEYWORDS:
        try:
            pages = internshala(kw, args.pages)
            keyword_pages.append(pages)
            print(f"internshala[{kw}]: {sum(len(p) for p in pages)}")
        except Exception as e:
            print(f"internshala[{kw}] failed: {e}")
    depth = max((len(p) for p in keyword_pages), default=0)
    for page in range(depth):
        items += interleave([p[page] for p in keyword_pages if page < len(p)])
    for name, fn in (("amazon", amazon),):
        try:
            got = fn()
            items += got
            print(f"{name}: {len(got)}")
        except Exception as e:
            print(f"{name} failed: {e}")

    # Events: interleave across city + category so the top of the feed is varied.
    event_groups = []
    for city in DEFAULT_CITIES:
        categories = ALLEVENTS_CATEGORIES[:3] if city == "online" else ALLEVENTS_CATEGORIES
        for category, _ in categories:
            try:
                got = allevents(city, category)
                event_groups.append(got)
                print(f"allevents[{city}/{category}]: {len(got)}")
            except Exception as e:
                print(f"allevents[{city}/{category}] failed: {e}")
        try:
            got = eventbrite(city)
            event_groups.append(got)
            print(f"eventbrite[{city}]: {len(got)}")
        except Exception as e:
            print(f"eventbrite[{city}] failed: {str(e)[:70]}")
    items += interleave(event_groups)
    for name, fn in (("devpost", devpost), ("codeforces", codeforces), ("mlh", mlh), ("ctftime", ctftime)):
        try:
            got = fn()
            items += got
            print(f"{name}: {len(got)}")
        except Exception as e:
            print(f"{name} failed: {str(e)[:70]}")

    # dedupe by link (keeps the first, highest-ranked occurrence)
    seen, unique = set(), []
    for it in items:
        if it["link"] and it["link"] not in seen:
            seen.add(it["link"])
            unique.append(it)
    if args.details:
        fetch_deadlines(unique, args.details)

    # Drop only the confidently-expired items (deadline already past, or an
    # event whose date is over). Unparseable dates are kept - we can't tell.
    fresh = []
    for it in unique:
        if it["type"] == "internship":
            if is_expired(deadline=parse_date(it.get("deadline"))):
                continue
        else:
            dur = it.get("duration") or ""
            if is_expired(end=parse_date(dur.split(" to ")[-1])):
                continue
        fresh.append(it)
    print(f"dropped {len(unique) - len(fresh)} expired items")
    unique = fresh

    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps({
        "updated": datetime.now().isoformat(),
        "count": len(unique), "items": unique,
    }, indent=1, ensure_ascii=False), encoding="utf-8")
    n_int = sum(1 for i in unique if i["type"] == "internship")
    per_source = {}
    for i in unique:
        per_source[i["source"]] = per_source.get(i["source"], 0) + 1
    logos = sum(1 for i in unique if i.get("logo"))
    print(f"wrote {OUT} with {len(unique)} items ({n_int} internships, {len(unique) - n_int} events)")
    print(f"per source: {per_source} | with logo: {logos}")


if __name__ == "__main__":
    main()
