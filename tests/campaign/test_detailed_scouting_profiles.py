import unittest
from app import create_app
from models import (
    db,
    Club,
    Region,
    CampaignClubState,
    CampaignPlayer,
    CampaignStagePlacement,
    CampaignPlayerPlacement,
    CampaignMatchRecord,
)
from services.campaign_service import create_campaign, get_team_profile_data
from services.player_service import get_player_profile_data


class TestDetailedScoutingProfiles(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.app.config["TESTING"] = True
        self.ctx = self.app.app_context()
        self.ctx.push()
        self.client = self.app.test_client()
        self.campaign = create_campaign(name="Detailed Scouting Test", start_year=2027)
        self.cid = self.campaign.id

    def tearDown(self):
        db.session.rollback()
        db.session.remove()
        self.ctx.pop()

    def _assert_player_eval_shape(self, prof):
        self.assertIn("auto_bio", prof)
        self.assertIn("evaluation", prof)
        ev = prof["evaluation"]
        for key in (
            "overall_score", "grade", "grade_label", "archetype", "radar_metrics",
            "career_splits", "age_outlook", "contract_analysis", "strengths",
            "weaknesses", "outlook_tags", "scouting_sections", "detailed_report",
        ):
            self.assertIn(key, ev, f"Missing key {key} in player evaluation")

        self.assertGreaterEqual(ev["overall_score"], 40)
        self.assertLessEqual(ev["overall_score"], 99)
        self.assertEqual(len(ev["radar_metrics"]), 6)
        for m in ev["radar_metrics"]:
            self.assertTrue(len(m["note"]) > 5, f"Empty note for {m['key']}")
            self.assertGreaterEqual(m["score"], 0)
            self.assertLessEqual(m["score"], 99)
        self.assertGreaterEqual(len(ev["strengths"]), 1)
        self.assertGreaterEqual(len(ev["weaknesses"]), 1)
        self.assertEqual(len(ev["scouting_sections"]), 4)
        for s in ev["scouting_sections"]:
            self.assertTrue(len(s["body"]) > 20)

    def test_player_scouting_dossier_edge_cases(self):
        # 1. Pick active starters: one IGL, one non-IGL
        igl_p = CampaignPlayer.query.filter_by(campaign_id=self.cid, status="active", roster_slot="starter", is_igl=True).first()
        non_igl = CampaignPlayer.query.filter_by(campaign_id=self.cid, status="active", roster_slot="starter", is_igl=False).first()
        self.assertIsNotNone(igl_p)
        self.assertIsNotNone(non_igl)

        # Add placements & MVP/SVP for IGL
        opp = Club.query.filter(Club.id != igl_p.club_id, Club.is_active == True).first()
        db.session.add(CampaignPlayerPlacement(
            campaign_id=self.cid, player_id=igl_p.id, club_id=igl_p.club_id,
            club_code_snapshot=igl_p.club.short_code, club_name_snapshot=igl_p.club.name,
            year=2027, stage_key="champion", tournament_name="VALORANT Champions 2027",
            roster_slot="starter", rank=1, rank_display="1st",
            matches_won=5, matches_lost=1, team_prize_money=1000000, player_prize_share=200000,
        ))
        db.session.add(CampaignPlayerPlacement(
            campaign_id=self.cid, player_id=igl_p.id, club_id=igl_p.club_id,
            club_code_snapshot=igl_p.club.short_code, club_name_snapshot=igl_p.club.name,
            year=2027, stage_key="stage1", region_slug="pacific", tournament_name="VCT Pacific Stage 1",
            roster_slot="starter", rank=2, rank_display="2nd",
            matches_won=4, matches_lost=2, team_prize_money=100000, player_prize_share=20000,
        ))
        db.session.add(CampaignMatchRecord(
            campaign_id=self.cid, year=2027, stage_key="champion", stage_name="Champions 2027",
            match_key="ch_gf_test", pair_low_id=min(igl_p.club_id, opp.id), pair_high_id=max(igl_p.club_id, opp.id),
            team_a_id=igl_p.club_id, team_b_id=opp.id, winner_id=igl_p.club_id,
            score_a=3, score_b=1, mvp_player_id=igl_p.id,
        ))
        db.session.commit()

        igl_prof = get_player_profile_data(self.cid, igl_p.id)
        self._assert_player_eval_shape(igl_prof)
        self.assertEqual(igl_prof["evaluation"]["age_outlook"]["retirement_limit_age"], 36)
        self.assertEqual(igl_prof["evaluation"]["career_splits"]["international"]["titles"], 1)
        self.assertEqual(igl_prof["evaluation"]["career_splits"]["finals_won"], 1)
        self.assertEqual(igl_prof["evaluation"]["career_splits"]["finals_total"], 2)
        self.assertEqual(igl_prof["evaluation"]["career_splits"]["finals_conversion_pct"], 50.0)
        self.assertIn(igl_p.ign, igl_prof["evaluation"]["scouting_sections"][0]["body"])
        self.assertIn(igl_p.club.name, igl_prof["evaluation"]["scouting_sections"][0]["body"])

        # 2. Non-IGL with 0 tournaments
        non_prof = get_player_profile_data(self.cid, non_igl.id)
        self._assert_player_eval_shape(non_prof)
        self.assertEqual(non_prof["evaluation"]["age_outlook"]["retirement_limit_age"], 33)

        # 3. Free Agent
        fa = CampaignPlayer(
            campaign_id=self.cid, ign="TestFA99", real_name="FA Tester",
            age=22, nationality="VN", region_slug="pacific", primary_role="Duelist",
            bonus_rating=2, salary=110, status="free_agent", roster_slot="free_agent",
            debut_year=2026, seasons_played=1,
        )
        # 4. Retired veteran
        ret = CampaignPlayer(
            campaign_id=self.cid, ign="OldLegend99", real_name="Old Legend",
            age=34, nationality="KR", region_slug="pacific", primary_role="Controller",
            is_igl=True, bonus_rating=3, salary=0, status="retired", roster_slot="retired",
            debut_year=2021, seasons_played=6, retired_year=2027,
        )
        db.session.add_all([fa, ret])
        db.session.commit()

        fa_prof = get_player_profile_data(self.cid, fa.id)
        self._assert_player_eval_shape(fa_prof)
        self.assertIn("Tự do", fa_prof["evaluation"]["contract_analysis"]["renewal_risk"])

        ret_prof = get_player_profile_data(self.cid, ret.id)
        self._assert_player_eval_shape(ret_prof)
        self.assertEqual(ret_prof["evaluation"]["age_outlook"]["retirement_prob_next_pct"], 0.0)
        self.assertEqual(ret_prof["evaluation"]["age_outlook"]["stage_label"], "Đã Giải Nghệ")

        # HTTP endpoint smoke test
        r = self.client.get(f"/api/campaign/{self.cid}/players/{igl_p.id}/profile")
        self.assertEqual(r.status_code, 200)
        payload = r.get_json()
        self.assertIn("evaluation", payload["profile"])
        self.assertEqual(len(payload["profile"]["evaluation"]["radar_metrics"]), 6)

    def test_team_scouting_dossier_and_html_render(self):
        club = Club.query.join(Region).filter(Club.is_active == True).first()
        opp = Club.query.filter(Club.id != club.id, Club.is_active == True).first()

        # First check 0-tournament state
        empty_data = get_team_profile_data(self.cid, club.id)
        ev0 = empty_data["evaluation"]
        for k in ("firepower", "strategy", "clutch", "consistency"):
            self.assertGreaterEqual(ev0[k], 60)
            self.assertLessEqual(ev0[k], 99)
        self.assertEqual(len(ev0["attribute_details"]), 6)
        self.assertEqual(len(ev0["scouting_sections"]), 4)
        self.assertIn("competitive_window", ev0)
        self.assertIn("roster_analysis", ev0)
        self.assertIn("splits", ev0)
        self.assertIsNotNone(ev0["roster_analysis"]["star_player"])
        star_ign = ev0["roster_analysis"]["star_player"]["ign"]
        self.assertIn(star_ign, ev0["scouting_sections"][1]["body"])

        # Add domestic & international placements
        db.session.add(CampaignStagePlacement(
            campaign_id=self.cid, club_id=club.id, year=2027, stage_key="kickoff",
            region_slug=club.region.slug, tournament_name="Kickoff 2027",
            rank=1, rank_display="1st", matches_won=4, matches_lost=0, stage_points_earned=3,
        ))
        db.session.add(CampaignStagePlacement(
            campaign_id=self.cid, club_id=club.id, year=2027, stage_key="master",
            region_slug=None, tournament_name="Masters Test 2027",
            rank=2, rank_display="2nd", matches_won=3, matches_lost=2, stage_points_earned=5,
        ))
        import json
        from models import CampaignStage
        db.session.add(CampaignStage(
            campaign_id=self.cid,
            year=2027,
            stage_key="kickoff",
            stage_name="Kickoff 2027",
            status="completed",
            stage_data=json.dumps({
                "regions": {
                    club.region.slug: {
                        "matches": [{
                            "match_code": "ko_test_1",
                            "team_a_id": club.id,
                            "team_b_id": opp.id,
                            "team_a_score": 2,
                            "team_b_score": 0,
                            "winner_id": club.id,
                            "round_name": "Grand Final",
                        }]
                    }
                }
            }),
        ))
        db.session.commit()

        rich_data = get_team_profile_data(self.cid, club.id)
        ev = rich_data["evaluation"]
        self.assertEqual(ev["splits"]["domestic"]["titles"], 1)
        self.assertEqual(ev["splits"]["international"]["runners_up"], 1)
        self.assertEqual(ev["splits"]["finals_won"], 1)
        self.assertEqual(ev["splits"]["finals_total"], 2)
        self.assertEqual(ev["splits"]["finals_conversion_pct"], 50.0)
        self.assertEqual(ev["splits"]["last_5_wins"], 1)
        self.assertIn(club.short_code, ev["scouting_sections"][0]["body"])
        self.assertIn("50.0%", ev["scouting_sections"][2]["body"])
        self.assertTrue(len(ev["strengths"]) >= 1)
        self.assertTrue(len(ev["weaknesses"]) >= 1)

        # HTML page check
        resp = self.client.get(f"/campaign/{self.cid}/team/{club.id}")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("Báo Cáo Phân Tích Chuyên Sâu", html)
        self.assertIn("Đánh Giá Thuộc Tính Sức Mạnh (6 Chỉ Số)", html)
        self.assertIn("Cửa sổ cạnh tranh", html)
        self.assertIn("Điểm Mạnh Nổi Bật", html)

        # API JSON check
        api_resp = self.client.get(f"/api/campaign/{self.cid}/team/{club.id}")
        self.assertEqual(api_resp.status_code, 200)
        api_json = api_resp.get_json()
        self.assertTrue(api_json["success"])
        self.assertEqual(len(api_json["profile"]["evaluation"]["attribute_details"]), 6)


if __name__ == "__main__":
    unittest.main()
