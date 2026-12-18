"""Tests for Single Tournament Mode VCT Gauntlet (16 teams, 3x 8-team Bo3 Swiss + 4-team DE)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..')))

from app import create_app
from engine.format.gauntlet_sim import (
    init_gauntlet_state,
    resolve_gauntlet_match,
    simulate_gauntlet_tournament,
)
from engine.tournament import (
    create_tournament,
    generate_bracket,
    simulate_all_pending,
    simulate_round,
)
from models import Club, Match, Tournament, db
from services.bracket_service import (
    get_final_standings,
    get_swiss_data,
    group_playoff_rounds,
)


class TestSingleGauntletEngineAndLifecycle(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.client = self.app.test_client()
        self.app_context = self.app.app_context()
        self.app_context.push()
        self.created_tour_ids = []

    def tearDown(self):
        for tid in self.created_tour_ids:
            t = db.session.get(Tournament, tid)
            if t:
                db.session.delete(t)
        db.session.commit()
        db.session.remove()
        self.app_context.pop()

    def test_pure_gauntlet_sim_tiers_playoffs_and_cascade(self):
        regs = ['americas', 'emea', 'pacific', 'china']
        teams = []
        idx = 1
        for reg in regs:
            for rseed in (1, 2, 3, 4):
                teams.append({
                    'id': idx,
                    'club_id': idx,
                    'short_code': f'G{idx:02d}',
                    'name': f'Gauntlet Team {idx:02d}',
                    'region': reg,
                    'regional_seed': rseed,
                    'rating': 1650 - rseed * 20 - idx,
                })
                idx += 1

        res = simulate_gauntlet_tournament(teams)
        self.assertEqual(res['status'], 'completed')
        self.assertEqual(len(res['final_standings']), 16)
        self.assertEqual([r['rank'] for r in res['final_standings']], list(range(1, 17)))

        # Check Playoff BO rules: Upper + Lower SF are Bo3, Lower Final + Grand Final are Bo5
        po = res['playoffs']['matches']
        for m_id in ('upper_sf_1', 'upper_sf_2', 'upper_final', 'lower_semifinal'):
            self.assertEqual(po[m_id]['bo'], 3)
        for m_id in ('lower_final', 'grand_final'):
            self.assertEqual(po[m_id]['bo'], 5)

        # Test Playoff cascade override on upper_sf_1 resets downstream playoff matches
        usf1 = po['upper_sf_1']
        flipped_w = usf1['team_b_id'] if usf1['winner_id'] == usf1['team_a_id'] else usf1['team_a_id']
        resolve_gauntlet_match(res, 'upper_sf_1', winner_id=flipped_w)
        self.assertEqual(res['status'], 'playoffs')
        self.assertIsNone(res['champion'])
        self.assertEqual(po['upper_final']['status'], 'pending')
        self.assertEqual(po['lower_semifinal']['status'], 'pending')
        self.assertEqual(po['lower_final']['status'], 'waiting')
        self.assertEqual(po['grand_final']['status'], 'waiting')

    def test_single_tournament_gauntlet_db_round_progression_and_web_view(self):
        clubs = Club.query.order_by(Club.id.asc()).limit(16).all()
        self.assertEqual(len(clubs), 16)
        cids = [c.id for c in clubs]
        rseeds = [((i // 4) + 1) for i in range(16)]  # 4 of Seed 1, 2, 3, 4

        tour = create_tournament('gauntlet', '[TEST] VCT Gauntlet Single', cids, regional_seeds=rseeds)
        self.created_tour_ids.append(tour.id)
        generate_bracket(tour)
        db.session.commit()

        self.assertEqual(tour.status, 'swiss_1')
        s1_r1 = Match.query.filter_by(tournament_id=tour.id, round_type='swiss_1', round_name='swiss1_round1').all()
        self.assertEqual(len(s1_r1), 4)

        # Simulate Round 1 of Stage 1 selectively
        round_out = simulate_round(tour, round_name='swiss1_round1')
        self.assertEqual(round_out['simulated_count'], 4)
        self.assertEqual(tour.status, 'swiss_1')

        # Render /tournament/<id> in progress
        resp = self.client.get(f'/tournament/{tour.id}')
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b'Swiss Stage 1', resp.data)
        self.assertIn(b'Swiss Stage 2', resp.data)
        self.assertIn(b'Swiss Stage 3', resp.data)

        # Complete entire tournament
        simulate_all_pending(tour)
        db.session.commit()
        self.assertEqual(tour.status, 'finished')

        sw_data = get_swiss_data(tour)
        self.assertTrue(sw_data['is_gauntlet'])
        self.assertEqual(len(sw_data['swiss_stages']), 3)
        for stg in sw_data['swiss_stages']:
            self.assertTrue(stg['unlocked'])
            self.assertTrue(stg['completed'])
            self.assertEqual(len(stg['rounds']), 3)
            self.assertEqual(sum(1 for row in stg['standings'] if row['advanced']), 4)
            self.assertEqual(sum(1 for row in stg['standings'] if row['eliminated']), 4)
            for row in stg['standings']:
                self.assertLessEqual(max(row['wins'], row['losses']), 2)

        po = group_playoff_rounds(tour)
        self.assertEqual(len(po['upper']['upper_semifinals']), 2)
        self.assertEqual(len(po['upper']['upper_final']), 1)
        self.assertEqual(len(po['lower']['lower_semifinals']), 1)
        self.assertEqual(len(po['lower']['lower_final']), 1)
        self.assertEqual(len(po['grand']), 1)

        final_standings = get_final_standings(tour)
        self.assertEqual(len(final_standings), 16)
        self.assertEqual([row['rank'] for row in final_standings], list(range(1, 17)))

        resp_done = self.client.get(f'/tournament/{tour.id}')
        self.assertEqual(resp_done.status_code, 200)


if __name__ == '__main__':
    unittest.main()
