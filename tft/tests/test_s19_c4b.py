"""Set 19 drivers, slice c4b: Kayle, Leona, Locke, Mel, Shyvana, Thresh, Vayne.

Expected numbers are the 19.1 card values at 2 stars and 100 ability power,
with the arithmetic written out. `uniform_board` gives known resists and,
by default, unkillable slots; `pressure=False` keeps a pinned number free of
anything hitting back. Locke's and Shyvana's base health are medium-
confidence overrides, so no test pins a number to them: where one depends on
it, it is read from the kit.
"""

import unittest

from tft.sim import load_cast_timing
from tft.tests.helpers19 import events, generic_targets, kit, one_hitter, run, uniform_board

CAST_NOW = [{"startingMana": 500}]
QUIET = {"pressure": False}


def landed(res, n=0):
    return events(res, "land")[n][0]


def hit_slots(res, src, at=None):
    return {e[3] for e in events(res, "damage", src) if at is None or abs(e[0] - at) < 1e-9}


def attack_times(res):
    return [e[0] for e in events(res, "attack")]


class TestKayle(unittest.TestCase):
    def test_every_attack_carries_the_passive(self):
        # MagicDamageCalc1 is 60 per 100 ability power at 2 stars
        _, res = run("kayle", dummy=uniform_board(), duration=3.0, **QUIET)
        self.assertEqual(len(events(res, "damage", "passive")), len(events(res, "attack")))
        for e in events(res, "damage", "passive"):
            self.assertAlmostEqual(e[2], 60.0)
        # and through 50 magic resist: 60 * 100 / 150
        _, res = run("kayle", dummy=uniform_board(mr=50.0), duration=3.0, **QUIET)
        self.assertAlmostEqual(events(res, "damage", "passive")[0][2], 60.0 * 100 / 150)

    def test_the_swords_rain_when_the_active_ends(self):
        _, res = run("kayle", fx=CAST_NOW, dummy=uniform_board(), duration=6.0, **QUIET)
        land = landed(res)
        rain = land + 4.0                      # Duration 4
        swords = [t for t in attack_times(res) if land <= t < rain]
        self.assertGreaterEqual(len(swords), 5)
        area = events(res, "damage", "sword rain")
        self.assertTrue(area)
        for e in area:
            self.assertAlmostEqual(e[0], rain)
            self.assertAlmostEqual(e[2], 270.0)              # MagicDamageCalc2: 270
        (strike,) = events(res, "damage", "swords")
        self.assertAlmostEqual(strike[0], rain)
        self.assertEqual(strike[3], 0)
        self.assertAlmostEqual(strike[2], 63.0 * len(swords))  # MagicDamageCalc3: 63 a sword

    def test_the_rain_reaches_two_hexes_around_the_target(self):
        for geometry, slots in (("clump", {0, 1, 2, 4}), ("spread", {0, 1})):
            with self.subTest(geometry=geometry):
                _, res = run("kayle", fx=CAST_NOW, geometry=geometry, dummy=uniform_board(),
                             duration=5.0, **QUIET)
                self.assertEqual(hit_slots(res, "sword rain"), slots)

    def test_the_active_speeds_her_attacks_and_holds_her_mana(self):
        _, res = run("kayle", fx=CAST_NOW, dummy=uniform_board(), duration=8.0, **QUIET)
        land = landed(res)
        times = attack_times(res)
        during = [b - a for a, b in zip(times, times[1:]) if land < a and b < land + 4.0]
        after = [b - a for a, b in zip(times, times[1:]) if a > land + 4.0]
        for gap in during:
            self.assertAlmostEqual(gap, 1.0 / (0.8 * 1.8))   # BonusAttackSpeed 80% on 0.8
        for gap in after:
            self.assertAlmostEqual(gap, 1.0 / 0.8)
        # no mana for the four seconds of the active, counted from the landing:
        # the bar holds only what ran over its 50 at the cast
        _, res = run("kayle", fx=CAST_NOW, dummy=uniform_board(), duration=4.0, **QUIET)
        self.assertAlmostEqual(res["probe"]["lockUntil"], landed(res) + 4.0)
        self.assertAlmostEqual(res["probe"]["mana"], events(res, "cast")[0][2] - 50.0)

    def test_with_her_timeline_the_lock_counts_from_the_landing(self):
        _, res = run("kayle", fx=CAST_NOW, dummy=uniform_board(), duration=4.0, timed=True, **QUIET)
        start = events(res, "cast")[0][0]
        self.assertAlmostEqual(landed(res), start + 0.13)            # effectAt
        self.assertAlmostEqual(res["probe"]["lockUntil"], start + 0.13 + 4.0)


class TestLeona(unittest.TestCase):
    def test_shield_and_beams_at_two_stars(self):
        # ShieldCalc1 750; seven beams of 75 shared by the four enemies within
        # two hexes in the clump: 7 / 4 = 1.75 beams each
        _, res = run("leona", fx=CAST_NOW, dummy=uniform_board(), duration=1.0, **QUIET)
        self.assertAlmostEqual(events(res, "shield")[0][2], 750.0)
        beams = events(res, "damage", "beams")
        self.assertEqual({e[3] for e in beams}, {0, 1, 2, 4})
        for e in beams:
            self.assertAlmostEqual(e[2], 75.0 * 7 / 4)
        # spread out only slots 0 and 1 are in reach: 3.5 beams each
        _, res = run("leona", fx=CAST_NOW, geometry="spread", dummy=uniform_board(), duration=1.0, **QUIET)
        beams = events(res, "damage", "beams")
        self.assertEqual({e[3] for e in beams}, {0, 1})
        for e in beams:
            self.assertAlmostEqual(e[2], 75.0 * 7 / 2)

    def test_each_beam_strips_four_magic_resist_for_good(self):
        # first cast through 50 MR: 131.25 * 100 / 150; each enemy then loses
        # 4 * 1.75 = 7 MR, so the second cast goes through 43
        _, res = run("leona", fx=CAST_NOW + [{"manaPerAttack": 500}], dummy=uniform_board(mr=50.0),
                     duration=8.0, **QUIET)
        self.assertGreaterEqual(res["casts"], 2)
        first, second = landed(res, 0), landed(res, 1)
        on_target = [e for e in events(res, "damage", "beams", target=0)]
        self.assertAlmostEqual([e[2] for e in on_target if e[0] == first][0], 131.25 * 100 / 150)
        self.assertAlmostEqual([e[2] for e in on_target if e[0] == second][0], 131.25 * 100 / 143)

    def test_mana_is_held_while_the_shield_stands(self):
        # nothing hits her: the shield runs its four seconds and so does the lock
        _, res = run("leona", fx=CAST_NOW, dummy=uniform_board(), duration=3.0, **QUIET)
        self.assertAlmostEqual(res["probe"]["lockUntil"], landed(res) + 4.0)
        # a blow that spends the shield releases it there: 1500 physical
        # through 60 armor is 937.5, more than the 750 shield
        _, res = run("leona", fx=CAST_NOW, dummy=one_hitter(pre=1500.0, period=1.0), duration=1.5,
                     pressure=True)
        blow = [e for e in events(res, "take") if e[0] > landed(res)][0]
        self.assertAlmostEqual(blow[0], 1.0)
        self.assertAlmostEqual(blow[2], 1500.0 * 100 / 160)
        self.assertAlmostEqual(res["probe"]["lockUntil"], blow[0])


class TestLocke(unittest.TestCase):
    def test_nails_mark_and_the_strike_cashes_the_marks(self):
        # MagicDamageCalc1 22 a nail, MagicDamageCalc3 185 for the strike; 15%
        # more per mark already on the enemy
        _, res = run("locke", fx=CAST_NOW, dummy=uniform_board(), duration=0.5, **QUIET)
        nails = [e[2] for e in events(res, "damage", "soul nails")]
        self.assertEqual(len(nails), 3)
        for got, want in zip(nails, (22.0, 22.0 * 1.15, 22.0 * 1.30)):
            self.assertAlmostEqual(got, want)
        self.assertAlmostEqual(events(res, "damage", "teleport")[0][2], 185.0 * 1.45)

    def test_marks_pile_up_cast_after_cast(self):
        _, res = run("locke", dummy=uniform_board(), duration=5.0, **QUIET)
        self.assertGreaterEqual(res["casts"], 2)
        second = landed(res, 1)
        nails = [e[2] for e in events(res, "damage", "soul nails") if e[0] == second]
        for got, want in zip(nails, (22.0 * 1.45, 22.0 * 1.60, 22.0 * 1.75)):
            self.assertAlmostEqual(got, want)
        strike = [e[2] for e in events(res, "damage", "teleport") if e[0] == second]
        self.assertAlmostEqual(strike[0], 185.0 * 1.90)

    def test_the_nails_fly_at_the_farthest_enemy_within_four_hexes(self):
        # clump: slot 5 stands four hexes from slot 0; spread: slot 2 is the
        # farthest still within four (slots 3 and 5 are six and seven away)
        for geometry, slot in (("clump", 5), ("spread", 2)):
            with self.subTest(geometry=geometry):
                _, res = run("locke", fx=CAST_NOW, geometry=geometry, dummy=uniform_board(),
                             duration=0.5, **QUIET)
                self.assertEqual(hit_slots(res, "soul nails"), {slot})
                self.assertEqual(hit_slots(res, "teleport"), {slot})
                self.assertEqual(hit_slots(res, "passive") - {0}, set())

    def test_his_attacks_gain_from_marks_on_his_target(self):
        # alone, the target is the farthest enemy: after one cast it carries
        # three marks, so the 75 passive becomes 75 * 1.45 and the attack,
        # 15 attack damage with the crit expectation 1.1, becomes 16.5 * 1.45
        board = generic_targets(target_hp=10.0 ** 6, target_armor=0.0, target_mr=0.0, target_count=1)
        _, res = run("locke", dummy=board, duration=4.0, **QUIET)
        land = landed(res)
        before = [e[2] for e in events(res, "damage", "passive") if e[0] < land]
        after = [e[2] for e in events(res, "damage", "passive") if e[0] > land]
        self.assertTrue(before and after)
        self.assertAlmostEqual(before[0], 75.0)
        self.assertAlmostEqual(after[0], 75.0 * 1.45)
        self.assertAlmostEqual([e[2] for e in events(res, "damage", "auto") if e[0] > land][0],
                               15.0 * 1.1 * 1.45)


class TestMel(unittest.TestCase):
    def test_thirty_missiles_split_seventy_percent_on_the_target(self):
        # 30 * 0.7 = 21 on the target, the other 9 in turn on slots 1 and 2
        for geometry in ("clump", "spread"):
            with self.subTest(geometry=geometry):
                _, res = run("mel", fx=CAST_NOW, geometry=geometry, dummy=uniform_board(),
                             duration=0.4, **QUIET)
                land = landed(res)
                missiles = [e for e in events(res, "damage", "missiles") if e[0] == land]
                counts = {slot: sum(1 for e in missiles if e[3] == slot) for slot in {e[3] for e in missiles}}
                self.assertEqual(counts, {0: 21, 1: 5, 2: 4})

    def test_blues_add_five_percent_for_every_three_stacks(self):
        # MagicDamageCalc1 29; the target's 21 missiles go in threes at
        # 29 * (1 + 0.05 k) for k = 0..6, so they total 87 * 8.05
        _, res = run("mel", fx=CAST_NOW, dummy=uniform_board(), duration=0.4, **QUIET)
        land = landed(res)
        on_target = [e[2] for e in events(res, "damage", "missiles", target=0) if e[0] == land]
        self.assertAlmostEqual(on_target[0], 29.0)
        self.assertAlmostEqual(on_target[3], 29.0 * 1.05)
        self.assertAlmostEqual(on_target[-1], 29.0 * 1.30)
        self.assertAlmostEqual(sum(on_target), 87.0 * 8.05)
        # through 50 magic resist: 29 * 100 / 150
        _, res = run("mel", fx=CAST_NOW, dummy=uniform_board(mr=50.0), duration=0.4, **QUIET)
        self.assertAlmostEqual(events(res, "damage", "missiles")[0][2], 29.0 * 100 / 150)

    def test_blues_last_into_the_next_cast(self):
        # 21 stacks from the first cast are 7 bundles: the next cast's first
        # missile on the target hits for 29 * 1.35
        _, res = run("mel", fx=CAST_NOW + [{"manaPerAttack": 500}], dummy=uniform_board(),
                     duration=4.0, **QUIET)
        self.assertGreaterEqual(res["casts"], 2)
        second = landed(res, 1)
        on_target = [e[2] for e in events(res, "damage", "missiles", target=0) if e[0] == second]
        self.assertAlmostEqual(on_target[0], 29.0 * 1.35)

    def test_alone_the_target_takes_them_all(self):
        board = generic_targets(target_hp=10.0 ** 6, target_armor=0.0, target_mr=0.0, target_count=1)
        _, res = run("mel", fx=CAST_NOW, dummy=board, duration=0.4, **QUIET)
        self.assertEqual(len(events(res, "damage", "missiles", target=0)), 30)

    def test_a_fallen_enemys_missiles_go_to_the_target(self):
        # slot 1 has 50 health: its second missile (29 + 29) kills it, and its
        # last three of five go to slot 0, which takes 21 + 3
        board = uniform_board()
        board["slots"][1] = dict(board["slots"][1], hp=50.0)
        _, res = run("mel", fx=CAST_NOW, dummy=board, duration=0.4, **QUIET)
        missiles = events(res, "damage", "missiles")
        self.assertEqual(sum(1 for e in missiles if e[3] == 0), 24)
        self.assertEqual(sum(1 for e in missiles if e[3] == 1), 2)
        self.assertEqual(sum(1 for e in missiles if e[3] == 2), 4)


class TestShyvana(unittest.TestCase):
    def setUp(self):
        self.health = kit("shyvana")["hpStar"]

    def blow(self, share):
        """One dummy hitting once a second for `share` of her health after
        her 60 armor."""
        return one_hitter(pre=share * self.health * 160 / 100, period=1.0)

    def test_the_shield_counts_her_max_health(self):
        # ShieldCalc1: 400 per 100 ability power plus 10% of max health
        _, res = run("shyvana", fx=CAST_NOW, dummy=uniform_board(), duration=1.0, **QUIET)
        self.assertAlmostEqual(events(res, "shield")[0][2], 400.0 + 0.1 * self.health)

    def test_she_transforms_at_seventy_percent(self):
        # a blow of 35% leaves her at 65%: 450 more max health (filled) and
        # 150% more attack speed on her 0.65
        _, res = run("shyvana", dummy=self.blow(0.35), duration=1.9, pressure=True)
        (take,) = events(res, "take")
        self.assertAlmostEqual(take[5], self.health * 0.65)
        self.assertAlmostEqual(res["probe"]["maxHp"], self.health + 450.0)
        after = [e for e in res["trace"] if e[0] > take[0]]
        self.assertAlmostEqual(after[0][5], self.health * 0.65 + 450.0)
        _, res = run("shyvana", dummy=self.blow(0.35), duration=4.0, pressure=True)
        times = [t for t in attack_times(res) if t > 1.0]
        for a, b in zip(times[1:], times[2:]):
            self.assertAlmostEqual(b - a, 1.0 / (0.65 * 2.5))
        # a blow of 25% leaves her at 75%: no dragon
        _, res = run("shyvana", dummy=self.blow(0.25), duration=1.5, pressure=True)
        self.assertAlmostEqual(res["probe"]["maxHp"], self.health)

    def test_every_third_dragon_attack_splashes_one_hex(self):
        # MagicDamageCalc1 150 to every enemy within one hex of the target
        for geometry, slots in (("clump", {0, 1}), ("spread", {0})):
            with self.subTest(geometry=geometry):
                board = one_hitter(pre=0.35 * self.health * 160 / 100, period=1.0)
                for slot in board["slots"]:
                    slot.update(armor=0.0, mr=0.0)
                _, res = run("shyvana", geometry=geometry, dummy=board, duration=4.9, pressure=True)
                dragon = [t for t in attack_times(res) if t > 1.0]
                splashes = events(res, "damage", "dragon splash")
                self.assertEqual(sorted({e[0] for e in splashes}), [dragon[2], dragon[5]])
                self.assertEqual({e[3] for e in splashes}, slots)
                for e in splashes:
                    self.assertAlmostEqual(e[2], 150.0)
        # before the transformation no attack splashes
        _, res = run("shyvana", dummy=uniform_board(), duration=6.0, **QUIET)
        self.assertFalse(events(res, "damage", "dragon splash"))


class TestThresh(unittest.TestCase):
    def test_the_drain_steals_max_health_as_true_damage(self):
        # MagicDamageCalc1 100 over 3 s in 0.25 s ticks: 100 / 12 a tick on
        # each of the three nearest of the enemies within two hexes, through
        # any magic resist; he gains all of it as max health
        for geometry, slots in (("clump", {0, 1, 2}), ("spread", {0, 1})):
            with self.subTest(geometry=geometry):
                _, res = run("thresh", fx=CAST_NOW, geometry=geometry, dummy=uniform_board(mr=50.0),
                             duration=5.0, **QUIET)
                drain = events(res, "damage", "drain")
                self.assertEqual({e[3] for e in drain}, slots)
                self.assertEqual(len(drain), 12 * len(slots))
                for e in drain:
                    self.assertAlmostEqual(e[2], 100.0 / 12)
                self.assertAlmostEqual(res["probe"]["maxHp"], kit("thresh")["hpStar"] + 100.0 * len(slots))

    def test_the_heal_and_the_durability(self):
        # a 1600 blow through 60 armor is 1000 before the ability lands; the
        # heal (HealthCalc1, 400) lands at 0.25, and the next blow, inside
        # the drain, is 15% smaller
        _, res = run("thresh", fx=CAST_NOW, dummy=one_hitter(pre=1600.0, period=0.2), duration=0.45,
                     pressure=True)
        takes = events(res, "take")
        self.assertAlmostEqual(takes[0][2], 1000.0)
        self.assertAlmostEqual(events(res, "heal", "heal")[0][2], 400.0)
        self.assertAlmostEqual(takes[1][2], 1000.0 * 0.85)

    def test_the_drain_is_the_channel_of_his_timeline(self):
        # castAnimation 1.0 then a 3.0 s channel: the drain ticks from 1.25 s
        # after the cast starts to 4.0 s, and he attacks again only after it
        _, res = run("thresh", fx=CAST_NOW, dummy=uniform_board(), duration=6.0, timed=True, **QUIET)
        start = events(res, "cast")[0][0]
        ticks = sorted({e[0] for e in events(res, "damage", "drain")})
        self.assertEqual(len(ticks), 12)
        self.assertAlmostEqual(ticks[0], start + 1.25)
        self.assertAlmostEqual(ticks[-1], start + 4.0)
        self.assertFalse([t for t in attack_times(res) if start < t < start + 4.0])


class TestVayne(unittest.TestCase):
    def test_the_timing_file_carries_the_empowered_attack_correction(self):
        # cast-timing.json corrects TFTraits' entry (castAnimation) to
        # empoweredAttacks and records why under `_corrections`, so a
        # re-transcription does not silently undo it (guide, section 3)
        timing = load_cast_timing(19)
        self.assertEqual(timing["units"]["DA_Vayne19"]["base"]["lockRule"], "empoweredAttacks")
        self.assertIn(("DA_Vayne19", "empoweredAttacks"),
                      [(c["unit"], c["corrected"]) for c in timing["_corrections"]])

    def test_three_empowered_attacks(self):
        # PhysicalDamageCalc1 265 at base attack damage (no crit without
        # Precision) and 2.5% of the target's 10000 max health as true damage
        board = uniform_board(hp=10000.0)
        _, res = run("vayne", fx=CAST_NOW, dummy=board, duration=6.0, **QUIET)
        empowered = events(res, "damage", "darkest hour")
        true = events(res, "damage", "darkest hour true")
        self.assertEqual(len(empowered), 3)
        self.assertEqual(len(true), 3)
        for e in empowered:
            self.assertAlmostEqual(e[2], 265.0)
        for e in true:
            self.assertAlmostEqual(e[2], 250.0)
        land = landed(res)
        autos = events(res, "damage", "auto")
        self.assertFalse([e for e in autos if land < e[0] <= empowered[-1][0]])
        self.assertTrue([e for e in autos if e[0] > empowered[-1][0]])
        # through 50 armor: 265 * 100 / 150; the true part is untouched
        _, res = run("vayne", fx=CAST_NOW, dummy=uniform_board(hp=10000.0, armor=50.0), duration=3.0, **QUIET)
        self.assertAlmostEqual(events(res, "damage", "darkest hour")[0][2], 265.0 * 100 / 150)
        self.assertAlmostEqual(events(res, "damage", "darkest hour true")[0][2], 250.0)

    def test_mana_is_locked_until_the_last_empowered_attack(self):
        # the empowered-attack lock: none of the three grants mana, so the
        # bar holds only what ran over its 50 at the cast, and the lock ends
        # at the third
        _, res = run("vayne", fx=CAST_NOW, dummy=uniform_board(), duration=4.0, **QUIET)
        empowered = events(res, "damage", "darkest hour")
        self.assertEqual(len(empowered), 3)
        overflow = events(res, "cast")[0][2] - 50.0
        self.assertAlmostEqual(res["probe"]["mana"], overflow)
        self.assertAlmostEqual(res["probe"]["lockUntil"], empowered[-1][0])
        # the plain attack after them grants its 10 again
        _, res = run("vayne", fx=CAST_NOW, dummy=uniform_board(), duration=5.5, **QUIET)
        last = events(res, "damage", "darkest hour")[-1][0]
        self.assertEqual(len([e for e in events(res, "damage", "auto") if e[0] > last]), 1)
        self.assertAlmostEqual(res["probe"]["mana"], overflow + 10.0)

    def test_the_tumble_grants_durability_on_its_cooldown(self):
        # 140 physical through 40 armor is 100; 25% durability for 2 s makes
        # it 75. Hit at 1 s: full, and it tumbles (ready again at 5 s); 2 s:
        # 75; 3 s and 4 s: full
        _, res = run("vayne", dummy=one_hitter(pre=140.0, period=1.0), duration=4.5, pressure=True)
        self.assertEqual([round(e[2], 9) for e in events(res, "take")], [100.0, 75.0, 100.0, 100.0])
        # a cast tumbles too: landing at 0.25, the hits at 1 s and 2 s are
        # reduced, and the one at 3 s finds the tumble still cooling down
        _, res = run("vayne", fx=CAST_NOW, dummy=one_hitter(pre=140.0, period=1.0), duration=4.5,
                     pressure=True)
        self.assertEqual([round(e[2], 9) for e in events(res, "take")], [75.0, 75.0, 100.0, 100.0])


class TestThreshCaptivate(unittest.TestCase):
    def test_every_six_seconds_the_farthest_free_enemy_is_captivated(self):
        # CaptivateTimer 6, CaptivateDuration 12. From his target (slot 0) the
        # farthest is slot 5 (4 hexes packed, 7 spread); at 12, slot 5 still
        # held, slot 3 (3 hexes packed, 6 spread); at 18 slot 5's twelve
        # seconds are up and it is the farthest free enemy again
        for geometry in ("clump", "spread"):
            with self.subTest(geometry=geometry):
                _, res = run("thresh", dummy=uniform_board(), geometry=geometry, duration=19.0,
                             pressure=False)
                self.assertEqual([(e[0], e[3], e[2]) for e in events(res, "captivate")],
                                 [(6.0, 5, 12.0), (12.0, 3, 12.0), (18.0, 5, 12.0)])


if __name__ == "__main__":
    unittest.main()
