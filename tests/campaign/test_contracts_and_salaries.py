"""
Tests for Multi-Year Contracts & Asymmetric Dynamic Salaries system.
Covers:
- Asymmetric wages within the same bonus tier & staggered 1/2/3-year contracts
- Payroll <= salary_cap across all 96 clubs after campaign creation
- Locked mid-season & offseason salaries producing steal / albatross contract value tags
- Pre-season expiring contract draft (renew vs expire_to_fa) & commit behavior
- Club-to-club buyout transfer moving cash_reserve between buyer & seller + transfer log deal fields
- Manual contract update API (/api/campaign/<id>/players/<pid>/contract) + cap guard + auto_recalc
- Export/import JSON round-trip preserving all contract fields
- Contract filters & sorting + rendered UI routes returning HTTP 200
"""

import random
import unittest
from collections import defaultdict

from app import create_app
from models import (
    db,
    Campaign,
    CampaignClubState,
    CampaignMatchRecord,
    CampaignPlayer,
    CampaignPlayerEvent,
    CampaignPlayerPlacement,
    CampaignPlayerTeamStint,
    CampaignTransferLog,
    Club,
)
from engine.player_engine import (
    calculate_accolade_salary_breakdown,
    calculate_dynamic_contract_offer,
    evaluate_contract_value,
    evaluate_offseason_player_events,
    generate_rostermania_plan,
)
from services.campaign_export_service import export_campaign_save, import_campaign_save
from services.campaign_service import create_campaign
from services.player_service import (
    _apply_rostermania_moves,
    build_campaign_accolades_map,
    commit_preseason_personnel_decisions,
    generate_preseason_personnel_draft,
    get_campaign_players,
    get_player_profile_data,
)


class TestContractsAndSalaries(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.app.config["TESTING"] = True
        self.app_context = self.app.app_context()
        self.app_context.push()
        self.client = self.app.test_client()
        self.cleanup_campaign_ids = []

    def tearDown(self):
        for cid in self.cleanup_campaign_ids:
            camp = db.session.get(Campaign, cid)
            if camp:
                db.session.delete(camp)
        db.session.commit()
        self.app_context.pop()

    def test_seeded_asymmetric_salaries_staggered_contracts_and_caps(self):
        camp = create_campaign(name="Test Contracts Seed", start_year=2027)
        self.cleanup_campaign_ids.append(camp.id)

        active = CampaignPlayer.query.filter_by(campaign_id=camp.id, status="active").all()
        self.assertGreaterEqual(len(active), 480)

        by_bonus = defaultdict(set)
        year_counts = defaultdict(int)
        payroll_by_club = defaultdict(int)

        for p in active:
            self.assertIn(p.contract_years, (1, 2, 3))
            self.assertEqual(p.contract_start_year, 2027)
            self.assertEqual(p.contract_end_year, 2027 + p.contract_years - 1)
            self.assertGreater(p.buyout_fee, 0)
            self.assertGreater(p.salary_factor, 0.7)
            if p.roster_slot == "starter":
                by_bonus[p.bonus_rating].add(p.salary)
            year_counts[p.contract_years] += 1
            payroll_by_club[p.club_id] += p.salary

        # All 3 contract durations (1yr, 2yr, 3yr) should appear
        self.assertGreater(year_counts[1], 0)
        self.assertGreater(year_counts[2], 0)
        self.assertGreater(year_counts[3], 0)

        # Within the same bonus tier, starters must NOT all have identical flat salaries
        checked_tiers = 0
        for b, salaries in by_bonus.items():
            if len(salaries) >= 2:
                checked_tiers += 1
        self.assertGreaterEqual(checked_tiers, 2, "Expected asymmetric salaries inside bonus tiers")
        if by_bonus[2]:
            self.assertGreater(len(by_bonus[2]), 3, "Bonus +2 starters should have diverse individualized salaries")

        # All 96 active clubs must obey salary_cap after seeding
        states = CampaignClubState.query.filter_by(campaign_id=camp.id).all()
        self.assertEqual(len(states), 96)
        for cs in states:
            pay = payroll_by_club.get(cs.club_id, 0)
            self.assertLessEqual(
                pay, cs.salary_cap,
                f"Club {cs.club_id} exceeded cap after seeding: {pay} > {cs.salary_cap}",
            )

        # Verify stints also recorded contract metadata
        stints = CampaignPlayerTeamStint.query.filter_by(campaign_id=camp.id, is_current=True).all()
        self.assertGreaterEqual(len(stints), 480)
        self.assertTrue(all(s.contract_years in (1, 2, 3) and s.buyout_fee > 0 for s in stints))

    def test_contract_value_tags_and_dynamic_offer_differentiation(self):
        na_star_1yr = calculate_dynamic_contract_offer(
            bonus_rating=3, age=22, is_flex=True, is_igl=True,
            nationality="US", club_region_slug="americas", club_country_code="US",
            is_partner=True, owner_tier=1, roster_slot="starter",
            contract_years=1, salary_factor=1.18, deterministic=True,
        )
        sea_rookie_3yr = calculate_dynamic_contract_offer(
            bonus_rating=3, age=22, is_flex=False, is_igl=False,
            nationality="VN", club_region_slug="pacific", club_country_code="VN",
            is_partner=False, owner_tier=3, roster_slot="starter",
            contract_years=3, salary_factor=0.92, deterministic=True,
        )
        self.assertGreater(na_star_1yr["salary"], sea_rookie_3yr["salary"] * 1.35)
        self.assertGreater(na_star_1yr["buyout_fee"], 0)
        self.assertGreater(sea_rookie_3yr["buyout_fee"], 0)

        steal = evaluate_contract_value(salary=140, market_salary=280)
        albatross = evaluate_contract_value(salary=360, market_salary=180)
        self.assertEqual(steal["tag"], "steal")
        self.assertEqual(albatross["tag"], "albatross")

        # Verify CampaignPlayer.to_dict exposes value tags dynamically
        camp = create_campaign(name="Test Value Tags", start_year=2027)
        self.cleanup_campaign_ids.append(camp.id)
        p = CampaignPlayer.query.filter_by(campaign_id=camp.id, status="active", roster_slot="starter").first()
        p.bonus_rating = 4
        p.salary = 90
        p.contract_end_year = 2028
        db.session.commit()
        d = p.to_dict(current_year=2027)
        self.assertEqual(d["contract_value_tag"], "steal")
        self.assertFalse(d["is_expiring"])

        p.bonus_rating = 0
        p.salary = 450
        p.contract_end_year = 2027
        db.session.commit()
        d2 = p.to_dict(current_year=2027)
        self.assertEqual(d2["contract_value_tag"], "albatross")
        self.assertTrue(d2["is_expiring"])

    def test_preseason_contract_renewals_and_expirations(self):
        camp = create_campaign(name="Test Contract Renewals", start_year=2027)
        self.cleanup_campaign_ids.append(camp.id)

        expiring = CampaignPlayer.query.filter_by(
            campaign_id=camp.id, status="active", roster_slot="starter", contract_end_year=2027
        ).limit(4).all()
        if len(expiring) < 2:
            extras = CampaignPlayer.query.filter_by(
                campaign_id=camp.id, status="active", roster_slot="starter"
            ).limit(4).all()
            for ex in extras:
                ex.contract_years = 1
                ex.contract_end_year = 2027
            db.session.commit()
            expiring = extras

        # Direct engine check: expiring non-retiring active players produce contract decisions
        p_dicts = [p.to_dict(current_year=2027) for p in expiring]
        ev = evaluate_offseason_player_events(
            p_dicts, next_year=2028, rng=random.Random(42)
        )
        self.assertIn("contracts", ev)
        self.assertGreaterEqual(ev["summary"]["contracts_count"], 1)

        # Full draft + commit flow: keep first expiring as renew, reject/expire second to FA
        draft = generate_preseason_personnel_draft(camp.id, target_year=2028)
        self.assertIn("contracts", draft)
        self.assertGreater(len(draft["contracts"]), 0)

        renew_target = next((c for c in draft["contracts"] if c.get("action") == "renew"), None)
        expire_target = next((c for c in draft["contracts"] if c is not renew_target and c.get("action") == "renew"), None)
        self.assertIsNotNone(renew_target)
        renew_target["approved"] = True
        renew_target["proposed_years"] = 3
        renew_target["proposed_salary"] = int(renew_target["proposed_salary"])
        if expire_target:
            expire_target["approved"] = False

        # Neutralize unrelated random retirements/moves so assertions stay deterministic
        draft["retirements"] = []
        draft["rating_changes"] = []
        draft["role_evolutions"] = []
        draft["comebacks"] = []

        # Keep one rating_change to verify locked contract wage is NOT overwritten
        locked_player = CampaignPlayer.query.filter(
            CampaignPlayer.campaign_id == camp.id,
            CampaignPlayer.status == "active",
            CampaignPlayer.contract_end_year >= 2028,
        ).first()
        locked_salary_before = locked_player.salary if locked_player else None
        if locked_player:
            draft["rating_changes"] = [{
                "player_id": locked_player.id,
                "new_bonus": min(5, locked_player.bonus_rating + 1),
                "approved": True,
                "reason": "Test locked wage upgrade",
            }]

        res = commit_preseason_personnel_decisions(camp.id, draft, target_year=2028, run_ai_transfers=False)
        self.assertGreaterEqual(res["approved_renewals"], 1)

        renewed_p = db.session.get(CampaignPlayer, renew_target["player_id"])
        self.assertEqual(renewed_p.status, "active")
        self.assertEqual(renewed_p.contract_years, 3)
        self.assertEqual(renewed_p.contract_start_year, 2028)
        self.assertEqual(renewed_p.contract_end_year, 2030)
        renew_ev = CampaignPlayerEvent.query.filter_by(
            campaign_id=camp.id, player_id=renewed_p.id, event_type="contract"
        ).first()
        self.assertIsNotNone(renew_ev)

        if expire_target:
            exp_p = db.session.get(CampaignPlayer, expire_target["player_id"])
            self.assertEqual(exp_p.status, "free_agent")
            self.assertEqual(exp_p.contract_years, 0)
            self.assertEqual(exp_p.buyout_fee, 0)
            self.assertIsNone(exp_p.contract_end_year)

        if locked_player:
            db.session.refresh(locked_player)
            self.assertEqual(
                locked_player.salary, locked_salary_before,
                "Locked mid-contract player wage must remain frozen on rating change",
            )

    def test_buyout_treasury_transfer_and_transfer_log_fields(self):
        camp = create_campaign(name="Test Buyout Transfer", start_year=2027)
        self.cleanup_campaign_ids.append(camp.id)

        buyer = Club.query.filter_by(short_code="SEN").first() or Club.query.filter_by(is_active=True).first()
        seller = Club.query.filter(Club.is_active == True, Club.id != buyer.id).first()
        buyer_cs = CampaignClubState.query.filter_by(campaign_id=camp.id, club_id=buyer.id).first()
        seller_cs = CampaignClubState.query.filter_by(campaign_id=camp.id, club_id=seller.id).first()
        buyer_cs.cash_reserve = 2500
        seller_cs.cash_reserve = 400
        db.session.commit()

        target = CampaignPlayer.query.filter_by(
            campaign_id=camp.id, club_id=seller.id, status="active", roster_slot="starter"
        ).first()
        buyer_drop = CampaignPlayer.query.filter_by(
            campaign_id=camp.id, club_id=buyer.id, status="active", roster_slot="starter"
        ).first()
        self.assertIsNotNone(target)
        self.assertIsNotNone(buyer_drop)

        buyout_amt = 320
        new_sal = 260
        moves = [
            {
                "action_type": "released",
                "club_id": buyer.id,
                "player_id": buyer_drop.id,
                "player_ign": buyer_drop.ign,
                "from_club_id": buyer.id,
                "from_club_code": buyer.short_code,
                "to_club_id": None,
                "to_club_code": "FA",
                "target_slot": "free_agent",
                "region_slug": buyer.region.slug,
                "posture_label": "Mở slot",
                "headline": "Chia tay tạo slot",
                "reason": "Test release",
                "salary": 0,
                "contract_years": 0,
                "buyout_fee": 0,
                "approved": True,
            },
            {
                "action_type": "club_transfer",
                "club_id": buyer.id,
                "player_id": target.id,
                "player_ign": target.ign,
                "from_club_id": seller.id,
                "from_club_code": seller.short_code,
                "to_club_id": buyer.id,
                "to_club_code": buyer.short_code,
                "target_slot": "starter",
                "region_slug": buyer.region.slug,
                "posture_label": "Bom tấn",
                "headline": f"BOM TẤN {buyer.short_code} mua {target.ign}",
                "reason": "Phá vỡ hợp đồng",
                "salary": new_sal,
                "contract_years": 2,
                "contract_type": "franchise",
                "buyout_fee": buyout_amt,
                "signing_bonus": 40,
                "approved": True,
            },
        ]
        buyer_cs.salary_cap = max(buyer_cs.salary_cap or 1200, 2500)
        db.session.commit()
        all_p = {pl.id: pl for pl in CampaignPlayer.query.filter_by(campaign_id=camp.id).all()}
        clubs_map = {c.id: c for c in Club.query.filter_by(is_active=True).all()}
        cs_map = {cs.club_id: cs for cs in CampaignClubState.query.filter_by(campaign_id=camp.id).all()}
        existing_igns = {pl.ign.lower() for pl in all_p.values()}
        _apply_rostermania_moves(
            camp.id, moves, eff_year=2028, window="preseason",
            players_by_id=all_p, rookies_by_temp_key={}, clubs_by_id=clubs_map,
            cs_by_club=cs_map, existing_igns=existing_igns, rng=random.Random(1),
        )
        db.session.commit()

        db.session.refresh(buyer_cs)
        db.session.refresh(seller_cs)
        db.session.refresh(target)
        self.assertEqual(buyer_cs.cash_reserve, 2500 - buyout_amt)
        self.assertEqual(seller_cs.cash_reserve, 400 + buyout_amt)
        self.assertEqual(target.club_id, buyer.id)
        self.assertEqual(target.salary, new_sal)
        self.assertEqual(target.contract_years, 2)
        self.assertEqual(target.contract_end_year, 2029)
        self.assertEqual(target.contract_type, "franchise")

        tr_log = CampaignTransferLog.query.filter_by(
            campaign_id=camp.id, player_id=target.id, action_type="club_transfer"
        ).first()
        self.assertIsNotNone(tr_log)
        self.assertEqual(tr_log.salary_k, new_sal)
        self.assertEqual(tr_log.contract_years, 2)
        self.assertEqual(tr_log.buyout_fee_k, buyout_amt)

    def test_manual_contract_api_filters_export_import_and_ui_routes(self):
        camp = create_campaign(name="Test Contract API & IO", start_year=2027)
        self.cleanup_campaign_ids.append(camp.id)

        p = CampaignPlayer.query.filter_by(campaign_id=camp.id, status="active", roster_slot="starter").first()
        cs = CampaignClubState.query.filter_by(campaign_id=camp.id, club_id=p.club_id).first()
        orig_cap = cs.salary_cap
        cs.salary_cap = 1600
        db.session.commit()

        # Manual override via HTTP API
        resp = self.client.post(
            f"/api/campaign/{camp.id}/players/{p.id}/contract",
            json={
                "salary": 295,
                "contract_years": 3,
                "buyout_fee": 680,
                "contract_type": "supermax",
                "signing_bonus": 45,
            },
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertTrue(body["success"])
        pd = body["player"]
        self.assertEqual(pd["salary"], 295)
        self.assertEqual(pd["contract_years"], 3)
        self.assertEqual(pd["contract_end_year"], 2029)
        self.assertEqual(pd["buyout_fee"], 680)
        self.assertEqual(pd["contract_type"], "supermax")
        self.assertEqual(pd["signing_bonus"], 45)

        # Verify cap guard rejects massive illegal salary hike without allow_cap_override
        cur_pay = sum(
            x.salary for x in CampaignPlayer.query.filter_by(campaign_id=camp.id, club_id=p.club_id, status="active").all()
        )
        cs.salary_cap = cur_pay + 100
        db.session.commit()
        bad_resp = self.client.post(
            f"/api/campaign/{camp.id}/players/{p.id}/contract",
            json={"salary": 900, "contract_years": 3},
        )
        self.assertEqual(bad_resp.status_code, 400)

        # Auto market recalculation
        auto_resp = self.client.post(
            f"/api/campaign/{camp.id}/players/{p.id}/contract",
            json={"auto_recalc": True, "contract_years": 2, "allow_cap_override": True},
        )
        self.assertEqual(auto_resp.status_code, 200)
        auto_p = auto_resp.get_json()["player"]
        self.assertEqual(auto_p["contract_years"], 2)
        self.assertGreater(auto_p["salary"], 0)

        # Set a known state for export/import round-trip check
        p.salary = 310
        p.contract_years = 3
        p.contract_end_year = 2029
        p.contract_type = "franchise"
        p.buyout_fee = 720
        p.signing_bonus = 60
        p.salary_factor = 1.15
        db.session.commit()

        # Filters & sorting
        f_3yr = get_campaign_players(camp.id, status="active", contract_filter="3yr", sort_by="buyout_desc")
        self.assertTrue(all(x["contract_years"] == 3 for x in f_3yr["players"]))
        self.assertIn(p.id, [x["id"] for x in f_3yr["players"]])

        f_exp = get_campaign_players(camp.id, status="active", contract_filter="expiring", sort_by="contract_end")
        self.assertTrue(all(x["is_expiring"] for x in f_exp["players"]))

        # Export & import round-trip
        save_data = export_campaign_save(camp.id)
        imported = import_campaign_save(save_data)
        self.cleanup_campaign_ids.append(imported.id)
        imp_p = CampaignPlayer.query.filter_by(campaign_id=imported.id, ign=p.ign).first()
        self.assertIsNotNone(imp_p)
        self.assertEqual(imp_p.salary, 310)
        self.assertEqual(imp_p.contract_years, 3)
        self.assertEqual(imp_p.contract_end_year, 2029)
        self.assertEqual(imp_p.contract_type, "franchise")
        self.assertEqual(imp_p.buyout_fee, 720)
        self.assertEqual(imp_p.signing_bonus, 60)
        self.assertAlmostEqual(imp_p.salary_factor, 1.15, places=3)

        # UI pages & API endpoints smoke test
        cs.salary_cap = orig_cap
        db.session.commit()
        for url in [
            f"/campaign/{camp.id}",
            f"/campaign/{camp.id}/team/{p.club_id}",
            f"/api/campaign/{camp.id}/players?contract=3yr&sort_by=salary_desc",
            f"/api/campaign/{camp.id}/club/{p.club_id}/roster",
            f"/api/campaign/{camp.id}/players/{p.id}/profile",
        ]:
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, f"Expected HTTP 200 for {url}, got {r.status_code}")

    def test_champions_and_mvp_accolades_drive_salary_buyout_and_profile(self):
        # 1. Pure formula differentiation: un-decorated vs Champions + Finals MVP + Match MVPs
        plain = calculate_dynamic_contract_offer(
            bonus_rating=3, age=23, is_flex=False, is_igl=False,
            nationality="KR", club_region_slug="pacific", club_country_code="KR",
            is_partner=True, owner_tier=2, roster_slot="starter",
            contract_years=2, salary_factor=1.0, deterministic=True,
        )
        decorated = calculate_dynamic_contract_offer(
            bonus_rating=3, age=23, is_flex=False, is_igl=False,
            nationality="KR", club_region_slug="pacific", club_country_code="KR",
            is_partner=True, owner_tier=2, roster_slot="starter",
            contract_years=2, salary_factor=1.0,
            champions_titles=1, masters_titles=1, tournament_mvps=1,
            mvp_count=5, svp_count=2, deterministic=True,
        )
        self.assertGreater(decorated["salary"], plain["salary"] * 1.25)
        self.assertGreater(decorated["buyout_fee"], plain["buyout_fee"] * 1.35)
        self.assertGreater(decorated["accolade_bonus_pct"], 25)
        self.assertEqual(decorated["accolade_tier_label"], "👑 Huyền Thoại Vô Địch")
        self.assertTrue(any("Champions" in rs for rs in decorated["accolade_reasons"]))
        self.assertTrue(any("Finals MVP" in rs for rs in decorated["accolade_reasons"]))
        self.assertTrue(any("Match MVP" in rs for rs in decorated["accolade_reasons"]))

        # Verify cap on prestige multiplier (never explodes past +125%)
        maxed = calculate_accolade_salary_breakdown(
            champions_titles=10, masters_titles=10, ewc_gauntlet_titles=10,
            intl_runners_up=10, regional_titles=10, tournament_mvps=10,
            mvp_count=50, svp_count=50,
            world_poty_count=3, regional_role_1st=3,
        )
        self.assertLessEqual(maxed["mult"], 2.25)
        self.assertEqual(maxed["bonus_pct"], 125)

        # Verify regional equality: identical player/stats/club tier => IDENTICAL market salary across VN, KR, NA_WEST, LATAM
        eq_kw = dict(
            bonus_rating=4, age=22, is_flex=True, is_igl=False,
            is_partner=True, owner_tier=3, roster_slot="starter",
            contract_years=2, salary_factor=1.05,
            champions_titles=1, masters_titles=1, tournament_mvps=1,
            world_poty_count=1, mvp_count=20, deterministic=True,
        )
        s_vn = calculate_dynamic_contract_offer(nationality="VN", club_region_slug="pacific", club_country_code="VN", **eq_kw)
        s_na = calculate_dynamic_contract_offer(nationality="NA_WEST", club_region_slug="americas", club_country_code="NA_WEST", **eq_kw)
        s_kr = calculate_dynamic_contract_offer(nationality="KR", club_region_slug="pacific", club_country_code="KR", **eq_kw)
        s_latam = calculate_dynamic_contract_offer(nationality="LATAM", club_region_slug="americas", club_country_code="LATAM", **eq_kw)
        self.assertEqual(s_vn["salary"], s_na["salary"])
        self.assertEqual(s_vn["salary"], s_kr["salary"])
        self.assertEqual(s_vn["salary"], s_latam["salary"])

        # Verify progressive Luxury Tax brackets
        from engine.finance import compute_luxury_tax_k
        self.assertEqual(compute_luxury_tax_k(1800, 2000), 0)
        self.assertEqual(compute_luxury_tax_k(2000, 2000), 0)
        self.assertEqual(compute_luxury_tax_k(2600, 2000), 210)   # 600 * 0.35
        self.assertEqual(compute_luxury_tax_k(3200, 2000), 600)   # 210 + 600 * 0.65
        self.assertEqual(compute_luxury_tax_k(3500, 2000), 900)   # 600 + 300 * 1.00

        # Verify proven teenage world champ gets no age<=18 rookie discount
        teen_champ = calculate_dynamic_contract_offer(
            bonus_rating=5, age=18, is_flex=True, is_igl=False,
            nationality="VN", club_region_slug="pacific", club_country_code="VN",
            is_partner=True, owner_tier=3, roster_slot="starter",
            contract_years=2, salary_factor=0.80,
            champions_titles=2, masters_titles=2, tournament_mvps=4,
            world_poty_count=2, mvp_count=50, deterministic=True,
        )
        self.assertGreaterEqual(teen_champ["salary"], 1200)
        self.assertGreaterEqual(teen_champ["salary_factor"], 1.10)

        # Verify locked mid-contract superstar severely underpaid triggers renegotiation
        underpaid_star = {
            "id": 999001, "ign": "FakerTest", "status": "active", "club_id": 1,
            "club": {"short_code": "T1", "region_slug": "pacific"},
            "age": 22, "bonus_rating": 5, "primary_role": "Duelist", "is_flex": True,
            "is_igl": False, "nationality": "KR", "region_slug": "pacific",
            "roster_slot": "starter", "salary": 120, "contract_years": 3,
            "contract_end_year": 2030, "seasons_played": 2, "salary_factor": 1.0,
        }
        ev_reneg = evaluate_offseason_player_events(
            [underpaid_star], next_year=2029,
            player_accolades={999001: {"champions_titles": 1, "world_top10_count": 1}},
            rng=random.Random(7),
        )
        self.assertEqual(len(ev_reneg["contracts"]), 1)
        self.assertTrue(ev_reneg["contracts"][0]["is_renegotiation"])
        self.assertEqual(ev_reneg["contracts"][0]["action"], "renew")
        self.assertGreater(ev_reneg["contracts"][0]["proposed_salary"], 700)

        # 2. Seeded real-life champions carry prestige immediately on Day 1
        camp = create_campaign(name="Test Accolades Live", start_year=2027)
        self.cleanup_campaign_ids.append(camp.id)
        chronicle = CampaignPlayer.query.filter_by(campaign_id=camp.id, ign="Chronicle").first()
        ethan = CampaignPlayer.query.filter_by(campaign_id=camp.id, ign="Ethan").first()
        if chronicle:
            cd = chronicle.to_dict(current_year=2027)
            self.assertEqual(cd["accolades_summary"]["masters_titles"], 3)
            self.assertGreaterEqual(cd["accolade_bonus_pct"], 19)
        if ethan:
            ed = ethan.to_dict(current_year=2027)
            self.assertEqual(ed["accolades_summary"]["champions_titles"], 2)
            self.assertGreaterEqual(ed["accolade_bonus_pct"], 19)

        # 3. Campaign titles + Match MVP + SVP dynamically raise market_salary & profile payload
        regen = CampaignPlayer.query.filter_by(
            campaign_id=camp.id, status="active", roster_slot="starter", is_real_life=False
        ).first()
        if not regen:
            regen = CampaignPlayer.query.filter_by(
                campaign_id=camp.id, status="active", roster_slot="starter"
            ).first()
            regen.is_real_life = False
            db.session.commit()

        before_mkt = regen.to_dict(current_year=2027)["market_salary"]
        # Award 1 Champions title + 1 Grand Final MVP + 5 regular Match MVPs + 3 SVPs in campaign
        db.session.add(CampaignPlayerPlacement(
            campaign_id=camp.id, player_id=regen.id, club_id=regen.club_id,
            year=2027, stage_key="champion", tournament_name="VCT Champions 2027",
            club_code_snapshot="TST", club_name_snapshot="Test Club",
            roster_slot="starter", rank=1, rank_display="1st",
        ))
        for i in range(6):
            db.session.add(CampaignMatchRecord(
                campaign_id=camp.id, stage_key="champion", year=2027,
                stage_name="VCT Champions 2027", region_slug="global",
                match_key=f"champ_m{i}", round_name=("grand_final" if i == 5 else f"M{i}"), match_order=i,
                pair_low_id=regen.club_id, pair_high_id=regen.club_id,
                team_a_id=regen.club_id, team_b_id=regen.club_id,
                winner_id=regen.club_id, score_a=2, score_b=0,
                mvp_player_id=regen.id,
            ))
        for i in range(3):
            db.session.add(CampaignMatchRecord(
                campaign_id=camp.id, stage_key="stage1", year=2027,
                stage_name="VCT Stage 1", region_slug="pacific",
                match_key=f"st1_m{i}", round_name=f"S{i}", match_order=10 + i,
                pair_low_id=regen.club_id, pair_high_id=regen.club_id,
                team_a_id=regen.club_id, team_b_id=regen.club_id,
                winner_id=regen.club_id, score_a=1, score_b=2,
                svp_player_id=regen.id,
            ))
        db.session.commit()

        acc_map = build_campaign_accolades_map(camp.id, [regen])
        after_d = regen.to_dict(current_year=2027, accolades=acc_map.get(regen.id))
        self.assertEqual(after_d["accolades_summary"]["champions_titles"], 1)
        self.assertEqual(after_d["accolades_summary"]["tournament_mvps"], 1)
        self.assertEqual(after_d["accolades_summary"]["mvp_count"], 6)
        self.assertEqual(after_d["accolades_summary"]["svp_count"], 3)
        self.assertGreater(after_d["market_salary"], before_mkt * 1.15)
        self.assertGreater(after_d["accolade_bonus_pct"], 18)

        prof = get_player_profile_data(camp.id, regen.id)
        self.assertGreater(prof["player"]["market_salary"], before_mkt * 1.15)
        self.assertEqual(prof["player"]["accolade_bonus_pct"], after_d["accolade_bonus_pct"])


if __name__ == "__main__":
    unittest.main()
