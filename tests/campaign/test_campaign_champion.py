"""
test_campaign_champion.py — Integration test for VALORANT Champions Paris in Campaign Mode.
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
    sim_ewc_tournament_interactive,
    sim_oq_stage2_all,
    sim_stage2_all_interactive,
    get_master_data,
    get_oq_stage1_data,
    get_stage1_data,
    get_ewc_qualifier_data,
    get_gauntlet_data,
    get_ewc_data,
    get_oq_stage2_data,
    get_stage2_data,
    get_champion_data,
    _champion_result_matches_roster,
    _tournament_result_matches_roster,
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
        self.assertEqual(len(final_res['final_standings']), 32)
        self.assertEqual([r['rank'] for r in final_res['final_standings']], list(range(1, 33)))

        # Verify 3rd vs 4th prize money split ($300K vs $180K)
        from models import CampaignStagePlacement
        p3 = CampaignStagePlacement.query.filter_by(campaign_id=cid, stage_key='champion', rank=3).first()
        p4 = CampaignStagePlacement.query.filter_by(campaign_id=cid, stage_key='champion', rank=4).first()
        self.assertIsNotNone(p3)
        self.assertIsNotNone(p4)
        self.assertEqual(p3.prize_money, 300_000)
        self.assertEqual(p4.prize_money, 180_000)

        # Verify V2 hover per-map score details and 3rd-place decider card render cleanly
        resp_done = self.client.get(f'/campaign/{cid}/stage/champion')
        self.assertEqual(resp_done.status_code, 200)
        done_html = resp_done.data.decode('utf-8')
        self.assertIn('class="v2-maps-detail"', done_html)
        self.assertIn('class="map-pill"', done_html)
        self.assertIn('Tranh Hạng 3', done_html)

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

    def test_premature_hub_and_stage_visits_never_poison_future_stages(self):
        """Regression: visiting Hub or /stage/champion before Stage 2 must never create stale fallback results."""
        campaign = create_campaign("Premature Visit Regression Test", start_year=2027)
        self.cid = campaign.id
        cid = campaign.id

        future_views = [
            f'/campaign/{cid}',
            f'/campaign/{cid}/stage/master',
            f'/campaign/{cid}/stage/oq_stage1',
            f'/campaign/{cid}/stage/ewc_qualifier',
            f'/campaign/{cid}/stage/gauntlet',
            f'/campaign/{cid}/stage/ewc',
            f'/campaign/{cid}/stage/oq_stage2',
            f'/campaign/{cid}/stage/stage2',
            f'/campaign/{cid}/stage/champion',
        ]
        # Visit Hub and all future stage URLs while still in Open Qualifier
        for url in future_views:
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, f"Unexpected status for {url}")
            if url.endswith('/stage/champion'):
                self.assertIn('Chưa Mở Khóa', resp.data.decode('utf-8'))

        # Verify no future stages were created before their prerequisite completed
        created_keys = {
            st.stage_key
            for st in CampaignStage.query.filter_by(campaign_id=cid, year=2027).all()
        }
        self.assertEqual(created_keys, {'open_qualifier'})

        # Step through the entire season, hitting Hub & Champion prematurely between EVERY stage
        run_open_qualifier_stage(cid)
        self.assertEqual(self.client.get(f'/campaign/{cid}').status_code, 200)
        self.assertIsNone(get_oq_stage1_data(cid))
        self.assertIsNone(get_champion_data(cid))

        run_kickoff_stage(cid)
        self.assertEqual(self.client.get(f'/campaign/{cid}').status_code, 200)
        self.assertEqual(self.client.get(f'/campaign/{cid}/stage/champion').status_code, 200)
        self.assertIsNone(get_champion_data(cid))

        run_master_stage(cid)
        self.assertEqual(self.client.get(f'/campaign/{cid}').status_code, 200)
        self.assertIsNotNone(get_oq_stage1_data(cid))
        self.assertIsNone(get_ewc_qualifier_data(cid))

        sim_oq_stage1_all(cid)
        self.assertEqual(self.client.get(f'/campaign/{cid}').status_code, 200)
        self.assertIsNotNone(get_stage1_data(cid))
        self.assertIsNone(get_ewc_qualifier_data(cid))
        self.assertIsNone(get_oq_stage2_data(cid))

        sim_stage1_all_interactive(cid)
        self.assertEqual(self.client.get(f'/campaign/{cid}').status_code, 200)
        self.assertIsNotNone(get_ewc_qualifier_data(cid))
        self.assertIsNone(get_oq_stage2_data(cid))
        self.assertIsNone(get_champion_data(cid))

        sim_ewc_qualifier_all_interactive(cid)
        sim_gauntlet_tournament_interactive(cid)
        self.assertEqual(self.client.get(f'/campaign/{cid}').status_code, 200)
        self.assertIsNone(get_oq_stage2_data(cid))
        self.assertIsNone(get_stage2_data(cid))
        self.assertIsNone(get_champion_data(cid))

        sim_ewc_tournament_interactive(cid)
        self.assertEqual(self.client.get(f'/campaign/{cid}').status_code, 200)
        self.assertIsNotNone(get_oq_stage2_data(cid))
        self.assertIsNone(get_stage2_data(cid))
        self.assertIsNone(get_champion_data(cid))

        sim_oq_stage2_all(cid)
        self.assertEqual(self.client.get(f'/campaign/{cid}').status_code, 200)
        self.assertIsNotNone(get_stage2_data(cid))
        self.assertIsNone(get_champion_data(cid))

        # Now complete Stage 2 -> Champions must unlock cleanly with matching 32 teams across every tier
        sim_stage2_all_interactive(cid)
        ch_data = get_champion_data(cid)
        self.assertIsNotNone(ch_data)
        self.assertTrue(ch_data.get('snapshot_locked'))
        roster = ch_data['roster']
        res = ch_data['result']
        self.assertEqual(len(roster), 32)
        self.assertTrue(_champion_result_matches_roster(res, roster))

        # Verify tier partition strictly matches roster entry_stage (16 + 8 + 8)
        s1_roster_ids = {t['id'] for t in roster if t.get('entry_stage') == 'stage1'}
        s2_roster_ids = {t['id'] for t in roster if t.get('entry_stage') == 'stage2'}
        s3_roster_ids = {t['id'] for t in roster if t.get('entry_stage') == 'stage3'}
        self.assertEqual(len(s1_roster_ids), 16)
        self.assertEqual(len(s2_roster_ids), 8)
        self.assertEqual(len(s3_roster_ids), 8)
        self.assertFalse(s1_roster_ids & s2_roster_ids)
        self.assertFalse(s1_roster_ids & s3_roster_ids)
        self.assertFalse(s2_roster_ids & s3_roster_ids)

        sw1_ids = {t['id'] for t in res['swiss_stages']['swiss_1']['teams']}
        w2_ids = {t['id'] for t in res['waiting_stage2']}
        w3_ids = {t['id'] for t in res['waiting_stage3']}
        self.assertEqual(sw1_ids, s1_roster_ids)
        self.assertEqual(w2_ids, s2_roster_ids)
        self.assertEqual(w3_ids, s3_roster_ids)

        # Verify Master, Gauntlet, and EWC rosters match their results too
        m_data = get_master_data(cid)
        g_data = get_gauntlet_data(cid)
        ewc_data = get_ewc_data(cid)
        self.assertTrue(_tournament_result_matches_roster(m_data['result'], m_data['roster'], 12))
        self.assertTrue(_tournament_result_matches_roster(g_data['result'], g_data['roster'], 16))
        self.assertTrue(_tournament_result_matches_roster(ewc_data['result'], ewc_data['roster'], 24))

        # Verify self-heal if Champions result is somehow stale/mismatched while unconfirmed
        champ_stage = CampaignStage.query.filter_by(campaign_id=cid, year=2027, stage_key='champion').first()
        broken_data = json.loads(champ_stage.stage_data)
        broken_data['result']['stage1_teams'] = list(reversed(roster[:16]))
        broken_data['result']['swiss_stages']['swiss_1']['teams'] = list(reversed(roster[:16]))
        champ_stage.stage_data = json.dumps(broken_data)
        db.session.commit()

        healed = get_champion_data(cid)
        self.assertTrue(_champion_result_matches_roster(healed['result'], healed['roster']))


if __name__ == '__main__':
    unittest.main()
