"""
services/storyline_engine.py
─────────────────────────────────────────────────────────────────────────────
Hệ thống Kịch bản Mùa giải & Điều Hành Tài Chính Đột Phá (Director Room v2.0) cho Sim_Val.

Cung cấp:
1. Kho 20 Kịch bản Archetype kinh điển của Esports (Thi đấu, Tài chính Ông chủ, Media/Marketing, Quỹ lương, Học viện).
2. Tác động đa chiều (Multi-Effects): Rating gốc, Phong độ, Quỹ dự trữ ($K), Trần Quỹ lương ($K), Chỉ số Media, Hạng Ông chủ.
3. Ma trận lọc điều kiện thực tế (Context-Aware Eligibility) gắn trực tiếp với Gốc tài chính & Thành tích mùa trước.
4. Máy tự động bốc thăm dự thảo kịch bản mùa mới (Draft Generation).
5. Áp dụng chốt kịch bản vào Database & CampaignClubState (kèm cơ chế hoàn tác an toàn khi chỉnh sửa lại cùng mùa).
"""

from __future__ import annotations
import copy
import json
import random
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional

from models import db, Campaign, CampaignClubState, CampaignSeason, CampaignStagePlacement, CampaignStoryline, Club
from engine.finance import classify_club_financial_health, get_owner_profile


# ─────────────────────────────────────────────────────────────────────────────
# 1. KHO 20 KỊCH BẢN ARCHETYPE ĐA TÁC ĐỘNG (SCENARIO CATALOG v2.0)
# ─────────────────────────────────────────────────────────────────────────────

SCENARIO_CATALOG: Dict[str, Dict[str, Any]] = {
    'SC_CHAMP_CURSE': {
        'key': 'SC_CHAMP_CURSE',
        'title': 'Lời Nguyền Nhà Vô Địch',
        'badge': '👑 Lời Nguyền Vô Địch',
        'badge_color': 'amber',
        'category': 'competition',
        'target_type': 'form',
        'default_impact': -20,
        'impact_range': (-25, -15),
        'effects': {
            'rating_delta': 0,
            'form_delta': -20,
            'reserve_delta': 180,
            'salary_cap_delta': 0,
            'media_delta': 4,
            'owner_tier_delta': 0,
        },
        'headlines': [
            "ÁC MỘNG BẢO VỆ NGÔI VƯƠNG: {club} bắt đầu mùa giải mới dưới áp lực nghẹt thở của Lời nguyền Vô địch!",
            "KIỆT SỨC TRÊN ĐỈNH CAO: {club} bị các đối thủ mổ băng chiến thuật, khởi đầu chật vật!",
            "CÁI BÓNG CỦA NHÀ VUA: Liệu {club} có phá vỡ dớp sa sút phong độ sau khi nâng cúp danh giá?",
        ],
        'descriptions': [
            "Sau khi chạm tay vào đỉnh cao vinh quang mùa trước, {club} bước vào năm mới với lịch trình quảng cáo dày đặc (giúp tăng nhẹ thương hiệu & hợp đồng tài trợ) nhưng đánh mất sự tập trung trên sân đấu.",
        ],
        'regional_bias': {'americas': 1.0, 'pacific': 1.2, 'emea': 1.0, 'china': 1.5},
    },
    'SC_SUPER_TEAM': {
        'key': 'SC_SUPER_TEAM',
        'title': 'Super Team Triệu Đô',
        'badge': '💰 Super Team Triệu Đô',
        'badge_color': 'purple',
        'category': 'finance',
        'target_type': 'rating',
        'default_impact': 6,
        'impact_range': (4, 9),
        'target_rating_cap': 97,
        'effects': {
            'rating_delta': 6,
            'form_delta': 0,
            'reserve_delta': -450,
            'salary_cap_delta': 260,
            'media_delta': 6,
            'owner_tier_delta': 0,
        },
        'headlines': [
            "BÃO CHUYỂN NHƯỢNG: {club} kích hoạt bom tấn triệu đô, gom dàn siêu sao quyết tâm phục thù!",
            "DẢI NGÂN HÀ {region}: {club} mở két nới trần lương, xây dựng 'Super Team' đáng sợ nhất lịch sử!",
            "TẤT TAY CHO NGÔI VƯƠNG: Giới chủ {club} chi tiền không tiếc tay để biến đội hình thành cỗ máy hủy diệt!",
        ],
        'descriptions': [
            "Ban lãnh đạo {club} trích mạnh quỹ dự trữ để nới trần lương và chiêu mộ những tay súng khét tiếng nhất. Sức mạnh lẫn độ phủ truyền thông tăng vọt, nhưng ngân khố sụt giảm đáng kể nếu không gặt hái danh hiệu.",
        ],
        'regional_bias': {'americas': 2.0, 'pacific': 0.8, 'emea': 1.2, 'china': 1.0},
    },
    'SC_OIL_TYCOON': {
        'key': 'SC_OIL_TYCOON',
        'title': 'Đại Gia Bơm Tiền Đổi Đời',
        'badge': '🛢️ Đại Gia Đổi Đời',
        'badge_color': 'emerald',
        'category': 'finance',
        'target_type': 'rating',
        'default_impact': 12,
        'impact_range': (9, 16),
        'effects': {
            'rating_delta': 12,
            'form_delta': 0,
            'reserve_delta': 1800,
            'salary_cap_delta': 450,
            'media_delta': 12,
            'owner_tier_delta': 2,
        },
        'headlines': [
            "CHẤN ĐỘNG TÀI CHÍNH: Tập đoàn tài phiệt thâu tóm {club}, rót hàng triệu USD tái thiết toàn diện!",
            "ĐỔI ĐỜI SAU MỘT ĐÊM: {club} lột xác thành thế lực mới nhờ túi tiền không đáy của giới chủ mới!",
            "GAMING HOUSE TRIỆU ĐÔ: {club} bất ngờ nâng cấp trần lương kỷ lục, trở thành bến đỗ trong mơ!",
        ],
        'descriptions': [
            "{club} bất ngờ được một tập đoàn tài phiệt thâu tóm và bơm thẳng vốn vào quỹ dự trữ lẫn trần quỹ lương. Chế độ đãi ngộ và hệ thống media bùng nổ biến họ thành mối đe dọa thực sự tại {region}.",
        ],
        'regional_bias': {'americas': 0.9, 'pacific': 1.2, 'emea': 2.0, 'china': 0.9},
    },
    'SC_FIRE_SALE': {
        'key': 'SC_FIRE_SALE',
        'title': 'Khủng Hoảng Bán Máu',
        'badge': '📉 Bán Máu / Khủng Hoảng',
        'badge_color': 'red',
        'category': 'finance',
        'target_type': 'rating',
        'default_impact': -12,
        'impact_range': (-16, -9),
        'effects': {
            'rating_delta': -12,
            'form_delta': -5,
            'reserve_delta': -500,
            'salary_cap_delta': -320,
            'media_delta': -8,
            'owner_tier_delta': 0,
        },
        'headlines': [
            "KHỦNG HOẢNG TÀI CHÍNH: {club} cạn vốn dự trữ, cắt giảm mạnh trần lương và giải tán trụ cột!",
            "CHẢY MÁU CHẤT XÁM: {club} thắt lưng buộc bụng sau giai đoạn kinh doanh thua lỗ nặng nề!",
            "TẬN CÙNG NỖI THẤT VỌNG: {club} chia tay ngôi sao vì giới chủ ngừng gồng lỗ!",
        ],
        'descriptions': [
            "Chuỗi mùa giải thua lỗ làm cạn kiệt quỹ dự trữ khiến các nhà tài trợ rút lui khỏi {club}. Để tránh phá sản, đội buộc phải siết trần quỹ lương và chia tay những ngôi sao đắt giá.",
        ],
        'regional_bias': {'americas': 1.0, 'pacific': 1.0, 'emea': 1.2, 'china': 1.5},
    },
    'SC_MEGA_SPONSOR': {
        'key': 'SC_MEGA_SPONSOR',
        'title': 'Hợp Đồng Tài Trợ Tỷ Đô',
        'badge': '🤝 Siêu Tài Trợ',
        'badge_color': 'emerald',
        'category': 'finance',
        'target_type': 'rating',
        'default_impact': 4,
        'impact_range': (2, 6),
        'effects': {
            'rating_delta': 4,
            'form_delta': 4,
            'reserve_delta': 750,
            'salary_cap_delta': 220,
            'media_delta': 8,
            'owner_tier_delta': 0,
        },
        'headlines': [
            "BOM TẤN THƯƠNG MẠI: {club} ký hợp đồng tài trợ kỷ lục toàn cầu, quỹ dự trữ tăng vọt!",
            "ĐỐI TÁC CHIẾN LƯỢC TỶ ĐÔ: Thương hiệu lớn chọn {club} làm gương mặt đại diện tại {region}!",
            "TIỀN TƯƠI THÓC THẬT: {club} nới rộng trần quỹ lương nhờ gói tài trợ dài hạn mới!",
        ],
        'descriptions': [
            "Nhờ thành tích ấn tượng và độ nhận diện thương hiệu cao, {club} chốt được hợp đồng tài trợ khổng lồ, giúp củng cố quỹ dự trữ, nâng tầm media và tăng ngân sách chiêu mộ tuyển thủ.",
        ],
        'regional_bias': {'americas': 1.4, 'pacific': 1.3, 'emea': 1.2, 'china': 1.4},
    },
    'SC_MEDIA_EMPIRE': {
        'key': 'SC_MEDIA_EMPIRE',
        'title': 'Đế Chế Content & Merch Bùng Nổ',
        'badge': '📱 Bùng Nổ Media',
        'badge_color': 'sky',
        'category': 'media',
        'target_type': 'form',
        'default_impact': 8,
        'impact_range': (5, 12),
        'effects': {
            'rating_delta': 2,
            'form_delta': 8,
            'reserve_delta': 550,
            'salary_cap_delta': 150,
            'media_delta': 14,
            'owner_tier_delta': 0,
        },
        'headlines': [
            "HIỆN TƯỢNG VĂN HÓA: Áo đấu & bundle của {club} cháy hàng kỷ lục, cộng đồng bùng nổ!",
            "CỖ MÁY TRUYỀN THÔNG {region}: {club} thống trị lượt xem và thu về bộn tiền từ content!",
            "SỨC MẠNH FANBASE: Nhờ dàn creator & người hâm mộ hùng hậu, {club} hốt bạc trước mùa giải mới!",
        ],
        'descriptions': [
            "Chiến dịch truyền thông xuất sắc cùng lực lượng fan đông đảo giúp {club} bán sạch merch và tăng mạnh nguồn thu thương mại. Họ bước vào mùa mới với quỹ dự trữ dày hơn và hưng phấn cực cao.",
        ],
        'regional_bias': {'americas': 1.6, 'pacific': 1.5, 'emea': 1.5, 'china': 1.2},
    },
    'SC_OWNER_AUSTERITY': {
        'key': 'SC_OWNER_AUSTERITY',
        'title': 'Giới Chủ Thắt Chặt Hầu Bao',
        'badge': '🔒 Siết Ngân Sách',
        'badge_color': 'orange',
        'category': 'finance',
        'target_type': 'rating',
        'default_impact': -5,
        'impact_range': (-8, -3),
        'effects': {
            'rating_delta': -5,
            'form_delta': -4,
            'reserve_delta': -200,
            'salary_cap_delta': -260,
            'media_delta': -4,
            'owner_tier_delta': 0,
        },
        'headlines': [
            "MÙA ĐÔNG TÀI CHÍNH: Giới chủ {club} yêu cầu cắt giảm trần quỹ lương để tối ưu chi phí!",
            "THẮT LƯNG BUỘC BỤNG: {club} chuyển sang mô hình 'liệu cơm gắp mắm', ưu tiên lương rẻ!",
            "HẾT THỜI ĐỐT TIỀN: Hội đồng quản trị {club} áp trần chi tiêu nghiêm ngặt trong mùa mới!",
        ],
        'descriptions': [
            "Lo ngại bài toán sinh lời dài hạn, ban lãnh đạo {club} quyết định cắt giảm trần lương và ngân sách vận hành, buộc đội ngũ huấn luyện phải săn ngọc thô giá rẻ thay vì chạy đua siêu sao.",
        ],
        'regional_bias': {'americas': 1.3, 'pacific': 1.0, 'emea': 1.3, 'china': 1.0},
    },
    'SC_SPONSOR_SCANDAL': {
        'key': 'SC_SPONSOR_SCANDAL',
        'title': 'Đứt Gãy Tài Trợ & Scandal',
        'badge': '💥 Scandal Tài Trợ',
        'badge_color': 'rose',
        'category': 'media',
        'target_type': 'form',
        'default_impact': -10,
        'impact_range': (-15, -6),
        'effects': {
            'rating_delta': -2,
            'form_delta': -10,
            'reserve_delta': -400,
            'salary_cap_delta': -180,
            'media_delta': -14,
            'owner_tier_delta': 0,
        },
        'headlines': [
            "KHỦNG HOẢNG TRUYỀN THÔNG: Đối tác lớn chấm dứt hợp đồng sớm với {club} vì lùm xùm hậu trường!",
            "BÃO DƯ LUẬN {region}: {club} mất điểm nặng trong mắt nhãn hàng sau scandal truyền thông!",
            "HỤT THU ĐỘT NGỘT: Quỹ dự trữ & hình ảnh thương hiệu của {club} lao dốc trước ngày khai mạc!",
        ],
        'descriptions': [
            "Sự cố hình ảnh khiến một nhà tài trợ chủ chốt rút lui đột ngột khỏi {club}. Đội bóng vừa chịu tổn thất doanh thu marketing, vừa đối mặt làn sóng chỉ trích nặng nề từ cộng đồng.",
        ],
        'regional_bias': {'americas': 1.5, 'pacific': 0.9, 'emea': 1.3, 'china': 1.1},
    },
    'SC_LUXURY_ALL_IN': {
        'key': 'SC_LUXURY_ALL_IN',
        'title': 'Canh Bạc Vung Tiền Phá Trần',
        'badge': '🎰 Vung Tiền Phá Trần',
        'badge_color': 'purple',
        'category': 'finance',
        'target_type': 'rating',
        'default_impact': 5,
        'impact_range': (3, 8),
        'effects': {
            'rating_delta': 5,
            'form_delta': 8,
            'reserve_delta': -700,
            'salary_cap_delta': 380,
            'media_delta': 7,
            'owner_tier_delta': 0,
        },
        'headlines': [
            "CANH BẠC TẤT TAY: {club} rút cạn tiền dự trữ để nới trần lương tối đa săn danh hiệu!",
            "KHÔNG CÒN ĐƯỜNG LÙI: Giới chủ {club} chấp nhận gồng lỗ lớn cho đội hình đắt đỏ nhất lịch sử!",
            "ALL-IN MÙA GIẢI VÀNG: {club} đốt $700K dự trữ nâng hạn mức lương đón dàn sao lớn!",
        ],
        'descriptions': [
            "{club} dốc toàn bộ nguồn tiền tích lũy để phá vỡ giới hạn quỹ lương thông thường. Đội hình đạt sức mạnh cực đại, nhưng nếu thất bại thì mùa sau đối diện khủng hoảng rất lớn.",
        ],
        'regional_bias': {'americas': 1.6, 'pacific': 1.1, 'emea': 1.4, 'china': 1.3},
    },
    'SC_ACADEMY_EXPORT': {
        'key': 'SC_ACADEMY_EXPORT',
        'title': 'Lò Đào Tạo Hái Ra Tiền',
        'badge': '🏭 Lò Trẻ Sinh Lời',
        'badge_color': 'emerald',
        'category': 'finance',
        'target_type': 'rating',
        'default_impact': 4,
        'impact_range': (2, 7),
        'effects': {
            'rating_delta': 4,
            'form_delta': 3,
            'reserve_delta': 480,
            'salary_cap_delta': 130,
            'media_delta': 5,
            'owner_tier_delta': 0,
        },
        'headlines': [
            "MÔ HÌNH BỀN VỮNG: {club} thu lời đậm từ phí chuyển nhượng các tài năng trẻ học viện!",
            "LÒ ĐÀO TẠO VÀNG {region}: {club} vừa có lứa kế cận chất lượng, vừa rủng rỉnh tiền dự trữ!",
            "KINH DOANH THÔNG MINH: Tuyến trẻ giúp {club} gia tăng quỹ tài chính và nâng trần lương!",
        ],
        'descriptions': [
            "Hệ thống tuyển trạch & đào tạo trẻ trứ danh đem về cho {club} khoản tiền phí chuyển nhượng đáng kể, bổ sung trực tiếp vào quỹ dự trữ và tăng uy tín thương hiệu.",
        ],
        'regional_bias': {'americas': 0.9, 'pacific': 1.7, 'emea': 1.3, 'china': 1.4},
    },
    'SC_CINDERELLA': {
        'key': 'SC_CINDERELLA',
        'title': 'Cổ Tích Ngựa Ô (Lọ Lem)',
        'badge': '🌟 Cổ Tích Ngựa Ô',
        'badge_color': 'sky',
        'category': 'competition',
        'target_type': 'form',
        'default_impact': 20,
        'impact_range': (15, 25),
        'effects': {
            'rating_delta': 0,
            'form_delta': 20,
            'reserve_delta': 120,
            'salary_cap_delta': 0,
            'media_delta': 8,
            'owner_tier_delta': 0,
        },
        'headlines': [
            "CƠN ĐỊA CHẤN TỪ VỰC THẲM: Ngựa ô {club} thi đấu thăng hoa, quật ngã các ông lớn!",
            "CỔ TÍCH LỌ LEM {region}: Không ai đặt kỳ vọng, nhưng {club} đang viết nên câu chuyện kỳ diệu!",
            "KHÔNG CÒN GÌ ĐỂ MẤT: {club} khuấy đảo giải đấu bằng lối bắn rực lửa không biết sợ hãi!",
        ],
        'descriptions': [
            "Bị đánh giá là kẻ lót đường với ngân sách khiêm tốn, {club} bước vào mùa giải với tâm lý cởi bỏ hoàn toàn áp lực và nhận được cảm tình lớn từ cộng đồng.",
        ],
        'regional_bias': {'americas': 0.8, 'pacific': 1.8, 'emea': 1.0, 'china': 1.2},
    },
    'SC_SILVER_CURSE': {
        'key': 'SC_SILVER_CURSE',
        'title': 'Bóng Ma Vua Về Nhì',
        'badge': '🥈 Vua Về Nhì',
        'badge_color': 'slate',
        'category': 'competition',
        'target_type': 'form',
        'default_impact': -15,
        'impact_range': (-20, -10),
        'effects': {
            'rating_delta': 0,
            'form_delta': -15,
            'reserve_delta': 0,
            'salary_cap_delta': 0,
            'media_delta': 2,
            'owner_tier_delta': 0,
        },
        'headlines': [
            "BÓNG MA TÂM LÝ: {club} bước vào mùa mới với nỗi ám ảnh gục ngã trước ngưỡng cửa thiên đường!",
            "LIỆU CÓ THOÁT ĐƯỢC DỚP? {club} đối mặt áp lực cực lớn ở các trận cầu sinh tử!",
            "KẺ VỀ NHÌ VĨNH CỬU: {club} áp đảo vòng ngoài nhưng liệu có vượt qua rào cản tinh thần ở trận chung kết?",
        ],
        'descriptions': [
            "Nhiều lần lọt vào trận chung kết nhưng luôn thất bại ở những hiệp đấu cuối cùng, {club} đang mang trong mình vết thương tâm lý sâu sắc.",
        ],
        'regional_bias': {'americas': 1.0, 'pacific': 1.2, 'emea': 1.5, 'china': 0.8},
    },
    'SC_REVENGE_SQUAD': {
        'key': 'SC_REVENGE_SQUAD',
        'title': 'Băng Cướp Báo Thù',
        'badge': '⚔️ Băng Cướp Báo Thù',
        'badge_color': 'rose',
        'category': 'roster',
        'target_type': 'form',
        'default_impact': 18,
        'impact_range': (12, 22),
        'effects': {
            'rating_delta': 0,
            'form_delta': 18,
            'reserve_delta': 0,
            'salary_cap_delta': 0,
            'media_delta': 5,
            'owner_tier_delta': 0,
        },
        'headlines': [
            "LỬA HẬN ĐỐT CHÁY META: Đội hình bị chê bai của {club} quyết tâm chứng minh các ông lớn đã sai lầm!",
            "BĂNG CƯỚP HOÀN LƯƠNG: {club} tập hợp những kẻ bị thải loại và sẵn sàng trả thù cả giải đấu!",
            "CHỨNG MINH BẢN THÂN: Dàn tuyển thủ {club} thi đấu bằng 200% ngọn lửa kiêu hãnh!",
        ],
        'descriptions': [
            "Đội hình của {club} quy tụ những tuyển thủ từng bị các tổ chức hàng đầu thanh lý không thương tiếc. Khát khao phục thù biến họ thành tập thể cực kỳ nguy hiểm.",
        ],
        'regional_bias': {'americas': 1.5, 'pacific': 1.0, 'emea': 1.2, 'china': 0.8},
    },
    'SC_LAST_DANCE': {
        'key': 'SC_LAST_DANCE',
        'title': 'The Last Dance (Vũ Khúc Cuối)',
        'badge': '⏳ The Last Dance',
        'badge_color': 'amber',
        'category': 'roster',
        'target_type': 'form',
        'default_impact': 15,
        'impact_range': (10, 20),
        'effects': {
            'rating_delta': 0,
            'form_delta': 15,
            'reserve_delta': 150,
            'salary_cap_delta': 0,
            'media_delta': 7,
            'owner_tier_delta': 0,
        },
        'headlines': [
            "VŨ KHÚC CUỐI CÙNG: Dàn cựu binh huyền thoại của {club} bước vào mùa giải chia tay sự nghiệp!",
            "CHÁY HẾT MÌNH LẦN CUỐI: {club} quyết tâm để lại dấu ấn trước khi thế hệ vàng giải nghệ!",
            "BẢN LĨNH LÃO TƯỚNG: Kinh nghiệm trận mạc của {club} biến họ thành mối hiểm họa chết người ở ván đấu sinh tử!",
        ],
        'descriptions': [
            "Các trụ cột kỳ cựu của {club} thống nhất đây sẽ là năm thi đấu cuối cùng cùng nhau, tạo nên làn sóng ủng hộ mạnh mẽ từ người hâm mộ lẫn doanh thu áo đấu.",
        ],
        'regional_bias': {'americas': 1.2, 'pacific': 1.5, 'emea': 1.2, 'china': 0.8},
    },
    'SC_RIOT_PATCH': {
        'key': 'SC_RIOT_PATCH',
        'title': 'Địa Chấn Bản Vá Riot',
        'badge': '🎯 Bão Nerf Riot',
        'badge_color': 'red',
        'category': 'competition',
        'target_type': 'form',
        'default_impact': -16,
        'impact_range': (-20, -12),
        'effects': {
            'rating_delta': 0,
            'form_delta': -16,
            'reserve_delta': 0,
            'salary_cap_delta': 0,
            'media_delta': 0,
            'owner_tier_delta': 0,
        },
        'headlines': [
            "BÚA NERF GIÁNG XUỐNG: Bản cập nhật lớn của Riot đánh thẳng vào lối chơi tủ của {club}!",
            "SỐC META: {club} lúng túng điều chỉnh chiến thuật sau khi các đặc vụ quen thuộc bị suy yếu!",
            "CƠN ÁC MỘNG BẢN VÁ: Lối chơi của {club} không còn đất diễn, phong độ rơi tự do!",
        ],
        'descriptions': [
            "Riot Games tung ra bản cập nhật làm rung chuyển toàn bộ meta giải đấu. Phong cách thi đấu sở trường của {club} bị giảm sức mạnh nặng nề.",
        ],
        'regional_bias': {'americas': 1.0, 'pacific': 1.0, 'emea': 1.0, 'china': 1.5},
    },
    'SC_VISA_HELL': {
        'key': 'SC_VISA_HELL',
        'title': 'Địa Ngục Visa & Kỳ Tích Dự Bị',
        'badge': '✈️ Địa Ngục Visa',
        'badge_color': 'orange',
        'category': 'roster',
        'target_type': 'form',
        'default_impact': -12,
        'impact_range': (-18, 15),
        'effects': {
            'rating_delta': 0,
            'form_delta': -12,
            'reserve_delta': -60,
            'salary_cap_delta': 0,
            'media_delta': 3,
            'owner_tier_delta': 0,
        },
        'headlines': [
            "SỰ CỐ XUẤT CẢNH: {club} mất tuyển thủ chủ lực vì rắc rối Visa ngay trước thềm giải đấu!",
            "THỬ THÁCH NGHIỆT NGÃ: {club} phải đôn tuyển thủ dự bị vào thi đấu khẩn cấp!",
            "BẤT NGỜ DỰ BỊ: Liệu {club} có biến thảm họa nhân sự thành một kỳ tích chấn động?",
        ],
        'descriptions': [
            "Ngôi sao gánh đội của {club} gặp vướng mắc thị thực, buộc đội phải xoay tua dự bị và phát sinh thêm chi phí giải quyết thủ tục.",
        ],
        'regional_bias': {'americas': 0.8, 'pacific': 2.0, 'emea': 0.8, 'china': 1.5},
    },
    'SC_TWITTER_BEEF': {
        'key': 'SC_TWITTER_BEEF',
        'title': 'Chiến Tranh Bàn Phím (Banter Beef)',
        'badge': '💬 Drama Bàn Phím',
        'badge_color': 'purple',
        'category': 'media',
        'target_type': 'form',
        'default_impact': 12,
        'impact_range': (-12, 16),
        'effects': {
            'rating_delta': 0,
            'form_delta': 12,
            'reserve_delta': 140,
            'salary_cap_delta': 0,
            'media_delta': 9,
            'owner_tier_delta': 0,
        },
        'headlines': [
            "ĐẠI CHIẾN MẠNG XÃ HỘI: {club} hâm nóng bầu không khí bằng những lời khiêu khích gay gắt!",
            "TÂM ĐIỂM DƯ LUẬN: Mọi ánh mắt đổ dồn về {club} sau màn khẩu chiến nảy lửa trên Twitter/X!",
            "GÁNH NẶNG PHÁT NGÔN: Tuyển thủ {club} thu hút hàng triệu lượt xem với loạt phát biểu ngông cuồng!",
        ],
        'descriptions': [
            "Màn đấu võ mồm không khoan nhượng của {club} kéo tương tác và độ phủ media tăng vọt. Giờ họ buộc phải chứng minh thực lực trên sàn đấu!",
        ],
        'regional_bias': {'americas': 2.2, 'pacific': 0.6, 'emea': 1.5, 'china': 0.5},
    },
    'SC_GOLDEN_YOUTH': {
        'key': 'SC_GOLDEN_YOUTH',
        'title': 'Thế Hệ Vàng Lò Trẻ Bùng Nổ',
        'badge': '🌱 Thế Hệ Vàng Trẻ',
        'badge_color': 'emerald',
        'category': 'roster',
        'target_type': 'rating',
        'default_impact': 10,
        'impact_range': (7, 13),
        'effects': {
            'rating_delta': 10,
            'form_delta': 0,
            'reserve_delta': 220,
            'salary_cap_delta': 90,
            'media_delta': 6,
            'owner_tier_delta': 0,
        },
        'headlines': [
            "MĂNG MỌC THAY TRE: Lò đào tạo trẻ của {club} nở rộ với lứa tuyển thủ tài năng xuất chúng!",
            "TÀI KHÔNG ĐỢI TUỔI: Dàn tân binh {club} khiến giới chuyên môn ngỡ ngàng vì phản xạ siêu phàm!",
            "TƯƠNG LAI CỦA {region}: {club} gặt hái quả ngọt sau nhiều năm kiên trì đầu tư cho lứa trẻ!",
        ],
        'descriptions': [
            "Lứa tài năng trẻ tự đào tạo giúp {club} vừa tăng mạnh thực lực cốt lõi, vừa tiết kiệm chi phí mua sao ngoài và nâng cao định giá thương hiệu.",
        ],
        'regional_bias': {'americas': 0.8, 'pacific': 2.2, 'emea': 1.0, 'china': 1.5},
    },
    'SC_EGO_CLASH': {
        'key': 'SC_EGO_CLASH',
        'title': 'Rạn Nứt Nội Bộ (Ego Clash)',
        'badge': '⚡ Rạn Nứt Nội Bộ',
        'badge_color': 'red',
        'category': 'roster',
        'target_type': 'form',
        'default_impact': -18,
        'impact_range': (-24, -12),
        'effects': {
            'rating_delta': 0,
            'form_delta': -18,
            'reserve_delta': 0,
            'salary_cap_delta': 0,
            'media_delta': -3,
            'owner_tier_delta': 0,
        },
        'headlines': [
            "SÓNG NGẦM PHÒNG THAY ĐỒ: Các ngôi sao của {club} bất đồng chiến thuật sâu sắc!",
            "CÁI TÔI QUÁ LỚN: {club} rạn nứt nội bộ vì không ai chịu làm nền cho ai!",
            "BÁO ĐỘNG ĐỎ: Bầu không khí ngột ngạt đang hủy hoại sự gắn kết thi đấu của {club}!",
        ],
        'descriptions': [
            "Sở hữu nhiều cái tôi lớn trong cùng đội hình khiến phòng thay đồ của {club} căng thẳng, kéo tụt phong độ thi đấu và hình ảnh tổ chức.",
        ],
        'regional_bias': {'americas': 1.5, 'pacific': 0.8, 'emea': 1.8, 'china': 1.0},
    },
    'SC_ONE_TRICK': {
        'key': 'SC_ONE_TRICK',
        'title': 'Quái Kiệt Dị Biệt Trỗi Dậy',
        'badge': '🎭 Quái Kiệt Trỗi Dậy',
        'badge_color': 'indigo',
        'category': 'competition',
        'target_type': 'form',
        'default_impact': 18,
        'impact_range': (14, 22),
        'effects': {
            'rating_delta': 0,
            'form_delta': 18,
            'reserve_delta': 80,
            'salary_cap_delta': 0,
            'media_delta': 5,
            'owner_tier_delta': 0,
        },
        'headlines': [
            "LỐI ĐÁNH DỊ BIỆT: {club} khiến cả giải đấu điêu đứng bằng những bài vở không giống ai!",
            "BẬC THẦY SÁNG TẠO: {club} biến những đặc vụ ít người chơi thành vũ khí hủy diệt!",
            "CƠN ÁC MỘNG CHIẾN THUẬT: Đối thủ hoàn toàn bất lực trong việc giải mã bài đánh của {club}!",
        ],
        'descriptions': [
            "{club} đem đến sàn đấu những chiến thuật quái chiêu khiến đối thủ bị động hoàn toàn và thu hút sự tò mò lớn từ giới phân tích.",
        ],
        'regional_bias': {'americas': 0.8, 'pacific': 1.5, 'emea': 1.0, 'china': 1.8},
    },
}


# ─────────────────────────────────────────────────────────────────────────────
# 2. LOGIC KIỂM TRA ĐIỀU KIỆN (FINANCE & CONTEXT-AWARE ELIGIBILITY)
# ─────────────────────────────────────────────────────────────────────────────

def _get_club_history_context(campaign_id: int, old_year: int) -> Dict[str, Any]:
    """Lấy dữ liệu ngữ cảnh lịch sử của mùa giải trước (nếu có) để xét điều kiện."""
    context = {
        'champions_winner_id': None,
        'gauntlet_winner_id': None,
        'masters_winner_id': None,
        'major_winner_id': None,
        'runners_up_ids': set(),
        'top4_ids': set(),
        'bottom_ids': set(),
        'old_year': old_year,
    }

    season = CampaignSeason.query.filter_by(campaign_id=campaign_id, year=old_year).first()
    if season:
        context['champions_winner_id'] = season.champion_winner_id
        context['gauntlet_winner_id'] = season.master_winner_id
        context['masters_winner_id'] = season.major_winner_id or season.master_winner_id
        context['major_winner_id'] = season.major_winner_id

    placements = CampaignStagePlacement.query.filter_by(campaign_id=campaign_id, year=old_year).all()
    if placements:
        for p in placements:
            if p.rank == 2:
                context['runners_up_ids'].add(p.club_id)
            elif p.rank in (3, 4):
                context['top4_ids'].add(p.club_id)
            elif p.rank >= 18:
                context['bottom_ids'].add(p.club_id)

    return context


def check_scenario_eligibility(scenario_key: str, cs: CampaignClubState, history: Dict[str, Any]) -> bool:
    """Kiểm tra điều kiện hợp lý dựa trên CẢ sức mạnh, thành tích cũ lẫn gốc tài chính thật."""
    cid = cs.club_id
    rating = cs.story_rating or 80
    owner_tier = int(cs.owner_tier or 2)
    media = int(cs.media_rating if cs.media_rating is not None else 65)
    reserve = int(cs.cash_reserve if cs.cash_reserve is not None else 900)
    deficits = int(cs.consecutive_deficit_years or 0)
    is_champ = cid in (history['champions_winner_id'], history['masters_winner_id'])

    if scenario_key == 'SC_CHAMP_CURSE':
        if history['champions_winner_id'] or history['masters_winner_id']:
            return is_champ
        return rating >= 92

    elif scenario_key == 'SC_SUPER_TEAM':
        if is_champ:
            return False
        has_budget = (owner_tier >= 3 or reserve >= 1100)
        return has_budget and ((rating >= 84) or (cid in history['runners_up_ids'] or cid in history['top4_ids']))

    elif scenario_key == 'SC_OIL_TYCOON':
        # Ưu tiên đội ông chủ yếu/tầm trung, ít vốn hoặc đội nhược tiểu đang cần đổi đời
        if owner_tier >= 4 and reserve >= 1600:
            return False
        return (owner_tier <= 2 and reserve <= 1150) or (rating <= 77) or (cid in history['bottom_ids'])

    elif scenario_key == 'SC_FIRE_SALE':
        if cid == history['champions_winner_id']:
            return False
        # Đang cạn quỹ dự trữ, thua lỗ nhiều năm, hoặc đội chủ nhỏ gặp áp lực tài chính
        if deficits >= 1 or reserve <= 420:
            return True
        return (owner_tier <= 2) and (74 <= rating <= 87) and (reserve <= 950)

    elif scenario_key == 'SC_MEGA_SPONSOR':
        return is_champ or (cid in history['runners_up_ids']) or (cid in history['top4_ids']) or (media >= 74)

    elif scenario_key == 'SC_MEDIA_EMPIRE':
        return (media >= 70) or (owner_tier >= 3 and rating >= 80)

    elif scenario_key == 'SC_OWNER_AUSTERITY':
        if is_champ or (owner_tier == 4 and reserve >= 1800):
            return False
        return (deficits >= 1) or (reserve <= 600) or (owner_tier <= 2 and rating <= 84)

    elif scenario_key == 'SC_SPONSOR_SCANDAL':
        return (media >= 62) and (rating >= 75)

    elif scenario_key == 'SC_LUXURY_ALL_IN':
        return (not is_champ) and (reserve >= 1100 or owner_tier >= 3) and (rating >= 80)

    elif scenario_key == 'SC_ACADEMY_EXPORT':
        return (72 <= rating <= 86) or (owner_tier <= 3 and reserve <= 1500)

    elif scenario_key == 'SC_CINDERELLA':
        return (rating <= 76) or (cid in history['bottom_ids']) or (not cs.is_partner and owner_tier <= 2)

    elif scenario_key == 'SC_SILVER_CURSE':
        if cid in history['runners_up_ids']:
            return True
        return 88 <= rating <= 93

    elif scenario_key == 'SC_REVENGE_SQUAD':
        return 71 <= rating <= 80

    elif scenario_key == 'SC_LAST_DANCE':
        return 82 <= rating <= 91

    elif scenario_key == 'SC_RIOT_PATCH':
        return rating >= 84

    elif scenario_key == 'SC_VISA_HELL':
        return rating >= 78

    elif scenario_key == 'SC_TWITTER_BEEF':
        return (rating >= 80) or (media >= 75)

    elif scenario_key == 'SC_GOLDEN_YOUTH':
        return 72 <= rating <= 83

    elif scenario_key == 'SC_EGO_CLASH':
        return rating >= 87

    elif scenario_key == 'SC_ONE_TRICK':
        return 73 <= rating <= 85

    return True


# ─────────────────────────────────────────────────────────────────────────────
# 3. DỰ THẢO KỊCH BẢN MÙA GIẢI (DRAFT GENERATOR v2.0)
# ─────────────────────────────────────────────────────────────────────────────

def _club_finance_summary_dict(cs: CampaignClubState) -> Dict[str, Any]:
    o_tier = int(cs.owner_tier or 2)
    m_rat = int(cs.media_rating if cs.media_rating is not None else 65)
    c_res = int(cs.cash_reserve if cs.cash_reserve is not None else 900)
    def_yrs = int(cs.consecutive_deficit_years or 0)
    fh = classify_club_financial_health(c_res, o_tier, m_rat, def_yrs, int(cs.last_net_k or 0))
    return {
        'club_owner_tier': o_tier,
        'club_owner_archetype': cs.owner_archetype or get_owner_profile(o_tier)['archetype'],
        'club_media_rating': m_rat,
        'club_cash_reserve': c_res,
        'club_salary_cap': int(cs.salary_cap or 1200),
        'club_loss_tolerance': fh['loss_tolerance_k'],
        'club_finance_status': fh['label'],
        'club_finance_color': fh['color'],
    }


def generate_season_storylines_draft(campaign_id: int, target_year: Optional[int] = None) -> List[Dict[str, Any]]:
    """
    Máy tự động phân tích mùa cũ + gốc tài chính từng đội và dự thảo 4 đến 5 kịch bản tiêu điểm.
    Đảm bảo kết hợp hài hòa giữa Kịch bản Tài chính/Media/Nhân sự (rating) và Kịch bản Phong độ (form).
    """
    campaign = db.session.get(Campaign, campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    year = target_year if target_year else campaign.current_year
    old_year = year - 1

    club_states = CampaignClubState.query.filter_by(campaign_id=campaign.id).all()
    if not club_states:
        return []

    history = _get_club_history_context(campaign.id, old_year)

    clubs_by_id = {cs.club_id: cs for cs in club_states}
    all_clubs = Club.query.filter(Club.id.in_(list(clubs_by_id.keys()))).all()
    club_meta_map = {c.id: c for c in all_clubs}

    rating_finance_scenarios = [
        'SC_SUPER_TEAM', 'SC_OIL_TYCOON', 'SC_FIRE_SALE', 'SC_MEGA_SPONSOR',
        'SC_OWNER_AUSTERITY', 'SC_LUXURY_ALL_IN', 'SC_ACADEMY_EXPORT', 'SC_GOLDEN_YOUTH',
    ]
    form_media_scenarios = [
        'SC_CHAMP_CURSE', 'SC_MEDIA_EMPIRE', 'SC_SPONSOR_SCANDAL', 'SC_CINDERELLA',
        'SC_SILVER_CURSE', 'SC_REVENGE_SQUAD', 'SC_LAST_DANCE', 'SC_RIOT_PATCH',
        'SC_VISA_HELL', 'SC_TWITTER_BEEF', 'SC_EGO_CLASH', 'SC_ONE_TRICK',
    ]

    draft_storylines: List[Dict[str, Any]] = []
    used_club_ids = set()

    num_rating_events = random.choice([2, 2, 1])
    num_form_events = random.choice([2, 3])

    chosen_scenario_keys: List[str] = []

    if history['champions_winner_id'] or history['masters_winner_id']:
        chosen_scenario_keys.append('SC_CHAMP_CURSE')
        num_form_events = max(1, num_form_events - 1)

    random.shuffle(rating_finance_scenarios)
    chosen_scenario_keys.extend(rating_finance_scenarios[:num_rating_events])

    remaining_form = [k for k in form_media_scenarios if k not in chosen_scenario_keys]
    random.shuffle(remaining_form)
    chosen_scenario_keys.extend(remaining_form[:num_form_events])

    for skey in chosen_scenario_keys:
        sc_def = SCENARIO_CATALOG[skey]
        reg_bias = sc_def.get('regional_bias', {})

        candidates = []
        for cs in club_states:
            cid = cs.club_id
            if cid in used_club_ids:
                continue
            club_obj = club_meta_map.get(cid)
            if not club_obj:
                continue
            region_slug = club_obj.region.slug if club_obj.region else 'americas'
            weight = float(reg_bias.get(region_slug, 1.0))

            if check_scenario_eligibility(skey, cs, history):
                # Tăng nhẹ trọng số cho trường hợp tài chính rất khớp (nợ nặng / siêu giàu)
                if skey == 'SC_FIRE_SALE' and (int(cs.cash_reserve or 900) <= 300 or int(cs.consecutive_deficit_years or 0) >= 1):
                    weight *= 2.0
                elif skey in ('SC_MEDIA_EMPIRE', 'SC_MEGA_SPONSOR') and int(cs.media_rating or 60) >= 82:
                    weight *= 1.8
                elif skey in ('SC_OIL_TYCOON', 'SC_OWNER_AUSTERITY') and int(cs.owner_tier or 2) <= 2:
                    weight *= 1.5
                candidates.append((cs, club_obj, weight))

        if not candidates:
            for cs in club_states:
                cid = cs.club_id
                if cid not in used_club_ids and cid in club_meta_map:
                    candidates.append((cs, club_meta_map[cid], 1.0))

        if not candidates:
            continue

        cs_chosen, club_chosen, _ = random.choices(
            candidates,
            weights=[w for _, _, w in candidates],
            k=1,
        )[0]

        used_club_ids.add(club_chosen.id)

        min_imp, max_imp = sc_def['impact_range']
        impact_val = random.randint(min_imp, max_imp) if min_imp < max_imp else min_imp

        effects = copy.deepcopy(sc_def.get('effects', {}))
        if sc_def['target_type'] == 'rating':
            effects['rating_delta'] = impact_val
        else:
            effects['form_delta'] = impact_val

        reg_name = club_chosen.region.name if club_chosen.region else 'Khu vực'
        headline = random.choice(sc_def['headlines']).format(club=club_chosen.name, region=reg_name)
        desc = random.choice(sc_def['descriptions']).format(club=club_chosen.name, region=reg_name)

        draft_item = {
            'scenario_key': skey,
            'title': sc_def['title'],
            'badge': sc_def['badge'],
            'badge_color': sc_def['badge_color'],
            'category': sc_def.get('category', 'competition'),
            'target_type': sc_def['target_type'],
            'impact_value': impact_val,
            'effects': effects,
            'club_id': club_chosen.id,
            'club_name': club_chosen.name,
            'club_short_code': club_chosen.short_code,
            'region_name': reg_name,
            'region_slug': club_chosen.region.slug if club_chosen.region else 'pacific',
            'current_story_rating': cs_chosen.story_rating,
            'current_form': cs_chosen.form_modifier,
            'headline': headline,
            'description': desc,
            'is_global': False,
        }
        draft_item.update(_club_finance_summary_dict(cs_chosen))
        draft_storylines.append(draft_item)

    return draft_storylines


# ─────────────────────────────────────────────────────────────────────────────
# 4. CHỐT KỊCH BẢN & ÁP DỤNG ĐA TÁC ĐỘNG VÀO DATABASE (COMMIT STORYLINES v2.0)
# ─────────────────────────────────────────────────────────────────────────────

def _extract_effective_deltas(item: Dict[str, Any], sc_def: Dict[str, Any]) -> Dict[str, int]:
    """Chuẩn hóa dict các tác động của 1 kịch bản (giữ tương thích ngược 100%)."""
    base_eff = dict(sc_def.get('effects') or {})
    meta_eff = (item.get('metadata') or {}).get('effects') if isinstance(item.get('metadata'), dict) else None
    provided_eff = item.get('effects') if isinstance(item.get('effects'), dict) else meta_eff

    target_type = item.get('target_type') or sc_def.get('target_type', 'form')
    raw_impact = item.get('impact_value', sc_def.get('default_impact', 0))
    impact_val = int(raw_impact if raw_impact is not None else 0)

    eff = {
        'rating_delta': int(base_eff.get('rating_delta', 0)),
        'form_delta': int(base_eff.get('form_delta', 0)),
        'reserve_delta': int(base_eff.get('reserve_delta', 0)),
        'salary_cap_delta': int(base_eff.get('salary_cap_delta', 0)),
        'media_delta': int(base_eff.get('media_delta', 0)),
        'owner_tier_delta': int(base_eff.get('owner_tier_delta', 0)),
    }

    if isinstance(provided_eff, dict):
        for k in eff:
            if k in provided_eff and provided_eff[k] is not None:
                eff[k] = int(provided_eff[k])
    else:
        if target_type == 'rating':
            eff['rating_delta'] = impact_val
        elif target_type == 'form':
            eff['form_delta'] = impact_val

    return eff


def _revert_applied_storyline_deltas(campaign_id: int, target_year: int) -> None:
    """Hoàn tác sạch sẽ các thay đổi trước đó của năm `target_year` nếu Đạo diễn chỉnh sửa lại."""
    old_records = CampaignStoryline.query.filter_by(campaign_id=campaign_id, year=target_year).all()
    if not old_records:
        return
    club_ids = [r.club_id for r in old_records if r.club_id]
    cs_map = {
        cs.club_id: cs
        for cs in CampaignClubState.query.filter(
            CampaignClubState.campaign_id == campaign_id,
            CampaignClubState.club_id.in_(club_ids),
        ).all()
    } if club_ids else {}

    for rec in old_records:
        if not rec.club_id or rec.club_id not in cs_map:
            continue
        cs = cs_map[rec.club_id]
        try:
            meta = json.loads(rec.metadata_json or '{}')
        except Exception:
            meta = {}
        applied = meta.get('applied_deltas')
        if not isinstance(applied, dict):
            continue
        if applied.get('story_rating'):
            cs.story_rating = max(50, min(99, int(cs.story_rating or 80) - int(applied['story_rating'])))
        if applied.get('form_modifier'):
            cs.form_modifier = max(-30, min(30, int(cs.form_modifier or 0) - int(applied['form_modifier'])))
        if applied.get('cash_reserve'):
            cs.cash_reserve = max(-1500, min(12000, int(cs.cash_reserve or 900) - int(applied['cash_reserve'])))
        if applied.get('salary_cap'):
            min_floor = 750 if cs.is_partner else 450
            cs.salary_cap = max(min_floor, min(2600, int(cs.salary_cap or 1200) - int(applied['salary_cap'])))
        if applied.get('media_rating'):
            cs.media_rating = max(30, min(99, int(cs.media_rating or 65) - int(applied['media_rating'])))
        if applied.get('owner_tier'):
            new_tier = max(1, min(4, int(cs.owner_tier or 2) - int(applied['owner_tier'])))
            cs.owner_tier = new_tier
            cs.owner_archetype = get_owner_profile(new_tier)['archetype']


def commit_season_storylines(
    campaign_id: int,
    storylines_data: List[Dict[str, Any]],
    year: Optional[int] = None,
    auto_commit: bool = True,
) -> Dict[str, Any]:
    """
    Lưu các kịch bản đã duyệt vào Database và áp dụng đồng bộ tác động
    (story_rating, form_modifier, cash_reserve, salary_cap, media_rating, owner_tier).
    """
    campaign = db.session.get(Campaign, campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")

    target_year = int(year) if year else campaign.current_year

    # Hoàn tác tác động cũ cùng năm (nếu lưu đè / chỉnh sửa lại trong năm đó)
    _revert_applied_storyline_deltas(campaign.id, target_year)
    CampaignStoryline.query.filter_by(campaign_id=campaign.id, year=target_year).delete()

    created_records = []
    applied_updates = []

    for item in (storylines_data or []):
        skey = item.get('scenario_key') or 'SC_CUSTOM'
        sc_def = SCENARIO_CATALOG.get(skey, {})

        cid = item.get('club_id')
        target_type = item.get('target_type') or sc_def.get('target_type', 'form')
        eff = _extract_effective_deltas(item, sc_def)
        primary_impact = eff['rating_delta'] if target_type == 'rating' else eff['form_delta']
        if primary_impact == 0 and item.get('impact_value') is not None:
            primary_impact = int(item['impact_value'])
            if target_type == 'rating':
                eff['rating_delta'] = primary_impact
            else:
                eff['form_delta'] = primary_impact

        title = item.get('title') or sc_def.get('title', 'Kịch bản Mùa giải')
        badge = item.get('badge') or sc_def.get('badge', '📰 Tiêu Điểm')
        badge_color = item.get('badge_color') or sc_def.get('badge_color', 'amber')
        headline = item.get('headline') or title
        desc = item.get('description', '')

        applied_deltas: Dict[str, int] = {}
        if cid:
            cs = CampaignClubState.query.filter_by(campaign_id=campaign.id, club_id=int(cid)).first()
            if cs:
                def _apply_int(attr: str, delta: int, lo: int, hi: int) -> None:
                    if not delta:
                        return
                    old_v = int(getattr(cs, attr) or 0)
                    new_v = max(lo, min(hi, old_v + delta))
                    actual = new_v - old_v
                    setattr(cs, attr, new_v)
                    applied_deltas[attr] = actual
                    applied_updates.append({
                        'club_id': int(cid),
                        'field': attr,
                        'before': old_v,
                        'after': new_v,
                        'delta': actual,
                    })

                _apply_int('story_rating', eff['rating_delta'], 50, 99)
                _apply_int('form_modifier', eff['form_delta'], -30, 30)
                if eff['owner_tier_delta']:
                    old_t = int(cs.owner_tier or 2)
                    new_t = max(1, min(4, old_t + eff['owner_tier_delta']))
                    if new_t != old_t:
                        cs.owner_tier = new_t
                        cs.owner_archetype = get_owner_profile(new_t)['archetype']
                        applied_deltas['owner_tier'] = new_t - old_t
                        applied_updates.append({
                            'club_id': int(cid),
                            'field': 'owner_tier',
                            'before': old_t,
                            'after': new_t,
                            'delta': new_t - old_t,
                        })
                _apply_int('cash_reserve', eff['reserve_delta'], -1500, 12000)
                cap_floor = 750 if cs.is_partner else 450
                _apply_int('salary_cap', eff['salary_cap_delta'], cap_floor, 2600)
                _apply_int('media_rating', eff['media_delta'], 30, 99)

        meta_payload = dict(item.get('metadata') or {})
        meta_payload['category'] = item.get('category') or sc_def.get('category', 'competition')
        meta_payload['effects'] = eff
        meta_payload['applied_deltas'] = applied_deltas

        storyline_rec = CampaignStoryline(
            campaign_id=campaign.id,
            year=target_year,
            scenario_key=skey,
            title=title,
            headline=headline,
            description=desc,
            badge=badge,
            badge_color=badge_color,
            club_id=cid,
            target_type=target_type,
            impact_value=primary_impact,
            is_global=bool(item.get('is_global', False)),
            metadata_json=json.dumps(meta_payload, ensure_ascii=False),
            created_at=datetime.now(timezone.utc),
        )
        db.session.add(storyline_rec)
        created_records.append(storyline_rec)

    if auto_commit:
        db.session.commit()
    else:
        db.session.flush()

    return {
        'success': True,
        'year': target_year,
        'total_storylines': len(created_records),
        'applied_updates': applied_updates,
    }


def get_active_campaign_storylines(campaign_id: int, year: Optional[int] = None) -> List[Dict[str, Any]]:
    """Lấy danh sách các kịch bản đang hoạt động (kèm effects & ngữ cảnh tài chính CLB)."""
    campaign = db.session.get(Campaign, campaign_id)
    if not campaign:
        return []

    target_year = int(year) if year else campaign.current_year
    storylines = CampaignStoryline.query.filter_by(
        campaign_id=campaign.id, year=target_year
    ).order_by(CampaignStoryline.id.asc()).all()

    club_ids = [s.club_id for s in storylines if s.club_id]
    cs_map = {
        cs.club_id: cs
        for cs in CampaignClubState.query.filter(
            CampaignClubState.campaign_id == campaign.id,
            CampaignClubState.club_id.in_(club_ids),
        ).all()
    } if club_ids else {}

    out = []
    for s in storylines:
        d = s.to_dict()
        sc_def = SCENARIO_CATALOG.get(s.scenario_key, {})
        meta = d.get('metadata') or {}
        eff = meta.get('effects') or copy.deepcopy(sc_def.get('effects', {}))
        if not eff:
            eff = {
                'rating_delta': s.impact_value if s.target_type == 'rating' else 0,
                'form_delta': s.impact_value if s.target_type == 'form' else 0,
                'reserve_delta': 0,
                'salary_cap_delta': 0,
                'media_delta': 0,
                'owner_tier_delta': 0,
            }
        d['effects'] = eff
        d['category'] = meta.get('category') or sc_def.get('category', 'competition')
        if s.club:
            d['club_name'] = s.club.name
            d['club_short_code'] = s.club.short_code
            d['region_name'] = s.club.region.name if s.club.region else 'Quốc tế'
            d['region_slug'] = s.club.region.slug if s.club.region else 'pacific'
        if s.club_id and s.club_id in cs_map:
            d.update(_club_finance_summary_dict(cs_map[s.club_id]))
        out.append(d)
    return out


def delete_campaign_storyline(storyline_id: int) -> bool:
    """Xóa một kịch bản cụ thể (hoàn tác tác động nếu có)."""
    rec = db.session.get(CampaignStoryline, storyline_id)
    if not rec:
        return False
    if rec.club_id:
        cs = CampaignClubState.query.filter_by(campaign_id=rec.campaign_id, club_id=rec.club_id).first()
        if cs:
            try:
                applied = (json.loads(rec.metadata_json or '{}')).get('applied_deltas', {})
            except Exception:
                applied = {}
            if isinstance(applied, dict):
                if applied.get('story_rating'):
                    cs.story_rating = max(50, min(99, int(cs.story_rating or 80) - int(applied['story_rating'])))
                if applied.get('form_modifier'):
                    cs.form_modifier = max(-30, min(30, int(cs.form_modifier or 0) - int(applied['form_modifier'])))
                if applied.get('cash_reserve'):
                    cs.cash_reserve = max(-1500, min(12000, int(cs.cash_reserve or 900) - int(applied['cash_reserve'])))
                if applied.get('salary_cap'):
                    cap_floor = 750 if cs.is_partner else 450
                    cs.salary_cap = max(cap_floor, min(2600, int(cs.salary_cap or 1200) - int(applied['salary_cap'])))
                if applied.get('media_rating'):
                    cs.media_rating = max(30, min(99, int(cs.media_rating or 65) - int(applied['media_rating'])))
                if applied.get('owner_tier'):
                    new_tier = max(1, min(4, int(cs.owner_tier or 2) - int(applied['owner_tier'])))
                    cs.owner_tier = new_tier
                    cs.owner_archetype = get_owner_profile(new_tier)['archetype']
    db.session.delete(rec)
    db.session.commit()
    return True


def get_scenario_catalog() -> Dict[str, Any]:
    """Trả về toàn bộ danh mục 20 archetype kịch bản để phục vụ UI chọn lựa."""
    return SCENARIO_CATALOG
