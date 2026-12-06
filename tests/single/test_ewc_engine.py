"""Pure unit tests for 24-team EWC simulation engine."""

import unittest

from engine.format.ewc_sim import (
    get_ewc_all_matches,
    init_ewc_state,
    resolve_ewc_match,
    sim_ewc_remaining,
    sim_ewc_round,
)


class TestEWCEngine(unittest.TestCase):
    def setUp(self):
        regions = ['pacific', 'americas', 'emea', 'china']
        self.teams = []
        tid = 1
        for r in regions:
            for pool in range(1, 7):
                self.teams.append({
                    'id': tid,
                    'club_id': tid,
                    'name': f"{r[:3].upper()} Team {pool}",
                    'short_code': f"{r[:3].upper()}{pool}",
                    'region': r,
                    'regional_seed': 1 if pool <= 2 else (2 if pool <= 4 else 4),
                    'entry_stage': 'main_swiss' if pool <= 2 else 'swiss_qualifier',
                    'story_rating': 90 - pool * 2,
                })
                tid += 1

    def test_init_and_full_simulation_24(self):
        state = init_ewc_state(self.teams)
        self.assertEqual(state['status'], 'swiss_qualifier')
        self.assertEqual(len(state['direct_main_swiss']), 8)
        self.assertEqual(len(state['swiss_stages']['swiss_qualifier']['teams']), 16)
        self.assertEqual(state['swiss_stages']['main_swiss']['status'], 'waiting')

        total = sim_ewc_remaining(state)
        self.assertGreaterEqual(total, 73)  # 33+ Qualifier + 33+ Main Swiss + 7 SE Playoffs
        self.assertEqual(state['status'], 'completed')
        self.assertIsNotNone(state['champion'])
        self.assertIsNotNone(state['runner_up'])
        self.assertEqual(len(state['semifinalists']), 2)
        self.assertEqual(len(state['final_standings']), 24)
        self.assertEqual([r['rank'] for r in state['final_standings']], list(range(1, 25)))
        self.assertEqual(len(get_ewc_all_matches(state)), total)

    def test_manual_override_and_cascade_reset(self):
        state = init_ewc_state(self.teams)
        m1 = state['swiss_stages']['swiss_qualifier']['matches'][0]
        forced_a = m1['team_a']['id']
        resolve_ewc_match(state, m1['id'], winner_id=forced_a)
        self.assertEqual(m1['winner_id'], forced_a)
        self.assertTrue(m1['is_manual'])

        sim_ewc_remaining(state)
        self.assertEqual(state['status'], 'completed')

        # Override m1 to the opposite team -> must cascade reset Main Swiss & Playoffs
        forced_b = m1['team_b']['id']
        resolve_ewc_match(state, m1['id'], winner_id=forced_b)
        self.assertEqual(state['status'], 'swiss_qualifier')
        self.assertEqual(state['swiss_stages']['main_swiss']['status'], 'waiting')
        self.assertIsNone(state['champion'])


if __name__ == '__main__':
    unittest.main()
