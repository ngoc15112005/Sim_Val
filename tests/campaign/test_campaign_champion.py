"""
test_campaign_champion.py — Integration test for VALORANT Champions Paris in Campaign Mode.
"""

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
    sim_ewc_tournament_interactive,
    sim_oq_stage2_all,
    sim_stage2_all_interactive,
    get_champion_data,
    resolve_champion_match_interactive,
    sim_champion_round_interactive,
    sim_champion_tournament_interactive,
)


class TestCampaignChampionIntegration(unittest.TestCase):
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

    def test_champion_full_circuit_and_mechanics(self):
        # 1. Advance campaign through VCT Stage 2
        campaign = create_campaign("Champions Paris Integration Test", start_year=2027)
        self.cid = campaign.id
        cid = campaign.id

        run_open_qualifier_stage(cid)
        run_kickoff_stage(cid)
        run_master_stage(cid)
        sim_oq_stage1_all(cid)
        sim_stage1_all_interactive(cid)
        sim_ewc_qualifier_all_interactive(cid)
        sim_gauntlet_tournament_interactive(cid)
        sim_ewc_tournament_interactive(cid)
        sim_oq_stage2_all(cid)
        sim_stage2_all_interactive(cid)

        # 2. Campaign current stage should now be 'champion'
        campaign = db.session.get(Campaign, cid)
        self.assertEqual(campaign.current_stage, 'champion')

        # Snapshot pre-Champions story_rating before Champions runs
        pre_champ_ratings = {
            cs.club_id: cs.story_rating
            for cs in CampaignClubState.query.filter_by(campaign_id=cid).all()
        }

        # 3. Verify Champions data structure and 32-team unique roster
        ch_data = get_champion_data(cid)
        self.assertIsNotNone(ch_data)
        self.assertIn('roster', ch_data)
        self.assertEqual(len(ch_data['roster']), 32)
        self.assertEqual(len({t['id'] for t in ch_data['roster']}), 32)

        res = ch_data.get('result')
        self.assertIsNotNone(res)
        self.assertEqual(res['status'], 'swiss_1')
        self.assertEqual(len(res['stage1_teams']), 16)
        self.assertEqual(len(res['waiting_stage2']), 8)
        self.assertEqual(len(res['waiting_stage3']), 8)

        sw1 = res['swiss_stages']['swiss_1']
        self.assertEqual(len(sw1['matches']), 8)

        # 4. Test Web Route GET /campaign/<cid>/stage/champion
        resp = self.client.get(f'/campaign/{cid}/stage/champion')
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b'VALORANT Champions', resp.data)

        # 5. Test manual match override on Stage 1 Swiss Match 1
        m1 = sw1['matches'][0]
        team_a_id = m1['team_a']['id'] if 'id' in m1['team_a'] else m1['team_a']['club_id']

        man_res = self.client.post(
            f'/api/campaign/{cid}/champion/match/manual',
            json={
                'match_id': m1['id'],
                'winner_id': team_a_id,
                'maps': [
                    {'map_number': 1, 'team_a_score': 13, 'team_b_score': 8, 'winner_id': team_a_id},
                    {'map_number': 2, 'team_a_score': 13, 'team_b_score': 10, 'winner_id': team_a_id},
                ]
            }
        )
        self.assertEqual(man_res.status_code, 200)
        man_json = man_res.get_json()
        self.assertTrue(man_json['success'])

        # Verify match updated
        ch_data = get_champion_data(cid)
        up_m1 = next(m for m in ch_data['result']['swiss_stages']['swiss_1']['matches'] if m['id'] == m1['id'])
        self.assertEqual(up_m1['status'], 'completed')
        self.assertEqual(up_m1['winner_id'], team_a_id)
        self.assertEqual(up_m1['team_a_score'], 2)

        # 6. Test match roll on Stage 1 Swiss Match 2
        m2 = sw1['matches'][1]
        roll_res = self.client.post(
            f'/api/campaign/{cid}/champion/match/sim',
            json={'match_id': m2['id']}
        )
        self.assertEqual(roll_res.status_code, 200)
        self.assertTrue(roll_res.get_json()['success'])

        # 7. Test Sim Round
        rnd_res = self.client.post(f'/api/campaign/{cid}/champion/sim-round', json={})
        self.assertEqual(rnd_res.status_code, 200)
        self.assertTrue(rnd_res.get_json()['success'])

        # 8. Test Sim All Champions
        all_res = self.client.post(f'/api/campaign/{cid}/champion/sim-all', json={})
        self.assertEqual(all_res.status_code, 200)
        self.assertTrue(all_res.get_json()['success'])

        # 9. Verify tournament completed, podium, and 32-team standings
        ch_data = get_champion_data(cid)
        final_res = ch_data['result']
        self.assertEqual(final_res['status'], 'completed')
        for sk in ('swiss_1', 'swiss_2', 'swiss_3'):
            self.assertEqual(final_res['swiss_stages'][sk]['status'], 'completed')
        self.assertIsNone(final_res['playoffs']['matches'].get('third_place_match'))
        self.assertIsNotNone(final_res['champion'])
        self.assertIsNotNone(final_res['runner_up'])
        self.assertEqual(len(final_res['semifinalists']), 2)
        self.assertEqual(len(final_res['final_standings']), 32)
        self.assertEqual([r['rank'] for r in final_res['final_standings']], list(range(1, 33)))

        # 10. Check Story rating reward (+10) applied to World Champion
        champ_id = final_res['champion']['id'] if 'id' in final_res['champion'] else final_res['champion']['club_id']
        champ_state = CampaignClubState.query.filter_by(campaign_id=cid, club_id=champ_id).first()
        self.assertIsNotNone(champ_state)
        self.assertEqual(champ_state.story_rating, min(99, pre_champ_ratings[champ_id] + 10))

        # 11. Check campaign transitioned to 'season_summary'
        campaign = db.session.get(Campaign, cid)
        self.assertEqual(campaign.current_stage, 'season_summary')

        champ_stage = CampaignStage.query.filter_by(campaign_id=cid, stage_key='champion').first()
        self.assertEqual(champ_stage.status, 'completed')

        summary_stage = CampaignStage.query.filter_by(campaign_id=cid, stage_key='season_summary').first()
        self.assertIsNotNone(summary_stage)


if __name__ == '__main__':
    unittest.main()
