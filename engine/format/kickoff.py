"""
engine/format/kickoff.py — VCT Kickoff 2026 Triple Elimination Format Engine

Format Specification:
- 12 teams per region (8 Partner teams + 4 Open Qualifier teams)
- Triple-Elimination Bracket (Lose 3 matches = Eliminated; NO overall Grand Final)
  * 4 Champions / Top Partner seeds receive direct byes into Upper Bracket Quarterfinals
  * 8 remaining teams play Upper Round 1 (Seeds 5-8 vs Seeds 9-12)
- Match structure (Exactly 30 matches per region):
  * Upper Bracket (11 matches):
    - Upper R1: 4 matches (BO3)
    - Upper Quarterfinals: 4 matches (BO3) (4 Bye teams vs 4 Upper R1 winners)
    - Upper Semifinals: 2 matches (BO3)
    - Upper Final: 1 match (BO5) -> Winner: 1st Place (+4 CP, Masters 1 Seed #1 -> Direct Playoffs). Loser drops to Mid Final.
  * Mid Bracket (10 matches):
    - Mid R1: 4 matches (BO3) (Cross-paired L(UB QF) vs L(UB R1) to avoid rematches)
    - Mid R2: 2 matches (BO3)
    - Mid Quarterfinals: 2 matches (BO3) (L(UB SF) vs W(Mid R2))
    - Mid Semifinal: 1 match (BO3)
    - Mid Final: 1 match (BO5) (L(UB Final) vs W(Mid SF)) -> Winner: 2nd Place (+3 CP, Masters 1 Seed #2). Loser drops to LB Final.
  * Lower Bracket (9 matches):
    - Lower R1: 2 matches (BO3) (Losers out: Rank 11-12 -> OQ Stage 1)
    - Lower R2: 2 matches (BO3) (Cross-paired L(Mid R2) vs W(LB R1); Losers out: Rank 9-10 -> OQ Stage 1)
    - Lower R3: 2 matches (BO3) (L(Mid QF) vs W(LB R2); Losers out: Rank 7-8 -> safe Stage 1)
    - Lower Quarterfinal: 1 match (BO3) (Loser out: Rank 6 -> safe Stage 1)
    - Lower Semifinal: 1 match (BO3) (L(Mid SF) vs W(LB QF); Loser out: Rank 5 -> safe Stage 1)
    - Lower Final: 1 match (BO5) (L(Mid Final) vs W(LB SF)) -> Winner: 3rd Place (+2 CP, Masters 1 Seed #3); Loser: 4th Place (+1 CP, safe Stage 1).

Total: 30 matches per region (120 matches for 4 regions).
"""

import random
from typing import List, Dict, Tuple, Optional, Any
from engine.points import get_stage_points


def kickoff_config() -> Dict[str, Any]:
    return {
        'format': 'Triple Elimination',
        'team_count': 12,
        'partner_count': 8,
        'open_qualifier_count': 4,
        'byes_count': 4,
        'upper_r1_teams': 8,
        'upper_matches': 11,
        'mid_matches': 10,
        'lower_matches': 9,
        'grand_final_matches': 0,
        'total_matches': 30,
        'major_qualifiers': 3,
        'stage1_safe_teams': 8,
    }


def seed_kickoff_participants(participants: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Seed the 12 participants into:
    - 4 Bye teams (Seeds 1..4 -> vào thẳng Upper Bracket Quarterfinals `up-qt`):
      * Priority 1 (Year 2+): Top 4 đội có thứ hạng ưu tiên cao nhất từ mùa trước
        (theo Global Elo cuối mùa trước trong khu vực, lưu vào `prev_champions_seed`)
        trong số 12 đội thực sự góp mặt ở Kickoff. Non-Partner bắt buộc phải vượt qua
        Open Qualifier năm mới mới xuất hiện trong `participants` để được xét ưu tiên.
        Sorted by prev_champions_seed ascending (1..N) or story_rating descending.
      * Priority 2 (Fallback / Year 1): If fewer than 4 prioritized teams are present
        (e.g. Year 1 save or fewer than 4 prior-season ranked clubs), the remaining Bye slots
        are awarded to the Partner teams with highest Story/Current Rating.
    - 4 Upper R1 High Seeds (Seeds 5..8):
      * The top 4 of the remaining 8 teams (prioritizing Partner teams, then rating).
    - 4 Upper R1 Low Seeds (Seeds 9..12):
      * The remaining 4 teams (sorted by oq_seed or rating).
    
    Each participant is expected to have:
    - 'id' or 'club_id'
    - 'name', 'short_code'
    - 'is_partner': bool
    - 'story_rating': int
    - Optional: 'prev_champions_qualified': bool, 'prev_champions_seed': int, 'oq_seed': int
    """
    # 1. Identify teams that qualified for Champions the previous year
    champions_qualifiers = [p for p in participants if p.get('prev_champions_qualified')]
    champions_qualifiers.sort(key=lambda x: (
        x.get('prev_champions_seed') if x.get('prev_champions_seed') is not None else 99,
        -(x.get('story_rating') or x.get('current_rating') or 80)
    ))

    byes = list(champions_qualifiers[:4])
    bye_ids = {b.get('id') or b.get('club_id') for b in byes}

    # If fewer than 4 Byes (Year 1 or missing qualifiers), fill with top partner teams
    if len(byes) < 4:
        eligible_partners = [
            p for p in participants
            if p.get('is_partner') and (p.get('id') or p.get('club_id')) not in bye_ids
        ]
        eligible_partners.sort(key=lambda x: -(x.get('story_rating') or x.get('current_rating') or 80))
        needed = 4 - len(byes)
        for p in eligible_partners[:needed]:
            byes.append(p)
            bye_ids.add(p.get('id') or p.get('club_id'))

    # 2. The remaining 8 teams play in Upper Round 1 (Seeds 5..12)
    remaining_teams = [
        p for p in participants
        if (p.get('id') or p.get('club_id')) not in bye_ids
    ]

    rem_partners = [p for p in remaining_teams if p.get('is_partner')]
    rem_non_partners = [p for p in remaining_teams if not p.get('is_partner')]

    rem_partners.sort(key=lambda x: -(x.get('story_rating') or x.get('current_rating') or 80))
    rem_non_partners.sort(key=lambda x: x.get('oq_seed', 99))

    # Standard distribution:
    # If 4 partners and 4 non-partners remain:
    # Seeds 5..8 are rem_partners[:4], Seeds 9..12 are rem_non_partners[:4]
    # If a non-partner made it to Byes, then rem_partners has 5 teams, rem_non_partners has 3 teams.
    # Top 4 partners get Seeds 5..8.
    # The 5th partner + 3 non-partners get Seeds 9..12.
    if len(rem_partners) >= 4:
        ub_teams = rem_partners[:4]
        lower_teams = rem_partners[4:] + rem_non_partners
        lower_teams.sort(key=lambda x: (
            0 if x.get('is_partner') else 1,
            x.get('oq_seed', 99) if not x.get('is_partner') else -(x.get('story_rating') or 80)
        ))
    else:
        ub_teams = list(rem_partners)
        needed_ub = 4 - len(ub_teams)
        ub_teams.extend(rem_non_partners[:needed_ub])
        lower_teams = rem_non_partners[needed_ub:]

    seeded_dict = {}
    for idx, team in enumerate(byes):
        seeded_dict[idx + 1] = team  # Seeds 1..4 (Byes)

    for idx, team in enumerate(ub_teams):
        seeded_dict[idx + 5] = team  # Seeds 5..8 (Upper R1 Team A)

    for idx, team in enumerate(lower_teams):
        seeded_dict[idx + 9] = team  # Seeds 9..12 (Upper R1 Team B)

    return {
        'seeds': seeded_dict,
        'byes': byes,
        'upper_partners': ub_teams,
        'open_qualifiers': lower_teams,
    }


def get_kickoff_bracket_templates() -> List[Dict[str, Any]]:
    """Generate the 30 match templates for the 12-team VCT 2026 Triple Elimination bracket.

    Structure (30 matches total, NO Grand Final):
    - Upper Bracket (11 matches):
      * UB_R1_M1..M4 (BO3): Seeds 5v12, 6v11, 7v10, 8v9
      * UB_QF_M1..M4 (BO3): Seed 1 vs W(R1_1), 4 vs W(R1_2), 2 vs W(R1_3), 3 vs W(R1_4)
      * UB_SF_M1..M2 (BO3): W(QF1)vW(QF2), W(QF3)vW(QF4)
      * UB_Final (BO5): W(SF1)vW(SF2) -> Winner: Rank 1 (+4 CP, Masters 1 Seed #1)
    - Mid Bracket (10 matches):
      * MB_R1_M1..M4 (BO3): Cross mirror L(QF4)vL(R1_1), L(QF3)vL(R1_2), L(QF2)vL(R1_3), L(QF1)vL(R1_4)
      * MB_R2_M1..M2 (BO3): W(MR1_1)vW(MR1_2), W(MR1_3)vW(MR1_4)
      * MB_QF_M1..M2 (BO3): L(UB_SF1)vW(MR2_1), L(UB_SF2)vW(MR2_2)
      * MB_SF (BO3): W(MQF1)vW(MQF2)
      * MB_Final (BO5): L(UB_Final)vW(MB_SF) -> Winner: Rank 2 (+3 CP, Masters 1 Seed #2)
    - Lower Bracket (9 matches):
      * LB_R1_M1..M2 (BO3): L(MR1_1)vL(MR1_2), L(MR1_3)vL(MR1_4) [Losers: 11-12th -> OQ S1]
      * LB_R2_M1..M2 (BO3): Cross L(MR2_2)vW(LR1_1), L(MR2_1)vW(LR1_2) [Losers: 9-10th -> OQ S1]
      * LB_R3_M1..M2 (BO3): L(MQF1)vW(LR2_1), L(MQF2)vW(LR2_2) [Losers: 7-8th -> Safe S1]
      * LB_QF (BO3): W(LR3_1)vW(LR3_2) [Loser: 6th -> Safe S1]
      * LB_SF (BO3): L(MB_SF)vW(LB_QF) [Loser: 5th -> Safe S1]
      * LB_Final (BO5): L(MB_Final)vW(LB_SF) -> Winner: Rank 3 (+2 CP, Masters 1 Seed #3), Loser: Rank 4 (+1 CP, Safe S1)
    """
    return [
        # ── Upper Bracket Round 1 (4 matches, BO3) ──
        {
            'match_code': 'UB_R1_M1',
            'round_type': 'upper',
            'round_name': 'upper_r1_m1',
            'label': 'Upper Round 1 - Trận 1',
            'team_a_source': {'type': 'seed', 'value': 5},
            'team_b_source': {'type': 'seed', 'value': 12},
            'bo': 3,
        },
        {
            'match_code': 'UB_R1_M2',
            'round_type': 'upper',
            'round_name': 'upper_r1_m2',
            'label': 'Upper Round 1 - Trận 2',
            'team_a_source': {'type': 'seed', 'value': 6},
            'team_b_source': {'type': 'seed', 'value': 11},
            'bo': 3,
        },
        {
            'match_code': 'UB_R1_M3',
            'round_type': 'upper',
            'round_name': 'upper_r1_m3',
            'label': 'Upper Round 1 - Trận 3',
            'team_a_source': {'type': 'seed', 'value': 7},
            'team_b_source': {'type': 'seed', 'value': 10},
            'bo': 3,
        },
        {
            'match_code': 'UB_R1_M4',
            'round_type': 'upper',
            'round_name': 'upper_r1_m4',
            'label': 'Upper Round 1 - Trận 4',
            'team_a_source': {'type': 'seed', 'value': 8},
            'team_b_source': {'type': 'seed', 'value': 9},
            'bo': 3,
        },

        # ── Upper Quarterfinals (4 matches, BO3) ──
        {
            'match_code': 'UB_QF_M1',
            'round_type': 'upper',
            'round_name': 'upper_qf_m1',
            'label': 'Tứ kết Nhánh thắng 1',
            'team_a_source': {'type': 'seed', 'value': 1},
            'team_b_source': {'type': 'winner_of', 'value': 'upper_r1_m1'},
            'bo': 3,
        },
        {
            'match_code': 'UB_QF_M2',
            'round_type': 'upper',
            'round_name': 'upper_qf_m2',
            'label': 'Tứ kết Nhánh thắng 2',
            'team_a_source': {'type': 'seed', 'value': 4},
            'team_b_source': {'type': 'winner_of', 'value': 'upper_r1_m2'},
            'bo': 3,
        },
        {
            'match_code': 'UB_QF_M3',
            'round_type': 'upper',
            'round_name': 'upper_qf_m3',
            'label': 'Tứ kết Nhánh thắng 3',
            'team_a_source': {'type': 'seed', 'value': 2},
            'team_b_source': {'type': 'winner_of', 'value': 'upper_r1_m3'},
            'bo': 3,
        },
        {
            'match_code': 'UB_QF_M4',
            'round_type': 'upper',
            'round_name': 'upper_qf_m4',
            'label': 'Tứ kết Nhánh thắng 4',
            'team_a_source': {'type': 'seed', 'value': 3},
            'team_b_source': {'type': 'winner_of', 'value': 'upper_r1_m4'},
            'bo': 3,
        },

        # ── Upper Semifinals (2 matches, BO3) ──
        {
            'match_code': 'UB_SF_M1',
            'round_type': 'upper',
            'round_name': 'upper_sf_m1',
            'label': 'Bán kết Nhánh thắng 1',
            'team_a_source': {'type': 'winner_of', 'value': 'upper_qf_m1'},
            'team_b_source': {'type': 'winner_of', 'value': 'upper_qf_m2'},
            'bo': 3,
        },
        {
            'match_code': 'UB_SF_M2',
            'round_type': 'upper',
            'round_name': 'upper_sf_m2',
            'label': 'Bán kết Nhánh thắng 2',
            'team_a_source': {'type': 'winner_of', 'value': 'upper_qf_m3'},
            'team_b_source': {'type': 'winner_of', 'value': 'upper_qf_m4'},
            'bo': 3,
        },

        # ── Upper Final (1 match, BO5) ──
        {
            'match_code': 'UB_Final',
            'round_type': 'upper',
            'round_name': 'upper_final',
            'label': 'Chung kết Nhánh thắng (Tranh vé Masters 1 #1)',
            'team_a_source': {'type': 'winner_of', 'value': 'upper_sf_m1'},
            'team_b_source': {'type': 'winner_of', 'value': 'upper_sf_m2'},
            'bo': 5,
            'is_major_decider': 1,
        },

        # ── Mid Bracket Round 1 (4 matches, BO3 — cross-paired to prevent rematches) ──
        {
            'match_code': 'MB_R1_M1',
            'round_type': 'mid',
            'round_name': 'mid_r1_m1',
            'label': 'Vòng 1 Nhánh giữa 1',
            'team_a_source': {'type': 'loser_of', 'value': 'upper_qf_m4'},
            'team_b_source': {'type': 'loser_of', 'value': 'upper_r1_m1'},
            'bo': 3,
        },
        {
            'match_code': 'MB_R1_M2',
            'round_type': 'mid',
            'round_name': 'mid_r1_m2',
            'label': 'Vòng 1 Nhánh giữa 2',
            'team_a_source': {'type': 'loser_of', 'value': 'upper_qf_m3'},
            'team_b_source': {'type': 'loser_of', 'value': 'upper_r1_m2'},
            'bo': 3,
        },
        {
            'match_code': 'MB_R1_M3',
            'round_type': 'mid',
            'round_name': 'mid_r1_m3',
            'label': 'Vòng 1 Nhánh giữa 3',
            'team_a_source': {'type': 'loser_of', 'value': 'upper_qf_m2'},
            'team_b_source': {'type': 'loser_of', 'value': 'upper_r1_m3'},
            'bo': 3,
        },
        {
            'match_code': 'MB_R1_M4',
            'round_type': 'mid',
            'round_name': 'mid_r1_m4',
            'label': 'Vòng 1 Nhánh giữa 4',
            'team_a_source': {'type': 'loser_of', 'value': 'upper_qf_m1'},
            'team_b_source': {'type': 'loser_of', 'value': 'upper_r1_m4'},
            'bo': 3,
        },

        # ── Mid Bracket Round 2 (2 matches, BO3) ──
        {
            'match_code': 'MB_R2_M1',
            'round_type': 'mid',
            'round_name': 'mid_r2_m1',
            'label': 'Vòng 2 Nhánh giữa 1',
            'team_a_source': {'type': 'winner_of', 'value': 'mid_r1_m1'},
            'team_b_source': {'type': 'winner_of', 'value': 'mid_r1_m2'},
            'bo': 3,
        },
        {
            'match_code': 'MB_R2_M2',
            'round_type': 'mid',
            'round_name': 'mid_r2_m2',
            'label': 'Vòng 2 Nhánh giữa 2',
            'team_a_source': {'type': 'winner_of', 'value': 'mid_r1_m3'},
            'team_b_source': {'type': 'winner_of', 'value': 'mid_r1_m4'},
            'bo': 3,
        },

        # ── Mid Bracket Quarterfinals (2 matches, BO3) ──
        {
            'match_code': 'MB_QF_M1',
            'round_type': 'mid',
            'round_name': 'mid_qf_m1',
            'label': 'Tứ kết Nhánh giữa 1',
            'team_a_source': {'type': 'loser_of', 'value': 'upper_sf_m1'},
            'team_b_source': {'type': 'winner_of', 'value': 'mid_r2_m1'},
            'bo': 3,
        },
        {
            'match_code': 'MB_QF_M2',
            'round_type': 'mid',
            'round_name': 'mid_qf_m2',
            'label': 'Tứ kết Nhánh giữa 2',
            'team_a_source': {'type': 'loser_of', 'value': 'upper_sf_m2'},
            'team_b_source': {'type': 'winner_of', 'value': 'mid_r2_m2'},
            'bo': 3,
        },

        # ── Mid Bracket Semifinal (1 match, BO3) ──
        {
            'match_code': 'MB_SF',
            'round_type': 'mid',
            'round_name': 'mid_semifinal',
            'label': 'Bán kết Nhánh giữa',
            'team_a_source': {'type': 'winner_of', 'value': 'mid_qf_m1'},
            'team_b_source': {'type': 'winner_of', 'value': 'mid_qf_m2'},
            'bo': 3,
        },

        # ── Mid Bracket Final (1 match, BO5) ──
        {
            'match_code': 'MB_Final',
            'round_type': 'mid',
            'round_name': 'mid_final',
            'label': 'Chung kết Nhánh giữa (Tranh vé Masters 1 #2)',
            'team_a_source': {'type': 'loser_of', 'value': 'upper_final'},
            'team_b_source': {'type': 'winner_of', 'value': 'mid_semifinal'},
            'bo': 5,
            'is_major_decider': 2,
        },

        # ── Lower Bracket Round 1 (2 matches, BO3 — Losers Rank 11-12) ──
        {
            'match_code': 'LB_R1_M1',
            'round_type': 'lower',
            'round_name': 'lower_r1_m1',
            'label': 'Vòng 1 Nhánh thua 1',
            'team_a_source': {'type': 'loser_of', 'value': 'mid_r1_m1'},
            'team_b_source': {'type': 'loser_of', 'value': 'mid_r1_m2'},
            'bo': 3,
            'loser_standing_rank': 11,
        },
        {
            'match_code': 'LB_R1_M2',
            'round_type': 'lower',
            'round_name': 'lower_r1_m2',
            'label': 'Vòng 1 Nhánh thua 2',
            'team_a_source': {'type': 'loser_of', 'value': 'mid_r1_m3'},
            'team_b_source': {'type': 'loser_of', 'value': 'mid_r1_m4'},
            'bo': 3,
            'loser_standing_rank': 11,
        },

        # ── Lower Bracket Round 2 (2 matches, BO3 — Cross-paired, Losers Rank 9-10) ──
        {
            'match_code': 'LB_R2_M1',
            'round_type': 'lower',
            'round_name': 'lower_r2_m1',
            'label': 'Vòng 2 Nhánh thua 1',
            'team_a_source': {'type': 'loser_of', 'value': 'mid_r2_m2'},
            'team_b_source': {'type': 'winner_of', 'value': 'lower_r1_m1'},
            'bo': 3,
            'loser_standing_rank': 9,
        },
        {
            'match_code': 'LB_R2_M2',
            'round_type': 'lower',
            'round_name': 'lower_r2_m2',
            'label': 'Vòng 2 Nhánh thua 2',
            'team_a_source': {'type': 'loser_of', 'value': 'mid_r2_m1'},
            'team_b_source': {'type': 'winner_of', 'value': 'lower_r1_m2'},
            'bo': 3,
            'loser_standing_rank': 9,
        },

        # ── Lower Bracket Round 3 (2 matches, BO3 — Losers Rank 7-8) ──
        {
            'match_code': 'LB_R3_M1',
            'round_type': 'lower',
            'round_name': 'lower_r3_m1',
            'label': 'Vòng 3 Nhánh thua 1',
            'team_a_source': {'type': 'loser_of', 'value': 'mid_qf_m1'},
            'team_b_source': {'type': 'winner_of', 'value': 'lower_r2_m1'},
            'bo': 3,
            'loser_standing_rank': 7,
        },
        {
            'match_code': 'LB_R3_M2',
            'round_type': 'lower',
            'round_name': 'lower_r3_m2',
            'label': 'Vòng 3 Nhánh thua 2',
            'team_a_source': {'type': 'loser_of', 'value': 'mid_qf_m2'},
            'team_b_source': {'type': 'winner_of', 'value': 'lower_r2_m2'},
            'bo': 3,
            'loser_standing_rank': 7,
        },

        # ── Lower Bracket Quarterfinal (1 match, BO3 — Loser Rank 6) ──
        {
            'match_code': 'LB_QF',
            'round_type': 'lower',
            'round_name': 'lower_qf',
            'label': 'Tứ kết Nhánh thua',
            'team_a_source': {'type': 'winner_of', 'value': 'lower_r3_m1'},
            'team_b_source': {'type': 'winner_of', 'value': 'lower_r3_m2'},
            'bo': 3,
            'loser_standing_rank': 6,
        },

        # ── Lower Bracket Semifinal (1 match, BO3 — Loser Rank 5) ──
        {
            'match_code': 'LB_SF',
            'round_type': 'lower',
            'round_name': 'lower_semifinal',
            'label': 'Bán kết Nhánh thua',
            'team_a_source': {'type': 'loser_of', 'value': 'mid_semifinal'},
            'team_b_source': {'type': 'winner_of', 'value': 'lower_qf'},
            'bo': 3,
            'loser_standing_rank': 5,
        },

        # ── Lower Bracket Final (1 match, BO5 — Winner: Rank 3, Loser: Rank 4) ──
        {
            'match_code': 'LB_Final',
            'round_type': 'lower',
            'round_name': 'lower_final',
            'label': 'Chung kết Nhánh thua (Tranh vé Masters 1 #3)',
            'team_a_source': {'type': 'loser_of', 'value': 'mid_final'},
            'team_b_source': {'type': 'winner_of', 'value': 'lower_semifinal'},
            'bo': 5,
            'loser_standing_rank': 4,
            'is_major_decider': 3,
        },
    ]


def resolve_kickoff_slot(template: Dict[str, Any], seeds: Dict[int, Dict[str, Any]], completed_matches: Dict[str, Dict[str, Any]]) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Resolve team_a and team_b for a match template given seeds and completed matches."""
    def resolve_source(src: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        stype = src.get('type')
        sval = src.get('value')
        if stype == 'seed':
            return seeds.get(sval)
        if stype == 'winner_of':
            m = completed_matches.get(sval)
            return m.get('winner') if m else None
        if stype == 'loser_of':
            m = completed_matches.get(sval)
            return m.get('loser') if m else None
        return None

    team_a = resolve_source(template['team_a_source'])
    team_b = resolve_source(template['team_b_source'])
    return team_a, team_b


def _gen_map_score_kickoff(winner_rating: int, loser_rating: int) -> Tuple[int, int]:
    """Generate map score based on power rating difference for Kickoff matches."""
    diff = winner_rating - loser_rating
    if diff >= 25:
        score_pool = [(13, 2), (13, 3), (13, 4), (13, 5), (13, 6)]
    elif diff >= 15:
        score_pool = [(13, 4), (13, 5), (13, 6), (13, 7), (13, 8)]
    elif diff >= 8:
        score_pool = [(13, 6), (13, 7), (13, 8), (13, 9), (13, 10)]
    elif diff >= 2:
        score_pool = [(13, 8), (13, 9), (13, 10), (13, 11)]
    elif diff >= -5:
        score_pool = [(13, 9), (13, 10), (13, 11), (14, 12), (15, 13)]
    elif diff >= -15:
        score_pool = [(13, 10), (13, 11), (14, 12), (15, 13)]
    else:
        score_pool = [(13, 11), (14, 12), (15, 13), (16, 14), (17, 15)]
    return random.choice(score_pool)


def simulate_kickoff_match(team_a: Dict[str, Any], team_b: Dict[str, Any], bo: int = 3,
                           rating_lookup: Optional[Dict[int, int]] = None,
                           form_lookup: Optional[Dict[int, int]] = None,
                           manual_override: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Simulate a Kickoff match or apply manual override.
    
    manual_override: optional dict:
      - 'winner_id': int (force this team to win)
      - 'maps': list of {'team_a_score': int, 'team_b_score': int}
    """
    id_a = team_a['id'] if 'id' in team_a else team_a.get('club_id')
    id_b = team_b['id'] if 'id' in team_b else team_b.get('club_id')

    r_a = (rating_lookup.get(id_a) if rating_lookup else None) or team_a.get('story_rating') or team_a.get('current_rating') or 80
    r_b = (rating_lookup.get(id_b) if rating_lookup else None) or team_b.get('story_rating') or team_b.get('current_rating') or 80

    f_a = (form_lookup.get(id_a) if form_lookup else None) or team_a.get('form_modifier') or 0
    f_b = (form_lookup.get(id_b) if form_lookup else None) or team_b.get('form_modifier') or 0

    eff_a = r_a + f_a
    eff_b = r_b + f_b

    target_wins = 3 if bo == 5 else 2
    max_maps = bo

    if manual_override and manual_override.get('winner_id') in (id_a, id_b):
        winner_id = manual_override['winner_id']
        winner = team_a if winner_id == id_a else team_b
        loser = team_b if winner == team_a else team_a
        
        custom_maps = manual_override.get('maps', [])
        if custom_maps:
            wins_a = sum(1 for m in custom_maps if m['team_a_score'] > m['team_b_score'])
            wins_b = sum(1 for m in custom_maps if m['team_b_score'] > m['team_a_score'])
            return {
                'team_a': team_a, 'team_b': team_b,
                'team_a_id': id_a, 'team_b_id': id_b,
                'team_a_score': wins_a, 'team_b_score': wins_b,
                'winner': winner, 'loser': loser,
                'winner_id': winner_id, 'loser_id': loser['id'] if 'id' in loser else loser.get('club_id'),
                'maps': custom_maps,
                'bo': bo,
                'is_manual': True,
            }
        else:
            # Default clean win (e.g. 2-0 / 2-1 or 3-0 / 3-1)
            wins_a = target_wins if winner == team_a else 1
            wins_b = target_wins if winner == team_b else 1
            maps = []
            for i in range(target_wins):
                sc_w, sc_l = _gen_map_score_kickoff(eff_a if winner == team_a else eff_b, eff_b if winner == team_a else eff_a)
                maps.append({
                    'map_number': i + 1,
                    'team_a_score': sc_w if winner == team_a else sc_l,
                    'team_b_score': sc_l if winner == team_a else sc_w,
                    'winner_id': winner_id,
                })
            return {
                'team_a': team_a, 'team_b': team_b,
                'team_a_id': id_a, 'team_b_id': id_b,
                'team_a_score': wins_a, 'team_b_score': wins_b,
                'winner': winner, 'loser': loser,
                'winner_id': winner_id, 'loser_id': loser['id'] if 'id' in loser else loser.get('club_id'),
                'maps': maps,
                'bo': bo,
                'is_manual': True,
            }

    # Dynamic rating probability
    diff = eff_a - eff_b
    prob_a = max(0.15, min(0.85, 0.50 + diff * 0.0125))

    wins_a = 0
    wins_b = 0
    maps = []

    for map_idx in range(max_maps):
        roll = random.random()
        if roll < prob_a:
            sc_win, sc_lose = _gen_map_score_kickoff(eff_a, eff_b)
            wins_a += 1
            maps.append({
                'map_number': map_idx + 1,
                'team_a_score': sc_win,
                'team_b_score': sc_lose,
                'winner_id': id_a,
            })
        else:
            sc_win, sc_lose = _gen_map_score_kickoff(eff_b, eff_a)
            wins_b += 1
            maps.append({
                'map_number': map_idx + 1,
                'team_a_score': sc_lose,
                'team_b_score': sc_win,
                'winner_id': id_b,
            })

        if wins_a >= target_wins or wins_b >= target_wins:
            break

    winner = team_a if wins_a >= target_wins else team_b
    loser = team_b if winner == team_a else team_a
    winner_id = id_a if winner == team_a else id_b
    loser_id = id_b if winner == team_a else id_a

    return {
        'team_a': team_a,
        'team_b': team_b,
        'team_a_id': id_a,
        'team_b_id': id_b,
        'team_a_score': wins_a,
        'team_b_score': wins_b,
        'winner': winner,
        'loser': loser,
        'winner_id': winner_id,
        'loser_id': loser_id,
        'maps': maps,
        'bo': bo,
        'is_manual': False,
    }


def _get_kickoff_source_label(src: Dict[str, Any]) -> str:
    stype = src.get('type')
    sval = src.get('value')
    if stype == 'seed':
        return f"Hạt giống #{sval}"

    code_labels = {
        'upper_r1_m1': 'Thắng UB R1 - 1',
        'upper_r1_m2': 'Thắng UB R1 - 2',
        'upper_r1_m3': 'Thắng UB R1 - 3',
        'upper_r1_m4': 'Thắng UB R1 - 4',
        'upper_qf_m1': 'Thắng Tứ kết NT 1',
        'upper_qf_m2': 'Thắng Tứ kết NT 2',
        'upper_qf_m3': 'Thắng Tứ kết NT 3',
        'upper_qf_m4': 'Thắng Tứ kết NT 4',
        'upper_sf_m1': 'Thắng Bán kết NT 1',
        'upper_sf_m2': 'Thắng Bán kết NT 2',
        'upper_final': 'Thắng Chung kết NT',
        'mid_r1_m1': 'Thắng Mid R1 - 1',
        'mid_r1_m2': 'Thắng Mid R1 - 2',
        'mid_r1_m3': 'Thắng Mid R1 - 3',
        'mid_r1_m4': 'Thắng Mid R1 - 4',
        'mid_r2_m1': 'Thắng Mid R2 - 1',
        'mid_r2_m2': 'Thắng Mid R2 - 2',
        'mid_qf_m1': 'Thắng Tứ kết NG 1',
        'mid_qf_m2': 'Thắng Tứ kết NG 2',
        'mid_semifinal': 'Thắng Bán kết NG',
        'mid_final': 'Thắng Chung kết NG',
        'lower_r1_m1': 'Thắng Vòng 1 LB 1',
        'lower_r1_m2': 'Thắng Vòng 1 LB 2',
        'lower_r2_m1': 'Thắng Vòng 2 LB 1',
        'lower_r2_m2': 'Thắng Vòng 2 LB 2',
        'lower_r3_m1': 'Thắng Vòng 3 LB 1',
        'lower_r3_m2': 'Thắng Vòng 3 LB 2',
        'lower_qf': 'Thắng Tứ kết LB',
        'lower_semifinal': 'Thắng Bán kết LB',
        'lower_final': 'Thắng Chung kết LB',
    }
    loser_labels = {
        'upper_r1_m1': 'Thua UB R1 - 1',
        'upper_r1_m2': 'Thua UB R1 - 2',
        'upper_r1_m3': 'Thua UB R1 - 3',
        'upper_r1_m4': 'Thua UB R1 - 4',
        'upper_qf_m1': 'Thua Tứ kết NT 1',
        'upper_qf_m2': 'Thua Tứ kết NT 2',
        'upper_qf_m3': 'Thua Tứ kết NT 3',
        'upper_qf_m4': 'Thua Tứ kết NT 4',
        'upper_sf_m1': 'Thua Bán kết NT 1',
        'upper_sf_m2': 'Thua Bán kết NT 2',
        'upper_final': 'Thua Chung kết NT',
        'mid_r1_m1': 'Thua Mid R1 - 1',
        'mid_r1_m2': 'Thua Mid R1 - 2',
        'mid_r1_m3': 'Thua Mid R1 - 3',
        'mid_r1_m4': 'Thua Mid R1 - 4',
        'mid_r2_m1': 'Thua Mid R2 - 1',
        'mid_r2_m2': 'Thua Mid R2 - 2',
        'mid_qf_m1': 'Thua Tứ kết NG 1',
        'mid_qf_m2': 'Thua Tứ kết NG 2',
        'mid_semifinal': 'Thua Bán kết NG',
        'mid_final': 'Thua Chung kết NG',
    }
    if stype == 'winner_of':
        return code_labels.get(sval, f"Thắng {sval}")
    if stype == 'loser_of':
        return loser_labels.get(sval, f"Thua {sval}")
    return "TBD"


def _resolve_kickoff_slots_for_region(region_data: Dict[str, Any]):
    """Resolve team_a and team_b for any kickoff match where sources are determined."""
    raw_seeds = region_data.get('seeds', {})
    seeds = {int(k): v for k, v in raw_seeds.items()}

    matches = region_data.get('matches', [])
    completed_map = {m['round_name']: m for m in matches if m['status'] == 'completed'}

    def resolve_team(src):
        stype = src['type']
        sval = src['value']
        if stype == 'seed':
            return seeds.get(int(sval))
        if stype == 'winner_of':
            feeder = completed_map.get(sval)
            return feeder['winner'] if feeder else None
        if stype == 'loser_of':
            feeder = completed_map.get(sval)
            return feeder['loser'] if feeder else None
        return None

    for m in matches:
        if m['status'] == 'pending':
            t_a = resolve_team(m['team_a_source'])
            t_b = resolve_team(m['team_b_source'])

            if t_a:
                m['team_a'] = t_a
                m['team_a_id'] = t_a['id']
                m['placeholder_a'] = None
            else:
                m['team_a'] = None
                m['team_a_id'] = None
                m['placeholder_a'] = _get_kickoff_source_label(m['team_a_source'])

            if t_b:
                m['team_b'] = t_b
                m['team_b_id'] = t_b['id']
                m['placeholder_b'] = None
            else:
                m['team_b'] = None
                m['team_b_id'] = None
                m['placeholder_b'] = _get_kickoff_source_label(m['team_b_source'])


def init_kickoff_region_state(region_slug: str, participants: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Initialize state for VCT Kickoff 2026 Triple Elimination bracket (30 matches)."""
    if len(participants) != 12:
        raise ValueError(f"Kickoff requires exactly 12 teams, received {len(participants)}")

    norm_participants = []
    for p in participants:
        norm = dict(p)
        c_id = norm.get('id') or norm.get('club_id')
        norm['id'] = c_id
        norm['club_id'] = c_id
        norm_participants.append(norm)

    seeding_info = seed_kickoff_participants(norm_participants)
    seeds = seeding_info['seeds']

    templates = get_kickoff_bracket_templates()
    matches = []
    for idx, tpl in enumerate(templates):
        match_id = f"ko_{region_slug}_{tpl['round_name']}"
        matches.append({
            'id': match_id,
            'round_name': tpl['round_name'],
            'round_type': tpl['round_type'],
            'match_code': tpl['match_code'],
            'label': tpl['label'],
            'match_order': idx + 1,
            'bo': tpl['bo'],
            'status': 'pending',
            'team_a_source': tpl['team_a_source'],
            'team_b_source': tpl['team_b_source'],
            'team_a': None,
            'team_b': None,
            'team_a_id': None,
            'team_b_id': None,
            'placeholder_a': None,
            'placeholder_b': None,
            'team_a_score': 0,
            'team_b_score': 0,
            'winner_id': None,
            'loser_id': None,
            'winner': None,
            'loser': None,
            'maps': [],
            'is_manual': False,
            'is_major_decider': tpl.get('is_major_decider'),
            'loser_standing_rank': tpl.get('loser_standing_rank'),
        })

    region_data = {
        'region_slug': region_slug,
        'status': 'in_progress',
        'participants': norm_participants,
        'seeds': {k: v for k, v in seeds.items()},
        'matches': matches,
        'completed_dict': {},
        'standings': [],
        'major_qualifiers': [],
        'total_matches_count': 0,
    }

    _resolve_kickoff_slots_for_region(region_data)
    return region_data


def _count_kickoff_wl(matches: List[Dict[str, Any]]) -> Dict[int, Tuple[int, int]]:
    """Compute (wins, losses) across all completed Kickoff matches for each club_id."""
    stats: Dict[int, List[int]] = {}
    for m in matches:
        if m.get('status') != 'completed':
            continue
        w_id = m.get('winner_id')
        l_id = m.get('loser_id')
        if w_id is not None:
            stats.setdefault(w_id, [0, 0])[0] += 1
        if l_id is not None:
            stats.setdefault(l_id, [0, 0])[1] += 1
    return {cid: (v[0], v[1]) for cid, v in stats.items()}


def _cascade_reset_kickoff_downstream(matches: List[Dict[str, Any]], root_round_name: str):
    """Recursively clear completed downstream matches that depend on root_round_name."""
    queue = [root_round_name]
    visited = set()
    while queue:
        curr = queue.pop(0)
        if curr in visited:
            continue
        visited.add(curr)
        for m in matches:
            src_a = m.get('team_a_source', {}).get('value')
            src_b = m.get('team_b_source', {}).get('value')
            if src_a == curr or src_b == curr:
                if m.get('status') == 'completed':
                    m.update({
                        'status': 'pending',
                        'team_a_score': 0,
                        'team_b_score': 0,
                        'winner_id': None,
                        'loser_id': None,
                        'winner': None,
                        'loser': None,
                        'maps': [],
                        'is_manual': False,
                    })
                    queue.append(m['round_name'])


def advance_kickoff_region(region_data: Dict[str, Any]) -> bool:
    """Advance the VCT 2026 Triple Elimination Kickoff tournament state:
    - Resolves placeholder slots in downstream matches
    - Computes real-time standings (Ranks 1..12)
    - Awards Top 3 Masters 1 qualifiers (UB Final = #1, Mid Final = #2, LB Final = #3)
      and finalizes when all 30 matches complete.
    """
    matches = region_data.get('matches', [])
    completed_dict = {m['round_name']: m for m in matches if m['status'] == 'completed'}
    region_data['completed_dict'] = completed_dict

    _resolve_kickoff_slots_for_region(region_data)
    wl_map = _count_kickoff_wl(matches)

    def _make_standing(rank: int, team: Dict[str, Any], title: str, elim_stage: str,
                       major_seed: Optional[int] = None) -> Dict[str, Any]:
        cid = team['id']
        w, l = wl_map.get(cid, (0, 0))
        return {
            'rank': rank,
            'team': team,
            'club_id': cid,
            'title': title,
            'elimination_stage': elim_stage,
            'major_qualified': major_seed is not None,
            'major_seed': major_seed,
            'championship_points': get_stage_points('kickoff', rank=rank),
            'matches_won': w,
            'matches_lost': l,
        }

    standings: List[Dict[str, Any]] = []

    if 'upper_final' in completed_dict:
        t = completed_dict['upper_final']['winner']
        standings.append(_make_standing(
            1, t, 'Vô địch Nhánh thắng (Vé Masters 1 #1)',
            'Vô địch Nhánh thắng (Masters 1 — Playoffs)', major_seed=1
        ))

    if 'mid_final' in completed_dict:
        t = completed_dict['mid_final']['winner']
        standings.append(_make_standing(
            2, t, 'Vô địch Nhánh giữa (Vé Masters 1 #2)',
            'Vô địch Nhánh giữa (Masters 1 — Swiss)', major_seed=2
        ))

    if 'lower_final' in completed_dict:
        lf = completed_dict['lower_final']
        standings.append(_make_standing(
            3, lf['winner'], 'Vô địch Nhánh thua (Vé Masters 1 #3)',
            'Vô địch Nhánh thua (Masters 1 — Swiss)', major_seed=3
        ))
        standings.append(_make_standing(
            4, lf['loser'], 'Hạng 4 (Thua Chung kết Nhánh thua)',
            'Hạng 4 (Chung kết Nhánh thua)'
        ))

    if 'lower_semifinal' in completed_dict:
        standings.append(_make_standing(
            5, completed_dict['lower_semifinal']['loser'],
            'Hạng 5 (Thua Bán kết Nhánh thua)',
            'Hạng 5 (Bán kết Nhánh thua)'
        ))

    if 'lower_qf' in completed_dict:
        standings.append(_make_standing(
            6, completed_dict['lower_qf']['loser'],
            'Hạng 6 (Thua Tứ kết Nhánh thua)',
            'Hạng 6 (Tứ kết Nhánh thua)'
        ))

    for r_name in ('lower_r3_m1', 'lower_r3_m2'):
        if r_name in completed_dict:
            standings.append(_make_standing(
                7, completed_dict[r_name]['loser'],
                'Top 7-8 (Thua Vòng 3 Nhánh thua)',
                'Hạng 7-8 (Vòng 3 Nhánh thua)'
            ))

    for r_name in ('lower_r2_m1', 'lower_r2_m2'):
        if r_name in completed_dict:
            standings.append(_make_standing(
                9, completed_dict[r_name]['loser'],
                'Top 9-10 (Xuống OQ Stage 1)',
                'Hạng 9-10 (Rớt OQ Stage 1)'
            ))

    for r_name in ('lower_r1_m1', 'lower_r1_m2'):
        if r_name in completed_dict:
            standings.append(_make_standing(
                11, completed_dict[r_name]['loser'],
                'Top 11-12 (Xuống OQ Stage 1)',
                'Hạng 11-12 (Rớt OQ Stage 1)'
            ))

    standings.sort(key=lambda s: s['rank'])
    region_data['standings'] = standings

    all_done = (
        len(matches) >= 30
        and all(m.get('status') == 'completed' for m in matches)
        and 'upper_final' in completed_dict
        and 'mid_final' in completed_dict
        and 'lower_final' in completed_dict
    )

    if all_done:
        q1 = dict(completed_dict['upper_final']['winner'])
        q1['regional_seed'] = 1
        q2 = dict(completed_dict['mid_final']['winner'])
        q2['regional_seed'] = 2
        q3 = dict(completed_dict['lower_final']['winner'])
        q3['regional_seed'] = 3

        region_data['champion'] = q1
        region_data['runner_up'] = q2
        region_data['third_place'] = q3
        region_data['major_qualifiers'] = [q1, q2, q3]
        region_data['master_qualifiers'] = [q1, q2, q3]
        region_data['matches_completed'] = True
        region_data['status'] = 'completed'
        region_data['total_matches_count'] = len(matches)
        return True

    region_data['status'] = 'in_progress'
    region_data['matches_completed'] = False
    region_data['champion'] = completed_dict['upper_final']['winner'] if 'upper_final' in completed_dict else None
    region_data['runner_up'] = completed_dict['mid_final']['winner'] if 'mid_final' in completed_dict else None
    region_data['third_place'] = completed_dict['lower_final']['winner'] if 'lower_final' in completed_dict else None
    partial_q = []
    if region_data['champion']:
        c1 = dict(region_data['champion']); c1['regional_seed'] = 1; partial_q.append(c1)
    if region_data['runner_up']:
        c2 = dict(region_data['runner_up']); c2['regional_seed'] = 2; partial_q.append(c2)
    if region_data['third_place']:
        c3 = dict(region_data['third_place']); c3['regional_seed'] = 3; partial_q.append(c3)
    region_data['major_qualifiers'] = partial_q
    region_data['master_qualifiers'] = partial_q
    region_data['total_matches_count'] = len(completed_dict)
    return False


def resolve_kickoff_match(region_data: Dict[str, Any], match_id_or_round_name: str,
                          winner_id: Optional[int] = None,
                          maps: Optional[List[Dict[str, Any]]] = None,
                          rating_lookup: Optional[Dict[int, int]] = None,
                          form_lookup: Optional[Dict[int, int]] = None,
                          cascade: bool = False) -> Dict[str, Any]:
    """Resolve a Kickoff match by either manual score or simulation roll."""
    matches = region_data.get('matches', [])
    match_obj = None
    for m in matches:
        if m['id'] == match_id_or_round_name or m['round_name'] == match_id_or_round_name:
            match_obj = m
            break

    if not match_obj:
        raise ValueError(f"Match {match_id_or_round_name} not found in Kickoff {region_data.get('region_slug')}")

    if not match_obj.get('team_a') or not match_obj.get('team_b'):
        raise ValueError(f"Match {match_obj['round_name']} does not have both teams determined yet")

    if region_data.get('is_confirmed'):
        raise ValueError("Không thể chỉnh sửa trận đấu vì kết quả giải đấu Kickoff của khu vực này đã được xác nhận và khóa chính thức!")

    # Guard against invalid edits if downstream matches are completed (unless cascade=True)
    if match_obj.get('status') == 'completed':
        r_name = match_obj['round_name']
        downstream = [
            m for m in matches
            if m.get('team_a_source', {}).get('value') == r_name or m.get('team_b_source', {}).get('value') == r_name
        ]
        if any(m.get('status') == 'completed' for m in downstream):
            if cascade:
                _cascade_reset_kickoff_downstream(matches, r_name)
            else:
                raise ValueError("Không thể sửa trận đấu này vì trận đấu nhánh tiếp theo đã hoàn thành!")

    t_a = match_obj['team_a']
    t_b = match_obj['team_b']
    id_a = t_a['id']
    id_b = t_b['id']
    bo = match_obj.get('bo', 3)
    target_wins = 3 if bo == 5 else 2

    r_a = (rating_lookup.get(id_a) if rating_lookup else None) or t_a.get('story_rating') or t_a.get('current_rating') or 80
    r_b = (rating_lookup.get(id_b) if rating_lookup else None) or t_b.get('story_rating') or t_b.get('current_rating') or 80

    if winner_id is not None:
        if winner_id not in (id_a, id_b):
            raise ValueError(f"winner_id {winner_id} is neither team A ({id_a}) nor team B ({id_b})")

        winner = t_a if winner_id == id_a else t_b
        loser = t_b if winner == t_a else t_a

        if maps:
            wins_a = sum(1 for m_item in maps if m_item['team_a_score'] > m_item['team_b_score'])
            wins_b = sum(1 for m_item in maps if m_item['team_b_score'] > m_item['team_a_score'])
            resolved_maps = maps
        else:
            wins_a = target_wins if winner == t_a else 1
            wins_b = target_wins if winner == t_b else 1
            resolved_maps = []
            for i in range(target_wins):
                sc_w, sc_l = _gen_map_score_kickoff(r_a if winner == t_a else r_b, r_b if winner == t_a else r_a)
                resolved_maps.append({
                    'map_number': i + 1,
                    'team_a_score': sc_w if winner == t_a else sc_l,
                    'team_b_score': sc_l if winner == t_a else sc_w,
                    'winner_id': winner_id,
                })

        match_obj.update({
            'status': 'completed',
            'team_a_score': wins_a,
            'team_b_score': wins_b,
            'winner_id': winner_id,
            'loser_id': loser['id'],
            'winner': winner,
            'loser': loser,
            'maps': resolved_maps,
            'is_manual': True,
        })
    else:
        # Simulation roll
        sim = simulate_kickoff_match(t_a, t_b, bo=bo, rating_lookup=rating_lookup, form_lookup=form_lookup)
        match_obj.update({
            'status': 'completed',
            'team_a_score': sim['team_a_score'],
            'team_b_score': sim['team_b_score'],
            'winner_id': sim['winner_id'],
            'loser_id': sim['loser_id'],
            'winner': sim['winner'],
            'loser': sim['loser'],
            'maps': sim['maps'],
            'is_manual': False,
        })

    advance_kickoff_region(region_data)
    return match_obj


def sim_kickoff_round(region_data: Dict[str, Any],
                      rating_lookup: Optional[Dict[int, int]] = None,
                      form_lookup: Optional[Dict[int, int]] = None) -> int:
    """Simulate all currently playable pending matches in the Kickoff bracket."""
    playable = [
        m for m in region_data.get('matches', [])
        if m['status'] == 'pending' and m.get('team_a') and m.get('team_b')
    ]
    if not playable:
        return 0

    count = 0
    for m in playable:
        resolve_kickoff_match(region_data, m['round_name'], winner_id=None,
                              rating_lookup=rating_lookup, form_lookup=form_lookup)
        count += 1

    return count


def sim_kickoff_remaining(region_data: Dict[str, Any],
                          rating_lookup: Optional[Dict[int, int]] = None,
                          form_lookup: Optional[Dict[int, int]] = None) -> int:
    """Simulate all remaining matches until Grand Final finishes."""
    total_sim = 0
    max_loops = 50
    loop_idx = 0

    while region_data.get('status') != 'completed' and loop_idx < max_loops:
        c = sim_kickoff_round(region_data, rating_lookup=rating_lookup, form_lookup=form_lookup)
        if c == 0:
            break
        total_sim += c
        loop_idx += 1

    return total_sim


def simulate_kickoff_tournament(region_slug: str, participants: List[Dict[str, Any]],
                                rating_lookup: Optional[Dict[int, int]] = None,
                                form_lookup: Optional[Dict[int, int]] = None,
                                manual_overrides: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Execute complete 30-match VCT Kickoff 2026 Triple Elimination tournament."""
    state = init_kickoff_region_state(region_slug, participants)
    overrides = manual_overrides or {}

    max_loops = 50
    loop_idx = 0
    while state.get('status') != 'completed' and loop_idx < max_loops:
        playable = [m for m in state['matches'] if m['status'] == 'pending' and m.get('team_a') and m.get('team_b')]
        if not playable:
            break
        for m in playable:
            r_name = m['round_name']
            if r_name in overrides:
                ov = overrides[r_name]
                resolve_kickoff_match(
                    state, r_name,
                    winner_id=ov.get('winner_id'),
                    maps=ov.get('maps'),
                    rating_lookup=rating_lookup,
                    form_lookup=form_lookup
                )
            else:
                resolve_kickoff_match(
                    state, r_name,
                    winner_id=None,
                    rating_lookup=rating_lookup,
                    form_lookup=form_lookup
                )
        loop_idx += 1

    return state
