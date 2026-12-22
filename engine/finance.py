"""engine/finance.py — Club Financial Foundation, Cash Reserves, Media/Marketing & Loss Absorption Engine.

Mô phỏng gốc tài chính thực tế cho 96 CLB VCT:
1. Gốc Chủ sở hữu (Owner Backing Tier 1..4): quyết định vốn khởi điểm, tài trợ thường niên & Ngưỡng gồng lỗ (loss_tolerance).
2. Sức mạnh Media & Marketing (media_rating 30..99): tạo doanh thu thương mại/merch hàng năm và tiến hóa theo thành tích & ngôi sao.
3. Quỹ Dự Trữ tiền mặt (cash_reserve, đơn vị $K): tích lũy từ tiền thưởng giải đấu (70% về quỹ CLB) + Media + Riot Stipend + Ông chủ - Lương & Vận hành.
4. Quỹ Lương Động (Dynamic Salary Cap): co giãn tự động mỗi mùa dựa trên Quỹ dự trữ, Media, Sức mạnh Ông chủ và áp lực thua lỗ.
"""

from __future__ import annotations
from typing import Any, Dict, Optional, Tuple


OWNER_TIER_PROFILES: Dict[int, Dict[str, Any]] = {
    4: {
        "tier": 4,
        "code": "MEGA",
        "archetype": "Tài phiệt / Tập đoàn Toàn cầu",
        "badge": "👑 Tài phiệt",
        "color": "#fbbf24",
        "annual_backing_k": 450,
        "loss_tolerance_k": 900,
        "init_reserve_partner_k": 2200,
        "init_reserve_np_k": 1150,
        "base_cap_partner_k": 1500,
        "base_cap_np_k": 950,
        "bailout_ratio": 0.65,
        "ops_base_k": 220,
    },
    3: {
        "tier": 3,
        "code": "MAJOR",
        "archetype": "Quỹ Đầu tư / Thế lực Esports",
        "badge": "🏦 Tập đoàn Mạnh",
        "color": "#38bdf8",
        "annual_backing_k": 250,
        "loss_tolerance_k": 550,
        "init_reserve_partner_k": 1450,
        "init_reserve_np_k": 800,
        "base_cap_partner_k": 1350,
        "base_cap_np_k": 850,
        "bailout_ratio": 0.45,
        "ops_base_k": 165,
    },
    2: {
        "tier": 2,
        "code": "MID",
        "archetype": "Tổ chức Tầm trung / Creator",
        "badge": "🏢 Tổ chức Vừa",
        "color": "#a78bfa",
        "annual_backing_k": 130,
        "loss_tolerance_k": 300,
        "init_reserve_partner_k": 950,
        "init_reserve_np_k": 520,
        "base_cap_partner_k": 1220,
        "base_cap_np_k": 750,
        "bailout_ratio": 0.25,
        "ops_base_k": 110,
    },
    1: {
        "tier": 1,
        "code": "BUDGET",
        "archetype": "Tổ chức Độc lập / Vốn Mỏng",
        "badge": "🌱 Vốn Mỏng",
        "color": "#94a3b8",
        "annual_backing_k": 45,
        "loss_tolerance_k": 150,
        "init_reserve_partner_k": 650,
        "init_reserve_np_k": 340,
        "base_cap_partner_k": 1100,
        "base_cap_np_k": 650,
        "bailout_ratio": 0.10,
        "ops_base_k": 65,
    },
}


# Override sát thực tế Esports cho cả các tập đoàn siêu giàu, đội content khủng và các đội vốn mỏng
CLUB_FINANCE_OVERRIDES: Dict[str, Dict[str, Any]] = {
    # ── PACIFIC ──
    "T1": {"owner_tier": 4, "media_rating": 94, "archetype": "SK Telecom x Comcast (Tập đoàn Hàn-Mỹ)"},
    "GEN": {"owner_tier": 4, "media_rating": 86, "archetype": "Tập đoàn Toàn cầu (Gen.G Global)"},
    "DRX": {"owner_tier": 3, "media_rating": 78, "archetype": "Thế lực Esports Hàn Quốc"},
    "NS": {"owner_tier": 3, "media_rating": 68, "archetype": "Tập đoàn Thực phẩm Nongshim"},
    "DK": {"owner_tier": 3, "media_rating": 76, "archetype": "Tập đoàn Kia (Dplus KIA)"},
    "SPG": {"owner_tier": 1, "media_rating": 48},
    "SLT": {"owner_tier": 1, "media_rating": 45},
    "ZETA": {"owner_tier": 3, "media_rating": 90, "archetype": "Đế chế Content & Merch Nhật Bản"},
    "CR": {"owner_tier": 4, "media_rating": 92, "archetype": "Đế chế Streamer/Merch Crazy Raccoon"},
    "DFM": {"owner_tier": 2, "media_rating": 64},
    "FL": {"owner_tier": 2, "media_rating": 66},
    "RID": {"owner_tier": 2, "media_rating": 62},
    "PRX": {"owner_tier": 4, "media_rating": 90, "archetype": "Thương hiệu Quốc dân SEA (Paper Rex)"},
    "BLD": {"owner_tier": 1, "media_rating": 46},
    "DSG": {"owner_tier": 2, "media_rating": 80, "archetype": "Creator Org (Disguised Toast)"},
    "RRQ": {"owner_tier": 3, "media_rating": 84, "archetype": "Vua Cộng đồng Đông Nam Á (RRQ)"},
    "BOOM": {"owner_tier": 2, "media_rating": 63},
    "FS": {"owner_tier": 2, "media_rating": 68},
    "TLN": {"owner_tier": 3, "media_rating": 75},
    "MITH": {"owner_tier": 2, "media_rating": 64},
    "GAM": {"owner_tier": 3, "media_rating": 85, "archetype": "Quỹ Đầu tư NRG-GAM (Việt Nam)"},
    "FC": {"owner_tier": 2, "media_rating": 64},
    "TS": {"owner_tier": 3, "media_rating": 74},
    "GE": {"owner_tier": 2, "media_rating": 73, "archetype": "Đại diện Thị trường Ấn Độ (GE)"},
    # ── AMERICAS ──
    "SEN": {"owner_tier": 4, "media_rating": 95, "archetype": "Gã Khổng lồ Content & Fanbase NA"},
    "100T": {"owner_tier": 4, "media_rating": 89, "archetype": "Tập đoàn Lifestyle & Esports (100T)"},
    "NRG": {"owner_tier": 4, "media_rating": 84, "archetype": "Tổ hợp Thể thao & VC Mỹ (NRG)"},
    "G2": {"owner_tier": 4, "media_rating": 88, "archetype": "Siêu Tổ chức Toàn cầu (G2 Esports)"},
    "NV": {"owner_tier": 4, "media_rating": 81, "archetype": "Thế lực Đầu tư Mỹ (Team Envy)"},
    "C9": {"owner_tier": 3, "media_rating": 79, "archetype": "Lão đại Bắc Mỹ (Cloud9)"},
    "EG": {"owner_tier": 2, "media_rating": 66},
    "SR": {"owner_tier": 3, "media_rating": 72, "archetype": "Shopify Inc. (Tập đoàn TMĐT)"},
    "TSM": {"owner_tier": 2, "media_rating": 72},
    "DZ": {"owner_tier": 2, "media_rating": 58},
    "OXG": {"owner_tier": 1, "media_rating": 48},
    "MxS": {"owner_tier": 2, "media_rating": 81, "archetype": "Creator Org (Ludwig & MoistCr1TiKaL)"},
    "YFP": {"owner_tier": 1, "media_rating": 46},
    "TT": {"owner_tier": 1, "media_rating": 44},
    "LOUD": {"owner_tier": 4, "media_rating": 91, "archetype": "Gã Khổng lồ Giải trí Brazil (LOUD)"},
    "MIBR": {"owner_tier": 3, "media_rating": 80, "archetype": "Thương hiệu Di sản Brazil (MIBR)"},
    "FUR": {"owner_tier": 3, "media_rating": 77},
    "2G": {"owner_tier": 2, "media_rating": 60},
    "GLR": {"owner_tier": 1, "media_rating": 46},
    "RED": {"owner_tier": 2, "media_rating": 65},
    "LEV": {"owner_tier": 3, "media_rating": 76},
    "KRU": {"owner_tier": 3, "media_rating": 82, "archetype": "CLB của Sergio Agüero & Messi (KRÜ)"},
    "9z": {"owner_tier": 2, "media_rating": 66},
    "AK": {"owner_tier": 1, "media_rating": 46},
    # ── EMEA ──
    "FNC": {"owner_tier": 4, "media_rating": 90, "archetype": "Di sản Vương quốc Anh (Fnatic)"},
    "TL": {"owner_tier": 4, "media_rating": 88, "archetype": "Tập đoàn Toàn cầu (Team Liquid)"},
    "VIT": {"owner_tier": 4, "media_rating": 85, "archetype": "Gã Khổng lồ Pháp & Trung Đông (Vitality)"},
    "KC": {"owner_tier": 4, "media_rating": 94, "archetype": "Đế chế Fanbase Blue Wall (Karmine Corp)"},
    "M8": {"owner_tier": 3, "media_rating": 88, "archetype": "Creator Org Pháp (Gentle Mates)"},
    "TH": {"owner_tier": 4, "media_rating": 87, "archetype": "Thế lực Content Tây Ban Nha (Heretics)"},
    "FLC": {"owner_tier": 4, "media_rating": 78, "archetype": "Quỹ Tài phiệt Ả Rập (Team Falcons)"},
    "NAVI": {"owner_tier": 3, "media_rating": 82, "archetype": "Thế lực Lịch sử Đông Âu (NAVI)"},
    "FUT": {"owner_tier": 3, "media_rating": 82},
    "BBL": {"owner_tier": 3, "media_rating": 79, "archetype": "Cộng đồng Streamer Thổ Nhĩ Kỳ (BBL)"},
    "KOI": {"owner_tier": 3, "media_rating": 82, "archetype": "Creator Org (Ibai & Gerard Piqué)"},
    "MOUZ": {"owner_tier": 3, "media_rating": 72},
    "GX": {"owner_tier": 2, "media_rating": 68},
    "PCF": {"owner_tier": 1, "media_rating": 48},
    "DSY": {"owner_tier": 1, "media_rating": 46},
    "CGN": {"owner_tier": 1, "media_rating": 49},
    # ── CHINA ──
    "EDG": {"owner_tier": 4, "media_rating": 92, "archetype": "Đế chế Huyền thoại TQ (EDward Gaming)"},
    "BLG": {"owner_tier": 4, "media_rating": 90, "archetype": "Tập đoàn Bilibili (Bilibili Gaming)"},
    "JDG": {"owner_tier": 4, "media_rating": 84, "archetype": "Tập đoàn JD.com (JD Gaming)"},
    "WBG": {"owner_tier": 4, "media_rating": 86, "archetype": "Tập đoàn Mạng xã hội Weibo (WBG)"},
    "WOL": {"owner_tier": 4, "media_rating": 79, "archetype": "Tập đoàn Fosun / Wolves Premier League"},
    "FPX": {"owner_tier": 3, "media_rating": 80, "archetype": "Tập đoàn FunPlus (FPX)"},
    "AG": {"owner_tier": 3, "media_rating": 81, "archetype": "Thế lực Truyền thống TQ (All Gamers)"},
    "TE": {"owner_tier": 3, "media_rating": 78},
    "TYL": {"owner_tier": 3, "media_rating": 76},
    "iG": {"owner_tier": 3, "media_rating": 76},
    "TES": {"owner_tier": 3, "media_rating": 77},
    "XLG": {"owner_tier": 3, "media_rating": 80},
    "DRG": {"owner_tier": 2, "media_rating": 64},
    "RA": {"owner_tier": 1, "media_rating": 48},
    "Q9": {"owner_tier": 1, "media_rating": 46},
    "KBG": {"owner_tier": 1, "media_rating": 47},
    "ASE": {"owner_tier": 1, "media_rating": 45},
    "CCG": {"owner_tier": 1, "media_rating": 46},
    # ── 2027 ACTIVE REPLACEMENT CLUBS ──
    "VRL": {"owner_tier": 3, "media_rating": 72, "archetype": "Tổ chức Cellorb Nhật (VARREL)"},
    "ONS": {"owner_tier": 1, "media_rating": 48},
    "SCZ": {"owner_tier": 2, "media_rating": 71, "archetype": "Thương hiệu Truyền thống Nhật (SCARZ)"},
    "MOTV": {"owner_tier": 2, "media_rating": 66, "archetype": "Tân vương Challengers SEA (Motiv Esports)"},
    "NAOS": {"owner_tier": 2, "media_rating": 64},
    "SHP": {"owner_tier": 2, "media_rating": 66},
    "RVNT": {"owner_tier": 3, "media_rating": 76, "archetype": "Liên minh XSpark Ấn Độ (Revenant XSpark)"},
    "FLY": {"owner_tier": 3, "media_rating": 74, "archetype": "CLB Thể thao Điện tử Bắc Mỹ (FlyQuest)"},
    "WU": {"owner_tier": 2, "media_rating": 58, "archetype": "Học viện Đại học Mỹ (Winthrop University)"},
    "SLD": {"owner_tier": 2, "media_rating": 65},
    "WC": {"owner_tier": 2, "media_rating": 64},
    "FX": {"owner_tier": 3, "media_rating": 78, "archetype": "Liên minh Streamer Brazil (Fluxo W7M)"},
    "QOR": {"owner_tier": 1, "media_rating": 50},
    "FSN": {"owner_tier": 2, "media_rating": 62},
    "SHN": {"owner_tier": 2, "media_rating": 64, "archetype": "Thương hiệu Creator Nam Mỹ (ShindeN)"},
    "ENT": {"owner_tier": 2, "media_rating": 65},
    "SGE": {"owner_tier": 4, "media_rating": 79, "archetype": "CLB Bóng đá Bundesliga (Eintracht Frankfurt)"},
    "AUR": {"owner_tier": 3, "media_rating": 72},
    "UCAM": {"owner_tier": 2, "media_rating": 64, "archetype": "Đại học Murcia Tây Ban Nha (UCAM)"},
    "FF": {"owner_tier": 2, "media_rating": 66},
    "BJK": {"owner_tier": 3, "media_rating": 78, "archetype": "CLB Bóng đá Beşiktaş Thổ Nhĩ Kỳ"},
    "KPI": {"owner_tier": 2, "media_rating": 63},
    "AQ": {"owner_tier": 2, "media_rating": 68, "archetype": "Vô địch National TQ (Any Questions)"},
    "UR": {"owner_tier": 1, "media_rating": 54},
    "ALG": {"owner_tier": 2, "media_rating": 62},
    "ODG": {"owner_tier": 1, "media_rating": 50},
    "VLG": {"owner_tier": 1, "media_rating": 50},
    "SEC": {"owner_tier": 1, "media_rating": 48},
}


def get_owner_profile(owner_tier: int) -> Dict[str, Any]:
    tier = max(1, min(4, int(owner_tier or 2)))
    return dict(OWNER_TIER_PROFILES[tier])


def get_club_financial_profile(
    short_code: str,
    region_slug: str = "pacific",
    is_partner: bool = False,
) -> Dict[str, Any]:
    """Lấy hồ sơ tài chính gốc (Owner Tier, Media Rating, Vốn khởi điểm, Ngưỡng gồng lỗ) của CLB."""
    from engine.partnership import get_club_country_info

    c_info = get_club_country_info(short_code, region_slug)
    org_tier = int(c_info.get("org_tier", 2))
    market_norm = float(c_info.get("market_norm", 1.0))

    ovr = CLUB_FINANCE_OVERRIDES.get(short_code, {})
    if "owner_tier" in ovr:
        owner_tier = int(ovr["owner_tier"])
    else:
        # Map org_tier (1..3) -> owner_tier (3..1) khi không có override
        owner_tier = 3 if org_tier == 1 else (2 if org_tier == 2 else 1)
    owner_tier = max(1, min(4, owner_tier))

    prof = get_owner_profile(owner_tier)
    archetype = ovr.get("archetype") or prof["archetype"]

    if "media_rating" in ovr:
        media_rating = int(ovr["media_rating"])
    else:
        base_m = {4: 80, 3: 70, 2: 58, 1: 47}.get(owner_tier, 58)
        if is_partner:
            base_m += 8
        media_rating = max(35, min(95, int(round(base_m * min(1.06, market_norm)))))

    init_reserve = prof["init_reserve_partner_k"] if is_partner else prof["init_reserve_np_k"]
    # Thưởng nhẹ vốn ban đầu cho các đội media lớn bán merch tốt
    if media_rating >= 85:
        init_reserve += 200
    elif media_rating >= 75:
        init_reserve += 100

    init_cap = compute_dynamic_salary_cap(
        is_partner=is_partner,
        owner_tier=owner_tier,
        cash_reserve=init_reserve,
        media_rating=media_rating,
        consecutive_deficit_years=0,
    )

    return {
        "owner_tier": owner_tier,
        "owner_archetype": archetype,
        "owner_badge": prof["badge"],
        "owner_color": prof["color"],
        "media_rating": media_rating,
        "cash_reserve": int(init_reserve),
        "loss_tolerance_k": int(prof["loss_tolerance_k"]),
        "annual_backing_k": int(prof["annual_backing_k"]),
        "initial_salary_cap": int(init_cap),
        "market_norm": market_norm,
        "org_tier": org_tier,
    }


def compute_dynamic_salary_cap(
    is_partner: bool,
    owner_tier: int = 2,
    cash_reserve: int = 900,
    media_rating: int = 65,
    consecutive_deficit_years: int = 0,
    scenario_cap_delta: int = 0,
) -> int:
    """Tính Trần Quỹ Lương Động ($K) mỗi mùa dựa trên nền tài chính thật của CLB."""
    tier = max(1, min(4, int(owner_tier or 2)))
    prof = get_owner_profile(tier)
    base_cap = prof["base_cap_partner_k"] if is_partner else prof["base_cap_np_k"]

    reserve = int(cash_reserve if cash_reserve is not None else 900)
    media = max(30, min(99, int(media_rating if media_rating is not None else 65)))
    deficits = max(0, int(consecutive_deficit_years or 0))
    loss_tol = int(prof["loss_tolerance_k"])

    # 1. Thưởng quỹ dự trữ lớn (vô địch / tích lũy dồi dào nới trần lương)
    reserve_bonus = 0
    if reserve > 1100:
        reserve_bonus = min(450, int((reserve - 1100) * 0.14))

    # 2. Thưởng doanh thu Media & Marketing mạnh
    media_bonus = 0
    if media >= 65:
        media_bonus = min(160, int((media - 62) * 4.2))

    # 3. Phạt áp lực tài chính (được giảm nhẹ nhờ Ông chủ gồng lỗ nếu tier >= 3 và chưa thủng loss_tolerance)
    financial_drag = 0
    if reserve < 250:
        raw_drag = int(min(260, (250 - reserve) * 0.32))
        if tier >= 4 and reserve >= -loss_tol:
            raw_drag = int(round(raw_drag * 0.25))
        elif tier == 3 and reserve >= -loss_tol:
            raw_drag = int(round(raw_drag * 0.50))
        financial_drag += raw_drag

    if deficits >= 2:
        def_pen = min(180, (deficits - 1) * 75)
        if tier >= 4 and reserve >= -loss_tol:
            def_pen = int(round(def_pen * 0.40))
        elif tier == 3 and reserve >= -loss_tol:
            def_pen = int(round(def_pen * 0.65))
        financial_drag += def_pen

    raw_cap = base_cap + reserve_bonus + media_bonus - financial_drag + int(scenario_cap_delta or 0)
    min_floor = 750 if is_partner else 450
    clamped = max(min_floor, min(3200, int(round(raw_cap / 10.0) * 10)))
    return clamped


def compute_luxury_tax_k(payroll_k: int, salary_cap_k: int) -> int:
    """Tính Thuế Xa Xỉ (Luxury Tax, $K) lũy tiến khi CLB vượt trần quỹ lương để giữ siêu đội hình:
    - <= 100% cap: miễn thuế ($0K)
    - 100%..130% cap: 0.35x phần vượt
    - 130%..160% cap: 0.65x phần vượt
    - > 160% cap: 1.00x phần vượt
    """
    cap = max(1, int(salary_cap_k or 0))
    pay = max(0, int(payroll_k or 0))
    if pay <= cap:
        return 0
    b1_top = int(round(cap * 1.30))
    b2_top = int(round(cap * 1.60))
    tax = 0.0
    if pay > cap:
        tax += (min(pay, b1_top) - cap) * 0.35
    if pay > b1_top:
        tax += (min(pay, b2_top) - b1_top) * 0.65
    if pay > b2_top:
        tax += (pay - b2_top) * 1.00
    return int(round(tax))


def settle_season_finances(
    owner_tier: int,
    is_partner: bool,
    media_rating: int,
    cash_reserve: int,
    consecutive_deficit_years: int,
    payroll_k: int,
    prize_money_usd: int = 0,
    main_stage_played: bool = False,
    intl_appearances: int = 0,
    best_intl_rank: Optional[int] = None,
    best_regional_rank: Optional[int] = None,
    stars_count: int = 0,
    mvp_count: int = 0,
    market_norm: float = 1.0,
    salary_cap_k: Optional[int] = None,
) -> Dict[str, Any]:
    """Tổng kết dòng tiền 1 mùa giải của CLB & cập nhật Quỹ Dự Trữ, Media Rating, Salary Cap mới."""
    tier = max(1, min(4, int(owner_tier or 2)))
    prof = get_owner_profile(tier)
    cur_media = max(30, min(99, int(media_rating or 60)))
    cur_reserve = int(cash_reserve if cash_reserve is not None else 900)
    cur_deficits = max(0, int(consecutive_deficit_years or 0))
    payroll = max(0, int(payroll_k or 0))

    # ── 1. DOANH THU ($K) ──
    # a) Phí League Stipend / Suất VCT
    if is_partner:
        league_stipend_k = 650
    elif main_stage_played:
        league_stipend_k = 160
    else:
        league_stipend_k = 55

    # b) Doanh thu Media, Tài trợ, Merch & Content
    tier_commercial_mult = 1.18 if is_partner else 0.72
    media_marketing_k = int(round(
        (cur_media * 5.8 + stars_count * 45 + mvp_count * 12 + intl_appearances * 38)
        * tier_commercial_mult
        * max(0.95, min(1.15, float(market_norm or 1.0)))
    ))

    # c) Tiền thưởng giải đấu (CLB giữ 70% vào quỹ vận hành, 30% thưởng tuyển thủ/thuế)
    prize_club_share_k = int(round((max(0, int(prize_money_usd or 0)) * 0.70) / 1000.0))

    # d) Khoản đầu tư thường niên từ Ông chủ
    owner_base_k = int(prof["annual_backing_k"])

    # ── 2. CHI PHÍ ($K) ──
    ops_cost_k = int(round(
        (260 if is_partner else 120)
        + prof["ops_base_k"]
        + intl_appearances * 42
        + cur_media * 1.1
    ))
    luxury_tax_k = compute_luxury_tax_k(payroll, salary_cap_k) if (salary_cap_k and salary_cap_k > 0) else 0
    total_expense_k = payroll + ops_cost_k + luxury_tax_k

    pre_bailout_rev_k = league_stipend_k + media_marketing_k + prize_club_share_k + owner_base_k
    pre_bailout_net_k = pre_bailout_rev_k - total_expense_k

    # e) Cơ chế Gồng lỗ của Ông chủ (Owner Bailout): nếu lỗ, chủ mạnh đứng ra bù một phần lỗ
    owner_bailout_k = 0
    if pre_bailout_net_k < 0:
        loss_tol = int(prof["loss_tolerance_k"])
        bailout_room = max(0, loss_tol - max(0, -cur_reserve))
        if bailout_room > 0 and prof["bailout_ratio"] > 0:
            owner_bailout_k = min(bailout_room, int(round(abs(pre_bailout_net_k) * prof["bailout_ratio"])))

    total_revenue_k = pre_bailout_rev_k + owner_bailout_k
    net_k = total_revenue_k - total_expense_k
    new_reserve_k = max(-1500, min(12000, cur_reserve + net_k))

    # Cập nhật số năm thua lỗ nghiêm trọng liên tiếp
    loss_tol = int(prof["loss_tolerance_k"])
    if net_k < -60 and new_reserve_k < int(loss_tol * 0.4):
        new_deficits = cur_deficits + 1
    elif net_k >= 0 or new_reserve_k >= 1200:
        new_deficits = 0
    else:
        new_deficits = cur_deficits

    # ── 3. TIẾN HÓA SỨC MẠNH MEDIA SAU MÙA GIẢI ──
    media_delta = 0
    if best_intl_rank == 1:
        media_delta += 5
    elif best_intl_rank is not None and best_intl_rank <= 4:
        media_delta += 3
    elif intl_appearances >= 1:
        media_delta += 1
    elif best_regional_rank == 1:
        media_delta += 2
    elif not is_partner and not main_stage_played:
        media_delta -= 1

    if stars_count >= 2:
        media_delta += 1
    if best_intl_rank is None and (best_regional_rank is None or best_regional_rank >= 9) and is_partner:
        media_delta -= 2

    new_media = max(30, min(99, cur_media + media_delta))

    # Tính quỹ lương trần mới cho mùa tiếp theo
    new_salary_cap = compute_dynamic_salary_cap(
        is_partner=is_partner,
        owner_tier=tier,
        cash_reserve=new_reserve_k,
        media_rating=new_media,
        consecutive_deficit_years=new_deficits,
    )

    return {
        "league_stipend_k": league_stipend_k,
        "media_marketing_k": media_marketing_k,
        "prize_club_share_k": prize_club_share_k,
        "owner_base_k": owner_base_k,
        "owner_bailout_k": owner_bailout_k,
        "payroll_k": payroll,
        "ops_cost_k": ops_cost_k,
        "luxury_tax_k": luxury_tax_k,
        "total_revenue_k": total_revenue_k,
        "total_expense_k": total_expense_k,
        "net_k": net_k,
        "old_reserve_k": cur_reserve,
        "new_reserve_k": new_reserve_k,
        "old_media_rating": cur_media,
        "new_media_rating": new_media,
        "consecutive_deficit_years": new_deficits,
        "new_salary_cap": new_salary_cap,
        "loss_tolerance_k": loss_tol,
    }


def classify_club_financial_health(
    cash_reserve: int,
    owner_tier: int,
    media_rating: int,
    consecutive_deficit_years: int = 0,
    last_net_k: int = 0,
) -> Dict[str, Any]:
    """Phân loại trạng thái sức khỏe tài chính để hiển thị trên UI & lọc kịch bản."""
    prof = get_owner_profile(owner_tier)
    loss_tol = int(prof["loss_tolerance_k"])
    reserve = int(cash_reserve or 0)
    deficits = int(consecutive_deficit_years or 0)

    if reserve >= 2200:
        status_key = "wealthy"
        label = "💎 Siêu Dư Dả"
        color = "#fbbf24"
    elif reserve >= 1000 and deficits == 0:
        status_key = "healthy"
        label = "💚 Vững Mạnh"
        color = "#34d399"
    elif reserve >= 250 and deficits <= 1:
        status_key = "stable"
        label = "🔵 Ổn Định"
        color = "#38bdf8"
    elif reserve >= -int(loss_tol * 0.5) and int(owner_tier or 2) >= 3:
        status_key = "owner_buffered"
        label = "🛡️ Chủ Gồng Lỗ"
        color = "#c084fc"
    elif reserve >= -loss_tol:
        status_key = "strained"
        label = "⚠️ Căng Thẳng Vốn"
        color = "#f59e0b"
    else:
        status_key = "crisis"
        label = "🚨 Khủng Hoảng Tài Chính"
        color = "#f87171"

    return {
        "status_key": status_key,
        "label": label,
        "color": color,
        "loss_tolerance_k": loss_tol,
        "runway_k": reserve + loss_tol,
        "owner_badge": prof["badge"],
        "owner_color": prof["color"],
        "media_rating": int(media_rating or 60),
        "last_net_k": int(last_net_k or 0),
    }
