"""Tests for shared 8-team Single Elimination Playoffs and Spec v1.1 Global Elo Slot Allocators."""

import unittest

from engine.format.elo_selection import (
    ALL_REGIONS,
    allocate_champions_32_teams,
    allocate_ewc_24_teams,
    build_elo_snapshot_ranked,
)
from engine.format.playoffs_se import (
    generate_se_playoffs_templates,
    populate_se_playoffs,
    resolve_se_playoff_match,
)


def _make_96_clubs():
    clubs = []
    for r_idx, r_slug in enumerate(ALL_REGIONS):
        for j in range(24):
            cid = r_idx * 24 + j + 1
            clubs.append({
                'id': cid,
                'name': f'{r_slug.upper()} Club {j + 1}',
                'short_code': f'{r_slug[0].upper()}{j + 1}',
                'region_slug': r_slug,
                'region': r_slug,
                'story_rating': 96 - j,
                'player_bonus': 0,
                'current_rating': 96 - j,
                'power_score': 1600.0 - j * 10.0,
            })
    return clubs


class TestPlayoffsSEAndEloSelection(unittest.TestCase):
    def test_se_playoffs_fixed_bracket_with_third_place_and_cascade(self):
        adv = [
            {'id': i, 'club_id': i, 'short_code': f'T{i}', 'name': f'Team {i}', 'region': ALL_REGIONS[i % 4], 'rating': 90 - i}
            for i in range(1, 9)
        ]
        tmpls = generate_se_playoffs_templates(adv)
        self.assertEqual(len(tmpls), 8)
        tp_tmpl = next((t for t in tmpls if t['round_name'] == 'third_place_match'), None)
        self.assertIsNotNone(tp_tmpl)
        self.assertEqual(tp_tmpl['round_type'], 'third_place')
        self.assertEqual(tp_tmpl['sources']['team_a'], {'type': 'loser_of', 'value': 'semifinal_1'})
        self.assertEqual(tp_tmpl['sources']['team_b'], {'type': 'loser_of', 'value': 'semifinal_2'})
        self.assertEqual((tmpls[0]['high_team']['id'], tmpls[0]['low_team']['id']), (1, 8))
        self.assertEqual((tmpls[1]['high_team']['id'], tmpls[1]['low_team']['id']), (4, 5))
        self.assertEqual((tmpls[2]['high_team']['id'], tmpls[2]['low_team']['id']), (2, 7))
        self.assertEqual((tmpls[3]['high_team']['id'], tmpls[3]['low_team']['id']), (3, 6))

        done = {'count': 0}
        state = {'playoffs': {}, 'status': 'main_swiss'}
        populate_se_playoffs(state, adv)

        def _finish(st):
            done['count'] += 1
            st['status'] = 'completed'

        for qf_id, w_id in (('quarterfinal_1', 1), ('quarterfinal_2', 4), ('quarterfinal_3', 2), ('quarterfinal_4', 3)):
            resolve_se_playoff_match(state, qf_id, 'ewc', winner_id=w_id, on_complete_fn=_finish)

        self.assertEqual(state['playoffs']['matches']['semifinal_1']['team_a_id'], 1)
        self.assertEqual(state['playoffs']['matches']['semifinal_1']['team_b_id'], 4)
        self.assertEqual(state['playoffs']['matches']['semifinal_2']['team_a_id'], 2)
        self.assertEqual(state['playoffs']['matches']['semifinal_2']['team_b_id'], 3)

        resolve_se_playoff_match(state, 'semifinal_1', 'ewc', winner_id=1, on_complete_fn=_finish)
        resolve_se_playoff_match(state, 'semifinal_2', 'ewc', winner_id=2, on_complete_fn=_finish)
        tp = state['playoffs']['matches']['third_place_match']
        self.assertEqual(tp['status'], 'pending')
        self.assertEqual(tp['bo'], 3)
        self.assertEqual(tp['team_a_id'], 4)
        self.assertEqual(tp['team_b_id'], 3)

        # Grand Final alone must NOT complete the tournament until 3rd-place finishes
        resolve_se_playoff_match(state, 'grand_final', 'ewc', winner_id=1, on_complete_fn=_finish)
        self.assertEqual(done['count'], 0)
        self.assertNotEqual(state['status'], 'completed')

        # Reject >3 maps on Bo3 3rd-place decider
        with self.assertRaises(ValueError):
            resolve_se_playoff_match(
                state,
                'third_place_match',
                'ewc',
                maps=[
                    {'team_a_score': 13, 'team_b_score': 9},
                    {'team_a_score': 9, 'team_b_score': 13},
                    {'team_a_score': 13, 'team_b_score': 10},
                    {'team_a_score': 13, 'team_b_score': 5},
                ],
                on_complete_fn=_finish,
            )

        # Completing 3rd-place BO3 with manual 2-1 maps finishes the tournament
        resolve_se_playoff_match(
            state,
            'third_place_match',
            'ewc',
            maps=[
                {'team_a_score': 9, 'team_b_score': 13},
                {'team_a_score': 13, 'team_b_score': 8},
                {'team_a_score': 11, 'team_b_score': 13},
            ],
            on_complete_fn=_finish,
        )
        self.assertEqual(done['count'], 1)
        self.assertEqual(state['status'], 'completed')
        self.assertEqual(tp['winner_id'], 3)
        self.assertEqual(tp['loser_id'], 4)
        self.assertEqual((tp['team_a_score'], tp['team_b_score']), (1, 2))
        self.assertTrue(tp['is_manual'])

        # Editing 3rd-place keeps GF intact and re-runs completion hook
        resolve_se_playoff_match(state, 'third_place_match', 'ewc', winner_id=4, on_complete_fn=_finish)
        self.assertEqual(done['count'], 2)
        self.assertEqual(state['playoffs']['matches']['grand_final']['status'], 'completed')
        self.assertEqual(state['playoffs']['matches']['third_place_match']['winner_id'], 4)

        # Editing QF1 resets SF1, 3rd-place, and GF downstream without corrupting state
        resolve_se_playoff_match(state, 'quarterfinal_1', 'ewc', winner_id=8, on_complete_fn=_finish)
        self.assertEqual(state['status'], 'playoffs')
        self.assertEqual(state['playoffs']['matches']['semifinal_1']['status'], 'pending')
        self.assertEqual(state['playoffs']['matches']['semifinal_1']['team_a_id'], 8)
        self.assertEqual(state['playoffs']['matches']['third_place_match']['status'], 'waiting')
        self.assertEqual(state['playoffs']['matches']['grand_final']['status'], 'waiting')

    def test_ewc_24_allocation_allows_uncapped_at_large_and_unique_teams(self):
        clubs = _make_96_clubs()
        # Give Pacific ranks 3..12 extreme Elo so Pacific claims multiple At-large spots
        for c in clubs:
            if c['region_slug'] == 'pacific' and c['id'] <= 12:
                c['story_rating'] = 99
                c['player_bonus'] = 10

        elo = build_elo_snapshot_ranked(clubs)
        direct_by_reg = {r: [c for c in clubs if c['region_slug'] == r][:2] for r in ALL_REGIONS}
        qual_by_reg = {r: [c for c in clubs if c['region_slug'] == r][2:4] for r in ALL_REGIONS}

        alloc = allocate_ewc_24_teams(direct_by_reg, qual_by_reg, elo)
        roster = alloc['roster']
        self.assertEqual(len(roster), 24)
        self.assertEqual(len({t['id'] for t in roster}), 24)
        self.assertEqual(len(alloc['direct_main_swiss']), 8)
        self.assertEqual(len(alloc['regional_qualifiers']), 8)
        self.assertEqual(len(alloc['at_large_teams']), 8)

        pacific_at_large = [t for t in alloc['at_large_teams'] if t['region'] == 'pacific']
        self.assertEqual(len(pacific_at_large), 8, "Global Elo At-large must have no regional limit")

        direct_ids = {t['id'] for t in alloc['direct_main_swiss']}
        qual_ids = {t['id'] for t in alloc['qualifier_teams']}
        self.assertEqual(len(direct_ids & qual_ids), 0)

    def test_champions_32_strict_order_and_stage2_overlap_cascade(self):
        clubs = _make_96_clubs()
        elo = build_elo_snapshot_ranked(clubs)

        # Pacific's Elo #1 & #2 (id=1,2) also win Stage 2 1st & 2nd -> Stage 2 Direct must cascade to id=3,4,
        # and Regional Stage 1 Next-Best must pick id=5!
        s2_by_reg = {}
        for r in ALL_REGIONS:
            r_clubs = [c for c in clubs if c['region_slug'] == r]
            s2_by_reg[r] = [{'rank': idx + 1, 'team': c} for idx, c in enumerate(r_clubs[:12])]

        alloc = allocate_champions_32_teams(s2_by_reg, elo)
        self.assertEqual(len(alloc['roster']), 32)
        self.assertEqual(len({t['id'] for t in alloc['roster']}), 32)
        self.assertEqual(len(alloc['stage3_direct']), 8)
        self.assertEqual(len(alloc['stage2_direct']), 8)
        self.assertEqual(len(alloc['stage1_regional']), 4)
        self.assertEqual(len(alloc['stage1_at_large']), 12)
        self.assertEqual(len(alloc['stage1_teams']), 16)

        pac_s3_ids = sorted(t['id'] for t in alloc['stage3_direct'] if t['region'] == 'pacific')
        pac_s2_ids = sorted(t['id'] for t in alloc['stage2_direct'] if t['region'] == 'pacific')
        pac_s1_reg = [t['id'] for t in alloc['stage1_regional'] if t['region'] == 'pacific']
        self.assertEqual(pac_s3_ids, [1, 2])
        self.assertEqual(pac_s2_ids, [3, 4], "Stage 2 slots must cascade down Stage 2 standings past Stage 3 holders")
        self.assertEqual(pac_s1_reg, [5], "Regional Stage 1 Elo Next-Best must skip Stage 3 and Stage 2 holders")

        # Verify zero overlap between Stage 1, Stage 2, and Stage 3
        s1_ids = {t['id'] for t in alloc['stage1_teams']}
        s2_ids = {t['id'] for t in alloc['stage2_direct']}
        s3_ids = {t['id'] for t in alloc['stage3_direct']}
        self.assertEqual(len(s1_ids & s2_ids), 0)
        self.assertEqual(len(s1_ids & s3_ids), 0)
        self.assertEqual(len(s2_ids & s3_ids), 0)


if __name__ == '__main__':
    unittest.main()
