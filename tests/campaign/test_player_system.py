"""
Comprehensive tests for Player System v2.0 (Đại Cập Nhật Tuyển Thủ):
- Legacy v1.x save blocking (DB + JSON import/export)
- 96-club seeding & lineup validity (5 starters, 4 core roles, <=2 cross-region imports, <= salary_cap)
- Strength formula: roster_base_rating = story_rating + player_bonus (0..+5, never negative)
- Role coverage & Flex wildcard + Salary Cap & Import Limit validation
- Domestic Identity preference on AI signings (KR/VN/BR/CN)
- Retirement & Comeback probability curves (35+ = 1e-13 = 0.00000000001%)
- Custom Player creation & Pre-Season Approval Draft / Commit / Year Rollover
"""

import json
import random
import unittest
from app import create_app
from models import (
    db, Campaign, CampaignClubState, CampaignPlayer, CampaignStage,
    CampaignStagePlacement, CampaignPlayerTeamStint, CampaignPlayerPlacement,
    CampaignPlayerEvent, CampaignTransferLog, CampaignMatchRecord, Club,
)
from engine.player_engine import (
    clamp_bonus,
    calculate_player_salary,
    check_4_roles_covered,
    validate_roster_lineup,
    get_club_import_openness,
    get_retirement_probability,
    get_comeback_probability,
    pick_ai_replacement_player,
    determine_club_offseason_posture,
    get_growth_threshold,
    get_warning_threshold,
    apply_merit_or_warning_delta,
    pick_match_mvp_and_svp,
    compute_stage_merit_awards,
)
from services.campaign_service import (
    create_campaign,
    advance_campaign_to_next_year,
    record_stage_placements,
    run_open_qualifier_stage,
    get_kickoff_data,
)
from services.campaign_export_service import export_campaign_save, import_campaign_save
from services.player_service import (
    get_campaign_clubs_roster_summary,
    get_club_roster_details,
    get_player_profile_data,
    get_campaign_transfer_logs,
    run_midseason_mini_shuffle,
    update_club_roster_bulk,
    create_custom_player,
    generate_preseason_personnel_draft,
    commit_preseason_personnel_decisions,
)


class TestPlayerSystemV2(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.app.config['TESTING'] = True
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

    def test_v1_campaign_blocking_and_delete(self):
        for legacy_ver in (1, 2):
            camp = create_campaign(name=f"Test Legacy Guard v{legacy_ver}", start_year=2027)
            self.cleanup_campaign_ids.append(camp.id)
            camp.schema_version = legacy_ver
            db.session.commit()

            self.assertFalse(camp.is_compatible)

            # Page view blocked with 409 incompatible page
            resp = self.client.get(f'/campaign/{camp.id}')
            self.assertEqual(resp.status_code, 409)
            html = resp.data.decode('utf-8')
            self.assertIn(f'v{legacy_ver}.x', html)

            # API route blocked with 400 JSON
            api_resp = self.client.get(f'/api/campaign/{camp.id}/players')
            self.assertEqual(api_resp.status_code, 400)
            api_data = json.loads(api_resp.data.decode('utf-8'))
            self.assertTrue(api_data.get('incompatible_v1'))

            # Export blocked
            with self.assertRaises(ValueError):
                export_campaign_save(camp.id)

            # Delete still allowed
            del_resp = self.client.post(f'/campaign/{camp.id}/delete')
            self.assertIn(del_resp.status_code, (302, 200))
            self.assertIsNone(db.session.get(Campaign, camp.id))
            self.cleanup_campaign_ids.remove(camp.id)

    def test_campaign_v2_seeds_96_valid_rosters(self):
        camp = create_campaign(name="Test Seeding v3.0", start_year=2027)
        self.cleanup_campaign_ids.append(camp.id)

        self.assertEqual(camp.schema_version, 4)
        self.assertTrue(camp.is_compatible)

        total_players = CampaignPlayer.query.filter_by(campaign_id=camp.id).count()
        self.assertGreaterEqual(total_players, 500)

        summaries = get_campaign_clubs_roster_summary(camp.id)
        club_states = CampaignClubState.query.filter_by(campaign_id=camp.id).all()
        self.assertEqual(len(club_states), 96)

        for cs in club_states:
            s = summaries.get(cs.club_id)
            self.assertIsNotNone(s, f"Missing roster summary for club_id={cs.club_id}")
            self.assertEqual(s['starter_count'], 5, f"{cs.club.short_code} does not have 5 starters")
            self.assertTrue(s['roles_ok'], f"{cs.club.short_code} missing roles: {s['missing_roles']}")
            self.assertLessEqual(s['payroll'], cs.salary_cap, f"{cs.club.short_code} over cap")
            self.assertGreaterEqual(cs.player_bonus, 0)
            self.assertLessEqual(
                cs.roster_base_rating, 97,
                f"{cs.club.short_code} over-inflated roster_base_rating={cs.roster_base_rating}"
            )
            self.assertGreaterEqual(cs.roster_base_rating, 65)

        # Verify updated 2027 off-season / rumored-confirmed rosters are properly seeded
        expected_club_players = [
            ('PRX', 'primmie'),
            ('T1', 'TenZ'),
            ('GEN', 'MaKo'),
            ('CR', 'Meiy'),
            ('GAM', 'crazyguy'),
            ('G2', 'HYUNMIN'),
            ('LEV', 'erde'),
            ('NRG', 'zekken'),
            ('SEN', 'keiko'),
            ('100T', 'Timotino'),
            ('FNC', 'valyn'),
            ('M8', 'Alfajer'),
            ('FUT', 'aspas'),
            ('KC', 'dos9'),
            ('XLG', 'ZmjjKK'),
            ('TE', 'CHICHOO'),
            ('BLG', 'Smoggy'),
            ('AG', 'Jinggg'),
            ('EDG', 'Rossy'),
            ('WBG', 'Lysoar'),
            ('TYL', 'slowly'),
        ]
        for club_code, ign in expected_club_players:
            p = CampaignPlayer.query.join(Club).filter(
                CampaignPlayer.campaign_id == camp.id,
                Club.short_code == club_code,
                CampaignPlayer.ign == ign,
                CampaignPlayer.roster_slot == 'starter',
            ).first()
            self.assertIsNotNone(p, f"Expected 2027 starter '{ign}' on '{club_code}'")

    def test_prx_strength_formula_and_bonus_clamp(self):
        self.assertEqual(clamp_bonus(-4), 0)
        self.assertEqual(clamp_bonus(0), 0)
        self.assertEqual(clamp_bonus(5), 5)
        self.assertEqual(clamp_bonus(9), 5)

        camp = create_campaign(name="Test Strength PRX", start_year=2027)
        self.cleanup_campaign_ids.append(camp.id)

        prx_club = Club.query.filter_by(short_code='PRX').first()
        self.assertIsNotNone(prx_club)
        cs = CampaignClubState.query.filter_by(campaign_id=camp.id, club_id=prx_club.id).first()
        cs.story_rating = 90
        cs.form_modifier = 0
        cs.salary_cap = 1500
        db.session.commit()

        # Clear PRX current starters to FA cleanly and create exact 5 players: 3x(+2), 2x(+0) covering 4 roles
        for old_p in CampaignPlayer.query.filter_by(campaign_id=camp.id, club_id=prx_club.id).all():
            old_p.club_id = None
            old_p.status = 'free_agent'
            old_p.roster_slot = 'free_agent'
        db.session.commit()

        spec = [
            ('PRX_Test_1', 'Duelist', 2),
            ('PRX_Test_2', 'Initiator', 2),
            ('PRX_Test_3', 'Controller', 2),
            ('PRX_Test_4', 'Sentinel', 0),
            ('PRX_Test_5', 'Duelist', 0),
        ]
        created_ids = []
        for ign, role, b in spec:
            p = create_custom_player(camp.id, {
                'ign': ign,
                'age': 21,
                'nationality': 'SG_MY',
                'primary_role': role,
                'bonus_rating': b,
                'is_flex': False,
            })
            created_ids.append(p['id'])

        details = update_club_roster_bulk(camp.id, prx_club.id, starter_ids=created_ids, bench_ids=[])
        db.session.refresh(cs)
        self.assertEqual(cs.player_bonus, 6)
        self.assertEqual(cs.roster_base_rating, 96)
        self.assertEqual(cs.effective_rating, 96)
        self.assertEqual(details['club_state']['roster_base_rating'], 96)

        cs.form_modifier = 3
        db.session.commit()
        self.assertEqual(cs.effective_rating, 99)

    def test_role_coverage_flex_salary_and_import_validation(self):
        # 1. Missing Controller fails
        lineup_missing_ctrl = [
            {'ign': 'A', 'primary_role': 'Duelist', 'is_flex': False, 'bonus_rating': 1, 'salary': 110, 'nationality': 'KR', 'region_slug': 'pacific'},
            {'ign': 'B', 'primary_role': 'Duelist', 'is_flex': False, 'bonus_rating': 1, 'salary': 110, 'nationality': 'KR', 'region_slug': 'pacific'},
            {'ign': 'C', 'primary_role': 'Initiator', 'is_flex': False, 'bonus_rating': 1, 'salary': 110, 'nationality': 'KR', 'region_slug': 'pacific'},
            {'ign': 'D', 'primary_role': 'Sentinel', 'is_flex': False, 'bonus_rating': 1, 'salary': 110, 'nationality': 'KR', 'region_slug': 'pacific'},
            {'ign': 'E', 'primary_role': 'Sentinel', 'is_flex': False, 'bonus_rating': 1, 'salary': 110, 'nationality': 'KR', 'region_slug': 'pacific'},
        ]
        ok, errs, metrics = validate_roster_lineup(lineup_missing_ctrl, [], 'KR', 'pacific', 1200)
        self.assertFalse(ok)
        self.assertIn('Controller', metrics['missing_roles'])

        # 2. Replacing one Sentinel with Flex passes all 4 roles
        lineup_with_flex = list(lineup_missing_ctrl)
        lineup_with_flex[4] = {
            'ign': 'E_Flex', 'primary_role': 'Flex', 'is_flex': True,
            'bonus_rating': 2, 'salary': calculate_player_salary(2, True, 'starter'),
            'nationality': 'KR', 'region_slug': 'pacific',
        }
        ok2, errs2, _ = validate_roster_lineup(lineup_with_flex, [], 'KR', 'pacific', 1200)
        self.assertTrue(ok2, f"Expected Flex lineup valid, got: {errs2}")

        # 3. Exceeding salary cap fails
        expensive = [dict(p, bonus_rating=5, salary=550) for p in lineup_with_flex]
        ok3, errs3, _ = validate_roster_lineup(expensive, [], 'KR', 'pacific', 1200)
        self.assertFalse(ok3)
        self.assertTrue(any('quỹ lương' in e for e in errs3))

        # 4. Exceeding 2 cross-region imports fails
        too_many_imports = [
            dict(lineup_with_flex[0], region_slug='emea', nationality='FR'),
            dict(lineup_with_flex[1], region_slug='emea', nationality='UK_NORD'),
            dict(lineup_with_flex[2], region_slug='americas', nationality='NA_EAST'),
            lineup_with_flex[3],
            lineup_with_flex[4],
        ]
        ok4, errs4, m4 = validate_roster_lineup(too_many_imports, [], 'KR', 'pacific', 1500)
        self.assertFalse(ok4)
        self.assertEqual(m4['import_count'], 3)

    def test_domestic_identity_preference_for_strict_regions(self):
        self.assertLessEqual(get_club_import_openness('T1', 'KR'), 0.15)
        self.assertLessEqual(get_club_import_openness('VNTeam', 'VN'), 0.15)

        domestic_fa = {
            'id': 1, 'ign': 'KR_Rookie', 'nationality': 'KR', 'region_slug': 'pacific',
            'primary_role': 'Controller', 'is_flex': False, 'bonus_rating': 2, 'salary': 180, 'age': 19,
        }
        foreign_fa = {
            'id': 2, 'ign': 'EU_Star', 'nationality': 'FR', 'region_slug': 'emea',
            'primary_role': 'Controller', 'is_flex': False, 'bonus_rating': 2, 'salary': 180, 'age': 21,
        }

        kr_picks = 0
        rng = random.Random(42)
        for _ in range(30):
            chosen = pick_ai_replacement_player(
                free_agents=[foreign_fa, domestic_fa],
                needed_roles=['Controller'],
                club_short_code='T1',
                club_country_code='KR',
                club_region_slug='pacific',
                current_foreign_count=0,
                remaining_budget=1400,
                rng=rng,
            )
            if chosen and chosen['id'] == 1:
                kr_picks += 1

        self.assertGreaterEqual(kr_picks, 24, f"Expected strict domestic preference for KR club, got {kr_picks}/30")

    def test_retirement_and_comeback_probability_curves(self):
        # Comeback requires at least 1 year retired
        self.assertEqual(get_comeback_probability(24, years_retired=0), 0.0)

        p24 = get_comeback_probability(24, years_retired=2)
        p27 = get_comeback_probability(27, years_retired=2)
        p32 = get_comeback_probability(32, years_retired=2)
        p35 = get_comeback_probability(35, years_retired=2)
        p40 = get_comeback_probability(40, years_retired=5)

        self.assertGreater(p24, p27)
        self.assertGreater(p27, p32)
        self.assertGreater(p32, p35)
        # 35+ exact probability: 0.00000000001% = 1e-13
        self.assertAlmostEqual(p35, 1e-13, places=16)
        self.assertAlmostEqual(p40, 1e-13, places=16)

        # Retirement curve: sharp jump at 27 for Non-IGL (hard cap 33+), extended longevity for IGL (96% at 35, hard cap 36+)
        self.assertAlmostEqual(get_retirement_probability(26, 4, 'active', is_igl=False), 0.035, places=4)
        self.assertGreaterEqual(get_retirement_probability(27, 4, 'active', is_igl=False), 0.20)
        self.assertLess(
            get_retirement_probability(19, 1, 'active', is_igl=False),
            get_retirement_probability(27, 4, 'active', is_igl=False),
        )
        self.assertLess(
            get_retirement_probability(27, 4, 'active', is_igl=False),
            get_retirement_probability(32, 8, 'active', is_igl=False),
        )
        self.assertLess(get_retirement_probability(32, 8, 'active', is_igl=False), 1.0)
        self.assertEqual(get_retirement_probability(33, 8, 'active', is_igl=False), 1.0)

        for age in range(27, 36):
            self.assertLess(
                get_retirement_probability(age, 6, 'active', is_igl=True),
                get_retirement_probability(age, 6, 'active', is_igl=False),
                f"Expected IGL retirement prob < Non-IGL at age {age}",
            )
        self.assertAlmostEqual(get_retirement_probability(35, 10, 'active', is_igl=True), 0.96, places=4)
        self.assertEqual(get_retirement_probability(36, 10, 'active', is_igl=True), 1.0)

        # Non-IGL retired >= 33 drops to 1e-13 comeback, while IGL at 33 retains slight >1e-13 comeback
        self.assertAlmostEqual(get_comeback_probability(33, years_retired=2, is_igl=False), 1e-13, places=16)
        self.assertGreater(get_comeback_probability(33, years_retired=2, is_igl=True), 1e-6)

    def test_preseason_draft_approval_reject_and_rollover(self):
        camp = create_campaign(name="Test Preseason Flow", start_year=2027)
        self.cleanup_campaign_ids.append(camp.id)

        # Pick 2 players and build explicit approval/rejection decisions
        active_sample = CampaignPlayer.query.filter_by(campaign_id=camp.id, status='active').limit(2).all()
        retire_yes = active_sample[0]
        retire_no = active_sample[1]
        old_age_yes = retire_yes.age
        old_age_no = retire_no.age

        draft = generate_preseason_personnel_draft(camp.id, target_year=2028)
        self.assertEqual(draft['target_year'], 2028)
        self.assertIn('rookies', draft)
        self.assertGreaterEqual(len(draft['rookies']), 8)

        decisions = {
            'retirements': [
                {'player_id': retire_yes.id, 'approved': True, 'reason': 'Test Approved Retirement'},
                {'player_id': retire_no.id, 'approved': False, 'reason': 'User Vetoed Retirement'},
            ],
            'comebacks': [],
            'role_evolutions': [],
            'rating_changes': [],
            'rookies': [
                {
                    'ign': 'DebutStarVN28',
                    'age': 18,
                    'nationality': 'VN',
                    'region_slug': 'pacific',
                    'primary_role': 'Duelist',
                    'bonus_rating': 2,
                    'is_flex': False,
                    'approved': True,
                }
            ],
        }

        res = advance_campaign_to_next_year(camp.id, personnel_decisions=decisions)
        self.assertEqual(res['new_year'], 2028)

        db.session.refresh(retire_yes)
        db.session.refresh(retire_no)
        self.assertEqual(retire_yes.status, 'retired')
        self.assertEqual(retire_yes.age, old_age_yes + 1)

        # Vetoed retirement stays active/re-signed and aged by +1
        self.assertNotEqual(retire_no.status, 'retired')
        self.assertEqual(retire_no.age, old_age_no + 1)

        # Approved debut rookie exists in DB
        rookie_db = CampaignPlayer.query.filter_by(campaign_id=camp.id, ign='DebutStarVN28').first()
        self.assertIsNotNone(rookie_db)
        self.assertEqual(rookie_db.bonus_rating, 2)

        # Ensure all 96 clubs still valid after AI offseason transfers!
        summaries = get_campaign_clubs_roster_summary(camp.id)
        for cs in CampaignClubState.query.filter_by(campaign_id=camp.id).all():
            s = summaries.get(cs.club_id)
            self.assertIsNotNone(s)
            self.assertEqual(s['starter_count'], 5, f"Year 2 {cs.club.short_code} starter count mismatch")
            self.assertTrue(s['roles_ok'], f"Year 2 {cs.club.short_code} missing roles: {s['missing_roles']}")

    def test_player_career_history_transfer_achievements_export_and_backfill(self):
        """Verify full player career history across club transfers, trophies, backfill, export/import, and API."""
        camp = create_campaign(name="Test Player Career Dossier", start_year=2027)
        prx = Club.query.filter_by(short_code='PRX').first()
        gen = Club.query.filter_by(short_code='GEN').first()
        self.assertIsNotNone(prx)
        self.assertIsNotNone(gen)

        # Pick star player starting in PRX
        prx_starters = CampaignPlayer.query.filter_by(
            campaign_id=camp.id, club_id=prx.id, status='active', roster_slot='starter'
        ).all()
        star = prx_starters[0]

        # 1. Verify initial seeded stint + debut event exist from campaign creation
        prof_init = get_player_profile_data(camp.id, star.id)
        self.assertIsNotNone(prof_init)
        self.assertEqual(len(prof_init['team_history']), 1)
        self.assertEqual(prof_init['team_history'][0]['club_code'], 'PRX')
        self.assertTrue(prof_init['team_history'][0]['is_current'])
        self.assertGreaterEqual(len(prof_init['timeline']), 1)

        # 2. PRX wins Masters 2027 -> trophy anchored to PRX
        s_mas = CampaignStage(
            campaign_id=camp.id, year=2027, stage_key='master',
            stage_name='VCT Masters Busan 2027', status='completed',
            stage_data=json.dumps({
                'result': {
                    'tournament_name': 'VCT Masters Busan 2027',
                    'standings': [
                        {'team': {'id': prx.id}, 'rank': 1, 'matches_won': 5, 'matches_lost': 1},
                        {'team': {'id': gen.id}, 'rank': 2, 'matches_won': 4, 'matches_lost': 2},
                    ],
                }
            }),
        )
        db.session.add(s_mas)
        db.session.commit()
        record_stage_placements(camp.id, 'master', year=2027)

        # 3. Advance to Year 2028: Move star to Free Agent, sign star to GEN (fitting role & cap)
        camp.current_year = 2028
        db.session.commit()

        # Replace star temporarily in PRX with an affordable Flex/same-role FA to keep PRX valid
        cheap_fa = CampaignPlayer.query.filter(
            CampaignPlayer.campaign_id == camp.id,
            CampaignPlayer.status == 'free_agent',
            CampaignPlayer.bonus_rating == 0,
            CampaignPlayer.primary_role == star.primary_role,
        ).first()
        if not cheap_fa:
            cheap_fa_d = create_custom_player(camp.id, {
                'ign': 'TempSubPRX', 'age': 20, 'nationality': 'SG_MY',
                'primary_role': star.primary_role, 'bonus_rating': 0,
            })
            cheap_fa = db.session.get(CampaignPlayer, cheap_fa_d['id'])

        new_prx_ids = [p.id for p in prx_starters if p.id != star.id] + [cheap_fa.id]
        update_club_roster_bulk(camp.id, prx.id, starter_ids=new_prx_ids, bench_ids=[])

        # Sign star into GEN replacing GEN's weakest player of matching role (or bench/starter)
        gen_starters = CampaignPlayer.query.filter_by(
            campaign_id=camp.id, club_id=gen.id, status='active', roster_slot='starter'
        ).all()
        gen_drop = next((p for p in gen_starters if p.primary_role == star.primary_role), gen_starters[-1])
        # Ensure GEN has salary cap headroom in this synthetic transfer test
        # (use explicit contract_terms salary so random salary_factor/accolades don't flake cap checks)
        gen_cs = CampaignClubState.query.filter_by(campaign_id=camp.id, club_id=gen.id).first()
        star.is_flex = True
        star.salary = calculate_player_salary(star.bonus_rating, True, 'starter')
        gen_new_ids = [p.id for p in gen_starters if p.id != gen_drop.id] + [star.id]
        projected_gen = sum(p.salary for p in gen_starters if p.id != gen_drop.id) + star.salary
        if gen_cs and (gen_cs.salary_cap or 1200) < projected_gen + 100:
            gen_cs.salary_cap = projected_gen + 100
        db.session.commit()
        update_club_roster_bulk(
            camp.id, gen.id, starter_ids=gen_new_ids, bench_ids=[],
            contract_terms={str(star.id): {'salary': star.salary}},
        )

        # 4. Preseason events (role evolution + rating change + retirement + comeback) log timeline
        commit_preseason_personnel_decisions(
            camp.id,
            decisions={
                'retirements': [],
                'comebacks': [],
                'role_evolutions': [{
                    'player_id': star.id,
                    'new_role': 'Flex',
                    'new_is_flex': True,
                    'reason': 'Thích nghi đa dạng chiến thuật',
                    'approved': True,
                }],
                'rating_changes': [{
                    'player_id': star.id,
                    'new_bonus': min(5, star.bonus_rating + 1),
                    'reason': 'Thăng hoa sau chức vô địch',
                    'approved': True,
                }],
                'rookies': [],
            },
            target_year=2028,
            run_ai_transfers=False,
        )

        # 5. GEN wins Champions 2028 -> Masters 2027 remains PRX, Champions 2028 belongs to GEN!
        s_champ = CampaignStage(
            campaign_id=camp.id, year=2028, stage_key='champion',
            stage_name='VALORANT Champions 2028', status='completed',
            stage_data=json.dumps({
                'result': {
                    'tournament_name': 'VALORANT Champions 2028',
                    'standings': [
                        {'team': {'id': gen.id}, 'rank': 1, 'matches_won': 6, 'matches_lost': 0},
                        {'team': {'id': prx.id}, 'rank': 2, 'matches_won': 4, 'matches_lost': 2},
                    ],
                }
            }),
        )
        db.session.add(s_champ)
        db.session.commit()
        record_stage_placements(camp.id, 'champion', year=2028)

        prof = get_player_profile_data(camp.id, star.id)
        summary = prof['career_summary']
        self.assertEqual(summary['teams_count'], 2)
        self.assertEqual(summary['masters_titles'], 1)
        self.assertEqual(summary['champions_titles'], 1)
        self.assertEqual(summary['total_titles'], 2)
        self.assertGreater(summary['approx_winnings'], 0)

        ach_by_key = {(a['year'], a['stage_key']): a for a in prof['achievements']}
        self.assertEqual(ach_by_key[(2027, 'master')]['club_code'], 'PRX')
        self.assertEqual(ach_by_key[(2028, 'champion')]['club_code'], 'GEN')
        self.assertEqual(prof['team_history'][0]['club_code'], 'GEN')
        self.assertTrue(prof['team_history'][0]['is_current'])
        self.assertEqual(prof['team_history'][1]['club_code'], 'PRX')
        self.assertFalse(prof['team_history'][1]['is_current'])
        self.assertIn('role_evolution', [e['event_type'] for e in prof['timeline']])

        # 6. Export/Import preserves stints, placements, events
        exported = export_campaign_save(camp.id)
        self.assertGreater(len(exported['player_stints']), 0)
        self.assertGreater(len(exported['player_placements']), 0)
        self.assertGreater(len(exported['player_events']), 0)

        imported = import_campaign_save(exported, custom_name="Test Imported Career Save")
        imp_star = CampaignPlayer.query.filter_by(campaign_id=imported.id, ign=star.ign).first()
        self.assertIsNotNone(imp_star)
        imp_prof = get_player_profile_data(imported.id, imp_star.id)
        self.assertEqual(imp_prof['career_summary']['total_titles'], 2)
        self.assertEqual(imp_prof['career_summary']['teams_count'], 2)

        # 7. Simulate pre-update v2.0 save backfill (wipe player history tables on imported, reload profile)
        CampaignPlayerTeamStint.query.filter_by(campaign_id=imported.id).delete()
        CampaignPlayerPlacement.query.filter_by(campaign_id=imported.id).delete()
        CampaignPlayerEvent.query.filter_by(campaign_id=imported.id).delete()
        db.session.commit()

        backfilled_prof = get_player_profile_data(imported.id, imp_star.id)
        self.assertGreaterEqual(len(backfilled_prof['team_history']), 1)
        self.assertGreaterEqual(len(backfilled_prof['achievements']), 1)

        # 8. Check API endpoint & HTML modal presence + Cascade delete cleanliness
        api_resp = self.client.get(f"/api/campaign/{camp.id}/players/{star.id}/profile")
        self.assertEqual(api_resp.status_code, 200)
        api_json = api_resp.get_json()
        self.assertTrue(api_json.get('success'))
        self.assertEqual(api_json['profile']['career_summary']['total_titles'], 2)

        bad_resp = self.client.get(f"/api/campaign/{camp.id}/players/9999999/profile")
        self.assertEqual(bad_resp.status_code, 404)

        page_resp = self.client.get(f"/campaign/{camp.id}/team/{gen.id}")
        self.assertEqual(page_resp.status_code, 200)
        self.assertIn('id="player-profile-modal"', page_resp.get_data(as_text=True))

        # Cascade delete campaign cleans up all child history rows
        db.session.delete(imported)
        db.session.commit()
        self.assertEqual(CampaignPlayerTeamStint.query.filter_by(campaign_id=imported.id).count(), 0)
        self.assertEqual(CampaignPlayerPlacement.query.filter_by(campaign_id=imported.id).count(), 0)
        self.assertEqual(CampaignPlayerEvent.query.filter_by(campaign_id=imported.id).count(), 0)
        self.assertEqual(CampaignTransferLog.query.filter_by(campaign_id=imported.id).count(), 0)

    def test_realistic_rostermania_transfers_and_postures(self):
        """Verify organic Rostermania transfers (club-to-club, benching, brotherhood, superteam, midseason)
        keep all 96 clubs 100% valid and record complete player history + transfer feed."""
        # 1. Verify posture distributions for champions vs struggling brotherhood/superteam
        star_team = [{'bonus_rating': 3, 'seasons_played': 1} for _ in range(5)]
        veteran_team = [{'bonus_rating': 1, 'seasons_played': 4} for _ in range(5)]

        rng = random.Random(42)
        champ_postures = [
            determine_club_offseason_posture('PRX', 'SG_MY', 'pacific', True, star_team, best_intl_rank=1, rng=rng)['posture']
            for _ in range(100)
        ]
        self.assertGreater(champ_postures.count('reign'), 75)

        struggle_superteam = [
            determine_club_offseason_posture('NRG', 'NA', 'americas', True, star_team, best_intl_rank=None, best_regional_rank=8, consecutive_poor_years=0, rng=rng)['posture']
            for _ in range(200)
        ]
        self.assertIn('superteam_patience', struggle_superteam)

        struggle_vet_yr1 = [
            determine_club_offseason_posture('GAM', 'VN', 'pacific', False, veteran_team, best_intl_rank=None, best_regional_rank=9, consecutive_poor_years=0, rng=rng)['posture']
            for _ in range(200)
        ]
        struggle_vet_yr2 = [
            determine_club_offseason_posture('GAM', 'VN', 'pacific', False, veteran_team, best_intl_rank=None, best_regional_rank=9, consecutive_poor_years=1, rng=rng)['posture']
            for _ in range(200)
        ]
        self.assertGreater(struggle_vet_yr1.count('brotherhood'), struggle_vet_yr2.count('brotherhood'))

        # 2. Live 2-season Rostermania across 96 clubs
        camp = create_campaign(name="Test Rostermania Market", start_year=2027)

        # Seed varied Season 1 placements (top winners + bottom teams)
        pac_clubs = [cs.club for cs in CampaignClubState.query.filter_by(campaign_id=camp.id).all() if cs.club and cs.club.region.slug == 'pacific']
        for idx, c in enumerate(pac_clubs):
            db.session.add(CampaignStagePlacement(
                campaign_id=camp.id, year=2027, stage_key='stage1',
                tournament_name='VCT Stage 1 PACIFIC 2027', region_slug='pacific',
                club_id=c.id, rank=idx + 1, rank_display=f"{idx + 1}",
                prize_money=100000 if idx == 0 else 0,
            ))
        db.session.commit()

        # Trigger mid-season mini shuffle cleanly once & verify idempotency
        mid_cnt = run_midseason_mini_shuffle(camp.id, year=2027)
        self.assertEqual(run_midseason_mini_shuffle(camp.id, year=2027), 0)
        self.assertGreaterEqual(mid_cnt, 0)

        # Run Pre-Season Draft -> Commit into 2028
        draft = generate_preseason_personnel_draft(camp.id, target_year=2028)
        self.assertIn('transfers', draft)
        self.assertIn('transfer_summary', draft)
        self.assertGreater(len(draft['transfers']), 10)

        # Confirm mix of real VCT transfer behaviors occurred
        act_types = {m['action_type'] for m in draft['transfers']}
        self.assertTrue(len(act_types & {'club_transfer', 'benched', 'signed_fa', 'released'}) >= 2)
        self.assertTrue(
            draft['transfer_summary']['brotherhood_count'] + draft['transfer_summary']['superteam_count'] > 0
        )

        # Veto 1 proposed transfer (if club_transfer exists) to test safety pass handles vetoes without breaking 96 rosters
        for mv in draft['transfers']:
            if mv['action_type'] == 'club_transfer':
                mv['approved'] = False
                break

        res = commit_preseason_personnel_decisions(camp.id, decisions=draft, target_year=2028, run_ai_transfers=True)
        self.assertTrue(res['success'])
        self.assertGreater(res['rostermania_moves_count'], 0)

        from engine.player_engine import is_cross_region_import
        # Verify ALL 96 clubs remain strictly valid (5 starters, 4 roles, <= 2 imports, <= salary cap)
        summaries = get_campaign_clubs_roster_summary(camp.id)
        for cs in CampaignClubState.query.filter_by(campaign_id=camp.id).all():
            s = summaries.get(cs.club_id)
            self.assertIsNotNone(s)
            self.assertEqual(s['starter_count'], 5, f"Club {cs.club.short_code} invalid starters")
            self.assertTrue(s['roles_ok'], f"Club {cs.club.short_code} missing roles: {s['missing_roles']}")
            reg_slug = cs.club.region.slug if cs.club and cs.club.region else 'pacific'
            starters_db = CampaignPlayer.query.filter_by(campaign_id=camp.id, club_id=cs.club_id, status='active', roster_slot='starter').all()
            imp_cnt = sum(1 for sp in starters_db if is_cross_region_import(sp.nationality, reg_slug))
            self.assertLessEqual(imp_cnt, 2, f"Club {cs.club.short_code} exceeded imports")
            self.assertLessEqual(s['payroll'], cs.salary_cap or 1200, f"Club {cs.club.short_code} over cap")

        # Verify Transfer Feed API works & Export/Import preserves transfer_logs
        tr_resp = self.client.get(f"/api/campaign/{camp.id}/transfers?year=2028")
        self.assertEqual(tr_resp.status_code, 200)
        tr_json = tr_resp.get_json()
        self.assertTrue(tr_json.get('success'))
        self.assertGreater(tr_json['total'], 0)

        exported = export_campaign_save(camp.id)
        self.assertEqual(len(exported['transfer_logs']), CampaignTransferLog.query.filter_by(campaign_id=camp.id).count())
        imported = import_campaign_save(exported, custom_name="Test Imported Rostermania")
        self.assertEqual(
            CampaignTransferLog.query.filter_by(campaign_id=imported.id).count(),
            len(exported['transfer_logs']),
        )

    def test_player_merit_stars_and_warning_strikes_system(self):
        """
        Verify Flexible Merit Stars (⭐ Thưởng Ảo) & Warning Strikes (⚠️ Cảnh Cáo):
        1. Pure delta helper: thresholds, star/warning mutual cancellation, 0..5 clamping.
        2. 6-trophy dominant season (GAM sweeping Kickoff/Major/Stage1/Master/EWC/Stage2) awards stars & real +1/+2 upgrades.
        3. Mid-season bonus upgrade updates cs.player_bonus immediately while freezing salary until offseason.
        4. Slumping bottom club with bonus>=1 starters accumulates ⚠️ and drops -1 (never below 0).
        5. Idempotent player_merits_applied prevents re-confirm double-farming; Export/Import preserves points & flags.
        """
        # 1. Pure engine tests for apply_merit_or_warning_delta
        # Start at bonus=0, gp=0, wp=0 -> +1⭐ => bonus=0, gp=1, wp=0, delta=0
        r1 = apply_merit_or_warning_delta(0, 0, 0, delta_stars=1)
        self.assertEqual((r1['new_bonus'], r1['new_growth_points'], r1['new_warning_points'], r1['bonus_delta']), (0, 1, 0, 0))
        # Second ⭐ reaches threshold (0 -> 2⭐) => promotes to +1, gp=0
        r2 = apply_merit_or_warning_delta(r1['new_bonus'], r1['new_growth_points'], r1['new_warning_points'], delta_stars=1)
        self.assertEqual((r2['new_bonus'], r2['new_growth_points'], r2['new_warning_points'], r2['bonus_delta']), (1, 0, 0, 1))

        # Warning + Star mutual cancellation at bonus=2, wp=2
        r3 = apply_merit_or_warning_delta(2, 0, 2, delta_stars=1)
        self.assertEqual((r3['new_bonus'], r3['new_growth_points'], r3['new_warning_points'], r3['bonus_delta']), (2, 0, 1, 0))
        r4 = apply_merit_or_warning_delta(2, 1, 0, delta_warnings=1)
        self.assertEqual((r4['new_bonus'], r4['new_growth_points'], r4['new_warning_points'], r4['bonus_delta']), (2, 0, 0, 0))

        # Slump threshold at bonus=1 is 3⚠️ -> drop to 0
        r5 = apply_merit_or_warning_delta(1, 0, 2, delta_warnings=1)
        self.assertEqual((r5['new_bonus'], r5['new_growth_points'], r5['new_warning_points'], r5['bonus_delta']), (0, 0, 0, -1))

        # Floor clamping at bonus=0: warnings never take bonus negative or accumulate past 0
        r6 = apply_merit_or_warning_delta(0, 0, 0, delta_warnings=3, direct_bonus_delta=-1)
        self.assertEqual((r6['new_bonus'], r6['new_growth_points'], r6['new_warning_points'], r6['bonus_delta']), (0, 0, 0, 0))
        self.assertTrue(r6['at_floor_zero'])

        # Ceiling clamping at bonus=5: excess cleared cleanly
        r7 = apply_merit_or_warning_delta(5, 0, 0, delta_stars=3, direct_bonus_delta=1)
        self.assertEqual((r7['new_bonus'], r7['new_growth_points'], r7['new_warning_points'], r7['bonus_delta']), (5, 0, 0, 0))
        self.assertTrue(r7['at_cap_max'])

        # 2. Campaign integration: 6-trophy dominant season + slumping bottom club
        camp = create_campaign(name="Test Merit Warning System", start_year=2027)
        gam = Club.query.filter_by(short_code='GAM').first()
        # Pick any club with some bonus>=1 starters as the slumping 0-5 bottom team
        slump_cs = (
            CampaignClubState.query.filter(
                CampaignClubState.campaign_id == camp.id,
                CampaignClubState.club_id != gam.id,
                CampaignClubState.player_bonus >= 2,
            ).first()
        )
        slump_club = db.session.get(Club, slump_cs.club_id)

        gam_starters_before = CampaignPlayer.query.filter_by(
            campaign_id=camp.id, club_id=gam.id, status='active', roster_slot='starter'
        ).order_by(CampaignPlayer.id.asc()).all()
        gam_initial_bonuses = {p.id: p.bonus_rating for p in gam_starters_before}
        gam_initial_salaries = {p.id: p.salary for p in gam_starters_before}
        gam_cs = CampaignClubState.query.filter_by(campaign_id=camp.id, club_id=gam.id).first()
        gam_initial_team_bonus = gam_cs.player_bonus

        # Give slump_club starters bonus>=2 if any is 0 so we clearly observe warnings accumulating
        slump_starters = CampaignPlayer.query.filter_by(
            campaign_id=camp.id, club_id=slump_club.id, status='active', roster_slot='starter'
        ).all()
        for sp in slump_starters:
            if sp.bonus_rating < 2:
                sp.bonus_rating = 2
        db.session.commit()
        slump_initial_sum = sum(sp.bonus_rating for sp in slump_starters)

        stages_6 = [
            ('kickoff', 'VCT Kickoff Pacific 2027', 'pacific'),
            ('master', 'VCT Masters Tokyo 2027', None),
            ('stage1', 'VCT Stage 1 Pacific 2027', 'pacific'),
            ('gauntlet', 'VCT Gauntlet Madrid 2027', None),
            ('ewc', 'Esports World Cup 2027', None),
            ('stage2', 'VCT Stage 2 Pacific 2027', 'pacific'),
        ]
        for s_key, s_name, reg_slug in stages_6:
            standings = [{'team': {'id': gam.id}, 'rank': 1, 'matches_won': 5, 'matches_lost': 0}]
            if reg_slug == 'pacific' or s_key in ('master', 'gauntlet', 'ewc'):
                standings.append({'team': {'id': slump_club.id}, 'rank': 12, 'matches_won': 0, 'matches_lost': 5})
            if s_key in ('kickoff', 'stage1', 'stage2'):
                stage_payload = {'regional_results': {reg_slug: {'standings': standings}}}
            else:
                stage_payload = {'result': {'tournament_name': s_name, 'standings': standings}}
            st = CampaignStage(
                campaign_id=camp.id,
                year=2027,
                stage_key=s_key,
                stage_name=s_name,
                status='completed',
                stage_data=json.dumps(stage_payload),
            )
            db.session.add(st)
            db.session.commit()
            record_stage_placements(camp.id, s_key, year=2027)

        db.session.expire_all()
        gam_starters_after = CampaignPlayer.query.filter_by(
            campaign_id=camp.id, club_id=gam.id, status='active', roster_slot='starter'
        ).order_by(CampaignPlayer.id.asc()).all()
        gam_cs_after = CampaignClubState.query.filter_by(campaign_id=camp.id, club_id=gam.id).first()

        # Verify winning 6 trophies produced real bonus upgrades OR clear ⭐ accumulation across GAM starters
        upgraded_players = [
            p for p in gam_starters_after
            if p.bonus_rating > gam_initial_bonuses[p.id]
        ]
        total_bonus_gained = sum(p.bonus_rating - gam_initial_bonuses[p.id] for p in gam_starters_after)
        self.assertGreaterEqual(len(upgraded_players), 1, "Winning 6 trophies must promote at least 1 GAM starter!")
        self.assertGreaterEqual(total_bonus_gained, 1)
        # Verify cs.player_bonus synced immediately while mid-season salaries stayed frozen
        self.assertEqual(gam_cs_after.player_bonus, sum(p.bonus_rating for p in gam_starters_after))
        self.assertGreater(gam_cs_after.player_bonus, gam_initial_team_bonus)
        for p in gam_starters_after:
            self.assertEqual(p.salary, gam_initial_salaries[p.id], "Mid-season salary must remain frozen!")

        # Verify slumping club lost rating or accumulated warning strikes (never below 0)
        slump_starters_after = CampaignPlayer.query.filter_by(
            campaign_id=camp.id, club_id=slump_club.id, status='active', roster_slot='starter'
        ).all()
        slump_after_sum = sum(sp.bonus_rating for sp in slump_starters_after)
        slump_total_warnings = sum(sp.warning_points for sp in slump_starters_after)
        self.assertTrue(
            slump_after_sum < slump_initial_sum or slump_total_warnings > 0,
            "Bottom 0-5 club must accumulate warning strikes or drop bonus!"
        )
        for sp in slump_starters_after:
            self.assertGreaterEqual(sp.bonus_rating, 0)

        # Verify merit_star / warning_strike / rating_change events recorded
        ev_types = {
            e.event_type for e in CampaignPlayerEvent.query.filter_by(campaign_id=camp.id, year=2027).all()
        }
        self.assertIn('merit_star', ev_types)

        # 5. Anti-farm idempotency: calling record_stage_placements again on kickoff does NOT award more stars/bonuses
        gam_snapshot = [(p.id, p.bonus_rating, p.growth_points, p.warning_points) for p in gam_starters_after]
        record_stage_placements(camp.id, 'kickoff', year=2027)
        db.session.expire_all()
        gam_recheck = CampaignPlayer.query.filter_by(
            campaign_id=camp.id, club_id=gam.id, status='active', roster_slot='starter'
        ).order_by(CampaignPlayer.id.asc()).all()
        self.assertEqual(
            gam_snapshot,
            [(p.id, p.bonus_rating, p.growth_points, p.warning_points) for p in gam_recheck],
        )

        # Verify Export/Import preserves growth_points, warning_points & player_merits_applied
        exported = export_campaign_save(camp.id)
        imported = import_campaign_save(exported, custom_name="Test Imported Merit System")
        imp_stages_applied = CampaignStage.query.filter_by(
            campaign_id=imported.id, player_merits_applied=True
        ).count()
        self.assertEqual(imp_stages_applied, len(stages_6))
        imp_gam_bonus = CampaignClubState.query.filter_by(campaign_id=imported.id, club_id=gam.id).first().player_bonus
        self.assertEqual(imp_gam_bonus, gam_cs_after.player_bonus)

    def test_match_mvp_svp_manual_reroll_merit_and_export(self):
        """
        Verify full Per-Match MVP (Winner) & Losing MVP/SVP (Loser) pipeline:
        1. Pure engine pick_match_mvp_and_svp & MVP-driven compute_stage_merit_awards (non-#1 MVP milestone + SVP shield).
        2. Real HTTP API: /match/mvp-context, manual selection via /kickoff/match/manual, /match/mvp swap & cheat rejection,
           score-flip stale MVP protection, /kickoff/match/sim re-roll, H2H MVP display fields, lock guard,
           Player Dossier match_mvp_count/match_svp_count, and Export/Import player ID remapping.
        """
        # 1. Pure engine tests
        team_w = [
            {'id': 1, 'ign': 'StarA', 'bonus_rating': 2, 'primary_role': 'Duelist', 'is_flex': False, 'age': 20},
            {'id': 2, 'ign': 'SupportA', 'bonus_rating': 0, 'primary_role': 'Controller', 'is_flex': False, 'age': 23},
        ]
        team_l = [
            {'id': 10, 'ign': 'CarryB', 'bonus_rating': 3, 'primary_role': 'Flex', 'is_flex': True, 'age': 21},
            {'id': 11, 'ign': 'AnchorB', 'bonus_rating': 1, 'primary_role': 'Sentinel', 'is_flex': False, 'age': 25},
        ]
        mvp_p, svp_p = pick_match_mvp_and_svp(team_w, team_l, score_win=2, score_lose=1, rng=random.Random(7))
        self.assertIn(mvp_p['id'], {1, 2})
        self.assertIn(svp_p['id'], {10, 11})

        # MVP milestone & SVP shield on synthetic Stage 1 results
        res_clubs = [
            {
                'club_id': 100, 'club_code': 'MID', 'tournament_name': 'Stage 1',
                'rank': 5, 'matches_won': 4, 'matches_lost': 2,
                'starters': [
                    {'id': 201, 'ign': 'Hero5th', 'bonus_rating': 1, 'age': 20},
                    {'id': 202, 'ign': 'Quiet5th', 'bonus_rating': 1, 'age': 22},
                ],
            },
            {
                'club_id': 101, 'club_code': 'BTM', 'tournament_name': 'Stage 1',
                'rank': 12, 'matches_won': 0, 'matches_lost': 5,
                'starters': [
                    {'id': 301, 'ign': 'SVPGod', 'bonus_rating': 3, 'age': 21},
                    {'id': 302, 'ign': 'Feeder', 'bonus_rating': 2, 'age': 26},
                ],
            },
        ]
        awards = compute_stage_merit_awards(
            'stage1',
            res_clubs,
            match_mvp_counts={201: 3},   # 3x Match MVP on 5th-place team -> guaranteed ⭐
            match_svp_counts={301: 3},   # 3x SVP on 12th-place team -> shielded from ⚠️ AND consolation ⭐
            rng=random.Random(42),
        )
        by_pid_stars = {a['player']['id']: a['delta_stars'] for a in awards if a.get('delta_stars', 0) > 0}
        by_pid_warns = {a['player']['id']: (a.get('delta_warnings', 0), a.get('direct_bonus_delta', 0)) for a in awards if a.get('delta_warnings', 0) > 0 or a.get('direct_bonus_delta', 0) < 0}
        self.assertEqual(by_pid_stars.get(201), 1)
        self.assertEqual(by_pid_stars.get(301), 1)
        self.assertNotIn(301, by_pid_warns)  # SVPGod shielded!
        self.assertIn(302, by_pid_warns)     # Zero-SVP teammate absorbs warning

        # 2. Campaign API & Full Kickoff Roundtrip
        camp = create_campaign(name="Test Match MVP System", start_year=2027)
        run_open_qualifier_stage(camp.id)
        k_data = get_kickoff_data(camp.id)
        pac_matches = k_data['regional_results']['pacific']['matches']
        target_m = next(m for m in pac_matches if m.get('team_a') and m.get('team_b') and m.get('status') != 'completed')
        m_id = target_m['id']
        ta_id = target_m['team_a']['id']
        tb_id = target_m['team_b']['id']

        # Fetch mvp-context while pending
        ctx_resp = self.client.get(
            f"/api/campaign/{camp.id}/match/mvp-context?team_a_id={ta_id}&team_b_id={tb_id}"
            f"&stage_key=kickoff&year=2027&region_slug=pacific&match_key={m_id}"
        )
        self.assertEqual(ctx_resp.status_code, 200)
        ctx_json = ctx_resp.get_json()
        self.assertTrue(ctx_json['success'])
        self.assertEqual(ctx_json['match_status'], 'pending')
        self.assertEqual(len(ctx_json['team_a_starters']), 5)
        self.assertEqual(len(ctx_json['team_b_starters']), 5)

        chosen_a = ctx_json['team_a_starters'][2]
        chosen_b = ctx_json['team_b_starters'][4]

        # Manual match save with explicit team_a_mvp_id & team_b_mvp_id (Team A wins 2-0)
        man_resp = self.client.post(f"/api/campaign/{camp.id}/kickoff/match/manual", json={
            'region_slug': 'pacific',
            'match_id': m_id,
            'winner_id': ta_id,
            'team_a_mvp_id': chosen_a['id'],
            'team_b_mvp_id': chosen_b['id'],
            'maps': [
                {'map_number': 1, 'team_a_score': 13, 'team_b_score': 7, 'winner_id': ta_id},
                {'map_number': 2, 'team_a_score': 13, 'team_b_score': 9, 'winner_id': ta_id},
            ],
        })
        self.assertEqual(man_resp.status_code, 200)
        man_json = man_resp.get_json()
        self.assertEqual(man_json['result']['match']['mvp_player_id'], chosen_a['id'])
        self.assertEqual(man_json['result']['match']['svp_player_id'], chosen_b['id'])

        rec = CampaignMatchRecord.query.filter_by(
            campaign_id=camp.id, year=2027, stage_key='kickoff', region_slug='pacific', match_key=m_id
        ).first()
        self.assertIsNotNone(rec)
        self.assertEqual(rec.mvp_player_id, chosen_a['id'])
        self.assertEqual(rec.svp_player_id, chosen_b['id'])

        # H2H API exposes mvp_ign & svp_ign
        h2h_resp = self.client.get(f"/api/campaign/{camp.id}/h2h?team_a_id={ta_id}&team_b_id={tb_id}")
        self.assertEqual(h2h_resp.status_code, 200)
        h2h_match = next(mm for mm in h2h_resp.get_json()['matches'] if mm['match_key'] == m_id and mm['stage_key'] == 'kickoff')
        self.assertEqual(h2h_match['mvp_ign'], chosen_a['ign'])
        self.assertEqual(h2h_match['svp_ign'], chosen_b['ign'])

        # Post-match swap via /match/mvp works & rejects cross-team cheat
        alt_a = ctx_json['team_a_starters'][0]
        alt_b = ctx_json['team_b_starters'][1]
        swap_resp = self.client.post(f"/api/campaign/{camp.id}/match/mvp", json={
            'stage_key': 'kickoff', 'year': 2027, 'region_slug': 'pacific', 'match_key': m_id,
            'mvp_player_id': alt_a['id'], 'svp_player_id': alt_b['id'],
        })
        self.assertEqual(swap_resp.status_code, 200)
        self.assertEqual(swap_resp.get_json()['mvp_player_id'], alt_a['id'])

        bad_resp = self.client.post(f"/api/campaign/{camp.id}/match/mvp", json={
            'stage_key': 'kickoff', 'year': 2027, 'region_slug': 'pacific', 'match_key': m_id,
            'mvp_player_id': alt_b['id'],  # B lost -> cannot be Match MVP!
        })
        self.assertEqual(bad_resp.status_code, 400)

        # Flip score so Team B wins WITHOUT passing MVPs -> stale MVP must not stay on Team A
        flip_resp = self.client.post(f"/api/campaign/{camp.id}/kickoff/match/manual", json={
            'region_slug': 'pacific',
            'match_id': m_id,
            'winner_id': tb_id,
            'maps': [
                {'map_number': 1, 'team_a_score': 8, 'team_b_score': 13, 'winner_id': tb_id},
                {'map_number': 2, 'team_a_score': 10, 'team_b_score': 13, 'winner_id': tb_id},
            ],
        })
        self.assertEqual(flip_resp.status_code, 200)
        flipped_m = flip_resp.get_json()['result']['match']
        self.assertIn(flipped_m['mvp_player_id'], {s['id'] for s in ctx_json['team_b_starters']})
        self.assertIn(flipped_m['svp_player_id'], {s['id'] for s in ctx_json['team_a_starters']})

        # Check Player Profile API includes career match_mvp_count / match_svp_count
        mvp_pid = flipped_m['mvp_player_id']
        svp_pid = flipped_m['svp_player_id']
        prof_mvp = self.client.get(f"/api/campaign/{camp.id}/players/{mvp_pid}/profile").get_json()
        prof_svp = self.client.get(f"/api/campaign/{camp.id}/players/{svp_pid}/profile").get_json()
        self.assertGreaterEqual(prof_mvp['profile']['career_summary']['match_mvp_count'], 1)
        self.assertGreaterEqual(prof_svp['profile']['career_summary']['match_svp_count'], 1)

        # Verify Export -> Import preserves MVP/SVP IDs accurately after player ID remapping
        exported = export_campaign_save(camp.id)
        imported = import_campaign_save(exported, custom_name="Test Imported Match MVP")
        imp_rec = CampaignMatchRecord.query.filter_by(
            campaign_id=imported.id, year=2027, stage_key='kickoff', region_slug='pacific', match_key=m_id
        ).first()
        self.assertIsNotNone(imp_rec)
        self.assertEqual(imp_rec.mvp_ign, flipped_m['mvp_ign'])
        self.assertEqual(imp_rec.svp_ign, flipped_m['svp_ign'])
        imp_mvp_pl = db.session.get(CampaignPlayer, imp_rec.mvp_player_id)
        self.assertEqual(imp_mvp_pl.ign, flipped_m['mvp_ign'])
        self.assertEqual(imp_mvp_pl.campaign_id, imported.id)

        # Re-roll MVP via /match/mvp (action=reroll) while unlocked, and via /kickoff/match/sim
        reroll_mvp_resp = self.client.post(f"/api/campaign/{camp.id}/match/mvp", json={
            'stage_key': 'kickoff', 'year': 2027, 'region_slug': 'pacific', 'match_key': m_id,
            'action': 'reroll',
        })
        self.assertEqual(reroll_mvp_resp.status_code, 200)
        self.assertTrue(reroll_mvp_resp.get_json()['success'])
        self.assertIsNotNone(reroll_mvp_resp.get_json()['mvp_player_id'])

        sim_reroll = self.client.post(f"/api/campaign/{camp.id}/kickoff/match/sim", json={
            'region_slug': 'pacific', 'match_id': m_id,
        })
        self.assertEqual(sim_reroll.status_code, 200)
        sim_m = sim_reroll.get_json()['result']['match']
        self.assertIsNotNone(sim_m.get('mvp_player_id'))
        self.assertIsNotNone(sim_m.get('svp_player_id'))
        self.assertNotEqual(sim_m['mvp_player_id'], sim_m['svp_player_id'])

        # Lock guard: confirming/completing stage blocks edits via /match/mvp
        ko_st = CampaignStage.query.filter_by(campaign_id=camp.id, year=2027, stage_key='kickoff').first()
        ko_st.status = 'completed'
        db.session.commit()
        locked_resp = self.client.post(f"/api/campaign/{camp.id}/match/mvp", json={
            'stage_key': 'kickoff', 'year': 2027, 'region_slug': 'pacific', 'match_key': m_id,
            'action': 'reroll',
        })
        self.assertEqual(locked_resp.status_code, 400)

    def test_bulk_player_generator_and_filters(self):
        """
        Verify Bulk Player Generator (Tạo hàng loạt tuyển thủ):
        1. Bulk generate 15 VN prospects into Free Agent pool (balanced 4 roles, age 17..20, bonus 1..2).
        2. Verify IGN uniqueness, debut events, and nationality filter endpoint /players?nationality=VN.
        3. Verify region-wide generation (region:pacific) with single forced role ('Duelist').
        4. Verify club-targeted bulk creation respecting bench/salary_cap limits (overflow_to_fa=True vs False).
        5. Verify validation errors (count=0, count=51, invalid nationality) and Export/Import preservation.
        """
        camp = create_campaign(name="Test Bulk Player Gen", start_year=2027)
        gam = Club.query.filter_by(short_code='GAM').first()

        # 1. Generate 15 VN Free Agents with balanced roles
        res1 = self.client.post(f"/api/campaign/{camp.id}/players/bulk", json={
            'count': 15,
            'nationality': 'VN',
            'age_min': 17,
            'age_max': 20,
            'role_mode': 'balanced',
            'allow_flex': True,
            'bonus_mode': 'range',
            'bonus_min': 1,
            'bonus_max': 2,
        })
        self.assertEqual(res1.status_code, 200)
        d1 = res1.get_json()
        self.assertTrue(d1['success'])
        self.assertEqual(d1['created_count'], 15)
        self.assertEqual(d1['signed_count'], 0)
        self.assertEqual(d1['free_agent_count'], 15)

        created_igns = [p['ign'].lower() for p in d1['players']]
        self.assertEqual(len(set(created_igns)), 15, "All bulk-generated IGNs must be distinct")

        roles_seen = set()
        for p in d1['players']:
            self.assertEqual(p['nationality'], 'VN')
            self.assertEqual(p['region_slug'], 'pacific')
            self.assertEqual(p['status'], 'free_agent')
            self.assertTrue(17 <= p['age'] <= 20)
            self.assertTrue(1 <= p['bonus_rating'] <= 2)
            self.assertTrue(p['is_custom'])
            roles_seen.add(p['primary_role'])
        self.assertTrue({'Duelist', 'Initiator', 'Controller', 'Sentinel'}.issubset(roles_seen))

        # Check debut events logged
        first_pid = d1['players'][0]['id']
        evs = CampaignPlayerEvent.query.filter_by(campaign_id=camp.id, player_id=first_pid, event_type='debut').all()
        self.assertEqual(len(evs), 1)

        # 2. Check /players?nationality=VN filter exposes all VN players cleanly
        vn_list_resp = self.client.get(f"/api/campaign/{camp.id}/players?nationality=VN&status=free_agent")
        self.assertEqual(vn_list_resp.status_code, 200)
        vn_list = vn_list_resp.get_json()['players']
        self.assertGreaterEqual(len(vn_list), 15)

        # 3. Region-wide Pacific Duelist prospects with rookie_mix
        res2 = self.client.post(f"/api/campaign/{camp.id}/players/bulk", json={
            'count': 6,
            'nationality': 'region:pacific',
            'age_min': 18,
            'age_max': 22,
            'role_mode': 'Duelist',
            'allow_flex': False,
            'bonus_mode': 'rookie_mix',
        })
        self.assertEqual(res2.status_code, 200)
        d2 = res2.get_json()
        self.assertEqual(d2['created_count'], 6)
        for p in d2['players']:
            self.assertEqual(p['region_slug'], 'pacific')
            self.assertEqual(p['primary_role'], 'Duelist')
            self.assertFalse(p['is_flex'])

        # 4. Club-targeted bulk creation (GAM already has 5 starters, max 3 bench): ask for 5 into GAM
        # With overflow_to_fa=True: up to 3 fit bench within salary cap, excess go cleanly to FA
        res3 = self.client.post(f"/api/campaign/{camp.id}/players/bulk", json={
            'count': 5,
            'nationality': 'VN',
            'age_min': 18,
            'age_max': 19,
            'role_mode': 'balanced',
            'bonus_mode': 'range',
            'bonus_min': 0,
            'bonus_max': 0,
            'club_id': gam.id,
            'roster_slot': 'auto',
            'overflow_to_fa': True,
        })
        self.assertEqual(res3.status_code, 200)
        d3 = res3.get_json()
        self.assertEqual(d3['created_count'], 5)
        self.assertLessEqual(d3['signed_count'], 3)
        self.assertEqual(d3['signed_count'] + d3['free_agent_count'], 5)

        # Now GAM bench is full -> overflow_to_fa=False must fail cleanly (400)
        res_full = self.client.post(f"/api/campaign/{camp.id}/players/bulk", json={
            'count': 2,
            'nationality': 'VN',
            'club_id': gam.id,
            'roster_slot': 'bench',
            'overflow_to_fa': False,
        })
        self.assertEqual(res_full.status_code, 400)

        # 5. Validation guards & Export/Import preservation
        for bad_payload in [
            {'count': 0, 'nationality': 'VN'},
            {'count': 51, 'nationality': 'VN'},
            {'count': 3, 'nationality': 'INVALID_NAT'},
            {'count': 3, 'nationality': 'VN', 'role_mode': 'Sniper'},
        ]:
            r_bad = self.client.post(f"/api/campaign/{camp.id}/players/bulk", json=bad_payload)
            self.assertEqual(r_bad.status_code, 400)

        exported = export_campaign_save(camp.id)
        imported = import_campaign_save(exported, custom_name="Test Imported Bulk Players")
        imp_vn_cnt = CampaignPlayer.query.filter_by(
            campaign_id=imported.id, nationality='VN', is_custom=True
        ).count()
        self.assertGreaterEqual(imp_vn_cnt, 20)

    def test_igl_tagging_toggle_offseason_and_export(self):
        """Verify real-life IGL tagging, bulk/custom creation, API toggle/filter,
        offseason hard-expiration (33 Non-IGL / 36 IGL), and export/import preservation.
        """
        from engine.player_engine import evaluate_offseason_player_events

        camp = create_campaign(name="Test IGL Longevity System", start_year=2027)
        self.cleanup_campaign_ids.append(camp.id)

        # 1. Real-life IGLs vs Non-IGLs seeded accurately
        for igl_ign in ('Boaster', 'stax', 'valyn', 'kiNgg', 'crazyguy'):
            pl = CampaignPlayer.query.filter_by(campaign_id=camp.id, ign=igl_ign).first()
            self.assertIsNotNone(pl, f"Missing real-life IGL {igl_ign}")
            self.assertTrue(pl.is_igl, f"Expected {igl_ign} to have is_igl=True")

        for non_igl_ign in ('aspas', 'ZmjjKK', 'Jinggg'):
            pl = CampaignPlayer.query.filter_by(campaign_id=camp.id, ign=non_igl_ign).first()
            self.assertIsNotNone(pl, f"Missing real-life non-IGL {non_igl_ign}")
            self.assertFalse(pl.is_igl, f"Expected {non_igl_ign} to have is_igl=False")

        # 2. Custom & Bulk creation + API toggle/filter
        custom_igl = create_custom_player(camp.id, {
            'ign': 'MasterCallerVN',
            'age': 28,
            'nationality': 'VN',
            'primary_role': 'Controller',
            'bonus_rating': 2,
            'is_igl': True,
        })
        self.assertTrue(custom_igl['is_igl'])

        bulk_res = self.client.post(f"/api/campaign/{camp.id}/players/bulk", json={
            'count': 4,
            'nationality': 'VN',
            'role_mode': 'Initiator',
            'igl_mode': 'all',
        })
        self.assertEqual(bulk_res.status_code, 200)
        for bp in bulk_res.get_json()['players']:
            self.assertTrue(bp['is_igl'])

        # Toggle Jinggg to IGL and back to False via API
        jinggg = CampaignPlayer.query.filter_by(campaign_id=camp.id, ign='Jinggg').first()
        tog1 = self.client.post(f"/api/campaign/{camp.id}/players/{jinggg.id}/igl", json={'is_igl': True})
        self.assertEqual(tog1.status_code, 200)
        self.assertTrue(tog1.get_json()['player']['is_igl'])

        list_igl = self.client.get(f"/api/campaign/{camp.id}/players?is_igl=true").get_json()['players']
        self.assertTrue(any(p['id'] == jinggg.id for p in list_igl))
        self.assertTrue(all(p['is_igl'] for p in list_igl))

        tog2 = self.client.post(f"/api/campaign/{camp.id}/players/{jinggg.id}/igl", json={'is_igl': False})
        self.assertEqual(tog2.status_code, 200)
        self.assertFalse(tog2.get_json()['player']['is_igl'])

        # 3. Offseason hard-expiration check in evaluate_offseason_player_events
        synthetic_players = [
            {
                'id': 9001, 'ign': 'OldNonIGL32', 'age': 32, 'status': 'active',
                'seasons_played': 10, 'bonus_rating': 2, 'region_slug': 'pacific',
                'nationality': 'VN', 'primary_role': 'Duelist', 'is_igl': False,
            },
            {
                'id': 9002, 'ign': 'OldIGL35', 'age': 35, 'status': 'active',
                'seasons_played': 14, 'bonus_rating': 2, 'region_slug': 'emea',
                'nationality': 'UK_NORD', 'primary_role': 'Controller', 'is_igl': True,
            },
            {
                'id': 9003, 'ign': 'RetiredOldNonIGL', 'age': 33, 'status': 'retired',
                'years_retired': 1, 'bonus_rating': 1, 'region_slug': 'americas',
                'nationality': 'NA_EAST', 'primary_role': 'Duelist', 'is_igl': False,
            },
            {
                'id': 9004, 'ign': 'YoungIGL27', 'age': 27, 'status': 'active',
                'seasons_played': 5, 'bonus_rating': 2, 'region_slug': 'pacific',
                'nationality': 'KR', 'primary_role': 'Initiator', 'is_igl': True,
            },
        ]
        ev = evaluate_offseason_player_events(synthetic_players, next_year=2028, rng=random.Random(7))
        retired_ids = {r['player_id'] for r in ev['retirements']}
        self.assertIn(9001, retired_ids, "Non-IGL turning 33 must 100% retire")
        self.assertIn(9002, retired_ids, "IGL turning 36 must 100% retire")
        self.assertNotIn(9003, {c['player_id'] for c in ev['comebacks']})
        # Verify down_prob only triggers from age_next >= 29 (YoungIGL27 -> 28 must never appear in rating_changes)
        self.assertNotIn(9004, {rc['player_id'] for rc in ev['rating_changes']})

        # 4. Export/Import preserves is_igl
        exported = export_campaign_save(camp.id)
        imported = import_campaign_save(exported, custom_name="Test Imported IGL")
        self.cleanup_campaign_ids.append(imported.id)
        imp_boaster = CampaignPlayer.query.filter_by(campaign_id=imported.id, ign='Boaster').first()
        imp_custom = CampaignPlayer.query.filter_by(campaign_id=imported.id, ign='MasterCallerVN').first()
        imp_aspas = CampaignPlayer.query.filter_by(campaign_id=imported.id, ign='aspas').first()
        self.assertTrue(imp_boaster.is_igl)
        self.assertTrue(imp_custom.is_igl)
        self.assertFalse(imp_aspas.is_igl)


if __name__ == '__main__':
    unittest.main()
