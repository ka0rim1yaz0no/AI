import json
import os
import unittest
from unittest.mock import patch

import auction_sale_sources as auction
from sources import SourceHTTPError


RECORD = auction.CREALITY
LISTING = "https://www.govdeals.com/en/asset/301/29250"
STAMP = "2026-12-08T12:00:00+00:00"
TITLE = "Creality Ender-3 V2 3D Printer"


def publisher_record(*, record=RECORD, status="Sold for", title=TITLE, price=44, geography="Ohio", state="OH"):
    product = {"@type": "Product", "name": title, "url": record, "offers": {
        "@type": "Offer", "price": price, "priceCurrency": "USD", "url": LISTING,
        "availability": "https://schema.org/SoldOut", "priceValidUntil": "2026-11-30",
        "availableAtOrFrom": {"name": f"Toledo, {state}"}}}
    return f'''<script type="application/ld+json">{json.dumps([product])}</script>
       <main><div class="cv"><h1>Search Government Auctions - {title}</h1>
       <p class="live"><a href="#sale">{status}: $44</a></p><p class="live">Archived sale</p>
       <div class="cv-tw"><table class="cv-t"><tbody>
       <tr><th>{status}</th><td><b>$44</b></td></tr>
       <tr><th>Sale closed</th><td>Monday, November 30, 2026</td></tr>
       <tr><th>Location</th><td><a href="/government-auctions/{geography.lower()}/toledo">Toledo</a>,
       <a href="/government-auctions/{geography.lower()}">{geography}</a></td></tr>
       <tr><th>Sold on</th><td>GovDeals</td></tr></tbody></table></div>
       <p><a class="cv-go" href="{LISTING}">See the original listing on GovDeals</a></p>
       </div></main>'''


class AuctionSaleSourcesTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"AISSISTLY_OFFLINE": "0"}))

    def fetch(self, body, subject="Creality Ender-3 V2", stamp=STAMP):
        with patch.object(auction, "read_public", side_effect=[("text/plain", "User-agent: *\nDisallow: /api/"),
                                                                 ("text/html", body)]) as fetch:
            result = auction.lookup_auction_sales(subject, "CN_US", as_of=stamp)
        self.assertEqual([call.args[0] for call in fetch.call_args_list],
                         [auction.ROBOTS_URL, auction._record_url(subject, "CN_US")])
        return result

    def test_closed_auction_preserves_basis_age_condition_and_original_link(self):
        result = self.fetch(publisher_record())
        self.assertEqual(result["attempts"][0]["status"], "opened")
        row, = result["rows"]
        self.assertEqual((row["label"], row["priceRole"], row["amount"]),
                         ("Closed-auction hammer price", "auction-archive-hammer", "44.00"))
        self.assertEqual((row["location"], row["observationDate"], row["checkedAt"]), ("Toledo, Ohio", "2026-11-30", STAMP))
        self.assertEqual((row["recordUrl"], row["listingUrl"]), (RECORD, LISTING))
        self.assertIn("1 printer", row["quantity"])
        self.assertIn("Used", row["condition"])
        self.assertIn("buyer premium", row["conditions"])
        self.assertTrue(row["displayOnly"])
        self.assertFalse(row["useForCost"])

    def test_link_supports_another_category_without_equating_lot_to_item(self):
        record = auction.ORIGIN + "/sold/granberg-portable-sawmill-ef1218ca1e8a"
        result = self.fetch(publisher_record(record=record, title="Granberg Portable Sawmill"), subject=record)
        row, = result["rows"]
        self.assertEqual((row["variant"], row["quantity"], row["unit"]),
                         ("Granberg Portable Sawmill", "1 auction lot (item count unpublished)", "USD per auction lot"))
        self.assertIn("unpublished", row["condition"])

    def test_rejects_last_bid_even_if_data_has_a_price_and_soldout_flag(self):
        result = self.fetch(publisher_record(status="Last bid"))
        self.assertFalse(result["rows"])
        self.assertIn("did not verify", result["reason"])

    def test_prior_archive_disagreement_withholds_the_number(self):
        result = self.fetch(publisher_record(record=auction.POLYMAKER), subject=auction.POLYMAKER)
        self.assertFalse(result["rows"])
        self.assertIn("last observed bid", result["reason"])
        self.assertEqual(result["attempts"][0]["listingUrl"], "https://www.govdeals.com/en/asset/2880/30515")

    def test_discovery_reads_only_exact_usable_archive_links_and_exact_titles(self):
        record = auction.ORIGIN + "/sold/granberg-portable-sawmill-ef1218ca1e8a"
        subject = "Granberg Portable Sawmill"
        with patch.object(auction, "discover", return_value=[LISTING, record]) as search, \
                patch.object(auction, "read_public", side_effect=[("text/plain", "User-agent: *\nDisallow: /api/"),
                    ("text/html", publisher_record(record=record, title=subject))]) as fetch:
            result = auction.discover_auction_sales(subject, "CN_US", as_of=STAMP)
        self.assertEqual(result["rows"][0]["variant"], subject)
        self.assertEqual(search.call_args.kwargs, {"limit": 2})
        self.assertNotIn(LISTING, [call.args[0] for call in fetch.call_args_list])

        with patch.object(auction, "discover", return_value=[record]), \
                patch.object(auction, "read_public", side_effect=[("text/plain", "User-agent: *\nDisallow: /api/"),
                    ("text/html", publisher_record(record=record, title=subject + " Replacement Blade"))]):
            result = auction.discover_auction_sales(subject, "CN_US", as_of=STAMP)
        self.assertFalse(result["rows"])
        self.assertIn("exact model", result["reason"])

    def test_rejects_mismatched_amount_product_geography_and_future_close(self):
        for body, stamp in [(publisher_record(price=80), STAMP),
                            (publisher_record(title="Creality Ender-3 V2 Neo 3D Printer"), STAMP),
                            (publisher_record(geography="Ontario", state="ON"), STAMP),
                            (publisher_record(geography="Indiana"), STAMP),
                            (publisher_record(), "2026-11-20T12:00:00+00:00")]:
            with self.subTest(body=body, stamp=stamp):
                result = self.fetch(body, stamp=stamp)
                self.assertEqual(result["rows"], [])
                self.assertEqual(result["attempts"][0]["status"], "unavailable")

    def test_only_exact_ux_origin_and_variant_qualify(self):
        for subject in ("3D printer", "Creality Ender-3 V2 Neo", RECORD + "?id=1",
                        RECORD.replace("uxsearch.app", "uxsearch.app@other.example"), LISTING):
            self.assertFalse(auction.eligible_auction_subject(subject, "CN_US"))
        self.assertFalse(auction.eligible_auction_subject(RECORD, "US_CN"))

    def test_publisher_robots_and_retry_after_are_respected(self):
        def guarded_read(url, *, guard, **_):
            guard(url)
            return "text/plain", "User-agent: *\nDisallow: /sold/"

        with patch.object(auction, "read_public", side_effect=guarded_read), patch.object(auction, "pace"):
            denied = auction.lookup_auction_sales(RECORD, "CN_US", as_of=STAMP)
        self.assertFalse(denied["rows"])
        self.assertIn("disallows", denied["reason"])
        with patch.object(auction, "_backoff", 0), patch.object(auction, "read_public", side_effect=SourceHTTPError(429, "900")) as fetch:
            auction.lookup_auction_sales(RECORD, "CN_US", as_of=STAMP)
            second = auction.lookup_auction_sales(RECORD, "CN_US", as_of=STAMP)
        self.assertEqual(fetch.call_count, 1)
        self.assertIn("pause", second["reason"])


if __name__ == "__main__":
    unittest.main()
