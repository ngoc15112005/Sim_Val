"""
services/partnership_service.py — Dịch vụ Quản lý Đánh giá & Tái cấu trúc Đội Partner (Chu kỳ 24 Tháng / 2 Năm).

Kết nối dữ liệu thực tế của Chiến dịch (CampaignClubState, CampaignStagePlacement, CampaignStoryline)
với Engine chấm điểm 100 điểm (engine/partnership.py) và lưu trữ lịch sử thẩm định vào DB.
"""

from __future__ import annotations
import json
from datetime import datetime, timezone
from typing import Dict, List, Any, Optional

from models import (
    db, Club, Region, Campaign, CampaignClubState,
    CampaignStage, CampaignSeason, CampaignStagePlacement,
    CampaignStoryline, CampaignPartnershipReview,
    CampaignPlayer, CampaignMatchRecord, CampaignPlayerEvent, CampaignTransferLog,
)
from engine.partnership import (
    DEFAULT_PARTNERSHIP_CONFIG,
    SUBREGION_METADATA,
    get_club_country_info,
    get_region_subregions,
    validate_partnership_config,
    evaluate_club_partnership,
    evaluate_region_partnership,
    validate_manual_partner_selection,
)


ALL_REGIONS = ["pacific", "americas", "emea", "china"]


def get_campaign_start_year(campaign_id: int) -> int:
    """Xác định năm bắt đầu đầu tiên của chiến dịch (mặc định 2027)."""
    min_stage = (
        db.session.query(db.func.min(CampaignStage.year))
        .filter_by(campaign_id=campaign_id)
        .scalar()
    )
    min_season = (
        db.session.query(db.func.min(CampaignSeason.year))
        .filter_by(campaign_id=campaign_id)
        .scalar()
    )
    candidates = [y for y in (min_stage, min_season) if y is not None]
    if candidates:
        return int(min(candidates))
    camp = db.session.get(Campaign, campaign_id)
    return int(camp.current_year) if camp else 2027


def _has_open_qualifier_started(campaign_id: int, year: int) -> bool:
    """Kiểm tra xem Vòng loại Open Qualifier của năm `year` đã có trận đấu nào hoàn tất chưa."""
    oq_stage = CampaignStage.query.filter_by(
        campaign_id=campaign_id, year=year, stage_key="open_qualifier"
    ).first()
    if not oq_stage or not oq_stage.stage_data:
        return False
    try:
        oq_data = json.loads(oq_stage.stage_data or "{}")
        for r_data in oq_data.get("regions", {}).values():
            for m in r_data.get("swiss_matches", []):
                if m.get("status") == "completed":
                    return True
    except Exception:
        pass
    return False


def get_partnership_cycle_status(campaign_id: int, year: Optional[int] = None) -> Dict[str, Any]:
    """Kiểm tra trạng thái chu kỳ đánh giá Partner 2 năm/lần tại năm `year`.
    Chỉ được phép mở và chốt danh sách Partner:
    1. Khi KẾT THÚC năm thứ 2 của chu kỳ 2 năm (ví dụ kết thúc mùa 2028, 2030... ở giai đoạn 'season_summary'), HOẶC
    2. Ngay đầu mùa giải mới (năm thứ 3, 5... ở giai đoạn 'open_qualifier' khi CHƯA đá trận nào) nếu chu kỳ 2 năm vừa qua chưa được chốt.
    Còn lại trong suốt mùa giải hoặc ở năm lẻ (năm 1, 3, 5...) sẽ bị khóa hoàn toàn.
    """
    camp = db.session.get(Campaign, campaign_id)
    if not camp:
        raise ValueError(f"Campaign {campaign_id} not found")

    start_year = get_campaign_start_year(campaign_id)
    raw_year = int(year if year is not None else camp.current_year)

    # Kiểm tra trường hợp đang ở đầu năm thứ 3, 5... (open_qualifier chưa đá trận nào)
    completed_before_current = camp.current_year - start_year
    is_pre_oq_grace_window = (
        raw_year == camp.current_year
        and camp.current_stage == "open_qualifier"
        and completed_before_current >= 2
        and completed_before_current % 2 == 0
        and not _has_open_qualifier_started(campaign_id, camp.current_year)
    )

    if is_pre_oq_grace_window:
        eval_year = camp.current_year - 1
    else:
        eval_year = raw_year

    seasons_elapsed = max(1, eval_year - start_year + 1)

    # Chu kỳ 2 năm/lần: kết thúc mùa 2 (ví dụ 2028), mùa 4 (2030), mùa 6 (2032)...
    is_review_cycle = (seasons_elapsed >= 2) and (seasons_elapsed % 2 == 0)
    if is_review_cycle:
        cycle_start = eval_year - 1
        cycle_end = eval_year
        next_review_year = eval_year
    else:
        cycle_start = eval_year
        cycle_end = eval_year + 1
        next_review_year = eval_year + 1

    cycle_label = f"{cycle_start}-{cycle_end}"

    review_rec = CampaignPartnershipReview.query.filter_by(
        campaign_id=campaign_id, year=eval_year
    ).first()
    is_committed = bool(review_rec and review_rec.status == "committed")

    # Điều kiện mở cửa sổ xét duyệt:
    # - Đúng năm chẵn của chu kỳ 2 năm VÀ mùa giải đó đã kết thúc ('season_summary'), HOẶC
    # - Đang ở đầu 'open_qualifier' của năm kế tiếp khi chưa đá trận nào
    is_end_of_cycle_window = bool(
        is_review_cycle
        and (
            (eval_year == camp.current_year and camp.current_stage == "season_summary")
            or is_pre_oq_grace_window
        )
    )

    can_commit = is_end_of_cycle_window
    can_open_review = bool(is_end_of_cycle_window or (is_review_cycle and is_committed))

    lock_reason = ""
    if not can_open_review:
        if not is_review_cycle:
            lock_reason = (
                f"Hội Đồng Thẩm Định Partner chỉ mở định kỳ 2 năm/lần! "
                f"Hiện tại mới ở năm thứ {seasons_elapsed} (Chu kỳ {cycle_label}). "
                f"Hệ thống sẽ mở xét duyệt khi kết thúc mùa giải năm {next_review_year} (trước khi bước vào Vòng loại mùa {next_review_year + 1})."
            )
        else:
            lock_reason = (
                f"Mùa giải {eval_year} vẫn đang diễn ra (Giai đoạn: {camp.current_stage.upper()}). "
                f"Hội Đồng Thẩm Định Partner chu kỳ {cycle_label} chỉ được mở sau khi kết thúc toàn bộ mùa giải {eval_year} "
                f"(tại màn Tổng Kết Mùa Giải, trước khi vào Vòng loại Open Qualifier mùa {eval_year + 1})!"
            )

    return {
        "campaign_id": campaign_id,
        "start_year": start_year,
        "evaluation_year": eval_year,
        "seasons_elapsed": seasons_elapsed,
        "cycle_label": cycle_label,
        "is_review_cycle": is_review_cycle,
        "is_end_of_cycle_window": is_end_of_cycle_window,
        "can_open_review": can_open_review,
        "can_commit": can_commit,
        "is_committed": is_committed,
        "is_due": bool(is_end_of_cycle_window and not is_committed),
        "next_review_year": next_review_year,
        "lock_reason": lock_reason,
    }


def generate_partnership_evaluation(
    campaign_id: int,
    year: Optional[int] = None,
    force_recalculate: bool = False,
) -> Dict[str, Any]:
    """Chạy chấm điểm 100 điểm (5 trụ cột, 19 chỉ số) cho toàn bộ 96 đội tuyển ở 4 khu vực
    trong cửa sổ 24 tháng (year - 1 và year) và trả về đề xuất 8 đội Partner/khu vực (Country Cap <= 2).
    """
    camp = db.session.get(Campaign, campaign_id)
    if not camp:
        raise ValueError(f"Campaign {campaign_id} not found")

    cycle_status = get_partnership_cycle_status(campaign_id, year)
    if not cycle_status["can_open_review"]:
        raise ValueError(cycle_status["lock_reason"])

    eval_year = cycle_status["evaluation_year"]
    cycle_label = cycle_status["cycle_label"]

    existing_rec = CampaignPartnershipReview.query.filter_by(
        campaign_id=campaign_id, year=eval_year
    ).first()

    if existing_rec and existing_rec.status == "committed" and not force_recalculate:
        try:
            saved_payload = json.loads(existing_rec.evaluation_data or "{}")
            if saved_payload and "regions" in saved_payload:
                saved_payload["cycle_status"] = cycle_status
                saved_payload["status"] = "committed"
                saved_payload["committed_at"] = (
                    existing_rec.committed_at.isoformat() if existing_rec.committed_at else None
                )
                return saved_payload
        except Exception:
            pass

    # Lấy dữ liệu 24 tháng (eval_year - 1 và eval_year)
    window_years = [eval_year - 1, eval_year]

    placements_q = CampaignStagePlacement.query.filter(
        CampaignStagePlacement.campaign_id == campaign_id,
        CampaignStagePlacement.year.in_(window_years),
    ).all()
    placements_by_club: Dict[int, List[Dict[str, Any]]] = {}
    for p in placements_q:
        placements_by_club.setdefault(p.club_id, []).append(p.to_dict())

    storylines_q = CampaignStoryline.query.filter(
        CampaignStoryline.campaign_id == campaign_id,
        CampaignStoryline.year.in_(window_years),
    ).all()
    storylines_by_club: Dict[int, List[Dict[str, Any]]] = {}
    for st in storylines_q:
        if st.club_id:
            storylines_by_club.setdefault(st.club_id, []).append(st.to_dict())

    club_states = CampaignClubState.query.filter_by(campaign_id=campaign_id).all()
    cs_by_club = {cs.club_id: cs for cs in club_states}

    # Thu thập dữ liệu thực tế 24 tháng từ Player System, Match MVP/SVP, Rostermania & Tiền thưởng
    from engine.player_engine import (
        check_4_roles_covered,
        calculate_roster_payroll,
        calculate_roster_bonus,
        is_cross_region_import,
        is_foreign_player,
        get_club_salary_cap,
    )

    active_players_all = CampaignPlayer.query.filter_by(
        campaign_id=campaign_id, status="active"
    ).all()
    players_by_club: Dict[int, Dict[str, List[Dict[str, Any]]]] = {}
    for pl in active_players_all:
        if not pl.club_id:
            continue
        bucket = players_by_club.setdefault(pl.club_id, {"starter": [], "bench": []})
        slot = "bench" if pl.roster_slot == "bench" else "starter"
        bucket[slot].append(pl.to_dict())

    mvp_by_club: Dict[int, int] = {}
    svp_by_club: Dict[int, int] = {}
    match_rows = CampaignMatchRecord.query.filter(
        CampaignMatchRecord.campaign_id == campaign_id,
        CampaignMatchRecord.year.in_(window_years),
    ).all()
    for mr in match_rows:
        if mr.winner_id and mr.mvp_player_id is not None:
            mvp_by_club[mr.winner_id] = mvp_by_club.get(mr.winner_id, 0) + 1
        if mr.winner_id and mr.svp_player_id is not None:
            loser_id = mr.team_b_id if mr.winner_id == mr.team_a_id else mr.team_a_id
            if loser_id:
                svp_by_club[loser_id] = svp_by_club.get(loser_id, 0) + 1

    upgrades_by_club: Dict[int, int] = {}
    debuts_by_club: Dict[int, int] = {}
    for pe in CampaignPlayerEvent.query.filter(
        CampaignPlayerEvent.campaign_id == campaign_id,
        CampaignPlayerEvent.year.in_(window_years),
        CampaignPlayerEvent.club_id.isnot(None),
    ).all():
        if pe.event_type == "rating_change" and (pe.title or "").startswith("📈"):
            upgrades_by_club[pe.club_id] = upgrades_by_club.get(pe.club_id, 0) + 1
        elif pe.event_type == "merit_star":
            upgrades_by_club[pe.club_id] = upgrades_by_club.get(pe.club_id, 0) + 1
        elif pe.event_type == "debut":
            debuts_by_club[pe.club_id] = debuts_by_club.get(pe.club_id, 0) + 1

    releases_by_club: Dict[int, int] = {}
    loyalty_by_club: Dict[int, int] = {}
    for tl in CampaignTransferLog.query.filter(
        CampaignTransferLog.campaign_id == campaign_id,
        CampaignTransferLog.year.in_(window_years),
    ).all():
        if tl.action_type in ("released", "benched"):
            releases_by_club[tl.club_id] = releases_by_club.get(tl.club_id, 0) + 1
        elif tl.action_type in ("stay_brotherhood", "stay_superteam"):
            loyalty_by_club[tl.club_id] = loyalty_by_club.get(tl.club_id, 0) + 1

    career_intl_titles: Dict[int, int] = {}
    career_reg_titles: Dict[int, int] = {}
    intl_keys = {"major", "master", "gauntlet", "ewc", "champion"}
    reg_keys = {"kickoff", "stage1", "stage2"}
    for hpl in CampaignStagePlacement.query.filter(
        CampaignStagePlacement.campaign_id == campaign_id,
        CampaignStagePlacement.year <= eval_year,
        CampaignStagePlacement.rank == 1,
    ).all():
        if hpl.stage_key in intl_keys:
            career_intl_titles[hpl.club_id] = career_intl_titles.get(hpl.club_id, 0) + 1
        elif hpl.stage_key in reg_keys:
            career_reg_titles[hpl.club_id] = career_reg_titles.get(hpl.club_id, 0) + 1

    has_any_players = len(active_players_all) > 0
    campaign_has_matches = len(placements_q) > 0

    regions_eval: Dict[str, Any] = {}
    total_retained = 0
    total_promoted = 0
    total_demoted = 0

    for reg_slug in ALL_REGIONS:
        reg_obj = Region.query.filter_by(slug=reg_slug).first()
        if not reg_obj:
            continue
        all_reg_clubs = Club.query.filter_by(region_id=reg_obj.id).all()
        if any(c.id in cs_by_club for c in all_reg_clubs):
            reg_clubs = [c for c in all_reg_clubs if c.id in cs_by_club]
        else:
            reg_clubs = [c for c in all_reg_clubs if c.is_active]

        evaluated_clubs = []
        for club in reg_clubs:
            c_dict = club.to_dict()
            cs = cs_by_club.get(club.id)
            cs_dict = cs.to_dict() if cs else {
                "club_id": club.id,
                "story_rating": club.base_rating or 80,
                "power_score": 1500.0,
                "is_partner": False,
            }
            c_placements = placements_by_club.get(club.id, [])
            c_storylines = storylines_by_club.get(club.id, [])

            c_roster = players_by_club.get(club.id, {"starter": [], "bench": []})
            starters = c_roster["starter"]
            bench = c_roster["bench"]
            c_info = get_club_country_info(club.short_code, reg_slug)
            s_cap = (cs.salary_cap if cs and cs.salary_cap else get_club_salary_cap(club.short_code, bool(cs.is_partner if cs else False), reg_slug))

            if has_any_players and starters:
                roles_ok, _, _ = check_4_roles_covered(starters)
                imports_cnt = sum(1 for sp in starters if is_cross_region_import(sp.get("nationality", ""), reg_slug))
                foreign_cnt = sum(1 for sp in starters if is_foreign_player(sp.get("nationality", ""), c_info["country_code"], reg_slug))
                dom_ratio = max(0.0, 1.0 - (foreign_cnt / max(1, len(starters))))
                payroll = calculate_roster_payroll(starters, bench)
                p_bonus_sum = calculate_roster_bonus(starters)
                stars_cnt = sum(1 for sp in starters if int(sp.get("bonus_rating") or 0) >= 3)
                has_igl = any(bool(sp.get("is_igl")) for sp in (starters + bench))
                young_cnt = sum(1 for sp in starters if int(sp.get("age") or 22) <= 21)
                has_club_tel = True
            else:
                roles_ok = True
                imports_cnt = 0
                dom_ratio = 0.8
                payroll = min(s_cap, 650)
                p_bonus_sum = int(cs.player_bonus or 0) if cs else 0
                stars_cnt = max(0, p_bonus_sum // 4)
                has_igl = True
                young_cnt = 1
                has_club_tel = False

            from engine.finance import get_club_financial_profile, get_owner_profile
            def_fp = get_club_financial_profile(club.short_code, reg_slug, bool(cs.is_partner if cs else False))
            o_tier = int(cs.owner_tier) if (cs and cs.owner_tier is not None) else def_fp["owner_tier"]
            m_rat = int(cs.media_rating) if (cs and cs.media_rating is not None) else def_fp["media_rating"]
            c_res = int(cs.cash_reserve) if (cs and cs.cash_reserve is not None) else def_fp["cash_reserve"]
            def_yrs = int(cs.consecutive_deficit_years or 0) if cs else 0
            l_net = int(cs.last_net_k or 0) if cs else 0
            loss_tol = int(get_owner_profile(o_tier)["loss_tolerance_k"])
            o_arch = (cs.owner_archetype if (cs and cs.owner_archetype) else def_fp["owner_archetype"])

            telemetry_24m = {
                "has_player_telemetry": has_club_tel,
                "has_finance_telemetry": cs is not None,
                "starters_count": len(starters) if has_club_tel else 5,
                "bench_count": len(bench),
                "roles_ok": roles_ok,
                "imports_count": imports_cnt,
                "payroll": payroll,
                "salary_cap": s_cap,
                "owner_tier": o_tier,
                "owner_archetype": o_arch,
                "media_rating": m_rat,
                "cash_reserve": c_res,
                "last_net_k": l_net,
                "loss_tolerance_k": loss_tol,
                "consecutive_deficit_years": def_yrs,
                "player_bonus_sum": p_bonus_sum,
                "stars_count": stars_cnt,
                "has_igl": has_igl,
                "young_starters_count": young_cnt,
                "domestic_ratio": dom_ratio,
                "mvp_awards_24m": mvp_by_club.get(club.id, 0),
                "svp_awards_24m": svp_by_club.get(club.id, 0),
                "player_upgrades_24m": upgrades_by_club.get(club.id, 0),
                "rookie_debuts_24m": debuts_by_club.get(club.id, 0),
                "roster_releases_24m": releases_by_club.get(club.id, 0),
                "loyalty_events_24m": loyalty_by_club.get(club.id, 0),
                "career_intl_titles": career_intl_titles.get(club.id, 0),
                "career_regional_titles": career_reg_titles.get(club.id, 0),
                "campaign_has_matches": campaign_has_matches,
                "prize_money_24m": sum(int(pl.get("prize_money") or 0) for pl in c_placements),
            }

            ev = evaluate_club_partnership(
                club_dict=c_dict,
                club_state_dict=cs_dict,
                placements_24m=c_placements,
                storylines_24m=c_storylines,
                evaluation_year=eval_year,
                config=DEFAULT_PARTNERSHIP_CONFIG,
                telemetry_24m=telemetry_24m,
            )
            evaluated_clubs.append(ev)

        reg_result = evaluate_region_partnership(
            region_slug=reg_slug,
            evaluated_clubs=evaluated_clubs,
            config=DEFAULT_PARTNERSHIP_CONFIG,
        )
        regions_eval[reg_slug] = reg_result
        total_retained += reg_result["retained_count"]
        total_promoted += reg_result["promoted_count"]
        total_demoted += reg_result["demoted_count"]

    payload = {
        "campaign_id": campaign_id,
        "evaluation_year": eval_year,
        "cycle_label": cycle_label,
        "status": existing_rec.status if existing_rec else "pending_review",
        "cycle_status": cycle_status,
        "config": DEFAULT_PARTNERSHIP_CONFIG,
        "summary": {
            "total_partners": 32,
            "retained_count": total_retained,
            "promoted_count": total_promoted,
            "demoted_count": total_demoted,
        },
        "regions": regions_eval,
    }

    if not existing_rec:
        existing_rec = CampaignPartnershipReview(
            campaign_id=campaign_id,
            year=eval_year,
            cycle_label=cycle_label,
            status="pending_review",
            evaluation_data=json.dumps(payload),
        )
        db.session.add(existing_rec)
    elif existing_rec.status != "committed" or force_recalculate:
        existing_rec.evaluation_data = json.dumps(payload)

    db.session.commit()
    return payload


def commit_partnership_selection(
    campaign_id: int,
    selections_by_region: Dict[str, List[int]],
    year: Optional[int] = None,
) -> Dict[str, Any]:
    """Xác nhận và khóa danh sách 32 đội Partner mới (8 đội x 4 khu vực) do người chơi chốt.
    Bắt buộc kiểm tra RÀNG BUỘC CỨNG:
    - Đúng 8 đội mỗi khu vực.
    - Tối đa 2 đội trên mỗi Quốc gia / Tiểu khu vực (Country/Sub-region Cap <= 2).
    """
    camp = db.session.get(Campaign, campaign_id)
    if not camp:
        raise ValueError(f"Campaign {campaign_id} not found")

    cycle_status = get_partnership_cycle_status(campaign_id, year)
    if not cycle_status["can_commit"]:
        raise ValueError(
            cycle_status["lock_reason"]
            or "Chỉ được phép chốt danh sách Partner khi kết thúc chu kỳ 2 năm (trước khi bước vào Vòng loại mùa giải mới)!"
        )

    eval_year = cycle_status["evaluation_year"]
    if not selections_by_region or not isinstance(selections_by_region, dict):
        raise ValueError("Dữ liệu danh sách đội Partner (selections_by_region) không hợp lệ.")

    # Lấy dữ liệu đánh giá hiện tại để đối chiếu
    eval_payload = generate_partnership_evaluation(campaign_id, year=eval_year, force_recalculate=True)
    regions_data = eval_payload.get("regions", {})

    # 1. Kiểm tra nghiêm ngặt cả 4 khu vực
    validated_selections: Dict[str, List[int]] = {}
    for reg_slug in ALL_REGIONS:
        if reg_slug not in selections_by_region:
            raise ValueError(f"Thiếu danh sách đội Partner cho khu vực {reg_slug.upper()}.")
        raw_ids = selections_by_region[reg_slug]
        if not isinstance(raw_ids, list):
            raise ValueError(f"Danh sách đội khu vực {reg_slug.upper()} phải là một mảng ID.")

        reg_clubs = regions_data.get(reg_slug, {}).get("clubs", [])
        is_valid, err_msg, _violations = validate_manual_partner_selection(
            region_slug=reg_slug,
            selected_club_ids=raw_ids,
            region_clubs=reg_clubs,
            config=DEFAULT_PARTNERSHIP_CONFIG,
        )
        if not is_valid:
            raise ValueError(err_msg)

        validated_selections[reg_slug] = [int(cid) for cid in raw_ids]

    # 2. Cập nhật trạng thái is_partner cho toàn bộ 96 đội trong CampaignClubState
    all_selected_ids = set()
    for r_ids in validated_selections.values():
        all_selected_ids.update(r_ids)

    club_states = CampaignClubState.query.filter_by(campaign_id=campaign_id).all()
    promoted_teams = []
    demoted_teams = []
    retained_teams = []

    for cs in club_states:
        was_p = bool(cs.is_partner)
        now_p = cs.club_id in all_selected_ids
        c_dict = cs.club.to_dict() if cs.club else {"id": cs.club_id, "short_code": "UNK", "name": "Unknown"}

        if not was_p and now_p:
            promoted_teams.append(c_dict)
        elif was_p and not now_p:
            demoted_teams.append(c_dict)
        elif was_p and now_p:
            retained_teams.append(c_dict)

        cs.is_partner = now_p

    # 3. Cập nhật trạng thái selected và summary trong payload lưu trữ
    for reg_slug, reg_data in regions_data.items():
        sel_set = set(validated_selections[reg_slug])
        reg_data["committed_club_ids"] = validated_selections[reg_slug]
        for c in reg_data.get("clubs", []):
            c["selected"] = c["club_id"] in sel_set

        # Cập nhật lại số lượng theo từng tiểu khu vực sau khi người chơi chốt
        for sub in reg_data.get("subregions", []):
            scode = sub["code"]
            sel_in_sub = [
                c for c in reg_data.get("clubs", [])
                if c["country_code"] == scode and c["club_id"] in sel_set
            ]
            sub["selected_count"] = len(sel_in_sub)
            sub["selected_codes"] = [c["short_code"] for c in sel_in_sub]
            sub["is_full"] = len(sel_in_sub) >= sub["max_cap"]

    eval_payload["status"] = "committed"
    eval_payload["committed_summary"] = {
        "retained_count": len(retained_teams),
        "promoted_count": len(promoted_teams),
        "demoted_count": len(demoted_teams),
        "promoted_teams": promoted_teams,
        "demoted_teams": demoted_teams,
        "retained_teams": retained_teams,
    }

    review_rec = CampaignPartnershipReview.query.filter_by(
        campaign_id=campaign_id, year=eval_year
    ).first()
    now_utc = datetime.now(timezone.utc)
    if not review_rec:
        review_rec = CampaignPartnershipReview(
            campaign_id=campaign_id,
            year=eval_year,
            cycle_label=eval_payload["cycle_label"],
            status="committed",
            evaluation_data=json.dumps(eval_payload),
            committed_at=now_utc,
        )
        db.session.add(review_rec)
    else:
        review_rec.status = "committed"
        review_rec.evaluation_data = json.dumps(eval_payload)
        review_rec.committed_at = now_utc

    db.session.flush()

    from models import CampaignPlayer
    if CampaignPlayer.query.filter_by(campaign_id=campaign_id).count() > 0:
        from services.player_service import sync_all_club_player_bonuses_and_caps
        sync_all_club_player_bonuses_and_caps(campaign_id)

    # 4. Nếu chiến dịch đang ở giai đoạn 'open_qualifier' của mùa giải mới và chưa đá trận nào,
    # khởi tạo lại danh sách 16 đội Non-Partner của Open Qualifier theo danh sách Partner mới!
    if camp.current_stage == "open_qualifier":
        oq_stage = CampaignStage.query.filter_by(
            campaign_id=campaign_id, year=camp.current_year, stage_key="open_qualifier"
        ).first()
        if oq_stage:
            try:
                oq_data = json.loads(oq_stage.stage_data or "{}")
                any_completed = False
                for r_data in oq_data.get("regions", {}).values():
                    for m in r_data.get("swiss_matches", []):
                        if m.get("status") == "completed":
                            any_completed = True
                            break
                if not any_completed:
                    from services.campaign_service import init_campaign_open_qualifier
                    init_campaign_open_qualifier(campaign_id)
            except Exception:
                pass

    db.session.commit()
    return {
        "success": True,
        "campaign_id": campaign_id,
        "evaluation_year": eval_year,
        "cycle_label": eval_payload["cycle_label"],
        "status": "committed",
        "retained_count": len(retained_teams),
        "promoted_count": len(promoted_teams),
        "demoted_count": len(demoted_teams),
        "promoted_teams": promoted_teams,
        "demoted_teams": demoted_teams,
    }
