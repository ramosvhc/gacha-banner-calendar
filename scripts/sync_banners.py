#!/usr/bin/env python3
"""Refresh the timeline and subscription feed from public banner schedules."""

import json
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "banners.json"
SNAPSHOT = DATA.with_suffix(".js")
ICS = ROOT / "banners.ics"
GAMES = {
    "genshin": "Genshin Impact",
    "nte": "Neverness to Everness",
    "zzz": "Zenless Zone Zero",
}
PARIS = ZoneInfo("Europe/Paris")
PRYDWEN_ZENLESS = "https://www.prydwen.gg/zenless/banners"
DATE_RANGE = re.compile(r"(20\d{2}-\d{2}-\d{2})\s*[—–-]\s*(20\d{2}-\d{2}-\d{2})")
NTE_END_TIME = re.compile(r"\b(\d{1,2}):(\d{2})\s*(KST|JST|(?:UTC|GMT)\s*\+0?8(?::00)?)\b", re.I)


def nte_paris_end(card, end):
    # For timed NTE notices, the day shown in the schedule card can be the Asian date.
    match = NTE_END_TIME.search(card.get_text(" ", strip=True))
    if not match:
        return end
    hour, minute, zone = match.groups()
    offset = 9 if zone.upper() in ("KST", "JST") else 8
    closing = datetime(end.year, end.month, end.day, int(hour), int(minute),
                       tzinfo=timezone(timedelta(hours=offset)))
    return closing.astimezone(PARIS).date()


def banner_record(game, name, start, end, source):
    slug = re.sub(r"[^\w]+", "-", name.casefold()).strip("-").replace("_", "-")
    if not slug or not 0 <= (end - start).days <= 90:
        return None
    return {
        "id": f"{game}-{slug}-{start.isoformat()}", "game": game, "name": name,
        "start": start.isoformat(), "end": end.isoformat(),
        "source": source, "verified": False,
    }


# GAGETHER now embeds its schedule in a server-rendered, dictionary-compressed
# catalog rather than the old pickup-card HTML. Decode JSON only; never execute
# the page's scripts. The format is versioned, so fail closed on unknown shapes.
RSC_CATALOG_CHUNK = re.compile(r'\.rsc\.push\((".*")\)\s*;?$', re.S)


def decode_catalog(catalog):
    if catalog.get("format") != "catalog-1":
        raise ValueError("Unsupported GAGETHER catalog format")
    strings, shapes = catalog["strings"], catalog["shapes"]

    def decode(value):
        if value is None or isinstance(value, (bool, str)):
            return value
        if isinstance(value, int) and 0 <= value < len(strings):
            return strings[value]
        if not isinstance(value, list) or not value or type(value[0]) is not int:
            raise ValueError("Invalid GAGETHER catalog value")
        tag, *items = value
        if tag == -1:
            return [decode(item) for item in items]
        if tag == -2 and len(items) == 1 and type(items[0]) in (int, float):
            return items[0]
        if 0 <= tag < len(shapes):
            keys = shapes[tag]
            return dict(zip(keys, map(decode, items), strict=True))
        raise ValueError("Invalid GAGETHER catalog shape")

    return decode(catalog["value"])


def catalog_entries(soup, game):
    for script in soup.find_all("script"):
        text = script.get_text()
        if "initialCatalog" not in text:
            continue
        match = RSC_CATALOG_CHUNK.search(text)
        if not match:
            continue
        try:
            payload = json.loads(match[1])
            _, separator, body = payload.partition(":")
            if not separator:
                continue
            frame = json.loads(body)
            if not isinstance(frame, list) or len(frame) != 4:
                continue
            props = frame[3]
            if not isinstance(props, dict) or props.get("initialGameId") != game:
                continue
            catalog = props.get("initialCatalog")
            if not isinstance(catalog, dict):
                continue
            entries = decode_catalog(catalog)["entries"]
            if not isinstance(entries, list):
                raise ValueError("Invalid GAGETHER catalog entries")
            return entries
        except (KeyError, TypeError, IndexError, ValueError) as error:
            raise ValueError("Could not read GAGETHER catalog") from error
    return []


def catalog_day(entry, side, game):
    # Date-only notices describe the game calendar; do not invent times.
    # For exact NTE closing instants, convert to Paris before taking the date.
    explicit = entry.get(side + "Date")
    timed = entry.get(side + "At")
    if timed and side == "end" and game == "nte":
        instant = datetime.fromisoformat(timed.replace("Z", "+00:00"))
        if instant.tzinfo is None:
            raise ValueError("Missing NTE closing time zone")
        return instant.astimezone(PARIS).date()
    if explicit:
        return date.fromisoformat(explicit)
    if timed:
        instant = datetime.fromisoformat(timed.replace("Z", "+00:00"))
        return instant.date()
    raise ValueError("Banner date not announced")


def extract_catalog_cards(soup, game, url, today):
    records = {}
    for entry in catalog_entries(soup, game):
        if (not isinstance(entry, dict) or entry.get("gameId") != game
                or entry.get("region") != "global" or entry.get("kind") != "pickup"
                or entry.get("poolType") != "character"
                or entry.get("pickupType") not in ("new", "rerun")):
            continue
        # A single featured limited character, not the four-star rate-ups,
        # weapon boards or selectable/multi-character pools. A legacy single
        # featured member may omit its role, but must actually be new/rerun.
        members = entry.get("pickupMembers") or []
        if not isinstance(members, list):
            continue
        if any(m.get("role") == "candidate" for m in members if isinstance(m, dict)):
            continue
        featured = [m for m in members if isinstance(m, dict)
                    and m.get("role") in (None, "featured")
                    and m.get("type") in ("new", "rerun")
                    and m.get("rarity") != 4]
        if len(featured) != 1:
            continue
        localized_name = featured[0].get("name")
        name = localized_name.get("en") if isinstance(localized_name, dict) else None
        if not isinstance(name, str) or not name.strip():
            continue
        try:
            start, end = (catalog_day(entry, side, game) for side in ("start", "end"))
        except (TypeError, ValueError):
            continue
        # The live catalog contains historical aggregates as well. Preserve
        # the already saved historical rows instead of importing them again.
        if end < today:
            continue
        localized_sources = entry.get("localizationSources")
        source = localized_sources.get("en") if isinstance(localized_sources, dict) else None
        source = source or entry.get("sourceUrl")
        if not isinstance(source, str) or not source.startswith("https://"):
            source = url
        banner = banner_record(game, name.strip(), start, end, source)
        if banner:
            previous = records.get(banner["id"])
            if previous and previous["end"] != banner["end"]:
                raise ValueError("Conflicting dates in GAGETHER catalog")
            records[banner["id"]] = banner
    return list(records.values())


def extract_cards(html, game, url):
    soup = BeautifulSoup(html, "html.parser")
    records = {}
    closing_days = {}
    current = []

    def add_banner(name, start, end, source):
        banner = banner_record(game, name, start, end, source)
        if banner:
            records[banner["id"]] = banner

    for card in soup.select(".main-content article.pickup-card"):
        kind = card.select_one(".kind-badge")
        if not kind or kind.get_text(strip=True) != "Characters":
            continue
        if card.select_one(".selection-summary"):
            continue
        heading = card.find(["h3", "h4"])
        footer = card.select_one(".entry-bottom")
        dates = DATE_RANGE.search(footer.get_text(" ", strip=True)) if footer else None
        if not heading or not dates:
            continue
        start, end = map(date.fromisoformat, dates.groups())
        link = card.select_one(".entry-document-link[href]")
        source = urljoin(url, link["href"]) if link else url
        current.append((heading.get_text(" ", strip=True), start, end, source))
        if game == "nte" and NTE_END_TIME.search(card.get_text(" ", strip=True)):
            closing_days[start, end] = nte_paris_end(card, end)

    # The upcoming rail supplies start/end days and only lists featured characters.
    for card in soup.select(".upcoming-pickups article.upcoming-card"):
        name = card.select_one(".upcoming-name")
        start = card.select_one(".upcoming-start b")
        end = card.select_one(".upcoming-end time[datetime]")
        labels = card.select_one(".upcoming-labels")
        if not (name and start and end) or (labels and "Choose" in labels.get_text(" ", strip=True)):
            continue
        start_text = start.get_text(strip=True).replace(".", "-")
        if not re.fullmatch(r"20\d{2}-\d{2}-\d{2}", start_text):
            continue
        add_banner(name.get_text(" ", strip=True), date.fromisoformat(start_text),
                   date.fromisoformat(end["datetime"]), url)

    # A current card has precedence when the same banner appears in both sections.
    for name, start, end, source in current:
        add_banner(name, start, closing_days.get((start, end), end), source)
    if not records:
        return extract_catalog_cards(soup, game, url, datetime.now(PARIS).date())
    return list(records.values())


def extract_prydwen_cards(html, game, url):
    soup = BeautifulSoup(html, "html.parser")
    records = []
    for card in soup.select('article[data-banner-card][data-category="character"]'):
        if card.get("data-section") not in ("current", "next", "upcoming"):
            continue
        heading = card.select_one(".banner-name")
        timer = card.select_one("[data-banner-timer][data-start-eu][data-end-eu]")
        if not heading or not timer or timer.get("data-unann-eu"):
            continue
        try:
            opening = datetime.fromisoformat(timer["data-start-eu"])
            closing = datetime.fromisoformat(timer["data-end-eu"])
        except ValueError:
            continue
        if not opening.tzinfo or not closing.tzinfo:
            continue
        banner = banner_record(game, heading.get_text(" ", strip=True),
                               opening.astimezone(PARIS).date(),
                               closing.astimezone(PARIS).date(), url)
        if banner:
            records.append(banner)
    return records


def fetch_game(session, game, source, today):
    sources = [(source, extract_cards)]
    if game == "zzz":
        sources.append((PRYDWEN_ZENLESS, extract_prydwen_cards))
    records = {}
    failures = 0
    for url, parse in sources:
        try:
            response = session.get(url, timeout=(8, 20))
            response.raise_for_status()
            found = parse(response.content, game, url)
            if not any(date.fromisoformat(banner["end"]) >= today for banner in found):
                raise ValueError("No current or upcoming character dates found")
        except (requests.RequestException, ValueError) as error:
            failures += 1
            print(f"WARNING {game} ({url}): {error}", file=sys.stderr)
            continue
        for banner in found:
            # The dedicated EU schedule takes precedence for matching Zenless cards.
            records[banner["id"]] = banner
    return records.values(), failures


def ics_escape(value):
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def calendar_bytes(banners, last_changed):
    stamp = datetime.fromisoformat(last_changed).strftime("%Y%m%dT%H%M%SZ")
    output = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Gacha Banner Calendar//EN",
              "CALSCALE:GREGORIAN", "METHOD:PUBLISH", "X-WR-CALNAME:Gacha Banner Calendar",
              "X-WR-TIMEZONE:Europe/Paris"]
    for banner in banners:
        start = date.fromisoformat(banner["start"])
        end = date.fromisoformat(banner["end"]) + timedelta(days=1)
        title = GAMES[banner["game"]] + " — " + banner["name"]
        description = "Calendar dates only. Check opening and closing times in game. Source: " + banner["source"]
        output += ["BEGIN:VEVENT", f"UID:{banner['id']}@gacha-banner-calendar",
                   f"DTSTAMP:{stamp}", f"LAST-MODIFIED:{stamp}",
                   f"DTSTART;VALUE=DATE:{start:%Y%m%d}", f"DTEND;VALUE=DATE:{end:%Y%m%d}",
                   f"SUMMARY:{ics_escape(title)}", f"DESCRIPTION:{ics_escape(description)}",
                   f"URL:{banner['source']}", "END:VEVENT"]
    output.append("END:VCALENDAR")

    # RFC 5545 folds content lines at 75 bytes, including the continuation space.
    lines = []
    for line in output:
        current = ""
        for char in line:
            if len((current + char).encode("utf-8")) > 75:
                lines.append(current)
                current = " "
            current += char
        lines.append(current)
    return ("\r\n".join(lines) + "\r\n").encode("utf-8")


def replace_file(path, contents):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_bytes(contents)
    temporary.replace(path)


def run():
    data = json.loads(DATA.read_text("utf-8"))
    existing = {banner["id"]: banner for banner in data["banners"]}
    now = datetime.now(timezone.utc)
    stamp = now.isoformat(timespec="seconds").replace("+00:00", "Z")
    today = now.astimezone(PARIS).date()
    successful = set()

    with requests.Session() as session:
        session.headers["User-Agent"] = "BannerAtlas/1.0 (public banner calendar)"
        session.mount("https://", HTTPAdapter(max_retries=Retry(
            total=2, backoff_factor=1, status_forcelist=[429, 500, 502, 503, 504],
            respect_retry_after_header=False,
        )))
        for game in GAMES:
            found, failures = fetch_game(session, game, data["sources"][game], today)
            if not found:
                data["status"][game] = "ERROR: Showing last saved dates"
                continue

            for banner in found:
                previous = existing.get(banner["id"])
                if previous and previous["end"] == banner["end"] and previous.get("verified"):
                    banner = previous
                existing[banner["id"]] = banner
            status = "PARTIAL" if failures else "OK"
            data["status"][game] = f"{status}: {len(found)} banners fetched"
            successful.add(game)
            print(f"{status} {game}: " + ", ".join(
                f"{banner['name']} ({banner['start']} to {banner['end']})" for banner in found
            ))

    cutoff = today - timedelta(days=120)
    items = sorted(
        (banner for banner in existing.values()
         if banner["game"] not in successful or date.fromisoformat(banner["end"]) >= cutoff),
        key=lambda banner: (banner["start"], banner["game"], banner["name"]),
    )
    if items != data["banners"]:
        data["last_changed"] = stamp
    data["banners"] = items
    data["last_checked"] = stamp

    serialized = json.dumps(data, ensure_ascii=False, indent=2)
    feed = calendar_bytes(items, data["last_changed"])
    replace_file(ICS, feed)
    replace_file(SNAPSHOT, (f"globalThis.bannerSnapshot = {serialized};\n").encode("utf-8"))
    replace_file(DATA, (serialized + "\n").encode("utf-8"))
    return int(not successful)


if __name__ == "__main__":
    raise SystemExit(run())
