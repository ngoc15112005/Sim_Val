"""Single Tournament & pure format unit tests for 24-team Esports World Cup (EWC)."""

import unittest

from app import create_app
from engine.format import ewc
from engine.tournament import create_tournament, generate_bracket, simulate_all_pending
from models import Club, Match, Region, TournamentParticipant, db
from services.bracket_service import get_final_standings, get_swiss_data, group_playoff_rounds


class TestEWCFormatPure(unittest.TestCase):
    def setUp(self):
        self.regions = ['pacific', 'americas', 'emea', 'china']
        self.teams = []
        tid = 1
        for region in self.regions:
            for s in range(6):
                self.teams.append({
                    'id': tid,
                    'region': region,
                    'regional_seed': 1 if s < 2 else (2 if s < 4 else 3),
                    'short_code': f'{region[:3].upper()}{s+1}',
                    'rating': 92 - s * 3 - tid * 0.1,
                })
                tid += 1

    def test_ewc_config_and_partition(self):
        cfg = ewc.ewc_format_config()
        self.assertEqual(cfg['team_count'], 24)
        self.assertEqual(cfg['qualifier_teams'], 16)
        self.assertEqual(cfg['main_swiss_teams'], 16)
        self.assertTrue(cfg['third_place_match'])

        direct, qual = ewc.partition_ewc_teams(self.teams)
        self.assertEqual(len(direct), 8)
        self.assertEqual(len(qual), 16)
        self.assertEqual(len({t['id'] for t in direct + qual}), 24)

    def test_playoffs_draw_se_with_third_place(self):
        seeded = [{'id': i, 'short_code': f'S{i}', 'bracket_seed': i} for i in range(1, 9)]
        templates = ewc.generate_ewc_playoffs_draw(seeded)
        self.assertEqual(len(templates), 8)  # 4 QF + 2 SF + 1 3rd-place Bo3 + 1 GF Bo5
        tp = next((t for t in templates if t['round_name'] == 'third_place_match'), None)
        self.assertIsNotNone(tp)
        self.assertEqual(tp['round_type'], 'third_place')
        self.assertEqual(tp['sources']['team_a'], {'type': 'loser_of', 'value': 'semifinal_1'})
        self.assertEqual(tp['sources']['team_b'], {'type': 'loser_of', 'value': 'semifinal_2'})

        qfs = [t for t in templates if 'quarterfinal' in t['round_name']]
        self.assertEqual((qfs[0]['high_team']['id'], qfs[0]['low_team']['id']), (1, 8))
        self.assertEqual((qfs[1]['high_team']['id'], qfs[1]['low_team']['id']), (4, 5))
        self.assertEqual((qfs[2]['high_team']['id'], qfs[2]['low_team']['id']), (2, 7))
        self.assertEqual((qfs[3]['high_team']['id'], qfs[3]['low_team']['id']), (3, 6))

    def test_resolve_slot(self):
        completed = [
            {'round_name': 'quarterfinal_1', 'winner_id': 101, 'loser_id': 201},
            {'round_name': 'quarterfinal_2', 'winner_id': 102, 'loser_id': 202},
        ]
        sf1_tmpl = {
            'round_name': 'semifinal_1',
            'sources': {
                'team_a': {'type': 'winner_of', 'value': 'quarterfinal_1'},
                'team_b': {'type': 'winner_of', 'value': 'quarterfinal_2'},
            },
        }
        self.assertEqual(ewc.resolve_slot(sf1_tmpl, completed), (101, 102))


class TestEWCTournamentLifecycle(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.ctx = self.app.app_context()
        self.ctx.push()

    def tearDown(self):
        db.session.rollback()
        self.ctx.pop()

    def test_full_ewc_24_simulation(self):
        regions = ['pacific', 'americas', 'emea', 'china']
        cids = []
        rseeds = []
        for r_slug in regions:
            r = Region.query.filter_by(slug=r_slug).first()
            self.assertIsNotNone(r)
            clubs = Club.query.filter_by(region_id=r.id, is_active=True).limit(6).all()
            self.assertEqual(len(clubs), 6)
            for idx, c in enumerate(clubs):
                cids.append(c.id)
                rseeds.append(1 if idx < 2 else 2)  # 2 Direct Main Swiss + 4 Qualifier/At-large

        tour = create_tournament('ewc', 'EWC Riyadh 24 Test', cids, rseeds)
        db.session.commit()
        self.assertEqual(tour.type, 'ewc')
        self.assertEqual(len(tour.participants), 24)

        generate_bracket(tour)
        db.session.commit()
        self.assertEqual(tour.status, 'swiss_qualifier')
        sq_r1 = Match.query.filter_by(tournament_id=tour.id, round_type='swiss_qualifier').all()
        self.assertEqual(len(sq_r1), 8)  # 16 Qualifier teams -> 8 R1 matches

        simulate_all_pending(tour)
        db.session.commit()
        self.assertEqual(tour.status, 'finished')

        sq_done = Match.query.filter_by(tournament_id=tour.id, round_type='swiss_qualifier', status='completed').all()
        ms_done = Match.query.filter_by(tournament_id=tour.id, round_type='main_swiss', status='completed').all()
        po_matches = Match.query.filter(
            Match.tournament_id == tour.id,
            Match.round_type.in_(['upper', 'grand', 'third_place']),
        ).all()
        self.assertGreaterEqual(len(sq_done), 33)
        self.assertGreaterEqual(len(ms_done), 33)
        self.assertEqual(len(po_matches), 8)
        tp = Match.query.filter_by(tournament_id=tour.id, round_name='third_place_match').first()
        self.assertIsNotNone(tp)
        self.assertEqual(tp.round_type, 'third_place')
        self.assertEqual(tp.status, 'completed')
        self.assertEqual(max(tp.team_a_score, tp.team_b_score), 2)

        gf = Match.query.filter_by(tournament_id=tour.id, round_name='grand_final').first()
        self.assertIsNotNone(gf)
        self.assertEqual(gf.status, 'completed')

        participants = TournamentParticipant.query.filter_by(tournament_id=tour.id).all()
        self.assertEqual(sorted(p.final_rank for p in participants), list(range(1, 25)))
        p_champ = next(p for p in participants if p.final_rank == 1)
        p_runner = next(p for p in participants if p.final_rank == 2)
        p_third = next(p for p in participants if p.final_rank == 3)
        p_fourth = next(p for p in participants if p.final_rank == 4)
        self.assertEqual(p_champ.club_id, gf.winner_id)
        self.assertEqual(p_runner.club_id, gf.loser_id)
        self.assertEqual(p_third.club_id, tp.winner_id)
        self.assertEqual(p_fourth.club_id, tp.loser_id)

        playoff_data = group_playoff_rounds(tour)
        self.assertTrue(playoff_data['is_8team'])
        self.assertTrue(playoff_data.get('is_single_elim'))
        self.assertEqual(len(playoff_data['upper']['quarterfinals']), 4)
        self.assertEqual(len(playoff_data['upper']['semifinals']), 2)
        self.assertEqual(len(playoff_data['grand']), 1)
        self.assertEqual(len(playoff_data['third_place']), 1)
        self.assertEqual(len(playoff_data['lower']), 0)

        standings = get_final_standings(tour)
        self.assertEqual(len(standings), 24)
        self.assertEqual(standings[0]['status_label'], 'Vô địch')
        self.assertEqual(standings[1]['status_label'], 'Á quân')
        self.assertEqual(standings[2]['status_label'], 'Hạng ba')
        self.assertEqual(standings[3]['status_label'], 'Hạng tư')
        for i in range(4, 8):
            self.assertEqual(standings[i]['status_label'], 'Top 5-8')
        self.assertEqual(standings[8]['status_label'], 'Top 9-16')
        self.assertEqual(standings[16]['status_label'], 'Top 17-24')

        swiss_data = get_swiss_data(tour)
        self.assertTrue(swiss_data['is_ewc'])
        self.assertEqual(len(swiss_data['swiss_stages']), 2)

        with self.app.test_client() as client:
            resp = client.get(f'/tournament/{tour.id}')
            self.assertEqual(resp.status_code, 200)
            html = resp.data.decode('utf-8')
            self.assertIn('is-single-elim', html)
            self.assertIn('Quarterfinals', html)
            self.assertIn('Grand Final', html)
            self.assertIn('3rd Place', html)


if __name__ == '__main__':
    unittest.main()
