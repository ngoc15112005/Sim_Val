"""
Tests for expanded 80-city World Tour catalog, interactive Host Picker / Bidding / Reroll APIs,
Poster enrichment (home_clubs, first-time badge, theme_tag), and World Tour Hall of Fame history.
"""

import unittest
from collections import Counter

from app import create_app
from models import db, Campaign, CampaignStage
from engine.host_cities import (
    get_all_host_cities,
    get_city_by_id,
    is_city_on_cooldown,
    pick_bidding_candidates,
    pick_season_hosts,
)
from services.campaign_service import create_campaign, get_season_hosts


class TestHostCitiesAndPicker(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.app.config["TESTING"] = True
        self.app_context = self.app.app_context()
        self.app_context.push()
        self.client = self.app.test_client()
        self.cleanup_campaign_ids = []

    def tearDown(self):
        for cid in self.cleanup_campaign_ids:
            camp = db.session.get(Campaign, cid)
            if camp:
                db.session.delete(camp)
        db.session.commit()
        self.app_context.pop()

    def test_catalog_80_balanced_cities_and_metadata(self):
        cities = get_all_host_cities()
        self.assertEqual(len(cities), 80)
        ids = [c["id"] for c in cities]
        self.assertEqual(len(ids), len(set(ids)), "City IDs must be unique")

        by_reg = Counter(c["region_slug"] for c in cities)
        self.assertEqual(dict(by_reg), {"pacific": 20, "emea": 20, "americas": 20, "china": 20})

        for c in cities:
            self.assertTrue(c.get("venue"))
            self.assertTrue(c.get("flag"))
            self.assertTrue(c.get("theme_tag"))
            self.assertGreater(int(c.get("capacity") or 0), 0)

        # Verify Seoul vs Incheon venue fix
        self.assertEqual(get_city_by_id("seoul")["venue"], "KSPO Dome")
        self.assertEqual(get_city_by_id("incheon")["venue"], "Inspire Arena")

        # Verify 3-year global city cooldown: Tokyo hosted Champions 2027 -> blocked for ANY tournament in 2028-2030, free in 2031
        hist = {"2027": {"champion": get_city_by_id("tokyo")}}
        self.assertTrue(is_city_on_cooldown("tokyo", "champion", 2028, hist)[0])
        self.assertTrue(is_city_on_cooldown("tokyo", "master", 2029, hist)[0])
        self.assertTrue(is_city_on_cooldown("tokyo", "ewc", 2030, hist)[0])
        self.assertFalse(is_city_on_cooldown("tokyo", "champion", 2031, hist)[0])
        cands = pick_bidding_candidates(2028, "champion", "pacific", history_hosts=hist, count=3, seed=42)
        self.assertEqual(len(cands), 3)
        self.assertEqual(len({c["id"] for c in cands}), 3)
        self.assertNotIn("tokyo", {c["id"] for c in cands})

        # Verify pick_season_hosts distributes across 4 distinct regions
        drawn = pick_season_hosts(2028, seed=7, history_hosts=hist)
        self.assertEqual({c["region_slug"] for c in drawn.values()}, {"pacific", "emea", "americas", "china"})

    def test_host_picker_api_swapping_locks_and_views(self):
        camp = create_campaign(name="Test Host Picker", start_year=2027)
        self.cleanup_campaign_ids.append(camp.id)

        # 1. GET picker payload
        r = self.client.get(f"/api/campaign/{camp.id}/hosts?year=2027")
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertTrue(data["success"])
        self.assertEqual(len(data["cities"]), 80)
        for tk in ("master", "gauntlet", "ewc", "champion"):
            self.assertIn(tk, data["current_hosts"])
            self.assertEqual(len(data["bidding_candidates"][tk]), 3)
            self.assertTrue(data["current_hosts"][tk]["is_first_time"])

        # 2. Manual set_stage to Ho Chi Minh City for Champions (auto-swaps regions cleanly)
        r_set = self.client.post(
            f"/api/campaign/{camp.id}/hosts/update",
            json={"year": 2027, "action": "set_stage", "stage_key": "champion", "city_id": "ho_chi_minh"},
        )
        self.assertEqual(r_set.status_code, 200)
        d_set = r_set.get_json()
        champ_h = d_set["current_hosts"]["champion"]
        self.assertEqual(champ_h["id"], "ho_chi_minh")
        self.assertEqual({c["region_slug"] for c in d_set["current_hosts"].values()}, {"pacific", "emea", "americas", "china"})
        home_codes = {hc["short_code"] for hc in champ_h.get("home_clubs", [])}
        self.assertTrue(len(home_codes) >= 1, "Expected Vietnamese home clubs for Ho Chi Minh City")

        # 3. Reroll single stage keeps other 3 & swaps city
        prev_ewc_id = d_set["current_hosts"]["ewc"]["id"]
        r_rer = self.client.post(
            f"/api/campaign/{camp.id}/hosts/update",
            json={"year": 2027, "action": "reroll_stage", "stage_key": "ewc"},
        )
        self.assertEqual(r_rer.status_code, 200)
        self.assertNotEqual(r_rer.get_json()["current_hosts"]["ewc"]["id"], prev_ewc_id)
        self.assertEqual(r_rer.get_json()["current_hosts"]["champion"]["id"], "ho_chi_minh")

        # 4. Reject invalid duplicate regions on set_hosts
        r_bad = self.client.post(
            f"/api/campaign/{camp.id}/hosts/update",
            json={
                "year": 2027,
                "action": "set_hosts",
                "hosts": {"master": "tokyo", "gauntlet": "seoul", "ewc": "paris", "champion": "shanghai"},
            },
        )
        self.assertEqual(r_bad.status_code, 400)

        # 5. Lock completed stage from modification
        st_ch = CampaignStage(
            campaign_id=camp.id, year=2027, stage_key="champion",
            stage_name="VALORANT Champions Ho Chi Minh City 2027", status="completed", stage_data="{}",
        )
        db.session.add(st_ch)
        db.session.commit()
        r_lock = self.client.post(
            f"/api/campaign/{camp.id}/hosts/update",
            json={"year": 2027, "action": "set_stage", "stage_key": "champion", "city_id": "tokyo"},
        )
        self.assertEqual(r_lock.status_code, 400)

        # 6. Reroll_all also blocked if any stage completed
        r_ra = self.client.post(
            f"/api/campaign/{camp.id}/hosts/update",
            json={"year": 2027, "action": "reroll_all"},
        )
        self.assertEqual(r_ra.status_code, 400)

        # 7. Enriched pages render HTTP 200
        page_d = self.client.get(f"/campaign/{camp.id}")
        self.assertEqual(page_d.status_code, 200)
        html_d = page_d.data.decode("utf-8")
        self.assertIn("Tự chọn / Đấu thầu 3 ứng viên", html_d)
        self.assertIn("Ho Chi Minh City", html_d)

        page_h = self.client.get(f"/campaign/{camp.id}/hall-of-fame?year=2027")
        self.assertEqual(page_h.status_code, 200)
        html_h = page_h.data.decode("utf-8")
        self.assertIn("Lịch Sử World Tour", html_h)
        self.assertIn("Bản Đồ Lịch Sử Đăng Cai World Tour", html_h)


if __name__ == "__main__":
    unittest.main()
