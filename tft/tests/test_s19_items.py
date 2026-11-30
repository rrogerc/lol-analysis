"""Set 19's item pool: every pooled item's entry reads the 19.1 rows the way
their tooltips print them, and the items whose text changed from 18.4b do
what the 19.1 text says.

Hand values come from the 19.1 tooltips (tft/data/set19/19.1/metatft.json):
the arithmetic is in the comments, the expected numbers are literals.
"""

import re
import unittest

from tft import sim as tft
from tft.tests.helpers19 import ENGINE, ITEM_FX, SNAP, fx_of, run, uniform_board

SNAP18 = tft.load_snapshot(18, "18.4b")
ITEM_FX18 = tft.load_item_effects(18)
POOL = tft.pool_items(SNAP, ITEM_FX)

# The pooled items whose entry differs from Set 18's, each for its 19.1 text.
CHANGED = {"DA_AdaptiveHelm", "DA_Bloodthirster", "DA_BlueBuff", "DA_Crownguard", "DA_Deathblade",
           "DA_RabadonsDeathcap", "DA_TitansResolve"}
# Effect keys that take a row as a factor (1.15 is +15%).
FACTOR_KEYS = {"manaMult", "adapMult", "adMult", "apMult", "hpMult", "hpCompoundMult"}
# Effect keys whose unit is ability power points, which a "20%" row already is.
POINT_KEYS = {"apPerInterval"}


def representative_units():
    """The first shop unit of each role kind, by api name."""
    units = {}
    for api in sorted(SNAP.units):
        units.setdefault(SNAP.units[api]["kind"], SNAP.units[api])
    return units


def row_refs(entry, key=None):
    """Every {"row": ...} reference in a hand-file entry, with the effect key
    it sits under (a list's references take the list's key)."""
    if isinstance(entry, dict):
        if "row" in entry:
            yield key, entry
            return
        for k, v in entry.items():
            yield from row_refs(v, k)
    elif isinstance(entry, list):
        for v in entry:
            yield from row_refs(v, key)


def body(items=(), *, hp=1000.0, ad=0.0, raw=0.0, period=1.0, duration=1.1, attack_speed=1.0,
         mana=0.0):
    """A plain body with stated numbers, one dummy with no resists hitting it
    for `raw` physical every `period` seconds from t = period, attacked by
    the unit once a second from t = 0 with no crit. No role or trait
    bonuses; a zero `mana` bar never casts."""
    dummy = {"critEv": 1.0, "enemyDebuffs": {}, "targetDebuffs": {}, "meleeRepositionSeconds": 0.0,
             "slots": [{"hp": 10 ** 9, "armor": 0.0, "mr": 0.0, "kind": "tank", "ad": raw,
                        "as": 1.0 / period, "ability": 0.0, "physicalShare": 1.0, "manaMax": 0.0,
                        "manaStart": 0.0, "manaPerAttack": 0.0, "manaFromDamage": False,
                        "nearby": True, "streams": 1, "lane": 3, "row": 0}]}
    spec = tft.cell_spec(SNAP, SNAP.unit("Leona"), 1, "clump", [], dummy, duration=duration,
                         pressure=True, item_fx=ITEM_FX, trait_fx={},
                         items=[SNAP.item(x)["api"] for x in items], driver="Driver", cast_timing={})
    spec["unit"].update(kind="Fighter", objective="fighter", castTime=0.0, timing=None)
    spec.update(immortal=False, enemyDebuffs={}, targetDebuffs={})
    spec["role"] = {"manaRegen": 0.0, "asPct": 0.0}
    kit = spec["kits"]["base"]
    kit.update(baseAd=ad, hpStar=hp)
    kit["stats"].update(hp=hp, ad=ad, armor=0.0, mr=0.0, mana=mana, initialMana=0.0,
                        critChance=0.0, critMult=1.0)
    kit["stats"]["as"] = attack_speed
    return spec


def fight(spec):
    return ENGINE.simulate(spec, True)


def evs(result, kind, src=None):
    return [e for e in result["trace"] if e[1] == kind and (src is None or e[4] == src)]


class TestPool(unittest.TestCase):
    def test_the_pool_is_set_18s_thirty_five_craftable_items(self):
        # DA_ prefix, two components, no Artifact/Radiant/Emblem/Component/
        # Spatula in the name, not excluded: the same 35 api names as 18.4b.
        # Set 19's craftable emblems and Tactician's items fall out by name
        # or by `excluded`, as Set 18's did.
        self.assertEqual(len(POOL), 35)
        self.assertEqual(set(POOL), set(tft.pool_items(SNAP18, ITEM_FX18)))
        self.assertNotIn("TFT_Emblem_CHANGEME", POOL)

    def test_every_pooled_item_has_an_entry_and_the_review_is_settled(self):
        self.assertEqual(set(ITEM_FX["items"]), set(POOL))
        self.assertNotIn("_review", ITEM_FX)

    def test_entries_reference_only_rows_the_item_has(self):
        for api in POOL:
            for key, ref in row_refs(ITEM_FX["items"][api]):
                with self.subTest(item=api, key=key, row=ref["row"]):
                    self.assertIn(ref["row"], SNAP.items[api]["curve"])

    def test_every_stat_on_a_stat_line_is_read(self):
        # Nothing on a pooled item's stat line drops silently: a known icon
        # and a row the item has.
        for api in POOL:
            item = SNAP.items[api]
            for tag in re.findall(r"<TFT(?:CurveTable|Attribute)\s+([^>]*)/>", item["statLine"]):
                attrs = dict(re.findall(r'(\w+)="([^"]*)"', tag))
                if attrs.get("type") != "stat":
                    continue
                with self.subTest(item=api, row=attrs.get("row")):
                    self.assertIn((attrs.get("icon") or "").split(".")[-1].lower(), tft._ICON_STAT)
                    self.assertIn(attrs.get("row") or attrs.get("fallbackRow"), item["curve"])

    def test_row_conventions_match_how_the_tooltip_prints_them(self):
        # Adaptive Helm's mana row went from 1.15 "percentMinusOne" to 0.15
        # "percent" between sets: a row's reading follows its tooltip format.
        for api in POOL:
            desc = SNAP.items[api]["desc"]
            curve = SNAP.items[api]["curve"]
            for key, ref in row_refs(ITEM_FX["items"][api]):
                m = re.search(r'<TFTCurveTable row="%s"([^>]*)/>(%%?)' % re.escape(ref["row"]), desc)
                if not m:
                    continue    # a row the text does not print (a cadence, a reach)
                fmt = dict(re.findall(r'(\w+)="([^"]*)"', m.group(1))).get("format", "").lower()
                value = tft.curve_at(curve[ref["row"]], 1)
                with self.subTest(item=api, row=ref["row"], format=fmt):
                    if fmt == "percentminusone":
                        self.assertGreater(value, 1.0)
                        self.assertTrue(ref.get("minusOne") or key in FACTOR_KEYS)
                    elif fmt == "percent":
                        self.assertFalse(ref.get("minusOne"))
                        self.assertNotEqual(ref.get("scale"), 0.01)
                    elif fmt == "invertedpercent":
                        self.assertEqual(key, "attackDamageTaken")
                    elif m.group(2) == "%":
                        self.assertTrue(ref.get("scale") == 0.01 or key in POINT_KEYS)

    def test_every_pooled_item_resolves_on_every_role_kind(self):
        units = representative_units()
        self.assertEqual(set(units), {"Assassin", "Fighter", "Marksman", "Caster", "Tank", "Specialist"})
        for kind, unit in units.items():
            for api in POOL:
                with self.subTest(kind=kind, unit=unit["api"], item=api):
                    spec = tft.item_spec(SNAP, api, ITEM_FX, unit)
                    self.assertEqual(spec["api"], api)
                    self.assertIsInstance(fx_of(unit["api"], items=(api,), driver="Driver"), dict)

    def test_unchanged_items_keep_set_18s_entries(self):
        # Archangel's and Quicksilver changed wording only, Morellonomicon,
        # Red Buff and Sunfire Cape a tag, Hand of Justice, Ionic Spark,
        # Spear of Shojin and Warmog's Armor a number their entry reads from
        # the row: none needs a different encoding.
        for api in POOL:
            if api in CHANGED:
                continue
            with self.subTest(item=api):
                self.assertEqual(ITEM_FX["items"][api], ITEM_FX18["items"][api])


class TestStatLines(unittest.TestCase):
    def test_changed_stat_lines_read_as_their_tooltips(self):
        cases = {
            # BaseAD/BaseAP 0.15 "percent", BaseOmnivamp 0.2 "percent"
            "DA_Bloodthirster": {"adPct": 0.15, "ap": 15.0, "mr": 20.0, "omnivamp": 0.20},
            # AbilityPower 0.1 "percent": 10 ability power
            "DA_Crownguard": {"hp": 100.0, "ap": 10.0, "armor": 20.0},
            # 60% attack damage, no Damage Amp any more
            "DA_Deathblade": {"adPct": 0.60},
            "DA_RabadonsDeathcap": {"ap": 60.0},
            "DA_BlueBuff": {"adPct": 0.15, "ap": 15.0, "manaRegen": 6.0},
            "DA_IonicSpark": {"hp": 350.0, "ap": 15.0, "mr": 35.0},
            "DA_SpearOfShojin": {"adPct": 0.18, "ap": 18.0, "manaRegen": 1.0},
            "DA_WarmogsArmor": {"hp": 550.0},
        }
        for api, stats in cases.items():
            with self.subTest(item=api):
                got = tft.parse_stat_line(SNAP.items[api])
                self.assertEqual(set(got), set(stats))
                for key, value in stats.items():
                    self.assertAlmostEqual(got[key], value)

    def test_text_only_changes_resolve_to_the_same_numbers(self):
        ahri = SNAP.unit("Ahri")
        # "Gain 20% Ability Power every 5 seconds in combat."
        self.assertEqual(tft.item_spec(SNAP, "DA_ArchangelsStaff", ITEM_FX, ahri)["apPerInterval"], [20.0, 5.0])
        # "Become Unstoppable for the first 18 seconds of combat. Gain 3%
        # stacking Attack Speed every second."
        quicksilver = tft.item_spec(SNAP, "DA_Quicksilver", ITEM_FX, ahri)
        self.assertAlmostEqual(quicksilver["asPerSecond"][0], 0.03)
        self.assertIsNone(quicksilver["asPerSecond"][1])
        self.assertEqual(quicksilver["ccImmuneDuration"], 18.0)


class TestDamageMultipliers(unittest.TestCase):
    def test_deathblade_multiplies_gained_attack_damage(self):
        # "Gain 15% additional Attack Damage from all sources", on the gain:
        # 100 * (1 + 0.60 * 1.15) = 169
        sheet, _ = fight(body(("Deathblade",), ad=100.0, duration=0.01))
        self.assertAlmostEqual(sheet["ad"], 169.0)
        # two copies add their extras: 100 * (1 + 1.20 * 1.30) = 256
        sheet, _ = fight(body(("Deathblade", "Deathblade"), ad=100.0, duration=0.01))
        self.assertAlmostEqual(sheet["ad"], 256.0)
        # another item's attack damage is a source too (Infinity Edge 35%):
        # 100 * (1 + (0.60 + 0.35) * 1.15) = 209.25
        sheet, _ = fight(body(("Deathblade", "Infinity Edge"), ad=100.0, duration=0.01))
        self.assertAlmostEqual(sheet["ad"], 209.25)
        # ability power is untouched: Infinity Edge has none, so the base 100
        self.assertAlmostEqual(sheet["ap"], 100.0)

    def test_deathblade_multiplies_attack_damage_gained_in_combat(self):
        # Kraken's Fury: 10% attack damage on the line, 3.5% more per attack
        # (its 10% attack speed makes the period 1 s). The engine counts an
        # attack's stack before it lands, so the third (t = 2) has three:
        # 100 * (1 + (0.60 + 0.10 + 3 * 0.035) * 1.15) = 192.575
        _, res = fight(body(("Deathblade", "Kraken's Fury"), ad=100.0, attack_speed=1.0 / 1.1,
                            duration=2.01))
        hits = evs(res, "damage")
        self.assertEqual([round(e[0], 9) for e in hits], [0.0, 1.0, 2.0])
        self.assertAlmostEqual(hits[2][2], 192.575)

    def test_rabadons_deathcap_multiplies_gained_ability_power(self):
        # "Gain 15% additional Ability Power from all sources": 100 + 60 * 1.15
        sheet, _ = fight(body(("Rabadon's Deathcap",), duration=0.01))
        self.assertAlmostEqual(sheet["ap"], 169.0)
        # two copies: 100 + 120 * 1.30 = 256
        sheet, _ = fight(body(("Rabadon's Deathcap",) * 2, duration=0.01))
        self.assertAlmostEqual(sheet["ap"], 256.0)
        # with Jeweled Gauntlet's 35: 100 + 95 * 1.15 = 209.25; no attack damage
        sheet, _ = fight(body(("Rabadon's Deathcap", "Jeweled Gauntlet"), ad=100.0, duration=0.01))
        self.assertAlmostEqual(sheet["ap"], 209.25)
        self.assertAlmostEqual(sheet["ad"], 100.0)

    def test_the_damage_amp_stats_are_gone(self):
        for name in ("Deathblade", "Rabadon's Deathcap"):
            with self.subTest(item=name):
                self.assertEqual(fx_of("Ahri", items=(name,))["amp"], 0.0)


class TestMana(unittest.TestCase):
    def test_blue_buff_starts_combat_with_ten_mana(self):
        # "Combat Start: Gain 10 Mana"; the Fighter's first attack at t = 0
        # adds 10 more: 10 + 10 = 20
        sheet, res = fight(body(("Blue Buff",), mana=1000.0, duration=0.01))
        self.assertEqual(sheet["manaStart"], 10.0)
        self.assertAlmostEqual(res["probe"]["mana"], 20.0)

    def test_adaptive_helm_multiplies_mana_but_not_the_combat_start_grant(self):
        # Helm: "Gain an additional 15% Mana from all sources", row 0.15
        # "percent": a factor of 1.15, copies adding
        self.assertAlmostEqual(fx_of("Ahri", items=("Adaptive Helm",))["manaMult"], 1.15)
        self.assertAlmostEqual(fx_of("Ahri", items=("Adaptive Helm",) * 2)["manaMult"], 1.30)
        # the attack's 10 is multiplied (11.5), Blue Buff's opening 10 is not
        _, res = fight(body(("Adaptive Helm",), mana=1000.0, duration=0.01))
        self.assertAlmostEqual(res["probe"]["mana"], 11.5)
        _, res = fight(body(("Adaptive Helm", "Blue Buff"), mana=1000.0, duration=0.01))
        self.assertAlmostEqual(res["probe"]["mana"], 21.5)

    def test_combat_start_mana_never_reaches_a_unit_without_a_mana_bar(self):
        for name in ("Jhin", "Gnar", "Kennen", "Olaf", "Smeech"):
            unit = SNAP.unit(name)
            self.assertNotEqual(unit["resource"], "Mana")
            for items in (("Blue Buff",), ("Protector's Vow",)):
                with self.subTest(unit=name, items=items):
                    sheet, res = run(name, items=items, driver="Driver", dummy=uniform_board(),
                                     duration=0.01, pressure=False)
                    self.assertEqual(sheet["manaMax"], 0.0)
                    self.assertEqual(res["probe"]["mana"],
                                     min(unit["stats"]["initialMana"], unit["stats"]["mana"]))


class TestDefense(unittest.TestCase):
    def test_crownguard_increases_its_own_shield(self):
        # 1000 + 100 health; "Gain a 20% max Health Shield for 8 seconds",
        # increased by 25%: 0.20 * 1100 * 1.25 = 275. (It is raised before
        # the trace starts, so the hit that spends it shows it.) A hit of
        # 1000 through 20 armor is 833.33: the shield takes 275, health the
        # rest, 1100 - 558.33 = 541.67
        _, res = fight(body(("Crownguard",), raw=1000.0, period=1.0, duration=1.01))
        self.assertAlmostEqual(res["shielded"], 275.0)
        self.assertAlmostEqual(res["hpLeft"], 1100.0 - (1000.0 * 100.0 / 120.0 - 275.0))

    def test_crownguard_increases_healing(self):
        # Dragon's Claw heals 2.5% max Health every 2 seconds. Health
        # (1000 + 100) * 1.06 = 1166; the shield 0.20 * 1166 * 1.25 = 291.5.
        # One hit of 1000 at t = 1.5 through 20 armor is 833.33, so the unit
        # is hurt when the heal comes at t = 2: 0.025 * 1166 * 1.25 = 36.4375
        _, res = fight(body(("Crownguard", "Dragon's Claw"), raw=1000.0, period=1.5, duration=2.1))
        self.assertAlmostEqual(res["shielded"], 291.5)
        heals = evs(res, "heal", "dragon's claw")
        self.assertEqual([round(e[0], 9) for e in heals], [2.0])
        self.assertAlmostEqual(heals[0][2], 36.4375)

    def test_bloodthirster_adds_omnivamp_after_its_shield(self):
        # Attacks deal 100 * 1.15 = 115. A hit of 600 at t = 1.5 leaves 400
        # of 1000: below 50%, the 25% shield (250) fires, and from then on
        # omnivamp is 20% + 15%. The attack at t = 2 heals 115 * 0.35 = 40.25
        _, res = fight(body(("Bloodthirster",), ad=100.0, raw=600.0, period=1.5, duration=2.1))
        shields = evs(res, "shield", "low health")
        self.assertEqual([round(e[0], 9) for e in shields], [1.5])
        self.assertAlmostEqual(shields[0][2], 250.0)
        heals = evs(res, "heal", "omnivamp")
        self.assertEqual([round(e[0], 9) for e in heals], [2.0])
        self.assertAlmostEqual(heals[0][2], 40.25)

    def test_bloodthirsters_shield_has_no_time_limit(self):
        # The 19.1 text gives the shield no duration (18.4b: "lasts up to 5
        # seconds"): fired at t = 7 by the one hit, it still stands at 13
        _, res = fight(body(("Bloodthirster",), raw=600.0, period=7.0, duration=13.0))
        self.assertEqual(len(evs(res, "shield", "low health")), 1)
        self.assertEqual(res["probe"]["shieldsActive"], 1)

    def test_hand_of_justice_omnivamp_is_twelve_percent(self):
        # 12% omnivamp, doubled below half health: 600 at t = 1.5 leaves
        # 400 of 1000, so the attack at t = 2 (100 * 1.18, its attack damage
        # no longer doubled) heals 118 * 0.24 = 28.32
        _, res = fight(body(("Hand of Justice",), ad=100.0, raw=600.0, period=1.5, duration=2.1))
        heals = evs(res, "heal", "omnivamp")
        self.assertEqual([round(e[0], 9) for e in heals], [2.0])
        self.assertAlmostEqual(heals[0][2], 28.32)

    def test_titans_resolve_grants_max_health_at_full_stacks(self):
        # 25 stacks of 2% from attacks and hits; at full stacks "gain 15% max
        # Health": 1000 * 0.15 = 150, healed with it
        _, res = fight(body(("Titan's Resolve",), ad=100.0, raw=1.0, period=0.1, duration=4.0))
        self.assertEqual(res["probe"]["adapStackN"], 25)
        self.assertAlmostEqual(res["probe"]["maxHp"], 1150.0)
        # and no Damage Amp any more: an attack at full stacks deals
        # 100 * (1 + 25 * 0.02) = 150, not 165
        self.assertAlmostEqual(evs(res, "damage")[-1][2], 150.0)

    def test_titans_health_joins_the_item_health_pool(self):
        # Warmog's 550 health and 18%: (1000 + 550) * 1.18 = 1829 to start;
        # Titan's 15% joins the 18%: 1550 * (1 + 0.18 + 0.15) = 2061.5
        sheet, res = fight(body(("Titan's Resolve", "Warmog's Armor"), raw=1.0, period=0.1, duration=4.0))
        self.assertAlmostEqual(sheet["hp"], 1829.0)
        self.assertAlmostEqual(res["probe"]["maxHp"], 2061.5)

    def test_titans_health_comes_once_per_copy(self):
        # two copies share the count and both fill at 25: 1000 * (1 + 2 * 0.15)
        _, res = fight(body(("Titan's Resolve",) * 2, raw=1.0, period=0.1, duration=6.0))
        self.assertAlmostEqual(res["probe"]["maxHp"], 1300.0)


if __name__ == "__main__":
    unittest.main()
