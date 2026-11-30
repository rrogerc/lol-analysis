"""Set 19's traits: how their tables read, the shape `Snapshot._trait`
gives them, the breakpoints a unit is ranked under, and what each trait
does in the one-unit fight. Tooltip values are written as literals with the
arithmetic beside them; a unit at 2 stars has 1.8 times its base health.

Set 18 must not move: its tables still hold between keys, its levels are
still one per effect, and the cells interpolating would change are pinned
here so the reason for the gate stays visible.
"""

import unittest

from tft import sim as tft
from tft.tests import helpers19 as h

SNAP = h.SNAP
FX = h.TRAIT_FX


def value(api, row, column):
    trait = SNAP.traits[api]
    return tft.trait_value(trait, trait["curve"][row], column)


# Trait effects are pinned on the plain base driver ("Driver": attacks only),
# so a unit's own ability (its shields, extra hits) never mixes into the
# trait's numbers. Pass `driver=` to see a trait through a real driver.
def fx(unit, traits, **kw):
    kw.setdefault("driver", "Driver")
    return h.fx_of(unit, traits=traits, **kw)


def opening(unit, traits, **kw):
    kw.setdefault("driver", "Driver")
    return h.ENGINE.simulate(h.spec_for(unit, traits=traits, **kw), False)[0]


def fight(unit, traits, **kw):
    kw.setdefault("driver", "Driver")
    return h.ENGINE.simulate(h.spec_for(unit, traits=traits, **kw), True)[1]


def breakdown(result, src):
    return result["breakdown"].get(src, 0.0)


def times(result, kind, src):
    return [e[0] for e in h.events(result, kind, src)]


def contexts(unit):
    return tft.unit_trait_contexts(SNAP, SNAP.unit(unit), FX)


def breakpoint(unit, context, api):
    column = dict(contexts(unit)[0][context])[api]
    return SNAP.traits[api]["levels"][column - 1], column


class TraitTablesInterpolate(unittest.TestCase):
    # Every tooltip cell where holding the key before and interpolating
    # disagree in 19.1 (research notes 3.0a): the wiki shows the right column.
    CELLS = [
        ("DA_Arcanist19", "ArcanistAP", 1, 0.25),          # [0,0],[3,0.75]: 0.75 / 3
        ("DA_Arcanist19", "ArcanistAP", 2, 0.5),           # 0.75 * 2 / 3
        ("DA_Choreographer19", "DamageAmp", 3, 0.15),      # halfway from 0.1 (2) to 0.2 (4)
        ("DA_Encore19", "RecastEffectiveness", 1, 0.25),   # [0,0],[2,0.5]
        ("DA_GlitterBomb19", "BaseAttackSpeed", 2, 0.15),  # halfway from 0.1 to 0.2
        ("DA_GlitterBomb19", "BaseHealth", 2, 150),        # halfway from 100 to 200
        ("DA_Hitmaker19", "BonusAD", 1, 0.2),              # [0,0],[2,0.4]
        ("DA_Hitmaker19", "NumHitmakers", 1, 1),           # [0,0],[2,2]
        ("DA_Pentakill19", "ADAP", 1, 0.15),               # [0,0],[2,0.3]
        ("DA_Pentakill19", "NumGhouls", 2, 3),             # halfway from 2 (1) to 4 (3)
        ("DA_Renegade19", "CritChance", 2, 0.20),          # halfway from 0.15 to 0.25
        ("DA_Renegade19", "CritDamage", 2, 0.16),          # halfway from 0.12 to 0.2
        ("DA_Swiftstriker19", "SwiftieAS", 3, 0.15),       # halfway from 0.08 (2) to 0.22 (4)
    ]

    def test_the_thirteen_tooltip_cells_read_the_interpolated_value(self):
        for api, row, column, expected in self.CELLS:
            with self.subTest(api=api, row=row, column=column):
                self.assertAlmostEqual(value(api, row, column), expected, places=12)
                # and the step-hold reading they replace was wrong
                self.assertNotAlmostEqual(tft.curve_at(SNAP.traits[api]["curve"][row], column), expected)

    def test_heartsteels_one_bias_at_three_is_the_interpolated_value(self):
        self.assertEqual(value("DA_Heartsteel19", "NumBiases", 2), 1)   # [1,0],[3,2]

    def test_keys_read_as_they_are_and_the_ends_hold(self):
        self.assertEqual(value("DA_Bodyguard19", "BodyguardDefensees", 2), 70)
        self.assertEqual(value("DA_KDA19", "StunDuration", 5), 0.8)     # one key at column 1
        self.assertEqual(tft.trait_curve_at([[1, 3], [3, 5]], 0), 3)
        self.assertEqual(tft.trait_curve_at([[1, 3], [3, 5]], 9), 5)

    def test_the_fights_read_the_interpolated_columns(self):
        spec = tft.trait_spec(SNAP, "DA_Renegade19", 2, FX, SNAP.unit("Aurora"))
        self.assertEqual(dict(spec["stats"]), {"crit": 0.2, "critDmg": 0.16})

    def test_unit_rows_and_unique_trait_rows_still_hold(self):
        for trait in SNAP.traits.values():
            if trait["type"] == "unique":
                self.assertFalse(trait["interpolate"], trait["name"])
        # a unit row that skips its 2-star key reads the 1-star value at 2 stars
        found = 0
        for unit in SNAP.units.values():
            for name, row in unit["curve"].items():
                columns = [c for c, _ in row]
                if 1 in columns and 3 in columns and 2 not in columns and row[0][1] != row[-1][1]:
                    kit = h.kit(unit["api"], star=2)
                    self.assertEqual(kit["rows"][name], tft.curve_at(row, 1), (unit["name"], name))
                    found += 1
        self.assertGreater(found, 0)
        # Amumu's Emo rows reach his driver held at his star, not interpolated
        amumu = h.kit("Amumu", star=2)
        emo = next(SNAP.traits[a] for a in SNAP.unit("Amumu")["traitApis"] if SNAP.traits[a]["type"] == "unique")
        self.assertTrue(emo["curve"])
        for name, row in emo["curve"].items():
            self.assertEqual(amumu["rows"][f"Unique.{name}"], tft.curve_at(row, 2))

    def test_tooltip_formats_p_and_minus1_render(self):
        self.assertIn("below 10% Health", tft.trait_description(SNAP.traits["DA_Pentakill19"]))


class Set18DoesNotMove(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snaps = [tft.load_snapshot(18, patch) for patch in tft.patch_dirs(18)]

    def test_every_set18_trait_cell_reads_as_before(self):
        """Every row of every trait in every archived Set 18 patch, at every
        breakpoint column: the new reader gives the old step-hold value."""
        cells = 0
        for snap in self.snaps:
            for trait in snap.traits.values():
                self.assertFalse(trait["interpolate"])
                for rows in (trait["curve"], trait["values"]):
                    for name, row in rows.items():
                        if not row:
                            continue
                        for column in range(0, len(trait["levels"]) + 1):
                            self.assertEqual(tft.trait_value(trait, row, column), tft.curve_at(row, column),
                                             (snap.patch, trait["name"], name, column))
                            cells += 1
        self.assertGreater(cells, 5000)

    def test_interpolating_set18_would_have_moved_37_cells(self):
        """Why the reading is gated by set: these breakpoint cells differ."""
        moved = set()
        for snap in self.snaps:
            for trait in snap.traits.values():
                for name, row in trait["curve"].items():
                    for column in range(1, len(trait["levels"]) + 1):
                        if row and tft.trait_curve_at(row, column, True) != tft.curve_at(row, column):
                            moved.add((trait["api"], name, column))
        self.assertEqual(len(moved), 37)
        self.assertIn(("DA_Riftbeast18", "CapstoneAD", 1), moved)        # 0 held, 1/60 linear
        self.assertIn(("DA_18_Invoker", "TeamManaRegen", 2), moved)       # 1 held, 1.5 linear
        self.assertIn(("DA_18_Spellweaver", "APPerCast", 2), moved)

    def test_set18_keeps_one_level_and_style_per_effect(self):
        rival = self.snaps[-1].traits["DA_18_Rival"]
        self.assertEqual(rival["levels"], [1, 1, 2])
        self.assertEqual(rival["styles"], [4, 1, 4])
        self.assertEqual(rival["columns"], [1, 2, 3])
        self.assertEqual(rival["count"], "units")

    def test_set18_unique_traits_stay_reported_unmodeled(self):
        snap = self.snaps[-1]
        fx18 = tft.load_trait_effects(18)
        self.assertNotIn(tft.UNIQUE_TRAITS_IN_KIT, fx18)
        for unit in snap.units.values():
            unique = [snap.traits[a]["name"] for a in unit["traitApis"]
                      if a in snap.traits and snap.traits[a]["type"] == "unique" and a not in fx18]
            _, unmodeled = tft.unit_trait_contexts(snap, unit, fx18)
            for name in unique:
                self.assertIn(name, unmodeled)

    def test_set18_trait_specs_carry_no_set19_fields(self):
        snap = self.snaps[-1]
        fx18 = tft.load_trait_effects(18)
        for api in fx18:
            if api.startswith("_") or api not in snap.traits:
                continue
            for column in range(1, len(snap.traits[api]["levels"]) + 1):
                spec = tft.trait_spec(snap, api, column, fx18, snap.unit("Ahri"))
                self.assertFalse({"level", "column", "pulses", "bonusDamage"} & set(spec))


class TraitShape(unittest.TestCase):
    def test_every_set19_trait_has_distinct_ascending_levels_with_a_column_and_style_each(self):
        for trait in SNAP.traits.values():
            with self.subTest(trait=trait["name"]):
                self.assertEqual(trait["levels"], sorted(set(trait["levels"])))
                self.assertEqual(len(trait["styles"]), len(trait["levels"]))
                self.assertEqual(trait["columns"], list(range(1, len(trait["levels"]) + 1)))
                self.assertEqual({v["level"] for v in trait["variants"]}, set(trait["levels"]))

    def test_a_levels_column_reads_what_its_own_tooltip_shows(self):
        """Every row a level's base tooltip names with a column reads the same
        value at that level's column (R&B (2) names column 1 of a constant row)."""
        import re
        checked = 0
        for trait in SNAP.traits.values():
            if trait["type"] == "unique":   # their columns are star levels
                continue
            for v in trait["variants"]:
                if not v["base"]:
                    continue
                for tag in re.findall(r"<TFTCurveTable\b[^>]*/>", v["desc"] or ""):
                    attrs = dict(re.findall(r'(\w+)="([^"]*)"', tag))
                    if "column" in attrs and attrs.get("row") in trait["curve"]:
                        self.assertEqual(value(trait["api"], attrs["row"], int(attrs["column"])),
                                         value(trait["api"], attrs["row"], v["column"]),
                                         (trait["name"], v["level"], attrs["row"]))
                        checked += 1
        self.assertGreater(checked, 50)

    def test_true_damage_sides_and_prismatic_records_are_variants(self):
        td = SNAP.traits["DA_TrueDamage19"]
        self.assertEqual(td["levels"], [3, 5])
        self.assertEqual(td["styles"], [1, 4])
        self.assertEqual([(v["level"], v["column"], v["prismatic"], v["base"]) for v in td["variants"]],
                         [(3, 1, False, True), (3, 1, False, False), (5, 2, False, True),
                          (5, 3, True, False), (5, 2, False, False), (5, 3, True, False)])
        # the prismatic column reads the tooltip's 67%; A-Side (5) reads 30%
        self.assertEqual(value("DA_TrueDamage19", "SideB_BonusTDPercent", 3), 0.67)

    def test_heartsteel_and_pentakill_prismatic_seven_is_a_variant_of_seven(self):
        hs, pk = SNAP.traits["DA_Heartsteel19"], SNAP.traits["DA_Pentakill19"]
        self.assertEqual((hs["levels"], hs["styles"]), ([1, 3, 5, 7], [1, 3, 3, 4]))
        self.assertEqual((pk["levels"], pk["styles"]), ([3, 5, 7], [1, 3, 4]))
        self.assertEqual([(v["level"], v["column"]) for v in hs["variants"] if v["prismatic"]], [(7, 4)])
        self.assertEqual([(v["level"], v["column"]) for v in pk["variants"] if v["prismatic"]], [(7, 3)])

    def test_kda_counts_stars(self):
        kda = SNAP.traits["DA_KDA19"]
        self.assertEqual(kda["count"], "stars")
        self.assertEqual(kda["levels"], [3, 5, 7, 10, 13, 15, 21])
        self.assertEqual(kda["styles"][-1], 5)
        others = [t["name"] for t in SNAP.traits.values() if t["count"] != "units"]
        self.assertEqual(others, ["K/DA"])

    def test_beach_pop_takes_its_breakpoints_from_the_override(self):
        bp = SNAP.traits["DA_OceanSong19"]
        override = SNAP.overrides["traits"]["DA_OceanSong19"]
        self.assertEqual(override["levels"], [3, 5, 7])
        self.assertIn("BEACH POP (3|5|7)", override["_source"])
        self.assertEqual((bp["levels"], bp["styles"], bp["columns"]), ([3, 5, 7], [1, 3, 4], [1, 2, 3]))
        # the wiki's tiers, column by column: 25% / 45% Attack Speed, 5 / 9 Mana, the breeze at 7
        self.assertEqual([value("DA_OceanSong19", "AttackSpeed", c) for c in (1, 2, 3)], [0.25, 0.45, 0.45])
        self.assertEqual([value("DA_OceanSong19", "ManaRegen", c) for c in (1, 2, 3)], [5, 9, 9])
        self.assertEqual([value("DA_OceanSong19", "OceanBreezeHealing", c) for c in (1, 2, 3)], [0, 0, 0.2])

    def test_a_levels_override_must_be_whole(self):
        snap = tft.Snapshot(19, "19.1")
        snap.overrides["traits"]["DA_OceanSong19"] = {"levels": [5, 3], "styles": [1, 3]}
        raw = next(t for t in snap.raw["traits"] if t["apiName"] == "DA_OceanSong19")
        with self.assertRaises(ValueError):
            snap._trait(raw)


class BreakpointsAUnitIsRankedUnder(unittest.TestCase):
    def test_high_stops_short_of_prismatic_variants_and_tiers(self):
        self.assertEqual(breakpoint("Ekko", "high", "DA_TrueDamage19"), (5, 2))
        self.assertEqual(breakpoint("Kayn", "high", "DA_Heartsteel19"), (7, 4))
        self.assertEqual(breakpoint("Karthus", "high", "DA_Pentakill19"), (7, 3))
        self.assertEqual(breakpoint("Annie", "high", "DA_IonicSpark19"), (7, 3))   # 10 is prismatic
        self.assertEqual(breakpoint("Ahri", "high", "DA_KDA19"), (15, 6))         # 21 is prismatic
        self.assertEqual(breakpoint("Ahri", "low", "DA_KDA19"), (3, 1))
        self.assertEqual(breakpoint("Ashe", "low", "DA_OceanSong19"), (3, 1))

    def test_unique_traits_are_their_units_kit_and_never_unmodeled(self):
        meta = {t["api"]: t for t in tft.api_meta(SNAP)["traits"]}
        for unit in SNAP.units.values():
            _, unmodeled = contexts(unit["api"])
            for api in unit["traitApis"]:
                trait = SNAP.traits[api]
                if trait["type"] == "unique":
                    self.assertNotIn(trait["name"], unmodeled)
                    self.assertTrue(meta[api]["modeled"])
                    self.assertEqual(meta[api]["note"], f"Part of {unit['name']}'s kit: modeled by its driver.")

    def test_every_band_and_class_has_an_entry_and_only_two_are_unmodeled(self):
        regular = {api for api, t in SNAP.traits.items() if t["type"] != "unique"}
        self.assertEqual(len(regular), 29)
        self.assertEqual(regular, {api for api in FX if not api.startswith("_")})
        meta = {t["api"]: t for t in tft.api_meta(SNAP)["traits"]}
        self.assertEqual({meta[api]["name"] for api in regular if not meta[api]["modeled"]},
                         {"Illbeats", "Mystical Instrument"})
        self.assertEqual(contexts("Braum")[1], ["Illbeats"])


class EffectsOnOneUnit(unittest.TestCase):
    """At least one hand-computed check per modeled trait."""

    def test_arcanist(self):
        # (6) 75% Ability Power for Arcanists: 75 points on 100
        self.assertAlmostEqual(fx("Karthus", [("DA_Arcanist19", 3)])["ap"], 75.0)
        self.assertAlmostEqual(fx("Karthus", [("DA_Arcanist19", 1)])["ap"], 25.0)

    def test_bodyguard(self):
        # 15 for the team + 22 / 105 more for Bodyguards
        for column, total in ((1, 37), (3, 120)):
            composed = fx("Jax", [("DA_Bodyguard19", column)])
            self.assertEqual((composed["armor"], composed["mr"]), (total, total))

    def test_renegade(self):
        composed = fx("Aurora", [("DA_Renegade19", 4)])
        self.assertAlmostEqual(composed["crit"], 0.35)
        self.assertAlmostEqual(composed["critDmg"], 0.22)
        self.assertEqual(composed["precision"], 1)
        self.assertAlmostEqual(composed["durability"], 0.10)

    def test_hitmaker(self):
        # 12% for every Hitmaker + 20% (2) / 40% (4) for a Big Shot
        self.assertAlmostEqual(fx("Jinx", [("DA_Hitmaker19", 1)])["adPct"], 0.32)
        self.assertAlmostEqual(fx("Jinx", [("DA_Hitmaker19", 2)])["adPct"], 0.52)

    def test_gu_feng(self):
        # 2% AD and AP and 2 Armor and MR per level at level 8; (3) 2% Health per level
        low = fx("Xayah", [("DA_Heavenscale19", 1)])
        self.assertAlmostEqual(low["adPct"], 0.16)
        self.assertAlmostEqual(low["ap"], 16.0)
        self.assertEqual((low["armor"], low["mr"]), (16, 16))
        self.assertAlmostEqual(low["hpMult"], 1.0)
        self.assertAlmostEqual(fx("Xayah", [("DA_Heavenscale19", 2)])["hpMult"], 1.16)

    def test_heartsteel(self):
        # (1) Kayn's own 7% AD; (7) all seven members' bonuses, each x(1 + 1.2)
        self.assertAlmostEqual(fx("Kayn", [("DA_Heartsteel19", 1)])["adPct"], 0.07)
        high = fx("Kayn", [("DA_Heartsteel19", 4)])
        self.assertAlmostEqual(high["adPct"], 0.07 * 2.2)
        self.assertAlmostEqual(high["hp"], 75 * 2.2)
        self.assertAlmostEqual(high["crit"], 0.10 * 2.2)
        self.assertAlmostEqual(high["armor"], 8 * 2.2)
        self.assertAlmostEqual(high["ap"], 7 * 2.2)
        self.assertAlmostEqual(high["asPct"], 0.20 + 0.06 * 2.2)   # a fighter's stage-4 20% too
        self.assertAlmostEqual(high["omnivamp"], 0.05 * 2.2)
        # from (3) on the unit is a Bias: its driver's Heartsteel Upgrade applies
        self.assertNotIn("abilityUpgrade", tft.trait_spec(SNAP, "DA_Heartsteel19", 1, FX, SNAP.unit("Kayn")))
        self.assertTrue(tft.trait_spec(SNAP, "DA_Heartsteel19", 2, FX, SNAP.unit("Kayn"))["abilityUpgrade"])

    def test_hyperpop(self):
        # (3) 150 Health, 15% Attack Speed (both interpolated)
        composed = fx("Ziggs", [("DA_GlitterBomb19", 2)])
        self.assertAlmostEqual(composed["hp"], 150.0)
        self.assertAlmostEqual(composed["asPct"], 0.15)

    def test_ionic_spark(self):
        # (5) 225 Health and a 22% gift: Annie deals magic damage, so 22 AP
        composed = fx("Annie", [("DA_IonicSpark19", 2)])
        self.assertEqual(composed["hp"], 225)
        self.assertAlmostEqual(composed["ap"], 22.0)
        self.assertAlmostEqual(fx("Annie", [("DA_IonicSpark19", 1)])["ap"], 0.0)
        # a letter every 4 seconds: +7% Attack Speed each, kept
        res = fight("Lux", [("DA_IonicSpark19", 1)], duration=13.0)
        self.assertEqual(times(res, "trait pulse", "trait pulse"), [4.0, 8.0, 12.0])

    def test_jazz(self):
        # Lucian's own non-unique traits: Jazz, Hitmaker, Encore = 3
        low = fx("Lucian", [("DA_Jazz19", 1)])
        self.assertAlmostEqual(low["hpMult"], 1 + 3 * 0.015)
        self.assertAlmostEqual(low["amp"], 3 * 0.01)
        self.assertAlmostEqual(fx("Lucian", [("DA_Jazz19", 3)])["amp"], 3 * 0.02)

    def test_kda(self):
        # (15 stars): abilities cost 10% x 1.25 less, at combat start and after
        # 8 s (the sheet reports the bar as it stands after the fight): 30 - 2 x 3.75
        self.assertAlmostEqual(opening("Ahri", [("DA_KDA19", 6)])["manaMax"], 22.5)
        self.assertAlmostEqual(opening("Ahri", [("DA_KDA19", 1)])["manaMax"], 24.0)
        res = fight("Ahri", [("DA_KDA19", 6)], dummy=h.uniform_board())
        # again after 8 s: the 12% x 1.25 max Health shield of an 850 x 1.8 health Ahri
        shields = [e for e in h.events(res, "shield", "trait shield")]
        self.assertEqual([e[0] for e in shields], [8.0])
        self.assertAlmostEqual(shields[0][2], 0.15 * 850 * 1.8)
        # stun every enemy twice (0.8 s each); 10% max Health over 8 s, twice
        self.assertAlmostEqual(res["ccTime"], 6 * 2 * 0.8)
        self.assertAlmostEqual(breakdown(res, "trait damage"), 6 * 2 * 0.10 * 10 ** 6, delta=1e-3)

    def test_pentakill(self):
        composed = fx("Karthus", [("DA_Pentakill19", 1)])
        self.assertAlmostEqual(composed["adPct"], 0.15)
        self.assertAlmostEqual(composed["ap"], 15.0)
        # the first 2 (3) / 4 (7) enemies below 10% Health are executed. A hit
        # is 45 AD x (1 + 15% / 35%) x the 1.1 crit expectation: 56.925 /
        # 66.825; a dummy of 180 / 210 Health is left with 9.225 / 9.525
        # (under 18 / 21) after three hits, so all six would be executed
        for column, hp, count in ((1, 180, 2), (3, 210, 4)):
            res = fight("Karthus", [("DA_Pentakill19", column)], dummy=h.uniform_board(hp=hp))
            self.assertEqual(len(h.events(res, "damage", "trait execute")), count)

    def test_r_and_b(self):
        # (1) 6% less damage from abilities; attacks are untouched
        board = dict(h.DUMMY)
        plain = fight("Rell", [], dummy=board)
        rnb = fight("Rell", [("DA_RnB19", 1)], dummy=board)
        spells = lambda res: [e[2] for e in res["trace"] if e[1] == "take" and e[4] == "magic"]
        self.assertTrue(spells(plain))
        self.assertAlmostEqual(spells(rnb)[0], 0.94 * spells(plain)[0])

    def test_rock(self):
        # (7) the Idol's bolts repeat 18% of the damage as magic damage; nothing below
        board = h.uniform_board()
        res = fight("Vayne", [("DA_DemonVision19", 4)], dummy=board)
        self.assertAlmostEqual(breakdown(res, "infernal idol"), 0.18 * breakdown(res, "auto"), places=6)
        self.assertEqual(breakdown(fight("Vayne", [("DA_DemonVision19", 3)], dummy=board), "infernal idol"), 0)

    def test_true_damage(self):
        # A-Side (5): 30% bonus true damage on every hit
        res = fight("Senna", [("DA_TrueDamage19", 2)], dummy=h.uniform_board())
        self.assertAlmostEqual(breakdown(res, "true damage"), 0.30 * breakdown(res, "auto"), places=6)

    def test_beach_pop(self):
        self.assertAlmostEqual(fx("Ashe", [("DA_OceanSong19", 1)])["asPct"], 0.25)
        # 5 Mana and 2% Health every 3 s; at (7) the breeze every 10 s too
        low = fight("Ashe", [("DA_OceanSong19", 1)], duration=10.0)
        self.assertEqual(times(low, "trait pulse", "trait pulse"), [3.0, 6.0, 9.0])
        high = fight("Ashe", [("DA_OceanSong19", 3)], duration=10.0)
        self.assertEqual(times(high, "trait pulse", "trait pulse"), [3.0, 6.0, 9.0, 10.0])

    def test_classical(self):
        self.assertAlmostEqual(fx("Katarina", [("DA_Virtuosos19", 1)])["amp"], 0.08)
        spec = tft.trait_spec(SNAP, "DA_Virtuosos19", 2, FX, SNAP.unit("Katarina"))
        # 10% less damage from the Captivated, 1% per 6 s, (4) 10% Health roses
        self.assertEqual(spec["captivate"], [0.1, 0.01, 6, 0.1])

    def test_choreographer(self):
        # carries stand behind: double Damage Amp, 2 x 6% (2) / 2 x 15% (4)
        self.assertAlmostEqual(fx("Lulu", [("DA_Choreographer19", 1)])["amp"], 0.12)
        self.assertAlmostEqual(fx("Lulu", [("DA_Choreographer19", 3)])["amp"], 0.30)
        # tanks in the front rows: double Shield, 2 x 150, from combat start
        self.assertEqual(fx("Garen", [("DA_Choreographer19", 1)])["amp"], 0.0)
        self.assertAlmostEqual(fight("Garen", [("DA_Choreographer19", 1)])["shielded"], 300.0)

    def test_collab(self):
        # inspired at the 8th damage instance: +12% AD and AP from then on
        res = fight("Ashe", [("DA_Collab19", 1)], dummy=h.uniform_board(), duration=12.0)
        attacks = times(res, "attack", "")
        inspired = h.events(res, "trait stats", "inspired")
        self.assertEqual([(e[0], e[2]) for e in inspired], [(attacks[7], 0.12)])

    def test_edm_and_encore_reach_the_driver(self):
        edm = tft.trait_spec(SNAP, "DA_EDM19", 1, FX, SNAP.unit("Jax"))
        self.assertEqual((edm["level"], edm["column"], edm["abilityUpgrade"]), (2.0, 1.0, True))
        self.assertEqual(tft.trait_spec(SNAP, "DA_Encore19", 1, FX, SNAP.unit("Ezreal"))["encore"], 0.25)
        self.assertEqual(tft.trait_spec(SNAP, "DA_Encore19", 2, FX, SNAP.unit("Ezreal"))["encore"], 0.5)

    def test_frontman(self):
        # (2): 100 Health and 15% max Health; 25% after the first cast
        base = 700 * 1.8 + 100
        self.assertAlmostEqual(opening("Kobuko", [("DA_Frontman19", 1)])["hp"], base * 1.15)
        res = fight("Kobuko", [("DA_Frontman19", 1)])
        self.assertGreater(res["casts"], 0)
        self.assertAlmostEqual(res["probe"]["maxHp"], base * 1.15 + base * 0.10)

    def test_juggernaut(self):
        # 18% durability at full Health, toward 25% as it falls
        self.assertAlmostEqual(opening("Taric", [("DA_Juggernaut19", 1)])["durability"], 0.18)
        plain = fight("Taric", [])
        jugg = fight("Taric", [("DA_Juggernaut19", 1)])
        first = lambda res: next(e[2] for e in res["trace"] if e[1] == "take")
        self.assertAlmostEqual(first(jugg), first(plain) * (1 - 0.18))

    def test_manager(self):
        # in the spotlight: 6% AD and AP at combat start, again every 5 s
        sheet = opening("Leona", [("DA_Manager19", 1)])
        kit = h.kit("Leona")
        self.assertAlmostEqual(sheet["ad"], kit["baseAd"] * 1.06)
        self.assertAlmostEqual(sheet["ap"], 106.0)
        res = fight("Leona", [("DA_Manager19", 2)], duration=11.0, pressure=False)
        self.assertEqual(times(res, "trait pulse", "trait pulse"), [5.0, 10.0])

    def test_prodigy(self):
        # the team's 1 + 6 for a Prodigy (5), and a Caster's own 2
        self.assertAlmostEqual(fx("Janna", [("DA_Prodigy19", 4)])["manaRegen"], 1 + 6 + 2)

    def test_slayer(self):
        # (2) 20% Attack Speed on top of a fighter's stage-4 20%; 8% Omnivamp
        sheet = opening("Katarina", [("DA_Mosher19", 1)])
        self.assertAlmostEqual(sheet["as"], 0.75 * (1 + 0.20 + 0.20))
        self.assertAlmostEqual(sheet["omnivamp"], 0.08)
        spec = tft.trait_spec(SNAP, "DA_Mosher19", 3, FX, SNAP.unit("Katarina"))
        self.assertEqual(spec["missingHealthBonus"], [0.55, 0.12, 1])

    def test_swiftstriker(self):
        # the team's 10%, then +5% every 2 s, 5 times
        self.assertAlmostEqual(fx("Ashe", [("DA_Swiftstriker19", 1)])["asPct"], 0.10)
        res = fight("Ashe", [("DA_Swiftstriker19", 1)], duration=14.0)
        self.assertEqual(times(res, "trait pulse", "trait pulse"), [2.0, 4.0, 6.0, 8.0, 10.0])

    def test_trickshot(self):
        # (2) one ricochet for 22% of the hit, before mitigation
        board = h.uniform_board()
        res = fight("Kai'Sa", [("DA_Trickshot19", 1)], dummy=board)
        self.assertAlmostEqual(breakdown(res, "ricochet"), 0.22 * breakdown(res, "auto"), places=6)
        # (4) two: 33% and 33% of that
        res = fight("Kai'Sa", [("DA_Trickshot19", 3)], dummy=board)
        self.assertAlmostEqual(breakdown(res, "ricochet"), (0.33 + 0.33 * 0.33) * breakdown(res, "auto"),
                               places=6)


if __name__ == "__main__":
    unittest.main()
