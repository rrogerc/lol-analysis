"""Set 19 drivers, slice c2b: Lulu, Lux, Nasus, Qiyana, Renata Glasc,
Renekton, Samira, Seraphine and Tristana.

Expected numbers are the 2-star card values at 100 ability power and base
attack damage (the snippet in tft/engine/driver-guide.md prints them), with
the arithmetic in the comment. Damage tests use `uniform_board` so the
resists are the ones the test states, and `pressure=False` unless the test
is about the unit's own body.
"""

import unittest

from tft.tests.helpers19 import (ENGINE, carry_result, events, fixture, flat, one_hitter, rows, run,
                                 spec_for, uniform_board)

OPENING = [{"startingMana": 500}]


def land_times(res):
    return [e[0] for e in events(res, "land")]


def hits(res, src):
    return [(e[0], e[3], e[2]) for e in events(res, "damage", src)]


class TestLulu(unittest.TestCase):
    def test_whimsy_pays_the_stand_ins_attacks_over_its_duration(self):
        # Stand-in at Lulu's base 0.75 attacks a second, plus AttackSpeedCalc1
        # 0.35 + 0.55 = 0.9 decaying linearly over WhimsyDuration 5 s:
        # 0.75 * (5 + 0.9 * 5 / 2) = 5.4375 attacks of MagicDamageCalc3 30.
        _, res = run("lulu", fx=OPENING, dummy=uniform_board(), duration=5.3, pressure=False)
        whimsy = hits(res, "whimsy")
        self.assertAlmostEqual(sum(h[2] for h in whimsy), 0.75 * (5 + 0.9 * 2.5) * 30)
        self.assertEqual({h[1] for h in whimsy}, {0})
        # it lands at 0.25 and is paid through 5.25, decaying all the way
        self.assertEqual((whimsy[0][0], whimsy[-1][0]), (0.5, 5.25))
        self.assertGreater(whimsy[0][2], whimsy[-1][2])
        # and through 50 magic resist
        _, res = run("lulu", fx=OPENING, dummy=uniform_board(mr=50.0), duration=5.3, pressure=False)
        self.assertAlmostEqual(sum(h[2] for h in hits(res, "whimsy")),
                               0.75 * (5 + 0.9 * 2.5) * 30 * 100 / 150)

    def test_wild_growth_pulses_adjacent_enemies_each_second(self):
        # MagicDamageCalc2 30 every WildGrowthTickInterval 1 s, GenericCalc1 = 5 / 1 = 5 times,
        # on the enemies within 1 hex of the target.
        for geometry, slots in (("clump", {0, 1}), ("spread", {0})):
            with self.subTest(geometry=geometry):
                _, res = run("lulu", fx=OPENING, dummy=uniform_board(), geometry=geometry,
                             duration=10.7, pressure=False)
                growth_land = land_times(res)[1]
                pulses = hits(res, "wild growth")
                self.assertEqual(sorted({h[0] for h in pulses}),
                                 [growth_land + k for k in (1, 2, 3, 4, 5)])
                self.assertEqual({h[1] for h in pulses}, slots)
                for slot in slots:
                    self.assertAlmostEqual(sum(h[2] for h in pulses if h[1] == slot), 5 * 30)
                # the ally's bonus health, HealthCalc1 260, counted as an ally shield
                self.assertAlmostEqual(res["allyShield"], 260)

    def test_the_casts_alternate_whimsy_first(self):
        _, res = run("lulu", fx=OPENING, dummy=uniform_board(), duration=14.0, pressure=False)
        lands = land_times(res)
        self.assertGreaterEqual(len(lands), 3)
        whimsy = [h[0] for h in hits(res, "whimsy")]
        growth = [h[0] for h in hits(res, "wild growth")]
        # Whimsy after the first and third casts, Wild Growth after the second
        self.assertTrue(all(lands[0] < t <= lands[0] + 5 or t > lands[2] for t in whimsy))
        self.assertTrue(any(t > lands[2] for t in whimsy))
        self.assertTrue(all(lands[1] < t <= lands[1] + 5 for t in growth))
        self.assertEqual(len({round(t, 6) for t in growth}), 5)


class TestLux(unittest.TestCase):
    def test_beam_and_split_hit_the_target_and_the_next_nearest(self):
        # MagicDamageCalc1 450 on the target, MagicDamageCalc2 240 on one other,
        # through 50 magic resist: 450 * 100 / 150 and 240 * 100 / 150.
        for geometry in ("clump", "spread"):
            with self.subTest(geometry=geometry):
                _, res = run("lux", fx=OPENING, dummy=uniform_board(mr=50.0), geometry=geometry,
                             duration=0.3, pressure=False)
                self.assertEqual([(h[1], round(h[2], 9)) for h in hits(res, "beam")],
                                 [(0, round(450 * 100 / 150, 9))])
                self.assertEqual([(h[1], round(h[2], 9)) for h in hits(res, "split beam")],
                                 [(1, round(240 * 100 / 150, 9))])

    def test_each_beam_kill_refunds_mana_through_the_lock(self):
        # 40-mana bar: 500 starting mana is capped at 40, the opening attack adds
        # 7, the cast keeps 7. Regen is locked until 1 s.
        _, alive = run("lux", fx=OPENING, dummy=uniform_board(), duration=0.3, pressure=False)
        self.assertAlmostEqual(alive["probe"]["mana"], 7)
        # both beams kill: 2 * ManaRefundOnKill 8 more
        _, dead = run("lux", fx=OPENING, dummy=uniform_board(hp=100), duration=0.3, pressure=False)
        self.assertEqual({e[3] for e in events(dead, "kill")}, {0, 1})
        self.assertAlmostEqual(dead["probe"]["mana"], 7 + 2 * 8)


class TestNasus(unittest.TestCase):
    def test_the_field_pulses_heal_and_damage_by_the_tick_rate(self):
        # FieldTickRate 0.5 over FieldDuration 5: 10 pulses, each healing
        # GenericCalc1 130 * 0.5 = 65 and dealing MagicDamageCalc1 45 * 0.5 = 22.5.
        # The one-hitter keeps him hurt and carries no Wound.
        spec = spec_for("nasus", fx=OPENING, dummy=one_hitter(pre=400.0), duration=5.3)
        _, res = ENGINE.simulate(spec, True)
        land = land_times(res)[0]
        heals = events(res, "heal", "field")
        self.assertTrue(heals)
        self.assertTrue(all(abs(e[2] - 65) < 1e-9 for e in heals))
        self.assertAlmostEqual(heals[-1][0], land + 5.0)
        # one ally in the field, HealthCalc2 30 * 0.5 a pulse, 10 pulses
        self.assertAlmostEqual(res["allyHeal"], 10 * 15)
        # the damage through 50 magic resist on the frontline
        _, res = run("nasus", fx=OPENING, dummy=uniform_board(mr=50.0), duration=5.3,
                     pressure=False)
        land = land_times(res)[0]
        pulses = hits(res, "field")
        self.assertEqual(sorted({h[0] for h in pulses}), [land + 0.5 * k for k in range(1, 11)])
        self.assertAlmostEqual(sum(h[2] for h in pulses if h[1] == 1), 10 * 22.5 * 100 / 150)

    def test_the_field_reaches_two_hexes_from_the_cast_target(self):
        for geometry, slots in (("clump", {0, 1, 2, 4}), ("spread", {0, 1})):
            with self.subTest(geometry=geometry):
                _, res = run("nasus", fx=OPENING, dummy=uniform_board(), geometry=geometry,
                             duration=1.0, pressure=False)
                self.assertEqual({h[1] for h in hits(res, "field")}, slots)

    def test_overlapping_fields_each_run_their_course(self):
        # A 5-mana bar that starts full and the opening attack's 5 more: a cast
        # at once and another from the overflow when the window ends, then none.
        spec = fixture("nasus", duration=6.0)
        flat(spec, "MagicDamageCalc1", 2)
        for kit in spec["kits"].values():
            kit["stats"].update(mana=5, initialMana=5)
        res = carry_result(spec)
        self.assertEqual(res["casts"], 2)
        first, second = land_times(res)
        on_target = [h[0] for h in hits(res, "field") if h[1] == 0]
        expected = sorted([first + 0.5 * k for k in range(1, 11)]
                          + [second + 0.5 * k for k in range(1, 11)])
        self.assertEqual(len(on_target), 20)
        for got, want in zip(on_target, expected):
            self.assertAlmostEqual(got, want)
        # 2 a second, a pulse every 0.5 s: 1 a pulse
        self.assertAlmostEqual(sum(h[2] for h in hits(res, "field") if h[1] == 0), 20 * 2 * 0.5)


class TestQiyana(unittest.TestCase):
    def test_the_dash_with_the_rings_expected_bonus(self):
        # PhysicalDamageCalc1 45 + 315 = 360, PhysicalDamageCalc2 half of it, 180.
        # Red's 0.2 bonus at a third (weights 1/1/1): x (1 + 0.2 / 3).
        # Through 50 armor: 360 * (1 + 0.2 / 3) / 1.5 = 256, 180 * ... = 128.
        # The line runs WaveNumHexesBehindTarget (2) hexes past the target, one
        # enemy a hex: of the packed frontline, slots 1 and 2, not slot 3.
        _, res = run("qiyana", fx=OPENING, dummy=uniform_board(armor=50.0), duration=0.3,
                     pressure=False)
        self.assertEqual([(h[1], round(h[2], 9)) for h in hits(res, "dash")],
                         [(0, round(360 * (1 + 0.2 / 3) / 1.5, 9))])
        self.assertEqual([(h[1], round(h[2], 9)) for h in hits(res, "dash line")],
                         [(s, round(180 * (1 + 0.2 / 3) / 1.5, 9)) for s in (1, 2)])

    def test_the_line_is_capped_by_its_hexes_past_the_target(self):
        # with WaveNumHexesBehindTarget at 1 the line holds the target and one more
        spec = spec_for("qiyana", fx=OPENING, dummy=uniform_board(), duration=0.3, pressure=False)
        rows(spec, WaveNumHexesBehindTarget=1.0)
        res = carry_result(spec)
        self.assertEqual([h[1] for h in hits(res, "dash")], [0])
        self.assertEqual([h[1] for h in hits(res, "dash line")], [1])

    def test_the_line_is_the_packed_frontline_and_the_target_alone_spread(self):
        _, res = run("qiyana", fx=OPENING, dummy=uniform_board(), geometry="spread", duration=0.3,
                     pressure=False)
        self.assertEqual([h[1] for h in hits(res, "dash")], [0])
        self.assertEqual(hits(res, "dash line"), [])

    def test_green_heals_and_blue_refunds_their_expected_share(self):
        # Blue: 10 mana at a third. The opening bar: 40 capped, +10 from the
        # attack, the cast keeps 10, then 10 / 3.
        _, res = run("qiyana", fx=OPENING, dummy=uniform_board(), duration=0.3, pressure=False)
        self.assertAlmostEqual(res["probe"]["mana"], 10 + 10 / 3)
        # Green: 0.2 of the damage dealt at a third. The second cast (she is hurt
        # by then) deals 384 + 2 * 192 = 768 with no resists (the line holds two
        # besides the target): 768 * 0.2 / 3 = 51.2.
        _, res = run("qiyana", fx=OPENING, dummy=uniform_board(), duration=4.0)
        heals = events(res, "heal", "green ring")
        self.assertEqual(len(heals), 1)
        self.assertAlmostEqual(heals[0][2], 768 * 0.2 / 3)
        self.assertAlmostEqual(heals[0][0], land_times(res)[1])

    def test_green_heals_from_what_landed(self):
        # Slot 2 has 50 health: the dash line's 192 kills it and lands 50.
        # Green heals 0.2 / 3 of what landed, 384 + 192 + 50 = 626 (the line
        # holds slots 1 and 2 besides the target), not of the 768 the hits
        # carried (`hit_ability` returns a hit before the health cap; the
        # heal used to read that). A blow of 1000 from slot 0 at 0.1 s leaves
        # her room for it before the cast lands.
        dummy = one_hitter(pre=1000.0, period=100.0)
        dummy["slots"][0]["attackStart"] = 0.1
        dummy["slots"][2]["hp"] = 50.0
        for s in dummy["slots"]:
            s["armor"] = s["mr"] = 0.0
        _, res = run("qiyana", fx=OPENING, dummy=dummy, duration=0.3)
        self.assertEqual([e[3] for e in events(res, "kill")], [2])
        heals = events(res, "heal", "green ring")
        self.assertEqual(len(heals), 1)
        self.assertAlmostEqual(heals[0][2], (384 + 192 + 50) * 0.2 / 3)


class TestRenataGlasc(unittest.TestCase):
    def test_toxin_stacks_on_the_target(self):
        # MagicDamageCalc3 240 a stack over ToxinDuration 15 s; PrimaryTargetStacks 2
        # on the target, SecondaryTargetStacks 1 on the others. The fight stops
        # before the second cast: 5 of the 15 s, through 50 magic resist.
        _, res = run("renataglasc", fx=OPENING, dummy=uniform_board(mr=50.0), duration=5.3,
                     pressure=False)
        self.assertEqual(res["casts"], 1)
        land = land_times(res)[0]
        toxin = hits(res, "toxin")
        self.assertAlmostEqual(max(h[0] for h in toxin), land + 5.0)
        self.assertAlmostEqual(sum(h[2] for h in toxin if h[1] == 0),
                               2 * 240 * (5 / 15) * 100 / 150)
        self.assertAlmostEqual(sum(h[2] for h in toxin if h[1] == 1),
                               1 * 240 * (5 / 15) * 100 / 150)

    def test_toxin_runs_its_full_duration(self):
        # One cast on the fixture: 2 stacks of 15 on the target, 1 on each other,
        # every tick of the 15 s paid.
        spec = fixture("renataglasc", duration=15.6)
        flat(spec, "MagicDamageCalc3", 15)
        res = carry_result(spec)
        self.assertEqual(res["casts"], 1)
        self.assertEqual(res["left"], [10000 - 2 * 15, 10000 - 15, 10000 - 15])

    def test_secondaries_prefer_unpoisoned_enemies(self):
        # NumSecondaryTargets 2: the first cast poisons 1 and 2, the second 3 and 4,
        # the third the last clean one, 5, then the first poisoned in order, 1.
        _, res = run("renataglasc", fx=OPENING, dummy=uniform_board(), duration=14.0,
                     pressure=False)
        lands = land_times(res)
        self.assertGreaterEqual(len(lands), 3)

        def newly_hit(after, before):
            first_tick = {}
            for t, slot, _ in hits(res, "toxin"):
                first_tick.setdefault(slot, t)
            return {s for s, t in first_tick.items() if after < t <= before}

        self.assertEqual(newly_hit(lands[0], lands[1]), {0, 1, 2})
        self.assertEqual(newly_hit(lands[1], lands[2]), {3, 4})
        self.assertEqual(newly_hit(lands[2], 14.0), {5})
        # the third cast's two stacks on 0, one on 5 and one on 1: from the
        # first tick after it, slot 1 takes two stacks' worth, slot 2 still
        # one (240 / 15 a second a stack, a quarter of it a full tick)
        tick = min(h[0] for h in hits(res, "toxin") if h[1] == 5) + 0.25
        rate = {s: sum(h[2] for h in hits(res, "toxin") if h[1] == s and abs(h[0] - tick) < 1e-9)
                for s in (1, 2, 5)}
        self.assertAlmostEqual(rate[2], 240 / 15 * 0.25)
        self.assertAlmostEqual(rate[1], 2 * 240 / 15 * 0.25)
        self.assertAlmostEqual(rate[5], 240 / 15 * 0.25)

    def test_toxin_ticks_count_as_hits_every_tick_rate(self):
        spec = spec_for("renataglasc")
        self.assertEqual(spec["kits"]["base"]["dotCritPeriods"], {"toxin": 0.25})


class TestRenekton(unittest.TestCase):
    def test_grows_then_spins_on_his_new_health(self):
        # HealthCalc1 230 on 950 * 1.8 = 1710; PhysicalDamageCalc1 0.08 of max
        # health + 145: 0.08 * 1940 + 145 = 300.2, through 50 armor / 1.5.
        _, res = run("renekton", fx=OPENING, dummy=uniform_board(armor=50.0), duration=0.3,
                     pressure=False)
        self.assertAlmostEqual(res["probe"]["maxHp"], 1710 + 230)
        self.assertAlmostEqual(hits(res, "spin")[0][2], (0.08 * 1940 + 145) / 1.5)

    def test_the_spin_reaches_adjacent_enemies(self):
        for geometry, slots in (("clump", {0, 1}), ("spread", {0})):
            with self.subTest(geometry=geometry):
                _, res = run("renekton", fx=OPENING, dummy=uniform_board(), geometry=geometry,
                             duration=0.3, pressure=False)
                self.assertEqual({h[1] for h in hits(res, "spin")}, slots)

    def test_the_health_stacks_with_every_cast(self):
        # A 5-mana bar, full, plus the opening attack's 5: two casts.
        spec = fixture("renekton", duration=0.8)
        flat(spec, "HealthCalc1", 100)
        for kit in spec["kits"].values():
            kit["stats"].update(mana=5, initialMana=5)
        res = carry_result(spec)
        self.assertEqual(res["casts"], 2)
        # the fixture's 10000 health plus 100 a cast
        self.assertAlmostEqual(res["probe"]["maxHp"], 10000 + 2 * 100)


class TestSamira(unittest.TestCase):
    def test_ten_bullets_on_the_target(self):
        # NumBullets 10 of PhysicalDamageCalc1 6 + 47 = 53, through 50 armor.
        _, res = run("samira", fx=OPENING, dummy=uniform_board(armor=50.0), duration=0.3,
                     pressure=False)
        bullets = hits(res, "bullets")
        self.assertEqual([h[1] for h in bullets], [0] * 10)
        self.assertAlmostEqual(sum(h[2] for h in bullets), 10 * 53 / 1.5)

    def test_bullets_after_a_kill_go_to_the_next_target(self):
        # 100 health each. The opening attack (63 * 1.1 = 69.3) leaves the
        # target 30.7, which one bullet finishes; every other enemy takes 53
        # and then the 47 left, two bullets each.
        _, res = run("samira", fx=OPENING, dummy=uniform_board(hp=100), duration=0.3,
                     pressure=False)
        self.assertEqual([h[1] for h in hits(res, "bullets")], [0, 1, 1, 2, 2, 3, 3, 4, 4, 5])


class TestSeraphine(unittest.TestCase):
    def test_the_stream_deals_its_damage_over_two_and_a_half_seconds(self):
        # MagicDamageCalc1 825 over 2.5 s (82.5 a tick), through 50 magic resist.
        _, res = run("seraphine", fx=OPENING, dummy=uniform_board(mr=50.0), duration=3.0,
                     pressure=False)
        land = land_times(res)[0]
        notes = hits(res, "notes")
        self.assertAlmostEqual(sum(h[2] for h in notes), 825 * 100 / 150)
        self.assertEqual({h[1] for h in notes}, {0})
        self.assertAlmostEqual(max(h[0] for h in notes), land + 2.5)

    def test_she_attacks_while_the_stream_plays(self):
        # With her cast timeline the window is 0.91 s; the stream runs 2.5 s.
        _, res = run("seraphine", fx=OPENING, dummy=uniform_board(), duration=3.5,
                     pressure=False, timed=True)
        start = events(res, "cast")[0][0]
        land = land_times(res)[0]
        notes = hits(res, "notes")
        self.assertAlmostEqual(sum(h[2] for h in notes), 825)
        # the stream is paid on the ticks, the last one at or after land + 2.5
        stream_end = max(h[0] for h in notes)
        self.assertTrue(land + 2.5 - 1e-9 <= stream_end < land + 2.75)
        self.assertTrue(any(start + 0.91 <= e[0] < land + 2.5 for e in events(res, "attack")))

    def test_the_stream_stays_on_its_target(self):
        # A 300-health target dies to the stream; the rest is not passed on.
        board = uniform_board()
        board["slots"][0] = dict(board["slots"][0], hp=300)
        _, res = run("seraphine", fx=OPENING, dummy=board, duration=3.0, pressure=False)
        notes = hits(res, "notes")
        self.assertEqual({h[1] for h in notes}, {0})
        self.assertLess(sum(h[2] for h in notes), 300 + 1e-9)


class TestTristana(unittest.TestCase):
    def test_three_bombs_and_the_final_blast(self):
        # PhysicalDamageCalc1 190 + 20 = 210; PhysicalDamageCalc2 twice that, 420.
        # Through 50 armor: 140, 140, 280.
        for geometry in ("clump", "spread"):
            with self.subTest(geometry=geometry):
                _, res = run("tristana", fx=OPENING, dummy=uniform_board(armor=50.0),
                             geometry=geometry, duration=0.3, pressure=False)
                self.assertEqual([(h[1], round(h[2], 9)) for h in hits(res, "bombs")],
                                 [(0, 140.0), (1, 140.0)])
                self.assertEqual([(h[1], round(h[2], 9)) for h in hits(res, "final blast")],
                                 [(2, 280.0)])

    def test_fewer_enemies_fewer_bombs_and_the_last_is_the_final_blast(self):
        for health, bombs, final in (((10000, 10000), [0], [1]), ((10000,), [], [0])):
            with self.subTest(enemies=len(health)):
                spec = fixture("tristana", hp=health)
                flat(spec, "PhysicalDamageCalc1", 10)
                flat(spec, "PhysicalDamageCalc2", 20)
                res = carry_result(spec)
                self.assertEqual([(h[1], h[2]) for h in hits(res, "bombs")], [(s, 10) for s in bombs])
                self.assertEqual([(h[1], h[2]) for h in hits(res, "final blast")],
                                 [(s, 20) for s in final])


def captivated(res):
    return [(e[0], e[3], e[2]) for e in events(res, "captivate")]


class TestCaptivate(unittest.TestCase):
    def test_nasus_captivates_the_field_enemies_smaller_than_him(self):
        # His max health at 2 stars is 950 x 1.8 = 1710. Slot 1 has 5000 and
        # the rest 1000: the first pulse, 0.5 s after the landing at 0.25,
        # Captivates the field's slots 0, 2 and 4 for CaptivateDuration 0.55,
        # and not slot 1
        board = uniform_board(hp=1000.0)
        board["slots"][1]["hp"] = 5000.0
        _, res = run("nasus", fx=OPENING, dummy=board, duration=0.8, pressure=False)
        self.assertEqual({h[1] for h in hits(res, "field")}, {0, 1, 2, 4})
        self.assertEqual(captivated(res), [(0.75, d, 0.55) for d in (0, 2, 4)])

    def test_renata_captivates_whoever_takes_toxin(self):
        # the target and the two others she poisons (slots 1 and 2), for
        # CaptivateDurationShort 3; a 3-star Renata outranks the board's 2-star
        # enemies, so CaptivateDurationLong 6
        for star, secs in ((1, 3.0), (2, 3.0), (3, 6.0)):
            with self.subTest(star=star):
                _, res = run("renataglasc", star=star, fx=OPENING, dummy=uniform_board(), duration=0.5,
                             pressure=False)
                self.assertEqual(captivated(res), [(0.25, d, secs) for d in (0, 1, 2)])

    def test_samira_captivates_on_every_whole_expected_crit(self):
        # 25% crit: every fourth attack completes a crit and Captivates its
        # target for CaptivateDuration 7. Her bullets cannot crit without
        # Precision, so they count for nothing.
        _, res = run("samira", dummy=uniform_board(), duration=8.0, pressure=False)
        attacks = [e[0] for e in events(res, "attack")]
        self.assertEqual(len(attacks), 7)
        self.assertEqual(captivated(res), [(attacks[3], 0, 7.0)])

    def test_with_precision_her_bullets_crit_and_captivate_too(self):
        # The attack at 0 counts 0.25; the cast at 0.25 fires 10 bullets of 0.25
        # each, the 3rd and 7th completing a crit (2.75 in all, 0.75 left over);
        # the next attack, at 1.33, completes the next
        _, res = run("samira", fx=OPENING + [{"precision": 1}], dummy=uniform_board(), duration=1.5,
                     pressure=False)
        attacks = [e[0] for e in events(res, "attack")]
        self.assertEqual(captivated(res), [(0.25, 0, 7.0), (0.25, 0, 7.0), (attacks[1], 0, 7.0)])


if __name__ == "__main__":
    unittest.main()
