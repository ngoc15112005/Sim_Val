from datetime import datetime, timezone
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import event
from config import Config

db = SQLAlchemy()


class Region(db.Model):
    __tablename__ = 'regions'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), nullable=False)
    slug = db.Column(db.String(20), unique=True, nullable=False)
    clubs = db.relationship('Club', backref='region', lazy=True)

    def to_dict(self):
        return {'id': self.id, 'name': self.name, 'slug': self.slug}


class Club(db.Model):
    __tablename__ = 'clubs'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    short_code = db.Column(db.String(5), unique=True, nullable=False)
    region_id = db.Column(db.Integer, db.ForeignKey('regions.id'), nullable=False)
    base_rating = db.Column(db.Integer, default=80)
    current_rating = db.Column(db.Integer, default=80)
    logo_url = db.Column(db.String(300))
    is_active = db.Column(db.Boolean, default=True)

    rating_history = db.relationship('ClubRating', backref='club', lazy=True,
                                     order_by='ClubRating.id.desc()')

    def to_dict(self):
        from engine.partnership import get_club_country_info
        reg_slug = self.region.slug if self.region else 'pacific'
        c_info = get_club_country_info(self.short_code, reg_slug)
        return {
            'id': self.id, 'name': self.name, 'short_code': self.short_code,
            'region_id': self.region_id, 'region_slug': reg_slug,
            'base_rating': self.base_rating, 'current_rating': self.current_rating,
            'logo_url': self.logo_url, 'is_active': self.is_active,
            'country_code': c_info['country_code'],
            'country_name': c_info['country_name'],
            'country_short_name': c_info['short_name'],
            'country_flag': c_info['flag'],
        }


class Role(db.Model):
    __tablename__ = 'roles'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(30), unique=True, nullable=False)

    def to_dict(self):
        return {'id': self.id, 'name': self.name}


class Player(db.Model):
    __tablename__ = 'players'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    age = db.Column(db.Integer, default=20)
    club_id = db.Column(db.Integer, db.ForeignKey('clubs.id'))
    role_id = db.Column(db.Integer, db.ForeignKey('roles.id'))
    rating = db.Column(db.Integer, default=80)
    is_active = db.Column(db.Boolean, default=True)

    club = db.relationship('Club', backref='players')
    role = db.relationship('Role', backref='players')

    def to_dict(self):
        return {
            'id': self.id, 'name': self.name, 'age': self.age,
            'club_id': self.club_id, 'role_id': self.role_id,
            'rating': self.rating, 'is_active': self.is_active,
        }


class Tournament(db.Model):
    __tablename__ = 'tournaments'
    id = db.Column(db.Integer, primary_key=True)
    type = db.Column(db.String(20), nullable=False)
    name = db.Column(db.String(100), nullable=False)
    status = db.Column(db.String(20), default='setup')
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    participants = db.relationship('TournamentParticipant', backref='tournament', lazy=True,
                                   order_by='TournamentParticipant.seed',
                                   cascade='all, delete-orphan')
    matches = db.relationship('Match', backref='tournament', lazy=True,
                              cascade='all, delete-orphan')
    ratings = db.relationship('ClubRating', backref='tournament', lazy=True,
                              cascade='all, delete-orphan')

    def to_dict(self):
        return {
            'id': self.id, 'type': self.type, 'name': self.name,
            'status': self.status, 'created_at': self.created_at.isoformat(),
        }


class TournamentParticipant(db.Model):
    __tablename__ = 'tournament_participants'
    id = db.Column(db.Integer, primary_key=True)
    tournament_id = db.Column(db.Integer, db.ForeignKey('tournaments.id'), nullable=False)
    club_id = db.Column(db.Integer, db.ForeignKey('clubs.id'), nullable=False)
    seed = db.Column(db.Integer)
    regional_seed = db.Column(db.Integer)
    region = db.Column(db.String(20))
    group_label = db.Column(db.String(5))
    final_rank = db.Column(db.Integer)

    club = db.relationship('Club', backref='participations')

    def to_dict(self):
        return {
            'id': self.id, 'tournament_id': self.tournament_id,
            'club_id': self.club_id, 'seed': self.seed,
            'regional_seed': self.regional_seed,
            'region': self.region, 'final_rank': self.final_rank,
            'club': self.club.to_dict() if self.club else None,
        }


class Match(db.Model):
    __tablename__ = 'matches'
    id = db.Column(db.Integer, primary_key=True)
    tournament_id = db.Column(db.Integer, db.ForeignKey('tournaments.id'), nullable=False)
    round_type = db.Column(db.String(20), nullable=False)
    round_name = db.Column(db.String(30), nullable=False)
    match_order = db.Column(db.Integer, default=0)
    team_a_id = db.Column(db.Integer, db.ForeignKey('clubs.id'))
    team_b_id = db.Column(db.Integer, db.ForeignKey('clubs.id'))
    team_a_score = db.Column(db.Integer)
    team_b_score = db.Column(db.Integer)
    winner_id = db.Column(db.Integer, db.ForeignKey('clubs.id'))
    loser_id = db.Column(db.Integer, db.ForeignKey('clubs.id'))
    status = db.Column(db.String(20), default='pending')
    is_manual = db.Column(db.Boolean, default=False)

    team_a = db.relationship('Club', foreign_keys=[team_a_id])
    team_b = db.relationship('Club', foreign_keys=[team_b_id])
    winner = db.relationship('Club', foreign_keys=[winner_id])
    loser = db.relationship('Club', foreign_keys=[loser_id])
    maps = db.relationship('MatchMap', backref='match', lazy=True,
                           order_by='MatchMap.map_number',
                           cascade='all, delete-orphan')

    def to_dict(self):
        return {
            'id': self.id, 'tournament_id': self.tournament_id,
            'round_type': self.round_type, 'round_name': self.round_name,
            'match_order': self.match_order,
            'team_a': self.team_a.to_dict() if self.team_a else None,
            'team_b': self.team_b.to_dict() if self.team_b else None,
            'team_a_score': self.team_a_score, 'team_b_score': self.team_b_score,
            'winner_id': self.winner_id,
            'status': self.status, 'is_manual': self.is_manual,
            'maps': [m.to_dict() for m in self.maps] if self.maps else [],
        }


class MatchMap(db.Model):
    __tablename__ = 'match_maps'
    id = db.Column(db.Integer, primary_key=True)
    match_id = db.Column(db.Integer, db.ForeignKey('matches.id'), nullable=False)
    map_number = db.Column(db.Integer, nullable=False)
    team_a_score = db.Column(db.Integer, nullable=False)
    team_b_score = db.Column(db.Integer, nullable=False)
    winner_id = db.Column(db.Integer, db.ForeignKey('clubs.id'))

    winner = db.relationship('Club', foreign_keys=[winner_id])

    def to_dict(self):
        return {
            'id': self.id, 'match_id': self.match_id,
            'map_number': self.map_number,
            'team_a_score': self.team_a_score, 'team_b_score': self.team_b_score,
            'winner_id': self.winner_id,
        }


class ClubRating(db.Model):
    __tablename__ = 'club_ratings'
    id = db.Column(db.Integer, primary_key=True)
    club_id = db.Column(db.Integer, db.ForeignKey('clubs.id'), nullable=False)
    tournament_id = db.Column(db.Integer, db.ForeignKey('tournaments.id'), nullable=False)
    rating_before = db.Column(db.Integer, nullable=False)
    rating_after = db.Column(db.Integer, nullable=False)

    def to_dict(self):
        return {
            'id': self.id, 'club_id': self.club_id,
            'tournament_id': self.tournament_id,
            'rating_before': self.rating_before,
            'rating_after': self.rating_after,
        }


# ─────────────────────────────────────────────────────────────────────────────
# Campaign / Story Mode (Chế độ Cốt truyện)
# ─────────────────────────────────────────────────────────────────────────────

class Campaign(db.Model):
    __tablename__ = 'campaigns'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    schema_version = db.Column(db.Integer, default=lambda: Config.CURRENT_CAMPAIGN_SCHEMA_VERSION, nullable=False)
    current_year = db.Column(db.Integer, default=2027)
    current_stage = db.Column(db.String(30), default='open_qualifier')
    status = db.Column(db.String(20), default='active')  # 'active', 'completed'
    league_ratings = db.Column(db.Text, default='{"pacific": 1500.0, "americas": 1500.0, "emea": 1500.0, "china": 1500.0}')
    season_hosts = db.Column(db.Text, default='{}')  # JSON: {"2027": {"major": {...}, "master": {...}, ...}, ...}
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc),
                           onupdate=lambda: datetime.now(timezone.utc))

    club_states = db.relationship('CampaignClubState', backref='campaign', lazy=True,
                                  cascade='all, delete-orphan')
    stages = db.relationship('CampaignStage', backref='campaign', lazy=True,
                             cascade='all, delete-orphan')
    seasons = db.relationship('CampaignSeason', backref='campaign', lazy=True,
                              cascade='all, delete-orphan')
    placements = db.relationship('CampaignStagePlacement', backref='campaign', lazy=True,
                                 cascade='all, delete-orphan')
    storylines = db.relationship('CampaignStoryline', backref='campaign', lazy=True,
                                 cascade='all, delete-orphan')
    partnership_reviews = db.relationship('CampaignPartnershipReview', backref='campaign', lazy=True,
                                          cascade='all, delete-orphan')
    players = db.relationship('CampaignPlayer', backref='campaign', lazy=True,
                              cascade='all, delete-orphan')
    match_records = db.relationship('CampaignMatchRecord', backref='campaign', lazy=True,
                                    cascade='all, delete-orphan')
    transfer_logs = db.relationship('CampaignTransferLog', backref='campaign', lazy=True,
                                    cascade='all, delete-orphan')

    @property
    def is_compatible(self) -> bool:
        return (self.schema_version or 1) >= Config.CURRENT_CAMPAIGN_SCHEMA_VERSION

    def to_dict(self):
        import json
        lr = {"pacific": 1500.0, "americas": 1500.0, "emea": 1500.0, "china": 1500.0}
        try:
            if self.league_ratings:
                lr = json.loads(self.league_ratings)
        except Exception:
            pass
        return {
            'id': self.id,
            'name': self.name,
            'schema_version': self.schema_version or 1,
            'is_compatible': self.is_compatible,
            'current_year': self.current_year,
            'current_stage': self.current_stage,
            'status': self.status,
            'league_ratings': lr,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
        }


class CampaignClubState(db.Model):
    __tablename__ = 'campaign_club_states'
    __table_args__ = (
        db.Index('ix_ccs_campaign_club', 'campaign_id', 'club_id'),
    )
    id = db.Column(db.Integer, primary_key=True)
    campaign_id = db.Column(db.Integer, db.ForeignKey('campaigns.id'), nullable=False)
    club_id = db.Column(db.Integer, db.ForeignKey('clubs.id'), nullable=False)
    story_rating = db.Column(db.Integer, default=80)
    player_bonus = db.Column(db.Integer, default=0)
    salary_cap = db.Column(db.Integer, default=1200)
    owner_tier = db.Column(db.Integer, default=2)
    owner_archetype = db.Column(db.String(100), default='Tổ chức Tầm trung')
    media_rating = db.Column(db.Integer, default=65)
    cash_reserve = db.Column(db.Integer, default=900)  # Reserve treasury in $K
    last_revenue_k = db.Column(db.Integer, default=0)
    last_expense_k = db.Column(db.Integer, default=0)
    last_net_k = db.Column(db.Integer, default=0)
    consecutive_deficit_years = db.Column(db.Integer, default=0)
    form_modifier = db.Column(db.Integer, default=0)
    championship_points = db.Column(db.Integer, default=0)
    is_partner = db.Column(db.Boolean, default=False)
    stage_ranks = db.Column(db.Text, default='{}')  # JSON: {'kickoff': 1, 'major': 2, ...}
    regular_season_wins = db.Column(db.Integer, default=0)
    map_differential = db.Column(db.Integer, default=0)
    round_differential = db.Column(db.Integer, default=0)

    # Riot Global Power Rankings (GPR x AWS) Fields
    team_elo = db.Column(db.Float, default=1500.0)
    power_score = db.Column(db.Float, default=1500.0)
    power_rating = db.Column(db.Float, default=80.0)
    previous_rank = db.Column(db.Integer, nullable=True)
    win_streak = db.Column(db.Integer, default=0)

    club = db.relationship('Club', backref='campaign_states')

    @property
    def roster_base_rating(self):
        return (self.story_rating or 80) + max(0, self.player_bonus or 0)

    @property
    def effective_rating(self):
        return self.roster_base_rating + (self.form_modifier or 0)

    def get_stage_rank(self, stage_key):
        import json
        try:
            ranks = json.loads(self.stage_ranks or '{}')
            return ranks.get(stage_key)
        except Exception:
            return None

    def set_stage_rank(self, stage_key, rank):
        import json
        try:
            ranks = json.loads(self.stage_ranks or '{}')
        except Exception:
            ranks = {}
        ranks[stage_key] = rank
        self.stage_ranks = json.dumps(ranks)

    def to_dict(self):
        import json
        from engine.global_elo import get_global_elo_tier
        from engine.power_rating import get_tier_info
        from engine.finance import classify_club_financial_health
        ranks = {}
        try:
            ranks = json.loads(self.stage_ranks or '{}')
        except Exception:
            pass
        ps = self.team_elo if self.team_elo is not None else (self.power_score if self.power_score is not None else 1500.0)
        tier_data = get_global_elo_tier(ps) if getattr(Config, 'ENABLE_GLOBAL_ELO', True) else get_tier_info(ps)
        o_tier = int(self.owner_tier or 2)
        m_rat = int(self.media_rating if self.media_rating is not None else 65)
        c_res = int(self.cash_reserve if self.cash_reserve is not None else 900)
        def_yrs = int(self.consecutive_deficit_years or 0)
        l_net = int(self.last_net_k or 0)
        fin_health = classify_club_financial_health(c_res, o_tier, m_rat, def_yrs, l_net)
        return {
            'id': self.id,
            'campaign_id': self.campaign_id,
            'club_id': self.club_id,
            'story_rating': self.story_rating,
            'player_bonus': max(0, self.player_bonus or 0),
            'salary_cap': self.salary_cap or 1200,
            'owner_tier': o_tier,
            'owner_archetype': self.owner_archetype or fin_health['owner_badge'],
            'media_rating': m_rat,
            'cash_reserve': c_res,
            'last_revenue_k': int(self.last_revenue_k or 0),
            'last_expense_k': int(self.last_expense_k or 0),
            'last_net_k': l_net,
            'consecutive_deficit_years': def_yrs,
            'loss_tolerance_k': fin_health['loss_tolerance_k'],
            'financial_health': fin_health,
            'roster_base_rating': self.roster_base_rating,
            'form_modifier': self.form_modifier,
            'effective_rating': self.effective_rating,
            'championship_points': self.championship_points,
            'is_partner': self.is_partner,
            'stage_ranks': ranks,
            'regular_season_wins': self.regular_season_wins,
            'map_differential': self.map_differential,
            'round_differential': self.round_differential,
            'global_elo': round(ps, 1),
            'team_elo': round(ps, 1),
            'power_score': round(ps, 1),
            'power_rating': round(self.power_rating if self.power_rating is not None else 72.6, 1),
            'previous_rank': self.previous_rank,
            'win_streak': self.win_streak or 0,
            'tier': tier_data,
            'club': self.club.to_dict() if self.club else None,
        }



class CampaignStage(db.Model):
    __tablename__ = 'campaign_stages'
    __table_args__ = (
        db.Index('ix_cs_campaign_year_stage', 'campaign_id', 'year', 'stage_key'),
        db.Index('ix_cs_campaign_status', 'campaign_id', 'status'),
        db.Index('ix_cs_h2h_sync', 'campaign_id', 'h2h_synced_version', 'data_version'),
    )
    id = db.Column(db.Integer, primary_key=True)
    campaign_id = db.Column(db.Integer, db.ForeignKey('campaigns.id'), nullable=False)
    year = db.Column(db.Integer, nullable=False)
    stage_key = db.Column(db.String(30), nullable=False)
    stage_name = db.Column(db.String(100), nullable=False)
    status = db.Column(db.String(20), default='pending')  # 'pending', 'in_progress', 'completed'
    stage_data = db.Column(db.Text, nullable=True)  # JSON formatted results
    data_version = db.Column(db.Integer, default=1, nullable=False)
    h2h_synced_version = db.Column(db.Integer, default=0, nullable=False)
    player_merits_applied = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    completed_at = db.Column(db.DateTime, nullable=True)

    def to_dict(self):
        return {
            'id': self.id,
            'campaign_id': self.campaign_id,
            'year': self.year,
            'stage_key': self.stage_key,
            'stage_name': self.stage_name,
            'status': self.status,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'completed_at': self.completed_at.isoformat() if self.completed_at else None,
        }


@event.listens_for(CampaignStage, 'before_update')
def _bump_campaign_stage_data_version(mapper, connection, target):
    """Automatically bump data_version whenever stage_data changes so H2H never serves stale results."""
    state = db.inspect(target)
    if state.attrs.stage_data.history.has_changes():
        target.data_version = (target.data_version or 1) + 1


class CampaignSeason(db.Model):
    __tablename__ = 'campaign_seasons'
    __table_args__ = (
        db.Index('ix_cseason_campaign_year', 'campaign_id', 'year'),
    )
    id = db.Column(db.Integer, primary_key=True)
    campaign_id = db.Column(db.Integer, db.ForeignKey('campaigns.id'), nullable=False)
    year = db.Column(db.Integer, nullable=False)
    major_winner_id = db.Column(db.Integer, db.ForeignKey('clubs.id'), nullable=True)
    master_winner_id = db.Column(db.Integer, db.ForeignKey('clubs.id'), nullable=True)
    ewc_winner_id = db.Column(db.Integer, db.ForeignKey('clubs.id'), nullable=True)
    champion_winner_id = db.Column(db.Integer, db.ForeignKey('clubs.id'), nullable=True)
    mvp_club_id = db.Column(db.Integer, db.ForeignKey('clubs.id'), nullable=True)
    recap_data = db.Column(db.Text, nullable=True)
    completed_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    major_winner = db.relationship('Club', foreign_keys=[major_winner_id])
    master_winner = db.relationship('Club', foreign_keys=[master_winner_id])
    ewc_winner = db.relationship('Club', foreign_keys=[ewc_winner_id])
    champion_winner = db.relationship('Club', foreign_keys=[champion_winner_id])
    mvp_club = db.relationship('Club', foreign_keys=[mvp_club_id])

    def to_dict(self):
        return {
            'id': self.id,
            'campaign_id': self.campaign_id,
            'year': self.year,
            'master_winner': self.major_winner.to_dict() if self.major_winner else None,
            'gauntlet_winner': self.master_winner.to_dict() if self.master_winner else None,
            'major_winner': self.major_winner.to_dict() if self.major_winner else None,
            'ewc_winner': self.ewc_winner.to_dict() if self.ewc_winner else None,
            'champion_winner': self.champion_winner.to_dict() if self.champion_winner else None,
            'mvp_club': self.mvp_club.to_dict() if self.mvp_club else None,
            'completed_at': self.completed_at.isoformat() if self.completed_at else None,
        }


class CampaignStagePlacement(db.Model):
    """Stores persistent historical final placements for each tournament/stage across all campaign years."""
    __tablename__ = 'campaign_stage_placements'
    __table_args__ = (
        db.Index('ix_csp_campaign_year_stage', 'campaign_id', 'year', 'stage_key'),
        db.Index('ix_csp_campaign_club', 'campaign_id', 'club_id'),
    )
    id = db.Column(db.Integer, primary_key=True)
    campaign_id = db.Column(db.Integer, db.ForeignKey('campaigns.id'), nullable=False)
    year = db.Column(db.Integer, nullable=False)
    stage_key = db.Column(db.String(30), nullable=False)
    tournament_name = db.Column(db.String(100), nullable=False)
    region_slug = db.Column(db.String(20), nullable=True)  # 'pacific', 'americas', 'emea', 'china', or None for intl
    club_id = db.Column(db.Integer, db.ForeignKey('clubs.id'), nullable=False)

    rank = db.Column(db.Integer, nullable=False)
    rank_display = db.Column(db.String(30), nullable=False)  # '1st (Vô địch)', '2nd (Á quân)', '3rd', 'Top 4', etc.
    elimination_stage = db.Column(db.String(50), nullable=True)
    stage_points_earned = db.Column(db.Integer, default=0)
    prize_money = db.Column(db.Integer, default=0)
    matches_won = db.Column(db.Integer, default=0)
    matches_lost = db.Column(db.Integer, default=0)

    # Snapshot Power Ratings at the moment of stage completion
    power_score_snapshot = db.Column(db.Float, default=1500.0)
    power_rating_snapshot = db.Column(db.Float, default=80.0)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    club = db.relationship('Club', backref='placements')

    def to_dict(self):
        from config import get_stage_prize_money, format_usd
        from engine.global_elo import get_global_elo_tier, get_placement_bonus
        from engine.power_rating import get_tier_info
        ps = self.power_score_snapshot if self.power_score_snapshot is not None else 1500.0
        pm = self.prize_money if (self.prize_money is not None and self.prize_money > 0) else get_stage_prize_money(self.stage_key, self.rank)
        elo_bonus = round(get_placement_bonus(self.stage_key, self.rank), 2)
        tier_data = get_global_elo_tier(ps) if getattr(Config, 'ENABLE_GLOBAL_ELO', True) else get_tier_info(ps)
        return {
            'id': self.id,
            'campaign_id': self.campaign_id,
            'year': self.year,
            'stage_key': self.stage_key,
            'tournament_name': self.tournament_name,
            'region_slug': self.region_slug,
            'club_id': self.club_id,
            'rank': self.rank,
            'rank_display': self.rank_display,
            'elimination_stage': self.elimination_stage,
            'stage_points_earned': self.stage_points_earned or 0,
            'elo_bonus': elo_bonus,
            'prize_money': pm,
            'prize_money_display': format_usd(pm),
            'matches_won': self.matches_won or 0,
            'matches_lost': self.matches_lost or 0,
            'global_elo_snapshot': round(ps, 1),
            'power_score_snapshot': round(ps, 1),
            'power_rating_snapshot': round(self.power_rating_snapshot if self.power_rating_snapshot is not None else 72.6, 1),
            'tier': tier_data,
            'club': self.club.to_dict() if self.club else None,
            'created_at': self.created_at.isoformat() if self.created_at else None,
        }


class CampaignMatchRecord(db.Model):
    """Normalized Head-to-Head index of completed campaign matches for O(log N) lookup across decades."""
    __tablename__ = 'campaign_match_records'
    __table_args__ = (
        db.Index('ix_cmr_h2h', 'campaign_id', 'pair_low_id', 'pair_high_id'),
        db.Index('ix_cmr_camp_year_stage', 'campaign_id', 'year', 'stage_key'),
        db.Index('ix_cmr_mvp_player', 'campaign_id', 'mvp_player_id'),
        db.Index('ix_cmr_svp_player', 'campaign_id', 'svp_player_id'),
        db.UniqueConstraint(
            'campaign_id', 'year', 'stage_key', 'region_slug', 'match_key',
            name='uq_cmr_campaign_match',
        ),
    )
    id = db.Column(db.Integer, primary_key=True)
    campaign_id = db.Column(db.Integer, db.ForeignKey('campaigns.id'), nullable=False)
    year = db.Column(db.Integer, nullable=False)
    stage_key = db.Column(db.String(30), nullable=False)
    stage_name = db.Column(db.String(100), nullable=False)
    region_slug = db.Column(db.String(30), default='', nullable=False)
    match_key = db.Column(db.String(80), nullable=False)
    round_name = db.Column(db.String(120), nullable=True)
    match_order = db.Column(db.Integer, default=0)

    pair_low_id = db.Column(db.Integer, nullable=False)
    pair_high_id = db.Column(db.Integer, nullable=False)
    team_a_id = db.Column(db.Integer, db.ForeignKey('clubs.id'), nullable=False)
    team_b_id = db.Column(db.Integer, db.ForeignKey('clubs.id'), nullable=False)
    score_a = db.Column(db.Integer, default=0)
    score_b = db.Column(db.Integer, default=0)
    winner_id = db.Column(db.Integer, db.ForeignKey('clubs.id'), nullable=True)
    maps_summary = db.Column(db.String(255), nullable=True)
    mvp_player_id = db.Column(db.Integer, nullable=True)
    mvp_ign = db.Column(db.String(60), nullable=True)
    svp_player_id = db.Column(db.Integer, nullable=True)
    svp_ign = db.Column(db.String(60), nullable=True)


class CampaignStoryline(db.Model):
    """Stores active and historical narrative storylines generated or committed for each campaign year."""
    __tablename__ = 'campaign_storylines'
    __table_args__ = (
        db.Index('ix_cstory_campaign_year', 'campaign_id', 'year'),
    )
    id = db.Column(db.Integer, primary_key=True)
    campaign_id = db.Column(db.Integer, db.ForeignKey('campaigns.id'), nullable=False)
    year = db.Column(db.Integer, nullable=False)
    scenario_key = db.Column(db.String(50), nullable=False)
    title = db.Column(db.String(150), nullable=False)
    headline = db.Column(db.String(255), nullable=False)
    description = db.Column(db.Text, nullable=True)
    badge = db.Column(db.String(50), nullable=True)
    badge_color = db.Column(db.String(30), default='amber')
    club_id = db.Column(db.Integer, db.ForeignKey('clubs.id'), nullable=True)
    target_type = db.Column(db.String(20), nullable=False)  # 'rating' or 'form'
    impact_value = db.Column(db.Integer, default=0)
    is_global = db.Column(db.Boolean, default=False)
    metadata_json = db.Column(db.Text, default='{}')
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    club = db.relationship('Club', backref='storylines')

    def to_dict(self):
        import json
        meta = {}
        try:
            if self.metadata_json:
                meta = json.loads(self.metadata_json)
        except Exception:
            pass
        return {
            'id': self.id,
            'campaign_id': self.campaign_id,
            'year': self.year,
            'scenario_key': self.scenario_key,
            'title': self.title,
            'headline': self.headline,
            'description': self.description,
            'badge': self.badge,
            'badge_color': self.badge_color,
            'club_id': self.club_id,
            'club': self.club.to_dict() if self.club else None,
            'target_type': self.target_type,
            'impact_value': self.impact_value,
            'is_global': self.is_global,
            'metadata': meta,
            'created_at': self.created_at.isoformat() if self.created_at else None,
        }


class CampaignPartnershipReview(db.Model):
    """Stores 24-month Partnership Evaluation cycles (every 2 years), AI recommendations, and user final decisions."""
    __tablename__ = 'campaign_partnership_reviews'
    __table_args__ = (
        db.Index('ix_cpr_campaign_year', 'campaign_id', 'year'),
    )
    id = db.Column(db.Integer, primary_key=True)
    campaign_id = db.Column(db.Integer, db.ForeignKey('campaigns.id'), nullable=False)
    year = db.Column(db.Integer, nullable=False)          # End year of the 2-year cycle (e.g., 2028 for 2027-2028)
    cycle_label = db.Column(db.String(30), nullable=False)  # e.g., "2027-2028"
    status = db.Column(db.String(20), default='pending_review')  # 'pending_review', 'committed'
    evaluation_data = db.Column(db.Text, default='{}')
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    committed_at = db.Column(db.DateTime, nullable=True)

    def to_dict(self):
        import json
        eval_dict = {}
        try:
            if self.evaluation_data:
                eval_dict = json.loads(self.evaluation_data)
        except Exception:
            pass
        return {
            'id': self.id,
            'campaign_id': self.campaign_id,
            'year': self.year,
            'cycle_label': self.cycle_label,
            'status': self.status,
            'evaluation_data': eval_dict,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'committed_at': self.committed_at.isoformat() if self.committed_at else None,
        }


class CampaignPlayer(db.Model):
    """Stores per-campaign player profiles, roles, bonus ratings (0..+5), salary, and career lifecycle."""
    __tablename__ = 'campaign_players'
    __table_args__ = (
        db.Index('ix_cplayer_campaign_club', 'campaign_id', 'club_id'),
        db.Index('ix_cplayer_campaign_status', 'campaign_id', 'status'),
    )
    id = db.Column(db.Integer, primary_key=True)
    campaign_id = db.Column(db.Integer, db.ForeignKey('campaigns.id'), nullable=False)
    club_id = db.Column(db.Integer, db.ForeignKey('clubs.id'), nullable=True)  # None if free_agent or retired

    ign = db.Column(db.String(60), nullable=False)
    real_name = db.Column(db.String(100), nullable=True)
    age = db.Column(db.Integer, default=20, nullable=False)
    nationality = db.Column(db.String(20), nullable=False)  # Country/subregion code matching SUBREGION_METADATA
    region_slug = db.Column(db.String(20), default='pacific')

    primary_role = db.Column(db.String(20), nullable=False)  # Duelist, Initiator, Controller, Sentinel, Flex
    secondary_role = db.Column(db.String(20), nullable=True)
    is_flex = db.Column(db.Boolean, default=False)
    is_igl = db.Column(db.Boolean, default=False)

    bonus_rating = db.Column(db.Integer, default=0, nullable=False)  # Strictly 0..5 (never negative)
    growth_points = db.Column(db.Integer, default=0, nullable=False) # Cumulative merit stars (Thưởng Ảo)
    warning_points = db.Column(db.Integer, default=0, nullable=False) # Cumulative slump warnings (Cảnh cáo)
    salary = db.Column(db.Integer, default=60, nullable=False)       # Contracted annual wage (AAV) in $K
    contract_years = db.Column(db.Integer, default=1, nullable=False)  # Original term: 1, 2, or 3 years (0 if FA/retired)
    contract_start_year = db.Column(db.Integer, nullable=True)         # Start season of current contract
    contract_end_year = db.Column(db.Integer, nullable=True)           # Final season covered (inclusive)
    contract_type = db.Column(db.String(30), default='standard', nullable=False)
    buyout_fee = db.Column(db.Integer, default=0, nullable=False)      # Active buyout clause in $K
    signing_bonus = db.Column(db.Integer, default=0, nullable=False)   # Upfront signing bonus in $K
    salary_factor = db.Column(db.Float, default=1.0, nullable=False)   # Individual market appeal multiplier (0.78..1.38)

    roster_slot = db.Column(db.String(20), default='starter')  # 'starter', 'bench', 'free_agent', 'retired'
    status = db.Column(db.String(20), default='active')        # 'active', 'free_agent', 'retired'

    debut_year = db.Column(db.Integer, default=2027)
    retired_year = db.Column(db.Integer, nullable=True)
    years_retired = db.Column(db.Integer, default=0)
    seasons_played = db.Column(db.Integer, default=0)
    is_custom = db.Column(db.Boolean, default=False)
    is_real_life = db.Column(db.Boolean, default=True)
    career_note = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    club = db.relationship('Club', backref='campaign_players')
    stints = db.relationship('CampaignPlayerTeamStint', backref='player', lazy=True,
                             cascade='all, delete-orphan')
    placements = db.relationship('CampaignPlayerPlacement', backref='player', lazy=True,
                                 cascade='all, delete-orphan')
    events = db.relationship('CampaignPlayerEvent', backref='player', lazy=True,
                             cascade='all, delete-orphan')

    def to_dict(self, current_year: int | None = None, accolades: dict | None = None):
        from engine.partnership import SUBREGION_METADATA
        from engine.players_data import get_real_life_accolades
        from engine.player_engine import (
            get_growth_threshold,
            get_warning_threshold,
            get_contract_type_meta,
            evaluate_contract_value,
            calculate_dynamic_contract_offer,
        )
        meta = SUBREGION_METADATA.get(self.nationality, {})
        b_val = max(0, min(5, int(self.bonus_rating or 0)))
        c_dict = None
        reg_slug = self.region_slug
        if self.club:
            reg_slug = self.club.region.slug if self.club.region else self.region_slug
            c_dict = {
                'id': self.club.id,
                'name': self.club.name,
                'short_code': self.club.short_code,
                'logo_url': self.club.logo_url,
                'region_slug': reg_slug,
            }

        sal = int(self.salary or 60)
        s_factor = float(self.salary_factor if self.salary_factor is not None else 1.0)
        c_yrs = int(self.contract_years if self.contract_years is not None else (1 if self.status == 'active' else 0))
        c_start = self.contract_start_year
        c_end = self.contract_end_year
        if self.status == 'active' and current_year is not None and c_end is not None:
            yrs_rem = max(0, int(c_end) - int(current_year) + 1)
        elif self.status == 'active' and c_start is not None and c_end is not None:
            yrs_rem = max(0, int(c_end) - int(c_start) + 1)
        elif self.status == 'active':
            yrs_rem = max(1, c_yrs)
        else:
            yrs_rem = 0
        c_type = self.contract_type or ('free_agent' if self.status == 'free_agent' else ('retired' if self.status == 'retired' else 'standard'))
        c_type_meta = get_contract_type_meta(c_type)
        buyout = int(self.buyout_fee or 0) if self.status == 'active' else 0
        sign_bonus = int(self.signing_bonus or 0)
        total_val_k = sal * max(1, c_yrs) if self.status == 'active' else 0

        # Merge real-life VCT accolades (2021-2026) with live campaign accolades (if provided)
        base_acc = get_real_life_accolades(self.ign) if self.is_real_life else get_real_life_accolades(None)
        if accolades:
            for ak in base_acc.keys():
                if accolades.get(ak) is not None:
                    base_acc[ak] = max(0, int(accolades[ak]))

        # Estimate current open-market salary for bargain/overpaid tag (including titles & MVPs!)
        est = calculate_dynamic_contract_offer(
            bonus_rating=b_val,
            age=int(self.age or 20),
            is_flex=bool(self.is_flex or self.primary_role == 'Flex'),
            is_igl=bool(self.is_igl),
            nationality=self.nationality,
            club_region_slug=reg_slug,
            club_country_code=self.nationality,
            is_partner=bool(self.club is not None),
            owner_tier=2,
            roster_slot='starter' if self.roster_slot != 'bench' else 'bench',
            contract_years=2,
            salary_factor=s_factor,
            champions_titles=base_acc['champions_titles'],
            masters_titles=base_acc['masters_titles'],
            ewc_gauntlet_titles=base_acc['ewc_gauntlet_titles'],
            intl_runners_up=base_acc['intl_runners_up'],
            regional_titles=base_acc['regional_titles'],
            tournament_mvps=base_acc['tournament_mvps'],
            mvp_count=base_acc['mvp_count'],
            svp_count=base_acc['svp_count'],
            world_poty_count=base_acc['world_poty_count'],
            world_top3_count=base_acc['world_top3_count'],
            world_top10_count=base_acc['world_top10_count'],
            regional_role_1st=base_acc['regional_role_1st'],
            regional_role_top3=base_acc['regional_role_top3'],
            deterministic=True,
        )
        market_sal = int(est['salary'])
        val_info = evaluate_contract_value(sal, market_sal, status=self.status, years_remaining=yrs_rem)
        is_expiring = (self.status == 'active' and yrs_rem <= 1)

        return {
            'id': self.id,
            'campaign_id': self.campaign_id,
            'club_id': self.club_id,
            'club': c_dict,
            'ign': self.ign,
            'real_name': self.real_name or self.ign,
            'age': self.age,
            'nationality': self.nationality,
            'nationality_name': meta.get('short_name', meta.get('name', self.nationality)),
            'nationality_flag': meta.get('flag', '🏳️'),
            'region_slug': self.region_slug,
            'primary_role': self.primary_role,
            'secondary_role': self.secondary_role,
            'is_flex': bool(self.is_flex or self.primary_role == 'Flex'),
            'is_igl': bool(self.is_igl),
            'bonus_rating': b_val,
            'growth_points': max(0, int(self.growth_points or 0)),
            'growth_threshold': get_growth_threshold(b_val),
            'warning_points': max(0, int(self.warning_points or 0)),
            'warning_threshold': get_warning_threshold(b_val),
            'salary': sal,
            'salary_factor': round(s_factor, 3),
            'market_salary': market_sal,
            'contract_years': c_yrs,
            'contract_start_year': c_start,
            'contract_end_year': c_end,
            'years_remaining': yrs_rem,
            'is_expiring': is_expiring,
            'contract_type': c_type,
            'contract_type_label': c_type_meta['label'],
            'contract_type_color': c_type_meta['color'],
            'contract_total_value_k': total_val_k,
            'buyout_fee': buyout,
            'signing_bonus': sign_bonus,
            'contract_value_tag': val_info['tag'],
            'contract_value_label': val_info['label'],
            'contract_value_color': val_info['color'],
            'contract_value_ratio': val_info['ratio'],
            'accolades_summary': base_acc,
            'accolade_bonus_pct': int(est.get('accolade_bonus_pct') or 0),
            'accolade_reasons': list(est.get('accolade_reasons') or []),
            'accolade_tier_label': est.get('accolade_tier_label') or '',
            'roster_slot': self.roster_slot,
            'status': self.status,
            'debut_year': self.debut_year,
            'retired_year': self.retired_year,
            'years_retired': self.years_retired or 0,
            'seasons_played': self.seasons_played or 0,
            'is_custom': bool(self.is_custom),
            'is_real_life': bool(self.is_real_life),
            'career_note': self.career_note or '',
        }


class CampaignPlayerTeamStint(db.Model):
    """Records each club stint (team, starter/bench role, years, exit reason) of a player."""
    __tablename__ = 'campaign_player_stints'
    __table_args__ = (
        db.Index('ix_cps_campaign_player', 'campaign_id', 'player_id'),
        db.Index('ix_cps_player_current', 'player_id', 'is_current'),
    )
    id = db.Column(db.Integer, primary_key=True)
    campaign_id = db.Column(db.Integer, db.ForeignKey('campaigns.id'), nullable=False)
    player_id = db.Column(db.Integer, db.ForeignKey('campaign_players.id'), nullable=False)
    club_id = db.Column(db.Integer, db.ForeignKey('clubs.id'), nullable=True)
    club_code_snapshot = db.Column(db.String(20), nullable=False)
    club_name_snapshot = db.Column(db.String(100), nullable=False)
    roster_slot = db.Column(db.String(20), default='starter', nullable=False)
    salary_at_signing = db.Column(db.Integer, default=60, nullable=False)
    contract_years = db.Column(db.Integer, default=1, nullable=False)
    contract_end_year = db.Column(db.Integer, nullable=True)
    contract_type = db.Column(db.String(30), default='standard', nullable=False)
    buyout_fee = db.Column(db.Integer, default=0, nullable=False)
    joined_year = db.Column(db.Integer, nullable=False)
    joined_stage = db.Column(db.String(30), nullable=True)
    left_year = db.Column(db.Integer, nullable=True)
    left_stage = db.Column(db.String(30), nullable=True)
    leave_reason = db.Column(db.String(120), nullable=True)
    is_current = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    club = db.relationship('Club')


class CampaignPlayerPlacement(db.Model):
    """Snapshot of a player's tournament placement anchored to the exact club they represented."""
    __tablename__ = 'campaign_player_placements'
    __table_args__ = (
        db.Index('ix_cpp_campaign_player', 'campaign_id', 'player_id'),
        db.Index('ix_cpp_camp_year_stage', 'campaign_id', 'year', 'stage_key'),
        db.UniqueConstraint(
            'campaign_id', 'player_id', 'year', 'stage_key',
            name='uq_cpp_player_stage',
        ),
    )
    id = db.Column(db.Integer, primary_key=True)
    campaign_id = db.Column(db.Integer, db.ForeignKey('campaigns.id'), nullable=False)
    player_id = db.Column(db.Integer, db.ForeignKey('campaign_players.id'), nullable=False)
    club_id = db.Column(db.Integer, db.ForeignKey('clubs.id'), nullable=True)
    club_code_snapshot = db.Column(db.String(20), nullable=False)
    club_name_snapshot = db.Column(db.String(100), nullable=False)
    year = db.Column(db.Integer, nullable=False)
    stage_key = db.Column(db.String(30), nullable=False)
    tournament_name = db.Column(db.String(120), nullable=False)
    region_slug = db.Column(db.String(20), nullable=True)
    roster_slot = db.Column(db.String(20), default='starter', nullable=False)
    rank = db.Column(db.Integer, nullable=False)
    rank_display = db.Column(db.String(50), nullable=False)
    matches_won = db.Column(db.Integer, default=0)
    matches_lost = db.Column(db.Integer, default=0)
    team_prize_money = db.Column(db.Integer, default=0)
    player_prize_share = db.Column(db.Integer, default=0)
    bonus_snapshot = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    club = db.relationship('Club')


class CampaignPlayerEvent(db.Model):
    """Chronological career milestone timeline (debut, transfers, evolutions, retirements, comebacks)."""
    __tablename__ = 'campaign_player_events'
    __table_args__ = (
        db.Index('ix_cpe_campaign_player', 'campaign_id', 'player_id'),
    )
    id = db.Column(db.Integer, primary_key=True)
    campaign_id = db.Column(db.Integer, db.ForeignKey('campaigns.id'), nullable=False)
    player_id = db.Column(db.Integer, db.ForeignKey('campaign_players.id'), nullable=False)
    year = db.Column(db.Integer, nullable=False)
    stage_key = db.Column(db.String(30), nullable=True)
    event_type = db.Column(db.String(30), nullable=False)
    club_id = db.Column(db.Integer, db.ForeignKey('clubs.id'), nullable=True)
    club_code_snapshot = db.Column(db.String(20), nullable=True)
    title = db.Column(db.String(150), nullable=False)
    description = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    club = db.relationship('Club')


class CampaignTransferLog(db.Model):
    """Records Rostermania transfer moves, benchings, poaches, and brotherhood/superteam retentions."""
    __tablename__ = 'campaign_transfer_logs'
    __table_args__ = (
        db.Index('ix_ctl_campaign_year', 'campaign_id', 'year'),
        db.Index('ix_ctl_camp_club', 'campaign_id', 'club_id'),
    )
    id = db.Column(db.Integer, primary_key=True)
    campaign_id = db.Column(db.Integer, db.ForeignKey('campaigns.id'), nullable=False)
    year = db.Column(db.Integer, nullable=False)
    window = db.Column(db.String(20), default='preseason', nullable=False)
    club_id = db.Column(db.Integer, db.ForeignKey('clubs.id'), nullable=False)
    club_code = db.Column(db.String(20), nullable=False)
    club_name = db.Column(db.String(100), nullable=False)
    region_slug = db.Column(db.String(20), default='pacific')
    posture = db.Column(db.String(30), nullable=False)
    action_type = db.Column(db.String(30), nullable=False)
    player_id = db.Column(db.Integer, db.ForeignKey('campaign_players.id'), nullable=True)
    player_ign = db.Column(db.String(60), nullable=True)
    player_bonus = db.Column(db.Integer, default=0)
    from_club_id = db.Column(db.Integer, db.ForeignKey('clubs.id'), nullable=True)
    from_club_code = db.Column(db.String(20), nullable=True)
    to_club_id = db.Column(db.Integer, db.ForeignKey('clubs.id'), nullable=True)
    to_club_code = db.Column(db.String(20), nullable=True)
    headline = db.Column(db.String(180), nullable=False)
    reason = db.Column(db.String(255), nullable=True)
    salary_k = db.Column(db.Integer, default=0, nullable=False)
    contract_years = db.Column(db.Integer, default=0, nullable=False)
    buyout_fee_k = db.Column(db.Integer, default=0, nullable=False)
    is_featured = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    club = db.relationship('Club', foreign_keys=[club_id])





