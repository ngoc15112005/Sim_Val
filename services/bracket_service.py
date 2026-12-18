"""
services/bracket_service.py — Bridge between format modules and DB models.

Converts DB objects to format-compatible dicts, calls format functions,
and returns results that routes can pass to Jinja2.
"""

from collections import OrderedDict
from engine.format import major, master, champion, ewc, swiss_v2
from models import db, Match, TournamentParticipant


def _team_to_dict(p):
    """Convert TournamentParticipant to format-compatible team dict."""
    return {
        'id': p.club_id,
        'region': p.region or '?',
        'regional_seed': p.regional_seed or 0,
        'name': p.club.name,
        'short_code': p.club.short_code,
        'rating': p.club.current_rating,
        'logo_url': p.club.logo_url,
        'bracket_seed': p.seed,
        'group': getattr(p, 'group_label', None),
    }


def _match_to_dict(m):
    """Convert Match model to format-compatible result dict."""
    return {
        'team_a_id': m.team_a_id,
        'team_b_id': m.team_b_id,
        'winner_id': m.winner_id,
        'loser_id': m.loser_id,
        'round_name': m.round_name,
        'round_type': m.round_type,
        'status': m.status,
    }


def _get_sequential_swiss_team_dicts(tournament, stage_key):
    """Build ordered team list with fresh 1..N stage_seeds for sequential Swiss stages."""
    participants = TournamentParticipant.query.filter_by(
        tournament_id=tournament.id,
    ).order_by(TournamentParticipant.seed, TournamentParticipant.id).all()

    def _stage_team(p, stage_seed):
        d = _team_to_dict(p)
        d['stage_seed'] = stage_seed
        d['initial_seed'] = stage_seed
        return d

    def _advancers_from(prev_key, take_count):
        prev_teams = _get_sequential_swiss_team_dicts(tournament, prev_key)
        prev_completed = [
            _match_to_dict(m)
            for m in Match.query.filter_by(tournament_id=tournament.id, round_type=prev_key, status='completed').all()
        ]
        std = swiss_v2.compute_swiss_standings(prev_teams, prev_completed)
        adv = [row['team'] for row in std if row.get('advanced')][:take_count]
        if len(adv) < take_count:
            adv = [row['team'] for row in std[:take_count]]
        return adv

    ttype = tournament.type
    if ttype == 'ewc':
        directs = [p for p in participants if p.regional_seed == 1]
        quals = [p for p in participants if p.regional_seed != 1]
        if len(directs) != 8 or len(quals) != 16:
            directs = participants[:8]
            quals = participants[8:24]
        if stage_key == 'swiss_qualifier':
            raw = [_stage_team(p, idx) for idx, p in enumerate(quals, start=1)]
            return swiss_v2.normalize_swiss_teams(raw) if len(raw) == 16 else raw
        adv_q = _advancers_from('swiss_qualifier', 8)
        raw = (
            [_stage_team(p, idx) for idx, p in enumerate(directs, start=1)]
            + [dict(t, stage_seed=idx, initial_seed=idx) for idx, t in enumerate(adv_q, start=9)]
        )
        return swiss_v2.normalize_swiss_teams(raw) if len(raw) == 16 else raw

    if ttype == 'champion':
        s3_dir = [p for p in participants if p.regional_seed == 1]
        s2_dir = [p for p in participants if p.regional_seed == 2]
        s1_ent = [p for p in participants if (p.regional_seed or 3) >= 3]
        if len(s3_dir) != 8 or len(s2_dir) != 8 or len(s1_ent) != 16:
            s3_dir, s2_dir, s1_ent = participants[:8], participants[8:16], participants[16:32]
        if stage_key == 'swiss_1':
            raw = [_stage_team(p, idx) for idx, p in enumerate(s1_ent, start=1)]
            return swiss_v2.normalize_swiss_teams(raw) if len(raw) == 16 else raw
        adv1 = _advancers_from('swiss_1', 8)
        s2_raw = (
            [_stage_team(p, idx) for idx, p in enumerate(s2_dir, start=1)]
            + [dict(t, stage_seed=idx, initial_seed=idx) for idx, t in enumerate(adv1, start=9)]
        )
        if stage_key == 'swiss_2':
            return swiss_v2.normalize_swiss_teams(s2_raw) if len(s2_raw) == 16 else s2_raw
        adv2 = _advancers_from('swiss_2', 8)
        s3_raw = (
            [_stage_team(p, idx) for idx, p in enumerate(s3_dir, start=1)]
            + [dict(t, stage_seed=idx, initial_seed=idx) for idx, t in enumerate(adv2, start=9)]
        )
        return swiss_v2.normalize_swiss_teams(s3_raw) if len(s3_raw) == 16 else s3_raw

    # Gauntlet (16 teams -> 3x 8-team Swiss)
    by_tier = {1: [], 2: [], 3: [], 4: []}
    for idx, p in enumerate(participants):
        r_seed = p.regional_seed if p.regional_seed in (1, 2, 3, 4) else ((idx // 4) + 1)
        by_tier[int(r_seed)].append(p)

    s1_raw = [_stage_team(p, idx) for idx, p in enumerate(by_tier[3] + by_tier[4], start=1)]
    s1_teams = swiss_v2.normalize_swiss_teams(s1_raw) if len(s1_raw) == 8 else s1_raw
    if stage_key == 'swiss_1':
        return s1_teams

    s1_adv = _advancers_from('swiss_1', 4)
    s2_raw = (
        [_stage_team(p, idx) for idx, p in enumerate(by_tier[2], start=1)]
        + [dict(t, stage_seed=idx, initial_seed=idx) for idx, t in enumerate(s1_adv, start=5)]
    )
    if stage_key == 'swiss_2':
        return swiss_v2.normalize_swiss_teams(s2_raw) if len(s2_raw) == 8 else s2_raw

    s2_adv = _advancers_from('swiss_2', 4)
    s3_raw = (
        [_stage_team(p, idx) for idx, p in enumerate(by_tier[1], start=1)]
        + [dict(t, stage_seed=idx, initial_seed=idx) for idx, t in enumerate(s2_adv, start=5)]
    )
    return swiss_v2.normalize_swiss_teams(s3_raw) if len(s3_raw) == 8 else s3_raw


def _get_gauntlet_stage_team_dicts(tournament, stage_key):
    return _get_sequential_swiss_team_dicts(tournament, stage_key)


def get_sequential_swiss_standings_raw(tournament, stage_key):
    """Compute independent 0-0 Swiss standings for Gauntlet/EWC/Champions sequential Swiss stages."""
    team_dicts = _get_sequential_swiss_team_dicts(tournament, stage_key)
    completed = [
        _match_to_dict(m)
        for m in Match.query.filter_by(tournament_id=tournament.id, round_type=stage_key, status='completed').all()
    ]
    return swiss_v2.compute_swiss_standings(team_dicts, completed)


def get_gauntlet_stage_standings_raw(tournament, stage_key):
    return get_sequential_swiss_standings_raw(tournament, stage_key)


def generate_swiss_matches(tournament, current_round, stage_key=None):
    """Generate next Swiss round matches for a tournament.

    Returns list of (team_a_id, team_b_id) pairs.
    """
    ttype = tournament.type
    if ttype in ('gauntlet', 'ewc', 'champion'):
        default_stage = 'swiss_qualifier' if ttype == 'ewc' else 'swiss_1'
        s_key = stage_key or (
            tournament.status
            if tournament.status in ('swiss_1', 'swiss_2', 'swiss_3', 'swiss_qualifier', 'main_swiss')
            else default_stage
        )
        team_dicts = _get_sequential_swiss_team_dicts(tournament, s_key)
        completed = [
            _match_to_dict(m)
            for m in Match.query.filter_by(tournament_id=tournament.id, round_type=s_key).all()
            if m.status == 'completed'
        ]
        pairs = swiss_v2.generate_swiss_round_pairings(team_dicts, current_round, completed)
        return [(a['id'], b['id']) for a, b in pairs]

    participants = TournamentParticipant.query.filter_by(
        tournament_id=tournament.id,
    ).order_by(TournamentParticipant.seed).all()

    if ttype in ('major', 'master'):
        swiss_teams = [p for p in participants if p.regional_seed and p.regional_seed >= 2]
    else:
        swiss_teams = list(participants)

    team_dicts = [_team_to_dict(p) for p in swiss_teams]

    # Direct query to avoid relationship caching
    matches = Match.query.filter_by(
        tournament_id=tournament.id, round_type='swiss',
    ).all()
    completed = [_match_to_dict(m) for m in matches if m.status == 'completed']

    if ttype in ('major', 'master'):
        pairs = master.generate_swiss_pairings(team_dicts, current_round, completed)
    else:
        pairs = major.generate_swiss_pairings(team_dicts, current_round, completed)

    return [(a['id'], b['id']) for a, b in pairs]


def generate_playoff_matches(tournament, advancing_participants):
    """Generate playoff bracket match templates for a tournament."""
    ttype = tournament.type
    n = len(advancing_participants)

    if n == 4:
        templates = major.generate_playoffs_4_teams(
            [dict(_team_to_dict(p), bracket_seed=p.seed or idx) for idx, p in enumerate(advancing_participants, 1)]
        )
    elif n == 8:
        if ttype in ('major', 'master'):
            pool_high = [p for p in advancing_participants if p.regional_seed == 1]
            pool_low = [p for p in advancing_participants if p.regional_seed and p.regional_seed >= 2]
            templates = master.generate_master_playoffs(
                [_team_to_dict(p) for p in pool_high],
                [_team_to_dict(p) for p in pool_low],
            )
        elif ttype in ('champion', 'ewc'):
            seeded = sorted(advancing_participants, key=lambda p: (p.seed or 999, p.id))
            templates = (champion if ttype == 'champion' else ewc).generate_champion_playoffs_draw(
                [dict(_team_to_dict(p), bracket_seed=p.seed or idx) for idx, p in enumerate(seeded, 1)]
            ) if ttype == 'champion' else ewc.generate_ewc_playoffs_draw(
                [dict(_team_to_dict(p), bracket_seed=p.seed or idx) for idx, p in enumerate(seeded, 1)]
            )
        else:
            # Generic 8-team
            templates = major.generate_playoffs_4_teams(
                [_team_to_dict(p) for p in advancing_participants[:4]]
            )
            return templates
    else:
        return []

    return templates


def resolve_playoff_slot(match_template, tournament):
    """Resolve TBD bracket slot to actual team IDs using completed matches."""
    ttype = tournament.type
    matches = Match.query.filter_by(
        tournament_id=tournament.id,
    ).filter(Match.round_type.in_(['upper', 'lower', 'grand', 'third_place'])).all()
    completed = [_match_to_dict(m) for m in matches if m.status == 'completed']

    if ttype in ('major', 'master'):
        return master.resolve_slot(match_template, completed)
    elif ttype == 'gauntlet':
        return major.resolve_slot(match_template, completed)
    elif ttype == 'champion':
        return champion.resolve_slot(match_template, completed)
    elif ttype == 'ewc':
        return ewc.resolve_slot(match_template, completed)
    return (None, None)


def get_swiss_standings(tournament):
    """Compute Swiss Stage standings for display.

    Returns list of dicts compatible with Jinja2 template:
      {club, wins, losses, results: ['W','L',...], advanced, rating}
    """
    ttype = tournament.type
    participants = TournamentParticipant.query.filter_by(
        tournament_id=tournament.id,
    ).order_by(TournamentParticipant.seed).all()

    if ttype in ('major', 'master'):
        swiss_teams = [p for p in participants if p.regional_seed and p.regional_seed >= 2]
    else:
        swiss_teams = list(participants)

    team_dicts = [_team_to_dict(p) for p in swiss_teams]
    matches = Match.query.filter_by(
        tournament_id=tournament.id, round_type='swiss',
    ).all()
    completed = [_match_to_dict(m) for m in matches if m.status == 'completed']

    if ttype in ('major', 'master'):
        base = master.get_swiss_standings(team_dicts, completed)
    else:
        base = major.get_swiss_standings(team_dicts, completed)

    # Enrich with per-round results and DB club object
    result = []
    for s in base:
        p = next((pp for pp in swiss_teams if pp.club_id == s['team']['id']), None)
        per_round = _get_per_round_results(tournament, s['team']['id'])
        result.append({
            'club': p.club if p else s['team'],
            'wins': s['wins'],
            'losses': s['losses'],
            'results': per_round,
            'advanced': s['advanced'],
            'rating': s['team'].get('rating', 0),
        })
    return result


def _get_per_round_results(tournament, club_id, round_type='swiss'):
    """Get per-round W/L results for a club_id, in chronological order."""
    results = []
    swiss_matches = Match.query.filter_by(
        tournament_id=tournament.id, round_type=round_type,
    ).order_by(Match.match_order).all()
    for m in swiss_matches:
        if m.status != 'completed':
            continue
        if m.team_a_id == club_id or m.team_b_id == club_id:
            results.append('W' if m.winner_id == club_id else 'L')
    return results


def _build_sequential_swiss_data(tournament):
    """Build sequential Swiss Stage views and waiting direct-entry pools for Gauntlet, EWC 24, and Champions 32."""
    all_participants = TournamentParticipant.query.filter_by(
        tournament_id=tournament.id,
    ).order_by(TournamentParticipant.seed, TournamentParticipant.id).all()
    p_by_id = {p.club_id: p for p in all_participants}
    ttype = tournament.type

    if ttype == 'ewc':
        stage_defs = [
            ('swiss_qualifier', 'Swiss Qualifier (16 Đội · Regional + At-large)', 8),
            ('main_swiss', 'Main Swiss (+8 Direct Main Swiss · 0-0 Độc lập)', 8),
        ]
        stage_status_order = {'swiss_qualifier': 1, 'main_swiss': 2, 'playoffs': 3, 'finished': 4}
    elif ttype == 'champion':
        stage_defs = [
            ('swiss_1', 'Stage 1 Swiss (16 Đội · Elo Next-Best & At-large)', 8),
            ('swiss_2', 'Stage 2 Swiss (+8 Stage 2 Direct · 0-0 Độc lập)', 8),
            ('swiss_3', 'Stage 3 Swiss (+8 Global Elo Top 2 · 0-0 Độc lập)', 8),
        ]
        stage_status_order = {'swiss_1': 1, 'swiss_2': 2, 'swiss_3': 3, 'playoffs': 4, 'finished': 5}
    else:
        stage_defs = [
            ('swiss_1', 'Swiss Stage 1 (Seed #3 & #4)', 4),
            ('swiss_2', 'Swiss Stage 2 (+4 Seed #2)', 4),
            ('swiss_3', 'Swiss Stage 3 (+4 Seed #1)', 4),
        ]
        stage_status_order = {'swiss_1': 1, 'swiss_2': 2, 'swiss_3': 3, 'playoffs': 4, 'finished': 5}

    cur_idx = stage_status_order.get(tournament.status, 1)
    stages_out = []
    active_standings = []
    active_rounds = OrderedDict()

    for s_idx, (s_key, s_title, adv_target) in enumerate(stage_defs, start=1):
        matches = Match.query.filter_by(
            tournament_id=tournament.id, round_type=s_key,
        ).order_by(Match.match_order).all()
        unlocked = cur_idx >= s_idx or bool(matches)
        std_rows = []
        rounds_map = OrderedDict()

        if unlocked:
            raw_std = get_sequential_swiss_standings_raw(tournament, s_key)
            for s in raw_std:
                p = p_by_id.get(s['team']['id'])
                per_round = _get_per_round_results(tournament, s['team']['id'], round_type=s_key)
                std_rows.append({
                    'club': p.club if p else s['team'],
                    'wins': s['wins'],
                    'losses': s['losses'],
                    'buchholz': s.get('buchholz', 0),
                    'map_diff': s.get('map_diff', 0),
                    'results': per_round,
                    'advanced': s['advanced'],
                    'eliminated': s.get('eliminated', False),
                    'rating': s['team'].get('rating', 0),
                })

            for m in matches:
                rn = m.round_name
                if rn not in rounds_map:
                    num = rn.split('_round')[-1] if '_round' in rn else ''.join(c for c in rn if c.isdigit())
                    rounds_map[rn] = {
                        'round_name': rn,
                        'label': f'Vòng {num}' if num else rn,
                        'matches': [],
                    }
                rounds_map[rn]['matches'].append(resolve_match_display(m))

        completed = unlocked and (
            cur_idx > s_idx
            or (sum(1 for r in std_rows if r.get('advanced')) >= adv_target)
        )
        stage_info = {
            'key': s_key,
            'title': s_title,
            'unlocked': unlocked,
            'completed': completed,
            'is_final_swiss': (s_idx == len(stage_defs)),
            'standings': std_rows,
            'rounds': rounds_map,
        }
        stages_out.append(stage_info)
        if unlocked:
            active_standings = std_rows
            active_rounds = rounds_map

    waiting_pools = []
    waiting_seed2 = []
    waiting_seed1 = []
    if ttype == 'ewc':
        dir_teams = [
            {'club': p.club, 'regional_seed': p.regional_seed or 1, 'rating': p.club.current_rating}
            for idx, p in enumerate(all_participants, start=1)
            if p.regional_seed == 1 or (p.regional_seed is None and idx <= 8)
        ]
        if cur_idx < 2 and dir_teams:
            waiting_pools.append({'title': 'Chờ tại Main Swiss (8 Direct Entry)', 'subtitle': 'Bắt đầu 0-0 khi Swiss Qualifier kết thúc', 'teams': dir_teams})
    elif ttype == 'champion':
        s3_dir = [
            {'club': p.club, 'regional_seed': p.regional_seed or 1, 'rating': p.club.current_rating}
            for idx, p in enumerate(all_participants, start=1)
            if p.regional_seed == 1 or (p.regional_seed is None and idx <= 8)
        ]
        s2_dir = [
            {'club': p.club, 'regional_seed': p.regional_seed or 2, 'rating': p.club.current_rating}
            for idx, p in enumerate(all_participants, start=1)
            if p.regional_seed == 2 or (p.regional_seed is None and 9 <= idx <= 16)
        ]
        if cur_idx < 3 and s3_dir:
            waiting_pools.append({'title': 'Chờ tại Stage 3 Swiss (8 Global Elo Top 2)', 'subtitle': 'Bắt đầu 0-0 khi Stage 2 Swiss kết thúc', 'teams': s3_dir})
        if cur_idx < 2 and s2_dir:
            waiting_pools.append({'title': 'Chờ tại Stage 2 Swiss (8 Regional Stage 2 Direct)', 'subtitle': 'Bắt đầu 0-0 khi Stage 1 Swiss kết thúc', 'teams': s2_dir})
    else:
        waiting_seed2 = [
            {'club': p.club, 'regional_seed': p.regional_seed or 2, 'rating': p.club.current_rating}
            for p in all_participants if (p.regional_seed == 2 or (p.regional_seed is None and 5 <= (p.seed or 0) <= 8))
        ] if cur_idx < 2 else []
        waiting_seed1 = [
            {'club': p.club, 'regional_seed': p.regional_seed or 1, 'rating': p.club.current_rating}
            for p in all_participants if (p.regional_seed == 1 or (p.regional_seed is None and 1 <= (p.seed or 0) <= 4))
        ] if cur_idx < 3 else []
        if waiting_seed1:
            waiting_pools.append({'title': 'Chờ tại Swiss Stage 3 (4 Seed #1)', 'subtitle': 'Bắt đầu 0-0 khi Swiss Stage 2 kết thúc', 'teams': waiting_seed1})
        if waiting_seed2:
            waiting_pools.append({'title': 'Chờ tại Swiss Stage 2 (4 Seed #2)', 'subtitle': 'Bắt đầu 0-0 khi Swiss Stage 1 kết thúc', 'teams': waiting_seed2})

    return {
        'is_multi_swiss': True,
        'is_gauntlet': (ttype == 'gauntlet'),
        'is_ewc': (ttype == 'ewc'),
        'is_champion': (ttype == 'champion'),
        'current_stage': tournament.status,
        'swiss_stages': stages_out,
        'waiting_pools': waiting_pools,
        'waiting_seed2': waiting_seed2,
        'waiting_seed1': waiting_seed1,
        'standings': active_standings,
        'rounds': active_rounds,
        'direct_qualifiers': [],
    }


def _build_gauntlet_swiss_data(tournament):
    return _build_sequential_swiss_data(tournament)


def get_swiss_data(tournament):
    """Build Swiss Stage data for Master/Gauntlet/EWC/Champions."""
    ttype = tournament.type
    if ttype not in ('major', 'master', 'gauntlet', 'ewc', 'champion'):
        return None
    if ttype in ('gauntlet', 'ewc', 'champion'):
        return _build_sequential_swiss_data(tournament)

    # Identify Swiss participants
    all_participants = TournamentParticipant.query.filter_by(
        tournament_id=tournament.id,
    ).order_by(TournamentParticipant.seed).all()

    if ttype in ('major', 'master'):
        swiss_participants = [p for p in all_participants
                              if p.regional_seed and p.regional_seed >= 2]
        direct_participants = [p for p in all_participants
                               if p.regional_seed == 1]
    else:
        swiss_participants = list(all_participants)
        direct_participants = []

    # Standings (reuse existing function)
    standings = get_swiss_standings(tournament)

    # Group matches by round
    swiss_matches = Match.query.filter_by(
        tournament_id=tournament.id, round_type='swiss',
    ).order_by(Match.match_order).all()

    rounds = OrderedDict()
    for m in swiss_matches:
        rn = m.round_name
        if rn not in rounds:
            # Extract round number from "swiss_round1" / "swiss_round2" etc
            num = ''.join(c for c in rn if c.isdigit())
            rounds[rn] = {
                'round_name': rn,
                'label': f'Vòng {num}' if num else rn,
                'matches': [],
            }
        rounds[rn]['matches'].append(resolve_match_display(m))

    # Direct qualifiers display (Masters 1 / Masters 2)
    direct_qualifiers = []
    if ttype in ('major', 'master'):
        for p in direct_participants:
            direct_qualifiers.append({
                'club': p.club,
                'regional_seed': p.regional_seed,
                'rating': p.club.current_rating,
            })
        # Sort by regional_seed
        direct_qualifiers.sort(key=lambda d: d['regional_seed'])

    return {
        'standings': standings,
        'rounds': rounds,
        'direct_qualifiers': direct_qualifiers,
    }


def get_final_standings(tournament):
    """Compute final standings for display after tournament completes.

    Returns list of dicts:
      {rank, club, region, status_label, status_class, wins, losses}
    Sorted by rank (ascending, 1 first).
    """
    from engine.tournament import _finalize_tournament

    all_matches = Match.query.filter_by(tournament_id=tournament.id).all()

    # Self-heal: ensure playoff participants have final_rank assigned if tournament is finished
    gf = next((m for m in all_matches if m.round_type == 'grand' and m.status == 'completed'), None)
    if gf and gf.winner_id:
        _finalize_tournament(tournament)
        db.session.flush()

    participants = TournamentParticipant.query.filter_by(
        tournament_id=tournament.id,
    ).all()

    if not participants:
        return []

    ttype = tournament.type

    # Collect stats: count wins/losses from all completed matches
    stats_by_club = {}
    for m in all_matches:
        if m.status != 'completed' or m.winner_id is None:
            continue
        for cid in (m.team_a_id, m.team_b_id):
            if cid is None:
                continue
            if cid not in stats_by_club:
                stats_by_club[cid] = {'wins': 0, 'losses': 0}
            if cid == m.winner_id:
                stats_by_club[cid]['wins'] += 1
            else:
                stats_by_club[cid]['losses'] += 1

    standings = []
    for p in participants:
        rank = p.final_rank
        if rank is None:
            rank = len(participants)

        # Status label and styling class
        if rank == 1:
            status_label = 'Vô địch'
            status_class = 'champion'
        elif rank == 2:
            status_label = 'Á quân'
            status_class = 'runner-up'
        elif rank in (3, 4):
            status_label = 'Hạng ba' if rank == 3 else 'Hạng tư'
            status_class = 'third' if rank == 3 else 'fourth'
        elif rank in (5, 6, 7, 8):
            if ttype in ('ewc', 'gauntlet', 'champion'):
                status_label = 'Top 5-8'
            else:
                status_label = 'Top 5-6' if rank in (5, 6) else 'Top 7-8'
            status_class = 'ranked'
        elif 9 <= rank <= 16:
            if ttype in ('ewc', 'champion'):
                status_label = 'Top 9-16'
            else:
                status_label = 'Top 9-12' if rank <= 12 else 'Top 13-16'
            status_class = 'eliminated'
        elif 17 <= rank <= 24:
            status_label = 'Top 17-24'
            status_class = 'eliminated'
        elif 25 <= rank <= 32:
            status_label = 'Top 25-32'
            status_class = 'eliminated'
        else:
            status_label = f'#{rank}'
            status_class = 'eliminated'

        s = stats_by_club.get(p.club_id, {'wins': 0, 'losses': 0})
        standings.append({
            'rank': rank,
            'club': p.club,
            'region': p.region,
            'seed': p.seed,
            'regional_seed': p.regional_seed,
            'wins': s['wins'],
            'losses': s['losses'],
            'status_label': status_label,
            'status_class': status_class,
        })

    standings.sort(key=lambda s: (s['rank'], -s['wins'], s['losses']))
    return standings


def group_playoff_rounds(tournament):
    """Group playoff matches into actual Liquipedia-style round columns.

    Returns:
      {
        'is_8team': bool,
        'upper': OrderedDict(round_key -> [matches...]),
        'lower': OrderedDict(round_key -> [matches...]),
        'grand': [grand_final_match],
        'labels': {round_key: 'Header Label', ...},
      }
    """
    from collections import OrderedDict

    all_matches = Match.query.filter_by(
        tournament_id=tournament.id,
    ).filter(Match.round_type.in_(['upper', 'lower', 'grand', 'third_place'])).order_by(Match.match_order).all()

    match_by_name = {m.round_name: m for m in all_matches}
    has_8team = any('quarterfinal' in m.round_name for m in all_matches if m.round_type == 'upper')

    bracket = {
        'is_8team': has_8team,
        'upper': OrderedDict(),
        'lower': OrderedDict(),
        'grand': [],
        'third_place': [],
        'labels': {},
    }

    if tournament.type in ('ewc', 'champion'):
        bracket['is_single_elim'] = True
        bracket['labels'] = {
            'quarterfinals': 'Quarterfinals',
            'semifinals': 'Semifinals',
            'third_place': '3rd Place (BO3)',
            'grand_final': 'Grand Final',
        }
        qf_names = ['quarterfinal_1', 'quarterfinal_2', 'quarterfinal_3', 'quarterfinal_4']
        qf = [match_by_name[k] for k in qf_names if k in match_by_name]
        if qf:
            bracket['upper']['quarterfinals'] = qf

        sf_names = ['semifinal_1', 'semifinal_2']
        sf = [match_by_name[k] for k in sf_names if k in match_by_name]
        if sf:
            bracket['upper']['semifinals'] = sf

        if 'grand_final' in match_by_name:
            bracket['grand'] = [match_by_name['grand_final']]

        if 'third_place_match' in match_by_name:
            bracket['third_place'] = [match_by_name['third_place_match']]

        return bracket

    if has_8team:
        # Upper bracket:
        # Quarterfinals order: 1, 4, 2, 3 so (1,4) feed US1 and (2,3) feed US2
        uq_names = ['upper_quarterfinal_1', 'upper_quarterfinal_4', 'upper_quarterfinal_2', 'upper_quarterfinal_3']
        uq = [match_by_name[k] for k in uq_names if k in match_by_name]
        if uq:
            bracket['upper']['upper_quarterfinals'] = uq

        us_names = ['upper_semifinal_1', 'upper_semifinal_2']
        us = [match_by_name[k] for k in us_names if k in match_by_name]
        if us:
            bracket['upper']['upper_semifinals'] = us

        if 'upper_final' in match_by_name:
            bracket['upper']['upper_final'] = [match_by_name['upper_final']]

        # Lower bracket:
        lr1_names = ['lower_round1_1', 'lower_round1_2']
        lr1 = [match_by_name[k] for k in lr1_names if k in match_by_name]
        if lr1:
            bracket['lower']['lower_round1'] = lr1

        lq_names = ['lower_quarterfinal_1', 'lower_quarterfinal_2']
        lq = [match_by_name[k] for k in lq_names if k in match_by_name]
        if lq:
            bracket['lower']['lower_quarterfinals'] = lq

        if 'lower_semifinal' in match_by_name:
            bracket['lower']['lower_semifinals'] = [match_by_name['lower_semifinal']]

        if 'lower_final' in match_by_name:
            bracket['lower']['lower_final'] = [match_by_name['lower_final']]

        if 'grand_final' in match_by_name:
            bracket['grand'] = [match_by_name['grand_final']]

        bracket['labels'] = {
            'upper_quarterfinals': 'UB Quarterfinals',
            'upper_semifinals': 'UB Semifinals',
            'upper_final': 'Upper Final',
            'lower_round1': 'Lower Round 1',
            'lower_quarterfinals': 'LB Quarterfinals',
            'lower_semifinals': 'LB Semifinals',
            'lower_final': 'Lower Final',
            'grand_final': 'Grand Final',
        }
    else:
        # 4-team (Major)
        us_names = ['upper_semifinal_1', 'upper_semifinal_2']
        us = [match_by_name[k] for k in us_names if k in match_by_name]
        if us:
            bracket['upper']['upper_semifinals'] = us

        if 'upper_final' in match_by_name:
            bracket['upper']['upper_final'] = [match_by_name['upper_final']]

        lr1 = [match_by_name[k] for k in ['lower_round1', 'lower_semifinals', 'lower_semifinal'] if k in match_by_name]
        if lr1:
            bracket['lower']['lower_semifinals'] = lr1

        if 'lower_final' in match_by_name:
            bracket['lower']['lower_final'] = [match_by_name['lower_final']]

        if 'grand_final' in match_by_name:
            bracket['grand'] = [match_by_name['grand_final']]

        bracket['labels'] = {
            'upper_semifinals': 'UB Semifinals',
            'upper_final': 'Upper Final',
            'lower_semifinals': 'LB Semifinals',
            'lower_final': 'Lower Final',
            'grand_final': 'Grand Final',
        }

    return bracket


def _match_label(m):
    """Human-readable round label for bracket display (Liquipedia style)."""
    name = m.round_name if hasattr(m, 'round_name') else str(m)
    if 'quarterfinal' in name:
        if 'upper' in name:
            return 'UB Quarterfinals'
        elif 'lower' in name:
            return 'Lower Bracket Quarterfinals'
        return 'Quarterfinals'
    elif 'semifinal' in name:
        if 'upper' in name:
            return 'Upper Bracket Semifinals'
        elif 'lower' in name:
            return 'Lower Bracket Semifinals'
        return 'Semifinals'
    elif 'round1' in name:
        return 'Lower Bracket Round 1'
    elif 'final' in name:
        if 'grand' in name:
            return 'Grand Final'
        return 'Upper Bracket Final' if 'upper' in name else 'Lower Bracket Final'
    elif 'third_place' in name:
        return '3rd Place Match'
    return name


def _match_short_label(m):
    """Short round label for column header (Liquipedia style)."""
    return _match_label(m)


def resolve_match_display(m):
    """Convert a Match to display dict for Jinja2."""
    if m is None:
        return None
    return {
        'id': m.id,
        'round_type': m.round_type,
        'round_name': m.round_name,
        'match_order': m.match_order,
        'team_a_id': m.team_a_id,
        'team_b_id': m.team_b_id,
        'team_a': m.team_a.short_code if m.team_a else 'TBD',
        'team_b': m.team_b.short_code if m.team_b else 'TBD',
        'name_a': m.team_a.name if m.team_a else 'TBD',
        'name_b': m.team_b.name if m.team_b else 'TBD',
        'logo_a': m.team_a.logo_url if m.team_a else '',
        'logo_b': m.team_b.logo_url if m.team_b else '',
        'score_a': m.team_a_score if m.team_a_score is not None else '—',
        'score_b': m.team_b_score if m.team_b_score is not None else '—',
        'win_a': m.winner_id == m.team_a_id if m.winner_id and m.team_a else False,
        'win_b': m.winner_id == m.team_b_id if m.winner_id and m.team_b else False,
        'winner_id': m.winner_id,
        'status': m.status,
        'is_manual': m.is_manual,
        'maps': [f'{mp.team_a_score}-{mp.team_b_score}' for mp in (m.maps or [])],
        'maps_detail': [{'a': mp.team_a_score, 'b': mp.team_b_score} for mp in (m.maps or [])],
    }


def get_groups_data(tournament):
    """Build GSL Group Stage data for Champion tournament.

    Returns dict:
      {
        'A': {
          'standings': [{rank, club, wins, losses, round_diff, status}, ...],
          'matches': {
            'opening': [match_display_dict, ...],
            'winners': [...],
            'elimination': [...],
            'decider': [...],
          }
        },
        'B': {...}, 'C': {...}, 'D': {...}
      }
    """
    # Get all group matches grouped by group_label
    group_matches = Match.query.filter_by(
        tournament_id=tournament.id, round_type='group',
    ).order_by(Match.match_order).all()

    # Group by group_label
    by_group = {}
    for m in group_matches:
        # round_name format: 'groupA_opening1', 'groupB_winners_match', etc.
        parts = m.round_name.split('_')
        if len(parts) < 2:
            continue
        grp = parts[0].replace('group', '')
        if grp not in ('A', 'B', 'C', 'D'):
            continue
        # Stage: opening1, opening2, winners_match, elimination_match, decider_match
        stage = '_'.join(parts[1:])

        if grp not in by_group:
            by_group[grp] = {'standings': [], 'matches': {}}
        if stage not in by_group[grp]['matches']:
            by_group[grp]['matches'][stage] = []
        by_group[grp]['matches'][stage].append(m)

    # For each group, compute standings and build display dicts
    result = {}
    for grp, data in by_group.items():
        standings = _compute_group_standings(tournament, grp)
        data['standings'] = standings

        # Build display dicts for matches
        display_matches = {}
        for stage, matches in data['matches'].items():
            display_matches[stage] = [resolve_match_display(m) for m in matches]
        data['matches'] = display_matches

        result[grp] = data

    # Ensure all 4 groups are in result (in case some haven't started)
    for grp in ('A', 'B', 'C', 'D'):
        if grp not in result:
            result[grp] = {'standings': [], 'matches': {}}

    return result


def _compute_group_standings(tournament, group_label):
    """Compute standings for one group: rank, club, wins, losses, round_diff, status.

    status: 'qualified' (top 2), 'eliminated' (bottom 2), 'pending' (no matches)
    """
    # Get all matches for this group
    grp_matches = Match.query.filter_by(
        tournament_id=tournament.id, round_type='group',
    ).all()
    grp_matches = [m for m in grp_matches
                   if m.round_name.split('_')[0] == f'group{group_label}']

    # Get participants in this group
    participants = TournamentParticipant.query.filter_by(
        tournament_id=tournament.id, group_label=group_label,
    ).order_by(TournamentParticipant.id).all()

    # Compute W-L and round diff for each
    records = {}
    for p in participants:
        if p.club_id is None:
            continue
        rec = {'wins': 0, 'losses': 0, 'round_for': 0, 'round_against': 0}
        records[p.club_id] = rec

    for m in grp_matches:
        if m.status != 'completed' or m.team_a_score is None:
            continue
        if m.team_a_id in records:
            records[m.team_a_id]['round_for'] += m.team_a_score
            records[m.team_a_id]['round_against'] += m.team_b_score
            if m.winner_id == m.team_a_id:
                records[m.team_a_id]['wins'] += 1
            else:
                records[m.team_a_id]['losses'] += 1
        if m.team_b_id in records:
            records[m.team_b_id]['round_for'] += m.team_b_score
            records[m.team_b_id]['round_against'] += m.team_a_score
            if m.winner_id == m.team_b_id:
                records[m.team_b_id]['wins'] += 1
            else:
                records[m.team_b_id]['losses'] += 1

    # Build standings list
    standings = []
    for p in participants:
        rec = records.get(p.club_id)
        if rec is None:
            continue
        # Determine status based on which matches have been played
        all_done = all(m.status == 'completed' for m in grp_matches)
        decider_done = any(
            m.status == 'completed' and 'decider' in m.round_name
            for m in grp_matches
        )

        # If group is fully done, top 2 qualified, rest eliminated
        if decider_done:
            sorted_records = sorted(records.items(), key=lambda x: (-x[1]['wins'], x[1]['losses']))
            team_rank = next(
                (idx + 1 for idx, (cid, _) in enumerate(sorted_records) if cid == p.club_id),
                99
            )
            status = 'qualified' if team_rank <= 2 else 'eliminated'
        else:
            # No matches played yet or only opening done
            status = 'pending'

        standings.append({
            'rank': 0,  # filled in after sort
            'club': p.club,
            'regional_seed': p.regional_seed or 99,
            'wins': rec['wins'],
            'losses': rec['losses'],
            'round_for': rec['round_for'],
            'round_against': rec['round_against'],
            'round_diff': rec['round_for'] - rec['round_against'],
            'round_record': f"{rec['round_for']}-{rec['round_against']}",
            'status': status,
        })

    # Sort: wins desc, losses asc, round_diff desc, regional_seed asc
    standings.sort(key=lambda s: (-s['wins'], s['losses'], -s['round_diff'], s.get('regional_seed', 99)))
    for i, s in enumerate(standings):
        s['rank'] = i + 1
        # Update status based on final rank
        if s['status'] == 'qualified' or s['status'] == 'eliminated':
            pass  # keep
        elif s['rank'] <= 2:
            s['status'] = 'qualified'  # projected
        else:
            s['status'] = 'eliminated'  # projected

    return standings


def get_group_matches(tournament):
    """Legacy GSL template helper retained for compatibility (returns empty list in V2 Swiss formats)."""
    return []
