# /// script
# requires-python = ">=3.11"
# dependencies = ["beautifulsoup4>=4.12,<5", "icalendar>=6,<7"]
# ///
"""Collect events from the sites in sites.toml and write RSS and iCal feeds."""
import hashlib
import html
import json
import re
import sys
import tomllib
import urllib.request
from datetime import date, datetime, time, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from time import sleep
from urllib.parse import urljoin
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
from icalendar import Calendar, Event, vRecur

ROOT = Path(__file__).parent
OUT = ROOT / "public"
STATE = ROOT / "state.json"
TZ = ZoneInfo("Europe/Amsterdam")
DAYS = ["maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag", "zondag"]
MONTHS = ["januari", "februari", "maart", "april", "mei", "juni", "juli",
          "augustus", "september", "oktober", "november", "december"]
DAY_RE = "|".join(DAYS)
DATE_RE = re.compile(rf"(?:({DAY_RE})\b\D*?)?\b(\d{{1,2}})\s+({'|'.join(MONTHS)})\b(?:\s+(\d{{4}}))?", re.I)
WEEKLY_RE = re.compile(rf"\b(?:iedere|elke)\s+({DAY_RE})\b", re.I)
TIME_RE = re.compile(r"\b([01]?\d|2[0-3])[.:]([0-5]\d)\b")
START_RE = re.compile(TIME_RE.pattern + r"\s*(?:uur)?\s*(?:start|aanvang)", re.I)


# ---------- helpers ----------

def fetch(url):
    # A plain, honest name: De Brauerij's server drops scripts that claim to be "Mozilla".
    req = urllib.request.Request(url, headers={"User-Agent": "event-feeds/1.0"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=45) as r:
                return r.read()
        except OSError:
            if attempt == 2:
                raise
            sleep(5 * (attempt + 1))


def clean(text):
    return re.sub(r"\s+", " ", text or "").strip()


def shorten(text, limit=300):
    text = clean(text)
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


def make_event(site, title, start, end=None, url=None, description="", uid=None, rrule=None, location=None):
    if not end:
        end = start + (timedelta(hours=2) if isinstance(start, datetime) else timedelta(days=1))
    # A weekly event keeps one id; a dated one is identified by its day and title.
    key = uid or f"{'weekly' if rrule else start.isoformat()[:10]}|{title.lower()}"
    return {
        "id": f"{site['id']}-{hashlib.sha1(key.encode()).hexdigest()[:16]}",
        "site": site["id"], "title": title, "start": start.isoformat(), "end": end.isoformat(),
        "url": url or site["url"], "description": shorten(description),
        "location": location or site.get("location", site["name"]), "rrule": rrule,
    }


def parse_when(value):
    return datetime.fromisoformat(value) if "T" in value else date.fromisoformat(value)


def local(value):
    """Dates stay dates; datetimes become Amsterdam time."""
    if isinstance(value, datetime):
        return value.replace(tzinfo=TZ) if value.tzinfo is None else value.astimezone(TZ)
    return value


def dutch_when(text, today):
    """'Zondag 10 januari, 15.00 uur' -> (start, end, rrule), or None if there is no date."""
    text = clean(text)
    weekly, dated = WEEKLY_RE.search(text), DATE_RE.search(text)
    if weekly:
        ahead = (DAYS.index(weekly[1].lower()) - today.weekday()) % 7
        day, rrule = today + timedelta(days=ahead), "FREQ=WEEKLY"
    elif dated:
        day, rrule = resolve_year(dated, today), None
        if day is None:
            raise ValueError(f"impossible date: {text!r}")
    else:
        return None
    started = START_RE.search(text)
    times = [time(int(h), int(m)) for h, m in TIME_RE.findall(text)]
    if not times:
        return day, None, rrule
    first = time(int(started[1]), int(started[2])) if started else times[0]
    start, end = datetime.combine(day, first, TZ), None
    span = re.search(TIME_RE.pattern + r"\s*(?:uur)?\s*(?:tot|-|–)\s*" + TIME_RE.pattern + r"(?!\s*(?:uur)?\s*(?:start|aanvang))", text, re.I)
    if span:
        end = datetime.combine(day, time(int(span[3]), int(span[4])), TZ)
        if end <= start:
            end += timedelta(days=1)
    return start, end, rrule


def resolve_year(match, today):
    """Sites often leave out the year: use the one closest to today, letting the weekday decide."""
    weekday, day, month, year = match.groups()
    options = []
    for y in [int(year)] if year else [today.year - 1, today.year, today.year + 1]:
        try:
            options.append(date(y, MONTHS.index(month.lower()) + 1, int(day)))
        except ValueError:
            pass
    if weekday and not year:
        options = [d for d in options if DAYS[d.weekday()] == weekday.lower()] or options
    # Prefer upcoming dates; allow a month back for events not yet taken off the page.
    recent = [d for d in options if d >= today - timedelta(days=31)]
    return min(recent or options, key=lambda d: abs(d - today), default=None)


# ---------- one reader per site type ----------

def read_ical(site, body, today):
    for item in Calendar.from_ical(body).walk("VEVENT"):
        if not item.get("DTSTART"):
            continue
        end, rrule = item.get("DTEND"), item.get("RRULE")
        yield make_event(
            site, clean(html.unescape(str(item.get("SUMMARY", "")))), local(item["DTSTART"].dt),
            end=local(end.dt) if end else None, url=str(item.get("URL") or "") or None,
            description=html.unescape(str(item.get("DESCRIPTION", ""))),
            uid=str(item.get("UID") or "") or None, rrule=rrule.to_ical().decode() if rrule else None)


def read_html(site, body, today):
    soup = BeautifulSoup(body, "html.parser")
    for br in soup.find_all("br"):
        br.replace_with(" \n")
    for block in soup.select(site["block"]):
        # The date can be spread over several headings, so read them together.
        heading = " ".join(e.get_text(" ") for e in block.select(site["date"]))
        try:
            when = dutch_when(heading, today)
        except ValueError as error:
            print(f"  ! skipped: {error}", file=sys.stderr)
            continue
        titles = [e for e in block.select(site["title"]) if clean(e.get_text())]
        if not when or not titles:
            continue
        lines = [clean(line) for line in titles[0].get_text().split("\n")]
        start, end, rrule = when
        more = block.select_one(site["description"]) if site.get("description") else None
        links = block.select(site.get("link", "a[href^=http]"))
        link = next((a for a in links if re.search(site.get("link_text", r"\S"), a.get_text(), re.I)), None)
        yield make_event(
            site, " – ".join(line for line in lines if line), start, end=end, rrule=rrule,
            url=urljoin(site["url"], link["href"]) if link else None,
            description=more.get_text(" ") if more else "")


def read_jsonld(site, body, today):
    def walk(node):
        if isinstance(node, list):
            for child in node:
                yield from walk(child)
        elif isinstance(node, dict):
            kinds = node.get("@type", [])
            if any(str(k).endswith("Event") for k in ([kinds] if isinstance(kinds, str) else kinds)) and node.get("startDate"):
                yield node
            else:
                for child in node.values():
                    yield from walk(child)

    for script in BeautifulSoup(body, "html.parser").find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except ValueError:
            continue
        for node in walk(data):
            end = node.get("endDate")
            about = BeautifulSoup(html.unescape(node.get("description") or ""), "html.parser").get_text(" ")
            yield make_event(
                site, clean(html.unescape(node.get("name", ""))), local(parse_when(node["startDate"])),
                end=local(parse_when(end)) if end else None,
                url=urljoin(site["url"], node["url"]) if isinstance(node.get("url"), str) else None, description=about)


READERS = {"ical": read_ical, "html": read_html, "jsonld": read_jsonld}


# ---------- output ----------

def is_upcoming(event, today):
    if event["rrule"]:
        until = re.search(r"UNTIL=(\d{8})", event["rrule"])
        return not until or until[1] >= today.strftime("%Y%m%d")
    end = parse_when(event["end"])
    return (end.date() if isinstance(end, datetime) else end - timedelta(days=1)) >= today


def when_text(event):
    start = parse_when(event["start"])
    day = f"{DAYS[start.weekday()]} {start.day} {MONTHS[start.month - 1]} {start.year}"
    if event["rrule"] == "FREQ=WEEKLY":
        day = f"iedere {DAYS[start.weekday()]}"
    return f"{day}, {start:%H:%M}" if isinstance(start, datetime) else day


def write_ics(path, name, events):
    cal = Calendar()
    cal.add("prodid", "-//event-feeds//NL")
    cal.add("version", "2.0")
    cal.add("x-wr-calname", name)
    for e in events:
        item = Event()
        item.add("uid", f"{e['id']}@event-feeds")
        item.add("dtstamp", datetime.fromisoformat(e["first_seen"]))
        item.add("summary", e["title"])
        item.add("dtstart", local(parse_when(e["start"])))
        item.add("dtend", local(parse_when(e["end"])))
        item.add("location", e["location"])
        item.add("description", f"{e['description']}\n\n{e['url']}".strip())
        item.add("url", e["url"])
        if e["rrule"]:
            item.add("rrule", vRecur.from_ical(e["rrule"]))
        cal.add_component(item)
    cal.add_missing_timezones()
    path.write_bytes(cal.to_ical())


def write_rss(path, name, link, events, names):
    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")
    for tag, text in [("title", name), ("link", link), ("description", f"Agenda: {name}"), ("language", "nl")]:
        ET.SubElement(channel, tag).text = text
    for e in sorted(events, key=lambda e: (e["first_seen"], e["start"]), reverse=True):
        item = ET.SubElement(channel, "item")
        ET.SubElement(item, "title").text = f"{e['title']} – {when_text(e)} ({names[e['site']]})"
        ET.SubElement(item, "link").text = e["url"]
        ET.SubElement(item, "guid", isPermaLink="false").text = e["id"]
        # The date it was first noticed, so readers show new announcements as new.
        ET.SubElement(item, "pubDate").text = format_datetime(datetime.fromisoformat(e["first_seen"]))
        ET.SubElement(item, "category").text = names[e["site"]]
        ET.SubElement(item, "description").text = html.escape(
            f"{when_text(e)}, {e['location']}. {e['description']}", quote=False)
    ET.indent(rss)
    ET.ElementTree(rss).write(path, encoding="utf-8", xml_declaration=True)


def write_index(path, sites, events, names):
    esc = html.escape
    feeds = "".join(f'<li>{esc(n)}: <a href="{i}.xml">RSS</a> · <a href="{i}.ics">agenda (iCal)</a></li>'
                    for i, n in [("all", "Alles"), *((s["id"], s["name"]) for s in sites)])
    rows = "".join(f'<li>{esc(when_text(e))}: <a href="{esc(e["url"])}">{esc(e["title"])}</a> ({esc(names[e["site"]])})</li>'
                   for e in events)
    path.write_text(
        '<!doctype html><html lang="nl"><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
        '<title>Agenda</title><link rel="alternate" type="application/rss+xml" title="Agenda" href="all.xml">'
        '<style>:root{color-scheme:light dark}body{font:16px/1.6 system-ui;max-width:44rem;margin:2rem auto;padding:0 1rem}</style>'
        f"<h1>Agenda</h1><h2>Feeds</h2><ul>{feeds}</ul><h2>Binnenkort</h2><ul>{rows}</ul></html>", encoding="utf-8")


def main():
    sites = tomllib.loads((ROOT / "sites.toml").read_text(encoding="utf-8"))["site"]
    old = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {"events": []}
    seen = {e["id"]: e["first_seen"] for e in old["events"]}
    now = datetime.now(timezone.utc).replace(microsecond=0)
    today = now.astimezone(TZ).date()
    events, failed = {}, []
    for site in sites:
        previous = [e for e in old["events"] if e["site"] == site["id"]]
        try:
            found = list(READERS[site["type"]](site, fetch(site["url"]), today))
            if not found and any(is_upcoming(e, today) for e in previous):
                raise ValueError("no events found, but there were some last time; did the page change?")
            print(f"{site['name']}: {len(found)} events")
        except Exception as error:  # one broken site must not take down the others
            print(f"{site['name']}: FAILED, keeping previous events: {error!r}", file=sys.stderr)
            failed.append(site["id"])
            found = previous
        for e in found:
            if is_upcoming(e, today):
                events[e["id"]] = {**e, "first_seen": seen.get(e["id"], now.isoformat())}
    events = sorted(events.values(), key=lambda e: (e["start"], e["title"]))

    OUT.mkdir(exist_ok=True)
    names = {s["id"]: s["name"] for s in sites}
    for site in [None, *sites]:
        mine = [e for e in events if site is None or e["site"] == site["id"]]
        stem, name = (site["id"], site["name"]) if site else ("all", "Agenda")
        write_ics(OUT / f"{stem}.ics", name, mine)
        write_rss(OUT / f"{stem}.xml", name, urljoin((site or sites[0])["url"], "/"), mine, names)
    write_index(OUT / "index.html", sites, events, names)
    # "month" changes the file at least monthly: GitHub pauses schedules in inactive repositories.
    STATE.write_text(json.dumps({"month": f"{today:%Y-%m}", "events": events}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
