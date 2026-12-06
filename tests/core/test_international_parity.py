"""
test_international_parity.py — Verifies exact parity ('Cỏ lúa bằng nhau') and Regional Meta DNA
across all 4 Campaign international tournaments:
1. VCT Major (Masters Bangkok)
2. VCT Masters (Masters Toronto)
3. Esports World Cup (Riyadh)
4. VALORANT Champions (Paris)
"""

import unittest
from engine.match import calc_pure_international_win_rate, _gen_map_score
from engine.format.major_sim import _calc_international_win_rate as major_win_rate
from engine.format.master_sim import _calc_international_win_rate as master_win_rate


def _calc_v2_win_rate(tour_type, team_a, team_b, **kwargs):
    return calc_pure_international_win_rate(
        region_a=team_a.get('region_slug') or team_a.get('region'),
        region_b=team_b.get('region_slug') or team_b.get('region'),
        tour_type=tour_type,
        seed_a=team_a.get('seed') or team_a.get('regional_seed') or 2,
        seed_b=team_b.get('seed') or team_b.get('regional_seed') or 2,
        **kwargs,
    )


def ewc_win_rate(team_a, team_b, **kwargs):
    return _calc_v2_win_rate('ewc', team_a, team_b, **kwargs)


def champion_win_rate(team_a, team_b, **kwargs):
    return _calc_v2_win_rate('champion', team_a, team_b, **kwargs)


class TestInternationalParity(unittest.TestCase):
    def setUp(self):
        self.team_high = {
            'id': 1,
            'name': 'Titan High',
            'region': 'pacific',
            'region_slug': 'pacific',
            'story_rating': 99,
            'regional_seed': 2,
        }
        self.team_low = {
            'id': 2,
            'name': 'Underdog Low',
            'region': 'pacific',
            'region_slug': 'pacific',
            'story_rating': 60,
            'regional_seed': 2,
        }

    def test_cỏ_lúa_bằng_nhau_base_probability_across_all_four(self):
        """Even with 99 vs 60 rating difference, same-region teams must have exactly 50% win rate."""
        # Major
        p_major = major_win_rate(self.team_high, self.team_low)
        self.assertAlmostEqual(p_major, 0.50, places=2)

        # Masters Toronto (previously bugged with diff * 0.0125)
        p_master = master_win_rate(self.team_high, self.team_low)
        self.assertAlmostEqual(p_master, 0.50, places=2)

        # EWC
        p_ewc = ewc_win_rate(self.team_high, self.team_low)
        self.assertAlmostEqual(p_ewc, 0.50, places=2)

        # Champions
        p_champ = champion_win_rate(self.team_high, self.team_low)
        self.assertAlmostEqual(p_champ, 0.50, places=2)

    def test_regional_dna_applied_consistently(self):
        """Cross-region matches should apply Americas (+5%), Pacific (+4%), China (-9%/+8%), EMEA (+3%/-3%)."""
        team_americas = {'id': 10, 'region': 'americas', 'story_rating': 85, 'seed': 2}
        team_pacific = {'id': 20, 'region': 'pacific', 'story_rating': 85, 'seed': 2}

        # In Masters, Americas gets +5%, Pacific gets +4% -> Americas has net +1% advantage (0.51)
        p_americas_vs_pacific = master_win_rate(team_americas, team_pacific)
        self.assertAlmostEqual(p_americas_vs_pacific, 0.51, places=2)

    def test_seed1_curse_and_warmup_removed_win_streak_kept(self):
        """Seed 1 curse and warm-up must be 0%; only seed diff (+1%) and win streak (+1.5%/win) apply."""
        team_seed1 = {'id': 1, 'region': 'americas', 'seed': 1, 'regional_seed': 1}
        team_seed2 = {'id': 2, 'region': 'americas', 'seed': 2, 'regional_seed': 2}

        # Seed diff: (2 - 1) * 0.01 = +1%; Seed 1 curse & warm-up removed -> strictly 0.51
        p = master_win_rate(team_seed1, team_seed2, is_playoff=True, prior_a=0, prior_b=3)
        self.assertAlmostEqual(p, 0.51, places=2)

        # Warm-up removed even for equal seeds
        team_a = {'id': 3, 'region': 'emea', 'seed': 2}
        team_b = {'id': 4, 'region': 'emea', 'seed': 2}
        self.assertAlmostEqual(major_win_rate(team_a, team_b, prior_a=4, prior_b=0), 0.50, places=2)

        # Win streak bonus (+1.5% per win, capped at 3 -> +4.5%) works across all international tournaments
        for fn in (master_win_rate, major_win_rate, ewc_win_rate, champion_win_rate):
            p_hot = fn(team_a, team_b, streak_a=5, streak_b=0)
            self.assertAlmostEqual(p_hot, 0.545, places=3)

    def test_intra_tournament_win_streak_helper_all_engines(self):
        """compute_intra_tournament_win_streak counts trailing consecutive wins accurately."""
        from engine.match import compute_intra_tournament_win_streak
        matches = [
            {'status': 'completed', 'team_a_id': 1, 'team_b_id': 2, 'winner_id': 1},
            {'status': 'completed', 'team_a_id': 1, 'team_b_id': 3, 'winner_id': 3},
            {'status': 'completed', 'team_a_id': 1, 'team_b_id': 4, 'winner_id': 1},
            {'status': 'completed', 'team_a_id': 1, 'team_b_id': 5, 'winner_id': 1},
            {'status': 'pending', 'team_a_id': 1, 'team_b_id': 6, 'winner_id': None},
        ]
        self.assertEqual(compute_intra_tournament_win_streak(matches, 1), 2)
        self.assertEqual(compute_intra_tournament_win_streak(matches, 2), 0)
        self.assertEqual(compute_intra_tournament_win_streak(matches, 3), 1)

    def test_all_international_engines_pass_live_win_streak(self):
        """Masters, Gauntlet, EWC, Champions compute and pass non-zero streaks as teams win."""
        from unittest.mock import patch
        from engine.format.master_sim import init_master_state, resolve_master_match
        from engine.format.gauntlet_sim import init_gauntlet_state, sim_gauntlet_remaining
        from engine.format.ewc_sim import init_ewc_state, sim_ewc_remaining
        from engine.format.champion_sim import init_champion_state, sim_champion_remaining

        def mk_teams(n, regs):
            return [
                {
                    'id': idx + 1,
                    'club_id': idx + 1,
                    'name': f'Club {idx + 1}',
                    'short_code': f'C{idx + 1:02d}',
                    'region_slug': regs[idx % len(regs)],
                    'region': regs[idx % len(regs)],
                    'regional_seed': (idx // 4) + 1,
                    'seed': idx + 1,
                    'rating': 85,
                }
                for idx in range(n)
            ]

        observed_streaks = {}
        orig = calc_pure_international_win_rate

        def _spy(label):
            def _wrapped(*args, **kwargs):
                sa = kwargs.get('streak_a', 0)
                sb = kwargs.get('streak_b', 0)
                if sa > 0 or sb > 0:
                    observed_streaks[label] = observed_streaks.get(label, 0) + 1
                return orig(*args, **kwargs)
            return _wrapped

        # 1. Gauntlet
        with patch('engine.format.gauntlet_sim.calc_pure_international_win_rate', side_effect=_spy('gauntlet')):
            st_g = init_gauntlet_state(mk_teams(16, ['americas', 'emea', 'pacific', 'china']))
            sim_gauntlet_remaining(st_g)
        self.assertGreater(observed_streaks.get('gauntlet', 0), 0)

        # 2. EWC (via playoffs_se.calc_pure_international_win_rate)
        ewc_teams = mk_teams(24, ['americas', 'emea', 'pacific', 'china'])
        with patch('engine.format.playoffs_se.calc_pure_international_win_rate', side_effect=_spy('ewc')):
            st_e = init_ewc_state(ewc_teams, direct_main_swiss=ewc_teams[:8], qualifier_teams=ewc_teams[8:])
            sim_ewc_remaining(st_e)
        self.assertGreater(observed_streaks.get('ewc', 0), 0)

        # 3. Champions (via playoffs_se.calc_pure_international_win_rate)
        ch_teams = mk_teams(32, ['americas', 'emea', 'pacific', 'china'])
        with patch('engine.format.playoffs_se.calc_pure_international_win_rate', side_effect=_spy('champion')):
            st_c = init_champion_state(ch_teams, stage1_teams=ch_teams[16:], stage2_direct=ch_teams[8:16], stage3_direct=ch_teams[:8])
            sim_champion_remaining(st_c)
        self.assertGreater(observed_streaks.get('champion', 0), 0)

        # 4. Masters
        with patch('engine.format.master_sim.calc_pure_international_win_rate', side_effect=_spy('master')):
            st_m = init_master_state(mk_teams(12, ['americas', 'emea', 'pacific', 'china']))
            from engine.format.master_sim import sim_master_remaining
            sim_master_remaining(st_m)
        self.assertGreater(observed_streaks.get('master', 0), 0)

    def test_map_score_still_reflects_rating_gap(self):
        """High rating difference generates stomp scores (diff >= 25 -> 13-2..13-6)."""
        scores = [_gen_map_score(99, 65) for _ in range(20)]
        for w, l in scores:
            self.assertEqual(w, 13)
            self.assertLessEqual(l, 6)


if __name__ == '__main__':
    unittest.main()
