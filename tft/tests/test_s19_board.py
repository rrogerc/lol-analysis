"""Set 19 on the team side: board trait resolution (tft/board.py), shared
fights (tft/engine/src/symmetric.rs; its own Rust tests build the Captivate,
Collab, ricochet and combat-start cases by hand), the stage-two planner and
its reference pool (tft/early.py), with pins that keep Set 18 unchanged."""

import hashlib
import json
import unittest

from tft import board, early, flex as tft_flex, sim as tft

SNAP = tft.load_snapshot(19, "19.1")
HAND = tft.load_trait_effects(19)


def api(name):
    return SNAP.unit(name)["api"]


def members(*names, star=1):
    return [{"api": api(name), "star": star} for name in names]


def resolve(*names, star=1, carry=None, extra=()):
    return board.resolve_board_traits(SNAP, members(*names, star=star) + list(extra),
                                      carry=api(carry) if carry else None)


def trait(resolved, trait_api):
    return next(entry for entry in resolved["traits"] if entry["api"] == trait_api)


def effect(resolved, name, trait_api):
    found = [entry for entry in resolved["effects"][api(name)] if entry["api"] == trait_api]
    return found[0] if found else None


def stats(entry):
    return {key: value for key, value in entry["stats"]}


class TestTraitCounting(unittest.TestCase):
    def test_kda_counts_star_levels(self):
        two = resolve("Lillia", "Neeko")
        self.assertEqual(trait(two, "DA_KDA19")["count"], 2)
        self.assertFalse(trait(two, "DA_KDA19")["active"])
        three = board.resolve_board_traits(SNAP, [{"api": api("Lillia"), "star": 2}, {"api": api("Neeko"), "star": 1}])
        kda = trait(three, "DA_KDA19")
        self.assertEqual((kda["count"], kda["breakpoint"], kda["column"], kda["countBy"]), (3, 3, 1, "stars"))
        self.assertTrue(kda["active"])
        # A bare api counts as one star; other traits count champions.
        counts = board.trait_counts(SNAP, [api("Lillia"), {"api": api("Neeko"), "star": 3}])
        self.assertEqual(counts["DA_KDA19"], 4)
        self.assertEqual(counts["DA_Bodyguard19"], 1)
        self.assertEqual(board.trait_counts(SNAP, [{"api": api("Lillia"), "star": 3}])["DA_Bodyguard19"], 1)

    def test_prismatic_quest_tiers_are_not_reached_by_counting(self):
        high = [{"api": api(name), "star": 3} for name in ("Lillia", "Neeko", "Gragas", "Kai'Sa", "Evelynn")]
        high += [{"api": api(name), "star": 2} for name in ("Ahri", "Leona", "akalikda")]
        kda = trait(board.resolve_board_traits(SNAP, high), "DA_KDA19")
        self.assertEqual(kda["count"], 21)
        self.assertEqual((kda["breakpoint"], kda["column"], kda["questLevels"]), (15, 6, [21]))

    def test_baron_nashor_takes_two_team_slots(self):
        self.assertEqual(board.unit_slots(api("Baron Nashor")), 2)
        self.assertEqual(board.unit_slots(api("Rakan")), 1)
        others = ["Lillia", "Neeko", "Gragas", "Kayn", "Sett", "Ezreal", "Varus"]
        fits = resolve("Baron Nashor", *others)
        self.assertEqual(board.slots_used(members("Baron Nashor", *others)), 9)
        band = trait(fits, "DA_BaronNashor19_UniqueTrait")
        self.assertTrue(band["active"] and band["modeled"])
        self.assertIn("Baron Nashor takes two team slots", " ".join(band["coverageNotes"]))
        with self.assertRaisesRegex(ValueError, "nine board slots"):
            resolve("Baron Nashor", *others, "Elise")

    def test_same_count_variants_resolve_to_one_breakpoint(self):
        # True Damage's A-Side, B-Side and prismatic effects share counts 3 and 5.
        self.assertEqual(SNAP.traits["DA_TrueDamage19"]["levels"], [3, 5])
        five = resolve("Kennen", "Qiyana", "Ekko", "Senna", "Yasuo")
        entry = trait(five, "DA_TrueDamage19")
        self.assertEqual((entry["breakpoint"], entry["column"]), (5, 2))
        bonus = effect(five, "Kennen", "DA_TrueDamage19")["bonusDamage"]
        self.assertEqual(bonus, [[tft.trait_value(SNAP.traits["DA_TrueDamage19"],
                                                  SNAP.traits["DA_TrueDamage19"]["curve"]["SideB_BonusTDPercent"], 2),
                                  "true", "true damage"]])

    def test_unique_traits_belong_to_their_champions_driver(self):
        alone = resolve("Amumu")
        emo = trait(alone, "DA_Amumu19_UniqueTrait")
        self.assertTrue(emo["active"] and emo["modeled"])
        self.assertIs(emo["scored"], False)
        self.assertEqual(emo["coverage"], "partial")
        self.assertIn("no adjacent allies", emo["coverageNotes"][0])
        self.assertEqual(alone["effects"][api("Amumu")], [])
        self.assertEqual(trait(resolve("Miss Fortune"), "DA_MissFortune19_UniqueTrait")["coverage"], "economy")
        self.assertEqual(trait(resolve("Rell"), "DA_Rell19_UniqueTrait")["coverage"], "supported")

    def test_unmodeled_traits_say_why(self):
        mix = trait(resolve("Illaoi", "Braum"), "DA_Illbeats19")
        self.assertTrue(mix["active"])
        self.assertFalse(mix["modeled"])
        self.assertEqual(mix["coverage"], "unmodeled")
        self.assertIn("Decibel", mix["coverageNotes"][0])

    def test_every_set19_trait_has_a_board_account(self):
        for trait_api in SNAP.traits:
            with self.subTest(trait=trait_api):
                self.assertTrue(trait_api in board._SET19_NOTES or trait_api in board._UNMODELED_NOTES)


class TestTeamEffects(unittest.TestCase):
    def test_class_team_shares_reach_non_members(self):
        resolved = resolve("Ziggs", "Zoe", "Sett")
        self.assertEqual(stats(effect(resolved, "Sett", "DA_Arcanist19")), {"ap": 12.0})
        self.assertAlmostEqual(stats(effect(resolved, "Ziggs", "DA_Arcanist19"))["ap"], 25.0)
        guard = resolve("Lillia", "Kennen", "Lux")
        self.assertEqual(stats(effect(guard, "Lux", "DA_Bodyguard19")), {"armor": 15.0, "mr": 15.0})
        self.assertEqual(stats(effect(guard, "Lillia", "DA_Bodyguard19")), {"armor": 37.0, "mr": 37.0})
        front = resolve("Illaoi", "Sett", "Lux")
        self.assertEqual(stats(effect(front, "Lux", "DA_Frontman19")), {"hp": 100.0})
        speed = resolve("Yunara", "Ziggs", "Sett")
        self.assertEqual(stats(effect(speed, "Sett", "DA_Swiftstriker19")), {"asPct": 0.1})
        prodigy = resolve("Lux", "Neeko", "Sett")
        self.assertEqual(stats(effect(prodigy, "Sett", "DA_Prodigy19")), {"manaRegen": 1.0})
        rnb = resolve("Mel", "Sett")
        self.assertEqual(effect(rnb, "Sett", "DA_RnB19")["abilityDamageReduction"], 0.06)
        # A non-member gains nothing from a trait without a team share.
        self.assertIsNone(effect(resolve("Gnar", "Olaf", "Karthus", "Lux"), "Lux", "DA_Pentakill19"))

    def test_choreographer_gives_front_shield_and_back_damage_amp_doubled_for_members(self):
        resolved = resolve("Renata Glasc", "Viego", "Sett", "Lux")
        self.assertEqual(effect(resolved, "Sett", "DA_Choreographer19")["pulses"][0]["shield"][1], 150.0)
        self.assertEqual(stats(effect(resolved, "Lux", "DA_Choreographer19")), {"amp": 0.06})
        self.assertEqual(stats(effect(resolved, "Renata Glasc", "DA_Choreographer19")), {"amp": 0.12})
        self.assertEqual(effect(resolved, "Viego", "DA_Choreographer19")["pulses"][0]["shield"][1], 300.0)

    def test_heartsteel_members_grant_the_team_and_the_bias_goes_to_the_damage_anchor(self):
        resolved = resolve("Kayn", "Sett", "Ezreal", "Lux", carry="Ezreal")
        expected = {"hp": 75.0, "adPct": 0.07, "crit": 0.1}
        for name in ("Kayn", "Sett", "Ezreal", "Lux"):
            self.assertEqual(stats(effect(resolved, name, "DA_Heartsteel19")), expected)
        biased = [name for name in ("Kayn", "Sett", "Ezreal") if effect(resolved, name, "DA_Heartsteel19").get("abilityUpgrade")]
        self.assertEqual(biased, ["Ezreal"])
        self.assertNotIn("abilityUpgrade", effect(resolved, "Lux", "DA_Heartsteel19"))
        self.assertEqual([name for name in ("Kayn", "Sett", "Ezreal") if effect(
            resolve("Kayn", "Sett", "Ezreal", carry="Kayn"), name, "DA_Heartsteel19").get("abilityUpgrade")], ["Kayn"])
        # One member: its own bonus for the whole team, no Bias.
        one = resolve("Sett", "Lux")
        self.assertEqual(stats(effect(one, "Lux", "DA_Heartsteel19")), {"hp": 75.0})
        self.assertNotIn("abilityUpgrade", effect(one, "Sett", "DA_Heartsteel19"))
        # (7): members gain the extra 120%, the rest of the team does not.
        seven = resolve("Kayn", "Sett", "Ezreal", "K'Sante", "Alune", "Yone", "Aphelios", "Lux")
        self.assertEqual(trait(seven, "DA_Heartsteel19")["breakpoint"], 7)
        self.assertAlmostEqual(stats(effect(seven, "Sett", "DA_Heartsteel19"))["hp"], 75.0 * 2.2)
        self.assertAlmostEqual(stats(effect(seven, "Lux", "DA_Heartsteel19"))["hp"], 75.0)

    def test_jazz_counts_the_boards_active_traits(self):
        resolved = resolve("Lucian", "Galio", "Varus", "Illaoi", "Sett")
        active = [entry for entry in resolved["traits"] if entry["active"] and SNAP.traits[entry["api"]]["type"] != "unique"]
        self.assertEqual(sorted(entry["name"] for entry in active), ["Encore", "Frontman", "Heartsteel", "Jazz"])
        for name in ("Lucian", "Sett"):
            jazz = stats(effect(resolved, name, "DA_Jazz19"))
            self.assertAlmostEqual(jazz["amp"], 0.01 * 4)
            self.assertAlmostEqual(jazz["hpMult"], 1.0 + 0.015 * 4)

    def test_hitmaker_big_shots_and_manager_spotlight_follow_the_damage_anchor(self):
        hit = resolve("Lucian", "Senna", carry="Senna")
        self.assertAlmostEqual(stats(effect(hit, "Senna", "DA_Hitmaker19"))["adPct"], 0.12 + 0.2)
        self.assertAlmostEqual(stats(effect(hit, "Lucian", "DA_Hitmaker19"))["adPct"], 0.12)
        spot = resolve("Leona", "Dr. Mundo", "Lux", carry="Lux")
        self.assertIsNotNone(effect(spot, "Lux", "DA_Manager19"))
        self.assertIsNone(effect(spot, "Leona", "DA_Manager19"))
        self.assertIsNone(effect(spot, "Dr. Mundo", "DA_Manager19"))
        with self.assertRaisesRegex(ValueError, "damage anchor"):
            resolve("Leona", "Dr. Mundo", carry="Ziggs")


class TestSharedFights(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.evaluator = board.Evaluator(SNAP, "clump")

    def side(self, names, carry, tank, star=1, extra=None):
        roster = members(*names, star=star)
        resolved = board.resolve_board_traits(SNAP, roster, carry=api(carry))
        effects = resolved["effects"]
        for unit_api in effects:
            effects[unit_api] = effects[unit_api] + (extra(SNAP.units[unit_api]) if extra else [])
        selected = {member["api"]: {"items": ()} for member in roster}
        return self.evaluator.allies(roster, effects, selected, api(carry), api(tank))

    def match(self, allies, enemies, duration=30.0):
        return tft.engine().simulate_match({"allies": allies, "enemies": enemies, "duration": duration,
                                            "geometry": "clump", "initiative": 0}, trace=True)

    def opponents(self):
        return self.side(["Sett", "Gragas", "Ezreal", "Lux"], "Ezreal", "Sett")

    def test_trickshot_ricochets_in_shared_fights(self):
        active = self.match(self.side(["Gnar", "Draven", "Olaf", "Taric"], "Gnar", "Olaf"), self.opponents())
        inactive = self.match(self.side(["Gnar", "Varus", "Olaf", "Taric"], "Gnar", "Olaf"), self.opponents())
        bounce = lambda result: [row for row in result["trace"] if row["side"] == "ally" and row["sourceName"] == "ricochet"]
        self.assertTrue(bounce(active))
        self.assertTrue(all(row["kind"] == "damage" and row["amount"] > 0 for row in bounce(active)))
        self.assertFalse(bounce(inactive))

    def test_collab_inspires_on_hits_dealt(self):
        collab = lambda unit: [tft.trait_spec(SNAP, "DA_Collab19", 1, HAND, unit)] if unit["api"] == api("Kayn") else []
        enemies = self.side(["Kobuko"], "Kobuko", "Kobuko", star=3)
        plain = self.match(self.side(["Kayn"], "Kayn", "Kayn"), enemies, 6.0)
        inspired = self.match(self.side(["Kayn"], "Kayn", "Kayn", extra=collab), enemies, 6.0)
        hits = lambda result: [row["amount"] for row in result["trace"]
                               if row["side"] == "ally" and row["kind"] == "damage" and row["sourceName"] == "auto"]
        # Inspired after eight damage instances, dealt and taken: Kobuko hits
        # back, so by Kayn's fifth attack. Hits taken alone would not reach
        # eight in these six seconds.
        self.assertEqual(len(hits(plain)), len(hits(inspired)))
        self.assertGreaterEqual(len(hits(plain)), 6)
        self.assertEqual(hits(plain)[:4], hits(inspired)[:4])
        self.assertTrue(all(late > early for late, early in zip(hits(inspired)[4:], hits(plain)[4:])))
        taken = [row for row in inspired["trace"] if row["side"] == "enemy" and row["kind"] == "damage"]
        self.assertLess(len(taken), 8)

    def test_combat_start_songs_stun_enemy_champions(self):
        songs = lambda unit: [tft.trait_spec(SNAP, "DA_KDA19", 5, HAND, unit)] if unit["api"] == api("Neeko") else []
        stun = tft.trait_value(SNAP.traits["DA_KDA19"], SNAP.traits["DA_KDA19"]["curve"]["StunDuration"], 5)
        self.assertGreater(stun, 0)
        quiet = self.match(self.side(["Neeko", "Lillia"], "Neeko", "Lillia"), self.opponents(), 3.0)
        loud = self.match(self.side(["Neeko", "Lillia"], "Neeko", "Lillia", extra=songs), self.opponents(), 3.0)
        first = lambda result: min(row["time"] for row in result["trace"] if row["side"] == "enemy" and row["kind"] == "attack")
        self.assertLess(first(quiet), stun)
        self.assertGreaterEqual(first(loud), stun - 1e-9)

    def test_janna_releases_her_tornado_on_enemy_champions(self):
        enemies = self.side(["Gragas", "Ezreal"], "Ezreal", "Gragas")
        with_janna = self.match(self.side(["Janna", "Sett"], "Janna", "Sett"), enemies, 5.0)
        without = self.match(self.side(["Lux", "Sett"], "Lux", "Sett"), enemies, 5.0)
        tank = lambda result: min(row["time"] for row in result["trace"]
                                  if row["side"] == "enemy" and row["kind"] == "attack" and row["source"] == 0)
        # Windblessed knocks up the enemies in the tornado's path for 1.25 s at 1 star.
        self.assertLess(tank(without), 1.0)
        self.assertGreaterEqual(tank(with_janna), 1.25 - 1e-9)

    def test_untargetable_by_attacks_still_takes_spells_in_shared_fights(self):
        # Melodic Heart: for its first seconds no enemy attack targets Gwen, but
        # spells still land on her; afterwards attacks reach her again.
        allies = self.side(["Gwen", "Sett"], "Gwen", "Sett")
        gwen = [ally["spec"]["unit"]["api"] for ally in allies].index(api("Gwen"))
        window = SNAP.unit("Gwen")["curve"]["UniqueTraitSeconds"][0][1]
        result = self.match(allies, self.side(["Ziggs", "Lux", "Karthus", "Sett"], "Lux", "Sett"), 20.0)
        aimed = [row["time"] for row in result["trace"]
                 if row["side"] == "enemy" and row["kind"] == "attack" and row["target"] == gwen]
        taken = [row for row in result["trace"]
                 if row["side"] == "ally" and row["kind"] == "take" and row["source"] == gwen]
        self.assertFalse([t for t in aimed if t < window])
        self.assertTrue([t for t in aimed if t >= window])
        self.assertTrue([row for row in taken if row["time"] < window and row["sourceName"] == "magic"])

    def test_rakan_clones_keep_fighting_after_he_falls(self):
        result = self.match(self.side(["Rakan"], "Rakan", "Rakan"),
                            self.side(["Sett", "Gragas", "Nasus", "Ezreal"], "Ezreal", "Sett", star=2))
        died = [row["time"] for row in result["trace"] if row["side"] == "ally" and row["kind"] == "died"]
        self.assertTrue(died)
        after = [row for row in result["trace"] if row["side"] == "ally" and row["kind"] == "damage"
                 and row["sourceName"] == "clone attacks" and row["time"] > died[0]]
        self.assertTrue(after)


class TestEarlyPool(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pool = early.load_pool(SNAP)
        cls.shop = early.shop_roster(SNAP)

    def test_set19_is_supported_with_its_pool(self):
        self.assertTrue(early.supports(SNAP))
        self.assertEqual(early.pool_path(SNAP).parent.name, "set19")
        self.assertEqual(len(self.pool["boards"]), 18)
        self.assertIn("benchmark fixtures, not observed", self.pool["description"])

    def test_every_reference_board_is_legal_open_and_named_by_slug(self):
        slugs = {tft.unit_slug(unit): api_name for api_name, unit in SNAP.units.items()}
        ids = set()
        for row in self.pool["boards"]:
            with self.subTest(board=row["id"]):
                self.assertNotIn(row["id"], ids)
                ids.add(row["id"])
                for name in (*row["units"], row["fifth"], row["carry"], row["tank"]):
                    self.assertIn(name, slugs)
                five = (*row["roster"], row["fifthApi"])
                self.assertTrue(early.legal_roster(SNAP, row["roster"], 4))
                self.assertTrue(early.legal_roster(SNAP, five, 5))
                self.assertTrue(all(self.shop[unit][0] <= 2 for unit in row["roster"]))
                self.assertFalse(any(self.shop[unit][1] for unit in five))
                self.assertNotEqual(SNAP.units[row["carryApi"]]["objective"], "tank")
                self.assertIn(SNAP.units[row["tankApi"]]["objective"], ("tank", "fighter"))
                carry_name = SNAP.units[row["carryApi"]]["name"]
                self.assertTrue(row["label"].startswith(carry_name + " · "))
                active = {entry["name"] for entry in board.resolve_board_traits(
                    SNAP, early.members_for(SNAP, five), carry=row["carryApi"])["traits"] if entry["active"]}
                for named in row["label"].split(" · ", 1)[1].split(" / "):
                    self.assertIn(named, active)
        self.assertTrue(2 <= sum(row["screen"] for row in self.pool["boards"]) < len(self.pool["boards"]))

    def test_akalis_cannot_collide(self):
        keys = early.unit_keys(SNAP)
        self.assertEqual(keys["akalikda"], "DA_AkaliKDA19")
        self.assertEqual(keys["akalitruedamage"], "DA_Akali_TrueDamage19")
        self.assertNotIn("Akali", keys)
        self.assertEqual(keys["Renata Glasc"], api("Renata Glasc"))

    def test_locked_and_expensive_champions_are_left_out(self):
        for level in (4, 5):
            pool = early.search_pool(SNAP, level)
            self.assertFalse(any(self.shop[unit][1] for unit in pool))
            self.assertEqual(max(SNAP.units[unit]["cost"] for unit in pool), early.MAX_TIER[level])
        self.assertNotIn(api("Kobuko"), early.search_pool(SNAP, 4))
        self.assertIn(api("Elise"), early.search_pool(SNAP, 4))
        self.assertEqual(len(early.search_pool(SNAP, 5)), 41)
        lulu = (api("Lulu"), api("Sett"), api("Ziggs"), api("Zoe"))
        self.assertFalse(early.legal_roster(SNAP, lulu, 4))
        self.assertTrue(early.legal_roster(SNAP, (api("Lux"), *lulu[1:]), 4))

    def test_limitations_name_this_sets_omissions(self):
        text = " ".join(early.limitations(SNAP))
        for old in ("Elderwood", "Sprykin", "Coven", "Blackthorn"):
            self.assertNotIn(old, text)
        self.assertIn("locked", text)
        self.assertEqual(early.limitations(tft.load_snapshot(18)), early.LIMITATIONS)

    def test_reference_encounters_build_and_score(self):
        combat = early.Combat(SNAP, 4, workers=1)
        meta = combat.pool_metadata()
        self.assertEqual((meta["opponentCount"], meta["encounterCount"]), (18, 108))
        self.assertTrue(all(unit["slug"] for row in meta["boards"] for unit in row["units"]))
        candidate = ((api("Annie"), api("Ziggs")), api("Ziggs"), api("Annie"))
        result = combat.score_many([candidate], subset="full")[0]
        self.assertEqual(result["metrics"]["benchmarkCount"], 108)


# sha256 of Set 18's board resolutions (every reference board at both sizes
# with its Alpha holder, and every champion alone at every star), taken with
# tft/board.py as it was before any Set 19 change.
SET18_RESOLUTIONS = {
    "18.1": "e3aa30294566a332118a98994fa3ea946c0e541fd7cee6684d497faece6901f7",
    "18.1d": "e3aa30294566a332118a98994fa3ea946c0e541fd7cee6684d497faece6901f7",
    "18.2": "718990532779b0716be234f80e44375bca017cf21a5f868dc1106c1b4dd5c653",
    "18.2b": "8e8310a1e059b4cc7911e8119acc8883738898168d27f43565a7c516cbf8353c",
    "18.3": "8e8310a1e059b4cc7911e8119acc8883738898168d27f43565a7c516cbf8353c",
    "18.4b": "2dbfdc413f3eb4ae94b38a3c58edfacd405a61005840899c1b944a52db0c45de",
}


class TestSet18Unchanged(unittest.TestCase):
    def test_board_resolution_is_byte_for_byte_unchanged(self):
        for patch, expected in SET18_RESOLUTIONS.items():
            snap = tft.load_snapshot(18, patch)
            rows = []
            for row in early.load_pool(snap)["boards"]:
                for roster in (row["roster"], (*row["roster"], row["fifthApi"])):
                    rows.append(board.resolve_board_traits(snap, early.members_for(snap, roster), row["alphaApi"]))
            for unit_api, unit in sorted(snap.units.items()):
                for star in tft.unit_stars(unit):
                    rows.append(board.resolve_board_traits(snap, [{"api": unit_api, "star": star}]))
            digest = hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            with self.subTest(patch=patch):
                self.assertEqual(digest, expected)

    def test_set18_rules_are_its_own(self):
        snap = tft.load_snapshot(18)
        self.assertTrue(early.supports(snap))
        self.assertEqual(len(early.load_pool(snap)["boards"]), 18)
        self.assertEqual(board.unit_slots(board.ELDER_DRAGON), 2)
        self.assertEqual(tft_flex.trait_rules(snap)[board.RIFTBEAST]["count"], "units")
        self.assertEqual(early.search_pool(snap, 5),
                         sorted(unit_api for unit_api, unit in snap.units.items() if unit["cost"] <= 3))


if __name__ == "__main__":
    unittest.main()
