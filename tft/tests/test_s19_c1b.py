"""Set 19 drivers, slice c1b: Olaf, Sett, Taric, Varus, Yunara, Ziggs, Zoe.

Expected numbers are worked by hand from the units' card values (the
tooltip number at 100 ability power and base stats) and the star scaling:
attack damage x1.5 and health x1.8 at 2 stars. A unit's basic attack at
base crit carries the expected value 1 + 0.25 * 0.4 = 1.1.
"""

import copy
import unittest

from tft.tests.helpers19 import ENGINE, events, kit, one_hitter, run, spec_for, uniform_board

ONE_CAST = [{"startingMana": 500}]


def fight(spec):
    return ENGINE.simulate(spec, True)


def blows(spec, *hits, debuffs=None):
    """The fight's pressure reduced to single blows: (seconds, attack damage)
    per frontliner in slot order, each swinging once; nothing else ever
    swings, casts or gains mana. Wound, Sunder and Shred on the unit are
    `debuffs` (none by default)."""
    spec = copy.deepcopy(spec)
    spec["pressure"] = True
    spec["enemyDebuffs"] = dict(debuffs or {})
    for i, slot in enumerate(spec["dummies"]["slots"]):
        at, ad = hits[i] if i < len(hits) else (0.0, 0.0)
        slot.update(ad=ad, ability=0.0, manaMax=0.0, manaStart=0.0, manaPerAttack=0.0,
                    manaFromDamage=False, attackStart=at, streams=1)
        slot["as"] = 0.01
    spec["dummies"]["critEv"] = 1.0
    return spec


def damage_on(res, src):
    return [(e[0], e[3], e[2]) for e in events(res, "damage", src)]


class TestOlaf(unittest.TestCase):
    def setUp(self):
        self.k = kit("Olaf", 2)

    def spec(self, **kw):
        return spec_for("Olaf", star=2, dummy=uniform_board(), duration=kw.pop("duration", 10.0), **kw)

    def test_the_data_olaf_is_read_from(self):
        rows = self.k["rows"]
        self.assertEqual(self.k["hpStar"], 1170.0)              # 650 * 1.8
        self.assertEqual(self.k["stats"]["mana"], 0)
        self.assertEqual((rows["BonusAS"], rows["HealthDrainPercent"], rows["HealthDrainTickRate"],
                          rows["HealthDrainTimer"]), (1.0, 0.22, 0.5, 1.0))

    def test_every_attack_heals_the_card_amount(self):
        # HealthCalc1 at 2 stars: 16 per 100 ability power + 1% of 1170 max Health = 27.7.
        # One early blow leaves him far more than that short, and no Wound.
        _, res = fight(blows(self.spec(), (0.1, 500.0)))
        heals = events(res, "heal", "on attack")
        attacks = events(res, "attack")
        self.assertGreater(len(attacks), 3)
        # the attack at 0 s finds him at full health; every later one heals
        self.assertEqual([e[0] for e in heals], [e[0] for e in attacks[1:]])
        for e in heals:
            self.assertAlmostEqual(e[2], 16 + 0.01 * 1170)

    def test_the_first_lethal_blow_revives_him_to_full_with_double_attack_speed(self):
        spec = self.spec()
        spec["kits"]["base"]["calcs"]["HealthCalc1"]["terms"] = [{"type": "flat", "value": 0, "op": "add"}]
        _, res = fight(blows(spec, (1.0, 10.0 ** 6)))
        revive = events(res, "heal", "revive")
        self.assertEqual([e[0] for e in revive], [1.0])
        self.assertAlmostEqual(revive[0][2], 1170.0)            # from nothing to full, no Wound
        self.assertAlmostEqual(revive[0][5], 1170.0)
        # attack speed 0.6 before; 0.6 * (1 + 100%) = 1.2 from the next attack on
        times = [e[0] for e in events(res, "attack")]
        self.assertAlmostEqual(times[1] - times[0], 1 / 0.6)
        after = [t for t in times if t > 1.0]
        self.assertGreater(len(after), 3)
        for a, b in zip(after[1:], after[2:]):
            self.assertAlmostEqual(b - a, 1 / 1.2)
        # The drain starts 1 s after the revive, 22% * 0.5 = 11% of 1170 = 128.7 every
        # 0.5 s: after nine steps (2.0 s to 6.0 s) 1170 - 9 * 128.7 = 11.7 is left, and
        # the tenth, at 6.5 s, kills him for good.
        self.assertTrue(res["died"])
        self.assertAlmostEqual(res["aliveTime"], 6.5)
        self.assertEqual(len(revive), 1)

    def test_the_drain_steps_are_health_lost(self):
        spec = self.spec()
        spec["kits"]["base"]["calcs"]["HealthCalc1"]["terms"] = [{"type": "flat", "value": 0, "op": "add"}]
        _, res = fight(blows(spec, (1.0, 10.0 ** 6)))
        # Nothing else touches his health after the revive, so the attacks show
        # it: full at 1.67 s (the drain waits a second), and at 3.33 s three
        # steps (2.0, 2.5, 3.0 s) of 11% of 1170 below full.
        attacks = events(res, "attack")
        first = [e[5] for e in attacks if 1.0 < e[0] < 2.0]
        third = [e[5] for e in attacks if 3.0 < e[0] < 3.5]
        self.assertEqual(len(first), 1)
        self.assertEqual(len(third), 1)
        self.assertAlmostEqual(first[0], 1170.0)
        self.assertAlmostEqual(third[0], 1170 - 3 * 0.11 * 1170)

    def test_wound_cuts_the_revive_heal(self):
        _, res = fight(blows(self.spec(), (1.0, 10.0 ** 6), debuffs={"wound": 0.33}))
        revive = events(res, "heal", "revive")
        self.assertAlmostEqual(revive[0][2], 1170 * (1 - 0.33))

    def test_a_second_lethal_blow_kills_him(self):
        _, res = fight(blows(self.spec(), (1.0, 10.0 ** 6), (1.5, 10.0 ** 6)))
        self.assertEqual(len(events(res, "heal", "revive")), 1)
        self.assertEqual([e[0] for e in events(res, "died")], [1.5])

    def test_he_never_casts(self):
        _, res = run("Olaf", dummy=uniform_board(), duration=10.0)
        self.assertEqual(res["casts"], 0)


class TestSett(unittest.TestCase):
    def test_his_passive_raises_max_health_by_thirty_percent(self):
        # 700 * 1.8 = 1260 at 2 stars, times BonusMaxHealth 1.3 = 1638
        _, res = run("Sett", dummy=uniform_board(), duration=1.0, pressure=False)
        self.assertAlmostEqual(res["probe"]["maxHp"], 1260 * 1.3)

    def test_two_strikes_of_seven_percent_max_health(self):
        # PhysicalDamageCalc1: 7% of 1638 = 114.66 each, through 50 armor: * 100 / 150
        _, res = run("Sett", fx=ONE_CAST, dummy=uniform_board(armor=50.0), duration=1.0, pressure=False)
        land = events(res, "land")[0][0]
        strikes = damage_on(res, "strike")
        self.assertEqual([(t, d) for t, d, _ in strikes], [(land, 0), (land, 0)])
        for _, _, amount in strikes:
            self.assertAlmostEqual(amount, 0.07 * 1638 * 100 / 150)

    def test_the_heal_is_the_card_number_at_his_raised_health(self):
        # HealthCalc1: 210 per 100 ability power + 4% of 1638 = 275.52; a blow before
        # the cast leaves him well short of it, and no Wound.
        spec = spec_for("Sett", star=2, fx=ONE_CAST, dummy=uniform_board(), duration=1.0)
        _, res = fight(blows(spec, (0.1, 1000.0)))
        heal = events(res, "heal", "live my life")
        self.assertEqual(len(heal), 1)
        self.assertAlmostEqual(heal[0][2], 210 + 0.04 * 1638)


class TestTaric(unittest.TestCase):
    def spec(self):
        # 30 starting mana + 60 fills the 90 bar once, at 0 s
        return spec_for("Taric", star=2, fx=[{"startingMana": 60}], dummy=uniform_board(), duration=3.0)

    def test_the_shield_and_its_copy_on_an_ally(self):
        # ShieldCalc1: 350 per 100 ability power at 2 stars, for Duration 4 s
        _, res = fight(blows(self.spec()))
        shield = events(res, "shield", "good reverberations")
        self.assertEqual(len(shield), 1)
        self.assertAlmostEqual(shield[0][2], 350.0)
        self.assertAlmostEqual(res["allyShield"], 350.0)

    def test_mana_is_locked_while_the_shield_stands(self):
        # lands at 0.25 s (no timeline), so the lock holds to 0.25 + 4 = 4.25 s
        _, res = fight(blows(self.spec()))
        self.assertEqual(res["casts"], 1)
        self.assertAlmostEqual(res["probe"]["lockUntil"], 4.25)

    def test_the_lock_counts_from_the_timelines_landing(self):
        # TFTraits: the effect lands 0.26 s into a 0.77 s animation, so the
        # shield's 4 s lock runs to 4.26 s, past the animation's own 0.77 s
        spec = spec_for("Taric", star=2, fx=[{"startingMana": 60}], dummy=uniform_board(), duration=3.0,
                        timed=True)
        _, res = fight(blows(spec))
        start = events(res, "cast")[0][0]
        land = events(res, "land")[0][0]
        self.assertAlmostEqual(land - start, 0.26)
        self.assertAlmostEqual(res["probe"]["lockUntil"], land + 4)
        self.assertGreater(res["probe"]["lockUntil"], start + 0.77)

    def test_a_broken_shield_releases_the_lock(self):
        # a 1000 blow at 2 s spends the 350 shield; the lock falls back to that
        # moment (the cast's own lock ended at 1 s)
        _, res = fight(blows(self.spec(), (2.0, 1000.0)))
        self.assertEqual([e[0] for e in events(res, "take")], [2.0])
        self.assertGreater(res["hpLeft"], 0.0)
        self.assertAlmostEqual(res["probe"]["lockUntil"], 2.0)


class TestVarus(unittest.TestCase):
    def test_the_volley_and_its_splash_through_armor(self):
        # PhysicalDamageCalc1 at 2 stars: 370 at base attack damage + 45 per 100 ability
        # power = 415; the splash is half, 207.5. Through 50 armor: * 100 / 150.
        _, res = run("Varus", fx=ONE_CAST, dummy=uniform_board(armor=50.0), duration=1.0, pressure=False)
        self.assertEqual([(d, round(a, 6)) for _, d, a in damage_on(res, "arrows")],
                         [(0, round(415 * 100 / 150, 6))])
        self.assertEqual([(d, round(a, 6)) for _, d, a in damage_on(res, "arrows splash")],
                         [(1, round(207.5 * 100 / 150, 6))])

    def test_the_splash_reaches_one_hex_from_the_target(self):
        for geometry, slots in (("clump", {1}), ("spread", set())):
            with self.subTest(geometry=geometry):
                _, res = run("Varus", fx=ONE_CAST, geometry=geometry, dummy=uniform_board(), duration=1.0,
                             pressure=False)
                land = events(res, "land")[0][0]
                self.assertEqual({d for t, d, _ in damage_on(res, "arrows splash") if t == land}, slots)
                self.assertEqual({d for t, d, _ in damage_on(res, "arrows") if t == land}, {0})


class TestYunara(unittest.TestCase):
    def test_each_orb_deals_the_card_number(self):
        # PhysicalDamageCalc1 at 2 stars: 20 at base attack damage + 5 per 100 ability
        # power = 25, through 50 armor: 25 * 100 / 150
        _, res = run("Yunara", fx=ONE_CAST, dummy=uniform_board(armor=50.0), duration=3.0, pressure=False)
        orbs = damage_on(res, "orb")
        self.assertTrue(orbs)
        for _, d, amount in orbs:
            self.assertEqual(d, 0)
            self.assertAlmostEqual(amount, 25 * 100 / 150)

    def test_orbs_pile_up_one_per_cast(self):
        # 50 of 80 mana, 10 an attack: the 3rd attack casts, then every 8th
        _, res = run("Yunara", dummy=uniform_board(), duration=30.0, pressure=False)
        casts = res["castTimes"]
        self.assertGreaterEqual(len(casts), 3)
        orbs = [e[0] for e in events(res, "damage", "orb")]
        attacks = [e[0] for e in events(res, "attack")]
        self.assertFalse([t for t in orbs if t <= casts[0]])
        for n, (start, end) in enumerate(zip(casts, casts[1:] + [31.0]), 1):
            between = [t for t in attacks if start < t <= end]
            self.assertTrue(between)
            self.assertEqual(len([t for t in orbs if start < t <= end]), n * len(between))


class TestZiggs(unittest.TestCase):
    def test_the_bomb_splash_and_passive_through_magic_resist(self):
        # At 2 stars: MagicDamageCalc1 235, MagicDamageCalc2 105, MagicDamageCalc3 60,
        # all per 100 ability power; through 50 magic resist: * 100 / 150
        _, res = run("Ziggs", fx=ONE_CAST, dummy=uniform_board(mr=50.0), duration=1.0, pressure=False)
        self.assertEqual([(d, round(a, 6)) for _, d, a in damage_on(res, "bomb")],
                         [(0, round(235 * 100 / 150, 6))])
        self.assertEqual([(d, round(a, 6)) for _, d, a in damage_on(res, "bomb splash")],
                         [(1, round(105 * 100 / 150, 6))])
        self.assertAlmostEqual(damage_on(res, "passive")[0][2], 60 * 100 / 150)

    def test_the_passive_rides_every_attack(self):
        _, res = run("Ziggs", dummy=uniform_board(), duration=10.0, pressure=False)
        attacks = [(e[0], e[3]) for e in events(res, "attack")]
        self.assertGreater(len(attacks), 5)
        self.assertEqual([(t, d) for t, d, _ in damage_on(res, "passive")], attacks)

    def test_the_splash_reaches_adjacent_enemies_only(self):
        for geometry, slots in (("clump", {1}), ("spread", set())):
            with self.subTest(geometry=geometry):
                _, res = run("Ziggs", fx=ONE_CAST, geometry=geometry, dummy=uniform_board(), duration=1.0,
                             pressure=False)
                self.assertEqual({d for _, d, _ in damage_on(res, "bomb splash")}, slots)


class TestZoe(unittest.TestCase):
    def test_the_ball_deals_the_card_number(self):
        # MagicDamageCalc1: 705 per 100 ability power at 2 stars, through 50 magic resist
        _, res = run("Zoe", fx=ONE_CAST, dummy=uniform_board(mr=50.0), duration=1.0, pressure=False)
        self.assertEqual([(d, round(a, 6)) for _, d, a in damage_on(res, "paddle ball")],
                         [(0, round(705 * 100 / 150, 6))])
        self.assertEqual(damage_on(res, "ricochet"), [])        # nothing died

    def test_the_excess_ricochets_once_through_the_next_enemys_resist(self):
        # Slot 0: 400 health, 50 magic resist, no armor. Zoe's 0 s attack, 45 * 1.1 =
        # 49.5 physical, leaves 350.5. The ball would deal 705 * 100 / 150 = 470, so
        # (470 - 350.5) / 470 of it carries on: 705 * 119.5 / 470 = 179.25 raw,
        # through slot 1's 100 magic resist: 179.25 * 100 / 200 = 89.625.
        board = uniform_board(hp=400.0, mr=50.0)
        board["slots"][1]["mr"] = 100.0
        _, res = run("Zoe", fx=ONE_CAST, dummy=board, duration=1.0, pressure=False)
        self.assertAlmostEqual(damage_on(res, "auto")[0][2], 49.5)
        land = events(res, "land")[0][0]
        self.assertEqual([(e[0], e[3]) for e in events(res, "kill")], [(land, 0)])
        ricochet = damage_on(res, "ricochet")
        self.assertEqual([(t, d) for t, d, _ in ricochet], [(land, 1)])
        self.assertAlmostEqual(ricochet[0][2], 89.625)
        # once: slot 1 had health to spare, and nobody else is hit
        self.assertEqual({d for _, d, _ in damage_on(res, "paddle ball") + ricochet}, {0, 1})


class TestSettHeartsteel(unittest.TestCase):
    def fight(self, traits):
        # one blow of 1000 at 1 s, nothing else hits him; no cast before 8.2
        dummy = one_hitter(pre=1000.0, period=100.0)
        dummy["slots"][0]["attackStart"] = 1.0
        return run("sett", traits=traits, dummy=dummy, duration=8.2)

    def test_the_upgrade_heals_every_four_seconds_by_missing_health(self):
        # Heartsteel (3), his first Bias. Max health: (700 x 1.8 + the trait's
        # SettHealth 75) x BonusMaxHealth 1.3 = 1735.5; the blow through his 30
        # armor is 769.23. Every HeartsteelStan_RefreshDuration 4 s he heals
        # HealthCalc2 (4% of max health), raised by
        # HeartsteelStan_PercentIncreaseMaxBasedOnMissingHealth 1 times the
        # share missing: at 4, 0.04 x 1735.5 x (1 + 769.23 / 1735.5)
        sheet, res = self.fight([("DA_Heartsteel19", 2)])
        top = (700 * 1.8 + 75) * 1.3
        self.assertAlmostEqual(sheet["hp"], top)
        heals = events(res, "heal", "heartsteel")
        self.assertEqual([e[0] for e in heals], [4.0, 8.0])
        missing = 1000 * 100 / 130
        self.assertAlmostEqual(heals[0][2], 0.04 * top * (1 + missing / top))
        missing -= heals[0][2]
        self.assertAlmostEqual(heals[1][2], 0.04 * top * (1 + missing / top))

    def test_no_heals_without_a_bias(self):
        for traits in ([], [("DA_Heartsteel19", 1)]):
            with self.subTest(traits=traits):
                self.assertEqual(events(self.fight(traits)[1], "heal", "heartsteel"), [])


class TestVarusEncore(unittest.TestCase):
    def test_encore_fires_a_second_hail_at_its_effectiveness(self):
        # PhysicalDamageCalc1 415 on the target and PhysicalDamageCalc2 207.5
        # on slot 1 beside it; Encore (2) fires the hail again at 25%
        _, res = run("varus", fx=ONE_CAST, traits=[("DA_Encore19", 1)], dummy=uniform_board(),
                     duration=0.5)
        encore = sorted((e[3], e[2]) for e in events(res, "damage", "encore"))
        self.assertEqual([e[0] for e in encore], [0, 1])
        self.assertAlmostEqual(encore[0][1], 415 * 0.25)
        self.assertAlmostEqual(encore[1][1], 207.5 * 0.25)
        _, res = run("varus", fx=ONE_CAST, dummy=uniform_board(), duration=0.5)
        self.assertEqual(events(res, "damage", "encore"), [])


if __name__ == "__main__":
    unittest.main()
