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
        ('Fancy United Esports', 'FC', 75, ''),
        ('Sin Prisa Gaming', 'SPG', 75, ''),
        ('Team Secret', 'TS', 74, '1636575342048_team-secret-on-dark.png'),
        ('SLT Seongnam', 'SLT', 73, ''),
        ('Global Esports', 'GE', 73, '1677137854820_GERedandBlue-WhiteBG.png'),
        ('FENNEL', 'FL', 73, ''),
        ('Talon Esports', 'TLN', 72, 'https://liquipedia.net/commons/images/thumb/7/7c/Talon_Esports_2019_allmode.png/600px-Talon_Esports_2019_allmode.png'),
        ('Riddle Order', 'RID', 71, ''),
        ('Disguised', 'DSG', 71, ''),
        ('Made in Thailand', 'MITH', 71, ''),
        ('Bleed Esports', 'BLD', 70, 'https://liquipedia.net/commons/images/4/42/Bleed_eSports_2021_allmode.png'),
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
        ('Moist x Shopify', 'MxS', 75, ''),
        ('Oxygen Esports', 'OXG', 74, 'https://liquipedia.net/commons/images/8/83/Oxygen_Esports_allmode.png'),
        ('TSM', 'TSM', 74, 'https://liquipedia.net/commons/images/e/e3/Team_SoloMid_lightmode.png'),
        ('Shopify Rebellion', 'SR', 74, ''),
        ('FURIA', 'FUR', 74, '1644059765262_FURIA-LOGO.png'),
        ('Team Envy', 'NV', 73, '1764151573361_ENVY_Standard_Light.png'),
        ('Evil Geniuses', 'EG', 72, '1731490673901_VintageEG.png'),
        ('All Knights', 'AK', 72, ''),
        ('YFP Gaming', 'YFP', 72, ''),
        ('9z Team', '9z', 72, ''),
        ('Galorys', 'GLR', 71, ''),
        ('Turtle Troop', 'TT', 71, ''),
        ('RED Canids', 'RED', 71, ''),
        ('DarkZero Esports', 'DZ', 70, ''),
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
        ('Apeks', 'APK', 75, '1774420104898_.png'),
        ('Eternal Fire', 'EF', 75, '1774348464161_EternalFireLogo.png'),
        ('GIANTX', 'GX', 74, '1706547566185_GX.png'),
        ('MOUZ', 'MOUZ', 74, ''),
        ('Acend', 'ACE', 72, 'https://liquipedia.net/commons/images/thumb/7/7d/Acend_allmode.png/600px-Acend_allmode.png'),
        ('FOKUS', 'FKS', 72, ''),
        ('Barça eSports', 'BAR', 72, ''),
        ('PCIFIC Esports', 'PCF', 71, ''),
        ('Team Falcons', 'FLC', 71, ''),
        ('Joblife', 'JL', 71, ''),
        ('Dsyre', 'DSY', 71, ''),
        ('Mandatory', 'MDR', 70, ''),
        ('CGN Esports', 'CGN', 70, ''),
        ('Case Esports', 'CASE', 70, ''),
        ('KOI', 'KOI', 70, '1774348464161_EternalFireLogo.png'),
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
        ('FunPlus Phoenix', 'FPX', 74, '1776403053335_TEC.png'),
        ('Titan Esports Club', 'TEC', 74, '1776403053335_TEC.png'),
        ('Royal Never Give Up', 'RNG', 73, ''),
        ('Wolves Esports', 'WOL', 72, '1707126969882_WOL.png'),
        ('KeepBest Gaming', 'KBG', 72, ''),
        ('Qing Jiu Club', 'Q9', 72, ''),
        ('Attacking Soul Esports', 'ASE', 71, 'https://liquipedia.net/commons/images/e/e1/Attacking_Soul_Esports_2024_allmode.png'),
        ('Four Angry Men', '4AM', 71, ''),
        ('LGD Gaming', 'LGD', 71, ''),
        ('Ninjas in Pyjamas', 'NIP', 71, ''),
        ('Chosen Clique Gaming', 'CCG', 70, ''),
        ('Top Esports', 'TES', 70, ''),
        ('Invictus Gaming', 'iG', 70, ''),
        ('Rare Atom', 'RA', 70, '1764151573361_ENVY_Standard_Light.png'),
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
    """Add any missing clubs to the DB and update ratings for existing clubs."""
    app = create_app()
    with app.app_context():
        region_map = {r.slug: r.id for r in Region.query.all()}
        existing = {c.short_code: c for c in Club.query.all()}
        added_count = 0
        updated_count = 0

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
                    )
                    db.session.add(club)
                    added_count += 1
                else:
                    club = existing[code]
                    club.base_rating = rating
                    club.current_rating = rating
                    updated_count += 1

        db.session.commit()
        print(f'Sync completed: {added_count} clubs added, {updated_count} clubs updated.')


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
