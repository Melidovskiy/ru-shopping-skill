import json
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ru-shopping" / "scripts"))
import ru_shopping as rs  # noqa: E402


class TestRuShopping(unittest.TestCase):
    def test_unit_price_weight_and_pack_multiplier(self):
        r1 = rs.compute_unit_price(2250, "Протеин 900 г", card_price=1980)
        self.assertEqual(r1["unit_label"], "₽ / 100 г")
        self.assertAlmostEqual(r1["unit_price"], 250.0, places=2)
        self.assertAlmostEqual(r1["card_unit_price"], 220.0, places=2)
        self.assertAlmostEqual(r1["card_discount_pct"], 12.0, places=1)

        r2 = rs.compute_unit_price(3600, "Набор 2 x 900 г")
        self.assertAlmostEqual(r2["unit_price"], 200.0, places=2)

    def test_unit_price_capsules_volume_and_storage(self):
        caps = rs.compute_unit_price(1200, "Ашваганда 60 капсул")
        self.assertEqual(caps["unit_label"], "₽ / шт")
        self.assertAlmostEqual(caps["unit_price"], 20.0, places=2)

        vol = rs.compute_unit_price(500, "Шампунь 0,5 л")
        self.assertEqual(vol["unit_label"], "₽ / 100 мл")
        self.assertAlmostEqual(vol["unit_price"], 100.0, places=2)

        ssd = rs.compute_unit_price(10240, "NVMe SSD 1 ТБ")
        self.assertEqual(ssd["unit_label"], "₽ / ГБ")
        self.assertAlmostEqual(ssd["unit_price"], 10.0, places=2)

    def test_compare_offers_sorting_and_flags(self):
        offers = [
            {"store": "Ozon", "title": "Whey 900 г", "price": 2700, "card_price": 2160, "reviews": 150, "rating": 4.9},
            {"store": "WB", "title": "Whey 1 кг", "price": 2500, "reviews": 3, "rating": 4.2, "cross_border": True},
        ]
        # Regular unit price: WB = 250/100g < Ozon = 300/100g
        ranked = rs.compare_offers(offers, by_card=False)
        self.assertEqual(ranked[0]["store"], "WB")
        self.assertIn("low_reviews", ranked[0]["flags"])
        self.assertIn("low_rating", ranked[0]["flags"])
        self.assertIn("cross_border", ranked[0]["flags"])
        self.assertIn("card_price_gap", ranked[1]["flags"])

        # Card unit price: Ozon = 240/100g < WB = 250/100g
        ranked_card = rs.compare_offers(offers, by_card=True)
        self.assertEqual(ranked_card[0]["store"], "Ozon")

    def test_carrier_detection(self):
        self.assertEqual(rs.detect_carrier("LP00654321098765"), "cainiao")
        self.assertEqual(rs.detect_carrier("RM123456789HK"), "cainiao")
        self.assertEqual(rs.detect_carrier("12345678901234"), "russian_post")
        self.assertEqual(rs.detect_carrier("912345678901"), "5post")

    def test_quiet_by_default_milestones_and_storage_urgency(self):
        parcel = {"track": "LP00000000000001", "status": "created"}
        r1 = rs.apply_parcel_update(parcel, "in_transit", "Sorting center")
        self.assertFalse(r1["notify"])

        r2 = rs.apply_parcel_update(parcel, "arrived_ru", "Arrived in destination country")
        self.assertTrue(r2["notify"])

        r3 = rs.apply_parcel_update(parcel, "arrived_ru", "Same milestone")
        self.assertFalse(r3["notify"])

        soon = (date.today() + timedelta(days=2)).isoformat()
        r4 = rs.apply_parcel_update(parcel, "ready_for_pickup", "At pickup point", storage_until=soon)
        self.assertTrue(r4["notify"])
        self.assertTrue(r4["urgent_storage"])

    def test_anonymized_status_contains_no_pii(self):
        ledger = {
            "watchlist": [{"id": "abc", "title": "Secret Item", "url": "https://example.com", "alert_active": True}],
            "parcels": [{"track": "RM999999999HK", "title": "Private Order", "status": "ready_for_pickup"}],
            "history": [],
            "cache": {},
        }
        summary = rs.build_anonymized_status(ledger)
        serialized = json.dumps(summary, ensure_ascii=False)
        self.assertEqual(summary["status"], "updates")
        self.assertEqual(summary["ready_for_pickup"], 1)
        self.assertEqual(summary["price_alerts"], 1)
        self.assertNotIn("RM999999999HK", serialized)
        self.assertNotIn("Secret Item", serialized)
        self.assertNotIn("Private Order", serialized)

    def test_sanitize_no_proxy_env(self):
        old = os.environ.get("NO_PROXY")
        try:
            os.environ["NO_PROXY"] = "localhost,127.0.0.1,::1,fe80::1,example.com"
            rs.sanitize_no_proxy_env()
            self.assertEqual(os.environ["NO_PROXY"], "localhost,127.0.0.1,example.com")
        finally:
            if old is None:
                os.environ.pop("NO_PROXY", None)
            else:
                os.environ["NO_PROXY"] = old

    def test_cli_end_to_end_ledger_flow(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger_path = str(Path(tmp) / "ledger.json")
            self.assertEqual(
                rs.main([
                    "--ledger", ledger_path, "watch-add",
                    "--title", "SSD 1 ТБ", "--url", "https://example.test/ssd",
                    "--store", "DNS", "--target-price", "8000", "--current-price", "9500",
                ]),
                0,
            )
            data = rs.load_ledger(Path(ledger_path))
            wid = data["watchlist"][0]["id"]

            self.assertEqual(
                rs.main(["--ledger", ledger_path, "watch-record", "--id", wid, "--price", "7500"]),
                0,
            )
            self.assertEqual(
                rs.main([
                    "--ledger", ledger_path, "parcel-add",
                    "--track", "RM123456789HK", "--title", "USB Hub",
                    "--store", "AliExpress", "--price", "1200", "--ordered-at", "2026-12-01",
                ]),
                0,
            )
            self.assertEqual(
                rs.main([
                    "--ledger", ledger_path, "parcel-complete",
                    "--track", "RM123456789HK", "--delivered-at", "2026-12-16",
                ]),
                0,
            )
            final_data = rs.load_ledger(Path(ledger_path))
            self.assertEqual(len(final_data["parcels"]), 0)
            self.assertEqual(len(final_data["history"]), 1)
            self.assertEqual(final_data["history"][0]["transit_days"], 15)


if __name__ == "__main__":
    unittest.main()
