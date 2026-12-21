"""
Tests for VCT Year-End Player Awards:
- HLTV-style Global Top 10 players ranking
- Regional Role Awards Top 3 (Duelist, Initiator, Controller, Sentinel, Flex, IGL) for all 4 regions
- Idempotent CampaignPlayerEvent ('award') logging
- Season summary integration & legacy archived year backfill computation
- HTTP 200 rendering of /campaign/<id>/hall-of-fame
"""

import json
import unittest

from app import create_app
from models import (
    db,
    Campaign,
    CampaignMatchRecord,
    CampaignPlayer,
    CampaignPlayerEvent,
    CampaignPlayerPlacement,
    CampaignStage,
    Club,
)
from services.campaign_service import create_campaign, get_season_summary_data
from services.player_service import (
    build_campaign_accolades_map,
    compute_year_end_player_awards,
    record_year_end_player_award_events,
)


class TestYearEndPlayerAwards(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.app.config["TESTING"] = True
        self.app_context = self.app.app_context()
        self.app_context.push()
        self.client = self.app.test_client()
        self.cleanup_campaign_ids = []

    def tearDown(self):
        for cid in self.cleanup_campaign_ids:
            camp = db.session.get(Campaign, cid)
            if camp:
                db.session.delete(camp)
        db.session.commit()
        self.app_context.pop()

    def test_global_top_10_regional_role_top_3_events_and_view(self):
        camp = create_campaign(name="Test Year-End Awards", start_year=2027)
        self.cleanup_campaign_ids.append(camp.id)

        # Seed placements for one top club per region so every region has starters across roles
        target_clubs = []
        for reg_slug in ("pacific", "americas", "emea", "china"):
            c = Club.query.filter_by(is_active=True).join(Club.region).filter_by(slug=reg_slug).first()
            self.assertIsNotNone(c)
            target_clubs.append((reg_slug, c))

        # Add extra clubs in pacific so Duelist/Initiator/Controller/Sentinel have >= 3 contenders
        pac_extra = (
            Club.query.filter_by(is_active=True)
            .join(Club.region)
            .filter_by(slug="pacific")
            .limit(4)
            .all()
        )
        all_clubs = list({c.id: (c.region.slug, c) for _, c in target_clubs}.values())
        for c in pac_extra:
            if all(existing.id != c.id for _, existing in all_clubs):
                all_clubs.append(("pacific", c))

        star_player = None
        for idx_c, (reg_slug, club) in enumerate(all_clubs):
            starters = CampaignPlayer.query.filter_by(
                campaign_id=camp.id, club_id=club.id, status="active", roster_slot="starter"
            ).all()
            is_champ_club = (idx_c == 0)
            for p in starters:
                db.session.add(CampaignPlayerPlacement(
                    campaign_id=camp.id,
                    player_id=p.id,
                    club_id=club.id,
                    year=2027,
                    stage_key="champion" if is_champ_club else "stage2",
                    tournament_name="VCT Champions 2027" if is_champ_club else f"VCT Stage 2 {reg_slug.upper()}",
                    region_slug="global" if is_champ_club else reg_slug,
                    club_code_snapshot=club.short_code,
                    club_name_snapshot=club.name,
                    roster_slot="starter",
                    bonus_snapshot=4 if (is_champ_club and star_player is None) else p.bonus_rating,
                    rank=1 if is_champ_club else (idx_c % 4) + 1,
                    rank_display="1st" if is_champ_club else f"{(idx_c % 4) + 1}th",
                    matches_won=10 if is_champ_club else 4,
                    matches_lost=1 if is_champ_club else 3,
                ))
                if is_champ_club and star_player is None:
                    star_player = p

        # Give star_player 5 Champions Match MVPs to guarantee #1 World
        self.assertIsNotNone(star_player)
        for m in range(5):
            db.session.add(CampaignMatchRecord(
                campaign_id=camp.id,
                year=2027,
                stage_key="champion",
                stage_name="VCT Champions 2027",
                region_slug="global",
                match_key=f"awd_m{m}",
                round_name=f"Playoffs {m}",
                match_order=m,
                pair_low_id=star_player.club_id,
                pair_high_id=star_player.club_id,
                team_a_id=star_player.club_id,
                team_b_id=star_player.club_id,
                score_a=2,
                score_b=0,
                winner_id=star_player.club_id,
                mvp_player_id=star_player.id,
            ))
        db.session.commit()

        awards = compute_year_end_player_awards(camp.id, 2027, skip_backfill=True)
        self.assertTrue(awards["has_data"])
        top10 = awards["world_top_10"]
        self.assertEqual(len(top10), 10)
        self.assertEqual(top10[0]["player_id"], star_player.id)
        self.assertEqual(top10[0]["award_tag"], "👑 Player of the Year")
        self.assertTrue(0.94 <= top10[-1]["rating"] <= top10[0]["rating"] <= 1.45)

        # Ensure non-overlapping across 4 core role awards within each region
        pac_roles = awards["regional_role_awards"]["pacific"]
        for rkey in ("duelist", "initiator", "controller", "sentinel", "flex", "igl"):
            self.assertIn(rkey, pac_roles)
            self.assertLessEqual(len(pac_roles[rkey]), 3)
        seen_core = []
        for rkey in ("duelist", "initiator", "controller", "sentinel"):
            seen_core.extend([x["player_id"] for x in pac_roles[rkey]])
        self.assertEqual(len(seen_core), len(set(seen_core)), "Core role top-3 awards must not duplicate the same player")

        # Event logging must be idempotent
        n1 = record_year_end_player_award_events(camp.id, 2027, awards)
        db.session.commit()
        n2 = record_year_end_player_award_events(camp.id, 2027, awards)
        db.session.commit()
        self.assertGreaterEqual(n1, 10)
        self.assertEqual(n2, 0)
        poty_ev = CampaignPlayerEvent.query.filter_by(
            campaign_id=camp.id, player_id=star_player.id, event_type="award"
        ).first()
        self.assertIsNotNone(poty_ev)

        # Season summary & Hall of Fame route must render HTTP 200 with Top 10 & Role Awards
        summary = get_season_summary_data(camp.id, year=2027)
        self.assertIn("player_awards", summary)
        self.assertEqual(summary["player_awards"]["world_top_10"][0]["player_id"], star_player.id)

        resp = self.client.get(f"/campaign/{camp.id}/hall-of-fame?year=2027")
        self.assertEqual(resp.status_code, 200)
        html = resp.data.decode("utf-8")
        self.assertIn("Top 10 Tuyển Thủ Xuất Sắc Nhất Thế Giới", html)
        self.assertIn("VCT Role Awards", html)
        self.assertIn(star_player.ign, html)

        # Archived year-end awards must directly boost player market salary & accolade reasons
        before_d = star_player.to_dict(current_year=2028)
        db.session.add(CampaignStage(
            campaign_id=camp.id,
            year=2027,
            stage_key="hof_year_2027",
            stage_name="Hall of Fame 2027",
            status="completed",
            stage_data=json.dumps({"year": 2027, "player_awards": awards}),
        ))
        db.session.commit()

        acc_map = build_campaign_accolades_map(camp.id, [star_player])
        acc_star = acc_map[star_player.id]
        self.assertEqual(acc_star["world_poty_count"], 1)
        self.assertEqual(acc_star["regional_role_1st"], 1)
        after_d = star_player.to_dict(current_year=2028, accolades=acc_star)
        self.assertGreater(after_d["market_salary"], before_d["market_salary"] * 1.25)
        self.assertTrue(any("#1 Thế Giới" in rs for rs in after_d["accolade_reasons"]))
        self.assertTrue(any("#1 Role KV" in rs for rs in after_d["accolade_reasons"]))
        self.assertEqual(after_d["accolade_tier_label"], "👑 Huyền Thoại Vô Địch")


if __name__ == "__main__":
    unittest.main()
