"""Offline regression tests for the GAGETHER schedule importer."""
import json
import unittest
from datetime import date
from bs4 import BeautifulSoup
from sync_banners import extract_cards, extract_catalog_cards, catalog_entries

TODAY = date(2026, 12, 26)
URL = "https://gagether.wiki/en/games/nte"


def entry(name, **changes):
    row = {"gameId": "nte", "region": "global", "kind": "pickup", "poolType": "character",
           "pickupType": "new", "startDate": "2026-12-23", "endDate": "2027-01-13",
           "endAt": "2027-01-13T06:59:00+09:00",
           "pickupMembers": [{"name": {"en": name}, "type": "new", "role": "featured", "rarity": 5},
                             {"name": {"en": "Mint"}, "type": "unknown", "role": "rate-up", "rarity": 4}],
           "sourceUrl": "https://example.com/notice"}
    row.update(changes)
    return row


def page(entries, fmt="catalog-1", game="nte"):
    strings, shapes = [], []
    def index(table, item):
        if item not in table:
            table.append(item)
        return table.index(item)
    def encode(v):
        if v is None or isinstance(v, bool): return v
        if isinstance(v, str): return index(strings, v)
        if isinstance(v, int): return [-2, v]
        if isinstance(v, list): return [-1, *map(encode, v)]
        if isinstance(v, dict): return [index(shapes, list(v)), *map(encode, v.values())]
        raise TypeError(v)
    value = encode({"entries": entries})
    catalog = {"format": fmt, "strings": strings, "shapes": shapes, "value": value}
    frame = ["$", "$L18", None, {"initialGameId": game, "initialCatalog": catalog}]
    return '<script>bootstrap.rsc.push(' + json.dumps('1a:' + json.dumps(frame)) + ')</script>'


class CatalogTests(unittest.TestCase):
    def parse(self, rows):
        return extract_catalog_cards(BeautifulSoup(page(rows), "html.parser"), "nte", URL, TODAY)

    def test_exact_paris_end_and_upcoming(self):
        out = self.parse([entry("Nitsa"), entry("Upcoming", startDate="2027-01-13", endAt=None, endDate="2027-02-02")])
        self.assertEqual([(x["name"], x["start"], x["end"]) for x in out],
                         [("Nitsa", "2026-12-23", "2027-01-12"), ("Upcoming", "2027-01-13", "2027-02-02")])
        self.assertTrue(all(not x["verified"] for x in out))

    def test_ignore_wrong_pool_and_unconfirmed_dates(self):
        rows = [entry("Weapon", kind="weapon"), entry("Region", region="kr"),
                entry("Historical", startDate="2026-10-01", endDate="2026-10-20", endAt=None),
                entry("No date", endDate=None, endAt=None),
                entry("Choice", pickupMembers=[{"name": {"en": "Choice"}, "type": "rerun", "role": "candidate"}]),
                entry("Mixed", pickupType="mixed"), entry("Wrong game", gameId="zzz"),
                entry("Nitsa"), entry("Nitsa")]
        self.assertEqual([x["name"] for x in self.parse(rows)], ["Nitsa"])

    def test_conflicting_dates_fail_closed(self):
        with self.assertRaises(ValueError):
            self.parse([entry("Nitsa"), entry("Nitsa", endAt="2027-01-14T06:59:00+09:00")])

    def test_unknown_format(self):
        with self.assertRaises(ValueError):
            catalog_entries(BeautifulSoup(page([entry("Nitsa")], fmt="future"), "html.parser"), "nte")

    def test_genshin_date_only_and_english_source(self):
        row = entry("Danica", gameId="genshin", startDate="2026-12-16", endAt=None,
                    endDate="2027-01-05", localizationSources={"en": "https://example.com/en"})
        result = extract_catalog_cards(BeautifulSoup(page([row], game="genshin"), "html.parser"),
                                       "genshin", URL, TODAY)
        self.assertEqual([(x["name"], x["end"], x["source"]) for x in result],
                         [("Danica", "2027-01-05", "https://example.com/en")])

    def test_legacy_html_still_works(self):
        html = '<main class="main-content"><article class="pickup-card"><span class="kind-badge">Characters</span><h3>Example</h3><div class="entry-bottom">2026-12-16 — 2027-01-05</div></article></main>'
        self.assertEqual([x["name"] for x in extract_cards(html, "genshin", URL)], ["Example"])


if __name__ == "__main__":
    unittest.main()
