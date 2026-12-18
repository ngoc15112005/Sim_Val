"""engine/format/ewc_sim.py — Esports World Cup (24-team V2) Simulation & Interactive Engine.

Specs (VCT International Tournament Logic v1.1 Section 4 + User Choices):
- 24 World Elite Teams:
  * 8 Direct Main Swiss: Top 2 Regional Stage 1 per region
  * 8 Regional Qualifiers: 2 EWC Regional Qualifier winners per region
  * 8 Global Elo At-large: Top 8 eligible clubs by global Elo snapshot (zero region cap)
- Stage 1: EWC Swiss Qualifier (16 teams: 8 Regional Qualifier + 8 At-large)
  * Bo3, 3W advance / 3L eliminated, max 5 rounds, fresh 0-0 -> Top 8 advance, Ranks 17-24 out
- Stage 2: EWC Main Swiss (16 teams: 8 Direct Main Swiss + 8 Qualifier Advancers)
  * Fresh 0-0 record (Qualifier records do not carry over), Bo3, 3W/3L -> Top 8 advance, Ranks 9-16 out
- Stage 3: EWC Playoffs (8 teams Single Elimination, NO 3rd-place match)
  * QF (#1v#8, #4v#5, #2v#7, #3v#6) Bo3 -> SF Bo3 -> Grand Final Bo5
  * Semifinal losers tie at 3rd-4th; Quarterfinal losers tie at 5th-8th.
"""

from typing import Any, Dict, List, Optional, Tuple

from engine.format.ewc import partition_ewc_teams
from engine.format.playoffs_se import (
    SE_MATCH_IDS,
    init_empty_se_playoffs,
    populate_se_playoffs,
    resolve_se_playoff_match,
    simulate_v2_series,
)
from engine.match import compute_intra_tournament_win_streak
from engine.format.swiss_v2 import (
    compute_swiss_standings,
    init_swiss_stage_state,
    normalize_swiss_teams,
    resolve_swiss_stage_match,
)


def _cid(team: Dict[str, Any]) -> Any:
    return team['id'] if 'id' in team else team.get('club_id')


def _clone_for_swiss(team: Dict[str, Any], stage_seed: int) -> Dict[str, Any]:
    copy = dict(team)
    cid = _cid(copy)
    copy['id'] = cid
    copy['club_id'] = cid
    copy['stage_seed'] = stage_seed
    copy['initial_seed'] = stage_seed
    return copy


def _build_waiting_main_swiss(direct_teams: List[Dict[str, Any]]) -> Dict[str, Any]:
    norm = normalize_swiss_teams(
        [_clone_for_swiss(t, idx) for idx, t in enumerate(direct_teams, start=1)],
        seed_key='stage_seed',
    ) if direct_teams else []
    return {
        'stage_id': 'main_swiss',
        'stage_label': 'Main Swiss (16 Đội · 0-0 Độc lập)',
        'team_count': 16,
        'advance_target': 8,
        'win_target': 3,
        'loss_target': 3,
        'max_rounds': 5,
        'status': 'waiting',
        'current_round': 0,
        'teams': norm,
        'matches': [],
        'standings': compute_swiss_standings(norm, []) if norm else [],
        'advancing_teams': [],
        'eliminated_teams': [],
    }


def _sim_ewc_swiss(
    ta: Dict[str, Any],
    tb: Dict[str, Any],
    override: Optional[Dict[str, Any]],
    prior_a: int,
    prior_b: int,
    streak_a: int = 0,
    streak_b: int = 0,
) -> Dict[str, Any]:
    return simulate_v2_series(
        ta, tb, tour_type='ewc', bo=3,
        is_playoff=False, is_grand_final=False,
        override=override, prior_a=prior_a, prior_b=prior_b,
        streak_a=streak_a, streak_b=streak_b,
    )


def _finalize_ewc_standings(state: Dict[str, Any]) -> None:
    """Compute ranks 1..24 once Grand Final and 3rd-place decider complete."""
    po = state['playoffs']
    matches = po['matches']
    gf = matches['grand_final']
    sf1 = matches['semifinal_1']
    sf2 = matches['semifinal_2']
    tp = matches.get('third_place_match')
    qfs = [matches[f'quarterfinal_{i}'] for i in range(1, 5)]

    champion = gf['winner']
    runner_up = gf['loser']

    # Ranks 3 & 4 resolved by Bo3 3rd-place match (fallback to SF losers sorted by seed if legacy state)
    seed_lookup = {_cid(t): int(t.get('playoff_seed') or 99) for t in po.get('seeds', [])}
    if tp and tp.get('status') == 'completed' and tp.get('winner') and tp.get('loser'):
        third = tp['winner']
        fourth = tp['loser']
        sf_losers = [third, fourth]
    else:
        sf_losers = [m['loser'] for m in (sf1, sf2) if m.get('loser')]
        sf_losers.sort(key=lambda t: (seed_lookup.get(_cid(t), 99), _cid(t)))
        third = sf_losers[0] if len(sf_losers) >= 1 else None
        fourth = sf_losers[1] if len(sf_losers) >= 2 else None

    qf_losers = [m['loser'] for m in qfs if m.get('loser')]
    qf_losers.sort(key=lambda t: (seed_lookup.get(_cid(t), 99), _cid(t)))

    po['status'] = 'completed'
    state['status'] = 'completed'
    state['current_phase'] = 'completed'
    state['current_stage'] = 'completed'
    state['matches_completed'] = True
    state['champion'] = champion
    state['runner_up'] = runner_up
    state['third_place'] = third
    state['fourth_place'] = fourth
    state['semifinalists'] = sf_losers

    ms_std = state['swiss_stages']['main_swiss'].get('standings', [])
    ms_elim = [row for row in ms_std if row.get('eliminated')][:8]
    if len(ms_elim) < 8:
        ms_elim = ms_std[8:16]

    sq_std = state['swiss_stages']['swiss_qualifier'].get('standings', [])
    sq_elim = [row for row in sq_std if row.get('eliminated')][:8]
    if len(sq_elim) < 8:
        sq_elim = sq_std[8:16]

    rows: List[Dict[str, Any]] = []

    def _add(rank: int, team: Optional[Dict[str, Any]], label: str, desc: str, wins: int = 0, losses: int = 0):
        if not team:
            return
        rows.append({
            'rank': rank,
            'club_id': _cid(team),
            'team': team,
            'region': team.get('region_slug') or team.get('region'),
            'stage_label': label,
            'elimination_stage': label,
            'desc': desc,
            'wins': wins,
            'losses': losses,
        })

    _add(1, champion, 'Champion', 'Vô địch Esports World Cup')
    _add(2, runner_up, 'Runner-up', 'Á quân Esports World Cup')
    for idx, t in enumerate(sf_losers, start=3):
        if idx == 3:
            _add(3, t, '3rd Place', 'Hạng 3 (Thắng trận tranh hạng 3)')
        else:
            _add(4, t, '4th Place', 'Hạng 4 (Thua trận tranh hạng 3)')
    for idx, t in enumerate(qf_losers, start=5):
        _add(idx, t, '5th-8th', 'Top 5-8 (Tứ kết)')
    for idx, s in enumerate(ms_elim, start=9):
        _add(idx, s['team'], '9th-16th', f"Bị loại Main Swiss ({s['wins']}-{s['losses']})", s['wins'], s['losses'])
    for idx, s in enumerate(sq_elim, start=17):
        _add(idx, s['team'], '17th-24th', f"Bị loại Swiss Qualifier ({s['wins']}-{s['losses']})", s['wins'], s['losses'])

    state['final_standings'] = rows
    state['standings'] = rows


def _activate_main_swiss(state: Dict[str, Any]) -> None:
    sq = state['swiss_stages']['swiss_qualifier']
    std = sq.get('standings', [])
    advancers = [row['team'] for row in std if row.get('advanced')][:8]
    if len(advancers) < 8:
        advancers = [row['team'] for row in std[:8]]

    directs = state.get('direct_main_swiss', [])
    # Fresh 0-0 pool of 16: 8 Direct Main Swiss + 8 Qualifier Advancers
    combined = (
        [_clone_for_swiss(t, idx) for idx, t in enumerate(directs, start=1)]
        + [_clone_for_swiss(t, idx) for idx, t in enumerate(advancers, start=9)]
    )
    state['swiss_stages']['main_swiss'] = init_swiss_stage_state(
        'main_swiss',
        combined,
        stage_label='Main Swiss (16 Đội · 0-0 Độc lập)',
        seed_key='stage_seed',
    )
    state['status'] = 'main_swiss'
    state['current_phase'] = 'main_swiss'
    state['current_stage'] = 'main_swiss'


def _activate_playoffs(state: Dict[str, Any]) -> None:
    ms = state['swiss_stages']['main_swiss']
    std = ms.get('standings', [])
    advancers = [row['team'] for row in std if row.get('advanced')][:8]
    if len(advancers) < 8:
        advancers = [row['team'] for row in std[:8]]
    populate_se_playoffs(state, advancers)
    state['current_stage'] = 'playoffs'


def _reset_downstream_ewc(state: Dict[str, Any], from_stage: str) -> None:
    if from_stage == 'swiss_qualifier':
        state['swiss_stages']['main_swiss'] = _build_waiting_main_swiss(state.get('direct_main_swiss', []))
        state['playoffs'] = init_empty_se_playoffs()
        state['status'] = 'swiss_qualifier'
        state['current_phase'] = 'swiss_qualifier'
        state['current_stage'] = 'swiss_qualifier'
    elif from_stage == 'main_swiss':
        state['playoffs'] = init_empty_se_playoffs()
        state['status'] = 'main_swiss'
        state['current_phase'] = 'main_swiss'
        state['current_stage'] = 'main_swiss'
    state['matches_completed'] = False
    state['champion'] = None
    state['runner_up'] = None
    state['third_place'] = None
    state['fourth_place'] = None
    state['semifinalists'] = []
    state['final_standings'] = []
    state['standings'] = []


def init_ewc_state(
    teams: List[Dict[str, Any]],
    direct_main_swiss: Optional[List[Dict[str, Any]]] = None,
    qualifier_teams: Optional[List[Dict[str, Any]]] = None,
    tournament_name: str = 'Esports World Cup',
) -> Dict[str, Any]:
    """Initialize a 24-team EWC state starting at Swiss Qualifier (0-0)."""
    if direct_main_swiss is not None and qualifier_teams is not None:
        direct = [dict(t) for t in direct_main_swiss]
        qual = [dict(t) for t in qualifier_teams]
        all_teams = direct + qual
    else:
        all_teams = [dict(t) for t in teams]
        direct, qual = partition_ewc_teams(all_teams)

    if len(direct) != 8 or len(qual) != 16:
        raise ValueError(f"EWC requires 8 direct + 16 qualifier teams, got {len(direct)} + {len(qual)}")

    ids = [_cid(t) for t in direct + qual]
    if len(set(ids)) != 24:
        raise ValueError("Duplicate club_id detected across 24 EWC teams")

    qual_cloned = [_clone_for_swiss(t, idx) for idx, t in enumerate(qual, start=1)]
    direct_cloned = [_clone_for_swiss(t, idx) for idx, t in enumerate(direct, start=1)]

    sq_state = init_swiss_stage_state(
        'swiss_qualifier',
        qual_cloned,
        stage_label='Swiss Qualifier (16 Đội · 8 Regional + 8 At-large)',
        seed_key='stage_seed',
    )
    ms_state = _build_waiting_main_swiss(direct_cloned)

    return {
        'format_version': 2,
        'tournament_name': tournament_name,
        'status': 'swiss_qualifier',
        'current_phase': 'swiss_qualifier',
        'current_stage': 'swiss_qualifier',
        'matches_completed': False,
        'teams': all_teams,
        'direct_main_swiss': direct_cloned,
        'waiting_main_swiss': direct_cloned,
        'qualifier_teams': sq_state['teams'],
        'swiss_stages': {
            'swiss_qualifier': sq_state,
            'main_swiss': ms_state,
        },
        'playoffs': init_empty_se_playoffs(),
        'champion': None,
        'runner_up': None,
        'third_place': None,
        'fourth_place': None,
        'semifinalists': [],
        'final_standings': [],
        'standings': [],
    }


def get_ewc_all_matches(state: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Return a flat ordered list of all matches across Qualifier, Main Swiss, and Playoffs."""
    out: List[Dict[str, Any]] = []
    for s_key in ('swiss_qualifier', 'main_swiss'):
        sw = state.get('swiss_stages', {}).get(s_key, {})
        out.extend(sw.get('matches', []))
    po = state.get('playoffs', {}).get('matches', {})
    for m_id in SE_MATCH_IDS:
        m = po.get(m_id)
        if m:
            out.append(m)
    return out


def resolve_ewc_match(
    state: Dict[str, Any],
    match_id: str,
    winner_id: Optional[int] = None,
    maps: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Resolve (or manually edit) any EWC Swiss or Playoff match by ID."""
    stage_order = {'swiss_qualifier': 1, 'main_swiss': 2, 'playoffs': 3, 'completed': 4}
    for s_key in ('swiss_qualifier', 'main_swiss'):
        sw = state['swiss_stages'].get(s_key)
        if not sw:
            continue
        if any(m.get('id') == match_id or m.get('round_name') == match_id for m in sw.get('matches', [])):
            if stage_order.get(state.get('status', 'swiss_qualifier'), 1) > stage_order[s_key]:
                _reset_downstream_ewc(state, s_key)

            def _sw_sim(ta, tb, override, prior_a, prior_b):
                completed_before = [m for m in get_ewc_all_matches(state) if m.get('status') == 'completed' and m.get('id') != match_id]
                return _sim_ewc_swiss(
                    ta, tb, override, prior_a, prior_b,
                    streak_a=compute_intra_tournament_win_streak(completed_before, _cid(ta)),
                    streak_b=compute_intra_tournament_win_streak(completed_before, _cid(tb)),
                )

            resolved = resolve_swiss_stage_match(
                sw, match_id, _sw_sim, winner_id=winner_id, maps=maps,
            )
            if sw.get('status') == 'completed':
                if s_key == 'swiss_qualifier':
                    _activate_main_swiss(state)
                elif s_key == 'main_swiss':
                    _activate_playoffs(state)
            return resolved

    po_matches = state.get('playoffs', {}).get('matches', {})
    if match_id in po_matches:
        return resolve_se_playoff_match(
            state, match_id, tour_type='ewc',
            winner_id=winner_id, maps=maps,
            on_complete_fn=_finalize_ewc_standings,
        )

    raise ValueError(f"Match {match_id} not found in EWC")


def sim_ewc_round(state: Dict[str, Any]) -> int:
    """Simulate the currently active Swiss round OR current Playoff wave. Returns match count simulated."""
    status = state.get('status')
    if status == 'completed':
        return 0

    if status in ('swiss_qualifier', 'main_swiss'):
        sw = state['swiss_stages'][status]
        cur_round = int(sw.get('current_round') or 1)
        pending = [
            m for m in sw.get('matches', [])
            if int(m.get('round') or 0) == cur_round and m.get('status') == 'pending'
        ]
        count = 0
        for m in pending:
            resolve_ewc_match(state, m['id'])
            count += 1
        if count == 0 and sw.get('status') == 'completed':
            if status == 'swiss_qualifier':
                _activate_main_swiss(state)
            else:
                _activate_playoffs(state)
        return count

    if status == 'playoffs':
        po_matches = state['playoffs']['matches']
        ready = [
            m for m_id in SE_MATCH_IDS
            for m in [po_matches.get(m_id)]
            if m and m.get('status') == 'pending' and m.get('team_a') and m.get('team_b')
        ]
        count = 0
        for m in ready:
            resolve_ewc_match(state, m['id'])
            count += 1
        return count

    return 0


def sim_ewc_remaining(state: Dict[str, Any]) -> int:
    """Simulate all remaining rounds until the EWC Grand Final finishes."""
    total = 0
    loops = 0
    while state.get('status') != 'completed' and loops < 40:
        loops += 1
        cnt = sim_ewc_round(state)
        total += cnt
        if cnt == 0:
            break
    return total


def simulate_ewc_tournament(
    teams: List[Dict[str, Any]],
    direct_main_swiss: Optional[List[Dict[str, Any]]] = None,
    qualifier_teams: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """One-shot full simulation helper returning completed 24-team EWC state."""
    state = init_ewc_state(teams, direct_main_swiss=direct_main_swiss, qualifier_teams=qualifier_teams)
    sim_ewc_remaining(state)
    return state
