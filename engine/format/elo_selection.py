"""engine/format/elo_selection.py — Global Elo Snapshot & Pure Slot Allocators (EWC 24 & Champions 32).

Follows VCT International Tournament Logic v1.1 & VCT Global Elo Spec v1.0:
- Single global ranking across all 4 regions (no separate regional Elo tables).
- Uses real seasonal Global Elo (`exact_elo` / `global_elo`) and Spec §9.2 tiebreakers
  (exact internal Elo -> seasonal H2H -> seasonal wins -> map diff -> round diff -> deterministic club fallback).
- Falls back cleanly to synthetic rating proxy only for unit test dicts lacking real Elo fields.
- Pure, deterministic functions with zero DB coupling so both Campaign Mode and unit tests
  can validate every invariant cleanly.
"""

from typing import Any, Dict, List, Optional, Tuple
from engine.global_elo import sort_global_elo_entries


ALL_REGIONS: Tuple[str, ...] = ('pacific', 'americas', 'emea', 'china')


def _cid(team: Optional[Dict[str, Any]]) -> Any:
    if not team:
        return None
    return team['id'] if 'id' in team else team.get('club_id')


def _norm_reg(team: Dict[str, Any]) -> str:
    return str(team.get('region_slug') or team.get('region') or '').strip().lower()


def _elo_proxy_score(team: Dict[str, Any]) -> float:
    sr = float(team.get('story_rating') if team.get('story_rating') is not None else team.get('rating') or 80)
    pb = float(max(0, team.get('player_bonus') or 0))
    return sr + pb


def build_elo_snapshot_ranked(
    clubs_data: List[Dict[str, Any]],
    h2h_matrix: Optional[Dict[Any, Dict[Any, int]]] = None,
) -> List[Dict[str, Any]]:
    """Return a single global Elo-ranked list across all 4 regions with explicit `elo_rank`.

    Uses exact VCT Global Elo + §9.2 tie-break chain when real Elo values (`exact_elo`,
    `global_elo`, `elo`) are present; otherwise falls back to synthetic test proxy fields.
    """
    cleaned: List[Dict[str, Any]] = []
    seen = set()
    has_real_elo = False
    for raw in clubs_data:
        cid = _cid(raw)
        if cid is None or cid in seen:
            continue
        seen.add(cid)
        row = dict(raw)
        row['id'] = cid
        row['club_id'] = cid
        reg = _norm_reg(row)
        row['region'] = reg
        row['region_slug'] = reg
        row['elo_proxy_score'] = _elo_proxy_score(row)
        if any(row.get(k) is not None for k in ('exact_elo', 'global_elo', 'elo')):
            has_real_elo = True
            exact_val = row.get('exact_elo')
            if exact_val is None:
                exact_val = row.get('global_elo') if row.get('global_elo') is not None else row.get('elo')
            row['exact_elo'] = float(exact_val)
            row['global_elo'] = round(row['exact_elo'], 1)
        cleaned.append(row)

    if has_real_elo:
        cleaned = sort_global_elo_entries(cleaned, h2h_matrix=h2h_matrix)
    else:
        cleaned.sort(
            key=lambda t: (
                -float(t.get('elo_proxy_score') or 0.0),
                -float(t.get('current_rating') if t.get('current_rating') is not None else t.get('rating') or 0.0),
                -float(t.get('power_score') or 1500.0),
                -int(t.get('regular_season_wins') or 0),
                -int(t.get('map_differential') or 0),
                -int(t.get('round_differential') or 0),
                int(t['id']),
            )
        )

    for idx, t in enumerate(cleaned, start=1):
        t['elo_rank'] = idx
    return cleaned


def _clone_slot_entry(
    source_team: Dict[str, Any],
    elo_by_id: Dict[Any, Dict[str, Any]],
    entry_stage: str,
    slot_type: str,
    regional_seed: int,
    stage_seed: int,
    title: str,
) -> Dict[str, Any]:
    cid = _cid(source_team)
    base = dict(elo_by_id.get(cid, {}))
    merged = {**base, **dict(source_team)}
    merged['id'] = cid
    merged['club_id'] = cid
    reg = _norm_reg(merged)
    merged['region'] = reg
    merged['region_slug'] = reg
    merged['entry_stage'] = entry_stage
    merged['slot_type'] = slot_type
    merged['qualification_reason'] = slot_type
    merged['regional_seed'] = regional_seed
    merged['stage_seed'] = stage_seed
    merged['initial_seed'] = stage_seed
    merged['title'] = title
    elo_rec = elo_by_id.get(cid, {})
    merged['elo_rank'] = elo_rec.get('elo_rank', merged.get('elo_rank'))
    merged['elo_proxy_score'] = elo_rec.get('elo_proxy_score', _elo_proxy_score(merged))
    if 'exact_elo' in elo_rec:
        merged['exact_elo'] = elo_rec['exact_elo']
        merged['global_elo'] = elo_rec.get('global_elo', round(elo_rec['exact_elo'], 1))
    return merged


# ─────────────────────────────────────────────────────────────────────────────
# EWC 24-Team Slot Allocation (8 Direct Main Swiss + 8 Regional Qual + 8 At-large)
# ─────────────────────────────────────────────────────────────────────────────

def allocate_ewc_24_teams(
    regional_direct_by_region: Dict[str, List[Dict[str, Any]]],
    regional_qual_by_region: Dict[str, List[Dict[str, Any]]],
    global_elo_ranked: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Allocate 24 unique EWC teams strictly per Spec Sections 4.1-4.3 & 9.

    Guarantees:
    - 8 Regional Direct Main Swiss (Top 2 Stage 1 per region)
    - 8 Regional Qualifiers (2 EWC Qualifier teams per region, deduplicated against Direct)
    - 8 Global Elo At-large (top 8 from global_elo_ranked excluding all 16 Regional Slots; no region cap)
    - 24 unique teams total, zero team assigned to two slots.
    """
    elo_ranked = build_elo_snapshot_ranked(global_elo_ranked)
    elo_by_id = {_cid(t): t for t in elo_ranked}
    taken_ids = set()

    direct_main_swiss: List[Dict[str, Any]] = []
    regional_qualifiers: List[Dict[str, Any]] = []

    # 1. Allocate 8 Direct Main Swiss slots (2 per region: Stage 1 Champion & Runner-up)
    for r_slug in ALL_REGIONS:
        r_directs = regional_direct_by_region.get(r_slug, [])
        added_reg = 0
        for t in r_directs:
            cid = _cid(t)
            if cid is None or cid in taken_ids:
                continue
            added_reg += 1
            taken_ids.add(cid)
            label = f"{r_slug.upper()} Stage 1 #{added_reg}"
            direct_main_swiss.append(
                _clone_slot_entry(
                    t, elo_by_id,
                    entry_stage='main_swiss',
                    slot_type=label,
                    regional_seed=added_reg,
                    stage_seed=len(direct_main_swiss) + 1,
                    title=label,
                )
            )
            if added_reg >= 2:
                break
        # Fallback within region by Elo if input had <2 direct entries
        if added_reg < 2:
            for et in elo_ranked:
                if _norm_reg(et) == r_slug and _cid(et) not in taken_ids:
                    added_reg += 1
                    taken_ids.add(_cid(et))
                    label = f"{r_slug.upper()} Stage 1 #{added_reg}"
                    direct_main_swiss.append(
                        _clone_slot_entry(
                            et, elo_by_id,
                            entry_stage='main_swiss',
                            slot_type=label,
                            regional_seed=added_reg,
                            stage_seed=len(direct_main_swiss) + 1,
                            title=label,
                        )
                    )
                    if added_reg >= 2:
                        break

    # Sort direct seeds 1..8 cleanly (all Stage 1 #1 ahead of Stage 1 #2, then Elo rank)
    direct_main_swiss.sort(
        key=lambda t: (int(t.get('regional_seed') or 9), int(t.get('elo_rank') or 999), _cid(t))
    )
    for idx, t in enumerate(direct_main_swiss, start=1):
        t['stage_seed'] = idx
        t['initial_seed'] = idx

    # 2. Allocate 8 Regional Qualifier slots (2 per region from EWC Qualifier)
    for r_slug in ALL_REGIONS:
        r_quals = regional_qual_by_region.get(r_slug, [])
        added_reg = 0
        for t in r_quals:
            cid = _cid(t)
            if cid is None or cid in taken_ids:
                continue
            added_reg += 1
            taken_ids.add(cid)
            label = f"{r_slug.upper()} EWC Qualifier #{added_reg}"
            regional_qualifiers.append(
                _clone_slot_entry(
                    t, elo_by_id,
                    entry_stage='swiss_qualifier',
                    slot_type='Regional Qualifier',
                    regional_seed=2 + added_reg,
                    stage_seed=len(regional_qualifiers) + 1,
                    title=label,
                )
            )
            if added_reg >= 2:
                break
        if added_reg < 2:
            for et in elo_ranked:
                if _norm_reg(et) == r_slug and _cid(et) not in taken_ids:
                    added_reg += 1
                    taken_ids.add(_cid(et))
                    label = f"{r_slug.upper()} EWC Qualifier #{added_reg}"
                    regional_qualifiers.append(
                        _clone_slot_entry(
                            et, elo_by_id,
                            entry_stage='swiss_qualifier',
                            slot_type='Regional Qualifier',
                            regional_seed=2 + added_reg,
                            stage_seed=len(regional_qualifiers) + 1,
                            title=label,
                        )
                    )
                    if added_reg >= 2:
                        break

    # 3. Allocate 8 Global Elo At-large slots (no per-region cap, excluding all 16 Regional Slots)
    at_large_teams: List[Dict[str, Any]] = []
    for et in elo_ranked:
        cid = _cid(et)
        if cid in taken_ids:
            continue
        taken_ids.add(cid)
        idx = len(at_large_teams) + 1
        at_large_teams.append(
            _clone_slot_entry(
                et, elo_by_id,
                entry_stage='swiss_qualifier',
                slot_type='Global Elo At-large',
                regional_seed=4,
                stage_seed=8 + idx,
                title=f"Global Elo At-large #{idx}",
            )
        )
        if len(at_large_teams) == 8:
            break

    # Combine Swiss Qualifier 16 teams and sort by Global Elo rank for balanced seeding
    qualifier_teams = regional_qualifiers + at_large_teams
    qualifier_teams.sort(key=lambda t: (int(t.get('elo_rank') or 999), int(t.get('regional_seed') or 9), _cid(t)))
    for idx, t in enumerate(qualifier_teams, start=1):
        t['stage_seed'] = idx
        t['initial_seed'] = idx

    roster = direct_main_swiss + qualifier_teams
    return {
        'roster': roster,
        'direct_main_swiss': direct_main_swiss,
        'qualifier_teams': qualifier_teams,
        'regional_qualifiers': regional_qualifiers,
        'at_large_teams': at_large_teams,
        'elo_snapshot_used': elo_ranked[:24],
    }


# ─────────────────────────────────────────────────────────────────────────────
# Champions 32-Team Slot Allocation (Strict 4-step order, Section 5.7)
# ─────────────────────────────────────────────────────────────────────────────

def _pick_region_stage3_and_stage2(
    r_slug: str,
    stage2_standings: List[Dict[str, Any]],
    elo_ranked: List[Dict[str, Any]],
    elo_by_id: Dict[Any, Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Run Steps 1-3 within one region (Stage 3 Elo Top 2 -> Stage 2 Cascade Top 2 -> Stage 1 Elo Next-Best)."""
    taken_ids = set()
    reg_elo = [t for t in elo_ranked if _norm_reg(t) == r_slug]

    # Step 1: 2 Global Elo Top 2 -> Champions Stage 3 Direct
    s3_list: List[Dict[str, Any]] = []
    for idx, t in enumerate(reg_elo[:2], start=1):
        cid = _cid(t)
        taken_ids.add(cid)
        s3_list.append(
            _clone_slot_entry(
                t, elo_by_id,
                entry_stage='stage3',
                slot_type=f'Stage 3 Direct (Elo #{idx})',
                regional_seed=idx,
                stage_seed=idx,
                title=f"{r_slug.upper()} Elo #{idx} (Stage 3)",
            )
        )

    # Step 2: 2 Stage 2 Regional slots (1st & 2nd, cascading down official Stage 2 rankings on overlap)
    s2_list: List[Dict[str, Any]] = []
    for row in stage2_standings:
        team_obj = row.get('team', row) if isinstance(row, dict) else row
        cid = _cid(team_obj)
        if cid is None or cid in taken_ids:
            continue
        rk = int(row.get('rank') or (len(s2_list) + 1)) if isinstance(row, dict) else (len(s2_list) + 1)
        taken_ids.add(cid)
        slot_label = f"Stage 2 #{rk}" if rk <= 2 else f"Stage 2 #{rk} (Thừa kế vé)"
        s2_list.append(
            _clone_slot_entry(
                team_obj, elo_by_id,
                entry_stage='stage2',
                slot_type=slot_label,
                regional_seed=2 + len(s2_list) + 1,
                stage_seed=len(s2_list) + 1,
                title=f"{r_slug.upper()} {slot_label}",
            )
        )
        if len(s2_list) == 2:
            break

    # Safety fallback if region Stage 2 standings were incomplete (<2 remaining)
    if len(s2_list) < 2:
        for t in reg_elo:
            cid = _cid(t)
            if cid not in taken_ids:
                taken_ids.add(cid)
                s2_list.append(
                    _clone_slot_entry(
                        t, elo_by_id,
                        entry_stage='stage2',
                        slot_type='Stage 2 Direct (Fallback)',
                        regional_seed=2 + len(s2_list) + 1,
                        stage_seed=len(s2_list) + 1,
                        title=f"{r_slug.upper()} Stage 2",
                    )
                )
                if len(s2_list) == 2:
                    break

    # Step 3: 1 Regional Elo Next-Best -> Champions Stage 1
    s1_reg: List[Dict[str, Any]] = []
    for t in reg_elo:
        cid = _cid(t)
        if cid in taken_ids:
            continue
        taken_ids.add(cid)
        s1_reg.append(
            _clone_slot_entry(
                t, elo_by_id,
                entry_stage='stage1',
                slot_type='Regional Elo Next-Best (Stage 1)',
                regional_seed=5,
                stage_seed=1,
                title=f"{r_slug.upper()} Elo Next-Best (Stage 1)",
            )
        )
        break

    return s3_list, s2_list, s1_reg


def preview_stage2_regional_champions_slots(
    region_slug: str,
    stage2_standings: List[Dict[str, Any]],
    global_elo_ranked: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Return tentative 5 Regional Champions Slots for one region immediately after its Stage 2 completes."""
    elo_ranked = build_elo_snapshot_ranked(global_elo_ranked)
    elo_by_id = {_cid(t): t for t in elo_ranked}
    s3_list, s2_list, s1_reg = _pick_region_stage3_and_stage2(
        region_slug, stage2_standings, elo_ranked, elo_by_id
    )
    out: List[Dict[str, Any]] = []
    for idx, t in enumerate(s3_list + s2_list + s1_reg, start=1):
        out.append({
            'team': t,
            'slot_type': t['slot_type'],
            'entry_stage': t['entry_stage'],
            'champions_seed': idx,
            'regional_slot_index': idx,
        })
    return out


def allocate_champions_32_teams(
    stage2_standings_by_region: Dict[str, List[Dict[str, Any]]],
    global_elo_ranked: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Allocate 32 unique Champions teams strictly in Spec Section 5.7 order (Steps 1-4).

    Order:
    1. Stage 3 Direct (8 teams): Top 2 Global Elo per region.
    2. Stage 2 Direct (8 teams): Stage 2 1st & 2nd per region (cascading down Stage 2 rank on overlap).
    3. Stage 1 Regional Elo Next-Best (4 teams): Top remaining Global Elo per region.
    4. Stage 1 Global Elo At-large (12 teams): Top 12 global remaining (no per-region cap).
    """
    elo_ranked = build_elo_snapshot_ranked(global_elo_ranked)
    elo_by_id = {_cid(t): t for t in elo_ranked}

    stage3_direct: List[Dict[str, Any]] = []
    stage2_direct: List[Dict[str, Any]] = []
    stage1_regional: List[Dict[str, Any]] = []
    regional_summary: Dict[str, List[Dict[str, Any]]] = {}
    taken_ids = set()

    for r_slug in ALL_REGIONS:
        s2_std = stage2_standings_by_region.get(r_slug, [])
        s3_list, s2_list, s1_list = _pick_region_stage3_and_stage2(
            r_slug, s2_std, elo_ranked, elo_by_id
        )
        stage3_direct.extend(s3_list)
        stage2_direct.extend(s2_list)
        stage1_regional.extend(s1_list)
        reg_combined = s3_list + s2_list + s1_list
        for t in reg_combined:
            taken_ids.add(_cid(t))
        regional_summary[r_slug] = [
            {
                'team': t,
                'slot_type': t['slot_type'],
                'entry_stage': t['entry_stage'],
                'champions_seed': idx,
            }
            for idx, t in enumerate(reg_combined, start=1)
        ]

    # Step 4: 12 Global Elo At-large slots (zero per-region cap)
    stage1_at_large: List[Dict[str, Any]] = []
    for et in elo_ranked:
        cid = _cid(et)
        if cid in taken_ids:
            continue
        taken_ids.add(cid)
        idx = len(stage1_at_large) + 1
        entry = _clone_slot_entry(
            et, elo_by_id,
            entry_stage='stage1',
            slot_type=f'Global Elo At-large #{idx}',
            regional_seed=6,
            stage_seed=4 + idx,
            title=f"Global At-large #{idx}",
        )
        stage1_at_large.append(entry)
        r_slug = entry['region_slug']
        if r_slug in regional_summary:
            regional_summary[r_slug].append({
                'team': entry,
                'slot_type': 'Global Elo At-large (Stage 1)',
                'entry_stage': 'stage1',
                'champions_seed': len(regional_summary[r_slug]) + 1,
            })
        if len(stage1_at_large) == 12:
            break

    # Seed each tier deterministically by Global Elo rank
    for group in (stage3_direct, stage2_direct):
        group.sort(key=lambda t: (int(t.get('elo_rank') or 999), _cid(t)))
        for idx, t in enumerate(group, start=1):
            t['stage_seed'] = idx
            t['initial_seed'] = idx

    stage1_teams = stage1_regional + stage1_at_large
    stage1_teams.sort(key=lambda t: (int(t.get('elo_rank') or 999), _cid(t)))
    for idx, t in enumerate(stage1_teams, start=1):
        t['stage_seed'] = idx
        t['initial_seed'] = idx

    roster = stage3_direct + stage2_direct + stage1_teams
    return {
        'roster': roster,
        'stage1_teams': stage1_teams,
        'stage1_regional': stage1_regional,
        'stage1_at_large': stage1_at_large,
        'stage2_direct': stage2_direct,
        'stage3_direct': stage3_direct,
        'regional_summary': regional_summary,
        'elo_snapshot_used': elo_ranked[:32],
    }
