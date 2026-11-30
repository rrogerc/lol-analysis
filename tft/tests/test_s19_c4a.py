"""Set 19 drivers, slice c4a: Ahri, Alistar, Alune, Aurora, Garen, Graves,
Jhin and Jinx.

Expected numbers are the tooltip's card values (MagicDamageCalc1 of Ahri is
28 / 42 per 100 ability power at 1 / 2 stars, and so on) with the
arithmetic written out. Fights run without cast timelines unless a test
says `timed=True`: a cast then takes 0.25 s and locks mana for 1 s.
"""

import unittest
from collections import Counter

from tft.sim import load_cast_timing
from tft.tests.helpers19 import (carry_result, events, fixture, flat, one_hitter, run,
                                 uniform_board)


def single_target(hp=10 ** 6, armor=0.0, mr=0.0):
    """One dummy and nothing else: the board the tank benchmark measures
    its reference carries (Jinx, Ahri) on."""
    return {"slots": [{"hp": hp, "armor": armor, "mr": mr, "kind": "tank"}], "targetDebuffs": {}}


def per_cast(res, *srcs):
    """The damage each cast's landing dealt, by its sources."""
    lands = [e[0] for e in events(res, "land")]
    return [sum(e[2] for e in events(res, "damage") if e[0] == t and e[4] in srcs) for t in lands]


def hits_by_slot(res, src, at=None):
    return Counter(e[3] for e in events(res, "damage", src) if at is None or e[0] == at)


class TestAhri(unittest.TestCase):
    # MagicDamageCalc1 (a fox-fire) 28 / 42, MagicDamageCalc2 (the heart)
    # 235 / 350 per 100 ability power at 1 / 2 stars. 6 fox-fires at the
    # start, 2 more after each cast, up to 14; the flow from the 5th cast.

    def test_fox_fires_grow_two_a_cast_then_the_flow_adds_the_heart(self):
        _, res = run("ahri", dummy=single_target(), geometry="spread", duration=30.0, pressure=False)
        fires = [len([e for e in events(res, "damage", "fox-fires") if e[0] == t])
                 for t in (e[0] for e in events(res, "land"))]
        self.assertEqual(fires[:6], [6, 8, 10, 12, 14, 14])
        hearts = [len([e for e in events(res, "damage", "heart") if e[0] == t])
                  for t in (e[0] for e in events(res, "land"))]
        self.assertEqual(hearts[:6], [0, 0, 0, 0, 1, 1])

    def test_six_casts_on_one_target_at_two_stars(self):
        # the reference-carry board: every fox-fire lands on the one target
        _, res = run("ahri", dummy=single_target(), geometry="spread", duration=30.0, pressure=False)
        damage = per_cast(res, "fox-fires", "heart")
        self.assertGreaterEqual(len(damage), 6)
        expected = [6 * 42, 8 * 42, 10 * 42, 12 * 42, 350 + 14 * 42, 350 + 14 * 42]
        for got, want in zip(damage[:6], expected):
            self.assertAlmostEqual(got, want)
        # 42 * (6 + 8 + 10 + 12) + 2 * (350 + 14 * 42) = 1512 + 1876
        self.assertAlmostEqual(sum(damage[:6]), 3388.0)

    def test_six_casts_on_one_target_at_one_star(self):
        _, res = run("ahri", star=1, dummy=single_target(), geometry="spread", duration=30.0,
                     pressure=False)
        damage = per_cast(res, "fox-fires", "heart")
        self.assertGreaterEqual(len(damage), 6)
        # 28 * (6 + 8 + 10 + 12) + 2 * (235 + 14 * 28) = 1008 + 1254
        self.assertAlmostEqual(sum(damage[:6]), 2262.0)

    def test_a_fox_fire_scales_with_ability_power_and_meets_magic_resist(self):
        # 42 per 100 ability power: 150 ability power is 63, through 50 MR 63 * 100 / 150
        _, res = run("ahri", fx=[{"adds": [["ap", 50.0]]}, {"startingMana": 100}],
                     dummy=single_target(mr=50.0), geometry="spread", duration=1.0, pressure=False)
        hits = events(res, "damage", "fox-fires")
        self.assertEqual(len(hits), 6)
        self.assertAlmostEqual(hits[0][2], 63 * 100 / 150)

    def test_the_flow_splits_the_fox_fires_over_two_hexes_round_robin(self):
        # 14 fox-fires dealt out one by one from the target: within 2 hexes
        # of slot 0 is slots 0, 1, 2, 4 packed and slots 0, 1 spread out
        for geometry, split in (("clump", {0: 4, 1: 4, 2: 3, 4: 3}), ("spread", {0: 7, 1: 7})):
            with self.subTest(geometry=geometry):
                _, res = run("ahri", dummy=uniform_board(), geometry=geometry, duration=30.0,
                             pressure=False)
                first_heart = events(res, "damage", "heart")[0][0]
                self.assertEqual(dict(hits_by_slot(res, "fox-fires", first_heart)), split)
                before = [e for e in events(res, "damage", "fox-fires") if e[0] < first_heart]
                self.assertEqual({e[3] for e in before}, {0})


class TestAlistar(unittest.TestCase):
    # HealthCalc1 320, MagicDamageCalc1 150 at 2 stars; StunDuration 1.75;
    # 2 stars has 1400 * 1.8 = 2520 health.

    def test_the_heal_grows_with_missing_health(self):
        # One 1000 hit a second through 60 armor is 1000 * 100 / 160 = 625.
        # Mana: 70 + 60 + 5 (the attack at 0) = 135, then the hit's tank
        # mana 1000 * 0.01 + 625 * 0.03 = 28.75 fills the 155 bar, the cast
        # starts on the next tick and lands with 625 of 2520 missing.
        _, res = run("alistar", fx=[{"startingMana": 60}], dummy=one_hitter(pre=1000.0), duration=2.0)
        takes = [e for e in events(res, "take") if e[0] < events(res, "land")[0][0]]
        self.assertEqual([round(e[2], 6) for e in takes], [625.0])
        heal = events(res, "heal", "heal")[0]
        self.assertAlmostEqual(heal[2], 320 * (1 + 625 / 2520))

    def test_the_slam_knocks_up_and_hits_three_hexes_around_the_target(self):
        # within 3 hexes of slot 0: slots 0-4 packed, slots 0, 1, 4 spread out
        for geometry, slots in (("clump", {0, 1, 2, 3, 4}), ("spread", {0, 1, 4})):
            with self.subTest(geometry=geometry):
                _, res = run("alistar", fx=[{"startingMana": 100}], dummy=uniform_board(mr=50.0),
                             geometry=geometry, duration=1.0)
                slam = events(res, "damage", "slam")
                self.assertEqual({e[3] for e in slam}, slots)
                for e in slam:
                    self.assertAlmostEqual(e[2], 150 * 100 / 150)
                self.assertAlmostEqual(res["ccTime"], 1.75 * len(slots))

    def test_country_needs_more_than_450_bonus_health(self):
        sheet, _ = run("alistar", fx=[{"stats": [["hp", 451.0]]}], duration=0.5)
        self.assertAlmostEqual(sheet["durability"], 0.15)
        sheet, _ = run("alistar", fx=[{"stats": [["hp", 450.0]]}], duration=0.5)
        self.assertAlmostEqual(sheet["durability"], 0.0)


class TestAlune(unittest.TestCase):
    # MagicDamageCalc1 (the spotlight) 475, MagicDamageCalc3 (the split) 510
    # at 2 stars.

    def test_the_spotlight_and_the_split_over_two_hexes(self):
        # 510 split over slots 0, 1, 2, 4 packed and slots 0, 1 spread out,
        # all through 50 magic resist
        for geometry, slots in (("clump", (0, 1, 2, 4)), ("spread", (0, 1))):
            with self.subTest(geometry=geometry):
                _, res = run("alune", fx=[{"startingMana": 100}], dummy=uniform_board(mr=50.0),
                             geometry=geometry, duration=1.0, pressure=False)
                spot = events(res, "damage", "spotlight")
                self.assertEqual([e[3] for e in spot], [0])
                self.assertAlmostEqual(spot[0][2], 475 * 100 / 150)
                split = events(res, "damage", "split")
                self.assertEqual(tuple(e[3] for e in split), slots)
                for e in split:
                    self.assertAlmostEqual(e[2], 510 / len(slots) * 100 / 150)
                self.assertEqual(events(res, "damage", "overkill"), [])

    def test_a_dead_targets_excess_goes_to_the_two_nearest(self):
        # spotlight 300 and split 200 on three targets; the first has 150
        # health and 50 magic resist: the spotlight lands 300 * 100 / 150 =
        # 200, so 50 of it (a quarter, 75 before resists) is excess, and its
        # 200 / 3 share of the split lands on a dead target, all excess
        spec = fixture("alune", hp=(150, 10000, 10000))
        spec["dummies"]["slots"][0]["mr"] = 50
        flat(spec, "MagicDamageCalc1", 300)
        flat(spec, "MagicDamageCalc3", 200)
        res = carry_result(spec)
        overkill = events(res, "damage", "overkill")
        self.assertEqual([e[3] for e in overkill], [1, 2])
        for e in overkill:
            self.assertAlmostEqual(e[2], (300 * 50 / 200 + 200 / 3) / 2)


class TestAurora(unittest.TestCase):
    # MagicDamageCalc2 480 to the two with the most health, MagicDamageCalc1
    # 145 to the rest, at 2 stars.

    def board(self, hps, mr=0.0):
        board = uniform_board(mr=mr)
        for slot, hp in zip(board["slots"], hps):
            slot["hp"] = hp
        return board

    def test_the_two_healthiest_in_the_line_take_the_big_hit(self):
        # packed: the line is the frontline, slots 0-3; slots 1 and 3 have
        # the most health. Through 50 magic resist.
        board = self.board([10 ** 5, 3 * 10 ** 5, 2 * 10 ** 5, 4 * 10 ** 5, 10 ** 6, 10 ** 6], mr=50.0)
        _, res = run("aurora", fx=[{"startingMana": 100}], dummy=board, duration=1.0, pressure=False)
        hits = {e[3]: e[2] for e in events(res, "damage") if e[4].startswith("blast")}
        self.assertEqual(set(hits), {0, 1, 2, 3})
        for slot in (1, 3):
            self.assertAlmostEqual(hits[slot], 480 * 100 / 150)
        for slot in (0, 2):
            self.assertAlmostEqual(hits[slot], 145 * 100 / 150)

    def test_spread_out_the_target_alone_takes_the_big_hit(self):
        _, res = run("aurora", fx=[{"startingMana": 100}], dummy=uniform_board(), geometry="spread",
                     duration=1.0, pressure=False)
        hits = [(e[3], e[2]) for e in events(res, "damage") if e[4].startswith("blast")]
        self.assertEqual(hits, [(0, 480.0)])

    def test_the_line_reaches_a_backline_target(self):
        # the frontline dies to her attacks first; the cast then lands on slot 4
        board = self.board([1, 1, 1, 1, 10 ** 6, 10 ** 6])
        _, res = run("aurora", dummy=board, geometry="spread", duration=12.0, pressure=False)
        blast = events(res, "damage", "blast")
        self.assertTrue(blast)
        self.assertEqual(blast[0][3], 4)
        self.assertAlmostEqual(blast[0][2], 480.0)


class TestGaren(unittest.TestCase):
    # HealthCalc1 400 + 12% max health; 2 stars has 1300 * 1.8 = 2340
    # health, so 400 + 0.12 * 2340 = 680.8. PercentHealUpFront 0.3, the
    # rest over HealOverSeconds 0.9. PhysicalDamageCalc1 105 at base attack
    # damage. 70 armor.

    def test_the_heal_and_synthwave(self):
        # One 2000 hit a second through 70 armor: 2000 * 100 / 170. Mana 30 +
        # 40 + 5 (the attack at 0) = 75, then the hit's 42.5 (the per-hit
        # cap) fills the 100 bar: the cast starts at 1.25 and lands at 1.5.
        _, res = run("garen", fx=[{"startingMana": 40}], dummy=one_hitter(pre=2000.0), duration=2.6)
        heals = events(res, "heal", "heal")
        self.assertAlmostEqual(heals[0][0], 1.5)
        self.assertAlmostEqual(heals[0][2], 680.8 * 0.3)
        # the rest over 0.9 s, paid on the ticks at 1.75, 2.0, 2.25 and 2.5
        rest = [e[2] for e in heals[1:]]
        for got, want in zip(rest, [0.25, 0.25, 0.25, 0.15]):
            self.assertAlmostEqual(got, 680.8 * 0.7 * want / 0.9)
        self.assertAlmostEqual(sum(e[2] for e in heals), 680.8)
        # The hit at 2.0 (Weakened by the wave to 90%) leaves him at
        # 2340 - 2000 * 100 / 170 * 1.9 + the heals so far, about 574, under
        # 35% of 2340: a shield worth half the healing received by then (the
        # up-front part and two ticks).
        shield = events(res, "shield", "synthwave")
        self.assertEqual(len(shield), 1)
        self.assertAlmostEqual(shield[0][0], 2.0)
        self.assertAlmostEqual(shield[0][2], 0.5 * (680.8 * 0.3 + 2 * 680.8 * 0.7 * 0.25 / 0.9))

    def test_synthwave_counts_shields_received(self):
        # A 300 shield at combat start (an item's) takes 300 of the first
        # hit, so he crosses 35% on the third hit, at 3.0, after the whole
        # 680.8 heal: half of the heal and half of the shield.
        _, res = run("garen", fx=[{"startingMana": 40}, {"shieldAtStart": [300 / 2340, 30.0]}],
                     dummy=one_hitter(pre=2000.0), duration=3.5)
        shield = events(res, "shield", "synthwave")
        self.assertEqual(len(shield), 1)
        self.assertAlmostEqual(shield[0][0], 3.0)
        self.assertAlmostEqual(shield[0][2], 0.5 * (680.8 + 300.0))

    def test_the_wave_hits_the_line(self):
        # 105 through 50 armor; the frontline packed, the target alone spread out
        for geometry, slots in (("clump", {0, 1, 2, 3}), ("spread", {0})):
            with self.subTest(geometry=geometry):
                _, res = run("garen", fx=[{"startingMana": 100}], dummy=uniform_board(armor=50.0),
                             geometry=geometry, duration=1.0, pressure=False)
                wave = events(res, "damage", "wave")
                self.assertEqual({e[3] for e in wave}, slots)
                for e in wave:
                    self.assertAlmostEqual(e[2], 105 * 100 / 150)

    def test_weaken_cuts_the_hits_of_those_it_hit_for_four_seconds(self):
        # two attackers hitting for 100 through 70 armor; the wave lands at
        # 0.25 and Weakens by 10% until 4.25
        full = 100 * 100 / 170
        for geometry, weakened in (("clump", {0, 1}), ("spread", {0})):
            with self.subTest(geometry=geometry):
                _, res = run("garen", fx=[{"startingMana": 100}],
                             dummy=one_hitter(pre=100.0, attackers=2), geometry=geometry, duration=5.5)
                for e in events(res, "take"):
                    want = full * 0.9 if e[3] in weakened and e[0] < 4.25 else full
                    self.assertAlmostEqual(e[2], want, msg=f"t={e[0]} from slot {e[3]}")


class TestGraves(unittest.TestCase):
    # PhysicalDamageCalc1 70 at base attack damage (2 stars: 85 * 1.5 =
    # 127.5) and 100 ability power; 5 bullets; 2 empowered attacks with 125%
    # bonus attack speed; base attack speed 0.6 and the Fighter's 20%.

    def test_the_timing_file_carries_the_empowered_attack_correction(self):
        # cast-timing.json corrects TFTraits' entry (no lock rule) to
        # empoweredAttacks and records why under `_corrections`, so a
        # re-transcription does not silently undo it (guide, section 3)
        timing = load_cast_timing(19)
        self.assertEqual(timing["units"]["DA_Graves19"]["base"]["lockRule"], "empoweredAttacks")
        self.assertIn(("DA_Graves19", "empoweredAttacks"),
                      [(c["unit"], c["corrected"]) for c in timing["_corrections"]])

    def volleys(self, res):
        times = sorted({e[0] for e in events(res, "damage", "bullets")})
        return [[e for e in events(res, "damage", "bullets") if e[0] == t] for t in times]

    def test_two_volleys_of_five_bullets_through_armor(self):
        sheet, res = run("graves", dummy=uniform_board(armor=50.0), duration=6.0, pressure=False)
        self.assertAlmostEqual(sheet["as"], 0.6 * 1.2)
        volleys = self.volleys(res)
        self.assertEqual([len(v) for v in volleys], [5, 5])
        for v in volleys:
            for e in v:
                self.assertEqual(e[3], 0)
                self.assertAlmostEqual(e[2], 70 * 100 / 150)

    def test_the_empowered_attacks_are_faster_and_hold_the_mana(self):
        # three attacks fill the 30 bar; the next two are empowered and
        # grant nothing, so the next cast takes three more: casts follow
        # attacks 3, 8 and 13
        _, res = run("graves", dummy=uniform_board(), duration=20.0, pressure=False)
        attacks = [e[0] for e in events(res, "attack")]
        casts = [e[0] for e in events(res, "cast")]
        self.assertEqual(casts[:3], [attacks[2], attacks[7], attacks[12]])
        # the empowered pair one period apart at 0.6 * (1 + 0.2 + 1.25)
        volleys = [v[0][0] for v in self.volleys(res)]
        self.assertAlmostEqual(volleys[1] - volleys[0], 1 / (0.6 * 2.45))
        # and the attack after them back at 0.6 * 1.2
        self.assertAlmostEqual(attacks[5] - attacks[4], 1 / (0.6 * 1.2))

    def test_a_kill_by_the_bullets_empowers_one_more_attack(self):
        # the first target has 700: three attacks of 127.5 * 1.1 leave 279.25,
        # the first volley kills it with its fourth bullet
        board = uniform_board()
        board["slots"][0]["hp"] = 700
        _, res = run("graves", dummy=board, duration=7.0, pressure=False)
        volleys = self.volleys(res)
        self.assertEqual([len(v) for v in volleys[:3]], [4, 5, 5])
        self.assertEqual([v[0][3] for v in volleys[:3]], [0, 1, 1])
        self.assertAlmostEqual(volleys[0][3][2], 700 - 3 * 127.5 * 1.1 - 3 * 70)

    def test_the_cone_spares_the_others_until_the_data_has_their_row(self):
        # PhysicalDamageCalc2 scales with PercentDamageToOtherUnitsHit, a row
        # the 19.1 table lacks: the rest of the cone takes nothing
        _, res = run("graves", dummy=uniform_board(), duration=6.0, pressure=False)
        self.assertEqual(events(res, "damage", "bullets (cone)"), [])
        self.assertEqual({e[3] for e in events(res, "damage", "bullets")}, {0})


class TestJhin(unittest.TestCase):
    # Attack damage 30 * 1.5 = 45 at 2 stars, an attack 45 * 1.1 with the
    # crit expectation. PhysicalDamageCalc1 (a violin) 38, PhysicalDamageCalc2
    # (the empowered shot) 120 + 21 = 141. Attack speed 0.84.

    def attack_damage(self, res):
        out = []
        for t in [e[0] for e in events(res, "attack")]:
            hits = [e for e in events(res, "damage") if e[0] == t]
            out.append(hits)
        return out

    def test_four_attack_sequences_with_violins_and_the_shot(self):
        _, res = run("jhin", dummy=uniform_board(), geometry="spread", duration=9.0, pressure=False)
        self.assertEqual(res["casts"], 0)
        seq = self.attack_damage(res)[:8]
        violins = [len([e for e in hits if e[4] == "violins"]) for hits in seq]
        self.assertEqual(violins, [1, 2, 3, 4, 1, 2, 3, 4])
        shots = [[e[2] for e in hits if e[4] == "fourth shot"] for hits in seq]
        self.assertEqual(shots, [[], [], [], [141.0], [], [], [], [141.0]])
        autos = [[round(e[2], 6) for e in hits if e[4] == "auto"] for hits in seq]
        self.assertEqual(autos, [[49.5], [49.5], [49.5], [], [49.5], [49.5], [49.5], []])
        for hits in seq:
            for e in hits:
                if e[4] == "violins":
                    self.assertAlmostEqual(e[2], 38.0)
        # one sequence on one target: 3 * 49.5 + 141 + (1 + 2 + 3 + 4) * 38
        self.assertAlmostEqual(sum(e[2] for hits in seq[:4] for e in hits), 3 * 49.5 + 141 + 10 * 38)

    def test_after_three_shots_the_violins_stay_and_attacks_pierce(self):
        _, res = run("jhin", dummy=uniform_board(), duration=22.0, pressure=False)
        seq = self.attack_damage(res)
        violins = [len([e for e in hits if e[4] == "violins"]) for hits in seq[:18]]
        self.assertEqual(violins, [1, 2, 3, 4] * 3 + [1, 2, 3, 4, 4, 4])
        # no pierce through attack 12, then the packed frontline, each after
        # the first 60% weaker (never under 40%)
        for hits in seq[:12]:
            self.assertEqual({e[3] for e in hits}, {0})
        autos = {e[3]: e[2] for e in seq[12] if e[4] == "auto"}
        self.assertEqual(set(autos), {0, 1, 2, 3})
        self.assertAlmostEqual(autos[0], 49.5)
        for slot in (1, 2, 3):
            self.assertAlmostEqual(autos[slot], 49.5 * 0.4)
        shot = {e[3]: e[2] for e in seq[15] if e[4] == "fourth shot"}
        self.assertAlmostEqual(shot[0], 141.0)
        self.assertAlmostEqual(shot[3], 141 * 0.4)
        # violins strike the target only
        self.assertEqual({e[3] for hits in seq for e in hits if e[4] == "violins"}, {0})

    def test_bonus_attack_speed_becomes_attack_damage(self):
        # 50% bonus attack speed is 0.8 * 50% = 40% attack damage; the speed stays 0.84
        sheet, res = run("jhin", fx=[{"stats": [["asPct", 0.5]]}], dummy=uniform_board(),
                         geometry="spread", duration=2.0, pressure=False)
        self.assertAlmostEqual(sheet["as"], 0.84)
        self.assertAlmostEqual(sheet["ad"], 45 * 1.4)
        self.assertAlmostEqual(events(res, "damage", "auto")[0][2], 45 * 1.4 * 1.1)
        # a violin's 38 is at base attack damage: 38 * 1.4
        self.assertAlmostEqual(events(res, "damage", "violins")[0][2], 38 * 1.4)


class TestJinx(unittest.TestCase):
    # PhysicalDamageCalc1 (a missile) 43 + 6 = 49 at 1 star and 65 + 9 = 74
    # at 2 stars, at base attack damage and 100 ability power. 16 missiles
    # plus one per 35% bonus attack speed.

    def test_sixteen_missiles_shared_out_by_the_rows(self):
        # 16 missiles: 12 (75%) at the target, 2 (15% is 2.4) within 2 hexes
        # of it, 2 (10% is 1.6) at everyone else, round robin in each group.
        # Within 2 hexes of slot 0: slots 1, 2, 4 packed, slot 1 spread out.
        for geometry, split in (("clump", {0: 12, 1: 1, 2: 1, 3: 1, 5: 1}),
                                ("spread", {0: 12, 1: 2, 2: 1, 3: 1})):
            with self.subTest(geometry=geometry):
                _, res = run("jinx", fx=[{"startingMana": 100}], dummy=uniform_board(armor=50.0),
                             geometry=geometry, duration=1.0, pressure=False)
                self.assertEqual(dict(hits_by_slot(res, "missiles")), split)
                for e in events(res, "damage", "missiles"):
                    self.assertAlmostEqual(e[2], 74 * 100 / 150)

    def test_bonus_attack_speed_adds_missiles(self):
        # 105% bonus is three whole 35% steps (the division lands a hair
        # under 3 in floating point); 104% is two
        for bonus, missiles in ((1.05, 19), (1.04, 18), (0.0, 16)):
            with self.subTest(bonus=bonus):
                _, res = run("jinx", fx=[{"startingMana": 100}, {"stats": [["asPct", bonus]]}],
                             dummy=single_target(), geometry="spread", duration=1.0, pressure=False)
                self.assertEqual(len(events(res, "damage", "missiles")), missiles)

    def test_several_casts_on_one_target(self):
        # the reference-carry board: every missile on the one target
        for star, missile in ((1, 49), (2, 74)):
            with self.subTest(star=star):
                _, res = run("jinx", star=star, dummy=single_target(), geometry="spread",
                             duration=30.0, pressure=False)
                self.assertGreaterEqual(res["casts"], 3)
                self.assertEqual(per_cast(res, "missiles"), [16 * missile] * res["casts"])
                self.assertAlmostEqual(res["breakdown"]["missiles"], res["casts"] * 16 * missile)

    def test_missiles_go_out_over_the_rest_of_the_cast_animation(self):
        # timeline: the ability lands 0.56 s into a 2.24 s cast
        _, res = run("jinx", fx=[{"startingMana": 100}], dummy=single_target(), geometry="spread",
                     duration=4.0, pressure=False, timed=True)
        cast = events(res, "cast")[0][0]
        land = events(res, "land")[0][0]
        self.assertAlmostEqual(land - cast, 0.56)
        times = [e[0] for e in events(res, "damage", "missiles")]
        self.assertEqual(len(times), 16)
        self.assertGreater(times[0], land)
        self.assertAlmostEqual(times[-1], cast + 2.24)
        self.assertGreater(len(set(times)), 4)

    def test_every_fifth_missile_counts_as_an_attack(self):
        # 16 missiles are three simulated attacks on top of the real ones
        _, res = run("jinx", fx=[{"startingMana": 100}, {"adapPerAttack": [0.0, 1000.0, 0.0]}],
                     dummy=single_target(), geometry="spread", duration=1.0, pressure=False)
        self.assertEqual(res["casts"], 1)
        self.assertEqual(res["probe"]["adapStackN"], res["attacks"] + 3)


class TestAluneHeartsteel(unittest.TestCase):
    def test_the_upgrade_fires_five_blasts_at_the_target(self):
        # Heartsteel (3), her first Bias: HeartsteelStan_NumMissiles 5 blasts of
        # MagicDamageCalc2 45, landing with the cast, raised like the rest by
        # the trait's own AluneAP (7 ability power): 45 x 1.07
        _, res = run("alune", fx=[{"startingMana": 500}], traits=[("DA_Heartsteel19", 2)],
                     dummy=uniform_board(), duration=1.2, pressure=False)
        land = events(res, "land")[0][0]
        blasts = events(res, "damage", "heartsteel blasts")
        self.assertEqual([(e[0], e[3]) for e in blasts], [(land, 0)] * 5)
        for e in blasts:
            self.assertAlmostEqual(e[2], 45 * 1.07)

    def test_no_blasts_without_a_bias(self):
        for traits in ([], [("DA_Heartsteel19", 1)]):
            with self.subTest(traits=traits):
                _, res = run("alune", fx=[{"startingMana": 500}], traits=traits, dummy=uniform_board(),
                             duration=1.2, pressure=False)
                self.assertTrue(events(res, "damage", "spotlight"))
                self.assertEqual(events(res, "damage", "heartsteel blasts"), [])


class TestJhinCaptivateAndEncore(unittest.TestCase):
    def test_the_violins_captivate_the_target_every_attack(self):
        # every attack's violins strike the target and Captivate it for
        # CaptivateDuration 4
        _, res = run("jhin", dummy=uniform_board(), duration=3.0, pressure=False)
        attacks = [e[0] for e in events(res, "attack")]
        self.assertEqual(len(attacks), 3)
        self.assertEqual([(e[0], e[3], e[2]) for e in events(res, "captivate")],
                         [(t, 0, 4.0) for t in attacks])

    def test_encore_fires_a_second_fourth_shot(self):
        # PhysicalDamageCalc2 141 on the fourth attack; Encore's extra shot at
        # 25% (2), 35.25, and 50% (4), 70.5, with it, on the same target
        for traits, share in (([], None), ([("DA_Encore19", 1)], 0.25), ([("DA_Encore19", 2)], 0.5)):
            with self.subTest(traits=traits):
                _, res = run("jhin", traits=traits, dummy=uniform_board(), duration=4.0, pressure=False)
                shot = events(res, "damage", "fourth shot")
                self.assertEqual(len(shot), 1)
                self.assertAlmostEqual(shot[0][2], 141.0)
                encore = events(res, "damage", "encore")
                if share is None:
                    self.assertEqual(encore, [])
                    continue
                self.assertEqual([(e[0], e[3]) for e in encore], [(shot[0][0], 0)])
                self.assertAlmostEqual(encore[0][2], 141 * share)


if __name__ == "__main__":
    unittest.main()
