from engine.host_cities import pick_season_hosts, get_city_by_id, get_all_host_cities
"""
services/campaign_service.py — Service layer for VCT Story / Campaign Mode.

Manages:
- Campaign lifecycle (creation, state persistence, year transitions)
- Dynamic power ratings and form modifiers (isolated from single tournament mode)
- Regional Open Qualifier execution (43 matches per region, 4 qualifiers per region)
- Progression pipeline: Open Qualifier → Kickoff (12 teams, Triple Elim Top 3) → VCT Masters (12 teams) → OQ Stage 1 → Stage 1 → EWC Qualifier + VCT Gauntlet (16 teams, 3x 8-team Swiss + 4-team DE) + EWC → OQ Stage 2 → Stage 2 → Champions → Season Summary
- Championship Points tallying and leaderboards
"""

import json
import random
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import List, Dict, Optional, Any, Tuple, Union
from sqlalchemy.orm import joinedload
from models import (
    db, Club, Region, Campaign, CampaignClubState, CampaignStage, CampaignSeason, CampaignStagePlacement,
    CampaignPlayer, CampaignStoryline, CampaignMatchRecord,
)

COMPETITIVE_STAGE_KEYS = (
    'open_qualifier', 'kickoff', 'master',
    'oq_stage1', 'stage1', 'ewc_qualifier',
    'gauntlet', 'ewc',
    'oq_stage2', 'stage2', 'champion',
)

STAGE_CHRONOLOGICAL_ORDER: Dict[str, int] = {
    'open_qualifier': 1,
    'kickoff': 2,
    'major': 3,
    'master': 3,
    'oq_stage1': 4,
    'stage1': 5,
    'ewc_qualifier': 6,
    'gauntlet': 7,
    'ewc': 8,
    'oq_stage2': 9,
    'stage2': 10,
    'champion': 11,
}

# Bounded in-memory cache for prior-year GPR checkpoints:
# Keyed by campaign_id -> (prior_signature, checkpoint_dict)
_GPR_PRIOR_CACHE: Dict[int, Tuple[Any, Dict[str, Any]]] = {}
_mvp_override_var: ContextVar[Optional[Dict[str, Any]]] = ContextVar('match_mvp_override', default=None)


def _safe_int_or_none(val: Any) -> Optional[int]:
    if val is None or val == '':
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


@contextmanager
def match_mvp_override_ctx(
    match_key: Optional[str] = None,
    team_a_mvp_id: Optional[int] = None,
    team_b_mvp_id: Optional[int] = None,
    mvp_player_id: Optional[int] = None,
    svp_player_id: Optional[int] = None,
    force_reroll_mvp: bool = False,
):
    """Context manager passing optional Match MVP/SVP selections cleanly across any stage match mutation."""
    token = _mvp_override_var.set({
        'match_key': str(match_key).strip() if match_key is not None else None,
        'team_a_mvp_id': _safe_int_or_none(team_a_mvp_id),
        'team_b_mvp_id': _safe_int_or_none(team_b_mvp_id),
        'mvp_player_id': _safe_int_or_none(mvp_player_id),
        'svp_player_id': _safe_int_or_none(svp_player_id),
        'force_reroll_mvp': bool(force_reroll_mvp),
    })
    try:
        yield
    finally:
        _mvp_override_var.reset(token)
from config import Config, get_stage_prize_money, get_stage_total_prize_pool, format_usd
from engine.power_rating import (
    update_team_elo,
    update_regional_league_elo,
    calculate_composite_power_score,
    power_score_to_ovr,
    get_tier_info,
    format_rank_delta,
    apply_offseason_regression,
    DEFAULT_LEAGUE_ELO,
    DEFAULT_TEAM_ELO,
)
from engine.global_elo import (
    DEFAULT_BASE_ELO,
    QUALIFIER_STAGES,
    REGIONAL_MAIN_STAGES,
    INTL_MAIN_STAGES,
    replay_season_global_elo,
    get_global_elo_tier,
    elo_to_season_rating_display,
    format_rank_delta as format_global_rank_delta,
    get_placement_bonus,
)
from engine.format.open_qualifier import (
    init_open_qualifier_region_state,
    resolve_open_qualifier_match,
    advance_open_qualifier_region,
    sim_open_qualifier_round,
    sim_open_qualifier_remaining,
    simulate_open_qualifier,
)
from engine.format.kickoff import (
    simulate_kickoff_tournament,
    init_kickoff_region_state,
    resolve_kickoff_match,
    advance_kickoff_region,
    sim_kickoff_round,
    sim_kickoff_remaining,
)
from engine.format.stage1 import (
    init_stage1_region_state,
    resolve_stage1_match,
    advance_stage1_region,
    sim_stage1_round,
    sim_stage1_remaining,
)
from engine.format.stage2 import (
    init_stage2_region_state,
    resolve_stage2_match,
    advance_stage2_region,
    sim_stage2_round,
    sim_stage2_remaining,
)
from engine.format.ewc_qualifier import (
    init_ewc_qualifier_region_state,
    resolve_ewc_qualifier_match,
    sim_ewc_qualifier_round,
    sim_ewc_qualifier_remaining,
    simulate_ewc_qualifier,
)
from engine.format.master_sim import (
    simulate_master_tournament,
    init_master_state,
    resolve_master_match,
    advance_master_state,
    sim_master_round,
    sim_master_remaining,
)
from engine.format.gauntlet_sim import (
    simulate_gauntlet_tournament,
    init_gauntlet_state,
    resolve_gauntlet_match,
    sim_gauntlet_round,
    sim_gauntlet_remaining,
    get_gauntlet_all_matches,
)
from engine.format.elo_selection import (
    build_elo_snapshot_ranked,
    allocate_ewc_24_teams,
    preview_stage2_regional_champions_slots,
    allocate_champions_32_teams,
)
from engine.format.playoffs_se import SE_MATCH_IDS
from engine.format.ewc_sim import (
    simulate_ewc_tournament,
    init_ewc_state,
    resolve_ewc_match,
    sim_ewc_round,
    sim_ewc_remaining,
    get_ewc_all_matches,
)
from engine.format.champion_sim import (
    simulate_champion_tournament,
    init_champion_state,
    resolve_champion_match,
    sim_champion_round,
    sim_champion_remaining,
    get_champion_all_matches,
)



def create_campaign(name: str = "VCT 2027 Circuit Journey", start_year: int = 2027) -> Campaign:
    """Initialize a brand-new Story Mode campaign (v2.0 with Player System).
    
    Copies all clubs into isolated CampaignClubState instances and seeds full Player rosters:
    - story_rating initialized from Club.current_rating
    - player_bonus calculated from 5 Starters (each 0..+5, never negative)
    - salary_cap set based on Partner status & Org Tier
    """
    from engine.finance import get_club_financial_profile
    from services.player_service import initialize_campaign_players

    campaign = Campaign(
        name=name,
        schema_version=Config.CURRENT_CAMPAIGN_SCHEMA_VERSION,
        current_year=start_year,
        current_stage='open_qualifier',
        status='active'
    )
    # Roll genuinely unique host cities for the starting season
    from engine.host_cities import pick_season_hosts
    init_hosts = pick_season_hosts(start_year, seed=None)
    campaign.season_hosts = json.dumps({str(start_year): init_hosts})

    db.session.add(campaign)
    db.session.flush()

    clubs = Club.query.join(Region).filter(Club.is_active == True).all()
    partner_map = Config.PARTNER_TEAMS_BY_REGION

    for club in clubs:
        reg_slug = club.region.slug if club.region else ''
        partner_codes = partner_map.get(reg_slug, [])
        is_partner = club.short_code in partner_codes

        base_r = club.current_rating or club.base_rating or 80
        init_elo = DEFAULT_BASE_ELO
        fin_prof = get_club_financial_profile(club.short_code, reg_slug or 'pacific', is_partner)

        state = CampaignClubState(
            campaign_id=campaign.id,
            club_id=club.id,
            story_rating=base_r,
            player_bonus=0,
            salary_cap=fin_prof['initial_salary_cap'],
            owner_tier=fin_prof['owner_tier'],
            owner_archetype=fin_prof['owner_archetype'],
            media_rating=fin_prof['media_rating'],
            cash_reserve=fin_prof['cash_reserve'],
            last_revenue_k=0,
            last_expense_k=0,
            last_net_k=0,
            consecutive_deficit_years=0,
            form_modifier=0,
            championship_points=0,
            is_partner=is_partner,
            team_elo=init_elo,
            power_score=init_elo,
            power_rating=elo_to_season_rating_display(init_elo),
            previous_rank=None,
            win_streak=0,
        )
        db.session.add(state)

    db.session.flush()
    initialize_campaign_players(campaign.id, start_year=start_year)

    # Cân bằng Sức mạnh gốc CLB (story_rating) = Target Total Rating - Player Bonus
    # Để Tổng (story_rating + player_bonus) nằm hợp lý trong [68..96], không bị out thang 100+.
    for cs in CampaignClubState.query.filter_by(campaign_id=campaign.id).all():
        target_total = cs.story_rating or 80
        cs.story_rating = max(55, target_total - (cs.player_bonus or 0))

    # Initialize Stage 1: Open Qualifier (after players & player_bonus are populated)
    oq_stage = CampaignStage(
        campaign_id=campaign.id,
        year=start_year,
        stage_key='open_qualifier',
        stage_name=f'Open Qualifier {start_year}',
        status='in_progress',
        stage_data=json.dumps({'regions': {}}),
    )
    db.session.add(oq_stage)
    db.session.flush()

    init_campaign_open_qualifier(campaign.id)

    db.session.commit()
    return campaign


def get_campaign(campaign_id: int) -> Optional[Campaign]:
    return db.session.get(Campaign, campaign_id)


def list_campaigns() -> List[Campaign]:
    return Campaign.query.order_by(Campaign.id.desc()).all()


def get_campaign_club_states(campaign_id: int, region_slug: Optional[str] = None) -> List[CampaignClubState]:
    query = (
        CampaignClubState.query
        .options(joinedload(CampaignClubState.club).joinedload(Club.region))
        .filter_by(campaign_id=campaign_id)
        .join(Club)
        .join(Region)
    )
    if region_slug:
        query = query.filter(Region.slug == region_slug)
    return query.order_by(CampaignClubState.is_partner.desc(), CampaignClubState.story_rating.desc()).all()


def update_club_form(campaign_id: int, club_id: int, form_modifier: int) -> bool:
    """Tweak a club's form modifier (-30 to +30) before a stage."""
    state = CampaignClubState.query.filter_by(campaign_id=campaign_id, club_id=club_id).first()
    if not state:
        return False
    state.form_modifier = max(-30, min(30, form_modifier))
    db.session.commit()
    return True


def bulk_update_form(campaign_id: int, updates: Dict[int, int]) -> int:
    """Batch update form modifiers for clubs (-30 to +30)."""
    count = 0
    for club_id, form_val in updates.items():
        state = CampaignClubState.query.filter_by(campaign_id=campaign_id, club_id=club_id).first()
        if state:
            state.form_modifier = max(-30, min(30, int(form_val)))
            count += 1
    db.session.commit()
    return count


def bulk_update_campaign_clubs(campaign_id: int, updates: Dict[Union[int, str], Dict[str, Any]]) -> int:
    """
    Batch update story_rating (50-99) and form_modifier (-30 to +30) for campaign clubs.
    updates format:
    {
        club_id: {
            'story_rating': int (optional, 50-99),
            'form_modifier': int (optional, -30 to 30)
        }
    }
    """
    count = 0
    for club_id, fields in updates.items():
        try:
            cid = int(club_id)
        except (ValueError, TypeError):
            continue
        state = CampaignClubState.query.filter_by(campaign_id=campaign_id, club_id=cid).first()
        if not state:
            continue
        changed = False
        if isinstance(fields, dict):
            if 'form_modifier' in fields and fields['form_modifier'] is not None:
                state.form_modifier = max(-30, min(30, int(fields['form_modifier'])))
                changed = True
            if 'story_rating' in fields and fields['story_rating'] is not None:
                state.story_rating = max(50, min(99, int(fields['story_rating'])))
                changed = True
        if changed:
            count += 1
    if count > 0:
        db.session.commit()
    return count


def get_stage_record(campaign_id: int, stage_key: str, year: Optional[int] = None) -> Optional[CampaignStage]:
    campaign = get_campaign(campaign_id)
    if not campaign:
        return None
    target_year = year or campaign.current_year
    return CampaignStage.query.filter_by(
        campaign_id=campaign_id, year=target_year, stage_key=stage_key
    ).first()


# ─────────────────────────────────────────────────────────────────────────────
# Open Qualifier Interactive & Batch Execution
# ─────────────────────────────────────────────────────────────────────────────

def init_campaign_open_qualifier(campaign_id: int) -> Dict[str, Any]:
    """Initialize Swiss Round 1 pending matches and standings for all 4 regions."""
    stage = get_stage_record(campaign_id, 'open_qualifier')
    if not stage:
        return {'regions': {}}

    data = json.loads(stage.stage_data) if stage.stage_data else {'regions': {}}
    if 'regions' not in data:
        data['regions'] = {}

    for r_slug in ['pacific', 'americas', 'emea', 'china']:
        if r_slug not in data['regions']:
            club_states = CampaignClubState.query.filter_by(
                campaign_id=campaign_id, is_partner=False
            ).join(Club).join(Region).filter(Region.slug == r_slug).all()

            if len(club_states) == 16:
                teams_data = [
                    {
                        'id': cs.club.id,
                        'name': cs.club.name,
                        'short_code': cs.club.short_code,
                        'region_slug': r_slug,
                        'story_rating': cs.story_rating,
                        'form_modifier': cs.form_modifier,
                        'effective_rating': cs.effective_rating,
                        'logo_url': cs.club.logo_url,
                    }
                    for cs in club_states
                ]
                data['regions'][r_slug] = init_open_qualifier_region_state(r_slug, teams_data)

    stage.stage_data = json.dumps(data)
    db.session.commit()
    return data




def get_season_hosts(campaign_id: int, year: int) -> Dict[str, Dict[str, Any]]:
    """Return the 4 host cities for the 4 international tournaments of this year:
    - master: VCT Masters (12 teams from Kickoff)
    - gauntlet: VCT Gauntlet (16 teams from Stage 1 Top 4)
    - ewc: Esports World Cup (16 teams)
    - champion: VALORANT Champions (16 teams)

    Business Rules:
    - 4 distinct cities across 4 distinct regions (Pacific, EMEA, Americas, China)
    - Genuinely random per save & permanently persistent throughout the season in Campaign.season_hosts
    - Follows 3-Year Global City Cooldown Rule (cities cannot host ANY international tournament for 3 years)
    - Strictly enforces 4 distinct regions: Pacific, EMEA, Americas, China
    """
    from engine.host_cities import pick_season_hosts
    campaign = get_campaign(campaign_id)
    if not campaign:
        return pick_season_hosts(year)

    saved_hosts_map = {}
    if getattr(campaign, 'season_hosts', None):
        try:
            saved_hosts_map = json.loads(campaign.season_hosts)
        except Exception:
            saved_hosts_map = {}

    year_str = str(year)
    required_keys = ['id', 'city_name', 'country', 'flag', 'region_slug']
    tournaments = ['master', 'gauntlet', 'ewc', 'champion']

    def is_valid_hosts_set(hosts_dict: Any) -> bool:
        if not isinstance(hosts_dict, dict) or not all(k in hosts_dict for k in tournaments):
            return False
        regions = set()
        for t_k in tournaments:
            c_info = hosts_dict.get(t_k)
            if not isinstance(c_info, dict) or not all(c_info.get(rk) for rk in required_keys):
                return False
            regions.add(c_info.get('region_slug'))
        return regions == {'pacific', 'emea', 'americas', 'china'}

    if year_str in saved_hosts_map and is_valid_hosts_set(saved_hosts_map[year_str]):
        return _enrich_season_hosts_with_meta(campaign_id, year, saved_hosts_map)

    # Generate genuinely random hosts for this season, respecting 3-year global city cooldown and 4-region distribution
    hosts = pick_season_hosts(year, seed=None, history_hosts=saved_hosts_map)

    # Sync and heal hosts into CampaignStage records and campaign.season_hosts
    saved_hosts_map[year_str] = hosts
    campaign.season_hosts = json.dumps(saved_hosts_map)

    prefix_map = {
        'master': 'VCT Masters',
        'gauntlet': 'VCT Gauntlet',
        'ewc': 'Esports World Cup',
        'champion': 'VALORANT Champions'
    }
    for s_key in tournaments:
        st = CampaignStage.query.filter_by(campaign_id=campaign_id, year=year, stage_key=s_key).first()
        if st:
            try:
                s_data = json.loads(st.stage_data) if st.stage_data else {}
                s_data['host_city'] = hosts[s_key]
                st.stage_data = json.dumps(s_data)
                st.stage_name = f"{prefix_map[s_key]} {hosts[s_key]['city_name']} {year}"
            except Exception:
                pass

    db.session.commit()
    return _enrich_season_hosts_with_meta(campaign_id, year, saved_hosts_map)


def _city_matches_club_country(city_cc: str, club_cc: str, city_id: str = "") -> bool:
    c_cc = (city_cc or "").upper()
    cl_cc = (club_cc or "").upper()
    if not c_cc or not cl_cc:
        return False
    if c_cc == cl_cc:
        return True
    alias_map = {
        "US": {"NA_WEST", "NA_EAST"},
        "CA": {"NA_NORTH"},
        "AR": {"LATAM"}, "CL": {"LATAM"}, "MX": {"LATAM"}, "CO": {"LATAM"}, "PE": {"LATAM"},
        "SG": {"SG_MY"}, "MY": {"SG_MY"}, "TW": {"SG_MY"},
        "IN": {"SA"},
        "DE": {"DACH"}, "AT": {"DACH"},
        "GB": {"UK_NORD"}, "SE": {"UK_NORD"}, "DK": {"UK_NORD"},
        "NL": {"EU_WEST"}, "BE": {"EU_WEST"}, "IT": {"EU_WEST"}, "IS": {"EU_WEST"},
        "ES": {"ES"}, "PT": {"ES"},
        "PL": {"CIS_MENA"}, "AE": {"CIS_MENA"}, "SA": {"CIS_MENA"}, "EG": {"CIS_MENA"}, "QA": {"CIS_MENA"},
        "CN": {"CN_SH", "CN_BJ", "CN_SZ", "CN_HZ", "CN_CS", "CN_CD"},
        "HK": {"CN_SZ"}, "MO": {"CN_SZ"},
    }
    if cl_cc in alias_map.get(c_cc, set()):
        if city_id == "shanghai":
            return cl_cc == "CN_SH"
        if city_id == "beijing":
            return cl_cc == "CN_BJ"
        if city_id == "chengdu":
            return cl_cc == "CN_CD"
        if city_id == "hangzhou":
            return cl_cc == "CN_HZ"
        if city_id in ("shenzhen", "guangzhou"):
            return cl_cc == "CN_SZ"
        if city_id == "changsha":
            return cl_cc == "CN_CS"
        return True
    return False


def _enrich_season_hosts_with_meta(
    campaign_id: int,
    year: int,
    saved_hosts_map: Dict[str, Any],
) -> Dict[str, Dict[str, Any]]:
    """Làm giàu thông tin 4 thành phố đăng cai với theme_tag, lịch sử số lần đăng cai,
    thành phố năm trước và danh sách đội chủ nhà cùng quốc gia/tiểu khu vực.
    """
    from engine.partnership import get_club_country_info

    year_str = str(year)
    raw_hosts = saved_hosts_map.get(year_str) or {}
    tournaments = ("master", "gauntlet", "ewc", "champion")

    active_clubs = (
        Club.query
        .options(joinedload(Club.region))
        .filter_by(is_active=True)
        .all()
    )
    clubs_by_reg: Dict[str, List[Tuple[Club, str]]] = {}
    for cl in active_clubs:
        rs = cl.region.slug if cl.region else "pacific"
        cc = get_club_country_info(cl.short_code, rs).get("country_code", "")
        clubs_by_reg.setdefault(rs, []).append((cl, cc))

    prev_year_hosts = saved_hosts_map.get(str(year - 1)) or {}
    out: Dict[str, Dict[str, Any]] = {}
    for tk in tournaments:
        c = raw_hosts.get(tk)
        if not isinstance(c, dict):
            continue
        cid = c.get("id", "")
        latest = get_city_by_id(cid)
        enriched = dict(latest) if latest else dict(c)
        # Preserve original city identity even if custom
        if not latest:
            enriched.setdefault("theme_tag", "✨ Đấu trường quốc tế")

        past_years_same_city: List[int] = []
        past_years_same_tourney: List[int] = []
        for y_k, y_hosts in saved_hosts_map.items():
            try:
                y_int = int(y_k)
            except Exception:
                continue
            if y_int > year or not isinstance(y_hosts, dict):
                continue
            for o_tk, o_c in y_hosts.items():
                if isinstance(o_c, dict) and o_c.get("id") == cid:
                    past_years_same_city.append(y_int)
                    if o_tk == tk and y_int < year:
                        past_years_same_tourney.append(y_int)

        host_count = len(set(past_years_same_city))
        prev_city = prev_year_hosts.get(tk) if isinstance(prev_year_hosts, dict) else None
        reg_clubs = clubs_by_reg.get(enriched.get("region_slug", "pacific"), [])
        home_clubs = [
            {"id": cl.id, "short_code": cl.short_code, "name": cl.name, "logo_url": cl.logo_url}
            for cl, cl_cc in reg_clubs
            if _city_matches_club_country(enriched.get("country_code", ""), cl_cc, cid)
        ][:4]

        enriched["host_count"] = max(1, host_count)
        enriched["is_first_time"] = (host_count <= 1)
        enriched["prev_tourney_years"] = sorted(past_years_same_tourney)
        enriched["prev_year_city"] = prev_city.get("city_name") if isinstance(prev_city, dict) else None
        enriched["prev_year_flag"] = prev_city.get("flag") if isinstance(prev_city, dict) else None
        enriched["home_clubs"] = home_clubs
        out[tk] = enriched
    return out


def build_world_tour_history(campaign_id: int) -> Dict[str, Any]:
    """Xây dựng timeline & thống kê lịch sử World Tour xuyên suốt các năm của chiến dịch."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        return {"timeline": [], "total_seasons": 0, "unique_cities_count": 0, "top_cities": [], "country_counts": []}

    saved_hosts_map: Dict[str, Any] = {}
    if getattr(campaign, "season_hosts", None):
        try:
            saved_hosts_map = json.loads(campaign.season_hosts)
        except Exception:
            saved_hosts_map = {}

    timeline = []
    city_counts: Dict[str, Dict[str, Any]] = {}
    country_counts: Dict[str, Dict[str, Any]] = {}
    for y_str in sorted(saved_hosts_map.keys(), key=lambda x: int(x) if str(x).isdigit() else 0):
        y_hosts = saved_hosts_map.get(y_str)
        if not isinstance(y_hosts, dict):
            continue
        row = {"year": int(y_str) if str(y_str).isdigit() else y_str, "hosts": {}}
        for tk in ("master", "gauntlet", "ewc", "champion"):
            c = y_hosts.get(tk)
            if not isinstance(c, dict):
                continue
            latest = get_city_by_id(c.get("id", "")) or c
            row["hosts"][tk] = {
                "id": latest.get("id"),
                "city_name": latest.get("city_name"),
                "country": latest.get("country"),
                "country_code": latest.get("country_code"),
                "flag": latest.get("flag"),
                "venue": latest.get("venue"),
                "region_slug": latest.get("region_slug"),
                "capacity": latest.get("capacity"),
                "atmosphere_tier": latest.get("atmosphere_tier"),
                "theme_tag": latest.get("theme_tag", "✨ Đấu trường quốc tế"),
            }
            cid = latest.get("id") or latest.get("city_name")
            if cid:
                cb = city_counts.setdefault(cid, {
                    "city_name": latest.get("city_name"),
                    "flag": latest.get("flag"),
                    "region_slug": latest.get("region_slug"),
                    "count": 0,
                })
                cb["count"] += 1
            cc = latest.get("country_code") or latest.get("country")
            if cc:
                ct = country_counts.setdefault(cc, {
                    "country": latest.get("country"),
                    "flag": latest.get("flag"),
                    "count": 0,
                })
                ct["count"] += 1
        timeline.append(row)

    top_cities = sorted(city_counts.values(), key=lambda x: (-x["count"], x["city_name"] or ""))[:8]
    top_countries = sorted(country_counts.values(), key=lambda x: (-x["count"], x["country"] or ""))[:8]
    return {
        "timeline": timeline,
        "total_seasons": len(timeline),
        "unique_cities_count": len(city_counts),
        "total_catalog_cities": len(get_all_host_cities()),
        "top_cities": top_cities,
        "country_counts": top_countries,
    }


def get_host_picker_payload(campaign_id: int, year: Optional[int] = None) -> Dict[str, Any]:
    """Dữ liệu cho Hội đồng Chọn / Đấu thầu nơi đăng cai (80 thành phố + 3 ứng viên mỗi giải + lịch sử)."""
    from engine.host_cities import is_city_on_cooldown, pick_bidding_candidates

    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError("Campaign not found")
    target_year = int(year or campaign.current_year)
    current_hosts = get_season_hosts(campaign_id, target_year)
    saved_hosts_map = json.loads(campaign.season_hosts or "{}") if getattr(campaign, "season_hosts", None) else {}

    tournaments = ("master", "gauntlet", "ewc", "champion")
    bidding_candidates: Dict[str, List[Dict[str, Any]]] = {}
    stage_locks: Dict[str, bool] = {}

    for tk in tournaments:
        st = CampaignStage.query.filter_by(campaign_id=campaign_id, year=target_year, stage_key=tk).first()
        stage_locks[tk] = bool(st and st.status == "completed")
        cur_c = current_hosts.get(tk) or {}
        reg = cur_c.get("region_slug") or "pacific"
        cur_id = cur_c.get("id")
        cands = pick_bidding_candidates(
            target_year, tk, reg, history_hosts=saved_hosts_map,
            count=3, exclude_ids={cur_id} if cur_id else None,
        )
        bidding_candidates[tk] = cands

    catalog = []
    for c in get_all_host_cities():
        on_cd, last_y = is_city_on_cooldown(c["id"], None, target_year, saved_hosts_map)
        cd_map = {tk: last_y for tk in tournaments} if on_cd else {}
        item = dict(c)
        item["cooldown_year"] = last_y if on_cd else None
        item["cooldown_years"] = cd_map
        catalog.append(item)

    return {
        "success": True,
        "campaign_id": campaign_id,
        "year": target_year,
        "current_hosts": current_hosts,
        "bidding_candidates": bidding_candidates,
        "stage_locks": stage_locks,
        "cities": catalog,
        "world_tour": build_world_tour_history(campaign_id),
    }


def update_season_hosts(
    campaign_id: int,
    year: int,
    action: str = "set_hosts",
    stage_key: Optional[str] = None,
    city_id: Optional[str] = None,
    hosts_map: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Cập nhật nơi đăng cai mùa giải: reroll_all, reroll_stage, hoặc chọn tay set_hosts/set_stage."""
    from engine.host_cities import pick_season_hosts, get_cities_by_region, is_city_on_cooldown
    import secrets

    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError("Campaign not found")
    target_year = int(year or campaign.current_year)
    tournaments = ("master", "gauntlet", "ewc", "champion")

    saved_hosts_map = json.loads(campaign.season_hosts or "{}") if getattr(campaign, "season_hosts", None) else {}
    current_raw = saved_hosts_map.get(str(target_year)) or pick_season_hosts(target_year, history_hosts=saved_hosts_map)
    new_raw = {k: dict(v) for k, v in current_raw.items() if k in tournaments}

    # Check which stages are already completed (locked)
    completed_stages = {
        tk for tk in tournaments
        if CampaignStage.query.filter_by(campaign_id=campaign_id, year=target_year, stage_key=tk, status="completed").first()
    }

    if action == "reroll_all":
        if completed_stages:
            raise ValueError("Không thể bốc thăm lại cả 4 giải vì đã có giải đấu hoàn thành!")
        new_raw = pick_season_hosts(target_year, seed=None, history_hosts=saved_hosts_map)
    elif action == "reroll_stage":
        if not stage_key or stage_key not in tournaments:
            raise ValueError("Mã giải đấu không hợp lệ")
        if stage_key in completed_stages:
            raise ValueError(f"Giải {stage_key.upper()} đã kết thúc, không thể đổi nơi đăng cai!")
        cur_c = new_raw.get(stage_key) or {}
        reg = cur_c.get("region_slug") or "pacific"
        cur_id = cur_c.get("id")
        pool = [c for c in get_cities_by_region(reg) if c["id"] != cur_id]
        fresh = [c for c in pool if not is_city_on_cooldown(c["id"], stage_key, target_year, saved_hosts_map)[0]]
        chosen_pool = fresh or pool or get_cities_by_region(reg)
        rng = random.Random(secrets.randbelow(1_000_000_000))
        new_raw[stage_key] = rng.choice(chosen_pool)
    elif action == "set_stage":
        if not stage_key or stage_key not in tournaments:
            raise ValueError("Mã giải đấu không hợp lệ")
        if stage_key in completed_stages:
            raise ValueError(f"Giải {stage_key.upper()} đã kết thúc, không thể đổi nơi đăng cai!")
        picked = get_city_by_id(str(city_id or ""))
        if not picked:
            raise ValueError("Thành phố không tồn tại")
        cur_reg = (new_raw.get(stage_key) or {}).get("region_slug")
        new_reg = picked["region_slug"]
        if new_reg != cur_reg:
            # Swap regions with whichever other uncompleted tournament currently holds new_reg
            swap_tk = next((tk for tk in tournaments if tk != stage_key and (new_raw.get(tk) or {}).get("region_slug") == new_reg), None)
            if swap_tk and swap_tk in completed_stages:
                raise ValueError(f"Khu vực {new_reg.upper()} đã được dùng cho giải {swap_tk.upper()} đã kết thúc!")
            if swap_tk:
                old_city_swap_reg = get_cities_by_region(cur_reg or "pacific")
                fresh_sw = [c for c in old_city_swap_reg if not is_city_on_cooldown(c["id"], swap_tk, target_year, saved_hosts_map)[0]]
                rng = random.Random(secrets.randbelow(1_000_000_000))
                new_raw[swap_tk] = rng.choice(fresh_sw or old_city_swap_reg)
        new_raw[stage_key] = picked
    elif action == "set_hosts" and isinstance(hosts_map, dict):
        chosen_objs: Dict[str, Dict[str, Any]] = {}
        seen_regs = set()
        seen_ids = set()
        for tk in tournaments:
            cid = hosts_map.get(tk)
            if not cid:
                cid = (new_raw.get(tk) or {}).get("id")
            obj = get_city_by_id(str(cid or ""))
            if not obj:
                raise ValueError(f"Thành phố cho giải {tk.upper()} không hợp lệ!")
            if tk in completed_stages and obj["id"] != (current_raw.get(tk) or {}).get("id"):
                raise ValueError(f"Giải {tk.upper()} đã kết thúc, không thể thay đổi!")
            if obj["region_slug"] in seen_regs:
                raise ValueError(f"4 giải quốc tế phải ở 4 khu vực khác nhau (trùng {obj['region_slug'].upper()})!")
            if obj["id"] in seen_ids:
                raise ValueError("Không được trùng thành phố trong cùng 1 mùa giải!")
            seen_regs.add(obj["region_slug"])
            seen_ids.add(obj["id"])
            chosen_objs[tk] = obj
        new_raw = chosen_objs
    else:
        raise ValueError("Hành động cập nhật địa điểm không hợp lệ")

    saved_hosts_map[str(target_year)] = new_raw
    campaign.season_hosts = json.dumps(saved_hosts_map)

    prefix_map = {
        "master": "VCT Masters",
        "gauntlet": "VCT Gauntlet",
        "ewc": "Esports World Cup",
        "champion": "VALORANT Champions",
    }
    for s_key in tournaments:
        if s_key in completed_stages:
            continue
        st = CampaignStage.query.filter_by(campaign_id=campaign_id, year=target_year, stage_key=s_key).first()
        if st:
            try:
                s_data = json.loads(st.stage_data) if st.stage_data else {}
                s_data["host_city"] = new_raw[s_key]
                st.stage_data = json.dumps(s_data)
                st.stage_name = f"{prefix_map[s_key]} {new_raw[s_key]['city_name']} {target_year}"
            except Exception:
                pass

    db.session.commit()
    return get_host_picker_payload(campaign_id, target_year)

def is_stage_region_actually_completed(stage_key: str, reg_data: Dict[str, Any]) -> Tuple[bool, str]:
    """Check if a regional tournament stage is genuinely finished and eligible for confirmation.
    Returns (is_completed: bool, reason_if_not: str).
    """
    if not reg_data or not isinstance(reg_data, dict):
        return False, "Dữ liệu khu vực không tồn tại"

    if stage_key in ['open_qualifier', 'oq_stage1', 'oq_stage2']:
        playoffs = reg_data.get('playoff_matches', [])
        if not playoffs:
            return False, "Chưa diễn ra vòng Playoffs"
        if len(playoffs) < 10 or not all(m.get('status') == 'completed' for m in playoffs):
            completed_count = sum(1 for m in playoffs if m.get('status') == 'completed')
            return False, f"Chưa hoàn thành tất cả các trận Playoffs ({completed_count}/{len(playoffs)} trận)"
        qual_teams = reg_data.get('qualified_teams', [])
        if len(qual_teams) < 4:
            return False, f"Chưa xác định đủ 4 đội vượt qua vòng loại ({len(qual_teams)}/4 đội)"
        return True, ""

    elif stage_key == 'kickoff':
        matches = reg_data.get('matches', [])
        if not matches or len(matches) < 30:
            return False, f"Chưa đủ danh sách trận đấu Kickoff Triple Elimination ({len(matches)}/30 trận)"
        if not all(m.get('status') == 'completed' for m in matches):
            done_cnt = sum(1 for m in matches if m.get('status') == 'completed')
            return False, f"Chưa hoàn thành tất cả các trận Kickoff ({done_cnt}/{len(matches)} trận)"
        completed_names = {m.get('round_name') for m in matches if m.get('status') == 'completed'}
        for final_key in ('upper_final', 'mid_final', 'lower_final'):
            if final_key not in completed_names:
                return False, f"Trận chung kết nhánh ({final_key}) chưa hoàn thành"
        if len(reg_data.get('master_qualifiers') or reg_data.get('major_qualifiers') or []) < 3:
            return False, "Chưa xác định đủ 3 đội giành vé tham dự VCT Masters"
        return True, ""

    elif stage_key in ['stage1', 'stage2']:
        reg_matches = reg_data.get('regular_matches', [])
        if not reg_matches:
            return False, "Chưa có danh sách trận đấu Vòng bảng"
        if not all(m.get('status') == 'completed' for m in reg_matches):
            done_reg = sum(1 for m in reg_matches if m.get('status') == 'completed')
            return False, f"Vòng bảng chưa hoàn thành ({done_reg}/{len(reg_matches)} trận)"
        playoffs = reg_data.get('playoff_matches', [])
        if not playoffs:
            return False, "Chưa diễn ra vòng Playoffs"
        if not all(m.get('status') == 'completed' for m in playoffs):
            done_po = sum(1 for m in playoffs if m.get('status') == 'completed')
            return False, f"Vòng Playoffs chưa hoàn thành ({done_po}/{len(playoffs)} trận)"
        if not reg_data.get('champion'):
            return False, "Chưa xác định đội Vô địch"
        return True, ""

    elif stage_key == 'ewc_qualifier':
        p1 = reg_data.get('phase1_matches', [])
        p2 = reg_data.get('phase2_matches', [])
        all_matches = p1 + p2
        if not all_matches or len(all_matches) < 28:
            return False, "Chưa đủ danh sách trận đấu EWC Qualifier (cần 28 trận)"
        if not all(m.get('status') == 'completed' for m in all_matches):
            done_cnt = sum(1 for m in all_matches if m.get('status') == 'completed')
            return False, f"Các trận đấu EWC Qualifier chưa hoàn thành ({done_cnt}/{len(all_matches)} trận)"
        if not reg_data.get('champion') or not reg_data.get('runner_up'):
            return False, "Chưa xác định đủ 2 đội giành vé EWC (Champion & Runner-up)"
        return True, ""

    return True, ""


def is_stage_tournament_actually_completed(stage_key: str, res: Dict[str, Any]) -> Tuple[bool, str]:
    """Validate whether an international tournament state is actually completed."""
    if not res or not isinstance(res, dict):
        return False, "Chưa có dữ liệu kết quả giải đấu."
    target = res.get('result', {}) if ('result' in res and isinstance(res.get('result'), dict)) else res
    if stage_key in ('gauntlet', 'ewc', 'champion'):
        if target.get('status') == 'completed' and target.get('champion'):
            return True, ''
        return False, f"{stage_key.upper()} vẫn đang ở giai đoạn {target.get('status', 'chưa hoàn thành')}."
    if target.get('matches_completed') or target.get('status') == 'completed' or target.get('champion'):
        return True, ''
    return False, "Giải đấu chưa hoàn thành trận chung kết."


def heal_stage_regional_state(campaign: Campaign, stage: CampaignStage, stage_key: str, data: Dict[str, Any]) -> bool:
    """Detects and repairs any regions that were prematurely marked confirmed/completed
    before their matches were actually played.
    Returns True if any repairs were made and saved.
    """
    if not campaign or not stage or not data:
        return False

    if stage_key in ['open_qualifier', 'oq_stage1', 'oq_stage2', 'ewc_qualifier']:
        reg_map = data.get('regions', {})
    elif stage_key in ['kickoff', 'stage1', 'stage2']:
        reg_map = data.get('regional_results', {})
    else:
        return False

    all_regions = ['pacific', 'americas', 'emea', 'china']
    club_states = None
    repaired = False

    for r_slug in all_regions:
        reg_data = reg_map.get(r_slug)
        if not reg_data:
            continue
        if stage_key in ['open_qualifier', 'oq_stage1', 'oq_stage2']:
            for sm in reg_data.get('swiss_matches', []):
                if sm.get('status') == 'pending' and sm.get('bo') == 1:
                    sm['bo'] = 3
                    repaired = True
        is_done, _ = is_stage_region_actually_completed(stage_key, reg_data)
        if not is_done:
            # If falsely flagged as confirmed or completed, repair it!
            if reg_data.get('is_confirmed') or reg_data.get('matches_completed') or reg_data.get('status') == 'completed':
                reg_data['is_confirmed'] = False
                reg_data['matches_completed'] = False
                reg_data['status'] = 'in_progress'

                # If ratings were prematurely awarded/deducted on OQ:
                if stage_key in ['open_qualifier', 'oq_stage1', 'oq_stage2'] and reg_data.get('ratings_awarded'):
                    if club_states is None:
                        club_states = {cs.club_id: cs for cs in CampaignClubState.query.filter_by(campaign_id=campaign.id).all()}
                    for s in reg_data.get('swiss_standings', []):
                        cid = s.get('club_id')
                        if s.get('wins', 0) == 0 and cid in club_states:
                            club_states[cid].story_rating = min(99, club_states[cid].story_rating + 1)
                    reg_data['ratings_awarded'] = False

                repaired = True

    if repaired:
        all_truly_confirmed = all(reg_map.get(r, {}).get('is_confirmed') for r in all_regions)
        if not all_truly_confirmed:
            if stage.status == 'completed':
                stage.status = 'in_progress'
                stage.completed_at = None
            stage_order = [
                'open_qualifier', 'kickoff', 'master',
                'oq_stage1', 'stage1', 'ewc_qualifier',
                'gauntlet', 'ewc',
                'oq_stage2', 'stage2', 'champion', 'season_summary'
            ]
            if stage_key in stage_order and campaign.current_stage in stage_order:
                if stage_order.index(campaign.current_stage) > stage_order.index(stage_key):
                    campaign.current_stage = stage_key

        stage.stage_data = json.dumps(data)
        db.session.commit()

    return repaired


def heal_stage_tournament_state(campaign: Campaign, stage: CampaignStage, stage_key: str, data: Dict[str, Any]) -> bool:
    """Repairs international tournament state if falsely marked confirmed/completed."""
    if not campaign or not stage or not data:
        return False

    res = data.get('result', {}) if 'result' in data else data
    is_done, _ = is_stage_tournament_actually_completed(stage_key, res)
    if not is_done:
        if res.get('is_confirmed') or res.get('matches_completed') or res.get('status') == 'completed':
            res['is_confirmed'] = False
            res['matches_completed'] = False
            res['status'] = 'in_progress'
            if stage.status == 'completed':
                stage.status = 'in_progress'
                stage.completed_at = None
            stage_order = [
                'open_qualifier', 'kickoff', 'master',
                'oq_stage1', 'stage1', 'ewc_qualifier',
                'gauntlet', 'ewc',
                'oq_stage2', 'stage2', 'champion', 'season_summary'
            ]
            if stage_key in stage_order and campaign.current_stage in stage_order:
                if stage_order.index(campaign.current_stage) > stage_order.index(stage_key):
                    campaign.current_stage = stage_key

            stage.stage_data = json.dumps(data)
            db.session.commit()
            return True
    return False


def unlock_stage_region(campaign_id: int, stage_key: str, region_slug: str) -> Dict[str, Any]:
    """Explicitly unlock a locked region to allow reviewing, editing scores, or rolling matches again."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, stage_key)
    if not stage:
        raise ValueError(f"Stage {stage_key} not found")

    data = json.loads(stage.stage_data) if stage.stage_data else {}
    if stage_key in ['open_qualifier', 'oq_stage1', 'oq_stage2', 'ewc_qualifier']:
        reg_map = data.get('regions', {})
    elif stage_key in ['kickoff', 'stage1', 'stage2']:
        reg_map = data.get('regional_results', {})
    else:
        raise ValueError(f"Stage {stage_key} is not a regional stage.")

    if region_slug not in reg_map:
        raise ValueError(f"Region {region_slug} not found in stage {stage_key}")

    reg_data = reg_map[region_slug]
    reg_data['is_confirmed'] = False

    if stage.status == 'completed':
        stage.status = 'in_progress'
        stage.completed_at = None

    stage_order = [
        'open_qualifier', 'kickoff', 'master',
        'oq_stage1', 'stage1', 'ewc_qualifier',
        'gauntlet', 'ewc',
        'oq_stage2', 'stage2', 'champion', 'season_summary'
    ]
    if stage_key in stage_order and campaign.current_stage in stage_order:
        if stage_order.index(campaign.current_stage) > stage_order.index(stage_key):
            campaign.current_stage = stage_key

    stage.stage_data = json.dumps(data)
    sync_stage_match_records(campaign.id, stage, parsed_data=data)
    db.session.commit()
    recalculate_campaign_gpr(campaign.id, skip_backfill=True)

    return {
        'success': True,
        'region': region_slug,
        'stage_key': stage_key,
        'is_confirmed': False,
        'message': f"Đã mở khóa thành công khu vực {region_slug.upper()}."
    }


def unlock_stage_tournament(campaign_id: int, stage_key: str) -> Dict[str, Any]:
    """Explicitly unlock a locked international tournament."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, stage_key)
    if not stage:
        raise ValueError(f"Stage {stage_key} not found")

    data = json.loads(stage.stage_data) if stage.stage_data else {}
    res = data.get('result', {}) if 'result' in data else data
    res['is_confirmed'] = False

    if stage.status == 'completed':
        stage.status = 'in_progress'
        stage.completed_at = None

    stage_order = [
        'open_qualifier', 'kickoff', 'master',
        'oq_stage1', 'stage1', 'ewc_qualifier',
        'gauntlet', 'ewc',
        'oq_stage2', 'stage2', 'champion', 'season_summary'
    ]
    if stage_key in stage_order and campaign.current_stage in stage_order:
        if stage_order.index(campaign.current_stage) > stage_order.index(stage_key):
            campaign.current_stage = stage_key

    stage.stage_data = json.dumps(data)
    sync_stage_match_records(campaign.id, stage, parsed_data=data)
    db.session.commit()
    recalculate_campaign_gpr(campaign.id, skip_backfill=True)

    return {
        'success': True,
        'stage_key': stage_key,
        'is_confirmed': False,
        'message': f"Đã mở khóa thành công giải đấu {stage_key.upper()}."
    }

def get_open_qualifier_data(campaign_id: int, year: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """Retrieve full Open Qualifier data for all regions in a campaign (supports historical year replay).
    Auto-initializes current year's uninitialized regions with Swiss Round 1 matches.
    """
    campaign = get_campaign(campaign_id)
    target_year = year or (campaign.current_year if campaign else None)
    stage = get_stage_record(campaign_id, 'open_qualifier', year=target_year)
    if not stage or not stage.stage_data:
        return None
    try:
        data = json.loads(stage.stage_data)
    except Exception:
        data = {'regions': {}}

    is_current = campaign and target_year == campaign.current_year
    regions = data.get('regions', {})
    if is_current and any(r not in regions for r in ['pacific', 'americas', 'emea', 'china']):
        data = init_campaign_open_qualifier(campaign_id)
    if campaign and is_current:
        heal_stage_regional_state(campaign, stage, 'open_qualifier', data)
    return data


def _check_and_finalize_oq_regions(campaign: Campaign, stage: CampaignStage, data: Dict[str, Any], auto_confirm: bool = True):
    """Helper to update dynamic ratings and advance campaign if all 4 regions are finished."""
    all_regions = ['pacific', 'americas', 'emea', 'china']
    club_states = {cs.club_id: cs for cs in CampaignClubState.query.filter_by(campaign_id=campaign.id).all()}

    for r_slug in all_regions:
        reg_res = data.get('regions', {}).get(r_slug)
        if reg_res:
            is_done, _ = is_stage_region_actually_completed('open_qualifier', reg_res)
            if is_done and (reg_res.get('status') == 'completed' or reg_res.get('matches_completed')):
                reg_res['matches_completed'] = True
                if auto_confirm:
                    reg_res['is_confirmed'] = True

            if reg_res.get('is_confirmed') and not reg_res.get('ratings_awarded'):
                qual_ids = {t['id'] for t in reg_res.get('qualified_teams', [])}
                for cid in qual_ids:
                    if cid in club_states:
                        club_states[cid].story_rating = min(99, club_states[cid].story_rating + 2)
                for s in reg_res.get('swiss_standings', []):
                    cid = s['club_id']
                    if s['wins'] == 0 and cid in club_states:
                        club_states[cid].story_rating = max(60, club_states[cid].story_rating - 1)
                reg_res['ratings_awarded'] = True

    stage.stage_data = json.dumps(data)

    if auto_confirm and all(data.get('regions', {}).get(r, {}).get('status') == 'completed' for r in all_regions):
        for r in all_regions:
            data.get('regions', {}).get(r, {})['is_confirmed'] = True
        stage.status = 'completed'
        stage.completed_at = datetime.now(timezone.utc)
        record_stage_placements(campaign.id, 'open_qualifier', year=stage.year)
        recalculate_campaign_global_elo(campaign.id, year=stage.year, persist=True, commit=False)
        _advance_campaign_to_next_stage(campaign, 'open_qualifier', data)
    else:
        recalculate_campaign_global_elo(campaign.id, year=stage.year, persist=True, commit=False)


def resolve_oq_match(campaign_id: int, region_slug: str, match_id: str,
                     winner_id: Optional[int] = None,
                     maps: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Resolve an Open Qualifier match by manual input or single simulation roll."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'open_qualifier')
    if not stage:
        raise ValueError("Open Qualifier stage not found")

    data = json.loads(stage.stage_data) if stage.stage_data else {'regions': {}}
    if region_slug not in data.get('regions', {}):
        init_campaign_open_qualifier(campaign_id)
        db.session.refresh(stage)
        data = json.loads(stage.stage_data)

    reg_data = data['regions'][region_slug]
    club_states = CampaignClubState.query.filter_by(campaign_id=campaign_id).all()
    rating_lookup = {cs.club_id: cs.roster_base_rating for cs in club_states}
    form_lookup = {cs.club_id: cs.form_modifier for cs in club_states}

    resolved = resolve_open_qualifier_match(
        reg_data, match_id,
        winner_id=winner_id,
        maps=maps,
        rating_lookup=rating_lookup,
        form_lookup=form_lookup,
    )

    _check_and_finalize_oq_regions(campaign, stage, data)
    db.session.commit()
    return {'match': resolved, 'region_data': reg_data}


def sim_oq_round(campaign_id: int, region_slug: str, auto_confirm: bool = True) -> Dict[str, Any]:
    """Simulate all current playable pending matches in the active round of a region."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'open_qualifier')
    if not stage:
        raise ValueError("Open Qualifier stage not found")

    data = json.loads(stage.stage_data) if stage.stage_data else {'regions': {}}
    if region_slug not in data.get('regions', {}):
        init_campaign_open_qualifier(campaign_id)
        db.session.refresh(stage)
        data = json.loads(stage.stage_data)

    reg_data = data['regions'][region_slug]
    club_states = CampaignClubState.query.filter_by(campaign_id=campaign_id).all()
    rating_lookup = {cs.club_id: cs.roster_base_rating for cs in club_states}
    form_lookup = {cs.club_id: cs.form_modifier for cs in club_states}

    sim_count = sim_open_qualifier_round(reg_data, rating_lookup=rating_lookup, form_lookup=form_lookup)

    _check_and_finalize_oq_regions(campaign, stage, data, auto_confirm=auto_confirm)
    db.session.commit()
    return {'sim_count': sim_count, 'region_data': reg_data}


def sim_oq_region(campaign_id: int, region_slug: str, auto_confirm: bool = True) -> Dict[str, Any]:
    """Simulate all remaining matches for a single region until completed."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'open_qualifier')
    if not stage:
        raise ValueError("Open Qualifier stage not found")

    data = json.loads(stage.stage_data) if stage.stage_data else {'regions': {}}
    if region_slug not in data.get('regions', {}):
        init_campaign_open_qualifier(campaign_id)
        db.session.refresh(stage)
        data = json.loads(stage.stage_data)

    reg_data = data['regions'][region_slug]
    club_states = CampaignClubState.query.filter_by(campaign_id=campaign_id).all()
    rating_lookup = {cs.club_id: cs.roster_base_rating for cs in club_states}
    form_lookup = {cs.club_id: cs.form_modifier for cs in club_states}

    sim_open_qualifier_remaining(reg_data, rating_lookup=rating_lookup, form_lookup=form_lookup)

    _check_and_finalize_oq_regions(campaign, stage, data, auto_confirm=auto_confirm)
    db.session.commit()
    return {'region_data': reg_data}


def run_open_qualifier_stage(campaign_id: int, region_slug: Optional[str] = None,
                             auto_confirm: bool = True) -> Dict[str, Any]:
    """Execute Open Qualifier simulation for one region or all regions (backward compatible)."""
    regions_to_run = [region_slug] if region_slug else ['pacific', 'americas', 'emea', 'china']
    results_summary = {}

    for r_slug in regions_to_run:
        res = sim_oq_region(campaign_id, r_slug, auto_confirm=auto_confirm)
        r_data = res['region_data']
        results_summary[r_slug] = {
            'qualified_teams': r_data.get('qualified_teams', []),
            'total_matches': r_data.get('total_matches_count', 43),
        }
    return results_summary


def _get_prev_champions_qualifiers_map(campaign_id: int, year: Optional[int]) -> Dict[str, Dict[int, Dict[str, Any]]]:
    """Retrieve Year (N-1) regional Bye priority map for Kickoff Upper Quarterfinals (up-qt).

    Cách 2 (VCT Global Elo cuối mùa trước):
    - Xếp hạng toàn bộ đội trong từng khu vực theo Global Elo cuối mùa (year - 1, sau Champions).
    - Non-Partner bắt buộc phải tham dự & vượt qua Open Qualifier năm mới mới xuất hiện trong
      danh sách Kickoff để nhận quyền ưu tiên up-qt; đội Non-Partner rớt OQ sẽ tự động bị bỏ qua
      và suất Bye đẩy xuống đội có Elo cuối mùa trước cao kế tiếp đang góp mặt ở Kickoff.
    - Fallback sang champ_roster['champions_seed'] chỉ dùng cho unit test mock không có dữ liệu trận đấu.
    """
    result = {'pacific': {}, 'americas': {}, 'emea': {}, 'china': {}}
    if not year or int(year) <= 1:
        return result

    prev_year = int(year) - 1
    prev_stages = CampaignStage.query.filter_by(campaign_id=campaign_id, year=prev_year).all()
    if not prev_stages:
        return result

    prev_replay = _compute_season_global_elo_state(
        campaign_id, target_year=prev_year, max_stage_cutoff='champion'
    )
    ranked_standings = prev_replay.get('standings', [])
    elo_ranked = (
        build_elo_snapshot_ranked(ranked_standings, h2h_matrix=prev_replay.get('h2h_matrix'))
        if ranked_standings else []
    )
    has_elo_history = any(
        abs(float(r.get('exact_elo', DEFAULT_BASE_ELO)) - DEFAULT_BASE_ELO) > 1e-6
        or int(r.get('wins') or 0) > 0
        or int(r.get('losses') or 0) > 0
        for r in elo_ranked
    )
    if not has_elo_history:
        hof_stage = CampaignStage.query.filter_by(
            campaign_id=campaign_id, year=prev_year, stage_key=f'hof_year_{prev_year}'
        ).first()
        if hof_stage and hof_stage.stage_data:
            try:
                snap = json.loads(hof_stage.stage_data).get('global_elo_snapshot')
                if isinstance(snap, list) and snap:
                    elo_ranked = snap
                    has_elo_history = any(
                        abs(float(r.get('exact_elo', DEFAULT_BASE_ELO)) - DEFAULT_BASE_ELO) > 1e-6
                        or int(r.get('wins') or 0) > 0
                        or int(r.get('losses') or 0) > 0
                        for r in elo_ranked
                    )
            except Exception:
                pass

    clubs_by_id = {c.id: c for c in Club.query.options(joinedload(Club.region)).all()}
    if has_elo_history and elo_ranked:
        reg_ranks = {'pacific': 0, 'americas': 0, 'emea': 0, 'china': 0}
        for row in elo_ranked:
            cid = _extract_team_id(row)
            if not cid:
                continue
            reg = row.get('region_slug') or row.get('region')
            if not reg and cid in clubs_by_id and clubs_by_id[cid].region:
                reg = clubs_by_id[cid].region.slug
            if reg not in result:
                continue
            reg_ranks[reg] += 1
            reg_rank = reg_ranks[reg]
            result[reg][cid] = {
                'champions_seed': reg_rank,
                'prev_elo_rank': reg_rank,
                'prev_season_elo': float(row.get('exact_elo', row.get('global_elo', DEFAULT_BASE_ELO))),
                'slot_type': f"Elo Mùa {prev_year} #{reg_rank}",
            }
        return result

    prev_champ_stage = CampaignStage.query.filter_by(
        campaign_id=campaign_id, year=prev_year, stage_key='champion'
    ).first()

    if prev_champ_stage and prev_champ_stage.stage_data:
        try:
            champ_data = json.loads(prev_champ_stage.stage_data)
            champ_roster = champ_data.get('roster', [])
            for t in champ_roster:
                cid = t.get('id') or t.get('club_id')
                if not cid:
                    continue
                cid = int(cid)
                reg = t.get('region_slug') or t.get('region')
                if not reg and cid in clubs_by_id and clubs_by_id[cid].region:
                    reg = clubs_by_id[cid].region.slug
                if reg in result:
                    result[reg][cid] = {
                        'champions_seed': t.get('champions_seed') or t.get('regional_seed') or 4,
                        'slot_type': t.get('slot_type', 'Champions Qualifier'),
                    }
        except Exception:
            pass
    return result


def _extract_team_id(team_obj: Any) -> Optional[int]:
    """Return canonical club id from a team dict or integer id."""
    if isinstance(team_obj, dict):
        tid = team_obj.get('id') or team_obj.get('club_id')
        return int(tid) if tid else None
    if isinstance(team_obj, (int, str)) and str(team_obj).isdigit():
        return int(team_obj)
    return None


def _is_prereq_stage_ready(campaign_id: int, year: Optional[int], stage_key: str) -> bool:
    """Return True only when a prerequisite stage has completed (status, locked snapshot, or all 4 regions)."""
    if not year:
        return False
    prereq = get_stage_record(campaign_id, stage_key, year=year)
    if not prereq:
        return False
    if prereq.status == 'completed':
        return True
    if not prereq.stage_data:
        return False
    try:
        pdata = json.loads(prereq.stage_data)
    except Exception:
        return False
    if stage_key == 'stage2':
        s2_alloc = pdata.get('champions_allocation')
        if isinstance(s2_alloc, dict) and s2_alloc.get('snapshot_locked'):
            return True
    reg_map = (
        pdata.get('regions')
        if stage_key in ('open_qualifier', 'oq_stage1', 'oq_stage2', 'ewc_qualifier')
        else pdata.get('regional_results')
    )
    if isinstance(reg_map, dict) and all(r in reg_map for r in ('pacific', 'americas', 'emea', 'china')):
        return all(
            reg_map[r].get('status') == 'completed' or reg_map[r].get('matches_completed')
            for r in ('pacific', 'americas', 'emea', 'china')
        )
    return False


def _sync_unconfirmed_regional_results(
    stage_record: CampaignStage,
    curr_data: Dict[str, Any],
    regions_key: str,
    rosters_by_region: Dict[str, List[Dict[str, Any]]],
    fresh_states_by_region: Dict[str, Dict[str, Any]],
) -> None:
    """Rebuild unconfirmed regional bracket states if participant rosters changed before confirmation."""
    reg_map = curr_data.setdefault(regions_key, {})
    for r_slug, fresh_state in fresh_states_by_region.items():
        existing = reg_map.get(r_slug)
        if not existing:
            reg_map[r_slug] = fresh_state
            continue
        if stage_record.status == 'completed' or existing.get('is_confirmed'):
            continue
        existing_list = existing.get('teams') or existing.get('participants') or []
        existing_ids = {_extract_team_id(t) for t in existing_list if _extract_team_id(t)}
        target_ids = {_extract_team_id(t) for t in rosters_by_region.get(r_slug, []) if _extract_team_id(t)}
        if target_ids and existing_ids != target_ids:
            reg_map[r_slug] = fresh_state


def _tournament_result_matches_roster(
    res: Optional[Dict[str, Any]],
    roster: List[Dict[str, Any]],
    expected_len: int,
) -> bool:
    """Return True when an international tournament result matches the exact expected roster club IDs."""
    if not isinstance(res, dict) or not res or len(roster) != expected_len:
        return False
    roster_ids = {_extract_team_id(t) for t in roster if _extract_team_id(t)}
    res_ids = {_extract_team_id(t) for t in (res.get('teams') or []) if _extract_team_id(t)}
    return len(roster_ids) == expected_len and res_ids == roster_ids


def _champion_result_matches_roster(res: Optional[Dict[str, Any]], roster: List[Dict[str, Any]]) -> bool:
    """Verify Champions result matches both all 32 team IDs and exact Stage 1/2/3 entry tiers."""
    if not isinstance(res, dict) or not res.get('swiss_stages'):
        return False
    if not _tournament_result_matches_roster(res, roster, 32):
        return False

    s1_expected = {_extract_team_id(t) for t in roster if t.get('entry_stage') == 'stage1'}
    s2_expected = {_extract_team_id(t) for t in roster if t.get('entry_stage') == 'stage2'}
    s3_expected = {_extract_team_id(t) for t in roster if t.get('entry_stage') == 'stage3'}
    s1_expected.discard(None)
    s2_expected.discard(None)
    s3_expected.discard(None)

    if len(s1_expected) == 16:
        res_s1 = {_extract_team_id(t) for t in (res.get('stage1_teams') or [])}
        sw1_teams = {_extract_team_id(t) for t in ((res.get('swiss_stages', {}).get('swiss_1') or {}).get('teams') or [])}
        res_s1.discard(None)
        sw1_teams.discard(None)
        if res_s1 != s1_expected or sw1_teams != s1_expected:
            return False

    if len(s2_expected) == 8:
        if res.get('waiting_stage2'):
            w2 = {_extract_team_id(t) for t in res.get('waiting_stage2', [])}
            w2.discard(None)
            if w2 != s2_expected:
                return False
        elif (res.get('swiss_stages', {}).get('swiss_2') or {}).get('teams'):
            sw2 = {_extract_team_id(t) for t in res['swiss_stages']['swiss_2']['teams']}
            sw2.discard(None)
            if not s2_expected.issubset(sw2):
                return False

    if len(s3_expected) == 8:
        if res.get('waiting_stage3'):
            w3 = {_extract_team_id(t) for t in res.get('waiting_stage3', [])}
            w3.discard(None)
            if w3 != s3_expected:
                return False
        elif (res.get('swiss_stages', {}).get('swiss_3') or {}).get('teams'):
            sw3 = {_extract_team_id(t) for t in res['swiss_stages']['swiss_3']['teams']}
            sw3.discard(None)
            if not s3_expected.issubset(sw3):
                return False

    return True


def _clear_stage_match_records(campaign_id: int, year: int, stage_key: str) -> None:
    """Remove persisted CampaignMatchRecord rows before replacing a stale unconfirmed stage result."""
    CampaignMatchRecord.query.filter_by(
        campaign_id=campaign_id,
        year=year,
        stage_key=stage_key,
    ).delete(synchronize_session=False)


def _prepare_kickoff_stage(campaign: Campaign, oq_regions_data: Dict[str, Any]):
    """Assemble 12 Kickoff teams per region (8 Partners + 4 Open Qualifiers)."""
    kickoff_stage = CampaignStage.query.filter_by(
        campaign_id=campaign.id, year=campaign.current_year, stage_key='kickoff'
    ).first()

    kickoff_rosters = {}
    clubs_by_id = {c.id: c for c in Club.query.all()}
    prev_champs_map = _get_prev_champions_qualifiers_map(campaign.id, campaign.current_year)

    for r_slug in ['pacific', 'americas', 'emea', 'china']:
        reg_champs = prev_champs_map.get(r_slug, {})

        # 8 Partner teams
        partner_states = CampaignClubState.query.filter_by(
            campaign_id=campaign.id, is_partner=True
        ).join(Club).join(Region).filter(Region.slug == r_slug).all()

        partner_teams = []
        for cs in partner_states:
            cid = cs.club.id
            is_prev_champ = cid in reg_champs
            champ_info = reg_champs.get(cid, {})
            partner_teams.append({
                'id': cid,
                'name': cs.club.name,
                'short_code': cs.club.short_code,
                'logo_url': cs.club.logo_url or (clubs_by_id.get(cid).logo_url if cid in clubs_by_id else ''),
                'story_rating': cs.story_rating,
                'effective_rating': cs.effective_rating,
                'is_partner': True,
                'entry_source': (
                    f"Partner ({champ_info['slot_type']})"
                    if champ_info.get('prev_elo_rank')
                    else (f"Champions Seed #{champ_info.get('champions_seed')}" if is_prev_champ else 'Partner Direct Entry')
                ),
                'prev_champions_qualified': is_prev_champ,
                'prev_champions_seed': champ_info.get('champions_seed') if is_prev_champ else None,
                'prev_elo_rank': champ_info.get('prev_elo_rank') if is_prev_champ else None,
                'prev_season_elo': champ_info.get('prev_season_elo') if is_prev_champ else None,
            })

        # 4 Qualified teams from Open Qualifier
        oq_qualifiers = oq_regions_data.get(r_slug, {}).get('qualified_teams', [])
        qual_teams = []
        for idx, t in enumerate(oq_qualifiers):
            cid = t.get('id') or t.get('club_id')
            is_prev_champ = cid in reg_champs
            champ_info = reg_champs.get(cid, {})
            qual_teams.append({
                'id': cid,
                'name': t['name'],
                'short_code': t['short_code'],
                'logo_url': t.get('logo_url') or (clubs_by_id.get(cid).logo_url if cid in clubs_by_id else ''),
                'story_rating': t.get('story_rating', 80),
                'effective_rating': t.get('effective_rating', t.get('story_rating', 80)),
                'is_partner': False,
                'oq_seed': idx + 1,
                'entry_source': (
                    f"Open Qualifier Seed #{idx + 1} ({champ_info['slot_type']})"
                    if champ_info.get('prev_elo_rank')
                    else (
                        f"Open Qualifier Seed #{idx + 1} (Champions Seed #{champ_info.get('champions_seed')})"
                        if is_prev_champ else f'Open Qualifier Seed #{idx + 1}'
                    )
                ),
                'prev_champions_qualified': is_prev_champ,
                'prev_champions_seed': champ_info.get('champions_seed') if is_prev_champ else None,
                'prev_elo_rank': champ_info.get('prev_elo_rank') if is_prev_champ else None,
                'prev_season_elo': champ_info.get('prev_season_elo') if is_prev_champ else None,
            })

        kickoff_rosters[r_slug] = partner_teams + qual_teams

    regional_results = {}
    for r_slug in ['pacific', 'americas', 'emea', 'china']:
        regional_results[r_slug] = init_kickoff_region_state(r_slug, kickoff_rosters[r_slug])

    if not kickoff_stage:
        kickoff_stage = CampaignStage(
            campaign_id=campaign.id,
            year=campaign.current_year,
            stage_key='kickoff',
            stage_name=f'VCT Kickoff {campaign.current_year}',
            status='pending',
            stage_data=json.dumps({'rosters': kickoff_rosters, 'regional_results': regional_results}),
        )
        db.session.add(kickoff_stage)
    else:
        current_data = json.loads(kickoff_stage.stage_data) if kickoff_stage.stage_data else {}
        current_data['rosters'] = kickoff_rosters
        _sync_unconfirmed_regional_results(kickoff_stage, current_data, 'regional_results', kickoff_rosters, regional_results)
        kickoff_stage.stage_data = json.dumps(current_data)


# ─────────────────────────────────────────────────────────────────────────────
# VCT Kickoff Stage Execution & Interactive Match Resolving
# ─────────────────────────────────────────────────────────────────────────────

def get_kickoff_data(campaign_id: int, year: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """Retrieve full Kickoff data for all regions in a campaign.
    Ensures that regional_results is initialized with interactive states.
    """
    stage = get_stage_record(campaign_id, 'kickoff', year=year)
    if not stage or not stage.stage_data:
        return None
    data = json.loads(stage.stage_data)

    if 'regional_results' not in data:
        data['regional_results'] = {}

    rosters = data.get('rosters', {})
    updated = False
    for r_slug in ['pacific', 'americas', 'emea', 'china']:
        if r_slug in rosters and (r_slug not in data['regional_results'] or not data['regional_results'][r_slug].get('matches')):
            data['regional_results'][r_slug] = init_kickoff_region_state(r_slug, rosters[r_slug])
            updated = True
        elif r_slug in rosters and r_slug in data['regional_results']:
            # Reseed self-healing for pending/unplayed brackets that lack prev_champions_qualified flags
            reg_res = data['regional_results'][r_slug]
            comp_count = len(reg_res.get('completed_dict', {}))
            if comp_count == 0 and stage.year and stage.year > 2026:
                r_roster = rosters[r_slug]
                has_champ_flag = any('prev_champions_qualified' in t for t in r_roster)
                if not has_champ_flag:
                    prev_champs = _get_prev_champions_qualifiers_map(campaign_id, stage.year).get(r_slug, {})
                    if prev_champs:
                        for t in r_roster:
                            cid = t.get('id') or t.get('club_id')
                            if cid in prev_champs:
                                champ_info = prev_champs[cid]
                                t['prev_champions_qualified'] = True
                                t['prev_champions_seed'] = champ_info['champions_seed']
                                if champ_info.get('prev_elo_rank'):
                                    t['prev_elo_rank'] = champ_info['prev_elo_rank']
                                    t['prev_season_elo'] = champ_info.get('prev_season_elo')
                                    if t.get('is_partner'):
                                        t['entry_source'] = f"Partner ({champ_info['slot_type']})"
                                    else:
                                        oq_s = t.get('oq_seed') or '?'
                                        t['entry_source'] = f"Open Qualifier Seed #{oq_s} ({champ_info['slot_type']})"
                            else:
                                t['prev_champions_qualified'] = False
                        data['regional_results'][r_slug] = init_kickoff_region_state(r_slug, r_roster)
                        updated = True

    if updated:
        stage.stage_data = json.dumps(data)
        db.session.commit()

    # Hydrate logo_urls for all teams in rosters, matches, standings, master_qualifiers/major_qualifiers
    club_logos = {c.id: c.logo_url for c in Club.query.all()}
    def _hydrate_team(t):
        if isinstance(t, dict):
            raw_id = t.get('id') or t.get('club_id')
            if raw_id is not None:
                try:
                    tid = int(raw_id)
                    if tid in club_logos and club_logos[tid]:
                        t['logo_url'] = club_logos[tid]
                except (ValueError, TypeError):
                    pass

    for r_slug, r_roster in rosters.items():
        if isinstance(r_roster, list):
            for t in r_roster:
                _hydrate_team(t)

    for r_slug, reg_d in data.get('regional_results', {}).items():
        if isinstance(reg_d, dict):
            for m in reg_d.get('matches', []):
                if isinstance(m, dict):
                    _hydrate_team(m.get('team_a'))
                    _hydrate_team(m.get('team_b'))
                    _hydrate_team(m.get('winner'))
                    _hydrate_team(m.get('loser'))
            for s in reg_d.get('standings', []):
                if isinstance(s, dict):
                    _hydrate_team(s.get('team'))
            for q in reg_d.get('major_qualifiers', []):
                _hydrate_team(q)
            for q in reg_d.get('master_qualifiers', []):
                _hydrate_team(q)
            _hydrate_team(reg_d.get('champion'))
            _hydrate_team(reg_d.get('runner_up'))

    campaign = get_campaign(campaign_id)
    if campaign:
        heal_stage_regional_state(campaign, stage, 'kickoff', data)

    return data


def _check_and_finalize_kickoff_regions(campaign: Campaign, stage: CampaignStage, data: Dict[str, Any], auto_confirm: bool = True):
    """Award CP, story ratings, and advance campaign when all 4 Kickoff regions complete."""
    all_regions = ['pacific', 'americas', 'emea', 'china']
    club_states = {cs.club_id: cs for cs in CampaignClubState.query.filter_by(campaign_id=campaign.id).all()}

    for r_slug in all_regions:
        reg_data = data.get('regional_results', {}).get(r_slug)
        if reg_data:
            is_done, _ = is_stage_region_actually_completed('kickoff', reg_data)
            if is_done and (reg_data.get('status') == 'completed' or reg_data.get('matches_completed')):
                reg_data['matches_completed'] = True
                if auto_confirm:
                    reg_data['is_confirmed'] = True

            if reg_data.get('is_confirmed') and not reg_data.get('rewards_awarded'):
                _award_kickoff_region_rewards(campaign.id, reg_data, club_states)
                reg_data['rewards_awarded'] = True

    stage.stage_data = json.dumps(data)

    if auto_confirm and all(data.get('regional_results', {}).get(r, {}).get('status') == 'completed' for r in all_regions):
        stage.status = 'completed'
        stage.completed_at = datetime.now(timezone.utc)
        record_stage_placements(campaign.id, 'kickoff', year=stage.year)
        recalculate_campaign_global_elo(campaign.id, year=stage.year, persist=True, commit=False)
        _advance_campaign_to_next_stage(campaign, 'kickoff', data)
    else:
        recalculate_campaign_global_elo(campaign.id, year=stage.year, persist=True, commit=False)


def resolve_ko_match(campaign_id: int, region_slug: str, match_id: str,
                     winner_id: Optional[int] = None,
                     maps: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Resolve a single Kickoff match by manual input or single simulation roll."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'kickoff')
    if not stage:
        raise ValueError("Kickoff stage not found")

    data = get_kickoff_data(campaign_id)
    if not data or 'regional_results' not in data or region_slug not in data['regional_results']:
        raise ValueError(f"Kickoff data for {region_slug} not initialized")

    reg_data = data['regional_results'][region_slug]
    club_states = CampaignClubState.query.filter_by(campaign_id=campaign_id).all()
    rating_lookup = {cs.club_id: cs.roster_base_rating for cs in club_states}
    form_lookup = {cs.club_id: cs.form_modifier for cs in club_states}

    resolved = resolve_kickoff_match(
        reg_data, match_id,
        winner_id=winner_id,
        maps=maps,
        rating_lookup=rating_lookup,
        form_lookup=form_lookup,
    )

    _check_and_finalize_kickoff_regions(campaign, stage, data)
    db.session.commit()
    return {'match': resolved, 'region_data': reg_data}


def sim_ko_round(campaign_id: int, region_slug: str, auto_confirm: bool = True) -> Dict[str, Any]:
    """Simulate all currently playable pending matches in the active round/wave."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'kickoff')
    if not stage:
        raise ValueError("Kickoff stage not found")

    data = get_kickoff_data(campaign_id)
    reg_data = data['regional_results'][region_slug]

    club_states = CampaignClubState.query.filter_by(campaign_id=campaign_id).all()
    rating_lookup = {cs.club_id: cs.roster_base_rating for cs in club_states}
    form_lookup = {cs.club_id: cs.form_modifier for cs in club_states}

    sim_count = sim_kickoff_round(reg_data, rating_lookup=rating_lookup, form_lookup=form_lookup)

    _check_and_finalize_kickoff_regions(campaign, stage, data, auto_confirm=auto_confirm)
    db.session.commit()
    return {'sim_count': sim_count, 'region_data': reg_data}


def sim_ko_region(campaign_id: int, region_slug: str, auto_confirm: bool = True) -> Dict[str, Any]:
    """Simulate all remaining matches for a single Kickoff region until completed."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'kickoff')
    if not stage:
        raise ValueError("Kickoff stage not found")

    data = get_kickoff_data(campaign_id)
    reg_data = data['regional_results'][region_slug]

    club_states = CampaignClubState.query.filter_by(campaign_id=campaign_id).all()
    rating_lookup = {cs.club_id: cs.roster_base_rating for cs in club_states}
    form_lookup = {cs.club_id: cs.form_modifier for cs in club_states}

    sim_kickoff_remaining(reg_data, rating_lookup=rating_lookup, form_lookup=form_lookup)

    _check_and_finalize_kickoff_regions(campaign, stage, data, auto_confirm=auto_confirm)
    db.session.commit()
    return {'region_data': reg_data}


def run_kickoff_stage(campaign_id: int, region_slug: Optional[str] = None,
                      manual_overrides: Optional[Dict[str, Any]] = None,
                      auto_confirm: bool = True) -> Dict[str, Any]:
    """Execute Kickoff simulation (22 matches per region) for one or all regions."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'kickoff')
    if not stage:
        raise ValueError("Kickoff stage not initialized yet. Please complete Open Qualifier first.")

    data = get_kickoff_data(campaign_id)
    if 'manual_overrides' not in data:
        data['manual_overrides'] = {}

    regions_to_run = [region_slug] if region_slug else ['pacific', 'americas', 'emea', 'china']
    summary_results = {}

    for r_slug in regions_to_run:
        roster = data.get('rosters', {}).get(r_slug, [])
        if len(roster) != 12:
            raise ValueError(f"Roster for {r_slug} Kickoff does not have 12 teams")

        states = {cs.club_id: cs for cs in CampaignClubState.query.filter_by(campaign_id=campaign_id).all()}
        for t in roster:
            c_id = t['id']
            if c_id in states:
                t['story_rating'] = states[c_id].story_rating
                t['player_bonus'] = states[c_id].player_bonus or 0
                t['roster_base_rating'] = states[c_id].roster_base_rating
                t['form_modifier'] = states[c_id].form_modifier
                t['effective_rating'] = states[c_id].effective_rating

        rating_lookup = {t['id']: t.get('roster_base_rating') or t['story_rating'] for t in roster}
        form_lookup = {t['id']: t['form_modifier'] for t in roster}

        existing_overrides = data['manual_overrides'].get(r_slug, {})
        if manual_overrides and region_slug == r_slug:
            existing_overrides.update(manual_overrides)
        data['manual_overrides'][r_slug] = existing_overrides

        sim_res = simulate_kickoff_tournament(
            r_slug, roster,
            rating_lookup=rating_lookup,
            form_lookup=form_lookup,
            manual_overrides=existing_overrides
        )
        sim_res['matches_completed'] = True
        if auto_confirm:
            sim_res['is_confirmed'] = True
            cp_awards = []
            for s in sim_res['standings']:
                cp_awards.append({
                    'club_id': s['club_id'],
                    'rank': s['rank'],
                })
            award_stage_cp(campaign_id, 'kickoff', cp_awards)
        else:
            sim_res['is_confirmed'] = False

        data['regional_results'][r_slug] = sim_res

        summary_results[r_slug] = {
            'champion': sim_res['standings'][0]['team'],
            'runner_up': sim_res['standings'][1]['team'],
            'master_qualifiers': sim_res.get('master_qualifiers') or sim_res['major_qualifiers'],
            'major_qualifiers': sim_res['major_qualifiers'],
            'total_matches': sim_res['total_matches_count'],
            'matches_completed': sim_res.get('matches_completed', True),
            'is_confirmed': sim_res.get('is_confirmed', False),
            'matches': sim_res.get('matches'),
            'standings': sim_res.get('standings'),
        }

    stage.stage_data = json.dumps(data)

    all_regions = ['pacific', 'americas', 'emea', 'china']
    if auto_confirm and all(r in data['regional_results'] and data['regional_results'][r].get('status') == 'completed' for r in all_regions):
        for r in all_regions:
            data['regional_results'][r]['is_confirmed'] = True
        stage.status = 'completed'
        stage.completed_at = datetime.now(timezone.utc)
        record_stage_placements(campaign.id, 'kickoff', year=stage.year)
        recalculate_campaign_global_elo(campaign.id, year=stage.year, persist=True, commit=False)
        _advance_campaign_to_next_stage(campaign, 'kickoff', data)
    else:
        recalculate_campaign_global_elo(campaign.id, year=stage.year, persist=True, commit=False)

    db.session.commit()
    return summary_results


def override_kickoff_match(campaign_id: int, region_slug: str, round_name: Optional[str] = None,
                           winner_id: int = None, maps: Optional[List[Dict[str, Any]]] = None,
                           match_id: Optional[str] = None, auto_confirm: bool = False) -> Dict[str, Any]:
    """Force a specific winner / map scores for a Kickoff match and re-simulate the bracket."""
    key = round_name or match_id
    if not key:
        raise ValueError("round_name or match_id is required")
    overrides = {
        key: {
            'winner_id': winner_id,
            'maps': maps or [],
        }
    }
    return run_kickoff_stage(campaign_id, region_slug=region_slug, manual_overrides=overrides, auto_confirm=auto_confirm)


def _award_kickoff_region_rewards(campaign_id: int, reg_data: Dict[str, Any], club_states: Dict[int, CampaignClubState]):
    """Award Championship Points (4/3/2/1) and Story Rating bonuses (+2/+1/+1) for completed Kickoff region."""
    cp_awards = [{'club_id': s['club_id'], 'rank': s['rank']} for s in reg_data.get('standings', [])]
    award_stage_cp(campaign_id, 'kickoff', cp_awards)
    bonuses = (2, 1, 1)
    for idx, q in enumerate((reg_data.get('master_qualifiers') or reg_data.get('major_qualifiers', []))[:3]):
        cid = q.get('id') if isinstance(q, dict) else q
        if cid in club_states:
            club_states[cid].story_rating = min(99, club_states[cid].story_rating + bonuses[idx])


def _apply_masters_rewards(campaign_id: int, stage_key: str, res: Dict[str, Any], club_states: Dict[int, CampaignClubState]):
    """Award CP (paused if Config.ENABLE_CHAMPIONSHIP_POINTS=False) and top-4 Story Rating bonuses for VCT Masters & Gauntlet."""
    rows = res.get('standings') or res.get('final_standings') or []
    cp_awards = []
    for s in rows:
        cid = s.get('club_id') or (s.get('team', {}).get('id') if isinstance(s.get('team'), dict) else None)
        if cid:
            cp_awards.append({'club_id': cid, 'rank': s['rank']})
    award_stage_cp(campaign_id, stage_key, cp_awards)

    rank_bonuses = {1: 5, 2: 3, 3: 2, 4: 1}
    for s in rows:
        cid = s.get('club_id') or (s.get('team', {}).get('id') if isinstance(s.get('team'), dict) else None)
        bonus = rank_bonuses.get(s.get('rank'))
        if cid and bonus and cid in club_states:
            club_states[cid].story_rating = min(99, club_states[cid].story_rating + bonus)


def _prepare_master_stage(campaign: Campaign, kickoff_regional_results: Dict[str, Any]):
    """Assemble 12 teams for VCT Masters: Top 3 per region from Kickoff Triple Elimination."""
    master_stage = CampaignStage.query.filter_by(
        campaign_id=campaign.id, year=campaign.current_year, stage_key='master'
    ).first()

    states = {cs.club_id: cs for cs in CampaignClubState.query.filter_by(campaign_id=campaign.id).all()}

    seed_titles = {
        1: 'Kickoff #1 (Nhánh thắng)',
        2: 'Kickoff #2 (Nhánh giữa)',
        3: 'Kickoff #3 (Nhánh thua)',
    }
    master_roster = []
    for r_slug in ['pacific', 'americas', 'emea', 'china']:
        reg_res = kickoff_regional_results.get(r_slug, {})
        qualifiers = reg_res.get('master_qualifiers') or reg_res.get('major_qualifiers') or []
        for idx, q in enumerate(qualifiers[:3], start=1):
            c_id = q['id'] if 'id' in q else q.get('club_id')
            cs = states.get(c_id)
            master_roster.append({
                'id': c_id,
                'name': q.get('name'),
                'short_code': q.get('short_code'),
                'region_slug': r_slug,
                'region': r_slug,
                'regional_seed': q.get('regional_seed') or idx,
                'title': f"{r_slug.upper()} {seed_titles.get(idx, f'Kickoff #{idx}')}",
                'story_rating': cs.story_rating if cs else q.get('story_rating', 80),
                'player_bonus': (cs.player_bonus or 0) if cs else 0,
                'roster_base_rating': cs.roster_base_rating if cs else q.get('story_rating', 80),
                'form_modifier': cs.form_modifier if cs else 0,
                'effective_rating': cs.effective_rating if cs else 80,
                'logo_url': cs.club.logo_url if cs and cs.club else q.get('logo_url'),
            })

    hosts = get_season_hosts(campaign.id, campaign.current_year)
    master_host = hosts.get('master')
    master_city = master_host['city_name'] if master_host else 'Tokyo'
    st_name = f'VCT Masters {master_city} {campaign.current_year}'
    t_label = f'VCT Masters {master_city}'

    initial_result = (
        init_master_state(master_roster, tournament_name=st_name, tournament_label=t_label)
        if len(master_roster) == 12 else None
    )

    if not master_stage:
        master_stage = CampaignStage(
            campaign_id=campaign.id,
            year=campaign.current_year,
            stage_key='master',
            stage_name=st_name,
            status='pending',
            stage_data=json.dumps({'roster': master_roster, 'result': initial_result, 'host_city': master_host}),
        )
        db.session.add(master_stage)
    else:
        m_data = json.loads(master_stage.stage_data) if master_stage.stage_data else {}
        m_data['roster'] = master_roster
        existing_res = m_data.get('result')
        if (
            not existing_res
            or (
                initial_result
                and master_stage.status != 'completed'
                and not existing_res.get('is_confirmed')
                and not existing_res.get('rewards_awarded')
                and not _tournament_result_matches_roster(existing_res, master_roster, 12)
            )
        ):
            _clear_stage_match_records(campaign.id, campaign.current_year, 'master')
            m_data['result'] = initial_result
        if 'host_city' not in m_data or not m_data['host_city']:
            m_data['host_city'] = master_host
        master_stage.stage_name = st_name
        master_stage.stage_data = json.dumps(m_data)


# ─────────────────────────────────────────────────────────────────────────────
# VCT Masters (12 Teams) Stage Execution & Interactive Resolving
# ─────────────────────────────────────────────────────────────────────────────

def get_master_data(campaign_id: int, year: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """Retrieve full VCT Masters data (12 teams, matches, standings) for a campaign."""
    stage = get_stage_record(campaign_id, 'master', year=year) or get_stage_record(campaign_id, 'major', year=year)
    if not stage or not stage.stage_data:
        return None
    data = json.loads(stage.stage_data)
    roster = data.get('roster', [])

    if 'host_city' not in data or not data['host_city']:
        hosts = get_season_hosts(campaign_id, stage.year)
        data['host_city'] = hosts.get('master')

    city_name = (data.get('host_city') or {}).get('city_name', 'Tokyo')
    t_name = f"VCT Masters {city_name} {stage.year}"
    t_label = f"VCT Masters {city_name}"
    if stage.stage_name != t_name:
        stage.stage_name = t_name

    if (
        roster
        and len(roster) == 12
        and (
            'result' not in data
            or not data['result']
            or not data['result'].get('swiss_matches')
            or (
                stage.status != 'completed'
                and not data['result'].get('is_confirmed')
                and not data['result'].get('rewards_awarded')
                and not _tournament_result_matches_roster(data['result'], roster, 12)
            )
        )
    ):
        _clear_stage_match_records(campaign_id, stage.year, stage.stage_key)
        data['result'] = init_master_state(roster, tournament_name=t_name, tournament_label=t_label)
        stage.stage_data = json.dumps(data)
        db.session.commit()

    campaign = get_campaign(campaign_id)
    if campaign:
        heal_stage_tournament_state(campaign, stage, stage.stage_key, data)

    return data


def _check_and_finalize_master(campaign: Campaign, stage: CampaignStage, data: Dict[str, Any], auto_confirm: bool = True):
    """Award story ratings, record placements, and advance campaign when VCT Masters completes."""
    res = data.get('result')
    if res and (res.get('status') == 'completed' or res.get('matches_completed')):
        res['matches_completed'] = True
        if auto_confirm:
            res['is_confirmed'] = True

        if res.get('is_confirmed') and not res.get('rewards_awarded'):
            club_states = {cs.club_id: cs for cs in CampaignClubState.query.filter_by(campaign_id=campaign.id).all()}
            _apply_masters_rewards(campaign.id, stage.stage_key, res, club_states)
            res['rewards_awarded'] = True

        if auto_confirm:
            stage.status = 'completed'
            stage.completed_at = datetime.now(timezone.utc)
            stage.stage_data = json.dumps(data)
            record_stage_placements(campaign.id, stage.stage_key, year=stage.year)
            recalculate_campaign_global_elo(campaign.id, year=stage.year, persist=True, commit=False)
            _advance_campaign_to_next_stage(campaign, stage.stage_key, data)

    stage.stage_data = json.dumps(data)
    if not (res and auto_confirm and (res.get('status') == 'completed' or res.get('matches_completed'))):
        recalculate_campaign_global_elo(campaign.id, year=stage.year, persist=True, commit=False)


def _sync_intl_stage_ratings(campaign_id: int, res_dict: Dict[str, Any]):
    """Refresh roster_base_rating, player_bonus, story_rating and form_modifier inside an international stage dict."""
    if not res_dict or not isinstance(res_dict, dict):
        return
    states = {cs.club_id: cs for cs in CampaignClubState.query.filter_by(campaign_id=campaign_id).all()}

    def _upd(t_obj):
        if not isinstance(t_obj, dict):
            return
        cid = t_obj.get('id') or t_obj.get('club_id')
        cs = states.get(cid)
        if cs:
            t_obj['story_rating'] = cs.story_rating
            t_obj['player_bonus'] = cs.player_bonus or 0
            t_obj['roster_base_rating'] = cs.roster_base_rating
            t_obj['form_modifier'] = cs.form_modifier
            t_obj['effective_rating'] = cs.effective_rating

    for list_key in (
        'matches', 'playoff_matches', 'swiss_matches', 'group_matches', 'bracket_matches',
        'standings', 'final_standings', 'direct_main_swiss', 'waiting_main_swiss',
        'waiting_stage2', 'waiting_stage3', 'stage1_teams', 'qualifier_teams',
    ):
        for item in res_dict.get(list_key, []):
            if isinstance(item, dict):
                _upd(item.get('team_a'))
                _upd(item.get('team_b'))
                _upd(item.get('team'))
                _upd(item)
    if isinstance(res_dict.get('swiss_stages'), dict):
        for sw_d in res_dict['swiss_stages'].values():
            if isinstance(sw_d, dict):
                for t in sw_d.get('teams', []):
                    _upd(t)
                for m in sw_d.get('matches', []):
                    if isinstance(m, dict):
                        _upd(m.get('team_a'))
                        _upd(m.get('team_b'))
                for s in sw_d.get('standings', []):
                    if isinstance(s, dict):
                        _upd(s.get('team'))
    if isinstance(res_dict.get('playoffs'), dict):
        for t in res_dict['playoffs'].get('seeds', []):
            _upd(t)
        for m in (res_dict['playoffs'].get('matches') or {}).values():
            if isinstance(m, dict):
                _upd(m.get('team_a'))
                _upd(m.get('team_b'))


def _hydrate_v2_result_logos(res: Optional[Dict[str, Any]], roster: Optional[List[Dict[str, Any]]] = None) -> None:
    """Ensure team logo_url fields stay current across v2 Swiss & Playoff result structures."""
    if not res or not isinstance(res, dict):
        return
    club_logos = {c.id: c.logo_url for c in Club.query.all() if c.logo_url}

    def _hyd(t):
        if isinstance(t, dict):
            cid = t.get('id') or t.get('club_id')
            if cid and cid in club_logos:
                t['logo_url'] = club_logos[cid]

    for t in (roster or []):
        _hyd(t)
    for lk in (
        'teams', 'direct_main_swiss', 'waiting_main_swiss', 'qualifier_teams',
        'stage1_teams', 'waiting_stage2', 'waiting_stage3', 'semifinalists',
        'standings', 'final_standings',
    ):
        for item in res.get(lk, []):
            if isinstance(item, dict):
                _hyd(item.get('team'))
                _hyd(item)
    for sw_d in (res.get('swiss_stages') or {}).values():
        if isinstance(sw_d, dict):
            for t in sw_d.get('teams', []):
                _hyd(t)
            for t in sw_d.get('advancing_teams', []):
                _hyd(t)
            for t in sw_d.get('eliminated_teams', []):
                _hyd(t)
            for s in sw_d.get('standings', []):
                _hyd(s.get('team'))
            for m in sw_d.get('matches', []):
                if isinstance(m, dict):
                    _hyd(m.get('team_a'))
                    _hyd(m.get('team_b'))
                    _hyd(m.get('winner'))
                    _hyd(m.get('loser'))
    po = res.get('playoffs') or {}
    for t in po.get('seeds', []):
        _hyd(t)
    for m in (po.get('matches') or {}).values():
        if isinstance(m, dict):
            _hyd(m.get('team_a'))
            _hyd(m.get('team_b'))
            _hyd(m.get('winner'))
            _hyd(m.get('loser'))
    for tk in ('champion', 'runner_up', 'third_place', 'fourth_place'):
        _hyd(res.get(tk))


def resolve_master_match_interactive(campaign_id: int, match_id: str,
                                     winner_id: Optional[int] = None,
                                     maps: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Resolve a single VCT Masters match by manual input or single simulation roll."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'master') or get_stage_record(campaign_id, 'major')
    if not stage:
        raise ValueError("VCT Masters stage not found")

    data = get_master_data(campaign_id)
    master_data = data['result']
    _sync_intl_stage_ratings(campaign_id, master_data)

    resolved = resolve_master_match(master_data, match_id, winner_id=winner_id, maps=maps)

    _check_and_finalize_master(campaign, stage, data)
    db.session.commit()
    return {'match': resolved, 'master_data': master_data}


def sim_master_round_interactive(campaign_id: int, auto_confirm: bool = True) -> Dict[str, Any]:
    """Simulate all currently playable pending matches in the active round/wave of VCT Masters."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'master') or get_stage_record(campaign_id, 'major')
    if not stage:
        raise ValueError("VCT Masters stage not found")

    data = get_master_data(campaign_id)
    master_data = data['result']
    _sync_intl_stage_ratings(campaign_id, master_data)

    sim_count = sim_master_round(master_data)

    _check_and_finalize_master(campaign, stage, data, auto_confirm=auto_confirm)
    db.session.commit()
    return {'sim_count': sim_count, 'master_data': master_data}


def sim_master_tournament_interactive(campaign_id: int, auto_confirm: bool = True) -> Dict[str, Any]:
    """Simulate all remaining matches in VCT Masters until Grand Final completes."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'master') or get_stage_record(campaign_id, 'major')
    if not stage:
        raise ValueError("VCT Masters stage not found")

    data = get_master_data(campaign_id)
    master_data = data['result']
    _sync_intl_stage_ratings(campaign_id, master_data)

    sim_master_remaining(master_data)

    _check_and_finalize_master(campaign, stage, data, auto_confirm=auto_confirm)
    db.session.commit()
    return {'master_data': master_data}


def run_master_stage(campaign_id: int, manual_overrides: Optional[Dict[str, Any]] = None, auto_confirm: bool = True) -> Dict[str, Any]:
    """Execute VCT Masters (12 teams) international tournament from Kickoff Top 3."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'master') or get_stage_record(campaign_id, 'major')
    if not stage:
        raise ValueError("VCT Masters stage not found. Please complete Kickoff first.")

    data = get_master_data(campaign_id) or {'roster': []}
    roster = data.get('roster', [])
    if len(roster) != 12:
        raise ValueError(f"VCT Masters requires 12 teams from Kickoff, found {len(roster)}")

    if 'manual_overrides' not in data:
        data['manual_overrides'] = {}

    prev_result = data.get('result') if manual_overrides else None
    if manual_overrides:
        data['manual_overrides'].update(manual_overrides)
    else:
        data['manual_overrides'] = {}

    states = {cs.club_id: cs for cs in CampaignClubState.query.filter_by(campaign_id=campaign_id).all()}
    for t in roster:
        c_id = t['id']
        if c_id in states:
            t['story_rating'] = states[c_id].story_rating
            t['player_bonus'] = states[c_id].player_bonus or 0
            t['roster_base_rating'] = states[c_id].roster_base_rating
            t['form_modifier'] = states[c_id].form_modifier
            t['effective_rating'] = states[c_id].effective_rating
            if states[c_id].club and states[c_id].club.logo_url:
                t['logo_url'] = states[c_id].club.logo_url

    city_name = (data.get('host_city') or {}).get('city_name', 'Tokyo')
    t_name = f"VCT Masters {city_name} {stage.year}"
    t_label = f"VCT Masters {city_name}"

    if manual_overrides and isinstance(prev_result, dict) and prev_result.get('swiss_matches'):
        sim_res = json.loads(json.dumps(prev_result))
        sim_res['is_confirmed'] = False
        _sync_intl_stage_ratings(campaign_id, sim_res)
        swiss_overridden = False
        for key, ov in manual_overrides.items():
            m_sw = next((m for m in sim_res.get('swiss_matches', []) if m.get('id') == key or m.get('round_name') == key), None)
            if m_sw:
                target_round = m_sw.get('round', 1)
                sim_res['swiss_matches'] = [m for m in sim_res['swiss_matches'] if m.get('round', 1) <= target_round]
                sim_res['playoff_matches'] = []
                sim_res['completed_playoffs'] = {}
                sim_res['current_stage'] = 'swiss'
                sim_res['current_swiss_round'] = target_round
                sim_res['status'] = 'in_progress'
                sim_res['matches_completed'] = False
                resolve_master_match(sim_res, key, winner_id=ov.get('winner_id'), maps=ov.get('maps'))
                swiss_overridden = True
        if not swiss_overridden:
            sim_res['status'] = 'in_progress'
            sim_res['matches_completed'] = False
            for key, ov in manual_overrides.items():
                resolve_master_match(sim_res, key, winner_id=ov.get('winner_id'), maps=ov.get('maps'))
        sim_master_remaining(sim_res)
    else:
        sim_res = init_master_state(roster, tournament_name=t_name, tournament_label=t_label)
        _sync_intl_stage_ratings(campaign_id, sim_res)
        overrides = data['manual_overrides'] or {}
        if overrides:
            loops = 0
            while sim_res.get('status') != 'completed' and loops < 50:
                loops += 1
                if sim_res.get('current_stage') == 'swiss':
                    cur_r = sim_res.get('current_swiss_round', 1)
                    pending = [m for m in sim_res.get('swiss_matches', []) if m.get('round') == cur_r and m.get('status') == 'pending']
                else:
                    pending = [m for m in sim_res.get('playoff_matches', []) if m.get('status') == 'pending' and m.get('team_a') and m.get('team_b')]
                if not pending:
                    break
                for m in pending:
                    ov = overrides.get(m.get('round_name')) or overrides.get(m.get('id'))
                    resolve_master_match(
                        sim_res, m['id'],
                        winner_id=ov.get('winner_id') if ov else None,
                        maps=ov.get('maps') if ov else None,
                    )
        else:
            sim_master_remaining(sim_res)

    sim_res['matches_completed'] = True
    sim_res['rewards_awarded'] = prev_result.get('rewards_awarded', False) if isinstance(prev_result, dict) else False
    sim_res['is_confirmed'] = bool(auto_confirm)
    data['result'] = sim_res

    _check_and_finalize_master(campaign, stage, data, auto_confirm=auto_confirm)
    db.session.commit()
    return {
        'champion': sim_res['champion'],
        'runner_up': sim_res['runner_up'],
        'total_matches': len(sim_res.get('swiss_matches', [])) + len(sim_res.get('playoff_matches', [])),
        'standings': sim_res['standings'],
        'matches_completed': sim_res['matches_completed'],
        'is_confirmed': sim_res['is_confirmed'],
        'matches': sim_res.get('swiss_matches', []) + sim_res.get('playoff_matches', []),
    }


def override_master_match(campaign_id: int, round_name: Optional[str] = None,
                          winner_id: int = None, maps: Optional[List[Dict[str, Any]]] = None,
                          auto_confirm: bool = False, match_id: Optional[str] = None) -> Dict[str, Any]:
    """Force a specific winner / map scores for a VCT Masters match and re-simulate the bracket."""
    key = round_name or match_id
    if not key:
        raise ValueError("round_name or match_id is required")
    overrides = {
        key: {
            'winner_id': winner_id,
            'maps': maps or [],
        }
    }
    return run_master_stage(campaign_id, manual_overrides=overrides, auto_confirm=auto_confirm)


def _prepare_oq_stage1_stage(campaign: Campaign):
    """Assemble 16 teams per region for Open Qualifier Stage 1:
    - 4 relegated teams from Kickoff (ranks 9-12)
    - 12 non-Kickoff teams (the 12 teams that did not qualify from Open Qualifier 1)
    - Top 8 from Kickoff stay safe and are stored as 'retained_teams'.
    """
    stage_record = CampaignStage.query.filter_by(
        campaign_id=campaign.id, year=campaign.current_year, stage_key='oq_stage1'
    ).first()

    kickoff_stage = CampaignStage.query.filter_by(
        campaign_id=campaign.id, year=campaign.current_year, stage_key='kickoff'
    ).first()

    states = {cs.club_id: cs for cs in CampaignClubState.query.filter_by(campaign_id=campaign.id).all()}
    k_data = json.loads(kickoff_stage.stage_data) if (kickoff_stage and kickoff_stage.stage_data) else {}
    k_regional = k_data.get('regional_results', {})

    regions_data = {}
    retained_all = {}

    for r_slug in ['pacific', 'americas', 'emea', 'china']:
        reg_k = k_regional.get(r_slug, {})
        standings = reg_k.get('standings', [])

        retained_teams = []
        relegated_teams = []

        if len(standings) >= 12:
            retained_teams = [s['team'] for s in standings[:8]]
            relegated_teams = [s['team'] for s in standings[8:12]]
        else:
            roster = k_data.get('rosters', {}).get(r_slug, [])
            retained_teams = roster[:8]
            relegated_teams = roster[8:12]

        retained_ids = {t.get('id') or t.get('club_id') for t in retained_teams}
        retained_all[r_slug] = retained_teams

        region_obj = Region.query.filter_by(slug=r_slug).first()
        all_clubs = Club.query.filter_by(region_id=region_obj.id, is_active=True).all() if region_obj else []

        relegated_ids = {t.get('id') or t.get('club_id') for t in relegated_teams}
        relegated_clubs = [c for c in all_clubs if c.id in relegated_ids]
        challenger_clubs = [c for c in all_clubs if c.id not in retained_ids and c.id not in relegated_ids]

        # Order: 4 relegated clubs (seeds 1-4) followed by 12 challenger clubs (seeds 5-16)
        sorted_clubs = relegated_clubs + sorted(challenger_clubs, key=lambda c: -c.current_rating)

        participants = []
        for idx, c in enumerate(sorted_clubs):
            cs = states.get(c.id)
            participants.append({
                'id': c.id,
                'name': c.name,
                'short_code': c.short_code,
                'region_slug': r_slug,
                'region': r_slug,
                'is_partner': cs.is_partner if cs else False,
                'story_rating': cs.story_rating if cs else c.current_rating,
                'form_modifier': cs.form_modifier if cs else 0,
                'effective_rating': cs.effective_rating if cs else c.current_rating,
                'logo_url': c.logo_url,
                'seed': idx + 1,
            })

        if len(participants) == 16:
            reg_state = init_open_qualifier_region_state(r_slug, participants)
            regions_data[r_slug] = reg_state

    if not stage_record:
        stage_record = CampaignStage(
            campaign_id=campaign.id,
            year=campaign.current_year,
            stage_key='oq_stage1',
            stage_name=f'Open Qualifier Stage 1 {campaign.current_year}',
            status='pending',
            stage_data=json.dumps({
                'regions': regions_data,
                'retained_teams': retained_all,
            }),
        )
        db.session.add(stage_record)
    else:
        curr_data = json.loads(stage_record.stage_data) if stage_record.stage_data else {}
        curr_data['retained_teams'] = retained_all
        oq_rosters = {r: reg.get('teams', []) for r, reg in regions_data.items()}
        _sync_unconfirmed_regional_results(stage_record, curr_data, 'regions', oq_rosters, regions_data)
        stage_record.stage_data = json.dumps(curr_data)


def get_oq_stage1_data(campaign_id: int, year: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """Retrieve full Open Qualifier Stage 1 data for a campaign (supports historical year replay)."""
    campaign = get_campaign(campaign_id)
    target_year = year or (campaign.current_year if campaign else None)
    is_current = campaign and target_year == campaign.current_year
    stage = get_stage_record(campaign_id, 'oq_stage1', year=target_year)
    if (not stage or not stage.stage_data) and is_current:
        if _is_prereq_stage_ready(campaign_id, target_year, 'kickoff'):
            _prepare_oq_stage1_stage(campaign)
            db.session.commit()
            stage = get_stage_record(campaign_id, 'oq_stage1', year=target_year)
    if not stage or not stage.stage_data:
        return None
    data = json.loads(stage.stage_data)
    if campaign and is_current:
        heal_stage_regional_state(campaign, stage, 'oq_stage1', data)
    return data


def _check_and_finalize_oq_stage1(campaign: Campaign, stage: CampaignStage, data: Dict[str, Any], auto_confirm: bool = True):
    """Update dynamic ratings and advance campaign to Stage 1 when all 4 regions complete."""
    all_regions = ['pacific', 'americas', 'emea', 'china']
    club_states = {cs.club_id: cs for cs in CampaignClubState.query.filter_by(campaign_id=campaign.id).all()}

    for r_slug in all_regions:
        reg_res = data.get('regions', {}).get(r_slug)
        if reg_res:
            is_done, _ = is_stage_region_actually_completed('open_qualifier', reg_res)
            if is_done and (reg_res.get('status') == 'completed' or reg_res.get('matches_completed')):
                reg_res['matches_completed'] = True
                if auto_confirm:
                    reg_res['is_confirmed'] = True

            if reg_res.get('is_confirmed') and not reg_res.get('ratings_awarded'):
                qual_ids = {t['id'] for t in reg_res.get('qualified_teams', [])}
                for cid in qual_ids:
                    if cid in club_states:
                        club_states[cid].story_rating = min(99, club_states[cid].story_rating + 2)
                for s in reg_res.get('swiss_standings', []):
                    cid = s['club_id']
                    if s['wins'] == 0 and cid in club_states:
                        club_states[cid].story_rating = max(60, club_states[cid].story_rating - 1)
                reg_res['ratings_awarded'] = True

    stage.stage_data = json.dumps(data)

    if auto_confirm and all(data.get('regions', {}).get(r, {}).get('status') == 'completed' for r in all_regions):
        for r in all_regions:
            data.get('regions', {}).get(r, {})['is_confirmed'] = True
        stage.status = 'completed'
        stage.completed_at = datetime.now(timezone.utc)
        record_stage_placements(campaign.id, 'oq_stage1', year=stage.year)
        recalculate_campaign_global_elo(campaign.id, year=stage.year, persist=True, commit=False)
        _advance_campaign_to_next_stage(campaign, 'oq_stage1', data)
    else:
        recalculate_campaign_global_elo(campaign.id, year=stage.year, persist=True, commit=False)


def resolve_oq_stage1_match(campaign_id: int, region_slug: str, match_id: str,
                            winner_id: Optional[int] = None,
                            maps: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Resolve an Open Qualifier Stage 1 match by manual input or single simulation roll."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'oq_stage1')
    if not stage:
        raise ValueError("Open Qualifier Stage 1 not found")

    data = get_oq_stage1_data(campaign_id)
    reg_data = data['regions'][region_slug]
    club_states = CampaignClubState.query.filter_by(campaign_id=campaign_id).all()
    rating_lookup = {cs.club_id: cs.roster_base_rating for cs in club_states}
    form_lookup = {cs.club_id: cs.form_modifier for cs in club_states}

    resolved = resolve_open_qualifier_match(
        reg_data, match_id,
        winner_id=winner_id,
        maps=maps,
        rating_lookup=rating_lookup,
        form_lookup=form_lookup,
    )
    _check_and_finalize_oq_stage1(campaign, stage, data)
    db.session.commit()
    return {'match': resolved, 'region_data': reg_data}


def sim_oq_stage1_round(campaign_id: int, region_slug: str, auto_confirm: bool = True) -> Dict[str, Any]:
    """Simulate active round in Open Qualifier Stage 1 for a region."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'oq_stage1')
    if not stage:
        raise ValueError("Open Qualifier Stage 1 not found")

    data = get_oq_stage1_data(campaign_id)
    reg_data = data['regions'][region_slug]
    club_states = CampaignClubState.query.filter_by(campaign_id=campaign_id).all()
    rating_lookup = {cs.club_id: cs.roster_base_rating for cs in club_states}
    form_lookup = {cs.club_id: cs.form_modifier for cs in club_states}

    sim_count = sim_open_qualifier_round(reg_data, rating_lookup=rating_lookup, form_lookup=form_lookup)
    _check_and_finalize_oq_stage1(campaign, stage, data, auto_confirm=auto_confirm)
    db.session.commit()
    return {'sim_count': sim_count, 'region_data': reg_data}


def sim_oq_stage1_region(campaign_id: int, region_slug: str, auto_confirm: bool = True) -> Dict[str, Any]:
    """Simulate all remaining matches for a single region in Open Qualifier Stage 1."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'oq_stage1')
    if not stage:
        raise ValueError("Open Qualifier Stage 1 not found")

    data = get_oq_stage1_data(campaign_id)
    reg_data = data['regions'][region_slug]
    club_states = CampaignClubState.query.filter_by(campaign_id=campaign_id).all()
    rating_lookup = {cs.club_id: cs.roster_base_rating for cs in club_states}
    form_lookup = {cs.club_id: cs.form_modifier for cs in club_states}

    sim_open_qualifier_remaining(reg_data, rating_lookup=rating_lookup, form_lookup=form_lookup)
    _check_and_finalize_oq_stage1(campaign, stage, data, auto_confirm=auto_confirm)
    db.session.commit()
    return {'region_data': reg_data}


def sim_oq_stage1_all(campaign_id: int, auto_confirm: bool = True) -> Dict[str, Any]:
    """Simulate all 4 regions in Open Qualifier Stage 1 to completion."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'oq_stage1')
    if not stage:
        raise ValueError("Open Qualifier Stage 1 not found")

    data = get_oq_stage1_data(campaign_id)
    club_states = CampaignClubState.query.filter_by(campaign_id=campaign_id).all()
    rating_lookup = {cs.club_id: cs.roster_base_rating for cs in club_states}
    form_lookup = {cs.club_id: cs.form_modifier for cs in club_states}

    for r_slug in ['pacific', 'americas', 'emea', 'china']:
        if r_slug in data.get('regions', {}):
            reg_data = data['regions'][r_slug]
            sim_open_qualifier_remaining(reg_data, rating_lookup=rating_lookup, form_lookup=form_lookup)

    _check_and_finalize_oq_stage1(campaign, stage, data, auto_confirm=auto_confirm)
    db.session.commit()
    return {'data': data}


def _prepare_stage1_stage(campaign: Campaign):
    """Assemble 12 teams per region for VCT Stage 1:
    - 8 retained teams from Kickoff (Top 1-8)
    - 4 promoted teams from Open Qualifier Stage 1 (or Kickoff fallback)
    """
    stage1_record = CampaignStage.query.filter_by(
        campaign_id=campaign.id, year=campaign.current_year, stage_key='stage1'
    ).first()

    oq_stage1_rec = CampaignStage.query.filter_by(
        campaign_id=campaign.id, year=campaign.current_year, stage_key='oq_stage1'
    ).first()

    kickoff_stage = CampaignStage.query.filter_by(
        campaign_id=campaign.id, year=campaign.current_year, stage_key='kickoff'
    ).first()

    states = {cs.club_id: cs for cs in CampaignClubState.query.filter_by(campaign_id=campaign.id).all()}
    rosters = {}
    regional_results = {}

    oq_s1_data = json.loads(oq_stage1_rec.stage_data) if (oq_stage1_rec and oq_stage1_rec.stage_data) else {}
    k_data = json.loads(kickoff_stage.stage_data) if (kickoff_stage and kickoff_stage.stage_data) else {}

    for r_slug in ['pacific', 'americas', 'emea', 'china']:
        prepared_roster = []

        # Check if we have OQ Stage 1 results (8 retained + 4 qualified)
        if oq_s1_data and 'retained_teams' in oq_s1_data and r_slug in oq_s1_data['retained_teams']:
            retained = oq_s1_data['retained_teams'].get(r_slug, [])
            reg_oq = oq_s1_data.get('regions', {}).get(r_slug, {})
            promoted = reg_oq.get('qualified_teams', [])

            # 8 retained teams (Kickoff rank 1..8)
            for idx, t in enumerate(retained):
                c_id = t.get('id') or t.get('club_id')
                cs = states.get(c_id)
                prepared_roster.append({
                    'id': c_id,
                    'name': t.get('name'),
                    'short_code': t.get('short_code'),
                    'region_slug': r_slug,
                    'region': r_slug,
                    'kickoff_rank': idx + 1,
                    'story_rating': cs.story_rating if cs else t.get('story_rating', 80),
                    'form_modifier': cs.form_modifier if cs else 0,
                    'effective_rating': cs.effective_rating if cs else 80,
                    'logo_url': (cs.club.logo_url if cs and cs.club else None) or t.get('logo_url'),
                })

            # 4 promoted teams (Kickoff rank 9..12)
            for idx, t in enumerate(promoted):
                c_id = t.get('id') or t.get('club_id')
                cs = states.get(c_id)
                prepared_roster.append({
                    'id': c_id,
                    'name': t.get('name'),
                    'short_code': t.get('short_code'),
                    'region_slug': r_slug,
                    'region': r_slug,
                    'kickoff_rank': 9 + idx,
                    'story_rating': cs.story_rating if cs else t.get('story_rating', 80),
                    'form_modifier': cs.form_modifier if cs else 0,
                    'effective_rating': cs.effective_rating if cs else 80,
                    'logo_url': (cs.club.logo_url if cs and cs.club else None) or t.get('logo_url'),
                })

        # Fallback if oq_stage1 wasn't run (e.g. older campaigns or tests)
        if len(prepared_roster) != 12 and k_data:
            raw_rosters = k_data.get('rosters', {})
            k_regional = k_data.get('regional_results', {})
            reg_roster = raw_rosters.get(r_slug, [])
            reg_standings = k_regional.get(r_slug, {}).get('standings', [])
            rank_map = {s['club_id']: s['rank'] for s in reg_standings if 'club_id' in s}
            prepared_roster = []
            for t in reg_roster:
                c_id = t.get('id') or t.get('club_id')
                cs = states.get(c_id)
                prepared_roster.append({
                    'id': c_id,
                    'name': t.get('name'),
                    'short_code': t.get('short_code'),
                    'region_slug': r_slug,
                    'region': r_slug,
                    'kickoff_rank': rank_map.get(c_id, 12),
                    'story_rating': cs.story_rating if cs else t.get('story_rating', 80),
                    'form_modifier': cs.form_modifier if cs else 0,
                    'effective_rating': cs.effective_rating if cs else 80,
                    'logo_url': (cs.club.logo_url if cs and cs.club else None) or t.get('logo_url'),
                })

        rosters[r_slug] = prepared_roster
        if len(prepared_roster) == 12:
            regional_results[r_slug] = init_stage1_region_state(r_slug, prepared_roster)

    if not stage1_record:
        stage1_record = CampaignStage(
            campaign_id=campaign.id,
            year=campaign.current_year,
            stage_key='stage1',
            stage_name=f'VCT Stage 1 {campaign.current_year}',
            status='pending',
            stage_data=json.dumps({'rosters': rosters, 'regional_results': regional_results}),
        )
        db.session.add(stage1_record)
    else:
        s1_data = json.loads(stage1_record.stage_data) if stage1_record.stage_data else {}
        s1_data['rosters'] = rosters
        _sync_unconfirmed_regional_results(stage1_record, s1_data, 'regional_results', rosters, regional_results)
        stage1_record.stage_data = json.dumps(s1_data)


def get_stage1_data(campaign_id: int, year: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """Retrieve full Stage 1 data (rosters, regional_results) for a campaign."""
    stage = get_stage_record(campaign_id, 'stage1', year=year)
    if not stage or not stage.stage_data:
        return None
    data = json.loads(stage.stage_data)
    rosters = data.get('rosters', {})
    reg_results = data.get('regional_results', {})

    dirty = False
    for r_slug in ['pacific', 'americas', 'emea', 'china']:
        if r_slug not in reg_results and r_slug in rosters and len(rosters[r_slug]) == 12:
            reg_results[r_slug] = init_stage1_region_state(r_slug, rosters[r_slug])
            dirty = True

    if dirty:
        data['regional_results'] = reg_results
        stage.stage_data = json.dumps(data)
        db.session.commit()

    campaign = get_campaign(campaign_id)
    if campaign:
        heal_stage_regional_state(campaign, stage, 'stage1', data)

    return data


def _prepare_gauntlet_stage(campaign: Campaign, s1_regional_results: Dict[str, Any]):
    """Assemble 16 teams for VCT Gauntlet: Top 4 per region from Stage 1."""
    gauntlet_stage = CampaignStage.query.filter_by(
        campaign_id=campaign.id, year=campaign.current_year, stage_key='gauntlet'
    ).first()
    gauntlet_roster = []
    for r_slug in ('pacific', 'americas', 'emea', 'china'):
        reg_res = s1_regional_results.get(r_slug, {})
        qualifiers = reg_res.get('gauntlet_qualifiers') or []
        if len(qualifiers) < 4:
            # Fallback to Stage 1 standings top 4
            standings = reg_res.get('standings', [])
            qualifiers = [
                {'team': s.get('team'), 'regional_seed': s.get('rank', idx + 1)}
                for idx, s in enumerate(standings[:4]) if s.get('team')
            ]
        for idx, q in enumerate(qualifiers[:4], start=1):
            t = q.get('team') if isinstance(q, dict) and 'team' in q else q
            if not t:
                continue
            item = dict(t)
            item['regional_seed'] = int(q.get('regional_seed') or idx) if isinstance(q, dict) else idx
            item['region'] = r_slug
            item['region_slug'] = r_slug
            gauntlet_roster.append(item)
    hosts = get_season_hosts(campaign.id, campaign.current_year)
    gauntlet_host = hosts.get('gauntlet')
    gauntlet_city = gauntlet_host['city_name'] if gauntlet_host else 'Madrid'
    st_name = f'VCT Gauntlet {gauntlet_city} {campaign.current_year}'
    init_state = init_gauntlet_state(gauntlet_roster) if len(gauntlet_roster) == 16 else None
    if not gauntlet_stage:
        gauntlet_stage = CampaignStage(
            campaign_id=campaign.id,
            year=campaign.current_year,
            stage_key='gauntlet',
            stage_name=st_name,
            stage_data=json.dumps({'roster': gauntlet_roster, 'result': init_state, 'host_city': gauntlet_host} if init_state else {'roster': gauntlet_roster, 'host_city': gauntlet_host}),
            status='pending',
        )
        db.session.add(gauntlet_stage)
    else:
        g_data = json.loads(gauntlet_stage.stage_data) if gauntlet_stage.stage_data else {}
        g_data['roster'] = gauntlet_roster
        existing_res = g_data.get('result')
        if (
            init_state
            and (
                not existing_res
                or (
                    gauntlet_stage.status != 'completed'
                    and not existing_res.get('is_confirmed')
                    and not existing_res.get('rewards_awarded')
                    and not _tournament_result_matches_roster(existing_res, gauntlet_roster, 16)
                )
            )
        ):
            _clear_stage_match_records(campaign.id, campaign.current_year, 'gauntlet')
            g_data['result'] = init_state
        if gauntlet_host:
            g_data['host_city'] = gauntlet_host
        gauntlet_stage.stage_name = st_name
        gauntlet_stage.stage_data = json.dumps(g_data)


def get_campaign_global_elo_snapshot(
    campaign_id: int,
    max_stage_cutoff: Optional[str] = None,
    year: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Build single global Elo snapshot across all 4 regions using seasonal VCT Global Elo + §9.2 tiebreakers."""
    if getattr(Config, 'ENABLE_GLOBAL_ELO', True):
        replay_res = _compute_season_global_elo_state(
            campaign_id,
            target_year=year,
            max_stage_cutoff=max_stage_cutoff,
        )
        ranked = replay_res.get('standings', [])
        if ranked:
            return build_elo_snapshot_ranked(ranked, h2h_matrix=replay_res.get('h2h_matrix'))

    states = (
        CampaignClubState.query
        .options(joinedload(CampaignClubState.club).joinedload(Club.region))
        .filter_by(campaign_id=campaign_id)
        .all()
    )
    payload: List[Dict[str, Any]] = []
    for cs in states:
        club = cs.club
        if not club or not club.is_active:
            continue
        reg_slug = club.region.slug if club.region else ''
        payload.append({
            'id': club.id,
            'club_id': club.id,
            'name': club.name,
            'short_code': club.short_code,
            'region_slug': reg_slug,
            'region': reg_slug,
            'logo_url': club.logo_url,
            'is_partner': cs.is_partner,
            'story_rating': cs.story_rating or 80,
            'player_bonus': cs.player_bonus or 0,
            'roster_base_rating': cs.roster_base_rating,
            'form_modifier': cs.form_modifier or 0,
            'effective_rating': cs.effective_rating,
            'current_rating': club.current_rating or club.base_rating or 80,
            'exact_elo': float(cs.team_elo if cs.team_elo is not None else DEFAULT_BASE_ELO),
            'global_elo': round(float(cs.team_elo if cs.team_elo is not None else DEFAULT_BASE_ELO), 1),
            'power_score': float(cs.power_score if cs.power_score is not None else DEFAULT_BASE_ELO),
            'regular_season_wins': cs.regular_season_wins or 0,
            'map_differential': cs.map_differential or 0,
            'round_differential': cs.round_differential or 0,
        })
    return build_elo_snapshot_ranked(payload)


def _prepare_ewc_stage(campaign: Campaign, s1_regional_results: Dict[str, Any]):
    """Pre-register 8 Direct Main Swiss teams from Stage 1 Top 2; full 24-team roster locks when EWC Qualifier finishes."""
    ewc_stage = CampaignStage.query.filter_by(
        campaign_id=campaign.id, year=campaign.current_year, stage_key='ewc'
    ).first()

    direct_by_reg: Dict[str, List[Dict[str, Any]]] = {}
    for r_slug in ['pacific', 'americas', 'emea', 'china']:
        reg_res = s1_regional_results.get(r_slug, {})
        direct_list = reg_res.get('ewc_direct_qualifiers') or []
        if not direct_list:
            for key in ('champion', 'runner_up'):
                if reg_res.get(key):
                    direct_list.append(reg_res[key])
        direct_by_reg[r_slug] = direct_list[:2]

    hosts = get_season_hosts(campaign.id, campaign.current_year)
    ewc_host = hosts.get('ewc')
    ewc_city = ewc_host['city_name'] if ewc_host else 'Riyadh'
    st_name = f'Esports World Cup {ewc_city} {campaign.current_year}'

    prelim_roster = []
    for r_slug in ['pacific', 'americas', 'emea', 'china']:
        for idx, t in enumerate(direct_by_reg.get(r_slug, []), start=1):
            c_id = t.get('id') or t.get('club_id')
            prelim_roster.append({
                'id': c_id,
                'club_id': c_id,
                'name': t.get('name'),
                'short_code': t.get('short_code'),
                'region_slug': r_slug,
                'region': r_slug,
                'entry_stage': 'main_swiss',
                'regional_seed': idx,
                'slot_type': f"{r_slug.upper()} Stage 1 #{idx}",
                'logo_url': t.get('logo_url'),
            })

    if not ewc_stage:
        ewc_stage = CampaignStage(
            campaign_id=campaign.id,
            year=campaign.current_year,
            stage_key='ewc',
            stage_name=st_name,
            status='pending',
            stage_data=json.dumps({
                'roster': prelim_roster,
                'direct_by_region': direct_by_reg,
                'host_city': ewc_host,
            }),
        )
        db.session.add(ewc_stage)
    else:
        e_data = json.loads(ewc_stage.stage_data) if ewc_stage.stage_data else {}
        if not e_data.get('snapshot_locked'):
            if len(e_data.get('roster', [])) < 24:
                e_data['roster'] = prelim_roster
            e_data['direct_by_region'] = direct_by_reg
        if 'host_city' not in e_data or not e_data['host_city']:
            e_data['host_city'] = ewc_host
        ewc_stage.stage_name = st_name
        ewc_stage.stage_data = json.dumps(e_data)


def _check_and_finalize_stage1(campaign: Campaign, stage: CampaignStage, data: Dict[str, Any], auto_confirm: bool = True):
    all_regions = ['pacific', 'americas', 'emea', 'china']
    club_states = {cs.club_id: cs for cs in CampaignClubState.query.filter_by(campaign_id=campaign.id).all()}

    for r_slug, reg_data in data.get('regional_results', {}).items():
        if (reg_data.get('status') == 'completed' or reg_data.get('matches_completed')):
            reg_data['matches_completed'] = True
            if auto_confirm:
                reg_data['is_confirmed'] = True

            if reg_data.get('is_confirmed') and not reg_data.get('rewards_awarded'):
                # 1. Award regular season CP (+1 CP per win)
                reg_awards = []
                for s in reg_data.get('alpha_standings', []) + reg_data.get('omega_standings', []):
                    reg_awards.append({
                        'club_id': s['club_id'],
                        'regular_wins': s['wins'],
                        'map_diff': s['map_diff'],
                        'round_diff': s['round_diff'],
                    })
                award_stage_cp(campaign.id, 'stage1_regular', reg_awards)

                # 2. Award playoff CP (1st: 5, 2nd: 3, 3rd: 2, 4th: 1)
                playoff_awards = []
                for s in reg_data.get('standings', []):
                    playoff_awards.append({
                        'club_id': s['club_id'],
                        'rank': s['rank'],
                    })
                award_stage_cp(campaign.id, 'stage1_playoffs', playoff_awards)

                # 3. Rating boosts
                champ = reg_data.get('champion')
                runner = reg_data.get('runner_up')
                third = reg_data.get('third_place')
                if champ:
                    c_id = champ.get('id') or champ.get('club_id')
                    if c_id in club_states:
                        club_states[c_id].story_rating = min(99, club_states[c_id].story_rating + 3)
                if runner:
                    r_id = runner.get('id') or runner.get('club_id')
                    if r_id in club_states:
                        club_states[r_id].story_rating = min(99, club_states[r_id].story_rating + 2)
                if third:
                    t_id = third.get('id') or third.get('club_id')
                    if t_id in club_states:
                        club_states[t_id].story_rating = min(99, club_states[t_id].story_rating + 1)

                reg_data['rewards_awarded'] = True

    stage.stage_data = json.dumps(data)

    if auto_confirm and all(data.get('regional_results', {}).get(r, {}).get('status') == 'completed' for r in all_regions):
        for r in all_regions:
            data.get('regional_results', {}).get(r, {})['is_confirmed'] = True
        stage.status = 'completed'
        stage.completed_at = datetime.now(timezone.utc)
        record_stage_placements(campaign.id, 'stage1', year=stage.year)
        recalculate_campaign_global_elo(campaign.id, year=stage.year, persist=True, commit=False)
        _advance_campaign_to_next_stage(campaign, 'stage1', data)
    else:
        recalculate_campaign_global_elo(campaign.id, year=stage.year, persist=True, commit=False)


def resolve_stage1_match_interactive(campaign_id: int, region_slug: str, match_id: str,
                                     winner_id: Optional[int] = None,
                                     maps: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Resolve a single Stage 1 match by manual input or single simulation roll."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'stage1')
    if not stage:
        raise ValueError("Stage 1 not found")

    data = get_stage1_data(campaign_id)
    reg_data = data['regional_results'][region_slug]

    club_states = CampaignClubState.query.filter_by(campaign_id=campaign_id).all()
    rating_lookup = {cs.club_id: cs.roster_base_rating for cs in club_states}
    form_lookup = {cs.club_id: cs.form_modifier for cs in club_states}

    resolved = resolve_stage1_match(
        reg_data, match_id,
        winner_id=winner_id,
        maps=maps,
        rating_lookup=rating_lookup,
        form_lookup=form_lookup,
    )

    _check_and_finalize_stage1(campaign, stage, data)
    db.session.commit()
    return {'match': resolved, 'region_data': reg_data}


def sim_stage1_round_interactive(campaign_id: int, region_slug: str, auto_confirm: bool = True) -> Dict[str, Any]:
    """Simulate all currently playable pending matches in the active week/wave."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'stage1')
    if not stage:
        raise ValueError("Stage 1 not found")

    data = get_stage1_data(campaign_id)
    reg_data = data['regional_results'][region_slug]

    club_states = CampaignClubState.query.filter_by(campaign_id=campaign_id).all()
    rating_lookup = {cs.club_id: cs.roster_base_rating for cs in club_states}
    form_lookup = {cs.club_id: cs.form_modifier for cs in club_states}

    sim_count = sim_stage1_round(reg_data, rating_lookup=rating_lookup, form_lookup=form_lookup)

    _check_and_finalize_stage1(campaign, stage, data, auto_confirm=auto_confirm)
    db.session.commit()
    return {'sim_count': sim_count, 'region_data': reg_data}


def sim_stage1_region_interactive(campaign_id: int, region_slug: str, auto_confirm: bool = True) -> Dict[str, Any]:
    """Simulate all remaining matches for a single region in Stage 1."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'stage1')
    if not stage:
        raise ValueError("Stage 1 not found")

    data = get_stage1_data(campaign_id)
    reg_data = data['regional_results'][region_slug]

    club_states = CampaignClubState.query.filter_by(campaign_id=campaign_id).all()
    rating_lookup = {cs.club_id: cs.roster_base_rating for cs in club_states}
    form_lookup = {cs.club_id: cs.form_modifier for cs in club_states}

    sim_count = sim_stage1_remaining(reg_data, rating_lookup=rating_lookup, form_lookup=form_lookup)

    _check_and_finalize_stage1(campaign, stage, data, auto_confirm=auto_confirm)
    db.session.commit()
    return {'sim_count': sim_count, 'region_data': reg_data}


def sim_stage1_all_interactive(campaign_id: int, auto_confirm: bool = True) -> Dict[str, Any]:
    """Simulate all remaining matches for all 4 regions in Stage 1."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'stage1')
    if not stage:
        raise ValueError("Stage 1 not found")

    data = get_stage1_data(campaign_id)
    club_states = CampaignClubState.query.filter_by(campaign_id=campaign_id).all()
    rating_lookup = {cs.club_id: cs.roster_base_rating for cs in club_states}
    form_lookup = {cs.club_id: cs.form_modifier for cs in club_states}

    total_sim = 0
    for r_slug in ['pacific', 'americas', 'emea', 'china']:
        if r_slug in data.get('regional_results', {}):
            reg_data = data['regional_results'][r_slug]
            total_sim += sim_stage1_remaining(reg_data, rating_lookup=rating_lookup, form_lookup=form_lookup)

    _check_and_finalize_stage1(campaign, stage, data, auto_confirm=auto_confirm)
    db.session.commit()
    return {'total_sim': total_sim, 'stage1_data': data}


# ─────────────────────────────────────────────────────────────────────────────
# EWC Regional Qualifier (Open Regional Qualifier) Implementation
# ─────────────────────────────────────────────────────────────────────────────

def _prepare_ewc_qualifier_stage(campaign: Campaign, s1_regional_results: Dict[str, Any]):
    stage_record = CampaignStage.query.filter_by(
        campaign_id=campaign.id, year=campaign.current_year, stage_key='ewc_qualifier'
    ).first()

    regions_data = {}
    direct_ewc_qualifiers = {}
    states = {cs.club_id: cs for cs in CampaignClubState.query.filter_by(campaign_id=campaign.id).all()}

    for r_slug in ['pacific', 'americas', 'emea', 'china']:
        reg_res = s1_regional_results.get(r_slug, {})
        region_obj = Region.query.filter_by(slug=r_slug).first()
        all_clubs = Club.query.filter_by(region_id=region_obj.id, is_active=True).all() if region_obj else []

        direct_ewc_qualifiers[r_slug] = reg_res.get('ewc_direct_qualifiers', [])
        p2_direct_teams = reg_res.get('ewc_phase2_teams', [])
        p1_s1_teams = reg_res.get('ewc_phase1_teams', [])

        s1_club_ids = {s['club_id'] for s in reg_res.get('standings', [])}
        challenger_clubs = [c for c in all_clubs if c.id not in s1_club_ids]
        sorted_challengers = sorted(challenger_clubs, key=lambda c: -c.current_rating)

        p1_challenger_teams = []
        for c in sorted_challengers:
            cs = states.get(c.id)
            p1_challenger_teams.append({
                'id': c.id,
                'name': c.name,
                'short_code': c.short_code,
                'region_slug': r_slug,
                'region': r_slug,
                'is_partner': cs.is_partner if cs else False,
                'story_rating': cs.story_rating if cs else c.current_rating,
                'form_modifier': cs.form_modifier if cs else 0,
                'effective_rating': cs.effective_rating if cs else c.current_rating,
                'logo_url': c.logo_url,
            })

        all_p1_teams = p1_s1_teams + p1_challenger_teams
        if len(all_p1_teams) == 16 and len(p2_direct_teams) == 6:
            reg_state = init_ewc_qualifier_region_state(r_slug, all_p1_teams, p2_direct_teams)
            regions_data[r_slug] = reg_state

    init_payload = {
        'direct_ewc_qualifiers': direct_ewc_qualifiers,
        'regions': regions_data,
    }

    if not stage_record:
        stage_record = CampaignStage(
            campaign_id=campaign.id,
            year=campaign.current_year,
            stage_key='ewc_qualifier',
            stage_name=f'EWC Regional Qualifier {campaign.current_year}',
            status='pending',
            stage_data=json.dumps(init_payload),
        )
        db.session.add(stage_record)
    else:
        stage_record.stage_data = json.dumps(init_payload)
        stage_record.status = 'pending'


def get_ewc_qualifier_data(campaign_id: int, year: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """Retrieve or auto-initialize EWC Qualifier stage data."""
    stage = get_stage_record(campaign_id, 'ewc_qualifier', year=year)
    if not stage or not stage.stage_data:
        campaign = get_campaign(campaign_id)
        target_year = year or (campaign.current_year if campaign else None)
        is_current = campaign and target_year == campaign.current_year
        if is_current and _is_prereq_stage_ready(campaign_id, target_year, 'stage1'):
            s1_data = get_stage1_data(campaign_id, year=target_year)
            if s1_data and s1_data.get('regional_results'):
                _prepare_ewc_qualifier_stage(campaign, s1_data.get('regional_results', {}))
                stage = get_stage_record(campaign_id, 'ewc_qualifier', year=target_year)
    if not stage or not stage.stage_data:
        return None
    data = json.loads(stage.stage_data)
    campaign = get_campaign(campaign_id)
    if campaign:
        heal_stage_regional_state(campaign, stage, 'ewc_qualifier', data)
        # Self-heal / state recovery: if all 28 matches are completed for a region, ensure status and matches_completed reflect this
        updated = False
        for r_slug, reg_data in data.get('regions', {}).items():
            for m in reg_data.get('phase1_matches', []) + reg_data.get('phase2_matches', []):
                if m.get('status') == 'completed' and m.get('team_a_score', 0) == 0 and m.get('team_b_score', 0) == 0:
                    ta = m.get('team_a') or {}
                    tb = m.get('team_b') or {}
                    ta_labels = {str(x).strip() for x in (ta.get('short_code'), ta.get('name')) if x}
                    tb_labels = {str(x).strip() for x in (tb.get('short_code'), tb.get('name')) if x}
                    maps = m.get('maps') or []
                    if maps:
                        wa = sum(
                            1 for mp in maps
                            if mp.get('winner_id') == ta.get('id')
                            or str(mp.get('winner') or '').strip() in ta_labels
                            or (
                                not mp.get('winner_id')
                                and str(mp.get('winner') or '').strip() not in tb_labels
                                and int(mp.get('team_a_score', 0) or 0) > int(mp.get('team_b_score', 0) or 0)
                            )
                        )
                        wb = sum(
                            1 for mp in maps
                            if mp.get('winner_id') == tb.get('id')
                            or str(mp.get('winner') or '').strip() in tb_labels
                            or (
                                not mp.get('winner_id')
                                and str(mp.get('winner') or '').strip() not in ta_labels
                                and int(mp.get('team_b_score', 0) or 0) > int(mp.get('team_a_score', 0) or 0)
                            )
                        )
                        if wa > 0 or wb > 0:
                            m['team_a_score'] = wa
                            m['team_b_score'] = wb
                            updated = True
                    elif m.get('winner_id') in (ta.get('id'), tb.get('id')):
                        target_wins = (int(m.get('bo') or 3) // 2) + 1
                        if m['winner_id'] == ta.get('id'):
                            m['team_a_score'] = target_wins
                            m['team_b_score'] = 0
                        else:
                            m['team_a_score'] = 0
                            m['team_b_score'] = target_wins
                        updated = True

            for m in reg_data.get('phase2_matches', []):
                if m.get('round_name') in ('p2_lb_f', 'p2_gf') and m.get('bo') != 3:
                    m['bo'] = 3
                    if m.get('status') == 'completed':
                        sc_a = m.get('team_a_score', 0)
                        sc_b = m.get('team_b_score', 0)
                        if sc_a > sc_b:
                            m['team_a_score'] = 2
                            m['team_b_score'] = 1 if sc_b >= 1 else 0
                        elif sc_b > sc_a:
                            m['team_b_score'] = 2
                            m['team_a_score'] = 1 if sc_a >= 1 else 0
                        if len(m.get('maps', [])) > 3:
                            m['maps'] = m['maps'][:3]
                    updated = True

            is_done, _ = is_stage_region_actually_completed('ewc_qualifier', reg_data)
            if is_done:
                if not reg_data.get('matches_completed') or reg_data.get('status') != 'completed':
                    reg_data['matches_completed'] = True
                    reg_data['status'] = 'completed'
                    updated = True
        if updated:
            stage.stage_data = json.dumps(data)
            db.session.commit()
    return data


def _register_ewc_regional_qualifiers(campaign: Campaign, stage1_record: Optional[CampaignStage], ewc_qual_data: Dict[str, Any]):
    """Pre-register 8 Direct Main Swiss + 8 Regional Qualifiers (16 prelim teams);
    8 Global Elo At-Large slots remain unlocked until VCT Gauntlet completes."""
    s1_data = json.loads(stage1_record.stage_data) if stage1_record and stage1_record.stage_data else {}
    s1_results = s1_data.get('regional_results', {})

    ewc_stage = CampaignStage.query.filter_by(
        campaign_id=campaign.id, year=campaign.current_year, stage_key='ewc'
    ).first()
    existing_data = json.loads(ewc_stage.stage_data) if (ewc_stage and ewc_stage.stage_data) else {}
    if existing_data.get('snapshot_locked') and len(existing_data.get('roster', [])) == 24:
        return

    direct_main: List[Dict[str, Any]] = []
    regional_quals: List[Dict[str, Any]] = []
    taken_ids = set()

    for r_slug in ['pacific', 'americas', 'emea', 'china']:
        reg_s1 = s1_results.get(r_slug, {})
        for idx, t in enumerate((reg_s1.get('champion'), reg_s1.get('runner_up')), start=1):
            if not t:
                continue
            cid = t.get('id') or t.get('club_id')
            if cid and cid not in taken_ids:
                taken_ids.add(cid)
                item = dict(t)
                item['id'] = cid
                item['club_id'] = cid
                item['region'] = r_slug
                item['region_slug'] = r_slug
                item['entry_stage'] = 'main_swiss'
                item['slot_type'] = f"{r_slug.upper()} Stage 1 #{idx}"
                item['regional_seed'] = idx
                direct_main.append(item)

    for r_slug in ['pacific', 'americas', 'emea', 'china']:
        reg_eq = ewc_qual_data.get('regions', {}).get(r_slug, {})
        for idx, t in enumerate((reg_eq.get('champion'), reg_eq.get('runner_up')), start=1):
            if not t:
                continue
            cid = t.get('id') or t.get('club_id')
            if cid and cid not in taken_ids:
                taken_ids.add(cid)
                item = dict(t)
                item['id'] = cid
                item['club_id'] = cid
                item['region'] = r_slug
                item['region_slug'] = r_slug
                item['entry_stage'] = 'swiss_qualifier'
                item['slot_type'] = 'Regional Qualifier'
                item['regional_seed'] = 2 + idx
                regional_quals.append(item)

    hosts = get_season_hosts(campaign.id, campaign.current_year)
    ewc_host = hosts.get('ewc')
    ewc_city = ewc_host['city_name'] if ewc_host else 'Riyadh'
    st_name = f'Esports World Cup {ewc_city} {campaign.current_year}'

    prelim_payload = {
        'roster': direct_main + regional_quals,
        'allocation': {
            'direct_main_swiss': direct_main,
            'regional_qualifiers': regional_quals,
            'at_large_teams': [],
        },
        'snapshot_locked': False,
        'host_city': ewc_host,
    }
    if not ewc_stage:
        ewc_stage = CampaignStage(
            campaign_id=campaign.id,
            year=campaign.current_year,
            stage_key='ewc',
            stage_name=st_name,
            status='pending',
            stage_data=json.dumps(prelim_payload),
        )
        db.session.add(ewc_stage)
    else:
        ewc_stage.stage_name = st_name
        ewc_stage.stage_data = json.dumps(prelim_payload)


def _finalize_ewc_roster(
    campaign: Campaign,
    stage1_record: Optional[CampaignStage],
    ewc_qual_data: Dict[str, Any],
    force: bool = False,
):
    """Freeze immutable EWC Qualification Snapshot (after Gauntlet) and lock 24 EWC participants."""
    ewc_stage = CampaignStage.query.filter_by(
        campaign_id=campaign.id, year=campaign.current_year, stage_key='ewc'
    ).first()
    existing_data = json.loads(ewc_stage.stage_data) if (ewc_stage and ewc_stage.stage_data) else {}
    if not force and existing_data.get('snapshot_locked') and len(existing_data.get('roster', [])) == 24:
        return

    s1_data = json.loads(stage1_record.stage_data) if stage1_record and stage1_record.stage_data else {}
    s1_results = s1_data.get('regional_results', {})

    direct_by_reg: Dict[str, List[Dict[str, Any]]] = {}
    qual_by_reg: Dict[str, List[Dict[str, Any]]] = {}
    for r_slug in ['pacific', 'americas', 'emea', 'china']:
        reg_s1 = s1_results.get(r_slug, {})
        reg_eq = ewc_qual_data.get('regions', {}).get(r_slug, {})
        direct_by_reg[r_slug] = [t for t in (reg_s1.get('champion'), reg_s1.get('runner_up')) if t]
        qual_by_reg[r_slug] = [t for t in (reg_eq.get('champion'), reg_eq.get('runner_up')) if t]

    replay_res = _compute_season_global_elo_state(
        campaign.id, target_year=campaign.current_year, max_stage_cutoff='gauntlet'
    )
    elo_snapshot = build_elo_snapshot_ranked(
        replay_res.get('standings', []), h2h_matrix=replay_res.get('h2h_matrix')
    )
    snapshot_payload = _build_elo_snapshot_payload(
        replay_res.get('standings', []),
        'ewc_qualification',
        campaign.current_year,
        'gauntlet',
    )
    alloc = allocate_ewc_24_teams(direct_by_reg, qual_by_reg, elo_snapshot)
    ewc_roster = alloc['roster']

    hosts = get_season_hosts(campaign.id, campaign.current_year)
    ewc_host = hosts.get('ewc')
    ewc_city = ewc_host['city_name'] if ewc_host else 'Riyadh'
    st_name = f'Esports World Cup {ewc_city} {campaign.current_year}'

    init_state = init_ewc_state(
        ewc_roster,
        direct_main_swiss=alloc['direct_main_swiss'],
        qualifier_teams=alloc['qualifier_teams'],
        tournament_name=st_name,
    )

    payload = {
        'roster': ewc_roster,
        'allocation': {
            'direct_main_swiss': alloc['direct_main_swiss'],
            'regional_qualifiers': alloc['regional_qualifiers'],
            'at_large_teams': alloc['at_large_teams'],
        },
        'elo_snapshot': snapshot_payload,
        'snapshot_locked': True,
        'result': init_state,
        'host_city': ewc_host,
    }
    if not ewc_stage:
        ewc_stage = CampaignStage(
            campaign_id=campaign.id,
            year=campaign.current_year,
            stage_key='ewc',
            stage_name=st_name,
            status='pending',
            stage_data=json.dumps(payload),
        )
        db.session.add(ewc_stage)
    else:
        ewc_stage.stage_name = st_name
        ewc_stage.stage_data = json.dumps(payload)


def _check_and_finalize_ewc_qualifier(campaign: Campaign, stage: CampaignStage, data: Dict[str, Any], auto_confirm: bool = True):
    all_regions = ['pacific', 'americas', 'emea', 'china']
    club_states = {cs.club_id: cs for cs in CampaignClubState.query.filter_by(campaign_id=campaign.id).all()}

    for r_slug, reg_data in data.get('regions', {}).items():
        is_done, _ = is_stage_region_actually_completed('ewc_qualifier', reg_data)
        if is_done and (reg_data.get('status') == 'completed' or reg_data.get('matches_completed')):
            reg_data['matches_completed'] = True
            reg_data['status'] = 'completed'
            if auto_confirm:
                reg_data['is_confirmed'] = True

            if reg_data.get('is_confirmed') and not reg_data.get('rewards_awarded'):
                champ = reg_data.get('champion')
                runner = reg_data.get('runner_up')
                if champ:
                    c_id = champ.get('id') or champ.get('club_id')
                    if c_id in club_states:
                        club_states[c_id].story_rating = min(99, club_states[c_id].story_rating + 3)
                if runner:
                    r_id = runner.get('id') or runner.get('club_id')
                    if r_id in club_states:
                        club_states[r_id].story_rating = min(99, club_states[r_id].story_rating + 2)
                reg_data['rewards_awarded'] = True

    stage.stage_data = json.dumps(data)

    if auto_confirm and all(data.get('regions', {}).get(r, {}).get('status') == 'completed' for r in all_regions):
        for r in all_regions:
            data.get('regions', {}).get(r, {})['is_confirmed'] = True
        stage.status = 'completed'
        stage.completed_at = datetime.now(timezone.utc)
        record_stage_placements(campaign.id, 'ewc_qualifier', year=stage.year)
        recalculate_campaign_global_elo(campaign.id, year=stage.year, persist=True, commit=False)
        _advance_campaign_to_next_stage(campaign, 'ewc_qualifier', data)
    else:
        recalculate_campaign_global_elo(campaign.id, year=stage.year, persist=True, commit=False)


def resolve_ewc_qualifier_match_interactive(campaign_id: int, region_slug: str, match_id: str,
                                            winner_id: Optional[int] = None,
                                            maps: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Resolve a single match in EWC Regional Qualifier (Phase 1 or Phase 2)."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'ewc_qualifier')
    if not stage:
        raise ValueError("EWC Qualifier stage not found")

    data = get_ewc_qualifier_data(campaign_id)
    reg_data = data['regions'][region_slug]

    club_states = CampaignClubState.query.filter_by(campaign_id=campaign_id).all()
    rating_lookup = {cs.club_id: cs.roster_base_rating for cs in club_states}
    form_lookup = {cs.club_id: cs.form_modifier for cs in club_states}

    resolved = resolve_ewc_qualifier_match(
        reg_data, match_id,
        winner_id=winner_id,
        maps=maps,
        rating_lookup=rating_lookup,
        form_lookup=form_lookup,
    )

    _check_and_finalize_ewc_qualifier(campaign, stage, data)
    db.session.commit()
    return {'match': resolved, 'region_data': reg_data}


def sim_ewc_qualifier_round_interactive(campaign_id: int, region_slug: str, auto_confirm: bool = True) -> Dict[str, Any]:
    """Simulate currently playable round for the region."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'ewc_qualifier')
    if not stage:
        raise ValueError("EWC Qualifier stage not found")

    data = get_ewc_qualifier_data(campaign_id)
    reg_data = data['regions'][region_slug]

    club_states = CampaignClubState.query.filter_by(campaign_id=campaign_id).all()
    rating_lookup = {cs.club_id: cs.roster_base_rating for cs in club_states}
    form_lookup = {cs.club_id: cs.form_modifier for cs in club_states}

    resolved_matches = sim_ewc_qualifier_round(reg_data, rating_lookup=rating_lookup, form_lookup=form_lookup)

    _check_and_finalize_ewc_qualifier(campaign, stage, data, auto_confirm=auto_confirm)
    db.session.commit()
    return {'resolved_count': len(resolved_matches), 'region_data': reg_data}


def sim_ewc_qualifier_region_interactive(campaign_id: int, region_slug: str, auto_confirm: bool = True) -> Dict[str, Any]:
    """Simulate all remaining matches in one region until finished."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'ewc_qualifier')
    if not stage:
        raise ValueError("EWC Qualifier stage not found")

    data = get_ewc_qualifier_data(campaign_id)
    reg_data = data['regions'][region_slug]

    club_states = CampaignClubState.query.filter_by(campaign_id=campaign_id).all()
    rating_lookup = {cs.club_id: cs.roster_base_rating for cs in club_states}
    form_lookup = {cs.club_id: cs.form_modifier for cs in club_states}

    count = sim_ewc_qualifier_remaining(reg_data, rating_lookup=rating_lookup, form_lookup=form_lookup)

    _check_and_finalize_ewc_qualifier(campaign, stage, data, auto_confirm=auto_confirm)
    db.session.commit()
    return {'simulated_count': count, 'region_data': reg_data}


def sim_ewc_qualifier_all_interactive(campaign_id: int, auto_confirm: bool = True) -> Dict[str, Any]:
    """Simulate all remaining matches across all 4 regions in EWC Qualifier."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'ewc_qualifier')
    if not stage:
        raise ValueError("EWC Qualifier stage not found")

    data = get_ewc_qualifier_data(campaign_id)
    club_states = CampaignClubState.query.filter_by(campaign_id=campaign_id).all()
    rating_lookup = {cs.club_id: cs.roster_base_rating for cs in club_states}
    form_lookup = {cs.club_id: cs.form_modifier for cs in club_states}

    total_sim = 0
    for r_slug in ['pacific', 'americas', 'emea', 'china']:
        if r_slug in data.get('regions', {}):
            reg_data = data['regions'][r_slug]
            total_sim += sim_ewc_qualifier_remaining(reg_data, rating_lookup=rating_lookup, form_lookup=form_lookup)

    _check_and_finalize_ewc_qualifier(campaign, stage, data, auto_confirm=auto_confirm)
    db.session.commit()
    return {'total_sim': total_sim, 'ewc_qualifier_data': data}


def run_ewc_qualifier_stage(campaign_id: int) -> CampaignStage:
    """Convenience full runner for EWC Qualifier stage."""
    sim_ewc_qualifier_all_interactive(campaign_id)
    return get_stage_record(campaign_id, 'ewc_qualifier')


# ─────────────────────────────────────────────────────────────────────────────
# VCT Gauntlet (16 Teams: 3x 8-team Swiss + 4-team DE) Stage Execution
# ─────────────────────────────────────────────────────────────────────────────

def get_gauntlet_data(campaign_id: int, year: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """Retrieve full VCT Gauntlet data (16 teams, 3 Swiss stages, 4-team playoffs) for a campaign."""
    stage = get_stage_record(campaign_id, 'gauntlet', year=year)
    if not stage or not stage.stage_data:
        return None
    data = json.loads(stage.stage_data)
    roster = data.get('roster', [])

    if 'host_city' not in data or not data['host_city']:
        hosts = get_season_hosts(campaign_id, stage.year)
        data['host_city'] = hosts.get('gauntlet')

    city_n = (data.get('host_city') or {}).get('city_name', 'Madrid')
    t_name = f"VCT Gauntlet {city_n} {stage.year}"
    if stage.stage_name != t_name:
        stage.stage_name = t_name

    if (
        roster
        and len(roster) == 16
        and (
            'result' not in data
            or not data['result']
            or not data['result'].get('swiss_stages')
            or (
                stage.status != 'completed'
                and not data['result'].get('is_confirmed')
                and not data['result'].get('rewards_awarded')
                and not _tournament_result_matches_roster(data['result'], roster, 16)
            )
        )
    ):
        _clear_stage_match_records(campaign_id, stage.year, 'gauntlet')
        data['result'] = init_gauntlet_state(roster)
        stage.stage_data = json.dumps(data)
        db.session.commit()

    campaign = get_campaign(campaign_id)
    if campaign:
        heal_stage_tournament_state(campaign, stage, 'gauntlet', data)

    return data


def _check_and_finalize_gauntlet(campaign: Campaign, stage: CampaignStage, data: Dict[str, Any], auto_confirm: bool = True):
    """Apply rewards, placements, and advance campaign to EWC when Gauntlet finishes."""
    res = data.get('result')
    if res and (res.get('status') == 'completed' or res.get('matches_completed')):
        res['matches_completed'] = True
        if auto_confirm:
            res['is_confirmed'] = True

        if res.get('is_confirmed') and not res.get('rewards_awarded'):
            club_states = {cs.club_id: cs for cs in CampaignClubState.query.filter_by(campaign_id=campaign.id).all()}
            _apply_masters_rewards(campaign.id, 'gauntlet', res, club_states)
            res['rewards_awarded'] = True

        if auto_confirm:
            stage.status = 'completed'
            stage.completed_at = datetime.now(timezone.utc)
            stage.stage_data = json.dumps(data)
            record_stage_placements(campaign.id, 'gauntlet', year=stage.year)
            recalculate_campaign_global_elo(campaign.id, year=stage.year, max_stage_cutoff='gauntlet', persist=True, commit=False)
            _advance_campaign_to_next_stage(campaign, 'gauntlet', data)

    stage.stage_data = json.dumps(data)
    if not (res and auto_confirm and (res.get('status') == 'completed' or res.get('matches_completed'))):
        recalculate_campaign_global_elo(campaign.id, year=stage.year, persist=True, commit=False)


def resolve_gauntlet_match_interactive(
    campaign_id: int,
    match_id: str,
    winner_id: Optional[int] = None,
    maps: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Resolve a single Gauntlet Swiss or Playoff match (simulation roll or manual)."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'gauntlet')
    if not stage:
        raise ValueError("VCT Gauntlet stage not found")

    data = get_gauntlet_data(campaign_id)
    if not data or not data.get('result'):
        raise ValueError("VCT Gauntlet data not initialized")

    gauntlet_data = data['result']
    _sync_intl_stage_ratings(campaign_id, gauntlet_data)
    resolved = resolve_gauntlet_match(gauntlet_data, match_id, winner_id=winner_id, maps=maps)

    _check_and_finalize_gauntlet(campaign, stage, data)
    db.session.commit()
    return {'match': resolved, 'gauntlet_data': gauntlet_data}


def sim_gauntlet_round_interactive(campaign_id: int, auto_confirm: bool = True) -> Dict[str, Any]:
    """Simulate all matches in the currently active Gauntlet Swiss round or Playoff wave."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'gauntlet')
    if not stage:
        raise ValueError("VCT Gauntlet stage not found")

    data = get_gauntlet_data(campaign_id)
    if not data or not data.get('result'):
        raise ValueError("VCT Gauntlet data not initialized")

    gauntlet_data = data['result']
    _sync_intl_stage_ratings(campaign_id, gauntlet_data)
    before_done = sum(1 for m in get_gauntlet_all_matches(gauntlet_data) if m.get('status') == 'completed')
    sim_gauntlet_round(gauntlet_data)
    after_done = sum(1 for m in get_gauntlet_all_matches(gauntlet_data) if m.get('status') == 'completed')

    _check_and_finalize_gauntlet(campaign, stage, data, auto_confirm=auto_confirm)
    db.session.commit()
    return {'sim_count': max(0, after_done - before_done), 'gauntlet_data': gauntlet_data}


def sim_gauntlet_tournament_interactive(campaign_id: int, auto_confirm: bool = True) -> Dict[str, Any]:
    """Simulate all remaining Gauntlet matches through Grand Final."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'gauntlet')
    if not stage:
        raise ValueError("VCT Gauntlet stage not found")

    data = get_gauntlet_data(campaign_id)
    if not data or not data.get('result'):
        raise ValueError("VCT Gauntlet data not initialized")

    gauntlet_data = data['result']
    _sync_intl_stage_ratings(campaign_id, gauntlet_data)
    sim_gauntlet_remaining(gauntlet_data)

    _check_and_finalize_gauntlet(campaign, stage, data, auto_confirm=auto_confirm)
    db.session.commit()
    return {'gauntlet_data': gauntlet_data}


def run_gauntlet_stage(campaign_id: int, auto_confirm: bool = True) -> Dict[str, Any]:
    """Execute full 16-team VCT Gauntlet tournament."""
    sim_gauntlet_tournament_interactive(campaign_id, auto_confirm=auto_confirm)
    stage = get_stage_record(campaign_id, 'gauntlet')
    return json.loads(stage.stage_data) if stage and stage.stage_data else {}


# ─────────────────────────────────────────────────────────────────────────────
# Esports World Cup (EWC) Stage Execution & Interactive Resolving
# ─────────────────────────────────────────────────────────────────────────────

def get_ewc_data(campaign_id: int, year: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """Retrieve full 24-team EWC data (Swiss Qualifier, Main Swiss, Playoffs, standings) for a campaign."""
    stage = get_stage_record(campaign_id, 'ewc', year=year)
    if not stage or not stage.stage_data:
        return None
    data = json.loads(stage.stage_data)
    roster = data.get('roster', [])
    dirty = False

    if 'host_city' not in data or not data['host_city']:
        hosts = get_season_hosts(campaign_id, stage.year)
        data['host_city'] = hosts.get('ewc')
        if data['host_city']:
            stage.stage_name = f"Esports World Cup {data['host_city']['city_name']} {stage.year}"
        dirty = True

    if (
        roster
        and len(roster) == 24
        and (
            'result' not in data
            or not data['result']
            or not data['result'].get('swiss_stages')
            or (
                stage.status != 'completed'
                and not data['result'].get('is_confirmed')
                and not data['result'].get('rewards_awarded')
                and not _tournament_result_matches_roster(data['result'], roster, 24)
            )
        )
    ):
        _clear_stage_match_records(campaign_id, stage.year, 'ewc')
        alloc = data.get('allocation') or {}
        st_name = stage.stage_name or f"Esports World Cup {stage.year}"
        data['result'] = init_ewc_state(
            roster,
            direct_main_swiss=alloc.get('direct_main_swiss'),
            qualifier_teams=(alloc.get('regional_qualifiers', []) + alloc.get('at_large_teams', [])) or None,
            tournament_name=st_name,
        )
        dirty = True

    _hydrate_v2_result_logos(data.get('result'), roster=roster)
    if dirty:
        stage.stage_data = json.dumps(data)
        db.session.commit()

    campaign = get_campaign(campaign_id)
    if campaign:
        heal_stage_tournament_state(campaign, stage, 'ewc', data)

    return data


def _apply_ewc_rewards(res: Dict[str, Any], club_states: Dict[int, CampaignClubState]) -> None:
    """Award story ratings for EWC (Champion +5, Runner-up +3, 3rd +2, 4th +1)."""
    def _boost(team_obj, pts):
        if not team_obj:
            return
        cid = team_obj.get('id') or team_obj.get('club_id') if isinstance(team_obj, dict) else team_obj
        if cid in club_states:
            club_states[cid].story_rating = min(99, club_states[cid].story_rating + pts)

    _boost(res.get('champion'), 5)
    _boost(res.get('runner_up'), 3)
    third = res.get('third_place')
    fourth = res.get('fourth_place')
    if third or fourth:
        _boost(third, 2)
        _boost(fourth, 1)
    else:
        sf_teams = res.get('semifinalists') or []
        seen_sf = set()
        for idx, t in enumerate(sf_teams, start=3):
            cid = t.get('id') or t.get('club_id') if isinstance(t, dict) else t
            if cid and cid not in seen_sf:
                seen_sf.add(cid)
                _boost(t, 2 if idx == 3 else 1)


def _check_and_finalize_ewc(campaign: Campaign, stage: CampaignStage, data: Dict[str, Any], auto_confirm: bool = True):
    """Award story ratings, record placements, and advance campaign when EWC completes."""
    res = data.get('result')
    if res and (res.get('status') == 'completed' or res.get('matches_completed')):
        res['matches_completed'] = True
        if auto_confirm:
            res['is_confirmed'] = True

        if res.get('is_confirmed') and not res.get('rewards_awarded'):
            club_states = {cs.club_id: cs for cs in CampaignClubState.query.filter_by(campaign_id=campaign.id).all()}
            _apply_ewc_rewards(res, club_states)
            res['rewards_awarded'] = True

        if auto_confirm:
            stage.status = 'completed'
            stage.completed_at = datetime.now(timezone.utc)
            stage.stage_data = json.dumps(data)
            record_stage_placements(campaign.id, 'ewc', year=stage.year)
            recalculate_campaign_global_elo(campaign.id, year=stage.year, max_stage_cutoff='ewc', persist=True, commit=False)
            _advance_campaign_to_next_stage(campaign, 'ewc', data)

    stage.stage_data = json.dumps(data)
    if not (res and auto_confirm and (res.get('status') == 'completed' or res.get('matches_completed'))):
        recalculate_campaign_global_elo(campaign.id, year=stage.year, persist=True, commit=False)


def resolve_ewc_match_interactive(campaign_id: int, match_id: str,
                                  winner_id: Optional[int] = None,
                                  maps: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Resolve a single EWC match by manual input or single simulation roll."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'ewc')
    if not stage:
        raise ValueError("EWC stage not found")

    data = get_ewc_data(campaign_id)
    if not data or not data.get('result'):
        raise ValueError("EWC data not initialized")

    ewc_data = data['result']
    _sync_intl_stage_ratings(campaign_id, ewc_data)
    resolved = resolve_ewc_match(ewc_data, match_id, winner_id=winner_id, maps=maps)

    _check_and_finalize_ewc(campaign, stage, data)
    db.session.commit()
    return {'match': resolved, 'ewc_data': ewc_data}


def sim_ewc_round_interactive(campaign_id: int, auto_confirm: bool = True) -> Dict[str, Any]:
    """Simulate all currently playable pending matches in the active round/wave of EWC."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'ewc')
    if not stage:
        raise ValueError("EWC stage not found")

    data = get_ewc_data(campaign_id)
    if not data or not data.get('result'):
        raise ValueError("EWC data not initialized")

    ewc_data = data['result']
    _sync_intl_stage_ratings(campaign_id, ewc_data)
    sim_count = sim_ewc_round(ewc_data)

    _check_and_finalize_ewc(campaign, stage, data, auto_confirm=auto_confirm)
    db.session.commit()
    return {'sim_count': sim_count, 'ewc_data': ewc_data}


def sim_ewc_tournament_interactive(campaign_id: int, auto_confirm: bool = True) -> Dict[str, Any]:
    """Simulate all remaining matches in EWC until Grand Final completes."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'ewc')
    if not stage:
        raise ValueError("EWC stage not found")

    data = get_ewc_data(campaign_id)
    if not data or not data.get('result'):
        raise ValueError("EWC data not initialized")

    ewc_data = data['result']
    _sync_intl_stage_ratings(campaign_id, ewc_data)
    sim_ewc_remaining(ewc_data)

    _check_and_finalize_ewc(campaign, stage, data, auto_confirm=auto_confirm)
    db.session.commit()
    return {'ewc_data': ewc_data}


def run_ewc_stage(campaign_id: int) -> Dict[str, Any]:
    """Execute Esports World Cup (EWC) 24-team international tournament."""
    sim_ewc_tournament_interactive(campaign_id)
    stage = get_stage_record(campaign_id, 'ewc')
    return json.loads(stage.stage_data) if stage and stage.stage_data else {}


# ─────────────────────────────────────────────────────────────────────────────
# Official Championship Points (CP) Engine Integration
# ─────────────────────────────────────────────────────────────────────────────

from engine.points import get_stage_points, sort_championship_points_leaderboard, determine_champions_slots


def award_stage_cp(campaign_id: int, stage_key: str, results_list: List[Dict[str, Any]]) -> int:
    """Record stage placements/differentials and award CP (unless Config.ENABLE_CHAMPIONSHIP_POINTS is paused)."""
    cp_enabled = bool(getattr(Config, 'ENABLE_CHAMPIONSHIP_POINTS', True))
    awarded_count = 0
    for res in results_list:
        club_id = res['club_id']
        rank = res.get('rank')
        reg_wins = res.get('regular_wins', 0)

        state = CampaignClubState.query.filter_by(campaign_id=campaign_id, club_id=club_id).first()
        if not state:
            continue

        if stage_key in ('stage1_regular', 'stage2_regular'):
            old_wins = state.get_stage_rank(stage_key) or 0
            if cp_enabled:
                old_pts = get_stage_points(stage_key, regular_wins=old_wins)
                new_pts = get_stage_points(stage_key, regular_wins=reg_wins)
                state.championship_points = max(0, (state.championship_points or 0) - old_pts + new_pts)
            else:
                state.championship_points = 0
            state.regular_season_wins = max(0, (state.regular_season_wins or 0) - old_wins + reg_wins)
            state.set_stage_rank(stage_key, reg_wins)
        else:
            old_rank = state.get_stage_rank(stage_key)
            if cp_enabled:
                old_pts = get_stage_points(stage_key, rank=old_rank) if old_rank else 0
                new_pts = get_stage_points(stage_key, rank=rank)
                state.championship_points = max(0, (state.championship_points or 0) - old_pts + new_pts)
            else:
                state.championship_points = 0
            if rank:
                state.set_stage_rank(stage_key, rank)

        if 'map_diff' in res:
            state.map_differential = (state.map_differential or 0) + res['map_diff']
        if 'round_diff' in res:
            state.round_differential = (state.round_differential or 0) + res['round_diff']

        awarded_count += 1

    db.session.commit()
    return awarded_count if cp_enabled else 0


def get_championship_leaderboard(campaign_id: int, region_slug: Optional[str] = None) -> List[Dict[str, Any]]:
    """Return Global Elo standings (or legacy CP leaderboard if CP re-enabled)."""
    if getattr(Config, 'ENABLE_GLOBAL_ELO', True) and not getattr(Config, 'ENABLE_CHAMPIONSHIP_POINTS', False):
        return get_global_elo_leaderboard(campaign_id, region_slug=region_slug)

    query = (
        CampaignClubState.query
        .options(joinedload(CampaignClubState.club).joinedload(Club.region))
        .filter_by(campaign_id=campaign_id)
        .join(Club)
        .join(Region)
    )
    if region_slug:
        query = query.filter(Region.slug == region_slug)

    states = query.all()
    teams_payload = []
    for s in states:
        try:
            ranks = json.loads(s.stage_ranks or '{}')
        except Exception:
            ranks = {}
        teams_payload.append({
            'club_id': s.club_id,
            'name': s.club.name,
            'short_code': s.club.short_code,
            'logo_url': s.club.logo_url,
            'region_slug': s.club.region.slug if s.club.region else '',
            'is_partner': s.is_partner,
            'championship_points': s.championship_points or 0,
            'story_rating': s.story_rating,
            'player_bonus': s.player_bonus or 0,
            'roster_base_rating': s.roster_base_rating,
            'effective_rating': s.effective_rating,
            'stage2_rank': ranks.get('stage2_playoffs'),
            'gauntlet_rank': ranks.get('gauntlet'),
            'master_rank': ranks.get('master') or ranks.get('major'),
            'stage1_rank': ranks.get('stage1_playoffs'),
            'major_rank': ranks.get('major'),
            'kickoff_rank': ranks.get('kickoff'),
            'regular_season_wins': s.regular_season_wins or 0,
            'map_differential': s.map_differential or 0,
            'round_differential': s.round_differential or 0,
        })

    return sort_championship_points_leaderboard(teams_payload)


def get_champions_paris_qualifiers(campaign_id: int, region_slug: str) -> Dict[str, Any]:
    """Calculate the 4 Champions qualifiers for a region according to VCT 2025 rules."""
    leaderboard = get_championship_leaderboard(campaign_id, region_slug=region_slug)
    return determine_champions_slots(leaderboard)


# ─────────────────────────────────────────────────────────────────────────────
# Open Qualifier Stage 2 Execution & Interactive Resolving
# ─────────────────────────────────────────────────────────────────────────────

def _prepare_oq_stage2_stage(campaign: Campaign):
    """Assemble 16 teams per region for Open Qualifier Stage 2:
    - 4 relegated teams from Stage 1 (ranks 9-12)
    - 12 non-Stage 1 challenger teams in the region
    - Top 8 from Stage 1 stay safe and are stored as 'retained_teams'.
    """
    stage_record = CampaignStage.query.filter_by(
        campaign_id=campaign.id, year=campaign.current_year, stage_key='oq_stage2'
    ).first()

    stage1_rec = CampaignStage.query.filter_by(
        campaign_id=campaign.id, year=campaign.current_year, stage_key='stage1'
    ).first()

    states = {cs.club_id: cs for cs in CampaignClubState.query.filter_by(campaign_id=campaign.id).all()}
    s1_data = json.loads(stage1_rec.stage_data) if (stage1_rec and stage1_rec.stage_data) else {}
    s1_regional = s1_data.get('regional_results', {})

    regions_data = {}
    retained_all = {}

    for r_slug in ['pacific', 'americas', 'emea', 'china']:
        reg_s1 = s1_regional.get(r_slug, {})
        standings = reg_s1.get('standings', [])

        retained_teams = []
        relegated_teams = []

        if len(standings) >= 12:
            retained_teams = [s['team'] for s in standings[:8]]
            relegated_teams = [s['team'] for s in standings[8:12]]
        else:
            roster = s1_data.get('rosters', {}).get(r_slug, [])
            retained_teams = roster[:8]
            relegated_teams = roster[8:12]

        retained_ids = {t.get('id') or t.get('club_id') for t in retained_teams}
        retained_all[r_slug] = retained_teams

        region_obj = Region.query.filter_by(slug=r_slug).first()
        all_clubs = Club.query.filter_by(region_id=region_obj.id, is_active=True).all() if region_obj else []

        relegated_ids = {t.get('id') or t.get('club_id') for t in relegated_teams}
        relegated_clubs = [c for c in all_clubs if c.id in relegated_ids]
        challenger_clubs = [c for c in all_clubs if c.id not in retained_ids and c.id not in relegated_ids]

        # Order: 4 relegated clubs (seeds 1-4) followed by 12 challenger clubs (seeds 5-16 sorted by rating)
        sorted_clubs = relegated_clubs + sorted(challenger_clubs, key=lambda c: -c.current_rating)

        participants = []
        for idx, c in enumerate(sorted_clubs):
            cs = states.get(c.id)
            participants.append({
                'id': c.id,
                'name': c.name,
                'short_code': c.short_code,
                'region_slug': r_slug,
                'region': r_slug,
                'is_partner': cs.is_partner if cs else False,
                'story_rating': cs.story_rating if cs else c.current_rating,
                'form_modifier': cs.form_modifier if cs else 0,
                'effective_rating': cs.effective_rating if cs else c.current_rating,
                'logo_url': c.logo_url,
                'seed': idx + 1,
            })

        if len(participants) == 16:
            reg_state = init_open_qualifier_region_state(r_slug, participants)
            regions_data[r_slug] = reg_state

    if not stage_record:
        stage_record = CampaignStage(
            campaign_id=campaign.id,
            year=campaign.current_year,
            stage_key='oq_stage2',
            stage_name=f'Open Qualifier Stage 2 {campaign.current_year}',
            status='pending',
            stage_data=json.dumps({
                'regions': regions_data,
                'retained_teams': retained_all,
            }),
        )
        db.session.add(stage_record)
    else:
        curr_data = json.loads(stage_record.stage_data) if stage_record.stage_data else {}
        curr_data['retained_teams'] = retained_all
        oq_rosters = {r: reg.get('teams', []) for r, reg in regions_data.items()}
        _sync_unconfirmed_regional_results(stage_record, curr_data, 'regions', oq_rosters, regions_data)
        stage_record.stage_data = json.dumps(curr_data)


def get_oq_stage2_data(campaign_id: int, year: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """Retrieve full Open Qualifier Stage 2 data for a campaign (supports historical year replay)."""
    campaign = get_campaign(campaign_id)
    target_year = year or (campaign.current_year if campaign else None)
    is_current = campaign and target_year == campaign.current_year
    stage = get_stage_record(campaign_id, 'oq_stage2', year=target_year)
    if (not stage or not stage.stage_data) and is_current:
        if _is_prereq_stage_ready(campaign_id, target_year, 'stage1') and _is_prereq_stage_ready(campaign_id, target_year, 'ewc'):
            _prepare_oq_stage2_stage(campaign)
            db.session.commit()
            stage = get_stage_record(campaign_id, 'oq_stage2', year=target_year)
    if not stage or not stage.stage_data:
        return None
    data = json.loads(stage.stage_data)
    if campaign and is_current:
        heal_stage_regional_state(campaign, stage, 'oq_stage2', data)
    return data


def _check_and_finalize_oq_stage2(campaign: Campaign, stage: CampaignStage, data: Dict[str, Any], auto_confirm: bool = True):
    """Update dynamic ratings and advance campaign to Stage 2 when all 4 regions complete."""
    all_regions = ['pacific', 'americas', 'emea', 'china']
    club_states = {cs.club_id: cs for cs in CampaignClubState.query.filter_by(campaign_id=campaign.id).all()}

    for r_slug in all_regions:
        reg_res = data.get('regions', {}).get(r_slug)
        if reg_res:
            is_done, _ = is_stage_region_actually_completed('open_qualifier', reg_res)
            if is_done and (reg_res.get('status') == 'completed' or reg_res.get('matches_completed')):
                reg_res['matches_completed'] = True
                if auto_confirm:
                    reg_res['is_confirmed'] = True

            if reg_res.get('is_confirmed') and not reg_res.get('ratings_awarded'):
                qual_ids = {t['id'] for t in reg_res.get('qualified_teams', [])}
                for cid in qual_ids:
                    if cid in club_states:
                        club_states[cid].story_rating = min(99, club_states[cid].story_rating + 2)
                for s in reg_res.get('swiss_standings', []):
                    cid = s['club_id']
                    if s['wins'] == 0 and cid in club_states:
                        club_states[cid].story_rating = max(60, club_states[cid].story_rating - 1)
                reg_res['ratings_awarded'] = True

    stage.stage_data = json.dumps(data)

    if auto_confirm and all(data.get('regions', {}).get(r, {}).get('status') == 'completed' for r in all_regions):
        for r in all_regions:
            data.get('regions', {}).get(r, {})['is_confirmed'] = True
        stage.status = 'completed'
        stage.completed_at = datetime.now(timezone.utc)
        record_stage_placements(campaign.id, 'oq_stage2', year=stage.year)
        recalculate_campaign_global_elo(campaign.id, year=stage.year, persist=True, commit=False)
        _advance_campaign_to_next_stage(campaign, 'oq_stage2', data)
    else:
        recalculate_campaign_global_elo(campaign.id, year=stage.year, persist=True, commit=False)


def resolve_oq_stage2_match(campaign_id: int, region_slug: str, match_id: str,
                            winner_id: Optional[int] = None,
                            maps: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Resolve an Open Qualifier Stage 2 match by manual input or single simulation roll."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'oq_stage2')
    if not stage:
        raise ValueError("Open Qualifier Stage 2 not found")

    data = get_oq_stage2_data(campaign_id)
    reg_data = data['regions'][region_slug]
    club_states = CampaignClubState.query.filter_by(campaign_id=campaign_id).all()
    rating_lookup = {cs.club_id: cs.roster_base_rating for cs in club_states}
    form_lookup = {cs.club_id: cs.form_modifier for cs in club_states}

    resolved = resolve_open_qualifier_match(
        reg_data, match_id,
        winner_id=winner_id,
        maps=maps,
        rating_lookup=rating_lookup,
        form_lookup=form_lookup,
    )
    _check_and_finalize_oq_stage2(campaign, stage, data)
    db.session.commit()
    return {'match': resolved, 'region_data': reg_data}


def sim_oq_stage2_round(campaign_id: int, region_slug: str, auto_confirm: bool = True) -> Dict[str, Any]:
    """Simulate active round in Open Qualifier Stage 2 for a region."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'oq_stage2')
    if not stage:
        raise ValueError("Open Qualifier Stage 2 not found")

    data = get_oq_stage2_data(campaign_id)
    reg_data = data['regions'][region_slug]
    club_states = CampaignClubState.query.filter_by(campaign_id=campaign_id).all()
    rating_lookup = {cs.club_id: cs.roster_base_rating for cs in club_states}
    form_lookup = {cs.club_id: cs.form_modifier for cs in club_states}

    sim_count = sim_open_qualifier_round(reg_data, rating_lookup=rating_lookup, form_lookup=form_lookup)
    _check_and_finalize_oq_stage2(campaign, stage, data, auto_confirm=auto_confirm)
    db.session.commit()
    return {'sim_count': sim_count, 'region_data': reg_data}


def sim_oq_stage2_region(campaign_id: int, region_slug: str, auto_confirm: bool = True) -> Dict[str, Any]:
    """Simulate all remaining matches for a single region in Open Qualifier Stage 2."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'oq_stage2')
    if not stage:
        raise ValueError("Open Qualifier Stage 2 not found")

    data = get_oq_stage2_data(campaign_id)
    reg_data = data['regions'][region_slug]
    club_states = CampaignClubState.query.filter_by(campaign_id=campaign_id).all()
    rating_lookup = {cs.club_id: cs.roster_base_rating for cs in club_states}
    form_lookup = {cs.club_id: cs.form_modifier for cs in club_states}

    sim_open_qualifier_remaining(reg_data, rating_lookup=rating_lookup, form_lookup=form_lookup)
    _check_and_finalize_oq_stage2(campaign, stage, data, auto_confirm=auto_confirm)
    db.session.commit()
    return {'region_data': reg_data}


def sim_oq_stage2_all(campaign_id: int, auto_confirm: bool = True) -> Dict[str, Any]:
    """Simulate all 4 regions in Open Qualifier Stage 2 to completion."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'oq_stage2')
    if not stage:
        raise ValueError("Open Qualifier Stage 2 not found")

    data = get_oq_stage2_data(campaign_id)
    club_states = CampaignClubState.query.filter_by(campaign_id=campaign_id).all()
    rating_lookup = {cs.club_id: cs.roster_base_rating for cs in club_states}
    form_lookup = {cs.club_id: cs.form_modifier for cs in club_states}

    for r_slug in ['pacific', 'americas', 'emea', 'china']:
        if r_slug in data.get('regions', {}):
            reg_data = data['regions'][r_slug]
            sim_open_qualifier_remaining(reg_data, rating_lookup=rating_lookup, form_lookup=form_lookup)

    _check_and_finalize_oq_stage2(campaign, stage, data, auto_confirm=auto_confirm)
    db.session.commit()
    return {'data': data}


# ─────────────────────────────────────────────────────────────────────────────
# VCT Stage 2 Execution & Interactive Resolving
# ─────────────────────────────────────────────────────────────────────────────

def _prepare_stage2_stage(campaign: Campaign):
    """Assemble 12 teams per region for VCT Stage 2:
    - 8 retained teams from Stage 1 (Ranks 1-8)
    - 4 promoted teams from Open Qualifier Stage 2 (or Stage 1 fallback)
    """
    stage2_record = CampaignStage.query.filter_by(
        campaign_id=campaign.id, year=campaign.current_year, stage_key='stage2'
    ).first()

    oq_stage2_rec = CampaignStage.query.filter_by(
        campaign_id=campaign.id, year=campaign.current_year, stage_key='oq_stage2'
    ).first()

    stage1_rec = CampaignStage.query.filter_by(
        campaign_id=campaign.id, year=campaign.current_year, stage_key='stage1'
    ).first()

    states = {cs.club_id: cs for cs in CampaignClubState.query.filter_by(campaign_id=campaign.id).all()}
    rosters = {}
    regional_results = {}

    oq_s2_data = json.loads(oq_stage2_rec.stage_data) if (oq_stage2_rec and oq_stage2_rec.stage_data) else {}
    s1_data = json.loads(stage1_rec.stage_data) if (stage1_rec and stage1_rec.stage_data) else {}

    for r_slug in ['pacific', 'americas', 'emea', 'china']:
        prepared_roster = []

        # 1. Preferred source: 8 retained + 4 qualified from OQ Stage 2
        if oq_s2_data and 'retained_teams' in oq_s2_data and r_slug in oq_s2_data['retained_teams']:
            retained = oq_s2_data['retained_teams'].get(r_slug, [])
            reg_oq = oq_s2_data.get('regions', {}).get(r_slug, {})
            promoted = reg_oq.get('qualified_teams', [])

            for idx, t in enumerate(retained):
                c_id = t.get('id') or t.get('club_id')
                cs = states.get(c_id)
                prepared_roster.append({
                    'id': c_id,
                    'name': t.get('name'),
                    'short_code': t.get('short_code'),
                    'region_slug': r_slug,
                    'region': r_slug,
                    'stage1_rank': idx + 1,
                    'seed': idx + 1,
                    'story_rating': cs.story_rating if cs else t.get('story_rating', 80),
                    'form_modifier': cs.form_modifier if cs else 0,
                    'effective_rating': cs.effective_rating if cs else 80,
                    'logo_url': (cs.club.logo_url if cs and cs.club else None) or t.get('logo_url'),
                })

            for idx, t in enumerate(promoted):
                c_id = t.get('id') or t.get('club_id')
                cs = states.get(c_id)
                prepared_roster.append({
                    'id': c_id,
                    'name': t.get('name'),
                    'short_code': t.get('short_code'),
                    'region_slug': r_slug,
                    'region': r_slug,
                    'stage1_rank': 9 + idx,
                    'seed': 9 + idx,
                    'story_rating': cs.story_rating if cs else t.get('story_rating', 80),
                    'form_modifier': cs.form_modifier if cs else 0,
                    'effective_rating': cs.effective_rating if cs else 80,
                    'logo_url': (cs.club.logo_url if cs and cs.club else None) or t.get('logo_url'),
                })

        # 2. Fallback: if oq_stage2 not available, pull directly from Stage 1 standings/roster
        if len(prepared_roster) != 12 and s1_data:
            s1_regional = s1_data.get('regional_results', {})
            reg_s1 = s1_regional.get(r_slug, {})
            st_list = reg_s1.get('standings', [])
            if len(st_list) >= 12:
                for idx, item in enumerate(st_list[:12]):
                    t = item['team']
                    c_id = t.get('id') or t.get('club_id')
                    cs = states.get(c_id)
                    prepared_roster.append({
                        'id': c_id,
                        'name': t.get('name'),
                        'short_code': t.get('short_code'),
                        'region_slug': r_slug,
                        'region': r_slug,
                        'stage1_rank': idx + 1,
                        'seed': idx + 1,
                        'story_rating': cs.story_rating if cs else t.get('story_rating', 80),
                        'form_modifier': cs.form_modifier if cs else 0,
                        'effective_rating': cs.effective_rating if cs else 80,
                        'logo_url': (cs.club.logo_url if cs and cs.club else None) or t.get('logo_url'),
                    })
            else:
                s1_raw_roster = s1_data.get('rosters', {}).get(r_slug, [])
                for idx, t in enumerate(s1_raw_roster):
                    c_id = t.get('id') or t.get('club_id')
                    cs = states.get(c_id)
                    prepared_roster.append({
                        'id': c_id,
                        'name': t.get('name'),
                        'short_code': t.get('short_code'),
                        'region_slug': r_slug,
                        'region': r_slug,
                        'stage1_rank': idx + 1,
                        'seed': idx + 1,
                        'story_rating': cs.story_rating if cs else t.get('story_rating', 80),
                        'form_modifier': cs.form_modifier if cs else 0,
                        'effective_rating': cs.effective_rating if cs else 80,
                        'logo_url': (cs.club.logo_url if cs and cs.club else None) or t.get('logo_url'),
                    })

        rosters[r_slug] = prepared_roster
        if len(prepared_roster) == 12:
            regional_results[r_slug] = init_stage2_region_state(r_slug, prepared_roster)

    if not stage2_record:
        stage2_record = CampaignStage(
            campaign_id=campaign.id,
            year=campaign.current_year,
            stage_key='stage2',
            stage_name=f'VCT Stage 2 {campaign.current_year}',
            status='pending',
            stage_data=json.dumps({'rosters': rosters, 'regional_results': regional_results}),
        )
        db.session.add(stage2_record)
    else:
        s2_data = json.loads(stage2_record.stage_data) if stage2_record.stage_data else {}
        s2_data['rosters'] = rosters
        _sync_unconfirmed_regional_results(stage2_record, s2_data, 'regional_results', rosters, regional_results)
        stage2_record.stage_data = json.dumps(s2_data)


def get_stage2_data(campaign_id: int, year: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """Retrieve full Stage 2 data (rosters, regional_results) for a campaign."""
    campaign = get_campaign(campaign_id)
    target_year = year or (campaign.current_year if campaign else None)
    is_current = campaign and target_year == campaign.current_year
    stage = get_stage_record(campaign_id, 'stage2', year=target_year)
    if (not stage or not stage.stage_data) and is_current:
        if _is_prereq_stage_ready(campaign_id, target_year, 'oq_stage2') and _is_prereq_stage_ready(campaign_id, target_year, 'stage1'):
            _prepare_stage2_stage(campaign)
            db.session.commit()
            stage = get_stage_record(campaign_id, 'stage2', year=target_year)
    if not stage or not stage.stage_data:
        return None
    data = json.loads(stage.stage_data)

    rosters = data.get('rosters', {})
    reg_results = data.get('regional_results', {})
    changed = False
    for r_slug in ['pacific', 'americas', 'emea', 'china']:
        if (r_slug not in reg_results or not reg_results[r_slug]) and r_slug in rosters and len(rosters[r_slug]) == 12:
            reg_results[r_slug] = init_stage2_region_state(r_slug, rosters[r_slug])
            changed = True
    if changed:
        data['regional_results'] = reg_results
        stage.stage_data = json.dumps(data)
        db.session.commit()

    campaign = get_campaign(campaign_id)
    if campaign:
        heal_stage_regional_state(campaign, stage, 'stage2', data)

    return data


def _compute_and_apply_champions_allocation(
    campaign: Campaign,
    stage2_data: Dict[str, Any],
    force: bool = False,
) -> Dict[str, Any]:
    """Freeze immutable Champions Qualification Snapshot after Stage 2 and allocate 32 Champions slots."""
    all_regions = ['pacific', 'americas', 'emea', 'china']
    existing_alloc = stage2_data.get('champions_allocation')
    if (
        not force
        and isinstance(existing_alloc, dict)
        and existing_alloc.get('snapshot_locked')
        and len(existing_alloc.get('stage1_teams', [])) == 16
        and len(existing_alloc.get('stage2_direct', [])) == 8
        and len(existing_alloc.get('stage3_direct', [])) == 8
    ):
        return {
            **existing_alloc,
            'roster': (
                existing_alloc.get('stage3_direct', [])
                + existing_alloc.get('stage2_direct', [])
                + existing_alloc.get('stage1_teams', [])
            ),
        }

    replay_res = _compute_season_global_elo_state(
        campaign.id, target_year=campaign.current_year, max_stage_cutoff='stage2'
    )
    elo_snapshot = build_elo_snapshot_ranked(
        replay_res.get('standings', []), h2h_matrix=replay_res.get('h2h_matrix')
    )
    snapshot_payload = _build_elo_snapshot_payload(
        replay_res.get('standings', []),
        'champions_qualification',
        campaign.current_year,
        'stage2',
    )
    s2_standings_by_reg = {
        r: stage2_data.get('regional_results', {}).get(r, {}).get('standings', [])
        for r in all_regions
    }
    alloc = allocate_champions_32_teams(s2_standings_by_reg, elo_snapshot)
    stage2_data['champions_allocation'] = {
        'stage1_teams': alloc['stage1_teams'],
        'stage1_regional': alloc['stage1_regional'],
        'stage1_at_large': alloc['stage1_at_large'],
        'stage2_direct': alloc['stage2_direct'],
        'stage3_direct': alloc['stage3_direct'],
        'regional_summary': alloc['regional_summary'],
        'elo_snapshot': snapshot_payload,
        'snapshot_locked': True,
    }
    for r in all_regions:
        reg_d = stage2_data.get('regional_results', {}).get(r)
        if isinstance(reg_d, dict):
            reg_d['champions_qualifiers'] = alloc['regional_summary'].get(r, [])
    return alloc


def _prepare_champion_stage(campaign: Campaign, qualifiers: Optional[Any] = None):
    """Assemble 32 unique Champions teams (Stage 3 Elo Top 8 + Stage 2 Direct 8 + Stage 1 16)."""
    champ_stage = CampaignStage.query.filter_by(
        campaign_id=campaign.id, year=campaign.current_year, stage_key='champion'
    ).first()

    alloc: Optional[Dict[str, Any]] = None
    if isinstance(qualifiers, dict) and len(qualifiers.get('roster', [])) == 32:
        alloc = qualifiers
    elif _is_prereq_stage_ready(campaign.id, campaign.current_year, 'stage2'):
        s2_stage = get_stage_record(campaign.id, 'stage2', year=campaign.current_year)
        if s2_stage and s2_stage.stage_data:
            s2_data = json.loads(s2_stage.stage_data)
            saved_alloc = s2_data.get('champions_allocation')
            if isinstance(saved_alloc, dict) and len(saved_alloc.get('stage1_teams', [])) == 16:
                alloc = {
                    **saved_alloc,
                    'roster': (
                        saved_alloc.get('stage3_direct', [])
                        + saved_alloc.get('stage2_direct', [])
                        + saved_alloc.get('stage1_teams', [])
                    ),
                }
            else:
                elo_snapshot = get_campaign_global_elo_snapshot(campaign.id)
                s2_standings_by_reg = {
                    r: s2_data.get('regional_results', {}).get(r, {}).get('standings', [])
                    for r in ['pacific', 'americas', 'emea', 'china']
                }
                alloc = allocate_champions_32_teams(s2_standings_by_reg, elo_snapshot)

    hosts = get_season_hosts(campaign.id, campaign.current_year)
    champ_host = hosts.get('champion')
    champ_city = champ_host['city_name'] if champ_host else 'Seoul'
    st_name = f'VALORANT Champions {champ_city} {campaign.current_year}'

    if alloc and len(alloc.get('roster', [])) == 32:
        roster = alloc['roster']
        champ_result = init_champion_state(
            roster,
            stage1_teams=alloc['stage1_teams'],
            stage2_direct=alloc['stage2_direct'],
            stage3_direct=alloc['stage3_direct'],
            tournament_name=st_name,
        )
        alloc_meta = {
            'stage1_teams': alloc.get('stage1_teams', alloc.get('stage1_regional', []) + alloc.get('stage1_at_large', [])),
            'stage1_regional': alloc.get('stage1_regional', []),
            'stage1_at_large': alloc.get('stage1_at_large', []),
            'stage2_direct': alloc.get('stage2_direct', []),
            'stage3_direct': alloc.get('stage3_direct', []),
            'regional_summary': alloc.get('regional_summary', {}),
        }
        ch_snapshot = alloc.get('elo_snapshot')
        ch_locked = bool(alloc.get('snapshot_locked', bool(ch_snapshot)))
    else:
        roster = []
        champ_result = {}
        alloc_meta = {}
        ch_snapshot = None
        ch_locked = False

    if not champ_stage:
        champ_stage = CampaignStage(
            campaign_id=campaign.id,
            year=campaign.current_year,
            stage_key='champion',
            stage_name=st_name,
            status='pending',
            stage_data=json.dumps({
                'roster': roster,
                'allocation': alloc_meta,
                'elo_snapshot': ch_snapshot,
                'snapshot_locked': ch_locked,
                'result': champ_result,
                'host_city': champ_host,
            }),
        )
        db.session.add(champ_stage)
    else:
        c_data = json.loads(champ_stage.stage_data) if champ_stage.stage_data else {}
        prev_locked = bool(c_data.get('snapshot_locked'))
        if len(roster) == 32 and not (prev_locked and len(c_data.get('roster', [])) == 32):
            c_data['roster'] = roster
            c_data['allocation'] = alloc_meta
            if ch_snapshot:
                c_data['elo_snapshot'] = ch_snapshot
            c_data['snapshot_locked'] = ch_locked
        existing_res = c_data.get('result')
        active_roster = c_data.get('roster', [])
        if len(active_roster) == 32 and champ_result:
            needs_rebuild = (
                not existing_res
                or not existing_res.get('swiss_stages')
                or (
                    champ_stage.status != 'completed'
                    and not existing_res.get('is_confirmed')
                    and not existing_res.get('rewards_awarded')
                    and (not prev_locked or not _champion_result_matches_roster(existing_res, active_roster))
                )
            )
            if needs_rebuild:
                _clear_stage_match_records(campaign.id, campaign.current_year, 'champion')
                c_data['result'] = champ_result
        if 'host_city' not in c_data or not c_data['host_city']:
            c_data['host_city'] = champ_host
        champ_stage.stage_name = st_name
        champ_stage.stage_data = json.dumps(c_data)


def _check_and_finalize_stage2(campaign: Campaign, stage: CampaignStage, data: Dict[str, Any], auto_confirm: bool = True):
    """Update Stage 2 regional standings, tentative/global Champions slots, and advance to Champions."""
    all_regions = ['pacific', 'americas', 'emea', 'china']
    club_states = {cs.club_id: cs for cs in CampaignClubState.query.filter_by(campaign_id=campaign.id).all()}
    elo_snapshot = None

    for r_slug, reg_data in data.get('regional_results', {}).items():
        if (reg_data.get('status') == 'completed' or reg_data.get('matches_completed')):
            reg_data['matches_completed'] = True
            if auto_confirm:
                reg_data['is_confirmed'] = True

            if reg_data.get('is_confirmed') and not reg_data.get('rewards_awarded'):
                reg_awards = []
                for s in reg_data.get('alpha_standings', []) + reg_data.get('omega_standings', []):
                    reg_awards.append({
                        'club_id': s['club_id'],
                        'regular_wins': s['wins'],
                        'map_diff': s['map_diff'],
                        'round_diff': s['round_diff'],
                    })
                award_stage_cp(campaign.id, 'stage2_regular', reg_awards)

                playoff_awards = []
                for s in reg_data.get('standings', []):
                    playoff_awards.append({
                        'club_id': s['club_id'],
                        'rank': s['rank'],
                    })
                award_stage_cp(campaign.id, 'stage2_playoffs', playoff_awards)

                champ = reg_data.get('champion')
                runner = reg_data.get('runner_up')
                third = reg_data.get('third_place')
                if champ:
                    c_id = champ.get('id') or champ.get('club_id')
                    if c_id in club_states:
                        club_states[c_id].story_rating = min(99, club_states[c_id].story_rating + 3)
                if runner:
                    r_id = runner.get('id') or runner.get('club_id')
                    if r_id in club_states:
                        club_states[r_id].story_rating = min(99, club_states[r_id].story_rating + 2)
                if third:
                    t_id = third.get('id') or third.get('club_id')
                    if t_id in club_states:
                        club_states[t_id].story_rating = min(99, club_states[t_id].story_rating + 1)

                reg_data['rewards_awarded'] = True
                stage.stage_data = json.dumps(data)
                recalculate_campaign_global_elo(campaign.id, year=stage.year, max_stage_cutoff='stage2', persist=True, commit=False)
                elo_snapshot = get_campaign_global_elo_snapshot(campaign.id, max_stage_cutoff='stage2', year=stage.year)
                reg_data['champions_qualifiers'] = preview_stage2_regional_champions_slots(
                    r_slug, reg_data.get('standings', []), elo_snapshot
                )
                reg_data['cp_leaderboard'] = get_global_elo_leaderboard(campaign.id, region_slug=r_slug, year=stage.year)

    all_done = all(data.get('regional_results', {}).get(r, {}).get('status') == 'completed' for r in all_regions)
    if all_done and auto_confirm:
        for r in all_regions:
            data.get('regional_results', {}).get(r, {})['is_confirmed'] = True
        stage.status = 'completed'
        stage.completed_at = datetime.now(timezone.utc)
        stage.stage_data = json.dumps(data)
        record_stage_placements(campaign.id, 'stage2', year=stage.year)
        recalculate_campaign_global_elo(campaign.id, year=stage.year, max_stage_cutoff='stage2', persist=True, commit=False)
        _compute_and_apply_champions_allocation(campaign, data)
        stage.stage_data = json.dumps(data)
        _advance_campaign_to_next_stage(campaign, 'stage2', data)
    else:
        recalculate_campaign_global_elo(campaign.id, year=stage.year, persist=True, commit=False)

    stage.stage_data = json.dumps(data)


def resolve_stage2_match_interactive(campaign_id: int, region_slug: str, match_id: str,
                                     winner_id: Optional[int] = None,
                                     maps: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Resolve a single Stage 2 match by manual input or single simulation roll."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'stage2')
    if not stage:
        raise ValueError("Stage 2 not found")

    data = get_stage2_data(campaign_id)
    reg_data = data['regional_results'][region_slug]
    club_states = CampaignClubState.query.filter_by(campaign_id=campaign_id).all()
    rating_lookup = {cs.club_id: cs.roster_base_rating for cs in club_states}
    form_lookup = {cs.club_id: cs.form_modifier for cs in club_states}

    resolved = resolve_stage2_match(
        reg_data, match_id,
        winner_id=winner_id,
        maps=maps,
        rating_lookup=rating_lookup,
        form_lookup=form_lookup,
    )
    _check_and_finalize_stage2(campaign, stage, data)
    db.session.commit()
    return {'match': resolved, 'region_data': reg_data}


def sim_stage2_round_interactive(campaign_id: int, region_slug: str, auto_confirm: bool = True) -> Dict[str, Any]:
    """Simulate active week or active playoff wave for a single region in Stage 2."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'stage2')
    if not stage:
        raise ValueError("Stage 2 not found")

    data = get_stage2_data(campaign_id)
    reg_data = data['regional_results'][region_slug]
    club_states = CampaignClubState.query.filter_by(campaign_id=campaign_id).all()
    rating_lookup = {cs.club_id: cs.roster_base_rating for cs in club_states}
    form_lookup = {cs.club_id: cs.form_modifier for cs in club_states}

    sim_count = sim_stage2_round(reg_data, rating_lookup=rating_lookup, form_lookup=form_lookup)
    _check_and_finalize_stage2(campaign, stage, data, auto_confirm=auto_confirm)
    db.session.commit()
    return {'sim_count': sim_count, 'region_data': reg_data}


def sim_stage2_region_interactive(campaign_id: int, region_slug: str, auto_confirm: bool = True) -> Dict[str, Any]:
    """Simulate all remaining matches for a single region in Stage 2."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'stage2')
    if not stage:
        raise ValueError("Stage 2 not found")

    data = get_stage2_data(campaign_id)
    reg_data = data['regional_results'][region_slug]
    club_states = CampaignClubState.query.filter_by(campaign_id=campaign_id).all()
    rating_lookup = {cs.club_id: cs.roster_base_rating for cs in club_states}
    form_lookup = {cs.club_id: cs.form_modifier for cs in club_states}

    sim_count = sim_stage2_remaining(reg_data, rating_lookup=rating_lookup, form_lookup=form_lookup)
    _check_and_finalize_stage2(campaign, stage, data, auto_confirm=auto_confirm)
    db.session.commit()
    return {'sim_count': sim_count, 'region_data': reg_data}


def sim_stage2_all_interactive(campaign_id: int, auto_confirm: bool = True) -> Dict[str, Any]:
    """Simulate all 4 regions in Stage 2 to completion."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'stage2')
    if not stage:
        raise ValueError("Stage 2 not found")

    data = get_stage2_data(campaign_id)
    club_states = CampaignClubState.query.filter_by(campaign_id=campaign_id).all()
    rating_lookup = {cs.club_id: cs.roster_base_rating for cs in club_states}
    form_lookup = {cs.club_id: cs.form_modifier for cs in club_states}

    total_sim = 0
    for r_slug in ['pacific', 'americas', 'emea', 'china']:
        if r_slug in data.get('regional_results', {}):
            reg_data = data['regional_results'][r_slug]
            total_sim += sim_stage2_remaining(reg_data, rating_lookup=rating_lookup, form_lookup=form_lookup)

    _check_and_finalize_stage2(campaign, stage, data, auto_confirm=auto_confirm)
    db.session.commit()
    return {'total_sim': total_sim, 'stage2_data': data}




# ─────────────────────────────────────────────────────────────────────────────
# VALORANT Champions Paris Stage Execution & Interactive Resolving
# ─────────────────────────────────────────────────────────────────────────────

def get_champion_data(campaign_id: int, year: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """Retrieve full 32-team Champions data (3 Swiss stages, Playoffs, standings) for a campaign."""
    campaign = get_campaign(campaign_id)
    target_year = year or (campaign.current_year if campaign else None)
    is_current = campaign and target_year == campaign.current_year
    stage = get_stage_record(campaign_id, 'champion', year=target_year)
    if (not stage or not stage.stage_data) and is_current:
        if _is_prereq_stage_ready(campaign_id, target_year, 'stage2'):
            _prepare_champion_stage(campaign)
            db.session.commit()
            stage = get_stage_record(campaign_id, 'champion', year=target_year)
    if not stage or not stage.stage_data:
        return None
    data = json.loads(stage.stage_data)
    roster = data.get('roster', [])
    if is_current and len(roster) != 32 and _is_prereq_stage_ready(campaign_id, target_year, 'stage2'):
        _prepare_champion_stage(campaign)
        db.session.commit()
        stage = get_stage_record(campaign_id, 'champion', year=target_year)
        data = json.loads(stage.stage_data) if stage and stage.stage_data else data
        roster = data.get('roster', [])
    dirty = False

    if 'host_city' not in data or not data['host_city']:
        hosts = get_season_hosts(campaign_id, stage.year)
        data['host_city'] = hosts.get('champion')
        if data['host_city']:
            stage.stage_name = f"VALORANT Champions {data['host_city']['city_name']} {stage.year}"
        dirty = True

    existing_res = data.get('result')
    if (
        roster
        and len(roster) == 32
        and (
            not existing_res
            or not existing_res.get('swiss_stages')
            or (
                stage.status != 'completed'
                and not existing_res.get('is_confirmed')
                and not existing_res.get('rewards_awarded')
                and not _champion_result_matches_roster(existing_res, roster)
            )
        )
    ):
        _clear_stage_match_records(campaign_id, stage.year, 'champion')
        alloc = data.get('allocation') or {}
        st_name = stage.stage_name or f"VALORANT Champions {stage.year}"
        s1 = (alloc.get('stage1_regional', []) + alloc.get('stage1_at_large', [])) or alloc.get('stage1_teams') or None
        s2 = alloc.get('stage2_direct') or None
        s3 = alloc.get('stage3_direct') or None
        data['result'] = init_champion_state(
            roster,
            stage1_teams=s1,
            stage2_direct=s2,
            stage3_direct=s3,
            tournament_name=st_name,
        )
        dirty = True

    _hydrate_v2_result_logos(data.get('result'), roster=roster)
    if dirty:
        stage.stage_data = json.dumps(data)
        db.session.commit()

    campaign = get_campaign(campaign_id)
    if campaign:
        heal_stage_tournament_state(campaign, stage, 'champion', data)

    return data


def _apply_champion_rewards(res: Dict[str, Any], club_states: Dict[int, CampaignClubState]) -> None:
    """Award story ratings & stage ranks for VALORANT Champions (+10 / +6 / +4 / +2)."""
    def _award(team_obj, pts, rk):
        if not team_obj:
            return
        cid = team_obj.get('id') or team_obj.get('club_id') if isinstance(team_obj, dict) else team_obj
        if cid in club_states:
            club_states[cid].story_rating = min(99, club_states[cid].story_rating + pts)
            club_states[cid].set_stage_rank('champion', rk)

    _award(res.get('champion'), 10, 1)
    _award(res.get('runner_up'), 6, 2)
    third = res.get('third_place')
    fourth = res.get('fourth_place')
    if third or fourth:
        _award(third, 4, 3)
        _award(fourth, 2, 4)
    else:
        sf_teams = res.get('semifinalists') or []
        seen_sf = set()
        for idx, t in enumerate(sf_teams, start=3):
            cid = t.get('id') or t.get('club_id') if isinstance(t, dict) else t
            if cid and cid not in seen_sf:
                seen_sf.add(cid)
                _award(t, 4 if idx == 3 else 2, idx)


def _check_and_finalize_champion(campaign: Campaign, stage: CampaignStage, data: Dict[str, Any], auto_confirm: bool = True):
    """Award story ratings, record 32-team placements, and advance to Hall of Fame when Champions completes."""
    res = data.get('result')
    if res and (res.get('status') == 'completed' or res.get('matches_completed')):
        res['matches_completed'] = True
        if auto_confirm:
            res['is_confirmed'] = True

        if res.get('is_confirmed') and not res.get('rewards_awarded'):
            club_states = {cs.club_id: cs for cs in CampaignClubState.query.filter_by(campaign_id=campaign.id).all()}
            _apply_champion_rewards(res, club_states)
            res['rewards_awarded'] = True

        if auto_confirm:
            stage.status = 'completed'
            stage.completed_at = datetime.now(timezone.utc)
            stage.stage_data = json.dumps(data)
            record_stage_placements(campaign.id, 'champion', year=stage.year)
            recalculate_campaign_global_elo(campaign.id, year=stage.year, max_stage_cutoff='champion', persist=True, commit=False)
            _advance_campaign_to_next_stage(campaign, 'champion', data)

    stage.stage_data = json.dumps(data)
    if not (res and auto_confirm and (res.get('status') == 'completed' or res.get('matches_completed'))):
        recalculate_campaign_global_elo(campaign.id, year=stage.year, persist=True, commit=False)


def resolve_champion_match_interactive(campaign_id: int, match_id: str,
                                       winner_id: Optional[int] = None,
                                       maps: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Resolve a single Champions Paris match by manual input or single simulation roll."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'champion')
    if not stage:
        raise ValueError("Champions stage not found")

    data = get_champion_data(campaign_id)
    champ_data = data['result']
    _sync_intl_stage_ratings(campaign_id, champ_data)

    resolved = resolve_champion_match(champ_data, match_id, winner_id=winner_id, maps=maps)
    _check_and_finalize_champion(campaign, stage, data)
    db.session.commit()
    return {'match': resolved, 'champ_data': champ_data}


def sim_champion_round_interactive(campaign_id: int, auto_confirm: bool = True) -> Dict[str, Any]:
    """Simulate active playable wave of matches in Champions Paris."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'champion')
    if not stage:
        raise ValueError("Champions stage not found")

    data = get_champion_data(campaign_id)
    champ_data = data['result']
    _sync_intl_stage_ratings(campaign_id, champ_data)

    sim_count = sim_champion_round(champ_data)
    _check_and_finalize_champion(campaign, stage, data, auto_confirm=auto_confirm)
    db.session.commit()
    return {'sim_count': sim_count, 'champ_data': champ_data}


def sim_champion_tournament_interactive(campaign_id: int, auto_confirm: bool = True) -> Dict[str, Any]:
    """Simulate all remaining matches until Champions Paris completes."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, 'champion')
    if not stage:
        raise ValueError("Champions stage not found")

    data = get_champion_data(campaign_id)
    champ_data = data['result']
    _sync_intl_stage_ratings(campaign_id, champ_data)
    sim_champion_remaining(champ_data)

    _check_and_finalize_champion(campaign, stage, data, auto_confirm=auto_confirm)
    db.session.commit()
    return {'champ_data': champ_data}


def run_champion_stage(campaign_id: int) -> Dict[str, Any]:
    """Execute VALORANT Champions 32-team tournament to completion."""
    sim_champion_tournament_interactive(campaign_id)
    stage = get_stage_record(campaign_id, 'champion')
    return json.loads(stage.stage_data) if stage and stage.stage_data else {}


# ─────────────────────────────────────────────────────────────────────────────
# Year-End Hall of Fame & Season Summary
# ─────────────────────────────────────────────────────────────────────────────

def _strip_summary_for_storage(summary_data: Dict[str, Any]) -> Dict[str, Any]:
    """Tạo bản sao gọn nhẹ để lưu trữ lâu dài, loại bỏ hoàn toàn past_records đệ quy
    và các bảng tính lại động (all_time_trophies, global_power_rankings, stage_placements, available_years)
    nhằm triệt tiêu hoàn toàn hiện tượng phình dữ liệu O(2^N) qua nhiều năm.
    """
    if not isinstance(summary_data, dict):
        return {}
    redundant_keys = {
        'past_records',
        'all_time_trophies',
        'global_power_rankings',
        'global_elo_standings',
        'stage_placements',
        'available_years',
    }
    return {k: v for k, v in summary_data.items() if k not in redundant_keys}


def _build_compact_past_record(raw_dict: Dict[str, Any]) -> Dict[str, Any]:
    """Chuẩn hóa 1 bản ghi năm cũ trong past_records thành dạng phẳng (không lồng past_records con)."""
    if not isinstance(raw_dict, dict):
        return {}
    return {
        'year': raw_dict.get('year'),
        'titles': raw_dict.get('titles', {}),
        'world_champion': raw_dict.get('world_champion'),
        'club_of_the_year': raw_dict.get('club_of_the_year'),
        'best_region': raw_dict.get('best_region'),
        'most_improved': raw_dict.get('most_improved'),
        'season_hosts': raw_dict.get('season_hosts', {}),
    }


def _prepare_season_summary_stage(campaign: Campaign):
    """Assemble final year-end summary stage for the campaign."""
    summary_stage = CampaignStage.query.filter_by(
        campaign_id=campaign.id, year=campaign.current_year, stage_key='season_summary'
    ).first()
    summary_data = get_season_summary_data(campaign.id, include_past_records=False)
    storable_json = json.dumps(_strip_summary_for_storage(summary_data))

    if not summary_stage:
        summary_stage = CampaignStage(
            campaign_id=campaign.id,
            year=campaign.current_year,
            stage_key='season_summary',
            stage_name=f'Year-End Hall of Fame {campaign.current_year}',
            status='in_progress',
            stage_data=storable_json,
        )
        db.session.add(summary_stage)
    else:
        summary_stage.stage_data = storable_json


def _extract_kickoff_titles(campaign_id: int, year: int) -> Dict[str, Any]:
    """Retrieve champions for all 4 Kickoff regions, with fail-safe fallback to placements."""
    all_regions = ['pacific', 'americas', 'emea', 'china']
    k_titles = {}

    k_stage = get_stage_record(campaign_id, 'kickoff', year=year)
    if not k_stage:
        k_stage = CampaignStage.query.filter_by(
            campaign_id=campaign_id, stage_key='kickoff'
        ).order_by(CampaignStage.year.desc()).first()

    if k_stage and k_stage.stage_data:
        try:
            k_data = json.loads(k_stage.stage_data)
            k_reg = k_data.get('regional_results', {})
            for r in all_regions:
                reg_d = k_reg.get(r, {})
                champ = reg_d.get('champion')
                if not champ and reg_d.get('standings'):
                    champ = reg_d['standings'][0].get('team')
                if not champ and (reg_d.get('master_qualifiers') or reg_d.get('major_qualifiers')):
                    champ = (reg_d.get('master_qualifiers') or reg_d.get('major_qualifiers'))[0]
                if champ:
                    if isinstance(champ, dict):
                        c_dict = dict(champ)
                        if 'id' not in c_dict and 'club_id' in c_dict:
                            c_dict['id'] = c_dict['club_id']
                        k_titles[r] = c_dict
                    elif isinstance(champ, int):
                        c = Club.query.get(champ)
                        if c:
                            k_titles[r] = c.to_dict()
        except Exception:
            pass

    for r in all_regions:
        if r not in k_titles:
            p = CampaignStagePlacement.query.filter_by(
                campaign_id=campaign_id, year=year, stage_key='kickoff', region_slug=r, rank=1
            ).first()
            if not p:
                p = CampaignStagePlacement.query.filter_by(
                    campaign_id=campaign_id, stage_key='kickoff', region_slug=r, rank=1
                ).order_by(CampaignStagePlacement.year.desc()).first()
            if p and p.club:
                k_titles[r] = p.club.to_dict()

    missing = [r for r in all_regions if r not in k_titles]
    if missing and k_stage and k_stage.stage_data:
        record_stage_placements(campaign_id, 'kickoff', year=k_stage.year)
        for r in missing:
            p = CampaignStagePlacement.query.filter_by(
                campaign_id=campaign_id, year=k_stage.year, stage_key='kickoff', region_slug=r, rank=1
            ).first()
            if not p:
                p = CampaignStagePlacement.query.filter_by(
                    campaign_id=campaign_id, stage_key='kickoff', region_slug=r, rank=1
                ).order_by(CampaignStagePlacement.year.desc()).first()
            if p and p.club:
                k_titles[r] = p.club.to_dict()

    return k_titles


def get_season_summary_data(
    campaign_id: int,
    year: Optional[int] = None,
    include_past_records: bool = True,
) -> Dict[str, Any]:
    """Gather all title winners, season awards, leaderboards, placements, and Hall of Fame records for any year."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        return {}

    backfill_stage_placements_if_needed(campaign_id)

    # Determine available years across the campaign
    query_years = db.session.query(CampaignStage.year).filter_by(
        campaign_id=campaign_id
    ).distinct().order_by(CampaignStage.year.asc()).all()
    available_years = sorted(list(set([y[0] for y in query_years] + [campaign.current_year])))

    target_year = year if (year and year in available_years) else campaign.current_year

    # Check if this is an archived past year
    if target_year < campaign.current_year:
        hof_stage = CampaignStage.query.filter_by(
            campaign_id=campaign_id, year=target_year, stage_key=f'hof_year_{target_year}'
        ).first()
        if hof_stage and hof_stage.stage_data:
            try:
                archived = json.loads(hof_stage.stage_data)
                archived.pop('past_records', None)
                archived['available_years'] = available_years
                archived['year'] = target_year
                archived['all_time_trophies'] = get_all_time_trophy_table(campaign_id, skip_backfill=True)
                yr_elo_snap = archived.get('global_elo_snapshot')
                if not isinstance(yr_elo_snap, list) or not yr_elo_snap:
                    yr_elo_snap = get_global_elo_leaderboard(campaign_id, year=target_year)
                    archived['global_elo_snapshot'] = yr_elo_snap
                archived['global_elo_standings'] = yr_elo_snap
                archived['global_power_rankings'] = yr_elo_snap

                if 'titles' not in archived:
                    archived['titles'] = {}
                arch_ko = archived['titles'].get('kickoff', {})
                missing_ko = [r for r in ['pacific', 'americas', 'emea', 'china'] if r not in arch_ko or not arch_ko[r]]
                if missing_ko:
                    repaired_ko = _extract_kickoff_titles(campaign_id, target_year)
                    if repaired_ko:
                        arch_ko.update(repaired_ko)
                        archived['titles']['kickoff'] = arch_ko

                # Load stage placements for this year
                stage_placements = {}
                for sk in ('kickoff', 'master', 'stage1', 'gauntlet', 'ewc', 'stage2', 'champion'):
                    stage_placements[sk] = get_stage_placements_history(
                        campaign_id, sk, year=target_year, skip_backfill=True
                    )
                archived['stage_placements'] = stage_placements
                if not isinstance(archived.get('player_awards'), dict) or not archived['player_awards'].get('has_data'):
                    from services.player_service import compute_year_end_player_awards
                    archived['player_awards'] = compute_year_end_player_awards(
                        campaign_id, target_year, skip_backfill=True
                    )
                archived['world_tour'] = build_world_tour_history(campaign_id)
                return archived
            except Exception:
                pass

    year = target_year
    titles = {}

    # 1. Kickoff Regional Winners
    titles['kickoff'] = _extract_kickoff_titles(campaign_id, year)

    # 2. VCT Masters (12 teams from Kickoff; fallback 'major' for legacy)
    m_stage = get_stage_record(campaign_id, 'master', year=year) or get_stage_record(campaign_id, 'major', year=year)
    m_champ = None
    m_ru = None
    if m_stage and m_stage.stage_data:
        try:
            m_data = json.loads(m_stage.stage_data)
            m_res = m_data.get('result', {})
            m_champ = m_res.get('champion')
            m_ru = m_res.get('runner_up')
        except Exception:
            pass
    if not m_champ:
        p1 = CampaignStagePlacement.query.filter_by(campaign_id=campaign_id, year=year, stage_key='master', rank=1).first() or CampaignStagePlacement.query.filter_by(campaign_id=campaign_id, year=year, stage_key='major', rank=1).first()
        if p1 and p1.club:
            m_champ = p1.club.to_dict()
    if not m_ru:
        p2 = CampaignStagePlacement.query.filter_by(campaign_id=campaign_id, year=year, stage_key='master', rank=2).first() or CampaignStagePlacement.query.filter_by(campaign_id=campaign_id, year=year, stage_key='major', rank=2).first()
        if p2 and p2.club:
            m_ru = p2.club.to_dict()
    hosts = get_season_hosts(campaign_id, target_year)
    titles['master'] = {'champion': m_champ, 'runner_up': m_ru, 'host_city': (json.loads(m_stage.stage_data).get('host_city') if (m_stage and m_stage.stage_data) else None) or hosts.get('master')}

    # 3. Stage 1 Regional Winners
    s1_stage = get_stage_record(campaign_id, 'stage1', year=year)
    s1_titles = {}
    if s1_stage and s1_stage.stage_data:
        try:
            s1_data = json.loads(s1_stage.stage_data)
            s1_reg = s1_data.get('regional_results', {})
            for r in ['pacific', 'americas', 'emea', 'china']:
                reg_d = s1_reg.get(r, {})
                champ = reg_d.get('champion')
                if not champ and reg_d.get('standings'):
                    champ = reg_d['standings'][0].get('team')
                if champ:
                    s1_titles[r] = champ
        except Exception:
            pass
    for r in ['pacific', 'americas', 'emea', 'china']:
        if r not in s1_titles:
            p = CampaignStagePlacement.query.filter_by(
                campaign_id=campaign_id, year=year, stage_key='stage1', region_slug=r, rank=1
            ).first()
            if p and p.club:
                s1_titles[r] = p.club.to_dict()
    titles['stage1'] = s1_titles

    # 4. VCT Gauntlet (16 teams from Stage 1 Top 4)
    gt_stage = get_stage_record(campaign_id, 'gauntlet', year=year)
    gt_champ = None
    gt_ru = None
    if gt_stage and gt_stage.stage_data:
        try:
            gt_data = json.loads(gt_stage.stage_data)
            gt_res = gt_data.get('result', {})
            gt_champ = gt_res.get('champion')
            gt_ru = gt_res.get('runner_up')
        except Exception:
            pass
    if not gt_champ:
        p1 = CampaignStagePlacement.query.filter_by(campaign_id=campaign_id, year=year, stage_key='gauntlet', rank=1).first()
        if p1 and p1.club:
            gt_champ = p1.club.to_dict()
    if not gt_ru:
        p2 = CampaignStagePlacement.query.filter_by(campaign_id=campaign_id, year=year, stage_key='gauntlet', rank=2).first()
        if p2 and p2.club:
            gt_ru = p2.club.to_dict()
    titles['gauntlet'] = {'champion': gt_champ, 'runner_up': gt_ru, 'host_city': (json.loads(gt_stage.stage_data).get('host_city') if (gt_stage and gt_stage.stage_data) else None) or hosts.get('gauntlet')}

    # 5. Esports World Cup (EWC)
    ewc_stage = get_stage_record(campaign_id, 'ewc', year=year)
    ewc_champ = None
    ewc_ru = None
    ewc_3rd = None
    ewc_4th = None
    if ewc_stage and ewc_stage.stage_data:
        try:
            ewc_data = json.loads(ewc_stage.stage_data)
            ewc_res = ewc_data.get('result', {})
            ewc_champ = ewc_res.get('champion')
            ewc_ru = ewc_res.get('runner_up')
            ewc_3rd = ewc_res.get('third_place')
            ewc_4th = ewc_res.get('fourth_place')
        except Exception:
            pass
    if not ewc_champ:
        p1 = CampaignStagePlacement.query.filter_by(campaign_id=campaign_id, year=year, stage_key='ewc', rank=1).first()
        if p1 and p1.club:
            ewc_champ = p1.club.to_dict()
    if not ewc_ru:
        p2 = CampaignStagePlacement.query.filter_by(campaign_id=campaign_id, year=year, stage_key='ewc', rank=2).first()
        if p2 and p2.club:
            ewc_ru = p2.club.to_dict()
    titles['ewc'] = {
        'champion': ewc_champ,
        'runner_up': ewc_ru,
        'third_place': ewc_3rd,
        'fourth_place': ewc_4th,
        'host_city': (json.loads(ewc_stage.stage_data).get('host_city') if (ewc_stage and ewc_stage.stage_data) else None) or hosts.get('ewc'),
    }

    # 6. Stage 2 Regional Winners
    s2_stage = get_stage_record(campaign_id, 'stage2', year=year)
    s2_titles = {}
    if s2_stage and s2_stage.stage_data:
        try:
            s2_data = json.loads(s2_stage.stage_data)
            s2_reg = s2_data.get('regional_results', {})
            for r in ['pacific', 'americas', 'emea', 'china']:
                reg_d = s2_reg.get(r, {})
                champ = reg_d.get('champion')
                if not champ and reg_d.get('standings'):
                    champ = reg_d['standings'][0].get('team')
                if champ:
                    s2_titles[r] = champ
        except Exception:
            pass
    for r in ['pacific', 'americas', 'emea', 'china']:
        if r not in s2_titles:
            p = CampaignStagePlacement.query.filter_by(
                campaign_id=campaign_id, year=year, stage_key='stage2', region_slug=r, rank=1
            ).first()
            if p and p.club:
                s2_titles[r] = p.club.to_dict()
    titles['stage2'] = s2_titles

    # 7. VALORANT Champions Paris
    ch_stage = get_stage_record(campaign_id, 'champion', year=year)
    ch_champ = None
    ch_ru = None
    ch_3rd = None
    ch_4th = None
    if ch_stage and ch_stage.stage_data:
        try:
            ch_data = json.loads(ch_stage.stage_data)
            ch_res = ch_data.get('result', {})
            ch_champ = ch_res.get('champion')
            ch_ru = ch_res.get('runner_up')
            ch_3rd = ch_res.get('third_place')
            ch_4th = ch_res.get('fourth_place')
        except Exception:
            pass
    if not ch_champ:
        p1 = CampaignStagePlacement.query.filter_by(campaign_id=campaign_id, year=year, stage_key='champion', rank=1).first()
        if p1 and p1.club:
            ch_champ = p1.club.to_dict()
    if not ch_ru:
        p2 = CampaignStagePlacement.query.filter_by(campaign_id=campaign_id, year=year, stage_key='champion', rank=2).first()
        if p2 and p2.club:
            ch_ru = p2.club.to_dict()
    titles['champion'] = {
        'champion': ch_champ,
        'runner_up': ch_ru,
        'third_place': ch_3rd,
        'fourth_place': ch_4th,
        'host_city': (json.loads(ch_stage.stage_data).get('host_city') if (ch_stage and ch_stage.stage_data) else None) or hosts.get('champion'),
    }

    # Global Elo Snapshot & Regional Sub-tables for target year
    elo_standings = get_global_elo_leaderboard(campaign_id, year=year)
    leaderboards = {
        r: [t for t in elo_standings if t.get('region_slug') == r]
        for r in ['pacific', 'americas', 'emea', 'china']
    }

    # Accolades
    world_champion = titles.get('champion', {}).get('champion')

    # Club of the Year: #1 End-of-Season VCT Global Elo (Spec tie-broken)
    all_clubs_states = (
        CampaignClubState.query
        .options(joinedload(CampaignClubState.club).joinedload(Club.region))
        .filter_by(campaign_id=campaign_id)
        .all()
    )
    top_elo_item = elo_standings[0] if elo_standings else None

    # Best Region: Region with highest net Global Elo gain above 1,500.0 baseline
    region_elo_deltas: Dict[str, float] = {}
    region_avg_elos: Dict[str, float] = {}
    for r, lb in leaderboards.items():
        if lb:
            deltas = [float(t.get('exact_elo', DEFAULT_BASE_ELO)) - DEFAULT_BASE_ELO for t in lb]
            region_elo_deltas[r] = round(sum(deltas), 1)
            region_avg_elos[r] = round(sum(float(t.get('exact_elo', DEFAULT_BASE_ELO)) for t in lb) / len(lb), 1)
        else:
            region_elo_deltas[r] = 0.0
            region_avg_elos[r] = DEFAULT_BASE_ELO
    best_region_slug = max(region_elo_deltas.keys(), key=lambda r: (region_elo_deltas[r], region_avg_elos[r])) if region_elo_deltas else 'pacific'

    # Most Improved Club: Club with highest story rating
    most_improved_state = max(all_clubs_states, key=lambda cs: cs.story_rating or 0) if all_clubs_states else None

    # Previous Hall of Fame history (flat compact records without recursive past_records)
    past_records = []
    if include_past_records:
        hof_stages = CampaignStage.query.filter(
            CampaignStage.campaign_id == campaign_id,
            CampaignStage.stage_key.like('hof_year_%')
        ).order_by(CampaignStage.year.asc()).all()

        for h in hof_stages:
            try:
                parsed = json.loads(h.stage_data)
                if parsed:
                    past_records.append(_build_compact_past_record(parsed))
            except Exception:
                pass

    # Stage placements for this year
    stage_placements = {}
    for sk in ('kickoff', 'master', 'stage1', 'gauntlet', 'ewc', 'stage2', 'champion'):
        stage_placements[sk] = get_stage_placements_history(campaign_id, sk, year=year, skip_backfill=True)

    from services.player_service import compute_year_end_player_awards
    player_awards = compute_year_end_player_awards(campaign_id, year, skip_backfill=True)

    return {
        'year': year,
        'available_years': available_years,
        'titles': titles,
        'world_champion': world_champion,
        'club_of_the_year': {
            'club': top_elo_item.get('club') if top_elo_item else None,
            'global_elo': top_elo_item.get('global_elo', DEFAULT_BASE_ELO) if top_elo_item else DEFAULT_BASE_ELO,
            'match_elo_delta': top_elo_item.get('match_elo_delta', 0.0) if top_elo_item else 0.0,
            'placement_bonus': top_elo_item.get('placement_bonus', 0.0) if top_elo_item else 0.0,
            'tier': top_elo_item.get('tier') if top_elo_item else get_global_elo_tier(DEFAULT_BASE_ELO),
            'cp': 0,
            'rating': int(top_elo_item.get('story_rating', 80)) if top_elo_item else 80,
        } if top_elo_item else None,
        'best_region': {
            'region_slug': best_region_slug,
            'total_elo_delta': region_elo_deltas.get(best_region_slug, 0.0),
            'avg_elo': region_avg_elos.get(best_region_slug, DEFAULT_BASE_ELO),
            'total_cp': 0,
        },
        'most_improved': {
            'club': most_improved_state.club.to_dict() if most_improved_state and most_improved_state.club else None,
            'rating': most_improved_state.story_rating if most_improved_state else 80,
        } if most_improved_state else None,
        'player_awards': player_awards,
        'leaderboards': leaderboards,
        'global_elo_snapshot': elo_standings,
        'global_elo_standings': elo_standings,
        'global_power_rankings': elo_standings,
        'past_records': past_records,
        'all_time_trophies': get_all_time_trophy_table(campaign_id, skip_backfill=True),
        'stage_placements': stage_placements,
        'season_hosts': hosts,
        'world_tour': build_world_tour_history(campaign_id),
    }


# ─────────────────────────────────────────────────────────────────────────────
# Multi-Year Campaign Rollover (Advance to Next Season)
# ─────────────────────────────────────────────────────────────────────────────

def advance_campaign_to_next_year(
    campaign_id: int,
    personnel_decisions: Optional[Dict[str, Any]] = None,
    storylines_payload: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Advance campaign to Year N+1:
    - Archive current season summary into Hall of Fame
    - Settle Year N Club Finances (Prizes, Media/Marketing, Owner Backing, Payroll -> Cash Reserve & Dynamic Cap)
    - Increment current_year and reset current_stage to 'open_qualifier'
    - Apply Season N+1 Director Room Storylines (so financial/cap shifts apply BEFORE AI transfers!)
    - Apply Pre-season Player Lifecycle decisions (retirements, comebacks, role/Flex evolutions, rookies, AI transfers)
    - Initialize next year's Open Qualifier
    """
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    old_year = campaign.current_year
    backfill_stage_placements_if_needed(campaign.id)
    recalculate_campaign_global_elo(campaign.id, year=old_year, max_stage_cutoff='champion', persist=True, commit=False)
    summary_data = get_season_summary_data(campaign_id, year=old_year, include_past_records=False)
    from services.player_service import record_year_end_player_award_events
    record_year_end_player_award_events(campaign.id, old_year, summary_data.get('player_awards', {}))
    storable_summary_json = json.dumps(_strip_summary_for_storage(summary_data))

    # 1. Archive to permanent Hall of Fame stage record
    hof_stage = CampaignStage.query.filter_by(
        campaign_id=campaign.id, year=old_year, stage_key=f'hof_year_{old_year}'
    ).first()
    if not hof_stage:
        hof_stage = CampaignStage(
            campaign_id=campaign.id,
            year=old_year,
            stage_key=f'hof_year_{old_year}',
            stage_name=f'Hall of Fame {old_year}',
            status='completed',
            stage_data=storable_summary_json,
            completed_at=datetime.now(timezone.utc),
        )
        db.session.add(hof_stage)

    # 1b. Archive to CampaignSeason history table
    season_rec = CampaignSeason.query.filter_by(campaign_id=campaign.id, year=old_year).first()
    if not season_rec:
        titles = summary_data.get('titles', {})
        master_champ = titles.get('master', {}).get('champion') or titles.get('major', {}).get('champion')
        gauntlet_champ = titles.get('gauntlet', {}).get('champion')
        ewc_champ = titles.get('ewc', {}).get('champion')
        champ_champ = titles.get('champion', {}).get('champion')

        def _extract_cid(team_dict):
            if not team_dict:
                return None
            return team_dict.get('id') or team_dict.get('club_id')

        mvp_state = summary_data.get('accolades', {}).get('club_of_the_year')
        mvp_cid = mvp_state.get('club_id') if mvp_state else None

        season_rec = CampaignSeason(
            campaign_id=campaign.id,
            year=old_year,
            major_winner_id=_extract_cid(master_champ),
            master_winner_id=_extract_cid(gauntlet_champ),
            ewc_winner_id=_extract_cid(ewc_champ),
            champion_winner_id=_extract_cid(champ_champ),
            mvp_club_id=mvp_cid,
            recap_data=storable_summary_json,
            completed_at=datetime.now(timezone.utc),
        )
        db.session.add(season_rec)

    # 2. Advance year and stage
    campaign.current_year = old_year + 1
    campaign.current_stage = 'open_qualifier'
    if campaign.name:
        import re
        campaign.name = re.sub(r'\b20\d\d\b', str(campaign.current_year), campaign.name)

    # 3. Annual Financial Settlement (Season old_year) + Seasonal Elo Reset (Spec §1.3 / §2.3)
    from models import CampaignPlayer, CampaignMatchRecord
    from engine.finance import settle_season_finances, get_club_financial_profile
    from engine.partnership import get_club_country_info
    from engine.player_engine import calculate_roster_payroll, clamp_bonus

    club_states = (
        CampaignClubState.query
        .options(joinedload(CampaignClubState.club).joinedload(Club.region))
        .filter_by(campaign_id=campaign.id)
        .all()
    )
    campaign.league_ratings = json.dumps({"pacific": 1500.0, "americas": 1500.0, "emea": 1500.0, "china": 1500.0})

    # Thu thập dữ liệu tài chính thực tế năm vừa qua cho tất cả 96 CLB
    old_placements = CampaignStagePlacement.query.filter_by(campaign_id=campaign.id, year=old_year).all()
    perf_by_club: Dict[int, Dict[str, Any]] = {}
    intl_set = {'major', 'master', 'gauntlet', 'ewc', 'champion'}
    main_set = {'kickoff', 'stage1', 'stage2'} | intl_set
    for pl in old_placements:
        b = perf_by_club.setdefault(pl.club_id, {
            'prize_usd': 0,
            'main_played': False,
            'intl_cnt': 0,
            'best_intl': None,
            'best_reg': None,
        })
        b['prize_usd'] += int(pl.prize_money or get_stage_prize_money(pl.stage_key, pl.rank))
        if pl.stage_key in main_set:
            b['main_played'] = True
        if pl.stage_key in intl_set:
            b['intl_cnt'] += 1
            if b['best_intl'] is None or pl.rank < b['best_intl']:
                b['best_intl'] = pl.rank
        elif pl.stage_key in ('kickoff', 'stage1', 'stage2'):
            if b['best_reg'] is None or pl.rank < b['best_reg']:
                b['best_reg'] = pl.rank

    mvp_by_club: Dict[int, int] = {}
    for mr in CampaignMatchRecord.query.filter_by(campaign_id=campaign.id, year=old_year).all():
        if mr.winner_id and mr.mvp_player_id is not None:
            mvp_by_club[mr.winner_id] = mvp_by_club.get(mr.winner_id, 0) + 1

    players_by_club: Dict[int, Dict[str, List[Dict[str, Any]]]] = {}
    for pl in CampaignPlayer.query.filter_by(campaign_id=campaign.id, status='active').all():
        if pl.club_id:
            slot = 'bench' if pl.roster_slot == 'bench' else 'starter'
            players_by_club.setdefault(pl.club_id, {'starter': [], 'bench': []})[slot].append(pl.to_dict())

    for cs in club_states:
        club_obj = cs.club
        reg_slug = (club_obj.region.slug if club_obj and club_obj.region else 'pacific')
        scode = club_obj.short_code if club_obj else 'PRX'
        c_info = get_club_country_info(scode, reg_slug)
        if cs.owner_tier is None or not cs.owner_archetype:
            init_fp = get_club_financial_profile(scode, reg_slug, bool(cs.is_partner))
            if cs.owner_tier is None:
                cs.owner_tier = init_fp['owner_tier']
            if not cs.owner_archetype:
                cs.owner_archetype = init_fp['owner_archetype']
            if cs.media_rating is None:
                cs.media_rating = init_fp['media_rating']
            if cs.cash_reserve is None:
                cs.cash_reserve = init_fp['cash_reserve']

        ro = players_by_club.get(cs.club_id, {'starter': [], 'bench': []})
        payroll_k = calculate_roster_payroll(ro['starter'], ro['bench'])
        stars_cnt = sum(1 for sp in ro['starter'] if clamp_bonus(sp.get('bonus_rating', 0)) >= 3)
        pf = perf_by_club.get(cs.club_id, {})

        settled = settle_season_finances(
            owner_tier=int(cs.owner_tier or 2),
            is_partner=bool(cs.is_partner),
            media_rating=int(cs.media_rating if cs.media_rating is not None else 65),
            cash_reserve=int(cs.cash_reserve if cs.cash_reserve is not None else 900),
            consecutive_deficit_years=int(cs.consecutive_deficit_years or 0),
            payroll_k=payroll_k,
            prize_money_usd=int(pf.get('prize_usd', 0)),
            main_stage_played=bool(pf.get('main_played', False)),
            intl_appearances=int(pf.get('intl_cnt', 0)),
            best_intl_rank=pf.get('best_intl'),
            best_regional_rank=pf.get('best_reg'),
            stars_count=stars_cnt,
            mvp_count=mvp_by_club.get(cs.club_id, 0),
            market_norm=float(c_info.get('market_norm', 1.0)),
        )
        cs.cash_reserve = settled['new_reserve_k']
        cs.media_rating = settled['new_media_rating']
        cs.last_revenue_k = settled['total_revenue_k']
        cs.last_expense_k = settled['total_expense_k']
        cs.last_net_k = settled['net_k']
        cs.consecutive_deficit_years = settled['consecutive_deficit_years']
        cs.salary_cap = settled['new_salary_cap']

        # Story Rating (in-match team prestige/strength) decays gently while Elo resets strictly to 1,500.0
        curr_r = cs.story_rating or 80
        cs.story_rating = max(60, min(99, int(round(curr_r * 0.85 + 80 * 0.15))))
        cs.form_modifier = 0
        cs.championship_points = 0
        cs.regular_season_wins = 0
        cs.map_differential = 0
        cs.round_differential = 0
        cs.stage_ranks = '{}'

        cs.team_elo = DEFAULT_BASE_ELO
        cs.win_streak = 0
        cs.previous_rank = None
        cs.power_score = DEFAULT_BASE_ELO
        cs.power_rating = elo_to_season_rating_display(DEFAULT_BASE_ELO)

    db.session.flush()

    # 3a. Áp dụng Kịch bản Đạo Diễn Mùa Giải Mới TRƯỚC kỳ Chuyển nhượng (để thay đổi Quỹ lương & Tiền dự trữ có tác dụng ngay)
    if isinstance(storylines_payload, list) and len(storylines_payload) > 0:
        from services.storyline_engine import commit_season_storylines
        commit_season_storylines(campaign.id, storylines_payload, year=campaign.current_year, auto_commit=False)

    # 3b. Run Pre-season Player Lifecycle (Retirements, Comebacks, Role Evolutions, Rookies & AI Free Agency)
    if CampaignPlayer.query.filter_by(campaign_id=campaign.id).count() > 0 or personnel_decisions is not None:
        from services.player_service import commit_preseason_personnel_decisions
        commit_preseason_personnel_decisions(
            campaign.id,
            decisions=personnel_decisions,
            target_year=campaign.current_year,
            run_ai_transfers=True,
        )

    # 4. Initialize new year Open Qualifier
    new_oq_stage = CampaignStage(
        campaign_id=campaign.id,
        year=campaign.current_year,
        stage_key='open_qualifier',
        stage_name=f'Open Qualifier {campaign.current_year}',
        status='in_progress',
        stage_data=json.dumps({'regions': {}}),
    )
    db.session.add(new_oq_stage)
    db.session.flush()

    init_campaign_open_qualifier(campaign.id)

    # 4b. Draw and persist new year's host cities with 3-year global city cooldown
    from engine.host_cities import pick_season_hosts
    saved_hosts_map = {}
    if getattr(campaign, 'season_hosts', None):
        try:
            saved_hosts_map = json.loads(campaign.season_hosts)
        except Exception:
            saved_hosts_map = {}
    new_hosts = pick_season_hosts(campaign.current_year, seed=None, history_hosts=saved_hosts_map)
    saved_hosts_map[str(campaign.current_year)] = new_hosts
    campaign.season_hosts = json.dumps(saved_hosts_map)

    db.session.commit()
    return {
        'success': True,
        'old_year': old_year,
        'new_year': campaign.current_year,
        'new_stage': campaign.current_stage,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Tournament Historical Placements & Riot Global Power Rankings (GPR x AWS)
# ─────────────────────────────────────────────────────────────────────────────

def _get_rank_display(rank: int, stage_key: Optional[str] = None) -> str:
    """Format human-readable rank display string."""
    if rank == 1:
        return '1st (Vô địch)'
    elif rank == 2:
        return '2nd (Á quân)'
    elif rank == 3:
        return '3rd (Hạng 3)'
    elif rank == 4:
        return '4th (Hạng 4)'
    elif 5 <= rank <= 8 and stage_key in ('ewc', 'champion'):
        return '5th - 8th'
    elif rank in (5, 6):
        return '5th - 6th'
    elif rank in (7, 8):
        return '7th - 8th'
    elif 9 <= rank <= 16 and stage_key in ('ewc', 'champion'):
        return '9th - 16th'
    elif 9 <= rank <= 12:
        return '9th - 12th'
    elif 13 <= rank <= 16:
        return '13th - 16th'
    elif 17 <= rank <= 24:
        return '17th - 24th'
    elif 25 <= rank <= 32:
        return '25th - 32nd'
    return f'#{rank}'


def _extract_match_round_diff(m: Dict[str, Any], winner_id: int, ta_id: int) -> Tuple[int, int]:
    """Compute series map differential and round differential for Spec §9.2 seasonal tiebreakers."""
    sa = m.get('team_a_score') if m.get('team_a_score') is not None else (m.get('score_a') or 0)
    sb = m.get('team_b_score') if m.get('team_b_score') is not None else (m.get('score_b') or 0)
    try:
        map_diff = abs(int(sa) - int(sb))
    except (TypeError, ValueError):
        map_diff = 1

    round_diff = 0
    raw_maps = m.get('maps') or []
    if isinstance(raw_maps, list) and raw_maps:
        a_r = 0
        b_r = 0
        for mp in raw_maps:
            if not isinstance(mp, dict):
                continue
            ra = mp.get('team_a_score', mp.get('score_a', mp.get('a', 0))) or 0
            rb = mp.get('team_b_score', mp.get('score_b', mp.get('b', 0))) or 0
            try:
                a_r += int(ra)
                b_r += int(rb)
            except (TypeError, ValueError):
                continue
        round_diff = (a_r - b_r) if winner_id == ta_id else (b_r - a_r)
        if round_diff < 0:
            round_diff = abs(round_diff)
    elif m.get('round_diff') is not None:
        try:
            round_diff = abs(int(m['round_diff']))
        except (TypeError, ValueError):
            round_diff = 0
    return max(0, map_diff), max(0, round_diff)


def _collect_season_elo_inputs(
    campaign_id: int,
    target_year: Optional[int] = None,
    max_stage_cutoff: Optional[str] = None,
) -> Dict[str, Any]:
    """Collect active clubs, ordered seasonal series events, and confirmed placement bonuses."""
    db.session.flush()
    campaign = get_campaign(campaign_id)
    if not campaign:
        return {'campaign': None, 'year': target_year or 2027, 'clubs': [], 'club_states': [], 'series_events': [], 'placement_events': [], 'placements_by_stage': {}}

    year = int(target_year or campaign.current_year)
    club_states = (
        CampaignClubState.query
        .options(joinedload(CampaignClubState.club).joinedload(Club.region))
        .filter_by(campaign_id=campaign_id)
        .all()
    )
    clubs_payload: List[Dict[str, Any]] = []
    for cs in club_states:
        c = cs.club
        if not c or not c.is_active:
            continue
        reg_slug = c.region.slug if c.region else ''
        clubs_payload.append({
            'id': c.id,
            'club_id': c.id,
            'name': c.name,
            'short_code': c.short_code,
            'logo_url': c.logo_url,
            'region': reg_slug,
            'region_slug': reg_slug,
            'is_partner': bool(cs.is_partner),
            'story_rating': float(cs.story_rating or 80.0),
            'player_bonus': int(cs.player_bonus or 0),
            'roster_base_rating': float(cs.roster_base_rating),
            'form_modifier': int(cs.form_modifier or 0),
        })

    cutoff_order = STAGE_CHRONOLOGICAL_ORDER.get(max_stage_cutoff, 999) if max_stage_cutoff else 999
    valid_keys = tuple(COMPETITIVE_STAGE_KEYS) + ('major',)
    stages = (
        CampaignStage.query
        .filter(
            CampaignStage.campaign_id == campaign_id,
            CampaignStage.year == year,
            CampaignStage.stage_key.in_(valid_keys),
        )
        .all()
    )
    stages.sort(key=lambda s: (STAGE_CHRONOLOGICAL_ORDER.get(s.stage_key, 99), s.id))
    stages = [s for s in stages if STAGE_CHRONOLOGICAL_ORDER.get(s.stage_key, 99) <= cutoff_order]

    all_placements = CampaignStagePlacement.query.filter_by(campaign_id=campaign_id, year=year).all()
    db_placements_by_stage: Dict[str, List[CampaignStagePlacement]] = {}
    for p in all_placements:
        db_placements_by_stage.setdefault(p.stage_key, []).append(p)

    series_events: List[Dict[str, Any]] = []
    placement_events: List[Dict[str, Any]] = []

    for st in stages:
        if not st.stage_data:
            continue
        try:
            st_data = json.loads(st.stage_data)
        except Exception:
            continue

        extracted = _iter_matches_from_stage_json(st_data)
        for idx, (sec_label, r_slug, m) in enumerate(extracted):
            if not isinstance(m, dict) or m.get('is_void'):
                continue
            status = m.get('status')
            if status not in ('completed', None):
                continue
            ta_id = _extract_match_club_id(m, 'a')
            tb_id = _extract_match_club_id(m, 'b')
            if not ta_id or not tb_id or ta_id == tb_id:
                continue
            w_id = m.get('winner_id') or (m.get('winner', {}).get('id') if isinstance(m.get('winner'), dict) else None)
            if w_id is None and status == 'completed':
                sa = m.get('team_a_score') if m.get('team_a_score') is not None else (m.get('score_a') or 0)
                sb = m.get('team_b_score') if m.get('team_b_score') is not None else (m.get('score_b') or 0)
                if sa != sb:
                    w_id = ta_id if int(sa) > int(sb) else tb_id
            if not w_id:
                continue
            w_id = int(w_id)
            if w_id not in (ta_id, tb_id):
                continue
            l_id = tb_id if w_id == ta_id else ta_id

            raw_mid = m.get('id') if m.get('id') is not None else (m.get('match_id') or m.get('match_code') or f"{sec_label}:{idx}")
            map_diff, round_diff = _extract_match_round_diff(m, w_id, ta_id)
            series_events.append({
                'stage_key': st.stage_key,
                'region_slug': r_slug or '',
                'series_uid': f"{st.id}:{st.stage_key}:{r_slug or 'intl'}:{idx}:{raw_mid}",
                'winner_id': w_id,
                'loser_id': l_id,
                'status': 'completed',
                'map_diff': map_diff,
                'round_diff': round_diff,
            })

        # Placement Bonus events: strictly once per confirmed/completed tournament/region (never qualifiers)
        if st.stage_key in REGIONAL_MAIN_STAGES:
            reg_map = st_data.get('regional_results') or {}
            db_rows_for_stage = db_placements_by_stage.get(st.stage_key, [])
            for r_slug, reg_data in reg_map.items():
                if not isinstance(reg_data, dict):
                    continue
                if not (reg_data.get('is_confirmed') or st.status == 'completed'):
                    continue
                reg_db_rows = [p for p in db_rows_for_stage if p.region_slug == r_slug]
                if reg_db_rows:
                    for p in reg_db_rows:
                        placement_events.append({
                            'stage_key': st.stage_key,
                            'region_slug': r_slug,
                            'club_id': p.club_id,
                            'rank': p.rank,
                        })
                else:
                    for row in reg_data.get('standings', []):
                        cid = row.get('club_id') or (row.get('team', {}).get('id') if isinstance(row.get('team'), dict) else None)
                        rk = row.get('rank')
                        if cid and rk:
                            placement_events.append({
                                'stage_key': st.stage_key,
                                'region_slug': r_slug,
                                'club_id': int(cid),
                                'rank': int(rk),
                            })
        elif st.stage_key in INTL_MAIN_STAGES:
            res = st_data.get('result', st_data)
            if isinstance(res, dict) and (res.get('is_confirmed') or st.status == 'completed'):
                db_rows_for_stage = db_placements_by_stage.get(st.stage_key, [])
                if db_rows_for_stage:
                    for p in db_rows_for_stage:
                        placement_events.append({
                            'stage_key': st.stage_key,
                            'region_slug': '',
                            'club_id': p.club_id,
                            'rank': p.rank,
                        })
                else:
                    for row in (res.get('final_standings') or res.get('standings') or []):
                        cid = row.get('club_id') or (row.get('team', {}).get('id') if isinstance(row.get('team'), dict) else None)
                        rk = row.get('rank')
                        if cid and rk:
                            placement_events.append({
                                'stage_key': st.stage_key,
                                'region_slug': '',
                                'club_id': int(cid),
                                'rank': int(rk),
                            })

    return {
        'campaign': campaign,
        'year': year,
        'clubs': clubs_payload,
        'club_states': club_states,
        'series_events': series_events,
        'placement_events': placement_events,
        'placements_by_stage': db_placements_by_stage,
    }


def _compute_season_global_elo_state(
    campaign_id: int,
    target_year: Optional[int] = None,
    max_stage_cutoff: Optional[str] = None,
) -> Dict[str, Any]:
    """Run seasonal VCT Global Elo replay cleanly without DB mutation."""
    inputs = _collect_season_elo_inputs(
        campaign_id, target_year=target_year, max_stage_cutoff=max_stage_cutoff
    )
    if not inputs['clubs']:
        return {'standings': [], 'by_club_id': {}, 'h2h_matrix': {}, 'stage_end_elos': {}, 'year': inputs['year'], 'campaign': inputs['campaign'], 'club_states': [], 'placements_by_stage': {}}
    replay = replay_season_global_elo(
        inputs['clubs'], inputs['series_events'], inputs['placement_events']
    )
    replay['year'] = inputs['year']
    replay['campaign'] = inputs['campaign']
    replay['club_states'] = inputs['club_states']
    replay['placements_by_stage'] = inputs['placements_by_stage']
    return replay


def _build_elo_snapshot_payload(
    standings: List[Dict[str, Any]],
    snapshot_key: str,
    year: int,
    locked_after_stage: str,
) -> Dict[str, Any]:
    """Serialize compact immutable snapshot payload for Qualification & End-of-Season storage."""
    compact_rows = []
    for item in standings:
        cid = item.get('club_id') or item.get('id')
        compact_rows.append({
            'id': cid,
            'club_id': cid,
            'name': item.get('name', ''),
            'short_code': item.get('short_code', ''),
            'logo_url': item.get('logo_url', ''),
            'region': item.get('region_slug', ''),
            'region_slug': item.get('region_slug', ''),
            'is_partner': bool(item.get('is_partner', False)),
            'global_rank': int(item.get('global_rank') or item.get('rank') or 0),
            'regional_rank': int(item.get('regional_rank') or 0),
            'elo_rank': int(item.get('global_rank') or item.get('rank') or 0),
            'exact_elo': float(item.get('exact_elo', DEFAULT_BASE_ELO)),
            'global_elo': float(item.get('global_elo', DEFAULT_BASE_ELO)),
            'match_elo_delta': float(item.get('match_elo_delta', 0.0)),
            'match_elo_delta_display': round(float(item.get('match_elo_delta', 0.0)), 2),
            'placement_bonus': float(item.get('placement_bonus', 0.0)),
            'placement_bonus_display': round(float(item.get('placement_bonus', 0.0)), 2),
            'season_wins': int(item.get('season_wins', 0)),
            'season_losses': int(item.get('season_losses', 0)),
            'season_map_diff': int(item.get('season_map_diff', 0)),
            'season_round_diff': int(item.get('season_round_diff', 0)),
            'win_streak': int(item.get('win_streak', 0)),
            'season_rating': float(item.get('season_rating', 72.6)),
            'tier': item.get('tier') or get_global_elo_tier(float(item.get('exact_elo', DEFAULT_BASE_ELO))),
            'rank_delta': item.get('rank_delta') or format_global_rank_delta(int(item.get('global_rank') or 1), item.get('previous_rank')),
            'previous_rank': item.get('previous_rank'),
        })
    return {
        'snapshot_key': snapshot_key,
        'year': int(year),
        'locked_after_stage': locked_after_stage,
        'locked_at': datetime.now(timezone.utc).isoformat(),
        'standings': compact_rows,
    }


def _attach_qualification_badges(
    campaign_id: int,
    standings: List[Dict[str, Any]],
    year: int,
) -> List[Dict[str, Any]]:
    """Annotate Global Elo standings with real-time/locked EWC and Champions slot statuses."""
    if not standings:
        return standings

    ewc_st = get_stage_record(campaign_id, 'ewc', year=year)
    champ_st = get_stage_record(campaign_id, 'champion', year=year)
    s2_st = get_stage_record(campaign_id, 'stage2', year=year)
    s1_st = get_stage_record(campaign_id, 'stage1', year=year)

    ewc_data = json.loads(ewc_st.stage_data) if (ewc_st and ewc_st.stage_data) else {}
    champ_data = json.loads(champ_st.stage_data) if (champ_st and champ_st.stage_data) else {}
    s2_data = json.loads(s2_st.stage_data) if (s2_st and s2_st.stage_data) else {}

    champ_alloc = (champ_data.get('allocation') if len(champ_data.get('roster', [])) == 32 else None) or s2_data.get('champions_allocation')
    ewc_alloc = ewc_data.get('allocation') if len(ewc_data.get('roster', [])) == 24 else None

    if champ_alloc and (champ_alloc.get('stage3_direct') or champ_alloc.get('stage1_at_large')):
        slot_by_cid: Dict[Any, Tuple[str, str]] = {}
        for t in champ_alloc.get('stage3_direct', []):
            slot_by_cid[t.get('id') or t.get('club_id')] = ('👑 Champions Stage 3 (Direct)', 'champ-s3')
        for t in champ_alloc.get('stage2_direct', []):
            cid = t.get('id') or t.get('club_id')
            slot_by_cid.setdefault(cid, ('⚡ Champions Stage 2 (Direct)', 'champ-s2'))
        for t in champ_alloc.get('stage1_regional', []):
            cid = t.get('id') or t.get('club_id')
            slot_by_cid.setdefault(cid, ('🎯 Champions Stage 1 (KV Elo)', 'champ-s1-reg'))
        for t in champ_alloc.get('stage1_at_large', []):
            cid = t.get('id') or t.get('club_id')
            slot_by_cid.setdefault(cid, ('🌍 Champions Stage 1 (Global Elo)', 'champ-s1-elo'))

        for item in standings:
            cid = item.get('club_id') or item.get('id')
            lbl, cls = slot_by_cid.get(cid, ('Ngoài Top 32 Champions', 'none'))
            item['qualification_status'] = lbl
            item['qualification_badge_class'] = cls
        return standings

    # Post-EWC / Stage 2 live projection for Champions
    camp = get_campaign(campaign_id)
    in_champions_window = bool(
        (ewc_st and ewc_st.status == 'completed')
        or (camp and camp.current_stage in ('oq_stage2', 'stage2', 'champion', 'season_summary') and year == camp.current_year)
    )
    if in_champions_window:
        reg_s3_taken = set()
        for r_slug in ('pacific', 'americas', 'emea', 'china'):
            top2 = [x for x in standings if x.get('region_slug') == r_slug][:2]
            for x in top2:
                reg_s3_taken.add(x.get('club_id') or x.get('id'))
        s2_proj = set()
        s2_regs = s2_data.get('regional_results', {})
        for r_slug in ('pacific', 'americas', 'emea', 'china'):
            cnt = 0
            for row in (s2_regs.get(r_slug, {}).get('standings') or []):
                cid = row.get('club_id') or (row.get('team', {}).get('id') if isinstance(row.get('team'), dict) else None)
                if cid and cid not in reg_s3_taken:
                    s2_proj.add(cid)
                    cnt += 1
                    if cnt == 2:
                        break
        s1_reg_proj = set()
        for r_slug in ('pacific', 'americas', 'emea', 'china'):
            for x in standings:
                if x.get('region_slug') == r_slug:
                    cid = x.get('club_id') or x.get('id')
                    if cid not in reg_s3_taken and cid not in s2_proj:
                        s1_reg_proj.add(cid)
                        break
        taken_20 = reg_s3_taken | s2_proj | s1_reg_proj
        at_large_proj = set()
        for x in standings:
            cid = x.get('club_id') or x.get('id')
            if cid not in taken_20:
                at_large_proj.add(cid)
                if len(at_large_proj) == 12:
                    break
        for item in standings:
            cid = item.get('club_id') or item.get('id')
            if cid in reg_s3_taken:
                item['qualification_status'] = '✦ Vùng Champions Stage 3 (Top 2 KV Elo)'
                item['qualification_badge_class'] = 'champ-s3'
            elif cid in s2_proj:
                item['qualification_status'] = '⚡ Vùng Champions Stage 2'
                item['qualification_badge_class'] = 'champ-s2'
            elif cid in s1_reg_proj:
                item['qualification_status'] = '◈ Vùng Champions Stage 1 (KV Elo)'
                item['qualification_badge_class'] = 'champ-s1-reg'
            elif cid in at_large_proj:
                item['qualification_status'] = '🌍 Đang trong Top 12 Global Elo Champions'
                item['qualification_badge_class'] = 'champ-s1-elo'
            else:
                item['qualification_status'] = 'Đang cạnh tranh'
                item['qualification_badge_class'] = 'none'
        return standings

    if ewc_alloc and len(ewc_alloc.get('at_large_teams', [])) == 8:
        slot_by_cid = {}
        for t in ewc_alloc.get('direct_main_swiss', []):
            slot_by_cid[t.get('id') or t.get('club_id')] = ('🏆 EWC Main Swiss (Stage 1 Top 2)', 'ewc-main')
        for t in ewc_alloc.get('regional_qualifiers', []):
            cid = t.get('id') or t.get('club_id')
            slot_by_cid.setdefault(cid, ('⚔️ EWC Swiss Qualifier (KV)', 'ewc-qual'))
        for t in ewc_alloc.get('at_large_teams', []):
            cid = t.get('id') or t.get('club_id')
            slot_by_cid.setdefault(cid, ('🌍 EWC Swiss Qualifier (Global Elo)', 'ewc-elo'))
        for item in standings:
            cid = item.get('club_id') or item.get('id')
            lbl, cls = slot_by_cid.get(cid, ('Đang cạnh tranh Stage 2 / Champions', 'none'))
            item['qualification_status'] = lbl
            item['qualification_badge_class'] = cls
        return standings

    # Early/Mid season: live projection toward EWC (24 teams)
    ewc_direct = set()
    ewc_qual = set()
    for t in (ewc_data.get('allocation') or {}).get('direct_main_swiss', []):
        ewc_direct.add(t.get('id') or t.get('club_id'))
    for t in (ewc_data.get('allocation') or {}).get('regional_qualifiers', []):
        ewc_qual.add(t.get('id') or t.get('club_id'))
    if not ewc_direct and s1_st and s1_st.stage_data:
        try:
            s1_d = json.loads(s1_st.stage_data).get('regional_results', {})
            for r_slug in ('pacific', 'americas', 'emea', 'china'):
                for k in ('champion', 'runner_up'):
                    t = s1_d.get(r_slug, {}).get(k)
                    if t:
                        ewc_direct.add(t.get('id') or t.get('club_id'))
        except Exception:
            pass

    taken_prelim = ewc_direct | ewc_qual
    ewc_top8_proj = set()
    for x in standings:
        cid = x.get('club_id') or x.get('id')
        if cid not in taken_prelim:
            ewc_top8_proj.add(cid)
            if len(ewc_top8_proj) == 8:
                break

    for item in standings:
        cid = item.get('club_id') or item.get('id')
        if cid in ewc_direct:
            item['qualification_status'] = '🏆 Vé EWC Main Swiss (Stage 1 Top 2)'
            item['qualification_badge_class'] = 'ewc-main'
        elif cid in ewc_qual:
            item['qualification_status'] = '⚔️ Vé Vòng Loại EWC (KV)'
            item['qualification_badge_class'] = 'ewc-qual'
        elif cid in ewc_top8_proj:
            item['qualification_status'] = '⚡ Vùng Top 8 Global Elo (EWC)'
            item['qualification_badge_class'] = 'ewc-elo'
        else:
            item['qualification_status'] = 'Đang cạnh tranh'
            item['qualification_badge_class'] = 'none'
    return standings


def recalculate_campaign_global_elo(
    campaign_id: int,
    year: Optional[int] = None,
    max_stage_cutoff: Optional[str] = None,
    persist: bool = True,
    commit: bool = False,
) -> List[Dict[str, Any]]:
    """Recalculate all 96 clubs' VCT Global Elo chronologically for a season (from 1,500.0 baseline)."""
    replay = _compute_season_global_elo_state(
        campaign_id, target_year=year, max_stage_cutoff=max_stage_cutoff
    )
    campaign = replay.get('campaign')
    if not campaign:
        return []

    ranked = replay.get('standings', [])
    by_cid = replay.get('by_club_id', {})
    eff_year = int(replay.get('year') or campaign.current_year)

    if persist and eff_year == campaign.current_year and max_stage_cutoff is None:
        neutral_leagues = {"pacific": 1500.0, "americas": 1500.0, "emea": 1500.0, "china": 1500.0}
        campaign.league_ratings = json.dumps(neutral_leagues)
        for cs in replay.get('club_states', []):
            st = by_cid.get(cs.club_id)
            if not st:
                continue
            cs.team_elo = float(st['exact_elo'])
            cs.power_score = float(st['global_elo'])
            cs.power_rating = float(st['season_rating'])
            cs.win_streak = int(st['win_streak'])
            cs.previous_rank = st.get('previous_rank')
            if not getattr(Config, 'ENABLE_CHAMPIONSHIP_POINTS', False):
                cs.championship_points = 0

        stage_end_elos = replay.get('stage_end_elos', {})
        for sk, plist in replay.get('placements_by_stage', {}).items():
            sk_elos = stage_end_elos.get(sk)
            if not sk_elos:
                continue
            for p in plist:
                if p.club_id in sk_elos:
                    exact_val = float(sk_elos[p.club_id])
                    p.power_score_snapshot = round(exact_val, 1)
                    p.power_rating_snapshot = elo_to_season_rating_display(exact_val)

        if commit:
            db.session.commit()

    return ranked


def get_global_elo_leaderboard(
    campaign_id: int,
    region_slug: Optional[str] = None,
    year: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Retrieve unified VCT Global Elo standings (global or filtered by region, supporting historical snapshots)."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        return []

    target_year = int(year or campaign.current_year)
    base_standings: Optional[List[Dict[str, Any]]] = None

    if target_year < campaign.current_year:
        hof_stage = CampaignStage.query.filter_by(
            campaign_id=campaign_id, year=target_year, stage_key=f'hof_year_{target_year}'
        ).first()
        if hof_stage and hof_stage.stage_data:
            try:
                parsed = json.loads(hof_stage.stage_data)
                snap = parsed.get('global_elo_snapshot')
                if isinstance(snap, list) and snap:
                    base_standings = [dict(row) for row in snap]
            except Exception:
                pass
        if base_standings is None:
            base_standings = recalculate_campaign_global_elo(
                campaign_id, year=target_year, persist=False, commit=False
            )
    else:
        base_standings = recalculate_campaign_global_elo(
            campaign_id, year=target_year, persist=False, commit=False
        )

    clubs_by_id = {
        c.id: c.to_dict()
        for c in Club.query.options(joinedload(Club.region)).filter_by(is_active=True).all()
    }
    enriched: List[Dict[str, Any]] = []
    for item in base_standings:
        row = dict(item)
        cid = row.get('club_id') or row.get('id')
        c_dict = clubs_by_id.get(cid)
        if c_dict:
            row['club'] = c_dict
            row['name'] = row.get('name') or c_dict.get('name', '')
            row['short_code'] = row.get('short_code') or c_dict.get('short_code', '')
            row['logo_url'] = c_dict.get('logo_url') or row.get('logo_url', '')
            row['region_slug'] = row.get('region_slug') or c_dict.get('region_slug', '')
        else:
            row.setdefault('club', {'id': cid, 'name': row.get('name', ''), 'short_code': row.get('short_code', ''), 'region_slug': row.get('region_slug', ''), 'logo_url': row.get('logo_url', '')})

        exact_e = float(row.get('exact_elo', row.get('global_elo', DEFAULT_BASE_ELO)))
        row['exact_elo'] = exact_e
        row['global_elo'] = round(exact_e, 1)
        row['elo'] = row['global_elo']
        row['team_elo'] = row['global_elo']
        row['power_score'] = row['global_elo']
        row['power_rating'] = float(row.get('season_rating') or elo_to_season_rating_display(exact_e))
        row['match_elo_delta'] = round(float(row.get('match_elo_delta', 0.0)), 2)
        row['placement_bonus'] = round(float(row.get('placement_bonus', 0.0)), 2)
        row['tier'] = get_global_elo_tier(exact_e)
        row['championship_points'] = 0
        enriched.append(row)

    _attach_qualification_badges(campaign_id, enriched, target_year)

    if region_slug and region_slug != 'all':
        filtered = [x for x in enriched if x.get('region_slug') == region_slug]
        for idx, item in enumerate(filtered, start=1):
            item['regional_rank'] = idx
            item['rank'] = idx
        return filtered

    return enriched


def apply_match_power_rating(
    campaign_id: int,
    winner_id: int,
    loser_id: int,
    tournament_tier: str = 'default',
    map_diff: int = 1,
    round_diff: int = 4,
    is_intl: bool = False,
    region_winner: Optional[str] = None,
    region_loser: Optional[str] = None
) -> Dict[str, Any]:
    """Synchronize single-season VCT Global Elo cleanly."""
    if getattr(Config, 'ENABLE_GLOBAL_ELO', True):
        ranked = recalculate_campaign_global_elo(campaign_id, persist=True, commit=False)
        by_cid = {r.get('club_id') or r.get('id'): r for r in ranked}
        w_r = by_cid.get(winner_id, {})
        l_r = by_cid.get(loser_id, {})
        return {
            'winner_id': winner_id,
            'loser_id': loser_id,
            'delta_elo': 0.0,
            'winner_power_score': w_r.get('global_elo', DEFAULT_BASE_ELO),
            'loser_power_score': l_r.get('global_elo', DEFAULT_BASE_ELO),
        }
    return {}


def recalculate_campaign_gpr(campaign_id: int, skip_backfill: bool = False) -> List[Dict[str, Any]]:
    """Recalculate all teams' VCT Global Elo chronologically for the active season."""
    if getattr(Config, 'ENABLE_GLOBAL_ELO', True):
        ranked = recalculate_campaign_global_elo(campaign_id, persist=True, commit=True)
        return get_global_elo_leaderboard(campaign_id)
    states = CampaignClubState.query.filter_by(campaign_id=campaign_id).all()
    rows = []
    for s in states:
        club = s.club
        ps = float(s.power_score if s.power_score is not None else 1500.0)
        ovr = float(s.power_rating if s.power_rating is not None else elo_to_season_rating_display(ps))
        rows.append({
            'club_id': s.club_id,
            'club': club.to_dict() if club else {'id': s.club_id},
            'name': club.name if club else '',
            'short_code': club.short_code if club else '',
            'logo_url': club.logo_url if club else '',
            'region_slug': club.region.slug if (club and club.region) else '',
            'power_score': round(ps, 1),
            'global_elo': round(ps, 1),
            'power_rating': round(ovr, 1),
            'team_elo': round(float(s.team_elo if s.team_elo is not None else 1500.0), 1),
            'effective_rating': round(float(s.effective_rating or (club.base_rating if club else 80.0)), 1),
            'previous_rank': s.previous_rank,
            'win_streak': s.win_streak or 0,
        })
    rows.sort(key=lambda r: (-r['power_score'], -r['effective_rating'], r['club_id']))
    for idx, row in enumerate(rows, start=1):
        row['rank'] = idx
        row['global_rank'] = idx
        row['tier'] = get_global_elo_tier(row['power_score'])
        row['rank_delta'] = format_global_rank_delta(idx, row.get('previous_rank'))
    return rows


def record_stage_placements(campaign_id: int, stage_key: str, year: Optional[int] = None) -> List[Dict[str, Any]]:
    """Extract and persist official final placements for all participating teams in a stage."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        return []

    target_year = year or campaign.current_year
    stage = get_stage_record(campaign_id, stage_key, year=target_year)
    if not stage or not stage.stage_data:
        return []

    try:
        data = json.loads(stage.stage_data)
    except Exception:
        return []

    club_states = {cs.club_id: cs for cs in CampaignClubState.query.filter_by(campaign_id=campaign_id).all()}
    existing_by_club = {
        p.club_id: p
        for p in CampaignStagePlacement.query.filter_by(
            campaign_id=campaign_id, year=target_year, stage_key=stage_key
        ).all()
    }
    records = []

    def _save_placement(cid, rank, r_slug, tour_name, elim_stage, cp, m_won, m_lost):
        if not cid:
            return
        if not getattr(Config, 'ENABLE_CHAMPIONSHIP_POINTS', True):
            cp = 0
        cs = club_states.get(cid)
        p_score = cs.power_score if cs and cs.power_score is not None else 1500.0
        p_rating = cs.power_rating if cs and cs.power_rating is not None else 80.0

        existing = existing_by_club.get(cid)

        rank_d = _get_rank_display(rank, stage_key=stage_key)
        pm = get_stage_prize_money(stage_key, rank)
        if not existing:
            rec = CampaignStagePlacement(
                campaign_id=campaign_id,
                year=target_year,
                stage_key=stage_key,
                tournament_name=tour_name,
                region_slug=r_slug,
                club_id=cid,
                rank=rank,
                rank_display=rank_d,
                elimination_stage=elim_stage,
                stage_points_earned=cp,
                prize_money=pm,
                matches_won=m_won,
                matches_lost=m_lost,
                power_score_snapshot=p_score,
                power_rating_snapshot=p_rating,
            )
            db.session.add(rec)
            records.append(rec)
        else:
            existing.rank = rank
            existing.rank_display = rank_d
            existing.elimination_stage = elim_stage
            existing.stage_points_earned = cp
            existing.prize_money = pm
            existing.matches_won = m_won
            existing.matches_lost = m_lost
            existing.power_score_snapshot = p_score
            existing.power_rating_snapshot = p_rating
            existing.tournament_name = tour_name
            existing.region_slug = r_slug
            records.append(existing)

    def _record_v2_intl_rows(res_obj: Dict[str, Any], matches_list: List[Dict[str, Any]], tour_name: str, cp_stage: Optional[str]):
        wl_counts: Dict[Any, List[int]] = {}
        for m in matches_list:
            if m.get('status') != 'completed':
                continue
            wid, lid = m.get('winner_id'), m.get('loser_id')
            if wid is not None:
                wl_counts.setdefault(wid, [0, 0])[0] += 1
            if lid is not None:
                wl_counts.setdefault(lid, [0, 0])[1] += 1
        rows = res_obj.get('final_standings') or res_obj.get('standings') or []
        for s in rows:
            cid = s.get('club_id') or (s.get('team', {}).get('id') if isinstance(s.get('team'), dict) else None)
            rk = s.get('rank', 1)
            cp = get_stage_points(cp_stage, rank=rk) if cp_stage else 0
            if cid in wl_counts:
                w, l = wl_counts[cid]
            else:
                w = s.get('matches_won', s.get('wins', 0))
                l = s.get('matches_lost', s.get('losses', 0))
            t_obj = s.get('team') if isinstance(s.get('team'), dict) else {}
            reg = s.get('region') or t_obj.get('region') or t_obj.get('region_slug')
            _save_placement(cid, rk, reg, tour_name, s.get('stage_label') or s.get('elimination_stage', ''), cp, w, l)

    # 1. KICKOFF
    if stage_key == 'kickoff':
        for r_slug, reg_data in data.get('regional_results', {}).items():
            tour_name = f"VCT Kickoff {r_slug.upper()} {target_year}"
            for s in reg_data.get('standings', []):
                cid = s.get('club_id') or (s.get('team', {}).get('id') if isinstance(s.get('team'), dict) else None)
                rk = s.get('rank', 1)
                cp = get_stage_points('kickoff', rank=rk)
                w = s.get('matches_won', s.get('wins', 0))
                l = s.get('matches_lost', s.get('losses', 0))
                _save_placement(cid, rk, r_slug, tour_name, s.get('elimination_stage', ''), cp, w, l)

    # 2. VCT MASTERS (12 teams; also accepts legacy 'major' saves)
    elif stage_key in ('major', 'master'):
        hosts = get_season_hosts(campaign_id, target_year)
        m_city = (data.get('host_city') or {}).get('city_name') or (hosts.get(stage_key) or hosts.get('master') or {}).get('city_name', 'Tokyo')
        tour_name = f"VCT Masters {m_city} {target_year}"
        res = data.get('result', {})
        for s in res.get('standings', []):
            cid = s.get('club_id') or (s.get('team', {}).get('id') if isinstance(s.get('team'), dict) else None)
            rk = s.get('rank', 1)
            cp = get_stage_points('master', rank=rk)
            w = s.get('matches_won', s.get('wins', 0))
            l = s.get('matches_lost', s.get('losses', 0))
            reg = s.get('region') or (s.get('team', {}).get('region') if isinstance(s.get('team'), dict) else None)
            _save_placement(cid, rk, reg, tour_name, s.get('elimination_stage', ''), cp, w, l)

    # 3. STAGE 1 & STAGE 2
    elif stage_key in ('stage1', 'stage2'):
        prefix = "Stage 1" if stage_key == 'stage1' else "Stage 2"
        for r_slug, reg_data in data.get('regional_results', {}).items():
            tour_name = f"VCT {prefix} {r_slug.upper()} {target_year}"
            playoff_standings = reg_data.get('standings', [])
            playoff_cids = set()

            # Record playoff teams (rank 1..6)
            for s in playoff_standings:
                cid = s.get('club_id') or (s.get('team', {}).get('id') if isinstance(s.get('team'), dict) else None)
                if not cid:
                    continue
                playoff_cids.add(cid)
                rk = s.get('rank', 1)
                reg_wins = s.get('regular_wins', s.get('wins', 0))
                playoff_cp = get_stage_points(f'{stage_key}_playoffs', rank=rk)
                cp_total = playoff_cp + reg_wins
                w = s.get('matches_won', s.get('wins', 0))
                l = s.get('matches_lost', s.get('losses', 0))
                _save_placement(cid, rk, r_slug, tour_name, s.get('elimination_stage', 'Playoffs'), cp_total, w, l)

            # Record non-playoff regular season teams (rank 7..12)
            alpha = reg_data.get('alpha_standings', [])
            omega = reg_data.get('omega_standings', [])
            non_playoffs = [team for team in (alpha + omega) if team.get('club_id') not in playoff_cids]
            non_playoffs.sort(key=lambda t: (t.get('wins', 0), t.get('map_diff', 0), t.get('round_diff', 0)), reverse=True)

            curr_rank = 7
            for team in non_playoffs:
                cid = team.get('club_id')
                w = team.get('wins', 0)
                l = team.get('losses', 0)
                cp = w  # 1 CP per regular win
                _save_placement(cid, curr_rank, r_slug, tour_name, 'Group Stage', cp, w, l)
                curr_rank += 1

    # 4. VCT GAUNTLET (16 teams, 3x 8-team Swiss + 4-team DE)
    elif stage_key == 'gauntlet':
        hosts = get_season_hosts(campaign_id, target_year)
        gt_city = (data.get('host_city') or {}).get('city_name') or (hosts.get('gauntlet') or {}).get('city_name', 'Madrid')
        tour_name = f"VCT Gauntlet {gt_city} {target_year}"
        res = data.get('result', {})
        _record_v2_intl_rows(res, get_gauntlet_all_matches(res), tour_name, 'gauntlet')

    # 5. EWC (24 teams: Swiss Qualifier + Main Swiss + 8-team SE)
    elif stage_key == 'ewc':
        hosts = get_season_hosts(campaign_id, target_year)
        ewc_city = (data.get('host_city') or {}).get('city_name') or (hosts.get('ewc') or {}).get('city_name', 'Riyadh')
        tour_name = f"Esports World Cup {ewc_city} {target_year}"
        res = data.get('result', {})
        _record_v2_intl_rows(res, get_ewc_all_matches(res), tour_name, None)

    # 6. CHAMPION (32 teams: 3x 16-team Swiss + 8-team SE)
    elif stage_key == 'champion':
        hosts = get_season_hosts(campaign_id, target_year)
        ch_city = (data.get('host_city') or {}).get('city_name') or (hosts.get('champion') or {}).get('city_name', 'Seoul')
        tour_name = f"VALORANT Champions {ch_city} {target_year}"
        res = data.get('result', {})
        _record_v2_intl_rows(res, get_champion_all_matches(res), tour_name, None)

    db.session.flush()
    from services.player_service import sync_player_placements_for_stage, evaluate_stage_player_merits
    sync_player_placements_for_stage(campaign_id, target_year, stage_key, club_placements=records)
    evaluate_stage_player_merits(campaign_id, target_year, stage_key, club_placements=records)
    return [r.to_dict() for r in records]


def backfill_stage_placements_if_needed(campaign_id: int):
    """Scan completed competitive stages (without loading stage_data JSON) and backfill placements only if missing."""
    valid_keys = ('kickoff', 'master', 'stage1', 'gauntlet', 'ewc', 'stage2', 'champion')
    completed_pairs = (
        db.session.query(CampaignStage.year, CampaignStage.stage_key)
        .filter(
            CampaignStage.campaign_id == campaign_id,
            CampaignStage.status == 'completed',
            CampaignStage.stage_key.in_(valid_keys),
        )
        .all()
    )
    if not completed_pairs:
        return

    existing_pairs = set(
        db.session.query(CampaignStagePlacement.year, CampaignStagePlacement.stage_key)
        .filter_by(campaign_id=campaign_id)
        .distinct()
        .all()
    )

    missing = [(yr, sk) for (yr, sk) in completed_pairs if (yr, sk) not in existing_pairs]
    if not missing:
        return

    for yr, sk in missing:
        record_stage_placements(campaign_id, sk, year=yr)

    db.session.commit()


def get_stage_placements_history(
    campaign_id: int,
    stage_key: str,
    year: Optional[int] = None,
    region_slug: Optional[str] = None,
    skip_backfill: bool = False,
) -> Dict[str, Any]:
    """Retrieve historical placements and podium for a tournament across years."""
    if not skip_backfill:
        backfill_stage_placements_if_needed(campaign_id)

    # Find all available years that have records for this stage_key
    query_years = db.session.query(CampaignStagePlacement.year).filter_by(
        campaign_id=campaign_id, stage_key=stage_key
    ).distinct().order_by(CampaignStagePlacement.year.desc()).all()
    available_years = [y[0] for y in query_years]

    campaign = get_campaign(campaign_id)
    cur_year = campaign.current_year if campaign else 2026
    if not available_years and cur_year not in available_years:
        available_years = [cur_year]

    selected_year = year if (year and year in available_years) else (available_years[0] if available_years else cur_year)

    # Query placements for selected year
    q = CampaignStagePlacement.query.filter_by(
        campaign_id=campaign_id, stage_key=stage_key, year=selected_year
    )
    if region_slug and region_slug != 'all':
        q = q.filter_by(region_slug=region_slug)

    placements = q.order_by(CampaignStagePlacement.rank.asc(), CampaignStagePlacement.matches_won.desc()).all()
    plist = [p.to_dict() for p in placements]

    # Construct Podium (Top 1, Top 2, Top 3)
    podium = {
        'champion': plist[0] if len(plist) >= 1 and plist[0]['rank'] == 1 else None,
        'runner_up': plist[1] if len(plist) >= 2 and plist[1]['rank'] == 2 else None,
        'third_place': plist[2] if len(plist) >= 3 and plist[2]['rank'] == 3 else None,
    }

    prize_pool = get_stage_total_prize_pool(stage_key)
    return {
        'stage_key': stage_key,
        'available_years': available_years,
        'selected_year': selected_year,
        'region_slug': region_slug,
        'prize_pool': prize_pool,
        'prize_pool_display': format_usd(prize_pool),
        'podium': podium,
        'placements': plist,
        'total_teams': len(plist),
    }


def get_all_time_trophy_table(campaign_id: int, skip_backfill: bool = False) -> List[Dict[str, Any]]:
    """Generate all-time medal/trophy room table for all clubs across campaign history."""
    if not skip_backfill:
        backfill_stage_placements_if_needed(campaign_id)

    participant_ids = {
        cs.club_id
        for cs in CampaignClubState.query.filter_by(campaign_id=campaign_id).all()
    }
    clubs_q = Club.query.options(joinedload(Club.region)).all()
    if participant_ids:
        clubs = [c for c in clubs_q if c.id in participant_ids]
    else:
        clubs = [c for c in clubs_q if c.is_active]

    # Query all 1st and 2nd placements
    title_placements = CampaignStagePlacement.query.filter(
        CampaignStagePlacement.campaign_id == campaign_id,
        CampaignStagePlacement.rank.in_([1, 2])
    ).all()

    stats = {c.id: {
        'club': c.to_dict(),
        'champions_titles': 0,
        'major_titles': 0,
        'masters_titles': 0,
        'gauntlet_titles': 0,
        'ewc_titles': 0,
        'regional_titles': 0,
        'total_titles': 0,
        'runner_up_count': 0,
        'total_finals': 0,
    } for c in clubs}

    for p in title_placements:
        cid = p.club_id
        if cid not in stats:
            continue

        if p.rank == 1:
            if p.stage_key == 'champion':
                stats[cid]['champions_titles'] += 1
            elif p.stage_key in ('major', 'master'):
                stats[cid]['masters_titles'] += 1
            elif p.stage_key == 'gauntlet':
                stats[cid]['gauntlet_titles'] += 1
            elif p.stage_key == 'ewc':
                stats[cid]['ewc_titles'] += 1
            elif p.stage_key in ('kickoff', 'stage1', 'stage2'):
                stats[cid]['regional_titles'] += 1
            stats[cid]['total_titles'] += 1
            stats[cid]['total_finals'] += 1
        elif p.rank == 2:
            stats[cid]['runner_up_count'] += 1
            stats[cid]['total_finals'] += 1

    # Filter clubs that have at least 1 final appearance
    table = [s for s in stats.values() if s['total_finals'] > 0]
    table.sort(key=lambda s: (
        s['champions_titles'],
        s['masters_titles'],
        s['gauntlet_titles'],
        s.get('major_titles', 0),
        s['ewc_titles'],
        s['regional_titles'],
        s['total_titles'],
        s['runner_up_count'],
    ), reverse=True)

    return table


def get_global_power_rankings(
    campaign_id: int,
    region_slug: Optional[str] = None,
    year: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Retrieve unified 96-team VCT Global Elo standings (replaces old Riot GPR x AWS table)."""
    if getattr(Config, 'ENABLE_GLOBAL_ELO', True):
        return get_global_elo_leaderboard(campaign_id, region_slug=region_slug, year=year)

    club_states = (
        CampaignClubState.query
        .options(joinedload(CampaignClubState.club).joinedload(Club.region))
        .filter_by(campaign_id=campaign_id)
        .all()
    )
    items = []
    for cs in club_states:
        c = cs.club
        if not c:
            continue
        c_reg = c.region.slug if c.region else ''
        if region_slug and region_slug != 'all' and c_reg != region_slug:
            continue

        ps = cs.power_score if cs.power_score is not None else 1500.0
        ovr = cs.power_rating if cs.power_rating is not None else power_score_to_ovr(ps)

        items.append({
            'club': c.to_dict(),
            'power_score': round(ps, 1),
            'global_elo': round(ps, 1),
            'power_rating': round(ovr, 1),
            'team_elo': round(cs.team_elo if cs.team_elo is not None else 1500.0, 1),
            'win_streak': cs.win_streak or 0,
            'championship_points': cs.championship_points or 0,
            'tier': get_tier_info(ps),
            'previous_rank': cs.previous_rank,
        })

    items.sort(key=lambda x: (x['power_score'], x['championship_points']), reverse=True)
    for idx, item in enumerate(items, start=1):
        item['rank'] = idx
        item['rank_delta'] = format_rank_delta(idx, item['previous_rank'])

    return items


# ─────────────────────────────────────────────────────────────────────────────
# Liquipedia-Style Team Dossier & Career Evaluation
# ─────────────────────────────────────────────────────────────────────────────

TEAM_DNA_MAP = {
    'PRX': {'dna': 'W-Gaming Chaos & Relentless Aggression', 'style': 'Ultra-Aggressive Chaos', 'tempo': 'High-Octane'},
    'GEN': {'dna': 'Disciplined Macro & Methodical Retakes', 'style': 'Strategic Protocol', 'tempo': 'Controlled'},
    'SEN': {'dna': 'Clutch Composure & Star Power Duels', 'style': 'Playmaker Heavy', 'tempo': 'Flexible'},
    'FNC': {'dna': 'Tactical Precision & Utility Synergy', 'style': 'Set-Piece Master', 'tempo': 'Methodical'},
    'EDG': {'dna': 'High-Octane Gunplay & Dynamic Space Creation', 'style': 'Explosive Aim', 'tempo': 'High-Tempo'},
    'DRX': {'dna': 'Calculated Protocol & Fundamental Mastery', 'style': 'Fundamental Setups', 'tempo': 'Controlled'},
    'LEV': {'dna': 'Heavy Firepower & Overwhelming Site Takes', 'style': 'Brawling Dominance', 'tempo': 'Fast'},
    'TH':  {'dna': 'Youthful Fearlessness & Adaptable Execution', 'style': 'Dynamic Flex', 'tempo': 'Adaptive'},
    'LOUD': {'dna': 'Championship Resilience & Defensive Wall', 'style': 'Stifling Defense', 'tempo': 'Methodical'},
    'NRG': {'dna': 'Veterans Composure & Mid-Round Calling', 'style': 'Tactical Mid-Round', 'tempo': 'Measured'},
}

DEFAULT_REGIONAL_DNA = {
    'pacific': {'dna': 'Agile Aggression & Creative Playmaking', 'style': 'Fast & Creative', 'tempo': 'High'},
    'americas': {'dna': 'Raw Firepower & Tenacious Defense', 'style': 'Direct Duelists', 'tempo': 'Balanced'},
    'emea': {'dna': 'Structured Execution & Utility Depth', 'style': 'Tactical Protocol', 'tempo': 'Controlled'},
    'china': {'dna': 'Fast-Paced Tempo & Sharp Mechanical Aim', 'style': 'Explosive Skirmish', 'tempo': 'Blitz'},
}


def _iter_matches_from_stage_json(
    d: Dict[str, Any],
    target_region: Optional[str] = None,
) -> List[Tuple[str, Optional[str], Dict[str, Any]]]:
    """Trích xuất thống nhất tất cả trận đấu từ bất kỳ cấu trúc JSON stage_data nào.
    Trả về list (section_label, region_slug_or_None, match_dict).
    """
    collected: List[Tuple[str, Optional[str], Dict[str, Any]]] = []
    if not isinstance(d, dict):
        return collected

    def _append_from_container(container: Any, section: str, reg: Optional[str]):
        if isinstance(container, list):
            for item in container:
                if isinstance(item, dict):
                    collected.append((section, reg, item))
        elif isinstance(container, dict):
            for item in container.values():
                if isinstance(item, dict):
                    collected.append((section, reg, item))

    # 1. Direct result / top-level (Master, Gauntlet, EWC, Champion)
    res_obj = d.get('result') if isinstance(d.get('result'), dict) else d
    if isinstance(res_obj, dict):
        sw_stages = res_obj.get('swiss_stages')
        if isinstance(sw_stages, dict):
            for s_key, s_label in (
                ('swiss_qualifier', 'Swiss Qualifier (16 Đội)'),
                ('main_swiss', 'Main Swiss (16 Đội)'),
                ('swiss_1', 'Swiss Stage 1'),
                ('swiss_2', 'Swiss Stage 2'),
                ('swiss_3', 'Swiss Stage 3'),
            ):
                sw_d = sw_stages.get(s_key)
                if isinstance(sw_d, dict):
                    _append_from_container(sw_d.get('matches'), s_label, None)
        po_obj = res_obj.get('playoffs')
        if isinstance(po_obj, dict) and isinstance(po_obj.get('matches'), dict):
            po_keys = ('upper_sf_1', 'upper_sf_2', 'upper_final', 'lower_semifinal', 'lower_final') + tuple(
                k for k in SE_MATCH_IDS if k != 'grand_final'
            ) + ('grand_final',)
            po_ordered = [
                po_obj['matches'][k]
                for k in po_keys
                if isinstance(po_obj['matches'].get(k), dict)
            ]
            _append_from_container(po_ordered, "Playoffs", None)
        groups_obj = res_obj.get('groups') or d.get('groups')
        if isinstance(groups_obj, dict):
            for g_label, g_data in groups_obj.items():
                if isinstance(g_data, dict):
                    _append_from_container(g_data.get('matches'), f"Bảng {g_label}", None)
        _append_from_container(res_obj.get('swiss_matches') or d.get('swiss_matches'), "Vòng Swiss", None)
        _append_from_container(res_obj.get('matches'), "Vòng Bảng / Chung Kết", None)
        _append_from_container(res_obj.get('playoff_matches') or d.get('playoff_matches'), "Playoffs", None)

    # 2. Regional maps ('regional_results' or 'regions')
    for reg_dict_key in ('regional_results', 'regions'):
        reg_map = d.get(reg_dict_key)
        if not isinstance(reg_map, dict):
            continue
        for r_slug, reg_data in reg_map.items():
            if target_region and r_slug != target_region:
                continue
            if not isinstance(reg_data, dict):
                continue
            _append_from_container(reg_data.get('phase1_matches'), "Phase 1 (Swiss)", r_slug)
            _append_from_container(reg_data.get('phase2_matches'), "Phase 2 (Playoffs)", r_slug)
            _append_from_container(reg_data.get('swiss_matches'), "Vòng Swiss", r_slug)
            _append_from_container(reg_data.get('alpha_matches'), "Bảng Alpha", r_slug)
            _append_from_container(reg_data.get('omega_matches'), "Bảng Omega", r_slug)
            _append_from_container(reg_data.get('regular_matches'), "Vòng Bảng (Regular)", r_slug)
            _append_from_container(reg_data.get('matches'), "Vòng Đấu", r_slug)
            _append_from_container(reg_data.get('playoff_matches'), "Playoffs", r_slug)

    return collected


def _extract_recent_matches_for_club(campaign_id: int, club_id: int, limit: int = 8) -> List[Dict[str, Any]]:
    """Extract recent head-to-head match records in O(1) bounded time (scans at most 12 latest stages)."""
    stages = (
        CampaignStage.query
        .filter(
            CampaignStage.campaign_id == campaign_id,
            CampaignStage.stage_key.in_(tuple(COMPETITIVE_STAGE_KEYS) + ('major',)),
        )
        .order_by(CampaignStage.year.desc(), CampaignStage.id.desc())
        .limit(12)
        .all()
    )

    found_matches = []
    clubs_cache = {c.id: c for c in Club.query.options(joinedload(Club.region)).all()}

    for st in stages:
        if not st.stage_data:
            continue
        try:
            d = json.loads(st.stage_data)
        except Exception:
            continue

        extracted = _iter_matches_from_stage_json(d)
        for section_label, r_slug, m in reversed(extracted):
            ta_id = m.get('team_a_id') or (m.get('team_a', {}).get('id') if isinstance(m.get('team_a'), dict) else None)
            tb_id = m.get('team_b_id') or (m.get('team_b', {}).get('id') if isinstance(m.get('team_b'), dict) else None)
            w_id = m.get('winner_id')

            if club_id in (ta_id, tb_id) and w_id:
                is_win = (w_id == club_id)
                opp_id = tb_id if ta_id == club_id else ta_id
                opp_club = clubs_cache.get(opp_id)

                sa = m.get('team_a_score', 0)
                sb = m.get('team_b_score', 0)
                score_for = sa if ta_id == club_id else sb
                score_against = sb if ta_id == club_id else sa

                found_matches.append({
                    'match_code': m.get('match_code') or m.get('id', ''),
                    'tournament_name': st.stage_name,
                    'stage_key': st.stage_key,
                    'year': st.year,
                    'region_slug': r_slug,
                    'round_name': m.get('round_name') or m.get('round_type') or section_label or 'Trận đấu',
                    'is_winner': is_win,
                    'score_display': f"{score_for} - {score_against}",
                    'result_badge': 'W' if is_win else 'L',
                    'opponent': opp_club.to_dict() if opp_club else {'id': opp_id, 'name': 'Đối thủ', 'short_code': 'OPP'},
                })

                if len(found_matches) >= limit:
                    return found_matches

    return found_matches


def get_team_profile_data(campaign_id: int, club_id: int) -> Optional[Dict[str, Any]]:
    """Assemble complete Liquipedia-style dossier, tournament history, and current form evaluation for a club."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        return None

    club = db.session.get(Club, club_id)
    if not club:
        return None

    backfill_stage_placements_if_needed(campaign_id)

    c_state = CampaignClubState.query.filter_by(campaign_id=campaign_id, club_id=club_id).first()

    # 1. Global & Regional VCT Global Elo Ranking Calculation
    elo_standings = get_global_elo_leaderboard(campaign_id)
    elo_row = next((r for r in elo_standings if (r.get('club_id') or r.get('id')) == club_id), None)

    c_reg = club.region.slug if club.region else 'pacific'
    if elo_row:
        global_rank = int(elo_row['global_rank'])
        regional_rank = int(elo_row['regional_rank'])
        exact_elo = float(elo_row['exact_elo'])
        ps = float(elo_row['global_elo'])
        ovr = float(elo_row['power_rating'])
        tier_info = elo_row['tier']
        rank_delta = elo_row['rank_delta']
        match_elo_delta = float(elo_row.get('match_elo_delta', 0.0))
        placement_bonus = float(elo_row.get('placement_bonus', 0.0))
    else:
        global_rank = 1
        regional_rank = 1
        exact_elo = float(c_state.team_elo if (c_state and c_state.team_elo is not None) else DEFAULT_BASE_ELO)
        ps = round(exact_elo, 1)
        ovr = float(c_state.power_rating if (c_state and c_state.power_rating is not None) else elo_to_season_rating_display(exact_elo))
        tier_info = get_global_elo_tier(exact_elo)
        rank_delta = format_global_rank_delta(global_rank, c_state.previous_rank if c_state else None)
        match_elo_delta = 0.0
        placement_bonus = 0.0

    # 2. Tournament Placements History & Prize Earnings (Liquipedia Style)
    placements = CampaignStagePlacement.query.filter_by(
        campaign_id=campaign_id, club_id=club_id
    ).order_by(CampaignStagePlacement.year.desc(), CampaignStagePlacement.id.desc()).all()

    tournament_results = []
    champions_titles = 0
    major_titles = 0
    masters_titles = 0
    gauntlet_titles = 0
    ewc_titles = 0
    regional_titles = 0
    runners_up = 0
    total_matches_won = 0
    total_matches_lost = 0
    lifetime_cp = 0
    lifetime_prize_money = 0
    current_season_prize_money = 0
    best_placement = None
    season_agg: Dict[int, Dict[str, Any]] = {}

    tier_cat_map = {
        'champion': ('👑 VALORANT Champions', 'tier-world'),
        'major': ('🌟 VCT Masters', 'tier-major'),
        'master': ('🌟 VCT Masters', 'tier-master'),
        'gauntlet': ('⚔️ VCT Gauntlet', 'tier-gauntlet'),
        'ewc': ('🌍 Esports World Cup', 'tier-ewc'),
        'stage1': ('⚡ Regional VCT', 'tier-regional'),
        'stage2': ('⚡ Regional VCT', 'tier-regional'),
        'kickoff': ('⚡ Regional VCT', 'tier-regional'),
    }

    for p in placements:
        # Category
        cat_name, cat_cls = tier_cat_map.get(p.stage_key, ('Giải đấu', 'tier-default'))

        # Placements count
        if p.rank == 1:
            if p.stage_key == 'champion':
                champions_titles += 1
            elif p.stage_key in ('major', 'master'):
                masters_titles += 1
            elif p.stage_key == 'gauntlet':
                gauntlet_titles += 1
            elif p.stage_key == 'ewc':
                ewc_titles += 1
            elif p.stage_key in ('kickoff', 'stage1', 'stage2'):
                regional_titles += 1
        elif p.rank == 2:
            runners_up += 1

        w = p.matches_won or 0
        l = p.matches_lost or 0
        total_matches_won += w
        total_matches_lost += l
        cp_pts = p.stage_points_earned or 0
        lifetime_cp += cp_pts

        pm = p.prize_money if (p.prize_money is not None and p.prize_money > 0) else get_stage_prize_money(p.stage_key, p.rank)
        lifetime_prize_money += pm
        if p.year == campaign.current_year:
            current_season_prize_money += pm

        # Track best historical finish (international stage weighted before regional on equal rank)
        intl_priority = 0 if p.stage_key == 'champion' else (1 if p.stage_key in ('gauntlet', 'master', 'major', 'ewc') else 2)
        if best_placement is None or (p.rank, intl_priority) < (best_placement['rank'], best_placement['_intl_priority']):
            best_placement = {
                'rank': p.rank,
                'rank_display': p.rank_display,
                'tournament_name': p.tournament_name,
                'year': p.year,
                'stage_key': p.stage_key,
                'prize_money_display': format_usd(pm),
                '_intl_priority': intl_priority,
            }

        # Aggregate per season in O(1) memory without extra queries
        s_bucket = season_agg.setdefault(p.year, {
            'year': p.year,
            'tournaments_count': 0,
            'wins': 0,
            'losses': 0,
            'cp_earned': 0,
            'prize_money': 0,
            'titles_count': 0,
            'best_rank': 999,
            'best_label': '-',
        })
        s_bucket['tournaments_count'] += 1
        s_bucket['wins'] += w
        s_bucket['losses'] += l
        s_bucket['cp_earned'] += cp_pts
        s_bucket['prize_money'] += pm
        if p.rank == 1:
            s_bucket['titles_count'] += 1
        if p.rank < s_bucket['best_rank']:
            s_bucket['best_rank'] = p.rank
            s_bucket['best_label'] = f"{p.rank_display} · {p.tournament_name}"

        winrate = round((w / (w + l) * 100), 1) if (w + l) > 0 else 0.0
        snap_elo = float(p.power_score_snapshot or 1500.0)
        p_tier = get_global_elo_tier(snap_elo) if getattr(Config, 'ENABLE_GLOBAL_ELO', True) else get_tier_info(snap_elo)
        elo_bonus = round(get_placement_bonus(p.stage_key, p.rank), 2)
        reg_param = f"&region={p.region_slug}" if p.region_slug else ""

        tournament_results.append({
            'year': p.year,
            'stage_key': p.stage_key,
            'region_slug': p.region_slug,
            'tournament_name': p.tournament_name,
            'category_name': cat_name,
            'category_class': cat_cls,
            'rank': p.rank,
            'rank_display': p.rank_display,
            'elimination_stage': p.elimination_stage or '-',
            'matches_won': w,
            'matches_lost': l,
            'win_rate': winrate,
            'stage_points_earned': cp_pts,
            'elo_bonus': elo_bonus,
            'prize_money': pm,
            'prize_money_display': format_usd(pm),
            'replay_url': f"/campaign/{campaign_id}/stage/{p.stage_key}?year={p.year}{reg_param}",
            'global_elo_snapshot': round(snap_elo, 1),
            'power_score_snapshot': round(snap_elo, 1),
            'power_rating_snapshot': round(p.power_rating_snapshot or 72.6, 1),
            'tier': p_tier,
        })

    if best_placement:
        best_placement.pop('_intl_priority', None)

    season_breakdown = []
    for yr in sorted(season_agg.keys(), reverse=True):
        sb = season_agg[yr]
        tm = sb['wins'] + sb['losses']
        sb['win_rate'] = round((sb['wins'] / tm * 100), 1) if tm > 0 else 0.0
        sb['prize_money_display'] = format_usd(sb['prize_money'])
        season_breakdown.append(sb)

    total_titles = champions_titles + major_titles + masters_titles + gauntlet_titles + ewc_titles + regional_titles
    total_finals = total_titles + runners_up
    total_matches = total_matches_won + total_matches_lost
    overall_win_rate = round((total_matches_won / total_matches * 100), 1) if total_matches > 0 else 0.0

    intl_count = sum(1 for p in placements if p.stage_key in ('champion', 'gauntlet', 'master', 'major', 'ewc'))

    # 3. Attributes Radar & Team DNA Evaluation
    base_r = c_state.story_rating if c_state else (club.base_rating or 80)
    form_mod = c_state.form_modifier if c_state else 0
    eff_r = (c_state.effective_rating if c_state else base_r)

    # 3b. Active Club Roster & Salary/Import Compliance (1 indexed query via ix_cplayer_campaign_club)
    from engine.player_engine import validate_roster_lineup, get_club_salary_cap, get_club_import_openness
    from engine.partnership import get_club_country_info
    from services.player_service import build_campaign_accolades_map

    active_players = (
        CampaignPlayer.query
        .filter_by(campaign_id=campaign_id, club_id=club_id, status='active')
        .order_by(CampaignPlayer.roster_slot.desc(), CampaignPlayer.bonus_rating.desc(), CampaignPlayer.age.asc())
        .all()
    )
    tp_acc_map = build_campaign_accolades_map(campaign_id, active_players)
    starters_list = [pl.to_dict(current_year=campaign.current_year, accolades=tp_acc_map.get(pl.id)) for pl in active_players if pl.roster_slot == 'starter']
    bench_list = [pl.to_dict(current_year=campaign.current_year, accolades=tp_acc_map.get(pl.id)) for pl in active_players if pl.roster_slot == 'bench']
    c_info = get_club_country_info(club.short_code, c_reg)
    is_partner_flag = bool(c_state.is_partner) if c_state else False
    sal_cap = (c_state.salary_cap if c_state and c_state.salary_cap else None) or get_club_salary_cap(club.short_code, is_partner_flag, c_reg)
    roles_valid, roster_errors, roster_metrics = validate_roster_lineup(
        starters=starters_list,
        bench=bench_list,
        club_country_code=c_info['country_code'],
        club_region_slug=c_reg,
        salary_cap=sal_cap,
        strict_starter_count=True,
    )
    roster_metrics['story_rating'] = base_r
    roster_metrics['roster_base_rating'] = base_r + roster_metrics.get('player_bonus', 0)
    roster_metrics['effective_rating'] = eff_r
    roster_metrics['form_modifier'] = form_mod
    roster_metrics['is_valid'] = roles_valid
    roster_metrics['errors'] = roster_errors
    roster_metrics['is_partner'] = is_partner_flag
    roster_metrics['import_openness'] = get_club_import_openness(club.short_code, c_info['country_code'])

    # 3c. Current Season Storylines for this Club (1 indexed query)
    club_storylines = [
        st.to_dict()
        for st in CampaignStoryline.query.filter_by(
            campaign_id=campaign_id, year=campaign.current_year, club_id=club_id
        ).order_by(CampaignStoryline.id.desc()).all()
    ]

    firepower = min(99, max(60, int(eff_r + 2)))
    strategy = min(99, max(60, int(ovr * 0.98)))
    clutch = min(99, max(60, int(75 + ((c_state.win_streak if c_state else 0) * 2.5) + (champions_titles * 5) + ((masters_titles + gauntlet_titles) * 2.5))))
    consistency = min(99, max(60, int(84 - abs(form_mod) * 2 + (overall_win_rate - 50.0) * 0.2)))

    # Team DNA & Playstyle
    dna_info = TEAM_DNA_MAP.get(club.short_code, DEFAULT_REGIONAL_DNA.get(c_reg, {
        'dna': 'Dynamic Versatility & Team Coordination',
        'style': 'Balanced Combat',
        'tempo': 'Adaptive',
    }))

    # Automated Scouting Assessment
    streak_val = c_state.win_streak if c_state else 0
    if tier_info['tier'] == 'S+':
        scouting_base = "Thế lực đỉnh cao thế giới. Sở hữu khả năng bóp nghẹt đối thủ bằng cả hỏa lực vượt trội lẫn bản lĩnh trận mạc đanh thép, là ứng cử viên số 1 cho mọi giải đấu."
    elif tier_info['tier'] == 'S':
        scouting_base = "Đội tuyển đẳng cấp quốc tế. Có khả năng đánh bại bất kỳ đối thủ nào vào một ngày thăng hoa, luôn là mối đe dọa trực tiếp cho ngôi vương."
    elif tier_info['tier'] == 'A':
        scouting_base = "Sức mạnh khu vực đáng gờm. Thi đấu ổn định ở giải quốc nội, sở hữu tiềm năng tạo địa chấn lớn nếu duy trì được sự tập trung ở những thời khắc then chốt."
    elif tier_info['tier'] == 'B':
        scouting_base = "Đội tuyển nhóm giữa bảng đang tìm kiếm sự đột phá. Cần cải thiện khả năng giao tiếp và bản lĩnh ở các round đấu quyết định 11-12."
    else:
        scouting_base = "Đang trong chu kỳ tái thiết lực lượng. Cần bổ sung thêm kinh nghiệm thi đấu cọ xát và củng cố hệ thống chiến thuật bài bản."

    if streak_val >= 3:
        form_note = f"Phong độ đang cực kỳ thăng hoa với chuỗi {streak_val} trận toàn thắng liên tiếp."
    elif streak_val <= -3:
        form_note = f"Đang gặp áp lực phong độ sau {abs(streak_val)} trận thất bại gần đây, cần sớm xốc lại tinh thần."
    elif form_mod > 0:
        form_note = f"Phong độ thi đấu đang chiều hướng tích cực (+{form_mod} Form Boost)."
    elif form_mod < 0:
        form_note = f"Đang có dấu hiệu chững lại nhẹ ({form_mod} Form Penalty)."
    else:
        form_note = "Phong độ ổn định, sẵn sàng bùng nổ ở giai đoạn then chốt tiếp theo."

    scouting_report = f"{scouting_base} {form_note}"

    # 4. Recent Matches
    recent_matches = _extract_recent_matches_for_club(campaign_id, club_id, limit=5)

    from engine.finance import classify_club_financial_health, get_club_financial_profile, get_owner_profile
    if c_state:
        o_tier = int(c_state.owner_tier or 2)
        m_rat = int(c_state.media_rating if c_state.media_rating is not None else 65)
        c_res = int(c_state.cash_reserve if c_state.cash_reserve is not None else 900)
        def_yrs = int(c_state.consecutive_deficit_years or 0)
        l_rev = int(c_state.last_revenue_k or 0)
        l_exp = int(c_state.last_expense_k or 0)
        l_net = int(c_state.last_net_k or 0)
        o_arch = c_state.owner_archetype or get_owner_profile(o_tier)['archetype']
    else:
        fp_def = get_club_financial_profile(club.short_code, c_reg, False)
        o_tier = fp_def['owner_tier']
        m_rat = fp_def['media_rating']
        c_res = fp_def['cash_reserve']
        def_yrs = 0
        l_rev = l_exp = l_net = 0
        o_arch = fp_def['owner_archetype']
    fin_health = classify_club_financial_health(c_res, o_tier, m_rat, def_yrs, l_net)
    finances_block = {
        'owner_tier': o_tier,
        'owner_archetype': o_arch,
        'owner_badge': fin_health['owner_badge'],
        'owner_color': fin_health['owner_color'],
        'media_rating': m_rat,
        'cash_reserve': c_res,
        'loss_tolerance_k': fin_health['loss_tolerance_k'],
        'runway_k': fin_health['runway_k'],
        'last_revenue_k': l_rev,
        'last_expense_k': l_exp,
        'last_net_k': l_net,
        'consecutive_deficit_years': def_yrs,
        'salary_cap': sal_cap,
        'payroll': roster_metrics.get('payroll', 0),
        'status_key': fin_health['status_key'],
        'status_label': fin_health['label'],
        'status_color': fin_health['color'],
    }

    return {
        'club': club.to_dict(),
        'campaign_id': campaign_id,
        'year': campaign.current_year,
        'state': c_state.to_dict() if c_state else None,
        'finances': finances_block,
        'rankings': {
            'global_rank': global_rank,
            'regional_rank': regional_rank,
            'region_slug': c_reg,
            'global_elo': round(exact_elo, 1),
            'exact_elo': exact_elo,
            'match_elo_delta': round(match_elo_delta, 2),
            'placement_bonus': round(placement_bonus, 2),
            'power_score': round(ps, 1),
            'power_rating': round(ovr, 1),
            'tier': tier_info,
            'rank_delta': rank_delta,
        },
        'trophy_cabinet': {
            'champions_titles': champions_titles,
            'major_titles': major_titles,
            'masters_titles': masters_titles,
            'gauntlet_titles': gauntlet_titles,
            'ewc_titles': ewc_titles,
            'regional_titles': regional_titles,
            'total_titles': total_titles,
            'runners_up': runners_up,
            'total_finals': total_finals,
        },
        'career_stats': {
            'total_tournaments': len(placements),
            'total_matches': total_matches,
            'matches_won': total_matches_won,
            'matches_lost': total_matches_lost,
            'win_rate': overall_win_rate,
            'lifetime_cp': lifetime_cp,
            'current_season_cp': c_state.championship_points if c_state else 0,
            'international_appearances': intl_count,
            'lifetime_prize_money': lifetime_prize_money,
            'lifetime_prize_money_display': format_usd(lifetime_prize_money),
            'current_season_prize_money': current_season_prize_money,
            'current_season_prize_money_display': format_usd(current_season_prize_money),
            'best_placement': best_placement,
        },
        'roster': {
            'starters': starters_list,
            'bench': bench_list,
            'metrics': roster_metrics,
        },
        'season_breakdown': season_breakdown,
        'storylines': club_storylines,
        'evaluation': {
            'firepower': firepower,
            'strategy': strategy,
            'clutch': clutch,
            'consistency': consistency,
            'overall_grade': tier_info['badge'],
            'team_dna': dna_info['dna'],
            'playstyle': dna_info['style'],
            'tempo': dna_info['tempo'],
            'win_streak': streak_val,
            'form_modifier': form_mod,
            'scouting_report': scouting_report,
        },
        'recent_matches': recent_matches,
        'tournament_results': tournament_results,
    }




# ─────────────────────────────────────────────────────────────────────────────
# TOURNAMENT CONFIRMATION & LOCKING WORKFLOW (OPTION A)
# ─────────────────────────────────────────────────────────────────────────────

def _advance_campaign_to_next_stage(campaign: Campaign, stage_key: str, data: Dict[str, Any]):
    """Advance campaign circuit to the subsequent stage and initialize stage records/rosters."""
    all_regions = ['pacific', 'americas', 'emea', 'china']
    
    if stage_key == 'open_qualifier':
        campaign.current_stage = 'kickoff'
        _prepare_kickoff_stage(campaign, data.get('regions', {}))
    elif stage_key == 'kickoff':
        campaign.current_stage = 'master'
        _prepare_master_stage(campaign, data.get('regional_results', {}))
    elif stage_key in ('major', 'master'):
        campaign.current_stage = 'oq_stage1'
        _prepare_oq_stage1_stage(campaign)
    elif stage_key == 'oq_stage1':
        campaign.current_stage = 'stage1'
        _prepare_stage1_stage(campaign)
    elif stage_key == 'stage1':
        campaign.current_stage = 'ewc_qualifier'
        _prepare_ewc_qualifier_stage(campaign, data.get('regional_results', {}))
        _prepare_gauntlet_stage(campaign, data.get('regional_results', {}))
        _prepare_ewc_stage(campaign, data.get('regional_results', {}))
    elif stage_key == 'ewc_qualifier':
        campaign.current_stage = 'gauntlet'
        s1_record = CampaignStage.query.filter_by(
            campaign_id=campaign.id, year=campaign.current_year, stage_key='stage1'
        ).first()
        _register_ewc_regional_qualifiers(campaign, s1_record, data)
    elif stage_key == 'gauntlet':
        campaign.current_stage = 'ewc'
        s1_record = CampaignStage.query.filter_by(
            campaign_id=campaign.id, year=campaign.current_year, stage_key='stage1'
        ).first()
        eq_record = CampaignStage.query.filter_by(
            campaign_id=campaign.id, year=campaign.current_year, stage_key='ewc_qualifier'
        ).first()
        eq_data = json.loads(eq_record.stage_data) if (eq_record and eq_record.stage_data) else {}
        _finalize_ewc_roster(campaign, s1_record, eq_data)
    elif stage_key == 'ewc':
        campaign.current_stage = 'oq_stage2'
        from services.player_service import run_midseason_mini_shuffle
        run_midseason_mini_shuffle(campaign.id, year=campaign.current_year)
        _prepare_oq_stage2_stage(campaign)
    elif stage_key == 'oq_stage2':
        campaign.current_stage = 'stage2'
        _prepare_stage2_stage(campaign)
    elif stage_key == 'stage2':
        campaign.current_stage = 'champion'
        saved_alloc = data.get('champions_allocation')
        if isinstance(saved_alloc, dict) and len(saved_alloc.get('stage1_teams', [])) == 16:
            alloc = {
                **saved_alloc,
                'roster': saved_alloc.get('stage3_direct', []) + saved_alloc.get('stage2_direct', []) + saved_alloc.get('stage1_teams', []),
            }
        else:
            alloc = _compute_and_apply_champions_allocation(campaign, data)
        _prepare_champion_stage(campaign, alloc)
    elif stage_key == 'champion':
        campaign.current_stage = 'season_summary'
        _prepare_season_summary_stage(campaign)


def confirm_stage_region(
    campaign_id: int,
    stage_key: str,
    region_slug: str,
    skip_gpr: bool = False,
) -> Dict[str, Any]:
    """Explicitly confirm and permanently lock a single region's tournament results (Option A).
    Awards championship points, ratings, sets is_confirmed=True. If all regions confirmed, advances campaign.
    """
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, stage_key)
    if not stage:
        raise ValueError(f"Stage {stage_key} not found")

    data = json.loads(stage.stage_data) if stage.stage_data else {}
    
    if stage_key in ['open_qualifier', 'oq_stage1', 'oq_stage2', 'ewc_qualifier']:
        reg_map = data.get('regions', {})
    elif stage_key in ['kickoff', 'stage1', 'stage2']:
        reg_map = data.get('regional_results', {})
    else:
        raise ValueError(f"Stage {stage_key} is not a regional stage. Use confirm_stage_tournament.")

    if region_slug not in reg_map:
        raise ValueError(f"Region {region_slug} not found in stage {stage_key}")

    reg_data = reg_map[region_slug]

    # Validation guard: ensure regional tournament is actually completed
    is_done, reason = is_stage_region_actually_completed(stage_key, reg_data)
    if not is_done:
        raise ValueError(f"Không thể khóa khu vực {region_slug.upper()}: {reason}")

    if reg_data.get('is_confirmed'):
        return {
            'success': True,
            'already_confirmed': True,
            'region': region_slug,
            'stage_key': stage_key,
            'message': 'Khu vực này đã được xác nhận và khóa trước đó.'
        }

    reg_data['is_confirmed'] = True
    reg_data['matches_completed'] = True
    reg_data['status'] = 'completed'

    # Apply stage-specific awards
    club_states = {cs.club_id: cs for cs in CampaignClubState.query.filter_by(campaign_id=campaign.id).all()}
    
    if stage_key in ['open_qualifier', 'oq_stage1', 'oq_stage2']:
        if not reg_data.get('ratings_awarded'):
            qual_ids = {t['id'] for t in reg_data.get('qualified_teams', [])}
            for cid in qual_ids:
                if cid in club_states:
                    club_states[cid].story_rating = min(99, club_states[cid].story_rating + 2)
            for s in reg_data.get('swiss_standings', []):
                cid = s['club_id']
                if s['wins'] == 0 and cid in club_states:
                    club_states[cid].story_rating = max(60, club_states[cid].story_rating - 1)
            reg_data['ratings_awarded'] = True

    elif stage_key == 'kickoff':
        if not reg_data.get('rewards_awarded'):
            _award_kickoff_region_rewards(campaign.id, reg_data, club_states)
            reg_data['rewards_awarded'] = True

    elif stage_key == 'stage1':
        if not reg_data.get('rewards_awarded'):
            reg_awards = []
            for s in reg_data.get('alpha_standings', []) + reg_data.get('omega_standings', []):
                reg_awards.append({
                    'club_id': s['club_id'],
                    'regular_wins': s['wins'],
                    'map_diff': s['map_diff'],
                    'round_diff': s['round_diff'],
                })
            award_stage_cp(campaign.id, 'stage1_regular', reg_awards)
            playoff_awards = []
            for s in reg_data.get('standings', []):
                playoff_awards.append({'club_id': s['club_id'], 'rank': s['rank']})
            award_stage_cp(campaign.id, 'stage1_playoffs', playoff_awards)
            champ = reg_data.get('champion')
            runner = reg_data.get('runner_up')
            third = reg_data.get('third_place')
            if champ:
                c_id = champ.get('id') or champ.get('club_id')
                if c_id in club_states:
                    club_states[c_id].story_rating = min(99, club_states[c_id].story_rating + 3)
            if runner:
                r_id = runner.get('id') or runner.get('club_id')
                if r_id in club_states:
                    club_states[r_id].story_rating = min(99, club_states[r_id].story_rating + 2)
            if third:
                t_id = third.get('id') or third.get('club_id')
                if t_id in club_states:
                    club_states[t_id].story_rating = min(99, club_states[t_id].story_rating + 1)
            reg_data['rewards_awarded'] = True

    elif stage_key == 'stage2':
        if not reg_data.get('rewards_awarded'):
            reg_awards = []
            for s in reg_data.get('alpha_standings', []) + reg_data.get('omega_standings', []):
                reg_awards.append({
                    'club_id': s['club_id'],
                    'regular_wins': s['wins'],
                    'map_diff': s['map_diff'],
                    'round_diff': s['round_diff'],
                })
            award_stage_cp(campaign.id, 'stage2_regular', reg_awards)
            playoff_awards = []
            for s in reg_data.get('standings', []):
                playoff_awards.append({'club_id': s['club_id'], 'rank': s['rank']})
            award_stage_cp(campaign.id, 'stage2_playoffs', playoff_awards)
            champ = reg_data.get('champion')
            runner = reg_data.get('runner_up')
            third = reg_data.get('third_place')
            if champ:
                c_id = champ.get('id') or champ.get('club_id')
                if c_id in club_states:
                    club_states[c_id].story_rating = min(99, club_states[c_id].story_rating + 3)
            if runner:
                r_id = runner.get('id') or runner.get('club_id')
                if r_id in club_states:
                    club_states[r_id].story_rating = min(99, club_states[r_id].story_rating + 2)
            if third:
                t_id = third.get('id') or third.get('club_id')
                if t_id in club_states:
                    club_states[t_id].story_rating = min(99, club_states[t_id].story_rating + 1)
            elo_snapshot = get_campaign_global_elo_snapshot(campaign.id)
            reg_data['champions_qualifiers'] = preview_stage2_regional_champions_slots(
                region_slug, reg_data.get('standings', []), elo_snapshot
            )
            reg_data['cp_leaderboard'] = get_championship_leaderboard(campaign.id, region_slug=region_slug)
            reg_data['rewards_awarded'] = True

    elif stage_key == 'ewc_qualifier':
        if not reg_data.get('rewards_awarded'):
            champ = reg_data.get('champion')
            runner = reg_data.get('runner_up')
            if champ:
                c_id = champ.get('id') or champ.get('club_id')
                if c_id in club_states:
                    club_states[c_id].story_rating = min(99, club_states[c_id].story_rating + 2)
            if runner:
                r_id = runner.get('id') or runner.get('club_id')
                if r_id in club_states:
                    club_states[r_id].story_rating = min(99, club_states[r_id].story_rating + 1)
            reg_data['rewards_awarded'] = True

    # Check if all 4 regions are now confirmed
    all_regions = ['pacific', 'americas', 'emea', 'china']
    all_done = all(reg_map.get(r, {}).get('is_confirmed') for r in all_regions)

    if all_done:
        stage.status = 'completed'
        stage.completed_at = datetime.now(timezone.utc)
        stage.stage_data = json.dumps(data)
        record_stage_placements(campaign.id, stage_key, year=stage.year)
        if stage_key == 'stage2':
            recalculate_campaign_global_elo(campaign.id, year=stage.year, max_stage_cutoff='stage2', persist=True, commit=False)
            _compute_and_apply_champions_allocation(campaign, data)
            stage.stage_data = json.dumps(data)
        else:
            recalculate_campaign_global_elo(campaign.id, year=stage.year, persist=True, commit=False)
        _advance_campaign_to_next_stage(campaign, stage_key, data)

    stage.stage_data = json.dumps(data)
    sync_stage_match_records(campaign.id, stage, parsed_data=data)
    if not all_done and not skip_gpr:
        recalculate_campaign_global_elo(campaign.id, year=stage.year, persist=True, commit=False)
    db.session.commit()

    return {
        'success': True,
        'region': region_slug,
        'stage_key': stage_key,
        'is_confirmed': True,
        'all_confirmed': all_done,
        'champion': reg_data.get('champion'),
        'runner_up': reg_data.get('runner_up'),
        'qualifiers': reg_data.get('master_qualifiers') or reg_data.get('major_qualifiers') or reg_data.get('gauntlet_qualifiers') or reg_data.get('champions_qualifiers') or reg_data.get('ewc_qualifiers') or reg_data.get('qualified_teams', []),
        'campaign_advanced': all_done,
        'current_stage': campaign.current_stage,
    }


def confirm_stage_tournament(campaign_id: int, stage_key: str) -> Dict[str, Any]:
    """Confirm and permanently lock an international tournament (Master, Gauntlet, EWC, Champions)."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, stage_key)
    if not stage:
        raise ValueError(f"Stage {stage_key} not found")

    data = json.loads(stage.stage_data) if stage.stage_data else {}
    res = data.get('result', {}) if 'result' in data else data

    # Validation guard: ensure international tournament is actually completed
    is_done, reason = is_stage_tournament_actually_completed(stage_key, res)
    if not is_done:
        raise ValueError(f"Không thể khóa giải đấu {stage_key.upper()}: {reason}")

    if res.get('is_confirmed'):
        return {
            'success': True,
            'already_confirmed': True,
            'stage_key': stage_key,
            'message': 'Giải đấu này đã được xác nhận và khóa trước đó.'
        }

    res['is_confirmed'] = True
    res['matches_completed'] = True
    res['status'] = 'completed'

    club_states = {cs.club_id: cs for cs in CampaignClubState.query.filter_by(campaign_id=campaign.id).all()}

    if stage_key in ('major', 'master', 'gauntlet'):
        if not res.get('rewards_awarded'):
            _apply_masters_rewards(campaign.id, stage_key, res, club_states)
            res['rewards_awarded'] = True

    elif stage_key == 'ewc':
        if not res.get('rewards_awarded'):
            _apply_ewc_rewards(res, club_states)
            res['rewards_awarded'] = True

    elif stage_key == 'champion':
        if not res.get('rewards_awarded'):
            _apply_champion_rewards(res, club_states)
            res['rewards_awarded'] = True

    stage.status = 'completed'
    stage.completed_at = datetime.now(timezone.utc)
    stage.stage_data = json.dumps(data)
    record_stage_placements(campaign.id, stage_key, year=stage.year)
    recalculate_campaign_global_elo(
        campaign.id,
        year=stage.year,
        max_stage_cutoff=stage_key if stage_key in ('gauntlet', 'champion') else None,
        persist=True,
        commit=False,
    )
    _advance_campaign_to_next_stage(campaign, stage_key, data)

    stage.stage_data = json.dumps(data)
    sync_stage_match_records(campaign.id, stage, parsed_data=data)
    db.session.commit()
    recalculate_campaign_global_elo(campaign.id, year=stage.year, persist=True, commit=True)

    return {
        'success': True,
        'stage_key': stage_key,
        'is_confirmed': True,
        'champion': res.get('champion'),
        'runner_up': res.get('runner_up'),
        'third_place': res.get('third_place'),
        'fourth_place': res.get('fourth_place'),
        'campaign_advanced': True,
        'current_stage': campaign.current_stage,
    }


def confirm_stage_all(campaign_id: int, stage_key: str) -> Dict[str, Any]:
    """Confirm all regions or entire tournament at once."""
    if stage_key in ['major', 'master', 'gauntlet', 'ewc', 'champion']:
        return confirm_stage_tournament(campaign_id, stage_key)

    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    stage = get_stage_record(campaign_id, stage_key)
    if not stage:
        raise ValueError(f"Stage {stage_key} not found")

    data = json.loads(stage.stage_data) if stage.stage_data else {}
    if stage_key in ['open_qualifier', 'oq_stage1', 'oq_stage2', 'ewc_qualifier']:
        reg_map = data.get('regions', {})
    elif stage_key in ['kickoff', 'stage1', 'stage2']:
        reg_map = data.get('regional_results', {})
    else:
        raise ValueError(f"Stage {stage_key} is not a regional stage.")

    all_regions = ['pacific', 'americas', 'emea', 'china']
    incomplete = []
    for r in all_regions:
        reg_data = reg_map.get(r, {})
        is_done, reason = is_stage_region_actually_completed(stage_key, reg_data)
        if not is_done:
            incomplete.append(f"{r.upper()} ({reason})")

    if incomplete:
        raise ValueError(f"Không thể khóa cả 4 khu vực vì còn khu vực chưa hoàn thành: {', '.join(incomplete)}")

    last_res = None
    for r in all_regions:
        last_res = confirm_stage_region(campaign_id, stage_key, r, skip_gpr=True)
    recalculate_campaign_gpr(campaign_id, skip_backfill=True)
    return last_res


def get_stage_replay_data(
    campaign_id: int,
    stage_key: str,
    year: Optional[int] = None,
    region_slug: Optional[str] = None,
    highlight_club_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Lấy dữ liệu xem lại (Replay) toàn bộ 1 giải đấu trong O(1) — chỉ đọc duy nhất
    1 bản ghi CampaignStage (campaign_id, year, stage_key) và placements của đúng giải đó.
    Tránh tuyệt đối việc quét lại các năm khác gây nghẽn ở save nhiều thập kỷ.
    """
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    target_year = int(year or campaign.current_year)
    regional_keys = ('open_qualifier', 'kickoff', 'oq_stage1', 'stage1', 'ewc_qualifier', 'oq_stage2', 'stage2')
    is_regional = stage_key in regional_keys

    clubs_cache = {c.id: c for c in Club.query.options(joinedload(Club.region)).all()}

    eff_region = region_slug.lower() if region_slug else None
    if is_regional:
        if not eff_region and highlight_club_id and highlight_club_id in clubs_cache:
            hc = clubs_cache[highlight_club_id]
            eff_region = hc.region.slug if hc.region else 'pacific'
        if eff_region not in ('pacific', 'americas', 'emea', 'china'):
            eff_region = 'pacific'
    else:
        eff_region = None

    stage = (
        CampaignStage.query
        .filter_by(campaign_id=campaign_id, year=target_year, stage_key=stage_key)
        .first()
    )

    data: Dict[str, Any] = {}
    if stage and stage.stage_data:
        try:
            data = json.loads(stage.stage_data)
        except Exception:
            data = {}

    def _club_summary(tid: Optional[int], fallback_obj: Any = None) -> Dict[str, Any]:
        c = clubs_cache.get(tid) if tid else None
        if c:
            return {
                'id': c.id,
                'name': c.name,
                'short_code': c.short_code,
                'logo_url': c.logo_url,
                'region_slug': c.region.slug if c.region else '',
            }
        if isinstance(fallback_obj, dict):
            return {
                'id': fallback_obj.get('id') or tid,
                'name': fallback_obj.get('name') or 'TBD',
                'short_code': fallback_obj.get('short_code') or 'TBD',
                'logo_url': fallback_obj.get('logo_url') or '',
                'region_slug': fallback_obj.get('region') or '',
            }
        return {'id': tid, 'name': 'TBD', 'short_code': 'TBD', 'logo_url': '', 'region_slug': ''}

    # 1. Trích xuất toàn bộ trận đấu theo từng phần (Group/Swiss/Playoffs)
    extracted = _iter_matches_from_stage_json(data, target_region=eff_region if is_regional else None)
    sections_map: Dict[str, List[Dict[str, Any]]] = {}
    total_completed_matches = 0

    for idx, (sec_label, _r_slug, m) in enumerate(extracted, start=1):
        ta_obj = m.get('team_a') if isinstance(m.get('team_a'), dict) else None
        tb_obj = m.get('team_b') if isinstance(m.get('team_b'), dict) else None
        ta_id = m.get('team_a_id') or (ta_obj.get('id') if ta_obj else None)
        tb_id = m.get('team_b_id') or (tb_obj.get('id') if tb_obj else None)
        w_id = m.get('winner_id')
        status = m.get('status') or ('completed' if w_id else 'pending')
        if status == 'completed' or w_id:
            total_completed_matches += 1

        raw_maps = m.get('maps') or []
        clean_maps = []
        if isinstance(raw_maps, list):
            for mp_i, mp in enumerate(raw_maps, start=1):
                if isinstance(mp, dict):
                    clean_maps.append({
                        'map_number': mp.get('map_number', mp_i),
                        'map_name': mp.get('map_name') or mp.get('name') or f"Map {mp_i}",
                        'team_a_score': mp.get('team_a_score', 0),
                        'team_b_score': mp.get('team_b_score', 0),
                    })

        round_lbl = m.get('round_name') or m.get('round_type') or f"Vòng {m.get('round', idx)}"
        match_item = {
            'match_code': m.get('match_code') or m.get('id') or f"M{idx}",
            'round_name': round_lbl,
            'bo': m.get('bo') or (5 if 'grand' in str(round_lbl).lower() else 3),
            'status': status,
            'team_a': _club_summary(ta_id, ta_obj),
            'team_b': _club_summary(tb_id, tb_obj),
            'score_a': m.get('team_a_score', 0),
            'score_b': m.get('team_b_score', 0),
            'winner_id': w_id,
            'maps': clean_maps,
            'involves_highlight': bool(highlight_club_id and highlight_club_id in (ta_id, tb_id)),
        }
        sections_map.setdefault(sec_label, []).append(match_item)

    sections = [{'section_name': k, 'matches': v} for k, v in sections_map.items()]

    # 2. Bảng xếp hạng & Tiền thưởng chung cuộc
    pl_q = CampaignStagePlacement.query.filter_by(
        campaign_id=campaign_id, year=target_year, stage_key=stage_key
    )
    if eff_region:
        pl_q = pl_q.filter_by(region_slug=eff_region)
    placements = pl_q.order_by(CampaignStagePlacement.rank.asc(), CampaignStagePlacement.matches_won.desc()).all()

    standings = []
    for p in placements:
        d = p.to_dict()
        d['is_highlight'] = bool(highlight_club_id and p.club_id == highlight_club_id)
        standings.append(d)

    # Fallback đọc thẳng standings từ stage_data nếu giải chưa confirmed vào CampaignStagePlacement
    if not standings:
        raw_standings = []
        if is_regional:
            reg_src = (data.get('regional_results') or data.get('regions') or {}).get(eff_region, {})
            raw_standings = reg_src.get('standings') or reg_src.get('swiss_standings') or []
        else:
            raw_standings = (data.get('result') or {}).get('final_standings') or (data.get('result') or {}).get('standings') or []

        for r_idx, s in enumerate(raw_standings, start=1):
            t_obj = s.get('team') if isinstance(s.get('team'), dict) else None
            cid = s.get('club_id') or (t_obj.get('id') if t_obj else None)
            rk = s.get('rank') or r_idx
            pm = get_stage_prize_money(stage_key, rk)
            cp = 0 if not getattr(Config, 'ENABLE_CHAMPIONSHIP_POINTS', True) else get_stage_points(stage_key if stage_key not in ('stage1', 'stage2') else f"{stage_key}_playoffs", rank=rk)
            standings.append({
                'club_id': cid,
                'club': _club_summary(cid, t_obj),
                'rank': rk,
                'rank_display': _get_rank_display(rk, stage_key=stage_key),
                'elimination_stage': s.get('elimination_stage') or '-',
                'matches_won': s.get('matches_won', s.get('wins', 0)),
                'matches_lost': s.get('matches_lost', s.get('losses', 0)),
                'stage_points_earned': cp,
                'prize_money': pm,
                'prize_money_display': format_usd(pm),
                'is_highlight': bool(highlight_club_id and cid == highlight_club_id),
            })

    hosts = get_season_hosts(campaign_id, target_year)
    host_city = (data.get('host_city') or {}).get('city_name') or (hosts.get(stage_key) or {}).get('city_name')
    stage_display = (stage.stage_name if stage else None) or stage_key.upper()
    if eff_region:
        stage_display = f"{stage_display} · {eff_region.upper()}"

    prize_pool = get_stage_total_prize_pool(stage_key)
    reg_param = f"&region={eff_region}" if eff_region else ""

    from services.player_service import get_stage_participants_rosters
    try:
        participants_rosters = get_stage_participants_rosters(
            campaign_id=campaign_id,
            stage_key=stage_key,
            year=target_year,
            region_slug=eff_region,
            stage_data_dict=data,
        )
    except Exception:
        participants_rosters = {"teams": [], "total_teams": 0, "is_historical_snapshot": False}

    return {
        'campaign_id': campaign_id,
        'stage_key': stage_key,
        'stage_name': stage_display,
        'year': target_year,
        'status': stage.status if stage else 'pending',
        'is_regional': is_regional,
        'region_slug': eff_region,
        'available_regions': ['pacific', 'americas', 'emea', 'china'] if is_regional else [],
        'host_city': host_city,
        'prize_pool': prize_pool,
        'prize_pool_display': format_usd(prize_pool),
        'full_bracket_url': f"/campaign/{campaign_id}/stage/{stage_key}?year={target_year}{reg_param}",
        'total_matches': len(extracted),
        'completed_matches': total_completed_matches,
        'standings': standings,
        'sections': sections,
        'participants_rosters': participants_rosters,
    }


    STAGE_CHRONOLOGICAL_ORDER_ALIAS = STAGE_CHRONOLOGICAL_ORDER


def _extract_match_club_id(m: Dict[str, Any], side: str) -> Optional[int]:
    """Extract team_a_id or team_b_id uniformly from flat or nested match dicts."""
    val = m.get(f'team_{side}_id')
    if val is None and isinstance(m.get(f'team_{side}'), dict):
        nested = m[f'team_{side}']
        val = nested.get('id') if nested.get('id') is not None else nested.get('club_id')
    try:
        return int(val) if val is not None else None
    except (TypeError, ValueError):
        return None


def _encode_maps_summary(maps_raw: Any) -> str:
    """Serialize compact map score tuples JSON (or fallback string) within 255 chars."""
    if not isinstance(maps_raw, list) or not maps_raw:
        return ''
    encoded: List[List[Any]] = []
    for mp in maps_raw:
        if not isinstance(mp, dict):
            continue
        sa = mp.get('team_a_score', mp.get('score_a', mp.get('a')))
        sb = mp.get('team_b_score', mp.get('score_b', mp.get('b')))
        if sa is None or sb is None:
            continue
        try:
            sa_i, sb_i = int(sa), int(sb)
        except (TypeError, ValueError):
            continue
        mname = str(mp.get('map_name') or mp.get('map') or '').strip()[:24]
        encoded.append([mname, sa_i, sb_i])
    if not encoded:
        return ''
    payload = json.dumps(encoded, ensure_ascii=False, separators=(',', ':'))
    while len(payload) > 250 and len(encoded) > 1:
        # Trim map names before dropping scores if unusually long
        encoded = [['', item[1], item[2]] for item in encoded]
        payload = json.dumps(encoded, ensure_ascii=False, separators=(',', ':'))
        if len(payload) > 250:
            encoded.pop()
            payload = json.dumps(encoded, ensure_ascii=False, separators=(',', ':'))
    return payload[:255]


def _format_maps_for_orientation(
    raw_summary: Optional[str],
    flip: bool = False,
) -> Tuple[str, int, int, List[Dict[str, Any]]]:
    """Return display maps summary, round counters, and structured map list aligned to perspective."""
    if not raw_summary:
        return '', 0, 0, []
    try:
        parsed = json.loads(raw_summary)
    except Exception:
        return str(raw_summary), 0, 0, []

    if not isinstance(parsed, list):
        return str(raw_summary), 0, 0, []

    parts: List[str] = []
    maps_list: List[Dict[str, Any]] = []
    rounds_for = 0
    rounds_against = 0
    for idx, item in enumerate(parsed, start=1):
        if not isinstance(item, list) or len(item) < 3:
            continue
        mname, sa, sb = str(item[0] or ''), int(item[1]), int(item[2])
        s_for, s_against = (sb, sa) if flip else (sa, sb)
        rounds_for += s_for
        rounds_against += s_against
        parts.append(f"{mname} {s_for}-{s_against}" if mname else f"{s_for}-{s_against}")
        maps_list.append({
            'map_number': idx,
            'map_name': mname or f"Map {idx}",
            'score_a': s_for,
            'score_b': s_against,
            'winner_side': 'a' if s_for > s_against else ('b' if s_against > s_for else 'd'),
        })
    return ', '.join(parts), rounds_for, rounds_against, maps_list


def _load_campaign_club_player_pools(campaign_id: int) -> Tuple[Dict[int, List[Dict[str, Any]]], Dict[int, Dict[str, Any]]]:
    """Load starter/roster pools per club and lookup by player_id once for batch MVP assignment."""
    starters_by_club: Dict[int, List[Dict[str, Any]]] = {}
    all_by_club: Dict[int, List[Dict[str, Any]]] = {}
    by_player_id: Dict[int, Dict[str, Any]] = {}
    rows = (
        CampaignPlayer.query
        .filter_by(campaign_id=campaign_id, status='active')
        .order_by(CampaignPlayer.id.asc())
        .all()
    )
    for p in rows:
        pd = {
            'id': p.id,
            'ign': p.ign,
            'club_id': p.club_id,
            'roster_slot': p.roster_slot,
            'bonus_rating': p.bonus_rating or 0,
            'primary_role': p.primary_role,
            'is_flex': bool(p.is_flex or p.primary_role == 'Flex'),
        }
        by_player_id[p.id] = pd
        if p.club_id:
            all_by_club.setdefault(p.club_id, []).append(pd)
            if p.roster_slot == 'starter':
                starters_by_club.setdefault(p.club_id, []).append(pd)
    # Fallback to full active club list if starters missing
    for cid, plist in all_by_club.items():
        if cid not in starters_by_club or not starters_by_club[cid]:
            starters_by_club[cid] = plist
    return starters_by_club, by_player_id


def _is_stage_or_region_locked(
    stage: Optional[CampaignStage],
    region_slug: Optional[str],
    data: Optional[Dict[str, Any]],
) -> bool:
    if not stage:
        return True
    if stage.status == 'completed' or getattr(stage, 'player_merits_applied', False):
        return True
    if isinstance(data, dict):
        if data.get('is_confirmed'):
            return True
        if region_slug:
            for reg_key in ('regional_results', 'regions'):
                reg_map = data.get(reg_key)
                if isinstance(reg_map, dict):
                    reg_d = reg_map.get(region_slug)
                    if isinstance(reg_d, dict) and reg_d.get('is_confirmed'):
                        return True
    return False


def _find_stage_match_dict(
    data: Dict[str, Any],
    match_key: str,
    region_slug: Optional[str] = None,
) -> Optional[Tuple[Optional[str], Dict[str, Any]]]:
    mk = str(match_key or '').strip()
    if not mk:
        return None
    for _, r_slug, m in _iter_matches_from_stage_json(data, target_region=region_slug or None):
        raw_mid = m.get('id') if m.get('id') is not None else m.get('match_id')
        if raw_mid is not None and str(raw_mid).strip() == mk:
            return r_slug, m
    if region_slug:
        for _, r_slug, m in _iter_matches_from_stage_json(data):
            raw_mid = m.get('id') if m.get('id') is not None else m.get('match_id')
            if raw_mid is not None and str(raw_mid).strip() == mk:
                return r_slug, m
    return None


def sync_stage_match_records(
    campaign_id: int,
    stage: CampaignStage,
    parsed_data: Optional[Dict[str, Any]] = None,
) -> int:
    """Idempotently synchronize completed matches from one CampaignStage into CampaignMatchRecord,
    auto-assigning valid Match MVP (winner) & Losing MVP/SVP (loser) when absent or invalidated.
    """
    if not stage or stage.stage_key not in COMPETITIVE_STAGE_KEYS:
        return 0

    # Flush pending stage_data edits first so before_update bumps data_version accurately
    if stage in db.session and db.inspect(stage).attrs.stage_data.history.has_changes():
        db.session.flush()

    if parsed_data is not None:
        data = parsed_data
    elif stage.stage_data:
        try:
            data = json.loads(stage.stage_data)
        except Exception:
            data = {}
    else:
        data = {}

    if not isinstance(data, dict):
        data = {}

    campaign = db.session.get(Campaign, campaign_id)
    is_current_year = bool(campaign and stage.year == campaign.current_year)
    mvp_override = _mvp_override_var.get()

    pools_loaded = False
    starters_by_club: Dict[int, List[Dict[str, Any]]] = {}
    players_by_id: Dict[int, Dict[str, Any]] = {}

    def _ensure_pools():
        nonlocal pools_loaded, starters_by_club, players_by_id
        if not pools_loaded:
            starters_by_club, players_by_id = _load_campaign_club_player_pools(campaign_id)
            pools_loaded = True

    stage_data_dirty = False
    extracted_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
    stage_name = (stage.stage_name or stage.stage_key.upper())[:100]

    for idx, (sec_label, r_slug, m) in enumerate(_iter_matches_from_stage_json(data)):
        if not isinstance(m, dict) or m.get('status') != 'completed':
            continue
        ta_id = _extract_match_club_id(m, 'a')
        tb_id = _extract_match_club_id(m, 'b')
        if not ta_id or not tb_id or ta_id == tb_id:
            continue

        raw_sa = m.get('team_a_score') if m.get('team_a_score') is not None else (m.get('score_a') or 0)
        raw_sb = m.get('team_b_score') if m.get('team_b_score') is not None else (m.get('score_b') or 0)
        sa = int(raw_sa)
        sb = int(raw_sb)

        raw_winner = m.get('winner_id')
        try:
            winner_id = int(raw_winner) if raw_winner is not None else None
        except (TypeError, ValueError):
            winner_id = None
        if winner_id is None:
            if sa > sb:
                winner_id = ta_id
            elif sb > sa:
                winner_id = tb_id

        r_slug_norm = (r_slug or '').strip().lower()[:30]
        raw_mid = m.get('id') if m.get('id') is not None else m.get('match_id')
        match_key = str(raw_mid)[:80] if raw_mid is not None else f"{sec_label}:{idx}"[:80]

        # Resolve / repair Match MVP (winner) & Losing MVP/SVP (loser)
        if winner_id in (ta_id, tb_id):
            loser_id = tb_id if winner_id == ta_id else ta_id
            win_score = sa if winner_id == ta_id else sb
            lose_score = sb if winner_id == ta_id else sa

            cur_mvp_id = _safe_int_or_none(m.get('mvp_player_id'))
            cur_mvp_ign = str(m.get('mvp_ign') or '').strip()[:60] or None
            cur_svp_id = _safe_int_or_none(m.get('svp_player_id'))
            cur_svp_ign = str(m.get('svp_ign') or '').strip()[:60] or None

            override_matches = (
                mvp_override is not None
                and mvp_override.get('match_key') == match_key
            )
            if override_matches and mvp_override.get('force_reroll_mvp'):
                cur_mvp_id = None
                cur_mvp_ign = None
                cur_svp_id = None
                cur_svp_ign = None

            if override_matches:
                _ensure_pools()
                exp_mvp = mvp_override.get('mvp_player_id')
                if exp_mvp is None:
                    exp_mvp = mvp_override.get('team_a_mvp_id') if winner_id == ta_id else mvp_override.get('team_b_mvp_id')
                exp_svp = mvp_override.get('svp_player_id')
                if exp_svp is None:
                    exp_svp = mvp_override.get('team_b_mvp_id') if winner_id == ta_id else mvp_override.get('team_a_mvp_id')

                if exp_mvp is not None and exp_mvp in players_by_id and players_by_id[exp_mvp]['club_id'] == winner_id:
                    if cur_mvp_id != exp_mvp or cur_mvp_ign != players_by_id[exp_mvp]['ign']:
                        cur_mvp_id = exp_mvp
                        cur_mvp_ign = players_by_id[exp_mvp]['ign'][:60]
                        m['mvp_player_id'] = cur_mvp_id
                        m['mvp_ign'] = cur_mvp_ign
                        stage_data_dirty = True

                if exp_svp is not None and exp_svp in players_by_id and players_by_id[exp_svp]['club_id'] == loser_id:
                    if cur_svp_id != exp_svp or cur_svp_ign != players_by_id[exp_svp]['ign']:
                        cur_svp_id = exp_svp
                        cur_svp_ign = players_by_id[exp_svp]['ign'][:60]
                        m['svp_player_id'] = cur_svp_id
                        m['svp_ign'] = cur_svp_ign
                        stage_data_dirty = True

            # Validate active club ownership if match happened in the active campaign year (catches flipped scores)
            if is_current_year and (cur_mvp_id is not None or cur_svp_id is not None):
                _ensure_pools()
                if cur_mvp_id is not None:
                    p_m = players_by_id.get(cur_mvp_id)
                    if p_m and p_m['club_id'] == loser_id:
                        cur_mvp_id = None
                        cur_mvp_ign = None
                if cur_svp_id is not None:
                    p_s = players_by_id.get(cur_svp_id)
                    if p_s and p_s['club_id'] == winner_id:
                        cur_svp_id = None
                        cur_svp_ign = None

            if cur_mvp_id is None or cur_svp_id is None:
                _ensure_pools()
                from engine.player_engine import pick_match_mvp_and_svp
                seed_val = f"{campaign_id}:{stage.year}:{stage.stage_key}:{match_key}:{winner_id}:{sa}-{sb}"
                if override_matches and mvp_override.get('force_reroll_mvp'):
                    rng_pick = random.Random()
                else:
                    rng_pick = random.Random(seed_val)
                auto_mvp, auto_svp = pick_match_mvp_and_svp(
                    starters_by_club.get(winner_id, []),
                    starters_by_club.get(loser_id, []),
                    score_win=win_score,
                    score_lose=lose_score,
                    rng=rng_pick,
                )
                if cur_mvp_id is None and auto_mvp:
                    cur_mvp_id = auto_mvp['id']
                    cur_mvp_ign = auto_mvp['ign'][:60]
                    m['mvp_player_id'] = cur_mvp_id
                    m['mvp_ign'] = cur_mvp_ign
                    stage_data_dirty = True
                if cur_svp_id is None and auto_svp:
                    cur_svp_id = auto_svp['id']
                    cur_svp_ign = auto_svp['ign'][:60]
                    m['svp_player_id'] = cur_svp_id
                    m['svp_ign'] = cur_svp_ign
                    stage_data_dirty = True
            elif not cur_mvp_ign or not cur_svp_ign:
                _ensure_pools()
                if cur_mvp_id and not cur_mvp_ign and cur_mvp_id in players_by_id:
                    cur_mvp_ign = players_by_id[cur_mvp_id]['ign'][:60]
                    m['mvp_ign'] = cur_mvp_ign
                    stage_data_dirty = True
                if cur_svp_id and not cur_svp_ign and cur_svp_id in players_by_id:
                    cur_svp_ign = players_by_id[cur_svp_id]['ign'][:60]
                    m['svp_ign'] = cur_svp_ign
                    stage_data_dirty = True
        else:
            cur_mvp_id, cur_mvp_ign, cur_svp_id, cur_svp_ign = None, None, None, None

        round_name = str(m.get('round_name') or m.get('label') or sec_label or '').strip()[:120]
        try:
            m_order = int(m.get('match_order') or idx)
        except (TypeError, ValueError):
            m_order = idx

        extracted_map[(r_slug_norm, match_key)] = {
            'stage_name': stage_name,
            'round_name': round_name,
            'match_order': m_order,
            'pair_low_id': min(ta_id, tb_id),
            'pair_high_id': max(ta_id, tb_id),
            'team_a_id': ta_id,
            'team_b_id': tb_id,
            'score_a': sa,
            'score_b': sb,
            'winner_id': winner_id,
            'maps_summary': _encode_maps_summary(m.get('maps')),
            'mvp_player_id': cur_mvp_id,
            'mvp_ign': cur_mvp_ign,
            'svp_player_id': cur_svp_id,
            'svp_ign': cur_svp_ign,
        }

    if stage_data_dirty:
        stage.stage_data = json.dumps(data)
        db.session.flush()

    existing_rows = CampaignMatchRecord.query.filter_by(
        campaign_id=campaign_id,
        year=stage.year,
        stage_key=stage.stage_key,
    ).all()
    existing_by_key = {(r.region_slug or '', r.match_key): r for r in existing_rows}

    changes = 0
    for key, payload in extracted_map.items():
        r_slug_norm, match_key = key
        rec = existing_by_key.get(key)
        if rec is None:
            db.session.add(CampaignMatchRecord(
                campaign_id=campaign_id,
                year=stage.year,
                stage_key=stage.stage_key,
                region_slug=r_slug_norm,
                match_key=match_key,
                **payload,
            ))
            changes += 1
        else:
            dirty = False
            for field, new_val in payload.items():
                if getattr(rec, field) != new_val:
                    setattr(rec, field, new_val)
                    dirty = True
            if dirty:
                changes += 1

    for key, old_rec in existing_by_key.items():
        if key not in extracted_map:
            db.session.delete(old_rec)
            changes += 1

    current_dv = stage.data_version or 1
    if stage.data_version is None:
        stage.data_version = current_dv
    if stage.h2h_synced_version != current_dv:
        stage.h2h_synced_version = current_dv
        changes += 1

    if changes > 0:
        db.session.flush()
    return changes


def sync_match_mvps_after_mutation(campaign_id: int, stage_key: str, year: Optional[int] = None) -> int:
    """Sync stage match records & auto-assign MVP/SVP immediately after any match simulation or manual entry."""
    stage = get_stage_record(campaign_id, stage_key, year=year)
    if not stage:
        return 0
    changes = sync_stage_match_records(campaign_id, stage)
    db.session.commit()
    return changes


def get_match_mvp_context(
    campaign_id: int,
    team_a_id: int,
    team_b_id: int,
    stage_key: Optional[str] = None,
    year: Optional[int] = None,
    region_slug: Optional[str] = None,
    match_key: Optional[str] = None,
) -> Dict[str, Any]:
    """Return 5 starters per side plus current match status & MVP/SVP assignment for the Match Modal UI."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    ta_id = int(team_a_id)
    tb_id = int(team_b_id)
    starters_by_club, _ = _load_campaign_club_player_pools(campaign_id)

    status = 'pending'
    winner_id = None
    loser_id = None
    is_locked = False
    mvp_player_id = None
    mvp_ign = None
    svp_player_id = None
    svp_ign = None

    target_year = _safe_int_or_none(year) or campaign.current_year
    if stage_key and stage_key in COMPETITIVE_STAGE_KEYS:
        stage = get_stage_record(campaign_id, stage_key, year=target_year)
        if stage and stage.stage_data:
            try:
                data = json.loads(stage.stage_data)
            except Exception:
                data = {}
            if isinstance(data, dict):
                is_locked = _is_stage_or_region_locked(stage, region_slug, data)
                found = _find_stage_match_dict(data, match_key or '', region_slug=region_slug)
                if found:
                    _, m = found
                    if m.get('status') == 'completed':
                        # Ensure auto-MVP was assigned if stage was previously simulated before MVP feature
                        if m.get('mvp_player_id') is None or m.get('svp_player_id') is None:
                            sync_stage_match_records(campaign_id, stage, parsed_data=data)
                            db.session.commit()
                        status = 'completed'
                        winner_id = _safe_int_or_none(m.get('winner_id'))
                        if winner_id is None:
                            sa = int(m.get('team_a_score', m.get('score_a', 0)) or 0)
                            sb = int(m.get('team_b_score', m.get('score_b', 0)) or 0)
                            winner_id = ta_id if sa > sb else (tb_id if sb > sa else None)
                        if winner_id in (ta_id, tb_id):
                            loser_id = tb_id if winner_id == ta_id else ta_id
                        mvp_player_id = _safe_int_or_none(m.get('mvp_player_id'))
                        mvp_ign = m.get('mvp_ign')
                        svp_player_id = _safe_int_or_none(m.get('svp_player_id'))
                        svp_ign = m.get('svp_ign')

    return {
        'success': True,
        'campaign_id': campaign_id,
        'match_status': status,
        'winner_id': winner_id,
        'loser_id': loser_id,
        'is_locked': is_locked,
        'team_a_starters': starters_by_club.get(ta_id, []),
        'team_b_starters': starters_by_club.get(tb_id, []),
        'mvp_player_id': mvp_player_id,
        'mvp_ign': mvp_ign,
        'svp_player_id': svp_player_id,
        'svp_ign': svp_ign,
    }


def update_match_mvp_manual(
    campaign_id: int,
    stage_key: str,
    match_key: str,
    region_slug: Optional[str] = None,
    year: Optional[int] = None,
    mvp_player_id: Optional[int] = None,
    svp_player_id: Optional[int] = None,
    reroll: bool = False,
) -> Dict[str, Any]:
    """Manually set or re-roll Match MVP (Winner) and SVP/MVP Bại (Loser) for a completed unlocked match."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")
    if stage_key not in COMPETITIVE_STAGE_KEYS:
        raise ValueError("Chặng đấu không hợp lệ để cập nhật MVP")

    target_year = _safe_int_or_none(year) or campaign.current_year
    stage = get_stage_record(campaign_id, stage_key, year=target_year)
    if not stage or not stage.stage_data:
        raise ValueError("Không tìm thấy dữ liệu chặng đấu")

    data = json.loads(stage.stage_data)
    if _is_stage_or_region_locked(stage, region_slug, data):
        raise ValueError("Chặng hoặc khu vực này đã xác nhận khóa kết quả, không thể chỉnh MVP/SVP.")

    found = _find_stage_match_dict(data, match_key, region_slug=region_slug)
    if not found:
        raise ValueError("Không tìm thấy trận đấu trong chặng")

    _, m = found
    if m.get('status') != 'completed':
        raise ValueError("Trận đấu chưa hoàn tất nên chưa thể chốt MVP/SVP riêng.")

    ta_id = _extract_match_club_id(m, 'a')
    tb_id = _extract_match_club_id(m, 'b')
    winner_id = _safe_int_or_none(m.get('winner_id'))
    if winner_id is None and ta_id and tb_id:
        sa = int(m.get('team_a_score', m.get('score_a', 0)) or 0)
        sb = int(m.get('team_b_score', m.get('score_b', 0)) or 0)
        winner_id = ta_id if sa > sb else (tb_id if sb > sa else None)
    if winner_id not in (ta_id, tb_id):
        raise ValueError("Không xác định được đội thắng/thua cho trận này.")
    loser_id = tb_id if winner_id == ta_id else ta_id

    starters_by_club, players_by_id = _load_campaign_club_player_pools(campaign_id)

    if reroll:
        from engine.player_engine import pick_match_mvp_and_svp
        sa = int(m.get('team_a_score', m.get('score_a', 0)) or 0)
        sb = int(m.get('team_b_score', m.get('score_b', 0)) or 0)
        auto_mvp, auto_svp = pick_match_mvp_and_svp(
            starters_by_club.get(winner_id, []),
            starters_by_club.get(loser_id, []),
            score_win=(sa if winner_id == ta_id else sb),
            score_lose=(sb if winner_id == ta_id else sa),
        )
        if auto_mvp:
            m['mvp_player_id'] = auto_mvp['id']
            m['mvp_ign'] = auto_mvp['ign'][:60]
        if auto_svp:
            m['svp_player_id'] = auto_svp['id']
            m['svp_ign'] = auto_svp['ign'][:60]
    else:
        if mvp_player_id is not None:
            pid = _safe_int_or_none(mvp_player_id)
            p_m = players_by_id.get(pid) if pid else None
            if not p_m or p_m['club_id'] != winner_id:
                raise ValueError("Match MVP bắt buộc phải thuộc đội thắng trận!")
            m['mvp_player_id'] = p_m['id']
            m['mvp_ign'] = p_m['ign'][:60]
        if svp_player_id is not None:
            pid = _safe_int_or_none(svp_player_id)
            p_s = players_by_id.get(pid) if pid else None
            if not p_s or p_s['club_id'] != loser_id:
                raise ValueError("MVP Bại (SVP) bắt buộc phải thuộc đội thua trận!")
            m['svp_player_id'] = p_s['id']
            m['svp_ign'] = p_s['ign'][:60]

    stage.stage_data = json.dumps(data)
    sync_stage_match_records(campaign_id, stage, parsed_data=data)
    db.session.commit()
    return {
        'success': True,
        'mvp_player_id': m.get('mvp_player_id'),
        'mvp_ign': m.get('mvp_ign'),
        'svp_player_id': m.get('svp_player_id'),
        'svp_ign': m.get('svp_ign'),
    }


def backfill_stage_match_records_if_needed(campaign_id: int) -> int:
    """Sync ONLY dirty/unindexed stages where data_version != h2h_synced_version (O(1) when steady)."""
    dirty_stage_ids = [
        row[0]
        for row in db.session.query(CampaignStage.id)
        .filter(
            CampaignStage.campaign_id == campaign_id,
            CampaignStage.stage_key.in_(tuple(COMPETITIVE_STAGE_KEYS) + ('major',)),
            CampaignStage.stage_data.isnot(None),
            db.or_(
                CampaignStage.h2h_synced_version.is_(None),
                CampaignStage.data_version.is_(None),
                CampaignStage.h2h_synced_version != CampaignStage.data_version,
            ),
        )
        .all()
    ]
    if not dirty_stage_ids:
        return 0

    stages_to_sync = CampaignStage.query.filter(CampaignStage.id.in_(dirty_stage_ids)).all()
    total_changes = 0
    for st in stages_to_sync:
        total_changes += sync_stage_match_records(campaign_id, st)
    if total_changes > 0:
        db.session.commit()
    return len(stages_to_sync)


def get_head_to_head_history(
    campaign_id: int,
    team_a_id: int,
    team_b_id: int,
    exclude_match_key: Optional[str] = None,
    exclude_year: Optional[int] = None,
    exclude_stage_key: Optional[str] = None,
    exclude_region_slug: Optional[str] = None,
    limit: Optional[int] = 15,
) -> Dict[str, Any]:
    """Return instant O(log N + H2H_count) indexed head-to-head series & history between two clubs."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    ta_id = int(team_a_id)
    tb_id = int(team_b_id)
    clubs = {c.id: c for c in Club.query.filter(Club.id.in_([ta_id, tb_id])).all()}
    club_a = clubs.get(ta_id)
    club_b = clubs.get(tb_id)
    if not club_a or not club_b:
        raise ValueError("One or both clubs not found")

    def _club_summary(c: Club) -> Dict[str, Any]:
        return {
            'id': c.id,
            'name': c.name,
            'short_code': c.short_code,
            'region': c.region.name if c.region else '',
            'logo_url': c.logo_url,
        }

    # Sync only stages whose data_version moved ahead of h2h_synced_version
    backfill_stage_match_records_if_needed(campaign_id)

    pair_low = min(ta_id, tb_id)
    pair_high = max(ta_id, tb_id)
    rows = (
        CampaignMatchRecord.query
        .filter_by(campaign_id=campaign_id, pair_low_id=pair_low, pair_high_id=pair_high)
        .all()
    )

    ex_key = str(exclude_match_key).strip() if exclude_match_key else None
    ex_stage = (exclude_stage_key or '').strip() or None
    ex_region = (exclude_region_slug or '').strip().lower() if exclude_region_slug else None
    try:
        ex_year_i = int(exclude_year) if exclude_year is not None and str(exclude_year).strip() != '' else None
    except (TypeError, ValueError):
        ex_year_i = None

    filtered_rows: List[CampaignMatchRecord] = []
    for r in rows:
        if ex_key and r.match_key == ex_key:
            same_stage = (ex_stage is None or r.stage_key == ex_stage)
            same_year = (ex_year_i is None or r.year == ex_year_i)
            same_region = (ex_region is None or not r.region_slug or r.region_slug == ex_region)
            if same_stage and same_year and same_region:
                continue
        filtered_rows.append(r)

    filtered_rows.sort(
        key=lambda r: (
            r.year or 0,
            STAGE_CHRONOLOGICAL_ORDER.get(r.stage_key, 0),
            r.match_order or 0,
            r.id or 0,
        ),
        reverse=True,
    )

    team_a_wins = 0
    team_b_wins = 0
    team_a_maps = 0
    team_b_maps = 0
    team_a_rounds = 0
    team_b_rounds = 0
    intl_a_wins = 0
    intl_b_wins = 0
    reg_a_wins = 0
    reg_b_wins = 0
    years_seen = set()
    matches_out: List[Dict[str, Any]] = []
    recent_form_for_a: List[str] = []

    eff_limit = None
    if limit is not None and int(limit) > 0:
        eff_limit = min(int(limit), 200)

    international_stages = {'major', 'master', 'gauntlet', 'ewc', 'champion'}

    for idx, r in enumerate(filtered_rows):
        flip = (r.team_a_id != ta_id)
        score_for = r.score_b if flip else r.score_a
        score_against = r.score_a if flip else r.score_b
        team_a_maps += score_for
        team_b_maps += score_against
        if r.year:
            years_seen.add(r.year)

        won_by_a = (r.winner_id == ta_id) if r.winner_id else (score_for > score_against)
        won_by_b = (r.winner_id == tb_id) if r.winner_id else (score_against > score_for)
        is_intl = r.stage_key in international_stages
        if won_by_a:
            team_a_wins += 1
            if is_intl:
                intl_a_wins += 1
            else:
                reg_a_wins += 1
        elif won_by_b:
            team_b_wins += 1
            if is_intl:
                intl_b_wins += 1
            else:
                reg_b_wins += 1

        maps_text, r_for, r_against, maps_list = _format_maps_for_orientation(r.maps_summary, flip=flip)
        team_a_rounds += r_for
        team_b_rounds += r_against

        if idx < 5:
            recent_form_for_a.append('W' if won_by_a else ('L' if won_by_b else 'D'))

        if eff_limit is None or idx < eff_limit:
            matches_out.append({
                'year': r.year,
                'stage_key': r.stage_key,
                'stage_name': r.stage_name,
                'region_slug': r.region_slug or None,
                'is_international': is_intl,
                'match_key': r.match_key,
                'round_name': r.round_name or '',
                'team_a_id': ta_id,
                'team_b_id': tb_id,
                'score_a': score_for,
                'score_b': score_against,
                'winner_id': r.winner_id,
                'won_by_a': won_by_a,
                'maps_summary': maps_text,
                'maps_list': maps_list,
                'rounds_a': r_for,
                'rounds_b': r_against,
                'round_diff': r_for - r_against,
                'mvp_player_id': r.mvp_player_id,
                'mvp_ign': r.mvp_ign,
                'svp_player_id': r.svp_player_id,
                'svp_ign': r.svp_ign,
            })

    total_matches = len(filtered_rows)
    streak_text = 'Chưa có chuỗi đối đầu'
    if filtered_rows:
        first_winner = filtered_rows[0].winner_id
        if first_winner in (ta_id, tb_id):
            streak_len = 0
            for r in filtered_rows:
                if r.winner_id == first_winner:
                    streak_len += 1
                else:
                    break
            streak_club = club_a if first_winner == ta_id else club_b
            streak_text = f"{streak_club.short_code} thắng {streak_len} trận liên tiếp"

    a_winrate = round((team_a_wins / total_matches) * 100.0, 1) if total_matches > 0 else 50.0
    return {
        'success': True,
        'campaign_id': campaign_id,
        'team_a': _club_summary(club_a),
        'team_b': _club_summary(club_b),
        'summary': {
            'total_matches': total_matches,
            'team_a_wins': team_a_wins,
            'team_b_wins': team_b_wins,
            'team_a_maps': team_a_maps,
            'team_b_maps': team_b_maps,
            'team_a_rounds': team_a_rounds,
            'team_b_rounds': team_b_rounds,
            'international_a_wins': intl_a_wins,
            'international_b_wins': intl_b_wins,
            'regional_a_wins': reg_a_wins,
            'regional_b_wins': reg_b_wins,
            'available_years': sorted(years_seen, reverse=True),
            'team_a_winrate': a_winrate,
            'streak_text': streak_text,
            'recent_form': recent_form_for_a,
        },
        'matches': matches_out,
        'is_full_history': eff_limit is None or len(matches_out) >= total_matches,
    }
