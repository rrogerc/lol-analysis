"""Set 19 drivers, slice c7: the 7-cost units (Baron Nashor, Rakan, Smeech,
Sona). Expected values are the 19.1 card values at 100 ability power and
base stats, with the arithmetic in the comments."""

import unittest

from tft.tests.helpers19 import ally, events, kit, match, match_events, one_hitter, run, uniform_board

# Attack damage carries the crit expected value: 25% for 1.4x reads as 1.1x.
CRIT_EV = 1 + 0.25 * 0.4


def by_slot(hits):
    out = {}
    for hit in hits:
        out.setdefault(hit[3], []).append(hit[2])
    return out


class TestBaronNashor19(unittest.TestCase):
    # 2 stars: base attack damage 140 x 1.5 = 210, 80 of 120 mana

    def test_the_ensemble_splits_both_calcs_over_every_enemy(self):
        # PhysicalDamageCalc2 825 and MagicDamageCalc1 1000 at 2 stars, each
        # split six ways; the physical half through 50 armor
        _, res = run("Baron Nashor", fx=[{"startingMana": 100}], dummy=uniform_board(armor=50.0),
                     duration=0.5, pressure=False)
        hits = by_slot(events(res, "damage", "ensemble"))
        self.assertEqual(set(hits), {0, 1, 2, 3, 4, 5})
        for slot, amounts in hits.items():
            self.assertEqual(len(amounts), 2)
            self.assertAlmostEqual(amounts[0], 825 / 6 * 100 / 150)   # 91.67
            self.assertAlmostEqual(amounts[1], 1000 / 6)                # 166.67

    def test_the_knockup_lifts_every_enemy_in_both_geometries(self):
        # KnockupDuration 1 on all six standing enemies, whatever the formation
        for geometry in ("clump", "spread"):
            _, res = run("Baron Nashor", fx=[{"startingMana": 100}], geometry=geometry,
                         dummy=uniform_board(), duration=0.5, pressure=False)
            self.assertEqual(res["ccTime"], 6 * 1.0)

    def test_nine_minions_attack_four_times_over_the_four_nearest(self):
        # 8 orchestra players and the Riff Herald, NumAttacksPerSummon 4 each,
        # at the combat records' 0.8 attack speed: volleys 1.25 s apart from
        # the landing at 0.25. PhysicalDamageCalc1 is 55 at 2 stars, and the
        # song of the first cast has already added 5% attack damage: 57.75.
        _, res = run("Baron Nashor", fx=[{"startingMana": 100}], dummy=uniform_board(),
                     duration=4.5, pressure=False)
        hits = events(res, "damage", "orchestra")
        self.assertEqual(len(hits), 9 * 4)
        self.assertEqual(sorted({round(h[0], 6) for h in hits}), [0.25, 1.5, 2.75, 4.0])
        for h in hits:
            self.assertAlmostEqual(h[2], 55 * 1.05)
        # NumEnemiesToTarget 4, in turn: 36 attacks are 9 on each
        self.assertEqual({slot: len(a) for slot, a in by_slot(hits).items()}, {0: 9, 1: 9, 2: 9, 3: 9})

    def test_the_song_steals_from_the_enemies_after_the_first_cast(self):
        # One hitter at 180 a second through his 80 armor: 100 a hit. The
        # first cast starts at the fourth attack (80 + 4 x 10 = 120 mana, at
        # 0.55 x 1.2 attack speed: 3 / 0.66 s) and lands 0.25 s later. The
        # hit due at 5.0 falls in the one-second knock-up; from then on the
        # attacker keeps 95% of its damage and attack speed.
        _, res = run("Baron Nashor", dummy=one_hitter(pre=180.0, period=1.0), duration=7.0)
        self.assertAlmostEqual(res["castTimes"][0], 3 / 0.66)
        takes = events(res, "take")
        self.assertEqual([round(t[0], 6) for t in takes[:4]], [1.0, 2.0, 3.0, 4.0])
        for t in takes[:4]:
            self.assertAlmostEqual(t[2], 100.0)
        self.assertAlmostEqual(takes[4][0], 5.0 + 1 / 0.95)
        self.assertAlmostEqual(takes[4][2], 95.0)

    def test_the_song_raises_his_own_stats_once(self):
        # After the first cast: 5% more attack damage and attack speed, 5
        # ability power, 5% more crit chance (30%: 1 + 0.3 x 0.4 = 1.12).
        _, res = run("Baron Nashor", fx=[{"startingMana": 100}], dummy=uniform_board(),
                     duration=3.0, pressure=False)
        autos = events(res, "damage", "auto")
        self.assertAlmostEqual(autos[0][2], 210 * CRIT_EV)               # 231, before the song
        self.assertAlmostEqual(autos[1][2], 210 * 1.05 * 1.12)           # 246.96
        attacks = [e[0] for e in events(res, "attack")]
        self.assertAlmostEqual(attacks[1], 1 / (0.55 * 1.2))
        self.assertAlmostEqual(attacks[2], 1 / (0.55 * 1.2) + 1 / (0.55 * 1.25))
        # a second cast with the song on: 825 x 1.05 and 1000 x 105 / 100,
        # split six ways (the bar refills at once on 200 mana an attack)
        _, res = run("Baron Nashor", fx=[{"manaPerAttack": 200}], dummy=uniform_board(),
                     duration=0.6, pressure=False)
        lands = [e[0] for e in events(res, "land")]
        self.assertEqual(len(lands), 2)
        second = [h[2] for h in events(res, "damage", "ensemble") if h[0] == lands[1]]
        self.assertAlmostEqual(second[0], 825 * 1.05 / 6)
        self.assertAlmostEqual(second[1], 1050 / 6)

    def test_he_is_unstoppable(self):
        # A one-second stun that holds a plain unit does not hold Baron.
        from tft.tests.helpers import caster
        for driver, expected in (("BaronNashor19", [0.0, 0.5, 1.0]), ("Driver", [0.0])):
            with self.subTest(driver=driver):
                leona = caster("Leona", damage=0)
                leona["spec"]["kits"]["base"]["rows"]["StunDuration"] = 1.0
                baron = ally("Baron Nashor", driver=driver, ad=100, attack_speed=2)
                result = match([leona], [baron], duration=1.1)
                self.assertEqual([e["time"] for e in match_events(result, "attack", "enemy")], expected)


class TestRakan19(unittest.TestCase):
    # 2 stars: base attack damage 65 x 1.5 = 97.5, 55 mana, two clones at 30%

    def test_feathers_from_him_and_his_clones_by_hand(self):
        # MagicDamageCalc1 190 at 2 stars through 50 magic resist. Each Rakan
        # flings NumFeathers 8 within 1 hex of the target (slots 0 and 1 in
        # the clump): 4 each. Each of the 2 clones does the same at 30%: 57.
        _, res = run("Rakan", fx=[{"startingMana": 100}], dummy=uniform_board(mr=50.0),
                     duration=0.5, pressure=False)
        feathers = by_slot(events(res, "damage", "feathers"))
        clones = by_slot(events(res, "damage", "clone feathers"))
        self.assertEqual({s: len(a) for s, a in feathers.items()}, {0: 4, 1: 4})
        self.assertEqual({s: len(a) for s, a in clones.items()}, {0: 8, 1: 8})
        for slot in (0, 1):
            self.assertAlmostEqual(sum(feathers[slot]), 4 * 190 * 100 / 150)    # 506.67
            self.assertAlmostEqual(sum(clones[slot]), 8 * 57 * 100 / 150)       # 304

    def test_feathers_reach_one_hex_and_the_knockup_two(self):
        # 1 hex from slot 0: {0, 1} clumped, {0} spread. The 2-hex knock-up
        # (KnockupDuration 0.5) lifts {0, 1, 2, 4} clumped, {0, 1} spread.
        for geometry, slots, lifted in (("clump", {0, 1}, 4), ("spread", {0}, 2)):
            with self.subTest(geometry=geometry):
                _, res = run("Rakan", fx=[{"startingMana": 100}], geometry=geometry,
                             dummy=uniform_board(), duration=0.5, pressure=False)
                self.assertEqual({e[3] for e in events(res, "damage", "feathers")}, slots)
                self.assertEqual({e[3] for e in events(res, "damage", "clone feathers")}, slots)
                self.assertEqual(len(events(res, "damage", "feathers")), 8)
                self.assertEqual(len(events(res, "damage", "clone feathers")), 16)
                self.assertEqual(res["ccTime"], lifted * 0.5)

    def test_each_attack_brings_one_from_each_clone(self):
        # 97.5 x 1.1 = 107.25 for him, 30% of that for each clone: 32.175
        _, res = run("Rakan", dummy=uniform_board(), duration=0.5, pressure=False)
        self.assertEqual(len(events(res, "attack")), 1)
        self.assertAlmostEqual(events(res, "damage", "auto")[0][2], 97.5 * CRIT_EV)
        clones = events(res, "damage", "clone attacks")
        self.assertEqual(len(clones), 2)
        for hit in clones:
            self.assertEqual(hit[0], 0.0)
            self.assertAlmostEqual(hit[2], 97.5 * 0.3 * CRIT_EV)

    def test_the_clones_hold_and_fight_after_he_falls(self):
        # One hitter at 2000 through his 80 armor: 1111.11 a second. His
        # 2610 health falls on the third hit (t = 3). Each clone has 50% of
        # it, 1305: two hits each, so the bodies hold until t = 7.
        _, res = run("Rakan", dummy=one_hitter(pre=2000.0, period=1.0), duration=12.0)
        self.assertEqual(res["diedAt"], 3.0)
        self.assertEqual(res["aliveTime"], 7.0)
        # After he falls the clones attack at his last attack speed (0.9:
        # 1.11 s, from t = 3), checked on the quarter-second ticks: both at
        # 4.25, one left at 5.25 and 6.5. Slot 0 has 110 armor.
        after = [e for e in events(res, "damage", "clone attacks") if e[0] > 3.0]
        self.assertEqual([round(e[0], 6) for e in after], [4.25, 4.25, 5.25, 6.5])
        for hit in after:
            self.assertAlmostEqual(hit[2], 97.5 * 0.3 * CRIT_EV * 100 / 210)
        # Their bars start from his (3 attacks x 10 = 30) and fill at 10 an
        # attack: 60 of 55 at 6.5, when the one clone left flings 8 feathers.
        cast = events(res, "damage", "clone feathers")
        self.assertEqual([round(e[0], 6) for e in cast], [6.5] * 8)
        self.assertEqual({e[3] for e in cast}, {0, 1})
        self.assertAlmostEqual(cast[0][2], 190 * 0.3 * 100 / 210)

    def test_the_trait_rows_are_his(self):
        rows = kit("Rakan", 2)["rows"]
        self.assertEqual((rows["Unique.NumClones"], rows["Unique.CloneDamageMultiplier"],
                          rows["Unique.CloneHealthMulitiplier"]), (2.0, 0.3, 0.5))
        self.assertEqual(kit("Rakan", 1)["rows"]["Unique.NumClones"], 2.0)


class TestSmeech19(unittest.TestCase):
    # 2 stars: base attack damage 70 x 1.5 = 105, attack speed 0.9

    def test_the_first_cast_by_hand(self):
        # Attacks at 0, 1.11, 2.22 and 3.33 before the cast at 4: 4 x 2.5
        # Beats (the mean of BeatGainMin 1 and BeatGainMax 4) = 10. Each of
        # MaxStrikes 4 strikes deals PhysicalDamageCalc3 325 + 10 x
        # PhysicalDamageCalc2 18 = 505, through 50 armor.
        _, res = run("Smeech", dummy=uniform_board(armor=50.0), duration=4.5, pressure=False)
        self.assertEqual(res["castTimes"], [4.0])
        strikes = events(res, "damage", "strikes")
        self.assertEqual([e[3] for e in strikes], [0, 0, 0, 0])
        for hit in strikes:
            self.assertAlmostEqual(hit[2], 505 * 100 / 150)
        # PhysicalDamageCalc1 150 within 2 hexes; ShieldCalc1 375 for him
        burst = events(res, "damage", "upswing")
        self.assertEqual({e[3] for e in burst}, {0, 1, 2, 4})
        for hit in burst:
            self.assertAlmostEqual(hit[2], 150 * 100 / 150)
        self.assertEqual([e[2] for e in events(res, "shield")], [375.0])

    def test_the_burst_reaches_two_hexes(self):
        for geometry, slots in (("clump", {0, 1, 2, 4}), ("spread", {0, 1})):
            with self.subTest(geometry=geometry):
                _, res = run("Smeech", geometry=geometry, dummy=uniform_board(), duration=4.5,
                             pressure=False)
                self.assertEqual({e[3] for e in events(res, "damage", "upswing")}, slots)

    def test_the_cast_unleashes_the_beats(self):
        # Four attacks again between the casts (4.44 to 7.78): 505 a strike,
        # not 325 + 20 x 18 = 685.
        _, res = run("Smeech", dummy=uniform_board(), duration=8.5, pressure=False)
        self.assertEqual(res["castTimes"], [4.0, 8.0])
        strikes = events(res, "damage", "strikes")
        self.assertEqual(len(strikes), 8)
        for hit in strikes:
            self.assertAlmostEqual(hit[2], 505.0)

    def test_a_kill_moves_the_strikes_to_the_next_target(self):
        # 1000 health: slot 0 has 1000 - 4 x 115.5 - 150 = 388 left when the
        # strikes start, slot 1 has 850. Strike 1 kills slot 0, strikes 2
        # and 3 slot 1 (505, then 345), strike 4 goes to slot 2.
        _, res = run("Smeech", dummy=uniform_board(hp=1000), duration=4.5, pressure=False)
        self.assertEqual([e[3] for e in events(res, "damage", "strikes")], [0, 1, 1, 2])

    def test_his_timeline_lands_the_cast_inside_the_window(self):
        # Every 4 seconds whatever the window; effectAt 0.23 after each start
        _, res = run("Smeech", dummy=uniform_board(), duration=9.0, pressure=False, timed=True)
        self.assertEqual(res["castTimes"], [4.0, 8.0])
        self.assertEqual([round(e[0], 6) for e in events(res, "land")], [4.23, 8.23])


class TestSona19(unittest.TestCase):
    # 2 stars: 0 of 220 mana, cannot attack

    def test_the_passive_by_hand(self):
        # MagicDamageCalc2 180 at 2 stars on the PassiveNumEnemies 3 nearest,
        # every PassiveCadence 3 s from the start, through 50 magic resist
        _, res = run("Sona", dummy=uniform_board(mr=50.0), duration=3.5, pressure=False)
        hits = events(res, "damage", "passive")
        self.assertEqual([(e[0], e[3]) for e in hits], [(3.0, 0), (3.0, 1), (3.0, 2)])
        for hit in hits:
            self.assertAlmostEqual(hit[2], 180 * 100 / 150)
        self.assertEqual(res["attacks"], 0)

    def test_the_passive_feeds_her_bar_and_shields_two_allies(self):
        # Three passives by 9.5 s: ManaCalc1 30 each (ManaPerPassiveTick 30 +
        # her mana per attack, 0 for a Specialist), ShieldCalc1 65 on
        # PassiveNumAllies 2 allies each time
        _, res = run("Sona", dummy=uniform_board(), duration=9.5, pressure=False)
        self.assertEqual(sorted({e[0] for e in events(res, "damage", "passive")}), [3.0, 6.0, 9.0])
        self.assertEqual(res["probe"]["mana"], 90.0)
        self.assertEqual(res["allyShield"], 3 * 2 * 65.0)
        # an item's mana per attack counts once a passive: 30 + 5
        _, res = run("Sona", fx=[{"manaPerAttack": 5.0}], dummy=uniform_board(), duration=9.5,
                     pressure=False)
        self.assertEqual(res["probe"]["mana"], 3 * 35.0)
        self.assertEqual(res["attacks"], 0)

    def test_the_sonic_wave_by_hand(self):
        # A full bar casts at the first tick (0.25) and lands 0.25 s later:
        # MagicDamageCalc1 2600 split over all six, ActiveStunDuration 2 on
        # each, ShieldCalc2 500 for the allies
        _, res = run("Sona", fx=[{"startingMana": 220}], dummy=uniform_board(), duration=1.0,
                     pressure=False)
        self.assertEqual(res["castTimes"], [0.25])
        wave = events(res, "damage", "sonic wave")
        self.assertEqual({e[3] for e in wave}, {0, 1, 2, 3, 4, 5})
        for hit in wave:
            self.assertEqual(hit[0], 0.5)
            self.assertAlmostEqual(hit[2], 2600 / 6)
        self.assertEqual(res["ccTime"], 6 * 2.0)
        self.assertEqual(res["allyShield"], 500.0)

    def test_producer_turns_bonus_attack_damage_and_speed_into_ability_power(self):
        # StatConversionMult 1: 50% attack speed and 20% attack damage are 70
        # ability power, so the passive is 180 x 1.7
        sheet, res = run("Sona", fx=[{"stats": [["asPct", 0.5], ["adPct", 0.2]]}],
                         dummy=uniform_board(), duration=3.5, pressure=False)
        self.assertAlmostEqual(sheet["ap"], 170.0)
        for hit in events(res, "damage", "passive"):
            self.assertAlmostEqual(hit[2], 180 * 1.7)

    def test_she_never_attacks_with_items_either(self):
        _, res = run("Sona", items=("Infinity Edge", "Spear of Shojin", "Bloodthirster"),
                     dummy=uniform_board(), duration=10.0, pressure=False)
        self.assertEqual(res["attacks"], 0)
        self.assertEqual(events(res, "attack"), [])
        self.assertGreater(res["total"], 0.0)


class TestSonaHeartsteel(unittest.TestCase):
    def test_the_heartsteel_upgrade_adds_mana_regen(self):
        # The Heartsteel variant's HeartsteelManaRegen 2 a second at 2 stars,
        # through the engine's regeneration: 11 ticks of 0.25 s by 2.9 s, 5.5
        # mana, before her first passive at 3 s. Off unless Heartsteel is fielded
        # at a Bias breakpoint, which none of her own cells does.
        mana = {}
        for name, traits in (("bare", []), ("low", [("DA_Heartsteel19", 1)]),
                             ("bias", [("DA_Heartsteel19", 2)])):
            _, res = run("sona", traits=traits, dummy=uniform_board(), duration=2.9, pressure=False)
            mana[name] = res["probe"]["mana"]
        self.assertEqual(mana, {"bare": 0.0, "low": 0.0, "bias": 11 * 0.25 * 2.0})


if __name__ == "__main__":
    unittest.main()
