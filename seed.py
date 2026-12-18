"""Seed database with regions, clubs, and roles."""
import os
import sys
from app import create_app
from models import db, Region, Club, Role

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
STATIC_LOGOS_DIR = os.path.join(BASE_DIR, 'static', 'logos')

REGIONS = [
    {'name': 'Pacific', 'slug': 'pacific'},
    {'name': 'Americas', 'slug': 'americas'},
    {'name': 'EMEA', 'slug': 'emea'},
    {'name': 'China', 'slug': 'china'},
]

DEFUNCT_CLUB_CODES = {
    # Pacific disbanded / terminated / acquired into existing orgs
    'GE', 'TLN', 'SPG', 'SLT', 'BLD', 'DSG', 'MITH',
    # Americas disbanded / exited / merged into existing orgs
    'EG', 'FUR', 'OXG', 'MxS', 'TSM', 'TT', 'DZ', 'AK',
    # EMEA disbanded / terminated / exited
    'APK', 'MOUZ', 'ACE', 'DSY', 'CASE', 'KOI', 'FLC',
    # China disbanded / exited
    'WOL', 'TES', 'RNG', '4AM', 'ASE', 'NIP',
}

CLUBS = {
    'pacific': [
        ('Paper Rex', 'PRX', 95, '1630018120582_paper-rex-2021.png'),
        ('Gen.G', 'GEN', 93, '1775114509356_GENGLOGO_GOLD.png'),
        ('T1', 'T1', 92, '1677137430839_T1_infoboximage1.png'),
        ('Crazy Raccoon', 'CR', 86, 'https://liquipedia.net/commons/images/6/64/Crazy_Raccoon_2020_allmode.png'),
        ('Rex Regum Qeon', 'RRQ', 85, '1707306458590_LOGO_RRQ_orange.png'),
        ('FULL SENSE', 'FS', 84, '1705915075330_FULLSENSE.png'),
        ('Nongshim RedForce', 'NS', 83, '1674219422693_NS_.png'),
        ('GAM Esports', 'GAM', 82, 'https://liquipedia.net/commons/images/b/ba/GAM_Esports_2021_allmode.png'),
        ('DRX', 'DRX', 81, '1651626649157_download1.png'),
        ('ZETA DIVISION', 'ZETA', 80, '1630017899610_zeta.png'),
        ('DetonatioN FocusMe', 'DFM', 80, '1675669923678_190px-DetonatioN_FocusMe_2022_darkmode1.png'),
        ('Dplus KIA', 'DK', 78, ''),
        ('BOOM Esports', 'BOOM', 78, '1325_BOOM_logo.png'),
        ('VARREL', 'VRL', 77, ''),
        ('Fancy United Esports', 'FC', 75, ''),
        ('Team Secret', 'TS', 74, '1636575342048_team-secret-on-dark.png'),
        ('Revenant XSpark', 'RVNT', 74, ''),
        ('Motiv Esports', 'MOTV', 74, ''),
        ('FENNEL', 'FL', 73, ''),
        ('Sharper Esports', 'SHP', 73, ''),
        ('SCARZ', 'SCZ', 73, ''),
        ('ONSIDE GAMING', 'ONS', 72, ''),
        ('NAOS Esports', 'NAOS', 72, ''),
        ('Riddle Order', 'RID', 71, ''),
    ],
    'americas': [
        ('G2 Esports', 'G2', 95, '1675329807714_G2-Esports-Logo1.png'),
        ('NRG Esports', 'NRG', 93, '1731490666442_NRGWHT.png'),
        ('Sentinels', 'SEN', 92, '1739254422982_sent.png'),
        ('100 Thieves', '100T', 91, '1644966311613_100TVAL.png'),
        ('Leviatan', 'LEV', 90, '1644148043034_Leviatncolor.png'),
        ('LOUD', 'LOUD', 84, '1644060140569_LOUDGreen.png'),
        ('MIBR', 'MIBR', 83, '1648844013086_mibr_white-logo.png'),
        ('KRU Esports', 'KRU', 83, '1630017626481_kru.png'),
        ('Cloud9', 'C9', 80, '1725635348011_C9-Logo.png'),
        ('2GAME Esports', '2G', 78, '4542485597_download38.png'),
        ('Shopify Rebellion', 'SR', 74, ''),
        ('FlyQuest', 'FLY', 74, ''),
        ('Winthrop University', 'WU', 74, ''),
        ('Team Solid', 'SLD', 74, ''),
        ('Team Envy', 'NV', 73, '1764151573361_ENVY_Standard_Light.png'),
        ('Wildcard', 'WC', 73, ''),
        ('Fluxo W7M', 'FX', 73, ''),
        ('YFP Gaming', 'YFP', 72, ''),
        ('9z Team', '9z', 72, ''),
        ('QoR', 'QOR', 72, ''),
        ('FUSION', 'FSN', 72, ''),
        ('ShindeN', 'SHN', 72, ''),
        ('Galorys', 'GLR', 71, ''),
        ('RED Canids', 'RED', 71, ''),
    ],
    'emea': [
        ('FNATIC', 'FNC', 94, '1644542427486_download37.png'),
        ('Team Vitality', 'VIT', 92, '1722030793680_VITALITY_YELLOW.png'),
        ('FUT Esports', 'FUT', 91, '1644342678681_FUT_VRL_DARK.png'),
        ('Gentle Mates', 'M8', 91, '1772419824776_M8-Logo.png'),
        ('Karmine Corp', 'KC', 87, '1766141700090_ULFLOGO.png'),
        ('Team Heretics', 'TH', 86, '1674060672534_600px-Team_Heretics_2022_allmode1.png'),
        ('Team Liquid', 'TL', 85, '1637252586938_teamliquid.png'),
        ('BBL Esports', 'BBL', 84, '1674060310685_BBL-GOLD-EMBLEM1.png'),
        ('Natus Vincere', 'NAVI', 76, '1627386036528_Natus_Vincere_2021_lightmode.png'),
        ('Eternal Fire', 'EF', 75, '1774348464161_EternalFireLogo.png'),
        ('Enterprise Esports', 'ENT', 75, ''),
        ('GIANTX', 'GX', 74, '1706547566185_GX.png'),
        ('Eintracht Frankfurt', 'SGE', 74, ''),
        ('Aurora Gaming', 'AUR', 73, ''),
        ('UCAM Esports', 'UCAM', 73, ''),
        ('Fire Flux Esports', 'FF', 73, ''),
        ('FOKUS', 'FKS', 72, ''),
        ('Barça eSports', 'BAR', 72, ''),
        ('Beşiktaş Esports', 'BJK', 72, ''),
        ('KPI Gaming', 'KPI', 72, ''),
        ('PCIFIC Esports', 'PCF', 71, ''),
        ('Joblife', 'JL', 71, ''),
        ('Mandatory', 'MDR', 70, ''),
        ('CGN Esports', 'CGN', 70, ''),
    ],
    'china': [
        ('Xi Lai Gaming', 'XLG', 91, '1735920774181_XLGA.PNG'),
        ('Bilibili Gaming', 'BLG', 89, '1707126028220_BLG.png'),
        ('Trace Esports', 'TE', 88, '1736345448590_TE.png'),
        ('All Gamers', 'AG', 87, '1707126806655_AG.png'),
        ('Weibo Gaming', 'WBG', 86, 'https://liquipedia.net/commons/images/8/86/Weibo_Gaming_HoK_allmode.png'),
        ('TYLOO', 'TYL', 86, '1776403069581_TYLLOGO.png'),
        ('EDward Gaming', 'EDG', 84, '1735920597800_edg1.png'),
        ('JDG Esports', 'JDG', 83, '1707126862498_JDG.png'),
        ('Dragon Ranger Gaming', 'DRG', 82, '1707126143797_DRG.png'),
        ('Nova Esports', 'NOVA', 76, '1741178535000_NOVA.png'),
        ('FunPlus Phoenix', 'FPX', 74, ''),
        ('Titan Esports Club', 'TEC', 74, '1776403053335_TEC.png'),
        ('Any Questions', 'AQ', 74, ''),
        ('Unsettled Resentment', 'UR', 73, ''),
        ('KeepBest Gaming', 'KBG', 72, ''),
        ('Qing Jiu Club', 'Q9', 72, ''),
        ('Ambitious Legend Gaming', 'ALG', 72, ''),
        ('LGD Gaming', 'LGD', 71, ''),
        ('ODG', 'ODG', 71, ''),
        ('Victory No Limits Gaming', 'VLG', 71, ''),
        ('Second E-sport Club', 'SEC', 71, ''),
        ('Chosen Clique Gaming', 'CCG', 70, ''),
        ('Invictus Gaming', 'iG', 70, ''),
        ('Rare Atom', 'RA', 70, ''),
    ],
}

ROLES = ['Duelist', 'Initiator', 'Controller', 'Sentinel', 'Flex']
LOGO_BASE = 'http://static.lolesports.com/teams/'


def get_club_logo(code, logo_file=None):
    """Return local static logo path if exists, otherwise fallback to external."""
    if not code:
        return ''
    # Check exact match first (.png, then .svg)
    for ext in ['.png', '.svg', '.PNG', '.SVG']:
        filename = f"{code}{ext}"
        if os.path.isfile(os.path.join(STATIC_LOGOS_DIR, filename)):
            return f"/static/logos/{filename}"

    # Case-insensitive check
    if os.path.exists(STATIC_LOGOS_DIR):
        for f in os.listdir(STATIC_LOGOS_DIR):
            base, ext = os.path.splitext(f)
            if base.lower() == code.lower() and ext.lower() in ('.png', '.svg'):
                return f"/static/logos/{f}"

    if logo_file and (logo_file.startswith('http://') or logo_file.startswith('https://')):
        return logo_file
    return ''


def sync_active_clubs_internal():
    """Deactivate defunct/disbanded clubs and ensure all active CLUBS exist in DB."""
    region_map = {r.slug: r.id for r in Region.query.all()}
    if not region_map:
        return
    existing = {c.short_code: c for c in Club.query.all()}
    deactivated = 0
    added = 0

    for code, club in existing.items():
        if code in DEFUNCT_CLUB_CODES and club.is_active:
            club.is_active = False
            deactivated += 1

    for slug, club_list in CLUBS.items():
        region_id = region_map.get(slug)
        if not region_id:
            continue
        for name, code, rating, logo_file in club_list:
            if code not in existing:
                logo = get_club_logo(code, logo_file)
                club = Club(
                    name=name, short_code=code,
                    region_id=region_id,
                    base_rating=rating, current_rating=rating,
                    logo_url=logo,
                    is_active=True,
                )
                db.session.add(club)
                existing[code] = club
                added += 1
            elif not existing[code].is_active:
                existing[code].is_active = True

    if deactivated > 0 or added > 0:
        db.session.commit()
        print(f"Synced active clubs: {added} added, {deactivated} defunct deactivated.")


def sync_club_logos_internal():
    """Ensure all clubs in database point to valid local logos (runs in current app context)."""
    updated = 0
    for club in Club.query.all():
        correct_logo = get_club_logo(club.short_code)
        if correct_logo and club.logo_url != correct_logo:
            club.logo_url = correct_logo
            updated += 1
    if updated > 0:
        db.session.commit()
        print(f"Synced local logos for {updated} clubs.")


def seed_initial_data():
    """Seed regions, clubs, and roles if database is empty (for fresh cloud deploys)."""
    region_map = {}
    for r in REGIONS:
        existing = Region.query.filter_by(slug=r['slug']).first()
        if not existing:
            region = Region(name=r['name'], slug=r['slug'])
            db.session.add(region)
            db.session.flush()
            region_map[r['slug']] = region.id
        else:
            region_map[r['slug']] = existing.id

    for slug, club_list in CLUBS.items():
        region_id = region_map[slug]
        for name, code, rating, logo_file in club_list:
            if not Club.query.filter_by(short_code=code).first():
                logo = get_club_logo(code, logo_file)
                club = Club(
                    name=name, short_code=code,
                    region_id=region_id,
                    base_rating=rating, current_rating=rating,
                    logo_url=logo,
                )
                db.session.add(club)

    for role_name in ROLES:
        if not Role.query.filter_by(name=role_name).first():
            db.session.add(Role(name=role_name))

    db.session.commit()


def sync_ratings():
    """Update base_rating and current_rating for all existing clubs in DB from CLUBS dictionary."""
    app = create_app()
    with app.app_context():
        rating_map = {}
        for region_slug, club_list in CLUBS.items():
            for name, code, rating, logo_file in club_list:
                rating_map[code.upper()] = (name, rating)

        updated_count = 0
        clubs = Club.query.all()
        for club in clubs:
            code_upper = club.short_code.upper()
            if code_upper in rating_map:
                name, new_rating = rating_map[code_upper]
                club.base_rating = new_rating
                club.current_rating = new_rating
                updated_count += 1

        db.session.commit()
        print(f"Successfully synced power ratings for {updated_count} clubs in database.")


def sync_teams_only():
    """Deactivate defunct clubs, add missing clubs, and sync ratings for active clubs."""
    app = create_app()
    with app.app_context():
        sync_active_clubs_internal()
        region_map = {r.slug: r.id for r in Region.query.all()}
        existing = {c.short_code: c for c in Club.query.all()}
        updated_count = 0

        for slug, club_list in CLUBS.items():
            region_id = region_map.get(slug)
            if not region_id:
                continue
            for name, code, rating, _ in club_list:
                club = existing.get(code)
                if club:
                    club.name = name
                    club.region_id = region_id
                    club.base_rating = rating
                    club.current_rating = rating
                    club.is_active = True
                    updated_count += 1

        db.session.commit()
        print(f'Sync completed: {updated_count} active clubs synced.')


def seed():
    """Drop and re-seed all tables."""
    app = create_app()
    with app.app_context():
        db.drop_all()
        db.create_all()

        region_map = {}
        for r in REGIONS:
            region = Region(name=r['name'], slug=r['slug'])
            db.session.add(region)
            db.session.flush()
            region_map[r['slug']] = region.id

        for slug, club_list in CLUBS.items():
            region_id = region_map[slug]
            for name, code, rating, logo_file in club_list:
                logo = get_club_logo(code, logo_file)
                club = Club(
                    name=name, short_code=code,
                    region_id=region_id,
                    base_rating=rating, current_rating=rating,
                    logo_url=logo,
                )
                db.session.add(club)

        for role_name in ROLES:
            db.session.add(Role(name=role_name))

        db.session.commit()
        print(f'Seeded {len(REGIONS)} regions, {sum(len(c) for c in CLUBS.values())} clubs, {len(ROLES)} roles.')


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'seed':
        seed()
    elif len(sys.argv) > 1 and sys.argv[1] == 'ratings':
        sync_ratings()
    else:
        sync_teams_only()
