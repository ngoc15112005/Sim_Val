"""Read-only Post-Tournament & Season Esports News Feed generator.

Strictly covers the 4 international tournaments (`master`/`major`, `gauntlet`,
`ewc`, `champion`) and Year-End Summary (`season_summary`). Every headline,
scoreline, player age, MVP/SVP count, and streak is derived verbatim from real
database records — zero mutation to simulation or Elo logic.
"""

from __future__ import annotations

import json
import random
from typing import Any, Dict, List, Optional

from config import format_usd, get_stage_prize_money
from models import (
    Campaign,
    CampaignClubState,
    CampaignMatchRecord,
    CampaignPlayer,
    CampaignPlayerEvent,
    CampaignStage,
    CampaignStagePlacement,
    Club,
    db,
)
from sqlalchemy.orm import joinedload


INTL_NEWS_KEYS = frozenset({"master", "major", "gauntlet", "ewc", "champion"})

_STAGE_TITLES = {
    "master": "VCT Masters",
    "major": "VCT Masters",
    "gauntlet": "VCT Gauntlet",
    "ewc": "Esports World Cup",
    "champion": "VALORANT Champions",
}


def _host_city_from_stage(stage: Optional[CampaignStage]) -> str:
    if not stage or not stage.stage_data:
        return ""
    try:
        d = json.loads(stage.stage_data)
        hc = d.get("host_city")
        if isinstance(hc, dict) and hc.get("city_name"):
            return str(hc["city_name"])
    except Exception:
        pass
    return ""


def _pick_variant(seed_str: str, options: List[str]) -> str:
    if not options:
        return ""
    rng = random.Random(seed_str)
    return rng.choice(options)


def build_international_tournament_news(
    campaign_id: int,
    stage_key: str,
    year: int,
    max_items: int = 6,
) -> Dict[str, Any]:
    """Generate deterministic Esports news headlines for one completed/played international event."""
    norm_sk = "master" if stage_key == "major" else stage_key
    if norm_sk not in INTL_NEWS_KEYS:
        return {"has_data": False, "items": [], "kicker": "", "heading": ""}

    match_keys = ("master", "major") if norm_sk == "master" else (norm_sk,)
    stage = (
        CampaignStage.query
        .filter(
            CampaignStage.campaign_id == campaign_id,
            CampaignStage.year == year,
            CampaignStage.stage_key.in_(match_keys),
        )
        .first()
    )
    if not stage:
        return {"has_data": False, "items": [], "kicker": "", "heading": ""}

    city = _host_city_from_stage(stage)
    tour_label = f"{_STAGE_TITLES.get(norm_sk, norm_sk.upper())}{(' ' + city) if city else ''} {year}"

    placements = (
        CampaignStagePlacement.query
        .filter(
            CampaignStagePlacement.campaign_id == campaign_id,
            CampaignStagePlacement.year == year,
            CampaignStagePlacement.stage_key.in_(match_keys),
        )
        .order_by(CampaignStagePlacement.rank.asc())
        .all()
    )
    matches = (
        CampaignMatchRecord.query
        .filter(
            CampaignMatchRecord.campaign_id == campaign_id,
            CampaignMatchRecord.year == year,
            CampaignMatchRecord.stage_key.in_(match_keys),
        )
        .order_by(CampaignMatchRecord.match_order.asc(), CampaignMatchRecord.id.asc())
        .all()
    )
    if not matches and not placements:
        return {"has_data": False, "items": [], "kicker": tour_label, "heading": ""}

    clubs_by_id = {c.id: c for c in Club.query.options(joinedload(Club.region)).all()}
    states_by_id = {cs.club_id: cs for cs in CampaignClubState.query.filter_by(campaign_id=campaign_id).all()}
    players_by_id = {p.id: p for p in CampaignPlayer.query.filter_by(campaign_id=campaign_id).all()}

    camp = db.session.get(Campaign, campaign_id)
    cur_year = int(camp.current_year or year) if camp else year

    items: List[Dict[str, Any]] = []
    champ_pl = next((p for p in placements if p.rank == 1), None)
    ru_pl = next((p for p in placements if p.rank == 2), None)

    # Identify Grand Final match (if present)
    gf_match = None
    for m in reversed(matches):
        rn = (m.round_name or "").lower()
        if "grand" in rn or "tổng" in rn or rn in ("gf", "grand_final"):
            gf_match = m
            break
    if gf_match is None and champ_pl and ru_pl:
        for m in reversed(matches):
            if {m.team_a_id, m.team_b_id} == {champ_pl.club_id, ru_pl.club_id}:
                gf_match = m
                break

    # 1. Headline: Champion & Grand Final
    if champ_pl:
        c_club = clubs_by_id.get(champ_pl.club_id)
        ru_club = clubs_by_id.get(ru_pl.club_id) if ru_pl else None
        c_name = c_club.name if c_club else f"Club #{champ_pl.club_id}"
        c_code = c_club.short_code if c_club else ""
        ru_name = ru_club.name if ru_club else ""
        prize_val = int(champ_pl.prize_money or get_stage_prize_money(norm_sk, 1) or 0)
        score_txt = ""
        gf_mvp_txt = ""
        if gf_match:
            w_sc = gf_match.score_a if gf_match.winner_id == gf_match.team_a_id else gf_match.score_b
            l_sc = gf_match.score_b if gf_match.winner_id == gf_match.team_a_id else gf_match.score_a
            score_txt = f" ({w_sc}-{l_sc})"
            if gf_match.mvp_ign:
                gf_mvp_txt = f" MVP Chung kết: {gf_match.mvp_ign}."

        h_tpl = _pick_variant(f"{campaign_id}:{norm_sk}:{year}:hl", [
            f"{c_name} đăng quang {tour_label} đầy thuyết phục!",
            f"Lịch sử gọi tên {c_name} tại {tour_label}!",
            f"{c_name} xưng vương {tour_label} sau màn trình diễn đỉnh cao!",
        ])
        sub = (
            f"Hạ gục {ru_name}{score_txt} ở Chung kết tổng để bỏ túi {format_usd(prize_val)} tiền thưởng.{gf_mvp_txt}"
            if ru_name
            else f"Lên ngôi tại {tour_label} và mang về {format_usd(prize_val)} tiền thưởng.{gf_mvp_txt}"
        )
        items.append({
            "tag": "TIÊU ĐIỂM CHÍNH",
            "icon": "👑",
            "color": "#fde047",
            "is_headline": True,
            "headline": h_tpl,
            "subtext": sub,
            "meta": tour_label,
            "club_id": c_club.id if c_club else None,
            "club_code": c_code,
            "player_id": gf_match.mvp_player_id if gf_match else None,
            "player_ign": gf_match.mvp_ign if gf_match else None,
        })

        # 2. First Intl Title / Defending Champion / Multi-Title Year
        prior_intl_wins = CampaignStagePlacement.query.filter(
            CampaignStagePlacement.campaign_id == campaign_id,
            CampaignStagePlacement.club_id == champ_pl.club_id,
            CampaignStagePlacement.stage_key.in_(tuple(INTL_NEWS_KEYS)),
            CampaignStagePlacement.rank == 1,
            db.or_(
                CampaignStagePlacement.year < year,
                db.and_(CampaignStagePlacement.year == year, CampaignStagePlacement.stage_key != norm_sk),
            ),
        ).all()
        same_year_intl = [p for p in prior_intl_wins if p.year == year]
        defended = any(p.year == year - 1 and (p.stage_key in match_keys) for p in prior_intl_wins)

        if defended:
            items.append({
                "tag": "TRIỀU ĐẠI THỐNG TRỊ",
                "icon": "🏰",
                "color": "#fbbf24",
                "is_headline": False,
                "headline": f"{c_name} bảo vệ thành công ngôi vương {_STAGE_TITLES.get(norm_sk, '')}!",
                "subtext": f"Hai năm liên tiếp ({year - 1}–{year}) không đối thủ nào lật đổ được {c_code} ở giải đấu này.",
                "meta": "Lịch sử VCT",
                "club_id": c_club.id if c_club else None,
                "club_code": c_code,
            })
        elif len(same_year_intl) >= 1:
            cnt_yr = len(same_year_intl) + 1
            items.append({
                "tag": "CÚ ĂN DANH HIỆU",
                "icon": "🔥",
                "color": "#fb923c",
                "is_headline": False,
                "headline": f"{c_name} cán mốc {cnt_yr} cúp Quốc tế trong riêng năm {year}!",
                "subtext": f"Đội tuyển {c_code} đang biến mùa giải {year} thành sân chơi riêng của mình.",
                "meta": f"{cnt_yr} cúp QT / {year}",
                "club_id": c_club.id if c_club else None,
                "club_code": c_code,
            })
        elif len(prior_intl_wins) == 0:
            items.append({
                "tag": "LẦN ĐẦU LÊN ĐỈNH",
                "icon": "✨",
                "color": "#4ade80",
                "is_headline": False,
                "headline": f"Giấc mơ thành sự thật: {c_name} có chiếc cúp Quốc tế đầu tiên!",
                "subtext": f"Khép lại hành trình đáng nhớ tại {tour_label}, {c_code} chính thức ghi tên lên bản đồ thế giới.",
                "meta": "Cột mốc mới",
                "club_id": c_club.id if c_club else None,
                "club_code": c_code,
            })

    # 3. Runner-up Heartbreak (if 2nd+ time losing a final in campaign)
    if ru_pl:
        ru_total_finals_lost = CampaignStagePlacement.query.filter(
            CampaignStagePlacement.campaign_id == campaign_id,
            CampaignStagePlacement.club_id == ru_pl.club_id,
            CampaignStagePlacement.rank == 2,
            CampaignStagePlacement.year <= year,
        ).count()
        if ru_total_finals_lost >= 2:
            ru_club = clubs_by_id.get(ru_pl.club_id)
            items.append({
                "tag": "NỖI ĐAU Á QUÂN",
                "icon": "💔",
                "color": "#94a3b8",
                "is_headline": False,
                "headline": f"{ru_club.name if ru_club else 'Á quân'} gục ngã ở chung kết lần thứ {ru_total_finals_lost}!",
                "subtext": f"Lại một lần nữa cách ngôi vương đúng một bước chân tại {tour_label}.",
                "meta": f"{ru_total_finals_lost}× Á quân",
                "club_id": ru_club.id if ru_club else None,
                "club_code": ru_club.short_code if ru_club else "",
            })

    # 4. Non-Partner Giant-Killer Upset
    if champ_pl and states_by_id.get(champ_pl.club_id) and not states_by_id[champ_pl.club_id].is_partner:
        cc = clubs_by_id.get(champ_pl.club_id)
        items.append({
            "tag": "ĐỊA CHẤN LỊCH SỬ",
            "icon": "⚡",
            "color": "#38bdf8",
            "is_headline": False,
            "headline": f"Cổ tích có thật: đội Non-Partner {cc.name if cc else ''} vô địch {tour_label}!",
            "subtext": "Đánh bật hàng loạt ông lớn Partner để viết nên câu chuyện kỳ diệu bậc nhất VCT.",
            "meta": "Non-Partner Champ",
            "club_id": cc.id if cc else None,
            "club_code": cc.short_code if cc else "",
        })
    else:
        for p in placements[:4]:
            st_p = states_by_id.get(p.club_id)
            if st_p and not st_p.is_partner:
                cc = clubs_by_id.get(p.club_id)
                items.append({
                    "tag": "NGỰA Ô THẾ GIỚI",
                    "icon": "🚀",
                    "color": "#38bdf8",
                    "is_headline": False,
                    "headline": f"Đội Non-Partner {cc.name if cc else ''} gây sốt khi cán đích Hạng {p.rank}!",
                    "subtext": f"Thành tích vượt ngoài mong đợi tại {tour_label} giúp {cc.short_code if cc else ''} thu hút mọi ánh nhìn.",
                    "meta": f"Top {p.rank}",
                    "club_id": cc.id if cc else None,
                    "club_code": cc.short_code if cc else "",
                })
                break

    # 5. Tournament MVP Leader & Wonderkid Angle
    mvp_cnt: Dict[int, int] = {}
    mvp_ign_map: Dict[int, str] = {}
    svp_cnt: Dict[int, int] = {}
    svp_ign_map: Dict[int, str] = {}
    for m in matches:
        if m.mvp_player_id:
            pid = int(m.mvp_player_id)
            mvp_cnt[pid] = mvp_cnt.get(pid, 0) + 1
            if m.mvp_ign:
                mvp_ign_map[pid] = m.mvp_ign
        if m.svp_player_id:
            pid = int(m.svp_player_id)
            svp_cnt[pid] = svp_cnt.get(pid, 0) + 1
            if m.svp_ign:
                svp_ign_map[pid] = m.svp_ign

    if mvp_cnt:
        top_mvp_pid = max(mvp_cnt, key=lambda pid: (mvp_cnt[pid], svp_cnt.get(pid, 0)))
        top_mvp_n = mvp_cnt[top_mvp_pid]
        pl = players_by_id.get(top_mvp_pid)
        ign = pl.ign if pl else mvp_ign_map.get(top_mvp_pid, f"#{top_mvp_pid}")
        pc = clubs_by_id.get(pl.club_id) if (pl and pl.club_id) else None
        age_then = None
        if pl and pl.age:
            ref_y = int(pl.retired_year or cur_year) if pl.status == "retired" else cur_year
            age_then = max(14, int(pl.age) - max(0, ref_y - year))
        is_kid = (age_then is not None and age_then <= 19)
        items.append({
            "tag": "THẦN ĐỒNG BÙNG NỔ" if is_kid else "SIÊU SAO CỦA GIẢI",
            "icon": "🌠" if is_kid else "⭐",
            "color": "#c084fc" if is_kid else "#fbbf24",
            "is_headline": False,
            "headline": f"{ign} ({f'{age_then}t' if age_then else 'MVP'}) càn quét {tour_label} với {top_mvp_n} Match MVP!",
            "subtext": f"Không ai bắn ổn định hơn {ign}{' trong màu áo ' + pc.short_code if pc else ''} xuyên suốt giải đấu.",
            "meta": f"{top_mvp_n} MVP",
            "player_id": top_mvp_pid,
            "player_ign": ign,
            "club_id": pc.id if pc else None,
            "club_code": pc.short_code if pc else "",
        })

    # 6. Hardest Carry in Defeat (Top SVP)
    if svp_cnt:
        top_svp_pid = max(svp_cnt, key=lambda pid: svp_cnt[pid])
        top_svp_n = svp_cnt[top_svp_pid]
        if top_svp_n >= 2:
            pl_s = players_by_id.get(top_svp_pid)
            ign_s = pl_s.ign if pl_s else svp_ign_map.get(top_svp_pid, f"#{top_svp_pid}")
            pc_s = clubs_by_id.get(pl_s.club_id) if (pl_s and pl_s.club_id) else None
            items.append({
                "tag": "NGƯỜI HÙNG CÔ ĐƠN",
                "icon": "🛡️",
                "color": "#a78bfa",
                "is_headline": False,
                "headline": f"Gánh team đến kiệt sức: {ign_s} nhận {top_svp_n} danh hiệu SVP!",
                "subtext": f"Dù đội không thể đi xa nhất, {ign_s} vẫn là điểm sáng lớn nhất phe bại trận tại {tour_label}.",
                "meta": f"{top_svp_n} SVP",
                "player_id": top_svp_pid,
                "player_ign": ign_s,
                "club_id": pc_s.id if pc_s else None,
                "club_code": pc_s.short_code if pc_s else "",
            })

    # 7. Regional Dominance in Top 4
    top4 = [p for p in placements if p.rank <= 4]
    if len(top4) >= 4:
        reg_cnt: Dict[str, int] = {}
        for p in top4:
            cc = clubs_by_id.get(p.club_id)
            rk = (cc.region.slug if (cc and cc.region) else "").upper()
            if rk:
                reg_cnt[rk] = reg_cnt.get(rk, 0) + 1
        if reg_cnt:
            best_r, cnt_r = max(reg_cnt.items(), key=lambda kv: kv[1])
            if cnt_r >= 2:
                items.append({
                    "tag": "THẾ LỰC KHU VỰC",
                    "icon": "🌐",
                    "color": "#34d399",
                    "is_headline": False,
                    "headline": f"{best_r} chiếm {cnt_r}/4 ghế Bán kết {tour_label}!",
                    "subtext": f"Thể hiện chiều sâu và sức mạnh vượt trội so với phần còn lại của thế giới tại {city or 'giải đấu'}.",
                    "meta": f"{cnt_r}/4 Top 4",
                })

    return {
        "has_data": len(items) > 0,
        "kicker": f"Bản Tin Sau Giải • {tour_label}",
        "heading": f"Điểm Tin Nóng {tour_label}",
        "stage_key": norm_sk,
        "year": year,
        "items": items[:max_items],
    }


def build_season_summary_news(summary_data: Dict[str, Any], campaign_id: int) -> Dict[str, Any]:
    """Build Year-End news digest for Hall of Fame (`season_summary.html`)."""
    yr = int(summary_data.get("year") or 2027)
    items: List[Dict[str, Any]] = []

    wc = summary_data.get("world_champion")
    ch_host = (summary_data.get("season_hosts") or {}).get("champion") or {}
    ch_city = ch_host.get("city_name") or ""
    if wc and isinstance(wc, dict):
        items.append({
            "tag": "VƯƠNG MIỆN THẾ GIỚI",
            "icon": "👑",
            "color": "#fde047",
            "is_headline": True,
            "headline": f"{wc.get('name')} khép lại mùa {yr} trên đỉnh thế giới tại VALORANT Champions{(' ' + ch_city) if ch_city else ''}!",
            "subtext": f"Chức vô địch danh giá nhất năm đưa {wc.get('short_code')} vào ngôi đền huyền thoại VCT.",
            "meta": f"Season {yr}",
            "club_id": wc.get("id"),
            "club_code": wc.get("short_code"),
        })

    # Club of the Year (#1 Global Elo)
    coty = summary_data.get("club_of_the_year") or {}
    coty_club = coty.get("club") if isinstance(coty, dict) else None
    if coty_club:
        items.append({
            "tag": "CLB CỦA NĂM",
            "icon": "🌟",
            "color": "#38bdf8",
            "is_headline": False,
            "headline": f"{coty_club.get('name')} đứng #1 VCT Global Elo cuối mùa ({coty.get('global_elo', 1500.0)} Elo)!",
            "subtext": f"Phong độ bền bỉ suốt năm {yr} giúp {coty_club.get('short_code')} dẫn đầu toàn cầu.",
            "meta": f"Match {coty.get('match_elo_delta', 0):+.1f}",
            "club_id": coty_club.get("id"),
            "club_code": coty_club.get("short_code"),
        })

    # Player of the Year (#1 HLTV-style)
    pa = summary_data.get("player_awards") or {}
    wt10 = pa.get("world_top_10") or []
    if wt10:
        poty = wt10[0]
        items.append({
            "tag": "TUYỂN THỦ SỐ 1 THẾ GIỚI",
            "icon": "🥇",
            "color": "#fbbf24",
            "is_headline": False,
            "headline": f"{poty.get('ign')} ({poty.get('club_code')}) giành giải Player of the Year {yr} (Rating {poty.get('rating_display')})!",
            "subtext": str(poty.get("highlight") or f"Thống trị với {poty.get('mvps', 0)} Match MVP và {poty.get('trophies', 0)} danh hiệu."),
            "meta": "#1 TG",
            "player_id": poty.get("player_id"),
            "player_ign": poty.get("ign"),
            "club_id": poty.get("club_id"),
            "club_code": poty.get("club_code"),
        })

    # Best Region
    br = summary_data.get("best_region") or {}
    if br.get("region_slug"):
        items.append({
            "tag": "KHU VỰC THỐNG TRỊ",
            "icon": "🌍",
            "color": "#4ade80",
            "is_headline": False,
            "headline": f"{str(br['region_slug']).upper()} là khu vực số 1 thế giới mùa {yr}!",
            "subtext": f"Đạt tổng chênh lệch +{br.get('total_elo_delta', 0)} Elo (TB {br.get('avg_elo', 1500.0)} Elo/đội).",
            "meta": f"Best Region {yr}",
        })

    # Notable retirement this year
    ret_ev = (
        CampaignPlayerEvent.query
        .filter_by(campaign_id=campaign_id, year=yr, event_type="retired")
        .order_by(CampaignPlayerEvent.id.desc())
        .all()
    )
    if ret_ev:
        names = []
        first_pid = None
        for ev in ret_ev[:3]:
            pl = db.session.get(CampaignPlayer, ev.player_id)
            if pl:
                names.append(f"{pl.ign} ({pl.age}t)")
                if first_pid is None:
                    first_pid = pl.id
        if names:
            items.append({
                "tag": "LỜI CHIA TAY ĐẤU TRƯỜNG",
                "icon": "🕊️",
                "color": "#fb7185",
                "is_headline": False,
                "headline": f"{len(ret_ev)} tuyển thủ nói lời giải nghệ sau mùa {yr}",
                "subtext": f"Gương mặt đáng chú ý: {', '.join(names)}.",
                "meta": f"Retired {yr}",
                "player_id": first_pid,
                "player_ign": names[0].split(" ")[0] if names else None,
            })

    return {
        "has_data": len(items) > 0,
        "kicker": f"Điểm Tin Tổng Kết Mùa Giải {yr}",
        "heading": f"Những Câu Chuyện Lớn Nhất VCT {yr}",
        "year": yr,
        "items": items[:6],
    }
