import unittest
import json
from app import create_app
from models import db, Campaign, CampaignClubState, CampaignStage
from services.campaign_service import (
    create_campaign,
    get_campaign,
    run_open_qualifier_stage,
    run_kickoff_stage,
    run_master_stage,
    sim_oq_stage1_all,
    sim_stage1_all_interactive,
    sim_ewc_qualifier_all_interactive,
    sim_gauntlet_tournament_interactive,
    sim_ewc_tournament_interactive,
    sim_oq_stage2_all,
    sim_stage2_all_interactive,
    sim_champion_tournament_interactive,
    advance_campaign_to_next_year,
    get_global_elo_leaderboard,
    _prepare_kickoff_stage,
    override_kickoff_match,
    get_kickoff_data,
    get_championship_leaderboard,
)


class TestCampaignKickoff(unittest.TestCase):

    def setUp(self):
        self.app = create_app()
        self.client = self.app.test_client()
        self.app_context = self.app.app_context()
        self.app_context.push()

    def tearDown(self):
        db.session.remove()
        self.app_context.pop()

    def test_open_qualifier_to_kickoff_to_major_progression(self):
        # 1. Create Campaign
        campaign = create_campaign(name="Kickoff Full Test", start_year=2027)
        self.assertEqual(campaign.current_stage, 'open_qualifier')

        # 2. Run Open Qualifier for all 4 regions (172 matches total)
        oq_res = run_open_qualifier_stage(campaign.id)
        self.assertEqual(len(oq_res), 4)

        db.session.refresh(campaign)
        self.assertEqual(campaign.current_stage, 'kickoff')

        # 3. Verify Kickoff stage initialized with 12 teams per region
        k_data = get_kickoff_data(campaign.id)
        self.assertIsNotNone(k_data)
        self.assertIn('rosters', k_data)
        for r_slug in ['pacific', 'americas', 'emea', 'china']:
            self.assertEqual(len(k_data['rosters'][r_slug]), 12)

        # 4. Run Kickoff for Pacific region (Triple Elimination: 30 matches, Top 3 qualify)
        pac_res = run_kickoff_stage(campaign.id, region_slug='pacific')
        self.assertIn('pacific', pac_res)
        self.assertEqual(pac_res['pacific']['total_matches'], 30)
        self.assertEqual(len(pac_res['pacific'].get('master_qualifiers') or pac_res['pacific']['major_qualifiers']), 3)

        # 5. Verify CP stays paused at 0 while ENABLE_CHAMPIONSHIP_POINTS=False
        pac_lb = get_championship_leaderboard(campaign.id, region_slug='pacific')
        self.assertEqual(pac_lb[0]['championship_points'], 0)
        self.assertEqual(pac_lb[1]['championship_points'], 0)
        self.assertEqual(pac_lb[2]['championship_points'], 0)
        self.assertEqual(pac_lb[3]['championship_points'], 0)
        self.assertEqual(pac_lb[4]['championship_points'], 0)

        # 6. Test manual match override
        k_data_updated = get_kickoff_data(campaign.id)
        pac_matches = k_data_updated['regional_results']['pacific']['matches']
        m1 = pac_matches[0]  # upper_r1_m1
        underdog_id = m1['team_b']['id']

        override_res = override_kickoff_match(
            campaign.id, region_slug='pacific',
            round_name=m1['round_name'], winner_id=underdog_id
        )
        self.assertIn('pacific', override_res)

        k_data_after_override = get_kickoff_data(campaign.id)
        m1_after = k_data_after_override['regional_results']['pacific']['completed_dict'][m1['round_name']]
        self.assertEqual(m1_after['winner_id'], underdog_id)
        self.assertTrue(m1_after['is_manual'])

        # 7. Complete Kickoff for remaining 3 regions
        for r in ['americas', 'emea', 'china']:
            run_kickoff_stage(campaign.id, region_slug=r)

        db.session.refresh(campaign)
        self.assertEqual(campaign.current_stage, 'master')

        # 8. Verify VCT Masters (slot 'master') prepared with 12 teams (3 per region)
        major_stage = CampaignStage.query.filter_by(
            campaign_id=campaign.id, stage_key='master'
        ).first()
        self.assertIsNotNone(major_stage)
        major_data = json.loads(major_stage.stage_data)
        self.assertEqual(len(major_data['roster']), 12)

        # 9. Test Web Routes for Kickoff
        r = self.client.get(f'/campaign/{campaign.id}/stage/kickoff?region=pacific')
        self.assertEqual(r.status_code, 200)
        self.assertIn('VCT Kickoff (12 Đội / Khu Vực)'.encode('utf-8'), r.data)
        self.assertIn(f'KẾT QUẢ VCT KICKOFF PACIFIC {campaign.current_year}'.encode('utf-8'), r.data)

        # Cleanup
        db.session.delete(campaign)
        db.session.commit()

    def test_year2_kickoff_seeds_from_champions_including_non_partner(self):
        """Verify that in Year 2, Kickoff byes are awarded to the previous year Champions qualifiers,
        even if one of them is a Non-Partner team!
        """
        campaign = create_campaign(name="Kickoff Multi-Year Test", start_year=2027)

        # Find Pacific clubs from CampaignClubState
        from models import Region, Club
        pac_region = Region.query.filter_by(slug='pacific').first()
        pac_partner_states = CampaignClubState.query.filter_by(campaign_id=campaign.id, is_partner=True).join(Club).filter(Club.region_id == pac_region.id).all()
        pac_non_partner_states = CampaignClubState.query.filter_by(campaign_id=campaign.id, is_partner=False).join(Club).filter(Club.region_id == pac_region.id).all()

        pac_partners = [s.club for s in pac_partner_states]
        pac_non_partners = [s.club for s in pac_non_partner_states]

        # Suppose in 2027 Champions, the 4 Pacific qualifiers were:
        # 3 partners: pac_partners[0], pac_partners[1], pac_partners[2]
        # 1 non-partner: pac_non_partners[0] (e.g. DRX)
        selected_partner_ids = [p.id for p in pac_partners[:3]]
        selected_np = pac_non_partners[0]

        # Mock Year 2027 Champions stage
        champ_roster = [
            {'id': pac_partners[0].id, 'club_id': pac_partners[0].id, 'name': pac_partners[0].name, 'region_slug': 'pacific', 'champions_seed': 1, 'is_partner': True},
            {'id': pac_partners[1].id, 'club_id': pac_partners[1].id, 'name': pac_partners[1].name, 'region_slug': 'pacific', 'champions_seed': 2, 'is_partner': True},
            {'id': pac_partners[2].id, 'club_id': pac_partners[2].id, 'name': pac_partners[2].name, 'region_slug': 'pacific', 'champions_seed': 3, 'is_partner': True},
            {'id': selected_np.id, 'club_id': selected_np.id, 'name': selected_np.name, 'region_slug': 'pacific', 'champions_seed': 4, 'is_partner': False},
        ]
        champ_stage = CampaignStage(
            campaign_id=campaign.id,
            year=2027,
            stage_key='champion',
            stage_name='VALORANT Champions Paris 2027',
            status='completed',
            stage_data=json.dumps({'roster': champ_roster}),
        )
        db.session.add(champ_stage)
        db.session.commit()

        # Advance to Year 2028 Kickoff
        campaign.current_year = 2028
        campaign.current_stage = 'kickoff'
        db.session.commit()

        # Provide 4 qualified teams for each region so all 4 regions have 12 teams
        mock_oq_data = {
            'pacific': {
                'qualified_teams': [
                    {'id': selected_np.id, 'name': selected_np.name, 'short_code': selected_np.short_code, 'story_rating': 88},
                    {'id': pac_non_partners[1].id, 'name': pac_non_partners[1].name, 'short_code': pac_non_partners[1].short_code, 'story_rating': 75},
                    {'id': pac_non_partners[2].id, 'name': pac_non_partners[2].name, 'short_code': pac_non_partners[2].short_code, 'story_rating': 74},
                    {'id': pac_non_partners[3].id, 'name': pac_non_partners[3].name, 'short_code': pac_non_partners[3].short_code, 'story_rating': 73},
                ]
            },
        }
        for r_slug in ['americas', 'emea', 'china']:
            reg_obj = Region.query.filter_by(slug=r_slug).first()
            np_states = CampaignClubState.query.filter_by(campaign_id=campaign.id, is_partner=False).join(Club).filter(Club.region_id == reg_obj.id).limit(4).all()
            mock_oq_data[r_slug] = {
                'qualified_teams': [{'id': s.club_id, 'name': s.club.name, 'short_code': s.club.short_code, 'story_rating': 75} for s in np_states]
            }

        from services.campaign_service import _prepare_kickoff_stage
        _prepare_kickoff_stage(campaign, mock_oq_data)

        # Retrieve Kickoff data for Year 2028
        k_data = get_kickoff_data(campaign.id, year=2028)
        self.assertIsNotNone(k_data)
        pac_seeds = k_data['regional_results']['pacific']['seeds']

        # Byes (seeds 1..4) MUST contain the 3 partners and the 1 non-partner (selected_np)
        bye_1 = pac_seeds.get('1') or pac_seeds.get(1)
        bye_2 = pac_seeds.get('2') or pac_seeds.get(2)
        bye_3 = pac_seeds.get('3') or pac_seeds.get(3)
        bye_4 = pac_seeds.get('4') or pac_seeds.get(4)
        bye_ids = {bye_1['id'], bye_2['id'], bye_3['id'], bye_4['id']}
        self.assertIn(selected_np.id, bye_ids, "Non-Partner Champions qualifier must receive a Bye in Kickoff!")
        for pid in selected_partner_ids:
            self.assertIn(pid, bye_ids, f"Partner {pid} from Champions must receive a Bye in Kickoff!")

        # Verify selected_np gets Seed 4 because their champions_seed was 4
        self.assertEqual(bye_4['id'], selected_np.id)

        # Cleanup
        db.session.delete(campaign)
        db.session.commit()

    def test_year2_kickoff_up_qt_byes_from_prev_season_global_elo(self):
        """Cách 2: Year 2+ Kickoff up-qt Byes come from Top 4 end-of-season Regional Global Elo.
        Non-Partner must still pass Year 2 Open Qualifier; if it fails OQ, it forfeits priority
        and the next highest prior-season Elo team present in Kickoff steps into the top 4.
        """
        campaign = create_campaign(name="Kickoff Year2 Elo Byes Test", start_year=2027)
        cid = campaign.id
        try:
            # Run complete Year 2027 circuit through Champions & advance to Year 2028
            run_open_qualifier_stage(cid)
            run_kickoff_stage(cid)
            run_master_stage(cid)
            sim_oq_stage1_all(cid)
            sim_stage1_all_interactive(cid)
            sim_ewc_qualifier_all_interactive(cid)
            sim_gauntlet_tournament_interactive(cid)
            sim_ewc_tournament_interactive(cid)
            sim_oq_stage2_all(cid)
            sim_stage2_all_interactive(cid)
            sim_champion_tournament_interactive(cid)
            advance_campaign_to_next_year(cid)

            campaign = db.session.get(Campaign, cid)
            self.assertEqual(campaign.current_year, 2028)

            # Inspect true Year 2027 end-of-season Pacific Global Elo rankings
            pac_elo_2027 = get_global_elo_leaderboard(cid, region_slug='pacific', year=2027)
            self.assertEqual(len(pac_elo_2027), 24)

            states_by_cid = {
                cs.club_id: cs
                for cs in CampaignClubState.query.filter_by(campaign_id=cid).all()
            }
            partner_ids_ordered = [
                r['club_id'] for r in pac_elo_2027 if states_by_cid[r['club_id']].is_partner
            ]
            np_ids_ordered = [
                r['club_id'] for r in pac_elo_2027 if not states_by_cid[r['club_id']].is_partner
            ]
            self.assertEqual(len(partner_ids_ordered), 8)
            self.assertGreaterEqual(len(np_ids_ordered), 6)

            # Artificially ensure we test a Non-Partner inside Top 4 Elo (either real or boosted via a fake 2027 match?
            # Even better: check natural Top 4 vs filtered Top 4 across two OQ lineups!)
            top_np = np_ids_ordered[0]
            bottom_nps = np_ids_ordered[-4:]

            # Build helper mock_oq for other 3 regions
            from models import Region, Club
            base_oq = {}
            for r_slug in ('americas', 'emea', 'china'):
                r_elo = get_global_elo_leaderboard(cid, region_slug=r_slug, year=2027)
                r_nps = [x for x in r_elo if not states_by_cid[x['club_id']].is_partner][:4]
                base_oq[r_slug] = {
                    'qualified_teams': [
                        {
                            'id': x['club_id'],
                            'name': x['name'],
                            'short_code': x['short_code'],
                            'story_rating': states_by_cid[x['club_id']].story_rating,
                        }
                        for x in r_nps
                    ]
                }

            # Case 1: top_np PASSES 2028 OQ alongside 3 lowest Non-Partners
            case1_nps = [top_np] + bottom_nps[:3]
            info_by_id = {r['club_id']: r for r in pac_elo_2027}
            oq1 = {
                **base_oq,
                'pacific': {
                    'qualified_teams': [
                        {
                            'id': tid,
                            'name': info_by_id[tid]['name'],
                            'short_code': info_by_id[tid]['short_code'],
                            'story_rating': states_by_cid[tid].story_rating,
                        }
                        for tid in case1_nps
                    ]
                },
            }
            _prepare_kickoff_stage(campaign, oq1)
            db.session.commit()

            k1 = get_kickoff_data(cid, year=2028)
            pac_seeds1 = k1['regional_results']['pacific']['seeds']
            byes1_ids = [
                (pac_seeds1.get(str(i)) or pac_seeds1.get(i))['id']
                for i in (1, 2, 3, 4)
            ]
            # Expected: strict top 4 among (8 partners + case1_nps) sorted by pac_elo_2027 order
            kickoff_pool1 = set(partner_ids_ordered) | set(case1_nps)
            expected_byes1 = [r['club_id'] for r in pac_elo_2027 if r['club_id'] in kickoff_pool1][:4]
            self.assertEqual(byes1_ids, expected_byes1)

            # Verify Kickoff metadata carries Elo Mùa 2027 priority label (not stale Champions Seed)
            bye1_obj = pac_seeds1.get('1') or pac_seeds1.get(1)
            self.assertIn('Elo Mùa 2027 #', bye1_obj.get('entry_source', ''))

            # Case 2: If top_np FAILS 2028 OQ (4 lowest NPs qualify instead), Kickoff skips ALL missing NPs
            # and strictly picks top 4 among actual 2028 Kickoff participants
            # Force existing pending kickoff stage to rebuild on new OQ input
            k_stage = CampaignStage.query.filter_by(campaign_id=cid, year=2028, stage_key='kickoff').first()
            db.session.delete(k_stage)
            db.session.commit()

            oq2 = {
                **base_oq,
                'pacific': {
                    'qualified_teams': [
                        {
                            'id': tid,
                            'name': info_by_id[tid]['name'],
                            'short_code': info_by_id[tid]['short_code'],
                            'story_rating': states_by_cid[tid].story_rating,
                        }
                        for tid in bottom_nps
                    ]
                },
            }
            _prepare_kickoff_stage(campaign, oq2)
            db.session.commit()

            k2 = get_kickoff_data(cid, year=2028)
            pac_seeds2 = k2['regional_results']['pacific']['seeds']
            byes2_ids = [
                (pac_seeds2.get(str(i)) or pac_seeds2.get(i))['id']
                for i in (1, 2, 3, 4)
            ]
            kickoff_pool2 = set(partner_ids_ordered) | set(bottom_nps)
            expected_byes2 = [r['club_id'] for r in pac_elo_2027 if r['club_id'] in kickoff_pool2][:4]
            self.assertEqual(byes2_ids, expected_byes2)
            self.assertNotIn(top_np, {
                (pac_seeds2.get(str(i)) or pac_seeds2.get(i))['id']
                for i in range(1, 13)
            }, "Non-Partner failing OQ must NOT appear in Kickoff")

            # Case 3 (Deterministic Top-1 Elo = Non-Partner via Partner swap):
            # Demote 2027 #1 Global Elo Pacific to Non-Partner & promote #9 Partner slot
            top1_cid = pac_elo_2027[0]['club_id']
            swap_in_cid = next(
                r['club_id'] for r in pac_elo_2027[4:]
                if not states_by_cid[r['club_id']].is_partner
            )
            was_top1_partner = states_by_cid[top1_cid].is_partner
            if was_top1_partner:
                states_by_cid[top1_cid].is_partner = False
                states_by_cid[swap_in_cid].is_partner = True
                db.session.commit()

            cur_partners_c3 = {
                r['club_id'] for r in pac_elo_2027 if states_by_cid[r['club_id']].is_partner
            }
            self.assertEqual(len(cur_partners_c3), 8)
            self.assertFalse(states_by_cid[top1_cid].is_partner)

            # 3a. Top-1 Elo Non-Partner PASSES OQ -> wins #1 up-qt Bye!
            db.session.delete(CampaignStage.query.filter_by(campaign_id=cid, year=2028, stage_key='kickoff').first())
            db.session.commit()
            cur_nps_c3 = [r['club_id'] for r in pac_elo_2027 if not states_by_cid[r['club_id']].is_partner]
            oq3a_nps = [top1_cid] + cur_nps_c3[-3:]
            _prepare_kickoff_stage(campaign, {
                **base_oq,
                'pacific': {
                    'qualified_teams': [
                        {
                            'id': tid,
                            'name': info_by_id[tid]['name'],
                            'short_code': info_by_id[tid]['short_code'],
                            'story_rating': states_by_cid[tid].story_rating,
                        }
                        for tid in oq3a_nps
                    ]
                },
            })
            db.session.commit()
            k3a = get_kickoff_data(cid, year=2028)
            seeds3a = k3a['regional_results']['pacific']['seeds']
            byes3a = [(seeds3a.get(str(i)) or seeds3a.get(i))['id'] for i in (1, 2, 3, 4)]
            self.assertEqual(byes3a[0], top1_cid, "Top-1 Elo Non-Partner passing OQ must receive Seed #1 up-qt Bye")

            # 3b. Top-1 Elo Non-Partner FAILS OQ -> must NOT enter Kickoff; ranks #2..#5 step up into Byes!
            db.session.delete(CampaignStage.query.filter_by(campaign_id=cid, year=2028, stage_key='kickoff').first())
            db.session.commit()
            oq3b_nps = cur_nps_c3[-4:]
            self.assertNotIn(top1_cid, oq3b_nps)
            _prepare_kickoff_stage(campaign, {
                **base_oq,
                'pacific': {
                    'qualified_teams': [
                        {
                            'id': tid,
                            'name': info_by_id[tid]['name'],
                            'short_code': info_by_id[tid]['short_code'],
                            'story_rating': states_by_cid[tid].story_rating,
                        }
                        for tid in oq3b_nps
                    ]
                },
            })
            db.session.commit()
            k3b = get_kickoff_data(cid, year=2028)
            seeds3b = k3b['regional_results']['pacific']['seeds']
            byes3b = [(seeds3b.get(str(i)) or seeds3b.get(i))['id'] for i in (1, 2, 3, 4)]
            expected3b = [
                r['club_id'] for r in pac_elo_2027
                if r['club_id'] in (cur_partners_c3 | set(oq3b_nps))
            ][:4]
            self.assertEqual(byes3b, expected3b)
            self.assertNotIn(top1_cid, byes3b)
            self.assertNotIn(top1_cid, {
                (seeds3b.get(str(i)) or seeds3b.get(i))['id'] for i in range(1, 13)
            }, "Top-1 Elo Non-Partner failing OQ must NOT enter Kickoff")
        finally:
            camp = db.session.get(Campaign, cid)
            if camp:
                db.session.delete(camp)
                db.session.commit()


if __name__ == '__main__':
    unittest.main()
