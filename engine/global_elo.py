"""engine/global_elo.py — Unified VCT Global Elo Mathematical Engine (Spec v1.0).

Implements the single unified Global Elo system across Pacific, EMEA, Americas, and China:
- Seasonal reset to 1,500.0 Elo for all clubs (zero carryover across seasons).
- Match Elo updated strictly from completed official series outcomes (Bo3/Bo5 = 1 result;
  map score and round differential never modify Match Elo; zero bye/seed bonuses;
  roster changes never modify Elo).
- Configurable K-Factors per tier:
  * Open Qualifiers (open_qualifier, oq_stage1, oq_stage2): K = 8 (no Placement Bonus)
  * EWC Regional Qualifier (ewc_qualifier): K = 10 (no Placement Bonus)
  * Regional Circuits (kickoff, stage1, stage2): K = 16 (Placement Bonus 20/12/6/3%)
  * Masters 1 & Gauntlet (master, major, gauntlet): K = 24 (Placement Bonus 25/15/10/5%)
  * Esports World Cup (ewc): K = 28 (Placement Bonus 25/15/12/8/5%)
  * VALORANT Champions (champion): K = 32 (Placement Bonus 25/15/12/8/5%)
- Precision & Tie-break §9.2:
  1. Exact internal Elo (9 decimal precision, no display rounding before comparison)
  2. Head-to-head series wins in the current season
  3. Total official series wins in the current season
  4. Map differential -> Round differential in the current season
  5. Deterministic club fallback (roster_base_rating -> club_id)
"""

import functools
import math
from typing import Any, Dict, Iterable, List, Optional, Tuple


DEFAULT_BASE_ELO: float = 1500.0

DEFAULT_K_FACTORS: Dict[str, float] = {
    'open_qualifier': 8.0,
    'oq_stage1': 8.0,
    'oq_stage2': 8.0,
    'ewc_qualifier': 10.0,
    'kickoff': 16.0,
    'stage1': 16.0,
    'stage1_playoffs': 16.0,
    'stage2': 16.0,
    'stage2_playoffs': 16.0,
    'master': 24.0,
    'major': 24.0,
    'gauntlet': 24.0,
    'ewc': 28.0,
    'champion': 32.0,
}

REGIONAL_MAIN_STAGES = frozenset({'kickoff', 'stage1', 'stage2'})
INTL_MAIN_STAGES = frozenset({'master', 'major', 'gauntlet', 'ewc', 'champion'})
QUALIFIER_STAGES = frozenset({'open_qualifier', 'oq_stage1', 'oq_stage2', 'ewc_qualifier'})

REGIONAL_PLACEMENT_RATES: Dict[int, float] = {
    1: 0.20,
    2: 0.12,
    3: 0.06,
    4: 0.06,
    5: 0.03,
    6: 0.03,
    7: 0.03,
    8: 0.03,
}

INTL_PLACEMENT_RATES: Dict[int, float] = {
    1: 0.25,
    2: 0.15,
    3: 0.10,
    4: 0.10,
    5: 0.05,
    6: 0.05,
    7: 0.05,
    8: 0.05,
}

INTL_SE_PLACEMENT_RATES: Dict[int, float] = {
    1: 0.25,
    2: 0.15,
    3: 0.12,
    4: 0.08,
    5: 0.05,
    6: 0.05,
    7: 0.05,
    8: 0.05,
}

DEFAULT_PLACEMENT_RATES_BY_STAGE: Dict[str, Dict[int, float]] = {
    'kickoff': REGIONAL_PLACEMENT_RATES,
    'stage1': REGIONAL_PLACEMENT_RATES,
    'stage2': REGIONAL_PLACEMENT_RATES,
    'master': INTL_PLACEMENT_RATES,
    'major': INTL_PLACEMENT_RATES,
    'gauntlet': INTL_PLACEMENT_RATES,
    'ewc': INTL_SE_PLACEMENT_RATES,
    'champion': INTL_SE_PLACEMENT_RATES,
}

DEFAULT_TIER_THRESHOLDS: Tuple[Tuple[float, Dict[str, Any]], ...] = (
    (1660.0, {
        'tier': 'S+',
        'name': 'World Titan',
        'badge': '👑 S+',
        'color': '#fbbf24',
        'bg': 'rgba(251, 191, 36, 0.15)',
        'border': '#f59e0b',
    }),
    (1590.0, {
        'tier': 'S',
        'name': 'Elite Contender',
        'badge': '💎 S',
        'color': '#38bdf8',
        'bg': 'rgba(56, 189, 248, 0.15)',
        'border': '#0284c7',
    }),
    (1525.0, {
        'tier': 'A',
        'name': 'Regional Powerhouse',
        'badge': '⚔️ A',
        'color': '#4ade80',
        'bg': 'rgba(74, 222, 128, 0.15)',
        'border': '#16a34a',
    }),
    (1465.0, {
        'tier': 'B',
        'name': 'Mid Table Challenger',
        'badge': '🛡️ B',
        'color': '#60a5fa',
        'bg': 'rgba(96, 165, 250, 0.15)',
        'border': '#2563eb',
    }),
)

DEFAULT_LOW_TIER: Dict[str, Any] = {
    'tier': 'C',
    'name': 'Rebuilding Squad',
    'badge': '⚠️ C',
    'color': '#94a3b8',
    'bg': 'rgba(148, 163, 184, 0.15)',
    'border': '#64748b',
}


def get_active_elo_config(override_cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Resolve configurable Global Elo settings without circular hard-coding."""
    base_cfg: Dict[str, Any] = {
        'base_elo': DEFAULT_BASE_ELO,
        'k_factors': dict(DEFAULT_K_FACTORS),
        'placement_bonus_rates': {k: dict(v) for k, v in DEFAULT_PLACEMENT_RATES_BY_STAGE.items()},
    }
    try:
        from config import Config
        cfg_obj = getattr(Config, 'GLOBAL_ELO_CONFIG', None)
        if isinstance(cfg_obj, dict):
            if cfg_obj.get('base_elo') is not None:
                base_cfg['base_elo'] = float(cfg_obj['base_elo'])
            if isinstance(cfg_obj.get('k_factors'), dict):
                base_cfg['k_factors'].update(cfg_obj['k_factors'])
            if isinstance(cfg_obj.get('placement_bonus_rates'), dict):
                for sk, rates in cfg_obj['placement_bonus_rates'].items():
                    base_cfg['placement_bonus_rates'][sk] = dict(rates or {})
    except Exception:
        pass

    if isinstance(override_cfg, dict):
        if override_cfg.get('base_elo') is not None:
            base_cfg['base_elo'] = float(override_cfg['base_elo'])
        if isinstance(override_cfg.get('k_factors'), dict):
            base_cfg['k_factors'].update(override_cfg['k_factors'])
        if isinstance(override_cfg.get('placement_bonus_rates'), dict):
            for sk, rates in override_cfg['placement_bonus_rates'].items():
                base_cfg['placement_bonus_rates'][sk] = dict(rates or {})
    return base_cfg


def expected_win_prob(rating_a: float, rating_b: float) -> float:
    """Logistic win expectation formula: 1 / (1 + 10^((R_B - R_A) / 400))."""
    return 1.0 / (1.0 + math.pow(10.0, (float(rating_b) - float(rating_a)) / 400.0))


def resolve_stage_k_factor(stage_key: str, cfg: Optional[Dict[str, Any]] = None) -> float:
    """Return event K-factor (uniform across Swiss, Upper/Lower Bracket, and Grand Final)."""
    resolved = get_active_elo_config(cfg)
    k_map = resolved['k_factors']
    norm = str(stage_key or '').strip().lower()
    if norm in k_map:
        return float(k_map[norm])
    # Fallback stage_key prefix match (e.g., stage1_playoffs -> stage1)
    for base_key in ('stage1', 'stage2', 'master', 'major', 'gauntlet', 'ewc', 'champion', 'kickoff'):
        if norm.startswith(base_key) and base_key in k_map:
            return float(k_map[base_key])
    return float(k_map.get('kickoff', 16.0))


def compute_series_elo_update(
    winner_elo: float,
    loser_elo: float,
    k_factor: float,
) -> Tuple[float, float, float]:
    """Compute exact zero-sum Match Elo update for one completed official series.

    Map differential, round differential, and Bo3/Bo5 length do not modify delta.
    Returns (new_winner_elo, new_loser_elo, delta_winner).
    """
    w_r = float(winner_elo)
    l_r = float(loser_elo)
    k = float(k_factor)
    exp_w = expected_win_prob(w_r, l_r)
    delta = k * (1.0 - exp_w)
    return w_r + delta, l_r - delta, delta


def get_placement_bonus(
    stage_key: str,
    rank: Optional[int],
    cfg: Optional[Dict[str, Any]] = None,
) -> float:
    """Compute Placement Bonus = K_event * achievement rate (0 if qualifier or outside defined ranks)."""
    if rank is None or int(rank) <= 0:
        return 0.0
    norm = str(stage_key or '').strip().lower()
    if norm in QUALIFIER_STAGES:
        return 0.0
    resolved = get_active_elo_config(cfg)
    rates = resolved['placement_bonus_rates'].get(norm)
    if not rates:
        return 0.0
    rate = float(rates.get(int(rank), 0.0))
    if rate <= 0.0:
        return 0.0
    k = resolve_stage_k_factor(norm, cfg=resolved)
    return k * rate


def get_global_elo_tier(elo: float) -> Dict[str, Any]:
    """Map single-season Global Elo (centered at 1500.0) into readable competitive tier badge."""
    val = float(elo if elo is not None else DEFAULT_BASE_ELO)
    for cutoff, meta in DEFAULT_TIER_THRESHOLDS:
        if val >= cutoff:
            return dict(meta)
    return dict(DEFAULT_LOW_TIER)


def elo_to_season_rating_display(elo: float) -> float:
    """Optional smooth 55.0-99.0 UI display gauge derived solely from Global Elo."""
    val = max(1300.0, min(1800.0, float(elo if elo is not None else DEFAULT_BASE_ELO)))
    norm = (val - 1300.0) / 500.0
    return round(55.0 + norm * 44.0, 1)


def format_rank_delta(current_rank: int, previous_rank: Optional[int]) -> Dict[str, Any]:
    """Format visual rank change between recalculations/stages."""
    if previous_rank is None or previous_rank <= 0:
        return {'symbol': '★ NEW', 'delta': 0, 'class': 'rank-new', 'color': '#fbbf24'}
    diff = int(previous_rank) - int(current_rank)
    if diff > 0:
        return {'symbol': f'▲ +{diff}', 'delta': diff, 'class': 'rank-up', 'color': '#4ade80'}
    if diff < 0:
        return {'symbol': f'▼ {diff}', 'delta': diff, 'class': 'rank-down', 'color': '#ef4444'}
    return {'symbol': '▬ 0', 'delta': 0, 'class': 'rank-same', 'color': '#94a3b8'}


def _entry_id(entry: Dict[str, Any]) -> Any:
    return entry.get('club_id') if entry.get('club_id') is not None else entry.get('id')


def _exact_elo_val(entry: Dict[str, Any]) -> float:
    for key in ('exact_elo', 'global_elo', 'team_elo', 'elo', 'power_score'):
        if entry.get(key) is not None:
            return round(float(entry[key]), 9)
    return DEFAULT_BASE_ELO


def compare_global_elo_entries(
    team_a: Dict[str, Any],
    team_b: Dict[str, Any],
    h2h_matrix: Optional[Dict[Any, Dict[Any, int]]] = None,
) -> int:
    """Compare two clubs per Spec §9.2:

    1. Exact internal Global Elo (unrounded float)
    2. Direct head-to-head series wins in the current season
    3. Total official series wins in the current season
    4. Season map differential -> Season round differential
    5. Deterministic fallback (roster_base_rating/current_rating -> club_id)
    """
    ea = _exact_elo_val(team_a)
    eb = _exact_elo_val(team_b)
    if ea != eb:
        return -1 if ea > eb else 1

    id_a = _entry_id(team_a)
    id_b = _entry_id(team_b)

    if h2h_matrix is not None:
        h2h_ab = int((h2h_matrix.get(id_a) or {}).get(id_b, 0))
        h2h_ba = int((h2h_matrix.get(id_b) or {}).get(id_a, 0))
    else:
        h2h_ab = int((team_a.get('season_h2h_wins') or {}).get(id_b, (team_a.get('h2h_wins') or {}).get(id_b, 0)))
        h2h_ba = int((team_b.get('season_h2h_wins') or {}).get(id_a, (team_b.get('h2h_wins') or {}).get(id_a, 0)))

    if h2h_ab != h2h_ba:
        return -1 if h2h_ab > h2h_ba else 1

    wa = int(team_a.get('season_wins') if team_a.get('season_wins') is not None else (team_a.get('regular_season_wins') or 0))
    wb = int(team_b.get('season_wins') if team_b.get('season_wins') is not None else (team_b.get('regular_season_wins') or 0))
    if wa != wb:
        return -1 if wa > wb else 1

    mda = int(team_a.get('season_map_diff') if team_a.get('season_map_diff') is not None else (team_a.get('map_differential') or 0))
    mdb = int(team_b.get('season_map_diff') if team_b.get('season_map_diff') is not None else (team_b.get('map_differential') or 0))
    if mda != mdb:
        return -1 if mda > mdb else 1

    rda = int(team_a.get('season_round_diff') if team_a.get('season_round_diff') is not None else (team_a.get('round_differential') or 0))
    rdb = int(team_b.get('season_round_diff') if team_b.get('season_round_diff') is not None else (team_b.get('round_differential') or 0))
    if rda != rdb:
        return -1 if rda > rdb else 1

    rba = float(team_a.get('roster_base_rating') if team_a.get('roster_base_rating') is not None else (team_a.get('story_rating') or team_a.get('current_rating') or 80.0))
    rbb = float(team_b.get('roster_base_rating') if team_b.get('roster_base_rating') is not None else (team_b.get('story_rating') or team_b.get('current_rating') or 80.0))
    if rba != rbb:
        return -1 if rba > rbb else 1

    if str(id_a) != str(id_b):
        try:
            return -1 if int(id_a) < int(id_b) else 1
        except (TypeError, ValueError):
            return -1 if str(id_a) < str(id_b) else 1
    return 0


def sort_global_elo_entries(
    entries: Iterable[Dict[str, Any]],
    h2h_matrix: Optional[Dict[Any, Dict[Any, int]]] = None,
) -> List[Dict[str, Any]]:
    """Sort entries using exact Elo + full §9.2 tie-break chain with group-aware H2H."""
    items = [dict(e) for e in entries]
    if not items:
        return []

    # First group by exact_elo so 3+ way H2H mini-table can break multi-way ties cleanly
    # before falling back to pairwise comparison + season stats.
    by_elo: Dict[float, List[Dict[str, Any]]] = {}
    for item in items:
        by_elo.setdefault(_exact_elo_val(item), []).append(item)

    sorted_out: List[Dict[str, Any]] = []
    for elo_key in sorted(by_elo.keys(), reverse=True):
        bucket = by_elo[elo_key]
        if len(bucket) == 1:
            sorted_out.extend(bucket)
            continue

        # Multi-way mini-H2H score within the tied Elo group
        if len(bucket) >= 3 and h2h_matrix is not None:
            tied_ids = {_entry_id(t) for t in bucket}
            for t in bucket:
                cid = _entry_id(t)
                wins_vs_tied = sum(
                    int((h2h_matrix.get(cid) or {}).get(oid, 0))
                    for oid in tied_ids if oid != cid
                )
                losses_vs_tied = sum(
                    int((h2h_matrix.get(oid) or {}).get(cid, 0))
                    for oid in tied_ids if oid != cid
                )
                t['_tied_h2h_net'] = wins_vs_tied - losses_vs_tied

            bucket.sort(key=lambda t: (-t.get('_tied_h2h_net', 0),))
            # Sub-bucket by _tied_h2h_net, then apply pairwise comparator
            sub_groups: Dict[int, List[Dict[str, Any]]] = {}
            for t in bucket:
                sub_groups.setdefault(t.get('_tied_h2h_net', 0), []).append(t)
            for net_key in sorted(sub_groups.keys(), reverse=True):
                sb = sub_groups[net_key]
                sb.sort(key=functools.cmp_to_key(lambda a, b: compare_global_elo_entries(a, b, h2h_matrix=h2h_matrix)))
                sorted_out.extend(sb)
            for t in bucket:
                t.pop('_tied_h2h_net', None)
        else:
            bucket.sort(key=functools.cmp_to_key(lambda a, b: compare_global_elo_entries(a, b, h2h_matrix=h2h_matrix)))
            sorted_out.extend(bucket)

    return sorted_out


def replay_season_global_elo(
    clubs: List[Dict[str, Any]],
    series_events: List[Dict[str, Any]],
    placement_events: List[Dict[str, Any]],
    cfg: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Chronologically compute single-season VCT Global Elo from 1500.0 baseline.

    Pure, deterministic, idempotent:
    - All clubs start at BASE_ELO (1500.0).
    - Every official completed series (deduplicated by `series_uid`) updates Match Elo once.
    - Every completed main-circuit stage placement (deduplicated by `(stage_key, club_id)`)
      adds Placement Bonus once.
    - Separates `match_elo_delta` vs `placement_bonus`, sums into single exact `exact_elo`.
    - Tracks seasonal wins, losses, map_diff, round_diff, win_streak, and H2H matrix.
    """
    resolved = get_active_elo_config(cfg)
    base_elo = float(resolved['base_elo'])

    state_by_id: Dict[Any, Dict[str, Any]] = {}
    h2h_wins: Dict[Any, Dict[Any, int]] = {}

    for c in clubs:
        cid = c.get('club_id') if c.get('club_id') is not None else c.get('id')
        if cid is None:
            continue
        reg = str(c.get('region_slug') or c.get('region') or '').strip().lower()
        state_by_id[cid] = {
            'club_id': cid,
            'id': cid,
            'name': c.get('name', ''),
            'short_code': c.get('short_code', ''),
            'logo_url': c.get('logo_url', ''),
            'region': reg,
            'region_slug': reg,
            'is_partner': bool(c.get('is_partner', False)),
            'roster_base_rating': float(c.get('roster_base_rating') or c.get('story_rating') or 80.0),
            'story_rating': float(c.get('story_rating') or 80.0),
            'player_bonus': int(c.get('player_bonus') or 0),
            'form_modifier': int(c.get('form_modifier') or 0),
            'exact_elo': base_elo,
            'match_elo_delta': 0.0,
            'placement_bonus': 0.0,
            'season_wins': 0,
            'season_losses': 0,
            'season_map_diff': 0,
            'season_round_diff': 0,
            'win_streak': 0,
            'matches_played': 0,
        }
        h2h_wins[cid] = {}

    seen_series = set()
    applied_placements = set()

    # Track rank evolution across chronological stage boundaries for Rank Delta
    stages_seen: List[str] = []
    stage_buckets: Dict[str, Dict[str, Any]] = {}

    for ev in series_events:
        sk = str(ev.get('stage_key') or '').strip().lower()
        uid = ev.get('series_uid')
        if uid is not None:
            if uid in seen_series:
                continue
            seen_series.add(uid)

        w_id = ev.get('winner_id')
        l_id = ev.get('loser_id')
        if not w_id or not l_id or w_id == l_id:
            continue
        if w_id not in state_by_id or l_id not in state_by_id:
            continue
        if ev.get('is_void') or ev.get('status') not in (None, 'completed'):
            continue

        if sk not in stage_buckets:
            stages_seen.append(sk)
            stage_buckets[sk] = {'series': [], 'placements': []}
        stage_buckets[sk]['series'].append(ev)

    for pev in placement_events:
        sk = str(pev.get('stage_key') or '').strip().lower()
        cid = pev.get('club_id')
        rk = pev.get('rank')
        if not sk or cid not in state_by_id or rk is None:
            continue
        dedup_key = (sk, pev.get('region_slug') or '', cid)
        if dedup_key in applied_placements:
            continue
        applied_placements.add(dedup_key)
        if sk not in stage_buckets:
            stages_seen.append(sk)
            stage_buckets[sk] = {'series': [], 'placements': []}
        stage_buckets[sk]['placements'].append(pev)

    previous_rank_by_id: Dict[Any, Optional[int]] = {cid: None for cid in state_by_id}
    stage_end_elos: Dict[str, Dict[Any, float]] = {}
    stage_end_bonuses: Dict[str, Dict[Any, float]] = {}

    for sk_idx, sk in enumerate(stages_seen):
        bucket = stage_buckets[sk]
        # Snapshot rank before the latest stage runs so rank_delta shows stage-over-stage movement
        if sk_idx > 0:
            pre_sorted = sort_global_elo_entries(state_by_id.values(), h2h_matrix=h2h_wins)
            previous_rank_by_id = {_entry_id(item): r for r, item in enumerate(pre_sorted, start=1)}

        k_val = resolve_stage_k_factor(sk, cfg=resolved)
        for ev in bucket['series']:
            w_id = ev['winner_id']
            l_id = ev['loser_id']
            ws = state_by_id[w_id]
            ls = state_by_id[l_id]

            new_w, new_l, delta = compute_series_elo_update(ws['exact_elo'], ls['exact_elo'], k_val)
            ws['exact_elo'] = new_w
            ls['exact_elo'] = new_l
            ws['match_elo_delta'] += delta
            ls['match_elo_delta'] -= delta

            ws['season_wins'] += 1
            ls['season_losses'] += 1
            ws['matches_played'] += 1
            ls['matches_played'] += 1

            md = max(0, int(ev.get('map_diff') or 0))
            rd = max(0, int(ev.get('round_diff') or 0))
            ws['season_map_diff'] += md
            ls['season_map_diff'] -= md
            ws['season_round_diff'] += rd
            ls['season_round_diff'] -= rd

            ws['win_streak'] = (ws['win_streak'] + 1) if ws['win_streak'] >= 0 else 1
            ls['win_streak'] = (ls['win_streak'] - 1) if ls['win_streak'] <= 0 else -1

            h2h_wins[w_id][l_id] = h2h_wins[w_id].get(l_id, 0) + 1

        sk_bonuses: Dict[Any, float] = {}
        for pev in bucket['placements']:
            cid = pev['club_id']
            rk = int(pev['rank'])
            bonus = get_placement_bonus(sk, rk, cfg=resolved)
            if bonus > 0.0:
                st = state_by_id[cid]
                st['exact_elo'] += bonus
                st['placement_bonus'] += bonus
                sk_bonuses[cid] = bonus
        stage_end_bonuses[sk] = sk_bonuses
        stage_end_elos[sk] = {cid: st['exact_elo'] for cid, st in state_by_id.items()}

    # Attach readable display fields and sort once globally
    for cid, st in state_by_id.items():
        st['global_elo'] = round(st['exact_elo'], 1)
        st['elo'] = round(st['exact_elo'], 1)
        st['team_elo'] = st['exact_elo']
        st['match_elo_delta_display'] = round(st['match_elo_delta'], 2)
        st['placement_bonus_display'] = round(st['placement_bonus'], 2)
        st['season_h2h_wins'] = dict(h2h_wins.get(cid, {}))
        st['tier'] = get_global_elo_tier(st['exact_elo'])
        st['season_rating'] = elo_to_season_rating_display(st['exact_elo'])
        st['previous_rank'] = previous_rank_by_id.get(cid)

    ranked = sort_global_elo_entries(state_by_id.values(), h2h_matrix=h2h_wins)
    reg_counters: Dict[str, int] = {}
    for g_idx, item in enumerate(ranked, start=1):
        reg = item['region_slug']
        reg_counters[reg] = reg_counters.get(reg, 0) + 1
        item['global_rank'] = g_idx
        item['elo_rank'] = g_idx
        item['rank'] = g_idx
        item['regional_rank'] = reg_counters[reg]
        item['rank_delta'] = format_rank_delta(g_idx, item.get('previous_rank'))

    return {
        'standings': ranked,
        'by_club_id': {_entry_id(item): item for item in ranked},
        'h2h_matrix': h2h_wins,
        'stage_end_elos': stage_end_elos,
        'stage_end_bonuses': stage_end_bonuses,
        'base_elo': base_elo,
        'stages_processed': stages_seen,
    }
