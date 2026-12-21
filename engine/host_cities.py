"""
engine/host_cities.py — Thư viện thành phố đăng cai thể thao điện tử chuyên nghiệp (80 thành phố).

Phân bổ cân bằng tuyệt đối khắp 4 khu vực giải đấu quốc tế:
- PACIFIC (20 thành phố)
- EMEA (20 thành phố)
- AMERICAS (20 thành phố)
- CHINA (20 thành phố)

Cung cấp cơ chế bốc thăm, đấu thầu 3 ứng viên & kiểm tra hồi chiêu 5 năm cho 4 giải đấu quốc tế:
1. VCT Masters (12 đội từ Kickoff)
2. VCT Gauntlet (16 đội từ Stage 1)
3. Esports World Cup - EWC (16 đội)
4. VALORANT Champions (16 đội cuối mùa)

Quy tắc bốc thăm:
- 4 giải đấu trong cùng 1 năm diễn ra tại 4 khu vực khác nhau (World Tour phân bổ đồng đều).
- Không bao giờ trùng thành phố trong cùng 1 năm.
- Thành phố đã đăng cai giải T sẽ hồi chiêu 5 năm trước khi đăng cai lại chính giải T đó.
"""

import random
from typing import List, Dict, Optional, Any

HOST_CITIES: List[Dict[str, Any]] = [
    # ─────────────────────────────────────────────────────────────────────────
    # 🌏 PACIFIC / CHÂU Á - THÁI BÌNH DƯƠNG (20 Thành Phố)
    # ─────────────────────────────────────────────────────────────────────────
    {
        "id": "tokyo",
        "city_name": "Tokyo",
        "city_name_vi": "Tokyo",
        "country": "Japan",
        "country_vi": "Nhật Bản",
        "country_code": "JP",
        "flag": "🇯🇵",
        "region_slug": "pacific",
        "venue": "Saitama Super Arena",
        "capacity": 36500,
        "atmosphere_tier": "S+",
        "description": "Thánh đường cổ vũ cuồng nhiệt bậc nhất với lượng fan FPS đông đảo.",
    },
    {
        "id": "seoul",
        "city_name": "Seoul",
        "city_name_vi": "Seoul",
        "country": "South Korea",
        "country_vi": "Hàn Quốc",
        "country_code": "KR",
        "flag": "🇰🇷",
        "region_slug": "pacific",
        "venue": "KSPO Dome",
        "capacity": 15000,
        "atmosphere_tier": "S+",
        "description": "Thủ phủ thể thao điện tử toàn cầu tại Công viên Olympic Seoul với hạ tầng đỉnh cao.",
    },
    {
        "id": "bangkok",
        "city_name": "Bangkok",
        "city_name_vi": "Bangkok",
        "country": "Thailand",
        "country_vi": "Thái Lan",
        "country_code": "TH",
        "flag": "🇹🇭",
        "region_slug": "pacific",
        "venue": "IMPACT Arena",
        "capacity": 12000,
        "atmosphere_tier": "S",
        "description": "Trung tâm sôi động của Đông Nam Á với âm thanh cổ vũ vang dội.",
    },
    {
        "id": "singapore",
        "city_name": "Singapore",
        "city_name_vi": "Singapore",
        "country": "Singapore",
        "country_vi": "Singapore",
        "country_code": "SG",
        "flag": "🇸🇬",
        "region_slug": "pacific",
        "venue": "Singapore Indoor Stadium",
        "capacity": 12000,
        "atmosphere_tier": "A",
        "description": "Đảo quốc hiện đại, trung tâm tổ chức sự kiện quốc tế của khu vực.",
    },
    {
        "id": "ho_chi_minh",
        "city_name": "Ho Chi Minh City",
        "city_name_vi": "TP. Hồ Chí Minh",
        "country": "Vietnam",
        "country_vi": "Việt Nam",
        "country_code": "VN",
        "flag": "🇻🇳",
        "region_slug": "pacific",
        "venue": "Nhà thi đấu Phú Thọ",
        "capacity": 10000,
        "atmosphere_tier": "S",
        "description": "Cộng đồng game thủ trẻ tuổi cực kỳ nhiệt huyết và cuồng nhiệt.",
    },
    {
        "id": "hanoi",
        "city_name": "Hanoi",
        "city_name_vi": "Hà Nội",
        "country": "Vietnam",
        "country_vi": "Việt Nam",
        "country_code": "VN",
        "flag": "🇻🇳",
        "region_slug": "pacific",
        "venue": "Cung Điền kinh Trong nhà Mỹ Đình",
        "capacity": 9000,
        "atmosphere_tier": "A",
        "description": "Thủ đô ngàn năm văn hiến với khán đài bùng nổ đam mê esport.",
    },
    {
        "id": "manila",
        "city_name": "Manila",
        "city_name_vi": "Manila",
        "country": "Philippines",
        "country_vi": "Philippines",
        "country_code": "PH",
        "flag": "🇵🇭",
        "region_slug": "pacific",
        "venue": "Mall of Asia Arena",
        "capacity": 20000,
        "atmosphere_tier": "S+",
        "description": "Khán đài rực lửa với những tiếng hò reo vang dội bậc nhất Đông Nam Á.",
    },
    {
        "id": "jakarta",
        "city_name": "Jakarta",
        "city_name_vi": "Jakarta",
        "country": "Indonesia",
        "country_vi": "Indonesia",
        "country_code": "ID",
        "flag": "🇮🇩",
        "region_slug": "pacific",
        "venue": "Indonesia Arena",
        "capacity": 16500,
        "atmosphere_tier": "S",
        "description": "Đất nước vạn đảo với lực lượng fan hâm mộ Valorant khổng lồ.",
    },
    {
        "id": "kuala_lumpur",
        "city_name": "Kuala Lumpur",
        "city_name_vi": "Kuala Lumpur",
        "country": "Malaysia",
        "country_vi": "Malaysia",
        "country_code": "MY",
        "flag": "🇲🇾",
        "region_slug": "pacific",
        "venue": "Axiata Arena Bukit Jalil",
        "capacity": 16000,
        "atmosphere_tier": "A",
        "description": "Nhà thi đấu quy mô lớn, địa điểm quen thuộc của các giải đấu châu lục.",
    },
    {
        "id": "taipei",
        "city_name": "Taipei",
        "city_name_vi": "Đài Bắc",
        "country": "Taiwan",
        "country_vi": "Đài Loan",
        "country_code": "TW",
        "flag": "🇹🇼",
        "region_slug": "pacific",
        "venue": "Taipei Arena",
        "capacity": 15000,
        "atmosphere_tier": "A",
        "description": "Cái nôi công nghệ và esport với truyền thống thi đấu lâu đời.",
    },
    {
        "id": "sydney",
        "city_name": "Sydney",
        "city_name_vi": "Sydney",
        "country": "Australia",
        "country_vi": "Úc",
        "country_code": "AU",
        "flag": "🇦🇺",
        "region_slug": "pacific",
        "venue": "Qudos Bank Arena",
        "capacity": 21000,
        "atmosphere_tier": "S",
        "description": "Thành phố cảng xinh đẹp với phong cách cổ vũ cực kỳ phóng khoáng.",
    },
    {
        "id": "melbourne",
        "city_name": "Melbourne",
        "city_name_vi": "Melbourne",
        "country": "Australia",
        "country_vi": "Úc",
        "country_code": "AU",
        "flag": "🇦🇺",
        "region_slug": "pacific",
        "venue": "Rod Laver Arena",
        "capacity": 14800,
        "atmosphere_tier": "A",
        "description": "Thủ đô thể thao của nước Úc với những sự kiện đẳng cấp quốc tế.",
    },
    {
        "id": "mumbai",
        "city_name": "Mumbai",
        "city_name_vi": "Mumbai",
        "country": "India",
        "country_vi": "Ấn Độ",
        "country_code": "IN",
        "flag": "🇮🇳",
        "region_slug": "pacific",
        "venue": "Jio World Convention Centre",
        "capacity": 16000,
        "atmosphere_tier": "S",
        "description": "Thị trường tỷ dân với sức bật thể thao điện tử mạnh mẽ.",
    },
    {
        "id": "new_delhi",
        "city_name": "New Delhi",
        "city_name_vi": "New Delhi",
        "country": "India",
        "country_vi": "Ấn Độ",
        "country_code": "IN",
        "flag": "🇮🇳",
        "region_slug": "pacific",
        "venue": "Indira Gandhi Indoor Stadium",
        "capacity": 25000,
        "atmosphere_tier": "A",
        "description": "Đấu trường trong nhà lớn nhất Ấn Độ với sức chứa khổng lồ.",
    },
    {
        "id": "yokohama",
        "city_name": "Yokohama",
        "city_name_vi": "Yokohama",
        "country": "Japan",
        "country_vi": "Nhật Bản",
        "country_code": "JP",
        "flag": "🇯🇵",
        "region_slug": "pacific",
        "venue": "K-Arena Yokohama",
        "capacity": 20000,
        "atmosphere_tier": "S",
        "description": "Nhà thi đấu âm thanh đỉnh cao mới nhất của xứ sở hoa anh đào.",
    },
    {
        "id": "busan",
        "city_name": "Busan",
        "city_name_vi": "Busan",
        "country": "South Korea",
        "country_vi": "Hàn Quốc",
        "country_code": "KR",
        "flag": "🇰🇷",
        "region_slug": "pacific",
        "venue": "BEXCO Convention Center",
        "capacity": 14000,
        "atmosphere_tier": "S",
        "description": "Thành phố biển - biểu tượng của những trận chung kết esport huyền thoại.",
    },
    {
        "id": "incheon",
        "city_name": "Incheon",
        "city_name_vi": "Incheon",
        "country": "South Korea",
        "country_vi": "Hàn Quốc",
        "country_code": "KR",
        "flag": "🇰🇷",
        "region_slug": "pacific",
        "venue": "Inspire Arena",
        "capacity": 15000,
        "atmosphere_tier": "S+",
        "description": "Tổ hợp biểu diễn & esport hiện đại bậc nhất Hàn Quốc từng đăng cai VCT Champions.",
    },
    {
        "id": "osaka",
        "city_name": "Osaka",
        "city_name_vi": "Osaka",
        "country": "Japan",
        "country_vi": "Nhật Bản",
        "country_code": "JP",
        "flag": "🇯🇵",
        "region_slug": "pacific",
        "venue": "Osaka-jo Hall",
        "capacity": 16000,
        "atmosphere_tier": "S+",
        "description": "Thành phố ẩm thực & cuồng nhiệt vùng Kansai với nhà thi đấu nằm cạnh lâu đài Osaka.",
    },
    {
        "id": "da_nang",
        "city_name": "Da Nang",
        "city_name_vi": "Đà Nẵng",
        "country": "Vietnam",
        "country_vi": "Việt Nam",
        "country_code": "VN",
        "flag": "🇻🇳",
        "region_slug": "pacific",
        "venue": "Cung Thể thao Tiên Sơn",
        "capacity": 7200,
        "atmosphere_tier": "S",
        "description": "Thành phố biển đáng sống bậc nhất Việt Nam với khán đài trẻ trung bùng nổ.",
    },
    {
        "id": "auckland",
        "city_name": "Auckland",
        "city_name_vi": "Auckland",
        "country": "New Zealand",
        "country_vi": "New Zealand",
        "country_code": "NZ",
        "flag": "🇳🇿",
        "region_slug": "pacific",
        "venue": "Spark Arena",
        "capacity": 12000,
        "atmosphere_tier": "A",
        "description": "Điểm hẹn FPS độc đáo của châu Đại Dương bên vịnh biển Waitematā.",
    },

    # ─────────────────────────────────────────────────────────────────────────
    # 🌍 EMEA / CHÂU ÂU, TRUNG ĐÔNG & BẮC PHI (20 Thành Phố)
    # ─────────────────────────────────────────────────────────────────────────
    {
        "id": "berlin",
        "city_name": "Berlin",
        "city_name_vi": "Berlin",
        "country": "Germany",
        "country_vi": "Đức",
        "country_code": "DE",
        "flag": "🇩🇪",
        "region_slug": "emea",
        "venue": "Uber Arena",
        "capacity": 17000,
        "atmosphere_tier": "S+",
        "description": "Trụ sở chính của VCT EMEA, trung tâm esport hoa lệ của Châu Âu.",
    },
    {
        "id": "madrid",
        "city_name": "Madrid",
        "city_name_vi": "Madrid",
        "country": "Spain",
        "country_vi": "Tây Ban Nha",
        "country_code": "ES",
        "flag": "🇪🇸",
        "region_slug": "emea",
        "venue": "Madrid Arena",
        "capacity": 12000,
        "atmosphere_tier": "S+",
        "description": "Khán đài rực lửa với những điệu hò reo vang dội của xứ sở bò tót.",
    },
    {
        "id": "paris",
        "city_name": "Paris",
        "city_name_vi": "Paris",
        "country": "France",
        "country_vi": "Pháp",
        "country_code": "FR",
        "flag": "🇫🇷",
        "region_slug": "emea",
        "venue": "Accor Arena",
        "capacity": 20300,
        "atmosphere_tier": "S+",
        "description": "Kinh đô ánh sáng với phong cách cổ vũ chuyên nghiệp, rực rỡ.",
    },
    {
        "id": "london",
        "city_name": "London",
        "city_name_vi": "London",
        "country": "United Kingdom",
        "country_vi": "Vương Quốc Anh",
        "country_code": "GB",
        "flag": "🇬🇧",
        "region_slug": "emea",
        "venue": "Copper Box Arena",
        "capacity": 7500,
        "atmosphere_tier": "S",
        "description": "Cái nôi văn hóa thể thao với bầu không khí điện ảnh cuồng say.",
    },
    {
        "id": "copenhagen",
        "city_name": "Copenhagen",
        "city_name_vi": "Copenhagen",
        "country": "Denmark",
        "country_vi": "Đan Mạch",
        "country_code": "DK",
        "flag": "🇩🇰",
        "region_slug": "emea",
        "venue": "Royal Arena",
        "capacity": 16000,
        "atmosphere_tier": "S",
        "description": "Vương quốc FPS Bắc Âu với những huyền thoại bắn súng lừng danh.",
    },
    {
        "id": "reykjavik",
        "city_name": "Reykjavik",
        "city_name_vi": "Reykjavik",
        "country": "Iceland",
        "country_vi": "Iceland",
        "country_code": "IS",
        "flag": "🇮🇸",
        "region_slug": "emea",
        "venue": "Laugardalshöll Arena",
        "capacity": 5500,
        "atmosphere_tier": "A",
        "description": "Vùng đất băng đảo huyền bí, nơi khởi nguồn giải đấu quốc tế VCT đầu tiên.",
    },
    {
        "id": "istanbul",
        "city_name": "Istanbul",
        "city_name_vi": "Istanbul",
        "country": "Turkey",
        "country_vi": "Thổ Nhĩ Kỳ",
        "country_code": "TR",
        "flag": "🇹🇷",
        "region_slug": "emea",
        "venue": "Sinan Erdem Dome",
        "capacity": 16000,
        "atmosphere_tier": "S+",
        "description": "Nơi giao thoa Á - Âu với dàn cổ động viên máu lửa và ồn ào bậc nhất.",
    },
    {
        "id": "katowice",
        "city_name": "Katowice",
        "city_name_vi": "Katowice",
        "country": "Poland",
        "country_vi": "Ba Lan",
        "country_code": "PL",
        "flag": "🇵🇱",
        "region_slug": "emea",
        "venue": "Spodek Arena",
        "capacity": 11500,
        "atmosphere_tier": "S+",
        "description": "Thánh đường vĩ đại của thể thao điện tử thế giới với kiến trúc đĩa bay Spodek.",
    },
    {
        "id": "warsaw",
        "city_name": "Warsaw",
        "city_name_vi": "Warsaw",
        "country": "Poland",
        "country_vi": "Ba Lan",
        "country_code": "PL",
        "flag": "🇵🇱",
        "region_slug": "emea",
        "venue": "Torwar Hall",
        "capacity": 8000,
        "atmosphere_tier": "A",
        "description": "Thủ đô Ba Lan với cộng đồng FPS nhiệt huyết và giàu truyền thống.",
    },
    {
        "id": "cologne",
        "city_name": "Cologne",
        "city_name_vi": "Cologne",
        "country": "Germany",
        "country_vi": "Đức",
        "country_code": "DE",
        "flag": "🇩🇪",
        "region_slug": "emea",
        "venue": "Lanxess Arena",
        "capacity": 20000,
        "atmosphere_tier": "S+",
        "description": "Nhà thờ thể thao điện tử thế giới (Cathedral of Esports).",
    },
    {
        "id": "stockholm",
        "city_name": "Stockholm",
        "city_name_vi": "Stockholm",
        "country": "Sweden",
        "country_vi": "Thụy Điển",
        "country_code": "SE",
        "flag": "🇸🇪",
        "region_slug": "emea",
        "venue": "Avicii Arena",
        "capacity": 16000,
        "atmosphere_tier": "S",
        "description": "Biểu tượng mái vòm hình cầu nổi tiếng của bán đảo Scandinavia.",
    },
    {
        "id": "amsterdam",
        "city_name": "Amsterdam",
        "city_name_vi": "Amsterdam",
        "country": "Netherlands",
        "country_vi": "Hà Lan",
        "country_code": "NL",
        "flag": "🇳🇱",
        "region_slug": "emea",
        "venue": "Ziggo Dome",
        "capacity": 17000,
        "atmosphere_tier": "A",
        "description": "Thành phố kênh đào với trung tâm sự kiện hiện đại bậc nhất Tây Âu.",
    },
    {
        "id": "lisbon",
        "city_name": "Lisbon",
        "city_name_vi": "Lisbon",
        "country": "Portugal",
        "country_vi": "Bồ Đào Nha",
        "country_code": "PT",
        "flag": "🇵🇹",
        "region_slug": "emea",
        "venue": "MEO Arena",
        "capacity": 20000,
        "atmosphere_tier": "A",
        "description": "Thành phố biển Nam Âu với đấu trường trong nhà sức chứa cực lớn.",
    },
    {
        "id": "vienna",
        "city_name": "Vienna",
        "city_name_vi": "Vienna",
        "country": "Austria",
        "country_vi": "Áo",
        "country_code": "AT",
        "flag": "🇦🇹",
        "region_slug": "emea",
        "venue": "Wiener Stadthalle",
        "capacity": 16000,
        "atmosphere_tier": "A",
        "description": "Trung tâm văn hóa nghệ thuật và thể thao uy tín giữa lòng Châu Âu.",
    },
    {
        "id": "dubai",
        "city_name": "Dubai",
        "city_name_vi": "Dubai",
        "country": "United Arab Emirates",
        "country_vi": "Các Tiểu vương quốc Ả Rập Thống nhất",
        "country_code": "AE",
        "flag": "🇦🇪",
        "region_slug": "emea",
        "venue": "Coca-Cola Arena",
        "capacity": 17000,
        "atmosphere_tier": "A",
        "description": "Siêu đô thị tương lai vùng Vịnh với cơ sở vật chất xa hoa, lộng lẫy.",
    },
    {
        "id": "riyadh",
        "city_name": "Riyadh",
        "city_name_vi": "Riyadh",
        "country": "Saudi Arabia",
        "country_vi": "Ả Rập Xê Út",
        "country_code": "SA",
        "flag": "🇸🇦",
        "region_slug": "emea",
        "venue": "Boulevard City Arena",
        "capacity": 12000,
        "atmosphere_tier": "S",
        "description": "Đấu trường thể thao điện tử hiện đại và quy mô bậc nhất toàn cầu, tâm điểm eSports thế giới.",
    },
    {
        "id": "cairo",
        "city_name": "Cairo",
        "city_name_vi": "Cairo",
        "country": "Egypt",
        "country_vi": "Ai Cập",
        "country_code": "EG",
        "flag": "🇪🇬",
        "region_slug": "emea",
        "venue": "Cairo Stadium Indoor Hall",
        "capacity": 17000,
        "atmosphere_tier": "S",
        "description": "Thánh địa Bắc Phi cuồng nhiệt với hàng chục nghìn khán giả vùng MENA.",
    },
    {
        "id": "milan",
        "city_name": "Milan",
        "city_name_vi": "Milan",
        "country": "Italy",
        "country_vi": "Ý",
        "country_code": "IT",
        "flag": "🇮🇹",
        "region_slug": "emea",
        "venue": "Unipol Forum",
        "capacity": 12700,
        "atmosphere_tier": "S",
        "description": "Kinh đô thời trang nước Ý với bầu không khí bóng rổ & esport cực cháy.",
    },
    {
        "id": "antwerp",
        "city_name": "Antwerp",
        "city_name_vi": "Antwerp",
        "country": "Belgium",
        "country_vi": "Bỉ",
        "country_code": "BE",
        "flag": "🇧🇪",
        "region_slug": "emea",
        "venue": "Sportpaleis",
        "capacity": 23000,
        "atmosphere_tier": "S+",
        "description": "Chảo lửa FPS lịch sử của Bỉ từng ghi dấu những kỳ Major huyền thoại.",
    },
    {
        "id": "doha",
        "city_name": "Doha",
        "city_name_vi": "Doha",
        "country": "Qatar",
        "country_vi": "Qatar",
        "country_code": "QA",
        "flag": "🇶🇦",
        "region_slug": "emea",
        "venue": "Lusail Sports Arena",
        "capacity": 15300,
        "atmosphere_tier": "A",
        "description": "Tổ hợp thể thao siêu hiện đại vùng Vịnh sẵn sàng cho các giải đấu quốc tế.",
    },

    # ─────────────────────────────────────────────────────────────────────────
    # 🌎 AMERICAS / BẮC & NAM MỸ (20 Thành Phố)
    # ─────────────────────────────────────────────────────────────────────────
    {
        "id": "los_angeles",
        "city_name": "Los Angeles",
        "city_name_vi": "Los Angeles",
        "country": "United States",
        "country_vi": "Hoa Kỳ",
        "country_code": "US",
        "flag": "🇺🇸",
        "region_slug": "americas",
        "venue": "Kia Forum",
        "capacity": 17500,
        "atmosphere_tier": "S+",
        "description": "Thánh địa giải trí toàn cầu, đại bản doanh của Riot Games và VCT Americas.",
    },
    {
        "id": "new_york",
        "city_name": "New York City",
        "city_name_vi": "New York",
        "country": "United States",
        "country_vi": "Hoa Kỳ",
        "country_code": "US",
        "flag": "🇺🇸",
        "region_slug": "americas",
        "venue": "Barclays Center",
        "capacity": 19000,
        "atmosphere_tier": "S+",
        "description": "Thành phố không ngủ với năng lượng bùng nổ của bờ Đông nước Mỹ.",
    },
    {
        "id": "sao_paulo",
        "city_name": "São Paulo",
        "city_name_vi": "São Paulo",
        "country": "Brazil",
        "country_vi": "Brazil",
        "country_code": "BR",
        "flag": "🇧🇷",
        "region_slug": "americas",
        "venue": "Ginásio do Ibirapuera",
        "capacity": 11000,
        "atmosphere_tier": "S+",
        "description": "Khán đài cuồng nộ và ồn ào bậc nhất thế giới với văn hóa thể thao Samba.",
    },
    {
        "id": "rio_de_janeiro",
        "city_name": "Rio de Janeiro",
        "city_name_vi": "Rio de Janeiro",
        "country": "Brazil",
        "country_vi": "Brazil",
        "country_code": "BR",
        "flag": "🇧🇷",
        "region_slug": "americas",
        "venue": "Jeunesse Arena",
        "capacity": 18000,
        "atmosphere_tier": "S+",
        "description": "Thành phố lễ hội với những trận đấu rực cháy đam mê thể thao điện tử.",
    },
    {
        "id": "toronto",
        "city_name": "Toronto",
        "city_name_vi": "Toronto",
        "country": "Canada",
        "country_vi": "Canada",
        "country_code": "CA",
        "flag": "🇨🇦",
        "region_slug": "americas",
        "venue": "Scotiabank Arena",
        "capacity": 19800,
        "atmosphere_tier": "S",
        "description": "Đô thị lớn nhất Canada với cộng đồng thể thao điện tử nồng nhiệt.",
    },
    {
        "id": "montreal",
        "city_name": "Montreal",
        "city_name_vi": "Montreal",
        "country": "Canada",
        "country_vi": "Canada",
        "country_code": "CA",
        "flag": "🇨🇦",
        "region_slug": "americas",
        "venue": "Bell Centre",
        "capacity": 21300,
        "atmosphere_tier": "A",
        "description": "Trung tâm văn hóa Pháp ngữ Bắc Mỹ với nhà thi đấu sức chứa kỷ lục.",
    },
    {
        "id": "mexico_city",
        "city_name": "Mexico City",
        "city_name_vi": "Mexico City",
        "country": "Mexico",
        "country_vi": "Mexico",
        "country_code": "MX",
        "flag": "🇲🇽",
        "region_slug": "americas",
        "venue": "Arena CDMX",
        "capacity": 22300,
        "atmosphere_tier": "S",
        "description": "Trái tim Mỹ Latinh với khán đài nghìn chỗ ngồi cực kỳ sống động.",
    },
    {
        "id": "buenos_aires",
        "city_name": "Buenos Aires",
        "city_name_vi": "Buenos Aires",
        "country": "Argentina",
        "country_vi": "Argentina",
        "country_code": "AR",
        "flag": "🇦🇷",
        "region_slug": "americas",
        "venue": "Movistar Arena Buenos Aires",
        "capacity": 15000,
        "atmosphere_tier": "S+",
        "description": "Khán đài Tango cuồng nhiệt, sẵn sàng hát vang suốt cả trận đấu.",
    },
    {
        "id": "santiago",
        "city_name": "Santiago",
        "city_name_vi": "Santiago",
        "country": "Chile",
        "country_vi": "Chile",
        "country_code": "CL",
        "flag": "🇨🇱",
        "region_slug": "americas",
        "venue": "Movistar Arena Chile",
        "capacity": 16500,
        "atmosphere_tier": "S",
        "description": "Vùng đất Nam Mỹ kiên cường với lượng fan Valorant trung thành đông đảo.",
    },
    {
        "id": "seattle",
        "city_name": "Seattle",
        "city_name_vi": "Seattle",
        "country": "United States",
        "country_vi": "Hoa Kỳ",
        "country_code": "US",
        "flag": "🇺🇸",
        "region_slug": "americas",
        "venue": "Climate Pledge Arena",
        "capacity": 17100,
        "atmosphere_tier": "A",
        "description": "Trung tâm công nghệ Tây Bắc nước Mỹ, nhà thi đấu xanh đẳng cấp thế giới.",
    },
    {
        "id": "austin",
        "city_name": "Austin",
        "city_name_vi": "Austin",
        "country": "United States",
        "country_vi": "Hoa Kỳ",
        "country_code": "US",
        "flag": "🇺🇸",
        "region_slug": "americas",
        "venue": "Moody Center",
        "capacity": 15000,
        "atmosphere_tier": "A",
        "description": "Thủ phủ công nghệ mới của Texas với không khí âm nhạc và game sống động.",
    },
    {
        "id": "las_vegas",
        "city_name": "Las Vegas",
        "city_name_vi": "Las Vegas",
        "country": "United States",
        "country_vi": "Hoa Kỳ",
        "country_code": "US",
        "flag": "🇺🇸",
        "region_slug": "americas",
        "venue": "Michelob ULTRA Arena",
        "capacity": 12000,
        "atmosphere_tier": "S",
        "description": "Thành phố ánh sáng giải trí toàn cầu, nơi tổ chức các trận chung kết nghẹt thở.",
    },
    {
        "id": "chicago",
        "city_name": "Chicago",
        "city_name_vi": "Chicago",
        "country": "United States",
        "country_vi": "Hoa Kỳ",
        "country_code": "US",
        "flag": "🇺🇸",
        "region_slug": "americas",
        "venue": "United Center",
        "capacity": 20900,
        "atmosphere_tier": "S",
        "description": "Thành phố của gió với đấu trường huyền thoại giàu truyền thống thể thao.",
    },
    {
        "id": "atlanta",
        "city_name": "Atlanta",
        "city_name_vi": "Atlanta",
        "country": "United States",
        "country_vi": "Hoa Kỳ",
        "country_code": "US",
        "flag": "🇺🇸",
        "region_slug": "americas",
        "venue": "State Farm Arena",
        "capacity": 16600,
        "atmosphere_tier": "A",
        "description": "Đại bản doanh thể thao điện tử miền Nam nước Mỹ với hạ tầng hiện đại.",
    },
    {
        "id": "vancouver",
        "city_name": "Vancouver",
        "city_name_vi": "Vancouver",
        "country": "Canada",
        "country_vi": "Canada",
        "country_code": "CA",
        "flag": "🇨🇦",
        "region_slug": "americas",
        "venue": "Rogers Arena",
        "capacity": 18900,
        "atmosphere_tier": "A",
        "description": "Thành phố duyên hải xinh đẹp bờ Tây Canada với cộng đồng game thủ quốc tế.",
    },
    {
        "id": "dallas",
        "city_name": "Dallas",
        "city_name_vi": "Dallas",
        "country": "United States",
        "country_vi": "Hoa Kỳ",
        "country_code": "US",
        "flag": "🇺🇸",
        "region_slug": "americas",
        "venue": "American Airlines Center",
        "capacity": 20000,
        "atmosphere_tier": "S+",
        "description": "Thánh địa FPS miền Nam nước Mỹ với những kỳ LAN bùng nổ khán đài.",
    },
    {
        "id": "miami",
        "city_name": "Miami",
        "city_name_vi": "Miami",
        "country": "United States",
        "country_vi": "Hoa Kỳ",
        "country_code": "US",
        "flag": "🇺🇸",
        "region_slug": "americas",
        "venue": "Kaseya Center",
        "capacity": 19600,
        "atmosphere_tier": "S",
        "description": "Thành phố biển sôi động giao thoa giữa văn hóa Bắc Mỹ & Mỹ Latinh.",
    },
    {
        "id": "boston",
        "city_name": "Boston",
        "city_name_vi": "Boston",
        "country": "United States",
        "country_vi": "Hoa Kỳ",
        "country_code": "US",
        "flag": "🇺🇸",
        "region_slug": "americas",
        "venue": "TD Garden",
        "capacity": 19580,
        "atmosphere_tier": "S+",
        "description": "Biểu tượng thể thao vùng Đông Bắc Hoa Kỳ với truyền thống vô địch lừng lẫy.",
    },
    {
        "id": "bogota",
        "city_name": "Bogotá",
        "city_name_vi": "Bogotá",
        "country": "Colombia",
        "country_vi": "Colombia",
        "country_code": "CO",
        "flag": "🇨🇴",
        "region_slug": "americas",
        "venue": "Movistar Arena Bogotá",
        "capacity": 14000,
        "atmosphere_tier": "S",
        "description": "Thủ phủ esport đang lên mạnh mẽ của vùng Andes Nam Mỹ.",
    },
    {
        "id": "lima",
        "city_name": "Lima",
        "city_name_vi": "Lima",
        "country": "Peru",
        "country_vi": "Peru",
        "country_code": "PE",
        "flag": "🇵🇪",
        "region_slug": "americas",
        "venue": "Polideportivo Villa El Salvador",
        "capacity": 6500,
        "atmosphere_tier": "S",
        "description": "Cộng đồng game thủ nhiệt thành và cuồng nhiệt hàng đầu khu vực Mỹ Latinh.",
    },

    # ─────────────────────────────────────────────────────────────────────────
    # 🇨🇳 CHINA / TRUNG QUỐC (20 Thành Phố)
    # ─────────────────────────────────────────────────────────────────────────
    {
        "id": "shanghai",
        "city_name": "Shanghai",
        "city_name_vi": "Thượng Hải",
        "country": "China",
        "country_vi": "Trung Quốc",
        "country_code": "CN",
        "flag": "🇨🇳",
        "region_slug": "china",
        "venue": "Mercedes-Benz Arena",
        "capacity": 18000,
        "atmosphere_tier": "S+",
        "description": "Trung tâm kinh tế và esport phồn hoa bậc nhất Châu Á, đại bản doanh VCT CN.",
    },
    {
        "id": "beijing",
        "city_name": "Beijing",
        "city_name_vi": "Bắc Kinh",
        "country": "China",
        "country_vi": "Trung Quốc",
        "country_code": "CN",
        "flag": "🇨🇳",
        "region_slug": "china",
        "venue": "Cadillac Arena",
        "capacity": 18000,
        "atmosphere_tier": "S+",
        "description": "Thủ đô hoa lệ với đấu trường thể thao đẳng cấp từng tổ chức Olympic.",
    },
    {
        "id": "chengdu",
        "city_name": "Chengdu",
        "city_name_vi": "Thành Đô",
        "country": "China",
        "country_vi": "Trung Quốc",
        "country_code": "CN",
        "flag": "🇨🇳",
        "region_slug": "china",
        "venue": "Chengdu Financial City Performing Arts Center",
        "capacity": 12000,
        "atmosphere_tier": "S+",
        "description": "Thành phố ẩm thực và văn hóa với khán đài cổ vũ cuồng nhiệt rực lửa.",
    },
    {
        "id": "guangzhou",
        "city_name": "Guangzhou",
        "city_name_vi": "Quảng Châu",
        "country": "China",
        "country_vi": "Trung Quốc",
        "country_code": "CN",
        "flag": "🇨🇳",
        "region_slug": "china",
        "venue": "Guangzhou International Sports Arena",
        "capacity": 18000,
        "atmosphere_tier": "S",
        "description": "Thành phố phương Nam năng động với khán đài tiêu chuẩn NBA quốc tế.",
    },
    {
        "id": "shenzhen",
        "city_name": "Shenzhen",
        "city_name_vi": "Thâm Quyến",
        "country": "China",
        "country_vi": "Trung Quốc",
        "country_code": "CN",
        "flag": "🇨🇳",
        "region_slug": "china",
        "venue": "Shenzhen Bay Sports Center",
        "capacity": 13000,
        "atmosphere_tier": "S",
        "description": "Thung lũng công nghệ cao với nhà thi đấu Mái vòm Kén Tằm (Spring Cocoon).",
    },
    {
        "id": "wuhan",
        "city_name": "Wuhan",
        "city_name_vi": "Vũ Hán",
        "country": "China",
        "country_vi": "Trung Quốc",
        "country_code": "CN",
        "flag": "🇨🇳",
        "region_slug": "china",
        "venue": "Wuhan Sports Center Gymnasium",
        "capacity": 13000,
        "atmosphere_tier": "A",
        "description": "Thành phố đại học trẻ trung với cộng đồng sinh viên mê game cuồng nhiệt.",
    },
    {
        "id": "nanjing",
        "city_name": "Nanjing",
        "city_name_vi": "Nam Kinh",
        "country": "China",
        "country_vi": "Trung Quốc",
        "country_code": "CN",
        "flag": "🇨🇳",
        "region_slug": "china",
        "venue": "Nanjing Olympic Sports Center Gymnasium",
        "capacity": 13000,
        "atmosphere_tier": "A",
        "description": "Cố đô lịch sử với các kỳ đại hội thể thao hoành tráng.",
    },
    {
        "id": "xian",
        "city_name": "Xi'an",
        "city_name_vi": "Tây An",
        "country": "China",
        "country_vi": "Trung Quốc",
        "country_code": "CN",
        "flag": "🇨🇳",
        "region_slug": "china",
        "venue": "Xi'an Olympic Sports Center",
        "capacity": 18000,
        "atmosphere_tier": "A",
        "description": "Khởi điểm Con đường Tơ lụa cổ kính với tổ hợp thể thao tầm vóc thế giới.",
    },
    {
        "id": "hong_kong",
        "city_name": "Hong Kong",
        "city_name_vi": "Hồng Kông",
        "country": "Hong Kong",
        "country_vi": "Hồng Kông",
        "country_code": "HK",
        "flag": "🇭🇰",
        "region_slug": "china",
        "venue": "AsiaWorld-Expo",
        "capacity": 14000,
        "atmosphere_tier": "A",
        "description": "Cửa ngõ tài chính quốc tế kết nối cộng đồng game thủ Đông - Tây.",
    },
    {
        "id": "hangzhou",
        "city_name": "Hangzhou",
        "city_name_vi": "Hàng Châu",
        "country": "China",
        "country_vi": "Trung Quốc",
        "country_code": "CN",
        "flag": "🇨🇳",
        "region_slug": "china",
        "venue": "Hangzhou Esports Centre",
        "capacity": 5000,
        "atmosphere_tier": "S",
        "description": "Đấu trường chuyên biệt cho thể thao điện tử chuẩn Asiad công nghệ vũ trụ.",
    },
    {
        "id": "chongqing",
        "city_name": "Chongqing",
        "city_name_vi": "Trùng Khánh",
        "country": "China",
        "country_vi": "Trung Quốc",
        "country_code": "CN",
        "flag": "🇨🇳",
        "region_slug": "china",
        "venue": "Huaxi LIVE·Yudong Arena",
        "capacity": 16000,
        "atmosphere_tier": "S+",
        "description": "Siêu đô thị cyberpunk ven sông Trường Giang với khán đài rực lửa.",
    },
    {
        "id": "suzhou",
        "city_name": "Suzhou",
        "city_name_vi": "Tô Châu",
        "country": "China",
        "country_vi": "Trung Quốc",
        "country_code": "CN",
        "flag": "🇨🇳",
        "region_slug": "china",
        "venue": "Suzhou Olympic Sports Centre Arena",
        "capacity": 13000,
        "atmosphere_tier": "S",
        "description": "Cái nôi esport vùng Giang Nam với tổ hợp Olympic hiện đại.",
    },
    {
        "id": "qingdao",
        "city_name": "Qingdao",
        "city_name_vi": "Thanh Đảo",
        "country": "China",
        "country_vi": "Trung Quốc",
        "country_code": "CN",
        "flag": "🇨🇳",
        "region_slug": "china",
        "venue": "Qingdao Conson Gymnasium",
        "capacity": 12500,
        "atmosphere_tier": "A",
        "description": "Thành phố cảng biển phương Bắc với lượng fan esports trẻ trung đông đảo.",
    },
    {
        "id": "macau",
        "city_name": "Macau",
        "city_name_vi": "Ma Cao",
        "country": "Macau",
        "country_vi": "Ma Cao",
        "country_code": "MO",
        "flag": "🇲🇴",
        "region_slug": "china",
        "venue": "Galaxy Arena",
        "capacity": 16000,
        "atmosphere_tier": "S",
        "description": "Đấu trường trong nhà xa hoa bậc nhất châu Á với hệ thống sân khấu đỉnh cao.",
    },
    {
        "id": "tianjin",
        "city_name": "Tianjin",
        "city_name_vi": "Thiên Tân",
        "country": "China",
        "country_vi": "Trung Quốc",
        "country_code": "CN",
        "flag": "🇨🇳",
        "region_slug": "china",
        "venue": "Tianjin Arena",
        "capacity": 10000,
        "atmosphere_tier": "A",
        "description": "Thành phố cảng cận kề Bắc Kinh với truyền thống thể thao lâu đời.",
    },
    {
        "id": "changsha",
        "city_name": "Changsha",
        "city_name_vi": "Trường Sa",
        "country": "China",
        "country_vi": "Trung Quốc",
        "country_code": "CN",
        "flag": "🇨🇳",
        "region_slug": "china",
        "venue": "Hunan International Convention Center",
        "capacity": 11000,
        "atmosphere_tier": "S",
        "description": "Thành phố giải trí đêm sôi động bậc nhất miền Trung Trung Quốc.",
    },
    {
        "id": "zhengzhou",
        "city_name": "Zhengzhou",
        "city_name_vi": "Trịnh Châu",
        "country": "China",
        "country_vi": "Trung Quốc",
        "country_code": "CN",
        "flag": "🇨🇳",
        "region_slug": "china",
        "venue": "Zhengzhou Olympic Sports Center",
        "capacity": 16000,
        "atmosphere_tier": "A",
        "description": "Tâm điểm giao thông vùng đồng bằng Trung Nguyên với khán đài quy mô lớn.",
    },
    {
        "id": "harbin",
        "city_name": "Harbin",
        "city_name_vi": "Cáp Nhĩ Tân",
        "country": "China",
        "country_vi": "Trung Quốc",
        "country_code": "CN",
        "flag": "🇨🇳",
        "region_slug": "china",
        "venue": "Harbin International Convention Center",
        "capacity": 12000,
        "atmosphere_tier": "A",
        "description": "Thành phố băng tuyết phương Bắc với dấu ấn kiến trúc giao thoa độc đáo.",
    },
    {
        "id": "dalian",
        "city_name": "Dalian",
        "city_name_vi": "Đại Liên",
        "country": "China",
        "country_vi": "Trung Quốc",
        "country_code": "CN",
        "flag": "🇨🇳",
        "region_slug": "china",
        "venue": "Dalian Sports Center Gymnasium",
        "capacity": 18000,
        "atmosphere_tier": "S",
        "description": "Đấu trường ven biển Liêu Ninh từng tổ chức nhiều sự kiện thể thao tầm cỡ.",
    },
    {
        "id": "xiamen",
        "city_name": "Xiamen",
        "city_name_vi": "Hạ Môn",
        "country": "China",
        "country_vi": "Trung Quốc",
        "country_code": "CN",
        "flag": "🇨🇳",
        "region_slug": "china",
        "venue": "Xiamen Phoenix Sports Arena",
        "capacity": 18000,
        "atmosphere_tier": "S",
        "description": "Nhà thi đấu mới hiện đại bậc nhất bờ biển Phúc Kiến cạnh đảo Hạ Môn.",
    },
]

# Legacy / iconic VCT cities & futuristic esports hubs for rich poster theme badges
_HERITAGE_CITY_IDS = {
    "reykjavik", "berlin", "istanbul", "los_angeles", "tokyo", "seoul",
    "incheon", "shanghai", "madrid", "bangkok", "toronto", "paris", "santiago", "london",
}
_TECH_CITY_IDS = {"hangzhou", "shenzhen", "dubai", "riyadh", "doha", "singapore", "macau", "chongqing"}


def _enrich_city(city: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(city)
    cid = out.get("id", "")
    cap = int(out.get("capacity") or 0)
    tier = out.get("atmosphere_tier", "A")
    if cid in _HERITAGE_CITY_IDS:
        out["theme_tag"] = "🏛️ Di sản VCT"
    elif cid in _TECH_CITY_IDS:
        out["theme_tag"] = "⚡ Công nghệ tương lai"
    elif cap >= 20000:
        out["theme_tag"] = "🏟️ Siêu sân vận động"
    elif tier == "S+":
        out["theme_tag"] = "🔥 Chảo lửa cuồng nhiệt"
    else:
        out["theme_tag"] = "✨ Đấu trường quốc tế"
    return out


HOST_CITIES = [_enrich_city(c) for c in HOST_CITIES]

# Lookup map by city ID
_CITIES_BY_ID: Dict[str, Dict[str, Any]] = {c["id"]: c for c in HOST_CITIES}


def get_all_host_cities() -> List[Dict[str, Any]]:
    """Return all 80 host cities (20 per region)."""
    return list(HOST_CITIES)


def get_city_by_id(city_id: str) -> Optional[Dict[str, Any]]:
    """Get city by unique identifier (e.g. 'tokyo', 'madrid', 'los_angeles')."""
    return _CITIES_BY_ID.get(city_id)


def get_cities_by_region(region_slug: str) -> List[Dict[str, Any]]:
    """Get all cities belonging to a region (pacific, emea, americas, china)."""
    return [c for c in HOST_CITIES if c["region_slug"] == region_slug]


def is_city_on_cooldown(
    city_id: str,
    tourney_key: str,
    year: int,
    history_hosts: Optional[Dict[str, Dict[str, Dict[str, Any]]]] = None,
    cooldown_years: int = 5,
) -> tuple[bool, Optional[int]]:
    """Kiểm tra xem thành phố có đang hồi chiêu 5 năm cho chính giải đấu đó hay không."""
    if not city_id or not history_hosts:
        return False, None
    last_hit: Optional[int] = None
    for past_year_str, past_season in history_hosts.items():
        try:
            py = int(past_year_str)
            if year - cooldown_years <= py < year and isinstance(past_season, dict):
                ph = past_season.get(tourney_key)
                if isinstance(ph, dict) and ph.get("id") == city_id:
                    if last_hit is None or py > last_hit:
                        last_hit = py
        except Exception:
            continue
    return (last_hit is not None), last_hit


def pick_bidding_candidates(
    year: int,
    tourney_key: str,
    region_slug: str,
    history_hosts: Optional[Dict[str, Dict[str, Dict[str, Any]]]] = None,
    count: int = 3,
    exclude_ids: Optional[set[str]] = None,
    seed: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Chọn ra 3 thành phố ứng viên đấu thầu cho 1 giải đấu tại 1 khu vực (ưu tiên khác quốc gia & không dính cooldown)."""
    if seed is None:
        import secrets
        rng = random.Random(secrets.randbelow(1_000_000_000))
    else:
        rng = random.Random(seed)

    excl = set(exclude_ids or ())
    pool = [c for c in get_cities_by_region(region_slug) if c["id"] not in excl]
    if not pool:
        pool = get_cities_by_region(region_slug)

    fresh_pool = [c for c in pool if not is_city_on_cooldown(c["id"], tourney_key, year, history_hosts)[0]]
    source = fresh_pool if len(fresh_pool) >= count else pool
    rng.shuffle(source)

    picked: List[Dict[str, Any]] = []
    seen_countries: set[str] = set()
    # First pass: maximize country diversity
    for c in source:
        if len(picked) >= count:
            break
        cc = c.get("country_code")
        if cc not in seen_countries:
            picked.append(c)
            seen_countries.add(cc)
    # Second pass: fill remaining slots if region has fewer countries (e.g., China)
    if len(picked) < count:
        picked_ids = {x["id"] for x in picked}
        for c in source:
            if len(picked) >= count:
                break
            if c["id"] not in picked_ids:
                picked.append(c)
                picked_ids.add(c["id"])
    return picked


def pick_season_hosts(
    year: int,
    seed: Optional[int] = None,
    history_hosts: Optional[Dict[str, Dict[str, Dict[str, Any]]]] = None
) -> Dict[str, Dict[str, Any]]:
    """Lottery engine for 4 international tournaments of a competitive year.
    
    Tournaments:
    - master: VCT Masters (12 teams from Kickoff)
    - gauntlet: VCT Gauntlet (16 teams from Stage 1)
    - ewc: Esports World Cup
    - champion: VALORANT Champions
    
    Business Rules:
    1. Perfect regional distribution: Each of the 4 major regions (pacific, emea, americas, china)
       hosts exactly ONE international tournament in the year!
    2. No duplicate cities: 4 different cities per year.
    3. True Randomization: If `seed is None`, uses `secrets.randbelow(1_000_000_000)` so that every newly created
       campaign save receives a genuinely unique draw.
       If `seed is not None`, uses deterministic seed for reproducible unit testing.
    4. 5-Year Per-Tournament Cooldown Rule (Quy tắc hồi chiêu 5 năm theo từng giải):
       - If a city hosted tournament T in year Y, it CANNOT host tournament T again in years [Y+1, Y+5].
       - However, it CAN still host any of the other 3 tournaments in those 5 years!
       - After 5 years (from year Y+6), the city is eligible to host tournament T again.
    """
    if seed is None:
        import secrets
        effective_seed = secrets.randbelow(1_000_000_000)
    else:
        effective_seed = seed * 10007 + year

    rng = random.Random(effective_seed)

    regions = ["pacific", "emea", "americas", "china"]
    tournaments = ["master", "gauntlet", "ewc", "champion"]

    # Shuffle assignment of which region hosts which tournament
    rng.shuffle(regions)
    assigned_hosts: Dict[str, Dict[str, Any]] = {}

    for tourney_key, region_slug in zip(tournaments, regions):
        # Determine which cities in this region hosted *this exact tournament* in the last 5 years
        excluded_city_ids = set()
        if history_hosts:
            for past_year_str, past_season in history_hosts.items():
                try:
                    past_year = int(past_year_str)
                    if year - 5 <= past_year < year:
                        past_tourney_host = past_season.get(tourney_key)
                        if past_tourney_host and isinstance(past_tourney_host, dict) and past_tourney_host.get("id"):
                            excluded_city_ids.add(past_tourney_host["id"])
                except Exception:
                    pass

        regional_pool = get_cities_by_region(region_slug)
        # Filter out cities that hosted this tournament in the last 5 years
        available_pool = [c for c in regional_pool if c["id"] not in excluded_city_ids]
        if not available_pool:
            available_pool = regional_pool

        chosen_city = rng.choice(available_pool)
        assigned_hosts[tourney_key] = chosen_city

    # Strict invariant validation: exactly 4 tournaments, 4 distinct regions matching tournament draw
    if len(assigned_hosts) == 4:
        assigned_regions = {c.get("region_slug") for c in assigned_hosts.values()}
        if assigned_regions != {"pacific", "emea", "americas", "china"}:
            raise ValueError(f"Invalid regional distribution in pick_season_hosts: {assigned_regions}")

    return assigned_hosts
