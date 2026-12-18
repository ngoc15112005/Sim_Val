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
    """Tính lương hàng năm ($K) dựa theo chỉ số cộng (+0..+5), trạng thái Flex và vai trò dự bị."""
    b = clamp_bonus(bonus_rating)
    base_sal = SALARY_BY_BONUS.get(b, 60)
    if is_flex:
        base_sal = round(base_sal * FLEX_SALARY_MULTIPLIER)
    if roster_slot == "bench":
        base_sal = round(base_sal * BENCH_SALARY_MULTIPLIER)
    return int(base_sal)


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
    salary = calculate_player_salary(p_bonus, is_flex=is_flex, roster_slot="free_agent")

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
    existing_igns = {str(p.get("ign", "")).lower() for p in players}

    retirements: List[Dict[str, Any]] = []
    comebacks: List[Dict[str, Any]] = []
    role_evolutions: List[Dict[str, Any]] = []
    rating_changes: List[Dict[str, Any]] = []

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
            "rookies_count": len(rookies),
        },
        "retirements": retirements,
        "comebacks": comebacks,
        "role_evolutions": role_evolutions,
        "rating_changes": rating_changes,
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
            "headline": headline,
            "reason": reason,
            "is_featured": featured or (action_type in ("club_transfer", "stay_brotherhood", "stay_superteam")) or (player_d and clamp_bonus(player_d.get("bonus_rating", 0)) >= 3),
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
            return (5 - b) * 10.0 + dup + age_pen + star_shield + r.uniform(0.0, 2.5)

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
                target_copy["salary"] = calculate_player_salary(b_val, bool(target.get("is_flex") or target.get("primary_role") == "Flex"), "free_agent")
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
                new_sal = calculate_player_salary(cb, c_is_flex, "starter")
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
                score = cb * 12.0 + same_reg_bonus + partner_pull + (6.0 if is_bench_target else 0.0) + (8.0 if not c_foreign else 0.0) + r.uniform(0.0, 4.0)
                if score > best_score:
                    best_score = score
                    best_candidate = (src, cand_p, src_slot, new_sal)

        if best_candidate:
            src, cand_p, src_slot, new_sal = best_candidate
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

            moved_p = dict(cand_p)
            moved_p["club_id"] = buyer["id"]
            moved_p["roster_slot"] = "starter"
            moved_p["salary"] = new_sal
            buyer["starters"].append(moved_p)
            locked_player_keys.add(_p_key(moved_p))
            club_transfers_done += 1

            _record_move(
                buyer, "club_transfer", moved_p,
                f"🔁 BOM TẤN: {buyer['short_code']} chiêu mộ {cand_p['ign']} từ {src['short_code']}",
                f"{'Rời ghế dự bị' if src_slot == 'bench' else 'Chuyển nhượng trực tiếp'} từ {src['name']} sang {buyer['name']} (${new_sal}K/mùa).",
                from_club=src, to_club=buyer, salary=new_sal, featured=True,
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
                signed_p["club_id"] = cs["id"]
                signed_p["roster_slot"] = "starter"
                signed_p["salary"] = calculate_player_salary(
                    signed_p.get("bonus_rating", 0), bool(signed_p.get("is_flex") or signed_p.get("primary_role") == "Flex"), "starter"
                )
                cs["starters"].append(signed_p)
                _record_move(
                    cs, "signed_fa", signed_p,
                    f"🛒 {cs['short_code']} ký {signed_p['ign']} ({signed_p['primary_role']}, +{clamp_bonus(signed_p.get('bonus_rating', 0))})",
                    f"Chiêu mộ từ thị trường Tự do (${signed_p['salary']}K/mùa).",
                    to_club=cs, salary=signed_p["salary"],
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
                rk["temp_key"] = f"acad_{next_year}_{cs['id']}_{guard}"
                rk["club_id"] = cs["id"]
                rk["roster_slot"] = "starter"
                rk["salary"] = 60
                cs["starters"].append(rk)
                _record_move(
                    cs, "academy_callup", rk,
                    f"🌱 {cs['short_code']} đôn tân binh {rk['ign']} từ đội trẻ ({rk['primary_role']})",
                    f"Lấp đội hình thi đấu mùa {next_year} ($60K/mùa).",
                    to_club=cs, salary=60,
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
                b_sal = calculate_player_salary(pick_b.get("bonus_rating", 0), bool(pick_b.get("is_flex") or pick_b.get("primary_role") == "Flex"), "bench")
                signed_b = {**pick_b, "club_id": cs["id"], "roster_slot": "bench", "salary": b_sal}
                cs["bench"].append(signed_b)
                _record_move(
                    cs, "signed_fa", signed_b,
                    f"🪑 {cs['short_code']} ký dự bị chiến lược {signed_b['ign']} (6-Man Roster)",
                    f"Bổ sung chiều sâu đội hình (+{clamp_bonus(signed_b.get('bonus_rating', 0))}, lương dự bị ${b_sal}K).",
                    to_club=cs, salary=b_sal,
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
