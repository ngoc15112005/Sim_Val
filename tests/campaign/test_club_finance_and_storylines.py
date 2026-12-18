import json
import unittest
from app import create_app
from models import (
    db,
    Campaign,
    CampaignClubState,
    CampaignPlayer,
    CampaignStoryline,
    Club,
)
from engine.finance import (
    get_owner_profile,
    get_club_financial_profile,
    compute_dynamic_salary_cap,
    settle_season_finances,
    classify_club_financial_health,
)
from services.campaign_service import (
    create_campaign,
    advance_campaign_to_next_year,
    get_team_profile_data,
)
from services.storyline_engine import (
    SCENARIO_CATALOG,
    commit_season_storylines,
    delete_campaign_storyline,
    get_active_campaign_storylines,
)
from services.partnership_service import generate_partnership_evaluation
from services.campaign_export_service import export_campaign_save, import_campaign_save


class TestClubFinanceAndDirectorRoomV2(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.app.config['TESTING'] = True
        self.app_context = self.app.app_context()
        self.app_context.push()
        self.client = self.app.test_client()
        self.created_campaign_ids = []

    def tearDown(self):
        for cid in self.created_campaign_ids:
            try:
                camp = db.session.get(Campaign, cid)
                if camp:
                    db.session.delete(camp)
                    db.session.commit()
            except Exception:
                db.session.rollback()
        self.app_context.pop()

    def _new_campaign(self, name='Test Finance Campaign', start_year=2027):
        camp = create_campaign(name, start_year=start_year)
        self.created_campaign_ids.append(camp.id)
        return camp

    def test_owner_tiers_and_club_initialization(self):
        """Khởi tạo campaign phải gán đầy đủ owner_tier, media_rating, cash_reserve và dynamic salary_cap cho 96 CLB."""
        camp = self._new_campaign('Init Finance Check')
        states = CampaignClubState.query.filter_by(campaign_id=camp.id).all()
        self.assertEqual(len(states), 96)

        by_code = {}
        for cs in states:
            club = db.session.get(Club, cs.club_id)
            by_code[club.short_code] = cs
            self.assertIn(cs.owner_tier, (1, 2, 3, 4))
            self.assertTrue(bool(cs.owner_archetype))
            self.assertTrue(30 <= cs.media_rating <= 99)
            self.assertGreater(cs.cash_reserve, 0)

            active_payroll = sum(
                p.salary for p in CampaignPlayer.query.filter_by(
                    campaign_id=camp.id, club_id=cs.club_id, status='active'
                ).all()
            )
            self.assertLessEqual(
                active_payroll,
                cs.salary_cap,
                f'{club.short_code} seeded payroll {active_payroll} exceeded salary_cap {cs.salary_cap}',
            )

        # Tier-4 conglomerate clubs (T1, SEN, PRX) vs low-tier non-partner clubs
        if 'T1' in by_code and 'DNF' in by_code:
            self.assertGreaterEqual(by_code['T1'].owner_tier, 4)
            self.assertGreater(by_code['T1'].cash_reserve, by_code['DNF'].cash_reserve)
            self.assertGreater(by_code['T1'].media_rating, by_code['DNF'].media_rating)
            self.assertGreater(by_code['T1'].salary_cap, by_code['DNF'].salary_cap)

    def test_season_settlement_prize_accumulation_vs_loss_absorption(self):
        """Vô địch quốc tế tích lũy thưởng lớn vào quỹ dự trữ; chủ Tier 4 gồng lỗ tốt hơn chủ Tier 1."""
        champ_settle = settle_season_finances(
            owner_tier=4,
            is_partner=True,
            media_rating=86,
            cash_reserve=1800,
            consecutive_deficit_years=0,
            payroll_k=1450,
            prize_money_usd=1000000,
            main_stage_played=True,
            intl_appearances=3,
            best_intl_rank=1,
            best_regional_rank=1,
            stars_count=2,
            mvp_count=2,
        )
        self.assertEqual(champ_settle['prize_club_share_k'], 700)
        self.assertGreater(champ_settle['net_k'], 0)
        self.assertGreater(champ_settle['new_reserve_k'], 1800)
        self.assertGreater(champ_settle['new_media_rating'], 86)

        # So sánh khả năng gồng lỗ cùng mức lương 1500K, doanh thu giải kém
        tycoon_deficit = settle_season_finances(
            owner_tier=4,
            is_partner=True,
            media_rating=72,
            cash_reserve=400,
            consecutive_deficit_years=1,
            payroll_k=1500,
            prize_money_usd=0,
            main_stage_played=True,
            intl_appearances=0,
            best_intl_rank=None,
            best_regional_rank=10,
        )
        budget_deficit = settle_season_finances(
            owner_tier=1,
            is_partner=False,
            media_rating=45,
            cash_reserve=400,
            consecutive_deficit_years=1,
            payroll_k=1500,
            prize_money_usd=0,
            main_stage_played=False,
            intl_appearances=0,
            best_intl_rank=None,
            best_regional_rank=10,
        )
        self.assertEqual(tycoon_deficit['loss_tolerance_k'], get_owner_profile(4)['loss_tolerance_k'])
        self.assertGreater(tycoon_deficit['loss_tolerance_k'], budget_deficit['loss_tolerance_k'])
        self.assertGreater(
            tycoon_deficit['owner_base_k'] + tycoon_deficit['owner_bailout_k'],
            budget_deficit['owner_base_k'] + budget_deficit['owner_bailout_k'],
        )
        self.assertGreater(tycoon_deficit['new_salary_cap'], budget_deficit['new_salary_cap'])

        health_distressed = classify_club_financial_health(
            cash_reserve=-350, owner_tier=1, media_rating=40, consecutive_deficit_years=3, last_net_k=-420
        )
        self.assertEqual(health_distressed['status_key'], 'crisis')

    def test_multi_effect_storylines_idempotent_recommit_and_delete_revert(self):
        """Director Room v2.0 áp dụng đủ 6 loại hiệu ứng, hoàn tác chuẩn khi re-commit hoặc xóa."""
        camp = self._new_campaign('Storyline Multi Effect')
        cs = CampaignClubState.query.filter_by(campaign_id=camp.id).order_by(CampaignClubState.id.asc()).first()
        cid = cs.club_id

        # Hạ nhẹ để không chạm trần clamp trong bài test hoàn tác
        cs.owner_tier = 2
        cs.media_rating = 60
        cs.cash_reserve = 1000
        cs.salary_cap = 1400
        cs.story_rating = 75
        cs.form_modifier = 0
        db.session.commit()

        sc_tycoon = SCENARIO_CATALOG['SC_OIL_TYCOON']
        payload_1 = [
            {
                'scenario_key': 'SC_OIL_TYCOON',
                'title': sc_tycoon['title'],
                'badge': sc_tycoon['badge'],
                'badge_color': sc_tycoon['badge_color'],
                'target_type': sc_tycoon['target_type'],
                'impact_value': 10,
                'effects': {
                    'rating_delta': 10,
                    'form_delta': 5,
                    'reserve_delta': 1500,
                    'salary_cap_delta': 400,
                    'media_delta': 12,
                    'owner_tier_delta': 2,
                },
                'club_id': cid,
                'headline': 'Tập đoàn dầu mỏ bơm vốn kỷ lục!',
                'description': 'Bơm 1500K vào quỹ dự trữ và tăng cap 400K.',
            }
        ]
        res1 = commit_season_storylines(camp.id, payload_1, year=2027)
        self.assertTrue(res1['success'])

        cs_after_1 = CampaignClubState.query.filter_by(campaign_id=camp.id, club_id=cid).first()
        self.assertEqual(cs_after_1.story_rating, 85)
        self.assertEqual(cs_after_1.form_modifier, 5)
        self.assertEqual(cs_after_1.cash_reserve, 2500)
        self.assertEqual(cs_after_1.salary_cap, 1800)
        self.assertEqual(cs_after_1.media_rating, 72)
        self.assertEqual(cs_after_1.owner_tier, 4)

        # Re-commit cùng năm với payload rỗng/khác phải revert hoàn toàn payload cũ trước khi áp mới
        payload_2 = [
            {
                'scenario_key': 'SC_MEGA_SPONSOR',
                'title': SCENARIO_CATALOG['SC_MEGA_SPONSOR']['title'],
                'badge': SCENARIO_CATALOG['SC_MEGA_SPONSOR']['badge'],
                'badge_color': 'emerald',
                'target_type': 'rating',
                'impact_value': 4,
                'effects': {
                    'rating_delta': 4,
                    'form_delta': 2,
                    'reserve_delta': 600,
                    'salary_cap_delta': 200,
                    'media_delta': 8,
                    'owner_tier_delta': 0,
                },
                'club_id': cid,
                'headline': 'Mega Sponsor ký hợp đồng mới!',
                'description': 'Thay thế kịch bản cũ không bị cộng dồn.',
            }
        ]
        res2 = commit_season_storylines(camp.id, payload_2, year=2027)
        self.assertTrue(res2['success'])

        cs_after_2 = CampaignClubState.query.filter_by(campaign_id=camp.id, club_id=cid).first()
        self.assertEqual(cs_after_2.story_rating, 79)
        self.assertEqual(cs_after_2.form_modifier, 2)
        self.assertEqual(cs_after_2.cash_reserve, 1600)
        self.assertEqual(cs_after_2.salary_cap, 1600)
        self.assertEqual(cs_after_2.media_rating, 68)
        self.assertEqual(cs_after_2.owner_tier, 2)

        # Xóa storyline phải trả toàn bộ chỉ số về baseline ban đầu
        active = get_active_campaign_storylines(camp.id, year=2027)
        self.assertEqual(len(active), 1)
        del_ok = delete_campaign_storyline(active[0]['id'])
        self.assertTrue(del_ok)

        cs_reverted = CampaignClubState.query.filter_by(campaign_id=camp.id, club_id=cid).first()
        self.assertEqual(cs_reverted.story_rating, 75)
        self.assertEqual(cs_reverted.form_modifier, 0)
        self.assertEqual(cs_reverted.cash_reserve, 1000)
        self.assertEqual(cs_reverted.salary_cap, 1400)
        self.assertEqual(cs_reverted.media_rating, 60)
        self.assertEqual(cs_reverted.owner_tier, 2)

    def test_pre_transfer_ordering_in_advance_year_and_api(self):
        """API /advance-year phải kết toán tài chính mùa cũ + áp kịch bản tài chính TRƯỚC AI Rostermania."""
        camp = self._new_campaign('Pre Transfer Storyline Order')
        states = CampaignClubState.query.filter_by(campaign_id=camp.id).order_by(CampaignClubState.id.asc()).all()
        rich_target = states[0]
        broke_target = states[1]

        rich_target.owner_tier = 1
        rich_target.cash_reserve = 500
        rich_target.media_rating = 55
        broke_target.owner_tier = 2
        broke_target.cash_reserve = 900
        broke_target.media_rating = 65
        db.session.commit()

        storylines_payload = [
            {
                'scenario_key': 'SC_OIL_TYCOON',
                'title': SCENARIO_CATALOG['SC_OIL_TYCOON']['title'],
                'badge': SCENARIO_CATALOG['SC_OIL_TYCOON']['badge'],
                'badge_color': 'amber',
                'target_type': 'rating',
                'impact_value': 12,
                'effects': {
                    'rating_delta': 12,
                    'form_delta': 0,
                    'reserve_delta': 1800,
                    'salary_cap_delta': 500,
                    'media_delta': 12,
                    'owner_tier_delta': 2,
                },
                'club_id': rich_target.club_id,
                'headline': 'Tài phiệt thâu tóm!',
                'description': 'Mở cap trước Rostermania.',
            },
            {
                'scenario_key': 'SC_FIRE_SALE',
                'title': SCENARIO_CATALOG['SC_FIRE_SALE']['title'],
                'badge': SCENARIO_CATALOG['SC_FIRE_SALE']['badge'],
                'badge_color': 'rose',
                'target_type': 'rating',
                'impact_value': -10,
                'effects': {
                    'rating_delta': -10,
                    'form_delta': -5,
                    'reserve_delta': -500,
                    'salary_cap_delta': -350,
                    'media_delta': -8,
                    'owner_tier_delta': 0,
                },
                'club_id': broke_target.club_id,
                'headline': 'Bán tháo đội hình cắt giảm quỹ lương!',
                'description': 'Siết cap trước Rostermania.',
            },
        ]

        res = self.client.post(
            f'/api/campaign/{camp.id}/advance-year',
            data=json.dumps({'storylines': storylines_payload}),
            content_type='application/json',
        )
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertTrue(body['success'])

        db.session.expire_all()
        rt_after = CampaignClubState.query.filter_by(campaign_id=camp.id, club_id=rich_target.club_id).first()
        bt_after = CampaignClubState.query.filter_by(campaign_id=camp.id, club_id=broke_target.club_id).first()

        # Tài chính mùa cũ đã được kết toán
        self.assertGreater(rt_after.last_revenue_k, 0)
        self.assertGreater(rt_after.last_expense_k, 0)

        # SC_OIL_TYCOON & SC_FIRE_SALE đã áp vào năm 2028 và phản ánh vào quỹ lương + dự trữ
        self.assertGreaterEqual(rt_after.owner_tier, 3)
        self.assertGreater(rt_after.cash_reserve, 1500)
        self.assertGreater(rt_after.salary_cap, bt_after.salary_cap)

        bt_payroll = sum(
            p.salary for p in CampaignPlayer.query.filter_by(
                campaign_id=camp.id, club_id=broke_target.club_id, status='active'
            ).all()
        )
        self.assertLessEqual(bt_payroll, bt_after.salary_cap)

        active_2028 = get_active_campaign_storylines(camp.id, year=2028)
        self.assertEqual(len(active_2028), 2)

    def test_partnership_v2_and_export_import_finance_roundtrip(self):
        """Partnership v2.0 phản ánh đúng sức khỏe tài chính/media và Export/Import giữ nguyên tài chính + kịch bản."""
        camp = self._new_campaign('Finance Export & Partner')
        # Chọn 2 CLB trong pacific để đối chiếu điểm partnership
        pac_states = (
            CampaignClubState.query
            .join(Club, CampaignClubState.club_id == Club.id)
            .filter(CampaignClubState.campaign_id == camp.id, Club.region.has(slug='pacific'))
            .order_by(CampaignClubState.id.asc())
            .all()
        )
        self.assertGreaterEqual(len(pac_states), 2)
        strong_cs = pac_states[0]
        insolvent_cs = pac_states[1]

        strong_cs.is_partner = True
        strong_cs.owner_tier = 4
        strong_cs.media_rating = 93
        strong_cs.cash_reserve = 3200
        strong_cs.last_net_k = 450
        strong_cs.consecutive_deficit_years = 0
        strong_cs.regional_titles = 2

        insolvent_cs.is_partner = True
        insolvent_cs.owner_tier = 1
        insolvent_cs.media_rating = 42
        insolvent_cs.cash_reserve = -650
        insolvent_cs.last_net_k = -520
        insolvent_cs.consecutive_deficit_years = 4
        insolvent_cs.regional_titles = 0
        db.session.commit()

        # Commit 1 storyline cho strong_cs để test export/import giữ storylines
        commit_season_storylines(
            camp.id,
            [
                {
                    'scenario_key': 'SC_MEDIA_EMPIRE',
                    'title': SCENARIO_CATALOG['SC_MEDIA_EMPIRE']['title'],
                    'badge': SCENARIO_CATALOG['SC_MEDIA_EMPIRE']['badge'],
                    'badge_color': 'cyan',
                    'target_type': 'form',
                    'impact_value': 8,
                    'effects': {
                        'rating_delta': 2,
                        'form_delta': 8,
                        'reserve_delta': 400,
                        'salary_cap_delta': 150,
                        'media_delta': 4,
                        'owner_tier_delta': 0,
                    },
                    'club_id': strong_cs.club_id,
                    'headline': 'Đế chế truyền thông Pacific!',
                    'description': 'Bùng nổ thương mại toàn khu vực.',
                }
            ],
            year=2027,
        )

        # Mở khóa cửa sổ Partnership (chu kỳ 2027-2028 tại season_summary)
        camp.current_year = 2028
        camp.current_stage = 'season_summary'
        db.session.commit()

        review = generate_partnership_evaluation(camp.id)
        pac_reviews = review['regions']['pacific']['clubs']
        by_club_id = {r['club_id']: r for r in pac_reviews}
        strong_r = by_club_id[strong_cs.club_id]
        insolvent_r = by_club_id[insolvent_cs.club_id]

        self.assertGreater(strong_r['total_score'], insolvent_r['total_score'])
        self.assertTrue(strong_r['eligibility_gate']['passed'])
        self.assertFalse(insolvent_r['eligibility_gate']['passed'])
        self.assertEqual(strong_r['stats_24m']['owner_tier'], 4)
        self.assertEqual(insolvent_r['stats_24m']['cash_reserve'], -650)

        # Export & Import round-trip qua API
        payload = export_campaign_save(camp.id)
        payload['custom_name'] = 'Imported Finance Save'
        r_imp = self.client.post(
            '/api/campaign/import',
            data=json.dumps(payload),
            content_type='application/json',
        )
        self.assertEqual(r_imp.status_code, 200)
        imp_json = r_imp.get_json()
        self.assertTrue(imp_json['success'])
        imported_id = imp_json['campaign_id']
        self.created_campaign_ids.append(imported_id)

        imp_strong = CampaignClubState.query.filter_by(campaign_id=imported_id, club_id=strong_cs.club_id).first()
        self.assertEqual(imp_strong.owner_tier, strong_cs.owner_tier)
        self.assertEqual(imp_strong.owner_archetype, strong_cs.owner_archetype)
        self.assertEqual(imp_strong.media_rating, strong_cs.media_rating)
        self.assertEqual(imp_strong.cash_reserve, strong_cs.cash_reserve)
        self.assertEqual(imp_strong.last_net_k, strong_cs.last_net_k)

        imp_storylines = CampaignStoryline.query.filter_by(campaign_id=imported_id).all()
        self.assertEqual(len(imp_storylines), 1)
        self.assertEqual(imp_storylines[0].scenario_key, 'SC_MEDIA_EMPIRE')

    def test_ui_routes_render_finance_and_director_room(self):
        """Các trang HTML và API hồ sơ đội, Hub, Director Room trả HTTP 200 với dữ liệu tài chính đầy đủ."""
        camp = self._new_campaign('UI Finance Render')
        cs = CampaignClubState.query.filter_by(campaign_id=camp.id).first()

        # HTML pages
        r_hub = self.client.get(f'/campaign/{camp.id}')
        self.assertEqual(r_hub.status_code, 200)
        html_hub = r_hub.get_data(as_text=True)
        self.assertIn('Phòng Đạo Diễn Kịch Bản', html_hub)

        r_team = self.client.get(f'/campaign/{camp.id}/team/{cs.club_id}')
        self.assertEqual(r_team.status_code, 200)
        html_team = r_team.get_data(as_text=True)
        self.assertIn('Quỹ Dự Trữ', html_team)
        self.assertIn('Tài Chính &amp; Tiền Thưởng Giải Đấu', html_team)

        # JSON APIs
        r_profile = self.client.get(f'/api/campaign/{camp.id}/team/{cs.club_id}')
        self.assertEqual(r_profile.status_code, 200)
        pdata = r_profile.get_json()
        self.assertIn('finances', pdata['profile'])
        for k in ('owner_tier', 'owner_archetype', 'media_rating', 'cash_reserve', 'loss_tolerance_k', 'salary_cap'):
            self.assertIn(k, pdata['profile']['finances'])

        r_clubs = self.client.get(f'/api/campaign/{camp.id}/clubs')
        self.assertEqual(r_clubs.status_code, 200)
        cdata = r_clubs.get_json()
        self.assertIn('cash_reserve', cdata['clubs'][0])
        self.assertIn('owner_tier', cdata['clubs'][0])

        r_draft = self.client.get(f'/api/campaign/{camp.id}/storylines/draft?year=2027')
        self.assertEqual(r_draft.status_code, 200)
        ddata = r_draft.get_json()
        self.assertTrue(len(ddata['draft']) >= 3)
        self.assertIn('effects', ddata['draft'][0])

        camp.current_year = 2028
        camp.current_stage = 'season_summary'
        db.session.commit()

        r_partner = self.client.get(f'/api/campaign/{camp.id}/partnership/review')
        self.assertEqual(r_partner.status_code, 200)
        self.assertTrue(r_partner.get_json()['success'])


if __name__ == '__main__':
    unittest.main()
