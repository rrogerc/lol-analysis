"""Set 19 slice c5a: the ten five-cost drivers in drivers/set19/c5a.rs.

Expected numbers are worked by hand from the 19.1 card values at 2 stars
(the `calc` lines of driver-guide.md's snippet), at 100 ability power and
base stats. An attack at base crit is attack damage x (1 + 0.25 x 0.4) =
x 1.1. Fights run without cast timelines unless a test says `timed=True`,
so a cast lands 0.25 s after it starts.
"""

import unittest

from tft.tests.helpers19 import (ENGINE, carry_result, events, generic_targets, one_hitter, rows, run,
                                 spec_for, uniform_board)

# a full bar at the first attack: one cast, then the bar fills as usual
ONE_CAST = [{"startingMana": 500}]
# every attack fills the bar (the second cast of a pair is the overflow)
EVERY_ATTACK = [{"startingMana": 500}, {"stats": [["manaPerAttack", 500]]}]


def by_land(res, src):
    """{landing time: {slot: damage}} for one source."""
    out = {}
    for e in events(res, "damage", src):
        out.setdefault(round(e[0], 6), {})[e[3]] = e[2]
    return out


def non_tank_board(**kw):
    board = uniform_board(**kw)
    return dict(board, slots=[dict(s, kind="non-tank") for s in board["slots"]])


class TestAkaliKDA(unittest.TestCase):
    def fight(self, geometry="clump", fx=ONE_CAST, duration=0.5, dummy=None):
        return run("akalikda", fx=fx, geometry=geometry, dummy=dummy or uniform_board(),
                   duration=duration, pressure=False)[1]

    def test_the_skate_deals_the_two_star_number_to_the_line(self):
        # PhysicalDamageCalc1: 105 at base attack damage + 15 per 100 AP = 120;
        # PhysicalDamageCalc2, the rest of the line, is 1 x that
        res = self.fight()
        self.assertEqual(by_land(res, "skate"), {0.25: {0: 120.0, 1: 120.0, 2: 120.0, 3: 120.0}})
        res = self.fight(dummy=uniform_board(armor=50.0))
        for e in events(res, "damage", "skate"):
            self.assertAlmostEqual(e[2], 120 * 100 / 150)

    def test_the_skate_seeks_enemies_not_yet_painted(self):
        # packed: the frontline line, then the unpainted backline
        res = self.fight(fx=EVERY_ATTACK, duration=0.6)
        self.assertEqual([set(hit) for hit in by_land(res, "skate").values()], [{0, 1, 2, 3}, {4, 5}])
        # spread: the target, then one unpainted enemy a cast, nearest first
        res = self.fight("spread", fx=EVERY_ATTACK, duration=5.5)
        self.assertEqual([set(hit) for hit in by_land(res, "skate").values()],
                         [{0}, {1}, {2}, {3}, {4}, {5}])

    def test_painted_enemies_take_more_from_her_attacks(self):
        # 90 attack damage x 1.1 = 99; painted: VunerablePercent 10% more, 108.9
        res = self.fight(duration=1.5)
        autos = [e[2] for e in events(res, "damage", "auto")]
        self.assertAlmostEqual(autos[0], 99.0)
        self.assertAlmostEqual(autos[1], 99.0 * 1.1)

    def test_every_third_cast_ignites_every_painted_enemy(self):
        res = self.fight(fx=EVERY_ATTACK, duration=2.7)
        lands = [e[0] for e in events(res, "land")]
        self.assertEqual(len(lands), 3)
        ignite = events(res, "damage", "ignite")
        self.assertEqual(sorted(e[3] for e in ignite), [0, 1, 2, 3, 4, 5])
        for e in ignite:
            self.assertEqual(e[0], lands[2])
            # PhysicalDamageCalc3 = 3.25 x 120 = 390, 10% Vulnerable: 429
            self.assertAlmostEqual(e[2], 390 * 1.1)
        # the third skate finds everyone painted and repeats the line, Vulnerable: 132
        self.assertEqual(by_land(res, "skate")[round(lands[2], 6)],
                         {0: 132.0, 1: 132.0, 2: 132.0, 3: 132.0})


class TestAkaliTrueDamage(unittest.TestCase):
    def fight(self, geometry="clump", duration=1.3, dummy=None):
        return run("akalitruedamage", fx=ONE_CAST, geometry=geometry, dummy=dummy or uniform_board(),
                   duration=duration, pressure=False)[1]

    def test_six_slashes_on_the_target_over_the_strike(self):
        # MagicDamageCalc1 780 over NumSlashes 6 = 130 a slash; slot 0 is a tank:
        # x TankDamageIncrease 1.5 = 195. StrikeDuration 1 s from the landing at 0.25
        res = self.fight()
        slashes = events(res, "damage", "slashes")
        self.assertEqual(len(slashes), 6)
        for k, e in enumerate(slashes):
            self.assertEqual(e[3], 0)
            self.assertAlmostEqual(e[0], 0.25 + k / 6)
            self.assertAlmostEqual(e[2], 195.0)
        res = self.fight(dummy=non_tank_board(mr=50.0))
        for e in events(res, "damage", "slashes"):
            self.assertAlmostEqual(e[2], 130 * 100 / 150)

    def test_the_bomb_splits_over_two_hexes_when_the_strike_ends(self):
        # MagicDamageCalc3 875, split over everyone within ShroudHexRadius 2 of slot 0
        for geometry, hit in (("clump", {0: 875 / 4, 1: 875 / 4, 2: 875 / 4, 4: 875 / 4}),
                              ("spread", {0: 875 / 2, 1: 875 / 2})):
            res = self.fight(geometry)
            self.assertEqual(by_land(res, "bomb"), {1.25: hit})

    def test_she_does_not_attack_while_slashing(self):
        res = self.fight(duration=2.0)
        self.assertEqual([round(e[0], 6) for e in events(res, "attack")][:2], [0.0, 1.25])

    def test_the_shroud_turns_attacks_away_and_adds_durability(self):
        # For ShroudDuration 2 s from the landing at 0.25 the dummies' attacks
        # cannot target her ("untargetable by attacks") and their spells still
        # land, through ShroudDurability 0.25. One dummy attacks for 50 and
        # casts 50 magic every 0.5 s from 0.5: through her 65 resists a hit is
        # 50 * 100 / 165, and 0.75 of that in the shroud.
        dummy = generic_targets(incoming_dps=200.0, physical_share=0.5, target_hp=10.0 ** 6,
                                target_count=1, pressure_interval=0.5)
        _, res = run("akalitruedamage", fx=ONE_CAST, dummy=dummy, duration=3.0)
        attacks = [e for e in events(res, "take") if e[4] == "physical"]
        spells = [e for e in events(res, "take") if e[4] == "magic"]
        self.assertEqual([e[0] for e in attacks], [2.5, 3.0])
        self.assertAlmostEqual(res["denied"], 4 * 50.0)
        self.assertEqual([e[0] for e in spells], [0.5, 1.0, 1.5, 2.0, 2.5, 3.0])
        for e in spells:
            self.assertAlmostEqual(e[2], 50 * 100 / 165 * (0.75 if e[0] < 2.25 else 1.0))
        self.assertEqual(res["probe"]["untargetableUntil"], 0.0)


class TestAphelios(unittest.TestCase):
    def fight(self, geometry="clump", duration=0.5, dummy=None, fx=ONE_CAST):
        return run("aphelios", fx=fx, geometry=geometry, dummy=dummy or uniform_board(),
                   duration=duration)[1]

    def test_bolts_at_the_three_nearest_and_their_split(self):
        # PhysicalDamageCalc1: 475 at base attack damage + 90 per 100 AP = 565;
        # PhysicalDamageCalc2: 15% of it, 84.75
        res = self.fight()
        self.assertEqual({e[3]: e[2] for e in events(res, "damage", "bolts")}, {0: 565.0, 1: 565.0, 2: 565.0})
        split = sorted(e[3] for e in events(res, "damage", "split bolts"))
        # from 0: 1 2 3; from 1: 0 2 3; from 2: 0 1 3
        self.assertEqual(split, [0, 0, 1, 1, 2, 2, 3, 3, 3])
        for e in events(res, "damage", "split bolts"):
            self.assertAlmostEqual(e[2], 84.75)
        res = self.fight("spread")
        self.assertEqual(sorted(e[3] for e in events(res, "damage", "bolts")), [0, 1, 2])
        self.assertEqual(events(res, "damage", "split bolts"), [])
        res = self.fight(dummy=uniform_board(armor=50.0))
        self.assertAlmostEqual(events(res, "damage", "bolts")[0][2], 565 * 100 / 150)

    def test_attack_speed_and_a_held_bar_after_the_cast(self):
        # PostCaseAS 0.75 for PostCaseASDuration 4 s from the landing at 0.25
        res = self.fight(duration=4.0)
        attacks = [e[0] for e in events(res, "attack")]
        self.assertAlmostEqual(attacks[2] - attacks[1], 1 / (0.8 * 1.75))
        self.assertAlmostEqual(res["probe"]["lockUntil"], 4.25)
        # the overflow of the opening attack (190 - 180) and nothing since
        self.assertAlmostEqual(res["probe"]["mana"], 10.0)

    def test_a_chakram_every_four_attacks_adds_to_each_attack(self):
        # PhysicalDamageCalc3: 12 per Chakram; the 4th attack earns one for the 5th
        res = self.fight(duration=14.0, fx=())
        bonus = [round(e[2], 6) for e in events(res, "damage", "chakrams")]
        self.assertEqual(bonus[:8], [12.0] * 4 + [24.0] * 4)
        self.assertEqual(len(events(res, "attack")) - len(bonus), 4)

    def test_the_last_chakram_adds_attack_damage(self):
        spec = spec_for("aphelios", dummy=uniform_board(), duration=3.0)
        rows(spec, HeartsteelStan_MaxChakrams=2, HeartsteelStan_NumAttacksForChakram=1)
        res = carry_result(spec)
        autos = [e[2] for e in events(res, "damage", "auto")]
        chakrams = [e[2] for e in events(res, "damage", "chakrams")]
        # MaxChakramsExtraAD 30% from the second attack's Chakram on:
        # 90 x 1.3 x 1.1 = 128.7, and 2 Chakrams x 12 x 1.3 = 31.2
        self.assertAlmostEqual(autos[1], 99.0)
        self.assertAlmostEqual(autos[2], 90 * 1.3 * 1.1)
        self.assertAlmostEqual(chakrams[0], 12.0)
        self.assertAlmostEqual(chakrams[1], 2 * 12 * 1.3)


class TestDrMundo(unittest.TestCase):
    def test_the_heal_a_third_at_once_and_the_rest_over_five_seconds(self):
        # GenericCalc1: 10% of 2340 + 475 = 709; ActiveHealInitialPercent 0.3 = 212.7
        # at once, 0.7 = 496.3 over Duration 5 s, 24.815 a quarter second
        _, res = run("drmundo", dummy=one_hitter(pre=500.0, period=0.25), duration=2.0)
        land = events(res, "land")[0][0]
        heals = events(res, "heal", "big business")
        self.assertEqual(heals[0][0], land)
        self.assertAlmostEqual(heals[0][2], 709 * 0.3)
        for e in heals[1:]:
            self.assertAlmostEqual(e[2], 709 * 0.7 / 5 * 0.25)

    def test_the_aura_ticks_every_second_within_two_hexes(self):
        # MagicDamageCalc2: 1% of 2340 + 16 per 100 AP = 39.4, five ticks a second apart
        for geometry, slots in (("clump", {0, 1, 2, 4}), ("spread", {0, 1})):
            _, res = run("drmundo", fx=ONE_CAST, geometry=geometry, dummy=uniform_board(), duration=6.0,
                         pressure=False)
            ticks = by_land(res, "aura")
            self.assertEqual(sorted(ticks), [1.25, 2.25, 3.25, 4.25, 5.25])
            for hit in ticks.values():
                self.assertEqual(set(hit), slots)
                for amount in hit.values():
                    self.assertAlmostEqual(amount, 39.4)
            self.assertAlmostEqual(res["probe"]["lockUntil"], 5.25)

    def test_pumped_up_from_three_thousand_health(self):
        sheet, res = run("drmundo", dummy=uniform_board(), duration=1.0, pressure=False)
        self.assertEqual(sheet["hp"], 2340.0)
        self.assertEqual(events(res, "damage", "pumped up"), [])
        # 2340 + 1000 = 3340, x PumpedUp_PercentHealthGain 1.25 = 4175;
        # MagicDamageCalc1: 3% of 4175 + 75 = 200.25 on every attack
        sheet, res = run("drmundo", fx=[{"stats": [["hp", 1000]]}], dummy=uniform_board(), duration=1.0,
                         pressure=False)
        self.assertEqual(sheet["hp"], 4175.0)
        self.assertAlmostEqual(events(res, "damage", "pumped up")[0][2], 200.25)


class TestGwen(unittest.TestCase):
    def fight(self, geometry="clump", duration=0.5, dummy=None):
        return run("gwen", fx=ONE_CAST, geometry=geometry, dummy=dummy or uniform_board(),
                   duration=duration, pressure=False)[1]

    def test_attacks_add_magic_damage_to_the_target_and_the_cone(self):
        # 15 attack damage x 1.1 = 16.5; MagicDamageCalc1 90 on the target,
        # MagicDamageCalc2 35 on the rest of the packed frontline
        res = self.fight()
        self.assertEqual(by_land(res, "auto"), {0.0: {0: 16.5}})
        self.assertEqual(by_land(res, "on-hit"), {0.0: {0: 90.0}})
        self.assertEqual(by_land(res, "cone"), {0.0: {1: 35.0, 2: 35.0, 3: 35.0}})
        self.assertEqual(events(self.fight("spread"), "damage", "cone"), [])

    def test_the_snip_splits_its_big_part_and_refunds_a_lone_hit(self):
        # MagicDamageCalc3 135 each + GenericCalc1 1300 split: 460 over four
        res = self.fight()
        self.assertEqual(by_land(res, "snip"), {0.25: {0: 460.0, 1: 460.0, 2: 460.0, 3: 460.0}})
        self.assertAlmostEqual(res["probe"]["mana"], 10.0)
        # spread out the line is the target alone: 1435, and RefundManaAmount 50 back
        res = self.fight("spread")
        self.assertEqual(by_land(res, "snip"), {0.25: {0: 1435.0}})
        self.assertAlmostEqual(res["probe"]["mana"], 10.0 + 50.0)
        res = self.fight(dummy=uniform_board(mr=50.0))
        self.assertAlmostEqual(events(res, "damage", "snip")[0][2], 460 * 100 / 150)

    def test_melodic_heart_keeps_attacks_off_her_for_twelve_seconds(self):
        _, res = run("gwen", dummy=one_hitter(pre=100.0, period=1.0), duration=14.0)
        takes = [e[0] for e in events(res, "take")]
        self.assertTrue(takes)
        self.assertGreaterEqual(min(takes), 12.0)
        self.assertGreater(res["denied"], 0.0)

    def test_melodic_heart_lets_spells_through(self):
        # "cannot be targeted by attacks": for UniqueTraitSeconds 12 the attacks
        # (50 every second from 1) are denied, the spells (50 magic every second
        # from 1) land
        dummy = generic_targets(incoming_dps=100.0, physical_share=0.5, target_hp=10.0 ** 6,
                                target_count=1, pressure_interval=1.0)
        _, res = run("gwen", dummy=dummy, duration=13.5)
        attacks = [e[0] for e in events(res, "take") if e[4] == "physical"]
        spells = [e[0] for e in events(res, "take") if e[4] == "magic"]
        self.assertEqual(attacks, [12.0, 13.0])
        self.assertAlmostEqual(res["denied"], 11 * 50.0)
        self.assertEqual(spells, [float(t) for t in range(1, 14)])


class TestJanna(unittest.TestCase):
    def fight(self, geometry="clump", fx=ONE_CAST, duration=0.5, dummy=None):
        return run("janna", fx=fx, geometry=geometry, dummy=dummy or uniform_board(), duration=duration)[1]

    def test_dragons_at_up_to_three_enemies_within_two_hexes(self):
        # MagicDamageCalc2 250; within MissileHexRange 2 of slot 0: 0 1 2 4 packed, 0 1 spread
        self.assertEqual(by_land(self.fight(), "dragons"), {0.25: {0: 250.0, 1: 250.0, 2: 250.0}})
        self.assertEqual(by_land(self.fight("spread"), "dragons"), {0.25: {0: 250.0, 1: 250.0}})
        res = self.fight(dummy=uniform_board(mr=50.0))
        self.assertAlmostEqual(events(res, "damage", "dragons")[0][2], 250 * 100 / 150)

    def test_the_fourth_cast_starts_the_gale_once(self):
        res = self.fight(fx=EVERY_ATTACK, duration=10.0)
        lands = [e[0] for e in events(res, "land")]
        self.assertGreaterEqual(len(lands), 8)
        gale = events(res, "damage", "gale")
        self.assertGreater(min(e[0] for e in gale), lands[3])
        self.assertEqual({e[3] for e in gale}, {0, 1, 2, 3, 4, 5})
        # MagicDamageCalc1 3000 over StormDuration 45 s: 3000 / 45 x 0.25 a tick,
        # and still that after the eighth cast
        for e in gale:
            self.assertAlmostEqual(e[2], 3000 / 45 * 0.25)

    def test_windblessed_knocks_up_the_line_at_combat_start(self):
        # UniqueKnockupDuration 1.75 s at 2 stars (1.25 at 1) on each enemy of the line
        for geometry, struck in (("clump", 4), ("spread", 1)):
            res = self.fight(geometry, fx=(), duration=0.1)
            self.assertAlmostEqual(res["ccTime"], 1.75 * struck)
        _, res = run("janna", star=1, dummy=uniform_board(), duration=0.1)
        self.assertAlmostEqual(res["ccTime"], 1.25 * 4)


class TestLeeSin(unittest.TestCase):
    def fight(self, geometry="clump", fx=ONE_CAST, duration=0.5, dummy=None):
        return run("leesin", fx=fx, geometry=geometry, dummy=dummy or uniform_board(),
                   duration=duration, pressure=False)[1]

    def test_the_first_combo_is_a_slam_and_a_spin(self):
        # PhysicalDamageCalc1: 280 at base attack damage + 20 per 100 AP = 300; 40% within 2 hexes
        res = self.fight()
        self.assertEqual(by_land(res, "dragon slam"), {0.25: {0: 300.0, 1: 120.0, 2: 120.0, 4: 120.0}})
        # PhysicalDamageCalc2 = 1.35 x 300 = 405 in three hits of 135, 50% of each within 1 hex
        spin = events(res, "damage", "tempest spin")
        self.assertEqual([(e[3], e[2]) for e in spin], [(0, 135.0), (1, 67.5)] * 3)
        self.assertEqual(events(res, "damage", "celestial punch"), [])
        # the spin knocks up the target for SpinKnockupDuration 1 s
        self.assertAlmostEqual(res["ccTime"], 1.0)
        res = self.fight("spread")
        self.assertEqual(by_land(res, "dragon slam"), {0.25: {0: 300.0, 1: 120.0}})
        self.assertEqual({e[3] for e in events(res, "damage", "tempest spin")}, {0})
        res = self.fight(dummy=uniform_board(armor=50.0))
        self.assertAlmostEqual(events(res, "damage", "dragon slam")[0][2], 300 * 100 / 150)

    def test_each_cast_adds_a_move_and_the_second_punch_strikes_the_core(self):
        res = self.fight(fx=EVERY_ATTACK, duration=2.3)
        lands = [round(e[0], 6) for e in events(res, "land")]
        self.assertEqual(len(lands), 3)
        moves = {}
        for e in res["trace"]:
            if e[1] == "damage" and e[3] == 0 and e[4] != "auto":
                moves.setdefault(round(e[0], 6), []).append(e[4])
        compact = [[m for i, m in enumerate(seq) if i == 0 or seq[i - 1] != m] for seq in
                   (moves[t] for t in lands)]
        self.assertEqual(compact, [["dragon slam", "tempest spin"],
                                   ["dragon slam", "tempest spin", "celestial punch"],
                                   ["dragon slam", "tempest spin", "celestial punch", "core strike",
                                    "dragon slam"]])
        # PhysicalDamageCalc3 = 2.5 x 300 = 750; the core: PunchBonusPercent 4 x 750 true
        self.assertEqual([e[2] for e in events(res, "damage", "celestial punch")], [750.0, 750.0])
        self.assertEqual([e[2] for e in events(res, "damage", "core strike")], [3000.0])
        res = self.fight(fx=EVERY_ATTACK, duration=2.3, dummy=uniform_board(armor=50.0))
        self.assertEqual([e[2] for e in events(res, "damage", "core strike")], [3000.0])

    def test_a_combo_whose_target_dies_continues_on_arrival(self):
        board = uniform_board()
        board["slots"][0] = dict(board["slots"][0], hp=150.0)
        spec = spec_for("leesin", fx=ONE_CAST, dummy=board, duration=2.0, pressure=False)
        spec["meleeRepositionSeconds"] = 0.5
        _, res = ENGINE.simulate(spec, True)
        land = events(res, "land")[0][0]
        kill = events(res, "kill", target=0)[0][0]
        self.assertEqual(kill, land)
        spin = events(res, "damage", "tempest spin")
        self.assertEqual({e[3] for e in spin if e[2] == 135.0}, {1})
        self.assertAlmostEqual(min(e[0] for e in spin), land + 0.5)


class TestMissFortune(unittest.TestCase):
    def test_twelve_hits_falling_off_to_a_fifth(self):
        # PhysicalDamageCalc1: 225 at base attack damage + 25 per 100 AP = 250;
        # 30% less per hit before, at least 20%: 250, 175, 100, then 50
        for geometry in ("clump", "spread"):
            _, res = run("missfortune", fx=ONE_CAST, geometry=geometry, dummy=uniform_board(), duration=0.5)
            hits = [(e[3], e[2]) for e in events(res, "damage", "pinball")]
            self.assertEqual([slot for slot, _ in hits], [0, 1, 2, 3, 4, 5] * 2)
            self.assertEqual([amount for _, amount in hits], [250.0, 175.0, 100.0] + [50.0] * 9)
        _, res = run("missfortune", fx=ONE_CAST, dummy=uniform_board(armor=50.0), duration=0.5)
        self.assertAlmostEqual(events(res, "damage", "pinball")[0][2], 250 * 100 / 150)

    def test_the_pinball_skips_the_fallen_and_stays_on_a_last_enemy(self):
        board = uniform_board()
        board["slots"][1] = dict(board["slots"][1], hp=100.0)
        _, res = run("missfortune", fx=ONE_CAST, dummy=board, duration=0.5)
        self.assertEqual([e[3] for e in events(res, "damage", "pinball")],
                         [0, 1, 2, 3, 4, 5, 0, 2, 3, 4, 5, 0])
        alone = generic_targets(target_count=1, target_hp=10 ** 6, target_armor=0.0, target_mr=0.0)
        _, res = run("missfortune", fx=ONE_CAST, dummy=alone, duration=0.5)
        hits = events(res, "damage", "pinball")
        self.assertEqual(len(hits), 12)
        # 250 + 175 + 100 + 9 x 50
        self.assertAlmostEqual(sum(e[2] for e in hits), 975.0)


class TestMordekaiser(unittest.TestCase):
    def fight(self, geometry="clump", duration=2.0, dummy=None):
        return run("mordekaiser", fx=ONE_CAST, geometry=geometry, dummy=dummy or uniform_board(),
                   duration=duration, pressure=False)

    def test_the_claw_amplifies_and_pulls_the_nearest_on_its_line(self):
        # MagicDamageCalc3 150 x (1 + ClawBonusDamageAmp 0.25) = 187.5; the pull a 0.5 s stun
        for geometry, slots in (("clump", {0, 1, 2, 3}), ("spread", {0})):
            _, res = self.fight(geometry, duration=0.5)
            self.assertEqual(by_land(res, "claw"), {0.25: {d: 187.5 for d in slots}})
            self.assertAlmostEqual(res["ccTime"], 0.5 * len(slots))

    def test_slams_replace_attacks_for_the_rest_of_combat(self):
        # MagicDamageCalc1 480 on the target, MagicDamageCalc2 105 within SlamRadius 2
        for geometry, splash in (("clump", {1, 2, 4}), ("spread", {1})):
            sheet, res = self.fight(geometry)
            self.assertEqual([e[0] for e in events(res, "damage", "auto")], [0.0])
            slam = events(res, "damage", "slam")
            self.assertEqual([(e[3], e[2]) for e in slam], [(0, 480.0)])
            self.assertEqual({e[3]: e[2] for e in events(res, "damage", "slam splash")},
                             {d: 105.0 for d in splash})
            # the sheet opens without the ultimate's Omnivamp 0.2: it is not an
            # opening stat (Driver::OPENING_AT_START, on for every Set 19 driver)
            self.assertEqual(sheet["omnivamp"], 0.0)
            # UltDuration 60 s holds the bar from the landing: one cast a combat
            self.assertAlmostEqual(res["probe"]["lockUntil"], 60.25)

    def test_durability_holds_for_the_cast_animation(self):
        # a 100 hit through 65 armor is 60.606; 40% Durability makes it 36.364 for the
        # timeline's 1.58 s animation
        _, res = run("mordekaiser", fx=ONE_CAST, dummy=one_hitter(pre=100.0, period=0.25), duration=3.0,
                     timed=True)
        start = events(res, "cast")[0][0]
        for e in events(res, "take"):
            expected = 100 * 100 / 165 * (0.6 if start <= e[0] < start + 1.58 else 1.0)
            self.assertAlmostEqual(e[2], expected)
        self.assertTrue(any(e[0] > start + 1.58 for e in events(res, "take")))


class TestNidalee(unittest.TestCase):
    def test_at_full_health_she_pounces_as_a_cougar(self):
        # MagicDamageCalc2 225, 40% more each pounce: 225, 315, 405, 495, going round the
        # enemies within PounceSearchRadius 2 of the target
        for geometry, slots in (("clump", [0, 1, 2, 4]), ("spread", [0, 1, 0, 1])):
            sheet, res = run("nidalee", fx=ONE_CAST, geometry=geometry, dummy=uniform_board(), duration=0.5,
                             pressure=False)
            pounces = events(res, "damage", "pounce party")
            self.assertEqual([e[3] for e in pounces], slots)
            for e, amount in zip(pounces, (225.0, 315.0, 405.0, 495.0)):
                self.assertAlmostEqual(e[2], amount)
            # the opening sheet shows the human bar she opens with, 45, not the
            # Cougar's she ends the fight with (Driver::OPENING_AT_START)
            self.assertEqual(sheet["manaMax"], 45.0)
            self.assertEqual(events(res, "damage", "javelin"), [])

    def test_the_cougars_bar_is_hers_after_the_first_pounce(self):
        # The Cougar's bar: 45 less CougarManaReduction 15 = 30. The first cast
        # starts at 0 with 45 + the attack's 10 and keeps the 10 over; the
        # attacks at 1.04 and 2.08 bring 10 each, and the second cast starts
        # at 30, a full Cougar bar (a human one would wait for 45). The opening
        # sheet still shows 45: Set 18's rule would have shown 30.
        sheet, res = run("nidalee", fx=ONE_CAST, dummy=uniform_board(), duration=2.2,
                         pressure=False)
        casts = events(res, "cast")
        self.assertEqual([round(e[0], 3) for e in casts], [0.0, 2.083])
        self.assertEqual([e[2] for e in casts], [55.0, 30.0])
        self.assertEqual(sheet["manaMax"], 45.0)

    def test_the_cougar_trades_armor_and_turns_human_below_half(self):
        # a 100 hit: through 65 armor 60.606 as a human, 55 armor 64.516 as the Cougar
        _, res = run("nidalee", fx=ONE_CAST, dummy=one_hitter(pre=100.0, period=0.25), duration=2.0)
        land = events(res, "land")[0][0]
        for e in events(res, "take"):
            self.assertAlmostEqual(e[2], 100 * 100 / (165 if e[0] < land else 155))
        # hits big enough to take her under 50%: back to the human bar and armor
        sheet, res = run("nidalee", fx=ONE_CAST, dummy=one_hitter(pre=900.0, period=0.5), duration=1.6)
        takes = events(res, "take")
        under = next(e for e in takes if e[5] < 0.5 * 2160)
        later = [e for e in takes if e[0] > under[0]]
        self.assertTrue(later)
        for e in later:
            self.assertAlmostEqual(e[2], 900 * 100 / 165)
        self.assertEqual(sheet["manaMax"], 45.0)

    def test_dance_of_life_below_three_quarters(self):
        # HealthCalc1 525; MagicDamageCalc1 540 on the target; NumFlowers 3 x
        # MagicDamageCalc3 120 within AOEHexRange 1 of it (0 and 1 packed, 0 spread)
        for geometry, bloom in (("clump", {0, 1}), ("spread", {0})):
            _, res = run("nidalee", geometry=geometry, dummy=one_hitter(pre=400.0, period=0.5, attackers=2),
                         duration=2.5)
            land = events(res, "land")[0][0]
            cast = events(res, "cast")[0]
            self.assertLess(cast[5], 0.75 * 2160)
            self.assertEqual([e[2] for e in events(res, "heal", "dance of life")], [525.0])
            self.assertEqual(events(res, "damage", "pounce party"), [])
            # slot 0 has 110 magic resist, slot 1 50
            javelin = events(res, "damage", "javelin")
            self.assertEqual([e[0] for e in javelin], [land])
            self.assertAlmostEqual(javelin[0][2], 540 * 100 / 210)
            flowers = events(res, "damage", "flowers")
            self.assertEqual(len(flowers), 3 * len(bloom))
            mr = {0: 110, 1: 50}
            for e in flowers:
                self.assertIn(e[3], bloom)
                self.assertAlmostEqual(e[2], 120 * 100 / (100 + mr[e[3]]))


class TestApheliosHeartsteel(unittest.TestCase):
    def test_the_upgrade_starts_combat_with_five_chakrams(self):
        # Heartsteel (3), his first Bias: HeartsteelStan_CombatStartChakrams 5,
        # each adding PhysicalDamageCalc3 12 to every attack from the first
        for traits, held in (([], 0), ([("DA_Heartsteel19", 1)], 0), ([("DA_Heartsteel19", 2)], 5)):
            with self.subTest(traits=traits):
                _, res = run("aphelios", traits=traits, dummy=uniform_board(), duration=0.5,
                             pressure=False)
                first = [e for e in events(res, "damage", "chakrams") if e[0] == 0.0]
                if not held:
                    self.assertEqual(first, [])
                    continue
                self.assertEqual(len(first), 1)
                self.assertAlmostEqual(first[0][2], 12 * held)


if __name__ == "__main__":
    unittest.main()
