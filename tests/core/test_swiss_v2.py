"""Unit tests for engine.format.swiss_v2 (8-team and 16-team Bo3 Swiss engine)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..')))

from engine.format.swiss_v2 import (
    SWISS_8_LOSS_TARGET,
    SWISS_8_MAX_ROUNDS,
    SWISS_8_WIN_TARGET,
    SWISS_LOSS_TARGET,
    SWISS_MAX_ROUNDS,
    SWISS_WIN_TARGET,
    compute_swiss_standings,
    generate_swiss_round_pairings,
    init_swiss_stage_state,
    resolve_swiss_stage_match,
)


def _make_teams(count):
    regions = ['americas', 'emea', 'pacific', 'china']
    teams = []
    for i in range(1, count + 1):
        teams.append({
            'id': 100 + i,
            'club_id': 100 + i,
            'code': f'T{i:02d}',
            'name': f'Team {i:02d}',
            'region': regions[(i - 1) % 4],
            'stage_seed': i,
        })
    return teams


def _deterministic_sim(team_a, team_b, override=None, prior_a=0, prior_b=0):
    if override and override.get('winner_id') is not None:
        w_id = override['winner_id']
        a_wins = (w_id == team_a['id'])
    else:
        # Higher seed (smaller initial_seed) wins 2-0, unless overridden
        a_wins = team_a['initial_seed'] < team_b['initial_seed']

    winner = team_a if a_wins else team_b
    loser = team_b if a_wins else team_a
    sa, sb = (2, 0) if a_wins else (0, 2)
    return {
        'team_a': team_a,
        'team_b': team_b,
        'team_a_id': team_a['id'],
        'team_b_id': team_b['id'],
        'team_a_score': sa,
        'team_b_score': sb,
        'winner': winner,
        'loser': loser,
        'winner_id': winner['id'],
        'loser_id': loser['id'],
        'maps': [
            {'map': 'Ascent', 'a_score': 13 if a_wins else 7, 'b_score': 7 if a_wins else 13},
            {'map': 'Haven', 'a_score': 13 if a_wins else 9, 'b_score': 9 if a_wins else 13},
        ],
        'bo': 3,
        'is_manual': bool(override),
    }


def _upset_every_other_sim(team_a, team_b, override=None, prior_a=0, prior_b=0):
    # Alternates winner parity by seed sum to force mixed W-L brackets and odd 2-1/1-2 pools
    a_wins = ((team_a['initial_seed'] + team_b['initial_seed'] + prior_a) % 2 == 0)
    if override and override.get('winner_id') is not None:
        a_wins = (override['winner_id'] == team_a['id'])
    winner = team_a if a_wins else team_b
    loser = team_b if a_wins else team_a
    sa, sb = (2, 1) if a_wins else (1, 2)
    return {
        'team_a': team_a,
        'team_b': team_b,
        'team_a_id': team_a['id'],
        'team_b_id': team_b['id'],
        'team_a_score': sa,
        'team_b_score': sb,
        'winner': winner,
        'loser': loser,
        'winner_id': winner['id'],
        'loser_id': loser['id'],
        'maps': [],
        'bo': 3,
        'is_manual': bool(override),
    }


class TestSwissV2Engine(unittest.TestCase):
    def test_8_team_full_swiss_2w2l_and_no_rematches(self):
        teams = _make_teams(8)
        state = init_swiss_stage_state('play_in', teams, stage_label='Play-In Stage')
        self.assertEqual(state['win_target'], SWISS_8_WIN_TARGET)
        self.assertEqual(state['loss_target'], SWISS_8_LOSS_TARGET)
        self.assertEqual(state['max_rounds'], SWISS_8_MAX_ROUNDS)
        self.assertEqual(len(state['matches']), 4)

        # Round 1 pairs top half (1..4) against bottom half (5..8)
        for m in state['matches']:
            s_a = m['team_a']['initial_seed']
            s_b = m['team_b']['initial_seed']
            self.assertNotEqual(s_a <= 4, s_b <= 4)

        # Run to completion
        safety = 0
        while state['status'] != 'completed' and safety < 15:
            pending = [m for m in state['matches'] if m['status'] != 'completed']
            self.assertTrue(pending)
            for m in pending:
                resolve_swiss_stage_match(state, m['id'], _deterministic_sim)
            safety += 1

        self.assertEqual(state['status'], 'completed')
        self.assertEqual(len(state['advancing_teams']), 4)
        self.assertEqual(len(state['eliminated_teams']), 4)
        self.assertEqual(state['current_round'], SWISS_8_MAX_ROUNDS)
        self.assertEqual(len(state['matches']), 10)  # 4 (R1) + 4 (R2) + 2 (R3)

        # Zero rematches across all 3 rounds of 8-team 2W/2L Swiss
        seen_pairs = set()
        for m in state['matches']:
            pair = tuple(sorted([m['team_a_id'], m['team_b_id']]))
            self.assertNotIn(pair, seen_pairs, f"Unexpected rematch in R{m['round']}: {pair}")
            seen_pairs.add(pair)

        # Verify Round 3 specifically has 2 matches between 1-1 teams
        r3_matches = [m for m in state['matches'] if m['round'] == 3]
        self.assertEqual(len(r3_matches), 2)
        self.assertTrue(all(m['record_bracket'] == '1-1' for m in r3_matches))

        for row in state['standings'][:4]:
            self.assertEqual(row['wins'], SWISS_8_WIN_TARGET)
            self.assertTrue(row['advanced'])
        for row in state['standings'][4:]:
            self.assertEqual(row['losses'], SWISS_8_LOSS_TARGET)
            self.assertTrue(row['eliminated'])

    def test_8_team_explicit_3w3l_handles_odd_round4_compatibility(self):
        teams = _make_teams(8)
        state = init_swiss_stage_state(
            'play_in_3w', teams, stage_label='3W Play-In',
            win_target=3, loss_target=3, max_rounds=5,
        )
        safety = 0
        while state['status'] != 'completed' and safety < 30:
            pending = [m for m in state['matches'] if m['status'] != 'completed']
            self.assertTrue(pending)
            for m in pending:
                resolve_swiss_stage_match(state, m['id'], _deterministic_sim)
            safety += 1

        self.assertEqual(state['status'], 'completed')
        self.assertEqual(len(state['advancing_teams']), 4)
        self.assertEqual(len(state['eliminated_teams']), 4)
        self.assertLessEqual(state['current_round'], SWISS_MAX_ROUNDS)

        r4_matches = [m for m in state['matches'] if m['round'] == 4]
        self.assertEqual(len(r4_matches), 3)
        self.assertIn('2-1 vs 1-2', [m['record_bracket'] for m in r4_matches])

    def test_8_team_upset_swiss_zero_rematches(self):
        teams = _make_teams(8)
        state = init_swiss_stage_state('play_in_upset', teams)
        while state['status'] != 'completed':
            pending = [m for m in state['matches'] if m['status'] != 'completed']
            self.assertTrue(pending)
            for m in pending:
                resolve_swiss_stage_match(state, m['id'], _upset_every_other_sim)

        self.assertEqual(len(state['advancing_teams']), 4)
        self.assertEqual(len(state['eliminated_teams']), 4)
        seen_pairs = set()
        for m in state['matches']:
            pair = tuple(sorted([m['team_a_id'], m['team_b_id']]))
            self.assertNotIn(pair, seen_pairs, f"Duplicate rematch detected: {pair}")
            seen_pairs.add(pair)

    def test_16_team_full_swiss_with_upsets_zero_rematches(self):
        teams = _make_teams(16)
        state = init_swiss_stage_state('main16', teams, stage_label='16-Team Swiss')
        self.assertEqual(len(state['matches']), 8)

        while state['status'] != 'completed':
            pending = [m for m in state['matches'] if m['status'] != 'completed']
            self.assertTrue(pending)
            for m in pending:
                resolve_swiss_stage_match(state, m['id'], _upset_every_other_sim)

        self.assertEqual(len(state['advancing_teams']), 8)
        self.assertEqual(len(state['eliminated_teams']), 8)
        self.assertLessEqual(state['current_round'], SWISS_MAX_ROUNDS)

        seen_pairs = set()
        for m in state['matches']:
            pair = tuple(sorted([m['team_a_id'], m['team_b_id']]))
            self.assertNotIn(pair, seen_pairs, f"Duplicate rematch detected in 16-team Swiss: {pair}")
            seen_pairs.add(pair)

    def test_tiebreakers_buchholz_mapdiff_h2h_seed(self):
        # Construct 4 teams with identical 1-1 records and verify tie-break sorting
        teams = _make_teams(4)
        # Seeded 1..4
        for idx, t in enumerate(teams, start=1):
            t['initial_seed'] = idx

        # T1 beat T2 (both finish 1-1), T3 beat T4 -> T1 opp T2 (1W) + T4 (0W?)
        # Build explicit 4-match history where T1 and T2 are both 1-1:
        # M1: T1 beats T2 2-0 (T1 +2 md, T2 -2 md)
        # M2: T3 beats T1 2-1 (T3 has 2W total; T1 -1 md -> net +1)
        # M3: T2 beats T4 2-0 (T2 +2 md -> net 0; T4 has 0W)
        # M4: T3 beats T4 2-0 (T3 = 2-0, T4 = 0-2)
        matches = [
            {'status': 'completed', 'team_a_id': 101, 'team_b_id': 102, 'team_a_score': 2, 'team_b_score': 0, 'winner_id': 101},
            {'status': 'completed', 'team_a_id': 103, 'team_b_id': 101, 'team_a_score': 2, 'team_b_score': 1, 'winner_id': 103},
            {'status': 'completed', 'team_a_id': 102, 'team_b_id': 104, 'team_a_score': 2, 'team_b_score': 0, 'winner_id': 102},
            {'status': 'completed', 'team_a_id': 103, 'team_b_id': 104, 'team_a_score': 2, 'team_b_score': 0, 'winner_id': 103},
        ]
        # T1 opps: T2 (1W) + T3 (2W) => Buchholz 3
        # T2 opps: T1 (1W) + T4 (0W) => Buchholz 1
        standings = compute_swiss_standings(teams, matches)
        self.assertEqual([s['club_id'] for s in standings], [103, 101, 102, 104])
        self.assertEqual(standings[1]['buchholz'], 3)
        self.assertEqual(standings[2]['buchholz'], 1)

        # Now test H2H tiebreak when W-L, Buchholz, and Map Diff are equal between T1 and T2
        # Give T1 vs T2 2-1 (+1 md), T1 loses to T4 1-2 (-1 md => net 0, opp T4=1W + T2=1W => bh=2)
        # T2 beats T3 2-0 (+2 md, net +1? Wait: T2 lost 1-2 to T1 (-1) + beat T3 2-1 (+1) => net 0! opps T1=1W + T3=1W => bh=2)
        h2h_matches = [
            {'status': 'completed', 'team_a_id': 101, 'team_b_id': 102, 'team_a_score': 2, 'team_b_score': 1, 'winner_id': 101},
            {'status': 'completed', 'team_a_id': 101, 'team_b_id': 104, 'team_a_score': 1, 'team_b_score': 2, 'winner_id': 104},
            {'status': 'completed', 'team_a_id': 102, 'team_b_id': 103, 'team_a_score': 2, 'team_b_score': 1, 'winner_id': 102},
            {'status': 'completed', 'team_a_id': 103, 'team_b_id': 104, 'team_a_score': 2, 'team_b_score': 0, 'winner_id': 103},
        ]
        #Wait: T1 wins over T2 (bh: T2=1W, T4=1W -> 2), T2 beats T3 (bh: T1=1W, T3=1W -> 2). Both 1-1, bh=2, md=0!
        # Let's swap T1/T2 seeds so T2 has better initial seed (1) vs T1 (2), confirming H2H beats initial_seed!
        teams[0]['initial_seed'] = 2
        teams[1]['initial_seed'] = 1
        standings_h2h = compute_swiss_standings(teams, h2h_matches)
        pos_t1 = next(i for i, s in enumerate(standings_h2h) if s['club_id'] == 101)
        pos_t2 = next(i for i, s in enumerate(standings_h2h) if s['club_id'] == 102)
        self.assertLess(pos_t1, pos_t2, "T1 beat T2 H2H so T1 must rank above T2 even with worse initial seed")

    def test_cascade_edit_round1_resets_round2(self):
        teams = _make_teams(8)
        state = init_swiss_stage_state('play_in', teams)
        for m in list(state['matches']):
            resolve_swiss_stage_match(state, m['id'], _deterministic_sim)
        self.assertEqual(state['current_round'], 2)
        self.assertGreater(len(state['matches']), 4)

        # Flip a Round 1 match after completing Round 2 match 1 too
        r2_m1 = next(m for m in state['matches'] if m['round'] == 2)
        resolve_swiss_stage_match(state, r2_m1['id'], _deterministic_sim)

        r1_m1 = state['matches'][0]
        new_winner = r1_m1['team_b_id'] if r1_m1['winner_id'] == r1_m1['team_a_id'] else r1_m1['team_a_id']
        resolve_swiss_stage_match(state, r1_m1['id'], _deterministic_sim, winner_id=new_winner)
        self.assertEqual(state['current_round'], 2)
        self.assertEqual(len(state['matches']), 8)
        self.assertEqual(state['matches'][0]['winner_id'], new_winner)
        # Freshly generated Round 2 matches must all be pending
        self.assertTrue(all(m['status'] == 'pending' for m in state['matches'] if m['round'] == 2))


if __name__ == '__main__':
    unittest.main()
