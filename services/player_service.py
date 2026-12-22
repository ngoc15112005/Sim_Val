"""
services/player_service.py — Dịch vụ Quản lý Tuyển thủ, Đội hình, Quỹ lương & Biến động Tiền mùa giải (v2.0).
"""

from __future__ import annotations
import json
import random
from typing import Dict, List, Any, Optional
from sqlalchemy.orm import joinedload

from models import (
    db, Club, Campaign, CampaignClubState, CampaignStage, CampaignPlayer, CampaignStagePlacement,
    CampaignMatchRecord, CampaignPlayerTeamStint, CampaignPlayerPlacement, CampaignPlayerEvent,
    CampaignTransferLog, CampaignStoryline,
)
from config import format_usd
from engine.partnership import SUBREGION_METADATA, get_club_country_info
from engine.players_data import (
    CORE_ROLES,
    ALL_ROLES,
    MAX_STARTERS,
    MAX_BENCH,
    MAX_FOREIGN_STARTERS,
    REAL_LIFE_ROSTERS,
    REAL_LIFE_FREE_AGENTS,
    is_real_life_igl,
    get_real_life_accolades,
)
from engine.player_engine import (
    clamp_bonus,
    calculate_player_salary,
    roll_player_salary_factor,
    choose_contract_years,
    calculate_buyout_fee,
    calculate_dynamic_contract_offer,
    evaluate_contract_value,
    format_usd_k_short,
    get_contract_type_meta,
    get_club_salary_cap,
    get_club_import_openness,
    is_foreign_player,
    is_cross_region_import,
    calculate_roster_bonus,
    calculate_roster_payroll,
    check_4_roles_covered,
    validate_roster_lineup,
    generate_authentic_ign,
    generate_rookie_player_dict,
    roll_rookie_bonus_rating,
    evaluate_offseason_player_events,
    pick_ai_replacement_player,
    generate_rostermania_plan,
    pick_igl_successor,
    POSTURE_LABELS,
    get_growth_threshold,
    get_warning_threshold,
    apply_merit_or_warning_delta,
    compute_stage_merit_awards,
)


def build_campaign_accolades_map(
    campaign_id: int,
    players: Optional[List[CampaignPlayer]] = None,
) -> Dict[int, Dict[str, int]]:
    """Tổng hợp thành tích kép (VCT thực tế 2021–2026 + cúp / Match MVP / SVP tích lũy trong chiến dịch)
    cho toàn bộ hoặc một tập tuyển thủ bằng 2–3 truy vấn GROUP BY siêu nhẹ.
    """
    if players is None:
        players = CampaignPlayer.query.filter_by(campaign_id=campaign_id).all()
    if not players:
        return {}

    p_ids = [p.id for p in players if p.id is not None]
    acc_map: Dict[int, Dict[str, int]] = {}
    for p in players:
        acc_map[p.id] = get_real_life_accolades(p.ign) if p.is_real_life else get_real_life_accolades(None)

    if not p_ids:
        return acc_map

    intl_rank2_keys = {"champion", "major", "master", "ewc", "gauntlet"}
    pl_q = CampaignPlayerPlacement.query.filter(
        CampaignPlayerPlacement.campaign_id == campaign_id,
        CampaignPlayerPlacement.roster_slot == "starter",
        CampaignPlayerPlacement.rank.in_([1, 2]),
    )
    if len(p_ids) <= 120:
        pl_q = pl_q.filter(CampaignPlayerPlacement.player_id.in_(p_ids))
    for pp in pl_q.all():
        bkt = acc_map.get(pp.player_id)
        if bkt is None:
            continue
        if pp.rank == 1:
            if pp.stage_key == "champion":
                bkt["champions_titles"] += 1
            elif pp.stage_key in ("major", "master"):
                bkt["masters_titles"] += 1
            elif pp.stage_key in ("ewc", "gauntlet"):
                bkt["ewc_gauntlet_titles"] += 1
            elif pp.stage_key in ("kickoff", "stage1", "stage2"):
                bkt["regional_titles"] += 1
        elif pp.rank == 2 and pp.stage_key in intl_rank2_keys:
            bkt["intl_runners_up"] += 1

    mvp_q = (
        db.session.query(CampaignMatchRecord.mvp_player_id, db.func.count(CampaignMatchRecord.id))
        .filter(CampaignMatchRecord.campaign_id == campaign_id, CampaignMatchRecord.mvp_player_id.isnot(None))
    )
    if len(p_ids) <= 120:
        mvp_q = mvp_q.filter(CampaignMatchRecord.mvp_player_id.in_(p_ids))
    for pid_raw, cnt in mvp_q.group_by(CampaignMatchRecord.mvp_player_id).all():
        bkt = acc_map.get(int(pid_raw))
        if bkt is not None:
            bkt["mvp_count"] += int(cnt or 0)

    # Count in-campaign International Grand Final MVPs as tournament_mvps (Finals MVP)
    intl_gf_q = (
        db.session.query(CampaignMatchRecord.mvp_player_id, db.func.count(CampaignMatchRecord.id))
        .filter(
            CampaignMatchRecord.campaign_id == campaign_id,
            CampaignMatchRecord.mvp_player_id.isnot(None),
            CampaignMatchRecord.stage_key.in_(intl_rank2_keys),
            CampaignMatchRecord.round_name.ilike("%grand_final%"),
            ~CampaignMatchRecord.round_name.ilike("%third%"),
            ~CampaignMatchRecord.round_name.ilike("%lower_final%"),
        )
    )
    if len(p_ids) <= 120:
        intl_gf_q = intl_gf_q.filter(CampaignMatchRecord.mvp_player_id.in_(p_ids))
    for pid_raw, cnt in intl_gf_q.group_by(CampaignMatchRecord.mvp_player_id).all():
        bkt = acc_map.get(int(pid_raw))
        if bkt is not None:
            bkt["tournament_mvps"] += int(cnt or 0)

    svp_q = (
        db.session.query(CampaignMatchRecord.svp_player_id, db.func.count(CampaignMatchRecord.id))
        .filter(CampaignMatchRecord.campaign_id == campaign_id, CampaignMatchRecord.svp_player_id.isnot(None))
    )
    if len(p_ids) <= 120:
        svp_q = svp_q.filter(CampaignMatchRecord.svp_player_id.in_(p_ids))
    for pid_raw, cnt in svp_q.group_by(CampaignMatchRecord.svp_player_id).all():
        bkt = acc_map.get(int(pid_raw))
        if bkt is not None:
            bkt["svp_count"] += int(cnt or 0)

    # Fold archived year-end player awards (Top 10 World + Regional Role Top 3) into valuation
    hof_stages = (
        CampaignStage.query
        .filter(
            CampaignStage.campaign_id == campaign_id,
            CampaignStage.stage_key.like("hof_year_%"),
        )
        .all()
    )
    for hs in hof_stages:
        pa = None
        if hs.stage_data:
            try:
                parsed = json.loads(hs.stage_data)
                cand = parsed.get("player_awards")
                if isinstance(cand, dict) and cand.get("has_data"):
                    pa = cand
            except Exception:
                pa = None
        if pa is None and hs.year:
            pa = compute_year_end_player_awards(campaign_id, hs.year, skip_backfill=True)
        if not pa or not pa.get("has_data"):
            continue

        for item in pa.get("world_top_10", []):
            pid_a = item.get("player_id")
            rk_a = int(item.get("rank") or 99)
            bkt = acc_map.get(pid_a) if pid_a is not None else None
            if bkt is None:
                continue
            if rk_a == 1:
                bkt["world_poty_count"] += 1
            elif rk_a <= 3:
                bkt["world_top3_count"] += 1
            elif rk_a <= 10:
                bkt["world_top10_count"] += 1

        # Count at most 1 regional role award tier per player per year (best finish) so dual Flex/IGL winners stay balanced
        best_role_rank_by_pid: Dict[int, int] = {}
        for role_dict in (pa.get("regional_role_awards") or {}).values():
            for top_list in (role_dict or {}).values():
                for item in top_list or []:
                    pid_a = item.get("player_id")
                    rk_a = int(item.get("rank") or 99)
                    if pid_a is None:
                        continue
                    prev_rk = best_role_rank_by_pid.get(pid_a, 99)
                    if rk_a < prev_rk:
                        best_role_rank_by_pid[pid_a] = rk_a
        for pid_a, best_rk in best_role_rank_by_pid.items():
            bkt = acc_map.get(pid_a)
            if bkt is None:
                continue
            if best_rk == 1:
                bkt["regional_role_1st"] += 1
            elif best_rk <= 3:
                bkt["regional_role_top3"] += 1

    return acc_map


def _initial_club_bonus_for_tier(club_rating: int, slot_idx: int) -> int:
    """Phân bổ chỉ số khởi tạo nhẹ [0..+2] cho các đội Tier-2/3 chưa nằm trong danh sách thực tế,
    đảm bảo tổng bonus hợp lý và không làm vỡ cân bằng.
    """
    if club_rating >= 82:
        pattern = [2, 1, 1, 1, 0]
    elif club_rating >= 75:
        pattern = [1, 1, 1, 0, 0]
    else:
        pattern = [1, 0, 0, 0, 0]
    return pattern[slot_idx % 5]


def initialize_campaign_players(campaign_id: int, start_year: int = 2027) -> int:
    """Khởi tạo toàn bộ pool tuyển thủ ban đầu (thực tế + sinh chuẩn bản sắc cho đủ 96 CLB)
    và đồng bộ quỹ lương + player_bonus vào CampaignClubState.
    """
    existing_cnt = CampaignPlayer.query.filter_by(campaign_id=campaign_id).count()
    if existing_cnt > 0:
        return existing_cnt

    rng = random.Random(campaign_id * 1009 + start_year)
    club_states = (
        CampaignClubState.query
        .options(joinedload(CampaignClubState.club).joinedload(Club.region))
        .filter_by(campaign_id=campaign_id)
        .all()
    )

    used_igns: set[str] = set()
    # Thu thập trước IGN của các đội thực tế & free agents để không trùng
    for roster in REAL_LIFE_ROSTERS.values():
        for entry in roster:
            used_igns.add(entry[0].lower())
    for fa in REAL_LIFE_FREE_AGENTS:
        used_igns.add(fa[0].lower())

    created_count = 0
    created_players: List[tuple[CampaignPlayer, Optional[Club]]] = []

    for cs in club_states:
        club = cs.club
        if not club:
            continue
        reg_slug = club.region.slug if club.region else "pacific"
        c_info = get_club_country_info(club.short_code, reg_slug)
        c_code = c_info["country_code"]

        cap = cs.salary_cap if (cs.salary_cap and cs.salary_cap > 0) else get_club_salary_cap(
            club.short_code, bool(cs.is_partner), reg_slug,
            owner_tier=cs.owner_tier, cash_reserve=cs.cash_reserve, media_rating=cs.media_rating,
            consecutive_deficit_years=cs.consecutive_deficit_years or 0,
        )
        cs.salary_cap = cap

        roster_entries = REAL_LIFE_ROSTERS.get(club.short_code)
        starters_bonus_sum = 0
        seeded_payroll = 0

        if roster_entries:
            for ign, age, nat, p_role, b_val, sec_role, is_flx in roster_entries:
                b = clamp_bonus(b_val)
                flx_bool = bool(is_flx or p_role == "Flex")
                igl_bool = is_real_life_igl(ign)
                rl_acc = get_real_life_accolades(ign)
                s_factor = roll_player_salary_factor(b, age, is_real_life=True, is_igl=igl_bool, rng=rng)
                c_yrs = choose_contract_years(
                    b, age, is_partner=bool(cs.is_partner), is_igl=igl_bool, staggered_initial=True, rng=rng
                )
                offer = calculate_dynamic_contract_offer(
                    bonus_rating=b,
                    age=age,
                    is_flex=flx_bool,
                    is_igl=igl_bool,
                    nationality=nat,
                    club_region_slug=reg_slug,
                    club_country_code=c_code,
                    is_partner=bool(cs.is_partner),
                    owner_tier=int(cs.owner_tier or 2),
                    roster_slot="starter",
                    contract_years=c_yrs,
                    salary_factor=s_factor,
                    champions_titles=rl_acc["champions_titles"],
                    masters_titles=rl_acc["masters_titles"],
                    ewc_gauntlet_titles=rl_acc["ewc_gauntlet_titles"],
                    regional_titles=rl_acc["regional_titles"],
                    tournament_mvps=rl_acc["tournament_mvps"],
                    rng=rng,
                )
                sal = int(offer["salary"])
                seeded_payroll += sal
                cp = CampaignPlayer(
                    campaign_id=campaign_id,
                    club_id=club.id,
                    ign=ign,
                    real_name=ign,
                    age=age,
                    nationality=nat,
                    region_slug=reg_slug,
                    primary_role=p_role,
                    secondary_role=sec_role,
                    is_flex=flx_bool,
                    is_igl=igl_bool,
                    bonus_rating=b,
                    salary=sal,
                    contract_years=c_yrs,
                    contract_start_year=start_year,
                    contract_end_year=start_year + c_yrs - 1,
                    contract_type=offer["contract_type"],
                    buyout_fee=offer["buyout_fee"],
                    signing_bonus=offer["signing_bonus"],
                    salary_factor=s_factor,
                    roster_slot="starter",
                    status="active",
                    debut_year=start_year - max(1, age - 18),
                    seasons_played=max(1, age - 19),
                    is_custom=False,
                    is_real_life=True,
                )
                db.session.add(cp)
                created_players.append((cp, club))
                starters_bonus_sum += b
                created_count += 1
        else:
            # Sinh 5 tuyển thủ chuẩn 4 Role + 1 Flex/thứ 5 mang quốc tịch bản địa
            roles_5 = ["Duelist", "Initiator", "Controller", "Sentinel", rng.choice(["Flex", "Initiator", "Controller"])]
            for idx, r_name in enumerate(roles_5):
                is_flx = (r_name == "Flex") or (rng.random() < 0.08)
                b = _initial_club_bonus_for_tier(club.base_rating or 74, idx)
                p_age = rng.randint(18, 25)
                # Xác suất nhỏ ngoại binh ngay từ mùa 1 dựa trên import_openness
                openness = get_club_import_openness(club.short_code, c_code)
                nat = c_code
                if idx == 4 and rng.random() < (openness * 0.5):
                    same_reg_codes = [k for k, m in SUBREGION_METADATA.items() if m["region"] == reg_slug and k != c_code]
                    if same_reg_codes:
                        nat = rng.choice(same_reg_codes)

                ign = generate_authentic_ign(nat, used_igns, rng=rng)
                sec = rng.choice([cr for cr in CORE_ROLES if cr != r_name]) if (is_flx or rng.random() < 0.2) else None
                igl_bool = (idx == 1)
                s_factor = roll_player_salary_factor(b, p_age, is_real_life=False, is_igl=igl_bool, rng=rng)
                c_yrs = choose_contract_years(
                    b, p_age, is_partner=bool(cs.is_partner), is_igl=igl_bool, staggered_initial=True, rng=rng
                )
                offer = calculate_dynamic_contract_offer(
                    bonus_rating=b,
                    age=p_age,
                    is_flex=is_flx,
                    is_igl=igl_bool,
                    nationality=nat,
                    club_region_slug=reg_slug,
                    club_country_code=c_code,
                    is_partner=bool(cs.is_partner),
                    owner_tier=int(cs.owner_tier or 2),
                    roster_slot="starter",
                    contract_years=c_yrs,
                    salary_factor=s_factor,
                    rng=rng,
                )
                sal = int(offer["salary"])
                seeded_payroll += sal
                cp = CampaignPlayer(
                    campaign_id=campaign_id,
                    club_id=club.id,
                    ign=ign,
                    real_name=ign,
                    age=p_age,
                    nationality=nat,
                    region_slug=reg_slug,
                    primary_role=r_name,
                    secondary_role=sec,
                    is_flex=is_flx,
                    is_igl=igl_bool,
                    bonus_rating=b,
                    salary=sal,
                    contract_years=c_yrs,
                    contract_start_year=start_year,
                    contract_end_year=start_year + c_yrs - 1,
                    contract_type=offer["contract_type"],
                    buyout_fee=offer["buyout_fee"],
                    signing_bonus=offer["signing_bonus"],
                    salary_factor=s_factor,
                    roster_slot="starter",
                    status="active",
                    debut_year=start_year - max(0, p_age - 18),
                    seasons_played=max(0, p_age - 19),
                    is_custom=False,
                    is_real_life=False,
                )
                db.session.add(cp)
                created_players.append((cp, club))
                starters_bonus_sum += b
                created_count += 1

        cs.player_bonus = starters_bonus_sum
        if seeded_payroll > (cs.salary_cap or 0):
            # Tự mở cap khởi điểm nếu hợp đồng thực tế/bất đối xứng ban đầu vượt nhẹ cap nền
            cs.salary_cap = int(((seeded_payroll + 19) // 10) * 10)

    # Tạo Pool Tuyển thủ Tự do (Free Agents) thực tế + dự trữ vùng để thị trường chuyển nhượng hoạt động ngay
    for ign, age, nat, p_role, b_val, sec_role, is_flx, reg_slug in REAL_LIFE_FREE_AGENTS:
        b = clamp_bonus(b_val)
        flx_bool = bool(is_flx or p_role == "Flex")
        igl_bool = is_real_life_igl(ign)
        rl_acc = get_real_life_accolades(ign)
        s_factor = roll_player_salary_factor(b, age, is_real_life=True, is_igl=igl_bool, rng=rng)
        sal = calculate_dynamic_contract_offer(
            bonus_rating=b,
            age=age,
            is_flex=flx_bool,
            is_igl=igl_bool,
            nationality=nat,
            club_region_slug=reg_slug,
            club_country_code=nat,
            is_partner=True,
            owner_tier=2,
            roster_slot="free_agent",
            contract_years=0,
            salary_factor=s_factor,
            champions_titles=rl_acc["champions_titles"],
            masters_titles=rl_acc["masters_titles"],
            ewc_gauntlet_titles=rl_acc["ewc_gauntlet_titles"],
            regional_titles=rl_acc["regional_titles"],
            tournament_mvps=rl_acc["tournament_mvps"],
            rng=rng,
        )["salary"]
        fa = CampaignPlayer(
            campaign_id=campaign_id,
            club_id=None,
            ign=ign,
            real_name=ign,
            age=age,
            nationality=nat,
            region_slug=reg_slug,
            primary_role=p_role,
            secondary_role=sec_role,
            is_flex=flx_bool,
            is_igl=igl_bool,
            bonus_rating=b,
            salary=sal,
            contract_years=0,
            contract_start_year=None,
            contract_end_year=None,
            contract_type="free_agent",
            buyout_fee=0,
            signing_bonus=0,
            salary_factor=s_factor,
            roster_slot="free_agent",
            status="free_agent",
            debut_year=start_year - max(1, age - 18),
            seasons_played=max(1, age - 19),
            is_custom=False,
            is_real_life=True,
            career_note="Ngôi sao tự do sẵn sàng gia nhập thị trường VCT",
        )
        db.session.add(fa)
        created_players.append((fa, None))
        created_count += 1

    # Bổ sung thêm ~52 Free Agents phân bố khắp các quốc gia/tiểu khu vực (để Hàn, VN, BR, CN... luôn có hàng nội địa)
    all_codes = list(SUBREGION_METADATA.keys())
    for i in range(52):
        cc = all_codes[i % len(all_codes)]
        reg_slug = SUBREGION_METADATA[cc]["region"]
        role = CORE_ROLES[i % 4]
        rookie_d = generate_rookie_player_dict(
            country_code=cc,
            region_slug=reg_slug,
            debut_year=start_year,
            role=role,
            existing_igns=used_igns,
            age=rng.randint(18, 25),
            rng=rng,
        )
        fa = CampaignPlayer(
            campaign_id=campaign_id,
            club_id=None,
            ign=rookie_d["ign"],
            real_name=rookie_d["ign"],
            age=rookie_d["age"],
            nationality=cc,
            region_slug=reg_slug,
            primary_role=rookie_d["primary_role"],
            secondary_role=rookie_d["secondary_role"],
            is_flex=rookie_d["is_flex"],
            is_igl=bool(rookie_d.get("is_igl", False)),
            bonus_rating=rookie_d["bonus_rating"],
            salary=rookie_d["salary"],
            roster_slot="free_agent",
            status="free_agent",
            debut_year=start_year,
            seasons_played=max(0, rookie_d["age"] - 19),
            is_custom=False,
            is_real_life=False,
            career_note=f"Tuyển thủ tự do khu vực {SUBREGION_METADATA[cc]['short_name']}",
        )
        db.session.add(fa)
        created_players.append((fa, None))
        created_count += 1

    db.session.flush()
    for cp_obj, club_obj in created_players:
        _seed_initial_player_history(campaign_id, cp_obj, club_obj, start_year)
    db.session.flush()
    ensure_all_clubs_have_igl(campaign_id, eff_year=start_year, stage_key="preseason", log_event=False)
    db.session.flush()
    return created_count


def ensure_club_has_igl(
    campaign_id: int,
    club_id: int,
    eff_year: Optional[int] = None,
    stage_key: str = "preseason",
    log_event: bool = True,
) -> Optional[CampaignPlayer]:
    """Đảm bảo 1 CLB có ít nhất 1 IGL trong đội hình chính (5 starters).
    Nếu chưa có ai giữ vai trò IGL, tự động đôn 1 tuyển thủ phù hợp nhất (ưu tiên role hỗ trợ + tuổi/kinh nghiệm + thâm niên).
    Không ghi đè lương hợp đồng đang khóa; lương mới có phụ phí IGL sẽ áp dụng ở kỳ gia hạn/chuyển nhượng tiếp theo.
    """
    starters = CampaignPlayer.query.filter_by(
        campaign_id=campaign_id,
        club_id=club_id,
        status="active",
        roster_slot="starter",
    ).all()
    if not starters or any(bool(p.is_igl) for p in starters):
        return None

    camp = db.session.get(Campaign, campaign_id)
    cur_yr = int(eff_year or (camp.current_year if camp else 2027))
    club = db.session.get(Club, club_id)

    st_ids = [p.id for p in starters]
    tenure_map: Dict[int, int] = {}
    if st_ids:
        for sr in CampaignPlayerTeamStint.query.filter(
            CampaignPlayerTeamStint.campaign_id == campaign_id,
            CampaignPlayerTeamStint.club_id == club_id,
            CampaignPlayerTeamStint.player_id.in_(st_ids),
            CampaignPlayerTeamStint.is_current == True,
        ).all():
            tenure_map[sr.player_id] = max(0, cur_yr - int(sr.joined_year or cur_yr))

    s_dicts = [
        {
            "id": p.id,
            "ign": p.ign,
            "age": p.age,
            "primary_role": p.primary_role,
            "secondary_role": p.secondary_role,
            "is_flex": bool(p.is_flex or p.primary_role == "Flex"),
            "is_igl": bool(p.is_igl),
            "bonus_rating": p.bonus_rating,
            "seasons_played": p.seasons_played or 0,
        }
        for p in starters
    ]
    chosen_d, why = pick_igl_successor(s_dicts, club_tenure_map=tenure_map)
    if not chosen_d:
        return None
    chosen = next((p for p in starters if p.id == chosen_d["id"]), None)
    if not chosen:
        return None

    chosen.is_igl = True
    if log_event and club:
        title = f"Nhận băng đội trưởng IGL tại {club.short_code}"
        exists = CampaignPlayerEvent.query.filter_by(
            campaign_id=campaign_id, player_id=chosen.id, year=cur_yr, title=title
        ).first()
        if not exists:
            _log_player_event(
                campaign_id, chosen.id, cur_yr, "role_evolution",
                title,
                f"Được đôn lên làm Chỉ huy (IGL) sau khi đội hình thiếu IGL ({why}).",
                stage_key=stage_key, club=club,
            )
    return chosen


def ensure_all_clubs_have_igl(
    campaign_id: int,
    eff_year: Optional[int] = None,
    stage_key: str = "preseason",
    log_event: bool = True,
) -> List[Dict[str, Any]]:
    """Quét toàn bộ CLB đang thi đấu trong chiến dịch, đảm bảo 100% đội có ít nhất 1 IGL trong đội hình chính."""
    camp = db.session.get(Campaign, campaign_id)
    cur_yr = int(eff_year or (camp.current_year if camp else 2027))
    active_cids = [
        r[0] for r in db.session.query(CampaignPlayer.club_id)
        .filter(
            CampaignPlayer.campaign_id == campaign_id,
            CampaignPlayer.status == "active",
            CampaignPlayer.roster_slot == "starter",
            CampaignPlayer.club_id.isnot(None),
        )
        .distinct()
        .all()
    ]
    promoted: List[Dict[str, Any]] = []
    for cid in active_cids:
        chosen = ensure_club_has_igl(campaign_id, cid, eff_year=cur_yr, stage_key=stage_key, log_event=log_event)
        if chosen:
            cl = db.session.get(Club, cid)
            promoted.append({
                "club_id": cid,
                "club_code": cl.short_code if cl else str(cid),
                "player_id": chosen.id,
                "ign": chosen.ign,
                "age": chosen.age,
                "primary_role": chosen.primary_role,
            })
    return promoted


def sync_club_player_bonus(campaign_id: int, club_id: int) -> int:
    """Tính lại và lưu CampaignClubState.player_bonus từ danh sách Starters hiện tại của CLB."""
    starters = CampaignPlayer.query.filter_by(
        campaign_id=campaign_id,
        club_id=club_id,
        status="active",
        roster_slot="starter",
    ).all()
    bonus = calculate_roster_bonus([{"bonus_rating": p.bonus_rating} for p in starters])
    cs = CampaignClubState.query.filter_by(campaign_id=campaign_id, club_id=club_id).first()
    if cs:
        cs.player_bonus = bonus
    return bonus


def sync_all_club_player_bonuses_and_caps(campaign_id: int):
    """Đồng bộ hàng loạt player_bonus và salary_cap cho cả 96 CLB trong chiến dịch."""
    club_states = (
        CampaignClubState.query
        .options(joinedload(CampaignClubState.club).joinedload(Club.region))
        .filter_by(campaign_id=campaign_id)
        .all()
    )
    active_starters = CampaignPlayer.query.filter_by(
        campaign_id=campaign_id, status="active", roster_slot="starter"
    ).all()
    by_club: Dict[int, List[CampaignPlayer]] = {}
    for p in active_starters:
        if p.club_id:
            by_club.setdefault(p.club_id, []).append(p)

    for cs in club_states:
        if cs.club:
            reg_slug = cs.club.region.slug if cs.club.region else "pacific"
            cs.salary_cap = get_club_salary_cap(
                cs.club.short_code, bool(cs.is_partner), reg_slug,
                owner_tier=cs.owner_tier, cash_reserve=cs.cash_reserve, media_rating=cs.media_rating,
                consecutive_deficit_years=cs.consecutive_deficit_years or 0,
            )
        plist = by_club.get(cs.club_id, [])
        cs.player_bonus = calculate_roster_bonus([{"bonus_rating": p.bonus_rating} for p in plist])


def get_campaign_players(
    campaign_id: int,
    region_slug: Optional[str] = None,
    club_id: Optional[int] = None,
    status: Optional[str] = None,
    role: Optional[str] = None,
    nationality: Optional[str] = None,
    search: Optional[str] = None,
    is_igl: Optional[str] = None,
    contract_filter: Optional[str] = None,
    sort_by: Optional[str] = None,
) -> Dict[str, Any]:
    """Lấy danh sách tuyển thủ trong chiến dịch kèm thông kê tổng quan & lọc hợp đồng."""
    camp = db.session.get(Campaign, campaign_id)
    cur_year = camp.current_year if camp else 2027
    q = (
        CampaignPlayer.query
        .options(joinedload(CampaignPlayer.club).joinedload(Club.region))
        .filter_by(campaign_id=campaign_id)
    )
    if region_slug and region_slug != "all":
        q = q.filter_by(region_slug=region_slug)
    if club_id:
        q = q.filter_by(club_id=int(club_id))
    if status and status != "all":
        q = q.filter_by(status=status)
    if nationality and nationality != "all":
        q = q.filter_by(nationality=nationality)
    if role and role != "all":
        if role == "Flex":
            q = q.filter((CampaignPlayer.primary_role == "Flex") | (CampaignPlayer.is_flex == True))
        else:
            q = q.filter_by(primary_role=role)
    if is_igl is not None and str(is_igl).strip().lower() not in ("", "all"):
        igl_norm = str(is_igl).strip().lower()
        if igl_norm in ("1", "true", "igl", "yes"):
            q = q.filter(CampaignPlayer.is_igl == True)
        elif igl_norm in ("0", "false", "non_igl", "no"):
            q = q.filter((CampaignPlayer.is_igl == False) | (CampaignPlayer.is_igl.is_(None)))
    if search and search.strip():
        term = f"%{search.strip()}%"
        q = q.filter(CampaignPlayer.ign.ilike(term))

    players = q.order_by(
        CampaignPlayer.bonus_rating.desc(),
        CampaignPlayer.salary.desc(),
        CampaignPlayer.age.asc(),
        CampaignPlayer.ign.asc(),
    ).all()

    acc_map = build_campaign_accolades_map(campaign_id, players)
    p_dicts = [p.to_dict(current_year=cur_year, accolades=acc_map.get(p.id)) for p in players]
    if contract_filter and contract_filter != "all":
        cf = str(contract_filter).lower()
        if cf == "expiring":
            p_dicts = [d for d in p_dicts if d["is_expiring"]]
        elif cf == "1yr":
            p_dicts = [d for d in p_dicts if d["status"] == "active" and d["contract_years"] == 1]
        elif cf == "2yr":
            p_dicts = [d for d in p_dicts if d["status"] == "active" and d["contract_years"] == 2]
        elif cf == "3yr":
            p_dicts = [d for d in p_dicts if d["status"] == "active" and d["contract_years"] == 3]
        elif cf == "steal":
            p_dicts = [d for d in p_dicts if d["contract_value_tag"] in ("steal", "value")]
        elif cf == "albatross":
            p_dicts = [d for d in p_dicts if d["contract_value_tag"] in ("overpaid", "albatross")]

    if sort_by == "salary_desc":
        p_dicts.sort(key=lambda d: (-int(d["salary"] or 0), -int(d["bonus_rating"] or 0)))
    elif sort_by == "salary_asc":
        p_dicts.sort(key=lambda d: (int(d["salary"] or 0), -int(d["bonus_rating"] or 0)))
    elif sort_by == "buyout_desc":
        p_dicts.sort(key=lambda d: (-int(d["buyout_fee"] or 0), -int(d["salary"] or 0)))
    elif sort_by == "contract_end":
        p_dicts.sort(key=lambda d: (int(d["contract_end_year"] or 9999), -int(d["salary"] or 0)))

    all_counts = (
        db.session.query(CampaignPlayer.status, db.func.count(CampaignPlayer.id))
        .filter_by(campaign_id=campaign_id)
        .group_by(CampaignPlayer.status)
        .all()
    )
    counts_map = {st: cnt for st, cnt in all_counts}

    return {
        "players": p_dicts,
        "current_year": cur_year,
        "counts": {
            "active": counts_map.get("active", 0),
            "free_agent": counts_map.get("free_agent", 0),
            "retired": counts_map.get("retired", 0),
            "total": sum(counts_map.values()),
        },
        "subregions": list(SUBREGION_METADATA.values()),
        "roles": list(ALL_ROLES),
    }


def get_campaign_clubs_roster_summary(campaign_id: int) -> Dict[int, Dict[str, Any]]:
    """Lấy tóm tắt nhanh đội hình (5 starters, payroll, roles_ok, player_bonus) của cả 96 CLB bằng 1 query."""
    active_players = CampaignPlayer.query.filter_by(
        campaign_id=campaign_id, status="active"
    ).all()

    by_club: Dict[int, Dict[str, List[Dict[str, Any]]]] = {}
    for p in active_players:
        if not p.club_id:
            continue
        bucket = by_club.setdefault(p.club_id, {"starter": [], "bench": []})
        slot = "starter" if p.roster_slot == "starter" else "bench"
        bucket[slot].append({
            "ign": p.ign,
            "primary_role": p.primary_role,
            "secondary_role": p.secondary_role,
            "is_flex": bool(p.is_flex or p.primary_role == "Flex"),
            "is_igl": bool(p.is_igl),
            "bonus_rating": clamp_bonus(p.bonus_rating),
            "salary": p.salary,
            "nationality": p.nationality,
        })

    summaries: Dict[int, Dict[str, Any]] = {}
    for cid, slots in by_club.items():
        starters = slots["starter"]
        bench = slots["bench"]
        roles_ok, _, missing = check_4_roles_covered(starters)
        payroll = sum(s["salary"] for s in starters) + sum(b["salary"] for b in bench)
        summaries[cid] = {
            "starter_count": len(starters),
            "bench_count": len(bench),
            "roles_ok": roles_ok,
            "missing_roles": missing,
            "payroll": payroll,
            "starter_igns": [f"{s['ign']} (+{s['bonus_rating']})" for s in starters],
        }
    return summaries


def get_club_roster_details(campaign_id: int, club_id: int) -> Dict[str, Any]:
    """Lấy chi tiết đội hình, 4 Role check, Quỹ lương, Ngoại binh và Free Agents khả dụng cho 1 CLB."""
    club = db.session.get(Club, club_id)
    if not club:
        raise ValueError("Không tìm thấy CLB")

    cs = CampaignClubState.query.filter_by(campaign_id=campaign_id, club_id=club_id).first()
    if not cs:
        raise ValueError("Không tìm thấy dữ liệu CLB trong chiến dịch này")

    camp = db.session.get(Campaign, campaign_id)
    cur_year = camp.current_year if camp else 2027
    reg_slug = club.region.slug if club.region else "pacific"
    c_info = get_club_country_info(club.short_code, reg_slug)
    salary_cap = cs.salary_cap or get_club_salary_cap(club.short_code, bool(cs.is_partner), reg_slug)

    club_players = (
        CampaignPlayer.query
        .filter_by(campaign_id=campaign_id, club_id=club_id, status="active")
        .order_by(CampaignPlayer.roster_slot.desc(), CampaignPlayer.salary.desc(), CampaignPlayer.bonus_rating.desc())
        .all()
    )
    club_acc_map = build_campaign_accolades_map(campaign_id, club_players)
    starters = [p.to_dict(current_year=cur_year, accolades=club_acc_map.get(p.id)) for p in club_players if p.roster_slot == "starter"]
    bench = [p.to_dict(current_year=cur_year, accolades=club_acc_map.get(p.id)) for p in club_players if p.roster_slot == "bench"]

    is_valid, errors, metrics = validate_roster_lineup(
        starters=starters,
        bench=bench,
        club_country_code=c_info["country_code"],
        club_region_slug=reg_slug,
        salary_cap=salary_cap,
        strict_starter_count=True,
    )

    all_active_d = starters + bench
    metrics["current_year"] = cur_year
    metrics["expiring_count"] = sum(1 for d in all_active_d if d.get("is_expiring"))
    metrics["committed_next_year"] = sum(int(d.get("salary") or 0) for d in all_active_d if int(d.get("years_remaining") or 0) >= 2)
    metrics["avg_contract_years"] = round(sum(int(d.get("contract_years") or 1) for d in all_active_d) / max(1, len(all_active_d)), 2) if all_active_d else 0.0
    metrics["total_buyout_value_k"] = sum(int(d.get("buyout_fee") or 0) for d in all_active_d)

    fa_players = (
        CampaignPlayer.query
        .filter_by(campaign_id=campaign_id, status="free_agent")
        .order_by(CampaignPlayer.bonus_rating.desc(), CampaignPlayer.salary.desc(), CampaignPlayer.age.asc())
        .all()
    )

    fa_acc_map = build_campaign_accolades_map(campaign_id, fa_players)
    # Gợi ý ưu tiên Free Agents cùng quốc gia / khu vực lên đầu danh sách
    fa_list = []
    for fa in fa_players:
        d = fa.to_dict(current_year=cur_year, accolades=fa_acc_map.get(fa.id))
        d["is_foreign_for_club"] = is_foreign_player(fa.nationality, c_info["country_code"], reg_slug)
        fa_list.append(d)
    fa_list.sort(key=lambda x: (
        1 if x["is_foreign_for_club"] else 0,
        0 if x["region_slug"] == reg_slug else 1,
        -x["bonus_rating"],
        x["age"],
    ))

    return {
        "club": club.to_dict(),
        "club_state": cs.to_dict(),
        "current_year": cur_year,
        "import_openness": get_club_import_openness(club.short_code, c_info["country_code"]),
        "starters": starters,
        "bench": bench,
        "validation": {
            "is_valid": is_valid,
            "errors": errors,
            "metrics": metrics,
        },
        "free_agents": fa_list,
    }


def update_club_roster_bulk(
    campaign_id: int,
    club_id: int,
    starter_ids: List[int],
    bench_ids: Optional[List[int]] = None,
    contract_terms: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Cập nhật toàn bộ đội hình CLB (cho phép ký từ Free Agent, đẩy xuống Bench hoặc thanh lý về FA).
    Giữ nguyên lương hợp đồng đã ký cho tuyển thủ tiếp tục ở lại đúng vị trí; hỗ trợ tùy chọn contract_terms (1-3 năm, lương).
    Kiểm tra nghiêm ngặt: Đúng 5 Starters, phủ đủ 4 Role cốt lõi, tối đa 2 Ngoại binh, trong Quỹ lương!
    """
    club = db.session.get(Club, club_id)
    if not club:
        raise ValueError("Không tìm thấy CLB")

    cs = CampaignClubState.query.filter_by(campaign_id=campaign_id, club_id=club_id).first()
    if not cs:
        raise ValueError("Không tìm thấy trạng thái CLB")

    camp = db.session.get(Campaign, campaign_id)
    cur_year = camp.current_year if camp else 2027
    cur_stage = camp.current_stage if camp else None

    reg_slug = club.region.slug if club.region else "pacific"
    c_info = get_club_country_info(club.short_code, reg_slug)
    salary_cap = cs.salary_cap or get_club_salary_cap(club.short_code, bool(cs.is_partner), reg_slug)
    terms_map = contract_terms if isinstance(contract_terms, dict) else {}

    s_ids = [int(pid) for pid in (starter_ids or [])]
    b_ids = [int(pid) for pid in (bench_ids or []) if int(pid) not in s_ids]

    if len(set(s_ids)) != len(s_ids):
        raise ValueError("Danh sách Starters có ID trùng lặp")

    target_ids = s_ids + b_ids
    selected_players = (
        CampaignPlayer.query
        .filter(CampaignPlayer.campaign_id == campaign_id, CampaignPlayer.id.in_(target_ids))
        .all()
        if target_ids else []
    )
    by_id = {p.id: p for p in selected_players}

    for pid in target_ids:
        p = by_id.get(pid)
        if not p:
            raise ValueError(f"Không tìm thấy tuyển thủ ID {pid}")
        if p.status == "retired":
            raise ValueError(f"Tuyển thủ {p.ign} đã giải nghệ, không thể đăng ký thi đấu")
        if p.club_id is not None and p.club_id != club_id:
            raise ValueError(f"Tuyển thủ {p.ign} đang thuộc biên chế CLB khác")

    def _resolve_target_contract(p: CampaignPlayer, target_slot: str) -> Dict[str, Any]:
        t_ovr = terms_map.get(str(p.id)) or terms_map.get(p.id) or {}
        same_club = (p.club_id == club_id and p.status == "active")
        same_slot = (same_club and p.roster_slot == target_slot)
        if same_slot and not t_ovr:
            return {
                "salary": int(p.salary or 60),
                "contract_years": int(p.contract_years or 1),
                "contract_start_year": p.contract_start_year or cur_year,
                "contract_end_year": p.contract_end_year or (cur_year + max(1, int(p.contract_years or 1)) - 1),
                "contract_type": p.contract_type or "standard",
                "buyout_fee": int(p.buyout_fee or 0),
                "signing_bonus": int(p.signing_bonus or 0),
            }
        if same_club and p.roster_slot != target_slot and not t_ovr:
            # Bench <-> Starter keeps contract years, adjusts wage 50% / 200% or dynamic offer
            if target_slot == "bench":
                new_s = max(25, int(round((p.salary or 60) * 0.5 / 5.0) * 5))
            else:
                new_s = int(round((p.salary or 30) * 2.0 / 5.0) * 5) if p.roster_slot == "bench" else int(p.salary or 60)
            yrs_left = max(1, int(p.contract_end_year or cur_year) - cur_year + 1)
            return {
                "salary": new_s,
                "contract_years": int(p.contract_years or yrs_left),
                "contract_start_year": p.contract_start_year or cur_year,
                "contract_end_year": p.contract_end_year or (cur_year + yrs_left - 1),
                "contract_type": p.contract_type or "standard",
                "buyout_fee": calculate_buyout_fee(new_s, yrs_left, p.bonus_rating, target_slot, bool(cs.is_partner)),
                "signing_bonus": int(p.signing_bonus or 0),
            }
        req_yrs = max(1, min(3, int(t_ovr.get("contract_years") or 0))) if t_ovr.get("contract_years") else choose_contract_years(
            p.bonus_rating, int(p.age or 21), is_partner=bool(cs.is_partner), is_igl=bool(p.is_igl)
        )
        p_acc = build_campaign_accolades_map(campaign_id, [p]).get(p.id, {})
        offer = calculate_dynamic_contract_offer(
            bonus_rating=p.bonus_rating,
            age=int(p.age or 21),
            is_flex=bool(p.is_flex or p.primary_role == "Flex"),
            is_igl=bool(p.is_igl),
            nationality=p.nationality,
            club_region_slug=reg_slug,
            club_country_code=c_info["country_code"],
            is_partner=bool(cs.is_partner),
            owner_tier=int(cs.owner_tier or 2),
            roster_slot=target_slot,
            contract_years=req_yrs,
            salary_factor=float(p.salary_factor or 1.0),
            champions_titles=int(p_acc.get("champions_titles", 0)),
            masters_titles=int(p_acc.get("masters_titles", 0)),
            ewc_gauntlet_titles=int(p_acc.get("ewc_gauntlet_titles", 0)),
            intl_runners_up=int(p_acc.get("intl_runners_up", 0)),
            regional_titles=int(p_acc.get("regional_titles", 0)),
            tournament_mvps=int(p_acc.get("tournament_mvps", 0)),
            mvp_count=int(p_acc.get("mvp_count", 0)),
            svp_count=int(p_acc.get("svp_count", 0)),
            world_poty_count=int(p_acc.get("world_poty_count", 0)),
            world_top3_count=int(p_acc.get("world_top3_count", 0)),
            world_top10_count=int(p_acc.get("world_top10_count", 0)),
            regional_role_1st=int(p_acc.get("regional_role_1st", 0)),
            regional_role_top3=int(p_acc.get("regional_role_top3", 0)),
            deterministic=True,
        )
        sal = int(t_ovr["salary"]) if t_ovr.get("salary") is not None else int(offer["salary"])
        sal = max(25 if target_slot == "bench" else 40, min(900 if target_slot == "bench" else 1800, sal))
        buyout = int(t_ovr["buyout_fee"]) if t_ovr.get("buyout_fee") is not None else calculate_buyout_fee(
            sal, req_yrs, p.bonus_rating, target_slot, bool(cs.is_partner),
            accolade_bonus_pct=int(offer.get("accolade_bonus_pct") or 0),
        )
        return {
            "salary": sal,
            "contract_years": req_yrs,
            "contract_start_year": cur_year,
            "contract_end_year": cur_year + req_yrs - 1,
            "contract_type": t_ovr.get("contract_type") or offer["contract_type"],
            "buyout_fee": max(0, buyout),
            "signing_bonus": int(offer["signing_bonus"]),
        }

    resolved_contracts: Dict[int, Dict[str, Any]] = {}
    starter_dicts = []
    for pid in s_ids:
        p = by_id[pid]
        rc = _resolve_target_contract(p, "starter")
        resolved_contracts[pid] = rc
        d = p.to_dict(current_year=cur_year)
        d["salary"] = rc["salary"]
        d["roster_slot"] = "starter"
        starter_dicts.append(d)

    bench_dicts = []
    for pid in b_ids:
        p = by_id[pid]
        rc = _resolve_target_contract(p, "bench")
        resolved_contracts[pid] = rc
        d = p.to_dict(current_year=cur_year)
        d["salary"] = rc["salary"]
        d["roster_slot"] = "bench"
        bench_dicts.append(d)

    is_valid, errors, metrics = validate_roster_lineup(
        starters=starter_dicts,
        bench=bench_dicts,
        club_country_code=c_info["country_code"],
        club_region_slug=reg_slug,
        salary_cap=salary_cap,
        strict_starter_count=True,
    )
    if not is_valid:
        raise ValueError(" | ".join(errors))

    current_club_players = CampaignPlayer.query.filter_by(
        campaign_id=campaign_id, club_id=club_id, status="active"
    ).all()
    prev_slot_by_id = {old_p.id: old_p.roster_slot for old_p in current_club_players}
    target_set = set(target_ids)
    for old_p in current_club_players:
        if old_p.id not in target_set:
            old_p.club_id = None
            old_p.status = "free_agent"
            old_p.roster_slot = "free_agent"
            old_p.contract_years = 0
            old_p.contract_start_year = None
            old_p.contract_end_year = None
            old_p.contract_type = "free_agent"
            old_p.buyout_fee = 0
            old_p.signing_bonus = 0
            old_p.salary = calculate_player_salary(old_p.bonus_rating, old_p.is_flex or old_p.primary_role == "Flex", "free_agent")
            _close_current_player_stint(old_p.id, cur_year, cur_stage, f"Rời {club.short_code} thành Free Agent")
            _log_player_event(
                campaign_id, old_p.id, cur_year, "released",
                f"Rời {club.short_code} ra thị trường Tự do",
                f"Kết thúc hợp đồng tại {club.name}.",
                stage_key=cur_stage, club=club,
            )

    # Cập nhật trạng thái mới cho Starters và Bench
    for slot_name, id_list in (("starter", s_ids), ("bench", b_ids)):
        slot_label = "Đội hình chính" if slot_name == "starter" else "Dự bị"
        for pid in id_list:
            p = by_id[pid]
            rc = resolved_contracts[pid]
            was_other = p.club_id != club_id
            prev_slot = prev_slot_by_id.get(pid)
            p.club_id = club_id
            p.status = "active"
            p.roster_slot = slot_name
            p.salary = rc["salary"]
            p.contract_years = rc["contract_years"]
            p.contract_start_year = rc["contract_start_year"]
            p.contract_end_year = rc["contract_end_year"]
            p.contract_type = rc["contract_type"]
            p.buyout_fee = rc["buyout_fee"]
            p.signing_bonus = rc["signing_bonus"]
            if was_other:
                _open_player_stint(
                    campaign_id, p.id, club, slot_name, p.salary, cur_year,
                    joined_stage=cur_stage, leave_reason_prev=f"Chuyển nhượng sang {club.short_code}",
                    contract_years=p.contract_years, contract_end_year=p.contract_end_year,
                    contract_type=p.contract_type, buyout_fee=p.buyout_fee,
                )
                _log_player_event(
                    campaign_id, p.id, cur_year, "signed",
                    f"Gia nhập {club.short_code} ({slot_label})",
                    f"Ký HĐ {p.contract_years} năm ({p.contract_start_year}–{p.contract_end_year}) · ${p.salary}K/năm (Tổng {format_usd_k_short(p.salary * p.contract_years)}).",
                    stage_key=cur_stage, club=club,
                )
            elif prev_slot and prev_slot != slot_name:
                reason = "Đôn lên Đội hình chính" if slot_name == "starter" else "Chuyển xuống Dự bị"
                _open_player_stint(
                    campaign_id, p.id, club, slot_name, p.salary, cur_year,
                    joined_stage=cur_stage, leave_reason_prev=reason,
                    contract_years=p.contract_years, contract_end_year=p.contract_end_year,
                    contract_type=p.contract_type, buyout_fee=p.buyout_fee,
                )
                _log_player_event(
                    campaign_id, p.id, cur_year, "slot_change",
                    f"{reason} tại {club.short_code}",
                    f"Điều chỉnh vị trí thi đấu ({slot_label}, ${p.salary}K/năm).",
                    stage_key=cur_stage, club=club,
                )

    cs.player_bonus = metrics["player_bonus"]
    ensure_club_has_igl(campaign_id, club_id, eff_year=cur_year, stage_key=cur_stage, log_event=True)
    db.session.commit()
    return get_club_roster_details(campaign_id, club_id)


def create_custom_player(campaign_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    """Cho phép người chơi tự tạo Tuyển thủ mới (tùy chọn ký thẳng cho CLB hoặc đưa vào Free Agent)."""
    campaign = db.session.get(Campaign, campaign_id)
    if not campaign:
        raise ValueError("Không tìm thấy chiến dịch")

    ign = str(data.get("ign") or "").strip()
    if not ign:
        raise ValueError("Tên thi đấu (IGN) không được để trống")

    existing = CampaignPlayer.query.filter(
        CampaignPlayer.campaign_id == campaign_id,
        db.func.lower(CampaignPlayer.ign) == ign.lower(),
    ).first()
    if existing:
        raise ValueError(f"Đã tồn tại tuyển thủ có IGN '{ign}' trong chiến dịch này")

    try:
        age = int(data.get("age", 19))
    except (ValueError, TypeError):
        age = 19
    if age < 16 or age > 45:
        raise ValueError("Tuổi tuyển thủ phải từ 16 đến 45")

    nat = str(data.get("nationality") or "VN").strip()
    if nat not in SUBREGION_METADATA:
        raise ValueError(f"Mã quốc tịch '{nat}' không hợp lệ")
    reg_slug = SUBREGION_METADATA[nat]["region"]

    role = str(data.get("primary_role") or "Duelist").strip()
    if role not in ALL_ROLES:
        raise ValueError(f"Role '{role}' không hợp lệ")

    sec_role = data.get("secondary_role")
    if sec_role and sec_role not in CORE_ROLES:
        sec_role = None

    is_flex = bool(data.get("is_flex")) or (role == "Flex")
    is_igl = bool(data.get("is_igl", False))
    bonus_val = clamp_bonus(data.get("bonus_rating", 1))
    try:
        raw_bonus = int(data.get("bonus_rating", 1))
        if raw_bonus < 0 or raw_bonus > 5:
            raise ValueError("Chỉ số cộng thêm của tuyển thủ chỉ được nằm trong khoảng 0 đến +5")
        bonus_val = raw_bonus
    except (ValueError, TypeError):
        raise ValueError("Chỉ số cộng thêm phải là số nguyên từ 0 đến 5")

    club_id_raw = data.get("club_id")
    club_id = int(club_id_raw) if club_id_raw not in (None, "", "null", "fa") else None
    target_slot = str(data.get("roster_slot") or ("starter" if club_id else "free_agent"))
    if club_id is None:
        target_slot = "free_agent"
    elif target_slot not in ("starter", "bench"):
        target_slot = "bench"

    s_factor = roll_player_salary_factor(bonus_val, age, is_real_life=False, is_igl=is_igl)
    custom_yrs_raw = data.get("contract_years")
    if club_id:
        signed_club = db.session.get(Club, club_id)
        if not signed_club:
            raise ValueError("CLB chỉ định không tồn tại")
        cs_tmp = CampaignClubState.query.filter_by(campaign_id=campaign_id, club_id=club_id).first()
        c_reg_tmp = signed_club.region.slug if signed_club.region else reg_slug
        c_info_tmp = get_club_country_info(signed_club.short_code, c_reg_tmp)
        c_yrs = max(1, min(3, int(custom_yrs_raw))) if custom_yrs_raw not in (None, "", "null") else choose_contract_years(
            bonus_val, age, is_partner=bool(cs_tmp.is_partner if cs_tmp else False), is_igl=is_igl
        )
        offer = calculate_dynamic_contract_offer(
            bonus_rating=bonus_val, age=age, is_flex=is_flex, is_igl=is_igl,
            nationality=nat, club_region_slug=c_reg_tmp, club_country_code=c_info_tmp["country_code"],
            is_partner=bool(cs_tmp.is_partner if cs_tmp else False),
            owner_tier=int(cs_tmp.owner_tier or 2) if cs_tmp else 2,
            roster_slot=target_slot, contract_years=c_yrs, salary_factor=s_factor, deterministic=True,
        )
    else:
        c_yrs = 0
        offer = calculate_dynamic_contract_offer(
            bonus_rating=bonus_val, age=age, is_flex=is_flex, is_igl=is_igl,
            nationality=nat, club_region_slug=reg_slug, club_country_code=nat,
            roster_slot="free_agent", contract_years=0, salary_factor=s_factor, deterministic=True,
        )

    custom_sal_raw = data.get("salary")
    if custom_sal_raw not in (None, "", "null"):
        try:
            salary = max(25, min(900, int(custom_sal_raw)))
        except (ValueError, TypeError):
            raise ValueError("Mức lương tùy chỉnh phải là số nguyên ($K)")
    else:
        salary = int(offer["salary"])

    custom_buyout_raw = data.get("buyout_fee")
    if club_id and custom_buyout_raw not in (None, "", "null"):
        buyout_val = max(0, min(3000, int(custom_buyout_raw)))
    elif club_id:
        buyout_val = calculate_buyout_fee(salary, c_yrs, bonus_val, roster_slot=target_slot, is_partner=bool(cs_tmp.is_partner if cs_tmp else False))
    else:
        buyout_val = 0

    new_p = CampaignPlayer(
        campaign_id=campaign_id,
        club_id=club_id,
        ign=ign,
        real_name=str(data.get("real_name") or ign).strip(),
        age=age,
        nationality=nat,
        region_slug=reg_slug,
        primary_role=role,
        secondary_role=sec_role,
        is_flex=is_flex,
        is_igl=is_igl,
        bonus_rating=bonus_val,
        salary=salary,
        contract_years=c_yrs,
        contract_start_year=campaign.current_year if club_id else None,
        contract_end_year=(campaign.current_year + c_yrs - 1) if club_id else None,
        contract_type=offer["contract_type"] if club_id else "free_agent",
        buyout_fee=buyout_val,
        signing_bonus=int(offer["signing_bonus"]) if club_id else 0,
        salary_factor=s_factor,
        roster_slot=target_slot,
        status="active" if club_id else "free_agent",
        debut_year=campaign.current_year,
        seasons_played=0,
        is_custom=True,
        is_real_life=False,
        career_note=str(data.get("career_note") or "Tuyển thủ tự tạo bởi Đạo diễn Giải đấu"),
    )

    # Nếu ký thẳng vào CLB, kiểm tra Quỹ lương & Slot
    if club_id:
        club = db.session.get(Club, club_id)
        if not club:
            raise ValueError("CLB chỉ định không tồn tại")
        cs = CampaignClubState.query.filter_by(campaign_id=campaign_id, club_id=club_id).first()
        c_reg = club.region.slug if club.region else reg_slug
        c_info = get_club_country_info(club.short_code, c_reg)
        salary_cap = (cs.salary_cap if cs else None) or get_club_salary_cap(club.short_code, bool(cs.is_partner if cs else False), c_reg)

        cur_players = CampaignPlayer.query.filter_by(campaign_id=campaign_id, club_id=club_id, status="active").all()
        cur_starters = [p.to_dict() for p in cur_players if p.roster_slot == "starter"]
        cur_bench = [p.to_dict() for p in cur_players if p.roster_slot == "bench"]

        if target_slot == "starter":
            if len(cur_starters) >= MAX_STARTERS:
                # Tự động chuyển vào Bench nếu 5 Starter đã đầy
                target_slot = "bench"
                new_p.roster_slot = "bench"
                if custom_sal_raw in (None, "", "null"):
                    bench_offer = calculate_dynamic_contract_offer(
                        bonus_rating=bonus_val, age=age, is_flex=is_flex, is_igl=is_igl,
                        nationality=nat, club_region_slug=c_reg, club_country_code=c_info["country_code"],
                        is_partner=bool(cs.is_partner if cs else False),
                        owner_tier=int(cs.owner_tier or 2) if cs else 2,
                        roster_slot="bench", contract_years=c_yrs, salary_factor=s_factor, deterministic=True,
                    )
                    new_p.salary = int(bench_offer["salary"])
                    new_p.signing_bonus = int(bench_offer["signing_bonus"])
                    if custom_buyout_raw in (None, "", "null"):
                        new_p.buyout_fee = calculate_buyout_fee(new_p.salary, c_yrs, bonus_val, roster_slot="bench", is_partner=bool(cs.is_partner if cs else False))
        if target_slot == "bench" and len(cur_bench) >= MAX_BENCH:
            raise ValueError(f"{club.short_code} đã đủ tối đa {MAX_STARTERS} Starters và {MAX_BENCH} Bench! Hãy nhả bớt người hoặc đưa vào Chợ Tự Do.")

        test_starters = cur_starters + ([new_p.to_dict()] if target_slot == "starter" else [])
        test_bench = cur_bench + ([new_p.to_dict()] if target_slot == "bench" else [])
        payroll = calculate_roster_payroll(test_starters, test_bench)
        if payroll > salary_cap:
            raise ValueError(
                f"Không thể ký trực tiếp cho {club.short_code}: vượt trần quỹ lương (${payroll}K / ${salary_cap}K)!"
            )

        if target_slot == "starter":
            f_cnt = sum(1 for sp in test_starters if is_cross_region_import(sp.get("nationality", ""), c_reg))
            if f_cnt > MAX_FOREIGN_STARTERS:
                raise ValueError(f"Không thể đưa thẳng vào Starter của {club.short_code}: vượt quá {MAX_FOREIGN_STARTERS} ngoại binh liên khu vực!")

    db.session.add(new_p)
    db.session.flush()
    signed_club = db.session.get(Club, club_id) if club_id else None
    _log_player_event(
        campaign_id, new_p.id, campaign.current_year, "debut",
        f"Ra mắt giải đấu (Tuyển thủ tự tạo)",
        f"Role: {new_p.primary_role}{' · 🎖️ IGL' if new_p.is_igl else ''} · Bonus +{new_p.bonus_rating}.",
        stage_key=campaign.current_stage, club=signed_club,
    )
    if signed_club:
        _open_player_stint(
            campaign_id, new_p.id, signed_club, target_slot, new_p.salary,
            campaign.current_year, joined_stage=campaign.current_stage,
            contract_years=new_p.contract_years,
            contract_end_year=new_p.contract_end_year,
            contract_type=new_p.contract_type,
            buyout_fee=new_p.buyout_fee,
        )
        sync_club_player_bonus(campaign_id, club_id)
    db.session.commit()
    return new_p.to_dict(current_year=campaign.current_year)


def create_bulk_players(campaign_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    """Tạo hàng loạt tuyển thủ theo bộ lọc (quốc tịch/khu vực, độ tuổi, role, bonus, nơi ký) chỉ với 1 giao dịch DB."""
    campaign = db.session.get(Campaign, campaign_id)
    if not campaign:
        raise ValueError("Không tìm thấy chiến dịch")

    try:
        count = int(data.get("count", 10))
    except (TypeError, ValueError):
        raise ValueError("Số lượng tạo hàng loạt phải là số nguyên từ 1 đến 50")
    if count < 1 or count > 50:
        raise ValueError("Mỗi lần tạo hàng loạt chỉ hỗ trợ từ 1 đến 50 tuyển thủ")

    nat_spec = str(data.get("nationality") or "VN").strip()
    if nat_spec.lower() == "all":
        nat_pool = list(SUBREGION_METADATA.keys())
    elif nat_spec.lower().startswith("region:"):
        target_reg = nat_spec.split(":", 1)[1].strip().lower()
        nat_pool = [code for code, meta in SUBREGION_METADATA.items() if meta.get("region") == target_reg]
        if not nat_pool:
            raise ValueError(f"Khu vực '{target_reg}' không hợp lệ")
    elif nat_spec in SUBREGION_METADATA:
        nat_pool = [nat_spec]
    else:
        raise ValueError(f"Mã quốc tịch '{nat_spec}' không hợp lệ")

    # Age range
    raw_single_age = data.get("age")
    try:
        age_min = int(data.get("age_min") if data.get("age_min") is not None else (raw_single_age if raw_single_age is not None else 17))
        age_max = int(data.get("age_max") if data.get("age_max") is not None else (raw_single_age if raw_single_age is not None else 21))
    except (TypeError, ValueError):
        raise ValueError("Khoảng tuổi không hợp lệ")
    if age_min > age_max:
        age_min, age_max = age_max, age_min
    if age_min < 16 or age_max > 45:
        raise ValueError("Tuổi tuyển thủ phải nằm trong khoảng 16 đến 45")

    # Role distribution mode
    role_mode = str(data.get("role_mode") or data.get("primary_role") or "balanced").strip()
    if role_mode not in ("balanced", "random") and role_mode not in ALL_ROLES:
        raise ValueError(f"Chế độ Role '{role_mode}' không hợp lệ")

    allow_flex = bool(data.get("allow_flex", True))
    try:
        flex_rate = float(data.get("flex_rate", 0.14 if allow_flex else 0.0))
    except (TypeError, ValueError):
        flex_rate = 0.14 if allow_flex else 0.0
    flex_rate = max(0.0, min(1.0, flex_rate))

    igl_mode = str(data.get("igl_mode") or "auto").strip().lower()
    if data.get("is_igl") is not None and data.get("igl_mode") is None:
        igl_mode = "all" if bool(data.get("is_igl")) else "none"
    if igl_mode not in ("auto", "all", "none"):
        igl_mode = "auto"
    raw_igl_rate = data.get("igl_rate")

    # Bonus range mode
    bonus_mode = str(data.get("bonus_mode") or "rookie_mix").strip()
    raw_single_bonus = data.get("bonus_rating")
    try:
        b_min = int(data.get("bonus_min") if data.get("bonus_min") is not None else (raw_single_bonus if raw_single_bonus is not None else 0))
        b_max = int(data.get("bonus_max") if data.get("bonus_max") is not None else (raw_single_bonus if raw_single_bonus is not None else 2))
    except (TypeError, ValueError):
        raise ValueError("Chỉ số cộng thêm phải là số nguyên từ 0 đến 5")
    if b_min > b_max:
        b_min, b_max = b_max, b_min
    if b_min < 0 or b_max > 5:
        raise ValueError("Chỉ số cộng thêm chỉ được nằm trong khoảng 0 đến +5")
    if raw_single_bonus is not None and data.get("bonus_mode") is None and data.get("bonus_min") is None and data.get("bonus_max") is None:
        bonus_mode = "range"

    # Optional club destination
    club_id_raw = data.get("club_id")
    club_id = int(club_id_raw) if club_id_raw not in (None, "", "null", "fa") else None
    req_slot = str(data.get("roster_slot") or ("auto" if club_id else "free_agent")).strip()
    if req_slot not in ("auto", "starter", "bench", "free_agent"):
        req_slot = "auto" if club_id else "free_agent"
    overflow_to_fa = bool(data.get("overflow_to_fa", True))

    target_club: Optional[Club] = None
    cs_target: Optional[CampaignClubState] = None
    club_reg = "pacific"
    salary_cap = 1200
    cur_starters = 0
    cur_bench = 0
    cur_payroll = 0
    cur_imports = 0
    if club_id is not None:
        target_club = db.session.get(Club, club_id)
        if not target_club:
            raise ValueError("CLB chỉ định không tồn tại")
        cs = CampaignClubState.query.filter_by(campaign_id=campaign_id, club_id=club_id).first()
        cs_target = cs
        club_reg = target_club.region.slug if target_club.region else "pacific"
        salary_cap = (cs.salary_cap if cs else None) or get_club_salary_cap(
            target_club.short_code, bool(cs.is_partner if cs else False), club_reg
        )
        cur_players = CampaignPlayer.query.filter_by(
            campaign_id=campaign_id, club_id=club_id, status="active"
        ).all()
        cur_starters = sum(1 for p in cur_players if p.roster_slot == "starter")
        cur_bench = sum(1 for p in cur_players if p.roster_slot == "bench")
        cur_payroll = sum(int(p.salary or 0) for p in cur_players)
        cur_imports = sum(
            1 for p in cur_players
            if p.roster_slot == "starter" and is_cross_region_import(p.nationality, club_reg)
        )

    existing_igns = {
        str(row[0]).lower()
        for row in db.session.query(CampaignPlayer.ign).filter_by(campaign_id=campaign_id).all()
        if row[0]
    }
    rng = random.Random()

    # Build deterministic-spread role sequence when role_mode == 'balanced'
    balanced_roles_cycle: List[str] = []
    if role_mode == "balanced":
        pattern = list(CORE_ROLES) + (["Flex"] if allow_flex else [])
        while len(balanced_roles_cycle) < count:
            chunk = list(pattern)
            rng.shuffle(chunk)
            balanced_roles_cycle.extend(chunk)

    custom_note = str(data.get("career_note") or "").strip()
    new_players: List[CampaignPlayer] = []
    player_club_assignments: List[Tuple[CampaignPlayer, Optional[Club], str]] = []

    for idx in range(count):
        nat = rng.choice(nat_pool)
        meta = SUBREGION_METADATA.get(nat, {})
        reg_slug = meta.get("region", "pacific")
        ign = generate_authentic_ign(nat, existing_igns, rng=rng)
        age = rng.randint(age_min, age_max)

        if role_mode == "balanced":
            role = balanced_roles_cycle[idx]
        elif role_mode == "random":
            role_choices = list(CORE_ROLES) + (["Flex"] if allow_flex and rng.random() < flex_rate else [])
            role = rng.choice(role_choices)
        else:
            role = role_mode

        is_flex = (role == "Flex") or (allow_flex and role != "Flex" and rng.random() < flex_rate)
        if igl_mode == "all":
            is_igl_val = True
        elif igl_mode == "none":
            is_igl_val = False
        elif raw_igl_rate is not None:
            try:
                is_igl_val = rng.random() < max(0.0, min(1.0, float(raw_igl_rate)))
            except (TypeError, ValueError):
                is_igl_val = rng.random() < (0.08 if role == "Duelist" else 0.23)
        else:
            is_igl_val = rng.random() < (0.08 if role == "Duelist" else 0.23)
        sec_choices = [cr for cr in CORE_ROLES if cr != role]
        secondary_role = rng.choice(sec_choices) if sec_choices and (is_flex or rng.random() < 0.25) else None

        if bonus_mode == "rookie_mix":
            bonus_val = roll_rookie_bonus_rating(rng=rng)
        else:
            bonus_val = clamp_bonus(rng.randint(b_min, b_max))

        s_factor = roll_player_salary_factor(bonus_val, age, is_real_life=False, is_igl=is_igl_val, rng=rng)
        target_c_info = get_club_country_info(target_club.short_code, club_reg) if target_club is not None else {"country_code": nat}
        assigned_club: Optional[Club] = None
        target_slot = "free_agent"
        chosen_offer: Optional[Dict[str, Any]] = None
        chosen_years = 0
        if target_club is not None and req_slot != "free_agent":
            candidate_slots: List[str] = []
            if req_slot == "auto":
                if cur_starters < MAX_STARTERS:
                    candidate_slots.append("starter")
                if cur_bench < MAX_BENCH:
                    candidate_slots.append("bench")
            elif req_slot == "starter":
                if cur_starters < MAX_STARTERS:
                    candidate_slots.append("starter")
                elif cur_bench < MAX_BENCH:
                    candidate_slots.append("bench")
            elif req_slot == "bench":
                if cur_bench < MAX_BENCH:
                    candidate_slots.append("bench")

            for cand_slot in candidate_slots:
                c_yrs_try = choose_contract_years(
                    bonus_val, age,
                    is_partner=bool(cs_target.is_partner if cs_target else False),
                    is_igl=is_igl_val, rng=rng,
                )
                off_try = calculate_dynamic_contract_offer(
                    bonus_rating=bonus_val, age=age, is_flex=is_flex, is_igl=is_igl_val,
                    nationality=nat, club_region_slug=club_reg, club_country_code=target_c_info["country_code"],
                    is_partner=bool(cs_target.is_partner if cs_target else False),
                    owner_tier=int(cs_target.owner_tier or 2) if cs_target else 2,
                    roster_slot=cand_slot, contract_years=c_yrs_try, salary_factor=s_factor, deterministic=True,
                )
                sal = int(off_try["salary"])
                if cur_payroll + sal > salary_cap:
                    continue
                if cand_slot == "starter":
                    imp_add = 1 if is_cross_region_import(nat, club_reg) else 0
                    if cur_imports + imp_add > MAX_FOREIGN_STARTERS:
                        continue
                    cur_starters += 1
                    cur_imports += imp_add
                else:
                    cur_bench += 1
                cur_payroll += sal
                assigned_club = target_club
                target_slot = cand_slot
                chosen_offer = off_try
                chosen_years = c_yrs_try
                break

            if assigned_club is None and not overflow_to_fa:
                raise ValueError(
                    f"{target_club.short_code} không đủ slot trống hoặc vượt quỹ lương/ngoại binh để thêm tất cả {count} tuyển thủ!"
                )

        if assigned_club and chosen_offer:
            salary = int(chosen_offer["salary"])
            c_years = chosen_years
            c_start = campaign.current_year
            c_end = campaign.current_year + c_years - 1
            c_type = str(chosen_offer["contract_type"])
            c_buyout = int(chosen_offer["buyout_fee"])
            c_bonus = int(chosen_offer["signing_bonus"])
        else:
            fa_offer = calculate_dynamic_contract_offer(
                bonus_rating=bonus_val, age=age, is_flex=is_flex, is_igl=is_igl_val,
                nationality=nat, club_region_slug=reg_slug, club_country_code=nat,
                roster_slot="free_agent", contract_years=0, salary_factor=s_factor, deterministic=True,
            )
            salary = int(fa_offer["salary"])
            c_years = 0
            c_start = None
            c_end = None
            c_type = "free_agent"
            c_buyout = 0
            c_bonus = 0
        note_str = custom_note or f"Lứa {meta.get('short_name', nat)} tạo hàng loạt ({campaign.current_year})"

        new_p = CampaignPlayer(
            campaign_id=campaign_id,
            club_id=assigned_club.id if assigned_club else None,
            ign=ign,
            real_name=ign,
            age=age,
            nationality=nat,
            region_slug=reg_slug,
            primary_role=role,
            secondary_role=secondary_role,
            is_flex=is_flex,
            is_igl=is_igl_val,
            bonus_rating=bonus_val,
            salary=salary,
            contract_years=c_years,
            contract_start_year=c_start,
            contract_end_year=c_end,
            contract_type=c_type,
            buyout_fee=c_buyout,
            signing_bonus=c_bonus,
            salary_factor=s_factor,
            roster_slot=target_slot,
            status="active" if assigned_club else "free_agent",
            debut_year=campaign.current_year,
            seasons_played=0,
            is_custom=True,
            is_real_life=False,
            career_note=note_str[:255],
        )
        new_players.append(new_p)
        player_club_assignments.append((new_p, assigned_club, target_slot))

    db.session.add_all(new_players)
    db.session.flush()

    signed_count = 0
    for new_p, signed_c, slot in player_club_assignments:
        _log_player_event(
            campaign_id, new_p.id, campaign.current_year, "debut",
            "Ra mắt giải đấu (Tạo hàng loạt)",
            f"Role: {new_p.primary_role} · Bonus +{new_p.bonus_rating} · {new_p.nationality}.",
            stage_key=campaign.current_stage, club=signed_c,
        )
        if signed_c:
            signed_count += 1
            _open_player_stint(
                campaign_id, new_p.id, signed_c, slot, new_p.salary,
                campaign.current_year, joined_stage=campaign.current_stage,
                contract_years=new_p.contract_years,
                contract_end_year=new_p.contract_end_year,
                contract_type=new_p.contract_type,
                buyout_fee=new_p.buyout_fee,
            )

    if signed_count > 0 and target_club is not None:
        sync_club_player_bonus(campaign_id, target_club.id)

    db.session.commit()
    fa_count = len(new_players) - signed_count
    created_dicts = [p.to_dict(current_year=campaign.current_year) for p in new_players]

    if signed_count > 0 and target_club is not None:
        summary_text = f"Đã tạo {len(new_players)} tuyển thủ ({signed_count} ký vào {target_club.short_code}, {fa_count} vào Chợ Tự Do)!"
    else:
        summary_text = f"Đã tạo thành công {len(new_players)} tuyển thủ mới vào Thị trường Tự do!"

    return {
        "created_count": len(created_dicts),
        "signed_count": signed_count,
        "free_agent_count": fa_count,
        "players": created_dicts,
        "summary_text": summary_text,
    }


def update_player_igl_status(campaign_id: int, player_id: int, is_igl: bool) -> Dict[str, Any]:
    """Bật/tắt vai trò Chỉ huy đội hình (IGL) cho một tuyển thủ trong chiến dịch."""
    camp = db.session.get(Campaign, campaign_id)
    player = CampaignPlayer.query.filter_by(campaign_id=campaign_id, id=player_id).first()
    if not player:
        raise ValueError("Không tìm thấy tuyển thủ trong chiến dịch")
    player.is_igl = bool(is_igl)
    db.session.commit()
    return player.to_dict(current_year=camp.current_year if camp else 2027)


def update_player_contract(campaign_id: int, player_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    """Đàm phán / Gia hạn / Chỉnh sửa hợp đồng cá nhân (lương năm, thời hạn 1-3 năm, loại HĐ, buyout)."""
    camp = db.session.get(Campaign, campaign_id)
    if not camp:
        raise ValueError("Không tìm thấy chiến dịch")
    cur_year = camp.current_year

    player = CampaignPlayer.query.filter_by(campaign_id=campaign_id, id=player_id).first()
    if not player:
        raise ValueError("Không tìm thấy tuyển thủ trong chiến dịch")
    if player.status == "retired":
        raise ValueError("Tuyển thủ đã giải nghệ, không thể ký hợp đồng mới")

    auto_recalc = bool(data.get("auto_recalc", False))
    club = db.session.get(Club, player.club_id) if player.club_id else None
    cs = CampaignClubState.query.filter_by(campaign_id=campaign_id, club_id=player.club_id).first() if player.club_id else None
    reg_slug = club.region.slug if (club and club.region) else player.region_slug
    c_info = get_club_country_info(club.short_code, reg_slug) if club else {"country_code": player.nationality}

    if data.get("contract_years") is not None:
        c_yrs = max(1, min(3, int(data["contract_years"]))) if player.status == "active" else 0
    else:
        c_yrs = max(1, min(3, int(player.contract_years or 1))) if player.status == "active" else 0

    p_acc = build_campaign_accolades_map(campaign_id, [player]).get(player.id, {})
    offer = calculate_dynamic_contract_offer(
        bonus_rating=player.bonus_rating,
        age=int(player.age or 21),
        is_flex=bool(player.is_flex or player.primary_role == "Flex"),
        is_igl=bool(player.is_igl),
        nationality=player.nationality,
        club_region_slug=reg_slug,
        club_country_code=c_info["country_code"],
        is_partner=bool(cs.is_partner) if cs else True,
        owner_tier=int(cs.owner_tier or 2) if cs else 2,
        roster_slot="bench" if player.roster_slot == "bench" else ("starter" if player.status == "active" else "free_agent"),
        contract_years=c_yrs,
        salary_factor=float(player.salary_factor or 1.0),
        champions_titles=int(p_acc.get("champions_titles", 0)),
        masters_titles=int(p_acc.get("masters_titles", 0)),
        ewc_gauntlet_titles=int(p_acc.get("ewc_gauntlet_titles", 0)),
        intl_runners_up=int(p_acc.get("intl_runners_up", 0)),
        regional_titles=int(p_acc.get("regional_titles", 0)),
        tournament_mvps=int(p_acc.get("tournament_mvps", 0)),
        mvp_count=int(p_acc.get("mvp_count", 0)),
        svp_count=int(p_acc.get("svp_count", 0)),
        world_poty_count=int(p_acc.get("world_poty_count", 0)),
        world_top3_count=int(p_acc.get("world_top3_count", 0)),
        world_top10_count=int(p_acc.get("world_top10_count", 0)),
        regional_role_1st=int(p_acc.get("regional_role_1st", 0)),
        regional_role_top3=int(p_acc.get("regional_role_top3", 0)),
        deterministic=True,
    )

    if auto_recalc:
        new_sal = int(offer["salary"])
        new_buyout = int(offer["buyout_fee"]) if player.status == "active" else 0
        new_type = offer["contract_type"]
        new_sign_bonus = int(offer["signing_bonus"])
    else:
        try:
            raw_sal = data.get("salary")
            new_sal = int(raw_sal) if raw_sal not in (None, "") else int(offer["salary"])
        except (ValueError, TypeError):
            raise ValueError("Mức lương phải là số nguyên ($K)")
        min_sal = 25 if player.roster_slot == "bench" else 40
        if new_sal < min_sal or new_sal > 950:
            raise ValueError(f"Mức lương phải nằm trong khoảng ${min_sal}K – $950K/mùa")
        if data.get("buyout_fee") not in (None, "") and player.status == "active":
            new_buyout = max(0, min(3000, int(data["buyout_fee"])))
        else:
            new_buyout = calculate_buyout_fee(new_sal, c_yrs, player.bonus_rating, player.roster_slot, bool(cs.is_partner) if cs else False) if player.status == "active" else 0
        new_type = str(data.get("contract_type") or offer["contract_type"])
        new_sign_bonus = max(0, min(500, int(data["signing_bonus"]))) if data.get("signing_bonus") not in (None, "") else int(player.signing_bonus or 0)

    # Validate salary cap when active player's wage increases
    old_sal = int(player.salary or 60)
    if club and cs and player.status == "active" and not bool(data.get("allow_cap_override", False)):
        cur_roster = CampaignPlayer.query.filter_by(campaign_id=campaign_id, club_id=club.id, status="active").all()
        projected = sum((new_sal if x.id == player.id else int(x.salary or 60)) for x in cur_roster)
        cap = int(cs.salary_cap or 1200)
        if projected > cap and new_sal > old_sal:
            raise ValueError(f"Vượt trần quỹ lương {club.short_code}: tổng lương dự kiến ${projected}K / trần ${cap}K!")

    player.salary = new_sal
    player.contract_years = c_yrs
    if player.status == "active":
        player.contract_start_year = cur_year
        player.contract_end_year = cur_year + c_yrs - 1
    else:
        player.contract_start_year = None
        player.contract_end_year = None
    player.contract_type = new_type if player.status == "active" else "free_agent"
    player.buyout_fee = new_buyout if player.status == "active" else 0
    player.signing_bonus = new_sign_bonus

    # Update active stint snapshot
    if player.status == "active":
        cur_stint = CampaignPlayerTeamStint.query.filter_by(player_id=player.id, is_current=True).first()
        if cur_stint:
            cur_stint.salary_at_signing = new_sal
            cur_stint.contract_years = c_yrs
            cur_stint.contract_end_year = player.contract_end_year
            cur_stint.contract_type = player.contract_type
            cur_stint.buyout_fee = player.buyout_fee

    _log_player_event(
        campaign_id, player.id, cur_year, "contract",
        f"Gia hạn / Ký HĐ mới {c_yrs} năm" if player.status == "active" else "Cập nhật mức lương kỳ vọng FA",
        f"${old_sal}K → ${new_sal}K/năm · Tổng {format_usd_k_short(new_sal * max(1, c_yrs))} · Buyout {format_usd_k_short(player.buyout_fee)} ({get_contract_type_meta(player.contract_type)['label']}).",
        stage_key=camp.current_stage, club=club,
    )
    db.session.commit()
    return player.to_dict(current_year=cur_year, accolades=p_acc)


def _fill_club_roster_to_valid(
    campaign_id: int,
    club: Club,
    cs: CampaignClubState,
    fa_pool: List[CampaignPlayer],
    rng: random.Random,
    debut_year: int = 2027,
) -> Dict[str, Any]:
    """AI tự động hoàn thiện đội hình 5 Starters đủ 4 Role, <= 2 ngoại binh và <= Salary Cap cho 1 CLB."""
    reg_slug = club.region.slug if club.region else "pacific"
    c_info = get_club_country_info(club.short_code, reg_slug)
    c_code = c_info["country_code"]
    salary_cap = cs.salary_cap if (cs.salary_cap and cs.salary_cap > 0) else get_club_salary_cap(
        club.short_code, bool(cs.is_partner), reg_slug,
        owner_tier=cs.owner_tier, cash_reserve=cs.cash_reserve, media_rating=cs.media_rating,
        consecutive_deficit_years=cs.consecutive_deficit_years or 0,
    )
    cs.salary_cap = salary_cap

    club_players = CampaignPlayer.query.filter_by(
        campaign_id=campaign_id, club_id=club.id, status="active"
    ).all()
    starters = [p for p in club_players if p.roster_slot == "starter"]
    bench = [p for p in club_players if p.roster_slot == "bench"]

    # 1. Nếu có cầu thủ trên Bench giúp ích hoặc quỹ lương dự kiến tối thiểu (tính cả $60K/slot trống) vượt quỹ lương -> cân đối lại
    def _current_payroll() -> int:
        return sum(p.salary for p in starters) + sum(p.salary for p in bench)

    def _projected_min_payroll() -> int:
        open_slots = max(0, MAX_STARTERS - len(starters))
        return _current_payroll() + open_slots * 60

    # Nếu vượt trần quỹ lương dự kiến, đội giàu / đại gia (Bird Rights & Luxury Tax) được giữ vượt trần bằng tiền mặt
    reserve_k = int(cs.cash_reserve or 0)
    luxury_buffer = min(2200, max(0, int(reserve_k * 0.40))) if (reserve_k >= 1600 or int(cs.owner_tier or 2) >= 4) else 0
    if int(cs.owner_tier or 2) >= 4 and reserve_k >= 800:
        luxury_buffer = max(luxury_buffer, 900)
    effective_retain_cap = salary_cap + luxury_buffer

    # Nếu vượt trần (+ Luxury Tax buffer), nhả bớt Bench trước rồi tới Starter đắt nhất để đủ quỹ ký thay thế $60K
    while _projected_min_payroll() > effective_retain_cap and bench:
        priciest_b = max(bench, key=lambda p: p.salary)
        bench.remove(priciest_b)
        priciest_b.club_id = None
        priciest_b.status = "free_agent"
        priciest_b.roster_slot = "free_agent"
        priciest_b.contract_years = 0
        priciest_b.contract_start_year = None
        priciest_b.contract_end_year = None
        priciest_b.contract_type = "free_agent"
        priciest_b.buyout_fee = 0
        priciest_b.signing_bonus = 0
        priciest_b.salary = int(calculate_dynamic_contract_offer(
            bonus_rating=priciest_b.bonus_rating, age=priciest_b.age,
            is_flex=bool(priciest_b.is_flex or priciest_b.primary_role == "Flex"),
            is_igl=bool(priciest_b.is_igl), nationality=priciest_b.nationality,
            club_region_slug=priciest_b.region_slug, club_country_code=priciest_b.nationality,
            roster_slot="free_agent", contract_years=0,
            salary_factor=float(priciest_b.salary_factor or 1.0), deterministic=True,
        )["salary"])
        fa_pool.append(priciest_b)
        _close_current_player_stint(priciest_b.id, debut_year, "preseason", f"Rời {club.short_code} do cân đối quỹ lương")
        _log_player_event(
            campaign_id, priciest_b.id, debut_year, "released",
            f"Rời {club.short_code} thành Free Agent",
            f"Kết thúc giai đoạn dự bị tại {club.name}.",
            stage_key="preseason", club=club,
        )

    while _projected_min_payroll() > effective_retain_cap and starters:
        # Nhả người lương cao nhất mà sau đó có thể bù bằng cầu thủ rẻ +0 (+60K)
        priciest_s = max(starters, key=lambda p: p.salary)
        starters.remove(priciest_s)
        priciest_s.club_id = None
        priciest_s.status = "free_agent"
        priciest_s.roster_slot = "free_agent"
        priciest_s.contract_years = 0
        priciest_s.contract_start_year = None
        priciest_s.contract_end_year = None
        priciest_s.contract_type = "free_agent"
        priciest_s.buyout_fee = 0
        priciest_s.signing_bonus = 0
        priciest_s.salary = int(calculate_dynamic_contract_offer(
            bonus_rating=priciest_s.bonus_rating, age=priciest_s.age,
            is_flex=bool(priciest_s.is_flex or priciest_s.primary_role == "Flex"),
            is_igl=bool(priciest_s.is_igl), nationality=priciest_s.nationality,
            club_region_slug=priciest_s.region_slug, club_country_code=priciest_s.nationality,
            roster_slot="free_agent", contract_years=0,
            salary_factor=float(priciest_s.salary_factor or 1.0), deterministic=True,
        )["salary"])
        fa_pool.append(priciest_s)
        _close_current_player_stint(priciest_s.id, debut_year, "preseason", f"Rời {club.short_code} do cân đối quỹ lương")
        _log_player_event(
            campaign_id, priciest_s.id, debut_year, "released",
            f"Rời {club.short_code} ra thị trường Tự do",
            f"Cân đối quỹ lương trước mùa giải {debut_year}.",
            stage_key="preseason", club=club,
        )

    # 2. Nếu có Bench và thiếu Starter -> đôn Bench lên trước nếu hợp lệ
    while len(starters) < MAX_STARTERS and bench:
        cand = bench.pop(0)
        new_sal = calculate_player_salary(cand.bonus_rating, cand.is_flex or cand.primary_role == "Flex", "starter")
        if _current_payroll() - cand.salary + new_sal <= salary_cap:
            cand.roster_slot = "starter"
            cand.salary = new_sal
            starters.append(cand)
            _open_player_stint(
                campaign_id, cand.id, club, "starter", new_sal, debut_year,
                joined_stage="preseason", leave_reason_prev="Đôn lên Đội hình chính",
            )
            _log_player_event(
                campaign_id, cand.id, debut_year, "slot_change",
                f"Đôn lên Đội hình chính {club.short_code}",
                f"Thay thế khoảng trống Starter trước mùa {debut_year}.",
                stage_key="preseason", club=club,
            )
        else:
            cand.club_id = None
            cand.status = "free_agent"
            cand.roster_slot = "free_agent"
            fa_pool.append(cand)
            _close_current_player_stint(cand.id, debut_year, "preseason", f"Rời {club.short_code} thành Free Agent")

    signings = []
    # 3. Nếu thiếu vị trí Starter (< 5) hoặc thiếu Role trong 4 Role -> ký từ Free Agent Pool (hoặc sinh tân binh khẩn cấp nếu cạn pool)
    safety_guard = 0
    while (len(starters) < MAX_STARTERS or not check_4_roles_covered([p.to_dict() for p in starters])[0]) and safety_guard < 10:
        safety_guard += 1
        if len(starters) >= MAX_STARTERS:
            # Đủ 5 người nhưng bị trùng/thiếu 1 role -> thả 1 người trùng role rẻ/yếu nhất ra FA để ký đúng role thiếu
            roles_ok, _, missing = check_4_roles_covered([p.to_dict() for p in starters])
            if roles_ok or not missing:
                break
            role_counts: Dict[str, int] = {}
            for sp in starters:
                role_counts[sp.primary_role] = role_counts.get(sp.primary_role, 0) + 1
            dup_candidates = [sp for sp in starters if role_counts.get(sp.primary_role, 0) > 1]
            drop_target = min(dup_candidates or starters, key=lambda x: x.bonus_rating)
            starters.remove(drop_target)
            drop_target.club_id = None
            drop_target.status = "free_agent"
            drop_target.roster_slot = "free_agent"
            drop_target.salary = calculate_player_salary(drop_target.bonus_rating, drop_target.is_flex or drop_target.primary_role == "Flex", "free_agent")
            fa_pool.append(drop_target)
            _close_current_player_stint(drop_target.id, debut_year, "preseason", f"Rời {club.short_code} để bổ sung Role")
            _log_player_event(
                campaign_id, drop_target.id, debut_year, "released",
                f"Rời {club.short_code} thành Free Agent",
                f"CLB tái cơ cấu Role đội hình mùa {debut_year}.",
                stage_key="preseason", club=club,
            )

        slots_left = MAX_STARTERS - len(starters)
        # Dành tối thiểu $60K cho mỗi slot còn lại sau lượt ký này; không tự ý phình vượt salary_cap
        reserve_for_others = max(0, (slots_left - 1) * 60)
        budget_now = max(0, salary_cap - _current_payroll() - reserve_for_others)

        _, _, missing_roles = check_4_roles_covered([p.to_dict() for p in starters])
        needed = missing_roles if (missing_roles and len(missing_roles) >= slots_left) or (len(starters) >= 3 and missing_roles) else (missing_roles or list(CORE_ROLES))
        foreign_cnt = sum(1 for sp in starters if is_cross_region_import(sp.nationality, reg_slug))

        fa_dicts = [
            {
                "id": f.id,
                "ign": f.ign,
                "nationality": f.nationality,
                "region_slug": f.region_slug,
                "primary_role": f.primary_role,
                "secondary_role": f.secondary_role,
                "is_flex": bool(f.is_flex or f.primary_role == "Flex"),
                "bonus_rating": f.bonus_rating,
                "salary": calculate_player_salary(f.bonus_rating, bool(f.is_flex or f.primary_role == "Flex"), "starter"),
            }
            for f in fa_pool
        ]
        chosen_d = pick_ai_replacement_player(
            free_agents=fa_dicts,
            needed_roles=needed,
            club_short_code=club.short_code,
            club_country_code=c_code,
            club_region_slug=reg_slug,
            current_foreign_count=foreign_cnt,
            remaining_budget=budget_now,
            rng=rng,
        )

        chosen_obj = None
        if chosen_d:
            chosen_obj = next((f for f in fa_pool if f.id == chosen_d["id"]), None)
            if chosen_obj:
                fa_pool.remove(chosen_obj)

        if not chosen_obj:
            # Sinh gấp 1 học viện nội địa giá $60K (+0) đúng role còn thiếu để đảm bảo không bao giờ thiếu người!
            existing_igns = {
                r[0].lower() for r in db.session.query(CampaignPlayer.ign).filter_by(campaign_id=campaign_id).all()
            }
            role_pick = needed[0] if needed else "Flex"
            rk_dict = generate_rookie_player_dict(
                country_code=c_code,
                region_slug=reg_slug,
                debut_year=debut_year,
                role=role_pick,
                existing_igns=existing_igns,
                bonus_rating=0,
                rng=rng,
            )
            chosen_obj = CampaignPlayer(
                campaign_id=campaign_id,
                club_id=club.id,
                ign=rk_dict["ign"],
                real_name=rk_dict["ign"],
                age=rk_dict["age"],
                nationality=c_code,
                region_slug=reg_slug,
                primary_role=rk_dict["primary_role"],
                secondary_role=rk_dict["secondary_role"],
                is_flex=rk_dict["is_flex"],
                is_igl=bool(rk_dict.get("is_igl", False)),
                bonus_rating=0,
                salary=60,
                roster_slot="starter",
                status="active",
                debut_year=debut_year,
                is_real_life=False,
                career_note=f"Đôn lên từ đội trẻ {club.short_code}",
            )
            db.session.add(chosen_obj)
            db.session.flush()
            _log_player_event(
                campaign_id, chosen_obj.id, debut_year, "debut",
                f"Đôn từ học viện trẻ {club.short_code}",
                f"Bước ra ánh sáng ở vị trí {chosen_obj.primary_role}.",
                stage_key="preseason", club=club,
            )

        was_academy = chosen_obj.career_note == f"Đôn lên từ đội trẻ {club.short_code}"
        f_yrs = choose_contract_years(
            chosen_obj.bonus_rating, int(chosen_obj.age or 20),
            is_partner=bool(cs.is_partner), is_igl=bool(chosen_obj.is_igl),
            is_rookie=was_academy, rng=rng,
        )
        c_acc = build_campaign_accolades_map(campaign_id, [chosen_obj]).get(chosen_obj.id, {})
        f_offer = calculate_dynamic_contract_offer(
            bonus_rating=chosen_obj.bonus_rating,
            age=int(chosen_obj.age or 20),
            is_flex=bool(chosen_obj.is_flex or chosen_obj.primary_role == "Flex"),
            is_igl=bool(chosen_obj.is_igl),
            nationality=chosen_obj.nationality,
            club_region_slug=reg_slug,
            club_country_code=c_code,
            is_partner=bool(cs.is_partner),
            owner_tier=int(cs.owner_tier or 2),
            roster_slot="starter",
            contract_years=f_yrs,
            salary_factor=float(chosen_obj.salary_factor or 1.0),
            champions_titles=int(c_acc.get("champions_titles", 0)),
            masters_titles=int(c_acc.get("masters_titles", 0)),
            ewc_gauntlet_titles=int(c_acc.get("ewc_gauntlet_titles", 0)),
            intl_runners_up=int(c_acc.get("intl_runners_up", 0)),
            regional_titles=int(c_acc.get("regional_titles", 0)),
            tournament_mvps=int(c_acc.get("tournament_mvps", 0)),
            mvp_count=int(c_acc.get("mvp_count", 0)),
            svp_count=int(c_acc.get("svp_count", 0)),
            world_poty_count=int(c_acc.get("world_poty_count", 0)),
            world_top3_count=int(c_acc.get("world_top3_count", 0)),
            world_top10_count=int(c_acc.get("world_top10_count", 0)),
            regional_role_1st=int(c_acc.get("regional_role_1st", 0)),
            regional_role_top3=int(c_acc.get("regional_role_top3", 0)),
            is_rookie=was_academy,
            rng=rng,
        )
        rem_budget = max(40, salary_cap - _current_payroll())
        f_sal = min(rem_budget, int(f_offer["salary"]))
        chosen_obj.club_id = club.id
        chosen_obj.status = "active"
        chosen_obj.roster_slot = "starter"
        chosen_obj.salary = max(40, f_sal)
        chosen_obj.contract_years = f_yrs
        chosen_obj.contract_start_year = debut_year
        chosen_obj.contract_end_year = debut_year + f_yrs - 1
        chosen_obj.contract_type = "rookie" if was_academy else f_offer["contract_type"]
        chosen_obj.buyout_fee = calculate_buyout_fee(chosen_obj.salary, f_yrs, chosen_obj.bonus_rating, "starter", bool(cs.is_partner))
        chosen_obj.signing_bonus = int(f_offer["signing_bonus"])
        _open_player_stint(
            campaign_id, chosen_obj.id, club, "starter", chosen_obj.salary, debut_year,
            joined_stage="preseason", leave_reason_prev=f"Chuyển nhượng sang {club.short_code}",
            contract_years=f_yrs, contract_end_year=chosen_obj.contract_end_year,
            contract_type=chosen_obj.contract_type, buyout_fee=chosen_obj.buyout_fee,
        )
        if not was_academy:
            _log_player_event(
                campaign_id, chosen_obj.id, debut_year, "signed",
                f"Gia nhập {club.short_code} (Đội hình chính)",
                f"Ký HĐ {f_yrs} năm · ${chosen_obj.salary}K/năm (Tổng {format_usd_k_short(chosen_obj.salary * f_yrs)}).",
                stage_key="preseason", club=club,
            )
        starters.append(chosen_obj)
        signings.append({
            "club_code": club.short_code,
            "club_name": club.name,
            "player_id": chosen_obj.id,
            "ign": chosen_obj.ign,
            "nationality": chosen_obj.nationality,
            "role": chosen_obj.primary_role,
            "bonus_rating": chosen_obj.bonus_rating,
            "salary": chosen_obj.salary,
        })

    cs.player_bonus = calculate_roster_bonus([{"bonus_rating": p.bonus_rating} for p in starters])
    return {"club_code": club.short_code, "signings": signings, "player_bonus": cs.player_bonus}


def auto_fill_club_roster(campaign_id: int, club_id: int) -> Dict[str, Any]:
    """Tự động ghép đội hình hợp lệ (5 người, đủ 4 Role, trong Quỹ lương) cho 1 CLB cụ thể."""
    club = db.session.get(Club, club_id)
    cs = CampaignClubState.query.filter_by(campaign_id=campaign_id, club_id=club_id).first()
    if not club or not cs:
        raise ValueError("Không tìm thấy CLB")

    fa_pool = CampaignPlayer.query.filter_by(campaign_id=campaign_id, status="free_agent").all()
    _fill_club_roster_to_valid(campaign_id, club, cs, fa_pool, random.Random())
    db.session.commit()
    return get_club_roster_details(campaign_id, club_id)


def _build_rostermania_inputs(
    campaign_id: int,
    prev_year: int,
    next_year: int,
    players_dicts: List[Dict[str, Any]],
    retired_ids: set[int] | None = None,
    comeback_dicts: Optional[List[Dict[str, Any]]] = None,
    rookie_dicts: Optional[List[Dict[str, Any]]] = None,
    evo_map: Optional[Dict[int, Dict[str, Any]]] = None,
    rating_map: Optional[Dict[int, int]] = None,
    contract_decisions: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Chuẩn bị snapshot CLB + thị trường Free Agent (đã áp dụng dự thảo tuổi/giải nghệ/comeback)
    để chạy generate_rostermania_plan một cách đồng nhất giữa Draft và Commit.
    """
    ret_set = retired_ids or set()
    evo_d = evo_map or {}
    rat_d = rating_map or {}

    placements = CampaignStagePlacement.query.filter_by(campaign_id=campaign_id, year=prev_year).all()
    prev_stay_logs = {
        row[0]
        for row in db.session.query(CampaignTransferLog.club_id)
        .filter(
            CampaignTransferLog.campaign_id == campaign_id,
            CampaignTransferLog.year == prev_year,
            CampaignTransferLog.posture.in_(("brotherhood", "superteam_patience")),
        )
        .all()
    }

    club_perf: Dict[int, Dict[str, Any]] = {}
    intl_keys = {"major", "master", "ewc", "champion"}
    for pl in placements:
        perf = club_perf.setdefault(pl.club_id, {
            "best_intl_rank": None,
            "best_regional_rank": None,
            "intl_appearances": 0,
        })
        if pl.stage_key in intl_keys:
            perf["intl_appearances"] += 1
            if perf["best_intl_rank"] is None or pl.rank < perf["best_intl_rank"]:
                perf["best_intl_rank"] = pl.rank
        else:
            if perf["best_regional_rank"] is None or pl.rank < perf["best_regional_rank"]:
                perf["best_regional_rank"] = pl.rank

    starters_by_club: Dict[int, List[Dict[str, Any]]] = {}
    bench_by_club: Dict[int, List[Dict[str, Any]]] = {}
    fa_pool: List[Dict[str, Any]] = []

    c_dec_map: Dict[int, Dict[str, Any]] = {}
    for cd in (contract_decisions or []):
        if cd.get("player_id") is not None:
            c_dec_map[int(cd["player_id"])] = cd

    for pd in players_dicts:
        pid = pd.get("id")
        if pid in ret_set:
            continue
        p_copy = dict(pd)
        if pid in evo_d:
            ev = evo_d[pid]
            p_copy["primary_role"] = ev.get("new_role", p_copy["primary_role"])
            p_copy["secondary_role"] = ev.get("new_secondary_role", p_copy.get("secondary_role"))
            p_copy["is_flex"] = bool(ev.get("new_is_flex", p_copy.get("is_flex")))
        if pid in rat_d:
            p_copy["bonus_rating"] = clamp_bonus(rat_d[pid])

        # Apply contract renewal / expiry decisions while strictly preserving locked mid-contract wages!
        if pid is not None and int(pid) in c_dec_map:
            cd = c_dec_map[int(pid)]
            want_renew = (cd.get("action") == "renew" and cd.get("approved", True))
            if want_renew:
                p_copy["salary"] = int(cd.get("proposed_salary") or p_copy.get("salary") or 60)
                p_copy["contract_years"] = int(cd.get("proposed_years") or 1)
                p_copy["contract_start_year"] = next_year
                p_copy["contract_end_year"] = int(cd.get("proposed_end_year") or (next_year + p_copy["contract_years"] - 1))
                p_copy["contract_type"] = cd.get("proposed_contract_type") or "standard"
                p_copy["buyout_fee"] = int(cd.get("proposed_buyout_fee") or 0)
            else:
                # Expired contract entering FA market
                p_copy["status"] = "free_agent"
                p_copy["roster_slot"] = "free_agent"
                p_copy["club_id"] = None
                p_copy["contract_years"] = 0
                p_copy["contract_end_year"] = None
                p_copy["contract_type"] = "free_agent"
                p_copy["buyout_fee"] = 0
        elif p_copy.get("status") != "active":
            p_copy["salary"] = calculate_player_salary(
                p_copy.get("bonus_rating", 0),
                bool(p_copy.get("is_flex") or p_copy.get("primary_role") == "Flex"),
                "free_agent",
            )
        elif not p_copy.get("salary"):
            p_copy["salary"] = calculate_player_salary(
                p_copy.get("bonus_rating", 0),
                bool(p_copy.get("is_flex") or p_copy.get("primary_role") == "Flex"),
                p_copy.get("roster_slot", "starter"),
            )
        st = p_copy.get("status", "active")
        cid = p_copy.get("club_id")
        if st == "retired":
            continue
        elif st == "active" and cid:
            if p_copy.get("roster_slot") == "bench":
                bench_by_club.setdefault(cid, []).append(p_copy)
            else:
                starters_by_club.setdefault(cid, []).append(p_copy)
        else:
            fa_pool.append(p_copy)

    for cb in (comeback_dicts or []):
        fa_pool.append({
            "id": cb["player_id"],
            "ign": cb["ign"],
            "age": cb["age"],
            "nationality": cb["nationality"],
            "nationality_flag": cb.get("nationality_flag", "🏳️"),
            "region_slug": cb["region_slug"],
            "primary_role": cb["primary_role"],
            "secondary_role": cb.get("secondary_role"),
            "is_flex": bool(cb.get("is_flex")),
            "is_igl": bool(cb.get("is_igl")),
            "bonus_rating": clamp_bonus(cb.get("bonus_rating", 0)),
            "roster_slot": "free_agent",
            "status": "free_agent",
        })

    for rk in (rookie_dicts or []):
        rk_copy = dict(rk)
        rk_copy["roster_slot"] = "free_agent"
        rk_copy["status"] = "free_agent"
        fa_pool.append(rk_copy)

    club_states = (
        CampaignClubState.query
        .options(joinedload(CampaignClubState.club).joinedload(Club.region))
        .filter_by(campaign_id=campaign_id)
        .all()
    )

    scenarios_by_club: Dict[int, List[str]] = {}
    for stl in CampaignStoryline.query.filter_by(campaign_id=campaign_id, year=next_year).all():
        if stl.club_id and stl.scenario_key:
            scenarios_by_club.setdefault(stl.club_id, []).append(stl.scenario_key)

    clubs_in: List[Dict[str, Any]] = []
    for cs in club_states:
        club = cs.club
        if not club:
            continue
        reg_slug = club.region.slug if club.region else "pacific"
        c_info = get_club_country_info(club.short_code, reg_slug)
        cap = cs.salary_cap if (cs.salary_cap and cs.salary_cap > 0) else get_club_salary_cap(
            club.short_code, bool(cs.is_partner), reg_slug,
            owner_tier=cs.owner_tier, cash_reserve=cs.cash_reserve, media_rating=cs.media_rating,
            consecutive_deficit_years=cs.consecutive_deficit_years or 0,
        )
        perf = club_perf.get(club.id, {})
        b_intl = perf.get("best_intl_rank")
        b_reg = perf.get("best_regional_rank")
        intl_cnt = int(perf.get("intl_appearances", 0))
        poor_flag = 1 if (club.id in prev_stay_logs and intl_cnt == 0 and (b_reg is None or b_reg > 4)) else 0

        clubs_in.append({
            "id": club.id,
            "short_code": club.short_code,
            "name": club.name,
            "region_slug": reg_slug,
            "country_code": c_info["country_code"],
            "is_partner": bool(cs.is_partner),
            "salary_cap": cap,
            "owner_tier": int(cs.owner_tier or 2),
            "cash_reserve": int(cs.cash_reserve if cs.cash_reserve is not None else 900),
            "media_rating": int(cs.media_rating if cs.media_rating is not None else 65),
            "consecutive_deficit_years": int(cs.consecutive_deficit_years or 0),
            "active_scenarios": scenarios_by_club.get(club.id, []),
            "best_intl_rank": b_intl,
            "best_regional_rank": b_reg,
            "intl_appearances": intl_cnt,
            "consecutive_poor_years": poor_flag,
            "starters": starters_by_club.get(club.id, []),
            "bench": bench_by_club.get(club.id, []),
        })

    return generate_rostermania_plan(clubs=clubs_in, free_agents=fa_pool, next_year=next_year)


def generate_preseason_personnel_draft(campaign_id: int, target_year: Optional[int] = None) -> Dict[str, Any]:
    """Sinh Dự thảo Biến động Nhân sự & Thị trường Chuyển nhượng (Rostermania) Tiền Mùa Giải
    để trình lên người chơi duyệt trước khi sang năm mới.
    """
    camp = db.session.get(Campaign, campaign_id)
    if not camp:
        raise ValueError("Không tìm thấy chiến dịch")

    next_year = int(target_year or (camp.current_year + 1))
    prev_year = next_year - 1

    # Tính thành tích mùa vừa qua của từng CLB để hỗ trợ tăng chỉ số cho các đội mạnh
    placements = CampaignStagePlacement.query.filter_by(campaign_id=campaign_id, year=prev_year).all()
    club_success: Dict[int, float] = {}
    for p in placements:
        score = 0.4
        if p.rank == 1:
            score = 0.95
        elif p.rank == 2:
            score = 0.85
        elif p.rank <= 4:
            score = 0.72
        club_success[p.club_id] = max(club_success.get(p.club_id, 0.4), score)

    players = (
        CampaignPlayer.query
        .options(joinedload(CampaignPlayer.club).joinedload(Club.region))
        .filter_by(campaign_id=campaign_id)
        .all()
    )
    player_accolades = build_campaign_accolades_map(campaign_id, players)
    player_dicts = [p.to_dict(current_year=prev_year, accolades=player_accolades.get(p.id)) for p in players]

    # Build club context for dynamic contract renewals
    club_states_ctx = (
        CampaignClubState.query
        .options(joinedload(CampaignClubState.club).joinedload(Club.region))
        .filter_by(campaign_id=campaign_id)
        .all()
    )
    sc_by_club: Dict[int, List[str]] = {}
    for stl in CampaignStoryline.query.filter_by(campaign_id=campaign_id, year=next_year).all():
        if stl.club_id and stl.scenario_key:
            sc_by_club.setdefault(stl.club_id, []).append(stl.scenario_key)

    club_ctx_map: Dict[int, Dict[str, Any]] = {}
    for cs in club_states_ctx:
        if not cs.club:
            continue
        rs = cs.club.region.slug if cs.club.region else "pacific"
        ci = get_club_country_info(cs.club.short_code, rs)
        club_ctx_map[cs.club_id] = {
            "short_code": cs.club.short_code,
            "region_slug": rs,
            "country_code": ci["country_code"],
            "is_partner": bool(cs.is_partner),
            "owner_tier": int(cs.owner_tier or 2),
            "salary_cap": int(cs.salary_cap or 1200),
            "cash_reserve": int(cs.cash_reserve if cs.cash_reserve is not None else 900),
            "active_scenarios": sc_by_club.get(cs.club_id, []),
        }

    draft = evaluate_offseason_player_events(
        players=player_dicts,
        next_year=next_year,
        club_success_scores=club_success,
        target_pool_size=560,
        club_context_map=club_ctx_map,
        player_accolades=player_accolades,
    )

    ret_ids = {int(item["player_id"]) for item in draft.get("retirements", []) if item.get("approved", True)}
    evo_map = {int(item["player_id"]): item for item in draft.get("role_evolutions", []) if item.get("approved", True)}
    rat_map = {int(item["player_id"]): int(item["new_bonus"]) for item in draft.get("rating_changes", []) if item.get("approved", True)}

    rostermania = _build_rostermania_inputs(
        campaign_id=campaign_id,
        prev_year=prev_year,
        next_year=next_year,
        players_dicts=player_dicts,
        retired_ids=ret_ids,
        comeback_dicts=draft.get("comebacks", []),
        rookie_dicts=draft.get("rookies", []),
        evo_map=evo_map,
        rating_map=rat_map,
        contract_decisions=draft.get("contracts", []),
    )

    draft["transfers"] = rostermania["moves"]
    draft["transfer_summary"] = rostermania["summary"]
    draft["summary"]["transfers_count"] = len(rostermania["moves"])
    draft["campaign_id"] = campaign_id
    return draft


def commit_preseason_personnel_decisions(
    campaign_id: int,
    decisions: Optional[Dict[str, Any]] = None,
    target_year: Optional[int] = None,
    run_ai_transfers: bool = True,
) -> Dict[str, Any]:
    """Áp dụng các quyết định Tiền Mùa Giải đã được người chơi phê duyệt:
    1. Tăng 1 tuổi cho toàn bộ tuyển thủ, cập nhật years_retired / seasons_played.
    2. Thực thi Giải nghệ, Comeback, Tiến hóa Role/Flex, Điều chỉnh chỉ số đã duyệt.
    3. Thêm các Tân binh Debut đã duyệt vào Free Agents.
    4. Cho AI các CLB chuyển nhượng bổ sung đủ 5 Starter, đủ 4 Role, trong Quỹ lương & đúng Bản sắc Ngoại binh.
    """
    camp = db.session.get(Campaign, campaign_id)
    if not camp:
        raise ValueError("Không tìm thấy chiến dịch")

    eff_year = int(target_year or camp.current_year)
    if decisions is None:
        decisions = generate_preseason_personnel_draft(campaign_id, target_year=eff_year)

    players_by_id = {
        p.id: p
        for p in CampaignPlayer.query.filter_by(campaign_id=campaign_id).all()
    }

    # 1. Tăng tuổi & thâm niên cho toàn bộ pool
    for p in players_by_id.values():
        p.age = int(p.age or 20) + 1
        if p.status == "retired":
            p.years_retired = int(p.years_retired or 0) + 1
        elif p.status == "active":
            p.seasons_played = int(p.seasons_played or 0) + 1

    # 2. Thực thi Giải nghệ (chỉ những người có approved=True)
    approved_retirements = 0
    for item in decisions.get("retirements", []):
        if not item.get("approved", True):
            continue
        p = players_by_id.get(int(item["player_id"]))
        if p and p.status != "retired":
            retire_reason = item.get("reason") or f"Giải nghệ cuối mùa {eff_year - 1}"
            _close_current_player_stint(p.id, eff_year, "preseason", retire_reason)
            _log_player_event(
                campaign_id, p.id, eff_year, "retired",
                f"Giải nghệ ở tuổi {p.age}",
                f"Khép lại sự nghiệp sau {p.seasons_played or 0} mùa giải. {retire_reason}",
                stage_key="preseason",
            )
            p.status = "retired"
            p.roster_slot = "retired"
            p.club_id = None
            p.retired_year = eff_year
            p.years_retired = 0
            p.career_note = retire_reason
            approved_retirements += 1

    # 3. Thực thi Comeback (chỉ những người có approved=True)
    approved_comebacks = 0
    for item in decisions.get("comebacks", []):
        if not item.get("approved", True):
            continue
        p = players_by_id.get(int(item["player_id"]))
        if p and p.status == "retired":
            years_away = int(p.years_retired or 0)
            p.status = "free_agent"
            p.roster_slot = "free_agent"
            p.club_id = None
            p.years_retired = 0
            p.contract_years = 0
            p.contract_start_year = None
            p.contract_end_year = None
            p.contract_type = "free_agent"
            p.buyout_fee = 0
            p.signing_bonus = 0
            p.bonus_rating = clamp_bonus(item.get("bonus_rating", p.bonus_rating))
            cb_acc = build_campaign_accolades_map(campaign_id, [p]).get(p.id, {})
            p.salary = int(calculate_dynamic_contract_offer(
                bonus_rating=p.bonus_rating, age=p.age,
                is_flex=bool(p.is_flex or p.primary_role == "Flex"),
                is_igl=bool(p.is_igl), nationality=p.nationality,
                club_region_slug=p.region_slug, club_country_code=p.nationality,
                roster_slot="free_agent", contract_years=0,
                salary_factor=float(p.salary_factor or 1.0),
                champions_titles=int(cb_acc.get("champions_titles", 0)),
                masters_titles=int(cb_acc.get("masters_titles", 0)),
                ewc_gauntlet_titles=int(cb_acc.get("ewc_gauntlet_titles", 0)),
                intl_runners_up=int(cb_acc.get("intl_runners_up", 0)),
                regional_titles=int(cb_acc.get("regional_titles", 0)),
                tournament_mvps=int(cb_acc.get("tournament_mvps", 0)),
                mvp_count=int(cb_acc.get("mvp_count", 0)),
                svp_count=int(cb_acc.get("svp_count", 0)),
                world_poty_count=int(cb_acc.get("world_poty_count", 0)),
                world_top3_count=int(cb_acc.get("world_top3_count", 0)),
                world_top10_count=int(cb_acc.get("world_top10_count", 0)),
                regional_role_1st=int(cb_acc.get("regional_role_1st", 0)),
                regional_role_top3=int(cb_acc.get("regional_role_top3", 0)),
                deterministic=True,
            )["salary"])
            p.career_note = f"Comeback gây chấn động ở tuổi {p.age} (Mùa {eff_year})"
            _log_player_event(
                campaign_id, p.id, eff_year, "comeback",
                f"Comeback lịch sử ở tuổi {p.age}",
                f"Trở lại thi đấu chuyên nghiệp sau {years_away} năm giải nghệ (Bonus +{p.bonus_rating}).",
                stage_key="preseason",
            )
            approved_comebacks += 1

    # 4. Thực thi Tiến hóa Role / Flex (giữ nguyên lương hợp đồng đang còn hạn)
    approved_evolutions = 0
    for item in decisions.get("role_evolutions", []):
        if not item.get("approved", True):
            continue
        p = players_by_id.get(int(item["player_id"]))
        if p and p.status != "retired":
            old_role = "Flex" if p.is_flex else p.primary_role
            p.primary_role = item.get("new_role", p.primary_role)
            p.secondary_role = item.get("new_secondary_role", p.secondary_role)
            p.is_flex = bool(item.get("new_is_flex", p.is_flex or p.primary_role == "Flex"))
            if p.status == "free_agent":
                p.salary = calculate_player_salary(p.bonus_rating, p.is_flex, "free_agent")
            new_role_disp = "✨ Flex" if p.is_flex else p.primary_role
            _log_player_event(
                campaign_id, p.id, eff_year, "role_evolution",
                f"Tiến hóa Role: {old_role} → {new_role_disp}",
                item.get("reason") or f"Mở rộng bể tướng cho mùa giải {eff_year}.",
                stage_key="preseason",
            )
            approved_evolutions += 1

    # 5. Thực thi Điều chỉnh chỉ số (+0..+5) (giữ nguyên lương hợp đồng đang khóa — tạo hợp đồng Siêu Hời / Gánh Lương!)
    for item in decisions.get("rating_changes", []):
        if not item.get("approved", True):
            continue
        p = players_by_id.get(int(item["player_id"]))
        if p and p.status != "retired":
            old_b = clamp_bonus(p.bonus_rating)
            new_b = clamp_bonus(item.get("new_bonus", p.bonus_rating))
            if new_b != old_b:
                res_m = apply_merit_or_warning_delta(
                    old_b,
                    growth_points=p.growth_points or 0,
                    warning_points=p.warning_points or 0,
                    direct_bonus_delta=(new_b - old_b),
                )
                p.bonus_rating = res_m["new_bonus"]
                p.growth_points = res_m["new_growth_points"]
                p.warning_points = res_m["new_warning_points"]
                if p.status == "free_agent":
                    p.salary = calculate_player_salary(p.bonus_rating, bool(p.is_flex or p.primary_role == "Flex"), "free_agent")
                _log_player_event(
                    campaign_id, p.id, eff_year, "rating_change",
                    f"Biến động chỉ số: +{old_b} → +{p.bonus_rating}",
                    item.get("reason") or ("Phong độ thăng tiến" if p.bonus_rating > old_b else "Thay đổi theo tuổi tác"),
                    stage_key="preseason",
                )

    # 5.5. Thực thi Gia hạn / Hết hạn Hợp đồng (Multi-year Contracts)
    approved_renewals = 0
    expired_releases = 0
    for c_item in decisions.get("contracts", []):
        pid_raw = c_item.get("player_id")
        if pid_raw is None:
            continue
        p = players_by_id.get(int(pid_raw))
        if not p or p.status != "active" or not p.club_id:
            continue
        club_obj = db.session.get(Club, p.club_id)
        if not club_obj:
            continue
        want_renew = (c_item.get("action") == "renew" and c_item.get("approved", True))
        if want_renew:
            old_sal = int(p.salary or 60)
            new_sal = int(c_item.get("proposed_salary") or old_sal)
            new_yrs = max(1, min(3, int(c_item.get("proposed_years") or 1)))
            p.salary = new_sal
            p.contract_years = new_yrs
            p.contract_start_year = eff_year
            p.contract_end_year = eff_year + new_yrs - 1
            p.contract_type = c_item.get("proposed_contract_type") or "standard"
            p.buyout_fee = int(c_item.get("proposed_buyout_fee") or calculate_buyout_fee(new_sal, new_yrs, p.bonus_rating, p.roster_slot))
            p.signing_bonus = int(c_item.get("proposed_signing_bonus") or 0)
            cur_stint = CampaignPlayerTeamStint.query.filter_by(player_id=p.id, is_current=True).first()
            if cur_stint:
                cur_stint.salary_at_signing = new_sal
                cur_stint.contract_years = new_yrs
                cur_stint.contract_end_year = p.contract_end_year
                cur_stint.contract_type = p.contract_type
                cur_stint.buyout_fee = p.buyout_fee
            ev_title = (
                f"Tái đàm phán tăng lương ({new_yrs} năm) với {club_obj.short_code}"
                if c_item.get("is_renegotiation")
                else f"Gia hạn hợp đồng {new_yrs} năm với {club_obj.short_code}"
            )
            _log_player_event(
                campaign_id, p.id, eff_year, "contract",
                ev_title,
                f"${old_sal}K → ${new_sal}K/năm ({eff_year}–{p.contract_end_year}) · Tổng {format_usd_k_short(new_sal * new_yrs)} · Buyout {format_usd_k_short(p.buyout_fee)}.",
                stage_key="preseason", club=club_obj,
            )
            approved_renewals += 1
        else:
            old_end = p.contract_end_year
            p.club_id = None
            p.status = "free_agent"
            p.roster_slot = "free_agent"
            p.contract_years = 0
            p.contract_start_year = None
            p.contract_end_year = None
            p.contract_type = "free_agent"
            p.buyout_fee = 0
            p.signing_bonus = 0
            ex_acc = build_campaign_accolades_map(campaign_id, [p]).get(p.id, {})
            p.salary = int(calculate_dynamic_contract_offer(
                bonus_rating=p.bonus_rating, age=p.age,
                is_flex=bool(p.is_flex or p.primary_role == "Flex"),
                is_igl=bool(p.is_igl), nationality=p.nationality,
                club_region_slug=p.region_slug, club_country_code=p.nationality,
                roster_slot="free_agent", contract_years=0,
                salary_factor=float(p.salary_factor or 1.0),
                champions_titles=int(ex_acc.get("champions_titles", 0)),
                masters_titles=int(ex_acc.get("masters_titles", 0)),
                ewc_gauntlet_titles=int(ex_acc.get("ewc_gauntlet_titles", 0)),
                intl_runners_up=int(ex_acc.get("intl_runners_up", 0)),
                regional_titles=int(ex_acc.get("regional_titles", 0)),
                tournament_mvps=int(ex_acc.get("tournament_mvps", 0)),
                mvp_count=int(ex_acc.get("mvp_count", 0)),
                svp_count=int(ex_acc.get("svp_count", 0)),
                world_poty_count=int(ex_acc.get("world_poty_count", 0)),
                world_top3_count=int(ex_acc.get("world_top3_count", 0)),
                world_top10_count=int(ex_acc.get("world_top10_count", 0)),
                regional_role_1st=int(ex_acc.get("regional_role_1st", 0)),
                regional_role_top3=int(ex_acc.get("regional_role_top3", 0)),
                deterministic=True,
            )["salary"])
            _close_current_player_stint(p.id, eff_year, "preseason", f"Hết hạn HĐ cuối {old_end or (eff_year - 1)} tại {club_obj.short_code}")
            _log_player_event(
                campaign_id, p.id, eff_year, "released",
                f"Hết hạn hợp đồng rời {club_obj.short_code}",
                f"Không gia hạn sau mùa {old_end or (eff_year - 1)}, bước ra thị trường Tự do.",
                stage_key="preseason", club=club_obj,
            )
            expired_releases += 1

    # 6. Thêm Tân binh Debut được duyệt
    existing_igns = {p.ign.lower() for p in players_by_id.values()}
    approved_rookies = 0
    created_rookies: List[CampaignPlayer] = []
    rookies_by_temp_key: Dict[str, CampaignPlayer] = {}
    for rk in decisions.get("rookies", []):
        if not rk.get("approved", True):
            continue
        ign = str(rk.get("ign") or "").strip()
        if not ign or ign.lower() in existing_igns:
            continue
        existing_igns.add(ign.lower())
        cc = rk.get("nationality", "SG_MY")
        rg = rk.get("region_slug") or SUBREGION_METADATA.get(cc, {}).get("region", "pacific")
        b = clamp_bonus(rk.get("bonus_rating", 0))
        is_flx = bool(rk.get("is_flex") or rk.get("primary_role") == "Flex")
        rk_igl = bool(rk.get("is_igl", False))
        rk_age = int(rk.get("age", 18))
        rk_sf = float(rk.get("salary_factor") or roll_player_salary_factor(b, rk_age, is_real_life=False, is_igl=rk_igl))
        rk_sal = int(rk.get("salary") or calculate_dynamic_contract_offer(
            bonus_rating=b, age=rk_age, is_flex=is_flx, is_igl=rk_igl,
            nationality=cc, club_region_slug=rg, club_country_code=cc,
            roster_slot="free_agent", contract_years=0, salary_factor=rk_sf, deterministic=True,
        )["salary"])
        new_rk = CampaignPlayer(
            campaign_id=campaign_id,
            club_id=None,
            ign=ign,
            real_name=ign,
            age=rk_age,
            nationality=cc,
            region_slug=rg,
            primary_role=rk.get("primary_role", "Duelist"),
            secondary_role=rk.get("secondary_role"),
            is_flex=is_flx,
            is_igl=rk_igl,
            bonus_rating=b,
            salary=rk_sal,
            contract_years=0,
            contract_start_year=None,
            contract_end_year=None,
            contract_type="free_agent",
            buyout_fee=0,
            signing_bonus=0,
            salary_factor=rk_sf,
            roster_slot="free_agent",
            status="free_agent",
            debut_year=eff_year,
            seasons_played=0,
            is_custom=bool(rk.get("is_custom", False)),
            is_real_life=False,
            career_note=rk.get("career_note") or f"Tân binh debut mùa {eff_year}",
        )
        db.session.add(new_rk)
        created_rookies.append(new_rk)
        if rk.get("temp_key"):
            rookies_by_temp_key[str(rk["temp_key"])] = new_rk
        players_by_id[id(new_rk)] = new_rk  # temp placeholder removed on flush below
        approved_rookies += 1

    db.session.flush()
    for rk_obj in created_rookies:
        players_by_id.pop(id(rk_obj), None)
        players_by_id[rk_obj.id] = rk_obj
        _log_player_event(
            campaign_id, rk_obj.id, eff_year, "debut",
            f"Tân binh debut mùa {eff_year}",
            f"Gia nhập pool Free Agent ({rk_obj.primary_role} · Bonus +{rk_obj.bonus_rating}).",
            stage_key="preseason",
        )

    # 7. Thực thi Thị trường Chuyển nhượng Rostermania + Bù khuyết đảm bảo 96/96 CLB hợp lệ
    ai_transfers: List[Dict[str, Any]] = []
    transfer_logs_count = 0
    if run_ai_transfers:
        rng = random.Random()
        club_states = (
            CampaignClubState.query
            .options(joinedload(CampaignClubState.club).joinedload(Club.region))
            .filter_by(campaign_id=campaign_id)
            .order_by(CampaignClubState.is_partner.desc(), CampaignClubState.story_rating.desc())
            .all()
        )
        cs_by_club = {cs.club_id: cs for cs in club_states if cs.club}
        clubs_by_id = {cs.club_id: cs.club for cs in club_states if cs.club}

        proposed_moves = decisions.get("transfers")
        if proposed_moves is None:
            # Headless / marathon callers without UI draft: run Rostermania directly on current state
            p_dicts = [p.to_dict() for p in players_by_id.values()]
            rm_plan = _build_rostermania_inputs(
                campaign_id=campaign_id,
                prev_year=eff_year - 1,
                next_year=eff_year,
                players_dicts=p_dicts,
            )
            proposed_moves = rm_plan.get("moves", [])

        transfer_logs_count = _apply_rostermania_moves(
            campaign_id=campaign_id,
            moves=proposed_moves,
            eff_year=eff_year,
            window="preseason",
            players_by_id=players_by_id,
            rookies_by_temp_key=rookies_by_temp_key,
            clubs_by_id=clubs_by_id,
            cs_by_club=cs_by_club,
            existing_igns=existing_igns,
            rng=rng,
        )

        # Safety pass: guarantees 100% of clubs satisfy 5 Starters, 4 Core Roles, <= 2 Imports, <= Salary Cap
        fa_pool = CampaignPlayer.query.filter_by(campaign_id=campaign_id, status="free_agent").all()
        for cs in club_states:
            if not cs.club:
                continue
            fill_res = _fill_club_roster_to_valid(campaign_id, cs.club, cs, fa_pool, rng, debut_year=eff_year)
            ai_transfers.extend(fill_res.get("signings", []))
    else:
        sync_all_club_player_bonuses_and_caps(campaign_id)

    db.session.flush()
    promoted_igls = ensure_all_clubs_have_igl(campaign_id, eff_year=eff_year, stage_key="preseason", log_event=True)

    db.session.commit()
    return {
        "success": True,
        "year": eff_year,
        "approved_retirements": approved_retirements,
        "approved_comebacks": approved_comebacks,
        "approved_evolutions": approved_evolutions,
        "approved_renewals": approved_renewals,
        "expired_releases": expired_releases,
        "approved_rookies": approved_rookies,
        "promoted_igls": promoted_igls,
        "rostermania_moves_count": transfer_logs_count,
        "ai_signings_count": len(ai_transfers) + transfer_logs_count,
        "ai_signings_preview": ai_transfers[:20],
    }


# ─────────────────────────────────────────────────────────────────────────────
# Player Career History: Team Stints, Tournament Achievements & Dossier Profile
# ─────────────────────────────────────────────────────────────────────────────

_PLAYER_STAGE_ORDER: Dict[str, int] = {
    "open_qualifier": 1,
    "kickoff": 2,
    "master": 3,
    "oq_stage1": 4,
    "stage1": 5,
    "ewc_qualifier": 6,
    "gauntlet": 7,
    "ewc": 8,
    "oq_stage2": 9,
    "stage2": 10,
    "champion": 11,
}
_INTL_STAGE_KEYS = {"major", "master", "gauntlet", "ewc", "champion"}


def _log_player_event(
    campaign_id: int,
    player_id: int,
    year: int,
    event_type: str,
    title: str,
    description: str = "",
    stage_key: Optional[str] = None,
    club: Optional[Club] = None,
) -> CampaignPlayerEvent:
    ev = CampaignPlayerEvent(
        campaign_id=campaign_id,
        player_id=player_id,
        year=int(year),
        stage_key=(stage_key or "")[:30] or None,
        event_type=event_type[:30],
        club_id=club.id if club else None,
        club_code_snapshot=(club.short_code if club else None),
        title=title[:150],
        description=(description or "")[:255] or None,
    )
    db.session.add(ev)
    return ev


def _close_current_player_stint(
    player_id: int,
    left_year: int,
    left_stage: Optional[str] = None,
    leave_reason: str = "",
) -> int:
    active_stints = CampaignPlayerTeamStint.query.filter_by(
        player_id=player_id, is_current=True
    ).all()
    for st in active_stints:
        st.is_current = False
        st.left_year = int(left_year)
        st.left_stage = (left_stage or "")[:30] or None
        st.leave_reason = (leave_reason or "")[:120] or None
    return len(active_stints)


def _open_player_stint(
    campaign_id: int,
    player_id: int,
    club: Club,
    roster_slot: str,
    salary: int,
    joined_year: int,
    joined_stage: Optional[str] = None,
    leave_reason_prev: str = "Chuyển đội",
    contract_years: int = 1,
    contract_end_year: Optional[int] = None,
    contract_type: str = "standard",
    buyout_fee: int = 0,
) -> CampaignPlayerTeamStint:
    _close_current_player_stint(
        player_id,
        left_year=joined_year,
        left_stage=joined_stage,
        leave_reason=leave_reason_prev,
    )
    st = CampaignPlayerTeamStint(
        campaign_id=campaign_id,
        player_id=player_id,
        club_id=club.id,
        club_code_snapshot=club.short_code,
        club_name_snapshot=club.name,
        roster_slot=roster_slot if roster_slot in ("starter", "bench") else "starter",
        salary_at_signing=int(salary or 60),
        contract_years=max(1, int(contract_years or 1)),
        contract_end_year=contract_end_year if contract_end_year is not None else (int(joined_year) + max(1, int(contract_years or 1)) - 1),
        contract_type=contract_type or "standard",
        buyout_fee=int(buyout_fee or 0),
        joined_year=int(joined_year),
        joined_stage=(joined_stage or "")[:30] or None,
        is_current=True,
    )
    db.session.add(st)
    return st


def _seed_initial_player_history(
    campaign_id: int,
    cp: CampaignPlayer,
    club: Optional[Club],
    campaign_start_year: int,
) -> None:
    """Create initial debut event and club stint for a newly created player."""
    if cp.is_real_life and (cp.debut_year or campaign_start_year) < campaign_start_year:
        ev_title = f"Bước vào chiến dịch VCT {campaign_start_year}"
        ev_desc = f"Debut chuyên nghiệp từ năm {cp.debut_year} ({cp.primary_role}, +{cp.bonus_rating})."
    else:
        ev_title = f"Ra mắt VCT mùa {campaign_start_year}"
        ev_desc = f"Role {cp.primary_role} · Bonus +{cp.bonus_rating}."

    db.session.add(CampaignPlayerEvent(
        campaign_id=campaign_id,
        player_id=cp.id,
        year=campaign_start_year,
        stage_key="kickoff",
        event_type="debut",
        club_id=club.id if club else None,
        club_code_snapshot=club.short_code if club else None,
        title=ev_title[:150],
        description=ev_desc[:255],
    ))

    if club and cp.status == "active":
        db.session.add(CampaignPlayerTeamStint(
            campaign_id=campaign_id,
            player_id=cp.id,
            club_id=club.id,
            club_code_snapshot=club.short_code,
            club_name_snapshot=club.name,
            roster_slot=cp.roster_slot if cp.roster_slot in ("starter", "bench") else "starter",
            salary_at_signing=int(cp.salary or 60),
            contract_years=max(1, int(cp.contract_years or 1)),
            contract_end_year=cp.contract_end_year,
            contract_type=cp.contract_type or "standard",
            buyout_fee=int(cp.buyout_fee or 0),
            joined_year=int(campaign_start_year),
            joined_stage="kickoff",
            is_current=True,
        ))


def sync_player_placements_for_stage(
    campaign_id: int,
    year: int,
    stage_key: str,
    club_placements: Optional[List[CampaignStagePlacement]] = None,
) -> int:
    """Snapshot player tournament achievements anchored to the exact club roster when the stage concluded."""
    placements = club_placements
    if placements is None:
        placements = CampaignStagePlacement.query.filter_by(
            campaign_id=campaign_id, year=year, stage_key=stage_key
        ).all()
    if not placements:
        return 0

    placement_by_club = {pl.club_id: pl for pl in placements if pl.club_id}
    club_ids = list(placement_by_club.keys())
    if not club_ids:
        return 0

    active_players = (
        CampaignPlayer.query
        .filter(
            CampaignPlayer.campaign_id == campaign_id,
            CampaignPlayer.status == "active",
            CampaignPlayer.club_id.in_(club_ids),
        )
        .all()
    )
    if not active_players:
        return 0

    clubs_by_id = {c.id: c for c in Club.query.filter(Club.id.in_(club_ids)).all()}
    existing_by_pid = {
        rec.player_id: rec
        for rec in CampaignPlayerPlacement.query.filter_by(
            campaign_id=campaign_id, year=year, stage_key=stage_key
        ).all()
    }

    # Pull actual match W-L from CampaignMatchRecord whenever available
    from services.campaign_service import backfill_stage_match_records_if_needed
    backfill_stage_match_records_if_needed(campaign_id)
    match_rows = CampaignMatchRecord.query.filter_by(
        campaign_id=campaign_id, year=year, stage_key=stage_key
    ).all()
    wl_by_club: Dict[int, List[int]] = {}
    for mr in match_rows:
        if mr.winner_id:
            wl_by_club.setdefault(mr.winner_id, [0, 0])[0] += 1
            loser_id = mr.team_b_id if mr.winner_id == mr.team_a_id else mr.team_a_id
            if loser_id:
                wl_by_club.setdefault(loser_id, [0, 0])[1] += 1

    changes = 0
    for pl_obj in active_players:
        team_pl = placement_by_club.get(pl_obj.club_id)
        if not team_pl:
            continue
        club_obj = clubs_by_id.get(pl_obj.club_id)
        c_code = club_obj.short_code if club_obj else f"C{pl_obj.club_id}"
        c_name = club_obj.name if club_obj else c_code
        slot = pl_obj.roster_slot if pl_obj.roster_slot in ("starter", "bench") else "starter"
        team_pm = int(team_pl.prize_money or 0)
        share = (team_pm // 5) if slot == "starter" else 0
        b_snap = clamp_bonus(pl_obj.bonus_rating)
        if pl_obj.club_id in wl_by_club:
            m_won, m_lost = wl_by_club[pl_obj.club_id]
        else:
            m_won = int(team_pl.matches_won or 0)
            m_lost = int(team_pl.matches_lost or 0)

        rec = existing_by_pid.get(pl_obj.id)
        if rec is None:
            db.session.add(CampaignPlayerPlacement(
                campaign_id=campaign_id,
                player_id=pl_obj.id,
                club_id=pl_obj.club_id,
                club_code_snapshot=c_code,
                club_name_snapshot=c_name,
                year=year,
                stage_key=stage_key,
                tournament_name=team_pl.tournament_name,
                region_slug=team_pl.region_slug,
                roster_slot=slot,
                rank=team_pl.rank,
                rank_display=team_pl.rank_display,
                matches_won=m_won,
                matches_lost=m_lost,
                team_prize_money=team_pm,
                player_prize_share=share,
                bonus_snapshot=b_snap,
            ))
            changes += 1
        else:
            rec.club_id = pl_obj.club_id
            rec.club_code_snapshot = c_code
            rec.club_name_snapshot = c_name
            rec.tournament_name = team_pl.tournament_name
            rec.region_slug = team_pl.region_slug
            rec.roster_slot = slot
            rec.rank = team_pl.rank
            rec.rank_display = team_pl.rank_display
            rec.matches_won = m_won
            rec.matches_lost = m_lost
            rec.team_prize_money = team_pm
            rec.player_prize_share = share
            rec.bonus_snapshot = b_snap
            changes += 1

    if changes > 0:
        db.session.flush()
    return changes


_MERIT_STAGE_KEYS = ("kickoff", "master", "stage1", "gauntlet", "ewc", "stage2", "champion")


def evaluate_stage_player_merits(
    campaign_id: int,
    year: int,
    stage_key: str,
    club_placements: Optional[List[CampaignStagePlacement]] = None,
) -> List[Dict[str, Any]]:
    """Đánh giá Thưởng Ảo (⭐) / Bứt phá trực tiếp / Cảnh Cáo (⚠️) cho tuyển thủ ngay sau mỗi giải chính thức.
    - Idempotent theo cột `player_merits_applied` trên CampaignStage (chống mở khóa để farm trùng).
    - Khi tăng/giảm bonus giữa mùa: cập nhật ngay `cs.player_bonus`, giữ nguyên `salary` đến hết mùa.
    """
    if stage_key not in _MERIT_STAGE_KEYS:
        return []

    stage_rec = CampaignStage.query.filter_by(
        campaign_id=campaign_id, year=year, stage_key=stage_key
    ).first()
    if stage_rec and stage_rec.player_merits_applied:
        return []

    placements = club_placements
    if placements is None:
        placements = CampaignStagePlacement.query.filter_by(
            campaign_id=campaign_id, year=year, stage_key=stage_key
        ).all()
    if not placements:
        if stage_rec:
            stage_rec.player_merits_applied = True
            db.session.flush()
        return []

    club_ids = [pl.club_id for pl in placements if pl.club_id]
    if not club_ids:
        return []

    clubs_by_id = {c.id: c for c in Club.query.filter(Club.id.in_(club_ids)).all()}
    starters_by_club: Dict[int, List[CampaignPlayer]] = {}
    for p in CampaignPlayer.query.filter(
        CampaignPlayer.campaign_id == campaign_id,
        CampaignPlayer.status == "active",
        CampaignPlayer.roster_slot == "starter",
        CampaignPlayer.club_id.in_(club_ids),
    ).all():
        starters_by_club.setdefault(p.club_id, []).append(p)

    # Pull actual W-L from CampaignMatchRecord when available
    wl_by_club: Dict[int, List[int]] = {}
    for mr in CampaignMatchRecord.query.filter_by(
        campaign_id=campaign_id, year=year, stage_key=stage_key
    ).all():
        if mr.winner_id:
            wl_by_club.setdefault(mr.winner_id, [0, 0])[0] += 1
            loser_id = mr.team_b_id if mr.winner_id == mr.team_a_id else mr.team_a_id
            if loser_id:
                wl_by_club.setdefault(loser_id, [0, 0])[1] += 1

    club_results_in: List[Dict[str, Any]] = []
    for pl in placements:
        st_list = starters_by_club.get(pl.club_id) or []
        if not st_list:
            continue
        c_obj = clubs_by_id.get(pl.club_id)
        if pl.club_id in wl_by_club:
            mw, ml = wl_by_club[pl.club_id]
        else:
            mw, ml = int(pl.matches_won or 0), int(pl.matches_lost or 0)
        club_results_in.append({
            "club_id": pl.club_id,
            "club_code": c_obj.short_code if c_obj else f"C{pl.club_id}",
            "tournament_name": pl.tournament_name,
            "rank": pl.rank,
            "matches_won": mw,
            "matches_lost": ml,
            "starters": [p.to_dict() for p in st_list],
        })

    if not club_results_in:
        if stage_rec:
            stage_rec.player_merits_applied = True
            db.session.flush()
        return []

    # Synchronize CampaignMatchRecord so every completed match has Match MVP (win) & SVP (lose)
    from services.campaign_service import sync_stage_match_records
    if stage_rec:
        sync_stage_match_records(campaign_id, stage_rec)

    mvp_counts: Dict[int, int] = {
        int(pid): int(cnt)
        for pid, cnt in db.session.query(
            CampaignMatchRecord.mvp_player_id,
            db.func.count(CampaignMatchRecord.id),
        )
        .filter(
            CampaignMatchRecord.campaign_id == campaign_id,
            CampaignMatchRecord.year == year,
            CampaignMatchRecord.stage_key == stage_key,
            CampaignMatchRecord.mvp_player_id.isnot(None),
        )
        .group_by(CampaignMatchRecord.mvp_player_id)
        .all()
        if pid is not None
    }
    svp_counts: Dict[int, int] = {
        int(pid): int(cnt)
        for pid, cnt in db.session.query(
            CampaignMatchRecord.svp_player_id,
            db.func.count(CampaignMatchRecord.id),
        )
        .filter(
            CampaignMatchRecord.campaign_id == campaign_id,
            CampaignMatchRecord.year == year,
            CampaignMatchRecord.stage_key == stage_key,
            CampaignMatchRecord.svp_player_id.isnot(None),
        )
        .group_by(CampaignMatchRecord.svp_player_id)
        .all()
        if pid is not None
    }

    rng = random.Random(campaign_id * 997 + year * 31 + _PLAYER_STAGE_ORDER.get(stage_key, 1) * 13)
    awards = compute_stage_merit_awards(
        stage_key,
        club_results_in,
        match_mvp_counts=mvp_counts,
        match_svp_counts=svp_counts,
        rng=rng,
    )

    players_by_id = {
        p.id: p
        for plist in starters_by_club.values()
        for p in plist
    }
    touched_clubs: set[int] = set()
    highlights: List[Dict[str, Any]] = []

    for aw in awards:
        pid = int(aw["player"]["id"])
        p_obj = players_by_id.get(pid)
        if not p_obj:
            continue
        res_m = apply_merit_or_warning_delta(
            bonus=p_obj.bonus_rating,
            growth_points=p_obj.growth_points or 0,
            warning_points=p_obj.warning_points or 0,
            delta_stars=int(aw.get("delta_stars", 0)),
            delta_warnings=int(aw.get("delta_warnings", 0)),
            direct_bonus_delta=int(aw.get("direct_bonus_delta", 0)),
        )
        p_obj.bonus_rating = res_m["new_bonus"]
        p_obj.growth_points = res_m["new_growth_points"]
        p_obj.warning_points = res_m["new_warning_points"]
        club_obj = clubs_by_id.get(aw.get("club_id"))

        b_delta = res_m["bonus_delta"]
        if b_delta != 0 and p_obj.club_id:
            touched_clubs.add(p_obj.club_id)

        if b_delta > 0:
            _log_player_event(
                campaign_id, p_obj.id, year, "rating_change",
                f"📈 Thăng đẳng cấp +{res_m['old_bonus']} → +{res_m['new_bonus']} ({aw['reason']})",
                f"Thưởng tích lũy còn lại: {res_m['new_growth_points']}⭐ (Giữ lương đến hết mùa).",
                stage_key=stage_key, club=club_obj,
            )
        elif b_delta < 0:
            _log_player_event(
                campaign_id, p_obj.id, year, "rating_change",
                f"📉 Giảm chỉ số +{res_m['old_bonus']} → +{res_m['new_bonus']} ({aw['reason']})",
                f"Cảnh cáo tích lũy còn lại: {res_m['new_warning_points']}⚠️.",
                stage_key=stage_key, club=club_obj,
            )
        elif int(aw.get("delta_stars", 0)) > 0:
            if res_m["at_cap_max"]:
                _log_player_event(
                    campaign_id, p_obj.id, year, "merit_star",
                    f"🌟 Duy trì đẳng cấp tối đa +5 ({aw['reason']})",
                    "Đang ở đỉnh cao GOAT (+5).",
                    stage_key=stage_key, club=club_obj,
                )
            else:
                _log_player_event(
                    campaign_id, p_obj.id, year, "merit_star",
                    f"⭐ Nhận +{aw['delta_stars']} Thưởng Ảo ({aw['reason']})",
                    f"Tiến độ: {res_m['new_growth_points']}/{get_growth_threshold(res_m['new_bonus'])}⭐ để lên +{res_m['new_bonus'] + 1}.",
                    stage_key=stage_key, club=club_obj,
                )
        elif int(aw.get("delta_warnings", 0)) > 0:
            _log_player_event(
                campaign_id, p_obj.id, year, "warning_strike",
                f"⚠️ Nhận +{aw['delta_warnings']} Cảnh Cáo ({aw['reason']})",
                f"Cảnh cáo hiện tại: {res_m['new_warning_points']}/{get_warning_threshold(res_m['new_bonus'])}⚠️.",
                stage_key=stage_key, club=club_obj,
            )

        highlights.append({
            "player_id": p_obj.id,
            "ign": p_obj.ign,
            "club_code": aw.get("club_code"),
            "old_bonus": res_m["old_bonus"],
            "new_bonus": res_m["new_bonus"],
            "bonus_delta": b_delta,
            "growth_points": res_m["new_growth_points"],
            "warning_points": res_m["new_warning_points"],
            "reason": aw["reason"],
        })

    # Sync cs.player_bonus immediately without altering salary mid-season
    if touched_clubs:
        for cid in touched_clubs:
            cs = CampaignClubState.query.filter_by(campaign_id=campaign_id, club_id=cid).first()
            if cs:
                cs.player_bonus = calculate_roster_bonus([p.to_dict() for p in starters_by_club.get(cid, [])])

    if stage_rec:
        stage_rec.player_merits_applied = True
    db.session.flush()
    return highlights


def backfill_player_history_if_needed(campaign_id: int) -> int:
    """Lazily backfill initial stints, debut events, historical placements, and unevaluated stage merits."""
    camp = db.session.get(Campaign, campaign_id)
    if not camp:
        return 0

    players = CampaignPlayer.query.filter_by(campaign_id=campaign_id).all()
    if not players:
        return 0

    stinted_pids = {
        r[0]
        for r in db.session.query(CampaignPlayerTeamStint.player_id)
        .filter_by(campaign_id=campaign_id)
        .distinct()
        .all()
    }
    event_pids = {
        r[0]
        for r in db.session.query(CampaignPlayerEvent.player_id)
        .filter_by(campaign_id=campaign_id)
        .distinct()
        .all()
    }

    clubs_by_id = None
    earliest_year_row = (
        db.session.query(db.func.min(CampaignStagePlacement.year))
        .filter_by(campaign_id=campaign_id)
        .scalar()
    )
    anchor_year = int(earliest_year_row or camp.current_year or 2027)

    seeded = 0
    for p in players:
        need_event = p.id not in event_pids
        need_stint = p.status == "active" and p.club_id is not None and p.id not in stinted_pids
        if not (need_event or need_stint):
            continue
        if clubs_by_id is None:
            clubs_by_id = {c.id: c for c in Club.query.all()}
        club_obj = clubs_by_id.get(p.club_id) if p.club_id else None
        if need_event:
            if p.is_real_life and (p.debut_year or anchor_year) < anchor_year:
                title = f"Bước vào chiến dịch VCT {anchor_year}"
                desc = f"Debut chuyên nghiệp từ năm {p.debut_year} ({p.primary_role}, +{p.bonus_rating})."
            else:
                title = f"Ra mắt VCT mùa {anchor_year}"
                desc = f"Role {p.primary_role} · Bonus +{p.bonus_rating}."
            db.session.add(CampaignPlayerEvent(
                campaign_id=campaign_id,
                player_id=p.id,
                year=anchor_year,
                stage_key="kickoff",
                event_type="debut",
                club_id=club_obj.id if club_obj else None,
                club_code_snapshot=club_obj.short_code if club_obj else None,
                title=title[:150],
                description=desc[:255],
            ))
            seeded += 1
        if need_stint and club_obj:
            db.session.add(CampaignPlayerTeamStint(
                campaign_id=campaign_id,
                player_id=p.id,
                club_id=club_obj.id,
                club_code_snapshot=club_obj.short_code,
                club_name_snapshot=club_obj.name,
                roster_slot=p.roster_slot if p.roster_slot in ("starter", "bench") else "starter",
                salary_at_signing=int(p.salary or 60),
                joined_year=anchor_year,
                joined_stage="kickoff",
                is_current=True,
            ))
            seeded += 1

    stage_pairs = set(
        db.session.query(CampaignStagePlacement.year, CampaignStagePlacement.stage_key)
        .filter_by(campaign_id=campaign_id)
        .distinct()
        .all()
    )
    player_pairs = set(
        db.session.query(CampaignPlayerPlacement.year, CampaignPlayerPlacement.stage_key)
        .filter_by(campaign_id=campaign_id)
        .distinct()
        .all()
    )
    missing_pairs = sorted(stage_pairs - player_pairs, key=lambda x: (x[0], _PLAYER_STAGE_ORDER.get(x[1], 0)))
    synced_stages = 0
    for yr, sk in missing_pairs:
        synced_stages += sync_player_placements_for_stage(campaign_id, yr, sk)

    # Evaluate merit stars / warnings once for any completed stage from legacy pre-update saves
    unevaluated = (
        CampaignStage.query
        .filter(
            CampaignStage.campaign_id == campaign_id,
            CampaignStage.status == "completed",
            CampaignStage.stage_key.in_(_MERIT_STAGE_KEYS),
            db.or_(
                CampaignStage.player_merits_applied.is_(None),
                CampaignStage.player_merits_applied.is_(False),
            ),
        )
        .all()
    )
    unevaluated.sort(key=lambda s: (s.year or 0, _PLAYER_STAGE_ORDER.get(s.stage_key, 0)))
    merit_applied_cnt = 0
    for ust in unevaluated:
        evaluate_stage_player_merits(campaign_id, ust.year, ust.stage_key)
        merit_applied_cnt += 1

    if seeded > 0 or synced_stages > 0 or merit_applied_cnt > 0:
        db.session.commit()
    return seeded + synced_stages + merit_applied_cnt


def get_player_profile_data(campaign_id: int, player_id: int) -> Optional[Dict[str, Any]]:
    """Aggregate complete Liquipedia-style career dossier (teams, titles, prize share, timeline) in O(log N)."""
    p = (
        CampaignPlayer.query
        .options(joinedload(CampaignPlayer.club).joinedload(Club.region))
        .filter_by(campaign_id=campaign_id, id=player_id)
        .first()
    )
    if not p:
        return None

    backfill_player_history_if_needed(campaign_id)
    from services.campaign_service import backfill_stage_match_records_if_needed
    backfill_stage_match_records_if_needed(campaign_id)

    career_mvp_count = CampaignMatchRecord.query.filter_by(
        campaign_id=campaign_id, mvp_player_id=player_id
    ).count()
    career_svp_count = CampaignMatchRecord.query.filter_by(
        campaign_id=campaign_id, svp_player_id=player_id
    ).count()

    stints = (
        CampaignPlayerTeamStint.query
        .options(joinedload(CampaignPlayerTeamStint.club).joinedload(Club.region))
        .filter_by(campaign_id=campaign_id, player_id=player_id)
        .order_by(CampaignPlayerTeamStint.joined_year.desc(), CampaignPlayerTeamStint.id.desc())
        .all()
    )
    placements = (
        CampaignPlayerPlacement.query
        .options(joinedload(CampaignPlayerPlacement.club))
        .filter_by(campaign_id=campaign_id, player_id=player_id)
        .all()
    )
    events = (
        CampaignPlayerEvent.query
        .filter_by(campaign_id=campaign_id, player_id=player_id)
        .order_by(CampaignPlayerEvent.year.desc(), CampaignPlayerEvent.id.desc())
        .all()
    )

    placements.sort(
        key=lambda x: (x.year or 0, _PLAYER_STAGE_ORDER.get(x.stage_key, 0), x.id or 0),
        reverse=True,
    )

    champions_titles = 0
    major_titles = 0
    masters_titles = 0
    gauntlet_titles = 0
    ewc_titles = 0
    regional_titles = 0
    runners_up = 0
    intl_runners_up = 0
    top4_finishes = 0
    intl_appearances = 0
    matches_won = 0
    matches_lost = 0
    approx_winnings = 0
    peak_bonus = clamp_bonus(p.bonus_rating)
    best_placement = None

    achievements_out: List[Dict[str, Any]] = []
    club_trophies_count: Dict[int, int] = {}
    club_tournaments_count: Dict[int, int] = {}

    for pl in placements:
        is_starter = (pl.roster_slot == "starter")
        is_intl = pl.stage_key in _INTL_STAGE_KEYS
        if pl.bonus_snapshot is not None:
            peak_bonus = max(peak_bonus, clamp_bonus(pl.bonus_snapshot))

        if pl.club_id:
            club_tournaments_count[pl.club_id] = club_tournaments_count.get(pl.club_id, 0) + 1
            if pl.rank == 1 and is_starter:
                club_trophies_count[pl.club_id] = club_trophies_count.get(pl.club_id, 0) + 1

        if is_starter:
            if is_intl:
                intl_appearances += 1
            matches_won += int(pl.matches_won or 0)
            matches_lost += int(pl.matches_lost or 0)
            approx_winnings += int(pl.player_prize_share or 0)

            if pl.rank == 1:
                if pl.stage_key == "champion":
                    champions_titles += 1
                elif pl.stage_key == "major":
                    major_titles += 1
                    masters_titles += 1
                elif pl.stage_key == "master":
                    masters_titles += 1
                elif pl.stage_key == "gauntlet":
                    gauntlet_titles += 1
                elif pl.stage_key == "ewc":
                    ewc_titles += 1
                elif pl.stage_key in ("kickoff", "stage1", "stage2"):
                    regional_titles += 1
            elif pl.rank == 2:
                runners_up += 1
                if is_intl:
                    intl_runners_up += 1
            if pl.rank and pl.rank <= 4:
                top4_finishes += 1

            # Best placement priority: International Championship > Regional Rank 1 > lowest rank
            score_tuple = (
                0 if pl.rank == 1 and is_intl else (1 if pl.rank == 1 else 2),
                pl.rank or 999,
                0 if is_intl else 1,
                -(pl.year or 0),
            )
            if best_placement is None or score_tuple < best_placement[0]:
                best_placement = (
                    score_tuple,
                    {
                        "rank": pl.rank,
                        "rank_display": pl.rank_display,
                        "tournament_name": pl.tournament_name,
                        "year": pl.year,
                        "club_code": pl.club_code_snapshot,
                    },
                )

        medal = "gold" if pl.rank == 1 else ("silver" if pl.rank == 2 else ("bronze" if pl.rank in (3, 4) else "none"))
        achievements_out.append({
            "id": pl.id,
            "year": pl.year,
            "stage_key": pl.stage_key,
            "tournament_name": pl.tournament_name,
            "region_slug": pl.region_slug,
            "is_international": is_intl,
            "club_id": pl.club_id,
            "club_code": pl.club_code_snapshot,
            "club_name": pl.club_name_snapshot,
            "club_logo_url": pl.club.logo_url if pl.club else None,
            "roster_slot": pl.roster_slot,
            "rank": pl.rank,
            "rank_display": pl.rank_display,
            "medal": medal,
            "matches_won": pl.matches_won or 0,
            "matches_lost": pl.matches_lost or 0,
            "team_prize_money": pl.team_prize_money or 0,
            "team_prize_display": format_usd(pl.team_prize_money or 0),
            "player_prize_share": pl.player_prize_share or 0,
            "prize_share_display": format_usd(pl.player_prize_share or 0),
        })

    total_titles = champions_titles + masters_titles + gauntlet_titles + ewc_titles + regional_titles
    total_matches = matches_won + matches_lost
    win_rate = round((matches_won / total_matches) * 100.0, 1) if total_matches > 0 else 0.0

    # Compute exact trophies per stint window based on (joined_year .. left_year) + club_id
    team_history_out: List[Dict[str, Any]] = []
    seen_clubs_order: List[str] = []
    for st in stints:
        if st.club_code_snapshot not in seen_clubs_order:
            seen_clubs_order.append(st.club_code_snapshot)
        yr_end = st.left_year if not st.is_current and st.left_year else 9999
        stint_titles = sum(
            1
            for pl in placements
            if pl.club_id == st.club_id
            and pl.roster_slot == "starter"
            and pl.rank == 1
            and st.joined_year <= (pl.year or 0) <= yr_end
        )
        stint_events_cnt = sum(
            1
            for pl in placements
            if pl.club_id == st.club_id
            and st.joined_year <= (pl.year or 0) <= yr_end
        )
        duration = (
            f"{st.joined_year} - Hiện tại"
            if st.is_current
            else (f"{st.joined_year}" if st.joined_year == st.left_year else f"{st.joined_year} - {st.left_year}")
        )
        team_history_out.append({
            "id": st.id,
            "club_id": st.club_id,
            "club_code": st.club_code_snapshot,
            "club_name": st.club_name_snapshot,
            "club_logo_url": st.club.logo_url if st.club else None,
            "region_name": st.club.region.name if st.club and st.club.region else "",
            "roster_slot": st.roster_slot,
            "salary_at_signing": st.salary_at_signing,
            "contract_years": int(st.contract_years or 1),
            "contract_end_year": st.contract_end_year,
            "contract_type": st.contract_type or "standard",
            "contract_type_label": get_contract_type_meta(st.contract_type or "standard")["label"],
            "buyout_fee": int(st.buyout_fee or 0),
            "joined_year": st.joined_year,
            "left_year": st.left_year,
            "is_current": bool(st.is_current),
            "duration_label": duration,
            "leave_reason": st.leave_reason or "",
            "titles_count": stint_titles,
            "tournaments_count": stint_events_cnt,
        })

    timeline_out = [
        {
            "id": ev.id,
            "year": ev.year,
            "stage_key": ev.stage_key,
            "event_type": ev.event_type,
            "club_id": ev.club_id,
            "club_code": ev.club_code_snapshot,
            "title": ev.title,
            "description": ev.description or "",
        }
        for ev in events
    ]

    camp_obj = db.session.get(Campaign, campaign_id)
    cur_yr = camp_obj.current_year if camp_obj else 2027
    merged_acc = build_campaign_accolades_map(campaign_id, [p]).get(p.id)
    p_dict = p.to_dict(current_year=cur_yr, accolades=merged_acc)
    p_dict["peak_bonus"] = peak_bonus

    # Build deep data-driven Player Scouting Dossier + concise Auto Bio
    intl_titles = champions_titles + masters_titles + gauntlet_titles + ewc_titles
    career_summary_dict = {
        "total_titles": total_titles,
        "intl_titles": intl_titles,
        "champions_titles": champions_titles,
        "major_titles": major_titles,
        "masters_titles": masters_titles,
        "gauntlet_titles": gauntlet_titles,
        "ewc_titles": ewc_titles,
        "regional_titles": regional_titles,
        "runners_up": runners_up,
        "top4_finishes": top4_finishes,
        "total_tournaments": len(achievements_out),
        "international_appearances": intl_appearances,
        "matches_won": matches_won,
        "matches_lost": matches_lost,
        "total_matches": total_matches,
        "win_rate": win_rate,
        "approx_winnings": approx_winnings,
        "approx_winnings_display": format_usd(approx_winnings),
        "teams_count": len(seen_clubs_order),
        "teams_short_list": seen_clubs_order,
        "best_placement": best_placement[1] if best_placement else None,
        "peak_bonus": peak_bonus,
        "match_mvp_count": career_mvp_count,
        "match_svp_count": career_svp_count,
    }

    club_ctx = None
    if p.status == "active" and p.club_id:
        teammates = (
            CampaignPlayer.query
            .filter_by(campaign_id=campaign_id, club_id=p.club_id, status="active")
            .all()
        )
        payroll_sum = sum(int(tm.salary or 0) for tm in teammates)
        starters_tm = [tm for tm in teammates if tm.roster_slot == "starter"]
        max_b_tm = max((int(tm.bonus_rating or 0) for tm in starters_tm), default=0)
        is_star = (p.roster_slot == "starter" and int(p.bonus_rating or 0) >= max_b_tm and max_b_tm >= 2)
        c_state_p = CampaignClubState.query.filter_by(campaign_id=campaign_id, club_id=p.club_id).first()
        g_rank_p = 0
        if c_state_p:
            elo_val = c_state_p.power_score if c_state_p.power_score is not None else c_state_p.team_elo
            if elo_val is not None:
                better_cnt = CampaignClubState.query.filter(
                    CampaignClubState.campaign_id == campaign_id,
                    CampaignClubState.power_score > elo_val,
                ).count()
                g_rank_p = better_cnt + 1
        club_ctx = {
            "club_name": p.club.name if p.club else "",
            "club_code": p.club.short_code if p.club else "",
            "payroll": payroll_sum,
            "is_star_player": is_star,
            "global_rank": g_rank_p,
        }

    from engine.scouting import build_player_scouting_dossier
    dossier = build_player_scouting_dossier(
        p_dict=p_dict,
        career_summary=career_summary_dict,
        placements=placements,
        team_history=team_history_out,
        timeline=timeline_out,
        current_year=cur_yr,
        club_context=club_ctx,
    )

    return {
        "campaign_id": campaign_id,
        "player": p_dict,
        "auto_bio": dossier["auto_bio"],
        "evaluation": dossier["evaluation"],
        "career_summary": career_summary_dict,
        "team_history": team_history_out,
        "achievements": achievements_out,
        "timeline": timeline_out,
    }


def _apply_rostermania_moves(
    campaign_id: int,
    moves: List[Dict[str, Any]],
    eff_year: int,
    window: str,
    players_by_id: Dict[int, CampaignPlayer],
    rookies_by_temp_key: Dict[str, CampaignPlayer],
    clubs_by_id: Dict[int, Club],
    cs_by_club: Dict[int, CampaignClubState],
    existing_igns: set[str],
    rng: random.Random,
) -> int:
    """Thực thi an toàn danh sách giao dịch Rostermania đã được duyệt (hoặc tự động sinh),
    tôn trọng veto từng dòng và ghi đủ Stint + Career Event + Transfer Log.
    """
    starters_map: Dict[int, List[CampaignPlayer]] = {cid: [] for cid in clubs_by_id}
    bench_map: Dict[int, List[CampaignPlayer]] = {cid: [] for cid in clubs_by_id}
    for pl in players_by_id.values():
        if pl.status == "active" and pl.club_id in clubs_by_id:
            if pl.roster_slot == "bench":
                bench_map[pl.club_id].append(pl)
            else:
                starters_map[pl.club_id].append(pl)

    def _cap_for(cid: int) -> int:
        cs = cs_by_club.get(cid)
        c = clubs_by_id.get(cid)
        reg = c.region.slug if c and c.region else "pacific"
        return (cs.salary_cap if cs and cs.salary_cap else get_club_salary_cap(c.short_code if c else "PRX", bool(cs.is_partner if cs else False), reg))

    def _payroll(cid: int) -> int:
        return sum(int(x.salary or 60) for x in starters_map.get(cid, [])) + sum(int(x.salary or 30) for x in bench_map.get(cid, []))

    def _can_fit(cid: int, p_obj: CampaignPlayer, target_slot: str) -> tuple[bool, int]:
        is_flx = bool(p_obj.is_flex or p_obj.primary_role == "Flex")
        sal = calculate_player_salary(p_obj.bonus_rating, is_flex=is_flx, roster_slot=target_slot)
        c = clubs_by_id.get(cid)
        reg = c.region.slug if c and c.region else "pacific"
        cap = _cap_for(cid)
        if _payroll(cid) + sal > cap:
            return False, sal
        if target_slot == "starter":
            if len(starters_map.get(cid, [])) >= MAX_STARTERS:
                return False, sal
            cur_imp = sum(1 for sp in starters_map.get(cid, []) if is_cross_region_import(sp.nationality, reg))
            if is_cross_region_import(p_obj.nationality, reg) and cur_imp >= MAX_FOREIGN_STARTERS:
                return False, sal
        else:
            if len(bench_map.get(cid, [])) >= MAX_BENCH:
                return False, sal
        return True, sal

    def _resolve_p(mv: Dict[str, Any]) -> Optional[CampaignPlayer]:
        pid = mv.get("player_id")
        if pid is not None and int(pid) in players_by_id:
            return players_by_id[int(pid)]
        tk = mv.get("rookie_temp_key")
        if tk and str(tk) in rookies_by_temp_key:
            return rookies_by_temp_key[str(tk)]
        return None

    def _write_log(
        club_obj: Club,
        mv: Dict[str, Any],
        action_type: str,
        p_obj: Optional[CampaignPlayer],
        from_c: Optional[Club],
        to_c: Optional[Club],
        headline: str,
        reason: str,
    ):
        db.session.add(CampaignTransferLog(
            campaign_id=campaign_id,
            year=eff_year,
            window=window,
            club_id=club_obj.id,
            club_code=club_obj.short_code,
            club_name=club_obj.name,
            region_slug=club_obj.region.slug if club_obj.region else mv.get("region_slug", "pacific"),
            posture=mv.get("posture", "retool"),
            action_type=action_type,
            player_id=p_obj.id if p_obj else None,
            player_ign=p_obj.ign if p_obj else mv.get("player_ign"),
            player_bonus=clamp_bonus(p_obj.bonus_rating) if p_obj else int(mv.get("player_bonus", 0) or 0),
            from_club_id=from_c.id if from_c else None,
            from_club_code=from_c.short_code if from_c else mv.get("from_club_code"),
            to_club_id=to_c.id if to_c else None,
            to_club_code=to_c.short_code if to_c else mv.get("to_club_code"),
            headline=headline[:180],
            reason=(reason or "")[:255] or None,
            salary_k=int(mv.get("salary") or 0),
            contract_years=int(mv.get("contract_years") or 0),
            buyout_fee_k=int(mv.get("buyout_fee") or 0),
            is_featured=bool(mv.get("is_featured", False) or action_type in ("club_transfer", "stay_brotherhood", "stay_superteam")),
        ))

    stage_label = "preseason" if window == "preseason" else "midseason"
    approved_moves = [m for m in (moves or []) if m.get("approved", True)]
    logged = 0

    # Phase A: Brotherhood / Superteam retentions
    for mv in approved_moves:
        act = mv.get("action_type")
        if act not in ("stay_brotherhood", "stay_superteam"):
            continue
        club_obj = clubs_by_id.get(int(mv.get("club_id") or 0))
        if club_obj:
            _write_log(club_obj, mv, act, None, None, None, mv.get("headline", ""), mv.get("reason", ""))
            logged += 1

    # Phase B: Benchings & LFT Releases
    for mv in approved_moves:
        act = mv.get("action_type")
        if act not in ("benched", "released"):
            continue
        club_obj = clubs_by_id.get(int(mv.get("club_id") or 0))
        p_obj = _resolve_p(mv)
        if not club_obj or not p_obj or p_obj.status != "active" or p_obj.club_id != club_obj.id:
            continue

        if p_obj in starters_map[club_obj.id]:
            starters_map[club_obj.id].remove(p_obj)
        elif p_obj in bench_map[club_obj.id]:
            bench_map[club_obj.id].remove(p_obj)

        if act == "benched":
            ok, b_sal = _can_fit(club_obj.id, p_obj, "bench")
            if ok:
                p_obj.roster_slot = "bench"
                p_obj.salary = b_sal
                bench_map[club_obj.id].append(p_obj)
                _open_player_stint(
                    campaign_id, p_obj.id, club_obj, "bench", b_sal, eff_year,
                    joined_stage=stage_label, leave_reason_prev="Chuyển xuống ghế Dự bị",
                )
                _log_player_event(
                    campaign_id, p_obj.id, eff_year, "slot_change",
                    f"Bị đẩy xuống Dự bị tại {club_obj.short_code}",
                    mv.get("reason") or f"Chuyển vai trò dự bị (${b_sal}K/mùa).",
                    stage_key=stage_label, club=club_obj,
                )
                _write_log(club_obj, mv, "benched", p_obj, club_obj, None, mv.get("headline", ""), mv.get("reason", ""))
                logged += 1
                continue

        # Release (or fallback release when bench is full/over cap)
        p_obj.club_id = None
        p_obj.status = "free_agent"
        p_obj.roster_slot = "free_agent"
        p_obj.contract_years = 0
        p_obj.contract_start_year = None
        p_obj.contract_end_year = None
        p_obj.contract_type = "free_agent"
        p_obj.buyout_fee = 0
        p_obj.signing_bonus = 0
        p_obj.salary = calculate_player_salary(p_obj.bonus_rating, bool(p_obj.is_flex or p_obj.primary_role == "Flex"), "free_agent")
        _close_current_player_stint(p_obj.id, eff_year, stage_label, mv.get("reason") or f"Rời {club_obj.short_code}")
        _log_player_event(
            campaign_id, p_obj.id, eff_year, "released",
            f"Rời {club_obj.short_code} ra thị trường Tự do",
            mv.get("reason") or f"Chia tay {club_obj.name}.",
            stage_key=stage_label, club=club_obj,
        )
        _write_log(club_obj, mv, "released", p_obj, club_obj, None, mv.get("headline", ""), mv.get("reason", ""))
        logged += 1

    # Phase C: Club Transfers, Bench Promotions, FA Signings, Academy Callups
    for mv in approved_moves:
        act = mv.get("action_type")
        if act not in ("club_transfer", "promoted", "signed_fa", "academy_callup"):
            continue
        to_cid = int(mv.get("to_club_id") or mv.get("club_id") or 0)
        to_club = clubs_by_id.get(to_cid)
        if not to_club:
            continue

        if act == "academy_callup":
            if len(starters_map[to_cid]) >= MAX_STARTERS:
                continue
            ign = str(mv.get("player_ign") or "").strip()
            if not ign or ign.lower() in existing_igns:
                c_info = get_club_country_info(to_club.short_code, to_club.region.slug if to_club.region else "pacific")
                rk = generate_rookie_player_dict(
                    country_code=c_info["country_code"],
                    region_slug=to_club.region.slug if to_club.region else "pacific",
                    debut_year=eff_year,
                    role="Flex",
                    existing_igns=existing_igns,
                    bonus_rating=0,
                    rng=rng,
                )
                ign = rk["ign"]
                nat = rk["nationality"]
                prole = rk["primary_role"]
                srole = rk["secondary_role"]
                is_flx = rk["is_flex"]
                is_igl_val = bool(rk.get("is_igl", False))
                age_val = rk["age"]
            else:
                existing_igns.add(ign.lower())
                nat = mv.get("player_nat") or get_club_country_info(to_club.short_code, to_club.region.slug if to_club.region else "pacific")["country_code"]
                raw_role = str(mv.get("player_role") or "Duelist").replace("✨ ", "")
                prole = raw_role if raw_role in ALL_ROLES else "Duelist"
                srole = None
                is_flx = (prole == "Flex")
                is_igl_val = bool(mv.get("player_is_igl", False))
                age_val = int(mv.get("player_age") or 18)

            acad_yrs = max(1, min(3, int(mv.get("contract_years") or 0))) if mv.get("contract_years") else choose_contract_years(0, age_val, is_partner=bool(cs_by_club.get(to_cid).is_partner if cs_by_club.get(to_cid) else False), is_rookie=True, rng=rng)
            acad_sal = max(40, min(70, int(mv.get("salary") or 60)))
            acad_buyout = calculate_buyout_fee(acad_sal, acad_yrs, 0, "starter", bool(cs_by_club.get(to_cid).is_partner if cs_by_club.get(to_cid) else False))
            acad = CampaignPlayer(
                campaign_id=campaign_id,
                club_id=to_cid,
                ign=ign,
                real_name=ign,
                age=age_val,
                nationality=nat,
                region_slug=to_club.region.slug if to_club.region else "pacific",
                primary_role=prole,
                secondary_role=srole,
                is_flex=is_flx,
                is_igl=is_igl_val,
                bonus_rating=0,
                salary=acad_sal,
                contract_years=acad_yrs,
                contract_start_year=eff_year,
                contract_end_year=eff_year + acad_yrs - 1,
                contract_type="rookie",
                buyout_fee=acad_buyout,
                signing_bonus=0,
                salary_factor=roll_player_salary_factor(0, age_val, is_real_life=False, is_igl=is_igl_val, rng=rng),
                roster_slot="starter",
                status="active",
                debut_year=eff_year,
                seasons_played=0,
                is_real_life=False,
                career_note=f"Đôn lên từ đội trẻ {to_club.short_code}",
            )
            db.session.add(acad)
            db.session.flush()
            players_by_id[acad.id] = acad
            starters_map[to_cid].append(acad)
            _log_player_event(
                campaign_id, acad.id, eff_year, "debut",
                f"Đôn từ học viện trẻ {to_club.short_code}",
                f"HĐ Tân binh {acad_yrs} năm · ${acad_sal}K/năm ({acad.primary_role}).",
                stage_key=stage_label, club=to_club,
            )
            _open_player_stint(
                campaign_id, acad.id, to_club, "starter", acad_sal, eff_year,
                joined_stage=stage_label, contract_years=acad_yrs,
                contract_end_year=acad.contract_end_year, contract_type="rookie", buyout_fee=acad_buyout,
            )
            _write_log(to_club, mv, "academy_callup", acad, None, to_club, mv.get("headline", ""), mv.get("reason", ""))
            logged += 1
            continue

        p_obj = _resolve_p(mv)
        if not p_obj or p_obj.status == "retired":
            continue
        target_slot = "bench" if mv.get("target_slot") == "bench" else "starter"

        if act == "promoted":
            if p_obj.club_id != to_cid or p_obj not in bench_map[to_cid]:
                continue
            bench_map[to_cid].remove(p_obj)
            ok, sal = _can_fit(to_cid, p_obj, "starter")
            if not ok:
                bench_map[to_cid].append(p_obj)
                continue
            p_obj.roster_slot = "starter"
            p_obj.salary = sal
            starters_map[to_cid].append(p_obj)
            _open_player_stint(
                campaign_id, p_obj.id, to_club, "starter", sal, eff_year,
                joined_stage=stage_label, leave_reason_prev="Đôn lên Đội hình chính",
            )
            _log_player_event(
                campaign_id, p_obj.id, eff_year, "slot_change",
                f"Đôn lên Đội hình chính {to_club.short_code}",
                mv.get("reason") or f"Thăng hạng Starter (${sal}K/mùa).",
                stage_key=stage_label, club=to_club,
            )
            _write_log(to_club, mv, "promoted", p_obj, to_club, to_club, mv.get("headline", ""), mv.get("reason", ""))
            logged += 1
            continue

        # club_transfer or signed_fa
        if act == "signed_fa" and p_obj.status != "free_agent":
            continue
        if act == "club_transfer" and p_obj.club_id == to_cid:
            continue

        ok, sal_fallback = _can_fit(to_cid, p_obj, target_slot)
        mv_sal = int(mv.get("salary") or sal_fallback)
        cap_to = _cap_for(to_cid)
        c_to = clubs_by_id.get(to_cid)
        reg_to = c_to.region.slug if (c_to and c_to.region) else "pacific"
        if _payroll(to_cid) + mv_sal <= cap_to:
            sal = mv_sal
        elif ok:
            sal = sal_fallback
        else:
            continue
        if target_slot == "starter":
            if len(starters_map.get(to_cid, [])) >= MAX_STARTERS:
                continue
            cur_imp = sum(1 for sp in starters_map.get(to_cid, []) if is_cross_region_import(sp.nationality, reg_to))
            if is_cross_region_import(p_obj.nationality, reg_to) and cur_imp >= MAX_FOREIGN_STARTERS:
                continue
        else:
            if len(bench_map.get(to_cid, [])) >= MAX_BENCH:
                continue

        from_club = clubs_by_id.get(p_obj.club_id) if p_obj.club_id else None
        if from_club:
            if p_obj in starters_map.get(from_club.id, []):
                starters_map[from_club.id].remove(p_obj)
            elif p_obj in bench_map.get(from_club.id, []):
                bench_map[from_club.id].remove(p_obj)

        # Contract terms & buyout transfer between Club treasuries!
        mv_yrs = max(1, min(3, int(mv.get("contract_years") or 0))) if mv.get("contract_years") else choose_contract_years(
            p_obj.bonus_rating, int(p_obj.age or 21), is_partner=bool(cs_by_club.get(to_cid).is_partner if cs_by_club.get(to_cid) else False), is_igl=bool(p_obj.is_igl), rng=rng
        )
        buyout_paid = int(mv.get("buyout_fee") or 0) if (act == "club_transfer" and from_club) else 0
        if buyout_paid > 0 and from_club:
            buyer_cs = cs_by_club.get(to_cid)
            seller_cs = cs_by_club.get(from_club.id)
            if buyer_cs:
                buyer_cs.cash_reserve = int(buyer_cs.cash_reserve if buyer_cs.cash_reserve is not None else 900) - buyout_paid
            if seller_cs:
                seller_cs.cash_reserve = int(seller_cs.cash_reserve if seller_cs.cash_reserve is not None else 900) + buyout_paid

        new_buyout_clause = calculate_buyout_fee(
            sal, mv_yrs, p_obj.bonus_rating, target_slot,
            is_partner=bool(cs_by_club.get(to_cid).is_partner if cs_by_club.get(to_cid) else False),
        )

        p_obj.club_id = to_cid
        p_obj.status = "active"
        p_obj.roster_slot = target_slot
        p_obj.salary = sal
        p_obj.contract_years = mv_yrs
        p_obj.contract_start_year = eff_year
        p_obj.contract_end_year = eff_year + mv_yrs - 1
        p_obj.contract_type = mv.get("contract_type") or ("import_deal" if is_cross_region_import(p_obj.nationality, reg_to) else "standard")
        p_obj.buyout_fee = new_buyout_clause
        p_obj.signing_bonus = int(mv.get("signing_bonus") or 0)
        if target_slot == "bench":
            bench_map[to_cid].append(p_obj)
        else:
            starters_map[to_cid].append(p_obj)

        prev_reason = f"Chuyển nhượng sang {to_club.short_code}" if from_club else f"Ký hợp đồng với {to_club.short_code}"
        if buyout_paid > 0:
            prev_reason += f" (Buyout {format_usd_k_short(buyout_paid)})"
        _open_player_stint(
            campaign_id, p_obj.id, to_club, target_slot, sal, eff_year,
            joined_stage=stage_label, leave_reason_prev=prev_reason,
            contract_years=mv_yrs, contract_end_year=p_obj.contract_end_year,
            contract_type=p_obj.contract_type, buyout_fee=new_buyout_clause,
        )
        slot_lbl = "Đội hình chính" if target_slot == "starter" else "Dự bị"
        ev_title = (
            f"Chuyển nhượng từ {from_club.short_code} sang {to_club.short_code}"
            if from_club else f"Gia nhập {to_club.short_code} ({slot_lbl})"
        )
        _log_player_event(
            campaign_id, p_obj.id, eff_year, "signed", ev_title,
            mv.get("reason") or f"HĐ {mv_yrs} năm · ${sal}K/năm (Tổng {format_usd_k_short(sal * mv_yrs)}).",
            stage_key=stage_label, club=to_club,
        )
        _write_log(to_club, mv, act, p_obj, from_club, to_club, mv.get("headline", ""), mv.get("reason", ""))
        logged += 1

    # Sync bonus ratings for modified clubs
    for cid, cs in cs_by_club.items():
        cs.player_bonus = calculate_roster_bonus([{"bonus_rating": x.bonus_rating} for x in starters_map.get(cid, [])])

    if logged > 0:
        db.session.flush()
    return logged


def run_midseason_mini_shuffle(campaign_id: int, year: int) -> int:
    """Cửa sổ chuyển nhượng nhỏ giữa mùa (Pre-Stage 2 sau Masters/EWC):
    Tối đa 1 nước đi khẩn cấp (~25% xác suất) cho các CLB xếp cuối Stage 1 (rank >= 8).
    """
    existing = CampaignTransferLog.query.filter_by(
        campaign_id=campaign_id, year=year, window="midseason"
    ).first()
    if existing:
        return 0

    s1_placements = CampaignStagePlacement.query.filter_by(
        campaign_id=campaign_id, year=year, stage_key="stage1"
    ).all()
    bottom_cids = {pl.club_id for pl in s1_placements if pl.club_id and (pl.rank or 99) >= 8}
    if not bottom_cids:
        return 0

    rng = random.Random(campaign_id * 313 + year * 7)
    fa_pool = CampaignPlayer.query.filter_by(campaign_id=campaign_id, status="free_agent").all()
    club_states = (
        CampaignClubState.query
        .options(joinedload(CampaignClubState.club).joinedload(Club.region))
        .filter(
            CampaignClubState.campaign_id == campaign_id,
            CampaignClubState.club_id.in_(bottom_cids),
        )
        .all()
    )
    players_by_club: Dict[int, List[CampaignPlayer]] = {}
    for cp in CampaignPlayer.query.filter(
        CampaignPlayer.campaign_id == campaign_id,
        CampaignPlayer.status == "active",
        CampaignPlayer.club_id.in_(bottom_cids),
    ).all():
        players_by_club.setdefault(cp.club_id, []).append(cp)

    changes = 0
    for cs in club_states:
        club = cs.club
        if not club or rng.random() > 0.25:
            continue

        roster = players_by_club.get(club.id, [])
        starters = [p for p in roster if p.roster_slot == "starter"]
        bench = [p for p in roster if p.roster_slot == "bench"]
        if len(starters) != MAX_STARTERS:
            continue

        reg_slug = club.region.slug if club.region else "pacific"
        c_info = get_club_country_info(club.short_code, reg_slug)
        c_code = c_info["country_code"]
        cap = cs.salary_cap or get_club_salary_cap(club.short_code, bool(cs.is_partner), reg_slug)

        weakest = min(starters, key=lambda x: (clamp_bonus(x.bonus_rating), -int(x.age or 20)))
        if clamp_bonus(weakest.bonus_rating) > 1:
            continue

        remaining_starters = [p for p in starters if p.id != weakest.id]
        _, _, missing_roles = check_4_roles_covered([p.to_dict() for p in remaining_starters])

        # Try swapping with a bench upgrade first
        bench_cand = next(
            (
                b for b in sorted(bench, key=lambda x: clamp_bonus(x.bonus_rating), reverse=True)
                if clamp_bonus(b.bonus_rating) >= clamp_bonus(weakest.bonus_rating)
                and check_4_roles_covered([p.to_dict() for p in remaining_starters] + [b.to_dict()])[0]
            ),
            None,
        )
        if bench_cand:
            w_bench_sal = calculate_player_salary(weakest.bonus_rating, bool(weakest.is_flex or weakest.primary_role == "Flex"), "bench")
            b_start_sal = calculate_player_salary(bench_cand.bonus_rating, bool(bench_cand.is_flex or bench_cand.primary_role == "Flex"), "starter")
            cur_pay = sum(p.salary for p in starters) + sum(p.salary for p in bench)
            if cur_pay - weakest.salary - bench_cand.salary + w_bench_sal + b_start_sal <= cap:
                weakest.roster_slot = "bench"
                weakest.salary = w_bench_sal
                bench_cand.roster_slot = "starter"
                bench_cand.salary = b_start_sal
                _open_player_stint(campaign_id, weakest.id, club, "bench", w_bench_sal, year, joined_stage="stage2", leave_reason_prev="Xoay tua giữa mùa Stage 2")
                _open_player_stint(campaign_id, bench_cand.id, club, "starter", b_start_sal, year, joined_stage="stage2", leave_reason_prev="Thế chỗ Starter giữa mùa")
                _log_player_event(campaign_id, weakest.id, year, "slot_change", f"Xuống Dự bị giữa mùa tại {club.short_code}", "Điều chỉnh chiến thuật trước Stage 2.", stage_key="stage2", club=club)
                _log_player_event(campaign_id, bench_cand.id, year, "slot_change", f"Lên Đội hình chính {club.short_code} giữa mùa", "Được tin tưởng ra sân tại Stage 2.", stage_key="stage2", club=club)
                db.session.add(CampaignTransferLog(
                    campaign_id=campaign_id, year=year, window="midseason",
                    club_id=club.id, club_code=club.short_code, club_name=club.name, region_slug=reg_slug,
                    posture="midseason_fix", action_type="promoted",
                    player_id=bench_cand.id, player_ign=bench_cand.ign, player_bonus=bench_cand.bonus_rating,
                    from_club_id=club.id, from_club_code=club.short_code, to_club_id=club.id, to_club_code=club.short_code,
                    headline=f"⚡ {club.short_code} đẩy {weakest.ign} dự bị & đôn {bench_cand.ign} trước Stage 2",
                    reason="Điều chỉnh nhân sự khẩn cấp sau kết quả bết bát ở Stage 1.",
                    is_featured=True,
                ))
                cs.player_bonus = calculate_roster_bonus([{"bonus_rating": p.bonus_rating} for p in (remaining_starters + [bench_cand])])
                changes += 1
                continue

        # Try benching/releasing weakest and signing a matching Free Agent
        w_bench_sal = calculate_player_salary(weakest.bonus_rating, bool(weakest.is_flex or weakest.primary_role == "Flex"), "bench")
        keep_on_bench = len(bench) < MAX_BENCH
        base_pay = sum(p.salary for p in remaining_starters) + sum(p.salary for p in bench) + (w_bench_sal if keep_on_bench else 0)
        budget = cap - base_pay
        if budget < 60:
            continue
        foreign_cnt = sum(1 for sp in remaining_starters if is_cross_region_import(sp.nationality, reg_slug))
        fa_dicts = [
            {
                "id": f.id, "ign": f.ign, "nationality": f.nationality, "region_slug": f.region_slug,
                "primary_role": f.primary_role, "secondary_role": f.secondary_role,
                "is_flex": bool(f.is_flex or f.primary_role == "Flex"),
                "bonus_rating": f.bonus_rating,
                "salary": calculate_player_salary(f.bonus_rating, bool(f.is_flex or f.primary_role == "Flex"), "starter"),
            }
            for f in fa_pool
        ]
        chosen_d = pick_ai_replacement_player(
            free_agents=fa_dicts,
            needed_roles=missing_roles or [weakest.primary_role],
            club_short_code=club.short_code,
            club_country_code=c_code,
            club_region_slug=reg_slug,
            current_foreign_count=foreign_cnt,
            remaining_budget=budget,
            rng=rng,
        )
        chosen_obj = next((f for f in fa_pool if f.id == chosen_d["id"]), None) if chosen_d else None
        if not chosen_obj:
            continue
        # Ensure new starter + remaining preserves 4 Core Roles
        if not check_4_roles_covered([p.to_dict() for p in remaining_starters] + [chosen_obj.to_dict()])[0]:
            continue

        fa_pool.remove(chosen_obj)
        if keep_on_bench:
            weakest.roster_slot = "bench"
            weakest.salary = w_bench_sal
            _open_player_stint(campaign_id, weakest.id, club, "bench", w_bench_sal, year, joined_stage="stage2", leave_reason_prev="Nhường suất giữa mùa")
            _log_player_event(campaign_id, weakest.id, year, "slot_change", f"Bị Bench giữa mùa tại {club.short_code}", "Thử nghiệm đội hình mới cho Stage 2.", stage_key="stage2", club=club)
        else:
            weakest.club_id = None
            weakest.status = "free_agent"
            weakest.roster_slot = "free_agent"
            weakest.salary = calculate_player_salary(weakest.bonus_rating, bool(weakest.is_flex or weakest.primary_role == "Flex"), "free_agent")
            fa_pool.append(weakest)
            _close_current_player_stint(weakest.id, year, "stage2", f"Chia tay {club.short_code} giữa mùa")
            _log_player_event(campaign_id, weakest.id, year, "released", f"Rời {club.short_code} giữa mùa", "Tìm bến đỗ mới trước Stage 2.", stage_key="stage2", club=club)

        new_sal = calculate_player_salary(chosen_obj.bonus_rating, bool(chosen_obj.is_flex or chosen_obj.primary_role == "Flex"), "starter")
        chosen_obj.club_id = club.id
        chosen_obj.status = "active"
        chosen_obj.roster_slot = "starter"
        chosen_obj.salary = new_sal
        _open_player_stint(campaign_id, chosen_obj.id, club, "starter", new_sal, year, joined_stage="stage2", leave_reason_prev=f"Gia nhập {club.short_code} giữa mùa")
        _log_player_event(campaign_id, chosen_obj.id, year, "signed", f"Cứu viện {club.short_code} trước Stage 2", f"Ký hợp đồng khẩn cấp (${new_sal}K/mùa).", stage_key="stage2", club=club)
        db.session.add(CampaignTransferLog(
            campaign_id=campaign_id, year=year, window="midseason",
            club_id=club.id, club_code=club.short_code, club_name=club.name, region_slug=reg_slug,
            posture="midseason_fix", action_type="signed_fa",
            player_id=chosen_obj.id, player_ign=chosen_obj.ign, player_bonus=chosen_obj.bonus_rating,
            to_club_id=club.id, to_club_code=club.short_code,
            headline=f"⚡ {club.short_code} ký giữa mùa {chosen_obj.ign} (+{chosen_obj.bonus_rating}) thay {weakest.ign}",
            reason="Cải thiện đội hình khẩn cấp sau thất bại ở Stage 1.",
            is_featured=True,
        ))
        cs.player_bonus = calculate_roster_bonus([{"bonus_rating": p.bonus_rating} for p in (remaining_starters + [chosen_obj])])
        ensure_club_has_igl(campaign_id, club.id, eff_year=year, stage_key="stage2", log_event=True)
        changes += 1

    if changes > 0:
        db.session.flush()
    return changes


def get_campaign_transfer_logs(
    campaign_id: int,
    year: Optional[int] = None,
    window: str = "all",
    region_slug: str = "all",
    action_type: str = "all",
    limit: int = 200,
) -> Dict[str, Any]:
    """Truy vấn Bảng Tin Chuyển Nhượng Rostermania (O(log N) theo chỉ mục năm)."""
    years_rows = (
        db.session.query(CampaignTransferLog.year)
        .filter_by(campaign_id=campaign_id)
        .distinct()
        .order_by(CampaignTransferLog.year.desc())
        .all()
    )
    available_years = [int(r[0]) for r in years_rows]

    q = CampaignTransferLog.query.filter_by(campaign_id=campaign_id)
    if year:
        q = q.filter(CampaignTransferLog.year == int(year))
    if window and window != "all":
        q = q.filter(CampaignTransferLog.window == window)
    if region_slug and region_slug != "all":
        q = q.filter(CampaignTransferLog.region_slug == region_slug)
    if action_type and action_type != "all":
        if action_type == "loyalty":
            q = q.filter(CampaignTransferLog.action_type.in_(("stay_brotherhood", "stay_superteam")))
        elif action_type == "bench_slot":
            q = q.filter(CampaignTransferLog.action_type.in_(("benched", "promoted")))
        else:
            q = q.filter(CampaignTransferLog.action_type == action_type)

    rows = q.order_by(
        CampaignTransferLog.year.desc(),
        CampaignTransferLog.is_featured.desc(),
        CampaignTransferLog.id.desc(),
    ).limit(max(1, min(int(limit), 500))).all()

    logs = [
        {
            "id": r.id,
            "year": r.year,
            "window": r.window,
            "club_id": r.club_id,
            "club_code": r.club_code,
            "club_name": r.club_name,
            "region_slug": r.region_slug,
            "posture": r.posture,
            "posture_label": POSTURE_LABELS.get(r.posture, r.posture),
            "action_type": r.action_type,
            "player_id": r.player_id,
            "player_ign": r.player_ign,
            "player_bonus": r.player_bonus or 0,
            "from_club_id": r.from_club_id,
            "from_club_code": r.from_club_code,
            "to_club_id": r.to_club_id,
            "to_club_code": r.to_club_code,
            "headline": r.headline,
            "reason": r.reason or "",
            "salary_k": int(r.salary_k or 0),
            "contract_years": int(r.contract_years or 0),
            "buyout_fee_k": int(r.buyout_fee_k or 0),
            "total_value_k": int(r.salary_k or 0) * max(1, int(r.contract_years or 1)) if int(r.contract_years or 0) > 0 else 0,
            "is_featured": bool(r.is_featured),
        }
        for r in rows
    ]

    return {
        "success": True,
        "campaign_id": campaign_id,
        "available_years": available_years,
        "total": len(logs),
        "logs": logs,
    }


_REGIONAL_AWARD_ROLE_META: List[Dict[str, str]] = [
    {"key": "duelist", "label": "Duelist", "icon": "⚔️", "color": "#f87171"},
    {"key": "initiator", "label": "Initiator", "icon": "⚡", "color": "#60a5fa"},
    {"key": "controller", "label": "Controller", "icon": "🌫️", "color": "#a78bfa"},
    {"key": "sentinel", "label": "Sentinel", "icon": "🛡️", "color": "#34d399"},
    {"key": "flex", "label": "Flex", "icon": "✨", "color": "#fbbf24"},
    {"key": "igl", "label": "IGL (Chỉ Huy)", "icon": "🎖️", "color": "#f472b6"},
]

_MVP_WEIGHT_BY_STAGE: Dict[str, float] = {
    "champion": 14.0,
    "major": 10.0,
    "master": 10.0,
    "gauntlet": 8.0,
    "ewc": 8.0,
    "stage2": 5.0,
    "stage1": 5.0,
    "kickoff": 4.0,
}


def compute_year_end_player_awards(
    campaign_id: int,
    year: int,
    skip_backfill: bool = False,
) -> Dict[str, Any]:
    """Tính toán giải thưởng cá nhân cuối mùa chuẩn VCT + HLTV:
    - Top 10 Tuyển Thủ Xuất Sắc Nhất Thế Giới (HLTV-style rating 0.95–1.48)
    - Top 3 theo 6 hạng mục (Duelist, Initiator, Controller, Sentinel, Flex, IGL) cho mỗi khu vực.
    """
    if not skip_backfill:
        try:
            backfill_player_history_if_needed(campaign_id)
            from services.campaign_service import backfill_stage_match_records_if_needed
            backfill_stage_match_records_if_needed(campaign_id)
        except Exception:
            pass

    regions = ("pacific", "americas", "emea", "china")
    empty_regional = {
        reg: {meta["key"]: [] for meta in _REGIONAL_AWARD_ROLE_META}
        for reg in regions
    }

    placements = (
        CampaignPlayerPlacement.query
        .options(joinedload(CampaignPlayerPlacement.club).joinedload(Club.region))
        .filter_by(campaign_id=campaign_id, year=year, roster_slot="starter")
        .all()
    )
    if not placements:
        return {
            "year": year,
            "has_data": False,
            "roles_meta": _REGIONAL_AWARD_ROLE_META,
            "world_top_10": [],
            "regional_role_awards": empty_regional,
        }

    player_ids = sorted({pp.player_id for pp in placements if pp.player_id is not None})
    players_by_id = {
        p.id: p
        for p in CampaignPlayer.query.filter(
            CampaignPlayer.campaign_id == campaign_id,
            CampaignPlayer.id.in_(player_ids),
        ).all()
    }

    # Aggregate placements per player for target year
    stats: Dict[int, Dict[str, Any]] = {}
    for pp in placements:
        p = players_by_id.get(pp.player_id)
        if not p:
            continue
        st = stats.setdefault(pp.player_id, {
            "player": p,
            "club_counts": {},
            "reg_counts": {},
            "club_objs": {},
            "bonus_vals": [],
            "wins": 0,
            "losses": 0,
            "tournaments": 0,
            "champions_won": 0,
            "masters_won": 0,
            "ewc_gnt_won": 0,
            "regional_won": 0,
            "intl_ru": 0,
            "reg_ru": 0,
            "intl_top4": 0,
            "reg_top4": 0,
            "ach_pts": 0.0,
            "igl_lead_pts": 0.0,
            "mvps": 0,
            "svps": 0,
            "mvp_pts": 0.0,
            "mvp_stages": {},
        })
        st["tournaments"] += 1
        st["wins"] += int(pp.matches_won or 0)
        st["losses"] += int(pp.matches_lost or 0)
        if pp.bonus_snapshot is not None:
            st["bonus_vals"].append(clamp_bonus(pp.bonus_snapshot))
        if pp.club_id:
            st["club_counts"][pp.club_id] = st["club_counts"].get(pp.club_id, 0) + 1
            if pp.club:
                st["club_objs"][pp.club_id] = pp.club
                c_reg = pp.club.region.slug if pp.club.region else pp.region_slug
                if c_reg in regions:
                    st["reg_counts"][c_reg] = st["reg_counts"].get(c_reg, 0) + 1
        elif pp.region_slug in regions:
            st["reg_counts"][pp.region_slug] = st["reg_counts"].get(pp.region_slug, 0) + 1

        sk = str(pp.stage_key or "")
        rk = int(pp.rank or 999)
        if sk == "champion":
            st["ach_pts"] += 5.0
            if rk == 1:
                st["champions_won"] += 1
                st["ach_pts"] += 48.0
                st["igl_lead_pts"] += 18.0
            elif rk == 2:
                st["intl_ru"] += 1
                st["ach_pts"] += 26.0
                st["igl_lead_pts"] += 11.0
            elif rk <= 4:
                st["intl_top4"] += 1
                st["ach_pts"] += 14.0
                st["igl_lead_pts"] += 6.0
        elif sk in ("major", "master"):
            st["ach_pts"] += 3.0
            if rk == 1:
                st["masters_won"] += 1
                st["ach_pts"] += 30.0
                st["igl_lead_pts"] += 12.0
            elif rk == 2:
                st["intl_ru"] += 1
                st["ach_pts"] += 16.0
                st["igl_lead_pts"] += 7.0
            elif rk <= 4:
                st["intl_top4"] += 1
                st["ach_pts"] += 9.0
                st["igl_lead_pts"] += 4.0
        elif sk in ("gauntlet", "ewc"):
            st["ach_pts"] += 2.0
            if rk == 1:
                st["ewc_gnt_won"] += 1
                st["ach_pts"] += 20.0
                st["igl_lead_pts"] += 8.0
            elif rk == 2:
                st["intl_ru"] += 1
                st["ach_pts"] += 11.0
                st["igl_lead_pts"] += 5.0
            elif rk <= 4:
                st["intl_top4"] += 1
                st["ach_pts"] += 6.0
                st["igl_lead_pts"] += 3.0
        elif sk in ("kickoff", "stage1", "stage2"):
            if rk == 1:
                st["regional_won"] += 1
                st["ach_pts"] += 14.0
                st["igl_lead_pts"] += 7.0
            elif rk == 2:
                st["reg_ru"] += 1
                st["ach_pts"] += 7.0
                st["igl_lead_pts"] += 3.5
            elif rk <= 4:
                st["reg_top4"] += 1
                st["ach_pts"] += 3.0
                st["igl_lead_pts"] += 1.5

    # Match MVPs & SVPs strictly inside this year
    match_rows = (
        db.session.query(
            CampaignMatchRecord.stage_key,
            CampaignMatchRecord.mvp_player_id,
            CampaignMatchRecord.svp_player_id,
        )
        .filter(CampaignMatchRecord.campaign_id == campaign_id, CampaignMatchRecord.year == year)
        .all()
    )
    for sk, mvp_pid, svp_pid in match_rows:
        w = _MVP_WEIGHT_BY_STAGE.get(str(sk or ""), 5.0)
        if mvp_pid and int(mvp_pid) in stats:
            s = stats[int(mvp_pid)]
            s["mvps"] += 1
            s["mvp_pts"] += w
            s["mvp_stages"][sk] = s["mvp_stages"].get(sk, 0) + 1
        if svp_pid and int(svp_pid) in stats:
            s = stats[int(svp_pid)]
            s["svps"] += 1
            s["mvp_pts"] += w * 0.45

    scored_rows: List[Dict[str, Any]] = []
    for pid, st in stats.items():
        p = st["player"]
        meta = SUBREGION_METADATA.get(p.nationality, {})
        b_vals = st["bonus_vals"] or [clamp_bonus(p.bonus_rating)]
        peak_b = max(b_vals)
        avg_b = sum(b_vals) / len(b_vals)
        tot_m = st["wins"] + st["losses"]
        win_rate = round((st["wins"] / tot_m) * 100.0, 1) if tot_m > 0 else 50.0
        wr_pts = max(-15.0, min(22.0, (win_rate - 50.0) * 0.45))
        vol_pts = min(12.0, tot_m * 0.35)
        skill_pts = peak_b * 16.0 + avg_b * 10.0
        total_score = round(skill_pts + st["mvp_pts"] + st["ach_pts"] + wr_pts + vol_pts, 2)
        igl_score = round(total_score + st["igl_lead_pts"] * 1.4, 2)

        # Primary club & region representing the player in this specific year
        primary_cid = max(st["club_counts"].keys(), key=lambda c: st["club_counts"][c]) if st["club_counts"] else p.club_id
        club_obj = st["club_objs"].get(primary_cid) or (db.session.get(Club, primary_cid) if primary_cid else None)
        primary_reg = (
            max(st["reg_counts"].keys(), key=lambda r: st["reg_counts"][r])
            if st["reg_counts"]
            else (club_obj.region.slug if club_obj and club_obj.region else p.region_slug)
        )
        if primary_reg not in regions:
            primary_reg = p.region_slug if p.region_slug in regions else "pacific"

        trophies = st["champions_won"] + st["masters_won"] + st["ewc_gnt_won"] + st["regional_won"]
        hl_parts: List[str] = []
        if st["champions_won"]:
            hl_parts.append(f"👑 {st['champions_won']}× Champions")
        if st["masters_won"]:
            hl_parts.append(f"🏆 {st['masters_won']}× Masters")
        if st["ewc_gnt_won"]:
            hl_parts.append(f"✨ {st['ewc_gnt_won']}× EWC/Gnt")
        if st["regional_won"] and len(hl_parts) < 2:
            hl_parts.append(f"🥇 {st['regional_won']}× VĐ KV")
        if st["mvps"]:
            hl_parts.append(f"⭐ {st['mvps']} MVP")
        elif st["svps"]:
            hl_parts.append(f"🛡️ {st['svps']} SVP")
        if not hl_parts:
            hl_parts.append(f"{st['wins']}W-{st['losses']}L ({win_rate:.0f}%)")

        scored_rows.append({
            "player_id": p.id,
            "ign": p.ign,
            "age": p.age,
            "nationality": p.nationality,
            "nationality_flag": meta.get("flag", "🏳️"),
            "nationality_name": meta.get("short_name", meta.get("name", p.nationality)),
            "region_slug": primary_reg,
            "club_id": club_obj.id if club_obj else None,
            "club_code": club_obj.short_code if club_obj else "FA",
            "club_name": club_obj.name if club_obj else "Free Agent",
            "club_logo_url": club_obj.logo_url if club_obj else None,
            "primary_role": p.primary_role,
            "secondary_role": p.secondary_role,
            "is_flex": bool(p.is_flex or p.primary_role == "Flex"),
            "is_igl": bool(p.is_igl),
            "bonus_rating": int(peak_b),
            "wins": st["wins"],
            "losses": st["losses"],
            "total_matches": tot_m,
            "win_rate": win_rate,
            "tournaments": st["tournaments"],
            "trophies": trophies,
            "champions_won": st["champions_won"],
            "masters_won": st["masters_won"],
            "ewc_gnt_won": st["ewc_gnt_won"],
            "regional_won": st["regional_won"],
            "mvps": st["mvps"],
            "svps": st["svps"],
            "score": total_score,
            "igl_score": igl_score,
            "highlight": " · ".join(hl_parts[:3]),
        })

    if not scored_rows:
        return {
            "year": year,
            "has_data": False,
            "roles_meta": _REGIONAL_AWARD_ROLE_META,
            "world_top_10": [],
            "regional_role_awards": empty_regional,
        }

    # Normalize HLTV-style Rating using robust p97 anchor so a single outlier (e.g. 36 MVPs)
    # does not crush #2-#10 into the low 1.1x range; mirrors real HLTV Top 20 spread.
    all_scores_sorted = sorted(r["score"] for r in scored_rows)
    n_sc = len(all_scores_sorted)
    p10_s = all_scores_sorted[max(0, int(n_sc * 0.10))]
    p97_s = all_scores_sorted[min(n_sc - 1, int(n_sc * 0.97))]
    max_s = all_scores_sorted[-1]
    base_span = max(1.0, p97_s - p10_s)
    tail_span = max(1.0, max_s - p97_s)
    for r in scored_rows:
        sc = r["score"]
        if sc <= p97_s:
            norm = max(0.0, (sc - p10_s) / base_span)
            rat = 0.92 + (norm ** 1.05) * 0.34
        else:
            tail_norm = min(1.0, (sc - p97_s) / tail_span)
            rat = 1.26 + (tail_norm ** 0.72) * 0.17
        r["rating"] = round(max(0.88, min(1.45, rat)), 2)
        r["rating_display"] = f"{r['rating']:.2f}"

    # 1. Global Top 10 (HLTV-style)
    world_sorted = sorted(
        scored_rows,
        key=lambda x: (-x["score"], -x["champions_won"], -x["masters_won"], -x["mvps"], -x["win_rate"], x["ign"]),
    )
    world_top_10 = []
    for idx, row in enumerate(world_sorted[:10], start=1):
        item = dict(row)
        item["rank"] = idx
        item["award_tag"] = "👑 Player of the Year" if idx == 1 else f"#{idx} Thế Giới"
        world_top_10.append(item)

    # 2. Regional Role Awards (Top 3 per role per region)
    regional_awards: Dict[str, Dict[str, List[Dict[str, Any]]]] = {reg: {} for reg in regions}
    core_keys = ("duelist", "initiator", "controller", "sentinel")
    for reg in regions:
        reg_pool = [r for r in world_sorted if r["region_slug"] == reg]
        claimed_core_ids: set[int] = set()

        for rk in core_keys:
            role_title = rk.capitalize()
            # Primary matches first (unclaimed), then Flex/secondary if < 3
            prim = [r for r in reg_pool if r["primary_role"] == role_title and r["player_id"] not in claimed_core_ids]
            chosen = prim[:3]
            if len(chosen) < 3:
                chosen_ids = {x["player_id"] for x in chosen}
                sec = [
                    r for r in reg_pool
                    if r["player_id"] not in claimed_core_ids
                    and r["player_id"] not in chosen_ids
                    and (r["secondary_role"] == role_title or r["is_flex"])
                ]
                chosen.extend(sec[: (3 - len(chosen))])
            out_list = []
            for idx, row in enumerate(chosen, start=1):
                claimed_core_ids.add(row["player_id"])
                it = dict(row)
                it["rank"] = idx
                out_list.append(it)
            regional_awards[reg][rk] = out_list

        # Flex Top 3 (allowed to overlap with core role if player genuinely plays Flex)
        flex_pool = [r for r in reg_pool if r["is_flex"] or r["primary_role"] == "Flex"]
        regional_awards[reg]["flex"] = [
            {**dict(r), "rank": idx} for idx, r in enumerate(flex_pool[:3], start=1)
        ]

        # IGL Top 3 (uses igl_score rewarding team leadership + titles!)
        igl_pool = sorted(
            [r for r in reg_pool if r["is_igl"]],
            key=lambda x: (-x["igl_score"], -x["trophies"], -x["mvps"], -x["win_rate"], x["ign"]),
        )
        regional_awards[reg]["igl"] = [
            {**dict(r), "rank": idx} for idx, r in enumerate(igl_pool[:3], start=1)
        ]

    return {
        "year": year,
        "has_data": True,
        "roles_meta": _REGIONAL_AWARD_ROLE_META,
        "world_top_10": world_top_10,
        "regional_role_awards": regional_awards,
    }


def record_year_end_player_award_events(
    campaign_id: int,
    year: int,
    awards: Dict[str, Any],
) -> int:
    """Ghi nhận Idempotent các giải thưởng cá nhân cuối năm vào dòng thời gian sự nghiệp (CampaignPlayerEvent)."""
    if not awards or not awards.get("has_data"):
        return 0

    existing_keys = {
        (ev.player_id, ev.title)
        for ev in CampaignPlayerEvent.query.filter_by(campaign_id=campaign_id, year=year, event_type="award").all()
    }
    created = 0

    for item in awards.get("world_top_10", []):
        pid = item.get("player_id")
        rk = int(item.get("rank") or 0)
        if not pid or rk <= 0:
            continue
        title = (
            f"👑 VCT Player of the Year {year} (#1 Thế Giới)"
            if rk == 1
            else f"Top #{rk} Tuyển Thủ Thế Giới {year}"
        )
        if (pid, title) in existing_keys:
            continue
        club_obj = db.session.get(Club, item["club_id"]) if item.get("club_id") else None
        desc = f"HLTV Rating {item.get('rating_display', '1.00')} · {item.get('highlight', '')}."
        _log_player_event(campaign_id, pid, year, "award", title, desc, stage_key="season_summary", club=club_obj)
        existing_keys.add((pid, title))
        created += 1

    role_lbl_map = {m["key"]: m["label"] for m in _REGIONAL_AWARD_ROLE_META}
    for reg, role_dict in (awards.get("regional_role_awards") or {}).items():
        reg_up = reg.upper()
        for rkey, top_list in (role_dict or {}).items():
            if not top_list:
                continue
            winner = top_list[0]
            pid = winner.get("player_id")
            if not pid:
                continue
            r_label = role_lbl_map.get(rkey, rkey.capitalize())
            title = f"🥇 {r_label} Xuất Sắc Nhất {reg_up} {year}"
            if (pid, title) in existing_keys:
                continue
            club_obj = db.session.get(Club, winner["club_id"]) if winner.get("club_id") else None
            desc = f"Hạng #1 {r_label} tại VCT {reg_up} · Rating {winner.get('rating_display', '1.00')} · {winner.get('highlight', '')}."
            _log_player_event(campaign_id, pid, year, "award", title, desc, stage_key="season_summary", club=club_obj)
            existing_keys.add((pid, title))
            created += 1

    return created


_ROLE_SORT_ORDER = {"Duelist": 0, "Initiator": 1, "Controller": 2, "Sentinel": 3, "Flex": 4}

_QUAL_SOURCE_LABEL_MAP = {
    "champion": "{reg} Stage 2 / Points",
    "master": "{reg} Kickoff",
    "major": "{reg} Kickoff",
    "gauntlet": "{reg} Stage 1",
    "ewc": "{reg} EWC Qual.",
    "kickoff": "{reg} VCT Kickoff",
    "stage1": "{reg} VCT Stage 1",
    "stage2": "{reg} VCT Stage 2",
    "open_qualifier": "{reg} Open Qual.",
    "oq_stage1": "{reg} OQ Stage 1",
    "oq_stage2": "{reg} OQ Stage 2",
    "ewc_qualifier": "{reg} EWC Qual.",
}

_STAGE_TITLE_LABEL_MAP = {
    "champion": "VALORANT Champions",
    "master": "VCT Masters",
    "major": "VCT Masters",
    "gauntlet": "VCT Gauntlet",
    "ewc": "Esports World Cup",
    "kickoff": "VCT Kickoff",
    "stage1": "VCT Stage 1",
    "stage2": "VCT Stage 2",
    "open_qualifier": "Open Qualifier",
    "oq_stage1": "OQ Stage 1",
    "oq_stage2": "OQ Stage 2",
    "ewc_qualifier": "EWC Qualifier",
}


def _resolve_stage_trophy_spec(stage_key: str, region_slug: Optional[str]) -> Dict[str, Any]:
    """Xác định đúng loại cúp cần hiển thị trên lưới Participants theo từng giải đấu."""
    sk = (stage_key or "").strip().lower()
    if sk == "champion":
        return {"stage_keys": ("champion",), "rl_key": "champions_titles", "label": "VALORANT Champions", "region_slug": None}
    if sk in ("master", "major"):
        return {"stage_keys": ("master", "major"), "rl_key": "masters_titles", "label": "VCT Masters", "region_slug": None}
    if sk == "gauntlet":
        return {"stage_keys": ("gauntlet",), "rl_key": None, "label": "VCT Gauntlet", "region_slug": None}
    if sk == "ewc":
        return {"stage_keys": ("ewc",), "rl_key": None, "label": "Esports World Cup", "region_slug": None}
    base_lbl = _STAGE_TITLE_LABEL_MAP.get(sk, sk.replace("_", " ").title() or "Giải đấu")
    if region_slug:
        base_lbl = f"{base_lbl} {region_slug.upper()}"
    return {"stage_keys": (sk,), "rl_key": None, "label": base_lbl, "region_slug": region_slug}


def _collect_stage_club_entries(
    campaign_id: int,
    stage_key: str,
    year: int,
    region_slug: Optional[str],
    stage_data: Dict[str, Any],
    clubs_by_id: Dict[int, Club],
) -> List[Dict[str, Any]]:
    """Thu thập danh sách đội tham dự giải đấu theo thứ tự hạng hoặc hạt giống."""
    pl_q = CampaignStagePlacement.query.filter_by(campaign_id=campaign_id, year=year, stage_key=stage_key)
    if region_slug:
        pl_q = pl_q.filter_by(region_slug=region_slug)
    placements = pl_q.order_by(CampaignStagePlacement.rank.asc(), CampaignStagePlacement.matches_won.desc()).all()

    seen: set[int] = set()
    entries: List[Dict[str, Any]] = []
    for pl in placements:
        if pl.club_id and pl.club_id not in seen and pl.club_id in clubs_by_id:
            seen.add(pl.club_id)
            entries.append({
                "club_id": pl.club_id,
                "rank": int(pl.rank or 0),
                "rank_display": pl.rank_display or f"#{pl.rank}",
                "region_slug": pl.region_slug or (clubs_by_id[pl.club_id].region.slug if clubs_by_id[pl.club_id].region else ""),
            })
    if entries:
        return entries

    # Fallback: read participating clubs from stage_data JSON (for in-progress / unconfirmed stages)
    if not isinstance(stage_data, dict):
        return []

    def _push(raw_item: Any, fallback_reg: str = ""):
        cid = None
        if isinstance(raw_item, int):
            cid = raw_item
        elif isinstance(raw_item, dict):
            cid = raw_item.get("club_id") or raw_item.get("id")
            if cid is None and isinstance(raw_item.get("team"), dict):
                cid = raw_item["team"].get("id") or raw_item["team"].get("club_id")
        try:
            cid = int(cid) if cid is not None else None
        except (TypeError, ValueError):
            cid = None
        if cid and cid not in seen and cid in clubs_by_id:
            seen.add(cid)
            cl = clubs_by_id[cid]
            entries.append({
                "club_id": cid,
                "rank": 0,
                "rank_display": "Qualified",
                "region_slug": fallback_reg or (cl.region.slug if cl.region else ""),
            })

    if region_slug:
        reg_src = (stage_data.get("regional_results") or stage_data.get("regions") or {}).get(region_slug, {})
        for key in ("standings", "swiss_standings", "teams", "roster", "qualified_teams", "participants"):
            for item in (reg_src.get(key) or []):
                _push(item, region_slug)
        for m in (reg_src.get("playoff_matches") or reg_src.get("swiss_matches") or reg_src.get("matches") or []):
            if isinstance(m, dict):
                _push(m.get("team_a_id") or m.get("team_a"), region_slug)
                _push(m.get("team_b_id") or m.get("team_b"), region_slug)
    else:
        res_obj = stage_data.get("result") or {}
        for key in ("final_standings", "standings", "teams", "participants"):
            for item in (res_obj.get(key) or stage_data.get(key) or []):
                _push(item)
        for item in (stage_data.get("roster") or []):
            _push(item)
        # Scan bracket / swiss matches as final fallback
        for bucket in (res_obj, stage_data):
            for mkey in ("swiss_matches", "playoff_matches", "group_matches", "matches"):
                for m in (bucket.get(mkey) or []):
                    if isinstance(m, dict):
                        _push(m.get("team_a_id") or m.get("team_a"))
                        _push(m.get("team_b_id") or m.get("team_b"))
            for grp in (bucket.get("groups") or {}).values() if isinstance(bucket.get("groups"), dict) else []:
                if isinstance(grp, dict):
                    for item in (grp.get("teams") or grp.get("standings") or []):
                        _push(item)
            for rk, rlist in (bucket.get("playoffs") or {}).items() if isinstance(bucket.get("playoffs"), dict) else []:
                if isinstance(rlist, list):
                    for m in rlist:
                        if isinstance(m, dict):
                            _push(m.get("team_a_id") or m.get("team_a"))
                            _push(m.get("team_b_id") or m.get("team_b"))
    return entries


def get_stage_participants_rosters(
    campaign_id: int,
    stage_key: str,
    year: Optional[int] = None,
    region_slug: Optional[str] = None,
    stage_data_dict: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Trả về lưới Đội hình tham dự từng giải (kiểu Liquipedia Participants / Show rosters)
    cho cả giải đấu quá khứ lẫn hiện tại:
    - Tầng 1: Snapshot chính xác từ CampaignPlayerPlacement (đúng CLB, Main/Subs, bonus_snapshot tại giải đó)
    - Tầng 2: Tái tạo từ CampaignPlayerTeamStint nếu giải thuộc năm cũ nhưng thiếu snapshot
    - Tầng 3: Đội hình active hiện tại cho giải đang diễn ra trong năm hiện tại
    Kèm biểu tượng vô địch đúng với giải đấu đang xem trước thời điểm diễn ra!
    """
    camp = db.session.get(Campaign, campaign_id)
    if not camp:
        raise ValueError("Campaign not found")
    target_year = int(year or camp.current_year)
    regional_keys = {"open_qualifier", "kickoff", "oq_stage1", "stage1", "ewc_qualifier", "oq_stage2", "stage2"}
    eff_region = region_slug.lower() if (region_slug and stage_key in regional_keys) else None

    clubs_by_id = {c.id: c for c in Club.query.options(joinedload(Club.region)).all()}

    if stage_data_dict is None:
        st_rec = CampaignStage.query.filter_by(campaign_id=campaign_id, year=target_year, stage_key=stage_key).first()
        stage_data: Dict[str, Any] = {}
        if st_rec and st_rec.stage_data:
            try:
                stage_data = json.loads(st_rec.stage_data)
            except Exception:
                stage_data = {}
    else:
        stage_data = stage_data_dict

    club_entries = _collect_stage_club_entries(campaign_id, stage_key, target_year, eff_region, stage_data, clubs_by_id)
    if not club_entries:
        return {
            "campaign_id": campaign_id,
            "stage_key": stage_key,
            "year": target_year,
            "region_slug": eff_region,
            "total_teams": 0,
            "is_historical_snapshot": False,
            "teams": [],
        }

    # Tier 1: Exact tournament snapshots from CampaignPlayerPlacement
    cpp_rows = (
        CampaignPlayerPlacement.query
        .filter_by(campaign_id=campaign_id, year=target_year, stage_key=stage_key)
        .all()
    )
    cpp_by_club: Dict[int, List[CampaignPlayerPlacement]] = {}
    for row in cpp_rows:
        if row.club_id:
            cpp_by_club.setdefault(row.club_id, []).append(row)

    # Prior Champions titles BEFORE this tournament year (retained for compatibility)
    prior_champ_counts: Dict[int, int] = {}
    for pid_c, cnt_c in (
        db.session.query(CampaignPlayerPlacement.player_id, db.func.count(CampaignPlayerPlacement.id))
        .filter(
            CampaignPlayerPlacement.campaign_id == campaign_id,
            CampaignPlayerPlacement.stage_key == "champion",
            CampaignPlayerPlacement.rank == 1,
            CampaignPlayerPlacement.roster_slot == "starter",
            CampaignPlayerPlacement.year < target_year,
        )
        .group_by(CampaignPlayerPlacement.player_id)
        .all()
    ):
        prior_champ_counts[int(pid_c)] = int(cnt_c or 0)

    # Prior titles for THIS SPECIFIC tournament series (and region if regional stage)
    trophy_spec = _resolve_stage_trophy_spec(stage_key, eff_region)
    prior_stage_counts: Dict[int, int] = {}
    if set(trophy_spec["stage_keys"]) == {"champion"} and not trophy_spec["region_slug"]:
        prior_stage_counts = prior_champ_counts
    else:
        st_q = (
            db.session.query(CampaignPlayerPlacement.player_id, db.func.count(CampaignPlayerPlacement.id))
            .filter(
                CampaignPlayerPlacement.campaign_id == campaign_id,
                CampaignPlayerPlacement.stage_key.in_(trophy_spec["stage_keys"]),
                CampaignPlayerPlacement.rank == 1,
                CampaignPlayerPlacement.roster_slot == "starter",
                CampaignPlayerPlacement.year < target_year,
            )
        )
        if trophy_spec["region_slug"]:
            st_q = st_q.filter(CampaignPlayerPlacement.region_slug == trophy_spec["region_slug"])
        for pid_s, cnt_s in st_q.group_by(CampaignPlayerPlacement.player_id).all():
            prior_stage_counts[int(pid_s)] = int(cnt_s or 0)

    # Preload campaign players referenced by placements / stints / active clubs
    club_ids_list = [e["club_id"] for e in club_entries]
    all_needed_pids: set[int] = {r.player_id for r in cpp_rows if r.club_id in club_ids_list}

    stints_by_club: Dict[int, List[CampaignPlayerTeamStint]] = {}
    live_by_club: Dict[int, List[CampaignPlayer]] = {}
    missing_cids = [cid for cid in club_ids_list if cid not in cpp_by_club]
    if missing_cids:
        if target_year < camp.current_year:
            st_rows = (
                CampaignPlayerTeamStint.query
                .filter(
                    CampaignPlayerTeamStint.campaign_id == campaign_id,
                    CampaignPlayerTeamStint.club_id.in_(missing_cids),
                    CampaignPlayerTeamStint.joined_year <= target_year,
                    (CampaignPlayerTeamStint.left_year.is_(None)) | (CampaignPlayerTeamStint.left_year >= target_year),
                )
                .all()
            )
            for sr in st_rows:
                stints_by_club.setdefault(sr.club_id, []).append(sr)
                all_needed_pids.add(sr.player_id)
        still_missing = [cid for cid in missing_cids if cid not in stints_by_club]
        if still_missing:
            act_rows = (
                CampaignPlayer.query
                .filter(
                    CampaignPlayer.campaign_id == campaign_id,
                    CampaignPlayer.status == "active",
                    CampaignPlayer.club_id.in_(still_missing),
                )
                .all()
            )
            for ap in act_rows:
                live_by_club.setdefault(ap.club_id, []).append(ap)
                all_needed_pids.add(ap.id)

    players_by_id: Dict[int, CampaignPlayer] = {}
    if all_needed_pids:
        for pl in CampaignPlayer.query.filter(
            CampaignPlayer.campaign_id == campaign_id,
            CampaignPlayer.id.in_(list(all_needed_pids)),
        ).all():
            players_by_id[pl.id] = pl

    def _fmt_player(pl: CampaignPlayer, bonus_override: Optional[int] = None) -> Dict[str, Any]:
        meta = SUBREGION_METADATA.get(pl.nationality, {})
        rl = get_real_life_accolades(pl.ign) if pl.is_real_life else get_real_life_accolades(None)
        champs_at_time = int(rl["champions_titles"]) + prior_champ_counts.get(pl.id, 0)
        rl_stage_key = trophy_spec["rl_key"]
        rl_stage_titles = int(rl.get(rl_stage_key, 0)) if rl_stage_key else 0
        stage_titles_at_time = rl_stage_titles + prior_stage_counts.get(pl.id, 0)
        b_val = clamp_bonus(bonus_override if bonus_override is not None else pl.bonus_rating)
        return {
            "player_id": pl.id,
            "ign": pl.ign,
            "nationality": pl.nationality,
            "nationality_flag": meta.get("flag", "🏳️"),
            "nationality_name": meta.get("short_name", meta.get("name", pl.nationality)),
            "primary_role": pl.primary_role,
            "is_flex": bool(pl.is_flex or pl.primary_role == "Flex"),
            "is_igl": bool(pl.is_igl),
            "bonus_rating": b_val,
            "is_world_champ": champs_at_time > 0,
            "champions_count": champs_at_time,
            "is_stage_champ": stage_titles_at_time > 0,
            "stage_title_count": stage_titles_at_time,
            "stage_title_label": trophy_spec["label"],
        }

    qual_tpl = _QUAL_SOURCE_LABEL_MAP.get(stage_key, "{reg} VCT")
    teams_out: List[Dict[str, Any]] = []
    used_snapshot = False
    for entry in club_entries:
        cid = entry["club_id"]
        club = clubs_by_id.get(cid)
        if not club:
            continue
        reg_s = entry.get("region_slug") or (club.region.slug if club.region else "")
        main_list: List[Dict[str, Any]] = []
        subs_list: List[Dict[str, Any]] = []
        snap_src = "live"

        if cid in cpp_by_club:
            used_snapshot = True
            snap_src = "placement"
            for row in cpp_by_club[cid]:
                pl = players_by_id.get(row.player_id)
                if not pl:
                    continue
                pd = _fmt_player(pl, bonus_override=row.bonus_snapshot)
                if row.roster_slot == "bench":
                    subs_list.append(pd)
                else:
                    main_list.append(pd)
        elif cid in stints_by_club:
            snap_src = "stint"
            seen_spids: set[int] = set()
            for sr in stints_by_club[cid]:
                if sr.player_id in seen_spids:
                    continue
                pl = players_by_id.get(sr.player_id)
                if not pl:
                    continue
                seen_spids.add(sr.player_id)
                pd = _fmt_player(pl)
                if sr.roster_slot == "bench":
                    subs_list.append(pd)
                else:
                    main_list.append(pd)
        elif cid in live_by_club:
            snap_src = "live"
            for pl in live_by_club[cid]:
                pd = _fmt_player(pl)
                if pl.roster_slot == "bench":
                    subs_list.append(pd)
                else:
                    main_list.append(pd)

        main_list.sort(key=lambda x: (_ROLE_SORT_ORDER.get(x["primary_role"], 9), -x["bonus_rating"], x["ign"]))
        subs_list.sort(key=lambda x: (-x["bonus_rating"], x["ign"]))

        rk = int(entry.get("rank") or 0)
        badge_lbl = (
            "🥇 1st" if rk == 1 else
            ("🥈 2nd" if rk == 2 else
             ("🥉 3rd" if rk == 3 else (entry.get("rank_display") if rk > 0 else "Qualified")))
        )
        teams_out.append({
            "club_id": club.id,
            "name": club.name,
            "short_code": club.short_code,
            "logo_url": club.logo_url,
            "region_slug": reg_s,
            "rank": rk,
            "rank_display": entry.get("rank_display") or "Qualified",
            "badge_label": badge_lbl,
            "qual_label": qual_tpl.format(reg=(reg_s or "VCT").capitalize()),
            "snapshot_source": snap_src,
            "main_roster": main_list,
            "subs_roster": subs_list,
        })

    return {
        "campaign_id": campaign_id,
        "stage_key": stage_key,
        "year": target_year,
        "region_slug": eff_region,
        "total_teams": len(teams_out),
        "is_historical_snapshot": used_snapshot,
        "teams": teams_out,
    }
