"""Set 19 drivers, slice c2a: Annie, Ashe, Camille, Ezreal, Gragas, Illaoi,
Jax, Karthus, Lucian.

Every expected number is written out from the 19.1 card values at two
stars (the snippet in tft/engine/driver-guide.md section 2 prints them),
with the arithmetic beside it. A resist of R takes a hit to 100 / (100 + R)
of itself.
"""

import copy
import unittest

from tft.sim import load_cast_timing
from tft.tests.helpers19 import ENGINE, DUMMY, events, immortal, kit, run, spec_for, uniform_board

# Kind::Tank's attack mana, and every other attacker's but a Caster's.
TANK_PER_ATTACK = 5.0
MARKSMAN_PER_ATTACK = 10.0


def fight(spec):
    return ENGINE.simulate(spec, True)


def board(hp=10 ** 6, armor=0.0, mr=0.0, low=(), low_hp=100.0, reposition=None):
    """The standard formation at stated numbers, with the slots in `low`
    at `low_hp` so they die to the first hit that matters."""
    out = uniform_board(hp=hp, armor=armor, mr=mr)
    out = dict(out, slots=[dict(s, hp=low_hp) if i in low else s for i, s in enumerate(out["slots"])])
    if reposition is not None:
        out["meleeRepositionSeconds"] = reposition
    return out


def backline(**kw):
    """Only the two backliners standing: the current target is a backliner,
    which the engine's `f.aoe` (frontline only) never reaches."""
    out = board(**kw)
    out["slots"] = out["slots"][4:]
    return out


def cast_now(name, *, dummy, duration=2.0, geometry="clump", fx=(), timed=False, pressure=False):
    """One fight that casts at once: a full bar, nothing hitting back."""
    return run(name, fx=[{"startingMana": 500}, *fx], dummy=dummy, duration=duration, geometry=geometry,
               pressure=pressure, timed=timed)


def lock_spec(name, *, duration=60.0, attack_speed=3.0, star=2):
    """Immortal dummies that never hit back, no role regeneration or attack
    speed: the mana between two casts is exactly what the attacks paid."""
    spec = spec_for(name, star=star, duration=duration, pressure=False, dummy=immortal(DUMMY))
    spec["role"] = {"manaRegen": 0.0, "asPct": 0.0}
    for k in spec["kits"].values():
        k["stats"]["as"] = attack_speed
    return spec


def with_blow(spec, at, ad):
    """The fight's pressure reduced to one physical blow of `ad` from the
    first dummy at `at` seconds, with no Wound, Sunder or Shred on the unit;
    nothing else swings, casts or gains mana."""
    spec = copy.deepcopy(spec)
    spec["pressure"] = True
    spec["autoPressure"] = False
    spec["enemyDebuffs"] = {}
    for i, slot in enumerate(spec["dummies"]["slots"]):
        slot.update(ad=ad if i == 0 else 0.0, ability=0.0, manaMax=0.0, manaStart=0.0,
                    manaPerAttack=0.0, manaFromDamage=False, attackStart=at, streams=1)
        slot["as"] = 0.01
    spec["dummies"]["critEv"] = 1.0
    return spec


def casts_of(res):
    """[(cast start, mana on the bar at the start, when the ability landed)]."""
    rows = [(e[0], e[2]) for e in events(res, "cast")]
    lands = [e[0] for e in events(res, "land")]
    out = []
    for i, (t, mana) in enumerate(rows):
        nxt = rows[i + 1][0] if i + 1 < len(rows) else float("inf")
        landed = [x for x in lands if t <= x < nxt]
        out.append((t, mana, landed[0] if landed else t))
    return out


def came_in(casts, i, mana_max):
    """Mana gained between cast i and cast i+1 (the overflow carries)."""
    return casts[i + 1][1] - min(max(casts[i][1] - mana_max, 0.0), mana_max)


def attack_times(res, after, through):
    return [e[0] for e in events(res, "attack") if after < e[0] <= through]


def hits(res, src, at=None):
    """{slot: damage} for one source, at one instant if `at` is given."""
    out = {}
    for e in events(res, "damage", src):
        if at is None or abs(e[0] - at) < 1e-9:
            out[e[3]] = out.get(e[3], 0.0) + e[2]
    return out


def landed(res):
    return events(res, "land")[0][0]


class TestAnnie(unittest.TestCase):
    def test_the_card_values_at_two_stars(self):
        rows = kit("Annie")["rows"]
        self.assertEqual((rows["ShieldDuration"], rows["BurnLevel"], rows["BurnDuration"]), (4, 1, 4))
        # MagicDamageCalc1 is 120 at 2 stars; through 50 magic resist 120 * 100 / 150 = 80.
        # ShieldCalc1 is 375 at 2 stars.
        _, res = cast_now("Annie", dummy=board(mr=50.0), duration=1.0)
        land = landed(res)
        for amount in hits(res, "cone", land).values():
            self.assertAlmostEqual(amount, 80.0)
        self.assertEqual([(e[0], e[2]) for e in events(res, "shield")], [(land, 375.0)])

    def test_the_cone_is_the_frontline_packed_and_the_target_spread(self):
        for geometry, slots in (("clump", {0, 1, 2, 3}), ("spread", {0})):
            with self.subTest(geometry=geometry):
                _, res = cast_now("Annie", dummy=board(), geometry=geometry, duration=1.0)
                self.assertEqual(set(hits(res, "cone", landed(res))), slots)

    def test_a_backline_target_still_takes_the_cone(self):
        # The Set 19 line rule: the cone is aimed at its target, so it reaches
        # a backliner (alone: nobody packed beside it). Before the shared rule
        # the cone was `f.aoe_all()`, the frontline only, and hit nobody here.
        for geometry in ("clump", "spread"):
            with self.subTest(geometry=geometry):
                _, res = cast_now("Annie", dummy=backline(mr=50.0), geometry=geometry, duration=1.0)
                self.assertEqual(hits(res, "cone", landed(res)), {0: 80.0})

    def test_the_burn_is_one_percent_true_damage_a_second_for_four_seconds(self):
        # 1% of 10000 health a second, paid each quarter second: 0.01 * 10000 * 0.25 = 25,
        # true damage, so 50 magic resist changes nothing.
        _, res = cast_now("Annie", dummy=board(hp=10000.0, mr=50.0), duration=8.0)
        land = landed(res)
        burns = [e for e in events(res, "damage", "burn", target=0)]
        self.assertTrue(burns)
        for e in burns:
            self.assertAlmostEqual(e[2], 25.0)
        self.assertGreaterEqual(burns[0][0], land - 1e-9)
        self.assertLessEqual(burns[-1][0], land + 4.0 + 1e-9)
        self.assertGreater(burns[-1][0], land + 3.75 + 1e-9)
        self.assertEqual({e[3] for e in events(res, "damage", "burn")}, {0, 1, 2, 3})

    def test_no_mana_while_the_shield_stands(self):
        spec = lock_spec("Annie")
        hold = spec["kits"]["base"]["rows"]["ShieldDuration"]
        sheet, res = fight(spec)
        casts = casts_of(res)
        self.assertGreaterEqual(len(casts), 2)
        self.assertFalse(events(res, "take"))
        for i in range(len(casts) - 1):
            (start, _, land), end = casts[i], casts[i + 1][0]
            locked = [t for t in attack_times(res, start, end) if t < land + hold]
            free = [t for t in attack_times(res, start, end) if t >= land + hold]
            self.assertGreaterEqual(len(locked), 3)
            self.assertAlmostEqual(came_in(casts, i, sheet["manaMax"]), TANK_PER_ATTACK * len(free))

    def test_a_broken_shield_releases_the_mana_early(self):
        calm = lock_spec("Annie")
        for k in calm["kits"].values():
            k["hpStar"] = 10.0 ** 6
        _, res = fight(calm)
        first = casts_of(res)[0]
        land = first[2]
        hold = calm["kits"]["base"]["rows"]["ShieldDuration"]
        # one blow halfway through the shield, far bigger than its 375
        strike = land + 0.5 * hold
        sheet, res = fight(with_blow(calm, strike, 5000.0))
        casts = casts_of(res)
        self.assertEqual(casts[0][2], land)
        self.assertEqual([e[0] for e in events(res, "take")], [strike])
        free = [t for t in attack_times(res, casts[0][0], casts[1][0]) if t >= strike]
        self.assertTrue([t for t in free if t < land + hold])
        self.assertAlmostEqual(came_in(casts, 0, sheet["manaMax"]), TANK_PER_ATTACK * len(free))


class TestAshe(unittest.TestCase):
    def test_the_timing_file_carries_the_empowered_attack_correction(self):
        # cast-timing.json corrects TFTraits' entry (castAnimation) to
        # empoweredAttacks and records why under `_corrections`, so a
        # re-transcription does not silently undo it (guide, section 3)
        timing = load_cast_timing(19)
        self.assertEqual(timing["units"]["DA_Ashe19"]["base"]["lockRule"], "empoweredAttacks")
        self.assertIn(("DA_Ashe19", "empoweredAttacks"),
                      [(c["unit"], c["corrected"]) for c in timing["_corrections"]])

    def test_six_flurries_of_three_arrows_then_a_plain_attack(self):
        rows = kit("Ashe")["rows"]
        self.assertEqual((rows["NumFlurryAttacks"], rows["ArrowsPerFlurry"]), (6, 3))
        # PhysicalDamageCalc1 is 53 at 2 stars and base attack damage; through 50 armor
        # 53 * 100 / 150. Arrows crit only with Precision. A plain attack is 75 * 1.1
        # (25% crit for 1.4x) through 50 armor: 82.5 * 100 / 150 = 55.
        _, res = cast_now("Ashe", dummy=board(armor=50.0), duration=9.0)
        land = landed(res)
        flurries = [t for t in attack_times(res, land, 9.0)]
        self.assertGreaterEqual(len(flurries), 7)
        for t in flurries[:6]:
            arrows = [e for e in events(res, "damage", "flurry") if abs(e[0] - t) < 1e-9]
            self.assertEqual(len(arrows), 3)
            self.assertEqual({e[3] for e in arrows}, {0})
            for e in arrows:
                self.assertAlmostEqual(e[2], 53.0 * 100 / 150)
            self.assertFalse([e for e in events(res, "damage", "auto") if abs(e[0] - t) < 1e-9])
        self.assertEqual(len(events(res, "damage", "flurry")), 18)
        seventh = [e for e in events(res, "damage", "auto") if abs(e[0] - flurries[6]) < 1e-9]
        self.assertEqual(len(seventh), 1)
        self.assertAlmostEqual(seventh[0][2], 55.0)

    def test_the_flurries_carry_the_ability_attack_speed(self):
        # AttackSpeedCalc1 is 0.3 + 0.2 per 100 ability power: 0.5 at 100 and 0.6 at 150.
        for ap, bonus in ((0.0, 0.5), (50.0, 0.6)):
            with self.subTest(ap=ap):
                _, res = cast_now("Ashe", dummy=board(), duration=12.0, fx=[{"adds": [["ap", ap]]}])
                times = attack_times(res, landed(res), 12.0)
                gaps = [b - a for a, b in zip(times, times[1:])]
                # the five gaps between the six flurries are at 0.75 * (1 + bonus)
                for gap in gaps[:5]:
                    self.assertAlmostEqual(gap, 1.0 / (0.75 * (1.0 + bonus)))
                # the attack after the sixth flurry is back at base speed
                self.assertAlmostEqual(gaps[5], 1.0 / 0.75)

    def test_the_first_flurry_already_has_the_speed(self):
        # Set 19's empowered-attack rule: the speed goes on as the cast starts.
        # Without a timeline the opening attack at 0 fills the bar and casts at
        # once, and the engine times the next attack right then: at
        # 0.75 * 1.5 attacks a second, the first flurry comes 1 / 1.125 later.
        _, res = cast_now("Ashe", dummy=board(), duration=3.0)
        self.assertEqual(events(res, "cast")[0][0], 0.0)
        first = events(res, "damage", "flurry")[0][0]
        self.assertAlmostEqual(first, 1.0 / (0.75 * 1.5))

    def test_the_flurries_grant_no_mana(self):
        spec = lock_spec("Ashe", duration=40.0, attack_speed=2.0)
        sheet, res = fight(spec)
        casts = casts_of(res)
        self.assertGreaterEqual(len(casts), 3)
        arrows = sorted({e[0] for e in events(res, "damage", "flurry")})
        for i in range(len(casts) - 1):
            start, end = casts[i][0], casts[i + 1][0]
            flurries = [t for t in arrows if start < t <= end]
            self.assertEqual(len(flurries), 6)
            ordinary = [t for t in attack_times(res, start, end) if t not in flurries]
            self.assertTrue(all(t > flurries[-1] for t in ordinary))
            self.assertAlmostEqual(came_in(casts, i, sheet["manaMax"]), MARKSMAN_PER_ATTACK * len(ordinary))


class TestCamille(unittest.TestCase):
    def test_the_kick_at_two_stars(self):
        # PhysicalDamageCalc1 is 270 (attack damage) + 90 (ability power) = 360 at 2 stars;
        # through 50 armor 360 * 100 / 150 = 240.
        for geometry, slots in (("clump", {0, 1, 2, 3}), ("spread", {0})):
            with self.subTest(geometry=geometry):
                _, res = cast_now("Camille", dummy=board(armor=50.0), geometry=geometry, duration=1.0)
                kicked = hits(res, "kick", landed(res))
                self.assertEqual(set(kicked), slots)
                for amount in kicked.values():
                    self.assertAlmostEqual(amount, 240.0)

    def test_a_backline_target_still_takes_the_kick(self):
        # The Set 19 line rule (was `f.aoe_all()`, which hit nobody here):
        # 360 through 50 armor on the backliner she is aimed at, alone.
        for geometry in ("clump", "spread"):
            with self.subTest(geometry=geometry):
                _, res = cast_now("Camille", dummy=backline(armor=50.0), geometry=geometry, duration=1.0)
                self.assertEqual(hits(res, "kick", landed(res)), {0: 240.0})

    def test_her_target_dying_hooks_the_next_one(self):
        # The kick kills slot 0; PhysicalDamageCalc2 is 135 at 2 stars, on slot 1 at once.
        _, res = cast_now("Camille", dummy=board(low=(0,)), duration=1.0)
        land = landed(res)
        self.assertEqual([(e[0], e[3]) for e in events(res, "kill")], [(land, 0)])
        self.assertEqual([(e[0], e[3], e[2]) for e in events(res, "damage", "hookshot")], [(land, 1, 135.0)])

    def test_a_collateral_kill_does_not_hook(self):
        _, res = cast_now("Camille", dummy=board(low=(2,)), duration=1.0)
        self.assertEqual([e[3] for e in events(res, "kill")], [2])
        self.assertFalse(events(res, "damage", "hookshot"))

    def test_with_the_approach_on_the_hook_lands_on_arrival(self):
        _, res = cast_now("Camille", dummy=board(low=(0,), reposition=0.5), duration=3.0)
        kill = events(res, "kill")[0][0]
        arrive = [e for e in events(res, "arrive") if e[0] > kill][0]
        self.assertEqual([(e[0], e[3]) for e in events(res, "damage", "hookshot")], [(arrive[0], 1)])
        self.assertAlmostEqual(arrive[0], kill + 0.5)


class TestEzreal(unittest.TestCase):
    def test_the_detonation_and_its_splash_at_two_stars(self):
        # PhysicalDamageCalc1 is 300 (attack damage) + 45 (ability power) = 345 at 2 stars;
        # PhysicalDamageCalc2 is 33% of it, 113.85. Through 50 armor: 230 and 75.9.
        _, res = cast_now("Ezreal", dummy=board(armor=50.0), duration=1.0)
        land = landed(res)
        self.assertEqual(list(hits(res, "detonation", land).items()), [(0, 345.0 * 100 / 150)])
        splash = hits(res, "splash", land)
        self.assertEqual(set(splash), {1})
        self.assertAlmostEqual(splash[1], 113.85 * 100 / 150)

    def test_the_splash_is_one_hex_around_the_target(self):
        # one hex from slot 0: slot 1 in the clump, nobody spread out
        for geometry, slots in (("clump", {1}), ("spread", set())):
            with self.subTest(geometry=geometry):
                _, res = cast_now("Ezreal", dummy=board(), geometry=geometry, duration=1.0)
                self.assertEqual(set(hits(res, "splash", landed(res))), slots)

    def test_a_lethal_detonation_still_splashes(self):
        _, res = cast_now("Ezreal", dummy=board(low=(0,)), duration=1.0)
        land = landed(res)
        self.assertEqual([e[3] for e in events(res, "kill")], [0])
        self.assertEqual(set(hits(res, "splash", land)), {1})


class TestGragas(unittest.TestCase):
    def test_the_timing_file_carries_the_effect_long_lock_correction(self):
        # cast-timing.json corrects TFTraits' entry (shieldHolds) to
        # effectDuration and records why under `_corrections`, so a
        # re-transcription does not silently undo it (guide, section 3)
        timing = load_cast_timing(19)
        self.assertEqual(timing["units"]["DA_Gragas19"]["base"]["lockRule"], "effectDuration")
        self.assertIn(("DA_Gragas19", "effectDuration"),
                      [(c["unit"], c["corrected"]) for c in timing["_corrections"]])

    def test_boisterous_attacks_add_the_bonus_for_five_seconds(self):
        # 2 stars: 950 * 1.8 = 1710 health. MagicDamageCalc1 is 6% of max health + 80:
        # 0.06 * 1710 + 80 = 182.6; through 50 magic resist 182.6 * 100 / 150.
        # (The card's 137 reads the 1-star 950 health at every star: 0.06 * 950 + 80.)
        self.assertEqual(kit("Gragas")["rows"]["Duration"], 5)
        _, res = cast_now("Gragas", dummy=board(mr=50.0), duration=12.0)
        land = landed(res)
        attacks = [e[0] for e in events(res, "attack")]
        inside = [t for t in attacks if land < t < land + 5.0]
        after = [t for t in attacks if t >= land + 5.0]
        self.assertTrue(inside and after)
        bonus = events(res, "damage", "boisterous")
        self.assertEqual([e[0] for e in bonus], inside)
        for e in bonus:
            self.assertAlmostEqual(e[2], 182.6 * 100 / 150)

    def test_the_heal_is_paid_each_quarter_second_for_five_seconds(self):
        # HealthCalc1 is 2% of max health + 66 a second: 0.02 * 1710 + 66 = 100.2, paid
        # every HealTickRate (0.25 s) as 100.2 * 0.25 = 25.05, twenty times.
        self.assertEqual(kit("Gragas")["rows"]["HealTickRate"], 0.25)
        spec = spec_for("Gragas", fx=[{"startingMana": 500}], dummy=board(), duration=8.0)
        # a blow before the cast lands leaves him far more than the 501 it heals
        _, res = fight(with_blow(spec, 0.1, 1000.0))
        land = landed(res)
        self.assertEqual(len(events(res, "take")), 1)
        heals = events(res, "heal", "boisterous")
        self.assertEqual(len(heals), 20)
        for i, e in enumerate(heals):
            self.assertAlmostEqual(e[0], land + 0.25 * (i + 1))
            self.assertAlmostEqual(e[2], 25.05)

    def test_mana_is_locked_while_boisterous_and_no_longer(self):
        spec = lock_spec("Gragas")
        hold = spec["kits"]["base"]["rows"]["Duration"]
        sheet, res = fight(spec)
        casts = casts_of(res)
        self.assertGreaterEqual(len(casts), 3)
        seen_early = False
        for i in range(len(casts) - 1):
            (start, _, land), end = casts[i], casts[i + 1][0]
            locked = [t for t in attack_times(res, start, end) if t < land + hold]
            free = [t for t in attack_times(res, start, end) if t >= land + hold]
            self.assertGreaterEqual(len(locked), 3)
            seen_early |= any(t < land + hold + 1.0 for t in free)
            self.assertAlmostEqual(came_in(casts, i, sheet["manaMax"]), TANK_PER_ATTACK * len(free))
        self.assertTrue(seen_early)


class TestIllaoi(unittest.TestCase):
    def test_the_line_at_two_stars(self):
        # MagicDamageCalc1 is 180 at 2 stars; through 50 magic resist 180 * 100 / 150 = 120.
        _, res = cast_now("Illaoi", dummy=board(mr=50.0), duration=1.0)
        for amount in hits(res, "line", landed(res)).values():
            self.assertAlmostEqual(amount, 120.0)

    def test_the_line_is_two_hexes(self):
        for geometry, slots in (("clump", {0, 1}), ("spread", {0})):
            with self.subTest(geometry=geometry):
                _, res = cast_now("Illaoi", dummy=board(), geometry=geometry, duration=1.0)
                self.assertEqual(set(hits(res, "line", landed(res))), slots)

    def test_a_backline_target_still_takes_the_line(self):
        # The Set 19 line rule (was `f.aoe(Some(2), false)`, which hit nobody
        # here): 180 through 50 magic resist on the backliner, alone.
        for geometry in ("clump", "spread"):
            with self.subTest(geometry=geometry):
                _, res = cast_now("Illaoi", dummy=backline(mr=50.0), geometry=geometry, duration=1.0)
                self.assertEqual(hits(res, "line", landed(res)), {0: 120.0})

    def test_the_heal_at_two_stars(self):
        # HealthCalc1 is 350 at 2 stars; a blow first leaves her room for it.
        spec = spec_for("Illaoi", fx=[{"startingMana": 500}], dummy=board(), duration=1.0)
        _, res = fight(with_blow(spec, 0.1, 1000.0))
        self.assertEqual([(e[0], e[2]) for e in events(res, "heal", "heal")], [(landed(res), 350.0)])


class TestJax(unittest.TestCase):
    def test_the_bash_and_its_heal_at_two_stars(self):
        # MagicDamageCalc1 is 300 at 2 stars; through 50 magic resist 300 * 100 / 150 = 200,
        # and he heals PercentHeal (20%) of that: 40.
        spec = spec_for("Jax", fx=[{"startingMana": 500}], dummy=board(mr=50.0), duration=1.0)
        _, res = fight(with_blow(spec, 0.1, 1000.0))
        land = landed(res)
        self.assertEqual([(e[0], e[3], e[2]) for e in events(res, "damage", "bash")], [(land, 0, 200.0)])
        self.assertEqual([(e[0], e[2]) for e in events(res, "heal", "bash")], [(land, 40.0)])

    def test_a_lethal_bash_heals_from_what_landed(self):
        # Slot 0 has 100 health and armor enough that his opening attack
        # barely scratches it; the 300 bash kills it. He heals 20% of what
        # landed (the health it had, about 100: 20), not of the 300 the hit
        # carried, which `hit_ability` returns and the heal used to read.
        dummy = board(low=(0,))
        dummy["slots"][0]["armor"] = 10.0 ** 6
        spec = spec_for("Jax", fx=[{"startingMana": 500}], dummy=dummy, duration=1.0)
        _, res = fight(with_blow(spec, 0.1, 1000.0))
        self.assertEqual([e[3] for e in events(res, "kill")], [0])
        bash = events(res, "damage", "bash")
        self.assertEqual(len(bash), 1)
        self.assertLess(bash[0][2], 100.0)
        self.assertAlmostEqual(bash[0][2], 100.0, places=1)
        self.assertEqual([e[2] for e in events(res, "heal", "bash")], [0.2 * bash[0][2]])

    def test_every_cast_stacks_attack_speed_for_the_rest_of_combat(self):
        # ASOnCast is 0.15 a cast. Without the role's bonus his 0.75 attacks a second
        # become 0.75 * 1.15, 0.75 * 1.30, 0.75 * 1.45 after one, two, three casts. A cast's
        # bonus counts from the attack after the one already scheduled when it landed.
        spec = spec_for("Jax", fx=[{"startingMana": 500}], dummy=board(), duration=8.0, pressure=False)
        spec["role"] = {"manaRegen": 0.0, "asPct": 0.0}
        _, res = fight(spec)
        casts = casts_of(res)
        self.assertGreaterEqual(len(casts), 3)
        times = [e[0] for e in events(res, "attack")]
        for casts_landed in (1, 2, 3):
            land = casts[casts_landed - 1][2]
            after = [t for t in times if t > land]
            self.assertAlmostEqual(after[1] - after[0], 1.0 / (0.75 * (1.0 + 0.15 * casts_landed)))


class TestKarthus(unittest.TestCase):
    def test_requiem_at_two_stars(self):
        # MagicDamageCalc1 is 660 at 2 stars; through 50 magic resist 660 * 100 / 150 = 440.
        _, res = cast_now("Karthus", dummy=board(mr=50.0), duration=1.0)
        self.assertEqual([(e[3], e[2]) for e in events(res, "damage", "requiem")], [(0, 440.0)])

    def test_a_kill_recasts_at_seventy_percent_after_the_same_delay(self):
        # The first Requiem kills slot 0; the recast deals 0.7 * 660 = 462 to slot 1.
        self.assertEqual(kit("Karthus")["rows"]["PercentDamageOfPreviousCast"], 0.7)
        _, res = cast_now("Karthus", dummy=board(low=(0,)), duration=1.0)
        land = landed(res)
        self.assertEqual([(e[0], e[3]) for e in events(res, "kill")], [(land, 0)])
        recast = events(res, "damage", "requiem", target=1)
        self.assertEqual([e[0] for e in recast], [land + 0.25])
        self.assertAlmostEqual(recast[0][2], 462.0)

    def test_recasts_chain_on_kills_each_at_seventy_percent_of_the_last(self):
        # Slots 0 and 1 die to the first two; the third is 0.7 * 0.7 * 660 = 323.4 on the
        # survivor, and nothing follows. The delay is the cast's own: the bench's flat
        # 0.25 s, or the timeline's effect point 1.13 s.
        for timed in (False, True):
            with self.subTest(timed=timed):
                _, res = cast_now("Karthus", dummy=board(low=(0, 1), low_hp=200.0), duration=5.0,
                                  timed=timed)
                start, land = events(res, "cast")[0][0], landed(res)
                delay = land - start
                self.assertAlmostEqual(delay, 1.13 if timed else 0.25)
                self.assertEqual(len(events(res, "cast")), 1)
                requiems = [(e[0], e[3], e[2]) for e in events(res, "damage", "requiem")]
                self.assertEqual(len(requiems), 3)
                for (t, slot, _), (want_t, want_slot) in zip(requiems, ((land, 0), (land + delay, 1),
                                                                         (land + 2 * delay, 2))):
                    self.assertAlmostEqual(t, want_t)
                    self.assertEqual(slot, want_slot)
                self.assertAlmostEqual(requiems[2][2], 323.4)
                self.assertEqual([e[3] for e in events(res, "kill")], [0, 1])

    def test_no_recast_when_the_target_lives(self):
        _, res = cast_now("Karthus", dummy=board(), duration=3.0)
        self.assertEqual(len(events(res, "damage", "requiem")), 1)


class TestLucian(unittest.TestCase):
    def test_two_shots_at_two_stars(self):
        # PhysicalDamageCalc1 is 135 (attack damage) + 12 (ability power) = 147 at 2 stars;
        # through 50 armor 147 * 100 / 150 = 98, twice.
        _, res = cast_now("Lucian", dummy=board(armor=50.0), duration=1.0)
        shots = [(e[0], e[3], e[2]) for e in events(res, "damage", "shots")]
        land = landed(res)
        self.assertEqual(len(shots), 2)
        for t, slot, amount in shots:
            self.assertEqual((t, slot), (land, 0))
            self.assertAlmostEqual(amount, 98.0)

    def test_both_shots_are_at_the_target_so_a_lethal_first_wastes_the_second(self):
        _, res = cast_now("Lucian", dummy=board(low=(0,)), duration=1.0)
        self.assertEqual([e[3] for e in events(res, "damage", "shots")], [0])


class TestEzrealHeartsteelAndEncore(unittest.TestCase):
    EVERY_ATTACK = [{"startingMana": 500}, {"stats": [["manaPerAttack", 500]]}]

    def casts(self, traits, duration=3.0):
        return run("ezreal", fx=self.EVERY_ATTACK, traits=traits, dummy=uniform_board(),
                   duration=duration, pressure=False)[1]

    def test_the_upgrade_amplifies_the_detonation_and_widens_every_third_cast(self):
        # Heartsteel (3), his first Bias: PhysicalDamageCalc1 345 and
        # PhysicalDamageCalc2 113.85 each x (1 +
        # HeartsteelStan_PercentIncreasedAbilityDamage 0.25); the third cast
        # splashes within 2 hexes (slots 1, 2 and 4 packed), the others within 1
        res = self.casts([("DA_Heartsteel19", 2)])
        lands = [e[0] for e in events(res, "land")]
        self.assertGreaterEqual(len(lands), 4)
        for e in events(res, "damage", "detonation"):
            self.assertAlmostEqual(e[2], 345 * 1.25)
        splash = events(res, "damage", "splash")
        for e in splash:
            self.assertAlmostEqual(e[2], 113.85 * 1.25)
        self.assertEqual([sorted(e[3] for e in splash if e[0] == t) for t in lands[:4]],
                         [[1], [1], [1, 2, 4], [1]])

    def test_without_a_bias_the_detonation_is_plain(self):
        for traits in ([], [("DA_Heartsteel19", 1)]):
            with self.subTest(traits=traits):
                res = self.casts(traits)
                lands = [e[0] for e in events(res, "land")]
                for e in events(res, "damage", "detonation"):
                    self.assertAlmostEqual(e[2], 345.0)
                splash = events(res, "damage", "splash")
                self.assertEqual([sorted(e[3] for e in splash if e[0] == t) for t in lands[:4]],
                                 [[1]] * 4)

    def test_encore_fires_a_second_detonation(self):
        # Encore (2): the detonation again at 25%, on the target and the splash;
        # with the Heartsteel Upgrade too it is 25% of the raised detonation
        for traits, mult in (([("DA_Encore19", 1)], 0.25),
                             ([("DA_Encore19", 1), ("DA_Heartsteel19", 2)], 1.25 * 0.25)):
            with self.subTest(traits=traits):
                _, res = run("ezreal", fx=[{"startingMana": 500}], traits=traits, dummy=uniform_board(),
                             duration=0.5, pressure=False)
                encore = sorted((e[3], e[2]) for e in events(res, "damage", "encore"))
                self.assertEqual([e[0] for e in encore], [0, 1])
                self.assertAlmostEqual(encore[0][1], 345 * mult)
                self.assertAlmostEqual(encore[1][1], 113.85 * mult)
        _, res = run("ezreal", fx=[{"startingMana": 500}], dummy=uniform_board(), duration=0.5,
                     pressure=False)
        self.assertEqual(events(res, "damage", "encore"), [])


class TestJaxEdm(unittest.TestCase):
    def test_the_upgrade_fires_beams_at_the_two_nearest(self):
        # EDM (2): a beam of MagicDamageCalc2 75 at each of the EDM_NumBeams 2
        # nearest (slots 0 and 1). Packed, each passes through the frontline,
        # EDM_DamageReductionPerEnemyHit 0.4 less for each enemy before:
        # 75, 45, 15, then nothing. Spread out each reaches its enemy alone.
        for geometry, hits in (("clump", [(0, 75.0), (1, 45.0), (2, 15.0), (1, 75.0), (0, 45.0), (2, 15.0)]),
                               ("spread", [(0, 75.0), (1, 75.0)])):
            with self.subTest(geometry=geometry):
                _, res = run("jax", fx=[{"startingMana": 500}], traits=[("DA_EDM19", 1)], geometry=geometry,
                             dummy=uniform_board(), duration=0.5, pressure=False)
                beams = events(res, "damage", "edm beams")
                self.assertEqual([e[3] for e in beams], [h[0] for h in hits])
                for e, (_, amount) in zip(beams, hits):
                    self.assertAlmostEqual(e[2], amount)

    def test_no_beams_without_edm(self):
        _, res = run("jax", fx=[{"startingMana": 500}], dummy=uniform_board(), duration=0.5, pressure=False)
        self.assertEqual(events(res, "damage", "bash")[0][2], 300.0)
        self.assertEqual(events(res, "damage", "edm beams"), [])


class TestLucianEncore(unittest.TestCase):
    def test_encore_fires_a_third_shot_at_its_effectiveness(self):
        # PhysicalDamageCalc1 147 a shot, two of them; Encore's third at 25%
        # (2), 36.75, and 50% (4), 73.5
        for traits, share in (([], None), ([("DA_Encore19", 1)], 0.25), ([("DA_Encore19", 2)], 0.5)):
            with self.subTest(traits=traits):
                _, res = run("lucian", fx=[{"startingMana": 500}], traits=traits, dummy=uniform_board(),
                             duration=0.5, pressure=False)
                self.assertEqual([e[2] for e in events(res, "damage", "shots")], [147.0, 147.0])
                encore = events(res, "damage", "encore")
                if share is None:
                    self.assertEqual(encore, [])
                    continue
                self.assertEqual([(e[0], e[3]) for e in encore], [(0.25, 0)])
                self.assertAlmostEqual(encore[0][2], 147 * share)


if __name__ == "__main__":
    unittest.main()
