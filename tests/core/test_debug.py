"""Debug script for 32-team Champions Single Tournament."""
import sys
sys.path.insert(0, '.')
from app import create_app
from models import db, Club, ClubRating, MatchMap, Match, TournamentParticipant, Tournament
from engine.tournament import create_tournament, generate_bracket, simulate_all_pending
from services.bracket_service import generate_playoff_matches


def run_debug():
    app = create_app()
    with app.app_context():
        ClubRating.query.delete()
        MatchMap.query.delete()
        Match.query.delete()
        TournamentParticipant.query.delete()
        Tournament.query.delete()
        db.session.commit()

        pools = {}
        for c in Club.query.all():
            pools.setdefault(c.region.slug, []).append(c)
        cids, rseeds = [], []
        for region in ['pacific', 'americas', 'emea', 'china']:
            sorted_c = sorted(pools[region], key=lambda c: c.current_rating, reverse=True)
            for i in range(8):
                cids.append(sorted_c[i].id)
                rseeds.append(1 if i < 2 else (2 if i < 4 else 3))
        tour = create_tournament('champion', 'C', cids, rseeds)
        generate_bracket(tour)
        db.session.commit()
        simulate_all_pending(tour)
        db.session.commit()

        advancing = TournamentParticipant.query.filter_by(
            tournament_id=tour.id,
        ).filter(TournamentParticipant.seed.isnot(None)).filter(TournamentParticipant.seed > 0).all()
        templates = generate_playoff_matches(tour, advancing)
        print(f'Advancing from DB: {len(advancing)}, Templates: {len(templates)}')


if __name__ == '__main__':
    run_debug()
