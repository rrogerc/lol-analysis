"""Set 19 drivers, slice c3b: K'Sante, Kai'Sa, Malzahar, Senna, Swain,
Syndra, Tibbers and Viego.

Every expected number is written from the 2 star card values the data
prints (tft/engine/driver-guide.md, section 2), with the arithmetic beside
it. Fights use the bench's untimed cast rules unless a test says otherwise:
a cast lands 0.25 s after it starts and locks mana for a second.
"""

import math
import unittest

from tft.tests.helpers19 import (ENGINE, events, kit, one_hitter, rows, run, spec_for,
                                 uniform_board)

FULL = [{"startingMana": 500}]


def fight(spec):
    """Run a spec the test has edited: (sheet, result)."""
    return ENGINE.simulate(spec, True)


def hits(res, src, target=None):
    return [e for e in events(res, "damage", src) if target is None or e[3] == target]


def attack_times(res):
    return [e[0] for e in events(res, "attack")]


def board(count, **slot):
    """The standard board cut to its first `count` slots, each at `slot`."""
    full = uniform_board(**slot)
    return dict(full, slots=full["slots"][:count])


def single_blow(pre, at=1.0):
    """Dummies that cannot die and have no armor; slot 0 hits once, for
    `pre`, at `at` seconds, and not again within any fight here."""
    dummy = one_hitter(pre=pre, period=100.0)
    for slot in dummy["slots"]:
        slot["attackStart"] = at
        slot["armor"] = 0.0
        slot["mr"] = 0.0
    return dummy


class TestKSante(unittest.TestCase):

    def test_shield_and_slam_are_the_two_star_numbers(self):
        _, res = run("ksante", fx=FULL, dummy=uniform_board(armor=50.0), duration=1.0, pressure=False)
        # ShieldCalc1 is 650 per 100 ability power at 2 stars
        self.assertEqual([e[2] for e in events(res, "shield", "shield")], [650.0])
        # PhysicalDamageCalc1 is 225 at base attack damage; through 50 armor: 225 * 100 / 150
        slam = hits(res, "slam")
        self.assertEqual([e[3] for e in slam], [0])
        self.assertAlmostEqual(slam[0][2], 225 * 100 / 150)

    def test_the_charge_stuns_the_target_and_the_line_it_pushes_through(self):
        # a line: the packed frontline (slots 0-3) in the clump, the target alone spread
        # out; StunDuration is 1.25 s each
        for geometry, stunned in (("clump", 4), ("spread", 1)):
            with self.subTest(geometry=geometry):
                _, res = run("ksante", fx=FULL, geometry=geometry, dummy=uniform_board(),
                             duration=1.0, pressure=False)
                self.assertAlmostEqual(res["ccTime"], stunned * 1.25)

    def test_the_shield_holds_the_mana_for_its_duration(self):
        # the cast starts at 0 and lands at 0.25; ShieldDuration is 4 s
        _, res = run("ksante", fx=FULL, dummy=uniform_board(), duration=2.0, pressure=False)
        self.assertEqual(res["castTimes"], [0.0])
        self.assertAlmostEqual(res["probe"]["lockUntil"], 0.25 + 4.0)

    def test_a_broken_shield_releases_the_mana(self):
        # one blow at 2 s, after the charge's stun on its attacker (0.25 + 1.25) is over:
        # 1500 through his 50 armor is 1000, more than the 650 shield. The lock, due to
        # hold until 4.25, ends with the shield at 2.0
        spec = spec_for("ksante", fx=FULL, dummy=single_blow(1500.0, at=2.0), duration=3.0)
        spec["kits"]["base"]["stats"]["armor"] = 50   # the data's own, written out
        _, res = fight(spec)
        self.assertEqual([(e[0], round(e[2], 6)) for e in events(res, "take")], [(2.0, 1000.0)])
        self.assertAlmostEqual(res["probe"]["lockUntil"], 2.0)

    def test_the_stun_denies_the_target_attacks(self):
        # the same blow due at 1 s falls inside the stun (0.25 to 1.5) and never lands
        _, res = fight(spec_for("ksante", fx=FULL, dummy=single_blow(1500.0, at=1.0), duration=3.0))
        self.assertEqual(events(res, "take"), [])
        self.assertGreater(res["denied"], 0.0)


class TestKaisa(unittest.TestCase):

    def test_every_third_attack_fires_the_missiles_split_by_the_rows(self):
        # PhysicalDamageCalc1 is 50 at base attack damage + 9 per 100 ability power: 59.
        # 3 missiles, half on the target, the rest over up to 2 enemies within 2 hexes.
        # Clump: slots 1 and 2 are in reach; spread: slot 1 alone.
        expected = {"clump": {0: 3 * 0.5 * 59, 1: 3 * 0.5 / 2 * 59, 2: 3 * 0.5 / 2 * 59},
                    "spread": {0: 3 * 0.5 * 59, 1: 3 * 0.5 * 59}}
        for geometry, per_slot in expected.items():
            with self.subTest(geometry=geometry):
                _, res = run("kaisa", geometry=geometry, dummy=uniform_board(), duration=8.5,
                             pressure=False)
                attacks = attack_times(res)
                volleys = sorted({e[0] for e in hits(res, "missiles")})
                self.assertEqual(volleys, [attacks[2], attacks[5]])
                first = [e for e in hits(res, "missiles") if e[0] == volleys[0]]
                self.assertEqual({e[3]: e[2] for e in first}, per_slot)

    def test_missiles_through_armor(self):
        # the target's share through 50 armor: 1.5 * 59 * 100 / 150
        _, res = run("kaisa", dummy=uniform_board(armor=50.0), duration=3.0, pressure=False)
        self.assertAlmostEqual(hits(res, "missiles", 0)[0][2], 1.5 * 59 * 100 / 150)

    def test_with_nobody_in_reach_every_missile_hits_the_target(self):
        # one enemy on the board: all 3 missiles on it, 3 * 59
        _, res = run("kaisa", dummy=board(1), duration=3.0, pressure=False)
        self.assertEqual([(e[3], e[2]) for e in hits(res, "missiles")], [(0, 3 * 59)])

    def test_casts_stack_attack_speed_and_hold_no_attack(self):
        # 10 mana an attack fills the 30 mana bar on attacks 3, 6, ...; each cast adds
        # ASOnCast 15% to her 0.75 base for the rest of combat
        _, res = run("kaisa", dummy=uniform_board(), duration=8.5, pressure=False)
        attacks = attack_times(res)
        self.assertEqual(res["castTimes"], [attacks[2], attacks[5]])
        self.assertAlmostEqual(attacks[1] - attacks[0], 1 / 0.75)
        self.assertAlmostEqual(attacks[3] - attacks[2], 1 / (0.75 * 1.15))
        self.assertAlmostEqual(attacks[6] - attacks[5], 1 / (0.75 * 1.30))
        # no cast animation on file: the cast takes no time; mana keeps its second
        self.assertEqual(res["probe"]["castingUntil"], attacks[5])
        self.assertAlmostEqual(res["probe"]["lockUntil"], attacks[5] + 1.0)

    def test_with_her_timeline_the_cast_still_holds_no_attack(self):
        _, res = run("kaisa", fx=FULL, dummy=uniform_board(), duration=1.0, pressure=False,
                     timed=True)
        self.assertEqual(len(res["castTimes"]), 1)
        self.assertEqual(res["probe"]["castingUntil"], res["castTimes"][0])


class TestMalzahar(unittest.TestCase):

    def test_beam_and_explosions_are_the_two_star_numbers(self):
        # MagicDamageCalc1 415 over 2 s in quarter-second hits: 8 of 415 / 8;
        # MagicDamageCalc2 54 per explosion, 4 of them
        _, res = run("malzahar", fx=FULL, dummy=uniform_board(), duration=3.0, pressure=False)
        beam = hits(res, "beam", 0)
        self.assertEqual(len(beam), 8)
        for e in beam:
            self.assertAlmostEqual(e[2], 415 / 8)
        self.assertEqual([e[2] for e in hits(res, "explosions", 0)], [54.0] * 4)

    def test_each_explosion_shreds_before_it_hits(self):
        # 50 magic resist; the first beam hit lands before any explosion: 51.875 * 100 / 150.
        # The first explosion shreds 30% first, to 35: 54 * 100 / 135; so is every beam
        # hit after it: 51.875 * 100 / 135
        _, res = run("malzahar", fx=FULL, dummy=uniform_board(mr=50.0), duration=3.0, pressure=False)
        beam = hits(res, "beam", 0)
        self.assertAlmostEqual(beam[0][2], 415 / 8 * 100 / 150)
        self.assertAlmostEqual(hits(res, "explosions", 0)[0][2], 54 * 100 / 135)
        for e in beam[1:]:
            self.assertAlmostEqual(e[2], 415 / 8 * 100 / 135)

    def test_four_explosions_over_the_beam_in_a_one_hex_area(self):
        # the cast lands at 0.25; the beam runs 2 s, exploding at the end of each quarter
        for geometry, slots in (("clump", {0, 1}), ("spread", {0})):
            with self.subTest(geometry=geometry):
                _, res = run("malzahar", fx=FULL, geometry=geometry, dummy=uniform_board(),
                             duration=3.0, pressure=False)
                land = events(res, "land")[0][0]
                self.assertEqual(land, 0.25)
                blasts = hits(res, "explosions")
                self.assertEqual(sorted({e[0] for e in blasts}),
                                 [land + 0.5, land + 1.0, land + 1.5, land + 2.0])
                self.assertEqual({e[3] for e in blasts}, slots)
                self.assertEqual({e[3] for e in hits(res, "beam")}, {0})

    def test_the_beam_lands_as_quarter_second_hits(self):
        self.assertEqual(kit("malzahar")["dotCritPeriods"], {"beam": 0.25})

    def test_composer_holds_no_instruments(self):
        # 3% ability power per instrument, double for him, times the none the fight holds
        sheet, _ = run("malzahar", dummy=uniform_board(), duration=0.5, pressure=False)
        self.assertEqual(sheet["ap"], 100.0)


class TestSenna(unittest.TestCase):

    def test_blast_then_detonation_then_amp(self):
        # through 50 armor. PhysicalDamageCalc1: 265 at base attack damage + 35 per 100
        # ability power = 300 -> 200. PhysicalDamageCalc2 is 1.5 times that: 450 -> 300.
        # Each detonation adds BonusDA 8% amp, from after its own hit.
        _, res = run("senna", fx=FULL, dummy=uniform_board(armor=50.0), duration=9.0, pressure=False)
        ability = [(e[4], round(e[2], 6)) for e in events(res, "damage") if e[4] != "auto"]
        self.assertEqual(ability[:4], [("blast", 200.0), ("detonation", 300.0),
                                       ("blast", round(200 * 1.08, 6)),
                                       ("detonation", round(300 * 1.08, 6))])

    def test_killing_a_marked_enemy_grants_the_amp(self):
        # slot 0 has 450: her first attack (82.5 * 1.1 crit expected) and the blast (300)
        # leave it marked at 59.25, and her next attack kills it. The next cast is on
        # slot 1, unmarked: a blast with 8% amp, 300 * 1.08
        dummy = uniform_board()
        dummy["slots"][0] = dict(dummy["slots"][0], hp=450.0)
        _, res = run("senna", fx=FULL, dummy=dummy, duration=6.0, pressure=False)
        self.assertEqual([e[4] for e in events(res, "kill")], ["auto"])
        self.assertAlmostEqual(hits(res, "blast", 0)[0][2], 300.0)
        self.assertAlmostEqual(hits(res, "blast", 1)[0][2], 300 * 1.08)

    def test_the_mark_runs_out(self):
        # with the mark lasting 1 s, the second cast finds none and blasts again
        spec = spec_for("senna", fx=FULL, dummy=uniform_board(), duration=4.0, pressure=False)
        rows(spec, Duration=1.0)
        _, res = fight(spec)
        self.assertEqual(len(res["castTimes"]), 2)
        self.assertEqual([e[4] for e in events(res, "damage") if e[4] != "auto"], ["blast", "blast"])


class TestSwain(unittest.TestCase):

    def test_demon_form_is_the_two_star_numbers(self):
        # HealthCalc1: 275 max health per 100 ability power at 2 stars.
        # MagicDamageCalc1: 30 a second, paid every 0.5 s: 15 a pulse; through 50 MR, 10.
        sheet, res = run("swain", fx=FULL, dummy=uniform_board(mr=50.0), duration=2.0, pressure=False)
        self.assertEqual(res["castTimes"], [0.0])
        self.assertEqual(res["probe"]["maxHp"] - sheet["hp"], 275.0)
        for e in hits(res, "demon form"):
            self.assertAlmostEqual(e[2], 30 * 0.5 * 100 / 150)

    def test_pulses_reach_adjacent_enemies_every_half_second(self):
        # lands at 0.25; the first pulse comes one tick rate later
        for geometry, slots in (("clump", {0, 1}), ("spread", {0})):
            with self.subTest(geometry=geometry):
                _, res = run("swain", fx=FULL, geometry=geometry, dummy=uniform_board(),
                             duration=2.0, pressure=False)
                pulses = hits(res, "demon form")
                self.assertEqual(sorted({e[0] for e in pulses}), [0.75, 1.25, 1.75])
                self.assertEqual({e[3] for e in pulses}, slots)

    def test_a_later_cast_heals_and_grows_the_damage(self):
        # a 20 mana bar and one 600 blow at 1 s (400 through his 50 armor) bring a second
        # cast at 1.25, landing at 1.5: it heals HealthCalc2, 350 (he is missing 400),
        # and every pulse after it pays (30 + MagicDamageCalc2 8) * 0.5 = 19
        spec = spec_for("swain", fx=FULL, dummy=single_blow(600.0), duration=2.5)
        spec["kits"]["base"]["stats"]["mana"] = 20
        _, res = fight(spec)
        self.assertEqual(res["castTimes"], [0.0, 1.25])
        self.assertEqual([e[2] for e in events(res, "heal", "demon heal")], [350.0])
        before = [e[2] for e in hits(res, "demon form", 0) if e[0] < 1.5]
        after = [e[2] for e in hits(res, "demon form", 0) if e[0] > 1.5]
        self.assertEqual(before, [15.0, 15.0])
        self.assertEqual(after, [19.0, 19.0])


class TestSyndra(unittest.TestCase):

    def test_spike_and_bounce_are_the_two_star_numbers(self):
        # through 50 MR: MagicDamageCalc1 525 * 100 / 150, MagicDamageCalc2 165 * 100 / 150
        _, res = run("syndra", fx=FULL, dummy=uniform_board(mr=50.0), duration=1.0, pressure=False)
        self.assertEqual([(e[3], round(e[2], 6)) for e in hits(res, "spike")], [(0, 350.0)])
        self.assertEqual([(e[3], round(e[2], 6)) for e in hits(res, "bounce")], [(4, 110.0)])

    def test_the_bounce_goes_behind_the_target(self):
        # behind slot 0 is the backline; slot 4 is the nearer of the two in both formations
        for geometry in ("clump", "spread"):
            with self.subTest(geometry=geometry):
                _, res = run("syndra", fx=FULL, geometry=geometry, dummy=uniform_board(),
                             duration=1.0, pressure=False)
                self.assertEqual([e[3] for e in hits(res, "bounce")], [4])

    def test_with_nobody_behind_the_bounce_goes_to_the_nearest_other(self):
        for geometry in ("clump", "spread"):
            with self.subTest(geometry=geometry):
                _, res = run("syndra", fx=FULL, geometry=geometry, dummy=board(4), duration=1.0,
                             pressure=False)
                self.assertEqual([e[3] for e in hits(res, "bounce")], [1])

    def test_a_fallen_backliner_sends_the_bounce_to_the_other(self):
        # slot 4 has 100, less than the 165 bounce: the next cast bounces to slot 5
        dummy = uniform_board()
        dummy["slots"][4] = dict(dummy["slots"][4], hp=100.0)
        _, res = run("syndra", fx=FULL, dummy=dummy, duration=5.0, pressure=False)
        self.assertEqual([e[3] for e in hits(res, "bounce")][:2], [4, 5])

    def test_a_lethal_spike_still_bounces(self):
        dummy = uniform_board()
        dummy["slots"][0] = dict(dummy["slots"][0], hp=100.0)
        _, res = run("syndra", fx=FULL, dummy=dummy, duration=1.0, pressure=False)
        self.assertEqual([e[4] for e in events(res, "kill")], ["spike"])
        self.assertEqual([e[3] for e in hits(res, "bounce")], [4])


class TestTibbers(unittest.TestCase):
    """His base health is a medium-confidence override: the tests read it
    from the spec and pin only the ability's own numbers."""

    def blow(self, fraction):
        """A fight in which one blow at 1 s leaves him at `fraction` of his
        health: (spec, result)."""
        spec = spec_for("tibbers", duration=1.0)
        hp, armor = spec["kits"]["base"]["hpStar"], spec["kits"]["base"]["stats"]["armor"]
        spec = spec_for("tibbers", dummy=single_blow((1 - fraction) * hp * (100 + armor) / 100),
                        duration=12.0)
        spec["kits"]["base"]["stats"]["mana"] = 1000    # no cast: the passive alone
        return spec, fight(spec)[1]

    def test_the_shield_is_the_two_star_number_and_holds_the_mana(self):
        # ShieldCalc1 is 650 per 100 ability power at 2 stars; ShieldDuration 4 s from
        # the landing at 0.25
        _, res = run("tibbers", fx=FULL, dummy=uniform_board(), duration=2.0, pressure=False)
        self.assertEqual([e[2] for e in events(res, "shield", "shield")], [650.0])
        self.assertAlmostEqual(res["probe"]["lockUntil"], 0.25 + 4.0)

    def test_the_enrage_at_thirty_percent(self):
        spec, res = self.blow(0.25)
        # EnrageHealth: 500 max health at 2 stars, filled
        self.assertEqual(res["probe"]["maxHp"], spec["kits"]["base"]["hpStar"] + 500)
        self.assertEqual([e[1] for e in res["trace"] if e[0] == 1.0], ["take"])
        # EnrageAD 100%: his 75 attack damage (1.1 crit expected) doubles, against no armor
        autos = [e[2] for e in hits(res, "auto")]
        self.assertAlmostEqual(autos[0], 75 * 1.1)
        for amount in autos[1:]:
            self.assertAlmostEqual(amount, 75 * 2 * 1.1)
        # EnrageAS 200%, decaying over 6 s from the enrage at 1.0, stepped on the ticks:
        # the attack at 1/0.65 s is the first at the new speed, read at the 1.5 s tick
        attacks = attack_times(res)
        self.assertAlmostEqual(attacks[1], 1 / 0.65)
        self.assertAlmostEqual(attacks[2] - attacks[1], 1 / (0.65 * (1 + 2 * (1 - 0.5 / 6))))
        # gone by 7.0 s: the base period again
        late = [b - a for a, b in zip(attacks, attacks[1:]) if a > 7.0]
        self.assertTrue(late)
        for gap in late:
            self.assertAlmostEqual(gap, 1 / 0.65)

    def test_no_enrage_above_thirty_percent(self):
        spec, res = self.blow(0.5)
        self.assertEqual(res["probe"]["maxHp"], spec["kits"]["base"]["hpStar"])
        for amount in [e[2] for e in hits(res, "auto")]:
            self.assertAlmostEqual(amount, 75 * 1.1)

    def test_a_cast_while_enraged_restarts_the_attack_speed(self):
        # the same blow with his own bar: the damage it deals fills the bar, and he
        # casts on the third attack after the enrage. The decay restarts at the
        # landing, so the next attack's speed is read at the 3.25 s tick from there.
        spec, _ = self.blow(0.25)
        spec["kits"]["base"]["stats"]["mana"] = 100
        _, res = fight(spec)
        self.assertEqual(len(res["castTimes"]), 1)
        land = events(res, "land")[0][0]
        attacks = attack_times(res)
        after = [t for t in attacks if t > land]
        self.assertEqual(math.floor(after[0] / 0.25) * 0.25, 3.25)
        self.assertAlmostEqual(after[1] - after[0],
                               1 / (0.65 * (1 + 2 * (1 - (3.25 - land) / 6))))


class TestViego(unittest.TestCase):

    def test_ten_swords_impale_the_target(self):
        # PhysicalDamageCalc1: 40 at base attack damage + 5 per 100 ability power = 45 per
        # sword; NumBaseSwords 10. Through 50 armor: 45 * 100 / 150 = 30 each
        for geometry in ("clump", "spread"):
            with self.subTest(geometry=geometry):
                _, res = run("viego", fx=FULL, geometry=geometry, dummy=uniform_board(armor=50.0),
                             duration=1.0, pressure=False)
                land = events(res, "land")[0][0]
                swords = hits(res, "swords")
                self.assertEqual(len(swords), 10)
                self.assertEqual({(e[0], e[3]) for e in swords}, {(land, 0)})
                for e in swords:
                    self.assertAlmostEqual(e[2], 45 * 100 / 150)

    def test_a_sword_for_every_so_many_takedowns(self):
        # slot 0 has 300 and falls to the first cast; with a sword for every takedown the
        # next cast has 11, with the data's 8 it still has 10
        dummy = uniform_board()
        dummy["slots"][0] = dict(dummy["slots"][0], hp=300.0)
        for per, expected in ((1.0, 11), (8.0, 10)):
            with self.subTest(kills_to_gain_sword=per):
                spec = spec_for("viego", fx=FULL, dummy=dummy, duration=8.0, pressure=False)
                rows(spec, KillsToGainSword=per)
                _, res = fight(spec)
                self.assertEqual([e[4] for e in events(res, "kill")], ["swords"])
                on_next = hits(res, "swords", 1)
                self.assertEqual(len([e for e in on_next if e[0] == on_next[0][0]]), expected)


class TestKSanteHeartsteel(unittest.TestCase):
    def test_the_upgrade_adds_resists_and_damage_on_attack(self):
        # His armor and magic resist are 50; Heartsteel (1) adds the trait's own
        # KSanteArmorMR 8. Heartsteel (3), his first Bias, also adds
        # HeartsteelStan_ArmorMR 25, and every attack adds PhysicalDamageCalc2:
        # 0.75 of his armor plus magic resist, 0.75 x (83 + 83) = 124.5, through
        # no armor
        low, res_low = run("ksante", traits=[("DA_Heartsteel19", 1)], dummy=uniform_board(),
                           duration=2.0, pressure=False)
        high, res_high = run("ksante", traits=[("DA_Heartsteel19", 2)], dummy=uniform_board(),
                             duration=2.0, pressure=False)
        self.assertEqual((low["armor"], low["mr"]), (50.0 + 8, 50.0 + 8))
        self.assertEqual((high["armor"], high["mr"]), (50.0 + 8 + 25, 50.0 + 8 + 25))
        self.assertEqual(events(res_low, "damage", "heartsteel"), [])
        attacks = [e[0] for e in events(res_high, "attack")]
        extra = events(res_high, "damage", "heartsteel")
        self.assertEqual([e[0] for e in extra], attacks)
        for e in extra:
            self.assertAlmostEqual(e[2], 0.75 * (83 + 83))
        _, bare = run("ksante", dummy=uniform_board(), duration=2.0, pressure=False)
        self.assertEqual(events(bare, "damage", "heartsteel"), [])


if __name__ == "__main__":
    unittest.main()
