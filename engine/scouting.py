"""Data-driven scouting & evaluation dossiers for Players and Teams.

Every rating, badge, split, pro/con bullet, and analyst paragraph generated here
is strictly derived from live campaign metrics (stats, trophies, MVPs/SVPs,
year-end awards, contracts, salaries vs market value, retirement curve, IGL/Flex
roles, club finances, owner tier, streaks, and storylines).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from engine.player_engine import get_retirement_probability


INTL_STAGE_KEYS = frozenset({"champion", "major", "master", "gauntlet", "ewc"})
REGIONAL_STAGE_KEYS = frozenset({"kickoff", "stage1", "stage2", "open_qualifier"})
CORE_ROLES = ("Duelist", "Initiator", "Controller", "Sentinel")


def _clamp(val: float, lo: int = 0, hi: int = 99) -> int:
    return max(lo, min(hi, int(round(val))))


def _grade_meta(score: int) -> Dict[str, str]:
    if score >= 93:
        return {"grade": "S+", "label": "Đẳng Cấp Huyền Thoại", "color": "#fde047", "bg": "rgba(234, 179, 8, 0.20)", "border": "rgba(234, 179, 8, 0.55)"}
    if score >= 87:
        return {"grade": "S", "label": "Siêu Sao Thế Giới", "color": "#fbbf24", "bg": "rgba(245, 158, 11, 0.18)", "border": "rgba(245, 158, 11, 0.48)"}
    if score >= 81:
        return {"grade": "A+", "label": "Ngôi Sao Hàng Đầu", "color": "#38bdf8", "bg": "rgba(56, 189, 248, 0.18)", "border": "rgba(56, 189, 248, 0.48)"}
    if score >= 75:
        return {"grade": "A", "label": "Trụ Cột Đẳng Cấp Cao", "color": "#4ade80", "bg": "rgba(74, 222, 128, 0.16)", "border": "rgba(74, 222, 128, 0.45)"}
    if score >= 68:
        return {"grade": "B+", "label": "Tuyển Thủ Chất Lượng", "color": "#a78bfa", "bg": "rgba(167, 139, 250, 0.16)", "border": "rgba(167, 139, 250, 0.42)"}
    if score >= 61:
        return {"grade": "B", "label": "Mảnh Ghép Ổn Định", "color": "#94a3b8", "bg": "rgba(148, 163, 184, 0.16)", "border": "rgba(148, 163, 184, 0.36)"}
    return {"grade": "C", "label": "Đang Tích Lũy / Dự Bị", "color": "#fb923c", "bg": "rgba(251, 146, 60, 0.15)", "border": "rgba(251, 146, 60, 0.40)"}


def _player_archetype(
    p_dict: Dict[str, Any],
    career_summary: Dict[str, Any],
    acc: Dict[str, int],
) -> Dict[str, str]:
    age = int(p_dict.get("age") or 20)
    b = int(p_dict.get("bonus_rating") or 0)
    is_igl = bool(p_dict.get("is_igl"))
    is_flex = bool(p_dict.get("is_flex") or p_dict.get("primary_role") == "Flex")
    role = p_dict.get("primary_role") or "Duelist"
    gp = int(p_dict.get("growth_points") or 0)
    seasons = int(p_dict.get("seasons_played") or 0)

    intl_titles = int(acc.get("champions_titles", 0)) + int(acc.get("masters_titles", 0)) + int(acc.get("ewc_gauntlet_titles", 0))
    ch_titles = int(acc.get("champions_titles", 0))
    reg_titles = int(acc.get("regional_titles", 0))
    world_top3 = int(acc.get("world_top3_count", 0)) + int(acc.get("world_poty_count", 0))
    world_top10 = int(acc.get("world_top10_count", 0)) + world_top3
    mvp = int(acc.get("mvp_count", 0)) + int(career_summary.get("match_mvp_count", 0))
    svp = int(acc.get("svp_count", 0)) + int(career_summary.get("match_svp_count", 0))
    total_ev = int(career_summary.get("total_tournaments") or 0)

    if ch_titles >= 1 and (intl_titles >= 2 or world_top3 >= 1 or b >= 4):
        return {
            "code": "legend",
            "title": "Huyền Thoại Sân Khấu Lớn",
            "icon": "👑",
            "color": "#fde047",
            "tagline": "Đẳng cấp đã được đóng dấu bằng chiếc cúp Champions và bản lĩnh ở những trận đấu lớn nhất hành tinh.",
        }
    if intl_titles >= 2:
        return {
            "code": "serial_winner",
            "title": "Kẻ Săn Danh Hiệu Quốc Tế",
            "icon": "🏆",
            "color": "#fbbf24",
            "tagline": "Bảng vàng quốc tế dày đặc, biết cách bùng nổ đúng thời điểm vòng playoffs căng thẳng.",
        }
    if is_igl and (b >= 3 or intl_titles >= 1 or reg_titles >= 2):
        return {
            "code": "mastermind_igl",
            "title": "Bộ Não Chỉ Huy Tối Thượng",
            "icon": "🎖️",
            "color": "#c084fc",
            "tagline": "IGL hiếm có vừa duy trì sức bắn sắc bén vừa giữ vai trò kiến trúc sư chiến thuật cho toàn đội.",
        }
    if is_igl:
        return {
            "code": "tactical_igl",
            "title": "Bộ Não Chiến Thuật (IGL)",
            "icon": "🧠",
            "color": "#a78bfa",
            "tagline": "Giá trị vượt ra ngoài chỉ số KDA: cầm trịch call macro, giữ nhịp trận đấu và kéo dài tuổi nghề tới 33–35.",
        }
    if age <= 20 and b >= 3:
        return {
            "code": "wonderkid",
            "title": "Thần Đồng Thế Hệ Mới",
            "icon": "🌠",
            "color": "#38bdf8",
            "tagline": "Đạt mức sức mạnh ngôi sao khi mới ở độ tuổi rất trẻ — dư địa phát triển đỉnh cao vẫn còn rất rộng.",
        }
    if b >= 4 and (mvp >= 3 or svp >= 2 or world_top10 >= 1):
        return {
            "code": "franchise_carry",
            "title": "Siêu Sao Gánh Đội",
            "icon": "🔥",
            "color": "#f87171",
            "tagline": "Đầu tàu hỏa lực có khả năng một mình định đoạt thế trận và thường xuyên lĩnh danh hiệu MVP/SVP.",
        }
    if is_flex and b >= 3:
        return {
            "code": "elite_flex",
            "title": "Sát Thủ Đa Năng Toàn Diện",
            "icon": "✨",
            "color": "#fbbf24",
            "tagline": "Chuyển đổi mượt mà giữa nhiều vai trò mà vẫn giữ hỏa lực đỉnh cao, giúp đội tối ưu hóa mọi meta.",
        }
    if is_flex:
        return {
            "code": "system_flex",
            "title": "Mảnh Ghép Đa Năng (Flex)",
            "icon": "🧩",
            "color": "#38bdf8",
            "tagline": "Chìa khóa xoay tua chiến thuật, sẵn sàng trám bất kỳ khoảng trống role nào mà đội hình đòi hỏi.",
        }
    if role == "Duelist" and b >= 3:
        return {
            "code": "entry_star",
            "title": "Mũi Khoan Mở Giao Tranh",
            "icon": "⚔️",
            "color": "#fb7185",
            "tagline": "Đảm nhận trách nhiệm tạo không gian đầu tiên và mang về mạng hạ gục mở đầu quyết định cục diện round.",
        }
    if age >= 27 and (seasons >= 4 or total_ev >= 5):
        return {
            "code": "veteran",
            "title": "Cựu Binh Giàu Kinh Nghiệm",
            "icon": "🛡️",
            "color": "#cbd5e1",
            "tagline": "Trưởng thành qua nhiều mùa giải căng thẳng, đối diện quy luật tuổi tác nhưng cực kỳ bản lĩnh trong tâm lý thi đấu.",
        }
    if age <= 20 and (b >= 1 or gp >= 1):
        return {
            "code": "rising_prospect",
            "title": "Tài Năng Trẻ Triển Vọng",
            "icon": "🌱",
            "color": "#4ade80",
            "tagline": "Sở hữu đà tiến bộ tích cực ở đầu sự nghiệp và rất giàu tiềm năng trở thành trụ cột nếu được trao sân khấu.",
        }
    role_map = {
        "Duelist": ("duelist_role", "Xạ Thủ Chủ Lực", "🎯", "#f87171", "Chuyên trị giao tranh trực diện và tạo áp lực tuyến đầu."),
        "Initiator": ("initiator_role", "Kiến Tạo Mở Góc", "⚡", "#38bdf8", "Điều phối thông tin, mở góc thuận lợi và hỗ trợ đồng đội bùng nổ."),
        "Controller": ("controller_role", "Trụ Cột Kiểm Soát", "🌫️", "#818cf8", "Dựng cấu trúc bản đồ bằng smoke/utility, điều tiết nhịp tiến công và phòng thủ."),
        "Sentinel": ("sentinel_role", "Lá Chắn Phòng Tuyến", "🛡️", "#34d399", "Khóa chặt sườn cánh, câu giờ cực tốt và giữ vững lợi thế trong tình huống clutch."),
    }
    code, title, icon, color, tagline = role_map.get(
        role, ("prospect", "Tuyển Thủ Chuyên Nghiệp", "🎮", "#94a3b8", "Đang từng bước xây dựng dấu ấn tại hệ thống VCT.")
    )
    return {"code": code, "title": title, "icon": icon, "color": color, "tagline": tagline}


def build_player_scouting_dossier(
    p_dict: Dict[str, Any],
    career_summary: Dict[str, Any],
    placements: List[Any],
    team_history: List[Dict[str, Any]],
    timeline: List[Dict[str, Any]],
    current_year: int,
    club_context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Compute a complete, honest, data-driven scouting dossier for one player."""
    ign = p_dict.get("ign") or "Player"
    age = int(p_dict.get("age") or 20)
    status = p_dict.get("status") or "active"
    slot = p_dict.get("roster_slot") or "starter"
    role = p_dict.get("primary_role") or "Duelist"
    sec_role = p_dict.get("secondary_role") or ""
    is_flex = bool(p_dict.get("is_flex") or role == "Flex")
    is_igl = bool(p_dict.get("is_igl"))
    b = int(p_dict.get("bonus_rating") or 0)
    peak_b = int(career_summary.get("peak_bonus") if career_summary.get("peak_bonus") is not None else b)
    gp = int(p_dict.get("growth_points") or 0)
    gth = max(1, int(p_dict.get("growth_threshold") or 2))
    wp = int(p_dict.get("warning_points") or 0)
    wth = max(1, int(p_dict.get("warning_threshold") or 3))
    seasons = int(p_dict.get("seasons_played") or 0)
    debut_yr = int(p_dict.get("debut_year") or current_year)
    nat_name = p_dict.get("nationality_name") or p_dict.get("nationality") or ""
    reg_upper = (p_dict.get("region_slug") or "").upper()
    club_obj = p_dict.get("club") or {}
    club_name = club_obj.get("name") or (club_context or {}).get("club_name") or "CLB"
    club_code = club_obj.get("short_code") or (club_context or {}).get("club_code") or ""

    acc = dict(p_dict.get("accolades_summary") or {})
    acc_pct = int(p_dict.get("accolade_bonus_pct") or 0)
    acc_reasons = list(p_dict.get("accolade_reasons") or [])

    # 1. Career Splits (Domestic vs International, Finals Conversion, Best Year, Current Season)
    dom = {"tournaments": 0, "wins": 0, "losses": 0, "titles": 0, "runners_up": 0, "best_rank": 999, "best_label": "—"}
    intl = {"tournaments": 0, "wins": 0, "losses": 0, "titles": 0, "runners_up": 0, "best_rank": 999, "best_label": "—"}
    by_year: Dict[int, Dict[str, Any]] = {}
    recent_labels: List[str] = []
    latest_title_year: Optional[int] = None
    top4_count = 0
    starter_events = 0

    for pl in placements:
        if getattr(pl, "roster_slot", "starter") != "starter":
            continue
        starter_events += 1
        is_i = pl.stage_key in INTL_STAGE_KEYS
        bucket = intl if is_i else dom
        w = int(pl.matches_won or 0)
        l = int(pl.matches_lost or 0)
        rk = int(pl.rank or 999)
        yr = int(pl.year or current_year)

        bucket["tournaments"] += 1
        bucket["wins"] += w
        bucket["losses"] += l
        if rk == 1:
            bucket["titles"] += 1
            if latest_title_year is None or yr > latest_title_year:
                latest_title_year = yr
        elif rk == 2:
            bucket["runners_up"] += 1
        if rk <= 4:
            top4_count += 1
        if rk < bucket["best_rank"]:
            bucket["best_rank"] = rk
            bucket["best_label"] = f"{pl.rank_display} · {pl.tournament_name} ({yr})"

        yb = by_year.setdefault(yr, {
            "year": yr, "tournaments": 0, "wins": 0, "losses": 0, "titles": 0,
            "best_rank": 999, "best_label": "—",
        })
        yb["tournaments"] += 1
        yb["wins"] += w
        yb["losses"] += l
        if rk == 1:
            yb["titles"] += 1
        if rk < yb["best_rank"]:
            yb["best_rank"] = rk
            yb["best_label"] = f"{pl.rank_display} · {pl.tournament_name}"

        if len(recent_labels) < 3:
            recent_labels.append(f"{pl.rank_display} {pl.tournament_name}")

    for bkt in (dom, intl):
        tm = bkt["wins"] + bkt["losses"]
        bkt["matches"] = tm
        bkt["win_rate"] = round((bkt["wins"] / tm) * 100.0, 1) if tm > 0 else 0.0
        bkt.pop("best_rank", None)

    finals_won = dom["titles"] + intl["titles"]
    finals_total = finals_won + dom["runners_up"] + intl["runners_up"]
    finals_conv = round((finals_won / finals_total) * 100.0, 1) if finals_total > 0 else 0.0
    top4_rate = round((top4_count / starter_events) * 100.0, 1) if starter_events > 0 else 0.0

    best_year = None
    for yr, yb in by_year.items():
        tm = yb["wins"] + yb["losses"]
        yb["win_rate"] = round((yb["wins"] / tm) * 100.0, 1) if tm > 0 else 0.0
        key = (yb["titles"], yb["win_rate"], yb["wins"], yr)
        if best_year is None or key > best_year[0]:
            best_year = (key, dict(yb))
    best_year_out = best_year[1] if best_year else None
    if best_year_out:
        best_year_out.pop("best_rank", None)

    cur_yr_b = by_year.get(current_year)
    if cur_yr_b:
        tm_c = cur_yr_b["wins"] + cur_yr_b["losses"]
        cur_season_out = {
            "year": current_year,
            "tournaments": cur_yr_b["tournaments"],
            "wins": cur_yr_b["wins"],
            "losses": cur_yr_b["losses"],
            "win_rate": round((cur_yr_b["wins"] / tm_c) * 100.0, 1) if tm_c > 0 else 0.0,
            "titles": cur_yr_b["titles"],
            "best_label": cur_yr_b["best_label"],
        }
    else:
        cur_season_out = {"year": current_year, "tournaments": 0, "wins": 0, "losses": 0, "win_rate": 0.0, "titles": 0, "best_label": "Chưa thi đấu"}

    total_events = int(career_summary.get("total_tournaments") or 0)
    total_matches = int(career_summary.get("total_matches") or 0)
    overall_wr = float(career_summary.get("win_rate") or 0.0)
    mvp_camp = int(career_summary.get("match_mvp_count") or 0)
    svp_camp = int(career_summary.get("match_svp_count") or 0)
    mvp_total = max(mvp_camp, int(acc.get("mvp_count", 0)))
    svp_total = max(svp_camp, int(acc.get("svp_count", 0)))
    mvp_per_event = round(mvp_camp / starter_events, 2) if starter_events > 0 else 0.0
    mvp_share_pct = round((mvp_camp / max(1, int(career_summary.get("matches_won") or 0))) * 100.0, 1) if int(career_summary.get("matches_won") or 0) > 0 else 0.0

    award_highlights: List[str] = []
    for ev in timeline:
        if ev.get("event_type") == "award" and ev.get("title"):
            lbl = f"{ev['title']} ({ev['year']})"
            if lbl not in award_highlights:
                award_highlights.append(lbl)
    award_highlights = award_highlights[:8]

    career_splits = {
        "domestic": dom,
        "international": intl,
        "finals_won": finals_won,
        "finals_total": finals_total,
        "finals_conversion_pct": finals_conv,
        "top4_count": top4_count,
        "top4_rate_pct": top4_rate,
        "mvp_per_event": mvp_per_event,
        "mvp_share_pct": mvp_share_pct,
        "latest_title_year": latest_title_year,
        "drought_years": (current_year - latest_title_year) if latest_title_year else None,
        "best_year": best_year_out,
        "current_season": cur_season_out,
        "recent_form_labels": recent_labels,
        "award_highlights": award_highlights,
    }

    # 2. Age & Retirement Outlook (exact curve from engine/player_engine.py)
    ret_limit = 36 if is_igl else 33
    if status == "retired":
        ret_next_pct = 0.0
        stage_label = "Đã Giải Nghệ"
        stage_color = "#fb7185"
        yrs_left = 0
        age_advice = f"Đã khép lại sự nghiệp thi đấu đỉnh cao năm {p_dict.get('retired_year') or current_year} ở tuổi {age}."
    else:
        ret_next_pct = round(
            get_retirement_probability(age + 1, seasons_played=seasons + 1, status=status, is_igl=is_igl) * 100.0,
            1,
        )
        yrs_left = max(0, ret_limit - age)
        if age <= 20:
            stage_label = "Tiềm Năng Bùng Nổ"
            stage_color = "#38bdf8"
            age_advice = f"Đang ở giai đoạn tăng trưởng mạnh nhất; hạn tuổi nghề lý thuyết còn ~{yrs_left} mùa ({'IGL' if is_igl else 'Non-IGL'})."
        elif age <= 25:
            stage_label = "Đỉnh Cao Sự Nghiệp (Prime)"
            stage_color = "#4ade80"
            age_advice = "Độ tuổi vàng hội tụ đủ phản xạ, kinh nghiệm lẫn tâm lý thi đấu. Lý tưởng để xây dựng hợp đồng 2–3 năm làm nòng cốt."
        elif age <= 28:
            if is_igl:
                stage_label = "Chín Muồi Chiến Thuật"
                stage_color = "#c084fc"
                age_advice = f"Nhờ vai trò IGL, tuổi nghề bền bỉ hơn hẳn mặt bằng chung (chỉ {ret_next_pct}% nguy cơ nghỉ cuối mùa tới, trần tuổi 35)."
            else:
                stage_label = "Giai Đoạn Nhạy Cảm Tuổi Tác"
                stage_color = "#fbbf24"
                age_advice = f"Bắt đầu bước qua sườn dốc thể chất của tuyển thủ Non-IGL ({ret_next_pct}% nguy cơ giải nghệ mùa tới). Cân nhắc hợp đồng ngắn 1 năm."
        else:
            stage_label = "Cuối Sự Nghiệp (Veteran)"
            stage_color = "#fb7185"
            age_advice = (
                f"Mỗi mùa tiếp theo đều có rủi ro giải nghệ rất cao ({ret_next_pct}% sang tuổi {age + 1}, hết date ở tuổi {ret_limit}). "
                f"{'Vẫn giữ được giá trị dẫn dắt nhờ tư duy IGL.' if is_igl else 'Khó duy trì trước làn sóng thần đồng trẻ.'}"
            )

    age_outlook = {
        "age": age,
        "stage_label": stage_label,
        "stage_color": stage_color,
        "retirement_prob_next_pct": ret_next_pct,
        "retirement_limit_age": ret_limit,
        "years_to_limit": yrs_left,
        "is_igl": is_igl,
        "advice": age_advice,
    }

    # 3. Contract & Economic Analysis
    sal = int(p_dict.get("salary") or 60)
    mkt = int(p_dict.get("market_salary") or sal)
    delta_k = sal - mkt
    delta_pct = round((delta_k / max(1, mkt)) * 100.0, 1)
    yrs_rem = int(p_dict.get("years_remaining") or 0)
    is_expiring = bool(p_dict.get("is_expiring"))
    buyout_k = int(p_dict.get("buyout_fee") or 0)
    val_tag = p_dict.get("contract_value_tag") or "fair"
    payroll_share_pct = 0.0
    if club_context and int(club_context.get("payroll") or 0) > 0 and status == "active":
        payroll_share_pct = round((sal / max(1, int(club_context["payroll"]))) * 100.0, 1)

    if status == "retired":
        renewal_risk = "Đã giải nghệ"
        contract_summary = f"Không còn ràng buộc hợp đồng sau khi giải nghệ. Giá trị danh tiếng lịch sử tích lũy từ danh hiệu vẫn ở mức +{acc_pct}%."
    elif status == "free_agent":
        renewal_risk = "Tự do (Sẵn sàng ký)"
        contract_summary = (
            f"Đang tìm bến đỗ mới với định giá thị trường ước tính ${mkt}K/năm"
            f"{f' (đã cộng +{acc_pct}% từ danh hiệu/MVP)' if acc_pct > 0 else ''}."
        )
    else:
        if is_expiring and (b >= 3 or acc_pct >= 12):
            renewal_risk = "Cao — Dễ bị săn đón / đòi tăng lương"
        elif is_expiring:
            renewal_risk = "Trung bình — Sắp đáo hạn cuối mùa"
        elif yrs_rem >= 3:
            renewal_risk = "Thấp — Đã khóa dài hạn"
        else:
            renewal_risk = "Ổn định"

        if delta_pct <= -15:
            deal_phrase = f"Hợp đồng siêu hời: CLB đang trả thấp hơn giá trị thị trường ${abs(delta_k)}K/năm ({delta_pct:+.1f}%)."
        elif delta_pct >= 18:
            deal_phrase = f"Lương cao hơn mặt bằng thị trường ${delta_k}K/năm ({delta_pct:+.1f}%), tạo áp lực phải chứng minh xứng đáng."
        else:
            deal_phrase = f"Mức lương cân bằng sát giá thị trường (${sal}K so với ${mkt}K/năm, {delta_pct:+.1f}%)."

        acc_phrase = (
            f" Bảng thành tích & giải thưởng đang cộng thêm +{acc_pct}% vào giá trị định giá ({', '.join(acc_reasons[:3])})."
            if acc_pct > 0 and acc_reasons
            else ""
        )
        share_phrase = f" Chiếm {payroll_share_pct}% tổng quỹ lương {club_code}." if payroll_share_pct > 0 and club_code else ""
        buy_phrase = (
            f" Phí phá vỡ hợp đồng ${buyout_k}K khiến các đội khác khó tiếp cận."
            if buyout_k >= 350
            else (f" Phí buyout ${buyout_k}K." if buyout_k > 0 else "")
        )
        contract_summary = f"{deal_phrase}{acc_phrase}{share_phrase}{buy_phrase}"

    contract_analysis = {
        "salary_k": sal,
        "market_salary_k": mkt,
        "delta_k": delta_k,
        "delta_pct": delta_pct,
        "verdict_label": p_dict.get("contract_value_label") or "Đúng giá",
        "verdict_color": p_dict.get("contract_value_color") or "#cbd5e1",
        "accolade_bonus_pct": acc_pct,
        "accolade_reasons": acc_reasons,
        "buyout_fee_k": buyout_k,
        "payroll_share_pct": payroll_share_pct,
        "renewal_risk": renewal_risk,
        "summary_text": contract_summary,
    }

    # 4. Six Detailed Player Radar Metrics (0-99)
    ch_t = int(acc.get("champions_titles", 0))
    ms_t = int(acc.get("masters_titles", 0))
    eg_t = int(acc.get("ewc_gauntlet_titles", 0))
    reg_t = int(acc.get("regional_titles", 0))
    w_poty = int(acc.get("world_poty_count", 0))
    w_t3 = int(acc.get("world_top3_count", 0))
    w_t10 = int(acc.get("world_top10_count", 0))
    r_1st = int(acc.get("regional_role_1st", 0))
    r_t3 = int(acc.get("regional_role_top3", 0))

    impact_score = _clamp(48 + b * 7.8 + min(12, mvp_total * 1.8 + svp_total * 0.9) + (4 if is_flex else 0) + (2 if w_t10 or w_t3 or w_poty else 0), 42, 99)
    impact_note = f"Bonus +{b}/5 · {mvp_total} Match MVP · {svp_total} SVP" + (" · Linh hoạt Flex" if is_flex else f" · Role {role}")

    if total_matches > 0:
        cons_score = _clamp(60 + (overall_wr - 50.0) * 0.48 + (top4_rate - 40.0) * 0.15 + gp * 3.5 - wp * 6.0, 40, 99)
    else:
        cons_score = _clamp(60 + b * 4 + gp * 3 - wp * 5, 42, 90)
    cons_note = (
        f"WR {overall_wr:.1f}% ({total_matches} trận) · Top 4: {top4_rate:.0f}% · {gp}/{gth}⭐ · {wp}/{wth}⚠️"
        if total_matches > 0
        else f"Chưa đủ mẫu trận · {gp}/{gth}⭐ · {wp}/{wth}⚠️"
    )

    intl_wr_bonus = (intl["win_rate"] - 50.0) * 0.35 if intl["matches"] > 0 else 0.0
    finals_adj = (finals_conv - 50.0) * 0.14 if finals_total > 0 else 0.0
    big_match_score = _clamp(
        52
        + ch_t * 14
        + ms_t * 9
        + eg_t * 6
        + min(12, intl["tournaments"] * 2.5)
        + intl_wr_bonus
        + finals_adj,
        38,
        99,
    )
    if intl["tournaments"] > 0:
        bm_note = f"QT: {intl['wins']}W-{intl['losses']}L ({intl['win_rate']}%) · {intl['tournaments']} giải · CK {finals_won}/{finals_total}"
    elif ch_t + ms_t + eg_t > 0:
        bm_note = f"Có {ch_t + ms_t + eg_t} cúp QT trong lịch sử thực tế trước chiến dịch"
    else:
        bm_note = "Chưa có dữ liệu thi đấu vòng chung kết quốc tế trong chiến dịch"

    if status == "retired":
        long_score = _clamp(42 + min(30, seasons * 4) + min(16, total_events * 1.5), 40, 88)
        long_note = f"Đã giải nghệ tuổi {age} sau {seasons} mùa / {total_events} giải"
    else:
        long_score = _clamp(88 - ret_next_pct * 0.65 + (6 if is_igl else 0) + min(8, total_events * 0.8) - max(0, age - 29) * 2.5, 30, 99)
        long_note = f"{age}t ({'IGL, trần 35' if is_igl else 'Non-IGL, trần 32'}) · Nguy cơ nghỉ mùa tới: {ret_next_pct}%"

    if status == "retired":
        econ_score = 50
        econ_note = "Không còn giao dịch hợp đồng hiện hành"
    elif status == "free_agent":
        econ_score = _clamp(68 + b * 4 - max(0, age - 28) * 3, 45, 92)
        econ_note = f"FA · Định giá thị trường ${mkt}K/năm"
    else:
        econ_score = _clamp(74 - delta_pct * 0.65 + (8 if val_tag in ("steal", "value") else 0), 35, 99)
        econ_note = f"Lương ${sal}K vs TT ${mkt}K ({delta_pct:+.1f}%) · Buyout ${buyout_k}K"

    legacy_score = _clamp(
        42
        + ch_t * 20
        + ms_t * 11
        + eg_t * 7
        + reg_t * 3.5
        + w_poty * 18
        + w_t3 * 12
        + w_t10 * 7
        + r_1st * 5
        + r_t3 * 2.5
        + min(10, mvp_total * 1.2),
        38,
        99,
    )
    legacy_note = (
        f"Sức nặng danh hiệu +{acc_pct}% · {ch_t}Ch/{ms_t}M/{eg_t}EWC/{reg_t}KV"
        + (f" · {w_poty + w_t3 + w_t10}× Top 10 TG" if (w_poty + w_t3 + w_t10) > 0 else "")
    )

    radar_metrics = [
        {"key": "impact", "label": "Hỏa lực & Tác động", "icon": "🎯", "score": impact_score, "color": "#f87171", "note": impact_note},
        {"key": "consistency", "label": "Ổn định & Phong độ", "icon": "🛡️", "score": cons_score, "color": "#4ade80", "note": cons_note},
        {"key": "big_match", "label": "Bản lĩnh Giải lớn", "icon": "🔥", "score": big_match_score, "color": "#fbbf24", "note": bm_note},
        {"key": "longevity", "label": "Tuổi nghề & Độ bền", "icon": "⏳", "score": long_score, "color": "#a78bfa", "note": long_note},
        {"key": "contract_value", "label": "Hiệu quả Kinh tế", "icon": "💎", "score": econ_score, "color": "#34d399", "note": econ_note},
        {"key": "legacy", "label": "Danh tiếng & Di sản", "icon": "👑", "score": legacy_score, "color": "#38bdf8", "note": legacy_note},
    ]

    # Overall scouting score (weighted toward impact, consistency, big_match, legacy)
    overall_score = _clamp(
        impact_score * 0.30
        + cons_score * 0.20
        + big_match_score * 0.20
        + legacy_score * 0.16
        + long_score * 0.07
        + econ_score * 0.07,
        40,
        99,
    )
    gm = _grade_meta(overall_score)
    archetype = _player_archetype(p_dict, career_summary, acc)

    # 5. Concrete Strengths & Weaknesses (grounded in actual data)
    strengths: List[Dict[str, str]] = []
    weaknesses: List[Dict[str, str]] = []

    if b >= 4:
        strengths.append({"title": f"Sức mạnh cá nhân đỉnh cao (+{b}/5)", "detail": f"Thuộc nhóm tuyển thủ tinh hoa nhất hệ thống VCT, luôn kéo thẳng rating đội hình khi có mặt trên sân."})
    elif b == 3:
        strengths.append({"title": f"Đẳng cấp ngôi sao khu vực (+{b}/5)", "detail": "Đủ khả năng gánh nhịp ở các giải quốc nội và tạo đột biến trước đối thủ ngang cơ ở quốc tế."})
    if is_igl:
        strengths.append({"title": "Năng lực chỉ huy IGL hiếm có", "detail": f"Đảm nhận call chiến thuật và có tuổi nghề bền tới tuổi {ret_limit - 1}–{ret_limit}, cực khó thay thế trên thị trường."})
    if is_flex:
        strengths.append({"title": "Đa năng tuyệt đối (Flex)", "detail": "Cho phép HLV và ban quản lý xoay chuyển đội hình mượt mà mà không sợ bị bóp nghẹt bởi meta."})
    if ch_t + ms_t + eg_t >= 1:
        strengths.append({"title": "Bản lĩnh nhà vô địch quốc tế", "detail": f"Sở hữu tổng cộng {ch_t + ms_t + eg_t} danh hiệu quốc tế ({ch_t} Champions, {ms_t} Masters, {eg_t} EWC/Gauntlet)."})
    if mvp_camp >= 2 or svp_camp >= 2:
        strengths.append({"title": "Khả năng gánh team trực quan", "detail": f"Đã giành {mvp_camp} Match MVP và {svp_camp} SVP (MVP bại trận) trong chiến dịch — thường xuyên là người bắn tốt nhất đội."})
    if w_poty + w_t3 + w_t10 >= 1:
        strengths.append({"title": "Tầm vóc Top 10 Thế giới", "detail": f"Từng góp mặt trong bảng vinh danh HLTV-style Top 10 Thế giới ({w_poty + w_t3 + w_t10} lần)."})
    if total_matches >= 6 and overall_wr >= 60.0:
        strengths.append({"title": f"Tỷ lệ thắng ấn tượng ({overall_wr:.1f}%)", "detail": f"Đạt {career_summary.get('matches_won', 0)}W-{career_summary.get('matches_lost', 0)}L qua {total_matches} trận chính thức."})
    if status == "active" and delta_pct <= -12:
        strengths.append({"title": "Hợp đồng sinh lời cao (Bargain)", "detail": f"Lương hiện tại ${sal}K/năm thấp hơn giá thị trường (${mkt}K) tới ${abs(delta_k)}K/năm."})
    if age <= 20 and b >= 1:
        strengths.append({"title": "Biên độ phát triển lớn", "detail": f"Mới {age} tuổi nhưng đã đạt +{b} và tích lũy {gp}/{gth} ⭐ Thưởng Ảo."})
    if len(strengths) == 0:
        strengths.append({"title": "Tiềm năng thích nghi hệ thống", "detail": f"Đang thi đấu ở vai trò {role} tại {reg_upper or 'VCT'}, còn nhiều dư địa tích lũy kinh nghiệm và Thưởng Ảo."})

    # Weaknesses
    if status != "retired" and ret_next_pct >= 20:
        weaknesses.append({"title": f"Rủi ro tuổi tác / giải nghệ ({ret_next_pct}%)", "detail": f"Ở tuổi {age} ({'IGL' if is_igl else 'Non-IGL'}), xác suất treo chuột cuối mùa tới là {ret_next_pct}%."})
    elif status != "retired" and age >= 26 and not is_igl:
        weaknesses.append({"title": "Đứng trước ngưỡng chững thể chất", "detail": "Tuyển thủ Non-IGL thường bắt đầu tụt phong độ và tăng mạnh tỷ lệ giải nghệ từ mốc 27 tuổi trở đi."})
    if wp >= 1 and b > 0:
        weaknesses.append({"title": f"Cảnh báo phong độ ({wp}/{wth} ⚠️)", "detail": "Đang tích lũy điểm cảnh cáo; nếu tiếp tục sa sút có nguy cơ bị hạ bậc Bonus."})
    if status == "active" and delta_pct >= 18:
        weaknesses.append({"title": f"Định giá lương hơi cao ({delta_pct:+.1f}%)", "detail": f"CLB chi ${sal}K/năm so với mức thị trường ${mkt}K/năm — khó thanh lý hoặc gia hạn nếu đội cần giảm quỹ lương."})
    if is_expiring and status == "active":
        weaknesses.append({"title": "Hợp đồng sắp đáo hạn", "detail": f"Sẽ hết hạn sau mùa {current_year}; có nguy cơ mất trắng sang đối thủ nếu không sớm gia hạn."})
    if finals_total >= 2 and finals_conv < 40.0:
        weaknesses.append({"title": f"Duyên chung kết chưa cao ({finals_won}/{finals_total})", "detail": f"Tỷ lệ chuyển hóa trận chung kết thành cúp mới đạt {finals_conv:.1f}%, cần cải thiện bản lĩnh chốt hạ."})
    if intl["tournaments"] >= 2 and intl["win_rate"] < 42.0:
        weaknesses.append({"title": f"Hụt hơi tại sân chơi quốc tế ({intl['win_rate']:.1f}% WR)", "detail": f"Chỉ đạt {intl['wins']}W-{intl['losses']}L khi đối đầu các đại diện mạnh nhất thế giới."})
    if b == 0 and slot == "starter" and status == "active":
        weaknesses.append({"title": "Chưa tạo ra chênh lệch cá nhân (+0)", "detail": "Đang đóng vai trò tròn vai ở đội hình chính; cần danh hiệu hoặc chuỗi trận đột phá để bứt lên +1/+2."})
    if b <= 1 and not is_flex and not is_igl:
        weaknesses.append({"title": "Bộ tướng / vai trò chuyên biệt", "detail": f"Chủ yếu gắn bó với {role}{f' / {sec_role}' if sec_role else ''}, dễ bị hạn chế khi meta dịch chuyển."})
    if status == "active" and slot == "bench":
        weaknesses.append({"title": "Thiếu cơ hội cọ xát chính thức", "detail": "Đang ngồi ghế dự bị nên tốc độ tăng trưởng kinh nghiệm và cơ hội giành danh hiệu bị chững lại."})
    if len(weaknesses) == 0:
        weaknesses.append({"title": "Cần duy trì sự ổn định đỉnh cao", "detail": "Chưa lộ điểm yếu rõ ràng, thách thức lớn nhất là giữ vững khát khao trước áp lực bảo vệ danh hiệu."})

    # 6. Outlook Tags
    outlook_tags: List[Dict[str, str]] = [{"label": f"{archetype['icon']} {archetype['title']}", "color": archetype["color"]}]
    if is_igl:
        outlook_tags.append({"label": "🎖️ IGL", "color": "#c084fc"})
    if is_flex:
        outlook_tags.append({"label": "✨ Flex", "color": "#fbbf24"})
    if acc_pct >= 20:
        outlook_tags.append({"label": f"🏆 Di sản +{acc_pct}%", "color": "#fde047"})
    if status == "active" and is_expiring:
        outlook_tags.append({"label": "⏰ Hết hạn cuối mùa", "color": "#fb923c"})
    elif status == "active" and delta_pct <= -15:
        outlook_tags.append({"label": "💎 Hợp đồng hời", "color": "#34d399"})
    elif status == "active" and delta_pct >= 18:
        outlook_tags.append({"label": "💸 Lương cao", "color": "#f87171"})
    if status != "retired" and ret_next_pct >= 25:
        outlook_tags.append({"label": f"⚠️ {ret_next_pct:.0f}% nghỉ mùa sau", "color": "#fb7185"})

    # 7. Four Structured Multi-Angle Scouting Paragraphs
    role_desc = (
        f"thi đấu đa năng ở vai trò Flex" + (f" (từng đảm nhiệm {sec_role})" if sec_role else "")
        if is_flex
        else f"chuyên trách vai trò {role}" + (f" (có thể xoay sang {sec_role})" if sec_role else "")
    )
    igl_clause = (
        f" Đồng thời giữ trọng trách IGL — bộ não điều phối macro và kêu gọi chiến thuật trực tiếp trên máy chủ."
        if is_igl
        else ""
    )
    club_clause = ""
    if status == "active" and club_name:
        club_context_flag = int(club_context.get("global_rank") or 0) if club_context else 0
        rk_txt = f" (Hạng #{club_context_flag} Thế giới)" if club_context_flag > 0 else ""
        club_clause = f" Hiện đang phục vụ trong màu áo {club_name}{rk_txt} ở vị trí {'đội hình chính' if slot == 'starter' else 'dự bị'}."
        if club_context and club_context.get("is_star_player"):
            club_clause += " Đây chính là ngôi sao số 1 về chỉ số trong đội hình."
    elif status == "free_agent":
        club_clause = " Hiện đang là Tuyển thủ Tự do và nằm trong tầm ngắm của nhiều tổ chức cần nâng cấp đội hình."
    else:
        club_clause = f" Đã treo chuột giải nghệ năm {p_dict.get('retired_year') or current_year}."

    sec_role_body = (
        f"{ign} ({nat_name}, {age} tuổi, debut {debut_yr}) {role_desc}, sở hữu chỉ số cá nhân +{b}/5 (đỉnh cao +{peak_b}/5).{igl_clause}{club_clause} "
        f"Xét tổng thể, tuyển thủ được xếp hạng {gm['grade']} ({overall_score}/99 — {gm['label']}) theo mẫu hình \"{archetype['title']}\"."
    )

    if starter_events > 0:
        intl_txt = (
            f"Trên sân khấu quốc tế, {ign} đã dự {intl['tournaments']} giải với thành tích {intl['wins']}W-{intl['losses']}L ({intl['win_rate']:.1f}% WR, {intl['titles']} chức vô địch"
            + (f", đỉnh cao {intl['best_label']}" if intl["best_label"] != "—" else "")
            + "). "
            if intl["tournaments"] > 0
            else "Tuyển thủ chưa có lần xuất hiện chính thức nào ở giải quốc tế trong chiến dịch này. "
        )
        dom_txt = (
            f"Ở mặt trận quốc nội, thành tích là {dom['wins']}W-{dom['losses']}L ({dom['win_rate']:.1f}% WR qua {dom['tournaments']} giải, {dom['titles']} cúp)."
            if dom["tournaments"] > 0
            else ""
        )
        best_yr_txt = (
            f" Mùa giải bùng nổ nhất là năm {best_year_out['year']} ({best_year_out['wins']}W-{best_year_out['losses']}L, {best_year_out['titles']} cúp, tốt nhất: {best_year_out['best_label']})."
            if best_year_out
            else ""
        )
        aw_txt = f" Các danh hiệu cá nhân nổi bật: {', '.join(award_highlights[:4])}." if award_highlights else ""
        sec_career_body = (
            f"Trải qua {starter_events} giải đấu chính thức và {len(team_history)} chặng CLB, {ign} ghi dấu {career_summary.get('matches_won', 0)}W-{career_summary.get('matches_lost', 0)}L "
            f"({overall_wr:.1f}% WR), tỷ lệ lọt Top 4 đạt {top4_rate:.1f}% và chuyển hóa chung kết {finals_won}/{finals_total} ({finals_conv:.1f}%). "
            f"Đóng góp cá nhân thể hiện qua {mvp_camp} Match MVP và {svp_camp} SVP. {intl_txt}{dom_txt}{best_yr_txt}{aw_txt}"
        )
    else:
        acc_note = f" Trước chiến dịch này, hồ sơ VCT thực tế ghi nhận: {', '.join(acc_reasons[:4])}." if acc_reasons else ""
        sec_career_body = (
            f"{ign} chưa ra sân ở giải đấu chính thức nào trong dữ liệu chiến dịch hiện tại (mới tích lũy {seasons} mùa kinh nghiệm)."
            f"{acc_note} Các mùa giải tới sẽ là thước đo thực tế cho khả năng chịu áp lực ở sân khấu lớn."
        )

    sec_econ_body = contract_summary + (
        f" Rủi ro biến động hợp đồng: {renewal_risk}."
        if status == "active"
        else ""
    )

    if status == "retired":
        sec_future_body = f"Sự nghiệp thi đấu chuyên nghiệp đã khép lại với tổng tiền thưởng ước tính {career_summary.get('approx_winnings_display', '$0')} và {career_summary.get('total_titles', 0)} danh hiệu chính thức."
    else:
        gp_txt = (
            f"Đang đạt trần sức mạnh (+5)."
            if b >= 5
            else f"Tiến độ Thưởng Ảo hiện đạt {gp}/{gth}⭐, trong khi cảnh báo phong độ ở mức {wp}/{wth}⚠️."
        )
        sec_future_body = (
            f"Về đường cong tuổi nghề: đang ở giai đoạn \"{stage_label}\" ({age} tuổi). {age_advice} "
            f"{gp_txt} "
            + (
                f"Năm {current_year} tới thời điểm này: {cur_season_out['wins']}W-{cur_season_out['losses']}L qua {cur_season_out['tournaments']} giải ({cur_season_out['best_label']})."
                if cur_season_out["tournaments"] > 0
                else f"Chưa hoàn thành giải đấu nào trong năm {current_year}."
            )
        )

    scouting_sections = [
        {"key": "role_style", "title": "Vai Trò, Phong Cách & Đẳng Cấp Hiện Tại", "icon": "🎯", "body": sec_role_body},
        {"key": "career_peak", "title": "Hành Trình Thi Đấu, Quốc Tế vs Quốc Nội & Đỉnh Cao", "icon": "🏆", "body": sec_career_body},
        {"key": "contract_economy", "title": "Định Giá Thị Trường, Lương & Rủi Ro Hợp Đồng", "icon": "💰", "body": sec_econ_body},
        {"key": "future_projection", "title": "Đường Cong Tuổi Tác & Dự Báo Mùa Tới", "icon": "🔮", "body": sec_future_body},
    ]

    # Upgraded Auto Bio (concise 2-sentence headline)
    if status == "retired":
        status_phrase = f"Đã giải nghệ năm {p_dict.get('retired_year') or ''} ở tuổi {age}"
    elif status == "free_agent":
        status_phrase = f"Hiện là Tuyển thủ Tự do (định giá ~${mkt}K/năm)"
    else:
        slot_lbl = "Đội hình chính" if slot == "starter" else "Dự bị"
        status_phrase = f"Đang khoác áo {club_name} ({slot_lbl}, ${sal}K/năm)"

    intl_titles_all = int(career_summary.get("intl_titles") or 0)
    total_titles_all = int(career_summary.get("total_titles") or 0)
    if intl_titles_all >= 2:
        peak_phrase = f"Huyền thoại với {intl_titles_all} cúp Quốc tế và {mvp_camp} Match MVP"
    elif total_titles_all >= 1:
        peak_phrase = f"Nhà vô địch ({total_titles_all} cúp, {overall_wr:.1f}% WR)"
    elif starter_events > 0:
        peak_phrase = f"Đã chinh chiến {starter_events} giải ({overall_wr:.1f}% WR)"
    else:
        peak_phrase = "Đang trên hành trình khẳng định tên tuổi tại VCT"

    auto_bio = (
        f"[{gm['grade']} · {archetype['title']}] {ign} ({nat_name}, {age} tuổi) — "
        f"{'IGL / ' if is_igl else ''}{'Flex' if is_flex else role}. {status_phrase}. {peak_phrase}."
    )

    return {
        "auto_bio": auto_bio,
        "evaluation": {
            "overall_score": overall_score,
            "grade": gm["grade"],
            "grade_label": gm["label"],
            "grade_color": gm["color"],
            "grade_bg": gm["bg"],
            "grade_border": gm["border"],
            "archetype": archetype,
            "radar_metrics": radar_metrics,
            "career_splits": career_splits,
            "age_outlook": age_outlook,
            "contract_analysis": contract_analysis,
            "strengths": strengths[:5],
            "weaknesses": weaknesses[:4],
            "outlook_tags": outlook_tags[:6],
            "scouting_sections": scouting_sections,
            "detailed_report": " ".join(s["body"] for s in scouting_sections),
        },
    }


def build_team_scouting_dossier(
    club_dict: Dict[str, Any],
    rankings: Dict[str, Any],
    trophy_cabinet: Dict[str, Any],
    career_stats: Dict[str, Any],
    placements: List[Any],
    starters_list: List[Dict[str, Any]],
    bench_list: List[Dict[str, Any]],
    roster_metrics: Dict[str, Any],
    finances_block: Dict[str, Any],
    storylines: List[Dict[str, Any]],
    recent_matches: List[Dict[str, Any]],
    dna_info: Dict[str, str],
    win_streak: int,
    form_modifier: int,
    base_rating: int,
    effective_rating: int,
    ovr_rating: float,
    current_year: int,
) -> Dict[str, Any]:
    """Compute a deep, player-aware, finance-aware Team Scouting Dossier.

    Preserves all existing `evaluation` keys (`firepower`, `strategy`, `clutch`,
    `consistency`, `overall_grade`, `team_dna`, `playstyle`, `tempo`, `win_streak`,
    `form_modifier`, `scouting_report`) while adding structured sections, splits,
    squad composition diagnostics, strengths/weaknesses, and 6 explained bars.
    """
    name = club_dict.get("name") or "CLB"
    code = club_dict.get("short_code") or ""
    reg_upper = (rankings.get("region_slug") or club_dict.get("region_slug") or "").upper()
    tier_info = rankings.get("tier") or {}
    g_rank = int(rankings.get("global_rank") or 1)
    r_rank = int(rankings.get("regional_rank") or 1)
    g_elo = float(rankings.get("global_elo") or 1500.0)
    is_partner = bool(roster_metrics.get("is_partner"))

    ch_t = int(trophy_cabinet.get("champions_titles") or 0)
    ms_t = int(trophy_cabinet.get("masters_titles") or 0)
    gnt_t = int(trophy_cabinet.get("gauntlet_titles") or 0)
    ewc_t = int(trophy_cabinet.get("ewc_titles") or 0)
    reg_t = int(trophy_cabinet.get("regional_titles") or 0)
    total_t = int(trophy_cabinet.get("total_titles") or 0)
    ru = int(trophy_cabinet.get("runners_up") or 0)
    total_finals = int(trophy_cabinet.get("total_finals") or (total_t + ru))
    overall_wr = float(career_stats.get("win_rate") or 0.0)
    total_matches = int(career_stats.get("total_matches") or 0)

    # 1. Tournament Splits (Domestic vs Intl, Finals Conversion, Best/Current Season, Drought)
    dom = {"tournaments": 0, "wins": 0, "losses": 0, "titles": 0, "runners_up": 0}
    intl = {"tournaments": 0, "wins": 0, "losses": 0, "titles": 0, "runners_up": 0}
    by_year: Dict[int, Dict[str, Any]] = {}
    top4_cnt = 0
    latest_title_yr: Optional[int] = None

    for pl in placements:
        is_i = pl.stage_key in INTL_STAGE_KEYS
        bkt = intl if is_i else dom
        w = int(pl.matches_won or 0)
        l = int(pl.matches_lost or 0)
        rk = int(pl.rank or 999)
        yr = int(pl.year or current_year)
        bkt["tournaments"] += 1
        bkt["wins"] += w
        bkt["losses"] += l
        if rk == 1:
            bkt["titles"] += 1
            if latest_title_yr is None or yr > latest_title_yr:
                latest_title_yr = yr
        elif rk == 2:
            bkt["runners_up"] += 1
        if rk <= 4:
            top4_cnt += 1

        yb = by_year.setdefault(yr, {
            "year": yr, "tournaments": 0, "wins": 0, "losses": 0, "titles": 0,
            "best_rank": 999, "best_label": "—",
        })
        yb["tournaments"] += 1
        yb["wins"] += w
        yb["losses"] += l
        if rk == 1:
            yb["titles"] += 1
        if rk < yb["best_rank"]:
            yb["best_rank"] = rk
            yb["best_label"] = f"{pl.rank_display} · {pl.tournament_name}"

    for bkt in (dom, intl):
        tm = bkt["wins"] + bkt["losses"]
        bkt["matches"] = tm
        bkt["win_rate"] = round((bkt["wins"] / tm) * 100.0, 1) if tm > 0 else 0.0

    finals_conv = round((total_t / total_finals) * 100.0, 1) if total_finals > 0 else 0.0
    top4_rate = round((top4_cnt / len(placements)) * 100.0, 1) if placements else 0.0
    drought_yrs = (current_year - latest_title_yr) if latest_title_yr is not None else None

    best_season = None
    for yr, yb in by_year.items():
        tm = yb["wins"] + yb["losses"]
        yb["win_rate"] = round((yb["wins"] / tm) * 100.0, 1) if tm > 0 else 0.0
        key = (yb["titles"], yb["win_rate"], yb["wins"], yr)
        if best_season is None or key > best_season[0]:
            best_season = (key, dict(yb))
    best_season_out = best_season[1] if best_season else None
    if best_season_out:
        best_season_out.pop("best_rank", None)

    cur_s = by_year.get(current_year)
    if cur_s:
        tm_c = cur_s["wins"] + cur_s["losses"]
        cur_season_out = {
            "year": current_year,
            "tournaments": cur_s["tournaments"],
            "wins": cur_s["wins"],
            "losses": cur_s["losses"],
            "win_rate": round((cur_s["wins"] / tm_c) * 100.0, 1) if tm_c > 0 else 0.0,
            "titles": cur_s["titles"],
            "best_label": cur_s["best_label"],
        }
    else:
        cur_season_out = {"year": current_year, "tournaments": 0, "wins": 0, "losses": 0, "win_rate": 0.0, "titles": 0, "best_label": "Chưa thi đấu"}

    # Recent 5 matches summary
    l5_w = 0
    l5_l = 0
    l5_opps: List[str] = []
    for rm in recent_matches[:5]:
        res = rm.get("result") or ""
        won = (res == "W") or bool(rm.get("is_winner")) or bool(rm.get("is_win"))
        if won:
            l5_w += 1
        else:
            l5_l += 1
        opp = rm.get("opponent_code") or (rm.get("opponent", {}).get("short_code") if isinstance(rm.get("opponent"), dict) else "") or ""
        if opp:
            l5_opps.append(f"{'W' if won else 'L'} {opp}")
    last_5_record = f"{l5_w}W - {l5_l}L" if recent_matches else "—"
    last_5_summary = ", ".join(l5_opps) if l5_opps else "Chưa có trận đấu gần đây"

    splits = {
        "domestic": dom,
        "international": intl,
        "finals_won": total_t,
        "finals_total": total_finals,
        "finals_conversion_pct": finals_conv,
        "top4_count": top4_cnt,
        "top4_rate_pct": top4_rate,
        "drought_years": drought_yrs,
        "best_season": best_season_out,
        "current_season": cur_season_out,
        "last_5_wins": l5_w,
        "last_5_losses": l5_l,
        "last_5_record": last_5_record,
        "last_5_summary": last_5_summary,
    }

    # 2. Roster Composition & Contract Health
    all_active = list(starters_list) + list(bench_list)
    starter_cnt = len(starters_list)
    bench_cnt = len(bench_list)
    ages_s = [int(p.get("age") or 20) for p in starters_list]
    avg_age = round(sum(ages_s) / len(ages_s), 1) if ages_s else 0.0
    min_age = min(ages_s) if ages_s else 0
    max_age = max(ages_s) if ages_s else 0
    bonuses_s = [int(p.get("bonus_rating") or 0) for p in starters_list]
    avg_bonus = round(sum(bonuses_s) / len(bonuses_s), 2) if bonuses_s else 0.0
    flex_cnt = sum(1 for p in starters_list if p.get("is_flex") or p.get("primary_role") == "Flex")
    covered_roles = set()
    for p in starters_list:
        if p.get("is_flex") or p.get("primary_role") == "Flex":
            covered_roles.update(CORE_ROLES)
        else:
            if p.get("primary_role") in CORE_ROLES:
                covered_roles.add(p["primary_role"])
            if p.get("secondary_role") in CORE_ROLES:
                covered_roles.add(p["secondary_role"])
    missing_roles = [r for r in CORE_ROLES if r not in covered_roles]

    star_p = None
    if starters_list:
        top_p = max(
            starters_list,
            key=lambda x: (int(x.get("bonus_rating") or 0), int(x.get("accolade_bonus_pct") or 0), int(x.get("salary") or 0)),
        )
        star_p = {
            "id": top_p.get("id"),
            "ign": top_p.get("ign"),
            "bonus_rating": int(top_p.get("bonus_rating") or 0),
            "age": int(top_p.get("age") or 20),
            "primary_role": "Flex" if top_p.get("is_flex") else (top_p.get("primary_role") or ""),
            "salary": int(top_p.get("salary") or 0),
            "accolade_bonus_pct": int(top_p.get("accolade_bonus_pct") or 0),
        }

    igl_raw = next((p for p in starters_list if p.get("is_igl")), None)
    igl_p = None
    if igl_raw:
        igl_age = int(igl_raw.get("age") or 20)
        igl_ret = round(
            get_retirement_probability(igl_age + 1, int(igl_raw.get("seasons_played") or 0) + 1, "active", is_igl=True) * 100.0,
            1,
        )
        igl_p = {
            "id": igl_raw.get("id"),
            "ign": igl_raw.get("ign"),
            "age": igl_age,
            "bonus_rating": int(igl_raw.get("bonus_rating") or 0),
            "primary_role": "Flex" if igl_raw.get("is_flex") else (igl_raw.get("primary_role") or ""),
            "retirement_next_pct": igl_ret,
        }

    youngest_p = min(starters_list, key=lambda x: int(x.get("age") or 99)) if starters_list else None
    oldest_p = max(starters_list, key=lambda x: int(x.get("age") or 0)) if starters_list else None

    expiring_players = [
        {
            "id": p.get("id"),
            "ign": p.get("ign"),
            "age": int(p.get("age") or 20),
            "bonus_rating": int(p.get("bonus_rating") or 0),
            "salary": int(p.get("salary") or 0),
            "is_igl": bool(p.get("is_igl")),
        }
        for p in all_active
        if p.get("is_expiring")
    ]
    avg_contract_yrs = round(
        sum(int(p.get("years_remaining") or p.get("contract_years") or 1) for p in all_active) / len(all_active),
        1,
    ) if all_active else 0.0
    total_buyout_k = sum(int(p.get("buyout_fee") or 0) for p in all_active)
    accolade_stars = sum(1 for p in all_active if int(p.get("accolade_bonus_pct") or 0) > 0)

    deals_with_diff = []
    for p in all_active:
        ms = int(p.get("market_salary") or p.get("salary") or 60)
        sl = int(p.get("salary") or 60)
        deals_with_diff.append((sl - ms, p))
    best_deal = None
    worst_deal = None
    if deals_with_diff:
        min_d, bp = min(deals_with_diff, key=lambda x: x[0])
        if min_d <= -15:
            best_deal = {
                "id": bp.get("id"),
                "ign": bp.get("ign"),
                "salary": int(bp.get("salary") or 0),
                "market_salary": int(bp.get("market_salary") or 0),
                "delta_k": min_d,
                "label": bp.get("contract_value_label") or "💎 Siêu hời",
            }
        max_d, wp_obj = max(deals_with_diff, key=lambda x: x[0])
        if max_d >= 15:
            worst_deal = {
                "id": wp_obj.get("id"),
                "ign": wp_obj.get("ign"),
                "salary": int(wp_obj.get("salary") or 0),
                "market_salary": int(wp_obj.get("market_salary") or 0),
                "delta_k": max_d,
                "label": wp_obj.get("contract_value_label") or "⚠️ Trả cao",
            }

    pay = int(roster_metrics.get("payroll") or finances_block.get("payroll") or 0)
    cap = int(roster_metrics.get("salary_cap") or finances_block.get("salary_cap") or 1200)
    pay_pct = round((pay / max(1, cap)) * 100.0, 1)
    cap_space_k = cap - pay
    imp_cnt = int(roster_metrics.get("import_count") or 0)
    max_imp = int(roster_metrics.get("max_foreign") or 2)
    roles_ok = bool(roster_metrics.get("roles_ok"))
    p_bonus = int(roster_metrics.get("player_bonus") or 0)

    if avg_age == 0:
        age_profile_lbl = "Chưa có đội hình"
    elif avg_age <= 20.8:
        age_profile_lbl = "Rất trẻ & giàu tiềm năng"
    elif avg_age <= 23.2:
        age_profile_lbl = "Độ tuổi vàng (Prime)"
    elif avg_age <= 25.4:
        age_profile_lbl = "Kinh nghiệm cân bằng"
    else:
        age_profile_lbl = "Lớn tuổi — cần kế hoạch kế thừa"

    roster_analysis = {
        "starter_count": starter_cnt,
        "bench_count": bench_cnt,
        "avg_age": avg_age,
        "min_age": min_age,
        "max_age": max_age,
        "avg_bonus": avg_bonus,
        "flex_count": flex_cnt,
        "import_count": imp_cnt,
        "max_foreign": max_imp,
        "roles_ok": roles_ok,
        "missing_roles": missing_roles,
        "star_player": star_p,
        "igl_player": igl_p,
        "youngest_player": {"id": youngest_p["id"], "ign": youngest_p["ign"], "age": youngest_p["age"]} if youngest_p else None,
        "oldest_player": {"id": oldest_p["id"], "ign": oldest_p["ign"], "age": oldest_p["age"]} if oldest_p else None,
        "avg_contract_years": avg_contract_yrs,
        "expiring_players": expiring_players,
        "expiring_count": len(expiring_players),
        "payroll_k": pay,
        "salary_cap_k": cap,
        "payroll_pct": pay_pct,
        "cap_space_k": cap_space_k,
        "total_buyout_k": total_buyout_k,
        "accolade_stars": accolade_stars,
        "best_value_deal": best_deal,
        "worst_value_deal": worst_deal,
        "age_profile_label": age_profile_lbl,
    }

    # 3. Six Detailed Team Attributes (original 4 strictly kept in [60, 99] for backwards compat!)
    firepower = _clamp(effective_rating + 2, 60, 99)
    strategy = _clamp(ovr_rating * 0.98 + (1.5 if igl_p else -1.5) + (1.0 if flex_cnt >= 2 else 0), 60, 99)
    clutch = _clamp(
        75 + (win_streak * 2.5) + (ch_t * 5) + ((ms_t + gnt_t) * 2.5) + (ewc_t * 1.5),
        60,
        99,
    )
    consistency = _clamp(
        84 - abs(form_modifier) * 2 + (overall_wr - 50.0) * 0.22 + (3 if bench_cnt >= 1 else 0),
        60,
        99,
    )
    depth = _clamp(
        60
        + min(18, bench_cnt * 10)
        + min(12, flex_cnt * 5)
        + (5 if roles_ok else -6)
        + (4 if igl_p else -4)
        - min(10, len(expiring_players) * 2.2),
        50,
        99,
    )
    o_tier = int(finances_block.get("owner_tier") or 2)
    m_rat = int(finances_block.get("media_rating") or 65)
    c_res = int(finances_block.get("cash_reserve") or 0)
    def_yrs = int(finances_block.get("consecutive_deficit_years") or 0)
    fin_score = _clamp(
        48
        + o_tier * 8.5
        + (m_rat - 50) * 0.25
        + min(14, max(-10, c_res / 180.0))
        - def_yrs * 7
        - (6 if pay > cap else 0),
        45,
        99,
    )

    fp_note = f"Gốc {base_rating} + Tuyển thủ +{p_bonus} (TB +{avg_bonus:.1f}/người) + Form {form_modifier:+d} = {effective_rating}"
    igl_note_txt = "IGL " + igl_p["ign"] + " (" + str(igl_p["age"]) + "t)" if igl_p else "Chưa có IGL"
    roles_note_txt = "Đủ 4 role" if roles_ok else "Thiếu: " + ", ".join(missing_roles)
    st_note = f"Rating {ovr_rating:.1f} · {igl_note_txt} · {flex_cnt} Flex · {roles_note_txt}"
    cl_note = f"{ch_t}Ch/{ms_t}M/{gnt_t}Gnt/{ewc_t}EWC · CK {total_t}/{total_finals} ({finals_conv:.0f}%) · Chuỗi {win_streak:+d}"
    co_note = (
        f"WR {overall_wr:.1f}% ({total_matches} trận) · Top 4: {top4_rate:.0f}% · Form {form_modifier:+d}"
        if total_matches > 0
        else f"Chưa đủ trận trong chiến dịch · Form {form_modifier:+d}"
    )
    dp_note = f"{starter_cnt} chính + {bench_cnt} dự bị · {flex_cnt} Flex · {len(expiring_players)} HĐ sắp hết hạn"
    fn_note = f"Chủ T{o_tier} · Dự trữ ${c_res}K · Media {m_rat}/99 · Quỹ lương {pay_pct:.0f}%"

    attribute_details = [
        {"key": "firepower", "label": "Hỏa lực giao tranh", "icon": "🎯", "score": firepower, "color": "#f87171", "note": fp_note},
        {"key": "strategy", "label": "Chiến thuật & Điều phối", "icon": "🧠", "score": strategy, "color": "#38bdf8", "note": st_note},
        {"key": "clutch", "label": "Bản lĩnh giải lớn", "icon": "🔥", "score": clutch, "color": "#fbbf24", "note": cl_note},
        {"key": "consistency", "label": "Độ ổn định phong độ", "icon": "🛡️", "score": consistency, "color": "#4ade80", "note": co_note},
        {"key": "depth", "label": "Chiều sâu & Bền vững", "icon": "🧩", "score": depth, "color": "#a78bfa", "note": dp_note},
        {"key": "finances", "label": "Tiềm lực tài chính", "icon": "🏦", "score": fin_score, "color": "#34d399", "note": fn_note},
    ]

    overall_score = _clamp(
        firepower * 0.28 + strategy * 0.20 + clutch * 0.17 + consistency * 0.15 + depth * 0.10 + fin_score * 0.10,
        50,
        99,
    )

    # 4. Competitive Window Verdict
    intl_t_cnt = ch_t + ms_t + gnt_t + ewc_t
    if g_rank <= 5 and (intl_t_cnt >= 2 or tier_info.get("tier") == "S+"):
        window = {"code": "dynasty", "label": "Triều Đại Thống Trị", "icon": "👑", "color": "#fde047", "bg": "rgba(234,179,8,0.18)", "description": "Cửa sổ vô địch mở rộng tối đa — mục tiêu bắt buộc là thâu tóm mọi giải quốc tế lớn."}
    elif g_rank <= 12 or tier_info.get("tier") in ("S+", "S"):
        window = {"code": "contender", "label": "Ứng Cử Viên Vô Địch", "icon": "🔥", "color": "#fbbf24", "bg": "rgba(245,158,11,0.16)", "description": "Đủ thực lực đánh sòng phẳng với bất kỳ siêu cường nào ở Masters, EWC và Champions."}
    elif r_rank <= 4 or (intl["tournaments"] >= 1 and g_rank <= 24):
        window = {"code": "dark_horse", "label": "Thế Lực Khu Vực / Ngựa Ô", "icon": "⚡", "color": "#38bdf8", "bg": "rgba(56,189,248,0.16)", "description": "Đủ sức tranh vé quốc tế thường xuyên và gây địa chấn nếu đạt đỉnh phong độ đúng giải."}
    elif def_yrs >= 2 or c_res < 150:
        window = {"code": "financial_squeeze", "label": "Áp Lực Tài Chính & Tái Cấu Trúc", "icon": "⚠️", "color": "#fb7185", "bg": "rgba(251,113,133,0.15)", "description": "Cần cân đối quỹ lương, săn hợp đồng hời và kiếm tiền thưởng để thoát khỏi vòng xoáy thâm hụt."}
    elif avg_age > 0 and avg_age <= 21.2 and g_rank > 20:
        window = {"code": "rising_rebuild", "label": "Tái Thiết Trẻ Hóa", "icon": "🌱", "color": "#4ade80", "bg": "rgba(74,222,128,0.15)", "description": "Ưu tiên tích lũy kinh nghiệm và nuôi nấng nòng cốt trẻ cho chu kỳ bùng nổ 1–2 mùa tới."}
    elif g_rank <= 40:
        window = {"code": "mid_table", "label": "Cạnh Tranh Tầm Trung", "icon": "⚖️", "color": "#94a3b8", "bg": "rgba(148,163,184,0.16)", "description": "Có bộ khung ổn định nhưng còn thiếu 1–2 mảnh ghép tạo đột biến để bứt lên nhóm đầu."}
    else:
        window = {"code": "rebuilding", "label": "Chu Kỳ Tái Thiết", "icon": "🛠️", "color": "#fb923c", "bg": "rgba(251,146,60,0.15)", "description": "Khoảng cách với nhóm top còn lớn — cần nâng cấp đồng bộ từ IGL, hỏa lực tới nền tảng thương mại."}

    # 5. Concrete Strengths & Weaknesses
    strengths: List[Dict[str, str]] = []
    weaknesses: List[Dict[str, str]] = []

    if star_p and star_p["bonus_rating"] >= 3:
        strengths.append({
            "title": f"Ngôi sao đầu tàu {star_p['ign']} (+{star_p['bonus_rating']})",
            "detail": f"Chơi {star_p['primary_role']}, tuổi {star_p['age']} — là điểm nổ lớn nhất kéo trần sức mạnh cho {code}.",
        })
    if igl_p and igl_p["bonus_rating"] >= 2:
        strengths.append({
            "title": f"Chỉ huy đáng tin cậy: {igl_p['ign']} (IGL)",
            "detail": f"Vừa giữ được sức bắn (+{igl_p['bonus_rating']}) vừa điều phối lối chơi ổn định ở tuổi {igl_p['age']}.",
        })
    if flex_cnt >= 2:
        strengths.append({"title": f"Đội hình siêu linh hoạt ({flex_cnt} Flex)", "detail": "Thoải mái sáng tạo đội hình dị và xoay chuyển meta trước mọi đối thủ."})
    if intl_t_cnt >= 1:
        strengths.append({"title": f"Bản lĩnh vô địch quốc tế ({intl_t_cnt} cúp)", "detail": f"Đã khẳng định vị thế trên sân khấu lớn ({ch_t} Champions, {ms_t} Masters, {gnt_t} Gauntlet, {ewc_t} EWC)."})
    if win_streak >= 3:
        strengths.append({"title": f"Phong độ hủy diệt (Chuỗi {win_streak} trận thắng)", "detail": f"Tinh thần và sự tự tin đang lên cực cao (+{form_modifier} Form Boost)."})
    if o_tier >= 3 or c_res >= 1400:
        strengths.append({"title": f"Hậu thuẫn tài chính vững ({finances_block.get('owner_badge', f'T{o_tier}')})", "detail": f"Quỹ dự trữ ${c_res}K, gồng lỗ tối đa -${finances_block.get('loss_tolerance_k', 0)}K/mùa và Media {m_rat}/99."})
    if best_deal:
        strengths.append({"title": f"Hợp đồng siêu hời: {best_deal['ign']}", "detail": f"Lương ${best_deal['salary']}K/năm thấp hơn giá thị trường (${best_deal['market_salary']}K) tới ${abs(best_deal['delta_k'])}K."})
    if dom["tournaments"] >= 2 and dom["win_rate"] >= 62.0:
        strengths.append({"title": f"Thống trị quốc nội ({dom['win_rate']:.1f}% WR)", "detail": f"Giành {dom['wins']}W-{dom['losses']}L tại khu vực {reg_upper}."})
    if len(strengths) == 0:
        strengths.append({"title": "Nền tảng thi đấu đang định hình", "detail": f"Đội hình hiện có tuổi TB {avg_age} với điểm mạnh ở lối chơi \"{dna_info.get('style', 'Balanced')}\"."})

    if not roles_ok:
        weaknesses.append({"title": "Cấu trúc role chưa cân bằng", "detail": f"Đang thiếu vai trò bắt buộc: {', '.join(missing_roles)} — có nguy cơ bị phạt sức mạnh và bế tắc chiến thuật."})
    if not igl_p:
        weaknesses.append({"title": "Chưa có IGL chính thức trên sân", "detail": "Đội hình thiếu bộ não kêu gọi chiến thuật nên dễ rối nhịp trong các round đấu căng thẳng."})
    if bench_cnt == 0 and starter_cnt > 0:
        weaknesses.append({"title": "Không có tuyển thủ dự bị (Depth mỏng)", "detail": "Hụt phương án thay thế khi sa sút phong độ, hết hạn hợp đồng hoặc gặp biến động chuyển nhượng."})
    if len(expiring_players) >= 2:
        names_exp = ", ".join(p["ign"] for p in expiring_players[:4])
        weaknesses.append({"title": f"Biến động nhân sự lớn ({len(expiring_players)} HĐ hết hạn)", "detail": f"Nhóm sắp đáo hạn cuối mùa {current_year}: {names_exp}. Cần sớm gia hạn nếu muốn giữ bộ khung."})
    if pay > cap:
        weaknesses.append({"title": f"Vượt trần quỹ lương (${pay}K / ${cap}K)", "detail": f"Đang lạm phát {pay_pct:.0f}% so với giới hạn an toàn, hạn chế hoàn toàn khả năng mua sao."})
    elif pay_pct >= 92:
        weaknesses.append({"title": f"Quỹ lương gần chạm trần ({pay_pct:.0f}%)", "detail": f"Chỉ còn trống ${cap_space_k}K — gần như không có dư địa tăng lương cho sao sắp hết hạn."})
    if worst_deal:
        weaknesses.append({"title": f"Gánh nặng lương: {worst_deal['ign']}", "detail": f"Đang trả ${worst_deal['salary']}K/năm cao hơn giá thị trường (${worst_deal['market_salary']}K) +${worst_deal['delta_k']}K."})
    if win_streak <= -3:
        weaknesses.append({"title": f"Khủng hoảng phong độ (Thua {abs(win_streak)} trận liên tiếp)", "detail": f"Bị áp lực tâm lý nặng ({form_modifier} Form Penalty), cần sớm chặn đà rơi."})
    if def_yrs >= 1 or c_res < 250:
        weaknesses.append({"title": "Rủi ro sức khỏe tài chính", "detail": f"Quỹ dự trữ ${c_res}K, số năm thâm hụt liên tiếp: {def_yrs}. Dễ bị ép bán trụ cột hoặc thu hẹp chi tiêu."})
    if intl["tournaments"] >= 2 and intl["win_rate"] < 42.0:
        weaknesses.append({"title": f"Yếu bóng vía tại đấu trường quốc tế ({intl['win_rate']:.1f}% WR)", "detail": f"Thành tích QT chỉ đạt {intl['wins']}W-{intl['losses']}L, chênh lệch rõ so với mặt bằng thế giới."})
    if total_finals >= 2 and finals_conv < 35.0:
        weaknesses.append({"title": f"Khả năng chốt hạ chung kết thấp ({total_t}/{total_finals})", "detail": f"Nhiều lần về nhì ({ru} Á quân) nhưng chưa chuyển hóa thành danh hiệu tương xứng."})
    if avg_age >= 25.5:
        weaknesses.append({"title": f"Đội hình đang già hóa (TB {avg_age}t)", "detail": "Cần tính toán nhân tố kế thừa ngay vì rủi ro giải nghệ tăng mạnh ở nhóm 27+."})
    if len(weaknesses) == 0:
        weaknesses.append({"title": "Áp lực duy trì đỉnh cao", "detail": "Cấu trúc đội hình tương đối toàn diện; đối thủ sẽ nghiên cứu rất kỹ mọi bài đánh của đội."})

    # 6. Outlook Tags
    outlook_tags: List[Dict[str, str]] = [{"label": f"{window['icon']} {window['label']}", "color": window["color"]}]
    if intl_t_cnt >= 2:
        outlook_tags.append({"label": f"👑 {intl_t_cnt} Cúp QT", "color": "#fde047"})
    elif total_t == 0 and len(placements) >= 3:
        outlook_tags.append({"label": "⏳ Chờ danh hiệu đầu tay", "color": "#94a3b8"})
    if o_tier == 4:
        outlook_tags.append({"label": "💸 Đại Gia Siêu Chủ", "color": "#c084fc"})
    elif is_partner:
        outlook_tags.append({"label": "⭐ Partner Franchise", "color": "#fbbf24"})
    if len(expiring_players) >= 2:
        outlook_tags.append({"label": f"⏰ {len(expiring_players)} HĐ đáo hạn", "color": "#fb923c"})
    if avg_age > 0 and avg_age <= 21.0:
        outlook_tags.append({"label": "🌱 Lõi Trẻ", "color": "#4ade80"})
    if win_streak >= 3:
        outlook_tags.append({"label": f"🔥 Chuỗi +{win_streak}", "color": "#4ade80"})
    elif win_streak <= -3:
        outlook_tags.append({"label": f"❄️ Chuỗi {win_streak}", "color": "#f87171"})

    # 7. Four Rich Multi-Angle Scouting Sections
    star_txt = (
        f" Đầu tàu hiện tại là {star_p['ign']} (+{star_p['bonus_rating']}, {star_p['primary_role']}, {star_p['age']}t)."
        if star_p
        else ""
    )
    igl_txt = (
        f" Nhạc trưởng IGL là {igl_p['ign']} ({igl_p['age']}t, +{igl_p['bonus_rating']}, rủi ro nghỉ mùa sau {igl_p['retirement_next_pct']}%)."
        if igl_p
        else " Đội chưa có tuyển thủ gắn cờ IGL chính thức trong đội hình xuất phát."
    )
    streak_txt = (
        f"Đang đạt chuỗi {win_streak} chiến thắng liên tiếp (hệ số Form {form_modifier:+d})."
        if win_streak >= 3
        else (
            f"Đang rơi vào chuỗi {abs(win_streak)} thất bại liên tiếp (hệ số Form {form_modifier:+d})."
            if win_streak <= -3
            else f"Phong độ hiện tại có hệ số Form {form_modifier:+d}."
        )
    )
    sec_1 = (
        f"{name} ({code}) hiện đứng #{g_rank} Thế giới và #{r_rank} khu vực {reg_upper} (Elo {g_elo:.1f}, Rating {ovr_rating:.1f}). "
        f"Sức mạnh thực chiến đạt {effective_rating} (Gốc {base_rating} + Tuyển thủ +{p_bonus} + Form {form_modifier:+d}), được phân loại ở cửa sổ \"{window['label']}\". "
        f"Lối chơi gắn với DNA \"{dna_info.get('dna', '')}\" (nhịp {dna_info.get('tempo', 'Adaptive')}). {streak_txt}"
    )

    exp_txt = (
        f" Có {len(expiring_players)} hợp đồng sắp hết hạn cuối mùa {current_year} ({', '.join(p['ign'] for p in expiring_players[:4])})."
        if expiring_players
        else " Toàn bộ hợp đồng trụ cột đều còn thời hạn an toàn."
    )
    deal_txt = ""
    if best_deal:
        deal_txt += f" Món hời tốt nhất: {best_deal['ign']} (rẻ hơn TT ${abs(best_deal['delta_k'])}K)."
    if worst_deal:
        deal_txt += f" Khoản lương cao cần theo dõi: {worst_deal['ign']} (đắt hơn TT +${worst_deal['delta_k']}K)."
    sec_2 = (
        f"Bộ khung gồm {starter_cnt} starter và {bench_cnt} dự bị, độ tuổi TB {avg_age} ({age_profile_lbl}), sử dụng {imp_cnt}/{max_imp} suất ngoại binh và {flex_cnt} tuyển thủ Flex."
        f"{star_txt}{igl_txt} Quỹ lương đang ở mức ${pay}K / ${cap}K ({pay_pct:.0f}% — còn trống ${cap_space_k}K), "
        f"thời hạn hợp đồng TB {avg_contract_yrs} năm, tổng giá trị buyout ${total_buyout_k}K.{exp_txt}{deal_txt}"
    )

    if placements:
        intl_res = (
            f"Quốc tế: {intl['tournaments']} giải, {intl['wins']}W-{intl['losses']}L ({intl['win_rate']:.1f}% WR, {intl_t_cnt} danh hiệu)."
            if intl["tournaments"] > 0
            else "Chưa tham dự giải đấu quốc tế nào trong dữ liệu chiến dịch."
        )
        drought_txt = (
            f" Lần gần nhất nâng cúp là năm {latest_title_yr} (cách đây {drought_yrs} mùa)."
            if latest_title_yr and drought_yrs and drought_yrs >= 1
            else (" Vừa bổ sung cúp ngay trong mùa hiện tại." if latest_title_yr == current_year else " Vẫn đang săn lùng chiếc cúp đầu tiên trong chiến dịch.")
        )
        best_s_txt = (
            f" Mùa rực rỡ nhất: {best_season_out['year']} ({best_season_out['wins']}W-{best_season_out['losses']}L, {best_season_out['titles']} cúp, tốt nhất: {best_season_out['best_label']})."
            if best_season_out
            else ""
        )
        sec_3 = (
            f"Xuyên suốt {len(placements)} giải đấu ({total_matches} trận), {code} đạt {career_stats.get('matches_won', 0)}W-{career_stats.get('matches_lost', 0)}L ({overall_wr:.1f}% WR), "
            f"vào Top 4 ở {top4_rate:.1f}% số giải và chuyển hóa chung kết {total_t}/{total_finals} ({finals_conv:.1f}%). "
            f"Đối nội: {dom['wins']}W-{dom['losses']}L ({dom['win_rate']:.1f}% WR, {reg_t} cúp). {intl_res} "
            f"5 trận gần nhất: {last_5_record} ({last_5_summary}).{drought_txt}{best_s_txt}"
        )
    else:
        sec_3 = f"{code} chưa hoàn thành giải đấu chính thức nào trong chiến dịch này. Mọi đánh giá thành tích tạm thời dựa trên thực lực đội hình, chỉ số Elo gốc ({g_elo:.1f}) và chiều sâu nhân sự."

    story_txt = (
        f" Biến động cốt truyện năm {current_year}: {storylines[0]['title']} — {storylines[0].get('headline', '')}."
        if storylines
        else ""
    )
    net_txt = ""
    l_rev = int(finances_block.get("last_revenue_k") or 0)
    l_exp = int(finances_block.get("last_expense_k") or 0)
    l_net = int(finances_block.get("last_net_k") or 0)
    if l_rev > 0 or l_exp > 0:
        net_sign = "+" if l_net >= 0 else "-"
        net_txt = f" Dòng tiền mùa trước: thu ${l_rev}K / chi ${l_exp}K (ròng {net_sign}${abs(l_net)}K)."
    sec_4 = (
        f"Tổ chức được hậu thuẫn bởi chủ sở hữu Tier-{o_tier} ({finances_block.get('owner_archetype', '')}), trạng thái tài chính \"{finances_block.get('status_label', 'Ổn định')}\". "
        f"Quỹ dự trữ hiện đạt ${c_res}K, sức chịu lỗ -${finances_block.get('loss_tolerance_k', 0)}K/mùa và chỉ số Media/Marketing {m_rat}/99.{net_txt}{story_txt} "
        f"Định hướng chiến lược: {window['description']}"
    )

    scouting_sections = [
        {"key": "strength_identity", "title": "Bản Sắc, Thực Lực & Hỏa Lực Hiện Tại", "icon": "⚡", "body": sec_1},
        {"key": "roster_contracts", "title": "Cơ Cấu Nhân Sự, IGL & Áp Lực Hợp Đồng", "icon": "👥", "body": sec_2},
        {"key": "results_big_match", "title": "Thành Tích Đối Nội vs Quốc Tế & Bản Lĩnh Chung Kết", "icon": "🏆", "body": sec_3},
        {"key": "finance_outlook", "title": "Tài Chính, Truyền Thông & Chiến Lược Mùa Tới", "icon": "🏦", "body": sec_4},
    ]

    return {
        "firepower": firepower,
        "strategy": strategy,
        "clutch": clutch,
        "consistency": consistency,
        "depth": depth,
        "finances_score": fin_score,
        "overall_score": overall_score,
        "overall_grade": tier_info.get("badge") or _grade_meta(overall_score)["grade"],
        "competitive_window": window,
        "attribute_details": attribute_details,
        "splits": splits,
        "roster_analysis": roster_analysis,
        "strengths": strengths[:5],
        "weaknesses": weaknesses[:4],
        "outlook_tags": outlook_tags[:6],
        "team_dna": dna_info.get("dna", "Dynamic Versatility & Team Coordination"),
        "playstyle": dna_info.get("style", "Balanced Combat"),
        "tempo": dna_info.get("tempo", "Adaptive"),
        "win_streak": win_streak,
        "form_modifier": form_modifier,
        "scouting_sections": scouting_sections,
        "scouting_report": " ".join(s["body"] for s in scouting_sections),
    }
