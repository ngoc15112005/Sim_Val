"""
test_campaign_ewc.py — Integration test for Esports World Cup (EWC) in Campaign Mode.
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
    sim_gauntlet_tournament_interactive,
    get_ewc_data,
    resolve_ewc_match_interactive,
    sim_ewc_round_interactive,
    sim_ewc_tournament_interactive,
)


class TestCampaignEWCIntegration(unittest.TestCase):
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

    def test_ewc_pipeline_and_features(self):
        # 1. Progress circuit up to EWC
        campaign = create_campaign("EWC Integration Test", start_year=2027)
        self.cid = campaign.id
        cid = campaign.id

        run_open_qualifier_stage(cid)
        run_kickoff_stage(cid)
        run_master_stage(cid)
        sim_oq_stage1_all(cid)
        sim_stage1_all_interactive(cid)
        sim_ewc_qualifier_all_interactive(cid)
        sim_gauntlet_tournament_interactive(cid)

        # 2. Campaign current stage should now be 'ewc'
        campaign = db.session.get(Campaign, cid)
        self.assertEqual(campaign.current_stage, 'ewc')

        # 3. Verify 24-team EWC stage data initialized
        ewc_data = get_ewc_data(cid)
        self.assertIsNotNone(ewc_data)
        self.assertIn('roster', ewc_data)
        self.assertEqual(len(ewc_data['roster']), 24)
        self.assertEqual(len({t['id'] for t in ewc_data['roster']}), 24)

        res = ewc_data.get('result')
        self.assertIsNotNone(res)
        self.assertEqual(res['status'], 'swiss_qualifier')
        self.assertEqual(len(res['direct_main_swiss']), 8)
        sq = res['swiss_stages']['swiss_qualifier']
        self.assertEqual(len(sq['teams']), 16)
        self.assertEqual(len(sq['matches']), 8)

        # 4. Verify Web Route GET /campaign/<cid>/stage/ewc
        resp = self.client.get(f'/campaign/{cid}/stage/ewc')
        self.assertEqual(resp.status_code, 200)
        self.assertIn('Esports World Cup'.encode('utf-8'), resp.data)

        # 5. Test API: Manual match override on first Qualifier Swiss match
        m1 = sq['matches'][0]
        team_a_id = m1['team_a']['id']

        manual_res = self.client.post(
            f'/api/campaign/{cid}/ewc/match/manual',
            json={
                'match_id': m1['id'],
                'winner_id': team_a_id,
                'maps': [
                    {'map_number': 1, 'team_a_score': 13, 'team_b_score': 9, 'winner_id': team_a_id},
                    {'map_number': 2, 'team_a_score': 13, 'team_b_score': 11, 'winner_id': team_a_id},
                ]
            }
        )
        self.assertEqual(manual_res.status_code, 200)
        manual_data = manual_res.get_json()
        self.assertTrue(manual_data['success'])
        self.assertEqual(manual_data['result']['match']['winner_id'], team_a_id)
        self.assertTrue(manual_data['result']['match']['is_manual'])

        # 6. Test API: Sim single match roll on second Qualifier Swiss match
        m2 = sq['matches'][1]
        sim_res = self.client.post(
            f'/api/campaign/{cid}/ewc/match/sim',
            json={'match_id': m2['id']}
        )
        self.assertEqual(sim_res.status_code, 200)
        sim_data = sim_res.get_json()
        self.assertTrue(sim_data['success'])
        self.assertIsNotNone(sim_data['result']['match']['winner_id'])

        # 7. Test API: Sim active round
        round_res = self.client.post(f'/api/campaign/{cid}/ewc/sim-round', json={})
        self.assertEqual(round_res.status_code, 200)
        self.assertTrue(round_res.get_json()['success'])

        # 8. Test API: Sim entire remaining tournament
        all_res = self.client.post(f'/api/campaign/{cid}/ewc/sim-all', json={})
        self.assertEqual(all_res.status_code, 200)
        self.assertTrue(all_res.get_json()['success'])

        # 9. Verify completion state
        updated_data = get_ewc_data(cid)
        final_res = updated_data['result']
        self.assertEqual(final_res['status'], 'completed')
        self.assertEqual(final_res['swiss_stages']['swiss_qualifier']['status'], 'completed')
        self.assertEqual(final_res['swiss_stages']['main_swiss']['status'], 'completed')
        tp = final_res['playoffs']['matches'].get('third_place_match')
        self.assertIsNotNone(tp)
        self.assertEqual(tp['status'], 'completed')
        self.assertEqual(tp['bo'], 3)
        self.assertEqual(max(tp['team_a_score'], tp['team_b_score']), 2)
        self.assertIsNotNone(final_res['champion'])
        self.assertIsNotNone(final_res['runner_up'])
        self.assertIsNotNone(final_res['third_place'])
        self.assertIsNotNone(final_res['fourth_place'])
        self.assertEqual(final_res['third_place'].get('id') or final_res['third_place'].get('club_id'), tp['winner_id'])
        self.assertEqual(final_res['fourth_place'].get('id') or final_res['fourth_place'].get('club_id'), tp['loser_id'])
        self.assertEqual(len(final_res['semifinalists']), 2)

        # Verify page renders 3rd-place Bo3 match card and prize split ($400K vs $250K)
        from models import CampaignStagePlacement
        p3 = CampaignStagePlacement.query.filter_by(campaign_id=cid, stage_key='ewc', rank=3).first()
        p4 = CampaignStagePlacement.query.filter_by(campaign_id=cid, stage_key='ewc', rank=4).first()
        self.assertIsNotNone(p3)
        self.assertIsNotNone(p4)
        self.assertEqual(p3.prize_money, 400_000)
        self.assertEqual(p4.prize_money, 250_000)
        view_done = self.client.get(f'/campaign/{cid}/stage/ewc')
        self.assertEqual(view_done.status_code, 200)
        self.assertIn('Tranh Hạng 3', view_done.data.decode('utf-8'))

        # 10. Verify Standings (24 teams total, ranks 1..24, 0 CP)
        standings = final_res['final_standings']
        self.assertEqual(len(standings), 24)
        self.assertEqual([r['rank'] for r in standings], list(range(1, 25)))
        for s in standings:
            self.assertEqual(s.get('cp', 0), 0)

        # 11. Verify Campaign transition to 'oq_stage2'
        campaign = db.session.get(Campaign, cid)
        self.assertEqual(campaign.current_stage, 'oq_stage2')
        ewc_stage = CampaignStage.query.filter_by(campaign_id=cid, stage_key='ewc').first()
        self.assertEqual(ewc_stage.status, 'completed')


if __name__ == '__main__':
    unittest.main()
