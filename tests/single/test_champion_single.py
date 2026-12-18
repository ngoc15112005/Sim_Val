"""Single Tournament Mode lifecycle test for 32-team VALORANT Champions (3 Swiss Stages + 8-team SE Playoffs)."""

import unittest

from app import create_app
from engine.tournament import create_tournament, generate_bracket, simulate_all_pending
from models import Club, Match, Region, TournamentParticipant, db
from services.bracket_service import get_final_standings, get_swiss_data, group_playoff_rounds


class TestChampionSingleTournament(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.ctx = self.app.app_context()
        self.ctx.push()

    def tearDown(self):
        db.session.rollback()
        self.ctx.pop()

    def test_full_champion_32_single_tournament(self):
        regions = ['pacific', 'americas', 'emea', 'china']
        cids = []
        rseeds = []
        # Pick 8 teams per region: first 2 -> Stage 3 Direct (tier 1), next 2 -> Stage 2 Direct (tier 2), last 4 -> Stage 1 (tier 3)
        for r_slug in regions:
            reg = Region.query.filter_by(slug=r_slug).first()
            self.assertIsNotNone(reg)
            clubs = Club.query.filter_by(region_id=reg.id, is_active=True).limit(8).all()
            self.assertEqual(len(clubs), 8)
            for idx, c in enumerate(clubs):
                cids.append(c.id)
                rseeds.append(1 if idx < 2 else (2 if idx < 4 else 3))

        tour = create_tournament('champion', 'Champions 32 Test', cids, rseeds)
        db.session.commit()
        self.assertEqual(tour.type, 'champion')
        self.assertEqual(len(tour.participants), 32)

        generate_bracket(tour)
        db.session.commit()
        self.assertEqual(tour.status, 'swiss_1')

        s1_r1 = Match.query.filter_by(tournament_id=tour.id, round_type='swiss_1').all()
        self.assertEqual(len(s1_r1), 8)  # 16 Stage 1 teams -> 8 R1 matches

        simulate_all_pending(tour)
        db.session.commit()
        self.assertEqual(tour.status, 'finished')

        # Verify all 3 Swiss stages ran independently & Playoffs had 8 SE matches (incl. Bo3 3rd-place)
        for s_key in ('swiss_1', 'swiss_2', 'swiss_3'):
            ms = Match.query.filter_by(tournament_id=tour.id, round_type=s_key, status='completed').all()
            self.assertGreaterEqual(len(ms), 33)

        po_matches = Match.query.filter(
            Match.tournament_id == tour.id,
            Match.round_type.in_(['upper', 'grand', 'third_place']),
        ).all()
        self.assertEqual(len(po_matches), 8)
        tp = Match.query.filter_by(tournament_id=tour.id, round_name='third_place_match').first()
        self.assertIsNotNone(tp)
        self.assertEqual(tp.round_type, 'third_place')
        self.assertEqual(tp.status, 'completed')
        self.assertEqual(max(tp.team_a_score, tp.team_b_score), 2)

        parts = TournamentParticipant.query.filter_by(tournament_id=tour.id).all()
        self.assertEqual(sorted(p.final_rank for p in parts), list(range(1, 33)))
        p_third = next(p for p in parts if p.final_rank == 3)
        p_fourth = next(p for p in parts if p.final_rank == 4)
        self.assertEqual(p_third.club_id, tp.winner_id)
        self.assertEqual(p_fourth.club_id, tp.loser_id)

        playoff_data = group_playoff_rounds(tour)
        self.assertTrue(playoff_data['is_single_elim'])
        self.assertEqual(len(playoff_data['upper']['quarterfinals']), 4)
        self.assertEqual(len(playoff_data['upper']['semifinals']), 2)
        self.assertEqual(len(playoff_data['grand']), 1)
        self.assertEqual(len(playoff_data['third_place']), 1)

        standings = get_final_standings(tour)
        self.assertEqual(len(standings), 32)
        self.assertEqual(standings[2]['status_label'], 'Hạng ba')
        self.assertEqual(standings[3]['status_label'], 'Hạng tư')
        self.assertEqual(standings[24]['status_label'], 'Top 25-32')

        swiss_data = get_swiss_data(tour)
        self.assertTrue(swiss_data['is_champion'])
        self.assertEqual(len(swiss_data['swiss_stages']), 3)

        with self.app.test_client() as client:
            resp = client.get(f'/tournament/{tour.id}')
            self.assertEqual(resp.status_code, 200)
            html = resp.data.decode('utf-8')
            self.assertIn('Quarterfinals', html)
            self.assertIn('Grand Final', html)
            self.assertIn('3rd Place', html)


if __name__ == '__main__':
    unittest.main()
