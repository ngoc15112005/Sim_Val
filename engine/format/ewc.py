"""engine/format/ewc.py — Esports World Cup (24-team Format Helpers).

Format (VCT International Logic v1.1):
- 24 Teams:
  * 8 Direct Main Swiss (Top 2 Regional Stage 1 per region)
  * 16 Qualifier Teams (8 Regional Qualifiers + 8 Global Elo At-large)
- Stage 1: Swiss Qualifier (16 teams, Bo3, 3W/3L) -> 8 advance
- Stage 2: Main Swiss (16 teams: 8 Direct + 8 Qualifier advancers, fresh 0-0, Bo3, 3W/3L) -> 8 advance
- Stage 3: Playoffs (8 teams Single Elimination, QF/SF Bo3, GF Bo5, NO 3rd-place match)
"""

from typing import Any, Dict, List, Tuple
from engine.format.playoffs_se import generate_se_playoffs_templates, resolve_se_slot


def ewc_format_config() -> Dict[str, Any]:
    return {
        'team_count': 24,
        'qualifier_teams': 16,
        'main_swiss_teams': 16,
        'direct_main_swiss': 8,
        'playoff_teams': 8,
        'playoff_type': 'single_elim',
        'third_place_match': False,
        'swiss_win_target': 3,
        'swiss_loss_target': 3,
    }


def partition_ewc_teams(teams: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Split 24 EWC teams into (8 Direct Main Swiss, 16 Swiss Qualifier)."""
    if len(teams) != 24:
        raise ValueError(f"EWC requires exactly 24 teams, got {len(teams)}")

    direct = [
        dict(t) for t in teams
        if t.get('entry_stage') == 'main_swiss' or (t.get('regional_seed') in (1, 2) and t.get('entry_stage') is None)
    ]
    if len(direct) == 8:
        direct_ids = {t.get('id') or t.get('club_id') for t in direct}
        qualifier = [dict(t) for t in teams if (t.get('id') or t.get('club_id')) not in direct_ids]
        if len(qualifier) == 16:
            return direct, qualifier

    ordered = sorted(
        [dict(t) for t in teams],
        key=lambda x: (int(x.get('seed') or 999), -float(x.get('rating') or 0), int(x.get('id') or x.get('club_id') or 0)),
    )
    return ordered[:8], ordered[8:]


def generate_ewc_playoffs_draw(seeded_teams: List[Dict[str, Any]], *_legacy_unused) -> List[Dict[str, Any]]:
    """Generate 8-team Single Elimination match templates (#1v#8, #4v#5, #2v#7, #3v#6, no 3rd-place)."""
    if len(seeded_teams) == 4 and _legacy_unused:
        # Backward safety if 2 lists (winners, runners) were passed
        seeded_teams = list(seeded_teams) + list(_legacy_unused[0])
    return generate_se_playoffs_templates(seeded_teams)


def resolve_slot(match_template: Dict[str, Any], completed_matches: List[Dict[str, Any]]):
    """Resolve TBD slot inside Single Tournament 8-team SE Playoffs."""
    return resolve_se_slot(match_template, completed_matches)
