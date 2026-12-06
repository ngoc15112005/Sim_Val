"""engine/format/champion.py — VALORANT Champions (32-team Format Helpers).

Specs (VCT International Logic v1.1 Section 5 + User Choices):
- 32 Teams:
  * Stage 3 Direct (8 teams): Top 2 Global Elo per region (Pacific, Americas, EMEA, China)
  * Stage 2 Direct (8 teams): Top 2 Regional Stage 2 per region (cascading down Stage 2 ranks on Elo overlap)
  * Stage 1 Regional (4 teams): Next-highest Global Elo per region not already in Stage 2/3
  * Stage 1 Global Elo At-large (12 teams): Top 12 remaining global teams by Global Elo (no region cap)
- 3 Independent 16-team Bo3 Swiss Stages (3W/3L, max 5 rounds, fresh 0-0 each stage):
  * Stage 1 Swiss (16) -> Top 8 advance
  * Stage 2 Swiss (8 S1 Advancers + 8 S2 Direct = 16) -> Top 8 advance
  * Stage 3 Swiss (8 S2 Advancers + 8 S3 Direct = 16) -> Top 8 advance
- Playoffs (8-team Single Elimination: QF/SF Bo3, GF Bo5, NO 3rd-place match).
"""

from typing import Any, Dict, List, Tuple
from engine.format.playoffs_se import generate_se_playoffs_templates, resolve_se_slot


def champion_format_config() -> Dict[str, Any]:
    return {
        'team_count': 32,
        'swiss_stages': 3,
        'swiss_stage_teams': 16,
        'stage1_teams': 16,
        'stage2_direct': 8,
        'stage3_direct': 8,
        'playoff_teams': 8,
        'playoff_type': 'single_elim',
        'third_place_match': False,
        'swiss_win_target': 3,
        'swiss_loss_target': 3,
    }


def _cid(team: Dict[str, Any]) -> Any:
    return team['id'] if 'id' in team else team.get('club_id')


def partition_champion_teams(
    teams: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Split 32 Champions teams into (16 Stage 1, 8 Stage 2 Direct, 8 Stage 3 Direct)."""
    if len(teams) != 32:
        raise ValueError(f"Champions requires exactly 32 teams, got {len(teams)}")

    s3 = [dict(t) for t in teams if t.get('entry_stage') == 'stage3']
    s2 = [dict(t) for t in teams if t.get('entry_stage') == 'stage2']
    s1 = [dict(t) for t in teams if t.get('entry_stage') == 'stage1']
    if len(s3) == 8 and len(s2) == 8 and len(s1) == 16:
        return s1, s2, s3

    # Fallback by regional_seed / tier (Single Tournament default)
    s3_tier = [dict(t) for t in teams if t.get('regional_seed') == 1]
    s2_tier = [dict(t) for t in teams if t.get('regional_seed') == 2]
    s1_tier = [dict(t) for t in teams if (t.get('regional_seed') or 3) >= 3]
    if len(s3_tier) == 8 and len(s2_tier) == 8 and len(s1_tier) == 16:
        return s1_tier, s2_tier, s3_tier

    ordered = sorted(
        [dict(t) for t in teams],
        key=lambda x: (int(x.get('seed') or 999), -float(x.get('rating') or 0), int(_cid(x) or 0)),
    )
    return ordered[16:32], ordered[8:16], ordered[0:8]


def generate_champion_playoffs_draw(seeded_teams: List[Dict[str, Any]], *_legacy_unused) -> List[Dict[str, Any]]:
    """Generate 8-team Single Elimination match templates (#1v#8, #4v#5, #2v#7, #3v#6, no 3rd-place)."""
    if len(seeded_teams) == 4 and _legacy_unused:
        seeded_teams = list(seeded_teams) + list(_legacy_unused[0])
    return generate_se_playoffs_templates(seeded_teams)


def resolve_slot(match_template: Dict[str, Any], completed_matches: List[Dict[str, Any]]):
    """Resolve TBD slot inside Single Tournament 8-team SE Playoffs."""
    return resolve_se_slot(match_template, completed_matches)
