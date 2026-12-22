"""
Tests for Liquipedia-style Historical Tournament Participants & Rosters:
- Exact snapshot preserved from CampaignPlayerPlacement after player later transfers clubs & changes bonus
- Main vs Subs roster split
- Prior Champions trophy badge (is_world_champ) calculated relative to tournament year
- Dedicated GET /api/campaign/<id>/stage-rosters/<stage_key> & embedded participants_rosters in stage-replay
"""

import json
import unittest

from app import create_app
from models import (
    db,
    Campaign,
    CampaignPlayer,
    CampaignPlayerPlacement,
    CampaignStage,
    CampaignStagePlacement,
    Club,
)
from services.campaign_service import create_campaign


class TestStageParticipantsRosters(unittest.TestCase):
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

    def test_historical_roster_snapshot_survives_transfer_and_trophy_flag(self):
        camp = create_campaign(name="Test Historical Rosters", start_year=2027)
        self.cleanup_campaign_ids.append(camp.id)

        clubs = Club.query.filter_by(is_active=True).limit(2).all()
        champ_club, other_club = clubs[0], clubs[1]
        starters = CampaignPlayer.query.filter_by(
            campaign_id=camp.id, club_id=champ_club.id, status="active", roster_slot="starter"
        ).all()
        self.assertGreaterEqual(len(starters), 5)

        # Create a fake bench sub at champ_club in 2027
        sub_p = CampaignPlayer(
            campaign_id=camp.id, club_id=champ_club.id, ign="SubTest2027", real_name="SubTest2027",
            age=19, nationality="VN", region_slug="pacific", primary_role="Flex", is_flex=True,
            bonus_rating=1, salary=55, roster_slot="bench", status="active",
        )
        db.session.add(sub_p)
        db.session.flush()

        # Record 2027 Champions stage & placements for champ_club (winner) and other_club
        db.session.add(CampaignStage(
            campaign_id=camp.id, year=2027, stage_key="champion",
            stage_name="VALORANT Champions Test 2027", status="completed",
            stage_data=json.dumps({"result": {"status": "completed"}}),
        ))
        db.session.add(CampaignStagePlacement(
            campaign_id=camp.id, club_id=champ_club.id, year=2027, stage_key="champion",
            tournament_name="VALORANT Champions Test 2027", rank=1, rank_display="1st",
            matches_won=6, matches_lost=1,
        ))
        for sp in starters:
            db.session.add(CampaignPlayerPlacement(
                campaign_id=camp.id, player_id=sp.id, club_id=champ_club.id,
                club_code_snapshot=champ_club.short_code, club_name_snapshot=champ_club.name,
                year=2027, stage_key="champion", tournament_name="VALORANT Champions Test 2027",
                region_slug="global", roster_slot="starter", rank=1, rank_display="1st",
                bonus_snapshot=2,
            ))
        db.session.add(CampaignPlayerPlacement(
            campaign_id=camp.id, player_id=sub_p.id, club_id=champ_club.id,
            club_code_snapshot=champ_club.short_code, club_name_snapshot=champ_club.name,
            year=2027, stage_key="champion", tournament_name="VALORANT Champions Test 2027",
            region_slug="global", roster_slot="bench", rank=1, rank_display="1st",
            bonus_snapshot=1,
        ))
        db.session.commit()

        # Move starter[0] to other_club and mutate bonus in 2028!
        moved_p = starters[0]
        moved_p.club_id = other_club.id
        moved_p.bonus_rating = 5
        moved_p.is_real_life = False
        sub_p.club_id = None
        sub_p.status = "free_agent"
        camp.current_year = 2028

        # Also add a 2028 Champions placement with moved_p now representing other_club
        db.session.add(CampaignStagePlacement(
            campaign_id=camp.id, club_id=other_club.id, year=2028, stage_key="champion",
            tournament_name="VALORANT Champions Test 2028", rank=2, rank_display="2nd",
        ))
        db.session.add(CampaignPlayerPlacement(
            campaign_id=camp.id, player_id=moved_p.id, club_id=other_club.id,
            club_code_snapshot=other_club.short_code, club_name_snapshot=other_club.name,
            year=2028, stage_key="champion", tournament_name="VALORANT Champions Test 2028",
            region_slug="global", roster_slot="starter", rank=2, rank_display="2nd",
            bonus_snapshot=5,
        ))
        db.session.commit()

        # 1. Inspect 2027 historical roster: moved_p MUST still appear on champ_club with bonus_snapshot=2!
        r27 = self.client.get(f"/api/campaign/{camp.id}/stage-rosters/champion?year=2027")
        self.assertEqual(r27.status_code, 200)
        d27 = r27.get_json()["data"]
        self.assertTrue(d27["is_historical_snapshot"])
        t27 = d27["teams"][0]
        self.assertEqual(t27["club_id"], champ_club.id)
        m27_map = {pl["player_id"]: pl for pl in t27["main_roster"]}
        self.assertIn(moved_p.id, m27_map)
        self.assertEqual(m27_map[moved_p.id]["bonus_rating"], 2)
        self.assertFalse(m27_map[moved_p.id]["is_world_champ"], "Should not show 2027 title BEFORE winning it")
        self.assertEqual([pl["ign"] for pl in t27["subs_roster"]], ["SubTest2027"])

        # 2. Inspect 2028 Champions roster: moved_p now on other_club WITH 🏆 stage & world champ badge!
        r28 = self.client.get(f"/api/campaign/{camp.id}/stage-rosters/champion?year=2028")
        self.assertEqual(r28.status_code, 200)
        t28 = r28.get_json()["data"]["teams"][0]
        self.assertEqual(t28["club_id"], other_club.id)
        m28_map = {pl["player_id"]: pl for pl in t28["main_roster"]}
        self.assertEqual(m28_map[moved_p.id]["bonus_rating"], 5)
        self.assertTrue(m28_map[moved_p.id]["is_world_champ"])
        self.assertTrue(m28_map[moved_p.id]["is_stage_champ"])
        self.assertEqual(m28_map[moved_p.id]["stage_title_label"], "VALORANT Champions")

        # 2b. Stage-scoped trophy: winning Champions MUST NOT display trophy in Masters / EWC / Gauntlet!
        db.session.add(CampaignStagePlacement(
            campaign_id=camp.id, club_id=other_club.id, year=2028, stage_key="master",
            tournament_name="VCT Masters Test 2028", rank=2, rank_display="2nd",
        ))
        db.session.add(CampaignPlayerPlacement(
            campaign_id=camp.id, player_id=moved_p.id, club_id=other_club.id,
            club_code_snapshot=other_club.short_code, club_name_snapshot=other_club.name,
            year=2028, stage_key="master", tournament_name="VCT Masters Test 2028",
            region_slug="global", roster_slot="starter", rank=2, rank_display="2nd",
            bonus_snapshot=5,
        ))
        db.session.add(CampaignStagePlacement(
            campaign_id=camp.id, club_id=other_club.id, year=2028, stage_key="ewc",
            tournament_name="EWC Test 2028", rank=2, rank_display="2nd",
        ))
        db.session.add(CampaignPlayerPlacement(
            campaign_id=camp.id, player_id=moved_p.id, club_id=other_club.id,
            club_code_snapshot=other_club.short_code, club_name_snapshot=other_club.name,
            year=2028, stage_key="ewc", tournament_name="EWC Test 2028",
            region_slug="global", roster_slot="starter", rank=2, rank_display="2nd",
            bonus_snapshot=5,
        ))
        db.session.commit()

        rm28 = self.client.get(f"/api/campaign/{camp.id}/stage-rosters/master?year=2028")
        mm28 = {pl["player_id"]: pl for pl in rm28.get_json()["data"]["teams"][0]["main_roster"]}
        self.assertTrue(mm28[moved_p.id]["is_world_champ"])
        self.assertFalse(mm28[moved_p.id]["is_stage_champ"], "Champions winner should NOT show trophy on Masters")

        rewc28 = self.client.get(f"/api/campaign/{camp.id}/stage-rosters/ewc?year=2028")
        mewc28 = {pl["player_id"]: pl for pl in rewc28.get_json()["data"]["teams"][0]["main_roster"]}
        self.assertFalse(mewc28[moved_p.id]["is_stage_champ"], "Champions winner should NOT show trophy on EWC")

        # Winning Masters 2027 SHOULD show trophy on Masters 2028, NOT on EWC 2028!
        db.session.add(CampaignPlayerPlacement(
            campaign_id=camp.id, player_id=moved_p.id, club_id=champ_club.id,
            club_code_snapshot=champ_club.short_code, club_name_snapshot=champ_club.name,
            year=2027, stage_key="master", tournament_name="VCT Masters Test 2027",
            region_slug="global", roster_slot="starter", rank=1, rank_display="1st",
            bonus_snapshot=2,
        ))
        db.session.commit()

        rm28_after = self.client.get(f"/api/campaign/{camp.id}/stage-rosters/master?year=2028")
        mm28_after = {pl["player_id"]: pl for pl in rm28_after.get_json()["data"]["teams"][0]["main_roster"]}
        self.assertTrue(mm28_after[moved_p.id]["is_stage_champ"])
        self.assertEqual(mm28_after[moved_p.id]["stage_title_label"], "VCT Masters")
        self.assertEqual(mm28_after[moved_p.id]["stage_title_count"], 1)

        rewc28_after = self.client.get(f"/api/campaign/{camp.id}/stage-rosters/ewc?year=2028")
        mewc28_after = {pl["player_id"]: pl for pl in rewc28_after.get_json()["data"]["teams"][0]["main_roster"]}
        self.assertFalse(mewc28_after[moved_p.id]["is_stage_champ"])

        # 3. Stage Replay API embeds participants_rosters directly
        rep = self.client.get(f"/api/campaign/{camp.id}/stage-replay/champion?year=2027")
        self.assertEqual(rep.status_code, 200)
        rp = rep.get_json()["replay"]
        self.assertIn("participants_rosters", rp)
        self.assertEqual(rp["participants_rosters"]["total_teams"], 1)


if __name__ == "__main__":
    unittest.main()
