"""Set 19 slice c4c: Wukong, Xayah, Yasuo, Yone, Yorick, Yuumi and Zac.

Every expected number is written from the unit's 19.1 card values at 2
stars (rows and calcs as `kit()` shows them), with the arithmetic in a
comment. Times come from the trace only where the test is about a shape
(when a hit lands relative to the cast), never the damage itself.
"""

import copy
import unittest

from tft.tests.helpers19 import (
    ENGINE,
    carry_result,
    events,
    fixture,
    flat,
    generic_targets,
    one_hitter,
    rows,
    run,
    spec_for,
    uniform_board,
)

FULL = [{"startingMana": 500}]


def puncher(pre, period=100.0, attackers=1):
    """Unkillable dummies without resists; the first `attackers` hit for
    `pre` physical damage (no crit) at t=0 and every `period` seconds after."""
    board = one_hitter(pre, period, attackers)
    for slot in board["slots"]:
        slot.update(armor=0.0, mr=0.0)
    for slot in board["slots"][:attackers]:
        slot["attackStart"] = 0.0
    return board


def hit_slots(res, src, at=None):
    return {e[3] for e in events(res, "damage", src) if at is None or abs(e[0] - at) < 1e-9}


def lands(res):
    return [e[0] for e in events(res, "land")]


def casts(res):
    return [e[0] for e in events(res, "cast")]


class TestWukong(unittest.TestCase):
    def test_heal_is_the_card_formula(self):
        # HealthCalc1 at 2 stars: 450 per 100 AP + 8% of 2430 max health = 450 + 194.4.
        # The 3000 hit at t=0 takes 3000 * 100 / 165 = 1818 first, so nothing caps it.
        _, res = run("wukong", fx=FULL, dummy=puncher(3000), duration=1.0)
        heals = events(res, "heal", "tricksters")
        self.assertEqual(len(heals), 1)
        self.assertAlmostEqual(heals[0][2], 644.4)

    def test_clones_reach_two_hexes(self):
        # PhysicalDamageCalc1 at 2 stars: 45 at base attack damage, through no armor.
        for geometry, slots in (("clump", {0, 1, 2, 4}), ("spread", {0, 1})):
            _, res = run("wukong", fx=FULL, geometry=geometry, dummy=uniform_board(),
                         duration=1.0, pressure=False)
            hits = events(res, "damage", "clones")
            self.assertEqual({e[3] for e in hits}, slots, geometry)
            self.assertEqual(len(hits), len(slots), "one clone pass per enemy")
            for e in hits:
                self.assertAlmostEqual(e[2], 45.0)

    def test_clones_steal_before_they_strike(self):
        # 50 armor less the 5 stolen: 45 * 100 / (100 + 45)
        _, res = run("wukong", fx=FULL, dummy=uniform_board(armor=50.0), duration=1.0,
                     pressure=False)
        for e in events(res, "damage", "clones"):
            self.assertAlmostEqual(e[2], 45 * 100 / 145)

    def test_wukong_keeps_what_the_clones_stole(self):
        # Slot 0 punches for 1000 physical, slot 1 casts 1000 magic, each once a
        # second from t=0 (slot 1 from t=1). The cast lands at 0.25 and steals 5
        # armor and 5 magic resist from each enemy in reach: four in the clump,
        # two spread out. Wukong has 65 of each.
        for geometry, passed in (("clump", 4), ("spread", 2)):
            board = puncher(1000, period=1.0)
            board["slots"][1].update(ad=0.0, ability=1000.0, physicalShare=0.0,
                                     castInterval=1.0, castStart=1.0)
            _, res = run("wukong", fx=FULL, geometry=geometry, dummy=board, duration=1.5)
            first = [e for e in events(res, "take") if e[0] == 0.0]
            self.assertAlmostEqual(first[0][2], 1000 * 100 / 165)
            later = {e[3]: e[2] for e in events(res, "take") if abs(e[0] - 1.0) < 1e-9}
            stolen = 5 * passed
            self.assertAlmostEqual(later[0], 1000 * 100 / (165 + stolen), msg=geometry)
            self.assertAlmostEqual(later[1], 1000 * 100 / (165 + stolen), msg=geometry)


class TestXayah(unittest.TestCase):
    def test_each_feather_lands_through_the_strips_before_it(self):
        # PhysicalDamageCalc1 at 2 stars: 35 at base attack damage + 5 per 100 AP = 40.
        # NumFeathers 30, each strips 1 armor after it hits: the k-th (from 0)
        # meets 50 - k armor.
        _, res = run("xayah", fx=FULL, dummy=uniform_board(armor=50.0), duration=1.0)
        hits = events(res, "damage", "feathers")
        self.assertEqual(len(hits), 30)
        self.assertEqual({e[3] for e in hits}, {0})
        self.assertAlmostEqual(hits[0][2], 40 * 100 / 150)
        self.assertAlmostEqual(hits[1][2], 40 * 100 / 149)
        self.assertAlmostEqual(hits[29][2], 40 * 100 / 121)

    def test_feathers_spread_over_the_cast_window(self):
        # Timeline: a 2.12 s window, the effect at 0.25 s. 30 feathers from the
        # effect on, (2.12 - 0.25) / 30 apart.
        _, res = run("xayah", fx=FULL, dummy=uniform_board(), duration=3.0, timed=True)
        start = casts(res)[0]
        times = [e[0] for e in events(res, "damage", "feathers")]
        self.assertEqual(len(times), 30)
        gap = (2.12 - 0.25) / 30
        for k, t in enumerate(times):
            self.assertAlmostEqual(t, start + 0.25 + k * gap)
        self.assertLess(times[-1], start + 2.12)

    def test_untimed_volley_lands_at_once(self):
        _, res = run("xayah", fx=FULL, dummy=uniform_board(), duration=1.0)
        self.assertEqual({e[0] for e in events(res, "damage", "feathers")}, {lands(res)[0]})

    def test_the_volley_moves_on_when_the_target_dies(self):
        # Ten a feather against 25 health: three feathers each for the first two.
        spec = fixture("xayah", hp=(25, 25, 10000))
        flat(spec, "PhysicalDamageCalc1", 10)
        res = carry_result(spec)
        order = [e[3] for e in events(res, "damage", "feathers")]
        self.assertEqual(order, [0, 0, 0, 1, 1, 1] + [2] * 24)


class TestYasuo(unittest.TestCase):
    def test_thrust_number_and_line(self):
        # PhysicalDamageCalc1 at 2 stars: 270 at base attack damage; 50 armor:
        # 270 * 100 / 150. SlashHexLength 2: two enemies packed, one spread out.
        for geometry, slots in (("clump", {0, 1}), ("spread", {0})):
            _, res = run("yasuo", fx=FULL, geometry=geometry, dummy=uniform_board(armor=50.0),
                         duration=0.3, pressure=False)
            first = lands(res)[0]
            hits = [e for e in events(res, "damage", "thrust") if e[0] == first]
            self.assertEqual({e[3] for e in hits}, slots, geometry)
            for e in hits:
                self.assertAlmostEqual(e[2], 270 * 100 / 150)

    def test_a_backline_target_is_still_in_its_own_line(self):
        # Only a backliner left standing: the line goes through it.
        board = uniform_board()
        for slot in board["slots"][:4]:
            slot["hp"] = 1
        _, res = run("yasuo", fx=FULL, dummy=board, duration=12.0, pressure=False)
        self.assertIn(4, hit_slots(res, "thrust"))

    def test_every_third_cast_knocks_up_then_slams(self):
        # Knock-up: PhysicalDamageCalc2, 600 at 2 stars, on the target, for 1 s
        # (UltKnockupDuration); the slam when it ends, PhysicalDamageCalc3 =
        # 270 (AD) + 45 (AP) = 315, within 1 hex of the target.
        for geometry, slammed in (("clump", {0, 1}), ("spread", {0})):
            _, res = run("yasuo", fx=FULL, geometry=geometry, dummy=uniform_board(),
                         duration=25.0, pressure=False)
            landed = lands(res)
            self.assertGreaterEqual(len(landed), 6)
            lifts = events(res, "damage", "last breath")
            self.assertEqual([e[0] for e in lifts], [landed[2], landed[5]])
            for e in lifts:
                self.assertEqual(e[3], 0)
                self.assertAlmostEqual(e[2], 600.0)
            slams = events(res, "damage", "slam")
            self.assertEqual({e[0] for e in slams}, {landed[2] + 1.0, landed[5] + 1.0})
            self.assertEqual(hit_slots(res, "slam", landed[2] + 1.0), slammed, geometry)
            for e in slams:
                self.assertAlmostEqual(e[2], 315.0)
            # one second of knock-up per third cast, on the target alone
            self.assertAlmostEqual(res["ccTime"], 2.0)

    def test_the_knock_up_denies_the_targets_attacks(self):
        # Slot 0 punches once a second; the third cast lifts it for a second.
        board = puncher(10, period=0.25)
        _, res = run("yasuo", fx=FULL, dummy=board, duration=8.0)
        third = lands(res)[2]
        taken = [e[0] for e in events(res, "take") if e[3] == 0]
        self.assertFalse([t for t in taken if third < t < third + 1.0 - 1e-9])
        self.assertGreater(res["denied"], 0.0)


class TestYone(unittest.TestCase):
    def test_strikes_split_half_on_the_target(self):
        # NumSpirits 10, half on the target; PhysicalDamageCalc1 = 60 at 2 stars.
        # The other five split over up to two enemies within 2 hexes: 2.5 each,
        # two whole strikes and a half one. Then the slash: 280 on the target.
        for geometry, others in (("clump", [1, 2]), ("spread", [1])):
            _, res = run("yone", fx=FULL, geometry=geometry, dummy=uniform_board(),
                         duration=0.3, pressure=False)
            hits = events(res, "damage", "spirits")
            on = {}
            for e in hits:
                on.setdefault(e[3], []).append(round(e[2], 9))
            self.assertEqual(on[0], [60.0] * 5, geometry)
            self.assertEqual(sorted(on), [0] + others, geometry)
            each = 5 / len(others)
            for d in others:
                self.assertAlmostEqual(sum(on[d]), 60.0 * each)
            slash = events(res, "damage", "slash")
            self.assertEqual([(e[3], round(e[2], 9)) for e in slash], [(0, 280.0)])

    def test_alone_the_target_takes_every_strike(self):
        board = generic_targets(target_count=1, target_armor=0.0, target_hp=10 ** 6)
        _, res = run("yone", fx=FULL, dummy=board, duration=0.3, pressure=False)
        hits = events(res, "damage", "spirits")
        self.assertEqual([e[3] for e in hits], [0] * 10)
        self.assertAlmostEqual(sum(e[2] for e in hits), 600.0)

    def test_ability_power_takes_over_when_it_is_higher(self):
        # 100 bonus AP: 200 AP against base attack damage, so the magic twins win:
        # strike 60 * 2, slash 280 * 2, attacks 87 * 2 (times the crit expected
        # value, 1 + 0.25 * 0.4), all still physical (no armor here).
        _, res = run("yone", fx=FULL + [{"adds": [["ap", 100.0]]}], dummy=uniform_board(),
                     duration=0.3, pressure=False)
        self.assertAlmostEqual(events(res, "damage", "spirits")[0][2], 120.0)
        self.assertAlmostEqual(events(res, "damage", "slash")[0][2], 560.0)
        self.assertAlmostEqual(events(res, "damage", "auto")[0][2], 174.0 * 1.1)
        # and the damage is physical: 50 armor, 50 magic resist would both read 2/3,
        # so make them differ
        _, res = run("yone", fx=FULL + [{"adds": [["ap", 100.0]]}],
                     dummy=uniform_board(armor=100.0, mr=0.0), duration=0.3, pressure=False)
        self.assertAlmostEqual(events(res, "damage", "slash")[0][2], 560.0 * 100 / 200)

    def test_attack_damage_side_at_base_stats(self):
        # At base stats both sides are equal: attacks 87 * 1.1, strikes 60.
        _, res = run("yone", fx=FULL, dummy=uniform_board(), duration=0.3, pressure=False)
        self.assertAlmostEqual(events(res, "damage", "auto")[0][2], 87.0 * 1.1)
        self.assertAlmostEqual(events(res, "damage", "spirits")[0][2], 60.0)


class TestYorick(unittest.TestCase):
    def test_untimed_solo_heals_and_plays_the_note_at_once(self):
        # HealthCalc1 at 2 stars: 565 per 100 AP + 8% of 2340 = 565 + 187.2.
        # The 3000 hit at t=0 takes 3000 * 100 / 160 = 1875 first.
        # MagicDamageCalc1 (the note): 150 on everyone within 2 hexes.
        _, res = run("yorick", fx=FULL, dummy=puncher(3000), duration=1.0)
        heals = events(res, "heal", "danse macabre")
        self.assertEqual(len(heals), 1)
        self.assertAlmostEqual(heals[0][2], 752.2)
        self.assertFalse(events(res, "damage", "zone"))
        notes = events(res, "damage", "final note")
        self.assertEqual({e[3] for e in notes}, {0, 1, 2, 4})
        for e in notes:
            self.assertAlmostEqual(e[2], 150.0)

    def test_timed_solo_ticks_the_zone_then_plays_the_note(self):
        # Timeline: a 2.71 s window, the effect at 0.15 s. ZoneTickRate 0.25:
        # ticks at 0.25 .. 2.50 after the effect (ten), each 40 per second * 0.25
        # = 10 to everyone within 2 hexes; the note at the end of the window.
        for geometry, slots in (("clump", {0, 1, 2, 4}), ("spread", {0, 1})):
            _, res = run("yorick", fx=FULL, geometry=geometry, dummy=uniform_board(),
                         duration=4.0, pressure=False, timed=True)
            start = casts(res)[0]
            effect = start + 0.15
            ticks = sorted({e[0] for e in events(res, "damage", "zone")})
            self.assertEqual(len(ticks), 10, geometry)
            for k, t in enumerate(ticks):
                self.assertAlmostEqual(t, effect + 0.25 * (k + 1))
            for t in ticks:
                self.assertEqual(hit_slots(res, "zone", t), slots, geometry)
            for e in events(res, "damage", "zone"):
                self.assertAlmostEqual(e[2], 10.0)
            notes = events(res, "damage", "final note")
            self.assertEqual({e[3] for e in notes}, slots)
            for e in notes:
                self.assertAlmostEqual(e[0], start + 2.71)
                self.assertAlmostEqual(e[2], 150.0)

    def test_timed_heal_comes_part_at_once_and_the_rest_over_the_solo(self):
        # UpfrontHealPercent 0.4: 0.4 * 752.2 = 300.88 at the effect, the other
        # 451.32 by the end of the window (2.56 s later).
        _, res = run("yorick", fx=FULL, dummy=puncher(3000), duration=4.0, timed=True)
        start = casts(res)[0]
        heals = events(res, "heal", "danse macabre")
        self.assertAlmostEqual(heals[0][0], start + 0.15)
        self.assertAlmostEqual(heals[0][2], 300.88)
        self.assertGreater(len(heals), 2)
        self.assertAlmostEqual(sum(e[2] for e in heals[1:]), 451.32)
        self.assertLessEqual(heals[-1][0], start + 2.71 + 0.25)

    def test_the_note_slows_attack_speed_for_four_seconds(self):
        # A one-a-second puncher from t=0. The note lands at 0.25 and cuts its
        # attack speed by ChillAmount 20% for DebuffDuration 4 s: the attack
        # at 1.0 was already due; after it the period is 1 / 0.8 = 1.25 s
        # (2.25, 3.5, 4.75); the slow ends at 4.25, so the attack after 4.75
        # comes a second later.
        _, res = run("yorick", fx=FULL, dummy=puncher(10, period=1.0), duration=6.0)
        taken = [round(e[0], 9) for e in events(res, "take") if e[3] == 0]
        self.assertEqual(taken, [0.0, 1.0, 2.25, 3.5, 4.75, 5.75])


class TestYuumi(unittest.TestCase):
    def no_attacks(self, spec):
        for kit in spec["kits"].values():
            kit["baseAd"] = 0.0
            kit["stats"]["ad"] = 0.0
        return spec

    def test_disc_number_through_magic_resist(self):
        # MagicDamageCalc1 at 2 stars: 295 per 100 AP; 50 magic resist.
        _, res = run("yuumi", fx=FULL, dummy=uniform_board(mr=50.0), duration=0.5)
        disc = events(res, "damage", "disc")[0]
        self.assertEqual(disc[3], 0)
        self.assertAlmostEqual(disc[2], 295 * 100 / 150)

    def test_each_disc_strips_a_magic_resist_a_second(self):
        # One disc on the head from the first landing; the engine's ticks every
        # 0.25 s strip 1 * 0.25 each, from the tick at the landing up to (not
        # including) the second landing.
        _, res = run("yuumi", fx=FULL, dummy=uniform_board(mr=50.0), duration=6.0)
        first, second = events(res, "damage", "disc")[:2]
        ticks = [k * 0.25 for k in range(1, 100) if first[0] - 1e-9 <= k * 0.25 < second[0] - 1e-9]
        mr = 50 - 0.25 * len(ticks)
        self.assertAlmostEqual(second[2], 295 * 100 / (100 + mr))

    def test_the_fifth_disc_topples_the_stack(self):
        # GenericCalc1 = NumDiscsToPop 4 + 1 = 5 discs. Their total is 5 * 295 =
        # 1475: 40% (590) to the holder, another 40% split over the 4 nearest
        # others, 147.5 each. No resists here.
        _, res = run("yuumi", fx=FULL, dummy=uniform_board(), duration=40.0)
        discs = events(res, "damage", "disc")
        self.assertGreaterEqual(len(discs), 10)
        topples = events(res, "damage", "topple")
        self.assertEqual(sorted({e[0] for e in topples}), [discs[4][0], discs[9][0]])
        at_fifth = {e[3]: e[2] for e in topples if e[0] == discs[4][0]}
        self.assertEqual(sorted(at_fifth), [0, 1, 2, 3, 4])
        self.assertAlmostEqual(at_fifth[0], 590.0)
        for d in (1, 2, 3, 4):
            self.assertAlmostEqual(at_fifth[d], 147.5)

    def test_discs_pass_on_when_their_holder_dies(self):
        # Slot 0 has 700 health: two discs leave it 110, the third kills it and
        # its three discs pass to slot 1, which topples on the fifth disc
        # (590 to it, 147.5 to each of slots 2 to 5). Yuumi's attacks are
        # zeroed so only discs hurt slot 0.
        board = uniform_board()
        board["slots"][0]["hp"] = 700
        spec = self.no_attacks(spec_for("yuumi", fx=FULL, dummy=board, duration=30.0))
        _, res = ENGINE.simulate(spec, True)
        discs = events(res, "damage", "disc")
        self.assertEqual([e[3] for e in discs[:5]], [0, 0, 0, 1, 1])
        topples = [e for e in events(res, "damage", "topple") if e[0] == discs[4][0]]
        main = [e for e in topples if e[3] == 1]
        self.assertEqual(len(main), 1)
        self.assertAlmostEqual(main[0][2], 590.0)
        self.assertEqual(sorted(e[3] for e in topples if e[3] != 1), [2, 3, 4, 5])
        for e in topples:
            if e[3] != 1:
                self.assertAlmostEqual(e[2], 147.5)


class TestZac(unittest.TestCase):
    def test_heal_comes_part_at_once_and_the_rest_over_the_charge(self):
        # HealthCalc1 at 2 stars: 12% of 2340 + 525 per 100 AP = 280.8 + 525 = 805.8.
        # HealPercentInitial 0.4: 322.32 when the charge starts, the other 483.48
        # over ChargeDuration 2 s on the quarter-second ticks: 8 * 60.435.
        _, res = run("zac", fx=FULL, dummy=puncher(3000), duration=3.0)
        heals = events(res, "heal", "cannonball")
        self.assertAlmostEqual(heals[0][0], casts(res)[0])
        self.assertAlmostEqual(heals[0][2], 322.32)
        self.assertEqual(len(heals), 9)
        for e in heals[1:]:
            self.assertAlmostEqual(e[2], 60.435)

    def test_durability_while_charging(self):
        # 1000 physical once a second through 60 armor: 625; 15% Durability for
        # the 2 s charge from the cast at t=0: 625 * 0.85 at t=1, none at t=3.
        _, res = run("zac", fx=FULL, dummy=puncher(1000, period=1.0), duration=3.5)
        self.assertEqual(casts(res)[0], 0.0)
        taken = {round(e[0], 9): e[2] for e in events(res, "take")}
        self.assertAlmostEqual(taken[0.0], 625.0)
        self.assertAlmostEqual(taken[1.0], 625.0 * 0.85)
        self.assertAlmostEqual(taken[3.0], 625.0)

    def test_crash_lands_after_the_charge_on_adjacent_enemies(self):
        # MagicDamageCalc1 at 2 stars: 375 per 100 AP; 50 magic resist. Within
        # HexRangeAOE 1 of the target; KnockupDuration 0.5 s each.
        for timed in (False, True):
            for geometry, slots in (("clump", {0, 1}), ("spread", {0})):
                _, res = run("zac", fx=FULL, geometry=geometry, dummy=uniform_board(mr=50.0),
                             duration=3.0, pressure=False, timed=timed)
                start = casts(res)[0]
                hits = events(res, "damage", "cannonball")
                self.assertEqual({e[3] for e in hits}, slots)
                for e in hits:
                    self.assertAlmostEqual(e[0], start + 2.0)
                    self.assertAlmostEqual(e[2], 375 * 100 / 150)
                self.assertAlmostEqual(res["ccTime"], 0.5 * len(slots))

    def test_the_knock_up_denies_attacks(self):
        # The puncher's attack at 2.0 meets the crash's knock-up.
        _, res = run("zac", fx=FULL, dummy=puncher(1000, period=1.0), duration=3.5)
        taken = [round(e[0], 9) for e in events(res, "take")]
        self.assertEqual(taken, [0.0, 1.0, 3.0])
        self.assertGreater(res["denied"], 0.0)


class TestYoneHeartsteel(unittest.TestCase):
    def strikes(self, res):
        out = {}
        for e in events(res, "damage", "spirits"):
            out.setdefault(e[3], []).append(e[2])
        return out

    def test_the_upgrade_adds_two_strikes_that_ignore_a_quarter_of_armor(self):
        # Through 100 armor. Bare: NumSpirits 10 strikes of 60, half (5) on the
        # target and 2.5 on each of slots 1 and 2 (two whole and a half),
        # 60 x 100 / 200 = 30 a strike, then the slash 280 x 100 / 200 = 140.
        # Heartsteel (3), his first Bias: HeartsteelStan_ExtraClones 2 more, so
        # 6, 3 and 3, and the cast's hits meet 100 x (1 - 0.25) armor
        # (HeartsteelStan_ArmorIgnore): 60 x 100 / 175 and 280 x 100 / 175.
        board = uniform_board(armor=100.0)
        _, bare = run("yone", fx=FULL, dummy=board, duration=0.5, pressure=False)
        self.assertEqual(self.strikes(bare), {0: [30.0] * 5, 1: [30.0, 30.0, 15.0], 2: [30.0, 30.0, 15.0]})
        self.assertAlmostEqual(events(bare, "damage", "slash")[0][2], 140.0)
        _, up = run("yone", fx=FULL, traits=[("DA_Heartsteel19", 2)], dummy=board, duration=0.5,
                    pressure=False)
        got = self.strikes(up)
        self.assertEqual({d: len(v) for d, v in got.items()}, {0: 6, 1: 3, 2: 3})
        for v in got.values():
            for amount in v:
                self.assertAlmostEqual(amount, 60 * 100 / 175)
        self.assertAlmostEqual(events(up, "damage", "slash")[0][2], 280 * 100 / 175)
        # his attacks are not the cast's: they meet the full 100
        self.assertEqual([e[2] for e in events(up, "damage", "auto")],
                         [e[2] for e in events(bare, "damage", "auto")])

    def test_no_upgrade_without_a_bias(self):
        _, res = run("yone", fx=FULL, traits=[("DA_Heartsteel19", 1)], dummy=uniform_board(armor=100.0),
                     duration=0.5, pressure=False)
        self.assertEqual(sum(len(v) for v in self.strikes(res).values()), 11)
        self.assertAlmostEqual(events(res, "damage", "slash")[0][2], 140.0)


class TestYuumiEncore(unittest.TestCase):
    EVERY_ATTACK = [{"startingMana": 500}, {"stats": [["manaPerAttack", 500]]}]

    def test_the_encore_disc_lands_and_counts_toward_the_topple(self):
        # MagicDamageCalc1 295 a disc; Encore (2) throws a second disc at 25%,
        # 73.75, onto the same head. Two discs a cast, so the third cast's
        # first disc is the fifth (GenericCalc1) and topples the stack: 40% of
        # 3 x 295 + 2 x 73.75 = 1032.5 on the holder and 40% of it split over
        # the 4 nearest others; that cast's Encore disc starts the next stack.
        _, res = run("yuumi", fx=self.EVERY_ATTACK, traits=[("DA_Encore19", 1)], dummy=uniform_board(),
                     duration=1.6, pressure=False)
        lands = [e[0] for e in events(res, "land")]
        self.assertEqual(len(lands), 3)
        encore = events(res, "damage", "encore")
        self.assertEqual([(e[0], e[3]) for e in encore], [(t, 0) for t in lands])
        for e in encore:
            self.assertAlmostEqual(e[2], 295 * 0.25)
        topple = {e[3]: e[2] for e in events(res, "damage", "topple") if e[0] == lands[2]}
        total = 3 * 295 + 2 * 295 * 0.25
        self.assertEqual(sorted(topple), [0, 1, 2, 3, 4])
        self.assertAlmostEqual(topple[0], 0.4 * total)
        for d in (1, 2, 3, 4):
            self.assertAlmostEqual(topple[d], 0.4 * total / 4)

    def test_the_encore_disc_strips_at_its_effectiveness(self):
        # One disc and one Encore disc on the head from the first landing: the
        # ticks strip (1 + 0.25) x 0.25 magic resist each, from the tick at the
        # landing up to (not including) the second landing
        _, res = run("yuumi", fx=FULL, traits=[("DA_Encore19", 1)], dummy=uniform_board(mr=50.0),
                     duration=6.0)
        first, second = events(res, "damage", "disc")[:2]
        ticks = [k * 0.25 for k in range(1, 100) if first[0] - 1e-9 <= k * 0.25 < second[0] - 1e-9]
        mr = 50 - 1.25 * 0.25 * len(ticks)
        self.assertAlmostEqual(second[2], 295 * 100 / (100 + mr))

    def test_no_encore_disc_without_encore(self):
        _, res = run("yuumi", fx=FULL, dummy=uniform_board(), duration=0.5, pressure=False)
        self.assertEqual(events(res, "damage", "encore"), [])


if __name__ == "__main__":
    unittest.main()
