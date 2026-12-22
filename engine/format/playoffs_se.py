"""engine/format/playoffs_se.py — Shared 8-team Single Elimination Playoffs & V2 Series Engine.

Specs (User-confirmed VCT International v1.1 rules):
- 8 seeded teams (#1..#8) from final Swiss standings:
  * QF1: #1 vs #8 (Bo3)
  * QF2: #4 vs #5 (Bo3)
  * QF3: #2 vs #7 (Bo3)
  * QF4: #3 vs #6 (Bo3)
  * SF1: Winner QF1 vs Winner QF2 (Bo3)
  * SF2: Winner QF3 vs Winner QF4 (Bo3)
  * Grand Final: Winner SF1 vs Winner SF2 (Bo5)
- NO 3rd-place decider match:
  * Semifinal losers tie at 3rd-4th.
  * Quarterfinal losers tie at 5th-8th.
"""

import random
from typing import Any, Callable, Dict, List, Optional, Tuple

from engine.match import (
    _gen_map_score,
    calc_pure_international_win_rate,
    compute_intra_tournament_win_streak,
    validate_and_normalize_manual_maps,
)


VALORANT_MAPS = ['Ascent', 'Bind', 'Breeze', 'Haven', 'Lotus', 'Pearl', 'Split', 'Sunset', 'Abyss']

SE_DOWNSTREAM_DEPS: Dict[str, Tuple[str, ...]] = {
    'quarterfinal_1': ('semifinal_1', 'third_place_match', 'grand_final'),
    'quarterfinal_2': ('semifinal_1', 'third_place_match', 'grand_final'),
    'quarterfinal_3': ('semifinal_2', 'third_place_match', 'grand_final'),
    'quarterfinal_4': ('semifinal_2', 'third_place_match', 'grand_final'),
    'semifinal_1': ('third_place_match', 'grand_final'),
    'semifinal_2': ('third_place_match', 'grand_final'),
    'third_place_match': (),
    'grand_final': (),
}

SE_MATCH_IDS: Tuple[str, ...] = (
    'quarterfinal_1',
    'quarterfinal_2',
    'quarterfinal_3',
    'quarterfinal_4',
    'semifinal_1',
    'semifinal_2',
    'third_place_match',
    'grand_final',
)


def _cid(team: Optional[Dict[str, Any]]) -> Any:
    if not team:
        return None
    return team['id'] if 'id' in team else team.get('club_id')


def _reg(team: Optional[Dict[str, Any]]) -> str:
    if not team:
        return ''
    return str(team.get('region_slug') or team.get('region') or '').strip().lower()


def simulate_v2_series(
    team_a: Dict[str, Any],
    team_b: Dict[str, Any],
    tour_type: str,
    bo: int = 3,
    is_playoff: bool = False,
    is_grand_final: bool = False,
    override: Optional[Dict[str, Any]] = None,
    prior_a: int = 0,
    prior_b: int = 0,
    streak_a: int = 0,
    streak_b: int = 0,
) -> Dict[str, Any]:
    """Simulate (or apply manual result to) a V2 Bo3 or Bo5 series."""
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

    ra = float(team_a.get('rating') or team_a.get('story_rating') or team_a.get('effective_rating') or 80)
    rb = float(team_b.get('rating') or team_b.get('story_rating') or team_b.get('effective_rating') or 80)
    sa_seed = int(team_a.get('regional_seed') or team_a.get('stage_seed') or 2)
    sb_seed = int(team_b.get('regional_seed') or team_b.get('stage_seed') or 2)

    p_map_a = calc_pure_international_win_rate(
        region_a=_reg(team_a),
        region_b=_reg(team_b),
        tour_type=tour_type,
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

    chosen_maps = random.sample(VALORANT_MAPS, k=min(bo, len(VALORANT_MAPS)))
    maps: List[Dict[str, Any]] = []

    if manual_winner_id is not None:
        if manual_winner_id not in (id_a, id_b):
            raise ValueError(f"winner_id {manual_winner_id} is not one of ({id_a}, {id_b})")
        a_forced = (manual_winner_id == id_a)
        loser_wins = random.randint(0, maps_needed - 1)
        wins_a, wins_b = (maps_needed, loser_wins) if a_forced else (loser_wins, maps_needed)
        outcomes = [a_forced] * maps_needed + [not a_forced] * loser_wins
        if len(outcomes) > 1:
            rest = outcomes[:-1]
            random.shuffle(rest)
            outcomes = rest + [a_forced]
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

    wins_a = 0
    wins_b = 0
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


def _empty_se_match(match_id: str, label: str, bo: int) -> Dict[str, Any]:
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


def init_empty_se_playoffs() -> Dict[str, Any]:
    """Return initial waiting 8-team Single Elimination playoff state (with Bo3 3rd-place decider)."""
    return {
        'status': 'waiting',
        'seeds': [],
        'matches': {
            'quarterfinal_1': _empty_se_match('quarterfinal_1', 'Tứ kết 1 (#1 vs #8)', 3),
            'quarterfinal_2': _empty_se_match('quarterfinal_2', 'Tứ kết 2 (#4 vs #5)', 3),
            'quarterfinal_3': _empty_se_match('quarterfinal_3', 'Tứ kết 3 (#2 vs #7)', 3),
            'quarterfinal_4': _empty_se_match('quarterfinal_4', 'Tứ kết 4 (#3 vs #6)', 3),
            'semifinal_1': _empty_se_match('semifinal_1', 'Bán kết 1', 3),
            'semifinal_2': _empty_se_match('semifinal_2', 'Bán kết 2', 3),
            'third_place_match': _empty_se_match('third_place_match', 'Tranh hạng 3 (BO3)', 3),
            'grand_final': _empty_se_match('grand_final', 'Chung kết Tổng (BO5)', 5),
        },
    }


def populate_se_playoffs(state: Dict[str, Any], advancers: List[Dict[str, Any]]) -> None:
    """Seed 8 Swiss advancers into fixed SE Quarterfinals (#1v#8, #4v#5, #2v#7, #3v#6)."""
    if len(advancers) != 8:
        raise ValueError(f"Expected 8 playoff teams, got {len(advancers)}")

    seeded = []
    for idx, t in enumerate(advancers, start=1):
        st = dict(t)
        st['playoff_seed'] = idx
        seeded.append(st)

    playoffs = init_empty_se_playoffs()
    playoffs['status'] = 'in_progress'
    playoffs['seeds'] = seeded

    pairings = (
        ('quarterfinal_1', seeded[0], seeded[7]),  # #1 vs #8
        ('quarterfinal_2', seeded[3], seeded[4]),  # #4 vs #5
        ('quarterfinal_3', seeded[1], seeded[6]),  # #2 vs #7
        ('quarterfinal_4', seeded[2], seeded[5]),  # #3 vs #6
    )
    for m_id, ta, tb in pairings:
        m = playoffs['matches'][m_id]
        m['team_a'], m['team_b'] = ta, tb
        m['team_a_id'], m['team_b_id'] = _cid(ta), _cid(tb)
        m['status'] = 'pending'

    state['playoffs'] = playoffs
    state['status'] = 'playoffs'
    state['current_phase'] = 'playoffs'


def sync_se_playoffs_wiring(
    state: Dict[str, Any],
    on_complete_fn: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> None:
    """Propagate QF -> SF -> GF / 3rd-place and invoke completion hook once both GF & 3rd-place finish."""
    matches = state['playoffs']['matches']
    qf1, qf2, qf3, qf4 = (
        matches['quarterfinal_1'],
        matches['quarterfinal_2'],
        matches['quarterfinal_3'],
        matches['quarterfinal_4'],
    )
    sf1, sf2, gf = matches['semifinal_1'], matches['semifinal_2'], matches['grand_final']
    tp = matches.get('third_place_match')
    if tp is None:
        tp = _empty_se_match('third_place_match', 'Tranh hạng 3 (BO3)', 3)
        matches['third_place_match'] = tp

    if qf1['status'] == 'completed' and qf2['status'] == 'completed':
        if sf1['status'] == 'waiting':
            sf1['team_a'], sf1['team_b'] = qf1['winner'], qf2['winner']
            sf1['team_a_id'], sf1['team_b_id'] = _cid(qf1['winner']), _cid(qf2['winner'])
            sf1['status'] = 'pending'

    if qf3['status'] == 'completed' and qf4['status'] == 'completed':
        if sf2['status'] == 'waiting':
            sf2['team_a'], sf2['team_b'] = qf3['winner'], qf4['winner']
            sf2['team_a_id'], sf2['team_b_id'] = _cid(qf3['winner']), _cid(qf4['winner'])
            sf2['status'] = 'pending'

    if sf1['status'] == 'completed' and sf2['status'] == 'completed':
        if gf['status'] == 'waiting':
            gf['team_a'], gf['team_b'] = sf1['winner'], sf2['winner']
            gf['team_a_id'], gf['team_b_id'] = _cid(sf1['winner']), _cid(sf2['winner'])
            gf['status'] = 'pending'
        if tp['status'] == 'waiting':
            tp['team_a'], tp['team_b'] = sf1['loser'], sf2['loser']
            tp['team_a_id'], tp['team_b_id'] = _cid(sf1['loser']), _cid(sf2['loser'])
            tp['status'] = 'pending'

    if gf['status'] == 'completed' and tp['status'] == 'completed' and on_complete_fn:
        on_complete_fn(state)


def reset_downstream_se_playoffs(state: Dict[str, Any], edited_match_id: str) -> None:
    """Clear SE playoff matches downstream of `edited_match_id` before re-propagating."""
    po_matches = state['playoffs']['matches']
    for downstream_id in SE_DOWNSTREAM_DEPS.get(edited_match_id, ()):
        if downstream_id in po_matches:
            m = po_matches[downstream_id]
            po_matches[downstream_id] = _empty_se_match(downstream_id, m['label'], m['bo'])
        elif downstream_id == 'third_place_match':
            po_matches[downstream_id] = _empty_se_match('third_place_match', 'Tranh hạng 3 (BO3)', 3)

    state['playoffs']['status'] = 'in_progress'
    state['status'] = 'playoffs'
    state['current_phase'] = 'playoffs'
    state['matches_completed'] = False
    state['champion'] = None
    state['runner_up'] = None
    state['third_place'] = None
    state['fourth_place'] = None
    state['semifinalists'] = []
    state['final_standings'] = []
    state['standings'] = []


def _collect_state_completed_matches(state: Dict[str, Any], exclude_id: str) -> List[Dict[str, Any]]:
    """Collect completed matches across Swiss stages and earlier SE Playoffs in chronological order."""
    out: List[Dict[str, Any]] = []
    swiss_stages = state.get('swiss_stages') or {}
    ordered_keys = ('swiss_qualifier', 'main_swiss', 'swiss_1', 'swiss_2', 'swiss_3')
    seen_keys = set()
    for sk in ordered_keys:
        if sk in swiss_stages and isinstance(swiss_stages[sk], dict):
            seen_keys.add(sk)
            out.extend(m for m in swiss_stages[sk].get('matches', []) if m.get('status') == 'completed' and m.get('id') != exclude_id)
    for sk, sw in swiss_stages.items():
        if sk not in seen_keys and isinstance(sw, dict):
            out.extend(m for m in sw.get('matches', []) if m.get('status') == 'completed' and m.get('id') != exclude_id)
    po_matches = state.get('playoffs', {}).get('matches', {})
    for m_id in SE_MATCH_IDS:
        pm = po_matches.get(m_id)
        if pm and pm.get('status') == 'completed' and m_id != exclude_id and pm.get('id') != exclude_id:
            out.append(pm)
    return out


def resolve_se_playoff_match(
    state: Dict[str, Any],
    match_id: str,
    tour_type: str,
    winner_id: Optional[int] = None,
    maps: Optional[List[Dict[str, Any]]] = None,
    on_complete_fn: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """Resolve (or manually edit) one match inside 8-team SE Playoffs."""
    po_matches = state.get('playoffs', {}).get('matches', {})
    if match_id not in po_matches:
        raise ValueError(f"Playoff match {match_id} not found")
    m = po_matches[match_id]
    if not m.get('team_a') or not m.get('team_b'):
        raise ValueError(f"Playoff match {match_id} is not ready yet")

    if m.get('status') == 'completed':
        reset_downstream_se_playoffs(state, match_id)

    bo = int(m.get('bo') or 3)
    override = {'winner_id': winner_id, 'maps': maps or []} if (winner_id is not None or maps) else None
    prior_completed = _collect_state_completed_matches(state, match_id)
    streak_a = compute_intra_tournament_win_streak(prior_completed, _cid(m['team_a']))
    streak_b = compute_intra_tournament_win_streak(prior_completed, _cid(m['team_b']))
    res = simulate_v2_series(
        m['team_a'],
        m['team_b'],
        tour_type=tour_type,
        bo=bo,
        is_playoff=True,
        is_grand_final=(match_id == 'grand_final'),
        override=override,
        streak_a=streak_a,
        streak_b=streak_b,
    )
    m['status'] = 'completed'
    m['team_a_score'] = res['team_a_score']
    m['team_b_score'] = res['team_b_score']
    m['winner'] = res['winner']
    m['loser'] = res['loser']
    m['winner_id'] = res['winner_id']
    m['loser_id'] = res['loser_id']
    m['maps'] = res['maps']
    m['is_manual'] = res['is_manual']

    sync_se_playoffs_wiring(state, on_complete_fn=on_complete_fn)
    return m


# ─────────────────────────────────────────────────────────────────────────────
# Single Tournament DB Mode Helpers (templates & slot resolution)
# ─────────────────────────────────────────────────────────────────────────────

def generate_se_playoffs_templates(seeded_teams: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Build 8 Single-Elimination DB match templates for #1..#8 (#1v#8, #4v#5, #2v#7, #3v#6 + Bo3 3rd place)."""
    if len(seeded_teams) != 8:
        raise ValueError(f"8 teams required for Single Elimination playoffs, got {len(seeded_teams)}")
    ordered = sorted(seeded_teams, key=lambda t: int(t.get('bracket_seed') or t.get('seed') or 999))
    return [
        {
            'round_type': 'upper',
            'round_name': 'quarterfinal_1',
            'high_team': ordered[0],
            'low_team': ordered[7],
            'sources': {'desc': f"#{1} {ordered[0]['short_code']} vs #{8} {ordered[7]['short_code']}"},
        },
        {
            'round_type': 'upper',
            'round_name': 'quarterfinal_2',
            'high_team': ordered[3],
            'low_team': ordered[4],
            'sources': {'desc': f"#{4} {ordered[3]['short_code']} vs #{5} {ordered[4]['short_code']}"},
        },
        {
            'round_type': 'upper',
            'round_name': 'quarterfinal_3',
            'high_team': ordered[1],
            'low_team': ordered[6],
            'sources': {'desc': f"#{2} {ordered[1]['short_code']} vs #{7} {ordered[6]['short_code']}"},
        },
        {
            'round_type': 'upper',
            'round_name': 'quarterfinal_4',
            'high_team': ordered[2],
            'low_team': ordered[5],
            'sources': {'desc': f"#{3} {ordered[2]['short_code']} vs #{6} {ordered[5]['short_code']}"},
        },
        {
            'round_type': 'upper',
            'round_name': 'semifinal_1',
            'sources': {
                'team_a': {'type': 'winner_of', 'value': 'quarterfinal_1'},
                'team_b': {'type': 'winner_of', 'value': 'quarterfinal_2'},
            },
        },
        {
            'round_type': 'upper',
            'round_name': 'semifinal_2',
            'sources': {
                'team_a': {'type': 'winner_of', 'value': 'quarterfinal_3'},
                'team_b': {'type': 'winner_of', 'value': 'quarterfinal_4'},
            },
        },
        {
            'round_type': 'third_place',
            'round_name': 'third_place_match',
            'sources': {
                'team_a': {'type': 'loser_of', 'value': 'semifinal_1'},
                'team_b': {'type': 'loser_of', 'value': 'semifinal_2'},
            },
        },
        {
            'round_type': 'grand',
            'round_name': 'grand_final',
            'sources': {
                'team_a': {'type': 'winner_of', 'value': 'semifinal_1'},
                'team_b': {'type': 'winner_of', 'value': 'semifinal_2'},
            },
        },
    ]


def resolve_se_slot(match_template: Dict[str, Any], completed_matches: List[Dict[str, Any]]) -> Tuple[Optional[int], Optional[int]]:
    """Resolve TBD slot inside Single Tournament 8-team SE Playoffs."""
    by_name = {m.get('round_name'): m for m in completed_matches}

    def _res(src: Dict[str, Any]) -> Optional[int]:
        if not src or src.get('desc'):
            return None
        m = by_name.get(src.get('value'))
        if not m:
            return None
        t = src.get('type')
        if t == 'winner_of':
            return m.get('winner_id')
        if t == 'loser_of':
            return m.get('loser_id')
        return None

    sources = match_template.get('sources', {})
    return _res(sources.get('team_a', {})), _res(sources.get('team_b', {}))
