import json
import unittest
from itertools import product

from app import create_app
from models import db, CampaignStage, Club, Region
from services.campaign_service import create_campaign
from engine.clinching import (
    compute_group_top4_clinching,
    compute_region_clinch_status,
    collect_stage_live_clinches,
)


class TestClinchingMathAndAlerts(unittest.TestCase):
    def _brute_force_can_miss_top4(self, target_id, wins, rem_edges):
        """Exhaustive oracle: True iff some outcome of rem_edges lets >= 4 rivals finish >= wins[target_id]."""
        for bits in product((0, 1), repeat=len(rem_edges)):
            final_w = dict(wins)
            for (a, b), side in zip(rem_edges, bits):
                final_w[a if side == 0 else b] += 1
            rivals_ge = sum(1 for cid, w in final_w.items() if cid != target_id and w >= final_w[target_id])
            # Strictly: target loses all its games -> compare against target's current wins (worst case)
            rivals_ge_cur = sum(1 for cid, w in final_w.items() if cid != target_id and w >= wins[target_id])
            if rivals_ge_cur >= 4:
                return True
        return False

    def _brute_force_can_reach_top4(self, target_id, wins, rem_edges):
        """Exhaustive oracle: True iff some outcome lets <= 3 rivals finish STRICTLY above target's max wins."""
        rem_t = sum(1 for a, b in rem_edges if a == target_id or b == target_id)
        max_w = wins[target_id] + rem_t
        for bits in product((0, 1), repeat=len(rem_edges)):
            final_w = dict(wins)
            for (a, b), side in zip(rem_edges, bits):
                final_w[a if side == 0 else b] += 1
            rivals_gt = sum(1 for cid, w in final_w.items() if cid != target_id and w > max_w)
            if rivals_gt < 4:
                return True
        return False

    def test_group_clinch_matches_exhaustive_oracle(self):
        # 6-team single round robin (15 edges total): play first 7 matches -> 8 left (2^8 = 256 states)
        teams = [1, 2, 3, 4, 5, 6]
        all_edges = [(teams[i], teams[j]) for i in range(6) for j in range(i + 1, 6)]
        # Make team 1 go 4-0, team 6 go 0-4 (still has 1 match vs team 1 -> max 1-4)
        played = [
            (1, 2, 1), (1, 3, 1), (1, 4, 1), (1, 5, 1),
            (6, 2, 2), (6, 3, 3), (6, 4, 4), (6, 5, 5),
        ]
        wins = {t: 0 for t in teams}
        losses = {t: 0 for t in teams}
        done_pairs = set()
        reg_matches = []
        for a, b, w in played:
            wins[w] += 1
            losses[b if w == a else a] += 1
            done_pairs.add((min(a, b), max(a, b)))
            reg_matches.append({"group": "Alpha", "team_a_id": a, "team_b_id": b, "status": "completed", "winner_id": w})
        rem_edges = []
        for a, b in all_edges:
            if (min(a, b), max(a, b)) not in done_pairs:
                rem_edges.append((a, b))
                reg_matches.append({"group": "Alpha", "team_a_id": a, "team_b_id": b, "status": "pending", "winner_id": None})

        standings = [{"club_id": t, "wins": wins[t], "losses": losses[t]} for t in teams]
        res = compute_group_top4_clinching(standings, reg_matches, "Alpha", qualify_count=4)
        self.assertEqual(res[1]["status"], "clinched")
        self.assertEqual(res[6]["status"], "eliminated")

        for t in teams:
            can_miss = self._brute_force_can_miss_top4(t, wins, rem_edges)
            can_make = self._brute_force_can_reach_top4(t, wins, rem_edges)
            if res[t]["status"] == "clinched":
                self.assertFalse(can_miss, f"False positive clinch for team {t}")
            elif res[t]["status"] == "eliminated":
                self.assertFalse(can_make, f"False positive elimination for team {t}")
            else:
                self.assertTrue(can_miss and can_make, f"Missed clinch/elim for team {t}")

    def test_kickoff_stage1_stage2_ewc_oq_mid_stage_clinch(self):
        hosts = {
            "master": {"city_name": "Tokyo"},
            "gauntlet": {"city_name": "Madrid"},
            "ewc": {"city_name": "Riyadh"},
            "champion": {"city_name": "Seoul"},
        }
        mk_team = lambda cid, code: {"id": cid, "short_code": code, "name": f"Team {code}", "logo_url": ""}

        # 1. Kickoff mid-stage: upper_final done + upper_qf_m1 done, mid_final & lower_final pending
        ko_reg = {
            "status": "in_progress",
            "matches_completed": False,
            "participants": [mk_team(i, f"T{i}") for i in range(1, 5)],
            "matches": [
                {"round_name": "upper_qf_m1", "status": "completed", "winner_id": 2, "loser_id": 3, "team_a_id": 2, "team_b_id": 3},
                {"round_name": "upper_final", "status": "completed", "winner_id": 1, "loser_id": 4, "team_a_id": 1, "team_b_id": 4},
                {"round_name": "mid_final", "status": "pending", "winner_id": None},
                {"round_name": "lower_final", "status": "pending", "winner_id": None},
                {"round_name": "lower_r1_m1", "status": "completed", "winner_id": 3, "loser_id": 4, "team_a_id": 3, "team_b_id": 4},
            ],
        }
        cs_ko = compute_region_clinch_status("kickoff", "pacific", ko_reg, season_hosts=hosts)
        self.assertTrue(cs_ko["is_live"])
        by_t = {g["target_key"]: g for g in cs_ko["clinched_by_target"]}
        self.assertEqual([t["club_id"] for t in by_t["master"]["teams"]], [1])
        self.assertIn("Tokyo", by_t["master"]["target_name"])
        self.assertIn(2, [t["club_id"] for t in by_t["stage1_safe"]["teams"]])
        self.assertEqual(cs_ko["eliminated_teams"][0]["club_id"], 4)
        self.assertEqual(cs_ko["eliminated_teams"][0]["drop_to"], "OQ Stage 1")

        # 2. Stage 1 mid-playoffs: UBSF-M1 done (clinch Gauntlet), UBF done (clinch EWC Direct), GF pending
        s1_reg = {
            "status": "in_progress",
            "current_phase": "playoffs",
            "matches_completed": False,
            "participants": [mk_team(10, "AAA"), mk_team(11, "BBB")],
            "playoff_matches": [
                {"round_name": "UBSF-M1", "status": "completed", "winner_id": 10, "loser_id": 11, "team_a_id": 10, "team_b_id": 11},
                {"round_name": "UBF", "status": "completed", "winner_id": 10, "loser_id": 11, "team_a_id": 10, "team_b_id": 11},
                {"round_name": "GF", "status": "pending", "winner_id": None},
            ],
        }
        cs_s1 = compute_region_clinch_status("stage1", "americas", s1_reg, season_hosts=hosts)
        self.assertTrue(cs_s1["is_live"])
        by_t1 = {g["target_key"]: g for g in cs_s1["clinched_by_target"]}
        self.assertEqual([t["club_id"] for t in by_t1["ewc_direct"]["teams"]], [10])
        self.assertIn("Riyadh", by_t1["ewc_direct"]["target_name"])
        self.assertEqual([t["club_id"] for t in by_t1["gauntlet"]["teams"]], [10])
        self.assertIn("Madrid", by_t1["gauntlet"]["target_name"])

        # 3. EWC Qualifier mid-Phase 2: P2_UB_F done (clinch EWC!), P2_LB_F & P2_GF pending
        ewcq_reg = {
            "status": "in_progress",
            "current_phase": "phase2",
            "phase2_teams": [mk_team(20, "EQ1"), mk_team(21, "EQ2")],
            "phase2_matches": [
                {"round_name": "p2_ub_f", "status": "completed", "winner_id": 20, "loser_id": 21, "team_a_id": 20, "team_b_id": 21},
                {"round_name": "p2_gf", "status": "pending", "winner_id": None},
            ],
        }
        cs_eq = compute_region_clinch_status("ewc_qualifier", "emea", ewcq_reg, season_hosts=hosts)
        by_eq = {g["target_key"]: g for g in cs_eq["clinched_by_target"]}
        self.assertEqual([t["club_id"] for t in by_eq["ewc_qual"]["teams"]], [20])

        # 4. Stage 2 mid-playoffs: UBF done -> guaranteed Champions Seoul even before GF!
        s2_reg = {
            "status": "in_progress",
            "current_phase": "playoffs",
            "participants": [mk_team(30, "S2A"), mk_team(31, "S2B")],
            "playoff_matches": [
                {"round_name": "UBF", "status": "completed", "winner_id": 30, "loser_id": 31, "team_a_id": 30, "team_b_id": 31},
                {"round_name": "GF", "status": "pending", "winner_id": None},
            ],
        }
        cs_s2 = compute_region_clinch_status("stage2", "china", s2_reg, season_hosts=hosts)
        by_s2 = {g["target_key"]: g for g in cs_s2["clinched_by_target"]}
        self.assertEqual([t["club_id"] for t in by_s2["champion"]["teams"]], [30])
        self.assertIn("Seoul", by_s2["champion"]["target_name"])

        # 5. Open Qualifier mid-Playoffs: M5 done -> Slot #1 Kickoff clinched while M6/M9/M10 pending
        oq_reg = {
            "status": "in_progress",
            "current_stage": "playoffs",
            "teams": [mk_team(40, "OQ1"), mk_team(41, "OQ2")],
            "playoff_matches": [
                {"round_name": "upper_r2_m5", "status": "completed", "winner_id": 40, "loser_id": 41, "team_a_id": 40, "team_b_id": 41},
                {"round_name": "upper_r2_m6", "status": "pending", "winner_id": None},
            ],
        }
        cs_oq = compute_region_clinch_status("open_qualifier", "pacific", oq_reg, season_hosts=hosts)
        by_oq = {g["target_key"]: g for g in cs_oq["clinched_by_target"]}
        self.assertEqual([t["club_id"] for t in by_oq["kickoff"]["teams"]], [40])

    def test_api_and_html_render_live_clinch_alerts(self):
        app = create_app()
        app.config["TESTING"] = True
        with app.app_context():
            client = app.test_client()
            camp = create_campaign(name="Clinch Live Test", start_year=2027)
            camp.current_stage = "kickoff"
            clubs = Club.query.join(Region).filter(Region.slug == "pacific", Club.is_active == True).limit(4).all()
            c1, c2, c3, c4 = clubs
            st = CampaignStage(
                campaign_id=camp.id,
                year=2027,
                stage_key="kickoff",
                stage_name="VCT Kickoff 2027",
                status="in_progress",
                stage_data=json.dumps({
                    "regional_results": {
                        "pacific": {
                            "region_slug": "pacific",
                            "status": "in_progress",
                            "matches_completed": False,
                            "is_confirmed": False,
                            "participants": [c.to_dict() for c in clubs],
                            "matches": [
                                {"id": "ko_ubf", "round_name": "upper_final", "round_type": "upper", "status": "completed", "winner_id": c1.id, "loser_id": c2.id, "team_a_id": c1.id, "team_b_id": c2.id, "team_a": c1.to_dict(), "team_b": c2.to_dict()},
                                {"id": "ko_mbf", "round_name": "mid_final", "round_type": "mid", "status": "pending", "winner_id": None, "team_a_id": c2.id, "team_b_id": c3.id, "team_a": c2.to_dict(), "team_b": c3.to_dict()},
                            ],
                        }
                    }
                }),
            )
            db.session.add(st)
            db.session.commit()

            # API endpoint
            r_api = client.get(f"/api/campaign/{camp.id}/stage/kickoff/clinch-status?region=pacific")
            self.assertEqual(r_api.status_code, 200)
            payload = r_api.get_json()
            self.assertTrue(payload["success"])
            self.assertTrue(payload["clinch_status"]["is_live"])
            self.assertEqual(payload["clinch_status"]["clinched_by_target"][0]["teams"][0]["short_code"], c1.short_code)

            # Kickoff page renders alert bar
            r_html = client.get(f"/campaign/{camp.id}/stage/kickoff?region=pacific")
            self.assertEqual(r_html.status_code, 200)
            html = r_html.get_data(as_text=True)
            self.assertIn("Thông Báo Sớm: Các Đội Đã Chắc Suất", html)
            self.assertIn(c1.short_code, html)

            # Campaign hub renders compact live clinches card
            r_hub = client.get(f"/campaign/{camp.id}")
            self.assertEqual(r_hub.status_code, 200)
            hub_html = r_hub.get_data(as_text=True)
            self.assertIn("Vé Đã Chắc Suất Ở Giai Đoạn Hiện Tại", hub_html)
            self.assertIn(c1.short_code, hub_html)

            db.session.rollback()


if __name__ == "__main__":
    unittest.main()
