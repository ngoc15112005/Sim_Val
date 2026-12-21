import os
from flask import Flask
from config import Config
from models import db


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)

    # Ensure SQLite directory exists
    db_uri = app.config.get('SQLALCHEMY_DATABASE_URI', '')
    if db_uri.startswith('sqlite:///'):
        db_path = db_uri[len('sqlite:///'):]
        db_dir = os.path.dirname(os.path.abspath(db_path))
        if db_dir:
            os.makedirs(db_dir, exist_ok=True)
    os.makedirs(app.instance_path, exist_ok=True)

    db.init_app(app)

    db_uri = app.config.get('SQLALCHEMY_DATABASE_URI', '')
    is_remote = 'libsql' in db_uri or 'postgres' in db_uri

    # Only run heavy DDL checks and migrations synchronously on local SQLite.
    # On remote DB (Turso/Postgres), schema & data are already imported,
    # and blocking startup with 100+ synchronous queries causes Render port-binding timeouts (502).
    if not is_remote:
        with app.app_context():
            try:
                if db.engine.dialect.name == 'sqlite':
                    from sqlalchemy import event

                    @event.listens_for(db.engine, "connect")
                    def _set_sqlite_pragma(dbapi_connection, _connection_record):
                        cur = dbapi_connection.cursor()
                        cur.execute("PRAGMA journal_mode=WAL")
                        cur.execute("PRAGMA synchronous=NORMAL")
                        cur.execute("PRAGMA temp_store=MEMORY")
                        cur.execute("PRAGMA cache_size=-32000")
                        cur.close()

                from models import Region, Club, Role, Player, Tournament
                from models import TournamentParticipant, Match, MatchMap, ClubRating
                from models import (
                    Campaign, CampaignClubState, CampaignStage, CampaignSeason,
                    CampaignStagePlacement, CampaignStoryline, CampaignPartnershipReview,
                    CampaignPlayer, CampaignMatchRecord,
                    CampaignPlayerTeamStint, CampaignPlayerPlacement, CampaignPlayerEvent,
                    CampaignTransferLog,
                )
                db.create_all()

                # Graceful SQLite Schema Migration for GPR, History & Player System v2.0 columns
                if db.engine.dialect.name == 'sqlite':
                    try:
                        with db.engine.connect() as conn:
                            cursor = conn.connection.cursor()
                            cursor.execute("PRAGMA table_info(campaigns)")
                            cols = [row[1] for row in cursor.fetchall()]
                            if cols and 'league_ratings' not in cols:
                                cursor.execute("ALTER TABLE campaigns ADD COLUMN league_ratings TEXT DEFAULT '{\"pacific\": 1500.0, \"americas\": 1500.0, \"emea\": 1500.0, \"china\": 1500.0}'")
                            if cols and 'season_hosts' not in cols:
                                cursor.execute("ALTER TABLE campaigns ADD COLUMN season_hosts TEXT DEFAULT '{}'")
                            if cols and 'schema_version' not in cols:
                                # Mark pre-existing v1 saves as schema_version=1 so incompatible saves are safely locked
                                cursor.execute("ALTER TABLE campaigns ADD COLUMN schema_version INTEGER DEFAULT 1")

                            cursor.execute("PRAGMA table_info(campaign_club_states)")
                            state_cols = [row[1] for row in cursor.fetchall()]
                            if state_cols:
                                if 'team_elo' not in state_cols:
                                    cursor.execute("ALTER TABLE campaign_club_states ADD COLUMN team_elo REAL DEFAULT 1500.0")
                                if 'power_score' not in state_cols:
                                    cursor.execute("ALTER TABLE campaign_club_states ADD COLUMN power_score REAL DEFAULT 1500.0")
                                if 'power_rating' not in state_cols:
                                    cursor.execute("ALTER TABLE campaign_club_states ADD COLUMN power_rating REAL DEFAULT 80.0")
                                if 'previous_rank' not in state_cols:
                                    cursor.execute("ALTER TABLE campaign_club_states ADD COLUMN previous_rank INTEGER")
                                if 'win_streak' not in state_cols:
                                    cursor.execute("ALTER TABLE campaign_club_states ADD COLUMN win_streak INTEGER DEFAULT 0")
                                if 'player_bonus' not in state_cols:
                                    cursor.execute("ALTER TABLE campaign_club_states ADD COLUMN player_bonus INTEGER DEFAULT 0")
                                if 'salary_cap' not in state_cols:
                                    cursor.execute("ALTER TABLE campaign_club_states ADD COLUMN salary_cap INTEGER DEFAULT 1200")
                                finance_backfill_needed = False
                                for fcol, fddl in (
                                    ('owner_tier', 'INTEGER DEFAULT 2'),
                                    ('owner_archetype', "VARCHAR(100) DEFAULT ''"),
                                    ('media_rating', 'INTEGER DEFAULT 65'),
                                    ('cash_reserve', 'INTEGER DEFAULT 900'),
                                    ('last_revenue_k', 'INTEGER DEFAULT 0'),
                                    ('last_expense_k', 'INTEGER DEFAULT 0'),
                                    ('last_net_k', 'INTEGER DEFAULT 0'),
                                    ('consecutive_deficit_years', 'INTEGER DEFAULT 0'),
                                ):
                                    if fcol not in state_cols:
                                        cursor.execute(f"ALTER TABLE campaign_club_states ADD COLUMN {fcol} {fddl}")
                                        finance_backfill_needed = True
                                if finance_backfill_needed:
                                    from engine.finance import get_club_financial_profile
                                    cursor.execute("""
                                        SELECT ccs.id, c.short_code, COALESCE(r.slug, 'pacific'), ccs.is_partner
                                        FROM campaign_club_states ccs
                                        JOIN clubs c ON c.id = ccs.club_id
                                        LEFT JOIN regions r ON r.id = c.region_id
                                    """)
                                    for ccs_id, scode, rslug, is_part in cursor.fetchall():
                                        fp = get_club_financial_profile(scode, rslug, bool(is_part))
                                        cursor.execute(
                                            """
                                            UPDATE campaign_club_states
                                            SET owner_tier = ?, owner_archetype = ?, media_rating = ?,
                                                cash_reserve = ?, salary_cap = MAX(COALESCE(salary_cap, 650), ?)
                                            WHERE id = ?
                                            """,
                                            (fp['owner_tier'], fp['owner_archetype'], fp['media_rating'],
                                             fp['cash_reserve'], fp['initial_salary_cap'], ccs_id),
                                        )

                            cursor.execute("PRAGMA table_info(campaign_stage_placements)")
                            pl_cols = [row[1] for row in cursor.fetchall()]
                            if pl_cols and 'prize_money' not in pl_cols:
                                cursor.execute("ALTER TABLE campaign_stage_placements ADD COLUMN prize_money INTEGER DEFAULT 0")

                            cursor.execute("PRAGMA table_info(campaign_stages)")
                            cs_cols = [row[1] for row in cursor.fetchall()]
                            if cs_cols:
                                if 'data_version' not in cs_cols:
                                    cursor.execute("ALTER TABLE campaign_stages ADD COLUMN data_version INTEGER NOT NULL DEFAULT 1")
                                if 'h2h_synced_version' not in cs_cols:
                                    cursor.execute("ALTER TABLE campaign_stages ADD COLUMN h2h_synced_version INTEGER NOT NULL DEFAULT 0")
                                if 'player_merits_applied' not in cs_cols:
                                    cursor.execute("ALTER TABLE campaign_stages ADD COLUMN player_merits_applied BOOLEAN NOT NULL DEFAULT 0")

                            cursor.execute("PRAGMA table_info(campaign_players)")
                            cplayer_cols = [row[1] for row in cursor.fetchall()]
                            if cplayer_cols:
                                if 'growth_points' not in cplayer_cols:
                                    cursor.execute("ALTER TABLE campaign_players ADD COLUMN growth_points INTEGER NOT NULL DEFAULT 0")
                                if 'warning_points' not in cplayer_cols:
                                    cursor.execute("ALTER TABLE campaign_players ADD COLUMN warning_points INTEGER NOT NULL DEFAULT 0")
                                if 'is_igl' not in cplayer_cols:
                                    cursor.execute("ALTER TABLE campaign_players ADD COLUMN is_igl BOOLEAN NOT NULL DEFAULT 0")
                                    from engine.players_data import REAL_LIFE_IGL_LOWER
                                    if REAL_LIFE_IGL_LOWER:
                                        placeholders = ",".join("?" for _ in REAL_LIFE_IGL_LOWER)
                                        cursor.execute(
                                            f"UPDATE campaign_players SET is_igl = 1 WHERE is_real_life = 1 AND LOWER(ign) IN ({placeholders})",
                                            tuple(REAL_LIFE_IGL_LOWER),
                                        )
                                if 'contract_years' not in cplayer_cols:
                                    cursor.execute("ALTER TABLE campaign_players ADD COLUMN contract_years INTEGER NOT NULL DEFAULT 1")
                                if 'contract_start_year' not in cplayer_cols:
                                    cursor.execute("ALTER TABLE campaign_players ADD COLUMN contract_start_year INTEGER")
                                if 'contract_end_year' not in cplayer_cols:
                                    cursor.execute("ALTER TABLE campaign_players ADD COLUMN contract_end_year INTEGER")
                                if 'contract_type' not in cplayer_cols:
                                    cursor.execute("ALTER TABLE campaign_players ADD COLUMN contract_type VARCHAR(30) NOT NULL DEFAULT 'standard'")
                                if 'buyout_fee' not in cplayer_cols:
                                    cursor.execute("ALTER TABLE campaign_players ADD COLUMN buyout_fee INTEGER NOT NULL DEFAULT 0")
                                if 'signing_bonus' not in cplayer_cols:
                                    cursor.execute("ALTER TABLE campaign_players ADD COLUMN signing_bonus INTEGER NOT NULL DEFAULT 0")
                                if 'salary_factor' not in cplayer_cols:
                                    cursor.execute("ALTER TABLE campaign_players ADD COLUMN salary_factor FLOAT NOT NULL DEFAULT 1.0")
                                # Backfill legacy players lacking contract_end_year based on campaign current_year
                                cursor.execute("""
                                    UPDATE campaign_players
                                    SET contract_years = CASE
                                            WHEN status != 'active' THEN 0
                                            WHEN (id % 5) = 0 THEN 3
                                            WHEN (id % 3) = 0 THEN 1
                                            ELSE 2
                                        END,
                                        contract_start_year = (SELECT current_year FROM campaigns WHERE campaigns.id = campaign_players.campaign_id),
                                        contract_end_year = CASE
                                            WHEN status != 'active' THEN NULL
                                            ELSE (SELECT current_year FROM campaigns WHERE campaigns.id = campaign_players.campaign_id)
                                                + CASE WHEN (id % 5) = 0 THEN 2 WHEN (id % 3) = 0 THEN 0 ELSE 1 END
                                        END,
                                        contract_type = CASE
                                            WHEN status = 'free_agent' THEN 'free_agent'
                                            WHEN status = 'retired' THEN 'retired'
                                            WHEN bonus_rating >= 4 THEN 'franchise'
                                            WHEN (id % 3) = 0 THEN 'bridge'
                                            ELSE 'standard'
                                        END,
                                        salary_factor = ROUND(0.88 + ((id * 37) % 35) / 100.0, 3),
                                        buyout_fee = CASE
                                            WHEN status != 'active' THEN 0
                                            ELSE CAST(ROUND(salary * (CASE WHEN (id % 5) = 0 THEN 3 WHEN (id % 3) = 0 THEN 1 ELSE 2 END) * (CASE WHEN bonus_rating >= 3 THEN 0.95 ELSE 0.6 END) / 5.0) * 5 AS INTEGER)
                                        END
                                    WHERE contract_end_year IS NULL AND status = 'active'
                                """)
                                cursor.execute("""
                                    UPDATE campaign_players
                                    SET contract_years = 0,
                                        contract_type = CASE WHEN status = 'retired' THEN 'retired' ELSE 'free_agent' END,
                                        buyout_fee = 0
                                    WHERE status != 'active' AND (contract_type = 'standard' OR buyout_fee != 0)
                                """)

                            cursor.execute("PRAGMA table_info(campaign_player_stints)")
                            cps_cols = [row[1] for row in cursor.fetchall()]
                            if cps_cols:
                                if 'contract_years' not in cps_cols:
                                    cursor.execute("ALTER TABLE campaign_player_stints ADD COLUMN contract_years INTEGER NOT NULL DEFAULT 1")
                                if 'contract_end_year' not in cps_cols:
                                    cursor.execute("ALTER TABLE campaign_player_stints ADD COLUMN contract_end_year INTEGER")
                                if 'contract_type' not in cps_cols:
                                    cursor.execute("ALTER TABLE campaign_player_stints ADD COLUMN contract_type VARCHAR(30) NOT NULL DEFAULT 'standard'")
                                if 'buyout_fee' not in cps_cols:
                                    cursor.execute("ALTER TABLE campaign_player_stints ADD COLUMN buyout_fee INTEGER NOT NULL DEFAULT 0")

                            cursor.execute("PRAGMA table_info(campaign_transfer_logs)")
                            ctl_cols = [row[1] for row in cursor.fetchall()]
                            if ctl_cols:
                                if 'salary_k' not in ctl_cols:
                                    cursor.execute("ALTER TABLE campaign_transfer_logs ADD COLUMN salary_k INTEGER NOT NULL DEFAULT 0")
                                if 'contract_years' not in ctl_cols:
                                    cursor.execute("ALTER TABLE campaign_transfer_logs ADD COLUMN contract_years INTEGER NOT NULL DEFAULT 0")
                                if 'buyout_fee_k' not in ctl_cols:
                                    cursor.execute("ALTER TABLE campaign_transfer_logs ADD COLUMN buyout_fee_k INTEGER NOT NULL DEFAULT 0")

                            cursor.execute("PRAGMA table_info(campaign_match_records)")
                            cmr_cols = [row[1] for row in cursor.fetchall()]
                            if cmr_cols:
                                if 'mvp_player_id' not in cmr_cols:
                                    cursor.execute("ALTER TABLE campaign_match_records ADD COLUMN mvp_player_id INTEGER")
                                if 'mvp_ign' not in cmr_cols:
                                    cursor.execute("ALTER TABLE campaign_match_records ADD COLUMN mvp_ign VARCHAR(60)")
                                if 'svp_player_id' not in cmr_cols:
                                    cursor.execute("ALTER TABLE campaign_match_records ADD COLUMN svp_player_id INTEGER")
                                if 'svp_ign' not in cmr_cols:
                                    cursor.execute("ALTER TABLE campaign_match_records ADD COLUMN svp_ign VARCHAR(60)")

                            # Ensure composite indexes exist on legacy SQLite databases
                            for idx_sql in (
                                "CREATE INDEX IF NOT EXISTS ix_ccs_campaign_club ON campaign_club_states (campaign_id, club_id)",
                                "CREATE INDEX IF NOT EXISTS ix_cs_campaign_year_stage ON campaign_stages (campaign_id, year, stage_key)",
                                "CREATE INDEX IF NOT EXISTS ix_cs_campaign_status ON campaign_stages (campaign_id, status)",
                                "CREATE INDEX IF NOT EXISTS ix_cs_h2h_sync ON campaign_stages (campaign_id, h2h_synced_version, data_version)",
                                "CREATE INDEX IF NOT EXISTS ix_cseason_campaign_year ON campaign_seasons (campaign_id, year)",
                                "CREATE INDEX IF NOT EXISTS ix_csp_campaign_year_stage ON campaign_stage_placements (campaign_id, year, stage_key)",
                                "CREATE INDEX IF NOT EXISTS ix_csp_campaign_club ON campaign_stage_placements (campaign_id, club_id)",
                                "CREATE INDEX IF NOT EXISTS ix_cstory_campaign_year ON campaign_storylines (campaign_id, year)",
                                "CREATE INDEX IF NOT EXISTS ix_cpr_campaign_year ON campaign_partnership_reviews (campaign_id, year)",
                                "CREATE INDEX IF NOT EXISTS ix_cplayer_campaign_club ON campaign_players (campaign_id, club_id)",
                                "CREATE INDEX IF NOT EXISTS ix_cplayer_campaign_status ON campaign_players (campaign_id, status)",
                                "CREATE INDEX IF NOT EXISTS ix_cmr_h2h ON campaign_match_records (campaign_id, pair_low_id, pair_high_id)",
                                "CREATE INDEX IF NOT EXISTS ix_cmr_camp_year_stage ON campaign_match_records (campaign_id, year, stage_key)",
                                "CREATE INDEX IF NOT EXISTS ix_cmr_mvp_player ON campaign_match_records (campaign_id, mvp_player_id)",
                                "CREATE INDEX IF NOT EXISTS ix_cmr_svp_player ON campaign_match_records (campaign_id, svp_player_id)",
                                "CREATE INDEX IF NOT EXISTS ix_cps_campaign_player ON campaign_player_stints (campaign_id, player_id)",
                                "CREATE INDEX IF NOT EXISTS ix_cps_player_current ON campaign_player_stints (player_id, is_current)",
                                "CREATE INDEX IF NOT EXISTS ix_cpp_campaign_player ON campaign_player_placements (campaign_id, player_id)",
                                "CREATE INDEX IF NOT EXISTS ix_cpp_camp_year_stage ON campaign_player_placements (campaign_id, year, stage_key)",
                                "CREATE INDEX IF NOT EXISTS ix_cpe_campaign_player ON campaign_player_events (campaign_id, player_id)",
                                "CREATE INDEX IF NOT EXISTS ix_ctl_campaign_year ON campaign_transfer_logs (campaign_id, year)",
                                "CREATE INDEX IF NOT EXISTS ix_ctl_camp_club ON campaign_transfer_logs (campaign_id, club_id)",
                            ):
                                cursor.execute(idx_sql)

                            conn.connection.commit()
                    except Exception as _e:
                        pass

                if Region.query.count() == 0 or Club.query.count() == 0:
                    from seed import seed_initial_data
                    seed_initial_data()
                else:
                    from seed import sync_active_clubs_internal, sync_club_logos_internal
                    sync_active_clubs_internal()
                    sync_club_logos_internal()
            except Exception as e:
                app.logger.warning(f"Database initialization deferred or failed: {e}")

    from routes import register_routes
    register_routes(app)

    # Register Jinja2 globals (pure helper functions callable from templates)
    from config import get_stage_prize_money, get_stage_total_prize_pool, format_usd
    from services.bracket_service import _match_label, _match_short_label
    app.jinja_env.globals['_match_label'] = _match_label
    app.jinja_env.globals['_match_short_label'] = _match_short_label
    app.jinja_env.globals['get_stage_prize_money'] = get_stage_prize_money
    app.jinja_env.globals['get_stage_total_prize_pool'] = get_stage_total_prize_pool
    app.jinja_env.globals['format_usd'] = format_usd

    return app


if __name__ == '__main__':
    app = create_app()
    app.run(debug=True, port=5000)
