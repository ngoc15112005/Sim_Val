import json
import unittest

from app import create_app
from models import (
    db,
    Club,
    CampaignStage,
    CampaignStagePlacement,
    CampaignPlayer,
    CampaignPlayerPlacement,
    CampaignPlayerTeamStint,
    CampaignMatchRecord,
)
from services.campaign_service import create_campaign
from engine.records_book import compute_campaign_records_book
from engine.news_feed import build_international_tournament_news, build_season_summary_news


class TestRecordsBookAndNewsFeed(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.app.config["TESTING"] = True
        self.ctx = self.app.app_context()
        self.ctx.push()
        self.client = self.app.test_client()
        self.camp = create_campaign(name="Records & News Test", start_year=2027)
        self.cid = self.camp.id

    def tearDown(self):
        db.session.rollback()
        db.session.remove()
        self.ctx.pop()

    def test_empty_campaign_graceful(self):
        rb = compute_campaign_records_book(self.cid, limit=10)
        self.assertEqual(rb["total_categories"], 20)
        self.assertEqual(rb["limit"], 10)
        # Oldest active & highest salary exist from initial seeded players
        self.assertTrue(rb["categories"]["player_oldest_active"]["has_data"])
        self.assertFalse(rb["categories"]["club_titles"]["has_data"])
        self.assertFalse(rb["categories"]["rivalry_most_played"]["has_data"])

        nw = build_international_tournament_news(self.cid, "champion", 2027)
        self.assertFalse(nw["has_data"])

        r_page = self.client.get(f"/campaign/{self.cid}/records-book")
        self.assertEqual(r_page.status_code, 200)
        self.assertIn("Sổ Kỷ Lục Lịch Sử", r_page.get_data(as_text=True))

        r_api = self.client.get(f"/api/campaign/{self.cid}/records-book")
        self.assertEqual(r_api.status_code, 200)
        self.assertTrue(r_api.get_json()["success"])

    def test_populated_records_top10_and_intl_news_and_replay(self):
        clubs = Club.query.filter_by(is_active=True).limit(12).all()
        c_win, c_ru, c3, c4 = clubs[0], clubs[1], clubs[2], clubs[3]
        p_star = CampaignPlayer.query.filter_by(campaign_id=self.cid, club_id=c_win.id, roster_slot="starter").first()
        p_svp = CampaignPlayer.query.filter_by(campaign_id=self.cid, club_id=c_ru.id, roster_slot="starter").first()
        self.assertIsNotNone(p_star)
        self.assertIsNotNone(p_svp)
        p_star.age = 18

        # Create 2027 & 2028 Champions stages so defending champion + repeat runner-up fire!
        for yr in (2027, 2028):
            db.session.add(CampaignStage(
                campaign_id=self.cid, year=yr, stage_key="champion",
                stage_name=f"VALORANT Champions TestCity {yr}", status="completed",
                stage_data=json.dumps({
                    "host_city": {"city_name": "Seoul" if yr == 2027 else "Shanghai"},
                    "result": {
                        "status": "completed", "is_confirmed": True,
                        "champion": c_win.to_dict(), "runner_up": c_ru.to_dict(),
                        "standings": [
                            {"rank": 1, "club_id": c_win.id, "team": c_win.to_dict(), "wins": 5, "losses": 0},
                            {"rank": 2, "club_id": c_ru.id, "team": c_ru.to_dict(), "wins": 4, "losses": 1},
                        ],
                    },
                }),
            ))
            for rk, cb, mw, ml, pm in (
                (1, c_win, 6, 0, 1000000),
                (2, c_ru, 4, 2, 400000),
                (3, c3, 3, 2, 200000),
                (4, c4, 2, 3, 100000),
            ):
                db.session.add(CampaignStagePlacement(
                    campaign_id=self.cid, year=yr, stage_key="champion",
                    tournament_name=f"VALORANT Champions {yr}", club_id=cb.id,
                    rank=rk, rank_display=f"{rk}st" if rk == 1 else f"#{rk}",
                    matches_won=mw, matches_lost=ml, prize_money=pm,
                    power_score_snapshot=1700.0 + yr - 2027 if rk == 1 else 1550.0,
                ))
            db.session.add(CampaignPlayerPlacement(
                campaign_id=self.cid, player_id=p_star.id, club_id=c_win.id,
                club_code_snapshot=c_win.short_code, club_name_snapshot=c_win.name,
                year=yr, stage_key="champion", tournament_name=f"VALORANT Champions {yr}",
                roster_slot="starter", rank=1, rank_display="1st",
                matches_won=6, matches_lost=0, team_prize_money=1000000, player_prize_share=200000,
            ))
            # Grand Final + extra matches for streak & MVP/SVP
            for mi in range(3):
                r_name = "grand_final" if mi == 2 else f"swiss_r{mi + 1}"
                db.session.add(CampaignMatchRecord(
                    campaign_id=self.cid, year=yr, stage_key="champion",
                    stage_name=f"VALORANT Champions {yr}", match_key=f"ch_{yr}_{mi}",
                    round_name=r_name, match_order=mi + 1,
                    pair_low_id=min(c_win.id, c_ru.id), pair_high_id=max(c_win.id, c_ru.id),
                    team_a_id=c_win.id, team_b_id=c_ru.id, score_a=3 if mi == 2 else 2, score_b=1,
                    winner_id=c_win.id, mvp_player_id=p_star.id, mvp_ign=p_star.ign,
                    svp_player_id=p_svp.id, svp_ign=p_svp.ign,
                ))
        db.session.commit()

        # Verify Records Book (Top 10)
        rb = compute_campaign_records_book(self.cid, limit=10)
        self.assertEqual(rb["categories"]["club_titles"]["entries"][0]["club_id"], c_win.id)
        self.assertEqual(rb["categories"]["club_titles"]["entries"][0]["sort_value"], 2)
        self.assertEqual(rb["categories"]["club_win_streak"]["entries"][0]["sort_value"], 6)
        self.assertEqual(rb["categories"]["player_mvp"]["entries"][0]["player_id"], p_star.id)
        self.assertEqual(rb["categories"]["player_mvp"]["entries"][0]["sort_value"], 6)
        self.assertEqual(rb["categories"]["player_svp"]["entries"][0]["player_id"], p_svp.id)
        self.assertEqual(rb["categories"]["player_youngest_champ"]["entries"][0]["player_id"], p_star.id)
        self.assertEqual(rb["categories"]["rivalry_most_played"]["entries"][0]["sort_value"], 6)
        self.assertEqual(rb["categories"]["rivalry_most_finals"]["entries"][0]["sort_value"], 2)
        self.assertLessEqual(len(rb["categories"]["player_oldest_active"]["entries"]), 10)
        self.assertEqual(len(rb["categories"]["player_oldest_active"]["entries"]), 10)
        self.assertEqual(len(rb["categories"]["player_oldest_active"]["top3"]), 3)

        # Verify News Feed for 2028 (defending champ + repeat runner-up + wonderkid MVP + SVP!)
        nw = build_international_tournament_news(self.cid, "champion", 2028)
        self.assertTrue(nw["has_data"])
        tags = [it["tag"] for it in nw["items"]]
        self.assertIn("TIÊU ĐIỂM CHÍNH", tags)
        self.assertIn("TRIỀU ĐẠI THỐNG TRỊ", tags)
        self.assertIn("NỖI ĐAU Á QUÂN", tags)
        self.assertIn("THẦN ĐỒNG BÙNG NỔ", tags)

        # Verify domestic stage is excluded as requested
        nw_dom = build_international_tournament_news(self.cid, "kickoff", 2028)
        self.assertFalse(nw_dom["has_data"])

        # HTTP routes
        for url, marker in [
            (f"/campaign/{self.cid}/records-book", c_win.short_code),
            (f"/campaign/{self.cid}/hall-of-fame?year=2028", "Sổ Kỷ Lục"),
            (f"/campaign/{self.cid}/hall-of-fame?year=2028", "Xem đầy đủ Top 10"),
            (f"/campaign/{self.cid}/stage/champion?year=2028", "Điểm Tin Nóng"),
        ]:
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, f"Failed {url}")
            self.assertIn(marker, resp.get_data(as_text=True), f"Missing '{marker}' on {url}")

        api_nw = self.client.get(f"/api/campaign/{self.cid}/news/champion?year=2028")
        self.assertEqual(api_nw.status_code, 200)
        self.assertTrue(api_nw.get_json()["news"]["has_data"])

        api_rp = self.client.get(f"/api/campaign/{self.cid}/stage-replay/champion?year=2028")
        self.assertEqual(api_rp.status_code, 200)
        self.assertTrue(api_rp.get_json()["replay"]["tournament_news"]["has_data"])


if __name__ == "__main__":
    unittest.main()
