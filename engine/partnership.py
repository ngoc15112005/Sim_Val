"""
VALORANT PARTNERSHIP EVALUATION SYSTEM (Version 2.0)
====================================================
Engine đánh giá, chấm điểm 100 điểm (5 trụ cột, 19 chỉ số), kiểm duyệt tư cách thực chất (Eligibility Gate),
kiểm tra điểm sàn danh mục (Category Floors), theo dõi tiến độ 8 Quý (24 tháng) từ dữ liệu thi đấu thực tế,
uy tín tổ chức tiến hóa động (Dynamic Org Prestige) và giới hạn Quốc gia / Tiểu khu vực (<= 2 đội Partner).

Lưu ý: Đây là hệ thống mô phỏng tùy chỉnh lấy cảm hứng từ 5 trụ cột đánh giá của Riot Games,
không phải công thức hay trọng số công bố chính thức của Riot.
"""

from __future__ import annotations
import copy
import hashlib
from typing import Dict, List, Any, Optional, Tuple


# ─────────────────────────────────────────────────────────────────────────────
# 1. DEFAULT CONFIGURATION (v2.0 — Cân bằng Thực lực, Tài chính & Tổ chức)
# ─────────────────────────────────────────────────────────────────────────────

DEFAULT_PARTNERSHIP_CONFIG: Dict[str, Any] = {
    "config_version": "2.0.0",
    "program": {
        "cycle_months": 24,
        "evaluation_window_months": 24,
        "max_partners_per_country": 2,
        "regional_capacity": 8,
        "total_score": 100.0,
        "minimum_total_score": 70.0,
    },
    "criteria": {
        "community_growth": {
            "code": "A",
            "name_en": "Community Growth",
            "name_vi": "Phát triển Cộng đồng & Đào tạo Trẻ",
            "weight": 20.0,
            "minimum_score": 9.0,
            "indicators": {
                "grassroots_events": {
                    "code": "A1",
                    "name_vi": "Giải đấu cộng đồng & Đóng góp khu vực",
                    "weight": 5.0,
                    "floor_value": 10.0,
                    "target_value": 100.0,
                    "direction": "higher_is_better",
                    "unit": "index",
                },
                "new_players": {
                    "code": "A2",
                    "name_vi": "Thu hút người chơi mới (Chuẩn hóa quy mô thị trường)",
                    "weight": 5.0,
                    "floor_value": 15.0,
                    "target_value": 100.0,
                    "direction": "higher_is_better",
                    "unit": "index",
                },
                "development_programs": {
                    "code": "A3",
                    "name_vi": "Đào tạo trẻ, Học viện & Phát triển tài năng thực tế",
                    "weight": 6.0,
                    "floor_value": 10.0,
                    "target_value": 100.0,
                    "direction": "higher_is_better",
                    "unit": "index",
                },
                "local_community": {
                    "code": "A4",
                    "name_vi": "Bản sắc nội địa & Gắn kết cộng đồng bản địa",
                    "weight": 4.0,
                    "floor_value": 15.0,
                    "target_value": 100.0,
                    "direction": "higher_is_better",
                    "unit": "index",
                },
            },
        },
        "fandom_content": {
            "code": "B",
            "name_en": "Fandom & Content",
            "name_vi": "Sức hút Fan & Truyền thông",
            "weight": 20.0,
            "minimum_score": 9.0,
            "indicators": {
                "real_fanbase": {
                    "code": "B1",
                    "name_vi": "Quy mô người hâm mộ thực tế & Độ phủ quốc tế",
                    "weight": 5.0,
                    "floor_value": 15.0,
                    "target_value": 100.0,
                    "direction": "higher_is_better",
                    "unit": "index",
                },
                "engagement": {
                    "code": "B2",
                    "name_vi": "Sức hút ngôi sao, Match MVP & Lượt xem trực tiếp",
                    "weight": 6.0,
                    "floor_value": 15.0,
                    "target_value": 100.0,
                    "direction": "higher_is_better",
                    "unit": "index",
                },
                "content_quality": {
                    "code": "B3",
                    "name_vi": "Chất lượng truyền thông & Câu chuyện thương hiệu (Rubric 0-5)",
                    "weight": 5.0,
                    "floor_value": 0.0,
                    "target_value": 5.0,
                    "direction": "qualitative_rubric",
                    "unit": "rubric_0_5",
                },
                "fan_retention": {
                    "code": "B4",
                    "name_vi": "Tỷ lệ giữ chân khán giả & Độ trung thành đội hình",
                    "weight": 4.0,
                    "floor_value": 20.0,
                    "target_value": 95.0,
                    "direction": "higher_is_better",
                    "unit": "percent",
                },
            },
        },
        "business_sustainability": {
            "code": "C",
            "name_en": "Business Sustainability",
            "name_vi": "Bền vững Tài chính & Kinh doanh",
            "weight": 20.0,
            "minimum_score": 9.0,
            "indicators": {
                "financial_health": {
                    "code": "C1",
                    "name_vi": "Sức khỏe tài chính, Tiền thưởng 24M & Dòng tiền",
                    "weight": 7.0,
                    "floor_value": 20.0,
                    "target_value": 100.0,
                    "direction": "higher_is_better",
                    "unit": "index",
                },
                "salary_compliance": {
                    "code": "C2",
                    "name_vi": "Tuân thủ quỹ lương (Salary Cap) & Quy chuẩn đội hình",
                    "weight": 6.0,
                    "floor_value": 30.0,
                    "target_value": 100.0,
                    "direction": "higher_is_better",
                    "unit": "index",
                },
                "revenue_diversification": {
                    "code": "C3",
                    "name_vi": "Đa dạng hóa doanh thu & Giá trị tài trợ thương mại",
                    "weight": 4.0,
                    "floor_value": 15.0,
                    "target_value": 100.0,
                    "direction": "higher_is_better",
                    "unit": "index",
                },
                "governance": {
                    "code": "C4",
                    "name_vi": "Minh bạch quản trị & Kỷ luật nội bộ (Rubric 0-5)",
                    "weight": 3.0,
                    "floor_value": 0.0,
                    "target_value": 5.0,
                    "direction": "qualitative_rubric",
                    "unit": "rubric_0_5",
                },
            },
        },
        "operational_excellence": {
            "code": "D",
            "name_en": "Operational Excellence",
            "name_vi": "Năng lực Vận hành Tổ chức",
            "weight": 12.0,
            "minimum_score": 5.5,
            "indicators": {
                "staffing": {
                    "code": "D1",
                    "name_vi": "Cấu trúc Chỉ huy (IGL), Dự bị & Ban huấn luyện",
                    "weight": 3.5,
                    "floor_value": 20.0,
                    "target_value": 100.0,
                    "direction": "higher_is_better",
                    "unit": "index",
                },
                "infrastructure": {
                    "code": "D2",
                    "name_vi": "Cơ sở vật chất, Gaming House & Uy tín tổ chức",
                    "weight": 2.5,
                    "floor_value": 20.0,
                    "target_value": 100.0,
                    "direction": "higher_is_better",
                    "unit": "index",
                },
                "event_operations": {
                    "code": "D3",
                    "name_vi": "Kinh nghiệm sân khấu lớn & Tuân thủ giải đấu",
                    "weight": 3.0,
                    "floor_value": 25.0,
                    "target_value": 100.0,
                    "direction": "higher_is_better",
                    "unit": "index",
                },
                "player_welfare": {
                    "code": "D4",
                    "name_vi": "Phúc lợi tuyển thủ & Độ ổn định bộ khung (Roster Stability)",
                    "weight": 3.0,
                    "floor_value": 25.0,
                    "target_value": 100.0,
                    "direction": "higher_is_better",
                    "unit": "index",
                },
            },
        },
        "competitive_success": {
            "code": "E",
            "name_en": "Competitive Success",
            "name_vi": "Thành tích & Thực lực Thi đấu (24 Tháng)",
            "weight": 28.0,
            "minimum_score": 10.0,
            "indicators": {
                "tournament_results": {
                    "code": "E1",
                    "name_vi": "Thành tích giải đấu chính thức, Quốc tế & Global Elo (24M)",
                    "weight": 15.0,
                    "floor_value": 0.0,
                    "target_value": 100.0,
                    "direction": "higher_is_better",
                    "unit": "points",
                },
                "player_development": {
                    "code": "E2",
                    "name_vi": "Đẳng cấp đội hình (+Bonus), MVP & Đột phá Challenger",
                    "weight": 7.0,
                    "floor_value": 10.0,
                    "target_value": 100.0,
                    "direction": "higher_is_better",
                    "unit": "index",
                },
                "competitive_consistency": {
                    "code": "E3",
                    "name_vi": "Tỷ lệ thắng thực tế & Ổn định qua cả 2 mùa giải",
                    "weight": 6.0,
                    "floor_value": 10.0,
                    "target_value": 100.0,
                    "direction": "higher_is_better",
                    "unit": "index",
                },
            },
        },
    },
    "score_thresholds": {
        "priority_renewal": 84.0,
        "eligible": 70.0,
        "below_standard": 58.0,
    },
}


# ─────────────────────────────────────────────────────────────────────────────
# 2. COUNTRY & SUB-REGION MAPPING FOR ALL 96 CLUBS (MAX 2 PARTNERS PER GROUP)
# ─────────────────────────────────────────────────────────────────────────────

SUBREGION_METADATA: Dict[str, Dict[str, Any]] = {
    # PACIFIC (8 Quốc gia / Tiểu khu vực)
    "KR": {"code": "KR", "name": "Hàn Quốc (South Korea)", "short_name": "Hàn Quốc", "flag": "🇰🇷", "region": "pacific", "market_norm": 1.05},
    "JP": {"code": "JP", "name": "Nhật Bản (Japan)", "short_name": "Nhật Bản", "flag": "🇯🇵", "region": "pacific", "market_norm": 1.08},
    "SG_MY": {"code": "SG_MY", "name": "Singapore & Malaysia", "short_name": "SG / MY", "flag": "🇸🇬", "region": "pacific", "market_norm": 1.12},
    "ID": {"code": "ID", "name": "Indonesia", "short_name": "Indonesia", "flag": "🇮🇩", "region": "pacific", "market_norm": 1.04},
    "TH": {"code": "TH", "name": "Thái Lan (Thailand)", "short_name": "Thái Lan", "flag": "🇹🇭", "region": "pacific", "market_norm": 1.06},
    "VN": {"code": "VN", "name": "Việt Nam (Vietnam)", "short_name": "Việt Nam", "flag": "🇻🇳", "region": "pacific", "market_norm": 1.06},
    "PH": {"code": "PH", "name": "Philippines", "short_name": "Philippines", "flag": "🇵🇭", "region": "pacific", "market_norm": 1.06},
    "SA": {"code": "SA", "name": "Nam Á / Ấn Độ (South Asia)", "short_name": "Nam Á", "flag": "🇮🇳", "region": "pacific", "market_norm": 1.05},

    # EMEA (7 Quốc gia / Tiểu khu vực)
    "TR": {"code": "TR", "name": "Thổ Nhĩ Kỳ (Turkey)", "short_name": "Thổ Nhĩ Kỳ", "flag": "🇹🇷", "region": "emea", "market_norm": 1.06},
    "FR": {"code": "FR", "name": "Pháp (France)", "short_name": "Pháp", "flag": "🇫🇷", "region": "emea", "market_norm": 1.06},
    "EU_WEST": {"code": "EU_WEST", "name": "Liên Âu / Benelux (Pan-EU)", "short_name": "Liên Âu (Pan-EU)", "flag": "🇪🇺", "region": "emea", "market_norm": 1.05},
    "UK_NORD": {"code": "UK_NORD", "name": "Anh & Bắc Âu (UK & Nordics)", "short_name": "Anh & Bắc Âu", "flag": "🇬🇧", "region": "emea", "market_norm": 1.06},
    "ES": {"code": "ES", "name": "Tây Ban Nha & Iberia (Spain)", "short_name": "Tây Ban Nha", "flag": "🇪🇸", "region": "emea", "market_norm": 1.06},
    "DACH": {"code": "DACH", "name": "Đức / Áo / Thụy Sĩ (DACH)", "short_name": "DACH (Đức)", "flag": "🇩🇪", "region": "emea", "market_norm": 1.06},
    "CIS_MENA": {"code": "CIS_MENA", "name": "Đông Âu & MENA (CIS & MENA)", "short_name": "CIS & MENA", "flag": "🇺🇦", "region": "emea", "market_norm": 1.08},

    # AMERICAS (5 Quốc gia / Tiểu khu vực)
    "BR": {"code": "BR", "name": "Brazil", "short_name": "Brazil", "flag": "🇧🇷", "region": "americas", "market_norm": 1.06},
    "LATAM": {"code": "LATAM", "name": "Nam Mỹ (LATAM - Argentina/Chile)", "short_name": "Nam Mỹ (LATAM)", "flag": "🇦🇷", "region": "americas", "market_norm": 1.08},
    "NA_WEST": {"code": "NA_WEST", "name": "Bắc Mỹ - Bờ Tây (NA West / Cali)", "short_name": "NA - Bờ Tây", "flag": "🇺🇸", "region": "americas", "market_norm": 1.04},
    "NA_EAST": {"code": "NA_EAST", "name": "Bắc Mỹ - Trung & Đông (NA East/Texas)", "short_name": "NA - Trung & Đông", "flag": "🇺🇸", "region": "americas", "market_norm": 1.04},
    "NA_NORTH": {"code": "NA_NORTH", "name": "Bắc Mỹ - Canada & Bắc Lục Địa", "short_name": "Canada & Bắc Mỹ", "flag": "🇨🇦", "region": "americas", "market_norm": 1.08},

    # CHINA (6 Tiểu khu vực Đô thị Sân nhà VCT CN)
    "CN_SH": {"code": "CN_SH", "name": "Hoa Đông - Thượng Hải (Shanghai Hub)", "short_name": "Hoa Đông (Thượng Hải)", "flag": "🏙️", "region": "china", "market_norm": 1.04},
    "CN_BJ": {"code": "CN_BJ", "name": "Hoa Bắc - Bắc Kinh (Beijing Hub)", "short_name": "Hoa Bắc (Bắc Kinh)", "flag": "🏯", "region": "china", "market_norm": 1.05},
    "CN_SZ": {"code": "CN_SZ", "name": "Hoa Nam - Thâm Quyến / Quảng Đông", "short_name": "Hoa Nam (Thâm Quyến)", "flag": "🌊", "region": "china", "market_norm": 1.06},
    "CN_HZ": {"code": "CN_HZ", "name": "Giang Chiết - Hàng Châu / Tô Châu", "short_name": "Giang Chiết (Hàng Châu)", "flag": "🌉", "region": "china", "market_norm": 1.06},
    "CN_CS": {"code": "CN_CS", "name": "Hoa Trung - Trường Sa / Vũ Hán", "short_name": "Hoa Trung (Trường Sa)", "flag": "🔥", "region": "china", "market_norm": 1.07},
    "CN_CD": {"code": "CN_CD", "name": "Tây Nam - Thành Đô / Trùng Khánh", "short_name": "Tây Nam (Thành Đô)", "flag": "🐼", "region": "china", "market_norm": 1.07},
}

# Ánh xạ từng đội trong 96 CLB active (+ CLB giải thể cũ để tương thích save cũ) vào Quốc gia / Tiểu khu vực và Org Prestige Tier (1=Tier-S, 2=Tier-A, 3=Tier-B)
CLUB_COUNTRY_MAP: Dict[str, Dict[str, Any]] = {
    # ── PACIFIC (24 Active) ──
    # Hàn Quốc (KR): 7 đội (Partner gốc: T1, GEN)
    "T1": {"country_code": "KR", "org_tier": 1},
    "GEN": {"country_code": "KR", "org_tier": 1},
    "DRX": {"country_code": "KR", "org_tier": 1},
    "NS": {"country_code": "KR", "org_tier": 2},
    "DK": {"country_code": "KR", "org_tier": 1},
    "VRL": {"country_code": "KR", "org_tier": 2},
    "ONS": {"country_code": "KR", "org_tier": 3},
    # Nhật Bản (JP): 6 đội (Partner gốc: ZETA, CR)
    "ZETA": {"country_code": "JP", "org_tier": 1},
    "CR": {"country_code": "JP", "org_tier": 1},
    "DFM": {"country_code": "JP", "org_tier": 2},
    "SCZ": {"country_code": "JP", "org_tier": 2},
    "FL": {"country_code": "JP", "org_tier": 2},
    "RID": {"country_code": "JP", "org_tier": 2},
    # Singapore & Malaysia (SG_MY): 2 đội (Partner gốc: PRX)
    "PRX": {"country_code": "SG_MY", "org_tier": 1},
    "MOTV": {"country_code": "SG_MY", "org_tier": 3},
    # Indonesia (ID): 2 đội (Partner gốc: RRQ)
    "RRQ": {"country_code": "ID", "org_tier": 1},
    "BOOM": {"country_code": "ID", "org_tier": 2},
    # Thái Lan (TH): 2 đội (Partner gốc: FS)
    "FS": {"country_code": "TH", "org_tier": 2},
    "SHP": {"country_code": "TH", "org_tier": 2},
    # Việt Nam (VN): 2 đội (Partner gốc: GAM)
    "GAM": {"country_code": "VN", "org_tier": 1},
    "FC": {"country_code": "VN", "org_tier": 2},
    # Philippines (PH): 2 đội
    "TS": {"country_code": "PH", "org_tier": 1},
    "NAOS": {"country_code": "PH", "org_tier": 3},
    # Nam Á (SA): 1 đội
    "RVNT": {"country_code": "SA", "org_tier": 2},

    # ── AMERICAS (24 Active) ──
    # Brazil (BR): 7 đội (Partner gốc: LOUD, MIBR)
    "LOUD": {"country_code": "BR", "org_tier": 1},
    "MIBR": {"country_code": "BR", "org_tier": 1},
    "2G": {"country_code": "BR", "org_tier": 2},
    "SLD": {"country_code": "BR", "org_tier": 2},
    "FX": {"country_code": "BR", "org_tier": 2},
    "GLR": {"country_code": "BR", "org_tier": 3},
    "RED": {"country_code": "BR", "org_tier": 2},
    # Nam Mỹ (LATAM): 5 đội (Partner gốc: LEV, KRU)
    "LEV": {"country_code": "LATAM", "org_tier": 1},
    "KRU": {"country_code": "LATAM", "org_tier": 1},
    "9z": {"country_code": "LATAM", "org_tier": 2},
    "FSN": {"country_code": "LATAM", "org_tier": 2},
    "SHN": {"country_code": "LATAM", "org_tier": 3},
    # Bắc Mỹ - Bờ Tây (NA_WEST): 5 đội (Partner gốc: SEN, 100T)
    "SEN": {"country_code": "NA_WEST", "org_tier": 1},
    "100T": {"country_code": "NA_WEST", "org_tier": 1},
    "C9": {"country_code": "NA_WEST", "org_tier": 1},
    "SR": {"country_code": "NA_WEST", "org_tier": 2},
    "FLY": {"country_code": "NA_WEST", "org_tier": 2},
    # Bắc Mỹ - Trung & Đông (NA_EAST): 5 đội (Partner gốc: NRG, G2)
    "NRG": {"country_code": "NA_EAST", "org_tier": 1},
    "G2": {"country_code": "NA_EAST", "org_tier": 1},
    "NV": {"country_code": "NA_EAST", "org_tier": 1},
    "WU": {"country_code": "NA_EAST", "org_tier": 3},
    "QOR": {"country_code": "NA_EAST", "org_tier": 3},
    # Bắc Mỹ - Canada & Bắc Lục Địa (NA_NORTH): 2 đội
    "WC": {"country_code": "NA_NORTH", "org_tier": 2},
    "YFP": {"country_code": "NA_NORTH", "org_tier": 3},

    # ── EMEA (24 Active) ──
    # Thổ Nhĩ Kỳ (TR): 6 đội (Partner gốc: FUT, BBL)
    "FUT": {"country_code": "TR", "org_tier": 1},
    "BBL": {"country_code": "TR", "org_tier": 1},
    "EF": {"country_code": "TR", "org_tier": 2},
    "FF": {"country_code": "TR", "org_tier": 2},
    "BJK": {"country_code": "TR", "org_tier": 2},
    "PCF": {"country_code": "TR", "org_tier": 3},
    # Pháp (FR): 4 đội (Partner gốc: KC, M8)
    "KC": {"country_code": "FR", "org_tier": 1},
    "M8": {"country_code": "FR", "org_tier": 1},
    "JL": {"country_code": "FR", "org_tier": 2},
    "MDR": {"country_code": "FR", "org_tier": 2},
    # Liên Âu / Benelux (EU_WEST): 3 đội (Partner gốc: VIT, TL)
    "VIT": {"country_code": "EU_WEST", "org_tier": 1},
    "TL": {"country_code": "EU_WEST", "org_tier": 1},
    "ENT": {"country_code": "EU_WEST", "org_tier": 2},
    # Anh & Bắc Âu (UK_NORD): 2 đội (Partner gốc: FNC)
    "FNC": {"country_code": "UK_NORD", "org_tier": 1},
    "GX": {"country_code": "UK_NORD", "org_tier": 2},
    # Tây Ban Nha & Iberia (ES): 4 đội (Partner gốc: TH)
    "TH": {"country_code": "ES", "org_tier": 1},
    "BAR": {"country_code": "ES", "org_tier": 2},
    "UCAM": {"country_code": "ES", "org_tier": 2},
    "KPI": {"country_code": "ES", "org_tier": 2},
    # Đức / DACH (DACH): 3 đội
    "SGE": {"country_code": "DACH", "org_tier": 2},
    "FKS": {"country_code": "DACH", "org_tier": 2},
    "CGN": {"country_code": "DACH", "org_tier": 3},
    # Đông Âu & MENA (CIS_MENA): 2 đội
    "NAVI": {"country_code": "CIS_MENA", "org_tier": 1},
    "AUR": {"country_code": "CIS_MENA", "org_tier": 2},

    # ── CHINA (24 Active) — 6 Tiểu khu vực Đô thị Sân nhà ──
    # Hoa Đông - Thượng Hải (CN_SH): 6 đội (Partner gốc: EDG, BLG)
    "EDG": {"country_code": "CN_SH", "org_tier": 1},
    "BLG": {"country_code": "CN_SH", "org_tier": 1},
    "FPX": {"country_code": "CN_SH", "org_tier": 1},
    "iG": {"country_code": "CN_SH", "org_tier": 2},
    "AQ": {"country_code": "CN_SH", "org_tier": 2},
    "RA": {"country_code": "CN_SH", "org_tier": 3},
    # Hoa Bắc - Bắc Kinh (CN_BJ): 4 đội (Partner gốc: JDG, WBG)
    "JDG": {"country_code": "CN_BJ", "org_tier": 1},
    "WBG": {"country_code": "CN_BJ", "org_tier": 1},
    "UR": {"country_code": "CN_BJ", "org_tier": 3},
    "SEC": {"country_code": "CN_BJ", "org_tier": 3},
    # Hoa Nam - Thâm Quyến / Quảng Đông (CN_SZ): 4 đội (Partner gốc: XLG)
    "XLG": {"country_code": "CN_SZ", "org_tier": 2},
    "DRG": {"country_code": "CN_SZ", "org_tier": 2},
    "ALG": {"country_code": "CN_SZ", "org_tier": 2},
    "Q9": {"country_code": "CN_SZ", "org_tier": 3},
    # Giang Chiết - Hàng Châu / Tô Châu (CN_HZ): 4 đội (Partner gốc: TYL)
    "TYL": {"country_code": "CN_HZ", "org_tier": 1},
    "LGD": {"country_code": "CN_HZ", "org_tier": 2},
    "NOVA": {"country_code": "CN_HZ", "org_tier": 2},
    "KBG": {"country_code": "CN_HZ", "org_tier": 3},
    # Hoa Trung - Trường Sa / Vũ Hán (CN_CS): 3 đội (Partner gốc: TE)
    "TE": {"country_code": "CN_CS", "org_tier": 1},
    "TEC": {"country_code": "CN_CS", "org_tier": 2},
    "VLG": {"country_code": "CN_CS", "org_tier": 3},
    # Tây Nam - Thành Đô / Trùng Khánh (CN_CD): 3 đội (Partner gốc: AG)
    "AG": {"country_code": "CN_CD", "org_tier": 1},
    "CCG": {"country_code": "CN_CD", "org_tier": 3},
    "ODG": {"country_code": "CN_CD", "org_tier": 3},

    # ── LEGACY / DISBANDED CLUBS (tương thích Campaign cũ & giải lịch sử) ──
    "SPG": {"country_code": "KR", "org_tier": 3},
    "SLT": {"country_code": "KR", "org_tier": 3},
    "BLD": {"country_code": "SG_MY", "org_tier": 3},
    "DSG": {"country_code": "SG_MY", "org_tier": 2},
    "TLN": {"country_code": "TH", "org_tier": 1},
    "MITH": {"country_code": "TH", "org_tier": 2},
    "GE": {"country_code": "SA", "org_tier": 1},
    "FUR": {"country_code": "BR", "org_tier": 2},
    "AK": {"country_code": "LATAM", "org_tier": 3},
    "EG": {"country_code": "NA_WEST", "org_tier": 2},
    "TSM": {"country_code": "NA_EAST", "org_tier": 2},
    "DZ": {"country_code": "NA_EAST", "org_tier": 2},
    "OXG": {"country_code": "NA_EAST", "org_tier": 3},
    "MxS": {"country_code": "NA_NORTH", "org_tier": 2},
    "TT": {"country_code": "NA_NORTH", "org_tier": 3},
    "ACE": {"country_code": "EU_WEST", "org_tier": 2},
    "DSY": {"country_code": "EU_WEST", "org_tier": 3},
    "APK": {"country_code": "UK_NORD", "org_tier": 2},
    "KOI": {"country_code": "ES", "org_tier": 1},
    "CASE": {"country_code": "ES", "org_tier": 2},
    "MOUZ": {"country_code": "DACH", "org_tier": 1},
    "FLC": {"country_code": "CIS_MENA", "org_tier": 1},
    "TES": {"country_code": "CN_SH", "org_tier": 2},
    "RNG": {"country_code": "CN_BJ", "org_tier": 2},
    "NIP": {"country_code": "CN_BJ", "org_tier": 2},
    "WOL": {"country_code": "CN_SZ", "org_tier": 1},
    "ASE": {"country_code": "CN_CS", "org_tier": 3},
    "4AM": {"country_code": "CN_CD", "org_tier": 2},
}


def get_club_country_info(short_code: str, region_slug: str = "pacific") -> Dict[str, Any]:
    """Lấy thông tin Quốc gia / Tiểu khu vực của một CLB theo mã viết tắt."""
    entry = CLUB_COUNTRY_MAP.get(short_code)
    if entry:
        c_code = entry["country_code"]
        meta = SUBREGION_METADATA.get(c_code, {})
        return {
            "country_code": c_code,
            "country_name": meta.get("name", c_code),
            "short_name": meta.get("short_name", c_code),
            "flag": meta.get("flag", "🏳️"),
            "org_tier": entry.get("org_tier", 2),
            "market_norm": meta.get("market_norm", 1.0),
        }
    # Fallback nếu phát sinh CLB mới
    fallback_by_region = {
        "pacific": "SG_MY",
        "americas": "NA_NORTH",
        "emea": "EU_WEST",
        "china": "CN_CD",
    }
    c_code = fallback_by_region.get(region_slug, "SG_MY")
    meta = SUBREGION_METADATA[c_code]
    return {
        "country_code": c_code,
        "country_name": meta["name"],
        "short_name": meta["short_name"],
        "flag": meta["flag"],
        "org_tier": 2,
        "market_norm": meta["market_norm"],
    }


def get_region_subregions(region_slug: str) -> List[Dict[str, Any]]:
    """Trả về danh sách các Quốc gia / Tiểu khu vực thuộc một khu vực lớn."""
    return [
        dict(meta)
        for meta in SUBREGION_METADATA.values()
        if meta.get("region") == region_slug
    ]


# ─────────────────────────────────────────────────────────────────────────────
# 3. CONFIGURATION VALIDATION & NORMALIZATION FORMULAS (SECTIONS 4 & 11)
# ─────────────────────────────────────────────────────────────────────────────

def validate_partnership_config(config: Optional[Dict[str, Any]]) -> Tuple[bool, List[str]]:
    """Kiểm tra tính hợp lệ của cấu hình trọng số, điểm sàn và hướng chuẩn hóa (Section 11)."""
    errors: List[str] = []
    if not config or not isinstance(config, dict):
        return False, ["Configuration is missing or not a valid dictionary."]

    prog = config.get("program")
    criteria = config.get("criteria")
    if not prog or not criteria:
        return False, ["Missing 'program' or 'criteria' section in configuration."]

    expected_total = float(prog.get("total_score", 100.0))
    cat_weight_sum = 0.0

    for cat_key, cat_data in criteria.items():
        w = float(cat_data.get("weight", 0.0))
        floor = float(cat_data.get("minimum_score", 0.0))
        cat_weight_sum += w

        if floor > w or floor < 0:
            errors.append(f"Category '{cat_key}' minimum_score ({floor}) must be between 0 and weight ({w}).")

        indicators = cat_data.get("indicators", {})
        if not indicators:
            errors.append(f"Category '{cat_key}' has no indicators.")
            continue

        ind_weight_sum = 0.0
        for ind_key, ind_val in indicators.items():
            if isinstance(ind_val, (int, float)):
                ind_w = float(ind_val)
                ind_weight_sum += ind_w
            elif isinstance(ind_val, dict):
                ind_w = float(ind_val.get("weight", 0.0))
                ind_weight_sum += ind_w
                direction = ind_val.get("direction", "higher_is_better")
                f_val = float(ind_val.get("floor_value", 0.0))
                t_val = float(ind_val.get("target_value", 100.0))
                if direction in ("higher_is_better", "qualitative_rubric"):
                    if t_val <= f_val:
                        errors.append(
                            f"Indicator '{cat_key}.{ind_key}' has target_value ({t_val}) <= floor_value ({f_val}) for {direction}."
                        )
                elif direction == "lower_is_better":
                    if t_val >= f_val:
                        errors.append(
                            f"Indicator '{cat_key}.{ind_key}' has target_value ({t_val}) >= floor_value ({f_val}) for lower_is_better."
                        )
                else:
                    errors.append(f"Indicator '{cat_key}.{ind_key}' has invalid direction '{direction}'.")

        if abs(ind_weight_sum - w) > 1e-4:
            errors.append(
                f"Category '{cat_key}' indicator weights sum to {ind_weight_sum}, expected {w}."
            )

    if abs(cat_weight_sum - expected_total) > 1e-4:
        errors.append(f"Category weights sum to {cat_weight_sum}, expected {expected_total}.")

    if int(prog.get("max_partners_per_country", 2)) < 1:
        errors.append("max_partners_per_country must be >= 1.")
    if int(prog.get("regional_capacity", 8)) < 1:
        errors.append("regional_capacity must be >= 1.")

    return (len(errors) == 0), errors


def clamp(val: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, val))


def normalize_higher_is_better(actual_value: float, floor_value: float, target_value: float) -> float:
    """Chuẩn hóa cho chỉ số càng cao càng tốt: clamp((actual - floor) / (target - floor), 0, 1)."""
    if target_value <= floor_value:
        raise ValueError(f"Invalid configuration: target_value ({target_value}) <= floor_value ({floor_value})")
    return clamp((actual_value - floor_value) / (target_value - floor_value), 0.0, 1.0)


def normalize_lower_is_better(actual_value: float, floor_value: float, target_value: float) -> float:
    """Chuẩn hóa ngược cho chỉ số càng thấp càng tốt: clamp((floor - actual) / (floor - target), 0, 1) khi target < floor."""
    if target_value >= floor_value:
        raise ValueError(f"Invalid inverse configuration: target_value ({target_value}) >= floor_value ({floor_value})")
    return clamp((floor_value - actual_value) / (floor_value - target_value), 0.0, 1.0)


def score_qualitative_rubric(rubric_score: float, max_points: float) -> float:
    """Chấm điểm theo thang Rubric 0..5: score = max_points * clamp(rubric_score, 0, 5) / 5."""
    r = clamp(float(rubric_score), 0.0, 5.0)
    return round(max_points * (r / 5.0), 2)


# ─────────────────────────────────────────────────────────────────────────────
# 4. DETERMINISTIC HASH HELPER FOR REPRODUCIBLE ORGANIZATIONAL BASELINES
# ─────────────────────────────────────────────────────────────────────────────

def _det_offset(seed_str: str, low: float, high: float) -> float:
    """Sinh số thực tất định (reproducible) trong khoảng [low, high] từ chuỗi định danh."""
    digest = hashlib.sha256(seed_str.encode("utf-8")).hexdigest()
    ratio = int(digest[:8], 16) / 0xFFFFFFFF
    return low + ratio * (high - low)


# ─────────────────────────────────────────────────────────────────────────────
# 5. SINGLE CLUB 24-MONTH PARTNERSHIP EVALUATION ENGINE
# ─────────────────────────────────────────────────────────────────────────────

def _stage_to_quarter_index(stage_key: str, stage_year: int, evaluation_year: int) -> int:
    """Ánh xạ giải đấu vào đúng quý (1..8) trong chu kỳ 24 tháng."""
    is_year2 = int(stage_year or evaluation_year) >= evaluation_year
    offset = 4 if is_year2 else 0
    if stage_key in ("open_qualifier", "kickoff"):
        return offset + 1
    if stage_key in ("major", "master", "oq_stage1", "stage1"):
        return offset + 2
    if stage_key in ("ewc_qualifier", "gauntlet", "ewc", "oq_stage2", "stage2"):
        return offset + 3
    return offset + 4


def _parse_storyline_impacts(
    storylines_24m: List[Dict[str, Any]],
    evaluation_year: int,
) -> Dict[str, Any]:
    """Tổng hợp tác động từ danh sách kịch bản thực tế (SC_*) trong 24 tháng."""
    fin = 0.0
    fan = 0.0
    dev = 0.0
    ops = 0.0
    gov = 0.0
    fire_sale_flag = False
    ego_clash_flag = False
    notes: List[str] = []

    for st in storylines_24m:
        sc_key = str(st.get("scenario_key") or "")
        st_title = st.get("title") or sc_key
        imp = int(st.get("impact_value") or 0)
        notes.append(f"[{st.get('year', evaluation_year)}] {st_title} ({imp:+d})")

        if sc_key in ("SC_OIL_TYCOON", "SC_MEGA_SPONSOR", "mega_sponsor"):
            fin += 20.0
            ops += 12.0
            fan += 8.0
        elif sc_key == "SC_MEDIA_EMPIRE":
            fan += 20.0
            fin += 14.0
            ops += 6.0
        elif sc_key == "SC_ACADEMY_EXPORT":
            dev += 16.0
            fin += 12.0
            ops += 6.0
        elif sc_key == "SC_LUXURY_ALL_IN":
            fan += 12.0
            fin += 6.0
            ops += 4.0
        elif sc_key == "SC_OWNER_AUSTERITY":
            fin -= 14.0
            ops -= 6.0
            gov += 2.0
        elif sc_key == "SC_SPONSOR_SCANDAL":
            fan -= 18.0
            fin -= 16.0
            gov -= 12.0
        elif sc_key in ("SC_SUPER_TEAM", "superteam_formed"):
            fan += 14.0
            fin += 8.0
            ops += 4.0
        elif sc_key in ("SC_CINDERELLA", "SC_REVENGE_SQUAD", "SC_ONE_TRICK", "ascension_miracle"):
            fan += 12.0
            dev += 6.0
            ops += 4.0
        elif sc_key in ("SC_LAST_DANCE", "home_crowd_buff"):
            fan += 14.0
            ops += 6.0
        elif sc_key in ("SC_GOLDEN_YOUTH", "rookie_prodigy"):
            dev += 20.0
            fan += 8.0
            ops += 4.0
        elif sc_key == "SC_TWITTER_BEEF":
            fan += 12.0 if imp >= 0 else 5.0
            ops += (-4.0 if imp < 0 else 2.0)
        elif sc_key in ("SC_FIRE_SALE", "financial_crisis", "org_turmoil"):
            fin -= 26.0
            ops -= 14.0
            fan -= 8.0
            gov -= 12.0
            fire_sale_flag = True
        elif sc_key in ("SC_EGO_CLASH", "internal_drama", "brain_drain"):
            ops -= 16.0
            fan -= 6.0
            gov -= 14.0
            ego_clash_flag = True
        elif sc_key in ("SC_CHAMP_CURSE", "SC_SILVER_CURSE"):
            # Từng vô địch / chung kết lớn tạo hiệu ứng chú ý, nhưng chịu áp lực tâm lý
            fan += 5.0
            ops -= 4.0
        elif sc_key == "SC_RIOT_PATCH":
            ops -= 4.0
        elif sc_key == "SC_VISA_HELL":
            ops += (-8.0 if imp < 0 else 4.0)
        elif imp > 0:
            fan += 5.0
            ops += 4.0
        elif imp < 0:
            ops -= 5.0

    return {
        "fin": fin,
        "fan": fan,
        "dev": dev,
        "ops": ops,
        "gov": gov,
        "fire_sale_flag": fire_sale_flag,
        "ego_clash_flag": ego_clash_flag,
        "notes": notes,
    }


def evaluate_club_partnership(
    club_dict: Dict[str, Any],
    club_state_dict: Dict[str, Any],
    placements_24m: List[Dict[str, Any]],
    storylines_24m: List[Dict[str, Any]],
    evaluation_year: int,
    config: Optional[Dict[str, Any]] = None,
    telemetry_24m: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Tính toán toàn diện điểm Partnership 100 điểm (5 trụ cột, 19 chỉ số, Eligibility Gate thực chất, 8 Quý)
    dựa trên thành tích thi đấu, tiền thưởng, dữ liệu tuyển thủ, chuyển nhượng & kịch bản 24 tháng.
    """
    cfg = config or DEFAULT_PARTNERSHIP_CONFIG
    is_valid, cfg_errors = validate_partnership_config(cfg)
    if not is_valid:
        raise ValueError(f"Invalid partnership configuration: {'; '.join(cfg_errors)}")

    club_id = club_dict.get("id") or club_state_dict.get("club_id")
    short_code = club_dict.get("short_code", "UNK")
    club_name = club_dict.get("name", short_code)
    region_slug = club_dict.get("region_slug") or club_dict.get("region") or "pacific"
    base_rating = float(club_dict.get("base_rating") or 80)

    story_rating = float(club_state_dict.get("story_rating") or base_rating)
    power_score = float(club_state_dict.get("team_elo") or club_state_dict.get("power_score") or 1500.0)
    is_incumbent_partner = bool(club_state_dict.get("is_partner", False))

    country_info = get_club_country_info(short_code, region_slug)
    seed_org_tier = country_info["org_tier"]  # 1 (Tier-S), 2 (Tier-A), 3 (Tier-B)
    market_norm = country_info["market_norm"]

    # ── 1. Phân tích dữ liệu giải đấu thực tế trong 24 tháng (placements_24m) ──
    intl_stages = {"major", "master", "gauntlet", "ewc", "champion"}
    main_regional_stages = {"kickoff", "stage1", "stage2"}
    oq_stages = {"open_qualifier", "oq_stage1", "oq_stage2", "ewc_qualifier"}

    total_matches_won = 0
    total_matches_lost = 0
    total_cp_earned = 0
    intl_appearances = 0
    intl_titles = 0
    intl_podiums = 0
    regional_titles = 0
    regional_podiums = 0
    main_stage_appearances = 0
    oq_appearances = 0
    oq_qualified_count = 0
    tournament_points_raw = 0.0
    stage_pts_list: List[float] = []
    prize_from_placements = 0

    y1_points = 0.0
    y2_points = 0.0
    quarter_stage_pts: Dict[int, float] = {q: 0.0 for q in range(1, 9)}

    for p in placements_24m:
        s_key = p.get("stage_key", "")
        rank = int(p.get("rank") or 99)
        p_year = int(p.get("year") or evaluation_year)
        m_won = int(p.get("matches_won") or 0)
        m_lost = int(p.get("matches_lost") or 0)
        cp_val = int(p.get("stage_points_earned") or 0)
        prize_from_placements += int(p.get("prize_money") or 0)

        total_matches_won += m_won
        total_matches_lost += m_lost
        total_cp_earned += cp_val

        stage_pts = 0.0
        if s_key in intl_stages:
            intl_appearances += 1
            main_stage_appearances += 1
            tier_mult = 1.45 if s_key == "champion" else (1.20 if s_key in ("gauntlet", "ewc") else 1.0)
            if rank == 1:
                intl_titles += 1
                intl_podiums += 1
                stage_pts = 28.0 * tier_mult
            elif rank == 2:
                intl_podiums += 1
                stage_pts = 20.0 * tier_mult
            elif rank in (3, 4):
                intl_podiums += 1
                stage_pts = 14.5 * tier_mult
            elif rank <= 8:
                stage_pts = 9.0 * tier_mult
            else:
                stage_pts = 4.0 * tier_mult
        elif s_key in main_regional_stages:
            main_stage_appearances += 1
            if rank == 1:
                regional_titles += 1
                regional_podiums += 1
                stage_pts = 16.0
            elif rank == 2:
                regional_podiums += 1
                stage_pts = 12.5
            elif rank == 3:
                regional_podiums += 1
                stage_pts = 9.5
            elif rank == 4:
                stage_pts = 7.0
            elif rank <= 6:
                stage_pts = 4.5
            elif rank <= 8:
                stage_pts = 2.5
            else:
                # Chống farm điểm "ngồi sẵn Main Stage": bét bảng gần như không có điểm
                stage_pts = 0.4
        elif s_key in oq_stages:
            oq_appearances += 1
            if rank <= 2:
                oq_qualified_count += 1
                stage_pts = 6.0
            elif rank <= 4:
                oq_qualified_count += 1
                stage_pts = 4.0
            elif rank <= 8:
                stage_pts = 2.0
            else:
                stage_pts = 0.3

        stage_pts_list.append(stage_pts)
        q_idx = _stage_to_quarter_index(s_key, p_year, evaluation_year)
        quarter_stage_pts[q_idx] = quarter_stage_pts.get(q_idx, 0.0) + stage_pts

        # Recency weight: năm gần nhất (evaluation_year) x1.15, năm trước x0.85
        if p_year >= evaluation_year:
            y2_points += stage_pts
            tournament_points_raw += stage_pts * 1.15
        else:
            y1_points += stage_pts
            tournament_points_raw += stage_pts * 0.85

    total_matches = total_matches_won + total_matches_lost
    win_rate = (total_matches_won / total_matches) if total_matches > 0 else 0.48
    avg_stage_pts = (sum(stage_pts_list) / len(stage_pts_list)) if stage_pts_list else 0.0
    best_stage_pts = max(stage_pts_list, default=0.0)

    # ── 2. Phân tích Kịch bản (Storylines) & Dữ liệu thực tế (Telemetry 24M) ──
    story_imp = _parse_storyline_impacts(storylines_24m, evaluation_year)
    fin_story_mod = story_imp["fin"]
    fan_story_mod = story_imp["fan"]
    dev_story_mod = story_imp["dev"]
    ops_story_mod = story_imp["ops"]
    gov_story_mod = story_imp["gov"]
    fire_sale_flag = story_imp["fire_sale_flag"]
    ego_clash_flag = story_imp["ego_clash_flag"]
    storyline_notes = story_imp["notes"]

    tel = telemetry_24m or {}
    has_player_telemetry = bool(tel.get("has_player_telemetry", False))
    starters_count = int(tel.get("starters_count", 5))
    bench_count = int(tel.get("bench_count", 0))
    roles_ok = bool(tel.get("roles_ok", True))
    imports_count = int(tel.get("imports_count", 0))
    salary_cap = int(tel.get("salary_cap") or club_state_dict.get("salary_cap") or (1200 if is_incumbent_partner else 750))
    payroll = int(tel.get("payroll", min(salary_cap, 650)))
    player_bonus_sum = int(tel.get("player_bonus_sum", club_state_dict.get("player_bonus") or 0))
    stars_count = int(tel.get("stars_count", max(0, player_bonus_sum // 4)))
    has_igl = bool(tel.get("has_igl", True))
    young_starters_count = int(tel.get("young_starters_count", 1))
    domestic_ratio = float(tel.get("domestic_ratio", 0.8))
    mvp_awards_24m = int(tel.get("mvp_awards_24m", 0))
    svp_awards_24m = int(tel.get("svp_awards_24m", 0))
    player_upgrades_24m = int(tel.get("player_upgrades_24m", 0))
    rookie_debuts_24m = int(tel.get("rookie_debuts_24m", 0))
    roster_releases_24m = int(tel.get("roster_releases_24m", 0))
    loyalty_events_24m = int(tel.get("loyalty_events_24m", 0))
    career_intl_titles = int(tel.get("career_intl_titles", intl_titles))
    career_regional_titles = int(tel.get("career_regional_titles", regional_titles))
    campaign_has_matches = bool(tel.get("campaign_has_matches", len(placements_24m) > 0))
    prize_money_24m = int(tel.get("prize_money_24m", prize_from_placements))
    has_finance_telemetry = bool(tel.get("has_finance_telemetry", "cash_reserve" in tel or "media_rating" in tel))
    owner_tier_val = int(tel.get("owner_tier", club_state_dict.get("owner_tier") or (4 if seed_org_tier == 1 else (2 if seed_org_tier == 2 else 1))))
    owner_archetype_val = str(tel.get("owner_archetype") or club_state_dict.get("owner_archetype") or f"Owner Tier-{owner_tier_val}")
    media_rating_val = int(tel.get("media_rating", club_state_dict.get("media_rating") or (78 if seed_org_tier == 1 else (64 if seed_org_tier == 2 else 48))))
    cash_reserve_val = int(tel.get("cash_reserve", club_state_dict.get("cash_reserve") or 900))
    last_net_k_val = int(tel.get("last_net_k", club_state_dict.get("last_net_k") or 0))
    loss_tolerance_k_val = int(tel.get("loss_tolerance_k", club_state_dict.get("loss_tolerance_k") or (900 if owner_tier_val >= 4 else (550 if owner_tier_val == 3 else (300 if owner_tier_val == 2 else 150)))))
    deficit_years_val = int(tel.get("consecutive_deficit_years", club_state_dict.get("consecutive_deficit_years") or 0))

    # ── 3. Dynamic Effective Org Base & Prestige (Thoát khỏi mác org_tier tĩnh!) ──
    seed_base_map = {1: 74.0, 2: 66.0, 3: 58.0}
    seed_base = seed_base_map.get(seed_org_tier, 65.0)

    # Partner cũ chỉ giữ +1.5đ liên kết thương mại nếu không sụp đổ; nếu bết bát thì mất hẳn ưu thế (+0 hoặc -2)
    if is_incumbent_partner:
        if len(placements_24m) >= 3 and win_rate < 0.32 and intl_appearances == 0:
            incumbent_adj = -2.0
        elif len(placements_24m) >= 3 and win_rate < 0.40 and intl_appearances == 0:
            incumbent_adj = 0.0
        else:
            incumbent_adj = 1.5
    else:
        incumbent_adj = 0.0

    elo_prestige = clamp((power_score - 1500.0) / 22.0, -9.0, 11.0)
    prize_prestige = min(8.0, (prize_money_24m / 100_000.0) * 2.2)
    trophy_prestige = min(14.0, intl_titles * 7.0 + intl_appearances * 2.8 + regional_titles * 3.0)
    legacy_prestige = min(6.0, career_intl_titles * 2.5 + career_regional_titles * 1.0)
    story_prestige = clamp((fin_story_mod + fan_story_mod) * 0.22, -8.0, 8.0)

    effective_org_base = clamp(
        seed_base + incumbent_adj + elo_prestige + prize_prestige + trophy_prestige + legacy_prestige + story_prestige,
        40.0, 96.0,
    )
    effective_org_tier = 1 if effective_org_base >= 76.0 else (2 if effective_org_base >= 65.0 else 3)

    perf_momentum = clamp((power_score - 1420.0) / 240.0, 0.0, 1.0) * 20.0
    intl_clout = min(24.0, intl_appearances * 4.5 + intl_titles * 7.5 + regional_titles * 3.5)

    # ── 4. TÍNH ĐIỂM CHI TIẾT 19 CHỈ SỐ (A1..E3) — Ưu tiên dữ liệu thực, giảm tối đa hash nhiễu ──
    seed_prefix = f"{short_code}_{evaluation_year}"
    roster_valid_now = (not has_player_telemetry) or (
        starters_count == 5 and roles_ok and imports_count <= 2 and payroll <= salary_cap
    )

    # Pillar A: Community Growth (20 pts)
    a1_actual = clamp(
        effective_org_base * 0.72 + min(15.0, len(placements_24m) * 2.2) + (regional_podiums * 3.5)
        + (domestic_ratio * 10.0) + (fan_story_mod * 0.2) + _det_offset(f"{seed_prefix}_A1", -1.5, 1.5),
        15.0, 100.0,
    )
    a2_actual = clamp(
        (effective_org_base * 0.74 + perf_momentum * 0.75 + min(12.0, stars_count * 4.0)
         + _det_offset(f"{seed_prefix}_A2", -1.5, 1.5)) * market_norm,
        18.0, 100.0,
    )
    if has_player_telemetry:
        a3_actual = clamp(
            48.0 + effective_org_base * 0.26 + min(16.0, young_starters_count * 6.0)
            + min(18.0, player_upgrades_24m * 4.5 + rookie_debuts_24m * 3.5)
            + dev_story_mod + _det_offset(f"{seed_prefix}_A3", -1.5, 1.5),
            15.0, 100.0,
        )
    else:
        a3_actual = clamp(
            effective_org_base * 0.86 + dev_story_mod + max(0.0, (power_score - 1500.0) * 0.05)
            + _det_offset(f"{seed_prefix}_A3", -1.5, 1.5),
            15.0, 100.0,
        )
    a4_actual = clamp(
        (effective_org_base * 0.68 + domestic_ratio * 22.0 + (4.0 if region_slug == "china" else 1.5)
         + _det_offset(f"{seed_prefix}_A4", -1.5, 1.5)) * (market_norm * 0.97),
        20.0, 100.0,
    )

    # Pillar B: Fandom & Content (20 pts) — tích hợp Sức mạnh Media & Marketing thực tế
    media_score_boost = clamp((media_rating_val - 62) * 0.28, -5.0, 9.5) if has_finance_telemetry else 0.0
    b1_actual = clamp(
        (effective_org_base * 0.72 + intl_clout * 0.80 + min(10.0, stars_count * 3.5) + media_score_boost
         + fan_story_mod * 0.75 + _det_offset(f"{seed_prefix}_B1", -1.5, 1.5)) * market_norm,
        20.0, 100.0,
    )
    b2_actual = clamp(
        effective_org_base * 0.60 + perf_momentum * 0.85 + intl_clout * 0.85 + (media_score_boost * 0.5)
        + min(14.0, mvp_awards_24m * 1.4 + svp_awards_24m * 0.9 + stars_count * 3.0)
        + fan_story_mod * 0.55 + _det_offset(f"{seed_prefix}_B2", -1.5, 1.5),
        20.0, 100.0,
    )
    b3_raw_100 = clamp(
        effective_org_base * 0.68 + intl_clout * 0.55 + min(10.0, stars_count * 3.5) + media_score_boost
        + fan_story_mod * 0.45 + _det_offset(f"{seed_prefix}_B3", -1.5, 1.5),
        25.0, 98.0,
    )
    b3_rubric = round(clamp(b3_raw_100 / 20.0, 1.5, 5.0), 2)
    b4_actual = clamp(
        36.0 + effective_org_base * 0.34 + (win_rate * 26.0) + min(8.0, loyalty_events_24m * 4.0)
        - min(10.0, max(0, roster_releases_24m - 3) * 2.5) + _det_offset(f"{seed_prefix}_B4", -1.5, 1.5),
        24.0, 95.0,
    )

    # Pillar C: Business Sustainability (20 pts) — tích hợp Quỹ dự trữ, Doanh thu Media & Khả năng Gồng lỗ
    prize_factor = min(24.0, (prize_money_24m / 35_000.0) * 3.0)
    if has_player_telemetry:
        cap_ratio = payroll / max(1, salary_cap)
        solvent_luxury = (cash_reserve_val >= 1800 or owner_tier_val >= 4)
        if payroll > salary_cap:
            payroll_eff = -3.0 if solvent_luxury else -14.0
        elif cap_ratio >= 0.45:
            payroll_eff = 7.0
        else:
            payroll_eff = 1.0
    else:
        payroll_eff = 3.0
    if has_finance_telemetry:
        reserve_bonus_pts = clamp((cash_reserve_val - 700) / 140.0, -14.0, 11.0)
        media_rev_pts = clamp((media_rating_val - 60) * 0.20, -4.0, 7.5)
        owner_buf_pts = (owner_tier_val - 2) * 2.2
        deficit_pen = max(0, deficit_years_val - 1) * 5.0
        fin_real_mod = reserve_bonus_pts + media_rev_pts + owner_buf_pts - deficit_pen
    else:
        fin_real_mod = 0.0
    c1_actual = clamp(
        effective_org_base * 0.62 + prize_factor + payroll_eff + fin_story_mod + fin_real_mod
        + intl_clout * 0.3 + _det_offset(f"{seed_prefix}_C1", -1.5, 1.5),
        12.0, 100.0,
    )
    if has_player_telemetry:
        c2_base = 86.0
        if payroll > salary_cap:
            solvent_luxury = (cash_reserve_val >= 1800 or owner_tier_val >= 4)
            c2_base -= (8.0 if solvent_luxury else 32.0)
        if starters_count != 5 or not roles_ok:
            c2_base -= 22.0
        if imports_count > 2:
            c2_base -= 18.0
        cap_util_bonus = min(8.0, (payroll / max(1, salary_cap)) * 8.0) if payroll <= salary_cap else 0.0
        c2_actual = clamp(c2_base + cap_util_bonus + (fin_story_mod * 0.45) + _det_offset(f"{seed_prefix}_C2", -1.0, 1.0), 15.0, 100.0)
    else:
        c2_actual = clamp(
            78.0 + (8.0 if effective_org_tier == 1 else (3.0 if effective_org_tier == 2 else -1.0))
            + (fin_story_mod * 0.5) + _det_offset(f"{seed_prefix}_C2", -1.5, 1.5),
            20.0, 100.0,
        )
    c3_actual = clamp(
        effective_org_base * 0.64 + min(18.0, (prize_money_24m / 30_000.0) * 2.2)
        + (clamp((media_rating_val - 58) * 0.28, -4.0, 10.0) if has_finance_telemetry else 0.0)
        + intl_clout * 0.5 + (fin_story_mod * 0.65) + _det_offset(f"{seed_prefix}_C3", -1.5, 1.5),
        18.0, 100.0,
    )
    c4_raw_100 = clamp(
        78.0 + (6.0 if roster_valid_now else -18.0) + gov_story_mod + (fin_story_mod * 0.25)
        + _det_offset(f"{seed_prefix}_C4", -1.5, 1.5),
        20.0, 98.0,
    )
    c4_rubric = round(clamp(c4_raw_100 / 20.0, 1.0, 5.0), 2)

    # Pillar D: Operational Excellence (12 pts)
    if has_player_telemetry:
        d1_actual = clamp(
            62.0 + effective_org_base * 0.24 + (10.0 if has_igl else -6.0) + (5.0 if bench_count >= 1 else 0.0)
            + (ops_story_mod * 0.65) + _det_offset(f"{seed_prefix}_D1", -1.5, 1.5),
            20.0, 100.0,
        )
    else:
        d1_actual = clamp(
            effective_org_base * 0.88 + ops_story_mod * 0.7 + _det_offset(f"{seed_prefix}_D1", -1.5, 1.5),
            25.0, 100.0,
        )
    cn_infra_bonus = 5.0 if (region_slug == "china" and effective_org_tier in (1, 2)) else 0.0
    d2_actual = clamp(
        effective_org_base * 0.84 + cn_infra_bonus + (fin_story_mod * 0.35) + _det_offset(f"{seed_prefix}_D2", -1.5, 1.5),
        22.0, 100.0,
    )
    d3_actual = clamp(
        60.0 + min(22.0, main_stage_appearances * 3.0 + oq_appearances * 1.5)
        + min(10.0, intl_appearances * 3.5) + (ops_story_mod * 0.45) + _det_offset(f"{seed_prefix}_D3", -1.5, 1.5),
        25.0, 100.0,
    )
    d4_actual = clamp(
        72.0 + effective_org_base * 0.16 + min(8.0, loyalty_events_24m * 4.0)
        - min(18.0, max(0, roster_releases_24m - 2) * 3.2) + (ops_story_mod * 0.55)
        + (fin_story_mod * 0.25) + _det_offset(f"{seed_prefix}_D4", -1.5, 1.5),
        22.0, 100.0,
    )

    # Pillar E: Competitive Success (28 pts) — Thực lực, Thành tích & Phong độ thật 24M
    elo_component = clamp((power_score - 1380.0) / 3.4, 0.0, 100.0)
    if len(placements_24m) > 0:
        placement_volume = clamp(tournament_points_raw * 1.35 + intl_podiums * 7.0 + intl_titles * 8.0, 0.0, 100.0)
        placement_quality = clamp(avg_stage_pts * 4.2 + best_stage_pts * 1.3 + win_rate * 26.0, 0.0, 100.0)
        e1_actual = round(clamp(0.45 * placement_volume + 0.35 * placement_quality + 0.20 * elo_component, 4.0, 100.0), 2)
    else:
        e1_actual = round(
            clamp((story_rating - 64.0) * 2.1 + (power_score - 1440.0) * 0.14 + player_bonus_sum * 0.8, 12.0, 92.0),
            2,
        )

    non_partner_breakthrough = (
        14.0 if (not is_incumbent_partner and (main_stage_appearances >= 2 or intl_appearances >= 1))
        else (6.0 if (not is_incumbent_partner and oq_qualified_count >= 1) else 0.0)
    )
    if has_player_telemetry:
        e2_actual = clamp(
            38.0 + min(24.0, player_bonus_sum * 1.6) + min(12.0, stars_count * 4.0 + mvp_awards_24m * 1.2)
            + min(12.0, player_upgrades_24m * 3.5) + (dev_story_mod * 0.7)
            + non_partner_breakthrough + (win_rate * 12.0),
            15.0, 100.0,
        )
    else:
        e2_actual = clamp(
            46.0 + max(0.0, (power_score - 1480.0) * 0.12) + (dev_story_mod * 0.7)
            + non_partner_breakthrough + (win_rate * 18.0) + _det_offset(f"{seed_prefix}_E2", -1.5, 1.5),
            15.0, 100.0,
        )

    both_years_bonus = 12.0 if (y1_points >= 8.0 and y2_points >= 8.0) else (6.0 if y2_points >= 12.0 else 0.0)
    e3_actual = clamp(
        18.0 + (win_rate * 44.0) + both_years_bonus + min(14.0, intl_appearances * 4.0) + (elo_component * 0.16),
        10.0, 100.0,
    )

    actual_Lookup = {
        "grassroots_events": (a1_actual, f"Khu vực & Quốc nội ({len(placements_24m)} giải, {int(round(domestic_ratio * 100))}% nội binh)"),
        "new_players": (a2_actual, f"Thị trường {country_info['short_name']} (x{market_norm:.2f}) & {stars_count} sao"),
        "development_programs": (a3_actual, f"Tuyển thủ trẻ: {young_starters_count} | Thăng cấp: {player_upgrades_24m}"),
        "local_community": (a4_actual, f"Tỷ lệ nội binh: {int(round(domestic_ratio * 100))}% ({country_info['short_name']})"),
        "real_fanbase": (b1_actual, f"Danh hiệu QT: {intl_titles} | Xuất hiện QT: {intl_appearances}"),
        "engagement": (b2_actual, f"Match MVP: {mvp_awards_24m} | SVP: {svp_awards_24m} | Sao +3..+5: {stars_count}"),
        "content_quality": (b3_rubric, f"Media Rating: {media_rating_val}/99 · {len(storylines_24m)} sự kiện 24M"),
        "fan_retention": (b4_actual, f"Win rate {win_rate * 100:.1f}% | Giữ khung (Loyalty: {loyalty_events_24m})"),
        "financial_health": (c1_actual, f"Dự trữ: ${cash_reserve_val:,}K | Thưởng 24M: ${prize_money_24m:,} | Lương ${payroll}K/${salary_cap}K"),
        "salary_compliance": (c2_actual, f"Payroll ${payroll}K/${salary_cap}K | Roles {'OK' if roles_ok else 'Thiếu'}"),
        "revenue_diversification": (c3_actual, f"Media {media_rating_val} · Chủ Tier-{owner_tier_val} · Thưởng ${prize_money_24m:,}"),
        "governance": (c4_rubric, f"Quản trị & Kỷ luật ({'Sạch' if not (fire_sale_flag or ego_clash_flag) else 'Có biến động'})"),
        "staffing": (d1_actual, f"IGL: {'Có' if has_igl else 'Thiếu'} | Bench: {bench_count}"),
        "infrastructure": (d2_actual, f"Org Tier Động: Tier-{effective_org_tier} (Gốc Tier-{seed_org_tier})"),
        "event_operations": (d3_actual, f"Main Stages: {main_stage_appearances} | OQ: {oq_appearances}"),
        "player_welfare": (d4_actual, f"Biến động cắt giảm 24M: {roster_releases_24m} lần"),
        "tournament_results": (e1_actual, f"{len(placements_24m)} giải ({total_cp_earned} CP) | Elo {power_score:.0f}"),
        "player_development": (e2_actual, f"Roster Bonus +{player_bonus_sum} | {stars_count} sao | {mvp_awards_24m} MVP"),
        "competitive_consistency": (e3_actual, f"Win Rate {win_rate * 100:.1f}% ({total_matches_won}W-{total_matches_lost}L)"),
    }

    # ── Chấm điểm từng Category và Indicator ──
    categories_result: Dict[str, Any] = {}
    total_score = 0.0
    passed_all_floors = True
    failed_floors_list: List[str] = []

    for cat_key, cat_cfg in cfg["criteria"].items():
        cat_weight = float(cat_cfg["weight"])
        cat_floor = float(cat_cfg["minimum_score"])
        cat_score = 0.0
        indicators_result: Dict[str, Any] = {}

        for ind_key, ind_cfg in cat_cfg["indicators"].items():
            max_pts = float(ind_cfg["weight"])
            f_val = float(ind_cfg["floor_value"])
            t_val = float(ind_cfg["target_value"])
            direction = ind_cfg.get("direction", "higher_is_better")
            actual_val, data_src = actual_Lookup[ind_key]

            if direction == "qualitative_rubric":
                ind_score = score_qualitative_rubric(actual_val, max_pts)
                norm_val = clamp(actual_val / 5.0, 0.0, 1.0)
            elif direction == "lower_is_better":
                norm_val = normalize_lower_is_better(actual_val, f_val, t_val)
                ind_score = round(max_pts * norm_val, 2)
            else:
                norm_val = normalize_higher_is_better(actual_val, f_val, t_val)
                ind_score = round(max_pts * norm_val, 2)

            cat_score += ind_score
            indicators_result[ind_key] = {
                "code": ind_cfg["code"],
                "key": ind_key,
                "name_vi": ind_cfg["name_vi"],
                "max_points": max_pts,
                "floor_value": f_val,
                "target_value": t_val,
                "actual_value": round(actual_val, 2),
                "normalized": round(norm_val, 4),
                "score": round(ind_score, 2),
                "direction": direction,
                "unit": ind_cfg.get("unit", "index"),
                "data_source": data_src,
                "confidence": "verified",
                "evaluation_period": f"{evaluation_year - 1}-{evaluation_year}",
                "config_version": cfg.get("config_version", "1.0.0"),
            }

        cat_score = round(min(cat_weight, cat_score), 2)
        passed_floor = cat_score >= cat_floor
        if not passed_floor:
            passed_all_floors = False
            failed_floors_list.append(f"{cat_cfg['code']}. {cat_cfg['name_vi']} ({cat_score:.2f}/{cat_floor:.1f})")

        total_score += cat_score
        categories_result[cat_key] = {
            "key": cat_key,
            "code": cat_cfg["code"],
            "name_en": cat_cfg["name_en"],
            "name_vi": cat_cfg["name_vi"],
            "weight": cat_weight,
            "minimum_score": cat_floor,
            "score": cat_score,
            "passed_floor": passed_floor,
            "indicators": indicators_result,
        }

    total_score = round(total_score, 2)

    # ── 5. Eligibility Gate Thực Chất (6 cổng kiểm duyệt trước xét điểm) ──
    active_competition_ok = (not campaign_has_matches) or (len(placements_24m) > 0)
    competitive_viability_ok = (len(placements_24m) == 0) or (total_matches < 6) or (win_rate >= 0.12) or (e1_actual >= 8.0)
    gate_checks = [
        {"key": "roster_integrity", "label": "Đội hình hợp chuẩn VCT (5 Starters, đủ 4 Role, <= 2 ngoại binh)", "passed": (not has_player_telemetry) or (starters_count == 5 and roles_ok and imports_count <= 2)},
        {"key": "financial_capacity", "label": "Năng lực tài chính & Ngưỡng gồng lỗ (Không cạn vốn / bán máu)", "passed": (c1_actual >= 25.0) and (not (fire_sale_flag and c1_actual < 40.0)) and (not (has_finance_telemetry and cash_reserve_val < -loss_tolerance_k_val))},
        {"key": "contract_compliance", "label": "Tuân thủ Quỹ lương (Salary Cap) & Nghĩa vụ hợp đồng tuyển thủ", "passed": ((not has_player_telemetry) or (payroll <= salary_cap)) and c2_actual >= 35.0},
        {"key": "active_competition", "label": "Tham gia thi đấu chính thức trong chu kỳ 24 tháng", "passed": active_competition_ok},
        {"key": "org_stability", "label": "Kỷ luật & Ổn định quản trị tổ chức (Kiểm soát khủng hoảng nội bộ)", "passed": c4_rubric >= 1.5},
        {"key": "competitive_viability", "label": "Năng lực cạnh tranh tối thiểu trên sàn đấu VCT", "passed": competitive_viability_ok},
    ]
    gate_passed = all(ch["passed"] for ch in gate_checks)

    # ── 6. Score Band ──
    thresholds = cfg["score_thresholds"]
    if total_score >= thresholds["priority_renewal"]:
        score_band = "priority_renewal"
        score_band_label = f"Ứng viên Ưu tiên ({thresholds['priority_renewal']:.0f}-100)"
        score_band_color = "gold"
    elif total_score >= thresholds["eligible"]:
        score_band = "eligible"
        score_band_label = f"Đủ chuẩn Partner ({thresholds['eligible']:.0f}-{thresholds['priority_renewal'] - 0.01:.2f})"
        score_band_color = "green"
    elif total_score >= thresholds["below_standard"]:
        score_band = "below_standard"
        score_band_label = f"Dưới chuẩn ({thresholds['below_standard']:.0f}-{thresholds['eligible'] - 0.01:.2f})"
        score_band_color = "amber"
    else:
        score_band = "not_eligible"
        score_band_label = f"Không đủ điều kiện (<{thresholds['below_standard']:.0f})"
        score_band_color = "red"

    # ── 7. Quarterly Dashboard (Q1..Q8 bám tiến độ giải đấu thực tế trong 24M) ──
    quarterly_trend: List[Dict[str, Any]] = []
    q_baseline = clamp(total_score - clamp((y2_points - y1_points) * 0.35, -10.0, 12.0), 35.0, 95.0)
    for q_idx in range(1, 9):
        q_year = (evaluation_year - 1) if q_idx <= 4 else evaluation_year
        q_num = q_idx if q_idx <= 4 else (q_idx - 4)
        q_label = f"{q_year}-Q{q_num}"
        if q_idx == 8:
            q_score = total_score
        else:
            progress = q_idx / 8.0
            interp = q_baseline + (total_score - q_baseline) * progress
            q_boost = clamp((quarter_stage_pts.get(q_idx, 0.0) - avg_stage_pts) * 0.25, -4.5, 5.5) if stage_pts_list else 0.0
            q_score = round(clamp(interp + q_boost, 30.0, 99.5), 2)
        quarterly_trend.append({
            "quarter_index": q_idx,
            "label": q_label,
            "total_score": q_score,
            "audit_status": "verified",
        })

    # ── 8. Tóm tắt lý do đánh giá minh bạch (Evaluation Insights) ──
    evaluation_insights: List[str] = []
    if intl_titles > 0:
        evaluation_insights.append(f"🏆 {intl_titles} chức vô địch Quốc tế & {intl_appearances} lần dự giải QT")
    elif intl_appearances > 0:
        evaluation_insights.append(f"🌍 {intl_appearances} lần góp mặt sân khấu Quốc tế")
    if regional_titles > 0:
        evaluation_insights.append(f"🥇 {regional_titles} chức vô địch VCT khu vực")
    if not is_incumbent_partner and (main_stage_appearances >= 2 or intl_appearances >= 1):
        evaluation_insights.append("🚀 Ngựa ô Challenger bứt phá mạnh từ vòng loại lên sân khấu chính")
    if effective_org_tier < seed_org_tier:
        evaluation_insights.append(f"📈 Thăng hạng uy tín tổ chức: Tier-{seed_org_tier} → Tier-{effective_org_tier}")
    elif effective_org_tier > seed_org_tier:
        evaluation_insights.append(f"📉 Suy giảm uy tín tổ chức: Tier-{seed_org_tier} → Tier-{effective_org_tier}")
    if prize_money_24m >= 150_000:
        evaluation_insights.append(f"💰 Thu nhập giải đấu mạnh: ${prize_money_24m:,} trong 24M")
    if len(placements_24m) >= 3 and win_rate < 0.35 and intl_appearances == 0:
        evaluation_insights.append(f"⚠️ Phong độ yếu ({win_rate * 100:.1f}% thắng, hụt toàn bộ giải QT)")
    if fire_sale_flag:
        evaluation_insights.append("💸 Chịu ảnh hưởng khủng hoảng tài chính / bán máu")
    if has_player_telemetry and stars_count >= 2:
        evaluation_insights.append(f"⭐ Sở hữu {stars_count} ngôi sao (+3..+5) & {mvp_awards_24m} Match MVP")
    if has_finance_telemetry and cash_reserve_val >= 2000:
        evaluation_insights.append(f"🏦 Quỹ dự trữ rất dày (${cash_reserve_val:,}K · Chủ Tier-{owner_tier_val})")
    elif has_finance_telemetry and cash_reserve_val < -loss_tolerance_k_val:
        evaluation_insights.append(f"🚨 Thủng ngưỡng gồng lỗ (${cash_reserve_val:,}K / giới hạn -${loss_tolerance_k_val}K)")
    if has_finance_telemetry and media_rating_val >= 84:
        evaluation_insights.append(f"📱 Thương hiệu Media & Marketing hàng đầu ({media_rating_val}/99)")
    if has_player_telemetry and not has_igl:
        evaluation_insights.append("⚠️ Đội hình thiếu IGL dẫn dắt chiến thuật")

    return {
        "club_id": club_id,
        "short_code": short_code,
        "name": club_name,
        "logo_url": club_dict.get("logo_url", ""),
        "region_slug": region_slug,
        "country_code": country_info["country_code"],
        "country_name": country_info["country_name"],
        "country_short_name": country_info["short_name"],
        "country_flag": country_info["flag"],
        "org_tier": effective_org_tier,
        "seed_org_tier": seed_org_tier,
        "effective_org_tier": effective_org_tier,
        "was_partner": is_incumbent_partner,
        "story_rating": int(story_rating),
        "power_score": round(power_score, 1),
        "global_elo": round(power_score, 1),
        "total_score": total_score,
        "score_band": score_band,
        "score_band_label": score_band_label,
        "score_band_color": score_band_color,
        "eligibility_gate": {
            "passed": gate_passed,
            "checks": gate_checks,
        },
        "passed_all_floors": passed_all_floors,
        "failed_floors": failed_floors_list,
        "fully_qualified": gate_passed and passed_all_floors and (total_score >= float(cfg["program"]["minimum_total_score"])),
        "evaluation_insights": evaluation_insights[:4],
        "categories": categories_result,
        "quarterly_trend": quarterly_trend,
        "stats_24m": {
            "tournaments_played": len(placements_24m),
            "main_stage_appearances": main_stage_appearances,
            "intl_appearances": intl_appearances,
            "intl_titles": intl_titles,
            "regional_titles": regional_titles,
            "total_cp": total_cp_earned,
            "matches_won": total_matches_won,
            "matches_lost": total_matches_lost,
            "win_rate": round(win_rate * 100, 1),
            "prize_money_24m": prize_money_24m,
            "prize_money_display": f"${prize_money_24m:,}",
            "player_bonus": player_bonus_sum,
            "stars_count": stars_count,
            "mvp_count": mvp_awards_24m,
            "svp_count": svp_awards_24m,
            "has_igl": has_igl,
            "roster_valid": roster_valid_now,
            "payroll": payroll,
            "salary_cap": salary_cap,
            "owner_tier": owner_tier_val,
            "owner_archetype": owner_archetype_val,
            "media_rating": media_rating_val,
            "cash_reserve": cash_reserve_val,
            "last_net_k": last_net_k_val,
            "loss_tolerance_k": loss_tolerance_k_val,
            "consecutive_deficit_years": deficit_years_val,
            "storyline_notes": storyline_notes,
        },
    }


# ─────────────────────────────────────────────────────────────────────────────
# 6. REGION RANKING & COUNTRY CAP SELECTION (SECTION 7 - 10-STEP PROCESS)
# ─────────────────────────────────────────────────────────────────────────────

def evaluate_region_partnership(
    region_slug: str,
    evaluated_clubs: List[Dict[str, Any]],
    config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Thực thi quy trình 10 bước lựa chọn Đội Partner cho 1 khu vực (24 đội -> chọn 8 đội):
    1. Chạy Eligibility Gate
    2. Kiểm tra Điểm sàn 5 danh mục & ngưỡng điểm
    3. Xếp hạng trong khu vực
    4. Áp dụng quy tắc tối đa 2 đội Partner / Quốc gia hoặc Tiểu khu vực (max_partners_per_country = 2)
    5. Đánh dấu đội Giữ vé (Retained), Thăng hạng (Promoted), Rớt hạng (Demoted), Bị chặn bởi Country Cap (Cap Blocked).
    """
    cfg = config or DEFAULT_PARTNERSHIP_CONFIG
    max_per_country = int(cfg["program"].get("max_partners_per_country", 2))
    capacity = int(cfg["program"].get("regional_capacity", 8))
    min_total = float(cfg["program"].get("minimum_total_score", 75.0))

    # Sắp xếp công bằng theo thực chất:
    # Ưu tiên 1: Vượt qua Eligibility Gate (True > False)
    # Ưu tiên 2: Đạt chuẩn đầy đủ (Gate + All Floors + >= minimum_total_score)
    # Ưu tiên 3: Tổng điểm 100 (total_score giảm dần — không để đội 62đ qua floor xếp trên đội 78đ!)
    # Ưu tiên 4: Điểm Competitive Success (E) -> Global Elo
    sorted_clubs = sorted(
        copy.deepcopy(evaluated_clubs),
        key=lambda c: (
            1 if c["eligibility_gate"]["passed"] else 0,
            1 if c["fully_qualified"] else 0,
            c["total_score"],
            c["categories"]["competitive_success"]["score"],
            c["power_score"],
        ),
        reverse=True,
    )

    country_counts: Dict[str, int] = {}
    recommended_ids: List[int] = []
    cap_blocked_ids: List[int] = []

    # Lượt 1: Chọn các đội đạt chuẩn đầy đủ (Gate Passed + All Floors Passed + Score >= 75) theo thứ tự điểm, tôn trọng Country Cap <= 2
    for idx, club in enumerate(sorted_clubs, start=1):
        club["region_rank"] = idx
        c_code = club["country_code"]
        cur_c = country_counts.get(c_code, 0)

        if len(recommended_ids) < capacity:
            if club["eligibility_gate"]["passed"] and club["passed_all_floors"] and club["total_score"] >= min_total:
                if cur_c < max_per_country:
                    recommended_ids.append(club["club_id"])
                    country_counts[c_code] = cur_c + 1
                else:
                    cap_blocked_ids.append(club["club_id"])

    # Lượt 2: Nếu khu vực chưa đủ 8 đội đạt ngưỡng >= 75 sau khi lọc Country Cap,
    # lấy tiếp các đội có Gate Passed và điểm tổng cao nhất kế tiếp mà vẫn TUYỆT ĐỐI tôn trọng Country Cap <= 2
    if len(recommended_ids) < capacity:
        for club in sorted_clubs:
            if len(recommended_ids) >= capacity:
                break
            cid = club["club_id"]
            if cid in recommended_ids:
                continue
            c_code = club["country_code"]
            cur_c = country_counts.get(c_code, 0)
            if club["eligibility_gate"]["passed"]:
                if cur_c < max_per_country:
                    recommended_ids.append(cid)
                    country_counts[c_code] = cur_c + 1
                    club["selected_via_capacity_fill"] = True
                else:
                    if cid not in cap_blocked_ids:
                        cap_blocked_ids.append(cid)

    # Gán nhãn trạng thái đề xuất cho từng đội
    recommended_set = set(recommended_ids)
    cap_blocked_set = set(cap_blocked_ids)

    retained_count = 0
    promoted_count = 0
    demoted_count = 0

    for club in sorted_clubs:
        cid = club["club_id"]
        was_p = club["was_partner"]
        is_rec = cid in recommended_set
        club["ai_recommended"] = is_rec
        club["selected"] = is_rec  # Trạng thái mặc định trên UI trước khi người chơi chỉnh sửa

        if is_rec:
            if was_p:
                club["recommendation_status"] = "retained"
                club["recommendation_label"] = "🟢 Đề xuất Giữ vé"
                retained_count += 1
            else:
                club["recommendation_status"] = "promoted"
                club["recommendation_label"] = "🚀 Đề xuất Thăng hạng"
                promoted_count += 1
        else:
            if cid in cap_blocked_set:
                club["recommendation_status"] = "cap_blocked"
                club["recommendation_label"] = f"⛔ Chặn Country Cap ({club['country_short_name']} 2/2)"
                if was_p:
                    demoted_count += 1
            elif not club["eligibility_gate"]["passed"]:
                club["recommendation_status"] = "gate_failed"
                club["recommendation_label"] = "🚫 Vi phạm Cổng Kiểm duyệt"
                if was_p:
                    demoted_count += 1
            elif not club["passed_all_floors"]:
                club["recommendation_status"] = "floor_failed"
                club["recommendation_label"] = "⚠️ Rớt Điểm sàn Danh mục"
                if was_p:
                    demoted_count += 1
            elif was_p:
                club["recommendation_status"] = "demoted"
                club["recommendation_label"] = "🔻 Đề xuất Thu hồi vé"
                demoted_count += 1
            else:
                club["recommendation_status"] = "challenger"
                club["recommendation_label"] = "⚪ Hạng Challenger"

    # Tổng hợp bộ đếm theo từng Quốc gia / Tiểu khu vực trong khu vực này
    subregions_summary = []
    for sub in get_region_subregions(region_slug):
        scode = sub["code"]
        teams_in_sub = [c for c in sorted_clubs if c["country_code"] == scode]
        selected_in_sub = [c for c in teams_in_sub if c["club_id"] in recommended_set]
        subregions_summary.append({
            "code": scode,
            "name": sub["name"],
            "short_name": sub["short_name"],
            "flag": sub["flag"],
            "max_cap": max_per_country,
            "total_teams": len(teams_in_sub),
            "selected_count": len(selected_in_sub),
            "selected_codes": [c["short_code"] for c in selected_in_sub],
            "is_full": len(selected_in_sub) >= max_per_country,
        })

    return {
        "region_slug": region_slug,
        "regional_capacity": capacity,
        "max_partners_per_country": max_per_country,
        "recommended_club_ids": recommended_ids,
        "retained_count": retained_count,
        "promoted_count": promoted_count,
        "demoted_count": demoted_count,
        "subregions": subregions_summary,
        "clubs": sorted_clubs,
    }


# ─────────────────────────────────────────────────────────────────────────────
# 7. HARD VALIDATION FOR USER MANUAL PARTNER SELECTION
# ─────────────────────────────────────────────────────────────────────────────

def validate_manual_partner_selection(
    region_slug: str,
    selected_club_ids: List[int],
    region_clubs: List[Dict[str, Any]],
    config: Optional[Dict[str, Any]] = None,
) -> Tuple[bool, str, List[Dict[str, Any]]]:
    """Kiểm tra nghiêm ngặt danh sách đội Partner do người chơi chốt cho 1 khu vực:
    1. Bắt buộc chọn đúng 8 đội (regional_capacity = 8).
    2. Tất cả đội được chọn phải thuộc khu vực đó.
    3. RÀNG BUỘC CỨNG: Không một Quốc gia / Tiểu khu vực nào được vượt quá 2 đội (max_partners_per_country = 2).
    """
    cfg = config or DEFAULT_PARTNERSHIP_CONFIG
    max_per_country = int(cfg["program"].get("max_partners_per_country", 2))
    capacity = int(cfg["program"].get("regional_capacity", 8))

    unique_ids = []
    for cid in selected_club_ids:
        icid = int(cid)
        if icid not in unique_ids:
            unique_ids.append(icid)

    club_map = {int(c.get("club_id") or c.get("id")): c for c in region_clubs}
    violations: List[Dict[str, Any]] = []

    # Kiểm tra các đội có thuộc khu vực không
    invalid_clubs = [cid for cid in unique_ids if cid not in club_map]
    if invalid_clubs:
        return (
            False,
            f"Khu vực {region_slug.upper()} có ID đội không hợp lệ: {invalid_clubs}",
            [{"type": "invalid_club", "club_ids": invalid_clubs}],
        )

    # Kiểm tra giới hạn Quốc gia / Tiểu khu vực (<= 2 đội)
    by_country: Dict[str, List[Dict[str, Any]]] = {}
    for cid in unique_ids:
        c_obj = club_map[cid]
        s_code = c_obj.get("short_code", "")
        c_code = c_obj.get("country_code") or get_club_country_info(s_code, region_slug)["country_code"]
        by_country.setdefault(c_code, []).append(c_obj)

    for c_code, c_list in by_country.items():
        if len(c_list) > max_per_country:
            meta = SUBREGION_METADATA.get(c_code, {"name": c_code, "flag": "🏳️"})
            team_names = ", ".join(f"{t.get('name')} ({t.get('short_code')})" for t in c_list)
            msg = (
                f"Vi phạm giới hạn Quốc gia / Tiểu khu vực tại {region_slug.upper()}: "
                f"{meta.get('flag', '')} {meta.get('name', c_code)} đang có {len(c_list)}/{max_per_country} đội được chọn ({team_names}). "
                f"Chỉ được phép tối đa {max_per_country} đội Partner cho mỗi quốc gia/tiểu khu vực!"
            )
            violations.append({
                "type": "country_cap_exceeded",
                "region": region_slug,
                "country_code": c_code,
                "country_name": meta.get("name", c_code),
                "selected_count": len(c_list),
                "max_allowed": max_per_country,
                "teams": [t.get("short_code") for t in c_list],
                "message": msg,
            })

    if violations:
        return False, violations[0]["message"], violations

    # Kiểm tra tổng số lượng đội Partner trong khu vực
    if len(unique_ids) != capacity:
        msg = (
            f"Khu vực {region_slug.upper()} hiện đang chọn {len(unique_ids)}/{capacity} đội Partner. "
            f"Vui lòng chọn đúng {capacity} đội cho mỗi khu vực!"
        )
        violations.append({
            "type": "capacity_mismatch",
            "region": region_slug,
            "selected_count": len(unique_ids),
            "required_capacity": capacity,
            "message": msg,
        })
        return False, msg, violations

    return True, "Hợp lệ", []
