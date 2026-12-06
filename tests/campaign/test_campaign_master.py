"""
test_campaign_master.py — Integration test for VCT Masters (Masters Toronto) in Campaign Mode.
"""

import json
import unittest
from app import create_app
from models import db, Campaign, CampaignClubState, CampaignStage
from services.campaign_service import (
    create_campaign,
    run_open_qualifier_stage,
    run_kickoff_stage,
    run_master_stage,
    sim_oq_stage1_all,
    sim_stage1_all_interactive,
    sim_ewc_qualifier_all_interactive,
    get_gauntlet_data,
    resolve_gauntlet_match_interactive,
    sim_gauntlet_round_interactive,
    sim_gauntlet_tournament_interactive,
)


class TestCampaignMasterIntegration(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.client = self.app.test_client()
        self.app_context = self.app.app_context()
        self.app_context.push()
        self.cid = None

    def tearDown(self):
        if self.cid:
            camp = db.session.get(Campaign, self.cid)
            if camp:
                db.session.delete(camp)
                db.session.commit()
        db.session.remove()
        self.app_context.pop()

    def test_masters_toronto_pipeline_and_features(self):
        # 1. Create campaign and progress through circuit up to Masters Toronto
        campaign = create_campaign("Masters Toronto Integration Test", start_year=2027)
        self.cid = campaign.id
        cid = campaign.id

        run_open_qualifier_stage(cid)
        run_kickoff_stage(cid)
        run_master_stage(cid)
        sim_oq_stage1_all(cid)
        sim_stage1_all_interactive(cid)
        sim_ewc_qualifier_all_interactive(cid)

        # 2. Campaign current stage should now be 'gauntlet'
        campaign = db.session.get(Campaign, cid)
        self.assertEqual(campaign.current_stage, 'gauntlet')

        # 3. Verify Gauntlet stage data initialized with 16 teams (4x Seeds 1, 2, 3, 4)
        gauntlet_data = get_gauntlet_data(cid)
        self.assertIsNotNone(gauntlet_data)
        self.assertIn('roster', gauntlet_data)
        self.assertEqual(len(gauntlet_data['roster']), 16)

        seeds = [t['regional_seed'] for t in gauntlet_data['roster']]
        self.assertEqual(seeds.count(1), 4)
        self.assertEqual(seeds.count(2), 4)
        self.assertEqual(seeds.count(3), 4)
        self.assertEqual(seeds.count(4), 4)

        res = gauntlet_data.get('result')
        self.assertIsNotNone(res)
        self.assertEqual(res['status'], 'swiss_1')
        s1_matches = res['swiss_stages']['swiss_1']['matches']
        self.assertEqual(len(s1_matches), 4)  # Round 1 matches (Seed 3 & Seed 4)

        # 4. Verify Web Route GET /campaign/<cid>/stage/gauntlet
        resp = self.client.get(f'/campaign/{cid}/stage/gauntlet')
        self.assertEqual(resp.status_code, 200)
        self.assertIn('VCT Gauntlet'.encode('utf-8'), resp.data)

        # 5. Test API: Manual match override on first Swiss Stage 1 match
        first_match = s1_matches[0]
        team_a_id = first_match['team_a']['id']

        manual_res = self.client.post(
            f'/api/campaign/{cid}/gauntlet/match/manual',
            json={
                'match_id': first_match['id'],
                'winner_id': team_a_id,
                'maps': [
                    {'map_number': 1, 'team_a_score': 13, 'team_b_score': 10, 'winner_id': team_a_id},
                    {'map_number': 2, 'team_a_score': 13, 'team_b_score': 8, 'winner_id': team_a_id},
                ]
            }
        )
        self.assertEqual(manual_res.status_code, 200)
        manual_data = manual_res.get_json()
        self.assertTrue(manual_data['success'])
        self.assertEqual(manual_data['result']['match']['winner_id'], team_a_id)
        self.assertTrue(manual_data['result']['match']['is_manual'])

        # 6. Test API: Sim single match roll on second Swiss Stage 1 match
        second_match = s1_matches[1]
        sim_res = self.client.post(
            f'/api/campaign/{cid}/gauntlet/match/sim',
            json={'match_id': second_match['id']}
        )
        self.assertEqual(sim_res.status_code, 200)
        sim_data = sim_res.get_json()
        self.assertTrue(sim_data['success'])
        self.assertIsNotNone(sim_data['result']['match']['winner_id'])

        # 7. Test API: Sim active round
        round_res = self.client.post(f'/api/campaign/{cid}/gauntlet/sim-round', json={})
        self.assertEqual(round_res.status_code, 200)
        self.assertTrue(round_res.get_json()['success'])

        # 8. Test API: Sim entire remaining Gauntlet tournament
        all_res = self.client.post(f'/api/campaign/{cid}/gauntlet/sim-all', json={})
        self.assertEqual(all_res.status_code, 200)
        self.assertTrue(all_res.get_json()['success'])

        # 9. Verify completion state
        updated_data = get_gauntlet_data(cid)
        final_res = updated_data['result']
        self.assertEqual(final_res['status'], 'completed')
        for sk in ('swiss_1', 'swiss_2', 'swiss_3'):
            sw = final_res['swiss_stages'][sk]
            self.assertEqual(sw['status'], 'completed')
            self.assertEqual(len(sw['advancing_teams']), 4)
            self.assertEqual(len(sw['eliminated_teams']), 4)
        self.assertIsNotNone(final_res['champion'])
        self.assertIsNotNone(final_res['runner_up'])

        # 10. Verify Final Standings ranks 1..16
        standings = final_res['final_standings']
        self.assertEqual([r['rank'] for r in standings], list(range(1, 17)))

        # 11. Verify Campaign and Stage transitions
        campaign = db.session.get(Campaign, cid)
        self.assertEqual(campaign.current_stage, 'ewc')
        g_stage = CampaignStage.query.filter_by(campaign_id=cid, stage_key='gauntlet').first()
        self.assertEqual(g_stage.status, 'completed')

        # 12. Verify Champion placement recorded and CP stays paused (0)
        champ_id = final_res['champion']['id']
        champ_cs = CampaignClubState.query.filter_by(campaign_id=cid, club_id=champ_id).first()
        self.assertEqual(champ_cs.get_stage_rank('gauntlet'), 1)
        self.assertEqual(champ_cs.championship_points, 0)


if __name__ == '__main__':
    unittest.main()
