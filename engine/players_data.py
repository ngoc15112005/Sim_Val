"""
engine/players_data.py — Pool Tuyển thủ Thực tế (Real-Life VCT Database), Quy tắc Quỹ lương,
Bản sắc Ngoại binh và Bộ tên sinh Tân binh (Regens) theo từng Quốc gia / Tiểu khu vực.
"""

from __future__ import annotations
from typing import Dict, List, Any, Tuple

CORE_ROLES: Tuple[str, ...] = ("Duelist", "Initiator", "Controller", "Sentinel")
ALL_ROLES: Tuple[str, ...] = ("Duelist", "Initiator", "Controller", "Sentinel", "Flex")

ROLE_LABELS: Dict[str, str] = {
    "Duelist": "⚔️ Duelist",
    "Initiator": "⚡ Initiator",
    "Controller": "🌫️ Controller",
    "Sentinel": "🛡️ Sentinel",
    "Flex": "✨ Flex",
}

# Biểu phí lương hàng năm theo Bonus Rating (lũy tiến để ngăn tích trữ siêu sao +4/+5)
SALARY_BY_BONUS: Dict[int, int] = {
    0: 60,    # $60K / mùa
    1: 110,   # $110K / mùa
    2: 180,   # $180K / mùa
    3: 280,   # $280K / mùa
    4: 400,   # $400K / mùa
    5: 550,   # $550K / mùa (siêu sao thế hệ ngốn ~37-45% quỹ lương cả đội Partner)
}

FLEX_SALARY_MULTIPLIER: float = 1.15
BENCH_SALARY_MULTIPLIER: float = 0.50
IGL_SALARY_MULTIPLIER: float = 1.10
IMPORT_SALARY_MULTIPLIER: float = 1.08

# Hệ số điều chỉnh theo thời hạn hợp đồng (1 năm linh hoạt đắt hơn; 3 năm khóa dài hạn chiết khấu AAV)
CONTRACT_TERM_MULTIPLIER: Dict[int, float] = {
    1: 1.05,
    2: 1.00,
    3: 0.93,
}

# Mặt bằng lương đồng nhất toàn cầu (1.00 cho mọi khu vực/quốc gia — cùng đẳng cấp & danh hiệu = cùng giá trị thị trường).
COUNTRY_SALARY_MULTIPLIER: Dict[str, float] = {
    # AMERICAS
    "NA_WEST": 1.00,
    "NA_EAST": 1.00,
    "NA_NORTH": 1.00,
    "BR": 1.00,
    "LATAM": 1.00,
    # PACIFIC
    "KR": 1.00,
    "JP": 1.00,
    "SG_MY": 1.00,
    "TH": 1.00,
    "ID": 1.00,
    "PH": 1.00,
    "VN": 1.00,
    "SA": 1.00,
    # EMEA
    "FR": 1.00,
    "EU_WEST": 1.00,
    "UK_NORD": 1.00,
    "ES": 1.00,
    "DACH": 1.00,
    "TR": 1.00,
    "CIS_MENA": 1.00,
    # CHINA
    "CN_SH": 1.00,
    "CN_BJ": 1.00,
    "CN_SZ": 1.00,
    "CN_HZ": 1.00,
    "CN_CS": 1.00,
    "CN_CD": 1.00,
}

CONTRACT_TYPES_META: Dict[str, Dict[str, str]] = {
    "supermax": {"label": "🔥 Supermax", "color": "#f43f5e", "bg": "rgba(244,63,94,0.16)"},
    "franchise": {"label": "👑 Franchise", "color": "#fbbf24", "bg": "rgba(251,191,36,0.16)"},
    "import_deal": {"label": "✈️ Ngoại Binh", "color": "#38bdf8", "bg": "rgba(56,189,248,0.16)"},
    "loyalty": {"label": "🤝 Tri Ân", "color": "#34d399", "bg": "rgba(52,211,153,0.16)"},
    "rookie": {"label": "🌱 Tân Binh", "color": "#a3e635", "bg": "rgba(163,230,53,0.15)"},
    "bridge": {"label": "⚡ 1 Năm Thử Lửa", "color": "#c084fc", "bg": "rgba(192,132,252,0.16)"},
    "standard": {"label": "📝 Tiêu Chuẩn", "color": "#cbd5e1", "bg": "rgba(148,163,184,0.14)"},
    "free_agent": {"label": "🛒 Tự Do", "color": "#4ade80", "bg": "rgba(16,185,129,0.14)"},
    "retired": {"label": "🕊️ Giải Nghệ", "color": "#94a3b8", "bg": "rgba(148,163,184,0.12)"},
}

# Quỹ lương trần hàng năm ($K) dựa theo Vị thế Partner và Org Tier (từ CLUB_COUNTRY_MAP)
SALARY_CAP_CONFIG: Dict[str, Dict[int, int]] = {
    "partner": {
        1: 1500,  # Partner Tier-S (VD: PRX, T1, SEN, FNC, EDG...)
        2: 1300,  # Partner Tier-A
        3: 1200,  # Partner Tier-B
    },
    "non_partner": {
        1: 850,   # Challenger đại gia
        2: 750,   # Challenger tiêu chuẩn
        3: 650,   # Challenger quy mô nhỏ
    },
}

MAX_FOREIGN_STARTERS: int = 2
MAX_STARTERS: int = 5
MAX_BENCH: int = 2

# Độ cởi mở ngoại binh theo Quốc gia / Tiểu khu vực (0.05 = cực kỳ khắt khe nội địa, 0.45 = rất cởi mở)
IMPORT_OPENNESS_BY_COUNTRY: Dict[str, float] = {
    # PACIFIC
    "KR": 0.05,       # Hàn Quốc: Cực kỳ khắt khe, rất ít dùng ngoại binh (hiếm mới thấy 1 người)
    "VN": 0.06,       # Việt Nam: Bản sắc thuần Việt cao, rất ít ngoại binh
    "CN_SH": 0.14,    # Trung Quốc (cộng đồng China coi các hub CN là nội binh; rất ít lấy ngoại binh ngoài TQ)
    "CN_BJ": 0.12,
    "CN_SZ": 0.14,
    "CN_HZ": 0.12,
    "CN_CS": 0.08,
    "CN_CD": 0.08,
    "JP": 0.18,       # Nhật Bản: Ưu tiên nội địa Nhật, thỉnh thoảng kẹp 1-2 ngoại binh Hàn/Châu Á
    "ID": 0.15,
    "TH": 0.16,
    "PH": 0.15,
    "SA": 0.25,
    "SG_MY": 0.40,    # Đông Nam Á quốc tế (PRX, DSG): cởi mở cao
    # AMERICAS
    "BR": 0.10,       # Brazil: Bản sắc Brazil mạnh, rất ít ngoại binh
    "LATAM": 0.22,
    "NA_WEST": 0.28,
    "NA_EAST": 0.28,
    "NA_NORTH": 0.30,
    # EMEA
    "TR": 0.12,       # Thổ Nhĩ Kỳ: Ưu tiên đội hình thuần Thổ
    "FR": 0.24,
    "ES": 0.28,
    "DACH": 0.26,
    "CIS_MENA": 0.22,
    "UK_NORD": 0.40,
    "EU_WEST": 0.45,  # Pan-EMEA quốc tế (FNC, VIT, TL, TH)
}

# Ghi đè độ khắt khe ngoại binh cho một số CLB đặc thù (ít chứ không phải 0%)
CLUB_IMPORT_OPENNESS_OVERRIDES: Dict[str, float] = {
    "T1": 0.08,
    "GEN": 0.04,
    "DRX": 0.05,
    "NS": 0.03,
    "DK": 0.04,
    "GAM": 0.05,
    "FC": 0.05,
    "LOUD": 0.08,
    "PRX": 0.42,
    "FNC": 0.45,
    "TH": 0.45,
    "VIT": 0.45,
    "EDG": 0.06,
    "BLG": 0.06,
    "TE": 0.05,
}


# ─────────────────────────────────────────────────────────────────────────────
# REAL-LIFE ROSTERS POOL (Cập nhật thị trường chuyển nhượng, off-season & nguồn
# tin uy tín chuẩn bị cho VCT 2027 Kickoff across Pacific, Americas, EMEA & CN)
# Định dạng mỗi tuyển thủ: (ign, age, nationality, primary_role, bonus_rating, secondary_role, is_flex)
# ─────────────────────────────────────────────────────────────────────────────

REAL_LIFE_ROSTERS: Dict[str, List[Tuple[str, int, str, str, int, str | None, bool]]] = {
    # ── PACIFIC (8 Partners: PRX, GEN, T1, CR, FS, RRQ, ZETA, GAM + Challengers) ──
    "PRX": [
        ("f0rsakeN", 22, "ID", "Flex", 3, "Controller", True),
        ("primmie", 20, "TH", "Duelist", 3, "Sentinel", False),
        ("something", 24, "CIS_MENA", "Duelist", 2, None, False),
        ("invy", 22, "PH", "Initiator", 1, "Flex", True),
        ("PatMen", 24, "PH", "Sentinel", 1, "Initiator", False),
    ],
    "GEN": [
        ("t3xture", 27, "KR", "Duelist", 3, None, False),
        ("MaKo", 24, "KR", "Controller", 3, None, False),
        ("Karon", 24, "KR", "Controller", 2, "Sentinel", False),
        ("Dambi", 22, "KR", "Duelist", 2, "Flex", True),
        ("Ray", 18, "KR", "Initiator", 1, "Flex", True),
    ],
    "T1": [
        ("TenZ", 25, "NA_NORTH", "Controller", 3, "Flex", True),
        ("BuZz", 23, "KR", "Duelist", 2, None, False),
        ("iZu", 21, "KR", "Sentinel", 2, "Duelist", False),
        ("stax", 26, "KR", "Initiator", 1, None, False),
        ("crashies", 29, "NA_WEST", "Initiator", 1, "Flex", True),
    ],
    "CR": [
        ("Meiy", 23, "JP", "Duelist", 2, None, False),
        ("SugarZ3ro", 23, "JP", "Controller", 2, None, False),
        ("Akame", 21, "KR", "Initiator", 1, "Flex", True),
        ("CLZ", 24, "JP", "Flex", 1, "Initiator", True),
        ("Aace", 20, "JP", "Sentinel", 1, "Controller", False),
    ],
    "FS": [
        ("Kr1stal", 24, "CIS_MENA", "Initiator", 2, None, False),
        ("ara", 21, "EU_WEST", "Duelist", 1, None, False),
        ("JitBoyS", 22, "TH", "Sentinel", 1, "Controller", False),
        ("Killua", 21, "TH", "Flex", 1, "Initiator", True),
        ("seph1roth", 22, "TH", "Controller", 1, "Sentinel", False),
    ],
    "RRQ": [
        ("Jemkin", 22, "ID", "Duelist", 2, None, False),
        ("Monyet", 21, "ID", "Controller", 1, "Duelist", False),
        ("xffero", 24, "ID", "Sentinel", 1, "Controller", False),
        ("xavi8k", 25, "PH", "Initiator", 1, "Controller", False),
        ("autumn", 25, "SG_MY", "Flex", 1, "Duelist", True),
    ],
    "ZETA": [
        ("SyouTa", 22, "JP", "Controller", 1, "Duelist", False),
        ("Absol", 20, "JP", "Duelist", 1, "Sentinel", False),
        ("eKo", 25, "KR", "Initiator", 1, "Flex", True),
        ("yatsuka", 20, "JP", "Sentinel", 1, "Controller", False),
        ("KEN", 20, "KR", "Flex", 1, "Duelist", True),
    ],
    "GAM": [
        ("crazyguy", 30, "VN", "Initiator", 2, "Controller", False),
        ("Gin", 23, "VN", "Controller", 1, "Flex", True),
        ("Mihlog", 22, "VN", "Duelist", 1, "Flex", True),
        ("Suka", 25, "VN", "Flex", 1, "Initiator", True),
        ("KillerS", 22, "VN", "Sentinel", 0, "Initiator", False),
    ],
    # Pacific Non-Partners / Challengers
    "NS": [
        ("Francis", 23, "KR", "Flex", 1, "Duelist", True),
        ("UdoTan", 22, "KR", "Duelist", 1, "Sentinel", False),
        ("Xross", 19, "KR", "Initiator", 1, None, False),
        ("Ivy", 21, "KR", "Sentinel", 1, "Controller", False),
        ("Rb", 25, "KR", "Controller", 0, "Sentinel", False),
    ],
    "DRX": [
        ("XoNs", 17, "KR", "Duelist", 1, None, False),
        ("Flicker", 19, "KR", "Flex", 1, "Duelist", True),
        ("NGen", 21, "KR", "Initiator", 1, None, False),
        ("Athan", 19, "KR", "Controller", 0, None, False),
        ("Yong", 18, "KR", "Sentinel", 0, "Flex", True),
    ],
    "DFM": [
        ("Lakia", 26, "KR", "Initiator", 1, None, False),
        ("Suggest", 24, "KR", "Duelist", 1, None, False),
        ("gyen", 20, "JP", "Controller", 0, None, False),
        ("Minty", 25, "JP", "Sentinel", 0, "Controller", False),
        ("popogachi", 23, "JP", "Flex", 0, "Initiator", True),
    ],
    "DK": [
        ("Estrella", 27, "KR", "Initiator", 1, None, False),
        ("Hermes", 21, "KR", "Controller", 1, "Flex", True),
        ("flora", 20, "KR", "Duelist", 1, "Sentinel", False),
        ("Wolverine", 21, "KR", "Sentinel", 0, "Initiator", False),
        ("Kally", 19, "KR", "Flex", 0, "Duelist", True),
    ],
    "BOOM": [
        ("NcSlasher", 25, "ID", "Initiator", 1, None, False),
        ("kellyS", 26, "PH", "Flex", 1, "Sentinel", True),
        ("xan", 19, "SG_MY", "Duelist", 1, None, False),
        ("naTz", 25, "ID", "Controller", 0, "Sentinel", False),
        ("Iceyyy", 18, "SG_MY", "Sentinel", 0, "Duelist", False),
    ],
    "FC": [
        ("YESicaN", 24, "VN", "Initiator", 1, None, False),
        ("f1cio", 21, "VN", "Controller", 1, None, False),
        ("Nia", 21, "VN", "Duelist", 1, None, False),
        ("bucute", 21, "VN", "Sentinel", 0, None, False),
        ("twilight", 22, "VN", "Flex", 0, "Duelist", True),
    ],
    # ── AMERICAS (8 Partners: G2, NRG, SEN, 100T, LEV, LOUD, MIBR, KRU + Challengers) ──
    "G2": [
        ("Sato", 19, "BR", "Duelist", 3, None, False),
        ("trent", 21, "NA_WEST", "Initiator", 2, None, False),
        ("leaf", 22, "NA_EAST", "Sentinel", 2, None, False),
        ("kiNgg", 24, "LATAM", "Controller", 2, "Flex", True),
        ("HYUNMIN", 20, "KR", "Duelist", 2, "Flex", True),
    ],
    "NRG": [
        ("zekken", 21, "NA_EAST", "Flex", 3, "Duelist", True),
        ("Ethan", 26, "NA_WEST", "Initiator", 2, "Flex", True),
        ("mada", 22, "NA_NORTH", "Duelist", 2, None, False),
        ("eeiu", 25, "NA_NORTH", "Initiator", 1, None, False),
        ("skuba", 22, "NA_WEST", "Controller", 1, "Sentinel", False),
    ],
    "SEN": [
        ("johnqt", 27, "CIS_MENA", "Controller", 2, "Sentinel", False),
        ("keiko", 22, "UK_NORD", "Sentinel", 2, "Flex", True),
        ("OXY", 21, "NA_EAST", "Duelist", 2, None, False),
        ("brawk", 26, "NA_EAST", "Initiator", 2, None, False),
        ("canezerra", 18, "NA_EAST", "Flex", 2, "Duelist", True),
    ],
    "100T": [
        ("Cryocells", 23, "NA_WEST", "Sentinel", 3, "Duelist", False),
        ("Timotino", 19, "NA_NORTH", "Duelist", 2, None, False),
        ("Asuna", 23, "NA_EAST", "Flex", 1, "Initiator", True),
        ("bang", 22, "NA_WEST", "Controller", 1, None, False),
        ("vora", 22, "NA_NORTH", "Initiator", 1, None, False),
    ],
    "LEV": [
        ("Neon", 18, "LATAM", "Sentinel", 3, "Flex", True),
        ("erde", 18, "LATAM", "Controller", 3, "Flex", True),
        ("lukxo", 19, "BR", "Sentinel", 2, "Duelist", False),
        ("blowz", 19, "BR", "Initiator", 1, None, False),
        ("spikeziN", 19, "BR", "Duelist", 1, "Flex", True),
    ],
    "LOUD": [
        ("cortezia", 21, "BR", "Sentinel", 2, "Controller", False),
        ("artzin", 22, "BR", "Flex", 1, "Initiator", True),
        ("basic", 22, "BR", "Initiator", 1, "Controller", False),
        ("tkzin", 18, "BR", "Flex", 1, "Controller", True),
        ("DaviH", 23, "ES", "Duelist", 1, "Sentinel", False),
    ],
    "MIBR": [
        ("Mazino", 25, "LATAM", "Controller", 2, "Flex", True),
        ("dgzin", 25, "BR", "Duelist", 1, None, False),
        ("Kring", 24, "BR", "Initiator", 1, None, False),
        ("phc", 20, "BR", "Flex", 1, "Controller", True),
        ("turkish", 20, "BR", "Sentinel", 0, None, False),
    ],
    "KRU": [
        ("Darker", 21, "LATAM", "Initiator", 2, "Flex", True),
        ("shyy", 22, "LATAM", "Sentinel", 1, "Controller", False),
        ("david", 22, "LATAM", "Duelist", 1, "Flex", True),
        ("benG", 23, "NA_WEST", "Controller", 0, None, False),
        ("Raised", 21, "BR", "Flex", 0, "Initiator", True),
    ],
    # Americas Non-Partners
    "C9": [
        ("Derrek", 28, "NA_WEST", "Initiator", 1, None, False),
        ("alym", 20, "NA_WEST", "Duelist", 1, "Sentinel", False),
        ("nightz", 20, "NA_EAST", "Flex", 1, "Controller", True),
        ("GLYPH", 22, "NA_WEST", "Controller", 0, None, False),
        ("FireBallOps", 21, "NA_EAST", "Sentinel", 0, "Flex", True),
    ],
    "2G": [
        ("gobera", 25, "BR", "Duelist", 1, "Flex", True),
        ("xenom", 22, "BR", "Controller", 1, "Sentinel", False),
        ("prozin", 25, "BR", "Initiator", 0, "Flex", True),
        ("frz", 25, "BR", "Sentinel", 0, "Initiator", False),
        ("Zanatsu", 24, "BR", "Flex", 0, "Duelist", True),
    ],
    # ── EMEA (8 Partners: FNC, VIT, FUT, M8, KC, TH, TL, BBL + Challengers) ──
    "FNC": [
        ("valyn", 23, "NA_WEST", "Controller", 3, None, False),
        ("kaajak", 21, "EU_WEST", "Duelist", 2, None, False),
        ("marteen", 21, "EU_WEST", "Flex", 2, "Duelist", True),
        ("Minny", 20, "EU_WEST", "Sentinel", 2, None, False),
        ("Cloud", 22, "CIS_MENA", "Initiator", 1, "Flex", True),
    ],
    "VIT": [
        ("Chronicle", 24, "CIS_MENA", "Flex", 3, "Initiator", True),
        ("jawgemo", 26, "NA_WEST", "Duelist", 2, "Controller", False),
        ("Sayonara", 20, "CIS_MENA", "Initiator", 2, "Duelist", False),
        ("Jamppi", 25, "UK_NORD", "Controller", 1, "Sentinel", False),
        ("PROFEK", 21, "EU_WEST", "Sentinel", 1, "Controller", False),
    ],
    "FUT": [
        ("aspas", 23, "BR", "Duelist", 4, None, False),
        ("Wo0t", 20, "TR", "Flex", 2, "Initiator", True),
        ("yetujey", 21, "TR", "Sentinel", 2, None, False),
        ("batujnax", 21, "TR", "Initiator", 1, None, False),
        ("hezacoil", 19, "TR", "Controller", 1, "Flex", True),
    ],
    "M8": [
        ("Alfajer", 21, "TR", "Flex", 3, "Duelist", True),
        ("Boaster", 31, "UK_NORD", "Initiator", 2, "Controller", False),
        ("Ruxic", 20, "TR", "Controller", 1, None, False),
        ("MAGNUM", 25, "EU_WEST", "Sentinel", 1, None, False),
        ("kozzy", 17, "EU_WEST", "Duelist", 1, None, False),
    ],
    "KC": [
        ("dos9", 22, "CIS_MENA", "Duelist", 2, None, False),
        ("N4RRATE", 23, "NA_WEST", "Initiator", 2, "Flex", True),
        ("SUYGETSU", 24, "CIS_MENA", "Sentinel", 1, "Controller", False),
        ("Avez", 21, "CIS_MENA", "Controller", 1, "Duelist", False),
        ("LewN", 20, "TR", "Flex", 1, "Duelist", True),
    ],
    "TH": [
        ("RieNs", 21, "TR", "Initiator", 2, None, False),
        ("benjyfishy", 22, "UK_NORD", "Sentinel", 2, "Flex", True),
        ("hiro", 20, "EU_WEST", "Controller", 1, "Sentinel", False),
        ("chloric", 24, "NA_WEST", "Initiator", 1, "Flex", True),
        ("Jamelinho213", 17, "FR", "Duelist", 1, None, False),
    ],
    "TL": [
        ("nAts", 24, "CIS_MENA", "Sentinel", 2, "Controller", False),
        ("kamo", 21, "EU_WEST", "Flex", 2, "Duelist", True),
        ("Kicks", 21, "EU_WEST", "Controller", 1, "Initiator", False),
        ("Kachoww", 17, "TR", "Duelist", 1, None, False),
        ("GSR", 18, "EU_WEST", "Initiator", 1, None, False),
    ],
    "BBL": [
        ("ComeBack", 20, "TR", "Duelist", 2, None, False),
        ("Lar0k", 20, "TR", "Flex", 2, "Duelist", True),
        ("Rosé", 22, "TR", "Initiator", 1, None, False),
        ("oroni", 21, "TR", "Sentinel", 1, None, False),
        ("Loita", 22, "TR", "Controller", 1, None, False),
    ],
    # EMEA Non-Partner (NAVI Junior)
    "NAVI": [
        ("Darxcio", 19, "FR", "Duelist", 1, None, False),
        ("Javelin", 20, "CIS_MENA", "Initiator", 1, None, False),
        ("Kolosha", 19, "CIS_MENA", "Controller", 0, None, False),
        ("sizovskyy", 19, "EU_WEST", "Sentinel", 0, None, False),
        ("avey", 19, "CIS_MENA", "Flex", 0, "Initiator", True),
    ],
    # ── CHINA (8 Partners: XLG, BLG, TE, AG, WBG, TYL, EDG, JDG + DRG) ──
    "XLG": [
        ("ZmjjKK", 22, "CN_SH", "Duelist", 4, None, False),
        ("happywei", 21, "CN_SH", "Sentinel", 2, None, False),
        ("WsLeo", 22, "CN_HZ", "Controller", 1, "Flex", True),
        ("d4v41", 28, "SG_MY", "Initiator", 1, "Controller", False),
        ("Zeus", 22, "PH", "Flex", 1, "Duelist", True),
    ],
    "BLG": [
        ("whzy", 23, "CN_SH", "Duelist", 2, None, False),
        ("Smoggy", 23, "CN_SZ", "Controller", 2, "Flex", True),
        ("Knight", 23, "CN_BJ", "Initiator", 1, None, False),
        ("nephh", 23, "SG_MY", "Flex", 1, "Initiator", True),
        ("alvin", 20, "NA_EAST", "Sentinel", 1, None, False),
    ],
    "TE": [
        ("CHICHOO", 24, "CN_SH", "Controller", 2, "Sentinel", False),
        ("nobody", 24, "CN_BJ", "Initiator", 2, None, False),
        ("FengF", 22, "CN_BJ", "Duelist", 2, None, False),
        ("Kai", 23, "CN_SZ", "Sentinel", 1, "Duelist", False),
        ("Nicc", 23, "CN_HZ", "Flex", 1, "Initiator", True),
    ],
    "AG": [
        ("Jinggg", 23, "SG_MY", "Duelist", 2, "Flex", True),
        ("Spring", 22, "CN_SZ", "Flex", 2, "Duelist", True),
        ("f4ngeer", 19, "CIS_MENA", "Controller", 1, "Initiator", False),
        ("K1ra", 21, "CN_BJ", "Sentinel", 1, "Duelist", False),
        ("shr1mp", 22, "CN_SH", "Initiator", 1, None, False),
    ],
    "WBG": [
        ("Lysoar", 21, "CN_CD", "Controller", 2, None, False),
        ("Satoshi", 21, "CN_SH", "Duelist", 1, None, False),
        ("Erv", 21, "CN_BJ", "Sentinel", 1, None, False),
        ("Yoyo", 22, "CN_HZ", "Initiator", 1, "Flex", True),
        ("heybay", 28, "CN_SZ", "Flex", 1, "Sentinel", True),
    ],
    "TYL": [
        ("slowly", 25, "CN_CD", "Initiator", 2, "Duelist", False),
        ("splash", 21, "ID", "Duelist", 2, None, False),
        ("SiuFatBB", 26, "CN_SZ", "Controller", 1, "Initiator", False),
        ("sunfloweR", 18, "CIS_MENA", "Flex", 1, "Initiator", True),
        ("Sharks", 20, "CN_SH", "Sentinel", 1, "Controller", False),
    ],
    "EDG": [
        ("Rossy", 23, "NA_WEST", "Initiator", 2, "Flex", True),
        ("stew", 21, "KR", "Duelist", 2, None, False),
        ("yosemite", 24, "CN_CS", "Sentinel", 1, "Controller", False),
        ("iamgrq", 22, "CN_CD", "Controller", 1, None, False),
        ("Jieni7", 21, "CN_HZ", "Flex", 1, "Duelist", True),
    ],
    "JDG": [
        ("BerLIN", 24, "CN_HZ", "Controller", 1, "Flex", True),
        ("jkuro", 22, "CN_SZ", "Initiator", 1, None, False),
        ("glacier", 18, "CN_CD", "Duelist", 1, None, False),
        ("Yuicaw", 22, "CN_SZ", "Sentinel", 1, "Duelist", False),
        ("crownfisher", 21, "CN_BJ", "Flex", 1, "Controller", True),
    ],
    # China Guest Partner
    "DRG": [
        ("vo0kashu", 24, "CIS_MENA", "Sentinel", 2, None, False),
        ("Life", 23, "CN_SH", "Duelist", 1, None, False),
        ("Flex1n", 22, "CN_BJ", "Controller", 1, None, False),
        ("AAAAY", 25, "CN_BJ", "Initiator", 1, None, False),
        ("SpiritZ1", 21, "CN_SZ", "Flex", 1, "Duelist", True),
    ],
}

# Nhóm Tuyển thủ Tự do (Free Agents) nổi tiếng trên thị trường chuyển nhượng 2027
REAL_LIFE_FREE_AGENTS: List[Tuple[str, int, str, str, int, str | None, bool, str]] = [
    # (ign, age, nationality, primary_role, bonus_rating, secondary_role, is_flex, region_slug)
    ("Derke", 23, "UK_NORD", "Duelist", 3, None, False, "emea"),
    ("Verno", 20, "NA_WEST", "Initiator", 2, "Flex", True, "americas"),
    ("Less", 21, "BR", "Sentinel", 2, None, False, "americas"),
    ("free1ng", 22, "KR", "Sentinel", 2, "Duelist", False, "pacific"),
    ("Leo", 23, "UK_NORD", "Initiator", 2, None, False, "emea"),
    ("saadhak", 29, "LATAM", "Flex", 2, "Initiator", True, "americas"),
    ("s0m", 24, "NA_WEST", "Controller", 2, None, False, "americas"),
    ("keznit", 25, "LATAM", "Duelist", 2, None, False, "americas"),
    ("Rarga", 24, "CIS_MENA", "Duelist", 2, None, False, "china"),
    ("BeYN", 22, "KR", "Initiator", 1, None, False, "pacific"),
    ("mindfreak", 26, "ID", "Controller", 1, None, False, "pacific"),
    ("Demon1", 23, "NA_WEST", "Duelist", 1, "Controller", False, "americas"),
    ("tex", 26, "NA_WEST", "Sentinel", 1, None, False, "americas"),
    ("yay", 28, "NA_EAST", "Sentinel", 1, "Duelist", False, "americas"),
    ("BABYBAY", 31, "NA_EAST", "Duelist", 1, "Initiator", False, "americas"),
    ("koalanoob", 22, "NA_NORTH", "Duelist", 1, None, False, "americas"),
    ("C0M", 25, "NA_EAST", "Initiator", 1, None, False, "americas"),
    ("Sayf", 25, "UK_NORD", "Flex", 1, "Duelist", True, "emea"),
    ("Shao", 26, "CIS_MENA", "Initiator", 1, "Flex", True, "emea"),
    ("trexx", 23, "CIS_MENA", "Flex", 1, "Initiator", True, "emea"),
    ("purp0", 23, "CIS_MENA", "Controller", 1, "Duelist", False, "emea"),
    ("paTiTek", 26, "EU_WEST", "Initiator", 1, "Flex", True, "emea"),
    ("westside", 22, "EU_WEST", "Sentinel", 1, None, False, "emea"),
    ("grubinho", 21, "EU_WEST", "Controller", 1, None, False, "emea"),
    ("Filu", 22, "EU_WEST", "Duelist", 1, None, False, "emea"),
    ("pANcada", 26, "BR", "Controller", 1, None, False, "americas"),
    ("cauanzin", 21, "BR", "Initiator", 1, None, False, "americas"),
    ("mwzera", 24, "BR", "Duelist", 1, "Initiator", False, "americas"),
    ("S1Mon", 22, "CN_HZ", "Initiator", 1, None, False, "china"),
    ("LuoK1ng", 22, "CN_CD", "Controller", 1, None, False, "china"),
    ("rushia", 21, "CN_CD", "Controller", 1, None, False, "china"),
    ("Zest", 25, "KR", "Initiator", 1, None, False, "pacific"),
    ("Sylvan", 25, "KR", "Controller", 1, None, False, "pacific"),
    ("Marved", 26, "NA_NORTH", "Controller", 1, None, False, "americas"),
    ("cNed", 24, "TR", "Duelist", 1, None, False, "emea"),
    ("Dep", 26, "JP", "Duelist", 1, None, False, "pacific"),
    ("BerserX", 23, "ID", "Sentinel", 1, None, False, "pacific"),
    ("Famouz", 24, "ID", "Duelist", 1, None, False, "pacific"),
    ("KiraVN", 20, "VN", "Duelist", 1, None, False, "pacific"),
]

# Danh sách IGL (In-Game Leader) thực tế trong pool VCT 2027 & Free Agents
REAL_LIFE_IGL_IGNS: frozenset[str] = frozenset({
    # Pacific
    "f0rsakeN", "Karon", "MaKo", "stax", "SugarZ3ro", "Kr1stal", "xavi8k",
    "eKo", "crazyguy", "Francis", "NGen", "Lakia", "Estrella", "NcSlasher",
    "kellyS", "YESicaN",
    # Americas
    "kiNgg", "Ethan", "johnqt", "vora", "erde", "artzin", "Mazino",
    "Darker", "shyy", "Derrek", "frz",
    # EMEA
    "valyn", "Jamppi", "batujnax", "Boaster", "MAGNUM", "Avez",
    "chloric", "nAts", "Rosé", "Javelin",
    # China
    "WsLeo", "nephh", "nobody", "shr1mp", "heybay", "SiuFatBB",
    "Rossy", "BerLIN", "jkuro", "Flex1n", "AAAAY",
    # Free Agents
    "Sayf", "Zest", "Verno", "saadhak", "Shao", "LuoK1ng",
})
REAL_LIFE_IGL_LOWER: frozenset[str] = frozenset(ign.lower() for ign in REAL_LIFE_IGL_IGNS)


def is_real_life_igl(ign: str | None) -> bool:
    """Kiểm tra một tuyển thủ thực tế có phải IGL trong cơ sở dữ liệu VCT hay không."""
    if not ign:
        return False
    return str(ign).strip().lower() in REAL_LIFE_IGL_LOWER


# Thành tích VCT Quốc tế thực tế (2021–2026) để định giá lương & hợp đồng sát thực tế ngay từ đầu chiến dịch.
# Sẽ tự động CỘNG DỒN thêm mọi cúp / Match MVP / SVP mới mà tuyển thủ giành được trong chiến dịch.
REAL_LIFE_ACCOLADES: Dict[str, Dict[str, int]] = {
    # Champions Winners & Finals MVPs (2021–2026)
    "cNed": {"champions_titles": 1},
    "aspas": {"champions_titles": 1},
    "Less": {"champions_titles": 1},
    "saadhak": {"champions_titles": 1},
    "pANcada": {"champions_titles": 1, "tournament_mvps": 1},
    "Ethan": {"champions_titles": 2},
    "jawgemo": {"champions_titles": 1},
    "C0M": {"champions_titles": 1},
    "Demon1": {"champions_titles": 1, "tournament_mvps": 1},
    "ZmjjKK": {"champions_titles": 1, "tournament_mvps": 1},
    "Smoggy": {"champions_titles": 1},
    "S1Mon": {"champions_titles": 1},
    "CHICHOO": {"champions_titles": 1},
    "nobody": {"champions_titles": 1},
    "mada": {"champions_titles": 1},
    "s0m": {"champions_titles": 1},
    "skuba": {"champions_titles": 1},
    "brawk": {"champions_titles": 1, "tournament_mvps": 1},
    "artzin": {"champions_titles": 1},
    "cortezia": {"champions_titles": 1},
    "basic": {"champions_titles": 1},
    "DaviH": {"champions_titles": 1},
    "tkzin": {"champions_titles": 1},
    "erde": {"tournament_mvps": 1},
    # Masters / LOCK//IN Winners & MVPs (2021–2026)
    "Chronicle": {"masters_titles": 3},
    "nAts": {"masters_titles": 1},
    "TenZ": {"masters_titles": 2, "tournament_mvps": 1},
    "yay": {"masters_titles": 1, "tournament_mvps": 1},
    "crashies": {"masters_titles": 1},
    "Marved": {"masters_titles": 1},
    "Shao": {"masters_titles": 1},
    "SUYGETSU": {"masters_titles": 1, "tournament_mvps": 1},
    "Boaster": {"masters_titles": 2},
    "Derke": {"masters_titles": 2, "tournament_mvps": 2},
    "Alfajer": {"masters_titles": 2},
    "Leo": {"masters_titles": 2},
    "zekken": {"masters_titles": 1, "tournament_mvps": 1},
    "johnqt": {"masters_titles": 1},
    "t3xture": {"masters_titles": 1, "tournament_mvps": 1},
    "Karon": {"masters_titles": 1},
    "Lakia": {"masters_titles": 1},
    "stax": {"masters_titles": 1},
    "iZu": {"masters_titles": 1},
    "f0rsakeN": {"masters_titles": 1, "tournament_mvps": 1},
    "d4v41": {"masters_titles": 1},
    "mindfreak": {"masters_titles": 1},
    "something": {"masters_titles": 1},
    "Jinggg": {"masters_titles": 1},
    "Rb": {"masters_titles": 1},
    "UdoTan": {"masters_titles": 1},
    "Ivy": {"masters_titles": 1},
    "Francis": {"masters_titles": 1},
    "Xross": {"masters_titles": 1},
    "Dambi": {"tournament_mvps": 1},
    "kiNgg": {"masters_titles": 1},
    "Sato": {"masters_titles": 1},
    "blowz": {"masters_titles": 1},
    "Neon": {"masters_titles": 1, "tournament_mvps": 1},
    "spikeziN": {"masters_titles": 1},
}
REAL_LIFE_ACCOLADES_LOWER: Dict[str, Dict[str, int]] = {
    k.lower(): dict(v) for k, v in REAL_LIFE_ACCOLADES.items()
}


def get_real_life_accolades(ign: str | None) -> Dict[str, int]:
    """Trả về bản sao thành tích VCT thực tế (2021–2026) cho tuyển thủ nếu có."""
    base = {
        "champions_titles": 0,
        "masters_titles": 0,
        "ewc_gauntlet_titles": 0,
        "intl_runners_up": 0,
        "regional_titles": 0,
        "tournament_mvps": 0,
        "mvp_count": 0,
        "svp_count": 0,
        "world_poty_count": 0,
        "world_top3_count": 0,
        "world_top10_count": 0,
        "regional_role_1st": 0,
        "regional_role_top3": 0,
    }
    if not ign:
        return base
    hit = REAL_LIFE_ACCOLADES_LOWER.get(str(ign).strip().lower())
    if hit:
        base.update(hit)
    return base


# ─────────────────────────────────────────────────────────────────────────────
# BỘ TỪ VỰNG SINH TÊN IGN CHUẨN QUỐC GIA (CHO CÁC ĐỘI TIER 2 & REGEN TƯƠNG LAI)
# ─────────────────────────────────────────────────────────────────────────────

COUNTRY_IGN_POOLS: Dict[str, List[str]] = {
    "KR": ["Haneul", "Jinho", "Taeyang", "Minjun", "Seojun", "Jiho", "DoYun", "SiWoo", "Yeon", "Kael", "Ryu", "Sion", "Woon", "Bori", "Chae", "Hyuk", "Jin", "Gyu", "Myung", "Tae"],
    "JP": ["Sora", "Kuro", "Ren", "Haru", "Yuki", "Kaito", "Riku", "Takumi", "Shun", "Nagi", "Aoi", "Rei", "Akira", "Daichi", "Toma", "Kenta", "Ryo", "Hayato"],
    "SG_MY": ["Lix", "Zenith", "Kage", "RazeMY", "Syz", "Velo", "Zeph", "Xel", "Aiden", "KaelSG", "Jovan", "NeroSG", "Rayn"],
    "ID": ["Bima", "Raka", "Zaky", "Diaz", "Fajar", "Hafiz", "Rey", "Candra", "Arga", "Naufal", "Galih", "Bagas", "Vino"],
    "TH": ["Klao", "Namo", "TaeTH", "Poon", "Bozz", "MewTH", "Oat", "Khao", "Nonny", "BossTH", "Winz", "Tle", "BankTH"],
    "VN": [
        "Hoang", "PhongZ", "Khang", "MinhZ", "DucAnh", "TuanKiet", "V1et", "Loi",
        "Quang", "Huy", "BinVN", "Nhat", "Phat", "Dat", "Bao", "Nghia",
        "Kien", "Trung", "Linh", "Thinh", "Dung", "Tuan", "Cuong", "Son",
        "Hung", "Khanh", "Vy", "Lam", "Binh", "Hieu", "Nam", "Duy",
    ],
    "PH": ["Marco", "Caleb", "Renz", "Jace", "Drei", "ZekePH", "Gelo", "Yohan", "KenjiPH", "Vince", "Kiko", "EnzoPH"],
    "SA": ["Aryan", "Rohan", "Kabir", "Dev", "Zaid", "Vihaan", "Rehan", "Arjun", "Karan", "Samar", "Nikhil", "Ishaan"],
    "TR": ["Emre", "Kaan", "Kerem", "Arda", "Efe", "Bora", "Mert", "Burak", "Yigit", "Deniz", "Ozan", "Sarp", "Alp", "Cem"],
    "FR": ["Léo", "Théo", "Mathis", "Enzo", "Lucas", "Kylian", "Raph", "Noé", "Hugo", "Sacha", "Gabin", "Malo", "Jules"],
    "EU_WEST": ["Niels", "Bram", "Marek", "Kuba", "Viktor", "Lukas", "Matteo", "Sven", "Daan", "Stijn", "Radek", "Tomek", "Filip"],
    "UK_NORD": ["Olle", "Elias", "Oskar", "LeoSE", "Anton", "Kasper", "Mikkel", "TheoUK", "Alfie", "Callum", "Archie", "Joonas", "Aleksi"],
    "ES": ["Iker", "Mateo", "Álvaro", "Pablo", "Diego", "Tiago", "Martín", "Raúl", "Gael", "BrunoES", "Nuno", "Diogo"],
    "DACH": ["Leon", "Felix", "Maxi", "Jonas", "Timo", "Niklas", "Jan", "Moritz", "Noah", "Basti", "Kilian", "Tobi"],
    "CIS_MENA": ["Artem", "Danya", "Sasha", "Ilya", "Egor", "Maxim", "Yura", "Kamil", "Omar", "Tariq", "Ziad", "Rami", "Kirill", "Nikita"],
    "BR": ["Cauã", "LucasBR", "Vini", "Guiz", "Breno", "Thiago", "Luan", "Gabriel", "Mateus", "Pedro", "Rafael", "EnzoBR", "Murilo", "Kaio"],
    "LATAM": ["Santi", "MateoAR", "Feli", "Nacho", "Joaco", "TobiAR", "Nico", "Benja", "Lautaro", "Tomas", "Valen", "Fede", "Gabo"],
    "NA_WEST": ["Cole", "EthanW", "Ryan", "Tyler", "Brandon", "CalebW", "Austin", "Dylan", "Logan", "Gavin", "Kyle", "Jake", "Zane"],
    "NA_EAST": ["Mason", "Carter", "Hunter", "Bryce", "Devon", "Jaden", "Chase", "Trevor", "NoahE", "Grant", "Blake", "Owen", "Luke"],
    "NA_NORTH": ["Liam", "NoahCA", "Xavier", "OwenCA", "FelixCA", "CalebCA", "SamCA", "Marc", "GabrielCA", "Tristan", "MaxCA"],
    "CN_SH": ["HaoRan", "YuZe", "MingXu", "ZiHan", "JiaHao", "WenBo", "YiFan", "ChenXi", "JunYi", "ZhiYuan", "BoWen", "LinFeng"],
    "CN_BJ": ["BeiChen", "JunHao", "TianYu", "ZeYu", "SiYuan", "HongYu", "Qiang", "PengFei", "BoLin", "YuHeng", "KaiWen"],
    "CN_SZ": ["Guang", "Shen", "Zhe", "Dong", "LinSZ", "Jie", "HongSZ", "Rui", "WeiSZ", "Xuan", "JiaSZ", "YuSZ"],
    "CN_HZ": ["Su", "Hang", "ZheJiang", "Lan", "Qing", "FengHZ", "Mu", "Yao", "Yun", "HuiHZ", "ChengHZ", "ZeHZ"],
    "CN_CS": ["Xiang", "Chu", "Han", "LinCS", "BoCS", "Yang", "HaoCS", "Lei", "Zheng", "RuiCS", "Fei"],
    "CN_CD": ["Shu", "Ba", "Chuan", "Rong", "FeiCD", "YuCD", "LinCD", "PengCD", "ZhiCD", "HaoCD", "Sen"],
}

IGN_SUFFIXES: Tuple[str, ...] = ("", "z", "FPS", "x", "1", "GG", "Jr", "zz", "k", "n", "V")
