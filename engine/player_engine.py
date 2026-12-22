"""
engine/player_engine.py — Engine Thuần Toán học & Quy tắc Tuyển thủ VCT (Player System v2.0).

Bao gồm:
- Tính toán mức lương lũy tiến (+0..+5), Quỹ lương CLB (Salary Cap).
- Kiểm tra đội hình chuẩn 5 người phủ đủ 4 Role cốt lõi (Duelist, Initiator, Controller, Sentinel) + Flex.
- Chính sách Bản sắc Ngoại binh theo từng Quốc gia / Tiểu khu vực (tối đa 2 ngoại binh, KR/VN/BR/CN ưu tiên nội địa).
- Vòng đời Tuyển thủ: Tăng tuổi, Tiến hóa Role/Flex, Phát triển chỉ số [0..+5], Giải nghệ, và Comeback (35+ = 0.00000000001%).
- Bộ sinh Tân binh (Regen) & AI chuyển nhượng tự động điền đội hình hợp lệ.
"""

from __future__ import annotations
import math
import random
from typing import Dict, List, Any, Optional, Tuple

from engine.partnership import SUBREGION_METADATA, get_club_country_info
from engine.players_data import (
    CORE_ROLES,
    ALL_ROLES,
    SALARY_BY_BONUS,
    FLEX_SALARY_MULTIPLIER,
    BENCH_SALARY_MULTIPLIER,
    IGL_SALARY_MULTIPLIER,
    IMPORT_SALARY_MULTIPLIER,
    CONTRACT_TERM_MULTIPLIER,
    COUNTRY_SALARY_MULTIPLIER,
    CONTRACT_TYPES_META,
    SALARY_CAP_CONFIG,
    MAX_FOREIGN_STARTERS,
    MAX_STARTERS,
    MAX_BENCH,
    IMPORT_OPENNESS_BY_COUNTRY,
    CLUB_IMPORT_OPENNESS_OVERRIDES,
    COUNTRY_IGN_POOLS,
    IGN_SUFFIXES,
)


def clamp_bonus(val: Any) -> int:
    """Ép chỉ số cộng của tuyển thủ nằm gọn trong [0, 5] (không bao giờ âm)."""
    try:
        iv = int(val)
    except (ValueError, TypeError):
        iv = 0
    return max(0, min(5, iv))


def calculate_player_salary(bonus_rating: int, is_flex: bool = False, roster_slot: str = "starter") -> int:
    """Tính lương nền tham chiếu ($K/mùa) theo chỉ số cộng (+0..+5), trạng thái Flex và vai trò dự bị.
    (Giữ nguyên công thức nền cho tương thích ngược & bảng tham chiếu; hợp đồng động dùng calculate_dynamic_contract_offer.)
    """
    b = clamp_bonus(bonus_rating)
    base_sal = SALARY_BY_BONUS.get(b, 60)
    if is_flex:
        base_sal = round(base_sal * FLEX_SALARY_MULTIPLIER)
    if roster_slot == "bench":
        base_sal = round(base_sal * BENCH_SALARY_MULTIPLIER)
    return int(base_sal)


def get_contract_type_meta(contract_type: str) -> Dict[str, str]:
    key = str(contract_type or "standard")
    return dict(CONTRACT_TYPES_META.get(key, CONTRACT_TYPES_META["standard"]))


def _round_k5(val: float, minimum: int = 25, maximum: int = 850) -> int:
    return int(max(minimum, min(maximum, round(val / 5.0) * 5)))


_IGL_ROLE_PRIORITY_SCORE: Dict[str, float] = {
    "Initiator": 28.0,
    "Controller": 26.0,
    "Sentinel": 18.0,
    "Flex": 16.0,
    "Duelist": -22.0,
}


def pick_igl_successor(
    starters: List[Dict[str, Any]],
    club_tenure_map: Optional[Dict[int, int]] = None,
) -> tuple[Optional[Dict[str, Any]], str]:
    """Chọn 1 tuyển thủ trong đội hình chính lên kế vị băng đội trưởng IGL khi đội bị khuyết IGL.
    Kết hợp thực tế các yếu tố:
    - Ưu tiên role hỗ trợ / 'nô lệ' (Initiator, Controller > Sentinel, Flex >> Duelist)
    - Tuổi tác & số mùa kinh nghiệm thi đấu
    - Thâm niên gắn bó với CLB hiện tại (nếu có `club_tenure_map`)
    - Hạn chế ép siêu sao Duelist (+3..+5) gánh IGL trừ khi cả đội không còn lựa chọn nào khác
    """
    if not starters:
        return None, ""
    existing = next((s for s in starters if s.get("is_igl")), None)
    if existing:
        return existing, "Đội đã có sẵn IGL"

    t_map = club_tenure_map or {}
    scored: List[tuple[float, Dict[str, Any], str]] = []
    for p in starters:
        pid = p.get("id")
        role = str(p.get("primary_role") or "Initiator")
        sec = str(p.get("secondary_role") or "")
        is_flex = bool(p.get("is_flex") or role == "Flex")
        age = int(p.get("age") or 20)
        seasons = int(p.get("seasons_played") or 0)
        bonus = clamp_bonus(p.get("bonus_rating", 0))
        tenure = max(0, int(t_map.get(pid, 0) if pid is not None else 0))

        role_pts = _IGL_ROLE_PRIORITY_SCORE.get(role, 12.0)
        if is_flex and role != "Flex":
            role_pts += 4.0
        if sec in ("Initiator", "Controller"):
            role_pts += 5.0
        elif sec == "Sentinel":
            role_pts += 3.0

        age_pts = max(0.0, (age - 17) * 3.2)
        exp_pts = min(18.0, seasons * 2.5)
        ten_pts = min(15.0, tenure * 5.0)
        star_duelist_pen = -16.0 if (role == "Duelist" and bonus >= 3) else 0.0

        total = role_pts + age_pts + exp_pts + ten_pts + star_duelist_pen

        reasons = []
        if role in ("Initiator", "Controller"):
            reasons.append(f"role {role}")
        elif role == "Sentinel":
            reasons.append("role Sentinel")
        elif is_flex:
            reasons.append("vai trò Flex")
        else:
            reasons.append("giàu kinh nghiệm nhất đội")
        reasons.append(f"{age} tuổi")
        if tenure >= 1:
            reasons.append(f"gắn bó {tenure} mùa")
        elif seasons >= 3:
            reasons.append(f"{seasons} mùa VCT")
        reason_str = " · ".join(reasons)
        scored.append((total, p, reason_str))

    scored.sort(key=lambda x: (-x[0], -int(x[1].get("age") or 0), -int(x[1].get("seasons_played") or 0), str(x[1].get("ign") or "")))
    _, chosen, why = scored[0]
    return chosen, why


def roll_player_salary_factor(
    bonus_rating: int = 0,
    age: int = 20,
    is_real_life: bool = True,
    is_igl: bool = False,
    rng: random.Random | None = None,
) -> float:
    """Sinh hệ số sức hút cá nhân / thương hiệu (salary_factor) riêng biệt cho từng tuyển thủ
    để hai tuyển thủ cùng +2 vẫn có mức lương khác nhau rõ rệt ngoài đời.
    """
    r = rng or random
    b = clamp_bonus(bonus_rating)
    if b >= 4:
        base = r.uniform(0.98, 1.30)
    elif b == 3:
        base = r.uniform(0.92, 1.24)
    elif b == 2:
        base = r.uniform(0.86, 1.18)
    elif b == 1:
        base = r.uniform(0.84, 1.14)
    else:
        base = r.uniform(0.80, 1.06)

    if is_real_life and b >= 2:
        base += r.uniform(0.0, 0.05)
    if is_igl:
        base += r.uniform(0.01, 0.04)
    if age <= 19 and b <= 1:
        base -= r.uniform(0.0, 0.04)
    return round(max(0.78, min(1.36, base)), 3)


def choose_contract_years(
    bonus_rating: int,
    age: int,
    is_partner: bool = True,
    is_igl: bool = False,
    is_rookie: bool = False,
    staggered_initial: bool = False,
    rng: random.Random | None = None,
) -> int:
    """Chọn thời hạn hợp đồng thực tế: 1 năm, 2 năm hoặc 3 năm."""
    r = rng or random
    b = clamp_bonus(bonus_rating)
    roll = r.random()

    if staggered_initial:
        # Phân bổ so le ngay mùa đầu để tránh cả 96 CLB hết hạn đồng loạt cùng 1 năm
        if age >= 28 and not is_igl:
            return 1 if roll < 0.72 else 2
        if b >= 4 and is_partner:
            return 3 if roll < 0.45 else (2 if roll < 0.85 else 1)
        if age <= 20 and b >= 1:
            return 3 if roll < 0.34 else (2 if roll < 0.76 else 1)
        if not is_partner:
            return 1 if roll < 0.46 else (2 if roll < 0.88 else 3)
        return 1 if roll < 0.28 else (2 if roll < 0.72 else 3)

    if is_rookie:
        # Tân binh học viện thường ký 2-3 năm giá rẻ hoặc 1 năm thử việc
        return 3 if roll < 0.35 else (2 if roll < 0.80 else 1)
    if age >= 29 and not is_igl:
        return 1 if roll < 0.82 else 2
    if age >= 32 and is_igl:
        return 1 if roll < 0.78 else 2
    if b >= 4 and is_partner:
        return 3 if roll < 0.58 else (2 if roll < 0.90 else 1)
    if b == 3:
        return 3 if (is_partner and roll < 0.36) else (2 if roll < 0.82 else 1)
    if age <= 21 and b >= 1:
        return 3 if (is_partner and roll < 0.34) else (2 if roll < 0.80 else 1)
    if not is_partner:
        return 1 if roll < 0.52 else (2 if roll < 0.90 else 3)
    return 1 if roll < 0.30 else (2 if roll < 0.78 else 3)


def calculate_buyout_fee(
    salary: int,
    years_remaining: int,
    bonus_rating: int = 0,
    roster_slot: str = "starter",
    is_partner: bool = False,
    accolade_bonus_pct: int = 0,
) -> int:
    """Tính phí phá vỡ hợp đồng (Buyout Fee, $K) dựa trên tổng lương còn lại, giá trị ngôi sao & danh hiệu."""
    yrs = max(0, int(years_remaining or 0))
    if yrs <= 0 or roster_slot in ("free_agent", "retired"):
        return 0
    b = clamp_bonus(bonus_rating)
    sal = max(25, int(salary or 60))
    if roster_slot == "bench":
        mult = 0.42
    elif b >= 4:
        mult = 1.15 if is_partner else 0.95
    elif b == 3:
        mult = 0.95 if is_partner else 0.80
    elif b == 2:
        mult = 0.78 if is_partner else 0.65
    else:
        mult = 0.52
    prestige_mult = 1.0 + min(0.45, max(0, int(accolade_bonus_pct or 0)) * 0.005)
    return _round_k5(sal * yrs * mult * prestige_mult, minimum=20, maximum=6000)


def calculate_accolade_salary_breakdown(
    champions_titles: int = 0,
    masters_titles: int = 0,
    ewc_gauntlet_titles: int = 0,
    intl_runners_up: int = 0,
    regional_titles: int = 0,
    tournament_mvps: int = 0,
    mvp_count: int = 0,
    svp_count: int = 0,
    world_poty_count: int = 0,
    world_top3_count: int = 0,
    world_top10_count: int = 0,
    regional_role_1st: int = 0,
    regional_role_top3: int = 0,
    intl_titles: int = 0,
) -> Dict[str, Any]:
    """Tính hệ số thưởng giá trị hợp đồng dựa trên danh hiệu vô địch, MVP & giải thưởng cuối mùa
    (Top 10 Thế Giới HLTV-style + Top 3 Role/IGL khu vực).
    Tương thích ngược với tham số `intl_titles`.
    """
    ch = max(0, int(champions_titles or 0))
    mas = max(0, int(masters_titles or 0))
    eg = max(0, int(ewc_gauntlet_titles or 0))
    # Backward compat: if caller only supplied pooled intl_titles, treat as Masters-tier cups
    if intl_titles and (ch + mas + eg) == 0:
        mas = max(0, int(intl_titles))
    ru = max(0, int(intl_runners_up or 0))
    reg = max(0, int(regional_titles or 0))
    tmvp = max(0, int(tournament_mvps or 0))
    mvps = max(0, int(mvp_count or 0))
    svps = max(0, int(svp_count or 0))
    poty = max(0, int(world_poty_count or 0))
    top3 = max(0, int(world_top3_count or 0))
    top10 = max(0, int(world_top10_count or 0))
    r1 = max(0, int(regional_role_1st or 0))
    r3 = max(0, int(regional_role_top3 or 0))

    bonus = 0.0
    reasons: List[str] = []

    if ch > 0:
        ch_add = min(0.45, 0.16 + (ch - 1) * 0.11)
        bonus += ch_add
        reasons.append(f"{ch}× Champions (+{round(ch_add * 100)}%)")
    if mas > 0:
        mas_add = min(0.28, mas * 0.085 if mas <= 2 else 0.17 + (mas - 2) * 0.045)
        bonus += mas_add
        reasons.append(f"{mas}× Masters (+{round(mas_add * 100, 1):g}%)")
    if eg > 0:
        eg_add = min(0.16, eg * 0.04)
        bonus += eg_add
        reasons.append(f"{eg}× EWC/Gnt (+{round(eg_add * 100)}%)")
    if ru > 0:
        ru_add = min(0.06, ru * 0.02)
        bonus += ru_add
        reasons.append(f"{ru}× Á quân QT (+{round(ru_add * 100)}%)")
    if reg > 0:
        reg_add = min(0.10, reg * 0.015)
        bonus += reg_add
        reasons.append(f"{reg}× VĐ Khu vực (+{round(reg_add * 100, 1):g}%)")
    if tmvp > 0:
        tm_add = min(0.26, 0.08 + (tmvp - 1) * 0.03)
        bonus += tm_add
        reasons.append(f"{tmvp}× Finals MVP (+{round(tm_add * 100)}%)")
    if poty > 0 or top3 > 0 or top10 > 0:
        w_add = min(0.36, poty * 0.15 + top3 * 0.09 + top10 * 0.045)
        bonus += w_add
        if poty > 0:
            reasons.append(f"{poty}× #1 Thế Giới (+{round(poty * 15)}%)")
        if top3 > 0:
            reasons.append(f"{top3}× Top 3 TG (+{round(top3 * 9)}%)")
        if top10 > 0:
            reasons.append(f"{top10}× Top 10 TG (+{round(top10 * 4.5, 1):g}%)")
    if r1 > 0:
        r1_add = min(0.12, r1 * 0.045)
        bonus += r1_add
        reasons.append(f"{r1}× #1 Role KV (+{round(r1_add * 100, 1):g}%)")
    if r3 > 0:
        r3_add = min(0.05, r3 * 0.015)
        bonus += r3_add
        reasons.append(f"{r3}× Top 3 Role KV (+{round(r3_add * 100, 1):g}%)")
    if mvps > 0:
        mvp_add = min(0.20, min(mvps, 20) * 0.006 + max(0, mvps - 20) * 0.0015)
        bonus += mvp_add
        reasons.append(f"{mvps}× Match MVP (+{round(mvp_add * 100, 1):g}%)")
    if svps > 0:
        svp_add = min(0.05, svps * 0.004)
        bonus += svp_add
        reasons.append(f"{svps}× SVP (+{round(svp_add * 100, 1):g}%)")

    bonus = min(1.25, bonus)
    pct = int(round(bonus * 100))

    if poty >= 1 or ch >= 2 or pct >= 30 or (ch >= 1 and (tmvp >= 1 or mas >= 1)):
        tier_label = "👑 Huyền Thoại Vô Địch"
    elif top3 >= 1 or top10 >= 1:
        tier_label = "🌟 Siêu Sao Top 10 TG"
    elif ch >= 1 or mas >= 1 or tmvp >= 1:
        tier_label = "🏆 Nhà Vô Địch QT"
    elif r1 >= 1 or mvps >= 3 or eg >= 1:
        tier_label = "⭐ Ngôi Sao MVP"
    elif reg >= 1 or r3 >= 1 or pct >= 4:
        tier_label = "🥇 Có Danh Hiệu"
    else:
        tier_label = ""

    return {
        "mult": round(1.0 + bonus, 4),
        "bonus_pct": pct,
        "tier_label": tier_label,
        "reasons": reasons,
    }


def calculate_dynamic_contract_offer(
    bonus_rating: int,
    age: int = 21,
    is_flex: bool = False,
    is_igl: bool = False,
    nationality: str = "SG_MY",
    club_region_slug: str = "pacific",
    club_country_code: str | None = None,
    is_partner: bool = True,
    owner_tier: int = 2,
    roster_slot: str = "starter",
    contract_years: int = 2,
    salary_factor: float = 1.0,
    intl_titles: int = 0,
    regional_titles: int = 0,
    mvp_count: int = 0,
    champions_titles: int = 0,
    masters_titles: int = 0,
    ewc_gauntlet_titles: int = 0,
    intl_runners_up: int = 0,
    tournament_mvps: int = 0,
    svp_count: int = 0,
    world_poty_count: int = 0,
    world_top3_count: int = 0,
    world_top10_count: int = 0,
    regional_role_1st: int = 0,
    regional_role_top3: int = 0,
    is_loyalty_renewal: bool = False,
    is_rookie: bool = False,
    is_bidding_war: bool = False,
    deterministic: bool = False,
    rng: random.Random | None = None,
) -> Dict[str, Any]:
    """Tính trọn gói hợp đồng bất đối xứng thực tế: lương/năm (AAV), thời hạn (1-3 năm),
    loại hợp đồng, phí lót tay (signing_bonus), tổng giá trị và điều khoản buyout.
    """
    r = rng or random
    b = clamp_bonus(bonus_rating)
    yrs = max(1, min(3, int(contract_years or 2)))
    if roster_slot in ("free_agent", "retired"):
        yrs = 0

    base = float(SALARY_BY_BONUS.get(b, 60))
    # 1. Cá tính / sức hút thương hiệu riêng (tự động nâng sàn theo đẳng cấp & danh hiệu — kiểu Faker/donk)
    s_fac = max(0.78, min(1.36, float(salary_factor or 1.0)))
    ch_n = max(0, int(champions_titles or 0))
    ms_n = max(0, int(masters_titles or 0))
    poty_n = max(0, int(world_poty_count or 0))
    top3_n = max(0, int(world_top3_count or 0))
    top10_n = max(0, int(world_top10_count or 0))
    if b >= 5 or poty_n >= 1 or ch_n >= 2:
        s_fac = max(s_fac, 1.10)
    elif b == 4 or ch_n >= 1 or top3_n >= 1:
        s_fac = max(s_fac, 1.02)
    elif b == 3 or ms_n >= 1 or top10_n >= 1:
        s_fac = max(s_fac, 0.95)
    sal = base * s_fac

    # 2. Vai trò đặc thù (Flex, IGL, Ngoại binh liên khu vực)
    if is_flex:
        sal *= FLEX_SALARY_MULTIPLIER
    if is_igl:
        sal *= IGL_SALARY_MULTIPLIER
    is_cross_imp = bool(nationality and club_region_slug and is_cross_region_import(nationality, club_region_slug))
    if is_cross_imp and roster_slot != "free_agent":
        sal *= IMPORT_SALARY_MULTIPLIER

    # 3. Mặt bằng toàn cầu công bằng: không giảm lương theo khu vực/quốc gia (cùng đẳng cấp = cùng giá trị thị trường)

    # 4. Đẳng cấp tài chính CLB (Partner / Đại gia kiểu Falcons sẵn sàng trả premium để hút siêu sao)
    if roster_slot != "free_agent":
        o_tier = max(1, min(4, int(owner_tier or 2)))
        if is_partner:
            sal *= {4: 1.10, 3: 1.04, 2: 1.00, 1: 0.96}.get(o_tier, 1.00)
        else:
            sal *= {4: 1.04, 3: 0.96, 2: 0.90, 1: 0.85}.get(o_tier, 0.90)

    # 5. Độ tuổi (Miễn phạt tuổi trẻ nếu đã chứng minh đẳng cấp vô địch / POTY / +4+ như donk!)
    proven_star = (ch_n >= 1 or ms_n >= 1 or poty_n >= 1 or b >= 4)
    if age <= 18:
        sal *= 1.00 if proven_star else 0.87
    elif age == 19:
        sal *= 1.00 if proven_star else 0.93
    elif 20 <= age <= 25:
        sal *= 1.02
    elif 26 <= age <= 28:
        sal *= 1.03 if is_igl else 0.97
    else:
        sal *= 0.96 if is_igl else 0.86

    # 6. Danh hiệu Vô địch, MVP & Giải thưởng cuối mùa (Top 10 TG / Top 3 Role KV)
    acc_info = calculate_accolade_salary_breakdown(
        champions_titles=champions_titles,
        masters_titles=masters_titles,
        ewc_gauntlet_titles=ewc_gauntlet_titles,
        intl_runners_up=intl_runners_up,
        regional_titles=regional_titles,
        tournament_mvps=tournament_mvps,
        mvp_count=mvp_count,
        svp_count=svp_count,
        world_poty_count=world_poty_count,
        world_top3_count=world_top3_count,
        world_top10_count=world_top10_count,
        regional_role_1st=regional_role_1st,
        regional_role_top3=regional_role_top3,
        intl_titles=intl_titles,
    )
    sal *= float(acc_info["mult"])

    # 7. Chiết khấu / Premium theo thời hạn 1-3 năm
    if yrs in CONTRACT_TERM_MULTIPLIER:
        sal *= CONTRACT_TERM_MULTIPLIER[yrs]

    # 8. Tri ân ở lại CLB cũ (giảm 7%) hoặc Bidding War khi nhiều đội tranh giành sao FA (+8%..+16%)
    if is_loyalty_renewal:
        sal *= 0.93
    if is_bidding_war and not deterministic:
        sal *= r.uniform(1.07, 1.16)
    elif not deterministic:
        sal *= r.uniform(0.95, 1.06)

    # Bench deal = 50% lương starter ước tính
    if roster_slot == "bench":
        sal *= BENCH_SALARY_MULTIPLIER
        final_sal = _round_k5(sal, minimum=25, maximum=900)
    else:
        final_sal = _round_k5(sal, minimum=40, maximum=1800)

    # Determine Contract Type Flavor
    acc_pct = int(acc_info["bonus_pct"])
    has_ch = int(champions_titles or 0) > 0
    if roster_slot == "retired":
        c_type = "retired"
    elif roster_slot == "free_agent":
        c_type = "free_agent"
    elif is_loyalty_renewal:
        c_type = "loyalty"
    elif b >= 5 or (b == 4 and (final_sal >= 460 or has_ch)) or final_sal >= 540:
        c_type = "supermax"
    elif b >= 4 or (b == 3 and (yrs == 3 or acc_pct >= 18) and is_partner) or (has_ch and is_partner):
        c_type = "franchise"
    elif is_cross_imp and roster_slot == "starter":
        c_type = "import_deal"
    elif is_rookie or (age <= 19 and b <= 1 and final_sal <= 125 and acc_pct == 0):
        c_type = "rookie"
    elif yrs == 1:
        c_type = "bridge"
    else:
        c_type = "standard"

    buyout = calculate_buyout_fee(
        final_sal, yrs, bonus_rating=b, roster_slot=roster_slot, is_partner=is_partner,
        accolade_bonus_pct=acc_pct,
    ) if roster_slot in ("starter", "bench") else 0
    if roster_slot in ("starter", "bench") and yrs >= 2 and b >= 2:
        signing_bonus = _round_k5(final_sal * (0.12 if b >= 4 else 0.07) * yrs, minimum=10, maximum=600)
    elif roster_slot in ("starter", "bench") and b >= 3:
        signing_bonus = _round_k5(final_sal * 0.08, minimum=10, maximum=250)
    else:
        signing_bonus = 0

    return {
        "salary": int(final_sal),
        "contract_years": int(yrs),
        "contract_type": c_type,
        "contract_type_meta": get_contract_type_meta(c_type),
        "buyout_fee": int(buyout),
        "signing_bonus": int(signing_bonus),
        "total_value_k": int(final_sal * yrs) if yrs > 0 else 0,
        "salary_factor": round(s_fac, 3),
        "is_import_deal": is_cross_imp,
        "accolade_mult": acc_info["mult"],
        "accolade_bonus_pct": acc_pct,
        "accolade_reasons": acc_info["reasons"],
        "accolade_tier_label": acc_info["tier_label"],
    }


def evaluate_contract_value(
    salary: int,
    market_salary: int,
    status: str = "active",
    years_remaining: int = 1,
) -> Dict[str, Any]:
    """Đánh giá mức độ 'đáng tiền' của bản hợp đồng hiện tại so với giá thị trường thực tế."""
    if status == "retired":
        return {"tag": "retired", "label": "🕊️ Giải nghệ", "color": "#94a3b8", "ratio": 0.0}
    if status == "free_agent":
        return {"tag": "free_agent", "label": "🛒 Chờ ký mới", "color": "#4ade80", "ratio": 1.0}
    sal = max(1, int(salary or 60))
    mkt = max(1, int(market_salary or sal))
    ratio = round(sal / mkt, 2)
    if ratio <= 0.78:
        return {"tag": "steal", "label": "💎 Siêu Hời", "color": "#38bdf8", "ratio": ratio}
    if ratio <= 0.92:
        return {"tag": "value", "label": "✅ Đáng Tiền", "color": "#4ade80", "ratio": ratio}
    if ratio <= 1.12:
        return {"tag": "fair", "label": "⚖️ Hợp Lý", "color": "#cbd5e1", "ratio": ratio}
    if ratio <= 1.30:
        return {"tag": "overpaid", "label": "⚠️ Hơi Đắt", "color": "#fbbf24", "ratio": ratio}
    return {"tag": "albatross", "label": "💸 Gánh Lương", "color": "#f87171", "ratio": ratio}


def format_usd_k_short(amount_k: int) -> str:
    """Hiển thị $K gọn đẹp: 1250 -> '$1.25M', 380 -> '$380K'."""
    val = int(amount_k or 0)
    if abs(val) >= 1000:
        return f"${val / 1000.0:.2f}M"
    return f"${val}K"


def get_club_salary_cap(
    short_code: str,
    is_partner: bool,
    region_slug: str = "pacific",
    owner_tier: Optional[int] = None,
    cash_reserve: Optional[int] = None,
    media_rating: Optional[int] = None,
    consecutive_deficit_years: int = 0,
    scenario_cap_delta: int = 0,
) -> int:
    """Lấy mức trần quỹ lương động ($K) hàng năm cho CLB dựa theo Gốc tài chính & Partner."""
    from engine.finance import compute_dynamic_salary_cap, get_club_financial_profile

    if owner_tier is not None or cash_reserve is not None or media_rating is not None:
        prof = get_club_financial_profile(short_code, region_slug, is_partner)
        return compute_dynamic_salary_cap(
            is_partner=is_partner,
            owner_tier=owner_tier if owner_tier is not None else prof["owner_tier"],
            cash_reserve=cash_reserve if cash_reserve is not None else prof["cash_reserve"],
            media_rating=media_rating if media_rating is not None else prof["media_rating"],
            consecutive_deficit_years=consecutive_deficit_years,
            scenario_cap_delta=scenario_cap_delta,
        )
    return int(get_club_financial_profile(short_code, region_slug, is_partner)["initial_salary_cap"])


def get_club_import_openness(short_code: str, country_code: str) -> float:
    """Lấy xác suất cởi mở với ngoại binh (0.04 = cực kỳ chuộng nội địa như T1/GEN/GAM, 0.45 = quốc tế)."""
    if short_code in CLUB_IMPORT_OPENNESS_OVERRIDES:
        return float(CLUB_IMPORT_OPENNESS_OVERRIDES[short_code])
    return float(IMPORT_OPENNESS_BY_COUNTRY.get(country_code, 0.20))


def is_cross_region_import(player_nationality: str, club_region_slug: str = "pacific") -> bool:
    """Kiểm tra tuyển thủ có phải là Ngoại binh Liên khu vực theo luật VCT hay không (VD: KR sang EMEA/NA, BR sang EMEA)."""
    if not player_nationality:
        return False
    p_region = SUBREGION_METADATA.get(player_nationality, {}).get("region")
    if not p_region:
        return False
    return p_region != club_region_slug


def is_foreign_player(player_nationality: str, club_country_code: str, club_region_slug: str = "pacific") -> bool:
    """Kiểm tra một tuyển thủ có khác Quốc gia/Tiểu khu vực bản địa của CLB hay không
    (dùng cho bản sắc tuyển mộ nội địa KR/VN/BR/CN). Đặc thù: mọi Hub CN_* đều là nội địa Trung Quốc.
    """
    if not player_nationality or not club_country_code:
        return False
    if club_region_slug == "china" or club_country_code.startswith("CN_"):
        return not str(player_nationality).startswith("CN_")
    return str(player_nationality) != str(club_country_code)


def calculate_roster_bonus(starters: List[Dict[str, Any]]) -> int:
    """Tổng chỉ số cộng thêm của đội tuyển từ 5 tuyển thủ ra sân chính (không bao giờ âm)."""
    if not starters:
        return 0
    return sum(clamp_bonus(p.get("bonus_rating", 0)) for p in starters[:MAX_STARTERS])


def calculate_roster_payroll(starters: List[Dict[str, Any]], bench: List[Dict[str, Any]] | None = None) -> int:
    """Tính tổng quỹ lương hiện tại của CLB (5 starters + bench nếu có)."""
    total = sum(int(p.get("salary") or calculate_player_salary(p.get("bonus_rating", 0), bool(p.get("is_flex")), "starter")) for p in (starters or []))
    for p in (bench or []):
        # Khi ký bench, tính 50% lương niêm yết hoặc giá đã lưu với slot bench
        sal = int(p.get("salary") or calculate_player_salary(p.get("bonus_rating", 0), bool(p.get("is_flex")), "bench"))
        if p.get("roster_slot") != "bench":
            sal = round(sal * BENCH_SALARY_MULTIPLIER)
        total += sal
    return int(total)


def _player_eligible_roles(p: Dict[str, Any]) -> Tuple[str, ...]:
    """Liệt kê các Core Roles mà tuyển thủ có thể đảm nhận (Flex đánh được cả 4 role)."""
    prole = p.get("primary_role", "")
    is_flex = bool(p.get("is_flex") or prole == "Flex")
    if is_flex:
        return CORE_ROLES
    roles = []
    if prole in CORE_ROLES:
        roles.append(prole)
    sec = p.get("secondary_role")
    if sec in CORE_ROLES and sec not in roles:
        roles.append(sec)
    return tuple(roles)


def check_4_roles_covered(starters: List[Dict[str, Any]]) -> Tuple[bool, Dict[str, Optional[str]], List[str]]:
    """Kiểm tra đội hình 5 người có phủ đủ cả 4 Core Roles (Duelist, Initiator, Controller, Sentinel) hay không.
    Sử dụng thuật toán ghép cặp tối ưu: ưu tiên khớp Role chính trước, sau đó Role phụ / Flex lấp chỗ trống.
    """
    player_list = list(starters)
    # Ưu tiên xếp chuyên gia 1 role lên trước để giữ Flex lấp các ô trống khó hơn
    player_list.sort(key=lambda p: (
        1 if (p.get("is_flex") or p.get("primary_role") == "Flex") else 0,
        len(_player_eligible_roles(p)),
    ))

    assigned_roles: Dict[str, Optional[str]] = {r: None for r in CORE_ROLES}
    used_indices: set[int] = set()

    # Bước 1: Ghép các tuyển thủ chuyên đúng primary_role chưa bị chiếm
    for idx, p in enumerate(player_list):
        prole = p.get("primary_role", "")
        if prole in CORE_ROLES and assigned_roles[prole] is None and not (p.get("is_flex") or prole == "Flex"):
            assigned_roles[prole] = p.get("ign", "Player")
            used_indices.add(idx)

    # Bước 2: Dùng backtracking tìm cách phủ hết các role còn lại bằng những người còn lại (Flex / secondary / primary)
    remaining_roles = [r for r in CORE_ROLES if assigned_roles[r] is None]
    remaining_players = [(idx, p) for idx, p in enumerate(player_list) if idx not in used_indices]

    best_assignment: Dict[str, str] = {}

    def _backtrack(r_idx: int, cur_assign: Dict[str, str], used_p: set[int]) -> bool:
        nonlocal best_assignment
        if len(cur_assign) > len(best_assignment):
            best_assignment = dict(cur_assign)
        if r_idx >= len(remaining_roles):
            return True
        role_need = remaining_roles[r_idx]
        for p_idx, p_obj in remaining_players:
            if p_idx in used_p:
                continue
            if role_need in _player_eligible_roles(p_obj):
                used_p.add(p_idx)
                is_flx = bool(p_obj.get("is_flex") or p_obj.get("primary_role") == "Flex")
                label = f"{p_obj.get('ign', 'Player')} (Flex)" if (is_flx and p_obj.get("primary_role") != role_need) else p_obj.get("ign", "Player")
                cur_assign[role_need] = label
                if _backtrack(r_idx + 1, cur_assign, used_p):
                    return True
                del cur_assign[role_need]
                used_p.remove(p_idx)
        return False

    _backtrack(0, {}, set())
    for r, lbl in best_assignment.items():
        assigned_roles[r] = lbl

    missing = [r for r in CORE_ROLES if assigned_roles[r] is None]
    return (len(missing) == 0), assigned_roles, missing


def validate_roster_lineup(
    starters: List[Dict[str, Any]],
    bench: List[Dict[str, Any]],
    club_country_code: str,
    club_region_slug: str,
    salary_cap: int,
    strict_starter_count: bool = True,
) -> Tuple[bool, List[str], Dict[str, Any]]:
    """Kiểm tra toàn diện đội hình CLB:
    1. Đủ 5 tuyển thủ ra sân chính (hoặc <= 5).
    2. Phủ kín đủ 4 Core Roles (Duelist, Initiator, Controller, Sentinel - Flex có thể lấp).
    3. Không vượt quá 2 ngoại binh trong đội hình ra sân chính.
    4. Tổng quỹ lương <= Trần quỹ lương CLB (salary_cap).
    """
    errors: List[str] = []

    if strict_starter_count and len(starters) != MAX_STARTERS:
        errors.append(f"Đội hình ra sân chính phải có đúng {MAX_STARTERS} tuyển thủ (hiện có {len(starters)}).")
    elif len(starters) > MAX_STARTERS:
        errors.append(f"Tối đa {MAX_STARTERS} tuyển thủ trong đội hình chính.")

    if len(bench) > MAX_BENCH:
        errors.append(f"Tối đa {MAX_BENCH} tuyển thủ dự bị (hiện có {len(bench)}).")

    roles_ok, role_map, missing_roles = check_4_roles_covered(starters)
    if not roles_ok:
        errors.append(f"Đội hình thiếu vai trò bắt buộc: {', '.join(missing_roles)} (cần phủ đủ 4 Role!).")

    # Đếm cả ngoại binh liên khu vực (giới hạn cứng VCT <= 2) và ngoại binh khác quốc gia (thông tin bản sắc)
    cross_region_imports = [
        p for p in starters
        if is_cross_region_import(p.get("nationality", ""), club_region_slug)
    ]
    country_foreign_players = [
        p for p in starters
        if is_foreign_player(p.get("nationality", ""), club_country_code, club_region_slug)
    ]
    if len(cross_region_imports) > MAX_FOREIGN_STARTERS:
        names = ", ".join(p.get("ign", "?") for p in cross_region_imports)
        errors.append(
            f"Vượt giới hạn ngoại binh liên khu vực VCT: đang có {len(cross_region_imports)}/{MAX_FOREIGN_STARTERS} người ({names})."
        )

    payroll = calculate_roster_payroll(starters, bench)
    if payroll > salary_cap:
        errors.append(
            f"Vượt trần quỹ lương CLB: tổng lương ${payroll}K / trần ${salary_cap}K."
        )

    metrics = {
        "starter_count": len(starters),
        "bench_count": len(bench),
        "player_bonus": calculate_roster_bonus(starters),
        "roles_ok": roles_ok,
        "role_coverage": role_map,
        "missing_roles": missing_roles,
        "import_count": len(cross_region_imports),
        "foreign_count": len(country_foreign_players),
        "max_foreign": MAX_FOREIGN_STARTERS,
        "payroll": payroll,
        "salary_cap": salary_cap,
        "cap_space": salary_cap - payroll,
    }
    return (len(errors) == 0), errors, metrics


# ─────────────────────────────────────────────────────────────────────────────
# RETIREMENT, COMEBACK & EVOLUTION CURVES
# ─────────────────────────────────────────────────────────────────────────────

_NON_IGL_RETIREMENT_BY_AGE: Dict[int, float] = {
    27: 0.20,
    28: 0.34,
    29: 0.50,
    30: 0.68,
    31: 0.86,
    32: 0.96,
}

_IGL_RETIREMENT_BY_AGE: Dict[int, float] = {
    27: 0.07,
    28: 0.10,
    29: 0.15,
    30: 0.23,
    31: 0.36,
    32: 0.52,
    33: 0.72,
    34: 0.88,
    35: 0.96,
}


def get_retirement_probability(
    age: int,
    seasons_played: int = 0,
    status: str = "active",
    is_igl: bool = False,
) -> float:
    """Tính xác suất giải nghệ cuối mùa theo độ tuổi, trạng thái thi đấu & vai trò IGL.
    - Tuyển thủ thường (Non-IGL): nhảy vọt từ tuổi 27 (20%) -> 32 (96%) -> hết date 100% ở 33+.
    - IGL (Chỉ huy): bền bỉ hơn nhờ kinh nghiệm chiến thuật, có thể thi đấu tới 33-35 (96% ở 35) -> hết date 100% ở 36+.
    """
    if status == "retired":
        return 0.0

    # Ngưỡng hết date tuyệt đối (100% giải nghệ)
    if (not is_igl and age >= 33) or (is_igl and age >= 36):
        return 1.0

    # Thất nghiệp dễ giải nghệ sớm hơn
    fa_mult = 1.6 if status == "free_agent" else 1.0

    if age <= 21:
        base = 0.002 if status == "free_agent" else 0.0
    elif age <= 24:
        base = 0.015
    elif age <= 26:
        base = 0.035
    else:
        age_table = _IGL_RETIREMENT_BY_AGE if is_igl else _NON_IGL_RETIREMENT_BY_AGE
        base = age_table[age]
        # Tuyển thủ dày dạn thi đấu >= 6 mùa có chút mệt mỏi nghề nghiệp (không đẩy ngưỡng 96% lên 100%)
        if seasons_played >= 6 and base < 0.95:
            fatigue_bump = 0.02 if (base >= 0.80 or (is_igl and age <= 28)) else 0.03
            base = min(0.95, base + fatigue_bump)

    return min(0.99, round(base * fa_mult, 4))


def get_comeback_probability(
    age: int,
    years_retired: int = 1,
    is_igl: bool = False,
) -> float:
    """Xác suất giải nghệ lâu ngày bất ngờ Comeback:
    - Càng lớn tuổi xác suất càng tụt thảm hại:
      * < 26 tuổi: 4.5% - 5.5% (dễ tái xuất sau burnout)
      * 26 - 29 tuổi: 1.0% - 2.0%
      * 30 - 34 tuổi (hoặc 30 - 32 với Non-IGL): 0.05% (rất thấp)
      * Đã quá ngưỡng tuổi (Non-IGL >= 33, IGL >= 35+): 0.00000000001% (1e-13 — phép màu cực hạn!)
    """
    if years_retired < 1:
        return 0.0

    if age >= 35 or (not is_igl and age >= 33):
        # 0.00000000001% = 0.0000000000001 = 1e-13
        return 1e-13
    elif age >= 30:
        # 30-34 tuổi: rất rất thấp (~0.02% - 0.05%)
        decay = max(0.25, 1.0 - (age - 30) * 0.15)
        return round(0.0005 * decay, 6)
    elif age >= 26:
        # 26-29 tuổi: thấp (~1% - 2%)
        return round(max(0.008, 0.022 - (age - 26) * 0.004), 4)
    else:
        # Dưới 26 tuổi (nghỉ sớm / burnout): cơ hội quay lại cao hơn (~4-6%)
        return 0.055 if years_retired <= 3 else 0.03


def generate_authentic_ign(
    country_code: str,
    existing_igns: set[str],
    rng: random.Random | None = None,
) -> str:
    """Sinh IGN mang bản sắc quốc gia, không trùng lặp với danh sách đã có."""
    r = rng or random
    pool = COUNTRY_IGN_POOLS.get(country_code) or COUNTRY_IGN_POOLS.get("SG_MY", ["Player"])

    for _ in range(40):
        base = r.choice(pool)
        suf = r.choice(IGN_SUFFIXES)
        candidate = f"{base}{suf}"
        if candidate.lower() not in existing_igns:
            existing_igns.add(candidate.lower())
            return candidate

    # Fallback bảo đảm 100% duy nhất
    idx = 10
    while True:
        candidate = f"{r.choice(pool)}{idx}"
        if candidate.lower() not in existing_igns:
            existing_igns.add(candidate.lower())
            return candidate
        idx += 1


def roll_rookie_bonus_rating(rng: random.Random | None = None) -> int:
    """Phân phối chỉ số tân binh (+0 chiếm chủ đạo để không lạm phát giải đấu)."""
    r = (rng or random).random()
    if r < 0.65:
        return 0
    elif r < 0.90:
        return 1
    elif r < 0.98:
        return 2
    else:
        return 3


def generate_rookie_player_dict(
    country_code: str,
    region_slug: str,
    debut_year: int,
    role: str,
    existing_igns: set[str],
    bonus_rating: int | None = None,
    age: int | None = None,
    is_igl: bool | None = None,
    rng: random.Random | None = None,
) -> Dict[str, Any]:
    """Tạo 1 hồ sơ tân binh (17-19 tuổi) chuẩn bị debut."""
    r = rng or random
    ign = generate_authentic_ign(country_code, existing_igns, rng=r)
    p_age = age if age is not None else r.randint(17, 19)
    p_bonus = clamp_bonus(bonus_rating) if bonus_rating is not None else roll_rookie_bonus_rating(rng=r)

    # 8% tân binh có tố chất đa năng (Flex) ngay từ nhỏ
    is_flex = (role == "Flex") or (r.random() < 0.08)
    # ~19-20% tân binh có tố chất chỉ huy (IGL); Duelist ít làm IGL hơn các role hỗ trợ/kiểm soát
    if is_igl is None:
        igl_prob = 0.08 if role == "Duelist" else 0.23
        is_igl_val = r.random() < igl_prob
    else:
        is_igl_val = bool(is_igl)
    sec_choices = [cr for cr in CORE_ROLES if cr != role]
    secondary_role = r.choice(sec_choices) if (is_flex or r.random() < 0.25) and sec_choices else None
    s_factor = roll_player_salary_factor(p_bonus, p_age, is_real_life=False, is_igl=is_igl_val, rng=r)
    offer = calculate_dynamic_contract_offer(
        bonus_rating=p_bonus,
        age=p_age,
        is_flex=is_flex,
        is_igl=is_igl_val,
        nationality=country_code,
        club_region_slug=region_slug,
        club_country_code=country_code,
        is_partner=True,
        owner_tier=2,
        roster_slot="free_agent",
        contract_years=0,
        salary_factor=s_factor,
        is_rookie=True,
        rng=r,
    )
    salary = offer["salary"]

    meta = SUBREGION_METADATA.get(country_code, {})
    return {
        "ign": ign,
        "real_name": ign,
        "age": p_age,
        "nationality": country_code,
        "nationality_name": meta.get("short_name", country_code),
        "nationality_flag": meta.get("flag", "🏳️"),
        "region_slug": region_slug,
        "primary_role": role,
        "secondary_role": secondary_role,
        "is_flex": is_flex,
        "is_igl": is_igl_val,
        "bonus_rating": p_bonus,
        "salary": salary,
        "salary_factor": s_factor,
        "contract_years": 0,
        "contract_type": "free_agent",
        "buyout_fee": 0,
        "signing_bonus": 0,
        "roster_slot": "free_agent",
        "status": "free_agent",
        "debut_year": debut_year,
        "is_real_life": False,
        "is_custom": False,
        "career_note": f"Tân binh xuất sắc từ học viện {meta.get('short_name', country_code)} (Lớp {debut_year})",
    }


def evaluate_offseason_player_events(
    players: List[Dict[str, Any]],
    next_year: int,
    club_success_scores: Dict[int, float] | None = None,
    target_pool_size: int = 560,
    club_context_map: Dict[int, Dict[str, Any]] | None = None,
    player_accolades: Dict[int, Dict[str, int]] | None = None,
    rng: random.Random | None = None,
) -> Dict[str, Any]:
    """Tính toán Dự thảo Biến động Nhân sự Tiền Mùa Giải (Chưa lưu DB, trả về để hỏi ý kiến người chơi):
    - Tăng 1 tuổi cho toàn bộ tuyển thủ.
    - Đề xuất Giải nghệ (Retirements).
    - Đề xuất Comeback (Tái xuất cho người đã giải nghệ >= 1 năm, 35+ = 1e-13).
    - Đề xuất Tiến hóa Role / Lên Flex.
    - Biến động chỉ số nhẹ [0..+5].
    - Sinh Tân binh Debut bù lứa giải nghệ & giữ quy mô pool ổn định.
    """
    r = rng or random
    success_map = club_success_scores or {}
    c_ctx_map = club_context_map or {}
    acc_map = player_accolades or {}
    existing_igns = {str(p.get("ign", "")).lower() for p in players}

    retirements: List[Dict[str, Any]] = []
    comebacks: List[Dict[str, Any]] = []
    role_evolutions: List[Dict[str, Any]] = []
    rating_changes: List[Dict[str, Any]] = []
    contracts: List[Dict[str, Any]] = []

    retired_by_region: Dict[str, List[str]] = {
        "pacific": [], "americas": [], "emea": [], "china": []
    }
    active_count = 0

    for p in players:
        pid = p.get("id")
        status = p.get("status", "active")
        age_next = int(p.get("age", 20)) + 1
        bonus = clamp_bonus(p.get("bonus_rating", 0))
        reg = p.get("region_slug", "pacific")
        cc = p.get("nationality", "SG_MY")
        is_igl = bool(p.get("is_igl"))

        if status == "retired":
            # Quá ngưỡng tuổi hết date thì không cho tái xuất nữa
            if (not is_igl and age_next >= 33) or (is_igl and age_next >= 36):
                continue
            years_ret = int(p.get("years_retired", 0)) + 1
            prob = get_comeback_probability(age_next, years_retired=years_ret, is_igl=is_igl)
            if r.random() < prob:
                comebacks.append({
                    "player_id": pid,
                    "ign": p.get("ign"),
                    "age": age_next,
                    "nationality": cc,
                    "nationality_flag": p.get("nationality_flag", "🏳️"),
                    "nationality_name": p.get("nationality_name", cc),
                    "region_slug": reg,
                    "primary_role": p.get("primary_role"),
                    "is_flex": bool(p.get("is_flex")),
                    "is_igl": is_igl,
                    "bonus_rating": max(0, bonus - 1) if age_next >= 28 else bonus,
                    "years_retired": years_ret,
                    "probability_pct": f"{prob * 100:.11f}%".rstrip("0").rstrip(".") + "%",
                    "reason": f"Trở lại sau {years_ret} năm vắng bóng ở tuổi {age_next}!",
                    "approved": True,
                })
            continue

        active_count += 1

        # 1. Kiểm tra Giải nghệ (tăng mạnh từ tuổi 27 cho Non-IGL; IGL kéo dài tới 33-35)
        ret_prob = get_retirement_probability(age_next, int(p.get("seasons_played", 0)), status, is_igl=is_igl)
        if r.random() < ret_prob:
            club_info = p.get("club") or {}
            if (not is_igl and age_next >= 33) or (is_igl and age_next >= 36):
                retire_reason = "Giải nghệ do chạm ngưỡng tuổi giải đấu (Hết date)"
            elif age_next >= 27:
                retire_reason = "Nghỉ thi đấu chuyên nghiệp / Giã từ sự nghiệp"
            else:
                retire_reason = "Tạm ngưng thi đấu chuyên nghiệp"
            retirements.append({
                "player_id": pid,
                "ign": p.get("ign"),
                "age": age_next,
                "nationality": cc,
                "nationality_flag": p.get("nationality_flag", "🏳️"),
                "nationality_name": p.get("nationality_name", cc),
                "region_slug": reg,
                "club_id": p.get("club_id"),
                "club_code": club_info.get("short_code", "FA"),
                "club_name": club_info.get("name", "Tự do"),
                "primary_role": p.get("primary_role"),
                "is_igl": is_igl,
                "bonus_rating": bonus,
                "probability_pct": f"{round(ret_prob * 100, 1)}%",
                "reason": retire_reason,
                "approved": True,
            })
            retired_by_region.setdefault(reg, []).append(cc)
            continue

        # 2. Biến động chỉ số nhẹ [0..+5] (rất tiết chế để cân bằng lâu dài)
        club_id = p.get("club_id")
        team_success = float(success_map.get(club_id, 0.5)) if club_id else 0.25
        delta = 0
        if age_next <= 22 and bonus < 5:
            # Cầu thủ trẻ phát triển nếu thi đấu tốt
            up_prob = 0.08 + team_success * 0.12
            if bonus >= 3:
                up_prob *= 0.45
            if r.random() < up_prob:
                delta = 1
        elif 23 <= age_next <= 26 and bonus < 5:
            if team_success >= 0.75 and r.random() < 0.06:
                delta = 1
        elif age_next >= 29 and bonus > 0:
            down_prob = 0.14 + (age_next - 29) * 0.06
            if r.random() < down_prob:
                delta = -1

        new_bonus = clamp_bonus(bonus + delta)
        if new_bonus != bonus:
            club_info = p.get("club") or {}
            rating_changes.append({
                "player_id": pid,
                "ign": p.get("ign"),
                "age": age_next,
                "club_code": club_info.get("short_code", "FA"),
                "is_igl": is_igl,
                "old_bonus": bonus,
                "new_bonus": new_bonus,
                "delta": new_bonus - bonus,
                "approved": True,
            })

        # 3. Tiến hóa Role / Trở thành Flex (tỷ lệ nhỏ 3-5%)
        cur_role = p.get("primary_role", "Duelist")
        cur_flex = bool(p.get("is_flex") or cur_role == "Flex")
        seasons_p = int(p.get("seasons_played", 0))

        # Xác suất lên Flex hoặc chuyển sang Role khác
        if not cur_flex and 21 <= age_next <= 29 and seasons_p >= 1 and r.random() < 0.032:
            club_info = p.get("club") or {}
            role_evolutions.append({
                "player_id": pid,
                "ign": p.get("ign"),
                "age": age_next,
                "club_code": club_info.get("short_code", "FA"),
                "is_igl": is_igl,
                "evolution_type": "unlock_flex",
                "old_role": cur_role,
                "new_role": "Flex",
                "new_secondary_role": cur_role if cur_role in CORE_ROLES else p.get("secondary_role"),
                "new_is_flex": True,
                "description": f"Tiến hóa đa năng: {cur_role} ➔ ✨ Flex (chơi được mọi Role)",
                "approved": True,
            })
        elif cur_role in CORE_ROLES and 23 <= age_next <= 31 and r.random() < 0.035:
            # Chuyển hướng vai trò (VD: Duelist lớn tuổi -> Initiator / Sentinel / Controller)
            preferred_targets = {
                "Duelist": ["Initiator", "Flex", "Sentinel"],
                "Initiator": ["Controller", "Sentinel"],
                "Controller": ["Initiator", "Sentinel"],
                "Sentinel": ["Controller", "Initiator"],
            }.get(cur_role, [cr for cr in CORE_ROLES if cr != cur_role])
            target_role = p.get("secondary_role") if p.get("secondary_role") in CORE_ROLES else r.choice(preferred_targets)
            if target_role != cur_role:
                club_info = p.get("club") or {}
                role_evolutions.append({
                    "player_id": pid,
                    "ign": p.get("ign"),
                    "age": age_next,
                    "club_code": club_info.get("short_code", "FA"),
                    "is_igl": is_igl,
                    "evolution_type": "role_shift",
                    "old_role": cur_role,
                    "new_role": target_role,
                    "new_secondary_role": cur_role,
                    "new_is_flex": (target_role == "Flex") or cur_flex,
                    "description": f"Chuyển đổi vai trò: {cur_role} ➔ {target_role}",
                    "approved": True,
                })

    # 3.5. Đánh giá các hợp đồng HẾT HẠN trước mùa giải mới (contract_end_year < next_year)
    ret_ids_set = {int(x["player_id"]) for x in retirements if x.get("player_id") is not None}
    evo_by_pid = {int(x["player_id"]): x for x in role_evolutions if x.get("player_id") is not None}
    rat_by_pid = {int(x["player_id"]): int(x["new_bonus"]) for x in rating_changes if x.get("player_id") is not None}

    for p in players:
        pid = p.get("id")
        if pid is None or int(pid) in ret_ids_set:
            continue
        if p.get("status") != "active" or not p.get("club_id"):
            continue
        c_end = p.get("contract_end_year")
        if c_end is None:
            continue
        is_expiring = int(c_end) < next_year

        cid = int(p["club_id"])
        c_ctx = c_ctx_map.get(cid, {})
        club_info = p.get("club") or {}
        ccode = club_info.get("short_code") or c_ctx.get("short_code") or "CLB"
        reg_slug = club_info.get("region_slug") or c_ctx.get("region_slug") or p.get("region_slug", "pacific")
        c_cc = c_ctx.get("country_code") or p.get("nationality", "SG_MY")
        is_part = bool(c_ctx.get("is_partner", True))
        o_tier = int(c_ctx.get("owner_tier", 2))
        sc_set = set(c_ctx.get("active_scenarios") or [])
        t_success = float(success_map.get(cid, 0.5))

        age_next = int(p.get("age", 20)) + 1
        eff_bonus = clamp_bonus(rat_by_pid.get(int(pid), p.get("bonus_rating", 0)))
        evo = evo_by_pid.get(int(pid))
        eff_flex = bool(evo["new_is_flex"]) if evo else bool(p.get("is_flex") or p.get("primary_role") == "Flex")
        is_igl = bool(p.get("is_igl"))
        slot = "bench" if p.get("roster_slot") == "bench" else "starter"
        old_sal = int(p.get("salary") or 60)
        old_yrs = int(p.get("contract_years") or 1)
        seasons_p = int(p.get("seasons_played") or 0) + 1
        s_factor = float(p.get("salary_factor") or 1.0)
        acc = acc_map.get(int(pid), {})

        # Siêu sao đang bị khóa HĐ giá rẻ đột biến (như rookie ký 3n rồi bứt phá +4/+5 / VĐ TG):
        # Cho phép mở tái đàm phán tăng lương tương xứng thay vì để ngôi sao lớn lãnh lương bèo!
        is_renegotiation = False
        if not is_expiring:
            if slot != "starter":
                continue
            has_super_accolade = (
                eff_bonus >= 4
                or int(acc.get("champions_titles", 0)) >= 1
                or int(acc.get("masters_titles", 0)) >= 1
                or int(acc.get("world_poty_count", 0)) >= 1
                or int(acc.get("world_top10_count", 0)) >= 1
                or int(acc.get("world_top3_count", 0)) >= 1
            )
            if not has_super_accolade:
                continue
            mkt_probe = calculate_dynamic_contract_offer(
                bonus_rating=eff_bonus, age=age_next, is_flex=eff_flex, is_igl=is_igl,
                nationality=p.get("nationality", c_cc), club_region_slug=reg_slug,
                club_country_code=c_cc, is_partner=is_part, owner_tier=o_tier,
                roster_slot=slot, contract_years=2, salary_factor=s_factor,
                champions_titles=int(acc.get("champions_titles", 0)),
                masters_titles=int(acc.get("masters_titles", 0)),
                ewc_gauntlet_titles=int(acc.get("ewc_gauntlet_titles", 0)),
                intl_runners_up=int(acc.get("intl_runners_up", 0)),
                regional_titles=int(acc.get("regional_titles", 0)),
                tournament_mvps=int(acc.get("tournament_mvps", 0)),
                mvp_count=int(acc.get("mvp_count", 0)),
                svp_count=int(acc.get("svp_count", 0)),
                world_poty_count=int(acc.get("world_poty_count", 0)),
                world_top3_count=int(acc.get("world_top3_count", 0)),
                world_top10_count=int(acc.get("world_top10_count", 0)),
                regional_role_1st=int(acc.get("regional_role_1st", 0)),
                regional_role_top3=int(acc.get("regional_role_top3", 0)),
                intl_titles=int(acc.get("intl_titles", 0)),
                deterministic=True,
            )
            probe_sal = int(mkt_probe["salary"])
            if old_sal <= probe_sal * 0.62 and (probe_sal - old_sal) >= 180:
                is_renegotiation = True
            else:
                continue

        # Decide whether club offers renewal or lets player test FA
        force_let_walk = ("SC_FIRE_SALE" in sc_set and eff_bonus >= 3)
        if is_renegotiation:
            want_renew_prob = 0.96
            is_loyalty = False
        else:
            want_renew_prob = 0.85 if eff_bonus >= 3 else (0.72 if eff_bonus == 2 else (0.58 if eff_bonus == 1 else 0.44))
            if t_success >= 0.75:
                want_renew_prob += 0.10
            if age_next >= 28 and not is_igl:
                want_renew_prob -= 0.25
            if slot == "bench" and eff_bonus <= 1:
                want_renew_prob -= 0.22
            if force_let_walk:
                want_renew_prob = 0.18
            is_loyalty = (seasons_p >= 2 and t_success >= 0.45 and r.random() < 0.45)
        prop_yrs = choose_contract_years(
            eff_bonus, age_next, is_partner=is_part, is_igl=is_igl, is_rookie=False, staggered_initial=False, rng=r
        )
        offer = calculate_dynamic_contract_offer(
            bonus_rating=eff_bonus,
            age=age_next,
            is_flex=eff_flex,
            is_igl=is_igl,
            nationality=p.get("nationality", c_cc),
            club_region_slug=reg_slug,
            club_country_code=c_cc,
            is_partner=is_part,
            owner_tier=o_tier,
            roster_slot=slot,
            contract_years=prop_yrs,
            salary_factor=s_factor,
            champions_titles=int(acc.get("champions_titles", 0)),
            masters_titles=int(acc.get("masters_titles", 0)),
            ewc_gauntlet_titles=int(acc.get("ewc_gauntlet_titles", 0)),
            intl_runners_up=int(acc.get("intl_runners_up", 0)),
            regional_titles=int(acc.get("regional_titles", 0)),
            tournament_mvps=int(acc.get("tournament_mvps", 0)),
            mvp_count=int(acc.get("mvp_count", 0)),
            svp_count=int(acc.get("svp_count", 0)),
            world_poty_count=int(acc.get("world_poty_count", 0)),
            world_top3_count=int(acc.get("world_top3_count", 0)),
            world_top10_count=int(acc.get("world_top10_count", 0)),
            regional_role_1st=int(acc.get("regional_role_1st", 0)),
            regional_role_top3=int(acc.get("regional_role_top3", 0)),
            intl_titles=int(acc.get("intl_titles", 0)),
            is_loyalty_renewal=is_loyalty,
            is_bidding_war=(eff_bonus >= 3 and not is_loyalty and r.random() < 0.35),
            rng=r,
        )
        new_sal = int(offer["salary"])
        delta = new_sal - old_sal
        delta_pct = round((delta / max(1, old_sal)) * 100, 1)
        action = "renew" if r.random() < max(0.10, min(0.96, want_renew_prob)) else "expire_to_fa"

        if action == "renew":
            end_yr = next_year + prop_yrs - 1
            if is_renegotiation:
                pct_old = int(round((old_sal / max(1, new_sal)) * 100))
                reason = f"🔥 Siêu sao đòi tái đàm phán tăng lương tương xứng (HĐ cũ chỉ bằng {pct_old}% giá trị thị trường)"
            elif int(offer.get("accolade_bonus_pct") or 0) >= 15 and delta >= 20:
                acc_txt = " · ".join(offer.get("accolade_reasons", [])[:2])
                reason = f"Đòi tăng lương nhờ danh hiệu/MVP ({acc_txt})"
            elif delta >= 40:
                reason = f"Thăng hạng / Đòi tăng lương mạnh sau mùa giải tốt ({offer['contract_type_meta']['label']})"
            elif is_loyalty:
                reason = f"Gắn bó {seasons_p} mùa — Chấp nhận hợp đồng tri ân ở lại {ccode}"
            elif delta <= -25:
                reason = f"Điều chỉnh giảm lương theo phong độ & độ tuổi mới"
            else:
                reason = f"CLB {ccode} gia hạn giữ chân {prop_yrs} năm ({next_year}–{end_yr})"
        else:
            end_yr = None
            reason = f"Hết hạn hợp đồng cuối {c_end} — Không đạt thỏa thuận gia hạn, bước ra thị trường Tự do"

        contracts.append({
            "player_id": int(pid),
            "ign": p.get("ign"),
            "age": age_next,
            "nationality_flag": p.get("nationality_flag", "🏳️"),
            "nationality_name": p.get("nationality_name", ""),
            "region_slug": reg_slug,
            "club_id": cid,
            "club_code": ccode,
            "roster_slot": slot,
            "primary_role": p.get("primary_role"),
            "is_flex": eff_flex,
            "is_igl": is_igl,
            "bonus_rating": eff_bonus,
            "old_salary": old_sal,
            "old_contract_years": old_yrs,
            "old_contract_end_year": int(c_end),
            "action": action,
            "proposed_salary": new_sal,
            "proposed_years": prop_yrs,
            "proposed_end_year": next_year + prop_yrs - 1,
            "proposed_contract_type": offer["contract_type"],
            "proposed_contract_type_label": offer["contract_type_meta"]["label"],
            "proposed_buyout_fee": offer["buyout_fee"],
            "proposed_signing_bonus": offer["signing_bonus"],
            "proposed_total_value_k": offer["total_value_k"],
            "accolade_bonus_pct": int(offer.get("accolade_bonus_pct") or 0),
            "accolade_reasons": offer.get("accolade_reasons", []),
            "accolade_tier_label": offer.get("accolade_tier_label", ""),
            "salary_delta": delta,
            "salary_delta_pct": delta_pct,
            "reason": reason,
            "is_renegotiation": is_renegotiation,
            "approved": (action == "renew"),
        })

    # 4. Sinh Tân binh Debut bù cho số người giải nghệ (+ bổ sung nhẹ nếu pool dưới mức tối thiểu)
    projected_active = active_count - len(retirements) + len(comebacks)
    min_rookies_needed = max(len(retirements) + 4, target_pool_size - projected_active)
    min_rookies_needed = min(90, max(8, min_rookies_needed))

    rookies: List[Dict[str, Any]] = []
    # Tạo tân binh ưu tiên tại các quốc gia vừa có người giải nghệ
    country_queue: List[Tuple[str, str]] = []
    for reg_slug, c_list in retired_by_region.items():
        for cc in c_list:
            country_queue.append((reg_slug, cc))

    # Bổ sung phân bổ đều 4 khu vực
    subregions_by_reg = {
        "pacific": [k for k, v in SUBREGION_METADATA.items() if v["region"] == "pacific"],
        "americas": [k for k, v in SUBREGION_METADATA.items() if v["region"] == "americas"],
        "emea": [k for k, v in SUBREGION_METADATA.items() if v["region"] == "emea"],
        "china": [k for k, v in SUBREGION_METADATA.items() if v["region"] == "china"],
    }
    reg_cycle = ["pacific", "americas", "emea", "china"]
    idx = 0
    while len(country_queue) < min_rookies_needed:
        rg = reg_cycle[idx % 4]
        cc = r.choice(subregions_by_reg[rg])
        country_queue.append((rg, cc))
        idx += 1

    for i in range(min_rookies_needed):
        rg, cc = country_queue[i]
        role = CORE_ROLES[i % 4]
        rookie = generate_rookie_player_dict(
            country_code=cc,
            region_slug=rg,
            debut_year=next_year,
            role=role,
            existing_igns=existing_igns,
            rng=r,
        )
        rookie["approved"] = True
        rookie["temp_key"] = f"rookie_{next_year}_{i + 1}"
        rookies.append(rookie)

    return {
        "target_year": next_year,
        "summary": {
            "retirements_count": len(retirements),
            "comebacks_count": len(comebacks),
            "role_evolutions_count": len(role_evolutions),
            "rating_changes_count": len(rating_changes),
            "contracts_count": len(contracts),
            "rookies_count": len(rookies),
        },
        "retirements": retirements,
        "comebacks": comebacks,
        "role_evolutions": role_evolutions,
        "rating_changes": rating_changes,
        "contracts": contracts,
        "rookies": rookies,
    }


def pick_ai_replacement_player(
    free_agents: List[Dict[str, Any]],
    needed_roles: List[str],
    club_short_code: str,
    club_country_code: str,
    club_region_slug: str,
    current_foreign_count: int,
    remaining_budget: int,
    rng: random.Random | None = None,
) -> Optional[Dict[str, Any]]:
    """AI chọn 1 tuyển thủ Tự do phù hợp nhất dựa theo:
    1. Quỹ lương còn lại (remaining_budget).
    2. Vai trò cần thiết để đủ 4 Role cốt lõi.
    3. Giới hạn tối đa 2 Ngoại binh & Bản sắc chuộng nội binh (KR/VN/BR/CN cực kỳ ưu tiên nội địa).
    """
    r = rng or random
    openness = get_club_import_openness(club_short_code, club_country_code)

    affordable = [
        fa for fa in free_agents
        if calculate_player_salary(
            fa.get("bonus_rating", 0),
            bool(fa.get("is_flex") or fa.get("primary_role") == "Flex"),
            "starter",
        ) <= remaining_budget
    ]
    if not affordable:
        return None

    # Lọc ngoại binh liên khu vực nếu đội đã đủ 2 người theo luật VCT
    eligible = []
    for fa in affordable:
        fa_nat = fa.get("nationality", "")
        is_cross_imp = is_cross_region_import(fa_nat, club_region_slug)
        is_country_imp = is_foreign_player(fa_nat, club_country_code, club_region_slug)
        if is_cross_imp and current_foreign_count >= MAX_FOREIGN_STARTERS:
            continue
        eligible.append((fa, is_country_imp))

    if not eligible:
        return None

    # Xác định ưu tiên nội địa vs mở cửa ngoại binh (dựa vào bản sắc CLB/Quốc gia)
    allow_import_pick = (r.random() < openness) and (current_foreign_count < MAX_FOREIGN_STARTERS)
    domestic_only = [(fa, imp) for (fa, imp) in eligible if not imp]

    # Nếu chưa kích hoạt ngoại lệ ngoại binh và vẫn có ứng viên nội địa cùng khu vực: ưu tiên ứng viên nội địa!
    same_region_candidates = [(fa, imp) for (fa, imp) in eligible if fa.get("region_slug") == club_region_slug]

    pool_to_score = eligible
    if not allow_import_pick:
        if domestic_only:
            pool_to_score = domestic_only
        elif same_region_candidates:
            pool_to_score = same_region_candidates

    # Nếu còn thiếu role cụ thể, ưu tiên ứng viên phủ role thiếu (hoặc Flex)
    if needed_roles:
        role_matched = [
            (fa, imp) for (fa, imp) in pool_to_score
            if fa.get("primary_role") in needed_roles
            or bool(fa.get("is_flex"))
            or fa.get("secondary_role") in needed_roles
        ]
        if role_matched:
            pool_to_score = role_matched
        else:
            # Thử mở rộng tìm trên toàn eligible cho role bắt buộc
            broad_matched = [
                (fa, imp) for (fa, imp) in eligible
                if (fa.get("primary_role") in needed_roles or bool(fa.get("is_flex")))
                and (not imp or allow_import_pick or not domestic_only)
            ]
            if broad_matched:
                pool_to_score = broad_matched

    def _score_candidate(item: Tuple[Dict[str, Any], bool]) -> float:
        fa, is_imp = item
        b = clamp_bonus(fa.get("bonus_rating", 0))
        score = b * 10.0
        if fa.get("primary_role") in needed_roles:
            score += 25.0
        elif fa.get("is_flex"):
            score += 22.0
        if not is_imp:
            score += 12.0 if openness <= 0.15 else 4.0
        elif fa.get("region_slug") == club_region_slug:
            score += 2.0
        # Yếu tố ngẫu nhiên nhỏ giúp chuyển nhượng đa dạng
        score += r.uniform(0.0, 2.5)
        return score

    best_fa, _ = max(pool_to_score, key=_score_candidate)
    return best_fa


# ─────────────────────────────────────────────────────────────────────────────
# REALISTIC VCT ROSTERMANIA ENGINE (OFFSEASON & MID-SEASON TRANSFERS)
# ─────────────────────────────────────────────────────────────────────────────

POSTURE_LABELS: Dict[str, str] = {
    "reign": "👑 Giữ Khung Vô Địch / Cạnh Tranh",
    "brotherhood": "🤝 Gồng Vì Tình Anh Em",
    "superteam_patience": "💎 Super Team Cần Thêm Thời Gian",
    "retool": "🎯 Nâng Cấp Trọng Điểm",
    "rebuild": "🔥 Đập Đi Xây Lại (Rebuild)",
    "midseason_fix": "⚡ Điều Chỉnh Giữa Mùa",
}


def determine_club_offseason_posture(
    club_short_code: str,
    club_country_code: str,
    club_region_slug: str,
    is_partner: bool,
    starters: List[Dict[str, Any]],
    best_intl_rank: Optional[int] = None,
    best_regional_rank: Optional[int] = None,
    intl_appearances: int = 0,
    consecutive_poor_years: int = 0,
    owner_tier: int = 2,
    cash_reserve: int = 900,
    consecutive_deficit_years: int = 0,
    active_scenarios: Optional[List[str]] = None,
    rng: random.Random | None = None,
) -> Dict[str, Any]:
    """Xác định chiến lược nhân sự cuối mùa của 1 CLB giống VCT ngoài đời (gắn gốc tài chính & kịch bản):
    - Đội vô địch / Á quân Quốc tế giữ khung cực cao (~85-90%).
    - Đội dính Khủng hoảng Bán máu / Siết ngân sách / Thủng gồng lỗ chuyển sang Rebuild thắt lưng buộc bụng.
    - Đội giàu vốn / Đại gia bơm tiền / Luxury All-in tăng mạnh xu hướng săn sao và kiên nhẫn bộ khung.
    """
    from engine.finance import get_owner_profile

    r = rng or random
    sc_set = set(active_scenarios or [])
    o_tier = max(1, min(4, int(owner_tier or 2)))
    reserve = int(cash_reserve if cash_reserve is not None else 900)
    deficits = max(0, int(consecutive_deficit_years or 0))
    loss_tol = int(get_owner_profile(o_tier)["loss_tolerance_k"])

    bonus_sum = sum(clamp_bonus(p.get("bonus_rating", 0)) for p in starters)
    stars_count = sum(1 for p in starters if clamp_bonus(p.get("bonus_rating", 0)) >= 3)
    avg_tenure = (
        sum(int(p.get("seasons_played", 0) or 0) for p in starters) / max(1, len(starters))
    )
    openness = get_club_import_openness(club_short_code, club_country_code)
    is_rich_backed = (o_tier >= 4 and reserve >= 1400) or (reserve >= 2000) or bool(sc_set & {"SC_OIL_TYCOON", "SC_LUXURY_ALL_IN", "SC_SUPER_TEAM", "SC_MEGA_SPONSOR"})

    # 0a. Áp lực kịch bản tài chính / cạn vốn không còn khả năng gồng lỗ -> Bắt buộc thanh lọc giảm lương
    if ("SC_FIRE_SALE" in sc_set) or ("SC_OWNER_AUSTERITY" in sc_set and best_intl_rank is None) or (reserve < -loss_tol) or (deficits >= 2 and o_tier <= 2 and best_intl_rank is None):
        return {
            "posture": "rebuild",
            "label": POSTURE_LABELS["rebuild"],
            "cuts_target": 2 if "SC_FIRE_SALE" not in sc_set else 3,
            "poach_appetite": 0.12,
            "reason": "📉 Thắt chặt tài chính / Bán máu: Quỹ dự trữ suy giảm và hết ngưỡng gồng lỗ, buộc phải giải phóng sao lương cao.",
        }

    # 0b. Kịch bản Đại gia bơm tiền / Super Team / Vung tiền phá trần -> Bạo chi săn ngôi sao
    if sc_set & {"SC_OIL_TYCOON", "SC_LUXURY_ALL_IN", "SC_SUPER_TEAM"}:
        return {
            "posture": "retool",
            "label": POSTURE_LABELS["retool"],
            "cuts_target": 1 if len(starters) >= 5 else 0,
            "poach_appetite": 0.84,
            "reason": "💰 Giới chủ kích hoạt gói bơm vốn / Super Team, sẵn sàng săn các ngôi sao lớn trên thị trường.",
        }

    # 1. Đương kim vô địch / Chung kết Quốc tế hoặc Vô địch Quốc nội
    if best_intl_rank in (1, 2) or best_regional_rank == 1:
        keep_prob = 0.90 if best_intl_rank == 1 else (0.86 if best_intl_rank == 2 else 0.78)
        if r.random() < keep_prob:
            return {
                "posture": "reign",
                "label": POSTURE_LABELS["reign"],
                "cuts_target": 0,
                "poach_appetite": 0.22 if is_rich_backed else 0.14,
                "reason": "Giữ nguyên bộ khung chiến thắng sau mùa giải rực rỡ.",
            }
        return {
            "posture": "retool",
            "label": POSTURE_LABELS["retool"],
            "cuts_target": 1,
            "poach_appetite": 0.62 if is_rich_backed else 0.45,
            "reason": "Tinh chỉnh nhẹ 1 mảnh ghép để giữ vững vị thế dẫn đầu.",
        }

    # 2. Nhóm Top 4 Khu vực / có vé Quốc tế
    if intl_appearances >= 1 or (best_regional_rank is not None and best_regional_rank <= 4):
        roll = r.random()
        if roll < 0.42:
            return {
                "posture": "reign",
                "label": POSTURE_LABELS["reign"],
                "cuts_target": 0,
                "poach_appetite": 0.42 if is_rich_backed else 0.30,
                "reason": "Tiếp tục tin tưởng đội hình đã lọt vào nhóm cạnh tranh hàng đầu.",
            }
        if roll < 0.56 and (avg_tenure >= 1.5 or openness <= 0.14):
            return {
                "posture": "brotherhood",
                "label": POSTURE_LABELS["brotherhood"],
                "cuts_target": 0,
                "poach_appetite": 0.12,
                "reason": "🤝 Gồng vì tình anh em: Dù suýt chạm đỉnh vinh quang, toàn đội quyết giữ khung đi tiếp cùng nhau.",
            }
        return {
            "posture": "retool",
            "label": POSTURE_LABELS["retool"],
            "cuts_target": 1 if r.random() < 0.72 else 2,
            "poach_appetite": 0.68 if is_rich_backed else (0.55 if is_partner else 0.35),
            "reason": "Cải thiện 1-2 vị trí còn thiếu sắc bén để bứt phá lên ngôi vương.",
        }

    # 3. Nhóm thất vọng / bỏ lỡ Playoffs hoặc không đi Quốc tế
    is_superteam = (bonus_sum >= 7) or (stars_count >= 2)
    patience_prob = 0.68 if (o_tier >= 4 and reserve >= 1000) else 0.52
    if is_superteam and consecutive_poor_years < 1 and r.random() < patience_prob:
        return {
            "posture": "superteam_patience",
            "label": POSTURE_LABELS["superteam_patience"],
            "cuts_target": 0 if r.random() < 0.68 else 1,
            "poach_appetite": 0.42 if is_rich_backed else 0.28,
            "reason": "💎 Super Team cần thêm thời gian: Giới chủ có đủ tài chính gồng lỗ giữ dàn sao thêm 1 mùa giải.",
        }

    # Cơ chế "Gồng vì tình anh em" (càng gắn bó lâu & bản sắc nội địa càng dễ gồng, nhưng thua 2 năm liên tiếp sẽ giảm mạnh!)
    brotherhood_prob = 0.36 if consecutive_poor_years == 0 else 0.10
    if openness <= 0.14 or avg_tenure >= 2.0:
        brotherhood_prob += 0.08
    if r.random() < brotherhood_prob:
        return {
            "posture": "brotherhood",
            "label": POSTURE_LABELS["brotherhood"],
            "cuts_target": 0,
            "poach_appetite": 0.10,
            "reason": "🤝 Gồng vì tình anh em: Thành tích chưa tốt nhưng cả đội gắn kết như gia đình, quyết giữ khung làm lại.",
        }

    if r.random() < (0.58 if consecutive_poor_years >= 1 else 0.42):
        return {
            "posture": "rebuild",
            "label": POSTURE_LABELS["rebuild"],
            "cuts_target": 2 if r.random() < 0.65 else 3,
            "poach_appetite": 0.60 if is_rich_backed else (0.50 if is_partner else 0.25),
            "reason": "🔥 Đập đi xây lại đội hình sau mùa giải trắng tay đáng thất vọng.",
        }

    return {
        "posture": "retool",
        "label": POSTURE_LABELS["retool"],
        "cuts_target": 1 if r.random() < 0.60 else 2,
        "poach_appetite": 0.58 if is_rich_backed else (0.48 if is_partner else 0.30),
        "reason": "Thay máu 1-2 mắt xích yếu để tìm lại phong độ.",
    }


def _roster_is_role_valid_after_swap(
    starters: List[Dict[str, Any]],
    remove_idx: Optional[int],
    add_player: Dict[str, Any],
) -> bool:
    cand = [p for i, p in enumerate(starters) if i != remove_idx] + [add_player]
    if len(cand) > MAX_STARTERS:
        return False
    if len(cand) < MAX_STARTERS:
        return True
    ok, _, _ = check_4_roles_covered(cand)
    return ok


def generate_rostermania_plan(
    clubs: List[Dict[str, Any]],
    free_agents: List[Dict[str, Any]],
    next_year: int,
    rng: random.Random | None = None,
) -> Dict[str, Any]:
    """Mô phỏng toàn bộ Thị trường Chuyển nhượng Tiền mùa giải trên snapshot in-memory:
    - Quyết định CLB: Giữ khung / Gồng tình anh em / Super Team / Retool / Rebuild
    - Đẩy xuống Bench, Thanh lý Tự do, Chiêu mộ giữa các CLB (Poach), Đôn Bench, Ký FA & Dự bị #6.
    Đảm bảo 100% CLB sau kế hoạch đều hợp lệ (5 Starters, 4 Core Roles, <= 2 Imports, <= Salary Cap).
    """
    r = rng or random
    # Deep working copies so draft generation stays strictly pure / non-mutating
    c_states: Dict[int, Dict[str, Any]] = {}
    for c in clubs:
        c_states[int(c["id"])] = {
            **c,
            "starters": [dict(p) for p in c.get("starters", [])],
            "bench": [dict(p) for p in c.get("bench", [])],
            "poach_losses": 0,
        }

    fa_pool: List[Dict[str, Any]] = [dict(f) for f in free_agents]
    existing_igns = {
        str(p.get("ign", "")).lower()
        for cs in c_states.values()
        for p in (cs["starters"] + cs["bench"])
    } | {str(f.get("ign", "")).lower() for f in fa_pool}

    moves: List[Dict[str, Any]] = []
    locked_player_keys: set[Any] = set()
    posture_counts: Dict[str, int] = {}

    def _p_key(p: Dict[str, Any]) -> Any:
        return p.get("id") if p.get("id") is not None else p.get("temp_key")

    def _record_move(
        club_d: Dict[str, Any],
        action_type: str,
        player_d: Optional[Dict[str, Any]],
        headline: str,
        reason: str,
        from_club: Optional[Dict[str, Any]] = None,
        to_club: Optional[Dict[str, Any]] = None,
        salary: int = 0,
        contract_years: int = 0,
        buyout_fee: int = 0,
        contract_type: str = "",
        signing_bonus: int = 0,
        featured: bool = False,
    ):
        moves.append({
            "move_id": f"mv_{next_year}_{len(moves) + 1}",
            "club_id": club_d["id"],
            "club_code": club_d["short_code"],
            "club_name": club_d["name"],
            "region_slug": club_d.get("region_slug", "pacific"),
            "posture": club_d.get("posture", "retool"),
            "posture_label": club_d.get("posture_label", ""),
            "action_type": action_type,
            "player_id": player_d.get("id") if player_d else None,
            "rookie_temp_key": player_d.get("temp_key") if player_d else None,
            "player_ign": player_d.get("ign") if player_d else None,
            "player_age": player_d.get("age") if player_d else None,
            "player_bonus": clamp_bonus(player_d.get("bonus_rating", 0)) if player_d else 0,
            "player_role": ("✨ Flex" if player_d.get("is_flex") else player_d.get("primary_role")) if player_d else "",
            "player_is_igl": bool(player_d.get("is_igl")) if player_d else False,
            "player_nat": player_d.get("nationality") if player_d else "",
            "player_flag": player_d.get("nationality_flag", "🏳️") if player_d else "",
            "target_slot": player_d.get("roster_slot", "starter") if player_d else None,
            "from_club_id": from_club["id"] if from_club else None,
            "from_club_code": from_club["short_code"] if from_club else None,
            "to_club_id": to_club["id"] if to_club else None,
            "to_club_code": to_club["short_code"] if to_club else None,
            "salary": int(salary),
            "contract_years": int(contract_years or 0),
            "contract_type": contract_type,
            "buyout_fee": int(buyout_fee or 0),
            "signing_bonus": int(signing_bonus or 0),
            "total_value_k": int(salary) * max(1, int(contract_years or 1)) if int(contract_years or 0) > 0 else 0,
            "headline": headline,
            "reason": reason,
            "is_featured": featured or (action_type in ("club_transfer", "stay_brotherhood", "stay_superteam")) or (player_d and clamp_bonus(player_d.get("bonus_rating", 0)) >= 3) or buyout_fee >= 300,
            "approved": True,
        })

    # Phase 1: Determine Offseason Posture per club
    ordered_cids = list(c_states.keys())
    r.shuffle(ordered_cids)
    for cid in ordered_cids:
        cs = c_states[cid]
        pos = determine_club_offseason_posture(
            club_short_code=cs["short_code"],
            club_country_code=cs["country_code"],
            club_region_slug=cs["region_slug"],
            is_partner=bool(cs.get("is_partner")),
            starters=cs["starters"],
            best_intl_rank=cs.get("best_intl_rank"),
            best_regional_rank=cs.get("best_regional_rank"),
            intl_appearances=int(cs.get("intl_appearances", 0)),
            consecutive_poor_years=int(cs.get("consecutive_poor_years", 0)),
            owner_tier=int(cs.get("owner_tier", 2)),
            cash_reserve=int(cs.get("cash_reserve", 900)),
            consecutive_deficit_years=int(cs.get("consecutive_deficit_years", 0)),
            active_scenarios=cs.get("active_scenarios"),
            rng=r,
        )
        cs["posture"] = pos["posture"]
        cs["posture_label"] = pos["label"]
        cs["cuts_target"] = pos["cuts_target"]
        cs["poach_appetite"] = pos["poach_appetite"]
        cs["posture_reason"] = pos["reason"]
        posture_counts[pos["posture"]] = posture_counts.get(pos["posture"], 0) + 1

        if pos["posture"] == "brotherhood":
            _record_move(
                cs, "stay_brotherhood", None,
                f"🤝 {cs['short_code']} gồng vì tình anh em — Giữ nguyên khung đội hình",
                pos["reason"], featured=True,
            )
        elif pos["posture"] == "superteam_patience":
            _record_move(
                cs, "stay_superteam", None,
                f"💎 {cs['short_code']} kiên nhẫn với Super Team thêm 1 mùa",
                pos["reason"], featured=True,
            )

    # Phase 2: Proactive Cuts, Benchings & LFT Releases
    for cid in ordered_cids:
        cs = c_states[cid]
        cuts = int(cs.get("cuts_target", 0))
        if cuts <= 0 or not cs["starters"]:
            continue

        cap = int(cs["salary_cap"])
        # Vulnerability score: prefers dropping low bonus, older, non-core duplicate roles
        role_freq: Dict[str, int] = {}
        for sp in cs["starters"]:
            role_freq[sp.get("primary_role", "Duelist")] = role_freq.get(sp.get("primary_role", "Duelist"), 0) + 1

        def _vuln(sp: Dict[str, Any]) -> float:
            b = clamp_bonus(sp.get("bonus_rating", 0))
            dup = 6.0 if role_freq.get(sp.get("primary_role", ""), 0) > 1 else 0.0
            age_pen = max(0, int(sp.get("age", 20)) - 25) * 1.4
            # Protect franchise +3..+5 stars unless full rebuild
            star_shield = -25.0 if (b >= 3 and cs["posture"] != "rebuild") else 0.0
            # Easier to part with expiring contracts than eating buyout on 3-year deals
            c_end = sp.get("contract_end_year")
            exp_bonus = 7.0 if (c_end is not None and int(c_end) < next_year) else (-4.0 if (c_end is not None and int(c_end) >= next_year + 1) else 0.0)
            return (5 - b) * 10.0 + dup + age_pen + star_shield + exp_bonus + r.uniform(0.0, 2.5)

        ranked_drop = sorted(cs["starters"], key=_vuln, reverse=True)
        for target in ranked_drop[:cuts]:
            if len(cs["starters"]) <= 2:
                break
            b_val = clamp_bonus(target.get("bonus_rating", 0))
            if b_val >= 4 and cs["posture"] != "rebuild":
                continue

            cs["starters"].remove(target)
            cur_pay = calculate_roster_payroll(cs["starters"], cs["bench"])
            bench_sal = calculate_player_salary(b_val, bool(target.get("is_flex") or target.get("primary_role") == "Flex"), "bench")

            can_bench = (
                len(cs["bench"]) < MAX_BENCH
                and cur_pay + bench_sal <= cap
                and ((b_val >= 1 or bool(cs.get("is_partner"))) and r.random() < (0.58 if cs.get("is_partner") else 0.35))
            )
            if can_bench:
                target_copy = dict(target)
                target_copy["roster_slot"] = "bench"
                target_copy["salary"] = bench_sal
                cs["bench"].append(target_copy)
                _record_move(
                    cs, "benched", target_copy,
                    f"⬇️ {cs['short_code']} đẩy {target['ign']} xuống ghế Dự bị",
                    f"{cs['posture_reason']} (Nhường slot đội hình chính, lương dự bị ${bench_sal}K).",
                    salary=bench_sal,
                )
            else:
                target_copy = dict(target)
                target_copy["roster_slot"] = "free_agent"
                target_copy["club_id"] = None
                target_copy["contract_years"] = 0
                target_copy["contract_end_year"] = None
                target_copy["contract_type"] = "free_agent"
                target_copy["buyout_fee"] = 0
                rel_acc = target.get("accolades_summary") or {}
                target_copy["salary"] = calculate_dynamic_contract_offer(
                    b_val, age=int(target.get("age", 20)),
                    is_flex=bool(target.get("is_flex") or target.get("primary_role") == "Flex"),
                    is_igl=bool(target.get("is_igl")),
                    nationality=target.get("nationality", cs["country_code"]),
                    club_region_slug=cs["region_slug"],
                    roster_slot="free_agent",
                    contract_years=0,
                    salary_factor=float(target.get("salary_factor") or 1.0),
                    champions_titles=int(rel_acc.get("champions_titles", 0)),
                    masters_titles=int(rel_acc.get("masters_titles", 0)),
                    ewc_gauntlet_titles=int(rel_acc.get("ewc_gauntlet_titles", 0)),
                    intl_runners_up=int(rel_acc.get("intl_runners_up", 0)),
                    regional_titles=int(rel_acc.get("regional_titles", 0)),
                    tournament_mvps=int(rel_acc.get("tournament_mvps", 0)),
                    mvp_count=int(rel_acc.get("mvp_count", 0)),
                    svp_count=int(rel_acc.get("svp_count", 0)),
                    world_poty_count=int(rel_acc.get("world_poty_count", 0)),
                    world_top3_count=int(rel_acc.get("world_top3_count", 0)),
                    world_top10_count=int(rel_acc.get("world_top10_count", 0)),
                    regional_role_1st=int(rel_acc.get("regional_role_1st", 0)),
                    regional_role_top3=int(rel_acc.get("regional_role_top3", 0)),
                    deterministic=True,
                )["salary"]
                fa_pool.append(target_copy)
                _record_move(
                    cs, "released", target_copy,
                    f"🚪 {target['ign']} chia tay {cs['short_code']} ra thị trường Tự do",
                    cs["posture_reason"],
                    from_club=cs, salary=0,
                )

    # Phase 3: Club-to-Club Poach / Buyout Market (between different VCT teams!)
    buyers = [
        cid for cid in ordered_cids
        if c_states[cid]["posture"] in ("retool", "rebuild", "reign", "superteam_patience")
        and (len(c_states[cid]["starters"]) < MAX_STARTERS or any(clamp_bonus(sp.get("bonus_rating", 0)) <= 1 for sp in c_states[cid]["starters"]))
    ]
    buyers.sort(key=lambda cid: (1 if c_states[cid].get("is_partner") else 0, c_states[cid].get("poach_appetite", 0.2), r.random()), reverse=True)

    club_transfers_done = 0
    max_club_transfers = 26

    for buyer_id in buyers:
        if club_transfers_done >= max_club_transfers:
            break
        buyer = c_states[buyer_id]
        if r.random() > float(buyer.get("poach_appetite", 0.2)):
            continue
        if len(buyer["starters"]) >= MAX_STARTERS and not buyer.get("is_partner") and buyer["posture"] == "reign":
            continue

        cap = int(buyer["salary_cap"])
        cur_pay = calculate_roster_payroll(buyer["starters"], buyer["bench"])
        open_slot = len(buyer["starters"]) < MAX_STARTERS

        swap_idx: Optional[int] = None
        if not open_slot:
            # Find weakest starter (<= +1) to replace or bench
            weakest = min(enumerate(buyer["starters"]), key=lambda item: (clamp_bonus(item[1].get("bonus_rating", 0)), -int(item[1].get("age", 20))))
            if clamp_bonus(weakest[1].get("bonus_rating", 0)) > 1:
                continue
            swap_idx = weakest[0]

        freed_sal = int(buyer["starters"][swap_idx].get("salary", 60)) if swap_idx is not None else 0
        budget_avail = cap - cur_pay + freed_sal

        buyer_openness = get_club_import_openness(buyer["short_code"], buyer["country_code"])
        allow_import = r.random() < buyer_openness
        base_starters = [p for i, p in enumerate(buyer["starters"]) if i != swap_idx]
        cur_cross_imports = sum(1 for sp in base_starters if is_cross_region_import(sp.get("nationality", ""), buyer["region_slug"]))

        best_candidate = None
        best_score = -1.0

        for src_id, src in c_states.items():
            if src_id == buyer_id or src["poach_losses"] >= 2:
                continue
            # Scan Bench first (easier buyout!), then starters from non-reign / struggling teams
            cand_pools = [(b_p, "bench", True) for b_p in src["bench"]]
            if src["posture"] not in ("reign", "brotherhood"):
                cand_pools += [(s_p, "starter", False) for s_p in src["starters"] if len(src["starters"]) > 3]
            elif buyer.get("is_partner") and not src.get("is_partner"):
                # Rare tier-up poach: Partner org buys out non-partner standout
                cand_pools += [(s_p, "starter", False) for s_p in src["starters"] if len(src["starters"]) > 3 and clamp_bonus(s_p.get("bonus_rating", 0)) >= 2]

            for cand_p, src_slot, is_bench_target in cand_pools:
                pkey = _p_key(cand_p)
                if pkey in locked_player_keys:
                    continue
                # Non-partner clubs cannot poach active starters away from Partner orgs
                if (not is_bench_target) and src.get("is_partner") and not buyer.get("is_partner"):
                    continue
                cb = clamp_bonus(cand_p.get("bonus_rating", 0))
                # Franchise superstars (+4/+5) at a Partner org stay fiercely loyal unless benched or rebuilding
                if (not is_bench_target) and src.get("is_partner") and src["posture"] != "rebuild" and cb >= 4 and r.random() > 0.20:
                    continue
                min_b = 1 if is_bench_target or open_slot else 2
                if cb < min_b:
                    continue
                c_is_flex = bool(cand_p.get("is_flex") or cand_p.get("primary_role") == "Flex")
                c_end = cand_p.get("contract_end_year")
                yrs_left = max(0, int(c_end) - (next_year - 1)) if c_end is not None else 0
                buyout_cost = int(cand_p.get("buyout_fee") or 0) if yrs_left > 0 else 0
                if yrs_left > 0 and buyout_cost <= 0:
                    buyout_cost = calculate_buyout_fee(
                        int(cand_p.get("salary") or 60), yrs_left, cb,
                        roster_slot=src_slot, is_partner=bool(src.get("is_partner")),
                    )
                # Rich clubs pay buyouts; budget-constrained clubs prefer bench/expiring targets
                from engine.finance import get_owner_profile as _gop
                buyer_loss_tol = int(_gop(int(buyer.get("owner_tier", 2)))["loss_tolerance_k"])
                if buyout_cost > 0 and (int(buyer.get("cash_reserve", 900)) - buyout_cost) < -buyer_loss_tol:
                    continue

                new_yrs = choose_contract_years(
                    cb, int(cand_p.get("age", 21)),
                    is_partner=bool(buyer.get("is_partner")),
                    is_igl=bool(cand_p.get("is_igl")),
                    rng=r,
                )
                c_acc = cand_p.get("accolades_summary") or {}
                offer = calculate_dynamic_contract_offer(
                    bonus_rating=cb,
                    age=int(cand_p.get("age", 21)),
                    is_flex=c_is_flex,
                    is_igl=bool(cand_p.get("is_igl")),
                    nationality=cand_p.get("nationality", buyer["country_code"]),
                    club_region_slug=buyer["region_slug"],
                    club_country_code=buyer["country_code"],
                    is_partner=bool(buyer.get("is_partner")),
                    owner_tier=int(buyer.get("owner_tier", 2)),
                    roster_slot="starter",
                    contract_years=new_yrs,
                    salary_factor=float(cand_p.get("salary_factor") or 1.0),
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
                    is_bidding_war=((cb >= 3 or int(c_acc.get("champions_titles", 0)) > 0 or int(c_acc.get("world_top3_count", 0)) > 0 or int(c_acc.get("world_poty_count", 0)) > 0) and r.random() < 0.45),
                    rng=r,
                )
                new_sal = int(offer["salary"])
                if new_sal > budget_avail:
                    continue
                nat = cand_p.get("nationality", "")
                cross_reg = is_cross_region_import(nat, buyer["region_slug"])
                if cross_reg:
                    if cur_cross_imports >= MAX_FOREIGN_STARTERS:
                        continue
                    # Cross-region blockbuster transfers happen occasionally, not every window
                    if r.random() > 0.35:
                        continue
                c_foreign = is_foreign_player(nat, buyer["country_code"], buyer["region_slug"])
                if c_foreign and not allow_import:
                    # Strictly respect domestic identity unless same-region non-strict fallback applies
                    if buyer_openness <= 0.12 or cand_p.get("region_slug") != buyer["region_slug"]:
                        continue
                if not _roster_is_role_valid_after_swap(buyer["starters"], swap_idx, cand_p):
                    continue

                same_reg_bonus = 16.0 if cand_p.get("region_slug") == buyer["region_slug"] else 0.0
                partner_pull = 8.0 if (buyer.get("is_partner") and not src.get("is_partner")) else 0.0
                buyout_drag = min(14.0, buyout_cost / 65.0)
                score = cb * 12.0 + same_reg_bonus + partner_pull + (6.0 if is_bench_target else 0.0) + (8.0 if not c_foreign else 0.0) - buyout_drag + r.uniform(0.0, 4.0)
                if score > best_score:
                    best_score = score
                    best_candidate = (src, cand_p, src_slot, offer, buyout_cost)

        if best_candidate:
            src, cand_p, src_slot, offer, buyout_cost = best_candidate
            new_sal = int(offer["salary"])
            new_yrs = int(offer["contract_years"])
            if swap_idx is not None:
                # Outgoing player at buyer gets benched or released
                outgoing = buyer["starters"].pop(swap_idx)
                locked_player_keys.add(_p_key(outgoing))
                ob = clamp_bonus(outgoing.get("bonus_rating", 0))
                out_bench_sal = calculate_player_salary(ob, bool(outgoing.get("is_flex") or outgoing.get("primary_role") == "Flex"), "bench")
                if len(buyer["bench"]) < MAX_BENCH and (calculate_roster_payroll(buyer["starters"], buyer["bench"]) + new_sal + out_bench_sal <= cap):
                    out_copy = dict(outgoing)
                    out_copy["roster_slot"] = "bench"
                    out_copy["salary"] = out_bench_sal
                    buyer["bench"].append(out_copy)
                    _record_move(
                        buyer, "benched", out_copy,
                        f"⬇️ {buyer['short_code']} đẩy {outgoing['ign']} xuống Dự bị để nhường chỗ cho {cand_p['ign']}",
                        f"Nâng cấp đội hình chính tại {buyer['short_code']}.",
                        salary=out_bench_sal,
                    )
                else:
                    out_copy = dict(outgoing)
                    out_copy["roster_slot"] = "free_agent"
                    out_copy["club_id"] = None
                    out_copy["contract_years"] = 0
                    out_copy["contract_end_year"] = None
                    out_copy["contract_type"] = "free_agent"
                    out_copy["buyout_fee"] = 0
                    out_copy["salary"] = calculate_player_salary(ob, bool(outgoing.get("is_flex") or outgoing.get("primary_role") == "Flex"), "free_agent")
                    fa_pool.append(out_copy)
                    _record_move(
                        buyer, "released", out_copy,
                        f"🚪 {outgoing['ign']} rời {buyer['short_code']} sau khi đội chiêu mộ {cand_p['ign']}",
                        f"Nhường suất Starter cho bản hợp đồng mới.",
                        from_club=buyer, salary=0,
                    )

            # Remove from source club & add to buyer
            if src_slot == "bench":
                src["bench"].remove(cand_p)
            else:
                src["starters"].remove(cand_p)
                src["poach_losses"] += 1

            # Update in-memory treasury with buyout transfer
            if buyout_cost > 0:
                buyer["cash_reserve"] = int(buyer.get("cash_reserve", 900)) - buyout_cost
                src["cash_reserve"] = int(src.get("cash_reserve", 900)) + buyout_cost

            moved_p = dict(cand_p)
            moved_p["club_id"] = buyer["id"]
            moved_p["roster_slot"] = "starter"
            moved_p["salary"] = new_sal
            moved_p["contract_years"] = new_yrs
            moved_p["contract_start_year"] = next_year
            moved_p["contract_end_year"] = next_year + new_yrs - 1
            moved_p["contract_type"] = offer["contract_type"]
            moved_p["buyout_fee"] = offer["buyout_fee"]
            moved_p["signing_bonus"] = offer["signing_bonus"]
            buyer["starters"].append(moved_p)
            locked_player_keys.add(_p_key(moved_p))
            club_transfers_done += 1

            total_disp = format_usd_k_short(offer["total_value_k"])
            buyout_note = f" · Buyout {format_usd_k_short(buyout_cost)}" if buyout_cost > 0 else " · Miễn phí"
            hl_prefix = "💣 BOM TẤN BUYOUT" if buyout_cost >= 250 else "🔁 BOM TẤN"
            _record_move(
                buyer, "club_transfer", moved_p,
                f"{hl_prefix}: {buyer['short_code']} chiêu mộ {cand_p['ign']} từ {src['short_code']}",
                f"{offer['contract_type_meta']['label']} · HĐ {new_yrs} năm ({next_year}–{next_year + new_yrs - 1}) · ${new_sal}K/năm (Tổng {total_disp}){buyout_note}.",
                from_club=src, to_club=buyer,
                salary=new_sal, contract_years=new_yrs,
                buyout_fee=buyout_cost, contract_type=offer["contract_type"],
                signing_bonus=offer["signing_bonus"],
                featured=True,
            )

    # Phase 4: Fill Every Club Back to 5 Valid Starters (Bench Promotions -> FA Signings -> Academy Callups) + 6th-Man Bench Signings
    for cid in ordered_cids:
        cs = c_states[cid]
        cap = int(cs["salary_cap"])

        def _min_projected_pay() -> int:
            open_s = max(0, MAX_STARTERS - len(cs["starters"]))
            return calculate_roster_payroll(cs["starters"], cs["bench"]) + open_s * 60

        # Trim cap / foreign limit if rating increases or scenario cap cuts pushed projected payroll over cap
        while _min_projected_pay() > cap and cs["bench"]:
            pr_b = max(cs["bench"], key=lambda x: int(x.get("salary", 60)))
            cs["bench"].remove(pr_b)
            fa_pool.append({
                **pr_b,
                "club_id": None,
                "roster_slot": "free_agent",
                "salary": calculate_player_salary(pr_b.get("bonus_rating", 0), bool(pr_b.get("is_flex") or pr_b.get("primary_role") == "Flex"), "free_agent"),
            })
            _record_move(cs, "released", pr_b, f"🚪 {pr_b['ign']} rời ghế dự bị {cs['short_code']} (Quỹ lương)", "Cân đối quỹ lương.", from_club=cs)

        while _min_projected_pay() > cap and cs["starters"]:
            pr_s = max(cs["starters"], key=lambda x: int(x.get("salary", 60)))
            cs["starters"].remove(pr_s)
            fa_pool.append({
                **pr_s,
                "club_id": None,
                "roster_slot": "free_agent",
                "salary": calculate_player_salary(pr_s.get("bonus_rating", 0), bool(pr_s.get("is_flex") or pr_s.get("primary_role") == "Flex"), "free_agent"),
            })
            _record_move(cs, "released", pr_s, f"🚪 {pr_s['ign']} chia tay {cs['short_code']} do trần quỹ lương", "Vượt trần Salary Cap CLB.", from_club=cs)

        # Promote from Bench if starter slot open
        while len(cs["starters"]) < MAX_STARTERS and cs["bench"]:
            cand_b = max(cs["bench"], key=lambda x: clamp_bonus(x.get("bonus_rating", 0)))
            cs["bench"].remove(cand_b)
            n_sal = calculate_player_salary(cand_b.get("bonus_rating", 0), bool(cand_b.get("is_flex") or cand_b.get("primary_role") == "Flex"), "starter")
            cur_pay = calculate_roster_payroll(cs["starters"], cs["bench"])
            is_imp = is_cross_region_import(cand_b.get("nationality", ""), cs["region_slug"])
            cur_imp = sum(1 for sp in cs["starters"] if is_cross_region_import(sp.get("nationality", ""), cs["region_slug"]))
            if cur_pay + n_sal <= cap and (not is_imp or cur_imp < MAX_FOREIGN_STARTERS):
                prom_p = {**cand_b, "roster_slot": "starter", "salary": n_sal}
                cs["starters"].append(prom_p)
                _record_move(
                    cs, "promoted", prom_p,
                    f"⬆️ {cs['short_code']} đôn {prom_p['ign']} từ Dự bị lên Đội hình chính",
                    f"Đảm nhận vị trí Starter mùa {next_year} (${n_sal}K/mùa).",
                    to_club=cs, salary=n_sal,
                )
            else:
                fa_pool.append({**cand_b, "club_id": None, "roster_slot": "free_agent"})
                _record_move(cs, "released", cand_b, f"🚪 {cand_b['ign']} rời {cs['short_code']} thành Free Agent", "Không phù hợp slot/quỹ lương.", from_club=cs)

        # Sign from FA Pool until 5 Starters AND 4 Core Roles satisfied
        guard = 0
        while (len(cs["starters"]) < MAX_STARTERS or not check_4_roles_covered(cs["starters"])[0]) and guard < 8:
            guard += 1
            if len(cs["starters"]) >= MAX_STARTERS:
                roles_ok, _, missing = check_4_roles_covered(cs["starters"])
                if roles_ok or not missing:
                    break
                rcnt: Dict[str, int] = {}
                for sp in cs["starters"]:
                    rcnt[sp.get("primary_role", "Duelist")] = rcnt.get(sp.get("primary_role", "Duelist"), 0) + 1
                dups = [sp for sp in cs["starters"] if rcnt.get(sp.get("primary_role", ""), 0) > 1]
                drop_p = min(dups or cs["starters"], key=lambda x: clamp_bonus(x.get("bonus_rating", 0)))
                cs["starters"].remove(drop_p)
                fa_pool.append({**drop_p, "club_id": None, "roster_slot": "free_agent"})
                _record_move(cs, "released", drop_p, f"🚪 {drop_p['ign']} rời {cs['short_code']} để cân đối Role", "Tái cơ cấu phủ đủ 4 Role.", from_club=cs)

            slots_left = MAX_STARTERS - len(cs["starters"])
            reserve = max(0, (slots_left - 1) * 60)
            budget_now = max(0, cap - calculate_roster_payroll(cs["starters"], cs["bench"]) - reserve)
            _, _, missing_roles = check_4_roles_covered(cs["starters"])
            needed = missing_roles if (missing_roles and (len(missing_roles) >= slots_left or len(cs["starters"]) >= 3)) else (missing_roles or list(CORE_ROLES))
            foreign_cnt = sum(1 for sp in cs["starters"] if is_cross_region_import(sp.get("nationality", ""), cs["region_slug"]))

            chosen_fa = pick_ai_replacement_player(
                free_agents=fa_pool,
                needed_roles=needed,
                club_short_code=cs["short_code"],
                club_country_code=cs["country_code"],
                club_region_slug=cs["region_slug"],
                current_foreign_count=foreign_cnt,
                remaining_budget=budget_now,
                rng=r,
            )
            if chosen_fa:
                fa_pool.remove(chosen_fa)
                signed_p = dict(chosen_fa)
                fa_yrs = choose_contract_years(
                    clamp_bonus(signed_p.get("bonus_rating", 0)),
                    int(signed_p.get("age", 21)),
                    is_partner=bool(cs.get("is_partner")),
                    is_igl=bool(signed_p.get("is_igl")),
                    rng=r,
                )
                fa_acc = signed_p.get("accolades_summary") or {}
                fa_offer = calculate_dynamic_contract_offer(
                    bonus_rating=clamp_bonus(signed_p.get("bonus_rating", 0)),
                    age=int(signed_p.get("age", 21)),
                    is_flex=bool(signed_p.get("is_flex") or signed_p.get("primary_role") == "Flex"),
                    is_igl=bool(signed_p.get("is_igl")),
                    nationality=signed_p.get("nationality", cs["country_code"]),
                    club_region_slug=cs["region_slug"],
                    club_country_code=cs["country_code"],
                    is_partner=bool(cs.get("is_partner")),
                    owner_tier=int(cs.get("owner_tier", 2)),
                    roster_slot="starter",
                    contract_years=fa_yrs,
                    salary_factor=float(signed_p.get("salary_factor") or 1.0),
                    champions_titles=int(fa_acc.get("champions_titles", 0)),
                    masters_titles=int(fa_acc.get("masters_titles", 0)),
                    ewc_gauntlet_titles=int(fa_acc.get("ewc_gauntlet_titles", 0)),
                    intl_runners_up=int(fa_acc.get("intl_runners_up", 0)),
                    regional_titles=int(fa_acc.get("regional_titles", 0)),
                    tournament_mvps=int(fa_acc.get("tournament_mvps", 0)),
                    mvp_count=int(fa_acc.get("mvp_count", 0)),
                    svp_count=int(fa_acc.get("svp_count", 0)),
                    world_poty_count=int(fa_acc.get("world_poty_count", 0)),
                    world_top3_count=int(fa_acc.get("world_top3_count", 0)),
                    world_top10_count=int(fa_acc.get("world_top10_count", 0)),
                    regional_role_1st=int(fa_acc.get("regional_role_1st", 0)),
                    regional_role_top3=int(fa_acc.get("regional_role_top3", 0)),
                    is_bidding_war=((clamp_bonus(signed_p.get("bonus_rating", 0)) >= 3 or int(fa_acc.get("champions_titles", 0)) > 0 or int(fa_acc.get("world_top3_count", 0)) > 0 or int(fa_acc.get("world_poty_count", 0)) > 0) and r.random() < 0.35),
                    rng=r,
                )
                # Ensure signing fits strict budget_now (fallback to base salary / 3yr discount if needed)
                fa_sal = int(fa_offer["salary"])
                if fa_sal > budget_now:
                    base_fit = calculate_player_salary(
                        signed_p.get("bonus_rating", 0),
                        bool(signed_p.get("is_flex") or signed_p.get("primary_role") == "Flex"),
                        "starter",
                    )
                    fa_sal = min(budget_now, base_fit)
                    fa_offer["salary"] = max(40, fa_sal)
                    fa_offer["total_value_k"] = fa_offer["salary"] * fa_yrs
                    fa_offer["buyout_fee"] = calculate_buyout_fee(
                        fa_offer["salary"], fa_yrs, clamp_bonus(signed_p.get("bonus_rating", 0)),
                        roster_slot="starter", is_partner=bool(cs.get("is_partner")),
                    )
                signed_p["club_id"] = cs["id"]
                signed_p["roster_slot"] = "starter"
                signed_p["salary"] = fa_offer["salary"]
                signed_p["contract_years"] = fa_yrs
                signed_p["contract_start_year"] = next_year
                signed_p["contract_end_year"] = next_year + fa_yrs - 1
                signed_p["contract_type"] = fa_offer["contract_type"]
                signed_p["buyout_fee"] = fa_offer["buyout_fee"]
                signed_p["signing_bonus"] = fa_offer["signing_bonus"]
                cs["starters"].append(signed_p)
                _record_move(
                    cs, "signed_fa", signed_p,
                    f"🛒 {cs['short_code']} ký {signed_p['ign']} ({signed_p['primary_role']}, +{clamp_bonus(signed_p.get('bonus_rating', 0))})",
                    f"{fa_offer['contract_type_meta']['label']} · HĐ {fa_yrs} năm · ${signed_p['salary']}K/năm (Tổng {format_usd_k_short(fa_offer['total_value_k'])}).",
                    to_club=cs, salary=signed_p["salary"],
                    contract_years=fa_yrs, buyout_fee=0,
                    contract_type=fa_offer["contract_type"],
                    signing_bonus=fa_offer["signing_bonus"],
                )
            else:
                role_pick = needed[0] if needed else "Flex"
                rk = generate_rookie_player_dict(
                    country_code=cs["country_code"],
                    region_slug=cs["region_slug"],
                    debut_year=next_year,
                    role=role_pick,
                    existing_igns=existing_igns,
                    bonus_rating=0,
                    age=r.randint(17, 19),
                    rng=r,
                )
                rk_yrs = choose_contract_years(0, int(rk["age"]), is_partner=bool(cs.get("is_partner")), is_rookie=True, rng=r)
                rk_sal = _round_k5(r.randint(45, 65), minimum=40, maximum=60)
                rk["temp_key"] = f"acad_{next_year}_{cs['id']}_{guard}"
                rk["club_id"] = cs["id"]
                rk["roster_slot"] = "starter"
                rk["salary"] = rk_sal
                rk["contract_years"] = rk_yrs
                rk["contract_start_year"] = next_year
                rk["contract_end_year"] = next_year + rk_yrs - 1
                rk["contract_type"] = "rookie"
                rk["buyout_fee"] = calculate_buyout_fee(rk_sal, rk_yrs, 0, roster_slot="starter", is_partner=bool(cs.get("is_partner")))
                cs["starters"].append(rk)
                _record_move(
                    cs, "academy_callup", rk,
                    f"🌱 {cs['short_code']} đôn tân binh {rk['ign']} từ đội trẻ ({rk['primary_role']})",
                    f"HĐ Tân binh {rk_yrs} năm · ${rk_sal}K/năm (Tổng {format_usd_k_short(rk_sal * rk_yrs)}).",
                    to_club=cs, salary=rk_sal, contract_years=rk_yrs, contract_type="rookie",
                )

        # Optional 6th-man Bench Signing for wealthy Partner clubs
        rem_cap = cap - calculate_roster_payroll(cs["starters"], cs["bench"])
        if cs.get("is_partner") and len(cs["bench"]) == 0 and rem_cap >= 140 and r.random() < 0.18:
            eligible_bench = [
                f for f in fa_pool
                if int(f.get("age", 20)) <= 24
                and not is_foreign_player(f.get("nationality", ""), cs["country_code"], cs["region_slug"])
                and calculate_player_salary(f.get("bonus_rating", 0), bool(f.get("is_flex")), "bench") <= rem_cap
            ]
            if eligible_bench:
                pick_b = max(eligible_bench, key=lambda x: (clamp_bonus(x.get("bonus_rating", 0)), -int(x.get("age", 20))))
                fa_pool.remove(pick_b)
                b_yrs = choose_contract_years(clamp_bonus(pick_b.get("bonus_rating", 0)), int(pick_b.get("age", 20)), is_partner=True, is_rookie=True, rng=r)
                b_sal = calculate_player_salary(pick_b.get("bonus_rating", 0), bool(pick_b.get("is_flex") or pick_b.get("primary_role") == "Flex"), "bench")
                signed_b = {
                    **pick_b,
                    "club_id": cs["id"],
                    "roster_slot": "bench",
                    "salary": b_sal,
                    "contract_years": b_yrs,
                    "contract_start_year": next_year,
                    "contract_end_year": next_year + b_yrs - 1,
                    "contract_type": "rookie" if int(pick_b.get("age", 20)) <= 20 else "standard",
                    "buyout_fee": calculate_buyout_fee(b_sal, b_yrs, clamp_bonus(pick_b.get("bonus_rating", 0)), roster_slot="bench", is_partner=True),
                }
                cs["bench"].append(signed_b)
                _record_move(
                    cs, "signed_fa", signed_b,
                    f"🪑 {cs['short_code']} ký dự bị chiến lược {signed_b['ign']} (6-Man Roster)",
                    f"Bổ sung chiều sâu (+{clamp_bonus(signed_b.get('bonus_rating', 0))}, HĐ {b_yrs} năm · ${b_sal}K/năm).",
                    to_club=cs, salary=b_sal, contract_years=b_yrs, contract_type=signed_b["contract_type"],
                )

    action_priority = {
        "club_transfer": 0,
        "stay_brotherhood": 1,
        "stay_superteam": 2,
        "benched": 3,
        "promoted": 4,
        "signed_fa": 5,
        "academy_callup": 6,
        "released": 7,
    }
    moves.sort(key=lambda m: (action_priority.get(m["action_type"], 9), -int(m.get("player_bonus", 0))))

    return {
        "summary": {
            "total_moves": len(moves),
            "club_transfers_count": sum(1 for m in moves if m["action_type"] == "club_transfer"),
            "benched_count": sum(1 for m in moves if m["action_type"] == "benched"),
            "promoted_count": sum(1 for m in moves if m["action_type"] == "promoted"),
            "fa_signings_count": sum(1 for m in moves if m["action_type"] in ("signed_fa", "academy_callup")),
            "released_count": sum(1 for m in moves if m["action_type"] == "released"),
            "brotherhood_count": sum(1 for m in moves if m["action_type"] == "stay_brotherhood"),
            "superteam_count": sum(1 for m in moves if m["action_type"] == "stay_superteam"),
            "posture_counts": posture_counts,
        },
        "moves": moves,
    }


# ─────────────────────────────────────────────────────────────────────────────
# PLAYER MERIT STARS (THƯỞNG ẢO ⭐) & WARNING STRIKES (CẢNH CÁO ⚠️)
# ─────────────────────────────────────────────────────────────────────────────

GROWTH_THRESHOLD_BY_BONUS: Dict[int, int] = {
    0: 2,  # +0 -> +1: 2 ⭐
    1: 2,  # +1 -> +2: 2 ⭐
    2: 3,  # +2 -> +3: 3 ⭐
    3: 4,  # +3 -> +4: 4 ⭐
    4: 5,  # +4 -> +5 (Siêu sao thế hệ): 5 ⭐
}

WARNING_THRESHOLD_BY_BONUS: Dict[int, int] = {
    1: 3,  # +1 -> 0: 3 ⚠️
    2: 3,  # +2 -> +1: 3 ⚠️
    3: 2,  # +3 -> +2: 2 ⚠️
    4: 2,  # +4 -> +3: 2 ⚠️
    5: 2,  # +5 -> +4: 2 ⚠️
}


def get_growth_threshold(bonus: int) -> int:
    b = clamp_bonus(bonus)
    return int(GROWTH_THRESHOLD_BY_BONUS.get(b, 5))


def get_warning_threshold(bonus: int) -> int:
    b = clamp_bonus(bonus)
    return int(WARNING_THRESHOLD_BY_BONUS.get(b, 3))


def apply_merit_or_warning_delta(
    bonus: int,
    growth_points: int = 0,
    warning_points: int = 0,
    delta_stars: int = 0,
    delta_warnings: int = 0,
    direct_bonus_delta: int = 0,
) -> Dict[str, Any]:
    """Áp dụng Thưởng Ảo (⭐), Cảnh Cáo (⚠️) hoặc Thăng/Giảm trực tiếp vào đẳng cấp tuyển thủ:
    - ⭐ và ⚠️ triệt tiêu lẫn nhau trước khi tích lũy.
    - Tích đủ ngưỡng sẽ quy đổi tăng/giảm bonus thực [0..5].
    - Chặn cứng: bonus=0 không bao giờ bị trừ âm; bonus=5 là trần tối đa.
    """
    old_b = clamp_bonus(bonus)
    b = old_b
    g_pts = max(0, int(growth_points or 0))
    w_pts = max(0, int(warning_points or 0))

    # 1. Direct bonus delta (e.g. Champions MVP breakthrough or extreme collapse)
    if direct_bonus_delta != 0:
        b = clamp_bonus(b + int(direct_bonus_delta))
        if b > old_b:
            w_pts = 0
        elif b < old_b:
            g_pts = 0

    # 2. Positive Merit Stars (⭐)
    stars = max(0, int(delta_stars or 0))
    if stars > 0:
        if w_pts > 0:
            cancel = min(w_pts, stars)
            w_pts -= cancel
            stars -= cancel
        if b >= 5:
            g_pts = 0
        else:
            g_pts += stars
            while b < 5:
                need = get_growth_threshold(b)
                if g_pts >= need:
                    g_pts -= need
                    b += 1
                else:
                    break
            if b >= 5:
                g_pts = 0

    # 3. Warning Strikes (⚠️)
    warns = max(0, int(delta_warnings or 0))
    if warns > 0:
        if g_pts > 0:
            cancel = min(g_pts, warns)
            g_pts -= cancel
            warns -= cancel
        if b <= 0:
            w_pts = 0
        else:
            w_pts += warns
            while b > 0:
                need_w = get_warning_threshold(b)
                if w_pts >= need_w:
                    w_pts -= need_w
                    b -= 1
                else:
                    break
            if b <= 0:
                w_pts = 0

    # Enforce strict invariants at boundaries
    b = clamp_bonus(b)
    if b >= 5:
        g_pts = 0
    if b <= 0:
        w_pts = 0

    return {
        "old_bonus": old_b,
        "new_bonus": b,
        "bonus_delta": b - old_b,
        "new_growth_points": g_pts,
        "new_warning_points": w_pts,
        "at_cap_max": (old_b >= 5 and delta_stars > 0),
        "at_floor_zero": (old_b <= 0 and (delta_warnings > 0 or direct_bonus_delta < 0)),
    }


def pick_match_mvp_and_svp(
    starters_win: List[Dict[str, Any]],
    starters_lose: List[Dict[str, Any]],
    score_win: int = 2,
    score_lose: int = 0,
    rng: random.Random | None = None,
) -> tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Tự động chấm 1 Match MVP (đội thắng) và 1 MVP Bại / SVP (đội thua) dựa trên đẳng cấp + vai trò carry."""
    r = rng or random
    close_series = int(score_lose or 0) >= max(1, int(score_win or 2) - 1)
    star_factor = 0.30 if close_series else 0.45

    def _pick_side(pool: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not pool:
            return None
        weights: List[float] = []
        for p in pool:
            b = clamp_bonus(p.get("bonus_rating", 0))
            role = p.get("primary_role") or "Flex"
            is_flex = bool(p.get("is_flex") or role == "Flex")
            role_boost = (
                0.40 if role == "Duelist"
                else (0.35 if is_flex else (0.18 if role == "Initiator" else 0.10))
            )
            weights.append(max(0.25, 1.0 + b * star_factor + role_boost))
        return r.choices(pool, weights=weights, k=1)[0]

    return _pick_side(list(starters_win or [])), _pick_side(list(starters_lose or []))


def compute_stage_merit_awards(
    stage_key: str,
    club_results: List[Dict[str, Any]],
    match_mvp_counts: Optional[Dict[int, int]] = None,
    match_svp_counts: Optional[Dict[int, int]] = None,
    rng: random.Random | None = None,
) -> List[Dict[str, Any]]:
    """Tính danh sách tuyển thủ nhận Thưởng Ảo (⭐) / Bứt phá trực tiếp / Cảnh Cáo (⚠️) sau 1 giải đấu.
    Ưu tiên dữ liệu Match MVP (bên thắng) & SVP / MVP Bại (bên thua) tích lũy từ từng trận đấu thực tế.
    club_results: [{club_id, club_code, tournament_name, rank, matches_won, matches_lost, starters: [player_dict...]}]
    """
    r = rng or random
    mvp_map = match_mvp_counts or {}
    svp_map = match_svp_counts or {}
    awards: List[Dict[str, Any]] = []
    intl_keys = {"major", "master", "gauntlet", "ewc", "champion"}
    regional_main = {"kickoff", "stage1", "stage2"}
    is_intl = stage_key in intl_keys

    def _mvp_cnt(p: Dict[str, Any]) -> int:
        return int(mvp_map.get(p.get("id"), 0))

    def _svp_cnt(p: Dict[str, Any]) -> int:
        return int(svp_map.get(p.get("id"), 0))

    def _rank_by_impact(pool: List[Dict[str, Any]], fallback_weight_fn) -> List[Dict[str, Any]]:
        """Sắp xếp pool ưu tiên số Match MVP/SVP thực tế; chỉ fallback về trọng số khi chưa có dữ liệu trận."""
        if not pool:
            return []
        has_match_metrics = any(_mvp_cnt(p) > 0 or _svp_cnt(p) > 0 for p in pool)
        if has_match_metrics:
            # Sắp xếp giảm dần theo đóng góp MVP/SVP, thêm nhiễu nhỏ để phá thế hòa một cách tự nhiên
            return sorted(
                pool,
                key=lambda p: (
                    _mvp_cnt(p) * 3.0 + _svp_cnt(p) * 1.5,
                    float(fallback_weight_fn(p)) * 0.05 + r.random() * 0.01,
                ),
                reverse=True,
            )
        avail = list(pool)
        chosen: List[Dict[str, Any]] = []
        while avail:
            weights = [max(0.05, float(fallback_weight_fn(p))) for p in avail]
            picked = r.choices(avail, weights=weights, k=1)[0]
            chosen.append(picked)
            avail.remove(picked)
        return chosen

    def _pick_weighted(pool: List[Dict[str, Any]], k: int, weight_fn) -> List[Dict[str, Any]]:
        if not pool or k <= 0:
            return []
        avail = list(pool)
        chosen: List[Dict[str, Any]] = []
        for _ in range(min(k, len(avail))):
            weights = [max(0.05, float(weight_fn(p))) for p in avail]
            picked = r.choices(avail, weights=weights, k=1)[0]
            chosen.append(picked)
            avail.remove(picked)
        return chosen

    rewarded_player_ids: set[int] = set()

    def _add_award(payload: Dict[str, Any], mark_rewarded: bool = True):
        awards.append(payload)
        if mark_rewarded and payload.get("player") and payload["player"].get("id") is not None:
            rewarded_player_ids.add(int(payload["player"]["id"]))

    for entry in club_results:
        starters = list(entry.get("starters") or [])
        if not starters:
            continue
        rank = int(entry.get("rank") or 99)
        m_won = int(entry.get("matches_won") or 0)
        m_lost = int(entry.get("matches_lost") or 0)
        total_m = m_won + m_lost
        win_pct = (m_won / total_m) if total_m > 0 else 0.5
        tour_name = entry.get("tournament_name") or stage_key.upper()
        cid = entry.get("club_id")
        ccode = entry.get("club_code", "CLB")

        # ── A. REWARDS (Champions / International Podium / Regional Champions) ──
        if stage_key == "champion" and rank == 1:
            eligible_up = [p for p in starters if clamp_bonus(p.get("bonus_rating", 0)) < 5]
            ranked_mvps = _rank_by_impact(
                eligible_up or starters,
                lambda p: (6 - clamp_bonus(p.get("bonus_rating", 0))) + (2.0 if int(p.get("age", 22)) <= 23 else 0.5),
            )
            mvps = ranked_mvps[:2]
            mvp_ids = {p["id"] for p in mvps}
            for p in starters:
                b_now = clamp_bonus(p.get("bonus_rating", 0))
                mc = _mvp_cnt(p)
                mvp_tag = f" ({mc}x MVP)" if mc > 0 else ""
                if p["id"] in mvp_ids:
                    if b_now <= 2 and int(p.get("age", 22)) <= 22 and (mc >= 2 or r.random() < 0.35):
                        _add_award({
                            "player": p, "club_id": cid, "club_code": ccode, "tournament_name": tour_name,
                            "delta_stars": 0, "delta_warnings": 0, "direct_bonus_delta": 2,
                            "reason": f"👑 MVP Trẻ Bứt Phá Vô Địch {tour_name}{mvp_tag}",
                        })
                    else:
                        _add_award({
                            "player": p, "club_id": cid, "club_code": ccode, "tournament_name": tour_name,
                            "delta_stars": 1 if b_now < 5 else 2, "delta_warnings": 0, "direct_bonus_delta": 1,
                            "reason": f"👑 Nhà Vô Địch Thế Giới {tour_name}{mvp_tag}",
                        })
                else:
                    s_gain = 2 if (mc >= 1 or r.random() < 0.65) else 1
                    _add_award({
                        "player": p, "club_id": cid, "club_code": ccode, "tournament_name": tour_name,
                        "delta_stars": s_gain, "delta_warnings": 0, "direct_bonus_delta": 0,
                        "reason": f"👑 Vô Địch Thế Giới {tour_name}{mvp_tag}",
                    })
        elif is_intl and rank == 1:
            ranked = _rank_by_impact(
                starters,
                lambda p: (6 - clamp_bonus(p.get("bonus_rating", 0))) + (2.0 if int(p.get("age", 22)) <= 23 else 1.0),
            )
            num_hero = 2 if (sum(1 for p in ranked[:2] if _mvp_cnt(p) >= 2) >= 2 or r.random() < 0.65) else 1
            heroes = ranked[:num_hero]
            hero_ids = {p["id"] for p in heroes}
            for p in heroes:
                mc = _mvp_cnt(p)
                mvp_tag = f" ({mc}x MVP)" if mc > 0 else ""
                _add_award({
                    "player": p, "club_id": cid, "club_code": ccode, "tournament_name": tour_name,
                    "delta_stars": 2, "delta_warnings": 0, "direct_bonus_delta": 0,
                    "reason": f"🏆 MVP Vô Địch {tour_name}{mvp_tag}",
                })
            others = [p for p in ranked if p["id"] not in hero_ids]
            num_other = 2 if r.random() < 0.65 else 1
            for p in others[:num_other]:
                mc = _mvp_cnt(p)
                mvp_tag = f" ({mc}x MVP)" if mc > 0 else ""
                _add_award({
                    "player": p, "club_id": cid, "club_code": ccode, "tournament_name": tour_name,
                    "delta_stars": 1, "delta_warnings": 0, "direct_bonus_delta": 0,
                    "reason": f"🏆 Vô Địch Quốc Tế {tour_name}{mvp_tag}",
                })
        elif is_intl and rank == 2:
            ranked = _rank_by_impact(starters, lambda p: (6 - clamp_bonus(p.get("bonus_rating", 0))))
            k = 2 if (stage_key == "champion" or sum(1 for p in ranked if _mvp_cnt(p) >= 2) >= 2 or r.random() < 0.55) else 1
            for p in ranked[:k]:
                mc = _mvp_cnt(p)
                mvp_tag = f" ({mc}x MVP)" if mc > 0 else ""
                _add_award({
                    "player": p, "club_id": cid, "club_code": ccode, "tournament_name": tour_name,
                    "delta_stars": 1, "delta_warnings": 0, "direct_bonus_delta": 0,
                    "reason": f"🥈 Á Quân Quốc Tế {tour_name}{mvp_tag}",
                })
        elif stage_key in regional_main and rank == 1:
            dominant = (total_m >= 4 and m_lost <= 1)
            ranked = _rank_by_impact(
                starters,
                lambda p: (6 - clamp_bonus(p.get("bonus_rating", 0))) + (1.5 if int(p.get("age", 22)) <= 22 else 0.5),
            )
            k = 2 if (dominant or sum(1 for p in ranked if _mvp_cnt(p) >= 1) >= 2 or r.random() < 0.72) else 1
            for idx_p, p in enumerate(ranked[:k]):
                mc = _mvp_cnt(p)
                mvp_tag = f" ({mc}x MVP)" if mc > 0 else ""
                s_gain = 2 if (idx_p == 0 and (mc >= 2 or (dominant and r.random() < 0.65))) else 1
                _add_award({
                    "player": p, "club_id": cid, "club_code": ccode, "tournament_name": tour_name,
                    "delta_stars": s_gain, "delta_warnings": 0, "direct_bonus_delta": 0,
                    "reason": f"🥇 Vô Địch Khu Vực {tour_name}{mvp_tag}",
                })
        elif stage_key in ("kickoff", "stage1", "stage2") and rank in (2, 3):
            ranked = _rank_by_impact(
                starters,
                lambda p: (6 - clamp_bonus(p.get("bonus_rating", 0))) + (1.5 if int(p.get("age", 22)) <= 22 else 0.2),
            )
            top_p = ranked[0]
            if _mvp_cnt(top_p) >= 2 or (_mvp_cnt(top_p) == 0 and r.random() < 0.45) or r.random() < 0.55:
                mc = _mvp_cnt(top_p)
                mvp_tag = f" ({mc}x MVP)" if mc > 0 else ""
                _add_award({
                    "player": top_p, "club_id": cid, "club_code": ccode, "tournament_name": tour_name,
                    "delta_stars": 1, "delta_warnings": 0, "direct_bonus_delta": 0,
                    "reason": f"✨ Phong độ cao Top {rank} {tour_name}{mvp_tag}",
                })

        # ── A2. PERFORMANCE MILESTONES BY MATCH MVP / SVP (Cho mọi đội thắng nhiều hoặc gánh đội) ──
        for p in starters:
            pid = p.get("id")
            if pid is None:
                continue
            mc = _mvp_cnt(p)
            sc = _svp_cnt(p)
            already = int(pid) in rewarded_player_ids

            # Kỷ lục Match MVP cá nhân (giải quyết trường hợp thắng nhiều trận nhưng không đứng #1)
            if not already:
                if is_intl and mc >= 2:
                    stars = 2 if mc >= 3 else 1
                    _add_award({
                        "player": p, "club_id": cid, "club_code": ccode, "tournament_name": tour_name,
                        "delta_stars": stars, "delta_warnings": 0, "direct_bonus_delta": 0,
                        "reason": f"🏅 Tỏa sáng {mc}x Match MVP tại {tour_name}",
                    })
                    continue
                if stage_key in regional_main and mc >= 3:
                    stars = 2 if mc >= 4 else 1
                    _add_award({
                        "player": p, "club_id": cid, "club_code": ccode, "tournament_name": tour_name,
                        "delta_stars": stars, "delta_warnings": 0, "direct_bonus_delta": 0,
                        "reason": f"🏅 Gánh đội {mc}x Match MVP tại {tour_name}",
                    })
                    continue

            # Thưởng an ủi cho Siêu SVP (MVP Bại gánh team thua quá nhiều trận)
            if int(pid) not in rewarded_player_ids:
                if (is_intl and sc >= 2) or (stage_key in regional_main and sc >= 3):
                    _add_award({
                        "player": p, "club_id": cid, "club_code": ccode, "tournament_name": tour_name,
                        "delta_stars": 1, "delta_warnings": 0, "direct_bonus_delta": 0,
                        "reason": f"🛡️ MVP Bại xuất sắc ({sc}x SVP) tại {tour_name}",
                    })

        # ── B. WARNINGS & PENALTIES (Bottom / Disappointing Teams, với Khiên SVP) ──
        penalizable = [p for p in starters if clamp_bonus(p.get("bonus_rating", 0)) >= 1]
        if not penalizable:
            continue

        max_svp = max((_svp_cnt(p) for p in starters), default=0)
        shielded_ids: set[int] = set()
        for p in penalizable:
            sc = _svp_cnt(p)
            mc = _mvp_cnt(p)
            if mc >= 2 or sc >= 2 or (sc >= 1 and sc == max_svp and len(penalizable) >= 2):
                shielded_ids.add(int(p["id"]))

        unshielded = [p for p in penalizable if int(p["id"]) not in shielded_ids]
        target_pool = unshielded if unshielded else penalizable

        is_catastrophic = (
            (stage_key in regional_main and rank >= 11 and win_pct < 0.30)
            or (is_intl and rank >= 7 and total_m >= 2 and m_won == 0)
        )
        is_poor = (
            (stage_key in ("kickoff", "stage1", "stage2") and rank in (9, 10))
        )

        # Penalize lowest-impact teammates first (those with 0 SVP & 0 MVP)
        def _slump_weight(p: Dict[str, Any]) -> float:
            impact = _mvp_cnt(p) * 3.0 + _svp_cnt(p) * 2.0
            base_w = clamp_bonus(p.get("bonus_rating", 0)) * 2.0 + max(0, int(p.get("age", 20)) - 24)
            return max(0.15, base_w / (1.0 + impact))

        if is_catastrophic:
            k_bad = 2 if len(target_pool) >= 2 and r.random() < 0.65 else 1
            targets = _pick_weighted(target_pool, k_bad, _slump_weight)
            for p in targets:
                is_svp_shielded = int(p["id"]) in shielded_ids
                if not is_svp_shielded and clamp_bonus(p.get("bonus_rating", 0)) >= 2 and r.random() < 0.22:
                    _add_award({
                        "player": p, "club_id": cid, "club_code": ccode, "tournament_name": tour_name,
                        "delta_stars": 0, "delta_warnings": 0, "direct_bonus_delta": -1,
                        "reason": f"📉 Sụt giảm thẳng vì thành tích bết bát tại {tour_name} (Hạng {rank})",
                    }, mark_rewarded=False)
                else:
                    w_cnt = 1 if is_svp_shielded else (2 if (rank >= 12 and r.random() < 0.45) else 1)
                    _add_award({
                        "player": p, "club_id": cid, "club_code": ccode, "tournament_name": tour_name,
                        "delta_stars": 0, "delta_warnings": w_cnt, "direct_bonus_delta": 0,
                        "reason": f"⚠️ Bét bảng Hạng {rank} tại {tour_name}",
                    }, mark_rewarded=False)
        elif is_poor and unshielded and r.random() < 0.55:
            target = _pick_weighted(unshielded, 1, _slump_weight)[0]
            _add_award({
                "player": target, "club_id": cid, "club_code": ccode, "tournament_name": tour_name,
                "delta_stars": 0, "delta_warnings": 1, "direct_bonus_delta": 0,
                "reason": f"⚠️ Thành tích kém (Hạng {rank}) tại {tour_name}",
            }, mark_rewarded=False)

    return awards
