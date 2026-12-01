"""Set 19 drivers of slice c5b: Nunu & Willump, Pyke, Rell, Taliyah, Teemo,
Twisted Fate, Vi, Vladimir, Zeri. Every expected number is written from the
tooltip's card values at 2 stars (`tft/engine/driver-guide.md` section 2
prints them), not read back from the engine."""

import unittest

from tft.sim import load_cast_timing
from tft.tests.helpers19 import (
    ENGINE,
    events,
    one_hitter,
    rows,
    run,
    spec_for,
    uniform_board,
)

FULL = [{"startingMana": 500}]


def damage_at(res, src, t=None):
    """{slot: [amounts]} for one source, at one time when `t` is given."""
    out = {}
    for e in events(res, "damage", src):
        if t is None or abs(e[0] - t) < 1e-9:
            out.setdefault(e[3], []).append(e[2])
    return out


def land_times(res):
    return [e[0] for e in events(res, "land")]


class TestNunu(unittest.TestCase):
    def test_the_ball_hits_the_line_once_a_second(self):
        # MagicDamageCalc1 is 180 per 100 ability power at 2 stars, times
        # (0.3 * 0 stacks + 1); through 50 magic resist: 180 * 100 / 150
        for geometry, slots in (("clump", {0, 1, 2, 3}), ("spread", {0})):
            with self.subTest(geometry=geometry):
                _, res = run("Nunu", dummy=uniform_board(mr=50.0), duration=2.1, pressure=False,
                             geometry=geometry)
                self.assertEqual(res["casts"], 0)
                for t in (1.0, 2.0):
                    hits = damage_at(res, "disco ball", t)
                    self.assertEqual(set(hits), slots)
                    for amounts in hits.values():
                        self.assertEqual(len(amounts), 1)
                        self.assertAlmostEqual(amounts[0], 180 * 100 / 150)
                self.assertEqual(len(events(res, "damage", "disco ball")), 2 * len(slots))

    def test_each_cast_adds_thirty_percent_to_the_ball(self):
        # the cast lands at 0.25: one stack, 180 * (0.3 * 1 + 1)
        _, res = run("Nunu", fx=FULL, dummy=uniform_board(), duration=1.1, pressure=False)
        self.assertEqual(res["castTimes"], [0.0])
        for amounts in damage_at(res, "disco ball", 1.0).values():
            self.assertAlmostEqual(amounts[0], 180 * 1.3)

    def test_mana_regen_is_the_only_mana(self):
        # 20 of 75 at the start and 10 a second: full at 5.5 s. The flat lock
        # holds the bar for a second, then 75 more at 10 a second: 14.0 s.
        _, res = run("Nunu", dummy=uniform_board(), duration=15.0, pressure=False)
        self.assertEqual(len(res["castTimes"]), 2)
        self.assertAlmostEqual(res["castTimes"][0], 5.5)
        self.assertAlmostEqual(res["castTimes"][1], 6.5 + 75 / 10)

    def test_disco_heals_him_each_second(self):
        # 0.8% of 1200 * 1.8 = 2160 max health a second. The hitter's first
        # blow lands at 1.0, after that second's heal, so the first heal is
        # at 2.0.
        _, res = run("Nunu", dummy=one_hitter(200.0), duration=2.1, pressure=True)
        heals = events(res, "heal", "disco")
        self.assertEqual(len(heals), 1)
        self.assertAlmostEqual(heals[0][0], 2.0)
        self.assertAlmostEqual(heals[0][2], 0.008 * 2160)

    def test_disco_fever_after_six_casts(self):
        # A cast every 1.25 s with a huge regen: the sixth lands at 6.5, then
        # attacks come at 0.5 * (1 + 1.25) a second instead of 0.5.
        spec = spec_for("Nunu", fx=FULL, dummy=uniform_board(), duration=12.0, pressure=False)
        rows(spec, ManaRegen=300.0)
        _, res = ENGINE.simulate(spec, True)
        self.assertAlmostEqual(res["castTimes"][5], 6.25)
        attacks = [e[0] for e in events(res, "attack")]
        self.assertAlmostEqual(attacks[1] - attacks[0], 1 / 0.5)
        self.assertAlmostEqual(attacks[-1] - attacks[-2], 1 / (0.5 * 2.25))


class TestPyke(unittest.TestCase):
    def test_the_cast_hits_the_target_and_the_x(self):
        # PhysicalDamageCalc1 470 and PhysicalDamageCalc2 135 at 2 stars at
        # base attack damage; through 50 armor: * 100 / 150
        for geometry, x in (("clump", {1, 2, 3}), ("spread", set())):
            with self.subTest(geometry=geometry):
                _, res = run("Pyke", fx=FULL, dummy=uniform_board(armor=50.0), duration=0.6,
                             pressure=False, geometry=geometry)
                land = land_times(res)[0]
                self.assertEqual(damage_at(res, "ability", land), {0: [470 * 100 / 150]})
                hits = damage_at(res, "x shape", land)
                self.assertEqual(set(hits), x)
                for amounts in hits.values():
                    self.assertAlmostEqual(amounts[0], 135 * 100 / 150)

    def test_the_cast_executes_what_it_leaves_under_ten_percent(self):
        # GenericCalc1 is 0.08 + 0.02 per 100 ability power: 10%. The X
        # leaves 145 - 135 = 10 < 14.5 on slots 1 to 3; the backline is not
        # struck and stays.
        board = uniform_board(hp=145.0)
        board["slots"][0] = dict(board["slots"][0], hp=10 ** 6)
        _, res = run("Pyke", fx=FULL, dummy=board, duration=0.6, pressure=False)
        executed = {e[3] for e in events(res, "kill") if e[4] == "execute"}
        self.assertEqual(executed, {1, 2, 3})
        self.assertEqual(res["left"][4], 145.0)
        self.assertEqual(res["left"][5], 145.0)

    def test_an_enemy_under_the_threshold_draws_a_free_cast(self):
        # His first attack, 105 * 1.1 = 115.5, leaves slot 0 at 4.5 of 120:
        # under 10%, so he casts on it at once, with the X around it, and
        # without spending the bar.
        board = uniform_board(hp=2000.0)
        board["slots"][0] = dict(board["slots"][0], hp=120.0)
        for geometry, x in (("clump", {1, 2, 3}), ("spread", set())):
            with self.subTest(geometry=geometry):
                _, res = run("Pyke", dummy=board, duration=0.5, pressure=False, geometry=geometry)
                self.assertEqual(res["casts"], 0)
                self.assertEqual([(e[0], e[3]) for e in events(res, "kill")], [(0.0, 0)])
                self.assertAlmostEqual(damage_at(res, "passive", 0.0)[0][0], 120 - 115.5)
                hits = damage_at(res, "x shape", 0.0)
                self.assertEqual(set(hits), x)
                for amounts in hits.values():
                    self.assertAlmostEqual(amounts[0], 135.0)


class TestRell(unittest.TestCase):
    def test_rhythm_blaster_shields_and_three_speakers_blast_each_second(self):
        # ShieldCalc1 800 at 2 stars. MagicDamageCalc1 is 1.2 * (65 armor +
        # 65 magic resist) = 156 a wave, three speakers a second for 4 s from
        # the landing at 0.25.
        for geometry, line in (("clump", {0, 1, 2, 3}), ("spread", {0})):
            with self.subTest(geometry=geometry):
                _, res = run("Rell", fx=FULL, dummy=uniform_board(), duration=4.5, pressure=False,
                             geometry=geometry)
                self.assertEqual(land_times(res), [0.25])
                shields = events(res, "shield", "rhythm blaster")
                self.assertEqual([(e[0], e[2]) for e in shields], [(0.25, 800.0)])
                waves = sorted({e[0] for e in events(res, "damage", "speakers")})
                self.assertEqual(waves, [1.25, 2.25, 3.25, 4.25])
                for t in waves:
                    hits = damage_at(res, "speakers", t)
                    self.assertEqual(set(hits), line)
                    self.assertEqual([len(a) for a in hits.values()], [3] * len(line))
                    for amounts in hits.values():
                        for amount in amounts:
                            self.assertAlmostEqual(amount, 1.2 * (65 + 65))

    def test_the_mana_lock_lasts_the_four_seconds_of_the_effect(self):
        # 100 + 5 at the first attack: 5 carried over. The lock runs from the
        # landing at 0.25 to 4.25, so the attacks at 1.43 and 2.86 add nothing.
        _, res = run("Rell", fx=FULL, dummy=uniform_board(), duration=4.2, pressure=False)
        self.assertAlmostEqual(res["probe"]["lockUntil"], 0.25 + 4)
        self.assertAlmostEqual(res["probe"]["mana"], 5.0)

    def mounted(self, duration):
        # One blow of 2200 * 100 / 165 = 1333.33 at 10 s takes her from 2520
        # to 1186.67, under half: she mounts.
        board = one_hitter(2200.0, period=10.0)
        board["slots"] = [dict(s, armor=0.0, mr=0.0) for s in board["slots"]]
        return run("Rell", dummy=board, duration=duration, pressure=True)[1]

    def test_beat_master_mounts_at_half_health_and_heals_to_full(self):
        res = self.mounted(12.0)
        heals = events(res, "heal", "mount up")
        # 1.5 s of ticks from 10.0: six equal shares of the missing 1333.33
        self.assertEqual([e[0] for e in heals], [10.25, 10.5, 10.75, 11.0, 11.25, 11.5])
        for e in heals:
            self.assertAlmostEqual(e[2], 2200 * 100 / 165 / 6)
        self.assertAlmostEqual(heals[-1][5], 2520.0)

    def test_mounted_she_casts_metal_pony_club_on_a_smaller_bar(self):
        # 40 + 5 * 7 attacks = 75 before the blow; the blow's tank mana is
        # capped at 42.5 and the attack at 10.0 adds 5: 122.5. Her bar is
        # 100 - 45 = 55, so she casts at 10.0 and again with the 55 carried.
        # MagicDamageCalc3 is 1.2 * 156 on the target; MagicDamageCalc2,
        # 1.8 * 156, is split among slots 0, 1, 2 and 4, two hexes around it.
        res = self.mounted(11.0)
        self.assertEqual(res["castTimes"], [10.0, 10.25])
        self.assertEqual(events(res, "cast")[0][2], 122.5)
        self.assertEqual(events(res, "shield", "rhythm blaster"), [])
        land = land_times(res)[0]
        self.assertAlmostEqual(damage_at(res, "pony slam", land)[0][0], 1.2 * 156)
        split = damage_at(res, "pony split", land)
        self.assertEqual(set(split), {0, 1, 2, 4})
        for amounts in split.values():
            self.assertAlmostEqual(amounts[0], 1.8 * 156 / 4)

    def test_a_cast_begun_unmounted_lands_as_rhythm_blaster(self):
        # On her timeline the cast begins at 0.03 and lands 0.93 later; the
        # 1333.33 blow at 0.5 mounts her in between.
        board = one_hitter(2200.0, period=0.5)
        board["slots"] = [dict(s, armor=0.0, mr=0.0) for s in board["slots"]]
        _, res = run("Rell", fx=FULL, dummy=board, duration=1.2, pressure=True, timed=True)
        self.assertLess(events(res, "take")[0][5], 2520 / 2)
        self.assertLess(events(res, "take")[0][0], land_times(res)[0])
        self.assertEqual([e[2] for e in events(res, "shield", "rhythm blaster")], [800.0])
        self.assertEqual(events(res, "damage", "pony slam"), [])

    def test_every_third_mounted_attack_adds_the_line(self):
        # Trait_LineDamagePercentArmorMR_Level2 is 1.05 at 2 stars: 1.05 *
        # 130 = 136.5 on the line. Mounted attacks: 10.0, 11.43, 12.86.
        res = self.mounted(14.0)
        lines = events(res, "damage", "beat master")
        self.assertEqual({e[3] for e in lines}, {0, 1, 2, 3})
        self.assertEqual(len({e[0] for e in lines}), 1)
        self.assertAlmostEqual(lines[0][0], 10.0 + 2 / 0.7)
        for e in lines:
            self.assertAlmostEqual(e[2], 1.05 * 130)


class TestTaliyah(unittest.TestCase):
    def test_three_rocks_at_the_target(self):
        # MagicDamageCalc2 300 at 2 stars, three rocks; through 50 magic
        # resist: 300 * 100 / 150 each
        _, res = run("Taliyah", fx=FULL, dummy=uniform_board(mr=50.0), duration=0.5,
                     pressure=False)
        self.assertEqual(damage_at(res, "rocks"), {0: [200.0, 200.0, 200.0]})

    def test_every_third_cast_surfs_the_line(self):
        # MagicDamageCalc1 240 + GenericCalc1 4% of 10000 max health = 640
        # on the line, and a 0.5 s knock-up on each enemy it leaves standing
        for geometry, line in (("clump", {0, 1, 2, 3}), ("spread", {0})):
            with self.subTest(geometry=geometry):
                _, res = run("Taliyah", fx=FULL, dummy=uniform_board(hp=10000.0), duration=14.0,
                             pressure=False, geometry=geometry)
                lands = land_times(res)
                self.assertEqual(len(lands), 3)
                for t in lands[:2]:
                    self.assertEqual(damage_at(res, "rocks", t), {0: [300.0] * 3})
                self.assertEqual(damage_at(res, "surf", lands[2]), {d: [640.0] for d in line})
                self.assertEqual(damage_at(res, "rocks", lands[2]), {})
                self.assertAlmostEqual(res["ccTime"], 0.5 * len(line))


class TestTeemo(unittest.TestCase):
    def test_an_attack_applies_viral(self):
        # MagicDamageCalc1 130 at 2 stars over 15 s: 130 / 15 a second, paid
        # a quarter second at a time; through 50 magic resist * 100 / 150.
        # The second attack is at 1.25.
        _, res = run("Teemo", dummy=uniform_board(mr=50.0), duration=1.1, pressure=False)
        ticks = events(res, "damage", "viral")
        self.assertEqual([e[0] for e in ticks], [0.25, 0.5, 0.75, 1.0])
        for e in ticks:
            self.assertAlmostEqual(e[2], 130 / 15 * 0.25 * 100 / 150)

    def test_the_mushroom_falls_off_per_hex_within_three(self):
        # MagicDamageCalc3 725 at 2 stars, 20% less per hex from the target
        cases = (("clump", {0: 725, 1: 580, 2: 435, 3: 290, 4: 435}),
                 ("spread", {0: 725, 1: 435, 4: 290}))
        for geometry, expected in cases:
            with self.subTest(geometry=geometry):
                _, res = run("Teemo", fx=FULL, dummy=uniform_board(), duration=0.3,
                             pressure=False, geometry=geometry)
                hits = damage_at(res, "mushroom", land_times(res)[0])
                self.assertEqual(set(hits), set(expected))
                for slot, amount in expected.items():
                    self.assertAlmostEqual(hits[slot][0], amount)

    def test_an_infected_enemy_dies_into_a_zombie(self):
        # Slot 0 (500 health, infected by the attack and the mushroom) dies
        # to the mushroom. In the clump the mushroom infected slots 0 to 4,
        # so the zombie seeks slot 5 and explodes there: MagicDamageCalc2 105
        # to it and anyone adjacent (nobody), then infects it.
        board = uniform_board()
        board["slots"][0] = dict(board["slots"][0], hp=500.0)
        _, res = run("Teemo", fx=FULL, dummy=board, duration=0.6, pressure=False)
        self.assertEqual(damage_at(res, "zombie"), {5: [105.0]})
        self.assertEqual({e[3] for e in events(res, "damage", "viral") if e[0] == 0.5},
                         {1, 2, 3, 4, 5})

    def test_an_uninfected_kill_makes_no_zombie(self):
        # the first attack, 82.5 * 1.1, kills a 50 health slot 0 before Viral
        board = uniform_board()
        board["slots"][0] = dict(board["slots"][0], hp=50.0)
        _, res = run("Teemo", dummy=board, duration=0.6, pressure=False)
        self.assertEqual(events(res, "kill")[0][3], 0)
        self.assertEqual(events(res, "damage", "zombie"), [])


class TestTwistedFate(unittest.TestCase):
    def test_the_timing_file_carries_the_empowered_attack_correction(self):
        # cast-timing.json corrects TFTraits' entry (no lock rule) to
        # empoweredAttacks and records why under `_corrections`, so a
        # re-transcription does not silently undo it (guide, section 3)
        timing = load_cast_timing(19)
        self.assertEqual(timing["units"]["DA_TwistedFate19"]["base"]["lockRule"], "empoweredAttacks")
        self.assertIn(("DA_TwistedFate19", "empoweredAttacks"),
                      [(c["unit"], c["corrected"]) for c in timing["_corrections"]])

    def test_five_cards_at_double_speed(self):
        # MagicDamageCalc2 165 to the target, MagicDamageCalc1 45 to the two
        # nearest others; AttackSpeedCalc1 +100%: 0.8 becomes 1.6 attacks a
        # second. The opening attack at 0 fills the bar and the cast starts
        # at once (no cast animation on file); the speed goes on as it
        # starts (Set 19's empowered-attack rule), so the first card is the
        # attack due 1 / 1.6 = 0.625 later. (Before that rule the speed went
        # on when the cast landed, after the engine had timed that attack at
        # 0.8, and the first card came at 1.25.)
        for geometry in ("clump", "spread"):
            with self.subTest(geometry=geometry):
                _, res = run("Twisted Fate", fx=FULL, dummy=uniform_board(), duration=5.5,
                             pressure=False, geometry=geometry)
                cards = events(res, "damage", "cards")
                times = [(k + 1) / 1.6 for k in range(5)]
                self.assertEqual(len(cards), 5)
                for e, t in zip(cards, times):
                    self.assertAlmostEqual(e[0], t)
                    self.assertEqual((e[2], e[3]), (165.0, 0))
                    self.assertEqual(damage_at(res, "card splash", e[0]), {1: [45.0], 2: [45.0]})
                autos = [e[0] for e in events(res, "damage", "auto")]
                self.assertEqual(len(autos), 2)
                self.assertAlmostEqual(autos[1], times[-1] + 1 / 0.8)

    def test_no_mana_until_the_last_card(self):
        # 50 + 10 at the first attack: 10 carried. The cards (the last at
        # 5 / 1.6 = 3.125) grant nothing; from there the plain attacks at
        # 4.375, 5.625, 6.875 and 8.125 fill the bar again.
        _, res = run("Twisted Fate", fx=FULL, dummy=uniform_board(), duration=10.0,
                     pressure=False)
        self.assertEqual(len(res["castTimes"]), 2)
        self.assertAlmostEqual(res["castTimes"][1], 5 / 1.6 + 4 / 0.8)


class TestVi(unittest.TestCase):
    def test_shields_and_five_slams(self):
        # ShieldCalc1 400 and two ally shields of ShieldCalc2 165 at 2 stars.
        # PhysicalDamageCalc1 200 on the target five times, PhysicalDamageCalc2
        # 55 on everyone else within 2 hexes of it; through 50 armor * 100 / 150.
        for geometry, splash in (("clump", {1, 2, 4}), ("spread", {1})):
            with self.subTest(geometry=geometry):
                _, res = run("Vi", fx=FULL, dummy=uniform_board(armor=50.0), duration=0.6,
                             pressure=False, geometry=geometry)
                land = land_times(res)[0]
                self.assertEqual([e[2] for e in events(res, "shield", "shield")], [400.0])
                self.assertAlmostEqual(res["allyShield"], 2 * 165)
                slams = damage_at(res, "slams", land)
                self.assertEqual(set(slams), {0})
                self.assertEqual(len(slams[0]), 5)
                for amount in slams[0]:
                    self.assertAlmostEqual(amount, 200 * 100 / 150)
                hits = damage_at(res, "slam splash", land)
                self.assertEqual(set(hits), splash)
                for amounts in hits.values():
                    self.assertEqual(len(amounts), 5)
                    for amount in amounts:
                        self.assertAlmostEqual(amount, 55 * 100 / 150)

    def test_mana_is_locked_while_the_shield_holds(self):
        # Unbroken: the 2 s shield from the landing at 0.25 holds the bar to
        # 2.25. A 1000 blow (606 through 65 armor) at 1.0 breaks the 400
        # shield and releases it then.
        _, res = run("Vi", fx=FULL, dummy=uniform_board(), duration=1.1, pressure=False)
        self.assertAlmostEqual(res["probe"]["lockUntil"], 2.25)
        _, res = run("Vi", fx=FULL, dummy=one_hitter(1000.0), duration=1.1, pressure=True)
        self.assertAlmostEqual(res["probe"]["lockUntil"], 1.0)


class TestVladimir(unittest.TestCase):
    def test_the_phantom_hits_the_three_nearest(self):
        # MagicDamageCalc1 165 at 2 stars; through 50 magic resist * 100 / 150
        for geometry in ("clump", "spread"):
            with self.subTest(geometry=geometry):
                _, res = run("Vladimir", fx=FULL, dummy=uniform_board(mr=50.0), duration=0.6,
                             pressure=False, geometry=geometry)
                hits = damage_at(res, "phantom", land_times(res)[0])
                self.assertEqual(hits, {d: [110.0] for d in (0, 1, 2)})

    def test_every_fifth_cast_drops_the_chandelier(self):
        # MagicDamageCalc2 640 at 2 stars, 10% less per hex from the target
        cases = (("clump", {0: 640, 1: 576, 2: 512, 3: 448, 4: 512, 5: 384}),
                 ("spread", {0: 640, 1: 512, 2: 384, 3: 256, 4: 448, 5: 192}))
        for geometry, expected in cases:
            with self.subTest(geometry=geometry):
                _, res = run("Vladimir", dummy=uniform_board(), duration=30.0, pressure=False,
                             geometry=geometry)
                lands = land_times(res)
                self.assertGreaterEqual(len(lands), 5)
                chandelier = events(res, "damage", "chandelier")
                self.assertEqual({e[0] for e in chandelier}, {lands[4]})
                hits = damage_at(res, "chandelier")
                self.assertEqual(set(hits), set(expected))
                for slot, amount in expected.items():
                    self.assertAlmostEqual(hits[slot][0], amount)

    def test_omnivamp_from_the_start(self):
        sheet, _ = run("Vladimir", dummy=uniform_board(), duration=0.5, pressure=False)
        self.assertAlmostEqual(sheet["omnivamp"], 0.3)


class TestZeri(unittest.TestCase):
    def test_six_lasers_through_the_line_ignore_forty_percent_armor(self):
        # PhysicalDamageCalc1 is 190 (attack damage) + 45 (ability power) at
        # 2 stars; Goth's first attack has added 8% attack damage, so 190 *
        # 1.08 + 45. Through 100 armor, 40% ignored: * 100 / 160.
        for geometry, line in (("clump", {0, 1, 2, 3}), ("spread", {0})):
            with self.subTest(geometry=geometry):
                _, res = run("Zeri", fx=FULL, dummy=uniform_board(armor=100.0), duration=0.5,
                             pressure=False, geometry=geometry)
                hits = damage_at(res, "lasers", land_times(res)[0])
                self.assertEqual(set(hits), line)
                for amounts in hits.values():
                    self.assertEqual(len(amounts), 6)
                    for amount in amounts:
                        self.assertAlmostEqual(amount, (190 * 1.08 + 45) * 100 / 160)

    def test_goth_steals_attack_damage_on_her_first_hit(self):
        # 90 * 1.1 = 99 through 100 armor, then (90 * 1.08) * 1.1 through the
        # full armor again: the lasers' penetration is theirs alone.
        _, res = run("Zeri", fx=FULL, dummy=uniform_board(armor=100.0), duration=1.3,
                     pressure=False)
        autos = [e[2] for e in events(res, "damage", "auto")]
        self.assertAlmostEqual(autos[0], 99 * 100 / 200)
        self.assertAlmostEqual(autos[1], 90 * 1.08 * 1.1 * 100 / 200)
        # and the enemy hits back 8% weaker: 100 * 0.92 through her 45 armor
        _, res = run("Zeri", dummy=one_hitter(100.0), duration=1.1, pressure=True)
        self.assertAlmostEqual(events(res, "take")[0][2], 92 * 100 / 145)


class TestViEdm(unittest.TestCase):
    def test_the_upgrade_slams_once_more_and_heals_from_the_damage(self):
        # EDM (2): BoardSlamsTotal 5 + EDMExtraSlams 1 slams, each
        # PhysicalDamageCalc1 200 on the target and PhysicalDamageCalc2 55 on
        # slots 1, 2 and 4 (within 2 hexes, packed), no armor: 6 x 365 = 2190;
        # then she heals EDMUpgradeHealPercent 0.15 of it, 328.5. A blow of
        # 1000 at 0.1 (606.06 through her 65 armor) leaves room for the heal.
        dummy = one_hitter(pre=1000.0, period=100.0)
        dummy["slots"][0]["attackStart"] = 0.1
        for s in dummy["slots"]:
            s["armor"] = s["mr"] = 0.0
        _, bare = run("vi", fx=FULL, dummy=dummy, duration=0.5)
        _, edm = run("vi", fx=FULL, traits=[("DA_EDM19", 1)], dummy=dummy, duration=0.5)
        self.assertEqual(len(events(bare, "damage", "slams")), 5)
        self.assertEqual(events(bare, "heal", "edm heal"), [])
        slams = events(edm, "damage", "slams")
        self.assertEqual([e[2] for e in slams], [200.0] * 6)
        self.assertEqual(len(events(edm, "damage", "slam splash")), 6 * 3)
        heals = events(edm, "heal", "edm heal")
        self.assertEqual(len(heals), 1)
        self.assertAlmostEqual(heals[0][2], 0.15 * 6 * (200 + 3 * 55))


class TestVladimirCaptivate(unittest.TestCase):
    def captivated(self, res):
        return [(e[0], e[3], e[2]) for e in events(res, "captivate")]

    def test_the_cast_captivates_the_three_it_strikes(self):
        # NumEnemiesMainCast 3 nearest (slots 0, 1, 2) for CaptivateSpellDuration 3
        _, res = run("vladimir", fx=FULL, dummy=uniform_board(), duration=0.5, pressure=False)
        self.assertEqual(self.captivated(res), [(0.25, d, 3.0) for d in (0, 1, 2)])

    def test_debuffed_enemies_are_captivated_from_the_start(self):
        # a production board's team Sunder and Shred sit on every enemy: all six
        # are Captivated at combat start for CaptivateDuration 60
        board = dict(uniform_board(), targetDebuffs={"sunder": 0.3, "shred": 0.3})
        _, res = run("vladimir", dummy=board, duration=0.5, pressure=False)
        self.assertEqual(self.captivated(res), [(0.0, d, 60.0) for d in range(6)])

    def test_a_debuff_that_lands_later_captivates_at_the_next_tick(self):
        # an item's Sunder on his attack at 0 marks slot 0; the tick at 0.25
        # finds it debuffed. The bench's board has no debuffs of its own.
        _, res = run("vladimir", fx=[{"sunderOnHit": [0.2, 5.0]}], dummy=uniform_board(), duration=1.0,
                     pressure=False)
        self.assertEqual(self.captivated(res), [(0.25, 0, 60.0)])
        _, res = run("vladimir", dummy=uniform_board(), duration=1.0, pressure=False)
        self.assertEqual(self.captivated(res), [])


class TestTaliyahEncore(unittest.TestCase):
    EVERY_ATTACK = [{"startingMana": 500}, {"stats": [["manaPerAttack", 500]]}]

    def test_an_extra_rock_on_the_rock_casts_only(self):
        # MagicDamageCalc2 300 a rock, three a cast; Encore (2) adds one at 25%,
        # 75. The third cast is the surf, which throws no rock and gets none.
        _, res = run("taliyah", fx=self.EVERY_ATTACK, traits=[("DA_Encore19", 1)], dummy=uniform_board(),
                     duration=2.0, pressure=False)
        lands = [e[0] for e in events(res, "land")]
        self.assertEqual(len(lands), 4)
        encore = events(res, "damage", "encore")
        self.assertEqual([(e[0], e[3]) for e in encore], [(lands[0], 0), (lands[1], 0), (lands[3], 0)])
        for e in encore:
            self.assertAlmostEqual(e[2], 75.0)
        self.assertEqual({e[0] for e in events(res, "damage", "surf")}, {lands[2]})
        _, res = run("taliyah", fx=self.EVERY_ATTACK, dummy=uniform_board(), duration=2.0, pressure=False)
        self.assertEqual(events(res, "damage", "encore"), [])


if __name__ == "__main__":
    unittest.main()
