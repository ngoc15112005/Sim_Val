import unittest

from engine.global_elo import (
    DEFAULT_BASE_ELO,
    compute_series_elo_update,
    elo_to_season_rating_display,
    expected_win_prob,
    get_global_elo_tier,
    get_placement_bonus,
    replay_season_global_elo,
    resolve_stage_k_factor,
    sort_global_elo_entries,
)


class TestGlobalEloMathAndTiebreaks(unittest.TestCase):
    def test_stage_k_factors_all_events(self):
        self.assertEqual(resolve_stage_k_factor('open_qualifier'), 8.0)
        self.assertEqual(resolve_stage_k_factor('oq_stage1'), 8.0)
        self.assertEqual(resolve_stage_k_factor('oq_stage2'), 8.0)
        self.assertEqual(resolve_stage_k_factor('ewc_qualifier'), 10.0)
        self.assertEqual(resolve_stage_k_factor('kickoff'), 16.0)
        self.assertEqual(resolve_stage_k_factor('stage1'), 16.0)
        self.assertEqual(resolve_stage_k_factor('stage2'), 16.0)
        self.assertEqual(resolve_stage_k_factor('master'), 24.0)
        self.assertEqual(resolve_stage_k_factor('major'), 24.0)
        self.assertEqual(resolve_stage_k_factor('gauntlet'), 24.0)
        self.assertEqual(resolve_stage_k_factor('ewc'), 28.0)
        self.assertEqual(resolve_stage_k_factor('champion'), 32.0)

    def test_zero_sum_series_update_and_equal_elo_half_k(self):
        new_w, new_l, delta = compute_series_elo_update(1500.0, 1500.0, 24.0)
        self.assertAlmostEqual(delta, 12.0, places=9)
        self.assertAlmostEqual(new_w, 1512.0, places=9)
        self.assertAlmostEqual(new_l, 1488.0, places=9)
        self.assertAlmostEqual(new_w + new_l, 3000.0, places=9)

        # Asymmetric upset yields higher delta than expected favorite win, still strictly zero-sum
        up_w, up_l, up_delta = compute_series_elo_update(1400.0, 1600.0, 16.0)
        fav_w, fav_l, fav_delta = compute_series_elo_update(1600.0, 1400.0, 16.0)
        self.assertGreater(up_delta, fav_delta)
        self.assertAlmostEqual(up_w + up_l, 3000.0, places=9)
        self.assertAlmostEqual(fav_w + fav_l, 3000.0, places=9)
        self.assertAlmostEqual(expected_win_prob(1500.0, 1500.0), 0.5, places=9)

    def test_placement_bonus_exact_rates_and_qualifiers_zero(self):
        for q_stage in ('open_qualifier', 'oq_stage1', 'oq_stage2', 'ewc_qualifier'):
            self.assertEqual(get_placement_bonus(q_stage, 1), 0.0)
            self.assertEqual(get_placement_bonus(q_stage, 2), 0.0)

        for reg_stage in ('kickoff', 'stage1', 'stage2'):
            self.assertAlmostEqual(get_placement_bonus(reg_stage, 1), 3.20, places=9)
            self.assertAlmostEqual(get_placement_bonus(reg_stage, 2), 1.92, places=9)
            self.assertAlmostEqual(get_placement_bonus(reg_stage, 3), 0.96, places=9)
            self.assertAlmostEqual(get_placement_bonus(reg_stage, 4), 0.96, places=9)
            self.assertAlmostEqual(get_placement_bonus(reg_stage, 5), 0.48, places=9)
            self.assertAlmostEqual(get_placement_bonus(reg_stage, 8), 0.48, places=9)
            self.assertEqual(get_placement_bonus(reg_stage, 9), 0.0)

        for m_stage in ('master', 'major', 'gauntlet'):
            self.assertAlmostEqual(get_placement_bonus(m_stage, 1), 6.00, places=9)
            self.assertAlmostEqual(get_placement_bonus(m_stage, 2), 3.60, places=9)
            self.assertAlmostEqual(get_placement_bonus(m_stage, 3), 2.40, places=9)
            self.assertAlmostEqual(get_placement_bonus(m_stage, 5), 1.20, places=9)
            self.assertEqual(get_placement_bonus(m_stage, 9), 0.0)

        self.assertAlmostEqual(get_placement_bonus('ewc', 1), 7.00, places=9)
        self.assertAlmostEqual(get_placement_bonus('ewc', 2), 4.20, places=9)
        self.assertAlmostEqual(get_placement_bonus('ewc', 3), 3.36, places=9)
        self.assertAlmostEqual(get_placement_bonus('ewc', 4), 2.24, places=9)
        self.assertAlmostEqual(get_placement_bonus('ewc', 5), 1.40, places=9)

        self.assertAlmostEqual(get_placement_bonus('champion', 1), 8.00, places=9)
        self.assertAlmostEqual(get_placement_bonus('champion', 2), 4.80, places=9)
        self.assertAlmostEqual(get_placement_bonus('champion', 3), 3.84, places=9)
        self.assertAlmostEqual(get_placement_bonus('champion', 4), 2.56, places=9)
        self.assertAlmostEqual(get_placement_bonus('champion', 5), 1.60, places=9)

    def test_invariance_against_map_round_diff_and_idempotency(self):
        clubs = [
            {'club_id': 1, 'name': 'Team Alpha', 'short_code': 'ALP', 'region_slug': 'pacific', 'story_rating': 85},
            {'club_id': 2, 'name': 'Team Beta', 'short_code': 'BET', 'region_slug': 'emea', 'story_rating': 85},
        ]
        # Scenario A: 2-0 stomp (13-1, 13-2 -> map_diff=2, round_diff=23)
        events_stomp = [{
            'series_uid': 'master_m1',
            'stage_key': 'master',
            'winner_id': 1,
            'loser_id': 2,
            'map_diff': 2,
            'round_diff': 23,
            'status': 'completed',
        }]
        # Scenario B: narrow 2-1 overtime win (map_diff=1, round_diff=2)
        events_close = [{
            'series_uid': 'master_m1',
            'stage_key': 'master',
            'winner_id': 1,
            'loser_id': 2,
            'map_diff': 1,
            'round_diff': 2,
            'status': 'completed',
        }]

        res_a = replay_season_global_elo(clubs, events_stomp, [])
        res_b = replay_season_global_elo(clubs, events_close, [])
        self.assertAlmostEqual(
            res_a['by_club_id'][1]['exact_elo'],
            res_b['by_club_id'][1]['exact_elo'],
            places=9,
        )
        self.assertAlmostEqual(
            res_a['by_club_id'][1]['exact_elo'] + res_a['by_club_id'][2]['exact_elo'],
            2 * DEFAULT_BASE_ELO,
            places=9,
        )

        # Duplicate series_uid & duplicate placement must never double-count
        res_dup = replay_season_global_elo(
            clubs,
            events_stomp + events_stomp,
            [
                {'stage_key': 'master', 'region_slug': '', 'club_id': 1, 'rank': 1},
                {'stage_key': 'master', 'region_slug': '', 'club_id': 1, 'rank': 1},
            ],
        )
        self.assertAlmostEqual(
            res_dup['by_club_id'][1]['exact_elo'],
            res_a['by_club_id'][1]['exact_elo'] + 6.00,
            places=9,
        )

    def test_spec_section_9_2_five_step_tiebreaks(self):
        # 1. Exact internal Elo beats identical rounded display Elo (1510.04 vs 1510.01 -> both display 1510.0)
        entries_precision = [
            {'club_id': 10, 'exact_elo': 1510.01, 'season_wins': 5, 'roster_base_rating': 90},
            {'club_id': 11, 'exact_elo': 1510.04, 'season_wins': 1, 'roster_base_rating': 70},
        ]
        ranked_p = sort_global_elo_entries(entries_precision)
        self.assertEqual([e['club_id'] for e in ranked_p], [11, 10])

        # 2. Group-aware 3-way H2H when exact_elo is tied:
        # Team C (3) beat A (1) and B (2); A beat B -> net H2H: C=+2, A=0, B=-2
        entries_3way = [
            {'club_id': 1, 'exact_elo': 1520.0, 'season_wins': 10},
            {'club_id': 2, 'exact_elo': 1520.0, 'season_wins': 12},
            {'club_id': 3, 'exact_elo': 1520.0, 'season_wins': 4},
        ]
        h2h = {
            3: {1: 1, 2: 1},
            1: {2: 1},
            2: {},
        }
        ranked_3w = sort_global_elo_entries(entries_3way, h2h_matrix=h2h)
        self.assertEqual([e['club_id'] for e in ranked_3w], [3, 1, 2])

        # 3->5. No H2H: season_wins -> season_map_diff -> season_round_diff -> roster_base_rating -> club_id
        entries_cascade = [
            {'club_id': 201, 'exact_elo': 1500.0, 'season_wins': 3, 'season_map_diff': 2, 'season_round_diff': 10, 'roster_base_rating': 80},
            {'club_id': 202, 'exact_elo': 1500.0, 'season_wins': 4, 'season_map_diff': -5, 'season_round_diff': -20, 'roster_base_rating': 75},
            {'club_id': 203, 'exact_elo': 1500.0, 'season_wins': 3, 'season_map_diff': 2, 'season_round_diff': 10, 'roster_base_rating': 80},
            {'club_id': 204, 'exact_elo': 1500.0, 'season_wins': 3, 'season_map_diff': 4, 'season_round_diff': 1, 'roster_base_rating': 70},
            {'club_id': 205, 'exact_elo': 1500.0, 'season_wins': 3, 'season_map_diff': 2, 'season_round_diff': 15, 'roster_base_rating': 70},
            {'club_id': 206, 'exact_elo': 1500.0, 'season_wins': 3, 'season_map_diff': 2, 'season_round_diff': 10, 'roster_base_rating': 85},
        ]
        ranked_c = sort_global_elo_entries(entries_cascade, h2h_matrix={})
        self.assertEqual(
            [e['club_id'] for e in ranked_c],
            [202, 204, 205, 206, 201, 203],
        )

    def test_tiers_and_season_rating_gauge(self):
        self.assertEqual(get_global_elo_tier(1665.0)['tier'], 'S+')
        self.assertEqual(get_global_elo_tier(1600.0)['tier'], 'S')
        self.assertEqual(get_global_elo_tier(1530.0)['tier'], 'A')
        self.assertEqual(get_global_elo_tier(1500.0)['tier'], 'B')
        self.assertEqual(get_global_elo_tier(1440.0)['tier'], 'C')
        self.assertGreater(elo_to_season_rating_display(1650.0), elo_to_season_rating_display(1500.0))


if __name__ == '__main__':
    unittest.main()
