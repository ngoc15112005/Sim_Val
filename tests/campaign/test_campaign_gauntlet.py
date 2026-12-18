"""Tests for 16-team VCT Gauntlet in Campaign Mode (progression, 3x Swiss 0-0, DE playoffs, placements, paused scoring)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..')))

from app import create_app
from models import db, CampaignStagePlacement
from services.campaign_service import (
    create_campaign,
    get_gauntlet_data,
    resolve_gauntlet_match_interactive,
    run_ewc_qualifier_stage,
    run_gauntlet_stage,
    run_kickoff_stage,
    run_master_stage,
    run_open_qualifier_stage,
    sim_oq_stage1_all,
    sim_stage1_all_interactive,
    sim_gauntlet_round_interactive,
)


class TestCampaignGauntlet(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.client = self.app.test_client()
        self.app_context = self.app.app_context()
        self.app_context.push()
        self.created_campaign_ids = []

    def tearDown(self):
        from models import Campaign
        for cid in self.created_campaign_ids:
            camp = db.session.get(Campaign, cid)
            if camp:
                db.session.delete(camp)
        db.session.commit()
        db.session.remove()
        self.app_context.pop()

    def test_campaign_gauntlet_full_lifecycle_and_constraints(self):
        camp = create_campaign(name="[TEST] Gauntlet Campaign", start_year=2027)
        self.created_campaign_ids.append(camp.id)

        run_open_qualifier_stage(camp.id)
        for r_slug in ('pacific', 'americas', 'emea', 'china'):
            run_kickoff_stage(camp.id, region_slug=r_slug)
        db.session.refresh(camp)
        self.assertEqual(camp.current_stage, 'master')

        run_master_stage(camp.id)
        sim_oq_stage1_all(camp.id)
        sim_stage1_all_interactive(camp.id)
        run_ewc_qualifier_stage(camp.id)
        db.session.refresh(camp)
        self.assertEqual(camp.current_stage, 'gauntlet')

        # Initial Gauntlet state: 16 teams (4x Seed 1, 2, 3, 4), starts in swiss_1
        g_data = get_gauntlet_data(camp.id)
        self.assertIsNotNone(g_data)
        self.assertEqual(len(g_data['roster']), 16)
        res = g_data['result']
        self.assertEqual(res['status'], 'swiss_1')
        self.assertEqual(len(res['tier_pools']['seed1']), 4)
        self.assertEqual(len(res['tier_pools']['seed2']), 4)
        self.assertEqual(len(res['tier_pools']['seed3']), 4)
        self.assertEqual(len(res['tier_pools']['seed4']), 4)
        self.assertIsNone(res['swiss_stages']['swiss_2'])
        self.assertIsNone(res['swiss_stages']['swiss_3'])

        # Simulate Swiss Stage 1 Round 1
        sim_gauntlet_round_interactive(camp.id, auto_confirm=False)
        g_after_r1 = get_gauntlet_data(camp.id)['result']
        self.assertGreaterEqual(g_after_r1['swiss_stages']['swiss_1']['current_round'], 2)

        # Page route renders cleanly
        resp = self.client.get(f'/campaign/{camp.id}/stage/gauntlet')
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b'VCT Gauntlet', resp.data)

        # Complete full Gauntlet -> advances to ewc
        final_data = run_gauntlet_stage(camp.id)
        db.session.refresh(camp)
        self.assertEqual(camp.current_stage, 'ewc')

        final_res = final_data['result']
        self.assertEqual(final_res['status'], 'completed')
        self.assertIsNotNone(final_res['champion'])
        self.assertEqual([r['rank'] for r in final_res['final_standings']], list(range(1, 17)))

        # Each Swiss stage had 8 teams and 4 advancing, and uses 2W/2L (max 3 rounds, 10 matches)
        for sk in ('swiss_1', 'swiss_2', 'swiss_3'):
            sw = final_res['swiss_stages'][sk]
            self.assertEqual(sw['status'], 'completed')
            self.assertEqual(sw['win_target'], 2)
            self.assertEqual(sw['loss_target'], 2)
            self.assertEqual(sw['max_rounds'], 3)
            self.assertEqual(len(sw['matches']), 10)
            self.assertEqual(len(sw['advancing_teams']), 4)
            self.assertEqual(len(sw['eliminated_teams']), 4)
            for row in sw['standings']:
                self.assertEqual(row['wins'] + row['losses'], len(row['opponents']))
                self.assertLessEqual(max(row['wins'], row['losses']), 2)

        # Verify Placements recorded for all 16 ranks and CP/GPR paused at 0
        placements = CampaignStagePlacement.query.filter_by(
            campaign_id=camp.id, year=camp.current_year, stage_key='gauntlet'
        ).order_by(CampaignStagePlacement.rank.asc()).all()
        self.assertEqual(len(placements), 16)
        self.assertEqual([p.rank for p in placements], list(range(1, 17)))
        self.assertTrue(all((p.stage_points_earned or 0) == 0 for p in placements))

        # Test cascade reset by manually editing a Swiss Stage 1 match
        s1_m1 = final_res['swiss_stages']['swiss_1']['matches'][0]
        flipped_w = s1_m1['team_b_id'] if s1_m1['winner_id'] == s1_m1['team_a_id'] else s1_m1['team_a_id']
        mut = resolve_gauntlet_match_interactive(camp.id, s1_m1['id'], winner_id=flipped_w)
        self.assertEqual(mut['gauntlet_data']['status'], 'swiss_1')
        self.assertIsNone(mut['gauntlet_data']['swiss_stages']['swiss_2'])
        self.assertEqual(mut['match']['winner_id'], flipped_w)


if __name__ == '__main__':
    unittest.main()
