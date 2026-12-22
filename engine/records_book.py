"""Read-only All-Time Records Book computed strictly from live campaign DB tables.

Zero DB schema changes and zero mutation: derives Top 10 rankings across
Club Records, Player Records, and Rivalry / Head-to-Head Records directly from
CampaignStagePlacement, CampaignPlayerPlacement, CampaignPlayerTeamStint,
CampaignMatchRecord, CampaignPlayer, and archived `hof_year_*` player awards.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Tuple

from config import format_usd
from models import (
    Campaign,
    CampaignMatchRecord,
    CampaignPlayer,
    CampaignPlayerPlacement,
    CampaignPlayerTeamStint,
    CampaignStage,
    CampaignStagePlacement,
    Club,
    db,
)
from sqlalchemy.orm import joinedload


INTL_STAGE_KEYS = frozenset({"champion", "major", "master", "gauntlet", "ewc"})

STAGE_ORDER = {
    "open_qualifier": 1,
    "kickoff": 2,
    "major": 3,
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


def _club_meta(club: Optional[Club], fallback_id: Optional[int] = None) -> Dict[str, Any]:
    if not club:
        return {
            "club_id": fallback_id,
            "short_code": f"#{fallback_id}" if fallback_id else "—",
            "name": f"Club #{fallback_id}" if fallback_id else "—",
            "logo_url": "",
            "region_slug": "",
        }
    return {
        "club_id": club.id,
        "short_code": club.short_code,
        "name": club.name,
        "logo_url": club.logo_url or "",
        "region_slug": club.region.slug if club.region else "",
    }


def _player_meta(
    p: Optional[CampaignPlayer],
    club_by_id: Dict[int, Club],
    fallback_ign: str = "—",
    fallback_id: Optional[int] = None,
) -> Dict[str, Any]:
    if not p:
        return {
            "player_id": fallback_id,
            "ign": fallback_ign,
            "age": None,
            "is_igl": False,
            "is_flex": False,
            "primary_role": "",
            "status": "",
            "bonus_rating": None,
            "club_id": None,
            "club_code": "—",
            "club_logo_url": "",
            "region_slug": "",
        }
    c = club_by_id.get(p.club_id) if p.club_id else None
    return {
        "player_id": p.id,
        "ign": p.ign,
        "age": int(p.age or 0),
        "is_igl": bool(p.is_igl),
        "is_flex": bool(p.is_flex or p.primary_role == "Flex"),
        "primary_role": "Flex" if (p.is_flex or p.primary_role == "Flex") else (p.primary_role or ""),
        "status": p.status or "active",
        "bonus_rating": int(p.bonus_rating or 0),
        "club_id": c.id if c else None,
        "club_code": c.short_code if c else ("FA" if p.status == "free_agent" else "RET"),
        "club_logo_url": (c.logo_url or "") if c else "",
        "region_slug": (c.region.slug if (c and c.region) else (p.region_slug or "")),
    }


def _assign_ranks(rows: List[Dict[str, Any]], value_key: str = "sort_value", limit: int = 10) -> List[Dict[str, Any]]:
    trimmed = rows[:limit]
    prev_val = None
    cur_rank = 0
    for idx, r in enumerate(trimmed, start=1):
        val = r.get(value_key)
        if idx == 1 or val != prev_val:
            cur_rank = idx
            prev_val = val
        r["rank"] = cur_rank
        r["is_tied"] = (idx > 1 and val == trimmed[idx - 2].get(value_key))
    return trimmed


def _build_category(
    key: str,
    group: str,
    title: str,
    icon: str,
    color: str,
    subtitle: str,
    value_label: str,
    rows: List[Dict[str, Any]],
    limit: int = 10,
    entity_type: str = "club",
) -> Dict[str, Any]:
    ranked = _assign_ranks(rows, value_key="sort_value", limit=limit)
    return {
        "key": key,
        "group": group,
        "title": title,
        "icon": icon,
        "color": color,
        "subtitle": subtitle,
        "value_label": value_label,
        "entity_type": entity_type,
        "entries": ranked,
        "top3": ranked[:3],
        "has_data": len(ranked) > 0,
    }


def _is_final_match(round_name: Optional[str]) -> bool:
    if not round_name:
        return False
    rn = round_name.strip().lower()
    if rn in ("gf", "ubf", "lbf", "p2_gf", "grand_final", "upper_final", "mid_final"):
        return True
    if any(x in rn for x in ("semi", "bán kết", "quarter", "tứ kết", "third", "hạng 3", "lower_final", "lb_final", "lbf")):
        return False
    return ("grand" in rn) or ("chung kết" in rn) or ("final" in rn)


def compute_campaign_records_book(campaign_id: int, limit: int = 10) -> Dict[str, Any]:
    """Compute complete All-Time Records Book (Top `limit` per category, default 10)."""
    camp = db.session.get(Campaign, campaign_id)
    if not camp:
        return {"has_data": False, "campaign_id": campaign_id, "groups": [], "categories": {}, "total_categories": 0}

    cur_year = int(camp.current_year or 2027)
    clubs = Club.query.options(joinedload(Club.region)).all()
    club_by_id: Dict[int, Club] = {c.id: c for c in clubs}

    players = CampaignPlayer.query.filter_by(campaign_id=campaign_id).all()
    player_by_id: Dict[int, CampaignPlayer] = {p.id: p for p in players}

    c_placements = CampaignStagePlacement.query.filter_by(campaign_id=campaign_id).all()
    p_placements = CampaignPlayerPlacement.query.filter_by(campaign_id=campaign_id).all()
    stints = CampaignPlayerTeamStint.query.filter_by(campaign_id=campaign_id).all()
    matches = CampaignMatchRecord.query.filter_by(campaign_id=campaign_id).all()

    # ─────────────────────────────────────────────────────────────────────────
    # A. CLUB RECORDS (8 categories)
    # ─────────────────────────────────────────────────────────────────────────
    club_agg: Dict[int, Dict[str, Any]] = {}
    club_season_agg: Dict[Tuple[int, int], Dict[str, Any]] = {}

    for cp in c_placements:
        cid = cp.club_id
        b = club_agg.setdefault(cid, {
            "total_titles": 0, "intl_titles": 0, "ch_t": 0, "ms_t": 0, "gnt_t": 0, "ewc_t": 0, "reg_t": 0,
            "runners_up": 0, "prize": 0, "wins": 0, "losses": 0,
            "peak_elo": 0.0, "peak_elo_tour": "", "peak_elo_year": 0, "peak_elo_stage": "", "peak_elo_reg": "",
        })
        w = int(cp.matches_won or 0)
        l = int(cp.matches_lost or 0)
        pm = int(cp.prize_money or 0)
        b["wins"] += w
        b["losses"] += l
        b["prize"] += pm
        is_intl = cp.stage_key in INTL_STAGE_KEYS
        if cp.rank == 1:
            b["total_titles"] += 1
            if is_intl:
                b["intl_titles"] += 1
            if cp.stage_key == "champion":
                b["ch_t"] += 1
            elif cp.stage_key in ("major", "master"):
                b["ms_t"] += 1
            elif cp.stage_key == "gauntlet":
                b["gnt_t"] += 1
            elif cp.stage_key == "ewc":
                b["ewc_t"] += 1
            elif cp.stage_key in ("kickoff", "stage1", "stage2"):
                b["reg_t"] += 1
        elif cp.rank == 2:
            b["runners_up"] += 1

        elo_snap = float(cp.power_score_snapshot or 0.0)
        if elo_snap > b["peak_elo"]:
            b["peak_elo"] = elo_snap
            b["peak_elo_tour"] = cp.tournament_name
            b["peak_elo_year"] = int(cp.year or cur_year)
            b["peak_elo_stage"] = cp.stage_key
            b["peak_elo_reg"] = cp.region_slug or ""

        sb = club_season_agg.setdefault((int(cp.year or cur_year), cid), {
            "year": int(cp.year or cur_year), "club_id": cid, "titles": 0, "intl_titles": 0,
            "wins": 0, "losses": 0, "prize": 0,
        })
        sb["wins"] += w
        sb["losses"] += l
        sb["prize"] += pm
        if cp.rank == 1:
            sb["titles"] += 1
            if is_intl:
                sb["intl_titles"] += 1

    # 1. Club total titles
    rows_c_titles = []
    for cid, b in club_agg.items():
        if b["total_titles"] <= 0:
            continue
        rows_c_titles.append({
            **_club_meta(club_by_id.get(cid), cid),
            "sort_value": b["total_titles"],
            "tie_key": (b["total_titles"], b["intl_titles"], b["ch_t"], b["prize"], -cid),
            "value_display": f"{b['total_titles']} cúp",
            "detail": f"{b['ch_t']} Ch · {b['ms_t']} Mas · {b['gnt_t']} Gnt · {b['ewc_t']} EWC · {b['reg_t']} KV",
        })
    rows_c_titles.sort(key=lambda r: r["tie_key"], reverse=True)

    # 2. Club international titles
    rows_c_intl = []
    for cid, b in club_agg.items():
        if b["intl_titles"] <= 0:
            continue
        rows_c_intl.append({
            **_club_meta(club_by_id.get(cid), cid),
            "sort_value": b["intl_titles"],
            "tie_key": (b["intl_titles"], b["ch_t"], b["ms_t"], b["prize"], -cid),
            "value_display": f"{b['intl_titles']} cúp QT",
            "detail": f"{b['ch_t']} Champions · {b['ms_t']} Masters · {b['gnt_t']} Gauntlet · {b['ewc_t']} EWC",
        })
    rows_c_intl.sort(key=lambda r: r["tie_key"], reverse=True)

    # 3. Club runners-up ("Vua Á Quân")
    rows_c_ru = []
    for cid, b in club_agg.items():
        if b["runners_up"] <= 0:
            continue
        finals = b["total_titles"] + b["runners_up"]
        conv = round((b["total_titles"] / finals) * 100.0, 1) if finals > 0 else 0.0
        rows_c_ru.append({
            **_club_meta(club_by_id.get(cid), cid),
            "sort_value": b["runners_up"],
            "tie_key": (b["runners_up"], -b["total_titles"], finals, -cid),
            "value_display": f"{b['runners_up']} lần Á quân",
            "detail": f"Chung kết: {b['total_titles']}/{finals} thắng ({conv:.1f}%)",
        })
    rows_c_ru.sort(key=lambda r: r["tie_key"], reverse=True)

    # 4. Club prize money
    rows_c_prize = []
    for cid, b in club_agg.items():
        if b["prize"] <= 0:
            continue
        rows_c_prize.append({
            **_club_meta(club_by_id.get(cid), cid),
            "sort_value": b["prize"],
            "tie_key": (b["prize"], b["total_titles"], -cid),
            "value_display": format_usd(b["prize"]),
            "detail": f"{b['total_titles']} cúp · {b['wins']}W-{b['losses']}L",
        })
    rows_c_prize.sort(key=lambda r: r["tie_key"], reverse=True)

    # 5. Club win rate (min 10 matches)
    rows_c_wr = []
    for cid, b in club_agg.items():
        tot = b["wins"] + b["losses"]
        if tot < 10:
            continue
        wr = round((b["wins"] / tot) * 100.0, 1)
        rows_c_wr.append({
            **_club_meta(club_by_id.get(cid), cid),
            "sort_value": wr,
            "tie_key": (wr, tot, b["wins"], -cid),
            "value_display": f"{wr:.1f}%",
            "detail": f"{b['wins']}W - {b['losses']}L ({tot} trận)",
        })
    rows_c_wr.sort(key=lambda r: r["tie_key"], reverse=True)

    # 6. Longest club win streak from CampaignMatchRecord
    sorted_matches = sorted(
        matches,
        key=lambda m: (int(m.year or 0), STAGE_ORDER.get(m.stage_key, 99), int(m.match_order or 0), int(m.id or 0)),
    )
    cur_streak: Dict[int, Dict[str, Any]] = {}
    best_streak: Dict[int, Dict[str, Any]] = {}
    for m in sorted_matches:
        if not m.winner_id:
            continue
        loser_id = m.team_b_id if m.winner_id == m.team_a_id else m.team_a_id
        # Extend winner
        cs = cur_streak.get(m.winner_id)
        if not cs:
            cs = {"len": 0, "start_tour": m.stage_name, "start_year": m.year, "end_tour": m.stage_name, "end_year": m.year}
            cur_streak[m.winner_id] = cs
        cs["len"] += 1
        cs["end_tour"] = m.stage_name
        cs["end_year"] = m.year
        prev_best = best_streak.get(m.winner_id)
        if not prev_best or cs["len"] > prev_best["len"]:
            best_streak[m.winner_id] = dict(cs)
        # Reset loser
        if loser_id in cur_streak:
            cur_streak[loser_id] = {"len": 0, "start_tour": "", "start_year": 0, "end_tour": "", "end_year": 0}
            del cur_streak[loser_id]

    rows_c_streak = []
    for cid, bs in best_streak.items():
        if bs["len"] < 2:
            continue
        rows_c_streak.append({
            **_club_meta(club_by_id.get(cid), cid),
            "sort_value": bs["len"],
            "tie_key": (bs["len"], bs["end_year"], -cid),
            "value_display": f"{bs['len']} trận thắng liền",
            "detail": f"{bs['start_tour']} ({bs['start_year']}) → {bs['end_tour']} ({bs['end_year']})",
        })
    rows_c_streak.sort(key=lambda r: r["tie_key"], reverse=True)

    # 7. Peak Global Elo Snapshot
    rows_c_elo = []
    for cid, b in club_agg.items():
        if b["peak_elo"] <= 0:
            continue
        elo_val = round(b["peak_elo"], 1)
        rows_c_elo.append({
            **_club_meta(club_by_id.get(cid), cid),
            "sort_value": elo_val,
            "tie_key": (elo_val, b["peak_elo_year"], -cid),
            "value_display": f"{elo_val:.1f} Elo",
            "detail": f"Tại {b['peak_elo_tour']} ({b['peak_elo_year']})",
            "stage_key": b["peak_elo_stage"],
            "year": b["peak_elo_year"],
            "region_slug_target": b["peak_elo_reg"],
        })
    rows_c_elo.sort(key=lambda r: r["tie_key"], reverse=True)

    # 8. Best Single Season by a Club
    rows_c_season = []
    for (yr, cid), sb in club_season_agg.items():
        tot = sb["wins"] + sb["losses"]
        if sb["titles"] <= 0 and tot < 5:
            continue
        wr = round((sb["wins"] / tot) * 100.0, 1) if tot > 0 else 0.0
        score = sb["titles"] * 1000 + sb["intl_titles"] * 500 + wr
        rows_c_season.append({
            **_club_meta(club_by_id.get(cid), cid),
            "year": yr,
            "sort_value": round(score, 1),
            "tie_key": (sb["titles"], sb["intl_titles"], wr, sb["prize"], yr, -cid),
            "value_display": f"{sb['titles']} cúp ({yr})",
            "detail": f"{sb['intl_titles']} QT · {sb['wins']}W-{sb['losses']}L ({wr:.1f}%) · {format_usd(sb['prize'])}",
        })
    rows_c_season.sort(key=lambda r: r["tie_key"], reverse=True)

    # ─────────────────────────────────────────────────────────────────────────
    # B. PLAYER RECORDS (9 categories)
    # ─────────────────────────────────────────────────────────────────────────
    p_agg: Dict[int, Dict[str, Any]] = {}
    mvp_counts: Dict[int, int] = {}
    mvp_ign_fallback: Dict[int, str] = {}
    svp_counts: Dict[int, int] = {}
    svp_ign_fallback: Dict[int, str] = {}

    for m in matches:
        if m.mvp_player_id:
            pid = int(m.mvp_player_id)
            mvp_counts[pid] = mvp_counts.get(pid, 0) + 1
            if m.mvp_ign:
                mvp_ign_fallback[pid] = m.mvp_ign
        if m.svp_player_id:
            pid = int(m.svp_player_id)
            svp_counts[pid] = svp_counts.get(pid, 0) + 1
            if m.svp_ign:
                svp_ign_fallback[pid] = m.svp_ign

    youngest_intl_best: Dict[int, Tuple[int, CampaignPlayerPlacement]] = {}
    for pp in p_placements:
        pid = pp.player_id
        b = p_agg.setdefault(pid, {
            "total_titles": 0, "intl_titles": 0, "ch_t": 0, "ms_t": 0, "gnt_t": 0, "ewc_t": 0, "reg_t": 0,
            "prize": 0, "wins": 0, "losses": 0,
        })
        if pp.roster_slot == "starter":
            b["wins"] += int(pp.matches_won or 0)
            b["losses"] += int(pp.matches_lost or 0)
            b["prize"] += int(pp.player_prize_share or 0)
            is_intl = pp.stage_key in INTL_STAGE_KEYS
            if pp.rank == 1:
                b["total_titles"] += 1
                if is_intl:
                    b["intl_titles"] += 1
                    pl_obj = player_by_id.get(pid)
                    if pl_obj and pl_obj.age:
                        ref_yr = int(pl_obj.retired_year or cur_year) if pl_obj.status == "retired" else cur_year
                        age_then = max(14, int(pl_obj.age) - max(0, ref_yr - int(pp.year or ref_yr)))
                        prev = youngest_intl_best.get(pid)
                        if not prev or (age_then, int(pp.year or 9999)) < (prev[0], int(prev[1].year or 9999)):
                            youngest_intl_best[pid] = (age_then, pp)
                if pp.stage_key == "champion":
                    b["ch_t"] += 1
                elif pp.stage_key in ("major", "master"):
                    b["ms_t"] += 1
                elif pp.stage_key == "gauntlet":
                    b["gnt_t"] += 1
                elif pp.stage_key == "ewc":
                    b["ewc_t"] += 1
                elif pp.stage_key in ("kickoff", "stage1", "stage2"):
                    b["reg_t"] += 1

    # 9. Player total titles
    rows_p_titles = []
    for pid, b in p_agg.items():
        if b["total_titles"] <= 0:
            continue
        rows_p_titles.append({
            **_player_meta(player_by_id.get(pid), club_by_id, fallback_id=pid),
            "sort_value": b["total_titles"],
            "tie_key": (b["total_titles"], b["intl_titles"], b["ch_t"], b["prize"], -pid),
            "value_display": f"{b['total_titles']} cúp",
            "detail": f"{b['ch_t']} Ch · {b['ms_t']} Mas · {b['gnt_t']} Gnt · {b['ewc_t']} EWC · {b['reg_t']} KV",
        })
    rows_p_titles.sort(key=lambda r: r["tie_key"], reverse=True)

    # 10. Player international titles
    rows_p_intl = []
    for pid, b in p_agg.items():
        if b["intl_titles"] <= 0:
            continue
        rows_p_intl.append({
            **_player_meta(player_by_id.get(pid), club_by_id, fallback_id=pid),
            "sort_value": b["intl_titles"],
            "tie_key": (b["intl_titles"], b["ch_t"], b["ms_t"], b["prize"], -pid),
            "value_display": f"{b['intl_titles']} cúp QT",
            "detail": f"{b['ch_t']} Champions · {b['ms_t']} Masters · {b['gnt_t']} Gauntlet · {b['ewc_t']} EWC",
        })
    rows_p_intl.sort(key=lambda r: r["tie_key"], reverse=True)

    # 11. Match MVP king
    rows_p_mvp = []
    for pid, cnt in mvp_counts.items():
        rows_p_mvp.append({
            **_player_meta(player_by_id.get(pid), club_by_id, fallback_ign=mvp_ign_fallback.get(pid, f"#{pid}"), fallback_id=pid),
            "sort_value": cnt,
            "tie_key": (cnt, svp_counts.get(pid, 0), p_agg.get(pid, {}).get("total_titles", 0), -pid),
            "value_display": f"{cnt} MVP",
            "detail": f"{svp_counts.get(pid, 0)} SVP · {p_agg.get(pid, {}).get('total_titles', 0)} cúp",
        })
    rows_p_mvp.sort(key=lambda r: r["tie_key"], reverse=True)

    # 12. SVP king (hardest carry in defeats)
    rows_p_svp = []
    for pid, cnt in svp_counts.items():
        rows_p_svp.append({
            **_player_meta(player_by_id.get(pid), club_by_id, fallback_ign=svp_ign_fallback.get(pid, f"#{pid}"), fallback_id=pid),
            "sort_value": cnt,
            "tie_key": (cnt, mvp_counts.get(pid, 0), -pid),
            "value_display": f"{cnt} SVP",
            "detail": f"{mvp_counts.get(pid, 0)} Match MVP",
        })
    rows_p_svp.sort(key=lambda r: r["tie_key"], reverse=True)

    # 13. Youngest international champion
    rows_p_young = []
    for pid, (age_then, pp) in youngest_intl_best.items():
        rows_p_young.append({
            **_player_meta(player_by_id.get(pid), club_by_id, fallback_id=pid),
            "sort_value": -age_then,  # lower age ranks higher
            "tie_key": (-age_then, -(int(pp.year or 9999)), -pid),
            "value_display": f"{age_then} tuổi",
            "detail": f"{pp.tournament_name} ({pp.year}) · {pp.club_code_snapshot}",
        })
    rows_p_young.sort(key=lambda r: r["tie_key"], reverse=True)

    # 14. Oldest active player
    rows_p_old = []
    for p in players:
        if p.status != "active":
            continue
        rows_p_old.append({
            **_player_meta(p, club_by_id),
            "sort_value": int(p.age or 0),
            "tie_key": (int(p.age or 0), 1 if p.is_igl else 0, int(p.seasons_played or 0), -p.id),
            "value_display": f"{int(p.age or 0)} tuổi",
            "detail": f"{'🎖️ IGL' if p.is_igl else 'Non-IGL'} · {int(p.seasons_played or 0)} mùa · Bonus +{int(p.bonus_rating or 0)}",
        })
    rows_p_old.sort(key=lambda r: r["tie_key"], reverse=True)

    # 15. Player prize winnings
    rows_p_prize = []
    for pid, b in p_agg.items():
        if b["prize"] <= 0:
            continue
        rows_p_prize.append({
            **_player_meta(player_by_id.get(pid), club_by_id, fallback_id=pid),
            "sort_value": b["prize"],
            "tie_key": (b["prize"], b["total_titles"], -pid),
            "value_display": format_usd(b["prize"]),
            "detail": f"{b['total_titles']} cúp · {b['wins']}W-{b['losses']}L",
        })
    rows_p_prize.sort(key=lambda r: r["tie_key"], reverse=True)

    # 16. Highest salary contract in history (current active or stint signing)
    best_sal_by_pid: Dict[int, Dict[str, Any]] = {}
    for p in players:
        if p.status == "active" and int(p.salary or 0) > 0:
            c = club_by_id.get(p.club_id) if p.club_id else None
            best_sal_by_pid[p.id] = {
                "salary": int(p.salary or 0),
                "years": int(p.contract_years or 1),
                "buyout": int(p.buyout_fee or 0),
                "club_code": c.short_code if c else "—",
                "year": int(p.contract_start_year or cur_year),
            }
    for st in stints:
        sal_s = int(st.salary_at_signing or 0)
        if sal_s <= 0:
            continue
        prev = best_sal_by_pid.get(st.player_id)
        if not prev or sal_s > prev["salary"]:
            best_sal_by_pid[st.player_id] = {
                "salary": sal_s,
                "years": int(st.contract_years or 1),
                "buyout": int(st.buyout_fee or 0),
                "club_code": st.club_code_snapshot,
                "year": int(st.joined_year or cur_year),
            }
    rows_p_salary = []
    for pid, info in best_sal_by_pid.items():
        rows_p_salary.append({
            **_player_meta(player_by_id.get(pid), club_by_id, fallback_id=pid),
            "sort_value": info["salary"],
            "tie_key": (info["salary"], info["buyout"], info["years"], -pid),
            "value_display": f"${info['salary']}K/năm",
            "detail": f"{info['club_code']} · HĐ {info['years']}n ({info['year']}) · Buyout ${info['buyout']}K",
        })
    rows_p_salary.sort(key=lambda r: r["tie_key"], reverse=True)

    # 17. Most loyal player (longest single stint in seasons)
    best_loyal: Dict[int, Tuple[int, CampaignPlayerTeamStint]] = {}
    for st in stints:
        end_y = cur_year if st.is_current else int(st.left_year or st.joined_year)
        if not st.is_current and player_by_id.get(st.player_id) and player_by_id[st.player_id].status == "retired":
            end_y = int(st.left_year or player_by_id[st.player_id].retired_year or end_y)
        yrs = max(1, end_y - int(st.joined_year or end_y) + 1)
        prev = best_loyal.get(st.player_id)
        if not prev or yrs > prev[0]:
            best_loyal[st.player_id] = (yrs, st)
    rows_p_loyal = []
    for pid, (yrs, st) in best_loyal.items():
        end_txt = "Hiện tại" if st.is_current else str(st.left_year or st.joined_year)
        rows_p_loyal.append({
            **_player_meta(player_by_id.get(pid), club_by_id, fallback_id=pid),
            "sort_value": yrs,
            "tie_key": (yrs, 1 if st.is_current else 0, -int(st.joined_year or 9999), -pid),
            "value_display": f"{yrs} mùa",
            "detail": f"{st.club_code_snapshot} ({st.joined_year}–{end_txt})",
        })
    rows_p_loyal.sort(key=lambda r: r["tie_key"], reverse=True)

    # 18. Year-End World Top 10 Award King (from archived hof_year_*)
    hof_stages = CampaignStage.query.filter(
        CampaignStage.campaign_id == campaign_id,
        CampaignStage.stage_key.like("hof_year_%"),
    ).all()
    aw_agg: Dict[int, Dict[str, Any]] = {}
    for hs in hof_stages:
        if not hs.stage_data:
            continue
        try:
            pa = json.loads(hs.stage_data).get("player_awards") or {}
        except Exception:
            continue
        for item in pa.get("world_top_10") or []:
            pid_raw = item.get("player_id")
            if pid_raw is None:
                continue
            pid = int(pid_raw)
            rk = int(item.get("rank") or 99)
            ab = aw_agg.setdefault(pid, {"top10": 0, "poty": 0, "top3": 0, "years": []})
            ab["top10"] += 1
            if rk == 1:
                ab["poty"] += 1
            if rk <= 3:
                ab["top3"] += 1
            ab["years"].append(f"#{rk} ({hs.year})")

    rows_p_awards = []
    for pid, ab in aw_agg.items():
        score = ab["top10"] * 10 + ab["poty"] * 5 + ab["top3"] * 2
        rows_p_awards.append({
            **_player_meta(player_by_id.get(pid), club_by_id, fallback_id=pid),
            "sort_value": ab["top10"],
            "tie_key": (ab["top10"], ab["poty"], ab["top3"], score, -pid),
            "value_display": f"{ab['top10']} lần Top 10",
            "detail": f"{ab['poty']}× #1 TG · {', '.join(ab['years'][:3])}",
        })
    rows_p_awards.sort(key=lambda r: r["tie_key"], reverse=True)

    # ─────────────────────────────────────────────────────────────────────────
    # C. RIVALRIES & MATCHUP RECORDS (2 categories)
    # ─────────────────────────────────────────────────────────────────────────
    pair_agg: Dict[Tuple[int, int], Dict[str, Any]] = {}
    for m in matches:
        pl, ph = int(m.pair_low_id), int(m.pair_high_id)
        pb = pair_agg.setdefault((pl, ph), {"total": 0, "wins_low": 0, "wins_high": 0, "finals": 0, "intl": 0})
        pb["total"] += 1
        if m.winner_id == pl:
            pb["wins_low"] += 1
        elif m.winner_id == ph:
            pb["wins_high"] += 1
        if _is_final_match(m.round_name):
            pb["finals"] += 1
        if m.stage_key in INTL_STAGE_KEYS:
            pb["intl"] += 1

    rows_r_total = []
    rows_r_finals = []
    for (pl, ph), pb in pair_agg.items():
        cl = club_by_id.get(pl)
        ch = club_by_id.get(ph)
        base = {
            "pair_low": _club_meta(cl, pl),
            "pair_high": _club_meta(ch, ph),
            "club_id": pl,
            "opponent_id": ph,
            "short_code": f"{cl.short_code if cl else pl} vs {ch.short_code if ch else ph}",
            "name": f"{cl.name if cl else pl} vs {ch.name if ch else ph}",
            "logo_url": (cl.logo_url or "") if cl else "",
            "opponent_logo_url": (ch.logo_url or "") if ch else "",
        }
        if pb["total"] >= 2:
            rows_r_total.append({
                **base,
                "sort_value": pb["total"],
                "tie_key": (pb["total"], pb["finals"], pb["intl"], -pl, -ph),
                "value_display": f"{pb['total']} trận",
                "detail": f"Tỉ số đối đầu: {pb['wins_low']} - {pb['wins_high']} ({pb['intl']} trận QT · {pb['finals']} CK)",
            })
        if pb["finals"] >= 1:
            rows_r_finals.append({
                **base,
                "sort_value": pb["finals"],
                "tie_key": (pb["finals"], pb["intl"], pb["total"], -pl, -ph),
                "value_display": f"{pb['finals']} trận CK",
                "detail": f"Tổng gặp: {pb['total']} trận ({pb['wins_low']} - {pb['wins_high']})",
            })
    rows_r_total.sort(key=lambda r: r["tie_key"], reverse=True)
    rows_r_finals.sort(key=lambda r: r["tie_key"], reverse=True)

    categories_list = [
        # Clubs
        _build_category("club_titles", "clubs", "Ông Vua Danh Hiệu (CLB)", "🏆", "#fbbf24", "Tổng cúp chính thức toàn chiến dịch", "Cúp", rows_c_titles, limit, "club"),
        _build_category("club_intl_titles", "clubs", "Đế Chế Quốc Tế (CLB)", "👑", "#fde047", "Vô địch Champions, Masters, Gauntlet & EWC", "Cúp QT", rows_c_intl, limit, "club"),
        _build_category("club_win_streak", "clubs", "Chuỗi Thắng Dài Nhất", "🔥", "#f87171", "Số trận thắng liên tiếp mọi giải đấu", "Chuỗi", rows_c_streak, limit, "club"),
        _build_category("club_prize", "clubs", "Vua Tiền Thưởng CLB", "💰", "#34d399", "Tổng tiền thưởng tích lũy", "Tiền thưởng", rows_c_prize, limit, "club"),
        _build_category("club_winrate", "clubs", "Tỷ Lệ Thắng Cao Nhất", "📈", "#38bdf8", "Tối thiểu 10 trận đã đấu", "Winrate", rows_c_wr, limit, "club"),
        _build_category("club_peak_elo", "clubs", "Elo Đỉnh Cao Lịch Sử", "⚡", "#c084fc", "Điểm VCT Global Elo cao nhất từng chạm mốc", "Peak Elo", rows_c_elo, limit, "club"),
        _build_category("club_runners_up", "clubs", "Vua Á Quân", "🥈", "#cbd5e1", "Nhiều lần về nhì tại các giải chính thức", "Á quân", rows_c_ru, limit, "club"),
        _build_category("club_best_season", "clubs", "Mùa Giải Rực Rỡ Nhất", "🌟", "#fb923c", "1 mùa bùng nổ cúp & tỷ lệ thắng", "Mùa", rows_c_season, limit, "club"),
        # Players
        _build_category("player_titles", "players", "Nhiều Danh Hiệu Nhất (Tuyển Thủ)", "🏆", "#fbbf24", "Chỉ tính cúp khi là Starter", "Cúp", rows_p_titles, limit, "player"),
        _build_category("player_intl_titles", "players", "Huyền Thoại Quốc Tế (Tuyển Thủ)", "🌍", "#fde047", "Tổng cúp quốc tế khi đá chính", "Cúp QT", rows_p_intl, limit, "player"),
        _build_category("player_mvp", "players", "Ông Vua Match MVP", "⭐", "#fbbf24", "Nhiều lần hay nhất trận đấu nhất", "MVP", rows_p_mvp, limit, "player"),
        _build_category("player_svp", "players", "Vua Gánh Team Bại Trận (SVP)", "🛡️", "#a78bfa", "Nhiều lần tỏa sáng nhất phe thua", "SVP", rows_p_svp, limit, "player"),
        _build_category("player_youngest_champ", "players", "Vô Địch Quốc Tế Trẻ Nhất", "🌠", "#38bdf8", "Độ tuổi ngay tại năm nâng cúp QT", "Tuổi", rows_p_young, limit, "player"),
        _build_category("player_oldest_active", "players", "Lão Tướng Bền Bỉ Nhất", "🕰️", "#cbd5e1", "Tuyển thủ lớn tuổi nhất còn đang thi đấu", "Tuổi", rows_p_old, limit, "player"),
        _build_category("player_prize", "players", "Vua Tiền Thưởng Cá Nhân", "💸", "#34d399", "Ước tính phần thưởng Starter", "Tiền thưởng", rows_p_prize, limit, "player"),
        _build_category("player_salary", "players", "Hợp Đồng Đắt Giá Nhất", "💎", "#f472b6", "Lương cao nhất lịch sử chiến dịch", "Lương/năm", rows_p_salary, limit, "player"),
        _build_category("player_loyal", "players", "Biểu Tượng Trung Thành", "🤝", "#4ade80", "Gắn bó 1 CLB liên tục nhiều mùa nhất", "Số mùa", rows_p_loyal, limit, "player"),
        _build_category("player_year_awards", "players", "Vua Giải Thưởng Năm (Top 10 TG)", "🥇", "#fde047", "Số lần góp mặt bảng vàng Top 10 Thế giới", "Lần", rows_p_awards, limit, "player"),
        # Rivalries
        _build_category("rivalry_most_played", "rivalries", "Kỳ Phùng Địch Thủ", "⚔️", "#fb7185", "Những cặp đấu chạm trán nhiều trận nhất", "Số trận", rows_r_total, limit, "rivalry"),
        _build_category("rivalry_most_finals", "rivalries", "Duyên Nợ Chung Kết", "🔥", "#f59e0b", "Những cặp đấu gặp nhau nhiều trận chung kết nhất", "Chung kết", rows_r_finals, limit, "rivalry"),
    ]

    groups = [
        {"key": "clubs", "title": "Kỷ Lục Câu Lạc Bộ", "icon": "🛡️", "categories": [c for c in categories_list if c["group"] == "clubs"]},
        {"key": "players", "title": "Kỷ Lục Tuyển Thủ", "icon": "🎮", "categories": [c for c in categories_list if c["group"] == "players"]},
        {"key": "rivalries", "title": "Kỳ Phùng Địch Thủ & Đối Đầu", "icon": "⚔️", "categories": [c for c in categories_list if c["group"] == "rivalries"]},
    ]

    has_any = any(c["has_data"] for c in categories_list)
    return {
        "has_data": has_any,
        "campaign_id": campaign_id,
        "campaign_name": camp.name,
        "current_year": cur_year,
        "limit": limit,
        "total_categories": len(categories_list),
        "total_matches_indexed": len(matches),
        "groups": groups,
        "categories": {c["key"]: c for c in categories_list},
    }
