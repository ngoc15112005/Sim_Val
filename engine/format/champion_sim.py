"""engine/format/champion_sim.py — VALORANT Champions (32-team V2) Simulation & Interactive Engine.

Specs (VCT International Tournament Logic v1.1 Section 5 + User Choices):
- 32 World Elite Teams across 3 independent 16-team Bo3 Swiss stages (3W/3L, max 5 rounds):
  * Swiss Stage 1 (16 teams): 4 Regional Elo Next-Best + 12 Global Elo At-large -> 8 advance, 8 out (25th-32nd)
  * Swiss Stage 2 (16 teams): 8 Stage 1 advancers + 8 Regional Stage 2 Direct -> 8 advance, 8 out (17th-24th)
  * Swiss Stage 3 (16 teams): 8 Stage 2 advancers + 8 Global Elo Top 2 Direct -> 8 advance, 8 out (9th-16th)
- Every stage resets records cleanly to 0-0 for all participants.
- Playoffs (8 teams Single Elimination, QF/SF Bo3, GF Bo5, NO 3rd-place match):
  * 1st: World Champion (+10 Story Rating)
  * 2nd: Runner-up (+6 Story Rating)
  * 3rd-4th: Tied Semifinalists (+4 Story Rating each)
  * 5th-8th: Tied Quarterfinalists
"""

from typing import Any, Dict, List, Optional

from engine.format.champion import partition_champion_teams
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


def _build_waiting_swiss(stage_id: str, stage_label: str, direct_teams: List[Dict[str, Any]]) -> Dict[str, Any]:
    norm = normalize_swiss_teams(
        [_clone_for_swiss(t, idx) for idx, t in enumerate(direct_teams, start=1)],
        seed_key='stage_seed',
    ) if direct_teams else []
    return {
        'stage_id': stage_id,
        'stage_label': stage_label,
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


def _sim_champion_swiss(
    ta: Dict[str, Any],
    tb: Dict[str, Any],
    override: Optional[Dict[str, Any]],
    prior_a: int,
    prior_b: int,
    streak_a: int = 0,
    streak_b: int = 0,
) -> Dict[str, Any]:
    return simulate_v2_series(
        ta, tb, tour_type='champion', bo=3,
        is_playoff=False, is_grand_final=False,
        override=override, prior_a=prior_a, prior_b=prior_b,
        streak_a=streak_a, streak_b=streak_b,
    )


def _finalize_champion_standings(state: Dict[str, Any]) -> None:
    """Compute ranks 1..32 once Grand Final and 3rd-place decider finish."""
    po = state['playoffs']
    matches = po['matches']
    gf = matches['grand_final']
    sf1 = matches['semifinal_1']
    sf2 = matches['semifinal_2']
    tp = matches.get('third_place_match')
    qfs = [matches[f'quarterfinal_{i}'] for i in range(1, 5)]

    champion = gf['winner']
    runner_up = gf['loser']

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

    def _elim_rows(stage_key: str) -> List[Dict[str, Any]]:
        std = state['swiss_stages'][stage_key].get('standings', [])
        el = [row for row in std if row.get('eliminated')][:8]
        return el if len(el) >= 8 else std[8:16]

    s3_elim = _elim_rows('swiss_3')
    s2_elim = _elim_rows('swiss_2')
    s1_elim = _elim_rows('swiss_1')

    rows: List[Dict[str, Any]] = []

    def _add(rank: int, team: Optional[Dict[str, Any]], label: str, desc: str, wins: int = 0, losses: int = 0):
        if not team:
            return
        rows.append({
            'rank': rank,
            'club_id': _cid(team),
            'team': team,
            'region': team.get('region_slug') or team.get('region'),
            'title': team.get('slot_type') or team.get('title') or label,
            'stage_label': label,
            'elimination_stage': label,
            'desc': desc,
            'wins': wins,
            'losses': losses,
        })

    _add(1, champion, 'World Champion', 'Nhà Vô Địch Thế Giới VALORANT Champions')
    _add(2, runner_up, 'Runner-up', 'Á quân Thế Giới')
    for idx, t in enumerate(sf_losers, start=3):
        if idx == 3:
            _add(3, t, '3rd Place', 'Hạng 3 (Thắng trận tranh hạng 3)')
        else:
            _add(4, t, '4th Place', 'Hạng 4 (Thua trận tranh hạng 3)')
    for idx, t in enumerate(qf_losers, start=5):
        _add(idx, t, '5th-8th', 'Top 5-8 (Tứ kết)')
    for idx, s in enumerate(s3_elim, start=9):
        _add(idx, s['team'], '9th-16th', f"Bị loại Stage 3 Swiss ({s['wins']}-{s['losses']})", s['wins'], s['losses'])
    for idx, s in enumerate(s2_elim, start=17):
        _add(idx, s['team'], '17th-24th', f"Bị loại Stage 2 Swiss ({s['wins']}-{s['losses']})", s['wins'], s['losses'])
    for idx, s in enumerate(s1_elim, start=25):
        _add(idx, s['team'], '25th-32nd', f"Bị loại Stage 1 Swiss ({s['wins']}-{s['losses']})", s['wins'], s['losses'])

    state['final_standings'] = rows
    state['standings'] = rows


def _transition_after_swiss(state: Dict[str, Any], stage_key: str) -> None:
    sw = state['swiss_stages'][stage_key]
    std = sw.get('standings', [])
    advancers = [row['team'] for row in std if row.get('advanced')][:8]
    if len(advancers) < 8:
        advancers = [row['team'] for row in std[:8]]

    if stage_key == 'swiss_1':
        direct2 = state.get('waiting_stage2', [])
        combined = (
            [_clone_for_swiss(t, idx) for idx, t in enumerate(direct2, start=1)]
            + [_clone_for_swiss(t, idx) for idx, t in enumerate(advancers, start=9)]
        )
        state['swiss_stages']['swiss_2'] = init_swiss_stage_state(
            'swiss_2',
            combined,
            stage_label='Stage 2 Swiss (8 Direct + 8 Stage 1 · 0-0 Độc lập)',
            seed_key='stage_seed',
        )
        state['status'] = 'swiss_2'
        state['current_phase'] = 'swiss_2'
        state['current_stage'] = 'swiss_2'
    elif stage_key == 'swiss_2':
        direct3 = state.get('waiting_stage3', [])
        combined = (
            [_clone_for_swiss(t, idx) for idx, t in enumerate(direct3, start=1)]
            + [_clone_for_swiss(t, idx) for idx, t in enumerate(advancers, start=9)]
        )
        state['swiss_stages']['swiss_3'] = init_swiss_stage_state(
            'swiss_3',
            combined,
            stage_label='Stage 3 Swiss (8 Global Elo + 8 Stage 2 · 0-0 Độc lập)',
            seed_key='stage_seed',
        )
        state['status'] = 'swiss_3'
        state['current_phase'] = 'swiss_3'
        state['current_stage'] = 'swiss_3'
    elif stage_key == 'swiss_3':
        populate_se_playoffs(state, advancers)
        state['current_stage'] = 'playoffs'


def _reset_downstream_champion(state: Dict[str, Any], from_stage: str) -> None:
    if from_stage == 'swiss_1':
        state['swiss_stages']['swiss_2'] = _build_waiting_swiss(
            'swiss_2', 'Stage 2 Swiss (8 Direct + 8 Stage 1 · 0-0 Độc lập)', state.get('waiting_stage2', [])
        )
        state['swiss_stages']['swiss_3'] = _build_waiting_swiss(
            'swiss_3', 'Stage 3 Swiss (8 Global Elo + 8 Stage 2 · 0-0 Độc lập)', state.get('waiting_stage3', [])
        )
        state['playoffs'] = init_empty_se_playoffs()
        state['status'] = 'swiss_1'
        state['current_phase'] = 'swiss_1'
        state['current_stage'] = 'swiss_1'
    elif from_stage == 'swiss_2':
        state['swiss_stages']['swiss_3'] = _build_waiting_swiss(
            'swiss_3', 'Stage 3 Swiss (8 Global Elo + 8 Stage 2 · 0-0 Độc lập)', state.get('waiting_stage3', [])
        )
        state['playoffs'] = init_empty_se_playoffs()
        state['status'] = 'swiss_2'
        state['current_phase'] = 'swiss_2'
        state['current_stage'] = 'swiss_2'
    elif from_stage == 'swiss_3':
        state['playoffs'] = init_empty_se_playoffs()
        state['status'] = 'swiss_3'
        state['current_phase'] = 'swiss_3'
        state['current_stage'] = 'swiss_3'

    state['matches_completed'] = False
    state['champion'] = None
    state['runner_up'] = None
    state['third_place'] = None
    state['fourth_place'] = None
    state['semifinalists'] = []
    state['final_standings'] = []
    state['standings'] = []


def init_champion_state(
    teams: List[Dict[str, Any]],
    stage1_teams: Optional[List[Dict[str, Any]]] = None,
    stage2_direct: Optional[List[Dict[str, Any]]] = None,
    stage3_direct: Optional[List[Dict[str, Any]]] = None,
    tournament_name: str = 'VALORANT Champions',
) -> Dict[str, Any]:
    """Initialize 32-team Champions state starting at Stage 1 Swiss (0-0)."""
    if stage1_teams is not None and stage2_direct is not None and stage3_direct is not None:
        s1 = [dict(t) for t in stage1_teams]
        s2 = [dict(t) for t in stage2_direct]
        s3 = [dict(t) for t in stage3_direct]
        all_teams = s3 + s2 + s1
    else:
        all_teams = [dict(t) for t in teams]
        s1, s2, s3 = partition_champion_teams(all_teams)

    if len(s1) != 16 or len(s2) != 8 or len(s3) != 8:
        raise ValueError(f"Champions requires 16 Stage1 + 8 Stage2 + 8 Stage3 teams, got {len(s1)}+{len(s2)}+{len(s3)}")

    ids = [_cid(t) for t in s1 + s2 + s3]
    if len(set(ids)) != 32:
        raise ValueError("Duplicate club_id detected across 32 Champions teams")

    s1_cloned = [_clone_for_swiss(t, idx) for idx, t in enumerate(s1, start=1)]
    s2_cloned = [_clone_for_swiss(t, idx) for idx, t in enumerate(s2, start=1)]
    s3_cloned = [_clone_for_swiss(t, idx) for idx, t in enumerate(s3, start=1)]

    sw1 = init_swiss_stage_state(
        'swiss_1',
        s1_cloned,
        stage_label='Stage 1 Swiss (4 Regional Elo + 12 Global At-large)',
        seed_key='stage_seed',
    )
    sw2 = _build_waiting_swiss('swiss_2', 'Stage 2 Swiss (8 Direct + 8 Stage 1 · 0-0 Độc lập)', s2_cloned)
    sw3 = _build_waiting_swiss('swiss_3', 'Stage 3 Swiss (8 Global Elo + 8 Stage 2 · 0-0 Độc lập)', s3_cloned)

    return {
        'format_version': 2,
        'tournament_name': tournament_name,
        'status': 'swiss_1',
        'current_phase': 'swiss_1',
        'current_stage': 'swiss_1',
        'matches_completed': False,
        'teams': all_teams,
        'stage1_teams': sw1['teams'],
        'waiting_stage2': s2_cloned,
        'waiting_stage3': s3_cloned,
        'swiss_stages': {
            'swiss_1': sw1,
            'swiss_2': sw2,
            'swiss_3': sw3,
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


def get_champion_all_matches(state: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Return flat ordered list of all matches across Stage 1, Stage 2, Stage 3, and Playoffs."""
    out: List[Dict[str, Any]] = []
    for s_key in ('swiss_1', 'swiss_2', 'swiss_3'):
        sw = state.get('swiss_stages', {}).get(s_key, {})
        out.extend(sw.get('matches', []))
    po = state.get('playoffs', {}).get('matches', {})
    for m_id in SE_MATCH_IDS:
        m = po.get(m_id)
        if m:
            out.append(m)
    return out


def resolve_champion_match(
    state: Dict[str, Any],
    match_id: str,
    winner_id: Optional[int] = None,
    maps: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Resolve (or manually edit) any Champions Swiss or Playoff match by ID."""
    stage_order = {'swiss_1': 1, 'swiss_2': 2, 'swiss_3': 3, 'playoffs': 4, 'completed': 5}
    for s_key in ('swiss_1', 'swiss_2', 'swiss_3'):
        sw = state['swiss_stages'].get(s_key)
        if not sw:
            continue
        if any(m.get('id') == match_id or m.get('round_name') == match_id for m in sw.get('matches', [])):
            if stage_order.get(state.get('status', 'swiss_1'), 1) > stage_order[s_key]:
                _reset_downstream_champion(state, s_key)

            def _sw_sim(ta, tb, override, prior_a, prior_b):
                completed_before = [m for m in get_champion_all_matches(state) if m.get('status') == 'completed' and m.get('id') != match_id]
                return _sim_champion_swiss(
                    ta, tb, override, prior_a, prior_b,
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
        return resolve_se_playoff_match(
            state, match_id, tour_type='champion',
            winner_id=winner_id, maps=maps,
            on_complete_fn=_finalize_champion_standings,
        )

    raise ValueError(f"Match {match_id} not found in Champions")


def sim_champion_round(state: Dict[str, Any]) -> int:
    """Simulate the currently active Swiss round OR current Playoff wave. Returns match count."""
    status = state.get('status')
    if status == 'completed':
        return 0

    if status in ('swiss_1', 'swiss_2', 'swiss_3'):
        sw = state['swiss_stages'][status]
        cur_round = int(sw.get('current_round') or 1)
        pending = [
            m for m in sw.get('matches', [])
            if int(m.get('round') or 0) == cur_round and m.get('status') == 'pending'
        ]
        count = 0
        for m in pending:
            resolve_champion_match(state, m['id'])
            count += 1
        if count == 0 and sw.get('status') == 'completed':
            _transition_after_swiss(state, status)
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
            resolve_champion_match(state, m['id'])
            count += 1
        return count

    return 0


def sim_champion_remaining(state: Dict[str, Any]) -> int:
    """Simulate all remaining rounds until Champions Grand Final completes."""
    total = 0
    loops = 0
    while state.get('status') != 'completed' and loops < 60:
        loops += 1
        cnt = sim_champion_round(state)
        total += cnt
        if cnt == 0:
            break
    return total


def simulate_champion_tournament(
    teams: List[Dict[str, Any]],
    stage1_teams: Optional[List[Dict[str, Any]]] = None,
    stage2_direct: Optional[List[Dict[str, Any]]] = None,
    stage3_direct: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """One-shot full simulation helper returning completed 32-team Champions state."""
    state = init_champion_state(
        teams, stage1_teams=stage1_teams, stage2_direct=stage2_direct, stage3_direct=stage3_direct
    )
    sim_champion_remaining(state)
    return state
