"""
services/campaign_export_service.py — Xuất & Nạp Save Game (Export / Import Save JSON).

Cho phép người chơi:
1. Tải toàn bộ tiến trình chiến dịch (Campaign) về máy tính cá nhân dưới dạng file .json.
2. Tải file .json lên để khôi phục lại nguyên vẹn 100% chiến dịch (kể cả khi đổi máy,
   hoặc khi cơ sở dữ liệu trên máy chủ Render bị reset).
"""

import json
from datetime import datetime, timezone
from typing import Dict, Any, Optional
from config import Config
from models import (
    db, Club, Campaign, CampaignClubState, CampaignStage,
    CampaignSeason, CampaignStagePlacement, CampaignPartnershipReview,
    CampaignPlayer, CampaignPlayerTeamStint, CampaignPlayerPlacement,
    CampaignPlayerEvent, CampaignTransferLog, CampaignStoryline,
)


def export_campaign_save(campaign_id: int) -> Dict[str, Any]:
    """Export an entire campaign (v3.0 VCT 2026 format) into a JSON-serializable dictionary."""
    campaign = db.session.get(Campaign, campaign_id)
    if not campaign:
        raise ValueError(f"Không tìm thấy chiến dịch với ID {campaign_id}")
    if (campaign.schema_version or 1) < Config.CURRENT_CAMPAIGN_SCHEMA_VERSION:
        ver = campaign.schema_version or 1
        raise ValueError(
            f"Save chiến dịch phiên bản cũ (v{ver}.x) không tương thích với bản Cập Nhật Thể Thức VCT 2026 (v{Config.CURRENT_SAVE_FORMAT_VERSION})."
        )

    # 1. Campaign metadata
    camp_meta = {
        'name': campaign.name,
        'schema_version': campaign.schema_version or Config.CURRENT_CAMPAIGN_SCHEMA_VERSION,
        'current_year': campaign.current_year,
        'current_stage': campaign.current_stage,
        'status': campaign.status,
        'league_ratings': campaign.league_ratings or '{}',
        'season_hosts': campaign.season_hosts or '{}',
        'created_at': campaign.created_at.isoformat() if campaign.created_at else None,
        'updated_at': campaign.updated_at.isoformat() if campaign.updated_at else None,
    }

    # 2. Club states (mapped by club.short_code for database-agnostic resilience)
    club_states_data = []
    for cs in campaign.club_states:
        if not cs.club:
            continue
        club_states_data.append({
            'short_code': cs.club.short_code,
            'story_rating': cs.story_rating,
            'player_bonus': cs.player_bonus or 0,
            'salary_cap': cs.salary_cap or 1200,
            'owner_tier': cs.owner_tier if cs.owner_tier is not None else 2,
            'owner_archetype': cs.owner_archetype or 'Tổ chức Tầm trung',
            'media_rating': cs.media_rating if cs.media_rating is not None else 65,
            'cash_reserve': cs.cash_reserve if cs.cash_reserve is not None else 900,
            'last_revenue_k': cs.last_revenue_k or 0,
            'last_expense_k': cs.last_expense_k or 0,
            'last_net_k': cs.last_net_k or 0,
            'consecutive_deficit_years': cs.consecutive_deficit_years or 0,
            'form_modifier': cs.form_modifier,
            'championship_points': cs.championship_points,
            'is_partner': cs.is_partner,
            'stage_ranks': cs.stage_ranks or '{}',
            'regular_season_wins': cs.regular_season_wins,
            'map_differential': cs.map_differential,
            'round_differential': cs.round_differential,
            'team_elo': cs.team_elo,
            'power_score': cs.power_score,
            'power_rating': cs.power_rating,
            'previous_rank': cs.previous_rank,
            'win_streak': cs.win_streak,
        })

    # 3. Campaign Stages
    stages_data = []
    for st in campaign.stages:
        stages_data.append({
            'year': st.year,
            'stage_key': st.stage_key,
            'stage_name': st.stage_name,
            'status': st.status,
            'stage_data': st.stage_data or '{}',
            'player_merits_applied': bool(st.player_merits_applied),
            'created_at': st.created_at.isoformat() if st.created_at else None,
            'completed_at': st.completed_at.isoformat() if st.completed_at else None,
        })

    # 4. Campaign Placements
    placements_data = []
    for p in campaign.placements:
        if not p.club:
            continue
        placements_data.append({
            'year': p.year,
            'stage_key': p.stage_key,
            'tournament_name': p.tournament_name,
            'region_slug': p.region_slug,
            'club_short_code': p.club.short_code,
            'rank': p.rank,
            'rank_display': p.rank_display,
            'elimination_stage': p.elimination_stage,
            'stage_points_earned': p.stage_points_earned,
            'prize_money': p.prize_money or 0,
            'matches_won': p.matches_won,
            'matches_lost': p.matches_lost,
            'power_score_snapshot': p.power_score_snapshot,
            'power_rating_snapshot': p.power_rating_snapshot,
            'created_at': p.created_at.isoformat() if p.created_at else None,
        })

    # 5. Campaign Seasons (Annual summaries)
    seasons_data = []
    for s in campaign.seasons:
        seasons_data.append({
            'year': s.year,
            'master_winner_code': s.major_winner.short_code if s.major_winner else None,
            'gauntlet_winner_code': s.master_winner.short_code if s.master_winner else None,
            'major_winner_code': s.major_winner.short_code if s.major_winner else None,
            'ewc_winner_code': s.ewc_winner.short_code if s.ewc_winner else None,
            'champion_winner_code': s.champion_winner.short_code if s.champion_winner else None,
            'mvp_club_code': s.mvp_club.short_code if s.mvp_club else None,
            'recap_data': s.recap_data or '{}',
            'completed_at': s.completed_at.isoformat() if s.completed_at else None,
        })

    # 6. Partnership Reviews (2-year evaluation history)
    partnership_reviews_data = []
    for pr in getattr(campaign, 'partnership_reviews', []):
        partnership_reviews_data.append({
            'year': pr.year,
            'cycle_label': pr.cycle_label,
            'status': pr.status,
            'evaluation_data': pr.evaluation_data or '{}',
            'created_at': pr.created_at.isoformat() if pr.created_at else None,
            'committed_at': pr.committed_at.isoformat() if pr.committed_at else None,
        })

    # 7. Campaign Players (v2.0 Roster & Free Agent / Retired pool)
    players_data = []
    for pl in getattr(campaign, 'players', []):
        players_data.append({
            'source_player_id': pl.id,
            'club_short_code': pl.club.short_code if pl.club else None,
            'ign': pl.ign,
            'real_name': pl.real_name,
            'age': pl.age,
            'nationality': pl.nationality,
            'region_slug': pl.region_slug,
            'primary_role': pl.primary_role,
            'secondary_role': pl.secondary_role,
            'is_flex': bool(pl.is_flex),
            'is_igl': bool(pl.is_igl),
            'bonus_rating': pl.bonus_rating,
            'growth_points': int(pl.growth_points or 0),
            'warning_points': int(pl.warning_points or 0),
            'salary': pl.salary,
            'contract_years': int(pl.contract_years if pl.contract_years is not None else 1),
            'contract_start_year': pl.contract_start_year,
            'contract_end_year': pl.contract_end_year,
            'contract_type': pl.contract_type or 'standard',
            'buyout_fee': int(pl.buyout_fee or 0),
            'signing_bonus': int(pl.signing_bonus or 0),
            'salary_factor': float(pl.salary_factor if pl.salary_factor is not None else 1.0),
            'roster_slot': pl.roster_slot,
            'status': pl.status,
            'debut_year': pl.debut_year,
            'retired_year': pl.retired_year,
            'years_retired': pl.years_retired,
            'seasons_played': pl.seasons_played,
            'is_custom': bool(pl.is_custom),
            'is_real_life': bool(pl.is_real_life),
            'career_note': pl.career_note,
        })

    # 8. Player Career History (Stints, Tournament Placements, Career Events)
    player_stints_data = []
    for st in CampaignPlayerTeamStint.query.filter_by(campaign_id=campaign.id).all():
        player_stints_data.append({
            'source_player_id': st.player_id,
            'player_ign': st.player.ign if st.player else None,
            'club_short_code': st.club.short_code if st.club else st.club_code_snapshot,
            'club_code_snapshot': st.club_code_snapshot,
            'club_name_snapshot': st.club_name_snapshot,
            'roster_slot': st.roster_slot,
            'salary_at_signing': st.salary_at_signing,
            'contract_years': int(st.contract_years or 1),
            'contract_end_year': st.contract_end_year,
            'contract_type': st.contract_type or 'standard',
            'buyout_fee': int(st.buyout_fee or 0),
            'joined_year': st.joined_year,
            'joined_stage': st.joined_stage,
            'left_year': st.left_year,
            'left_stage': st.left_stage,
            'leave_reason': st.leave_reason,
            'is_current': bool(st.is_current),
        })

    player_placements_data = []
    for pp in CampaignPlayerPlacement.query.filter_by(campaign_id=campaign.id).all():
        player_placements_data.append({
            'source_player_id': pp.player_id,
            'player_ign': pp.player.ign if pp.player else None,
            'club_short_code': pp.club.short_code if pp.club else pp.club_code_snapshot,
            'club_code_snapshot': pp.club_code_snapshot,
            'club_name_snapshot': pp.club_name_snapshot,
            'year': pp.year,
            'stage_key': pp.stage_key,
            'tournament_name': pp.tournament_name,
            'region_slug': pp.region_slug,
            'roster_slot': pp.roster_slot,
            'rank': pp.rank,
            'rank_display': pp.rank_display,
            'matches_won': pp.matches_won,
            'matches_lost': pp.matches_lost,
            'team_prize_money': pp.team_prize_money,
            'player_prize_share': pp.player_prize_share,
            'bonus_snapshot': pp.bonus_snapshot,
        })

    player_events_data = []
    for pe in CampaignPlayerEvent.query.filter_by(campaign_id=campaign.id).all():
        player_events_data.append({
            'source_player_id': pe.player_id,
            'player_ign': pe.player.ign if pe.player else None,
            'club_short_code': pe.club.short_code if pe.club else pe.club_code_snapshot,
            'club_code_snapshot': pe.club_code_snapshot,
            'year': pe.year,
            'stage_key': pe.stage_key,
            'event_type': pe.event_type,
            'title': pe.title,
            'description': pe.description,
        })

    transfer_logs_data = []
    for tl in CampaignTransferLog.query.filter_by(campaign_id=campaign.id).all():
        transfer_logs_data.append({
            'source_player_id': tl.player_id,
            'player_ign': tl.player_ign,
            'club_short_code': tl.club_code,
            'club_name': tl.club_name,
            'region_slug': tl.region_slug,
            'year': tl.year,
            'window': tl.window,
            'posture': tl.posture,
            'action_type': tl.action_type,
            'player_bonus': tl.player_bonus,
            'from_club_code': tl.from_club_code,
            'to_club_code': tl.to_club_code,
            'headline': tl.headline,
            'reason': tl.reason,
            'salary_k': int(tl.salary_k or 0),
            'contract_years': int(tl.contract_years or 0),
            'buyout_fee_k': int(tl.buyout_fee_k or 0),
            'is_featured': bool(tl.is_featured),
        })

    return {
        'format_version': Config.CURRENT_SAVE_FORMAT_VERSION,
        'schema_version': Config.CURRENT_CAMPAIGN_SCHEMA_VERSION,
        'export_type': 'vct_campaign_save',
        'exported_at': datetime.now(timezone.utc).isoformat(),
        'campaign': camp_meta,
        'club_states': club_states_data,
        'stages': stages_data,
        'placements': placements_data,
        'seasons': seasons_data,
        'partnership_reviews': partnership_reviews_data,
        'players': players_data,
        'player_stints': player_stints_data,
        'player_placements': player_placements_data,
        'player_events': player_events_data,
        'transfer_logs': transfer_logs_data,
        'storylines': [
            {
                'year': st.year,
                'scenario_key': st.scenario_key,
                'title': st.title,
                'headline': st.headline,
                'description': st.description,
                'badge': st.badge,
                'badge_color': st.badge_color,
                'club_short_code': st.club.short_code if st.club else None,
                'target_type': st.target_type,
                'impact_value': st.impact_value,
                'is_global': bool(st.is_global),
                'metadata_json': st.metadata_json or '{}',
            }
            for st in CampaignStoryline.query.filter_by(campaign_id=campaign.id).all()
        ],
    }


def import_campaign_save(payload: Dict[str, Any], custom_name: Optional[str] = None) -> Campaign:
    """Import a v3.0 campaign JSON payload and reconstruct all records in database.
    Explicitly rejects incompatible v1.x/v2.x legacy saves prior to VCT 2026 format overhaul.
    """
    if not isinstance(payload, dict):
        raise ValueError("Dữ liệu save file không hợp lệ (phải là đối tượng JSON)")

    if payload.get('export_type') != 'vct_campaign_save':
        raise ValueError("File này không phải là định dạng Save Game VCT Circuit hợp lệ")

    fmt_ver = str(payload.get('format_version') or '1.0')
    camp_meta = payload.get('campaign')
    schema_ver = int(payload.get('schema_version') or (camp_meta.get('schema_version') if isinstance(camp_meta, dict) else 1) or 1)
    if fmt_ver != Config.CURRENT_SAVE_FORMAT_VERSION or schema_ver < Config.CURRENT_CAMPAIGN_SCHEMA_VERSION or 'players' not in payload:
        raise ValueError(
            f"Save phiên bản cũ (v{fmt_ver}) không còn tương thích với bản Cập Nhật Giải Đấu v{Config.CURRENT_SAVE_FORMAT_VERSION} (VCT Masters & Gauntlet). "
            f"Vui lòng tạo mùa giải mới!"
        )

    if not camp_meta or not isinstance(camp_meta, dict):
        raise ValueError("Dữ liệu thông tin chiến dịch bị thiếu hoặc hỏng")

    # Map existing clubs by short_code
    all_clubs = Club.query.all()
    if not all_clubs:
        from seed import seed_initial_data
        seed_initial_data()
        all_clubs = Club.query.all()

    clubs_by_code = {c.short_code: c for c in all_clubs}

    # 1. Create new Campaign
    camp_name = custom_name or camp_meta.get('name') or 'VCT Mùa Giải Khôi Phục'
    new_campaign = Campaign(
        name=camp_name,
        schema_version=Config.CURRENT_CAMPAIGN_SCHEMA_VERSION,
        current_year=camp_meta.get('current_year', 2027),
        current_stage=camp_meta.get('current_stage', 'open_qualifier'),
        status=camp_meta.get('status', 'active'),
        league_ratings=camp_meta.get('league_ratings', '{"pacific": 1500.0, "americas": 1500.0, "emea": 1500.0, "china": 1500.0}'),
        season_hosts=camp_meta.get('season_hosts', '{}'),
    )
    db.session.add(new_campaign)
    db.session.flush()

    # 2. Reconstruct Club States
    imported_club_ids = set()
    for cs_data in payload.get('club_states', []):
        code = cs_data.get('short_code')
        club = clubs_by_code.get(code)
        if not club:
            continue

        imported_club_ids.add(club.id)
        from engine.finance import get_club_financial_profile
        reg_sl = club.region.slug if club.region else 'pacific'
        def_fin = get_club_financial_profile(club.short_code, reg_sl, bool(cs_data.get('is_partner', False)))
        new_cs = CampaignClubState(
            campaign_id=new_campaign.id,
            club_id=club.id,
            story_rating=cs_data.get('story_rating', 80),
            player_bonus=cs_data.get('player_bonus', 0),
            salary_cap=cs_data.get('salary_cap', def_fin['initial_salary_cap']),
            owner_tier=cs_data.get('owner_tier', def_fin['owner_tier']),
            owner_archetype=cs_data.get('owner_archetype') or def_fin['owner_archetype'],
            media_rating=cs_data.get('media_rating', def_fin['media_rating']),
            cash_reserve=cs_data.get('cash_reserve', def_fin['cash_reserve']),
            last_revenue_k=cs_data.get('last_revenue_k', 0),
            last_expense_k=cs_data.get('last_expense_k', 0),
            last_net_k=cs_data.get('last_net_k', 0),
            consecutive_deficit_years=cs_data.get('consecutive_deficit_years', 0),
            form_modifier=cs_data.get('form_modifier', 0),
            championship_points=cs_data.get('championship_points', 0),
            is_partner=cs_data.get('is_partner', False),
            stage_ranks=cs_data.get('stage_ranks', '{}'),
            regular_season_wins=cs_data.get('regular_season_wins', 0),
            map_differential=cs_data.get('map_differential', 0),
            round_differential=cs_data.get('round_differential', 0),
            team_elo=cs_data.get('team_elo', 1500.0),
            power_score=cs_data.get('power_score', 1500.0),
            power_rating=cs_data.get('power_rating', 80.0),
            previous_rank=cs_data.get('previous_rank'),
            win_streak=cs_data.get('win_streak', 0),
        )
        db.session.add(new_cs)

    # Count imported clubs per region; only backfill active clubs for genuinely incomplete saves
    club_region_by_id = {c.id: c.region_id for c in all_clubs}
    imported_per_region = {}
    for cid in imported_club_ids:
        rid = club_region_by_id.get(cid)
        if rid is not None:
            imported_per_region[rid] = imported_per_region.get(rid, 0) + 1

    # If any active clubs are missing (partial/incomplete save), initialize default state up to 24/region
    for club in all_clubs:
        if not club.is_active:
            continue
        if club.id not in imported_club_ids and imported_per_region.get(club.region_id, 0) < 24:
            imported_per_region[club.region_id] = imported_per_region.get(club.region_id, 0) + 1
            from engine.finance import get_club_financial_profile
            def_fin = get_club_financial_profile(club.short_code, club.region.slug if club.region else 'pacific', False)
            db.session.add(CampaignClubState(
                campaign_id=new_campaign.id,
                club_id=club.id,
                story_rating=club.current_rating or club.base_rating or 80,
                player_bonus=0,
                salary_cap=def_fin['initial_salary_cap'],
                owner_tier=def_fin['owner_tier'],
                owner_archetype=def_fin['owner_archetype'],
                media_rating=def_fin['media_rating'],
                cash_reserve=def_fin['cash_reserve'],
                form_modifier=0,
                championship_points=0,
                is_partner=False,
                stage_ranks='{}',
                regular_season_wins=0,
                map_differential=0,
                round_differential=0,
                team_elo=1500.0,
                power_score=1500.0,
                power_rating=80.0,
                win_streak=0,
            ))

    # 3. Reconstruct Stages
    imported_stages: List[CampaignStage] = []
    for st_data in payload.get('stages', []):
        c_at = None
        if st_data.get('completed_at'):
            try:
                c_at = datetime.fromisoformat(st_data['completed_at'])
            except Exception:
                c_at = None

        new_st = CampaignStage(
            campaign_id=new_campaign.id,
            year=st_data.get('year', new_campaign.current_year),
            stage_key=st_data.get('stage_key', 'open_qualifier'),
            stage_name=st_data.get('stage_name', 'Stage'),
            status=st_data.get('status', 'pending'),
            stage_data=st_data.get('stage_data', '{}'),
            player_merits_applied=bool(st_data.get('player_merits_applied', False)),
            completed_at=c_at,
        )
        db.session.add(new_st)
        imported_stages.append(new_st)

    # 4. Reconstruct Placements
    for p_data in payload.get('placements', []):
        code = p_data.get('club_short_code')
        club = clubs_by_code.get(code)
        if not club:
            continue

        from config import get_stage_prize_money
        st_k = p_data.get('stage_key', 'master')
        rk_v = p_data.get('rank', 1)
        pm_val = p_data.get('prize_money')
        if pm_val is None or pm_val == 0:
            pm_val = get_stage_prize_money(st_k, rk_v)
        new_p = CampaignStagePlacement(
            campaign_id=new_campaign.id,
            year=p_data.get('year', new_campaign.current_year),
            stage_key=st_k,
            tournament_name=p_data.get('tournament_name', ''),
            region_slug=p_data.get('region_slug'),
            club_id=club.id,
            rank=rk_v,
            rank_display=p_data.get('rank_display', '#1'),
            elimination_stage=p_data.get('elimination_stage'),
            stage_points_earned=p_data.get('stage_points_earned', 0),
            prize_money=pm_val,
            matches_won=p_data.get('matches_won', 0),
            matches_lost=p_data.get('matches_lost', 0),
            power_score_snapshot=p_data.get('power_score_snapshot', 1500.0),
            power_rating_snapshot=p_data.get('power_rating_snapshot', 80.0),
        )
        db.session.add(new_p)

    # 5. Reconstruct Seasons
    for s_data in payload.get('seasons', []):
        c_at = None
        if s_data.get('completed_at'):
            try:
                c_at = datetime.fromisoformat(s_data['completed_at'])
            except Exception:
                c_at = None

        master_win = clubs_by_code.get(s_data.get('master_winner_code') or s_data.get('major_winner_code'))
        gauntlet_win = clubs_by_code.get(s_data.get('gauntlet_winner_code'))
        if gauntlet_win is None and not s_data.get('gauntlet_winner_code') and s_data.get('major_winner_code'):
            # Legacy v3 payload fallback where major=M1, master=M2
            master_win = clubs_by_code.get(s_data.get('major_winner_code'))
            gauntlet_win = clubs_by_code.get(s_data.get('master_winner_code'))
        ewc_win = clubs_by_code.get(s_data.get('ewc_winner_code'))
        champ_win = clubs_by_code.get(s_data.get('champion_winner_code'))
        mvp_c = clubs_by_code.get(s_data.get('mvp_club_code'))

        new_s = CampaignSeason(
            campaign_id=new_campaign.id,
            year=s_data.get('year', new_campaign.current_year),
            major_winner_id=master_win.id if master_win else None,
            master_winner_id=gauntlet_win.id if gauntlet_win else None,
            ewc_winner_id=ewc_win.id if ewc_win else None,
            champion_winner_id=champ_win.id if champ_win else None,
            mvp_club_id=mvp_c.id if mvp_c else None,
            recap_data=s_data.get('recap_data', '{}'),
            completed_at=c_at or datetime.now(timezone.utc),
        )
        db.session.add(new_s)

    # 6. Reconstruct Partnership Reviews
    for pr_data in payload.get('partnership_reviews', []):
        cm_at = None
        if pr_data.get('committed_at'):
            try:
                cm_at = datetime.fromisoformat(pr_data['committed_at'])
            except Exception:
                cm_at = None
        new_pr = CampaignPartnershipReview(
            campaign_id=new_campaign.id,
            year=pr_data.get('year', new_campaign.current_year),
            cycle_label=pr_data.get('cycle_label', ''),
            status=pr_data.get('status', 'committed'),
            evaluation_data=pr_data.get('evaluation_data', '{}'),
            committed_at=cm_at,
        )
        db.session.add(new_pr)

    # 7. Reconstruct Players
    players_by_source_id: Dict[int, CampaignPlayer] = {}
    players_by_ign: Dict[str, CampaignPlayer] = {}
    for pl_data in payload.get('players', []):
        c_code = pl_data.get('club_short_code')
        club_obj = clubs_by_code.get(c_code) if c_code else None
        new_pl = CampaignPlayer(
            campaign_id=new_campaign.id,
            club_id=club_obj.id if club_obj else None,
            ign=pl_data.get('ign', 'Player'),
            real_name=pl_data.get('real_name'),
            age=pl_data.get('age', 20),
            nationality=pl_data.get('nationality', 'SG_MY'),
            region_slug=pl_data.get('region_slug', 'pacific'),
            primary_role=pl_data.get('primary_role', 'Duelist'),
            secondary_role=pl_data.get('secondary_role'),
            is_flex=bool(pl_data.get('is_flex', False)),
            is_igl=bool(pl_data.get('is_igl', False)),
            bonus_rating=max(0, min(5, int(pl_data.get('bonus_rating', 0)))),
            growth_points=max(0, int(pl_data.get('growth_points', 0))),
            warning_points=max(0, int(pl_data.get('warning_points', 0))),
            salary=pl_data.get('salary', 60),
            contract_years=int(pl_data.get('contract_years', 1 if pl_data.get('status', 'active' if club_obj else 'free_agent') == 'active' else 0)),
            contract_start_year=pl_data.get('contract_start_year'),
            contract_end_year=pl_data.get('contract_end_year'),
            contract_type=pl_data.get('contract_type') or ('free_agent' if not club_obj else 'standard'),
            buyout_fee=int(pl_data.get('buyout_fee', 0) or 0),
            signing_bonus=int(pl_data.get('signing_bonus', 0) or 0),
            salary_factor=float(pl_data.get('salary_factor', 1.0) or 1.0),
            roster_slot=pl_data.get('roster_slot', 'starter' if club_obj else 'free_agent'),
            status=pl_data.get('status', 'active' if club_obj else 'free_agent'),
            debut_year=pl_data.get('debut_year', new_campaign.current_year),
            retired_year=pl_data.get('retired_year'),
            years_retired=pl_data.get('years_retired', 0),
            seasons_played=pl_data.get('seasons_played', 0),
            is_custom=bool(pl_data.get('is_custom', False)),
            is_real_life=bool(pl_data.get('is_real_life', True)),
            career_note=pl_data.get('career_note'),
        )
        db.session.add(new_pl)
        players_by_ign[new_pl.ign.lower()] = new_pl
        if pl_data.get('source_player_id') is not None:
            players_by_source_id[int(pl_data['source_player_id'])] = new_pl

    db.session.flush()

    def _remap_player_id(old_pid: Any, snap_ign: Any) -> Optional[int]:
        if old_pid is not None:
            try:
                pl_obj = players_by_source_id.get(int(old_pid))
                if pl_obj:
                    return pl_obj.id
            except (TypeError, ValueError):
                pass
        if snap_ign:
            pl_obj = players_by_ign.get(str(snap_ign).strip().lower())
            if pl_obj:
                return pl_obj.id
        return None

    # Remap match MVP/SVP player IDs embedded in stage_data JSON to newly created player rows
    if imported_stages and (players_by_source_id or players_by_ign):
        from services.campaign_service import _iter_matches_from_stage_json
        for st_obj in imported_stages:
            if not st_obj.stage_data:
                continue
            try:
                st_parsed = json.loads(st_obj.stage_data)
            except Exception:
                continue
            if not isinstance(st_parsed, dict):
                continue
            remapped_any = False
            for _, _, m_dict in _iter_matches_from_stage_json(st_parsed):
                if m_dict.get('mvp_player_id') is not None or m_dict.get('mvp_ign'):
                    new_mid = _remap_player_id(m_dict.get('mvp_player_id'), m_dict.get('mvp_ign'))
                    if new_mid is not None and m_dict.get('mvp_player_id') != new_mid:
                        m_dict['mvp_player_id'] = new_mid
                        remapped_any = True
                if m_dict.get('svp_player_id') is not None or m_dict.get('svp_ign'):
                    new_sid = _remap_player_id(m_dict.get('svp_player_id'), m_dict.get('svp_ign'))
                    if new_sid is not None and m_dict.get('svp_player_id') != new_sid:
                        m_dict['svp_player_id'] = new_sid
                        remapped_any = True
            if remapped_any:
                st_obj.stage_data = json.dumps(st_parsed)

    def _resolve_imported_player(entry: Dict[str, Any]) -> Optional[CampaignPlayer]:
        src_pid = entry.get('source_player_id')
        if src_pid is not None and int(src_pid) in players_by_source_id:
            return players_by_source_id[int(src_pid)]
        ign_val = str(entry.get('player_ign') or '').lower()
        return players_by_ign.get(ign_val)

    # 8. Reconstruct Player Career History
    for st_data in payload.get('player_stints', []):
        pl_obj = _resolve_imported_player(st_data)
        if not pl_obj:
            continue
        c_code = st_data.get('club_short_code') or st_data.get('club_code_snapshot')
        club_obj = clubs_by_code.get(c_code) if c_code else None
        db.session.add(CampaignPlayerTeamStint(
            campaign_id=new_campaign.id,
            player_id=pl_obj.id,
            club_id=club_obj.id if club_obj else None,
            club_code_snapshot=st_data.get('club_code_snapshot') or (club_obj.short_code if club_obj else 'CLB'),
            club_name_snapshot=st_data.get('club_name_snapshot') or (club_obj.name if club_obj else 'Unknown'),
            roster_slot=st_data.get('roster_slot', 'starter'),
            salary_at_signing=st_data.get('salary_at_signing', 60),
            contract_years=int(st_data.get('contract_years', 1) or 1),
            contract_end_year=st_data.get('contract_end_year'),
            contract_type=st_data.get('contract_type') or 'standard',
            buyout_fee=int(st_data.get('buyout_fee', 0) or 0),
            joined_year=st_data.get('joined_year', new_campaign.current_year),
            joined_stage=st_data.get('joined_stage'),
            left_year=st_data.get('left_year'),
            left_stage=st_data.get('left_stage'),
            leave_reason=st_data.get('leave_reason'),
            is_current=bool(st_data.get('is_current', True)),
        ))

    for pp_data in payload.get('player_placements', []):
        pl_obj = _resolve_imported_player(pp_data)
        if not pl_obj:
            continue
        c_code = pp_data.get('club_short_code') or pp_data.get('club_code_snapshot')
        club_obj = clubs_by_code.get(c_code) if c_code else None
        db.session.add(CampaignPlayerPlacement(
            campaign_id=new_campaign.id,
            player_id=pl_obj.id,
            club_id=club_obj.id if club_obj else None,
            club_code_snapshot=pp_data.get('club_code_snapshot') or (club_obj.short_code if club_obj else 'CLB'),
            club_name_snapshot=pp_data.get('club_name_snapshot') or (club_obj.name if club_obj else 'Unknown'),
            year=pp_data.get('year', new_campaign.current_year),
            stage_key=pp_data.get('stage_key', 'kickoff'),
            tournament_name=pp_data.get('tournament_name', ''),
            region_slug=pp_data.get('region_slug'),
            roster_slot=pp_data.get('roster_slot', 'starter'),
            rank=pp_data.get('rank', 1),
            rank_display=pp_data.get('rank_display', ''),
            matches_won=pp_data.get('matches_won', 0),
            matches_lost=pp_data.get('matches_lost', 0),
            team_prize_money=pp_data.get('team_prize_money', 0),
            player_prize_share=pp_data.get('player_prize_share', 0),
            bonus_snapshot=pp_data.get('bonus_snapshot', 0),
        ))

    for pe_data in payload.get('player_events', []):
        pl_obj = _resolve_imported_player(pe_data)
        if not pl_obj:
            continue
        c_code = pe_data.get('club_short_code') or pe_data.get('club_code_snapshot')
        club_obj = clubs_by_code.get(c_code) if c_code else None
        db.session.add(CampaignPlayerEvent(
            campaign_id=new_campaign.id,
            player_id=pl_obj.id,
            club_id=club_obj.id if club_obj else None,
            club_code_snapshot=pe_data.get('club_code_snapshot') or (club_obj.short_code if club_obj else None),
            year=pe_data.get('year', new_campaign.current_year),
            stage_key=pe_data.get('stage_key'),
            event_type=pe_data.get('event_type', 'debut'),
            title=pe_data.get('title', ''),
            description=pe_data.get('description'),
        ))

    for tl_data in payload.get('transfer_logs', []):
        club_obj = clubs_by_code.get(tl_data.get('club_short_code'))
        if not club_obj:
            continue
        pl_obj = _resolve_imported_player(tl_data)
        from_c = clubs_by_code.get(tl_data.get('from_club_code')) if tl_data.get('from_club_code') else None
        to_c = clubs_by_code.get(tl_data.get('to_club_code')) if tl_data.get('to_club_code') else None
        db.session.add(CampaignTransferLog(
            campaign_id=new_campaign.id,
            year=tl_data.get('year', new_campaign.current_year),
            window=tl_data.get('window', 'preseason'),
            club_id=club_obj.id,
            club_code=club_obj.short_code,
            club_name=tl_data.get('club_name') or club_obj.name,
            region_slug=tl_data.get('region_slug', 'pacific'),
            posture=tl_data.get('posture', 'retool'),
            action_type=tl_data.get('action_type', 'signed_fa'),
            player_id=pl_obj.id if pl_obj else None,
            player_ign=tl_data.get('player_ign') or (pl_obj.ign if pl_obj else None),
            player_bonus=tl_data.get('player_bonus', 0),
            from_club_id=from_c.id if from_c else None,
            from_club_code=tl_data.get('from_club_code'),
            to_club_id=to_c.id if to_c else None,
            to_club_code=tl_data.get('to_club_code'),
            headline=tl_data.get('headline', ''),
            reason=tl_data.get('reason'),
            salary_k=int(tl_data.get('salary_k', 0) or 0),
            contract_years=int(tl_data.get('contract_years', 0) or 0),
            buyout_fee_k=int(tl_data.get('buyout_fee_k', 0) or 0),
            is_featured=bool(tl_data.get('is_featured', False)),
        ))

    for st_data in payload.get('storylines', []):
        c_code = st_data.get('club_short_code')
        club_obj = clubs_by_code.get(c_code) if c_code else None
        db.session.add(CampaignStoryline(
            campaign_id=new_campaign.id,
            year=st_data.get('year', new_campaign.current_year),
            scenario_key=st_data.get('scenario_key', 'SC_CUSTOM'),
            title=st_data.get('title', 'Kịch bản'),
            headline=st_data.get('headline', ''),
            description=st_data.get('description', ''),
            badge=st_data.get('badge', '📰'),
            badge_color=st_data.get('badge_color', 'amber'),
            club_id=club_obj.id if club_obj else None,
            target_type=st_data.get('target_type', 'form'),
            impact_value=st_data.get('impact_value', 0),
            is_global=bool(st_data.get('is_global', False)),
            metadata_json=st_data.get('metadata_json', '{}'),
        ))

    db.session.commit()
    from services.campaign_service import backfill_stage_match_records_if_needed
    from services.player_service import backfill_player_history_if_needed
    backfill_stage_match_records_if_needed(new_campaign.id)
    backfill_player_history_if_needed(new_campaign.id)
    return new_campaign
