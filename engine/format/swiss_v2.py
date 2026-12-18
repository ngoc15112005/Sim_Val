"""engine/format/swiss_v2.py — Unified Bo3 Swiss Engine (8-team & 16-team).

Implements Section 2 of VCT_International_Tournament_Logic_v1.1:
- All matches are Bo3, no draws, no byes.
- 8-team Swiss: 2 wins to Advance, 2 losses to Eliminate, max 3 rounds (10 matches total).
- 16-team Swiss: 3 wins to Advance, 3 losses to Eliminate, max 5 rounds (33 matches total).
- Independent per-stage records (all teams start 0-0).
- Global/grouped backtracking pairing with strict rematch avoidance,
  record-preserving matching (handling odd record pools cleanly if configured),
  soft cross-region avoidance, and deterministic tie-safe ordering.
- Tie-break order:
  1. W-L record
  2. Buchholz (sum of opponents' wins in this stage)
  3. Map differential (maps won - maps lost)
  4. Head-to-head match score in this stage (for tied subsets)
  5. Initial stage seed (ascending)
"""

from typing import Any, Callable, Dict, List, Optional, Tuple


SWISS_WIN_TARGET = 3
SWISS_LOSS_TARGET = 3
SWISS_MAX_ROUNDS = 5
SWISS_8_WIN_TARGET = 2
SWISS_8_LOSS_TARGET = 2
SWISS_8_MAX_ROUNDS = 3


def get_swiss_rules(team_count: int) -> Tuple[int, int, int]:
    """Return (win_target, loss_target, max_rounds) for 8-team (2W/2L) vs 16-team (3W/3L) Swiss."""
    if int(team_count or 0) <= 8:
        return SWISS_8_WIN_TARGET, SWISS_8_LOSS_TARGET, SWISS_8_MAX_ROUNDS
    return SWISS_WIN_TARGET, SWISS_LOSS_TARGET, SWISS_MAX_ROUNDS


def _team_id(team: Dict[str, Any]) -> Any:
    tid = team.get('id')
    if tid is None:
        tid = team.get('club_id')
    return tid


def _team_region(team: Dict[str, Any]) -> str:
    return str(team.get('region_slug') or team.get('region') or '').strip().lower()


def normalize_swiss_teams(
    teams: List[Dict[str, Any]],
    seed_key: str = 'stage_seed',
) -> List[Dict[str, Any]]:
    """Normalize a list of 8 or 16 teams with unique IDs and 1-based initial_seed."""
    if len(teams) not in (8, 16):
        raise ValueError(f"Swiss Stage requires exactly 8 or 16 teams, got {len(teams)}")

    normalized: List[Dict[str, Any]] = []
    seen_ids = set()
    for idx, t in enumerate(teams, start=1):
        nt = dict(t)
        tid = _team_id(nt)
        if tid is None:
            raise ValueError(f"Team at index {idx - 1} is missing 'id'/'club_id'")
        if tid in seen_ids:
            raise ValueError(f"Duplicate team id {tid} in Swiss Stage")
        seen_ids.add(tid)
        nt['id'] = tid
        nt['club_id'] = tid
        reg = _team_region(nt)
        if reg:
            nt['region'] = reg
            nt['region_slug'] = reg
        raw_seed = nt.get(seed_key)
        if raw_seed is None:
            raw_seed = nt.get('initial_seed')
        nt['initial_seed'] = int(raw_seed) if raw_seed is not None else idx
        normalized.append(nt)

    # Sort deterministically by (initial_seed, id) and assign dense 1..N seeds
    normalized.sort(key=lambda x: (x['initial_seed'], x['id']))
    for dense_idx, nt in enumerate(normalized, start=1):
        nt['initial_seed'] = dense_idx
        nt['stage_seed'] = dense_idx
    return normalized


def compute_swiss_records(
    teams: List[Dict[str, Any]],
    completed_matches: List[Dict[str, Any]],
) -> Dict[Any, Dict[str, Any]]:
    """Compute per-team W-L, map stats, opponents, and H2H wins from completed matches."""
    records: Dict[Any, Dict[str, Any]] = {}
    for t in teams:
        tid = _team_id(t)
        records[tid] = {
            'wins': 0,
            'losses': 0,
            'maps_won': 0,
            'maps_lost': 0,
            'opponents': [],
            'h2h_wins': {},
        }

    for m in completed_matches:
        if m.get('status') not in (None, 'completed'):
            continue
        a_id = m.get('team_a_id')
        b_id = m.get('team_b_id')
        w_id = m.get('winner_id')
        if a_id is None or b_id is None or w_id is None:
            continue
        if a_id not in records or b_id not in records:
            continue

        records[a_id]['opponents'].append(b_id)
        records[b_id]['opponents'].append(a_id)

        sa = int(m.get('team_a_score') or 0)
        sb = int(m.get('team_b_score') or 0)
        records[a_id]['maps_won'] += sa
        records[a_id]['maps_lost'] += sb
        records[b_id]['maps_won'] += sb
        records[b_id]['maps_lost'] += sa

        if w_id == a_id:
            records[a_id]['wins'] += 1
            records[b_id]['losses'] += 1
            records[a_id]['h2h_wins'][b_id] = records[a_id]['h2h_wins'].get(b_id, 0) + 1
        elif w_id == b_id:
            records[b_id]['wins'] += 1
            records[a_id]['losses'] += 1
            records[b_id]['h2h_wins'][a_id] = records[b_id]['h2h_wins'].get(a_id, 0) + 1

    return records


def compute_swiss_standings(
    teams: List[Dict[str, Any]],
    completed_matches: List[Dict[str, Any]],
    win_target: Optional[int] = None,
    loss_target: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Compute Swiss standings with Section 2.3 tie-breaks:
    1. Record (wins desc, losses asc)
    2. Buchholz (sum of opponents' wins) desc
    3. Map differential desc
    4. Head-to-head result among tied teams
    5. Initial stage seed asc
    """
    default_w, default_l, _ = get_swiss_rules(len(teams))
    eff_w = int(win_target) if win_target is not None else default_w
    eff_l = int(loss_target) if loss_target is not None else default_l
    records = compute_swiss_records(teams, completed_matches)
    entries: List[Dict[str, Any]] = []

    for idx, t in enumerate(teams, start=1):
        tid = _team_id(t)
        rec = records[tid]
        buchholz = sum(records[opp]['wins'] for opp in rec['opponents'] if opp in records)
        map_diff = rec['maps_won'] - rec['maps_lost']
        init_seed = int(t.get('initial_seed') or t.get('stage_seed') or idx)
        entries.append({
            'team': t,
            'club_id': tid,
            'wins': rec['wins'],
            'losses': rec['losses'],
            'buchholz': buchholz,
            'maps_won': rec['maps_won'],
            'maps_lost': rec['maps_lost'],
            'map_diff': map_diff,
            'initial_seed': init_seed,
            'advanced': rec['wins'] >= eff_w,
            'eliminated': rec['losses'] >= eff_l,
            'opponents': list(rec['opponents']),
            '_h2h': rec['h2h_wins'],
        })

    # Primary sort before H2H cluster resolution
    entries.sort(key=lambda s: (
        -s['wins'],
        s['losses'],
        -s['buchholz'],
        -s['map_diff'],
        s['initial_seed'],
    ))

    # Break ties on (wins, losses, buchholz, map_diff) using mini-table H2H wins
    resolved: List[Dict[str, Any]] = []
    i = 0
    while i < len(entries):
        j = i + 1
        key_i = (entries[i]['wins'], entries[i]['losses'], entries[i]['buchholz'], entries[i]['map_diff'])
        while j < len(entries):
            key_j = (entries[j]['wins'], entries[j]['losses'], entries[j]['buchholz'], entries[j]['map_diff'])
            if key_j != key_i:
                break
            j += 1
        cluster = entries[i:j]
        if len(cluster) > 1:
            cluster_ids = {c['club_id'] for c in cluster}
            cluster.sort(key=lambda s: (
                -sum(cnt for opp, cnt in s['_h2h'].items() if opp in cluster_ids),
                s['initial_seed'],
            ))
        resolved.extend(cluster)
        i = j

    for rank_idx, item in enumerate(resolved, start=1):
        item.pop('_h2h', None)
        item['rank'] = rank_idx

    return resolved


def _solve_optimal_matching(
    pool: List[Dict[str, Any]],
    cost_fn: Callable[[Dict[str, Any], Dict[str, Any]], Tuple[int, ...]],
) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
    """Deterministically find minimum-cost perfect matching on an even-sized pool."""
    n = len(pool)
    if n == 0:
        return []
    if n % 2 != 0:
        raise ValueError(f"Swiss matching pool must have even length, got {n}")

    best_cost: Optional[Tuple[int, ...]] = None
    best_pairs: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []

    used = [False] * n
    current_pairs: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []

    def _add_cost(a: Tuple[int, ...], b: Tuple[int, ...]) -> Tuple[int, ...]:
        return tuple(x + y for x, y in zip(a, b))

    zero_cost = (0,) * len(cost_fn(pool[0], pool[1]))

    def _backtrack(first_idx: int, acc_cost: Tuple[int, ...]):
        nonlocal best_cost, best_pairs
        while first_idx < n and used[first_idx]:
            first_idx += 1
        if first_idx >= n:
            if best_cost is None or acc_cost < best_cost:
                best_cost = acc_cost
                best_pairs = list(current_pairs)
            return

        if best_cost is not None and acc_cost >= best_cost:
            return

        used[first_idx] = True
        a = pool[first_idx]

        # Try candidates in ascending pair cost order for quick pruning
        candidates: List[Tuple[Tuple[int, ...], int]] = []
        for j in range(first_idx + 1, n):
            if not used[j]:
                c = cost_fn(a, pool[j])
                candidates.append((c, j))
        candidates.sort(key=lambda x: (x[0], x[1]))

        for pair_cost, j in candidates:
            new_cost = _add_cost(acc_cost, pair_cost)
            if best_cost is not None and new_cost >= best_cost:
                continue
            used[j] = True
            current_pairs.append((a, pool[j]))
            _backtrack(first_idx + 1, new_cost)
            current_pairs.pop()
            used[j] = False

        used[first_idx] = False

    _backtrack(0, zero_cost)
    return best_pairs


def generate_swiss_round_pairings(
    teams: List[Dict[str, Any]],
    current_round: int,
    completed_matches: List[Dict[str, Any]],
    win_target: Optional[int] = None,
    loss_target: Optional[int] = None,
    max_rounds: Optional[int] = None,
) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
    """Generate deterministic Bo3 Swiss pairings for rounds 1..max_rounds.

    - Round 1 (0-0): Seeded half-vs-half (#1 vs #N, #2 vs #N-1 or #1 vs #N/2+1)
      with cross-region preference.
    - Rounds 2..max_rounds: Pair active teams (wins < win_target and losses < loss_target) prioritizing:
      1. Zero rematches in this Swiss stage
      2. Minimal win-record gap (handling odd groups cleanly if any)
      3. Avoiding same-region matchups early
      4. Closest initial seeds within the same record bracket
    """
    default_w, default_l, default_max_r = get_swiss_rules(len(teams))
    eff_w = int(win_target) if win_target is not None else default_w
    eff_l = int(loss_target) if loss_target is not None else default_l
    eff_max_r = int(max_rounds) if max_rounds is not None else default_max_r

    if current_round < 1 or current_round > eff_max_r:
        return []

    records = compute_swiss_records(teams, completed_matches)
    active = [
        t for t in teams
        if records[_team_id(t)]['wins'] < eff_w
        and records[_team_id(t)]['losses'] < eff_l
    ]
    if not active:
        return []
    if len(active) % 2 != 0:
        raise ValueError(f"Active Swiss team count must be even (no byes allowed), got {len(active)}")

    if current_round == 1:
        ordered = sorted(active, key=lambda t: (t.get('initial_seed') or 999, _team_id(t)))
        n = len(ordered)
        half = n // 2

        def _r1_cost(a: Dict[str, Any], b: Dict[str, Any]) -> Tuple[int, int, int]:
            sa = int(a.get('initial_seed') or 999)
            sb = int(b.get('initial_seed') or 999)
            # Prefer one team from top half (<= half) and one from bottom half (> half)
            same_half = 1 if ((sa <= half) == (sb <= half)) else 0
            same_reg = 1 if (_team_region(a) and _team_region(a) == _team_region(b)) else 0
            # Fold pairing preference: #1 vs #N, #2 vs #N-1, ...
            fold_err = abs((sa + sb) - (n + 1))
            return (same_half, same_reg, fold_err)

        pairs = _solve_optimal_matching(ordered, _r1_cost)
        pairs.sort(key=lambda p: min(p[0].get('initial_seed', 999), p[1].get('initial_seed', 999)))
        return pairs

    past_opps = {tid: set(rec['opponents']) for tid, rec in records.items()}

    def _round_cost(a: Dict[str, Any], b: Dict[str, Any]) -> Tuple[int, int, int, int]:
        tid_a, tid_b = _team_id(a), _team_id(b)
        wa, la = records[tid_a]['wins'], records[tid_a]['losses']
        wb, lb = records[tid_b]['wins'], records[tid_b]['losses']

        is_rematch = 1 if tid_b in past_opps.get(tid_a, set()) else 0
        record_diff = abs(wa - wb) + abs(la - lb)
        same_reg = 1 if (_team_region(a) and _team_region(a) == _team_region(b)) else 0
        seed_diff = abs(int(a.get('initial_seed') or 999) - int(b.get('initial_seed') or 999))
        return (is_rematch, record_diff, same_reg, seed_diff)

    # Fast path: if every record bracket has an even number of teams, check if
    # solving each bracket independently yields a 0-rematch solution.
    by_rec: Dict[Tuple[int, int], List[Dict[str, Any]]] = {}
    for t in active:
        rec = records[_team_id(t)]
        by_rec.setdefault((rec['wins'], rec['losses']), []).append(t)

    all_even = all(len(grp) % 2 == 0 for grp in by_rec.values())
    if all_even:
        per_group_pairs: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
        rematch_found = False
        for rec_key in sorted(by_rec.keys(), key=lambda k: (-k[0], k[1])):
            grp = sorted(by_rec[rec_key], key=lambda t: (t.get('initial_seed') or 999, _team_id(t)))
            grp_pairs = _solve_optimal_matching(grp, _round_cost)
            for a, b in grp_pairs:
                if _team_id(b) in past_opps.get(_team_id(a), set()):
                    rematch_found = True
            per_group_pairs.extend(grp_pairs)
        if not rematch_found:
            return per_group_pairs

    # Combined global backtracking (handles odd brackets like 3x 2-1 & 3x 1-2
    # in 8-team Swiss Round 4, and resolves intra-bracket rematch deadlocks)
    ordered_active = sorted(
        active,
        key=lambda t: (
            -records[_team_id(t)]['wins'],
            records[_team_id(t)]['losses'],
            t.get('initial_seed') or 999,
            _team_id(t),
        ),
    )
    if len(ordered_active) <= 10:
        pairs = _solve_optimal_matching(ordered_active, _round_cost)
        pairs.sort(key=lambda p: (
            -max(records[_team_id(p[0])]['wins'], records[_team_id(p[1])]['wins']),
            min(p[0].get('initial_seed', 999), p[1].get('initial_seed', 999)),
        ))
        return pairs

    # Fallback for >10 active teams when an even group had an unavoidable intra-group rematch:
    # pair brackets greedily from top record downward, pulling down at most 1 team if needed.
    return _pair_large_active_pool(by_rec, records, _round_cost)


def _pair_large_active_pool(
    by_rec: Dict[Tuple[int, int], List[Dict[str, Any]]],
    records: Dict[Any, Dict[str, Any]],
    cost_fn: Callable[[Dict[str, Any], Dict[str, Any]], Tuple[int, ...]],
) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
    """Pair active brackets >10 teams by descending record, pulling down leftover odd teams."""
    sorted_keys = sorted(by_rec.keys(), key=lambda k: (-k[0], k[1]))
    carry: Optional[Dict[str, Any]] = None
    pairs: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []

    for idx, rec_key in enumerate(sorted_keys):
        grp = sorted(by_rec[rec_key], key=lambda t: (t.get('initial_seed') or 999, _team_id(t)))
        if carry is not None:
            grp = [carry] + grp
            carry = None

        if len(grp) % 2 == 1 and idx + 1 < len(sorted_keys):
            # Try leaving each candidate for next bracket to avoid rematches
            best_sub_pairs: Optional[List[Tuple[Dict[str, Any], Dict[str, Any]]]] = None
            best_sub_cost: Optional[Tuple[int, ...]] = None
            best_carry: Optional[Dict[str, Any]] = None
            for drop_idx in range(len(grp) - 1, -1, -1):
                cand_carry = grp[drop_idx]
                sub = [t for k, t in enumerate(grp) if k != drop_idx]
                sub_pairs = _solve_optimal_matching(sub, cost_fn)
                sub_cost = tuple(
                    sum(cost_fn(a, b)[c_i] for a, b in sub_pairs)
                    for c_i in range(4)
                )
                if best_sub_cost is None or sub_cost < best_sub_cost:
                    best_sub_cost = sub_cost
                    best_sub_pairs = sub_pairs
                    best_carry = cand_carry
            pairs.extend(best_sub_pairs or [])
            carry = best_carry
        else:
            pairs.extend(_solve_optimal_matching(grp, cost_fn))

    return pairs


def _build_swiss_match_dict(
    stage_id: str,
    round_num: int,
    match_idx: int,
    team_a: Dict[str, Any],
    team_b: Dict[str, Any],
    records: Dict[Any, Dict[str, Any]],
) -> Dict[str, Any]:
    tid_a = _team_id(team_a)
    tid_b = _team_id(team_b)
    wa, la = records[tid_a]['wins'], records[tid_a]['losses']
    wb, lb = records[tid_b]['wins'], records[tid_b]['losses']
    r_name = f'{stage_id}_r{round_num}_m{match_idx}'
    bracket_tag = f'{wa}-{la}' if (wa, la) == (wb, lb) else f'{wa}-{la} vs {wb}-{lb}'
    return {
        'id': r_name,
        'stage_id': stage_id,
        'round': round_num,
        'round_name': r_name,
        'label': f'Vòng {round_num} ({bracket_tag}) — Trận {match_idx}',
        'record_bracket': bracket_tag,
        'bo': 3,
        'status': 'pending',
        'team_a': team_a,
        'team_b': team_b,
        'team_a_id': tid_a,
        'team_b_id': tid_b,
        'team_a_score': 0,
        'team_b_score': 0,
        'winner_id': None,
        'loser_id': None,
        'winner': None,
        'loser': None,
        'maps': [],
        'is_manual': False,
    }


def init_swiss_stage_state(
    stage_id: str,
    teams: List[Dict[str, Any]],
    stage_label: Optional[str] = None,
    seed_key: str = 'stage_seed',
    win_target: Optional[int] = None,
    loss_target: Optional[int] = None,
    max_rounds: Optional[int] = None,
) -> Dict[str, Any]:
    """Initialize an independent 8-team (2W/2L) or 16-team (3W/3L) Bo3 Swiss stage (all teams at 0-0)."""
    norm_teams = normalize_swiss_teams(teams, seed_key=seed_key)
    default_w, default_l, default_max_r = get_swiss_rules(len(norm_teams))
    eff_w = int(win_target) if win_target is not None else default_w
    eff_l = int(loss_target) if loss_target is not None else default_l
    eff_max_r = int(max_rounds) if max_rounds is not None else default_max_r

    records = compute_swiss_records(norm_teams, [])
    r1_pairs = generate_swiss_round_pairings(
        norm_teams,
        1,
        [],
        win_target=eff_w,
        loss_target=eff_l,
        max_rounds=eff_max_r,
    )
    matches = [
        _build_swiss_match_dict(stage_id, 1, idx, t_a, t_b, records)
        for idx, (t_a, t_b) in enumerate(r1_pairs, start=1)
    ]
    standings = compute_swiss_standings(
        norm_teams,
        [],
        win_target=eff_w,
        loss_target=eff_l,
    )
    return {
        'stage_id': stage_id,
        'stage_label': stage_label or stage_id,
        'team_count': len(norm_teams),
        'advance_target': len(norm_teams) // 2,
        'win_target': eff_w,
        'loss_target': eff_l,
        'max_rounds': eff_max_r,
        'status': 'in_progress',
        'current_round': 1,
        'teams': norm_teams,
        'matches': matches,
        'standings': standings,
        'advancing_teams': [],
        'eliminated_teams': [],
    }


def advance_swiss_stage_state(stage_state: Dict[str, Any]) -> bool:
    """Recompute Swiss standings and generate the next round or finalize when complete."""
    teams = stage_state.get('teams', [])
    matches = stage_state.get('matches', [])
    completed = [m for m in matches if m.get('status') == 'completed']

    default_w, default_l, default_max_r = get_swiss_rules(len(teams))
    win_target = int(stage_state.get('win_target') or default_w)
    loss_target = int(stage_state.get('loss_target') or default_l)
    max_rounds = int(stage_state.get('max_rounds') or default_max_r)

    standings = compute_swiss_standings(
        teams,
        completed,
        win_target=win_target,
        loss_target=loss_target,
    )
    stage_state['standings'] = standings

    advancing = [s['team'] for s in standings if s.get('advanced')]
    eliminated = [s['team'] for s in standings if s.get('eliminated')]
    stage_state['advancing_teams'] = advancing
    stage_state['eliminated_teams'] = eliminated

    cur_round = int(stage_state.get('current_round') or 1)
    cur_round_matches = [m for m in matches if int(m.get('round') or 0) == cur_round]

    if not cur_round_matches or not all(m.get('status') == 'completed' for m in cur_round_matches):
        stage_state['status'] = 'in_progress'
        return False

    target_adv = int(stage_state.get('advance_target') or (len(teams) // 2))
    if len(advancing) >= target_adv and len(eliminated) >= (len(teams) - target_adv):
        stage_state['status'] = 'completed'
        return True

    if cur_round >= max_rounds:
        stage_state['status'] = 'completed'
        return True

    next_round = cur_round + 1
    records = compute_swiss_records(teams, completed)
    next_pairs = generate_swiss_round_pairings(
        teams,
        next_round,
        completed,
        win_target=win_target,
        loss_target=loss_target,
        max_rounds=max_rounds,
    )
    if not next_pairs:
        stage_state['status'] = 'completed'
        return True

    stage_id = stage_state.get('stage_id', 'swiss')
    stage_state['current_round'] = next_round
    for idx, (t_a, t_b) in enumerate(next_pairs, start=1):
        matches.append(_build_swiss_match_dict(stage_id, next_round, idx, t_a, t_b, records))
    stage_state['status'] = 'in_progress'
    return True


def resolve_swiss_stage_match(
    stage_state: Dict[str, Any],
    match_id: str,
    sim_fn: Callable[[Dict[str, Any], Dict[str, Any], Optional[Dict[str, Any]], int, int], Dict[str, Any]],
    winner_id: Optional[int] = None,
    maps: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Resolve one pending/re-rolled Swiss match, supporting cascade reset if editing earlier rounds."""
    matches = stage_state.get('matches', [])
    target = next(
        (m for m in matches if m.get('id') == match_id or m.get('round_name') == match_id),
        None,
    )
    if not target:
        raise ValueError(f"Match {match_id} not found in Swiss stage {stage_state.get('stage_id')}")

    target_round = int(target.get('round') or 1)
    # If editing a match from an earlier round, clear downstream rounds so brackets stay consistent
    later_completed = any(
        int(m.get('round') or 1) > target_round and m.get('status') == 'completed'
        for m in matches
    )
    if later_completed or int(stage_state.get('current_round') or 1) > target_round:
        stage_state['matches'] = [m for m in matches if int(m.get('round') or 1) <= target_round]
        stage_state['current_round'] = target_round
        stage_state['status'] = 'in_progress'
        matches = stage_state['matches']

    completed_before = [
        m for m in matches
        if m.get('status') == 'completed' and m.get('id') != target.get('id')
    ]
    records_before = compute_swiss_records(stage_state.get('teams', []), completed_before)
    tid_a = _team_id(target['team_a'])
    tid_b = _team_id(target['team_b'])
    prior_a = len(records_before.get(tid_a, {}).get('opponents', []))
    prior_b = len(records_before.get(tid_b, {}).get('opponents', []))

    override = {'winner_id': winner_id, 'maps': maps or []} if winner_id is not None else None
    sim_res = sim_fn(target['team_a'], target['team_b'], override, prior_a, prior_b)

    target['status'] = 'completed'
    target['team_a_score'] = sim_res['team_a_score']
    target['team_b_score'] = sim_res['team_b_score']
    target['winner_id'] = sim_res['winner_id']
    target['loser_id'] = sim_res['loser_id']
    target['winner'] = sim_res['winner']
    target['loser'] = sim_res['loser']
    target['maps'] = sim_res['maps']
    target['is_manual'] = bool(sim_res.get('is_manual', False))

    advance_swiss_stage_state(stage_state)
    return target
