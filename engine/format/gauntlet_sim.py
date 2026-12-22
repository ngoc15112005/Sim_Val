"""engine/format/gauntlet_sim.py — 16-Team VCT Gauntlet Interactive & Full Simulation Engine.

Implements Section 3 of VCT_International_Tournament_Logic_v1.1:
- 16 teams: 4 regions x Top 4 from Regional Stage 1 (Seeds 1, 2, 3, 4).
- Swiss Stage 1 (8 teams): Seed 3 + Seed 4 from all 4 regions -> 4 advance, 4 eliminated (Ranks 13-16).
- Swiss Stage 2 (8 teams): 4 Advancers from Stage 1 + Seed 2 from all 4 regions -> 4 advance, 4 eliminated (Ranks 9-12).
- Swiss Stage 3 (8 teams): 4 Advancers from Stage 2 + Seed 1 from all 4 regions -> 4 advance, 4 eliminated (Ranks 5-8).
- All 3 Swiss Stages are independent 0-0 Bo3 2W/2L max-3-round stages using `engine.format.swiss_v2`.
- 4-Team Double Elimination Playoffs:
  * Upper SF1 (#1 vs #4, Bo3), Upper SF2 (#2 vs #3, Bo3)
  * Upper Final (Bo3), Lower Semifinal (Bo3)
  * Lower Final (Bo5), Grand Final (single Bo5, no bracket reset)
"""

import random
from typing import Any, Dict, List, Optional

from engine.format.swiss_v2 import (
    init_swiss_stage_state,
    resolve_swiss_stage_match,
)
from engine.match import (
    _gen_map_score,
    calc_pure_international_win_rate,
    compute_intra_tournament_win_streak,
    validate_and_normalize_manual_maps,
)

VALORANT_MAPS = ['Ascent', 'Bind', 'Breeze', 'Haven', 'Icebox', 'Lotus', 'Pearl', 'Split', 'Sunset', 'Abyss']


def _cid(team: Optional[Dict[str, Any]]) -> Any:
    if not team:
        return None
    val = team.get('id')
    if val is None:
        val = team.get('club_id')
    return val


def _reg(team: Dict[str, Any]) -> str:
    return str(team.get('region_slug') or team.get('region') or '').strip().lower()


def _clone_for_swiss(team: Dict[str, Any], stage_seed: int) -> Dict[str, Any]:
    copy = dict(team)
    cid = _cid(copy)
    copy['id'] = cid
    copy['club_id'] = cid
    copy['stage_seed'] = stage_seed
    copy['initial_seed'] = stage_seed
    return copy


def _sim_gauntlet_match(
    team_a: Dict[str, Any],
    team_b: Dict[str, Any],
    bo: int = 3,
    is_playoff: bool = False,
    is_grand_final: bool = False,
    override: Optional[Dict[str, Any]] = None,
    prior_a: int = 0,
    prior_b: int = 0,
    streak_a: int = 0,
    streak_b: int = 0,
) -> Dict[str, Any]:
    """Simulate (or apply manual result to) one Gauntlet Bo3 or Bo5 series."""
    id_a = _cid(team_a)
    id_b = _cid(team_b)
    maps_needed = (bo // 2) + 1
    manual_winner_id = override.get('winner_id') if override else None
    manual_maps_raw = override.get('maps') if override else None

    if override and manual_maps_raw:
        normalized_in_maps = []
        for idx, m in enumerate(manual_maps_raw, start=1):
            nm = dict(m)
            if 'team_a_score' not in nm and 'a_score' in nm:
                nm['team_a_score'] = nm['a_score']
            if 'team_b_score' not in nm and 'b_score' in nm:
                nm['team_b_score'] = nm['b_score']
            if 'map_number' not in nm:
                nm['map_number'] = idx
            normalized_in_maps.append(nm)
        sa, sb, forced_winner_id, _forced_loser_id, norm_maps = validate_and_normalize_manual_maps(
            normalized_in_maps,
            bo=bo,
            id_a=id_a,
            id_b=id_b,
            forced_winner_id=manual_winner_id,
        )
        winner = team_a if forced_winner_id == id_a else team_b
        loser = team_b if forced_winner_id == id_a else team_a
        return {
            'team_a': team_a,
            'team_b': team_b,
            'team_a_id': id_a,
            'team_b_id': id_b,
            'team_a_score': sa,
            'team_b_score': sb,
            'winner': winner,
            'loser': loser,
            'winner_id': _cid(winner),
            'loser_id': _cid(loser),
            'maps': norm_maps,
            'bo': bo,
            'is_manual': True,
        }

    ra = float(team_a.get('rating') or 1500.0)
    rb = float(team_b.get('rating') or 1500.0)
    sa_seed = int(team_a.get('regional_seed') or team_a.get('stage_seed') or 2)
    sb_seed = int(team_b.get('regional_seed') or team_b.get('stage_seed') or 2)

    p_map_a = calc_pure_international_win_rate(
        region_a=_reg(team_a),
        region_b=_reg(team_b),
        tour_type='gauntlet',
        is_grand_final=is_grand_final,
        is_playoff=is_playoff,
        seed_a=sa_seed,
        seed_b=sb_seed,
        prior_a=prior_a,
        prior_b=prior_b,
        streak_a=streak_a,
        streak_b=streak_b,
        is_partner_a=(True if team_a.get('is_partner') is None else bool(team_a.get('is_partner'))),
        is_partner_b=(True if team_b.get('is_partner') is None else bool(team_b.get('is_partner'))),
    )

    wins_a = 0
    wins_b = 0
    maps: List[Dict[str, Any]] = []
    chosen_maps = random.sample(VALORANT_MAPS, k=min(bo, len(VALORANT_MAPS)))

    if manual_winner_id is not None:
        a_forced = (manual_winner_id == id_a)
        loser_wins = random.randint(0, maps_needed - 1)
        if a_forced:
            wins_a, wins_b = maps_needed, loser_wins
        else:
            wins_a, wins_b = loser_wins, maps_needed
        outcomes = [a_forced] * maps_needed + [not a_forced] * loser_wins
        # Keep series decisive at the final map
        if len(outcomes) > 1:
            last = a_forced
            rest = outcomes[:-1]
            random.shuffle(rest)
            outcomes = rest + [last]
        for idx, a_won_map in enumerate(outcomes):
            m_name = chosen_maps[idx % len(chosen_maps)]
            if a_won_map:
                sc_w, sc_l = _gen_map_score(ra, rb, is_bo5=(bo == 5))
                maps.append({
                    'map_number': idx + 1,
                    'map': m_name,
                    'team_a_score': sc_w,
                    'team_b_score': sc_l,
                    'a_score': sc_w,
                    'b_score': sc_l,
                    'winner_id': id_a,
                })
            else:
                sc_w, sc_l = _gen_map_score(rb, ra, is_bo5=(bo == 5))
                maps.append({
                    'map_number': idx + 1,
                    'map': m_name,
                    'team_a_score': sc_l,
                    'team_b_score': sc_w,
                    'a_score': sc_l,
                    'b_score': sc_w,
                    'winner_id': id_b,
                })
        winner = team_a if a_forced else team_b
        loser = team_b if a_forced else team_a
        return {
            'team_a': team_a,
            'team_b': team_b,
            'team_a_id': id_a,
            'team_b_id': id_b,
            'team_a_score': wins_a,
            'team_b_score': wins_b,
            'winner': winner,
            'loser': loser,
            'winner_id': _cid(winner),
            'loser_id': _cid(loser),
            'maps': maps,
            'bo': bo,
            'is_manual': True,
        }

    idx = 0
    while wins_a < maps_needed and wins_b < maps_needed:
        m_name = chosen_maps[idx % len(chosen_maps)]
        a_won_map = random.random() < p_map_a
        if a_won_map:
            wins_a += 1
            sc_w, sc_l = _gen_map_score(ra, rb, is_bo5=(bo == 5))
            maps.append({
                'map_number': idx + 1,
                'map': m_name,
                'team_a_score': sc_w,
                'team_b_score': sc_l,
                'a_score': sc_w,
                'b_score': sc_l,
                'winner_id': id_a,
            })
        else:
            wins_b += 1
            sc_w, sc_l = _gen_map_score(rb, ra, is_bo5=(bo == 5))
            maps.append({
                'map_number': idx + 1,
                'map': m_name,
                'team_a_score': sc_l,
                'team_b_score': sc_w,
                'a_score': sc_l,
                'b_score': sc_w,
                'winner_id': id_b,
            })
        idx += 1

    winner = team_a if wins_a > wins_b else team_b
    loser = team_b if wins_a > wins_b else team_a
    return {
        'team_a': team_a,
        'team_b': team_b,
        'team_a_id': id_a,
        'team_b_id': id_b,
        'team_a_score': wins_a,
        'team_b_score': wins_b,
        'winner': winner,
        'loser': loser,
        'winner_id': _cid(winner),
        'loser_id': _cid(loser),
        'maps': maps,
        'bo': bo,
        'is_manual': False,
    }


def _partition_gauntlet_tiers(teams: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """Partition 16 teams into Seed 1 (x4), Seed 2 (x4), Seed 3 (x4), Seed 4 (x4)."""
    if len(teams) != 16:
        raise ValueError(f"Gauntlet requires exactly 16 teams, got {len(teams)}")

    cleaned = []
    seen = set()
    for t in teams:
        nt = dict(t)
        cid = _cid(nt)
        if cid is None:
            raise ValueError("All Gauntlet teams must have an id or club_id")
        if cid in seen:
            raise ValueError(f"Duplicate club_id {cid} in Gauntlet teams")
        seen.add(cid)
        nt['id'] = cid
        nt['club_id'] = cid
        reg = _reg(nt)
        if reg:
            nt['region'] = reg
            nt['region_slug'] = reg
        cleaned.append(nt)

    # Check if regional_seed 1..4 cleanly partitions 4 teams per tier
    by_rseed: Dict[int, List[Dict[str, Any]]] = {1: [], 2: [], 3: [], 4: []}
    all_valid_rseed = True
    for t in cleaned:
        rs = t.get('regional_seed')
        if rs in (1, 2, 3, 4):
            by_rseed[int(rs)].append(t)
        else:
            all_valid_rseed = False
            break

    if all_valid_rseed and all(len(by_rseed[s]) == 4 for s in (1, 2, 3, 4)):
        reg_order = {'americas': 1, 'emea': 2, 'pacific': 3, 'china': 4}
        for s in (1, 2, 3, 4):
            by_rseed[s].sort(key=lambda t: (-float(t.get('rating') or 1500), reg_order.get(_reg(t), 9), _cid(t)))
        return {
            'seed1': by_rseed[1],
            'seed2': by_rseed[2],
            'seed3': by_rseed[3],
            'seed4': by_rseed[4],
        }

    # Single Tournament fallback: rank by explicit seed asc, then rating desc
    ranked = sorted(
        cleaned,
        key=lambda t: (
            int(t.get('seed') if t.get('seed') is not None else 999),
            -float(t.get('rating') or 1500.0),
            _cid(t),
        ),
    )
    for tier_idx, start in enumerate((0, 4, 8, 12), start=1):
        for t in ranked[start:start + 4]:
            t['regional_seed'] = tier_idx
    return {
        'seed1': ranked[0:4],
        'seed2': ranked[4:8],
        'seed3': ranked[8:12],
        'seed4': ranked[12:16],
    }


def _empty_playoff_match(match_id: str, label: str, bo: int) -> Dict[str, Any]:
    return {
        'id': match_id,
        'round_name': match_id,
        'label': label,
        'bo': bo,
        'status': 'waiting',
        'team_a': None,
        'team_b': None,
        'team_a_id': None,
        'team_b_id': None,
        'team_a_score': 0,
        'team_b_score': 0,
        'winner_id': None,
        'loser_id': None,
        'winner': None,
        'loser': None,
        'maps': [],
        'is_manual': False,
    }


def _init_empty_playoffs() -> Dict[str, Any]:
    return {
        'status': 'waiting',
        'seeds': [],
        'matches': {
            'upper_sf_1': _empty_playoff_match('upper_sf_1', 'Upper Semifinal 1 (#1 vs #4)', 3),
            'upper_sf_2': _empty_playoff_match('upper_sf_2', 'Upper Semifinal 2 (#2 vs #3)', 3),
            'upper_final': _empty_playoff_match('upper_final', 'Upper Bracket Final', 3),
            'lower_semifinal': _empty_playoff_match('lower_semifinal', 'Lower Bracket Semifinal', 3),
            'lower_final': _empty_playoff_match('lower_final', 'Lower Bracket Final', 5),
            'grand_final': _empty_playoff_match('grand_final', 'Grand Final (Bo5)', 5),
        },
    }


def _populate_playoffs_from_swiss3(state: Dict[str, Any]) -> None:
    s3 = state['swiss_stages'].get('swiss_3')
    if not s3 or s3.get('status') != 'completed':
        return
    standings = s3.get('standings', [])
    advancers = [row['team'] for row in standings if row.get('advanced')][:4]
    if len(advancers) < 4:
        advancers = [row['team'] for row in standings[:4]]

    seeded = []
    for idx, t in enumerate(advancers, start=1):
        st = dict(t)
        st['playoff_seed'] = idx
        seeded.append(st)

    playoffs = _init_empty_playoffs()
    playoffs['status'] = 'in_progress'
    playoffs['seeds'] = seeded

    m_usf1 = playoffs['matches']['upper_sf_1']
    m_usf1['team_a'], m_usf1['team_b'] = seeded[0], seeded[3]
    m_usf1['team_a_id'], m_usf1['team_b_id'] = _cid(seeded[0]), _cid(seeded[3])
    m_usf1['status'] = 'pending'

    m_usf2 = playoffs['matches']['upper_sf_2']
    m_usf2['team_a'], m_usf2['team_b'] = seeded[1], seeded[2]
    m_usf2['team_a_id'], m_usf2['team_b_id'] = _cid(seeded[1]), _cid(seeded[2])
    m_usf2['status'] = 'pending'

    state['playoffs'] = playoffs
    state['status'] = 'playoffs'
    state['current_phase'] = 'playoffs'


def _sync_playoffs_wiring(state: Dict[str, Any]) -> None:
    """Propagate playoff winners/losers downstream and finalize ranks 1..16 when Grand Final ends."""
    po = state['playoffs']
    matches = po['matches']

    usf1 = matches['upper_sf_1']
    usf2 = matches['upper_sf_2']
    uf = matches['upper_final']
    lsf = matches['lower_semifinal']
    lf = matches['lower_final']
    gf = matches['grand_final']

    if usf1['status'] == 'completed' and usf2['status'] == 'completed':
        if uf['status'] == 'waiting' or uf['team_a_id'] != _cid(usf1['winner']) or uf['team_b_id'] != _cid(usf2['winner']):
            if uf['status'] == 'waiting':
                uf['team_a'], uf['team_b'] = usf1['winner'], usf2['winner']
                uf['team_a_id'], uf['team_b_id'] = _cid(usf1['winner']), _cid(usf2['winner'])
                uf['status'] = 'pending'
        if lsf['status'] == 'waiting' or lsf['team_a_id'] != _cid(usf1['loser']) or lsf['team_b_id'] != _cid(usf2['loser']):
            if lsf['status'] == 'waiting':
                lsf['team_a'], lsf['team_b'] = usf1['loser'], usf2['loser']
                lsf['team_a_id'], lsf['team_b_id'] = _cid(usf1['loser']), _cid(usf2['loser'])
                lsf['status'] = 'pending'

    if lsf['status'] == 'completed' and uf['status'] == 'completed':
        if lf['status'] == 'waiting':
            lf['team_a'], lf['team_b'] = uf['loser'], lsf['winner']
            lf['team_a_id'], lf['team_b_id'] = _cid(uf['loser']), _cid(lsf['winner'])
            lf['status'] = 'pending'

    if uf['status'] == 'completed' and lf['status'] == 'completed':
        if gf['status'] == 'waiting':
            gf['team_a'], gf['team_b'] = uf['winner'], lf['winner']
            gf['team_a_id'], gf['team_b_id'] = _cid(uf['winner']), _cid(lf['winner'])
            gf['status'] = 'pending'

    if gf['status'] == 'completed':
        po['status'] = 'completed'
        state['champion'] = gf['winner']
        state['runner_up'] = gf['loser']
        state['third_place'] = lf.get('loser')
        state['fourth_place'] = lsf.get('loser')
        state['status'] = 'completed'
        state['current_phase'] = 'completed'
        _rebuild_final_standings(state)


def _rebuild_final_standings(state: Dict[str, Any]) -> None:
    """Build exact 1..16 ranking when Gauntlet completes."""
    if state.get('status') != 'completed':
        state['final_standings'] = []
        return

    standings: List[Dict[str, Any]] = []
    po_entries = [
        (1, state.get('champion'), 'Champion'),
        (2, state.get('runner_up'), 'Grand Final Runner-up'),
        (3, state.get('third_place'), 'Lower Final (3rd)'),
        (4, state.get('fourth_place'), 'Lower Semifinal (4th)'),
    ]
    for r, t, desc in po_entries:
        if t:
            standings.append({
                'rank': r,
                'club_id': _cid(t),
                'team': t,
                'stage_label': desc,
            })

    rank_cursor = 5
    for s_key, s_title in (
        ('swiss_3', 'Eliminated in Swiss Stage 3'),
        ('swiss_2', 'Eliminated in Swiss Stage 2'),
        ('swiss_1', 'Eliminated in Swiss Stage 1'),
    ):
        sw = state['swiss_stages'].get(s_key)
        if not sw:
            continue
        elim_rows = [row for row in sw.get('standings', []) if row.get('eliminated')]
        if len(elim_rows) < 4:
            elim_rows = sw.get('standings', [])[4:8]
        for row in elim_rows[:4]:
            standings.append({
                'rank': rank_cursor,
                'club_id': row['club_id'],
                'team': row['team'],
                'stage_label': f"{s_title} ({row['wins']}-{row['losses']})",
                'wins': row['wins'],
                'losses': row['losses'],
                'buchholz': row.get('buchholz', 0),
                'map_diff': row.get('map_diff', 0),
            })
            rank_cursor += 1

    state['final_standings'] = standings


def _transition_after_swiss(state: Dict[str, Any], stage_key: str) -> None:
    """Start next Swiss Stage (with fresh 0-0 records) or Playoffs when current Swiss completes."""
    sw = state['swiss_stages'].get(stage_key)
    if not sw or sw.get('status') != 'completed':
        return

    elim_rows = [row['team'] for row in sw.get('standings', []) if row.get('eliminated')]
    if len(elim_rows) < 4:
        elim_rows = [row['team'] for row in sw.get('standings', [])[4:8]]
    state['eliminated'][stage_key] = elim_rows[:4]

    adv_rows = [row['team'] for row in sw.get('standings', []) if row.get('advanced')]
    if len(adv_rows) < 4:
        adv_rows = [row['team'] for row in sw.get('standings', [])[:4]]

    if stage_key == 'swiss_1' and state['swiss_stages'].get('swiss_2') is None:
        seed2_pool = state['tier_pools']['seed2']
        # Direct Seed 2 entrants take top seeds 1..4; Stage 1 advancers take seeds 5..8
        s2_teams = [
            _clone_for_swiss(t, idx) for idx, t in enumerate(seed2_pool, start=1)
        ] + [
            _clone_for_swiss(t, idx) for idx, t in enumerate(adv_rows[:4], start=5)
        ]
        state['swiss_stages']['swiss_2'] = init_swiss_stage_state(
            'swiss_2',
            s2_teams,
            stage_label='Swiss Stage 2 (+4 Regional Seed #2)',
        )
        state['status'] = 'swiss_2'
        state['current_phase'] = 'swiss_2'

    elif stage_key == 'swiss_2' and state['swiss_stages'].get('swiss_3') is None:
        seed1_pool = state['tier_pools']['seed1']
        # Direct Seed 1 entrants take top seeds 1..4; Stage 2 advancers take seeds 5..8
        s3_teams = [
            _clone_for_swiss(t, idx) for idx, t in enumerate(seed1_pool, start=1)
        ] + [
            _clone_for_swiss(t, idx) for idx, t in enumerate(adv_rows[:4], start=5)
        ]
        state['swiss_stages']['swiss_3'] = init_swiss_stage_state(
            'swiss_3',
            s3_teams,
            stage_label='Swiss Stage 3 (+4 Regional Seed #1)',
        )
        state['status'] = 'swiss_3'
        state['current_phase'] = 'swiss_3'

    elif stage_key == 'swiss_3' and state['playoffs'].get('status') == 'waiting':
        _populate_playoffs_from_swiss3(state)


def init_gauntlet_state(teams: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Initialize 16-team VCT Gauntlet starting at Swiss Stage 1 (Seed 3 & Seed 4)."""
    tiers = _partition_gauntlet_tiers(teams)
    s1_teams = [
        _clone_for_swiss(t, idx) for idx, t in enumerate(tiers['seed3'], start=1)
    ] + [
        _clone_for_swiss(t, idx) for idx, t in enumerate(tiers['seed4'], start=5)
    ]

    all_16 = tiers['seed1'] + tiers['seed2'] + tiers['seed3'] + tiers['seed4']
    return {
        'format': 'gauntlet_16',
        'status': 'swiss_1',
        'current_phase': 'swiss_1',
        'teams': all_16,
        'tier_pools': tiers,
        'swiss_stages': {
            'swiss_1': init_swiss_stage_state(
                'swiss_1',
                s1_teams,
                stage_label='Swiss Stage 1 (4 Seed #3 + 4 Seed #4)',
            ),
            'swiss_2': None,
            'swiss_3': None,
        },
        'playoffs': _init_empty_playoffs(),
        'eliminated': {
            'swiss_1': [],
            'swiss_2': [],
            'swiss_3': [],
        },
        'final_standings': [],
        'champion': None,
        'runner_up': None,
        'third_place': None,
        'fourth_place': None,
    }


def _reset_downstream_stages(state: Dict[str, Any], from_stage: str) -> None:
    """Reset stages downstream of `from_stage` when an earlier Swiss match is edited."""
    if from_stage == 'swiss_1':
        state['swiss_stages']['swiss_2'] = None
        state['swiss_stages']['swiss_3'] = None
        state['eliminated']['swiss_1'] = []
        state['eliminated']['swiss_2'] = []
        state['eliminated']['swiss_3'] = []
        state['playoffs'] = _init_empty_playoffs()
        state['status'] = 'swiss_1'
        state['current_phase'] = 'swiss_1'
    elif from_stage == 'swiss_2':
        state['swiss_stages']['swiss_3'] = None
        state['eliminated']['swiss_2'] = []
        state['eliminated']['swiss_3'] = []
        state['playoffs'] = _init_empty_playoffs()
        state['status'] = 'swiss_2'
        state['current_phase'] = 'swiss_2'
    elif from_stage == 'swiss_3':
        state['eliminated']['swiss_3'] = []
        state['playoffs'] = _init_empty_playoffs()
        state['status'] = 'swiss_3'
        state['current_phase'] = 'swiss_3'

    state['champion'] = None
    state['runner_up'] = None
    state['third_place'] = None
    state['fourth_place'] = None
    state['final_standings'] = []


def _reset_downstream_playoffs(state: Dict[str, Any], edited_match_id: str) -> None:
    """Clear playoff matches dependent on `edited_match_id` before re-propagating."""
    po_matches = state['playoffs']['matches']
    deps = {
        'upper_sf_1': ('upper_final', 'lower_semifinal', 'lower_final', 'grand_final'),
        'upper_sf_2': ('upper_final', 'lower_semifinal', 'lower_final', 'grand_final'),
        'upper_final': ('lower_final', 'grand_final'),
        'lower_semifinal': ('lower_final', 'grand_final'),
        'lower_final': ('grand_final',),
        'grand_final': (),
    }
    for downstream_id in deps.get(edited_match_id, ()):
        m = po_matches[downstream_id]
        po_matches[downstream_id] = _empty_playoff_match(downstream_id, m['label'], m['bo'])

    state['playoffs']['status'] = 'in_progress'
    state['status'] = 'playoffs'
    state['current_phase'] = 'playoffs'
    state['champion'] = None
    state['runner_up'] = None
    state['third_place'] = None
    state['fourth_place'] = None
    state['final_standings'] = []


def _get_gauntlet_completed_matches(state: Dict[str, Any], exclude_id: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for sk in ('swiss_1', 'swiss_2', 'swiss_3'):
        sw = state.get('swiss_stages', {}).get(sk)
        if sw:
            out.extend(m for m in sw.get('matches', []) if m.get('status') == 'completed' and m.get('id') != exclude_id)
    po = state.get('playoffs', {}).get('matches', {})
    for m_id in ('upper_sf_1', 'upper_sf_2', 'upper_final', 'lower_semifinal', 'lower_final', 'grand_final'):
        pm = po.get(m_id)
        if pm and pm.get('status') == 'completed' and m_id != exclude_id and pm.get('id') != exclude_id:
            out.append(pm)
    return out


def resolve_gauntlet_match(
    state: Dict[str, Any],
    match_id: str,
    winner_id: Optional[int] = None,
    maps: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Resolve (or manually edit) a Gauntlet Swiss or Playoff match by ID."""
    for s_key in ('swiss_1', 'swiss_2', 'swiss_3'):
        sw = state['swiss_stages'].get(s_key)
        if not sw:
            continue
        if any(m.get('id') == match_id or m.get('round_name') == match_id for m in sw.get('matches', [])):
            # Reset later Swiss/Playoffs stages if this match belongs to an already-advanced stage
            stage_order = {'swiss_1': 1, 'swiss_2': 2, 'swiss_3': 3, 'playoffs': 4, 'completed': 5}
            if stage_order.get(state.get('status', 'swiss_1'), 1) > stage_order[s_key]:
                _reset_downstream_stages(state, s_key)

            def _sw_sim(ta, tb, override, prior_a, prior_b):
                completed_before = _get_gauntlet_completed_matches(state, match_id)
                return _sim_gauntlet_match(
                    ta, tb, bo=3, is_playoff=False, is_grand_final=False,
                    override=override, prior_a=prior_a, prior_b=prior_b,
                    streak_a=compute_intra_tournament_win_streak(completed_before, _cid(ta)),
                    streak_b=compute_intra_tournament_win_streak(completed_before, _cid(tb)),
                )

            resolved = resolve_swiss_stage_match(
                sw, match_id, _sw_sim, winner_id=winner_id, maps=maps,
            )
            if sw.get('status') == 'completed':
                _transition_after_swiss(state, s_key)
            return resolved

    po_matches = state.get('playoffs', {}).get('matches', {})
    if match_id in po_matches:
        m = po_matches[match_id]
        if not m.get('team_a') or not m.get('team_b'):
            raise ValueError(f"Playoff match {match_id} is not ready yet")

        if m.get('status') == 'completed':
            _reset_downstream_playoffs(state, match_id)

        bo = int(m.get('bo') or 3)
        override = {'winner_id': winner_id, 'maps': maps or []} if (winner_id is not None or maps) else None
        completed_before = _get_gauntlet_completed_matches(state, match_id)
        res = _sim_gauntlet_match(
            m['team_a'],
            m['team_b'],
            bo=bo,
            is_playoff=True,
            is_grand_final=(match_id == 'grand_final'),
            override=override,
            streak_a=compute_intra_tournament_win_streak(completed_before, _cid(m['team_a'])),
            streak_b=compute_intra_tournament_win_streak(completed_before, _cid(m['team_b'])),
        )
        m['status'] = 'completed'
        m['team_a_score'] = res['team_a_score']
        m['team_b_score'] = res['team_b_score']
        m['winner'] = res['winner']
        m['loser'] = res['loser']
        m['winner_id'] = res['winner_id']
        m['loser_id'] = res['loser_id']
        m['maps'] = res['maps']
        m['is_manual'] = bool(res.get('is_manual', False))

        _sync_playoffs_wiring(state)
        return m

    raise ValueError(f"Gauntlet match {match_id} not found")


def sim_gauntlet_round(state: Dict[str, Any]) -> Dict[str, Any]:
    """Simulate one round of the currently active Swiss Stage or ready Playoff wave."""
    phase = state.get('status')
    if phase in ('swiss_1', 'swiss_2', 'swiss_3'):
        sw = state['swiss_stages'].get(phase)
        if sw and sw.get('status') != 'completed':
            cur_round = int(sw.get('current_round') or 1)
            pending = [
                m for m in sw.get('matches', [])
                if int(m.get('round') or 0) == cur_round and m.get('status') != 'completed'
            ]
            for m in pending:
                resolve_gauntlet_match(state, m['id'])
            return state

    if phase == 'playoffs':
        po_matches = state['playoffs']['matches']
        ready_ids = [
            m_id for m_id in ('upper_sf_1', 'upper_sf_2', 'upper_final', 'lower_semifinal', 'lower_final', 'grand_final')
            if po_matches[m_id].get('status') == 'pending'
        ]
        for m_id in ready_ids:
            resolve_gauntlet_match(state, m_id)
    return state


def sim_gauntlet_remaining(state: Dict[str, Any]) -> Dict[str, Any]:
    """Simulate all remaining matches across all Swiss Stages and Playoffs."""
    safety = 0
    while state.get('status') != 'completed' and safety < 40:
        sim_gauntlet_round(state)
        safety += 1
    return state


def simulate_gauntlet_tournament(teams: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Create and simulate a complete 16-team Gauntlet tournament."""
    state = init_gauntlet_state(teams)
    return sim_gauntlet_remaining(state)


def get_gauntlet_all_matches(state: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Collect all Swiss + Playoff match dicts in chronological stage order."""
    all_matches: List[Dict[str, Any]] = []
    for s_key in ('swiss_1', 'swiss_2', 'swiss_3'):
        sw = (state.get('swiss_stages') or {}).get(s_key)
        if sw:
            all_matches.extend(sw.get('matches', []))
    po_matches = (state.get('playoffs') or {}).get('matches', {})
    for m_id in ('upper_sf_1', 'upper_sf_2', 'upper_final', 'lower_semifinal', 'lower_final', 'grand_final'):
        m = po_matches.get(m_id)
        if m and m.get('team_a') and m.get('team_b'):
            all_matches.append(m)
    return all_matches
