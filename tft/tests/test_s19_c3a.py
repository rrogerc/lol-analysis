"""Set 19 drivers, slice c3a: Amumu, Bard, Braum, Briar, Draven, Ekko,
Evelynn and Galio.

Expected numbers are the tooltip's card values at 2 stars and 100 ability
power (or base attack damage), worked by hand in the comments. The bench
drops the cast timelines (`timed=False`), so a cast lands 0.25 s after it
starts and locks mana for 1 s unless the driver holds it longer.
`startingMana` adds to the unit's own initial mana.
"""

import unittest

from tft.sim import load_cast_timing
from tft.tests.helpers19 import ENGINE, events, generic_targets, one_hitter, run, spec_for, stub_units, \
    uniform_board

SLICE = ("DA_Amumu19", "DA_Bard19", "DA_Braum19", "DA_Briar19", "DA_Draven19", "DA_Ekko19",
         "DA_Evelynn19", "DA_Galio19")

# A full bar at the start and a full bar from every attack: a cast at once,
# and another at each attack after the lock.
TWICE = [{"startingMana": 500, "manaPerAttack": 500}]


def lands(res):
    return [e[0] for e in events(res, "land")]


def hits_at(res, src, t):
    """{slot: damage} of `src` landing at time `t`."""
    return {e[3]: e[2] for e in events(res, "damage", src) if abs(e[0] - t) < 1e-9}


def board(**hp_by_slot):
    """The uniform board (no resists, unkillable) with some slots' health set."""
    dummy = uniform_board()
    for slot, hp in hp_by_slot.items():
        dummy["slots"][int(slot[1:])]["hp"] = hp
    return dummy


class TestSliceDone(unittest.TestCase):
    def test_no_driver_of_the_slice_is_a_stub(self):
        self.assertFalse(stub_units() & set(SLICE))


class TestAmumu(unittest.TestCase):
    # mana 120, initial 60: +60 is a full bar at the start
    ONCE = [{"startingMana": 60}]

    def test_bandages_deal_the_two_star_number(self):
        # MagicDamageCalc1 is 150 per 100 ability power at 2 stars; through
        # 50 magic resist: 150 * 100 / 150 = 100
        _, res = run("amumu", fx=self.ONCE, dummy=uniform_board(mr=50.0), duration=1.0, pressure=False)
        hits = events(res, "damage", "bandages")
        self.assertEqual(len(hits), 4)
        for hit in hits:
            self.assertAlmostEqual(hit[2], 100.0)

    def test_the_four_nearest_are_hit_and_stunned_in_either_geometry(self):
        # NumTargets 4: the target and the next three in slot order; each is
        # stunned StunDuration 1.5 s at 2 stars: 4 * 1.5 = 6 s of control
        for geometry in ("clump", "spread"):
            with self.subTest(geometry=geometry):
                _, res = run("amumu", fx=self.ONCE, geometry=geometry, dummy=uniform_board(),
                             duration=1.0, pressure=False)
                self.assertEqual({e[3] for e in events(res, "damage", "bandages")}, {0, 1, 2, 3})
                self.assertAlmostEqual(res["ccTime"], 6.0)

    def test_nearest_reaches_the_backline_once_frontliners_fall(self):
        # the first toss kills slots 1 and 2 (1 health each); the second
        # takes the target, then slots 3, 4 and 5. A tank's own fight never
        # lets a dummy die, so this one lets them.
        spec = spec_for("amumu", fx=TWICE, dummy=board(s1=1.0, s2=1.0), duration=2.0, pressure=False)
        spec["immortal"] = False
        _, res = ENGINE.simulate(spec, True)
        first, second = lands(res)[:2]
        self.assertEqual(set(hits_at(res, "bandages", first)), {0, 1, 2, 3})
        self.assertEqual(set(hits_at(res, "bandages", second)), {0, 3, 4, 5})

    def test_the_cast_heals_the_two_star_number(self):
        # HealthCalc1 is 575 per 100 ability power at 2 stars. One blow of
        # 1000 every second, through 60 + 40 (Emo) armor: 1000 * 100 / 200 =
        # 500 a hit, so he is missing 1000 when the cast lands and the heal
        # is not capped. Tank mana: 60 + 5 (attack at 0) + 25 (hit at 1:
        # 1% of 1000 + 3% of 500) + 5 (attack at 1.54) + 25 (hit at 2) = 120.
        _, res = run("amumu", dummy=one_hitter(pre=1000.0, period=1.0), duration=3.0)
        heals = events(res, "heal", "so sad")
        self.assertEqual(len(heals), 1)
        self.assertAlmostEqual(heals[0][2], 575.0)

    def test_emo_adds_armor_and_magic_resist_by_star(self):
        # 60 armor and magic resist, plus Unique.BonusArmorMR 25 / 40 / 55
        for star, resist in ((1, 85.0), (2, 100.0), (3, 115.0)):
            with self.subTest(star=star):
                sheet, _ = run("amumu", star=star, dummy=uniform_board(), duration=0.5, pressure=False)
                self.assertEqual(sheet["armor"], resist)
                self.assertEqual(sheet["mr"], resist)


class TestBard(unittest.TestCase):
    # mana 80, initial 20
    ONCE = [{"startingMana": 60}]

    def test_the_wave_deals_the_two_star_number(self):
        # MagicDamageCalc1 is 400 per 100 ability power at 2 stars; through
        # 50 magic resist on the first enemy: 400 * 100 / 150
        _, res = run("bard", fx=self.ONCE, geometry="spread", dummy=uniform_board(mr=50.0),
                     duration=1.0, pressure=False)
        hits = events(res, "damage", "meeps")
        self.assertEqual([e[3] for e in hits], [0])
        self.assertAlmostEqual(hits[0][2], 400.0 * 100.0 / 150.0)

    def test_the_wave_loses_thirty_percent_per_enemy_down_to_a_quarter(self):
        # FalloffPerUnit 0.3, MinimumDamagePercent 0.25: 400 * 1, 0.7, 0.4,
        # then 0.25 (1 - 0.9 = 0.1 is below the floor)
        _, res = run("bard", fx=self.ONCE, dummy=uniform_board(), duration=1.0, pressure=False)
        hits = hits_at(res, "meeps", lands(res)[0])
        self.assertEqual(sorted(hits), [0, 1, 2, 3])
        for slot, expected in ((0, 400.0), (1, 280.0), (2, 160.0), (3, 100.0)):
            self.assertAlmostEqual(hits[slot], expected)

    def test_a_backline_target_still_takes_the_wave(self):
        # the frontline has 1 health: the opening attack and the first wave
        # clear it; the second wave goes at backliner 4, outside the line,
        # and reaches it alone at full damage
        _, res = run("bard", fx=TWICE, dummy=board(s0=1.0, s1=1.0, s2=1.0, s3=1.0), duration=2.0,
                     pressure=False)
        second = lands(res)[1]
        self.assertEqual(hits_at(res, "meeps", second), {4: 400.0})


class TestBraum(unittest.TestCase):
    # mana 135, initial 75
    ONCE = [{"startingMana": 60}]

    def test_shield_and_slam_are_the_two_star_numbers(self):
        # ShieldCalc1: 325 per 100 ability power + 10% of 1100 * 1.8 = 1980
        # max health = 523. MagicDamageCalc1: 180, through 50 magic resist
        # 180 * 100 / 150 = 120
        _, res = run("braum", fx=self.ONCE, dummy=uniform_board(mr=50.0), duration=1.0, pressure=False)
        self.assertAlmostEqual(events(res, "shield", "percussive shield")[0][2], 523.0)
        for hit in events(res, "damage", "slam"):
            self.assertAlmostEqual(hit[2], 120.0)

    def test_the_slam_reaches_adjacent_enemies_and_stuns_them(self):
        # one hex around the target: slots 0 and 1 in the clump, the target
        # alone spread out; StunDuration 1.5 s each
        for geometry, slots, control in (("clump", {0, 1}, 3.0), ("spread", {0}, 1.5)):
            with self.subTest(geometry=geometry):
                _, res = run("braum", fx=self.ONCE, geometry=geometry, dummy=uniform_board(),
                             duration=1.0, pressure=False)
                self.assertEqual({e[3] for e in events(res, "damage", "slam")}, slots)
                self.assertAlmostEqual(res["ccTime"], control)

    def test_mana_is_locked_while_the_shield_stands(self):
        # cast at 0 with 135 + 5 (the opening attack): 5 left over; the
        # shield lands at 0.25 and holds mana until 4.25. Attacks every
        # 1 / 0.6 s: 1.67 and 3.33 are locked, 5.0 gives 5: 5 + 5 = 10
        _, res = run("braum", fx=self.ONCE, dummy=uniform_board(), duration=5.5, pressure=False)
        self.assertAlmostEqual(res["probe"]["mana"], 10.0)

    def test_a_broken_shield_releases_the_mana(self):
        # a blow of 900 at 2.0 through 50 armor is 600, more than the 523
        # shield: the lock ends there (the blow's own tank mana came in
        # while locked), so the attack at 3.33 counts: 5 + 5 = 10. With the
        # shield standing the same attack is locked: 5.
        _, broken = run("braum", fx=self.ONCE, dummy=one_hitter(pre=900.0, period=2.0), duration=3.5)
        _, calm = run("braum", fx=self.ONCE, dummy=uniform_board(), duration=3.5, pressure=False)
        self.assertEqual(len(events(broken, "take")), 1)
        self.assertAlmostEqual(broken["probe"]["mana"], 10.0)
        self.assertAlmostEqual(calm["probe"]["mana"], 5.0)


class TestBriar(unittest.TestCase):
    # mana 30, initial 0
    ONCE = [{"startingMana": 30}]

    def test_the_timing_file_carries_the_empowered_attack_correction(self):
        # cast-timing.json corrects TFTraits' entry (castAnimation) to
        # empoweredAttacks and records why under `_corrections`, so a
        # re-transcription does not silently undo it (guide, section 3)
        timing = load_cast_timing(19)
        self.assertEqual(timing["units"]["DA_Briar19"]["base"]["lockRule"], "empoweredAttacks")
        self.assertIn(("DA_Briar19", "empoweredAttacks"),
                      [(c["unit"], c["corrected"]) for c in timing["_corrections"]])

    def test_dash_and_slashes_are_the_two_star_numbers(self):
        # PhysicalDamageCalc1 145 and PhysicalDamageCalc2 120 at 2 stars and
        # base attack damage; through 50 armor: 145 * 100 / 150 and 120 *
        # 100 / 150 = 80. Slashes are ability damage: no crit without
        # Precision.
        _, res = run("briar", fx=self.ONCE, dummy=uniform_board(armor=50.0), duration=3.0,
                     pressure=False)
        dash = events(res, "damage", "snack dash")
        slashes = events(res, "damage", "slash")
        self.assertTrue(dash)
        for hit in dash:
            self.assertAlmostEqual(hit[2], 145.0 * 100.0 / 150.0)
        self.assertEqual(len(slashes), 3)
        for hit in slashes:
            self.assertAlmostEqual(hit[2], 80.0)

    def test_the_snack_goes_to_the_furthest_enemy_within_three_hexes(self):
        # clump, from slot 0 at (2, 0): slot 3 at (5, 0) is 3 away, the
        # furthest in reach, and the 1-hex area around it holds slots 2 and
        # 3. Spread: slot 4 at (1, 2) is 3 away (slot 1 at (2, 0) only 2),
        # and nothing else is within 1 hex of it.
        for geometry, slots in (("clump", {2, 3}), ("spread", {4})):
            with self.subTest(geometry=geometry):
                _, res = run("briar", fx=self.ONCE, geometry=geometry, dummy=uniform_board(),
                             duration=1.0, pressure=False)
                self.assertEqual({e[3] for e in events(res, "damage", "snack dash")}, slots)

    def test_three_fast_slashes_then_mana_comes_back(self):
        # cast at 0 with 30 + 10 (the opening attack): 10 left over. The
        # next three attacks are slashes at 0.8 * (1 + 2) = 2.4 attacks a
        # second and grant no mana; then plain attacks at 0.8 a second, and
        # the second of them fills the bar: 10 + 10 + 10 = 30.
        _, res = run("briar", fx=self.ONCE, dummy=uniform_board(), duration=8.0, pressure=False)
        first, second = res["castTimes"][:2]
        sequence = [e[4] for e in events(res, "damage") if first < e[0] <= second + 1e-9
                    and e[4] in ("slash", "auto")]
        self.assertEqual(sequence, ["slash", "slash", "slash", "auto", "auto"])
        slash_times = [e[0] for e in events(res, "damage", "slash")]
        # Set 19's empowered-attack rule: the speed is on as the cast starts,
        # so the first slash already comes at it after the opening attack
        self.assertEqual(first, 0.0)
        self.assertAlmostEqual(slash_times[0], 1.0 / 2.4)
        self.assertAlmostEqual(slash_times[1] - slash_times[0], 1.0 / 2.4)
        self.assertAlmostEqual(slash_times[2] - slash_times[1], 1.0 / 2.4)
        autos = [e[0] for e in events(res, "damage", "auto") if first < e[0] <= second + 1e-9]
        self.assertAlmostEqual(autos[1] - autos[0], 1.0 / 0.8)

    def test_the_cast_heals_the_two_star_number(self):
        # HealthCalc1 120 per 100 ability power at 2 stars; one blow of 600
        # through 45 armor is 600 * 100 / 145 before the first cast, so she
        # is missing more than that when it lands
        dummy = one_hitter(pre=600.0, period=100.0)
        dummy["slots"][0]["attackStart"] = 0.1
        _, res = run("briar", fx=self.ONCE, dummy=dummy, duration=1.0)
        self.assertAlmostEqual(events(res, "heal", "snack")[0][2], 120.0)


class TestDraven(unittest.TestCase):
    # mana 60, initial 0
    ONCE = [{"startingMana": 60}]

    def test_the_record_deals_the_two_star_number(self):
        # PhysicalDamageCalc1 235 at 2 stars and base attack damage; through
        # 50 armor: 235 * 100 / 150
        _, res = run("draven", fx=self.ONCE, dummy=uniform_board(armor=50.0), duration=1.0,
                     pressure=False)
        hits = events(res, "damage", "record")
        self.assertEqual([e[3] for e in hits], [0])
        self.assertAlmostEqual(hits[0][2], 235.0 * 100.0 / 150.0)

    def test_the_vortex_splits_its_damage_per_second_for_three_seconds(self):
        # PhysicalDamageCalc2 = 190 (attack damage) + 25 (ability power) =
        # 215 per second at 2 stars, split among the enemies within 1 hex:
        # clump, slots 0 and 1, 215 / 2 * 0.25 = 26.875 a tick; spread, the
        # target alone, 215 * 0.25 = 53.75. Duration 3 s: 12 ticks, the
        # first a quarter second after it lands.
        for geometry, per_tick in (("clump", {0: 26.875, 1: 26.875}), ("spread", {0: 53.75})):
            with self.subTest(geometry=geometry):
                _, res = run("draven", fx=self.ONCE, geometry=geometry, dummy=uniform_board(),
                             duration=5.0, pressure=False)
                land = lands(res)[0]
                ticks = events(res, "damage", "vortex")
                self.assertEqual({e[3] for e in ticks}, set(per_tick))
                for slot, amount in per_tick.items():
                    mine = [e for e in ticks if e[3] == slot]
                    self.assertEqual(len(mine), 12)
                    for e in mine:
                        self.assertAlmostEqual(e[2], amount)
                    self.assertGreater(mine[0][0], land)
                    self.assertLessEqual(mine[0][0] - land, 0.25 + 1e-9)
                    self.assertLessEqual(mine[-1][0], land + 3.0 + 1e-9)

    def test_the_vortex_stays_where_its_target_died(self):
        # slot 0 has 200 health: the opening attack and the record kill it.
        # The vortex still stands on its spot, where only slot 1 is within a
        # hex, and slot 1 takes the whole 215 * 0.25 = 53.75 a tick
        _, res = run("draven", fx=self.ONCE, dummy=board(s0=200.0), duration=5.0, pressure=False)
        ticks = events(res, "damage", "vortex")
        self.assertEqual({e[3] for e in ticks}, {1})
        self.assertEqual(len(ticks), 12)
        for e in ticks:
            self.assertAlmostEqual(e[2], 53.75)


class TestEkko(unittest.TestCase):
    def test_the_whack_deals_the_two_star_number(self):
        # MagicDamageCalc1 345 per 100 ability power at 2 stars; through 50
        # magic resist: 345 * 100 / 150 = 230. Mana 120, initial 30.
        _, res = run("ekko", fx=[{"startingMana": 90}], dummy=uniform_board(mr=50.0), duration=1.0,
                     pressure=False)
        hits = events(res, "damage", "whack")
        self.assertEqual([e[3] for e in hits], [0])
        self.assertAlmostEqual(hits[0][2], 230.0)

    def test_a_hit_comes_back_in_sixteen_quarter_second_parts(self):
        # one blow of 300 at 1.0 through 50 armor: 200 taken. RewindPercent
        # 0.3 of it, 60, over RewindOverTime 4 s every RewindTickRate 0.25 s:
        # 16 heals of 60 / 16 = 3.75, from 1.25 to 5.0
        dummy = one_hitter(pre=300.0, period=100.0)
        dummy["slots"][0]["attackStart"] = 1.0
        _, res = run("ekko", dummy=dummy, duration=6.0)
        heals = events(res, "heal", "rewind")
        self.assertEqual([round(e[0], 9) for e in heals], [1.0 + 0.25 * k for k in range(1, 17)])
        for heal in heals:
            self.assertAlmostEqual(heal[2], 3.75)
        self.assertEqual(res["casts"], 0)

    def test_the_cast_heals_what_is_still_to_come_back(self):
        # blows of 300 every second through 50 armor: 200 each, 3.75 back
        # per quarter second each. Mana 30 + 50 = 80, then +5 (attack at
        # 0), +9 (hit at 1: 1% of 300 + 3% of 200), +5 (1.54), +9 (2), +9
        # (3), +5 (attack at 3.08) = 122: the cast starts at 3.08 and lands
        # at 3.33. Paid by then (ticks up to 3.25): 9 parts of the first
        # blow, 5 of the second, 1 of the third; still due 7 + 11 + 15 = 33
        # parts, 33 * 3.75 = 123.75, then HealthCalc1 150.
        _, res = run("ekko", fx=[{"startingMana": 50}], dummy=one_hitter(pre=300.0, period=1.0),
                     duration=3.5)
        land = lands(res)[0]
        self.assertAlmostEqual(land, 2.0 / 0.65 + 0.25)
        rewound = [e for e in events(res, "heal", "rewind") if abs(e[0] - land) < 1e-9]
        self.assertEqual(len(rewound), 1)
        self.assertAlmostEqual(rewound[0][2], 123.75)
        self.assertAlmostEqual(events(res, "heal", "turn back time")[0][2], 150.0)


class TestEvelynn(unittest.TestCase):
    # mana 40, initial 0
    ONCE = [{"startingMana": 40}]

    def test_the_cast_deals_the_two_star_numbers_ignoring_forty_percent_mr(self):
        # MagicDamageCalc1 345 and MagicDamageCalc2 135 at 2 stars; 50 magic
        # resist with MRPercentIgnore 0.4 ignored is 30: 345 * 100 / 130 on
        # the target, 135 * 100 / 130 on slot 1 beside it
        _, res = run("evelynn", fx=self.ONCE, dummy=uniform_board(mr=50.0), duration=1.0,
                     pressure=False)
        self.assertAlmostEqual(events(res, "damage", "villainous")[0][2], 345.0 * 100.0 / 130.0)
        semi = events(res, "damage", "semicircle")
        self.assertEqual([e[3] for e in semi], [1])
        self.assertAlmostEqual(semi[0][2], 135.0 * 100.0 / 130.0)

    def test_the_ignore_applies_after_shred(self):
        # 50 magic resist under the team's 30% Shred is 35; 40% of that
        # ignored leaves 21: 345 * 100 / 121
        spec = spec_for("evelynn", fx=self.ONCE, dummy=uniform_board(mr=50.0), duration=1.0,
                        pressure=False)
        spec["targetDebuffs"] = {"sunder": 0.0, "shred": 0.3}
        _, res = ENGINE.simulate(spec, True)
        self.assertAlmostEqual(events(res, "damage", "villainous")[0][2], 345.0 * 100.0 / 121.0)

    def test_the_semicircle_reaches_one_hex(self):
        # SemiCircleHex 1.5, whole hexes on the board: 1. Clump: slot 1;
        # spread: nobody beside the target.
        for geometry, slots in (("clump", {1}), ("spread", set())):
            with self.subTest(geometry=geometry):
                _, res = run("evelynn", fx=self.ONCE, geometry=geometry, dummy=uniform_board(),
                             duration=1.0, pressure=False)
                self.assertEqual({e[3] for e in events(res, "damage", "semicircle")}, slots)

    def test_attacks_cannot_target_her_while_she_is_enshrouded(self):
        # PassiveDuration 15 s: the dummies' attacks cannot target her
        # (`f.untargetable_by_attacks`), so the blows of 100 every second up
        # to 14 are denied whole; the one at 15 lands in full, 100 * 100 / 150
        # through 50 armor
        _, before = run("evelynn", dummy=one_hitter(pre=100.0, period=1.0), duration=14.9)
        _, after = run("evelynn", dummy=one_hitter(pre=100.0, period=1.0), duration=15.5)
        self.assertEqual(events(before, "take"), [])
        self.assertAlmostEqual(before["denied"], 14 * 100.0)
        self.assertAlmostEqual(before["hpLeft"], 1530.0)
        self.assertEqual([e[0] for e in events(after, "take")], [15.0])
        self.assertAlmostEqual(after["hpLeft"], 1530.0 - 100.0 * 100.0 / 150.0)

    def test_an_attack_during_the_shroud_spends_no_shield(self):
        # A start shield of 5% of her 1530 health (76.5) for 30 s. The blows
        # of 100 (66.67 through 50 armor) during the 15 s shroud are denied,
        # so they reach neither her health nor the shield, and the shield
        # still takes the first blow after it, at 15: she ends at full health.
        fx = [{"shieldAtStart": [0.05, 30.0]}]
        _, res = run("evelynn", fx=fx, dummy=one_hitter(pre=100.0, period=1.0), duration=15.5)
        self.assertEqual(len(events(res, "take")), 1)
        self.assertAlmostEqual(res["hpLeft"], 1530.0)

    def test_abilities_land_at_half_while_she_is_enshrouded(self):
        # 150 magic every second from an ability, through 50 magic resist
        # 100; PassiveDurability is the invertedPercent 0.5, so 50 while
        # enshrouded and 100 from 15 s
        dummy = generic_targets(incoming_dps=150.0, physical_share=0.0, target_hp=10.0 ** 6,
                                target_count=1)
        _, res = run("evelynn", dummy=dummy, duration=17.5)
        takes = events(res, "take")
        self.assertEqual(len(takes), 17)
        for take in takes:
            self.assertAlmostEqual(take[2], 50.0 if take[0] < 15.0 else 100.0)


class TestGalio(unittest.TestCase):
    # mana 120, initial 50
    ONCE = [{"startingMana": 70}]

    def test_shield_and_storm_are_the_two_star_numbers(self):
        # ShieldCalc1: 350 per 100 ability power + 10% of 1980 = 548.
        # MagicDamageCalc1 180 through 50 magic resist: 120, on the current
        # target since no one has hit him yet
        _, res = run("galio", fx=self.ONCE, dummy=uniform_board(mr=50.0), duration=1.0, pressure=False)
        self.assertAlmostEqual(events(res, "shield", "storm shield")[0][2], 548.0)
        hits = events(res, "damage", "storm")
        self.assertEqual([e[3] for e in hits], [0])
        self.assertAlmostEqual(hits[0][2], 120.0)

    def test_the_storm_finds_whoever_has_hurt_him_most(self):
        # four frontliners hit every second, slot 2 for 300 and the rest for
        # 50. Mana 50, +5 an attack every 1 / 0.65 s, + 1.5 per 50 hit and 9
        # per 300 hit (1% pre + 3% post through 50 armor): 50 + 5 + 13.5 +
        # 5 + 13.5 + 13.5 + 5 + 13.5 + 5 = 124 at his attack at 4.62, so the
        # storm lands at 4.87 on slot 2 and stuns it for 1 s: its attack at
        # 5.0 (300, no crit) is denied.
        dummy = one_hitter(pre=50.0, period=1.0, attackers=4)
        dummy["slots"][2]["ad"] = 300.0
        _, res = run("galio", dummy=dummy, duration=5.5)
        hits = events(res, "damage", "storm")
        self.assertEqual([e[3] for e in hits], [2])
        self.assertAlmostEqual(hits[0][0], 3.0 / 0.65 + 0.25)
        self.assertAlmostEqual(res["ccTime"], 1.0)
        self.assertAlmostEqual(res["denied"], 300.0)

    def test_mana_is_locked_while_the_shield_stands(self):
        # cast at 0 with 120 + 5: 5 left over; the shield lands at 0.25 and
        # holds mana until 4.25. Attacks every 1 / 0.65 s: 1.54 and 3.08 are
        # locked, 4.62 gives 5: 5 + 5 = 10
        _, res = run("galio", fx=self.ONCE, dummy=uniform_board(), duration=5.0, pressure=False)
        self.assertAlmostEqual(res["probe"]["mana"], 10.0)


if __name__ == "__main__":
    unittest.main()
