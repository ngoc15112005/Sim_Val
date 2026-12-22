"""
Tests for automatic IGL succession when a team loses its IGL during transfers or retirement.
Covers:
- pick_igl_successor scoring (support/utility roles + age + seasons + club tenure over young star Duelist)
- Fallback when all 5 starters are Duelists (oldest veteran still takes the armband)
- 96/96 newly seeded clubs have >= 1 active starter IGL
- Preseason commit after IGL retirement promotes a successor, keeps locked wage frozen, and logs event
- Manual roster update losing IGL triggers automatic promotion
"""

import unittest

from app import create_app
from models import db, Campaign, CampaignClubState, CampaignPlayer, CampaignPlayerEvent, Club
from engine.player_engine import pick_igl_successor
from services.campaign_service import create_campaign
from services.player_service import (
    commit_preseason_personnel_decisions,
    ensure_all_clubs_have_igl,
    update_club_roster_bulk,
)


class TestIglSuccession(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.app.config["TESTING"] = True
        self.app_context = self.app.app_context()
        self.app_context.push()
        self.cleanup_campaign_ids = []

    def tearDown(self):
        for cid in self.cleanup_campaign_ids:
            camp = db.session.get(Campaign, cid)
            if camp:
                db.session.delete(camp)
        db.session.commit()
        self.app_context.pop()

    def test_pick_igl_successor_prefers_veteran_support_and_handles_all_duelists(self):
        starters = [
            {"id": 1, "ign": "YoungStar", "primary_role": "Duelist", "age": 19, "seasons_played": 1, "bonus_rating": 4, "is_igl": False},
            {"id": 2, "ign": "VetInit", "primary_role": "Initiator", "age": 26, "seasons_played": 5, "bonus_rating": 2, "is_igl": False},
            {"id": 3, "ign": "YoungCtrl", "primary_role": "Controller", "age": 20, "seasons_played": 1, "bonus_rating": 1, "is_igl": False},
            {"id": 4, "ign": "MidSent", "primary_role": "Sentinel", "age": 22, "seasons_played": 2, "bonus_rating": 2, "is_igl": False},
            {"id": 5, "ign": "MidFlex", "primary_role": "Flex", "age": 23, "seasons_played": 3, "bonus_rating": 2, "is_igl": False},
        ]
        chosen, reason = pick_igl_successor(starters, club_tenure_map={2: 3, 1: 1})
        self.assertIsNotNone(chosen)
        self.assertEqual(chosen["ign"], "VetInit")
        self.assertIn("Initiator", reason)

        all_duelists = [
            {"id": 10, "ign": "D1", "primary_role": "Duelist", "age": 18, "seasons_played": 1, "bonus_rating": 3, "is_igl": False},
            {"id": 11, "ign": "D2", "primary_role": "Duelist", "age": 27, "seasons_played": 6, "bonus_rating": 2, "is_igl": False},
        ]
        chosen2, _ = pick_igl_successor(all_duelists)
        self.assertEqual(chosen2["ign"], "D2")

    def test_seeded_campaign_and_offseason_and_manual_update_keep_igl(self):
        camp = create_campaign(name="Test IGL Succession", start_year=2027)
        self.cleanup_campaign_ids.append(camp.id)

        # 1. All 96 clubs must have >= 1 starter IGL immediately after seeding
        active_starters = CampaignPlayer.query.filter_by(
            campaign_id=camp.id, status="active", roster_slot="starter"
        ).all()
        by_club = {}
        for p in active_starters:
            by_club.setdefault(p.club_id, []).append(p)
        self.assertEqual(len(by_club), 96)
        for cid, plist in by_club.items():
            self.assertTrue(any(p.is_igl for p in plist), f"Club {cid} has no IGL after seeding")

        # 2. Simulate losing all IGLs at one club during preseason retirement commit
        target_club = Club.query.filter_by(is_active=True).first()
        t_starters = by_club[target_club.id]
        old_igls = [p for p in t_starters if p.is_igl]
        remaining = [p for p in t_starters if not p.is_igl]
        locked_salaries = {p.id: p.salary for p in remaining}
        retire_items = [
            {"player_id": igl.id, "ign": igl.ign, "approved": True, "reason": "Test IGL retirement"}
            for igl in old_igls
        ]
        res = commit_preseason_personnel_decisions(
            camp.id,
            decisions={"retirements": retire_items, "comebacks": [], "role_evolutions": [], "rating_changes": [], "contracts": [], "rookies": []},
            target_year=2028,
            run_ai_transfers=False,
        )
        self.assertTrue(any(x["club_id"] == target_club.id for x in res["promoted_igls"]))
        new_starters = CampaignPlayer.query.filter_by(
            campaign_id=camp.id, club_id=target_club.id, status="active", roster_slot="starter"
        ).all()
        new_igl = next((p for p in new_starters if p.is_igl), None)
        self.assertIsNotNone(new_igl)
        self.assertEqual(new_igl.salary, locked_salaries[new_igl.id], "IGL promotion must not overwrite locked wage")
        ev = CampaignPlayerEvent.query.filter_by(
            campaign_id=camp.id, player_id=new_igl.id, event_type="role_evolution"
        ).filter(CampaignPlayerEvent.title.contains("IGL")).first()
        self.assertIsNotNone(ev)

        # 3. Manual roster swap removing IGL -> automatically promotes one of the 5 starters
        club2 = Club.query.filter(Club.is_active == True, Club.id != target_club.id).first()
        c2_starters = CampaignPlayer.query.filter_by(
            campaign_id=camp.id, club_id=club2.id, status="active", roster_slot="starter"
        ).all()
        for p in c2_starters:
            p.is_igl = False
        db.session.commit()
        cs2 = CampaignClubState.query.filter_by(campaign_id=camp.id, club_id=club2.id).first()
        cs2.salary_cap = max(cs2.salary_cap or 1200, sum(p.salary for p in c2_starters) + 200)
        db.session.commit()
        update_club_roster_bulk(camp.id, club2.id, starter_ids=[p.id for p in c2_starters], bench_ids=[])
        c2_after = CampaignPlayer.query.filter_by(
            campaign_id=camp.id, club_id=club2.id, status="active", roster_slot="starter"
        ).all()
        self.assertTrue(any(p.is_igl for p in c2_after))

        # 4. ensure_all_clubs_have_igl is idempotent once everyone has an IGL
        extra = ensure_all_clubs_have_igl(camp.id, eff_year=2028)
        self.assertEqual(extra, [])


if __name__ == "__main__":
    unittest.main()
