"""Set 19 drivers, slice c1a: Elise, Gnar, Katarina, Kayn, Kennen, Kobuko,
Lillia and Neeko.

Expected numbers are the tooltip's card values at 2 stars (read with the
driver guide's listing snippet), worked through resists by hand. Fights
run without cast timelines (the bench's default), so a cast lands 0.25 s
after it starts and holds mana for a second unless the driver says more.
"""

import unittest

from tft.tests.helpers19 import ENGINE, events, one_hitter, rows, run, spec_for, uniform_board

# A 2 star unit's attack damage is 1.5 times its 1 star value, and every
# attack carries the crit expected value: 25% chance at 1.4x.
CRIT_EV = 1 + 0.25 * 0.4


def first_cast(name, *, dummy=None, geometry="clump", duration=1.0, fx=()):
    """A fight that opens on a full bar, with dummies that do not hit back."""
    return run(name, fx=[{"startingMana": 500}, *fx], dummy=dummy or uniform_board(),
               geometry=geometry, duration=duration, pressure=False)


def hit_slots(res, src):
    return {e[3] for e in events(res, "damage", src)}


def takes(res, attacker):
    return [(e[0], e[2]) for e in events(res, "take") if e[3] == attacker]


class TestElise(unittest.TestCase):
    def test_the_first_cast_transforms_and_webs_the_target(self):
        _, res = first_cast("Elise", dummy=uniform_board(mr=50.0))
        # HealthCalc2 is 330 at 2 stars on a 1260 health body (700 * 1.8)
        self.assertAlmostEqual(res["probe"]["maxHp"], 1260 + 330)
        # MagicDamageCalc1 is 135 at 2 stars: 135 * 100 / 150 through 50 MR
        webs = events(res, "damage", "webbing")
        self.assertEqual([(e[3], round(e[2], 6)) for e in webs], [(0, 90.0)])
        self.assertEqual(events(res, "heal"), [])

    def test_the_web_stuns_the_target_for_the_rows_seconds(self):
        # slot 0 swings for 300 every half second; the cast lands at 0.25
        # and StunDuration is 1.5, so the swings at 0.5, 1.0 and 1.5 miss
        _, res = run("Elise", fx=[{"startingMana": 500}], dummy=one_hitter(300.0, 0.5, 1), duration=2.0)
        land = events(res, "land")[0][0]
        self.assertAlmostEqual(land, 0.25)
        self.assertEqual([t for t, _ in takes(res, 0)], [2.0])
        self.assertAlmostEqual(res["ccTime"], 1.5)
        self.assertAlmostEqual(res["denied"], 3 * 300.0)

    def test_later_casts_heal_and_cost_the_spider_forms_bar(self):
        # 60 mana a second refills the bar between casts; slot 0 keeps her hurt
        sheet, res = run("Elise", fx=[{"startingMana": 500}, {"stats": [["manaRegen", 60.0]]}],
                         dummy=one_hitter(300.0, 0.5, 1), duration=6.0)
        casts = events(res, "cast")
        self.assertGreaterEqual(len(casts), 3)
        # Spider Form's bar is 100 (DA_Elise19_Spider), hers 120: the second
        # cast starts below 120 mana
        self.assertGreaterEqual(casts[1][2], 100.0)
        self.assertLess(casts[1][2], 120.0)
        # the opening sheet shows the bar she opens with, not the Spider's
        # (Driver::OPENING_AT_START, on for every Set 19 driver)
        self.assertEqual(sheet["manaMax"], 120.0)
        # HealthCalc1 is 300 at 2 stars, once per cast after the first
        lands = [e[0] for e in events(res, "land")]
        heals = events(res, "heal", "cocoon heal")
        self.assertEqual([e[0] for e in heals], lands[1:])
        for e in heals:
            self.assertAlmostEqual(e[2], 300.0)
        self.assertEqual(len(events(res, "damage", "webbing")), len(lands))


class TestGnar(unittest.TestCase):
    def test_every_third_attack_is_a_rock(self):
        _, res = run("Gnar", dummy=uniform_board(armor=50.0), duration=8.0, pressure=False)
        self.assertEqual(res["casts"], 0)
        hits = [e[4] for e in events(res, "damage")]
        self.assertEqual(hits, ["auto", "auto", "rock", "auto", "auto", "rock", "auto"])
        # PhysicalDamageCalc1 is 180 at 2 stars, no crit: 180 * 100 / 150
        for e in events(res, "damage", "rock"):
            self.assertAlmostEqual(e[2], 120.0)
        # an attack is 40 * 1.5 = 60 with the crit expected value: 60 * 1.1 * 100 / 150
        for e in events(res, "damage", "auto"):
            self.assertAlmostEqual(e[2], 60 * CRIT_EV * 100 / 150)

    def test_each_rock_adds_attack_speed_on_top_of_the_last(self):
        _, res = run("Gnar", dummy=uniform_board(), duration=12.0, pressure=False)
        times = [e[0] for e in events(res, "attack")]
        gaps = [b - a for a, b in zip(times, times[1:])]
        # 0.7 attacks a second; AttackSpeedCalc1 is 1.09 at 100 AP: +9% per rock
        base, one, two = 1 / 0.7, 1 / (0.7 * 1.09), 1 / (0.7 * 1.18)
        for gap, expected in zip(gaps, [base, base, one, one, one, two, two, two]):
            self.assertAlmostEqual(gap, expected)


class TestKatarina(unittest.TestCase):
    def test_the_twirl_and_the_eviscerate_at_card_values(self):
        _, res = first_cast("Katarina", dummy=uniform_board(mr=50.0))
        # MagicDamageCalc1 180 and MagicDamageCalc2 360 at 2 stars, through 50 MR
        self.assertAlmostEqual(events(res, "damage", "twirl", 0)[0][2], 180 * 100 / 150)
        self.assertAlmostEqual(events(res, "damage", "eviscerate", 0)[0][2], 360 * 100 / 150)

    def test_the_twirl_reaches_adjacent_enemies_and_the_eviscerate_only_the_target(self):
        # AoERadius 1 from slot 0: slots 0 and 1 in the clump, slot 0 spread out
        for geometry, slots in (("clump", {0, 1}), ("spread", {0})):
            with self.subTest(geometry=geometry):
                _, res = first_cast("Katarina", geometry=geometry)
                self.assertEqual(hit_slots(res, "twirl"), slots)
                self.assertEqual(hit_slots(res, "eviscerate"), {0})

    def test_a_twirl_that_kills_the_target_passes_the_eviscerate_to_an_adjacent_one(self):
        board = uniform_board()
        board["slots"][0]["hp"] = 100.0      # the opening attack and the twirl kill it
        for geometry, evis in (("clump", [(1, 360.0)]), ("spread", [])):
            with self.subTest(geometry=geometry):
                _, res = first_cast("Katarina", dummy=board, geometry=geometry)
                self.assertEqual([e[4] for e in events(res, "kill")], ["twirl"])
                self.assertEqual([(e[3], round(e[2], 6)) for e in events(res, "damage", "eviscerate")], evis)


class TestKayn(unittest.TestCase):
    def test_the_swipe_at_card_value_with_both_scalings(self):
        # PhysicalDamageCalc1 at 2 stars: 160 (AD) + 25 (AP) = 185, through 50 armor
        _, res = first_cast("Kayn", dummy=uniform_board(armor=50.0))
        self.assertAlmostEqual(events(res, "damage", "swipe", 0)[0][2], 185 * 100 / 150)
        # +50 ability power: 160 + 25 * 1.5 = 197.5
        _, res = first_cast("Kayn", dummy=uniform_board(armor=50.0), fx=[{"adds": [["ap", 50.0]]}])
        self.assertAlmostEqual(events(res, "damage", "swipe", 0)[0][2], 197.5 * 100 / 150)

    def test_the_line_is_two_enemies_long(self):
        # SpellHexLength 2: the target and one frontliner beside it in the clump
        for geometry, slots in (("clump", {0, 1}), ("spread", {0})):
            with self.subTest(geometry=geometry):
                _, res = first_cast("Kayn", geometry=geometry)
                self.assertEqual(hit_slots(res, "swipe"), slots)

    def test_a_backline_target_still_takes_the_swipe(self):
        board = uniform_board()
        board["slots"] = board["slots"][4:]     # only the two backliners
        for geometry in ("clump", "spread"):
            with self.subTest(geometry=geometry):
                _, res = first_cast("Kayn", dummy=board, geometry=geometry)
                self.assertEqual([(e[3], e[2]) for e in events(res, "damage", "swipe")], [(0, 185.0)])


class TestKennen(unittest.TestCase):
    # 45 armor at every star: a 100 hit lands as 100 * 100 / 145
    LANDS = 100 * 100 / 145

    def test_every_hit_is_reduced_by_the_card_value(self):
        # GenericCalc2 at 2 stars: 7 + 9 = 16; four hits in four seconds
        _, res = run("Kennen", dummy=one_hitter(100.0, 1.0, 1), duration=4.0)
        self.assertEqual(res["casts"], 0)
        self.assertAlmostEqual(res["taken"], 4 * (self.LANDS - 16))
        self.assertAlmostEqual(res["mitigated"], 4 * (100 - self.LANDS + 16))
        # the reduction scales with ability power: 7 + 9 * 1.5 = 20.5 at 150
        _, res = run("Kennen", dummy=one_hitter(100.0, 1.0, 1), duration=4.0, fx=[{"adds": [["ap", 50.0]]}])
        self.assertAlmostEqual(res["taken"], 4 * (self.LANDS - 20.5))

    def test_a_hit_below_the_reduction_does_nothing(self):
        # 10 * 100 / 145 is under 16
        _, res = run("Kennen", dummy=one_hitter(10.0, 1.0, 1), duration=3.0)
        self.assertEqual(res["taken"], 0.0)
        self.assertAlmostEqual(res["mitigated"], 30.0)
        # the trace shows health as each hit lands, before the reduction
        # gives it back: full health minus that one hit, every time
        for e in events(res, "take"):
            self.assertAlmostEqual(e[5], 1260.0 - 10 * 100 / 145)

    def test_the_reduction_comes_before_a_shield(self):
        # a 10% max health shield (126) takes 100 * 100 / 145 - 16 a hit:
        # two hits leave 126 - 2 * 52.9655... on it, so health is untouched
        # until the third, which loses the hit less what the shield had left
        _, res = run("Kennen", dummy=one_hitter(100.0, 1.0, 1), duration=4.0,
                     fx=[{"shieldAtStart": [0.1, 10.0]}])
        hit = self.LANDS - 16
        left = 126 - 2 * hit
        hp = [e[5] for e in events(res, "take")]   # health as each hit lands, before the reduction
        self.assertAlmostEqual(hp[0], 1260.0)
        self.assertAlmostEqual(hp[1], 1260.0)
        self.assertAlmostEqual(hp[2], 1260.0 - (self.LANDS - left))
        self.assertAlmostEqual(hp[3], 1260.0 - (hit - left) - self.LANDS)
        self.assertAlmostEqual(res["taken"], 4 * hit)

    def test_he_zaps_adjacent_enemies_every_second(self):
        # MagicDamageCalc1 is 18 at 2 stars, through 50 MR; 1 hex from slot 0
        for geometry, slots in (("clump", {0, 1}), ("spread", {0})):
            with self.subTest(geometry=geometry):
                _, res = run("Kennen", dummy=uniform_board(mr=50.0), geometry=geometry, duration=3.5,
                             pressure=False)
                zaps = events(res, "damage", "zap")
                self.assertEqual(sorted({e[0] for e in zaps}), [1.0, 2.0, 3.0])
                self.assertEqual({e[3] for e in zaps}, slots)
                for e in zaps:
                    self.assertAlmostEqual(e[2], 18 * 100 / 150)


class TestKobuko(unittest.TestCase):
    def test_eight_heals_a_second_apart_at_the_card_value(self):
        # HealthCalc1 at 2 stars: 45 + 1% of 1260 max health = 57.6;
        # Duration 8; the cast lands at 0.25 and slot 0 keeps him hurt
        _, res = run("Kobuko", fx=[{"startingMana": 500}], dummy=one_hitter(150.0, 1.0, 1), duration=12.0)
        heals = events(res, "heal", "pump it up")
        self.assertEqual([e[0] for e in heals], [0.25 + k for k in range(1, 9)])
        for e in heals:
            self.assertAlmostEqual(e[2], 45 + 0.01 * 1260)

    def test_mana_is_held_for_the_eight_seconds(self):
        # The opening attack's 5 mana is the overflow of the cast at 0. The
        # attacks inside the lock (to 0.25 + 8) add nothing; the three after
        # it add 5 each.
        _, res = first_cast("Kobuko", duration=8.2)
        self.assertAlmostEqual(res["probe"]["lockUntil"], 8.25)
        self.assertEqual(res["probe"]["mana"], 5.0)
        _, res = first_cast("Kobuko", duration=12.0)
        self.assertEqual(res["probe"]["mana"], 5.0 + 3 * 5)

    def test_a_recast_restarts_the_heals(self):
        # Mana at 90% health ignores the lock and forces a second cast at
        # 2.25, two heals into the first set; its eight heals replace the
        # first set's remaining six.
        _, res = run("Kobuko", fx=[{"startingMana": 500}, {"manaAtHp": [0.9, 90.0]}],
                     dummy=one_hitter(150.0, 1.0, 1), duration=14.0)
        self.assertEqual(res["castTimes"], [0.0, 2.25])
        times = [e[0] for e in events(res, "heal", "pump it up")]
        self.assertEqual(times, [1.25, 2.25] + [2.5 + k for k in range(1, 9)])


class TestLillia(unittest.TestCase):
    def test_the_strike_reaches_one_hex_at_the_card_value(self):
        # MagicDamageCalc1 is 180 at 2 stars, through 50 MR; 1 hex from slot 0
        for geometry, slots in (("clump", {0, 1}), ("spread", {0})):
            with self.subTest(geometry=geometry):
                _, res = first_cast("Lillia", dummy=uniform_board(mr=50.0), geometry=geometry)
                self.assertEqual(hit_slots(res, "strike"), slots)
                for e in events(res, "damage", "strike"):
                    self.assertAlmostEqual(e[2], 180 * 100 / 150)

    def test_the_heal_is_the_card_value(self):
        # HealthCalc1 is 375 at 2 stars. Mana at 60% health forces a second
        # cast with 578 health missing, so nothing caps it.
        _, res = run("Lillia", fx=[{"startingMana": 500}, {"manaAtHp": [0.6, 100.0]}],
                     dummy=one_hitter(300.0, 0.5, 1), duration=2.0)
        heals = events(res, "heal", "lillia heal")
        self.assertEqual(len(heals), 1)
        self.assertAlmostEqual(heals[0][2], 375.0)

    def test_weaken_cuts_what_struck_enemies_hit_back_with(self):
        # slots 0 and 1 each swing for 100 a second against 40 armor:
        # 100 * 100 / 140, and 10% less (WeakenPercent) for WeakenDuration 5
        # seconds from the cast landing at 0.25
        full, weak = 100 * 100 / 140, 90 * 100 / 140
        for geometry, weakened in (("clump", {0, 1}), ("spread", {0})):
            with self.subTest(geometry=geometry):
                _, res = run("Lillia", fx=[{"startingMana": 500}], dummy=one_hitter(100.0, 1.0, 2),
                             geometry=geometry, duration=7.0)
                for slot in (0, 1):
                    for t, amount in takes(res, slot):
                        expected = weak if slot in weakened and t < 5.25 else full
                        self.assertAlmostEqual(amount, expected, msg=(slot, t))

    def test_a_second_weaken_refreshes_and_does_not_stack(self):
        # Mana at 95% health forces a second cast at 1.25 (landing 1.5): the
        # Weaken runs to 6.5, still 10%, and the full hits come back after it
        full, weak = 100 * 100 / 140, 90 * 100 / 140
        _, res = run("Lillia", fx=[{"startingMana": 500}, {"manaAtHp": [0.95, 100.0]}],
                     dummy=one_hitter(100.0, 1.0, 2), duration=9.0)
        self.assertEqual(res["castTimes"], [0.0, 1.25])
        for slot in (0, 1):
            seen = takes(res, slot)
            self.assertEqual([t for t, _ in seen], [1.0 * k for k in range(1, 10)])
            for t, amount in seen:
                self.assertAlmostEqual(amount, weak if t < 6.5 else full, msg=(slot, t))


class TestNeeko(unittest.TestCase):
    def test_three_streams_at_the_card_value(self):
        # NumProjectiles 3, MagicDamageCalc1 105 at 2 stars, through 50 MR
        _, res = first_cast("Neeko", dummy=uniform_board(mr=50.0))
        streams = events(res, "damage", "confetti")
        self.assertEqual([e[3] for e in streams], [0, 0, 0])
        for e in streams:
            self.assertAlmostEqual(e[2], 105 * 100 / 150)

    def board(self, first_hp):
        board = uniform_board()
        board["slots"][0]["hp"] = first_hp
        return board

    def test_a_kill_by_the_streams_grants_ability_power(self):
        # 300 health: the opening attack (30 * 1.5 * 1.1 = 49.5) and the
        # streams kill slot 0; APGain 0.01 is one point of ability power,
        # so the next cast's streams deal 105 * 1.01
        _, res = first_cast("Neeko", dummy=self.board(300.0), duration=7.0)
        self.assertEqual([e[4] for e in events(res, "kill")], ["confetti"])
        later = events(res, "damage", "confetti", 1)
        self.assertEqual(len(later), 3)
        for e in later:
            self.assertAlmostEqual(e[2], 105 * 1.01)

    def test_a_kill_after_the_kill_buffer_grants_nothing(self):
        # 374.5 health: the streams leave 10 and the next attack, 1.18 s
        # later, kills: outside KillBuffer (0.2 s) no ability power; with
        # the buffer stretched to 10 s, the point comes
        for buffer, damage in ((None, 105.0), (10.0, 105 * 1.01)):
            with self.subTest(buffer=buffer):
                spec = spec_for("Neeko", fx=[{"startingMana": 500}], dummy=self.board(374.5),
                                duration=7.0, pressure=False)
                if buffer is not None:
                    rows(spec, KillBuffer=buffer)
                _, res = ENGINE.simulate(spec, True)
                self.assertEqual([e[4] for e in events(res, "kill")], ["auto"])
                later = events(res, "damage", "confetti", 1)
                self.assertEqual(len(later), 3)
                for e in later:
                    self.assertAlmostEqual(e[2], damage)


class TestKatarinaCaptivate(unittest.TestCase):
    ONCE = [{"startingMana": 500}]

    def test_enemies_hit_are_captivated_for_the_rows_seconds(self):
        # the twirl reaches AoERadius 1 from the target: slots 0 and 1 packed,
        # slot 0 alone spread; everyone hit is Captivated for CaptivateDuration 8
        for geometry, slots in (("clump", [0, 1]), ("spread", [0])):
            with self.subTest(geometry=geometry):
                _, res = run("katarina", fx=self.ONCE, geometry=geometry, dummy=uniform_board(),
                             duration=0.5, pressure=False)
                self.assertEqual([(e[0], e[3], e[2]) for e in events(res, "captivate")],
                                 [(0.25, s, 8.0) for s in slots])

    def test_an_enemy_the_twirl_kills_is_not_captivated(self):
        # slot 1 has 100 health: the twirl's 180 kills it
        dummy = uniform_board()
        dummy["slots"][1]["hp"] = 100.0
        _, res = run("katarina", fx=self.ONCE, dummy=dummy, duration=0.5, pressure=False)
        self.assertEqual([e[3] for e in events(res, "kill")], [1])
        self.assertEqual([e[3] for e in events(res, "captivate")], [0])

    def test_classical_cuts_the_captivated_blows_and_grows_the_amp(self):
        # Classical (2): a Captivated enemy deals CaptivateDamageReduction 10%
        # less, and the amp grows DAFromCaptivating 1% for every SecondsPerDA 6
        # enemy-seconds. Slot 0 swings 100 every second from 1 through her 35
        # armor, 100 * 100 / 135, Captivated from the landing at 0.25 on (her
        # casts refresh it), so 0.9 of that with Classical and in full without.
        blows = one_hitter(pre=100.0, period=1.0, attackers=1)
        _, bare = run("katarina", fx=self.ONCE, dummy=blows, duration=10.0)
        _, classical = run("katarina", fx=self.ONCE, traits=[("DA_Virtuosos19", 1)], dummy=blows,
                           duration=10.0)
        for e in events(bare, "take"):
            self.assertAlmostEqual(e[2], 100 * 100 / 135)
        takes = events(classical, "take")
        self.assertEqual(len(takes), 10)
        for e in takes:
            self.assertAlmostEqual(e[2], 0.9 * 100 * 100 / 135)
        # slots 0 and 1 Captivated: 2 x 0.25 enemy-seconds a tick from the tick
        # at the landing, 6 at the twelfth (3.0), then every 3 s
        self.assertEqual([(e[0], e[2]) for e in events(classical, "trait amp")],
                         [(3.0, 0.01), (6.0, 0.01), (9.0, 0.01)])
        self.assertEqual(events(bare, "trait amp"), [])


class TestKaynHeartsteel(unittest.TestCase):
    def fight(self, traits):
        # one blow of 1000 at 0.1 through his 35 armor (740.74) leaves him 429
        # of 1170, under HeartsteelStan_PercentHealthTrigger 0.7
        dummy = one_hitter(pre=1000.0, period=100.0)
        dummy["slots"][0]["attackStart"] = 0.1
        for s in dummy["slots"]:
            s["armor"] = s["mr"] = 0.0
        return run("kayn", traits=traits, dummy=dummy, duration=3.0)[1]

    def test_the_shadow_assassin_adds_a_share_of_every_hit_as_magic(self):
        # Heartsteel (3), his first Bias: from the blow on, every hit he deals
        # adds HeartsteelStan_MagicDamagePostTransform 0.35 of itself as magic
        # damage (no magic resist here), attacks and the swipe alike
        res = self.fight([("DA_Heartsteel19", 2)])
        hits = [e for e in res["trace"] if e[1] == "damage"]
        shadow = [i for i, e in enumerate(hits) if e[4] == "shadow assassin"]
        self.assertGreaterEqual(len(shadow), 3)
        for i in shadow:
            hit, bonus = hits[i - 1], hits[i]
            self.assertIn(hit[4], ("auto", "swipe"))
            self.assertEqual((hit[0], hit[3]), (bonus[0], bonus[3]))
            self.assertAlmostEqual(bonus[2], 0.35 * hit[2])
        self.assertGreater(min(hits[i][0] for i in shadow), 0.1)
        self.assertEqual(sorted({hits[i - 1][4] for i in shadow}), ["auto", "swipe"])

    def test_no_shadow_assassin_without_a_bias(self):
        # bare, and Heartsteel (1), which picks no Bias
        for traits in ([], [("DA_Heartsteel19", 1)]):
            with self.subTest(traits=traits):
                self.assertEqual(events(self.fight(traits), "damage", "shadow assassin"), [])


class TestNeekoEncore(unittest.TestCase):
    def test_encore_throws_one_more_stream_at_its_effectiveness(self):
        # MagicDamageCalc1 105 a stream, three of them; Encore's extra stream at
        # RecastEffectiveness: 25% at (2), 26.25, and 50% at (4), 52.5
        for traits, share in (([], None), ([("DA_Encore19", 1)], 0.25), ([("DA_Encore19", 2)], 0.5)):
            with self.subTest(traits=traits):
                _, res = run("neeko", fx=[{"startingMana": 500}], traits=traits, dummy=uniform_board(),
                             duration=0.5, pressure=False)
                self.assertEqual(len(events(res, "damage", "confetti")), 3)
                encore = events(res, "damage", "encore")
                if share is None:
                    self.assertEqual(encore, [])
                    continue
                self.assertEqual([(e[0], e[3]) for e in encore], [(0.25, 0)])
                self.assertAlmostEqual(encore[0][2], 105 * share)


if __name__ == "__main__":
    unittest.main()
