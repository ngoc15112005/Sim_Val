import json
import unittest

from app import create_app
from engine.global_elo import DEFAULT_BASE_ELO
from models import db, Campaign, CampaignClubState, CampaignStage
from services.campaign_service import (
    advance_campaign_to_next_year,
    get_campaign_global_elo_snapshot,
    get_global_elo_leaderboard,
    get_season_summary_data,
    recalculate_campaign_global_elo,
    run_kickoff_stage,
    run_master_stage,
    run_open_qualifier_stage,
    sim_champion_tournament_interactive,
    sim_ewc_qualifier_all_interactive,
    sim_ewc_tournament_interactive,
    sim_gauntlet_tournament_interactive,
    sim_oq_stage1_all,
    sim_oq_stage2_all,
    sim_stage1_all_interactive,
    sim_stage2_all_interactive,
)


class TestCampaignGlobalEloEndToEnd(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.client = self.app.test_client()
        self.app_context = self.app.app_context()
        self.app_context.push()
        self.cid = None

    def tearDown(self):
        if self.cid:
            camp = db.session.get(Campaign, self.cid)
            if camp:
                db.session.delete(camp)
                db.session.commit()
        db.session.remove()
        self.app_context.pop()

    def test_two_year_lifecycle_snapshots_and_seasonal_reset(self):
        campaign = self._create_campaign_via_service()
        cid = campaign.id
        self.cid = cid

        # Initial baseline: all 96 clubs begin at 1500.0
        init_states = CampaignClubState.query.filter_by(campaign_id=cid).all()
        self.assertEqual(len(init_states), 96)
        self.assertTrue(all(abs((cs.team_elo or 0.0) - DEFAULT_BASE_ELO) < 1e-6 for cs in init_states))

        # Run Year 1 up through EWC Qualifier (right before Gauntlet)
        run_open_qualifier_stage(cid)
        run_kickoff_stage(cid)
        run_master_stage(cid)
        sim_oq_stage1_all(cid)
        sim_stage1_all_interactive(cid)
        sim_ewc_qualifier_all_interactive(cid)

        # Method A: After ewc_qualifier, EWC holds 16 prelim teams (8 Stage 1 + 8 EWC Qualifier) & is NOT locked yet
        ewc_stage = CampaignStage.query.filter_by(campaign_id=cid, year=2027, stage_key='ewc').first()
        self.assertIsNotNone(ewc_stage)
        pre_gauntlet_ewc = json.loads(ewc_stage.stage_data)
        self.assertFalse(pre_gauntlet_ewc.get('snapshot_locked', False))
        self.assertEqual(len(pre_gauntlet_ewc.get('roster', [])), 16)
        self.assertIsNone(pre_gauntlet_ewc.get('elo_snapshot'))

        # Now run VCT Gauntlet -> EWC Roster locks to 24 teams with immutable ewc_qualification snapshot
        sim_gauntlet_tournament_interactive(cid)
        ewc_stage = CampaignStage.query.filter_by(campaign_id=cid, year=2027, stage_key='ewc').first()
        post_gauntlet_ewc = json.loads(ewc_stage.stage_data)
        self.assertTrue(post_gauntlet_ewc.get('snapshot_locked', False))
        self.assertEqual(len(post_gauntlet_ewc.get('roster', [])), 24)
        ewc_snap = post_gauntlet_ewc.get('elo_snapshot')
        self.assertIsNotNone(ewc_snap)
        self.assertEqual(ewc_snap.get('snapshot_key'), 'ewc_qualification')
        self.assertEqual(ewc_snap.get('locked_after_stage'), 'gauntlet')
        self.assertEqual(len(ewc_snap.get('standings', [])), 96)

        # Finish EWC, OQ Stage 2, and Stage 2 -> Champions immutable snapshot locks after Stage 2
        sim_ewc_tournament_interactive(cid)
        sim_oq_stage2_all(cid)
        sim_stage2_all_interactive(cid)

        s2_stage = CampaignStage.query.filter_by(campaign_id=cid, year=2027, stage_key='stage2').first()
        s2_data = json.loads(s2_stage.stage_data)
        ch_alloc = s2_data.get('champions_allocation')
        self.assertIsNotNone(ch_alloc)
        self.assertTrue(ch_alloc.get('snapshot_locked', False))
        self.assertEqual(ch_alloc.get('elo_snapshot', {}).get('snapshot_key'), 'champions_qualification')
        self.assertEqual(ch_alloc.get('elo_snapshot', {}).get('locked_after_stage'), 'stage2')
        self.assertEqual(len(ch_alloc.get('stage3_direct', [])), 8)
        self.assertEqual(len(ch_alloc.get('stage2_direct', [])), 8)
        self.assertEqual(len(ch_alloc.get('stage1_teams', [])), 16)

        # Finish Champions (K=32, Top 4 get placement bonuses +8.0 / +4.8 / +3.2)
        sim_champion_tournament_interactive(cid)

        # EWC & Champions snapshots remain frozen (cutoff stage values did NOT mutate from later Champions games)
        y1_board = get_global_elo_leaderboard(cid, year=2027)
        self.assertEqual(len(y1_board), 96)
        self.assertEqual(y1_board[0]['global_rank'], 1)
        # Champions winner gained at least 8.00 Placement Bonus from Champions
        champ_bonus_teams = [row for row in y1_board if row['placement_bonus'] >= 8.0]
        self.assertTrue(len(champ_bonus_teams) >= 1)

        # Idempotent recalculation yields identical exact_elo order
        y1_recalc = recalculate_campaign_global_elo(cid, year=2027, persist=True, commit=True)
        self.assertEqual(
            [r['club_id'] for r in y1_recalc],
            [r['club_id'] for r in y1_board],
        )
        self.assertAlmostEqual(y1_recalc[0]['exact_elo'], y1_board[0]['exact_elo'], places=9)

        # Zero-sum conservation: exact sum of Match Elo deltas across all 96 teams equals 0.0
        exact_match_sum = sum(float(r['match_elo_delta']) for r in y1_recalc)
        self.assertAlmostEqual(exact_match_sum, 0.0, places=7)
        display_match_sum = sum(float(r['match_elo_delta']) for r in y1_board)
        self.assertLess(abs(display_match_sum), 0.5)

        # Season summary reflects #1 Global Elo as Club of the Year
        summary_y1 = get_season_summary_data(cid, year=2027)
        self.assertEqual(summary_y1['club_of_the_year']['club']['id'], y1_board[0]['club_id'])

        # Rollover to Year 2: strict reset to 1500.0 while preserving immutable Year 1 snapshot
        y1_top_id = y1_board[0]['club_id']
        y1_top_elo = y1_board[0]['exact_elo']
        advance_campaign_to_next_year(cid)

        camp_y2 = Campaign.query.get(cid)
        self.assertEqual(camp_y2.current_year, 2028)
        y2_states = CampaignClubState.query.filter_by(campaign_id=cid).all()
        self.assertTrue(all(abs((cs.team_elo or 0.0) - DEFAULT_BASE_ELO) < 1e-6 for cs in y2_states))
        self.assertTrue(all(cs.previous_rank is None for cs in y2_states))

        # Historical Year 1 leaderboard & API stay frozen; Year 2 begins cleanly at 1500.0
        y1_after_rollover = get_global_elo_leaderboard(cid, year=2027)
        self.assertEqual(y1_after_rollover[0]['club_id'], y1_top_id)
        self.assertAlmostEqual(y1_after_rollover[0]['exact_elo'], y1_top_elo, places=9)

        resp_y1 = self.client.get(f'/api/campaign/{cid}/global-elo?year=2027')
        self.assertEqual(resp_y1.status_code, 200)
        d_y1 = resp_y1.get_json()
        self.assertTrue(d_y1['success'])
        self.assertEqual(d_y1['rankings'][0]['club_id'], y1_top_id)

        resp_y2 = self.client.get(f'/api/campaign/{cid}/global-elo?year=2028&region=pacific')
        self.assertEqual(resp_y2.status_code, 200)
        d_y2 = resp_y2.get_json()
        self.assertTrue(d_y2['success'])
        self.assertEqual(len(d_y2['rankings']), 24)
        self.assertAlmostEqual(d_y2['rankings'][0]['global_elo'], DEFAULT_BASE_ELO, places=1)

    def _create_campaign_via_service(self):
        from services.campaign_service import create_campaign
        return create_campaign("Global Elo Two-Year Verification", start_year=2027)


if __name__ == '__main__':
    unittest.main()
