"""Exact mathematical clinching & elimination tracker for domestic/qualifier stages.

Computes which teams have *already mathematically locked* berths into upcoming
stages/tournaments (Playoffs, Stage retention, VCT Masters, VCT Gauntlet, EWC,
VALORANT Champions) — even while the current domestic stage is still in progress.

Zero false positives policy:
- Bracket clinching triggers only when a team wins a match whose worst-case final
  placement guarantees the target berth.
- Group-stage clinching (6-team single round robin, Top 4 advance) uses exact
  combinatorial feasibility over the remaining unplayed matches, accounting for
  worst-case tie-breaking (strictly fewer than 4 rivals can finish >= target).
"""

from __future__ import annotations

from itertools import combinations
from typing import Any, Dict, List, Optional, Tuple


ALL_REGIONS: Tuple[str, ...] = ("pacific", "americas", "emea", "china")

CLINCH_STAGE_KEYS = frozenset({
    "open_qualifier",
    "oq_stage1",
    "oq_stage2",
    "kickoff",
    "stage1",
    "ewc_qualifier",
    "stage2",
})


def _host_city(season_hosts: Optional[Dict[str, Any]], key: str, default: str) -> str:
    if not season_hosts:
        return default
    h = season_hosts.get(key)
    if isinstance(h, dict) and h.get("city_name"):
        return str(h["city_name"])
    return default


def _tid(team: Optional[Dict[str, Any]]) -> Optional[int]:
    if not team or not isinstance(team, dict):
        return None
    raw = team.get("id") if team.get("id") is not None else team.get("club_id")
    if raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _tinfo(team: Optional[Dict[str, Any]], fallback_id: Optional[int] = None) -> Dict[str, Any]:
    t = team if isinstance(team, dict) else {}
    cid = _tid(t)
    if cid is None:
        cid = fallback_id
    return {
        "club_id": cid,
        "short_code": t.get("short_code") or t.get("code") or (f"#{cid}" if cid else "TBD"),
        "name": t.get("name") or t.get("short_code") or "TBD",
        "logo_url": t.get("logo_url") or "",
    }


def _build_team_lookup(reg_data: Dict[str, Any]) -> Dict[int, Dict[str, Any]]:
    lookup: Dict[int, Dict[str, Any]] = {}
    for list_key in (
        "teams", "participants", "group_alpha", "group_omega",
        "phase1_teams", "phase2_direct_teams", "phase2_teams",
    ):
        for t in reg_data.get(list_key) or []:
            cid = _tid(t)
            if cid is not None and cid not in lookup:
                lookup[cid] = _tinfo(t, cid)
    for st_key in ("alpha_standings", "omega_standings", "swiss_standings", "standings"):
        for s in reg_data.get(st_key) or []:
            t_obj = s.get("team") if isinstance(s.get("team"), dict) else s
            cid = _tid(s) or _tid(t_obj)
            if cid is not None and cid not in lookup:
                lookup[cid] = _tinfo({**t_obj, "club_id": cid}, cid)
    for m_key in ("matches", "regular_matches", "playoff_matches", "swiss_matches", "phase1_matches", "phase2_matches"):
        for m in reg_data.get(m_key) or []:
            for side in ("team_a", "team_b", "winner", "loser"):
                t_obj = m.get(side)
                cid = _tid(t_obj)
                if cid is not None and cid not in lookup:
                    lookup[cid] = _tinfo(t_obj, cid)
    return lookup


def _match_lookup(matches: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for m in matches or []:
        if not isinstance(m, dict):
            continue
        for k in ("round_name", "match_code", "match_id", "id"):
            val = m.get(k)
            if val:
                out[str(val).lower()] = m
    return out


def _get_match(ml: Dict[str, Dict[str, Any]], *keys: str) -> Optional[Dict[str, Any]]:
    for k in keys:
        m = ml.get(k.lower())
        if m:
            return m
    return None


def _is_done(m: Optional[Dict[str, Any]]) -> bool:
    return bool(m and m.get("status") == "completed" and (m.get("winner_id") is not None or _tid(m.get("winner")) is not None))


def _winner_id(m: Dict[str, Any]) -> Optional[int]:
    w = m.get("winner_id")
    if w is not None:
        return int(w)
    return _tid(m.get("winner"))


def _loser_id(m: Dict[str, Any]) -> Optional[int]:
    l = m.get("loser_id")
    if l is not None:
        return int(l)
    ta = _tid(m.get("team_a")) or m.get("team_a_id")
    tb = _tid(m.get("team_b")) or m.get("team_b_id")
    wid = _winner_id(m)
    if wid is not None and ta is not None and tb is not None:
        if int(ta) == wid:
            return int(tb)
        if int(tb) == wid:
            return int(ta)
    return _tid(m.get("loser"))


# ─────────────────────────────────────────────────────────────────────────────
# Exact Combinatorial Group Clinch & Elimination (6-team SRR, Top 4 advance)
# ─────────────────────────────────────────────────────────────────────────────

def _can_all_reach_target(
    subset: Tuple[int, ...],
    base_wins: Dict[int, int],
    internal_edges: List[Tuple[int, int]],
    target: int,
) -> bool:
    """Return True iff internal_edges among `subset` can be oriented so every team reaches >= target wins."""
    needs = {u: max(0, target - base_wins[u]) for u in subset}
    if sum(needs.values()) == 0:
        return True
    if sum(needs.values()) > len(internal_edges):
        return False

    # Quick capacity bound per node
    deg: Dict[int, int] = {u: 0 for u in subset}
    for a, b in internal_edges:
        deg[a] += 1
        deg[b] += 1
    if any(needs[u] > deg[u] for u in subset):
        return False

    n_edges = len(internal_edges)
    # Track remaining incident degree for tight pruning
    rem_deg = dict(deg)

    def _dfs(idx: int) -> bool:
        rem_total_need = sum(needs.values())
        if rem_total_need == 0:
            return True
        if rem_total_need > (n_edges - idx):
            return False
        if idx >= n_edges:
            return False
        a, b = internal_edges[idx]
        rem_deg[a] -= 1
        rem_deg[b] -= 1
        # Try giving win to a, then b (prefer whichever still needs wins)
        order = (a, b) if needs[a] >= needs[b] else (b, a)
        for winner in order:
            old_need = needs[winner]
            if old_need > 0:
                needs[winner] = old_need - 1
            if needs[a] <= rem_deg[a] and needs[b] <= rem_deg[b]:
                if _dfs(idx + 1):
                    needs[winner] = old_need
                    rem_deg[a] += 1
                    rem_deg[b] += 1
                    return True
            needs[winner] = old_need
        rem_deg[a] += 1
        rem_deg[b] += 1
        return False

    return _dfs(0)


def _can_avoid_four_strictly_above(
    rivals: List[int],
    base_wins: Dict[int, int],
    rival_edges: List[Tuple[int, int]],
    max_w: int,
) -> bool:
    """Return True iff there exists an outcome where <= 3 rivals finish strictly above max_w."""
    already_above = sum(1 for r in rivals if base_wins[r] > max_w)
    if already_above >= 4:
        return False
    # Fast bound: if total remaining matches touching rivals <= max_w can't push enough teams past max_w
    # Use backtracking with strong pruning (at most 10 edges in a 6-team single round robin!)
    cur = dict(base_wins)
    n_edges = len(rival_edges)

    def _dfs(idx: int, above_cnt: int) -> bool:
        if above_cnt >= 4:
            return False
        if idx >= n_edges:
            return True
        a, b = rival_edges[idx]
        # Try non-crossing wins first (already > max_w or stays <= max_w)
        ordered = sorted((a, b), key=lambda x: 1 if cur[x] == max_w else 0)
        for w in ordered:
            cw = cur[w]
            new_above = above_cnt + (1 if cw == max_w else 0)
            if new_above >= 4:
                continue
            cur[w] = cw + 1
            if _dfs(idx + 1, new_above):
                cur[w] = cw
                return True
            cur[w] = cw
        return False

    return _dfs(0, already_above)


def compute_group_top4_clinching(
    standings: List[Dict[str, Any]],
    regular_matches: List[Dict[str, Any]],
    group_name: str,
    qualify_count: int = 4,
) -> Dict[int, Dict[str, Any]]:
    """Return exact Top-4 clinching/elimination status for every team in a round-robin group.

    Returns dict keyed by `club_id`:
      {'status': 'clinched' | 'eliminated' | 'alive', 'wins': int, 'losses': int, 'remaining': int, 'reason': str}
    """
    team_ids: List[int] = []
    wins: Dict[int, int] = {}
    losses: Dict[int, int] = {}
    for s in standings or []:
        cid = _tid(s) or _tid(s.get("team"))
        if cid is None:
            continue
        team_ids.append(cid)
        wins[cid] = int(s.get("wins") if s.get("wins") is not None else s.get("matchWins") or 0)
        losses[cid] = int(s.get("losses") if s.get("losses") is not None else s.get("matchLosses") or 0)

    if len(team_ids) < 2:
        return {}

    team_set = set(team_ids)
    rem_edges: List[Tuple[int, int]] = []
    rem_by_team: Dict[int, int] = {cid: 0 for cid in team_ids}
    g_low = group_name.strip().lower()
    for m in regular_matches or []:
        if not isinstance(m, dict):
            continue
        mg = str(m.get("group") or m.get("groupId") or "").strip().lower()
        if mg and mg != g_low:
            continue
        if _is_done(m):
            continue
        ta = int(m.get("team_a_id")) if m.get("team_a_id") is not None else _tid(m.get("team_a"))
        tb = int(m.get("team_b_id")) if m.get("team_b_id") is not None else _tid(m.get("team_b"))
        if ta in team_set and tb in team_set and ta != tb:
            rem_edges.append((ta, tb))
            rem_by_team[ta] += 1
            rem_by_team[tb] += 1

    all_done = len(rem_edges) == 0
    results: Dict[int, Dict[str, Any]] = {}

    if all_done:
        for idx, s in enumerate(standings, start=1):
            cid = _tid(s) or _tid(s.get("team"))
            if cid is None:
                continue
            if idx <= qualify_count:
                results[cid] = {
                    "status": "clinched",
                    "wins": wins[cid],
                    "losses": losses[cid],
                    "remaining": 0,
                    "reason": f"Hạng #{idx} bảng {group_name} ({wins[cid]}-{losses[cid]})",
                }
            else:
                results[cid] = {
                    "status": "eliminated",
                    "wins": wins[cid],
                    "losses": losses[cid],
                    "remaining": 0,
                    "reason": f"Hạng #{idx} bảng {group_name} ({wins[cid]}-{losses[cid]}) — không vào Top {qualify_count}",
                }
        return results

    for t in team_ids:
        rivals = [x for x in team_ids if x != t]
        # 1. Clinch check (strict): worst case T loses all remaining games.
        # Can ANY subset of `qualify_count` (4) rivals ALL finish with wins >= wins[t]?
        target_w = wins[t]
        can_be_pushed_out = False
        if len(rivals) >= qualify_count:
            # Base wins assuming T loses all its remaining matches to those rivals
            bw_worst = dict(wins)
            non_t_edges: List[Tuple[int, int]] = []
            for a, b in rem_edges:
                if a == t:
                    bw_worst[b] += 1
                elif b == t:
                    bw_worst[a] += 1
                else:
                    non_t_edges.append((a, b))

            for subset in combinations(rivals, qualify_count):
                s_set = set(subset)
                # External matches between a team in subset and a rival NOT in subset: worst case goes to subset
                bw_sub = dict(bw_worst)
                internal_edges: List[Tuple[int, int]] = []
                for a, b in non_t_edges:
                    in_a = a in s_set
                    in_b = b in s_set
                    if in_a and in_b:
                        internal_edges.append((a, b))
                    elif in_a:
                        bw_sub[a] += 1
                    elif in_b:
                        bw_sub[b] += 1
                if _can_all_reach_target(subset, bw_sub, internal_edges, target_w):
                    can_be_pushed_out = True
                    break

        if not can_be_pushed_out:
            results[t] = {
                "status": "clinched",
                "wins": wins[t],
                "losses": losses[t],
                "remaining": rem_by_team[t],
                "reason": (
                    f"Chắc chắn Top {qualify_count} bảng {group_name} ({wins[t]}-{losses[t]}, còn {rem_by_team[t]} trận)"
                    if rem_by_team[t] > 0
                    else f"Hoàn tất vòng bảng {group_name} ({wins[t]}-{losses[t]}), chắc chắn Top {qualify_count}"
                ),
            }
            continue

        # 2. Elimination check (strict): best case T wins all remaining games.
        # Even then, must at least `qualify_count` rivals finish STRICTLY above max_w?
        max_w = wins[t] + rem_by_team[t]
        rival_edges = [(a, b) for a, b in rem_edges if a != t and b != t]
        can_survive = _can_avoid_four_strictly_above(rivals, wins, rival_edges, max_w)
        if not can_survive:
            results[t] = {
                "status": "eliminated",
                "wins": wins[t],
                "losses": losses[t],
                "remaining": rem_by_team[t],
                "reason": f"Hết cơ hội vào Top {qualify_count} bảng {group_name} (tối đa {max_w} thắng)",
            }
        else:
            results[t] = {
                "status": "alive",
                "wins": wins[t],
                "losses": losses[t],
                "remaining": rem_by_team[t],
                "reason": "",
            }

    return results


# ─────────────────────────────────────────────────────────────────────────────
# Per-Stage Region Clinch Calculators
# ─────────────────────────────────────────────────────────────────────────────

class _ClinchCollector:
    def __init__(self, team_lookup: Dict[int, Dict[str, Any]], is_stage_complete: bool):
        self.team_lookup = team_lookup
        self.is_stage_complete = is_stage_complete
        self.groups: Dict[str, Dict[str, Any]] = {}
        self.group_order: List[str] = []
        self.team_badges: Dict[int, List[Dict[str, Any]]] = {}
        self.eliminated: List[Dict[str, Any]] = []
        self.elim_seen: set[int] = set()
        self.alerts: List[Dict[str, Any]] = []

    def add_target(self, key: str, name: str, icon: str, color: str, bg: str, priority: int = 10):
        if key not in self.groups:
            self.groups[key] = {
                "target_key": key,
                "target_name": name,
                "target_icon": icon,
                "color": color,
                "bg": bg,
                "priority": priority,
                "teams": [],
                "_seen": set(),
            }
            self.group_order.append(key)

    def clinch(self, target_key: str, club_id: Optional[int], slot_label: str, reason: str, badge_short: str = ""):
        if club_id is None or target_key not in self.groups:
            return
        g = self.groups[target_key]
        if club_id in g["_seen"]:
            return
        g["_seen"].add(club_id)
        info = dict(self.team_lookup.get(club_id) or {"club_id": club_id, "short_code": f"#{club_id}", "name": f"Club #{club_id}", "logo_url": ""})
        info["slot_label"] = slot_label
        info["reason"] = reason
        g["teams"].append(info)

        b_list = self.team_badges.setdefault(club_id, [])
        b_list.append({
            "target_key": target_key,
            "badge_text": badge_short or g["target_icon"],
            "label": f"{g['target_icon']} {g['target_name']}",
            "color": g["color"],
            "bg": g["bg"],
            "reason": reason,
        })
        self.alerts.append({
            "kind": "clinched",
            "target_key": target_key,
            "target_name": g["target_name"],
            "icon": g["target_icon"],
            "color": g["color"],
            "club_id": club_id,
            "short_code": info["short_code"],
            "name": info["name"],
            "slot_label": slot_label,
            "reason": reason,
        })

    def eliminate(self, club_id: Optional[int], reason: str, drop_to: str = ""):
        if club_id is None or club_id in self.elim_seen:
            return
        self.elim_seen.add(club_id)
        info = dict(self.team_lookup.get(club_id) or {"club_id": club_id, "short_code": f"#{club_id}", "name": f"Club #{club_id}", "logo_url": ""})
        info["reason"] = reason
        info["drop_to"] = drop_to
        self.eliminated.append(info)

    def to_dict(self) -> Dict[str, Any]:
        clinched_groups = []
        ordered = sorted(self.group_order, key=lambda k: self.groups[k]["priority"])
        total_clinched = 0
        for k in ordered:
            g = self.groups[k]
            if not g["teams"]:
                continue
            total_clinched += len(g["teams"])
            clinched_groups.append({
                "target_key": g["target_key"],
                "target_name": g["target_name"],
                "target_icon": g["target_icon"],
                "color": g["color"],
                "bg": g["bg"],
                "teams": g["teams"],
            })

        return {
            "is_stage_complete": self.is_stage_complete,
            "is_live": (not self.is_stage_complete) and (total_clinched > 0 or len(self.eliminated) > 0),
            "clinched_by_target": clinched_groups,
            "total_clinched_entries": total_clinched,
            "team_badges": self.team_badges,
            "eliminated_teams": self.eliminated,
            "alerts": self.alerts,
            "group_status": {},
        }


def compute_region_clinch_status(
    stage_key: str,
    region_slug: str,
    reg_data: Optional[Dict[str, Any]],
    season_hosts: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Compute exact clinched & eliminated statuses for one region of a domestic/qualifier stage."""
    if not isinstance(reg_data, dict):
        return _ClinchCollector({}, False).to_dict()

    is_done = bool(reg_data.get("status") == "completed" or reg_data.get("matches_completed") or reg_data.get("is_confirmed"))
    t_lookup = _build_team_lookup(reg_data)
    col = _ClinchCollector(t_lookup, is_done)

    # ── 1. Open Qualifiers (open_qualifier / oq_stage1 / oq_stage2) ──
    if stage_key in ("open_qualifier", "oq_stage1", "oq_stage2"):
        target_map = {
            "open_qualifier": ("kickoff", "VCT Kickoff", "🎟️"),
            "oq_stage1": ("stage1", "VCT Stage 1", "🎟️"),
            "oq_stage2": ("stage2", "VCT Stage 2", "🎟️"),
        }
        t_key, t_name, t_icon = target_map[stage_key]
        col.add_target(t_key, t_name, t_icon, "#4ade80", "rgba(34, 197, 94, 0.16)", priority=1)
        col.add_target("oq_playoffs", f"Playoffs {t_name} Qual", "⚡", "#a78bfa", "rgba(167, 139, 250, 0.16)", priority=2)

        # Playoffs deciders -> exact slot into Kickoff / Stage 1 / Stage 2
        pl_matches = reg_data.get("playoff_matches") or []
        pml = _match_lookup(pl_matches)
        for m_key, slot_num, desc in (
            ("upper_r2_m5", 1, "Thắng Upper R2 (Suất #1)"),
            ("upper_r2_m6", 2, "Thắng Upper R2 (Suất #2)"),
            ("lower_qual_m9", 3, "Thắng Lower Qual (Suất #3)"),
            ("lower_qual_m10", 4, "Thắng Lower Qual (Suất #4)"),
        ):
            m = _get_match(pml, m_key)
            if _is_done(m):
                col.clinch(t_key, _winner_id(m), f"Suất #{slot_num}", desc, badge_short=f"🎟️ {t_name}")
        for m_key, desc in (
            ("lower_r1_m7", "Thua Lower R1 Playoffs"),
            ("lower_r1_m8", "Thua Lower R1 Playoffs"),
            ("lower_qual_m9", "Thua trận tranh vé Lower Qual"),
            ("lower_qual_m10", "Thua trận tranh vé Lower Qual"),
        ):
            m = _get_match(pml, m_key)
            if _is_done(m):
                col.eliminate(_loser_id(m), desc)

        # Swiss stage -> 3 wins = Playoffs; 3 losses = Eliminated (only show Playoffs box if not all 4 slots locked yet)
        for s in reg_data.get("swiss_standings") or []:
            cid = _tid(s) or _tid(s.get("team"))
            w = int(s.get("wins") or 0)
            l = int(s.get("losses") or 0)
            if w >= 3 and len(col.groups[t_key]["teams"]) < 4:
                col.clinch("oq_playoffs", cid, f"Swiss {w}-{l}", f"Đạt {w} trận thắng ở vòng Swiss", badge_short="⚡ PO")
            elif l >= 3:
                col.eliminate(cid, f"Thua 3 trận ở vòng Swiss ({w}-{l})")

        return col.to_dict()

    # ── 2. VCT Kickoff (Triple Elimination -> Top 3 Masters + Top 8 Safe Stage 1) ──
    if stage_key == "kickoff":
        master_city = _host_city(season_hosts, "master", "Tokyo")
        col.add_target("master", f"VCT Masters {master_city}", "🌟", "#fbbf24", "rgba(251, 191, 36, 0.16)", priority=1)
        col.add_target("stage1_safe", "Trụ hạng VCT Stage 1 (Top 8)", "🛡️", "#38bdf8", "rgba(56, 189, 248, 0.15)", priority=2)

        ml = _match_lookup(reg_data.get("matches") or [])
        # Top 3 Masters deciders
        for r_name, seed_lbl, reason in (
            ("upper_final", "Hạt giống #1 (Vào thẳng Playoffs)", "Thắng Chung kết Nhánh thắng (UB Final)"),
            ("mid_final", "Hạt giống #2 (Swiss Stage)", "Thắng Chung kết Nhánh giữa (MB Final)"),
            ("lower_final", "Hạt giống #3 (Swiss Stage)", "Thắng Chung kết Nhánh thua (LB Final)"),
        ):
            m = _get_match(ml, r_name)
            if _is_done(m):
                col.clinch("master", _winner_id(m), seed_lbl, reason, badge_short="🌟 Masters")

        # Top 8 guaranteed (Safe for Stage 1!) — any team reaching UB_SF, MB_QF, or LB_R3 can finish no worse than 7th-8th!
        safe_sources = (
            ("upper_qf_m1", "Thắng Tứ kết Nhánh thắng (ít nhất Top 8)"),
            ("upper_qf_m2", "Thắng Tứ kết Nhánh thắng (ít nhất Top 8)"),
            ("upper_qf_m3", "Thắng Tứ kết Nhánh thắng (ít nhất Top 8)"),
            ("upper_qf_m4", "Thắng Tứ kết Nhánh thắng (ít nhất Top 8)"),
            ("mid_r2_m1", "Thắng Vòng 2 Nhánh giữa (ít nhất Top 8)"),
            ("mid_r2_m2", "Thắng Vòng 2 Nhánh giữa (ít nhất Top 8)"),
            ("lower_r2_m1", "Thắng Vòng 2 Nhánh thua (ít nhất Top 8)"),
            ("lower_r2_m2", "Thắng Vòng 2 Nhánh thua (ít nhất Top 8)"),
        )
        for r_name, reason in safe_sources:
            m = _get_match(ml, r_name)
            if _is_done(m):
                col.clinch("stage1_safe", _winner_id(m), "Top 8 an toàn", reason, badge_short="🛡️ Stage 1")

        # Drop to OQ Stage 1 (ranks 9-12) or eliminated from Masters (ranks 4-8)
        for r_name, desc, drop in (
            ("lower_r1_m1", "Thua LB R1 (Hạng 11-12)", "OQ Stage 1"),
            ("lower_r1_m2", "Thua LB R1 (Hạng 11-12)", "OQ Stage 1"),
            ("lower_r2_m1", "Thua LB R2 (Hạng 9-10)", "OQ Stage 1"),
            ("lower_r2_m2", "Thua LB R2 (Hạng 9-10)", "OQ Stage 1"),
            ("lower_r3_m1", "Thua LB R3 (Hạng 7-8 — hết cơ hội Masters)", "Stage 1"),
            ("lower_r3_m2", "Thua LB R3 (Hạng 7-8 — hết cơ hội Masters)", "Stage 1"),
            ("lower_qf", "Thua LB QF (Hạng 6 — hết cơ hội Masters)", "Stage 1"),
            ("lower_semifinal", "Thua LB SF (Hạng 5 — hết cơ hội Masters)", "Stage 1"),
            ("lower_final", "Thua LB Final (Hạng 4 — lỡ vé Masters)", "Stage 1"),
        ):
            m = _get_match(ml, r_name)
            if _is_done(m):
                col.eliminate(_loser_id(m), desc, drop_to=drop)

        return col.to_dict()

    # ── 3. VCT Stage 1 (Groups Alpha/Omega + 8-team Modified DE Playoffs) ──
    if stage_key == "stage1":
        gauntlet_city = _host_city(season_hosts, "gauntlet", "Madrid")
        ewc_city = _host_city(season_hosts, "ewc", "Riyadh")
        col.add_target("ewc_direct", f"EWC {ewc_city} (Main Swiss)", "🌍", "#fde047", "rgba(234, 179, 8, 0.18)", priority=1)
        col.add_target("gauntlet", f"VCT Gauntlet {gauntlet_city}", "⚔️", "#38bdf8", "rgba(56, 189, 248, 0.16)", priority=2)
        col.add_target("stage1_playoffs", "Playoffs Stage 1 & Trụ hạng Stage 2", "🔥", "#4ade80", "rgba(74, 222, 128, 0.15)", priority=3)

        reg_matches = reg_data.get("regular_matches") or []
        group_status_map: Dict[int, Dict[str, Any]] = {}
        for g_name, st_key in (("Alpha", "alpha_standings"), ("Omega", "omega_standings")):
            g_res = compute_group_top4_clinching(reg_data.get(st_key) or [], reg_matches, g_name, qualify_count=4)
            for cid, st in g_res.items():
                group_status_map[cid] = st
                if st["status"] == "clinched":
                    col.clinch("stage1_playoffs", cid, f"Bảng {g_name} ({st['wins']}-{st['losses']})", st["reason"], badge_short="✅ PO")
                elif st["status"] == "eliminated":
                    col.eliminate(cid, st["reason"], drop_to="OQ Stage 2")

        pml = _match_lookup(reg_data.get("playoff_matches") or [])
        # Top 4 guaranteed VCT Gauntlet: UBSF winners (worst 3rd) + LBR2 winners (worst 4th)
        for r_name, reason in (
            ("ubsf-m1", f"Thắng Bán kết Nhánh thắng 1 (tối thiểu Hạng 3 → chắc suất Gauntlet {gauntlet_city})"),
            ("ubsf-m2", f"Thắng Bán kết Nhánh thắng 2 (tối thiểu Hạng 3 → chắc suất Gauntlet {gauntlet_city})"),
            ("lbr2-m1", f"Thắng Vòng 2 Nhánh thua 1 (tối thiểu Hạng 4 → chắc suất Gauntlet {gauntlet_city})"),
            ("lbr2-m2", f"Thắng Vòng 2 Nhánh thua 2 (tối thiểu Hạng 4 → chắc suất Gauntlet {gauntlet_city})"),
        ):
            m = _get_match(pml, r_name)
            if _is_done(m):
                col.clinch("gauntlet", _winner_id(m), "Top 4 Stage 1", reason, badge_short="⚔️ Gauntlet")

        # Top 2 guaranteed EWC Main Swiss: UBF winner + LBF winner
        for r_name, lbl, reason in (
            ("ubf", "Chung kết Tổng (Top 2)", f"Thắng Chung kết Nhánh thắng — vào thẳng Main Swiss EWC {ewc_city}"),
            ("lbf", "Chung kết Tổng (Top 2)", f"Thắng Chung kết Nhánh thua — vào thẳng Main Swiss EWC {ewc_city}"),
        ):
            m = _get_match(pml, r_name)
            if _is_done(m):
                col.clinch("ewc_direct", _winner_id(m), lbl, reason, badge_short="🌍 EWC")

        # Playoff eliminations (already safe Stage 2, missed Gauntlet/EWC)
        for r_name, desc in (
            ("lbr1-m1", "Thua LBR1 Playoffs (Hạng 7-8 — sang EWC Qual Phase 2)"),
            ("lbr1-m2", "Thua LBR1 Playoffs (Hạng 7-8 — sang EWC Qual Phase 2)"),
            ("lbr2-m1", "Thua LBR2 Playoffs (Hạng 5-6 — lỡ vé Gauntlet)"),
            ("lbr2-m2", "Thua LBR2 Playoffs (Hạng 5-6 — lỡ vé Gauntlet)"),
        ):
            m = _get_match(pml, r_name)
            if _is_done(m):
                col.eliminate(_loser_id(m), desc, drop_to="EWC Qual Phase 2")

        out = col.to_dict()
        out["group_status"] = group_status_map
        return out

    # ── 4. EWC Regional Qualifier (Phase 1 -> 2 teams; Phase 2 -> 2 EWC slots) ──
    if stage_key == "ewc_qualifier":
        ewc_city = _host_city(season_hosts, "ewc", "Riyadh")
        col.add_target("ewc_qual", f"Esports World Cup {ewc_city}", "🌍", "#fde047", "rgba(234, 179, 8, 0.18)", priority=1)
        col.add_target("ewc_p2", "Phase 2 EWC Qualifier", "⚡", "#c084fc", "rgba(192, 132, 252, 0.16)", priority=2)

        p1ml = _match_lookup(reg_data.get("phase1_matches") or [])
        for r_name, desc in (
            ("p1_sf1", "Thắng Bán kết 1 Phase 1 — giành vé vào Phase 2"),
            ("p1_sf2", "Thắng Bán kết 2 Phase 1 — giành vé vào Phase 2"),
        ):
            m = _get_match(p1ml, r_name)
            if _is_done(m):
                col.clinch("ewc_p2", _winner_id(m), "Vượt qua Phase 1", desc, badge_short="⚡ Phase 2")

        p2ml = _match_lookup(reg_data.get("phase2_matches") or [])
        for r_name, lbl, desc in (
            ("p2_ub_f", "Suất EWC (Chung kết Tổng)", f"Thắng Chung kết Nhánh thắng — chắc suất tới EWC {ewc_city}"),
            ("p2_lb_f", "Suất EWC (Chung kết Tổng)", f"Thắng Chung kết Nhánh thua — chắc suất tới EWC {ewc_city}"),
        ):
            m = _get_match(p2ml, r_name)
            if _is_done(m):
                col.clinch("ewc_qual", _winner_id(m), lbl, desc, badge_short="🌍 EWC")

        for r_name, desc in (
            ("p2_lb_r1_m1", "Thua LB R1 Phase 2"),
            ("p2_lb_r1_m2", "Thua LB R1 Phase 2"),
            ("p2_lb_qf1", "Thua LB QF Phase 2"),
            ("p2_lb_qf2", "Thua LB QF Phase 2"),
            ("p2_lb_sf", "Thua LB SF Phase 2"),
            ("p2_lb_f", "Thua Chung kết Nhánh thua (Hạng 3 — lỡ vé EWC Qualifier)"),
        ):
            m = _get_match(p2ml, r_name)
            if _is_done(m):
                col.eliminate(_loser_id(m), desc)

        return col.to_dict()

    # ── 5. VCT Stage 2 (Groups Alpha/Omega + 8-team DE -> VALORANT Champions!) ──
    if stage_key == "stage2":
        champ_city = _host_city(season_hosts, "champion", "Seoul")
        col.add_target("champion", f"VALORANT Champions {champ_city}", "👑", "#fde047", "rgba(234, 179, 8, 0.20)", priority=1)
        col.add_target("stage2_playoffs", "Playoffs Stage 2", "🔥", "#4ade80", "rgba(74, 222, 128, 0.16)", priority=2)

        reg_matches = reg_data.get("regular_matches") or []
        group_status_map = {}
        for g_name, st_key in (("Alpha", "alpha_standings"), ("Omega", "omega_standings")):
            g_res = compute_group_top4_clinching(reg_data.get(st_key) or [], reg_matches, g_name, qualify_count=4)
            for cid, st in g_res.items():
                group_status_map[cid] = st
                if st["status"] == "clinched":
                    col.clinch("stage2_playoffs", cid, f"Bảng {g_name} ({st['wins']}-{st['losses']})", st["reason"], badge_short="✅ PO")
                elif st["status"] == "eliminated":
                    col.eliminate(cid, st["reason"])

        pml = _match_lookup(reg_data.get("playoff_matches") or [])
        # Grand Finalists (Top 2) are 100% mathematically guaranteed a Champions berth
        # (either via Stage 3 Elo Top 2 OR directly via Stage 2 Top 2!)
        for r_name, lbl, desc in (
            ("ubf", "Top 2 Stage 2", f"Thắng Chung kết Nhánh thắng — chắc suất VALORANT Champions {champ_city} (Elo Stage 3 hoặc Stage 2 Direct)"),
            ("lbf", "Top 2 Stage 2", f"Thắng Chung kết Nhánh thua — chắc suất VALORANT Champions {champ_city} (Elo Stage 3 hoặc Stage 2 Direct)"),
        ):
            m = _get_match(pml, r_name)
            if _is_done(m):
                col.clinch("champion", _winner_id(m), lbl, desc, badge_short="👑 Champions")

        # Also list finalized regional Champions qualifiers when stage 2 region completed
        if is_done:
            for cq in reg_data.get("champions_qualifiers") or []:
                c_obj = cq.get("team") if isinstance(cq.get("team"), dict) else cq
                cid = _tid(c_obj)
                st_lbl = cq.get("slot_type") or cq.get("title") or "Champions"
                if cid is not None:
                    if cid not in col.team_lookup:
                        col.team_lookup[cid] = _tinfo(c_obj, cid)
                    col.clinch("champion", cid, st_lbl, f"Chốt suất khu vực {region_slug.upper()}: {st_lbl}", badge_short="👑 Champions")

        out = col.to_dict()
        out["group_status"] = group_status_map
        return out

    return col.to_dict()


def attach_clinch_info_to_stage_data(
    stage_key: str,
    stage_data: Optional[Dict[str, Any]],
    season_hosts: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Inject live `clinch_status` into every region dictionary inside `stage_data` (in-memory only)."""
    if not stage_data or stage_key not in CLINCH_STAGE_KEYS:
        return stage_data
    rmap = stage_data.get("regional_results")
    if not isinstance(rmap, dict):
        rmap = stage_data.get("regions")
    if not isinstance(rmap, dict):
        return stage_data

    for r_slug in ALL_REGIONS:
        rd = rmap.get(r_slug)
        if isinstance(rd, dict):
            rd["clinch_status"] = compute_region_clinch_status(
                stage_key=stage_key,
                region_slug=r_slug,
                reg_data=rd,
                season_hosts=season_hosts,
            )
    return stage_data


def collect_stage_live_clinches(
    stage_key: str,
    stage_data: Optional[Dict[str, Any]],
    season_hosts: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Flatten live clinched berths across all 4 regions (for API & Campaign Hub banner)."""
    if not stage_data or stage_key not in CLINCH_STAGE_KEYS:
        return {"stage_key": stage_key, "total_clinched": 0, "regions": {}, "grouped": []}

    rmap = stage_data.get("regional_results")
    if not isinstance(rmap, dict):
        rmap = stage_data.get("regions")
    if not isinstance(rmap, dict):
        return {"stage_key": stage_key, "total_clinched": 0, "regions": {}, "grouped": []}

    by_reg: Dict[str, Dict[str, Any]] = {}
    grouped_map: Dict[str, Dict[str, Any]] = {}
    group_order: List[str] = []
    total = 0

    for r_slug in ALL_REGIONS:
        rd = rmap.get(r_slug)
        if not isinstance(rd, dict):
            continue
        cs = rd.get("clinch_status") or compute_region_clinch_status(stage_key, r_slug, rd, season_hosts=season_hosts)
        by_reg[r_slug] = cs
        for grp in cs.get("clinched_by_target") or []:
            tk = grp["target_key"]
            if tk not in grouped_map:
                grouped_map[tk] = {
                    "target_key": tk,
                    "target_name": grp["target_name"],
                    "target_icon": grp["target_icon"],
                    "color": grp["color"],
                    "bg": grp["bg"],
                    "teams": [],
                }
                group_order.append(tk)
            for t in grp["teams"]:
                grouped_map[tk]["teams"].append({**t, "region_slug": r_slug})
                total += 1

    return {
        "stage_key": stage_key,
        "total_clinched": total,
        "regions": by_reg,
        "grouped": [grouped_map[k] for k in group_order if grouped_map[k]["teams"]],
    }
