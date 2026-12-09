"""Hand-computed checks for the builds stat layer, engine, cache, and leaderboard.

Run: python3 -m unittest lol/tests/test_builds.py -v

The math tests pin the League formulas to values computed by hand from the
wiki; the integration tests read the committed lol/data/items snapshot, so they
also catch a meraki schema change sneaking past ITEM_STAT_MAP.
"""

from contextlib import redirect_stdout
import copy
import glob
import io
import itertools
import json
import math
import os
import re
import shutil
import statistics
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from lol import builds, items, leaderboard
from web import server


def fake_champ(**dd_overrides):
    """A Kayle-shaped champion snapshot (patch 16.16 values)."""
    dd = {"name": "Kayle", "stats": {
        "hp": 670, "hpperlevel": 92, "mp": 330, "mpperlevel": 50,
        "armor": 26, "armorperlevel": 4.2,
        "spellblock": 22, "spellblockperlevel": 1.3,
        "attackdamage": 50, "attackdamageperlevel": 0,
        "attackspeed": 0.625, "attackspeedperlevel": 1.5,
        "movespeed": 335, "attackrange": 175,
    }}
    dd["stats"].update(dd_overrides)
    mk = {"stats": {"attackSpeedRatio": {"flat": 0.667},
                    "criticalStrikeDamage": {"flat": 175.0}}}
    return {"slug": "kayle", "dd": dd, "mk": mk, "meta": {"patch": "16.16"}}


# the full-build tank, as measured (builds.TARGET_STATS)
TANK_FULL = (5000, 275, 140, 2600)


def enum_one(champ, pool, effects, kit, level, ranks, hp, armor, mr, duration,
             bonus_hp=0.0, **kw):
    """enumerate_builds against a single target, in the one-target shape:
    ([(ids, sheet, fight result)] best-first, count)."""
    target = dict(targetHp=hp, armor=armor, mr=mr, duration=duration,
                  targetBonusHp=bonus_hp)
    lists, count = builds.enumerate_builds(
        champ, pool, effects, kit, level, ranks, {"t": target}, **kw)
    return [(ids, sheet, rs["t"]) for ids, sheet, rs in lists["t"]], count


class TestGrowth(unittest.TestCase):
    def test_endpoints(self):
        # growth(1)=0 and growth(18)=17 exactly: level 18 = base + 17 * g
        self.assertEqual(builds.growth(1), 0.0)
        self.assertAlmostEqual(builds.growth(18), 17.0)

    def test_hp_at_18(self):
        self.assertAlmostEqual(builds.stat_at(670, 92, 18), 670 + 92 * 17)

    def test_early_levels_grow_slower(self):
        # level 2 grants 0.72 of a linear level's growth
        self.assertAlmostEqual(builds.growth(2), 0.72)


class TestResists(unittest.TestCase):
    def test_multiplier(self):
        self.assertEqual(builds.resist_mult(0), 1.0)
        self.assertEqual(builds.resist_mult(100), 0.5)
        # negative resists amplify: -20 -> 2 - 100/120
        self.assertAlmostEqual(builds.resist_mult(-20), 2 - 100 / 120)

    def test_pen_order_pct_before_flat(self):
        # 100 armor, 30% pen then 10 flat: 100*0.7 - 10 = 60
        self.assertAlmostEqual(builds.penetrate(100, 30, 10), 60.0)

    def test_pen_never_negative(self):
        self.assertEqual(builds.penetrate(20, 0, 40), 0.0)

    def test_pct_pen_stacks_multiplicatively(self):
        self.assertAlmostEqual(builds.stack_pct_pen(40, 30), 58.0)


class TestStatSheet(unittest.TestCase):
    def test_naked_kayle_level_11_attack_speed(self):
        # bonus AS from growth: 1.5 * growth(11) = 1.5 * 8.775 = 13.1625%
        # AS = 0.625 + 0.667 * 0.131625 = 0.71279...
        s = builds.resolve_stats(fake_champ(), 11, [], {}, effects={})
        self.assertAlmostEqual(s["attack_speed"], 0.625 + 0.667 * 0.131625, places=4)
        self.assertAlmostEqual(s["ad"], 50.0)  # 16.16: no AD growth
        self.assertAlmostEqual(s["hp"], builds.stat_at(670, 92, 11))

    def test_as_cap(self):
        pool = {1: _item("Turbo", attackSpeed=("flat", 400))}
        s = builds.resolve_stats(fake_champ(), 18, [1], pool, effects={})
        self.assertEqual(s["attack_speed"], builds.AS_CAP)

    def test_haste_to_cooldown(self):
        pool = {1: _item("Clock", abilityHaste=("flat", 25))}
        s = builds.resolve_stats(fake_champ(), 18, [1], pool, effects={})
        self.assertAlmostEqual(s["cd_mult"], 0.8)


def _item(name, gold=1000, **stats):
    it = {"name": name, "shop": {"prices": {"total": gold}, "purchasable": True},
          "stats": {}, "passives": [], "nicknames": []}
    for stat, (field, val) in stats.items():
        it["stats"][stat] = {field: val}
    return it


class TestRealSnapshot(unittest.TestCase):
    """Against the committed lol/data/items/<latest>/meraki.json."""

    @classmethod
    def setUpClass(cls):
        cls.patch, cls.pool = builds.load_items()
        cls.idx = builds.item_index(cls.pool)

    def resolve(self, *tokens, level=18):
        ids = [builds.resolve_item(self.pool, self.idx, t) for t in tokens]
        return builds.resolve_stats(fake_champ(), level, ids, self.pool)

    def test_item_lookup(self):
        self.assertEqual(builds.resolve_item(self.pool, self.idx, "nashors"),
                         3115)  # nickname
        self.assertEqual(
            builds.resolve_item(self.pool, self.idx, "Rabadon's Deathcap"),
            3089)  # name
        self.assertEqual(builds.resolve_item(self.pool, self.idx, "3135"),
                         3135)  # id

    def test_ddragon_overrides_stale_meraki(self):
        # 16.16 ddragon: Berserker's is 30% AS; meraki still says 25%.
        # The pool must carry the ddragon value.
        self.assertEqual(self.pool[3006]["stats"]["attackSpeed"]["flat"], 30.0)
        s = self.resolve("berserkers", level=1)
        self.assertAlmostEqual(s["bonus_as_pct"], 30.0)

    def test_modeled_pool_parses_from_ddragon(self):
        # Every item the optimizer enumerates must get ddragon-canonical
        # stats, not a silent meraki fallback.
        with open(os.path.join(items.ITEMS_DATA_DIR, self.patch,
                               "ddragon.json")) as f:
            dd = json.load(f)
        for iid in builds.DEFAULT_POOL + builds.BOOTS:
            parsed = builds.parse_dd_stats(dd[str(iid)]["description"])
            self.assertIsNotNone(parsed, f"item {iid} fell back to meraki")

    def test_rabadon_multiplier(self):
        # Nashor's 80 AP + Rabadon 130 AP, x1.30 from the overlay
        s = self.resolve("nashors", "rabadons deathcap")
        self.assertAlmostEqual(s["ap"], (80 + 130) * 1.30)
        self.assertEqual(s["gold"], 2900 + 3500)

    def test_magic_pen_split(self):
        # Void Staff 40% + Shadowflame 15 flat land in separate channels
        s = self.resolve("void staff", "shadowflame")
        self.assertAlmostEqual(s["magic_pen_pct"], 40.0)
        self.assertAlmostEqual(s["magic_pen_flat"], 15.0)

    def test_item_catalog_covers_the_pool(self):
        # Every item a ranked row can carry has an icon and tooltip entry
        # under the row's own name, and the model notes agree with the
        # stat sheet's uncovered-passive report.
        meta = builds.api_builds_meta()
        by_name = {it["name"]: it for it in meta["items"]}
        version = next(m for m in items.snapshots()
                       if m["patch"] == self.patch)["ddragonVersion"]
        effects = builds.load_item_effects()
        for iid in builds.DEFAULT_POOL + builds.BOOTS:
            it = by_name[self.pool[iid]["name"]]
            self.assertEqual(it["id"], iid)
            self.assertEqual(it["icon"],
                             f"https://ddragon.leagueoflegends.com/cdn/{version}"
                             f"/img/item/{iid}.png")
            self.assertEqual(it["gold"], self.pool[iid]["shop"]["prices"]["total"])
            self.assertTrue(it["stats"], f"{it['name']} has no stat lines")
            for fx in it["effects"]:
                self.assertIn(fx["kind"], ("passive", "active", "text"))
                self.assertTrue(fx["text"], f"{it['name']}: empty {fx['kind']} block")
            self.assertEqual(it["modeled"]["covers"],
                             effects.get(iid, {}).get("covers", []))
            sheet = builds.resolve_stats(fake_champ(), 18, [iid], self.pool)
            self.assertEqual([f"{p} ({it['name']})" for p in it["modeled"]["unmodeled"]],
                             sheet["uncovered"])
        self.assertEqual(len(meta["items"]), len(set(builds.DEFAULT_POOL + builds.BOOTS)))
        json.dumps(meta)  # the whole payload serialises

    def test_no_unmapped_stats_in_whole_pool(self):
        # Every stat.field in the snapshot is either mapped or ignored;
        # resolve the entire pool at once and rely on the stderr warning
        # path being exercised as a mapping check.
        known = set(builds.ITEM_STAT_MAP) | builds.IGNORED_ITEM_STATS
        unmapped = {(stat, field)
                    for it in self.pool.values()
                    for stat, fields in it["stats"].items()
                    for field, v in fields.items() if v} - known
        self.assertEqual(unmapped, set())

    def test_base_crit_damage_is_the_games_not_merakis(self):
        # 200% for every champion since V26.01. Meraki still publishes the
        # 175% of V10.23 (the fixtures here carry it, as the snapshots do),
        # and 100% for Ashe, whose Frost Shot her kit leaves to the standard
        # crit math: neither is read.
        self.assertEqual(builds.BASE_CRIT_DAMAGE, 200.0)
        self.assertEqual(fake_champ()["mk"]["stats"]["criticalStrikeDamage"]["flat"], 175.0)
        self.assertEqual(builds.champ_base(fake_champ())["crit_damage_base"], 200.0)
        ashe = builds.load_champion("ashe")
        self.assertEqual(ashe["mk"]["stats"]["criticalStrikeDamage"]["flat"], 100)
        self.assertEqual(builds.champ_base(ashe)["crit_damage_base"], 200.0)
        self.assertEqual(self.resolve()["crit_damage"], 200.0)
        # Infinity Edge's bonus goes on top
        bonus = self.pool[3031]["stats"]["criticalStrikeDamage"]["percent"]
        self.assertGreater(bonus, 0)
        self.assertAlmostEqual(self.resolve("infinity edge")["crit_damage"], 200.0 + bonus)

    def test_riots_character_files_agree_on_base_crit_damage(self):
        # Riot's own record, in the character files archived with each
        # champion's sources: 2.0 for everyone but Ashe. A patch that moves
        # the game's base fails here the next time sources are archived.
        seen = {}
        for path in glob.glob(os.path.join(builds.BUILDS_DATA_DIR, "sources", "*", "*", "bin.json")):
            with open(path) as f:
                m = re.search(r'"critDamageMultiplier":\s*([0-9.]+)', f.read())
            if m:
                seen[tuple(path.split(os.sep)[-3:-1])] = float(m.group(1))
        self.assertGreater(len(seen), 100)
        odd = {key: v for key, v in seen.items() if v * 100 != builds.BASE_CRIT_DAMAGE}
        self.assertEqual({slug for _, slug in odd}, {"ashe"})
        self.assertEqual(set(odd.values()), {1.0})


class TestItemCatalog(unittest.TestCase):
    """The dashboard's item tooltips: ddragon's markup parsed into styled
    text runs, hand-checked against the shapes the 16.17 snapshot uses."""

    def test_stats_and_a_named_passive(self):
        out = builds.parse_dd_description(
            "<mainText><stats><attention>130</attention> Ability Power<br>"
            "<attention>10%</attention> Move Speed</stats><br><br>"
            "<passive>Magical Opus</passive><br>Increases your total "
            "<scaleAP>Ability Power by 30%</scaleAP>.</mainText>")
        self.assertEqual(out["stats"], ["130 Ability Power", "10% Move Speed"])
        self.assertEqual(out["effects"], [{
            "kind": "passive", "name": "Magical Opus",
            "text": [["", "Increases your total "],
                     ["scaleAP", "Ability Power by 30%"], ["", "."]]}])

    def test_active_label_and_cooldown_placeholder_are_dropped(self):
        # Gunblade: "<active>ACTIVE</active> (0s)" labels the real name below
        out = builds.parse_dd_description(
            "<mainText><stats><attention>80</attention> Ability Power</stats>"
            "<br><br><br><br><active>ACTIVE</active> (0s)<br>"
            "<active>Lightning Bolt</active><br>Shocks the target.</mainText>")
        self.assertEqual([(e["kind"], e["name"]) for e in out["effects"]],
                         [("active", "Lightning Bolt")])
        self.assertEqual(out["effects"][0]["text"], [["", "Shocks the target."]])

    def test_heading_after_a_sentence_and_reference_mid_sentence(self):
        # Ravenous Hydra's active follows the passive on the same line;
        # Horizon Focus names Hypershot inside a sentence (a reference)
        out = builds.parse_dd_description(
            "<mainText><stats><attention>65</attention> Attack Damage</stats>"
            "<br><br><passive>Cleave</passive><br>Attacks deal "
            "<physicalDamage>physical damage</physicalDamage> nearby."
            "<active>Ravenous Crescent</active><br>Deal damage around you. <br>"
            "Your Life Steal applies.<br><br><passive>Focus</passive><br>When "
            "<passive>Hypershot</passive> is triggered, Reveal them.</mainText>")
        self.assertEqual([(e["kind"], e["name"]) for e in out["effects"]],
                         [("passive", "Cleave"), ("active", "Ravenous Crescent"),
                          ("passive", "Focus")])
        cleave, crescent, focus = out["effects"]
        self.assertEqual(cleave["text"], [["", "Attacks deal "],
                                          ["physicalDamage", "physical damage"],
                                          ["", " nearby."]])
        self.assertEqual(crescent["text"],
                         [["", "Deal damage around you.\nYour Life Steal applies."]])
        self.assertEqual(focus["text"], [["", "When "], ["passive", "Hypershot"],
                                         ["", " is triggered, Reveal them."]])

    def test_bullets_entities_and_unknown_tags(self):
        out = builds.parse_dd_description(
            "<mainText><stats><attention>30</attention> Attack Damage</stats><br><br>"
            "<passive>Juxtaposition</passive><br>Alternate Attacks: "
            "<li><keywordMajor>Light</keywordMajor> grants Armor. "
            "<li>Dark grants <font color='#DD2E2E'>Pen &amp; more</font>.</mainText>")
        self.assertEqual(out["effects"][0]["text"], [
            ["", "Alternate Attacks:\n• "], ["keywordMajor", "Light"],
            ["", " grants Armor.\n• Dark grants "], ["font", "Pen & more"], ["", "."]])
        self.assertEqual(builds.parse_dd_description(""), {"stats": [], "effects": []})
        # a stats-only item (boots) has no effect blocks at all
        out = builds.parse_dd_description(
            "<mainText><stats><attention>45</attention> Move Speed</stats><br><br></mainText>")
        self.assertEqual(out, {"stats": ["45 Move Speed"], "effects": []})


class TestKayleKit(unittest.TestCase):
    """Shape and spot checks on the hand-encoded kit."""

    @classmethod
    def setUpClass(cls):
        cls.kit = builds.load_kit("kayle")

    def test_shape(self):
        for slot, ranks in [("Q", 5), ("E", 5), ("R", 3)]:
            self.assertEqual(len(self.kit["abilities"][slot]["cooldownS"]), ranks)
        self.assertEqual(len(self.kit["abilities"]["Q"]["damage"]["base"]), 5)
        self.assertEqual(len(self.kit["abilities"]["R"]["damage"]["base"]), 3)

    def test_wave_by_level(self):
        # 20 through Aflame's level 11, then +3 a level to 41 at 18: Riot's
        # PassiveWaveDamage table, exactly (test_codegen pins the table). A
        # line from level 1 has the same two ends, which is how the old
        # encoding (32.35 at 11) passed a check of the ends alone.
        wave = self.kit["passive"]["aflame"]["wave"]["baseByLevel"]
        self.assertEqual([builds.by_level(wave, lv) for lv in range(1, 19)],
                         [20] * 11 + [23, 26, 29, 32, 35, 38, 41])

    def test_ability_hit(self):
        # Q rank 5 with 100 bonus AD and 400 AP: 180 + 60 + 200 = 440
        sheet = {"ad": 150.0, "ad_bonus": 100.0, "ap": 400.0}
        q = self.kit["abilities"]["Q"]["damage"]
        self.assertAlmostEqual(builds.ability_hit(q, 5, sheet), 440.0)


class TestEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kit = builds.load_kit("kayle")
        cls.patch, cls.pool = builds.load_items()
        cls.idx = builds.item_index(cls.pool)
        cls.effects = builds.load_item_effects()

    def sim(self, level, tokens, hp=2800, armor=80, mr=60, duration=8.0,
            use_ult=True, **kw):
        ids = [builds.resolve_item(self.pool, self.idx, t) for t in tokens]
        sheet = builds.resolve_stats(fake_champ(), level, ids, self.pool,
                                     self.effects)
        return builds.simulate(sheet, self.kit, builds.merge_effects(ids, self.effects),
                               level, builds.skill_ranks(level), hp, armor, mr,
                               duration, use_ult=use_ult, **kw)

    def test_skill_ranks(self):
        self.assertEqual(builds.skill_ranks(16),
                         {"Q": 5, "W": 3, "E": 5, "R": 3})
        self.assertEqual(builds.skill_ranks(1), {"Q": 1, "W": 0, "E": 0, "R": 0})

    def test_eff_resist_order(self):
        # 100 armor: -0 flat red, 15% red -> 85, 40% pen -> 51, 10 flat -> 41
        self.assertAlmostEqual(builds.eff_resist(100, 0, 15, 40, 10), 41.0)
        # reductions can go negative, pen then does nothing
        self.assertAlmostEqual(builds.eff_resist(5, 20, 0, 50, 10), -15.0)

    def test_level1_hand_computed(self):
        # No items, no ult, 0 resists, 1s: Q at t=0 (60 dmg, lockout), one
        # auto at 0.25 (50 dmg); zeal makes the next auto land past 1s.
        r = self.sim(1, [], hp=10_000, armor=0, mr=0, duration=1.0,
                     use_ult=False)
        self.assertEqual(r["attacks"], 1)
        self.assertAlmostEqual(r["breakdown"]["auto"], 50.0)
        self.assertAlmostEqual(r["breakdown"]["Q"], 60.0)
        self.assertAlmostEqual(r["total"], 110.0)

    def test_q_shred_follows_its_own_hit(self):
        # "The resistance reduction is applied after the damage has been
        # dealt." Level 16, no items, no ult, 100 MR, 0.3 s: Q at 0 hits the
        # full 100 MR (180 x 100/200); the auto at 0.25 brings E's on-hit
        # (35) and the wave (35 at 16) onto the shredded 85.
        r = self.sim(16, [], hp=10_000, armor=0, mr=100, duration=0.3,
                     use_ult=False)
        self.assertEqual(r["attacks"], 1)
        self.assertAlmostEqual(r["breakdown"]["Q"], 180 * 100 / 200)
        self.assertAlmostEqual(r["breakdown"]["E onhit"], 35 * 100 / 185)
        self.assertAlmostEqual(r["breakdown"]["wave"], 35 * 100 / 185)

    def test_e_cooldown_starts_when_the_empowered_attack_lands(self):
        # "cdstart = post-effect". Level 17 with Berserker's, no ult, 0
        # resists, 7.5 s: an attack every 0.8457 s, a windup of 0.1637 s. Q
        # (180) at 0 pushes the first auto to 0.25, which casts E; the
        # empowered attack lands at 0.4137, so E is ready at 6.4137, not at
        # 6.25. The 9th attack (6.3335) falls between the two and attacks
        # plainly; the 10th (7.1792) casts E and the 11th (7.3429) lands it.
        # Each E deals 10% of the health missing after its attack's auto (50)
        # and on-hit (35), before the wave (38 at 17). Starting the cooldown
        # at the cast, the 9th attack would cast it and the 10th land it.
        r = self.sim(17, ["berserker"], hp=1_000_000, armor=0, mr=0,
                     duration=7.5, use_ult=False)
        self.assertEqual(r["attacks"], 11)
        e1 = 0.10 * (180 + 2 * (50 + 35) + 38)
        e2 = 0.10 * (180 + 11 * (50 + 35) + 10 * 38 + e1)
        self.assertAlmostEqual(r["breakdown"]["E active"], e1 + e2)

    def test_breakdown_sums_to_total(self):
        r = self.sim(16, ["nashors", "rabadons", "void staff", "lich bane"])
        self.assertAlmostEqual(sum(r["breakdown"].values()), r["total"], places=6)

    def test_armor_only_reduces_physical(self):
        soft = self.sim(16, ["nashors"], hp=10_000, armor=0, duration=4)
        hard = self.sim(16, ["nashors"], hp=10_000, armor=200, duration=4)
        self.assertLess(hard["breakdown"]["auto"], soft["breakdown"]["auto"])
        self.assertAlmostEqual(hard["breakdown"]["E onhit"],
                               soft["breakdown"]["E onhit"], places=4)

    def test_waves_need_aflame_and_stacks(self):
        # level 10: no Aflame -> no wave damage even prestacked
        r10 = self.sim(10, [], hp=10_000, duration=6, prestacked=True)
        self.assertNotIn("wave", r10["breakdown"])
        # level 11 fresh: waves only after 5 autos stack Zeal
        r11 = self.sim(11, [], hp=10_000, duration=6)
        r11p = self.sim(11, [], hp=10_000, duration=6, prestacked=True)
        self.assertIn("wave", r11["breakdown"])
        self.assertGreater(r11p["breakdown"]["wave"], r11["breakdown"]["wave"])

    def test_guinsoo_phantom_cadence(self):
        # Attack 4 reaches max Seething and banks the first Phantom stack,
        # attack 5 the second, attack 6 consumes them without banking a new
        # one -> phantom hits on attacks 6, 9, 12, ... (Riot: "every third
        # Attack" while fully stacked).
        r = self.sim(16, ["rageblade"], hp=100_000, duration=10)
        self.assertGreater(r["phantom_hits"], 0)
        self.assertEqual(r["phantom_hits"], (r["attacks"] - 6) // 3 + 1)

    def test_liandry_burns(self):
        r = self.sim(16, ["liandry"], hp=10_000, duration=6)
        self.assertIn("burn", r["breakdown"])
        # each tick is 1% max hp pre-mitigation; with 60 mr and no pen the
        # burn can't exceed 1%/tick * ticks
        self.assertLess(r["breakdown"]["burn"], 0.01 * 10_000 * 13)

    def resolve(self, level, tokens):
        ids = [builds.resolve_item(self.pool, self.idx, t) for t in tokens]
        return ids, builds.resolve_stats(fake_champ(), level, ids, self.pool,
                                         self.effects)

    def test_cinderbloom_is_deterministic(self):
        # The audit's bug: Cinderbloom was scaled by crit chance, so a 0-crit
        # AP build got nothing. It's an unconditional 1.2x on magic damage
        # below 40% target HP.
        ids, sheet = self.resolve(16, ["shadowflame"])
        self.assertEqual(sheet["crit_chance"], 0.0)
        fx = builds.merge_effects(ids, self.effects)
        ranks = builds.skill_ranks(16)
        off = builds.simulate(sheet, self.kit, dict(fx, magicCrit=None), 16,
                              ranks, 2000, 0, 0, 8.0)
        on = builds.simulate(sheet, self.kit, fx, 16, ranks, 2000, 0, 0, 8.0)
        self.assertLess(on["ttk"], off["ttk"])

    def test_ap_multipliers_compound(self):
        # Rabadon x1.30 and Blackfire's x1.04 are multiplicative in game
        _, sheet = self.resolve(16, ["rabadons", "blackfire"])
        self.assertAlmostEqual(sheet["ap_mult"], 1.30 * 1.04)
        self.assertAlmostEqual(sheet["ap"], (130 + 80) * 1.30 * 1.04)

    def test_blackfire_burn(self):
        r = self.sim(16, ["blackfire"], hp=10_000, mr=0, duration=4)
        self.assertIn("blackfire", r["breakdown"])
        # 60 + 6% of 83.2 AP over each 3s refresh window, pre-mitigation
        self.assertGreater(r["breakdown"]["blackfire"], 60)

    def test_seraphs_awe(self):
        # 70 AP + 2% of its 1000 bonus mana = 90 AP
        _, sheet = self.resolve(16, ["seraphs embrace"])
        self.assertAlmostEqual(sheet["ap"], 90.0)

    def test_muramana(self):
        ids, sheet = self.resolve(16, ["muramana"])
        fc = fake_champ()
        base_mana = builds.stat_at(fc["dd"]["stats"]["mp"],
                                   fc["dd"]["stats"]["mpperlevel"], 16)
        self.assertAlmostEqual(sheet["ad_bonus"],
                               35 + 0.02 * (base_mana + 1000))
        r = self.sim(16, ["muramana"], hp=10_000, armor=0, duration=4)
        self.assertIn("muramana", r["breakdown"])  # Shock on-hit + per cast

    def test_yun_tal_stacked_crit(self):
        _, sheet = self.resolve(16, ["yun tal"])
        self.assertAlmostEqual(sheet["crit_chance"], 25.0)

    def test_yun_tal_flurry_speeds_attacks(self):
        ids, sheet = self.resolve(16, ["yun tal"])
        fx = builds.merge_effects(ids, self.effects)
        ranks = builds.skill_ranks(16)
        with_f = builds.simulate(sheet, self.kit, fx, 16, ranks,
                                 100_000, 80, 60, 8.0)
        without = builds.simulate(sheet, self.kit, dict(fx, flurry=None), 16,
                                  ranks, 100_000, 80, 60, 8.0)
        self.assertGreater(with_f["attacks"], without["attacks"])

    def test_collector_execute(self):
        # resists keep the hits small enough that one lands inside the 5%
        # window (a chunk that jumps clean past 0 correctly never executes)
        r = self.sim(16, ["collector"], hp=2200, armor=80, mr=80, duration=12)
        self.assertIn("execute", r["breakdown"])
        self.assertLessEqual(r["breakdown"]["execute"], 0.05 * 2200)
        self.assertIsNotNone(r["ttk"])

    def test_effective_ttk_discounts_overkill(self):
        # a blow that overkills lands the real kill on its own tick, but the
        # effective time interpolates back toward the previous batch
        r = self.sim(16, ["infinity edge", "collector"], hp=2200,
                     armor=80, mr=80, duration=12)
        self.assertIsNotNone(r["ttk"])
        self.assertLessEqual(r["ttk_eff"], r["ttk"])
        self.assertGreater(r["ttk_eff"], 0.0)

    def test_ranking_is_ordered_by_expected_kill_time(self):
        cands = [3031, 6676, 3036, 3072, 3115, 3089, 3135, 4645]
        results, _ = enum_one(
            fake_champ(), self.pool, self.effects, self.kit, 16,
            builds.skill_ranks(16), 2800, 110, 60, 8, candidates=cands)
        killers = [r for _, _, r in results if r["ttk"] is not None]
        exp = [r["ttk_exp"] for r in killers]
        self.assertEqual(exp, sorted(exp))
        # among builds with no execute in either fight, expected == real, so
        # the real kill times must still be ordered; no bogus overkill
        # leapfrogging
        plain = [r["ttk"] for r in killers
                 if all(f["breakdown"].get("execute") is None
                        for f in (r["ult"], r["no_ult"]))]
        self.assertEqual(plain, sorted(plain))

    def execute_case(self):
        """A fight Collector's execute ends early, with and without the
        execute: the first target health of a range where it does. Whether
        the 5% window saves an attack depends on where the health bar stands
        after the attack before, so one fixed target would hang the tests on
        the build's exact numbers."""
        ids, sheet = self.resolve(16, ["berserkers", "infinity edge", "yun tal",
                                       "collector", "lord dominik"])
        fx = builds.merge_effects(ids, self.effects)
        ranks = builds.skill_ranks(16)
        for hp in range(2000, 4001, 25):
            a = (sheet, self.kit, fx, 16, ranks, hp, 110, 60, 8.0)
            on = builds.simulate(*a)
            off = builds.simulate(*a[:2], dict(fx, executePct=None), *a[3:])
            if None not in (on["ttk"], off["ttk"]) and off["ttk"] > on["ttk"]:
                return on, off
        self.fail("the execute shortens no fight between 2,000 and 4,000 health")

    def test_execute_charged_back_to_expected_value(self):
        # deterministic crit always lands in the 5% window; real crit would
        # only ~W/D of the time, so expected sits between the two outcomes
        on, off = self.execute_case()
        self.assertGreater(on["ttk_exp"], on["ttk"])
        self.assertLess(on["ttk_exp"], off["ttk"])

    def test_no_execute_leaves_expected_equal_to_real(self):
        r = self.sim(16, ["infinity edge", "lord dominik"], hp=2200,
                     armor=80, mr=60, duration=12)
        self.assertIsNotNone(r["ttk"])
        self.assertAlmostEqual(r["ttk_exp"], r["ttk"], places=9)
        self.assertEqual(builds.fight_dps(r), r["dps"])

    def test_an_executes_dps_is_over_its_expected_kill_time(self):
        # the fight that ran ends early, on the execute: its DPS would credit
        # the build with a kill it only gets some of the time
        on, _ = self.execute_case()
        self.assertEqual(builds.fight_dps(on), on["total"] / on["ttk_exp"])
        self.assertLess(builds.fight_dps(on), on["dps"])

    def test_effective_ttk_shrinks_execute_advantage(self):
        # Collector's execute must not buy a whole attack cycle: its worth
        # under the effective metric is well under its worth under raw ttk
        on, off = self.execute_case()
        raw = off["ttk"] - on["ttk"]
        eff = off["ttk_eff"] - on["ttk_eff"]
        self.assertGreater(raw, 0.0)
        self.assertLess(eff, raw)

    def test_navori_accelerates_q(self):
        # vs Phantom Dancer (more AS, no CDR): Navori must land more Q casts
        nav = self.sim(16, ["navori"], hp=100_000, duration=12)
        pd = self.sim(16, ["phantom dancer"], hp=100_000, duration=12)
        self.assertGreater(nav["breakdown"]["Q"], pd["breakdown"]["Q"])

    def test_giant_slayer_amps_by_bonus_hp(self):
        base = self.sim(16, ["lord dominik"], hp=10_000, duration=6)
        amped = self.sim(16, ["lord dominik"], hp=10_000, duration=6,
                         target_bonus_hp=1500)
        # every source amps 15% (E-active missing-HP feedback pushes it a bit
        # above; the auto attack line is exactly 1.15x)
        self.assertAlmostEqual(amped["breakdown"]["auto"],
                               base["breakdown"]["auto"] * 1.15, places=6)

    def test_hexoptics_amps_the_attack_only(self):
        # Magnification: +10% at/beyond 500 range. Kayle is 625 at 16, so the
        # amp is capped, and it must not touch on-hits or abilities.
        ids, sheet = self.resolve(16, ["hexoptics"])
        fx = builds.merge_effects(ids, self.effects)
        ranks = builds.skill_ranks(16)
        args = (sheet, self.kit, None, 16, ranks, 100_000, 80, 60, 6.0)
        hexo = builds.simulate(*args[:2], fx, *args[3:])
        off = builds.simulate(*args[:2], dict(fx, attackAmp=None), *args[3:])
        self.assertEqual(hexo["attacks"], off["attacks"])
        self.assertAlmostEqual(hexo["breakdown"]["auto"],
                               off["breakdown"]["auto"] * 1.10, places=6)
        for src in ("E onhit", "Q", "R", "wave"):
            self.assertAlmostEqual(hexo["breakdown"][src],
                                   off["breakdown"][src], places=6)

    def test_hexoptics_scales_down_for_short_range(self):
        # a melee-form level (pre-Arisen, 175 range) gets 175/500 of the 10%
        ids, sheet = self.resolve(5, ["hexoptics"])
        fx = builds.merge_effects(ids, self.effects)
        ranks = builds.skill_ranks(5)
        r = builds.simulate(sheet, self.kit, fx, 5, ranks, 100_000, 0, 0, 6.0)
        flat = builds.simulate(sheet, self.kit, dict(fx, attackAmp=None), 5,
                               ranks, 100_000, 0, 0, 6.0)
        self.assertAlmostEqual(r["breakdown"]["auto"],
                               flat["breakdown"]["auto"] * (1 + 0.10 * 175 / 500),
                               places=6)

    def test_abyssal_amps_magic_only(self):
        plain = self.sim(16, [], hp=100_000, duration=4)
        aby = self.sim(16, ["abyssal"], hp=100_000, duration=4)
        self.assertEqual(plain["attacks"], aby["attacks"])
        self.assertAlmostEqual(aby["breakdown"]["E onhit"],
                               plain["breakdown"]["E onhit"] * 1.12, places=6)
        self.assertAlmostEqual(aby["breakdown"]["auto"],
                               plain["breakdown"]["auto"], places=6)

    def test_ludens_procs_once(self):
        r = self.sim(16, ["ludens echo"], hp=100_000, mr=0, duration=8)
        # 150 + 10% of 100 AP, exactly once (recharge undocumented in 16.16)
        self.assertAlmostEqual(r["breakdown"]["ludens"], 160.0, places=6)

    def test_stormsurge_procs(self):
        r = self.sim(16, ["stormsurge", "rabadons", "shadowflame"],
                     hp=2800, duration=8)
        self.assertIn("stormsurge", r["breakdown"])

    def test_spellblade_unique_keeps_first(self):
        ids = [builds.resolve_item(self.pool, self.idx, t)
               for t in ("lich bane", "dusk and dawn")]
        fx = builds.merge_effects(ids, self.effects)
        self.assertAlmostEqual(fx["spellblade"]["apRatio"], 0.40)

    def test_kraken_level_window(self):
        k = self.effects[6672]["kraken"]["baseByLevel"]
        self.assertAlmostEqual(builds.by_level(k, 8), 150.0)
        self.assertAlmostEqual(builds.by_level(k, 9), 155.0)
        self.assertAlmostEqual(builds.by_level(k, 18), 200.0)

    def test_rod_of_ages_stacked(self):
        # 45 AP + 30 stacked; 350 HP + 100; 500 mana + 300
        _, sheet = self.resolve(16, ["rod of ages"])
        self.assertAlmostEqual(sheet["ap"], 75.0)
        self.assertAlmostEqual(sheet["mana_bonus"], 800.0)

    def test_overlords_ad_from_hp(self):
        # Tyranny: the item's own AD plus 2.5% of the health it grants, read
        # off the snapshot so a patch to either number (16.22 took the AD
        # from 30 to 40) does not fail a test of the rule
        ids, sheet = self.resolve(16, ["overlord"])
        stats = self.pool[ids[0]]["stats"]
        ad, hp = stats["attackDamage"]["flat"], stats["health"]["flat"]
        self.assertGreater(hp, 0)
        self.assertAlmostEqual(sheet["ad_bonus"], ad + 0.025 * hp)

    def test_endless_hunger_famine_haste(self):
        # 5 + 10% of 65 bonus AD = 11.5 haste
        _, sheet = self.resolve(16, ["endless hunger"])
        self.assertAlmostEqual(sheet["haste"], 5 + 0.10 * 65)

    def test_shojin_basic_haste_and_amp(self):
        _, sheet = self.resolve(16, ["spear of shojin"])
        self.assertLess(sheet["basic_cd_mult"], sheet["cd_mult"])
        # vs a similar-AD stats item, Shojin's basic haste + Focused Will
        # must produce more Q damage over a long fight
        sho = self.sim(16, ["spear of shojin"], hp=100_000, duration=12)
        gaq = self.sim(16, ["guardian angel"], hp=100_000, duration=12)
        self.assertGreater(sho["breakdown"]["Q"], gaq["breakdown"]["Q"])

    def test_trinity_and_essence_reaver_spellblades(self):
        tri = self.sim(16, ["trinity"], hp=100_000, duration=6)
        self.assertIn("spellblade", tri["breakdown"])
        ids, sheet = self.resolve(16, ["essence reaver"])
        fx = builds.merge_effects(ids, self.effects)
        # 125% base AD + 0.5 per 1% crit (25% from the item itself)
        self.assertAlmostEqual(fx["spellblade"]["perCritChancePct"], 0.5)
        self.assertAlmostEqual(sheet["crit_chance"], 25.0)

    def test_titanic_onhit_scales_with_own_hp(self):
        r = self.sim(16, ["titanic"], hp=100_000, armor=0, duration=4)
        self.assertIn("titanic", r["breakdown"])

    def test_hullbreaker_cadence(self):
        # ranged: 4 stacks then the 5th attack procs
        r = self.sim(16, ["hullbreaker"], hp=100_000, armor=0, duration=10)
        self.assertIn("hullbreaker", r["breakdown"])

    def test_eclipse_pairs_hits_inside_its_window_then_cools_down(self):
        # Ever Rising Moon (Riot's item file, 16.16 on): two attacks or casts
        # within 2 s deal 5% of the target's maximum health for a ranged
        # user, 8% for a melee one, then nothing for 6 s, in which hits apply
        # no stack. Zero armor, so a proc is exactly its pre-mitigation size.
        hp = 100_000

        def proc_times(sim, pct, end=20.0):
            """When each proc lands, to 0.05 s: the fight lengths at which
            the breakdown's Eclipse total steps up by one whole proc."""
            times = []
            for i in range(1, round(end / 0.05) + 1):
                d = round(i * 0.05, 2)
                n = sim(d)["breakdown"].get("eclipse", 0.0) / (pct / 100 * hp)
                self.assertAlmostEqual(n, round(n), places=9, msg=d)
                self.assertLessEqual(round(n), len(times) + 1, d)
                if round(n) > len(times):
                    times.append(d)
            return times

        ids = [builds.resolve_item(self.pool, self.idx, "eclipse")]
        fx = builds.merge_effects(ids, self.effects)
        cases = []
        for champ, level, pct in ((fake_champ(), 16, 5), (fake_champ(attackrange=150), 1, 8)):
            sheet = builds.resolve_stats(champ, level, ids, self.pool, self.effects)
            ranks = builds.skill_ranks(level)
            times = proc_times(lambda d: builds.simulate(sheet, self.kit, fx, level, ranks,
                                                         hp, 0, 0, d), pct)
            cases.append((level, sheet, times))
            # the second hit procs; then one pair per cooldown, where the old
            # every-second-hit rule gave a proc a second or so apart
            self.assertEqual(len(times), 3, times)
            self.assertLess(times[0], 2.0)
            swing = 1 / sheet["attack_speed"]
            for first, second in zip(times, times[1:]):
                self.assertGreater(second - first, 6.0, times)
                self.assertLess(second - first, 6.0 + 2 * swing + 0.05, times)
        # hits further apart than the window never pair: a kit that only
        # casts Q, every 3 s before Eclipse's own haste (2.6 s), and the same
        # kit casting twice as often
        level, sheet, _ = cases[1]
        casts_only = copy.deepcopy(self.kit)
        casts_only["attack"] = dict(casts_only.get("attack", {}), never=True)
        for cooldown, pairs in ((3.0, False), (1.5, True)):
            casts_only["abilities"]["Q"]["cooldownS"] = [cooldown] * 5
            self.assertEqual(cooldown * sheet["basic_cd_mult"] > 2.0, not pairs)
            r = builds.simulate(sheet, casts_only, fx, level, builds.skill_ranks(level),
                                hp, 0, 0, 14.0, use_ult=False)
            self.assertEqual(r["attacks"], 0)
            self.assertGreater(r["breakdown"]["Q"], 0)
            self.assertEqual("eclipse" in r["breakdown"], pairs, cooldown)

    def test_energized_statikk(self):
        r = self.sim(16, ["statikk"], hp=100_000, mr=0, duration=10)
        self.assertIn("shiv", r["breakdown"])
        # each proc is exactly 60 pre-mitigation at 0 MR (amp-free build)
        procs = r["breakdown"]["shiv"] / 60.0
        self.assertGreaterEqual(procs, 2)

    def test_black_cleaver_shreds(self):
        # same-ish AD stats item vs Cleaver against heavy armor: Cleaver's
        # stacking 30% reduction must give more auto damage over the fight
        bc = self.sim(16, ["black cleaver"], hp=100_000, armor=250, duration=10)
        ga = self.sim(16, ["guardian angel"], hp=100_000, armor=250, duration=10)
        self.assertGreater(bc["breakdown"]["auto"], ga["breakdown"]["auto"] * 1.1)

    def test_hexplate_ult_steroid(self):
        ids, sheet = self.resolve(16, ["hexplate"])
        fx = builds.merge_effects(ids, self.effects)
        ranks = builds.skill_ranks(16)
        with_r = builds.simulate(sheet, self.kit, fx, 16, ranks,
                                 100_000, 80, 60, 8.0)
        no_r = builds.simulate(sheet, self.kit, fx, 16, ranks,
                               100_000, 80, 60, 8.0, use_ult=False)
        self.assertGreater(with_r["attacks"], no_r["attacks"])

    def test_horizon_focus_amps_after_opener(self):
        ids, sheet = self.resolve(16, ["horizon"])
        fx = builds.merge_effects(ids, self.effects)
        ranks = builds.skill_ranks(16)
        on = builds.simulate(sheet, self.kit, fx, 16, ranks, 100_000, 80, 60, 6.0)
        off = builds.simulate(sheet, self.kit, dict(fx, hypershot=None), 16,
                              ranks, 100_000, 80, 60, 6.0)
        self.assertGreater(on["total"], off["total"] * 1.05)

    def test_item_actives_fire_once(self):
        r = self.sim(16, ["gunblade"], hp=100_000, mr=0, duration=8)
        # 175->253 by level: level 16 = 175 + 78*15/17, +30% of 80 AP
        expected = 175 + 78 * 15 / 17 + 0.30 * 80
        self.assertAlmostEqual(r["breakdown"]["active"], expected, places=4)

    def test_umbral_true_damage_opener(self):
        r = self.sim(16, ["umbral"], hp=100_000, armor=300, mr=300, duration=4)
        # true damage ignores the 300 resists: exactly 50 + 1.5 * 18 lethality
        self.assertAlmostEqual(r["breakdown"]["umbral"], 50 + 1.5 * 18, places=4)

    def test_fiendhunter_opening_barrage(self):
        # The three attacks after R crit for at least 80% of a normal
        # critical strike (Riot's CritModifier 0.8: 160% at the 200% base,
        # more with Infinity Edge; an attack that rolls a crit crits
        # normally) and the crit share adds 15% of the attack's
        # pre-mitigation damage as true damage: expected values over crit
        # chance, so Infinity Edge's crit damage scales both. The old model
        # was a fixed 1.6 floor and no true damage, which gave a 100%-crit
        # build nothing but the attack speed.
        ranks = builds.skill_ranks(16)
        for tokens in (["fiendhunter"], ["fiendhunter", "infinity edge"]):
            ids, sheet = self.resolve(16, tokens)
            fx = builds.merge_effects(ids, self.effects)
            r = builds.simulate(sheet, self.kit, fx, 16, ranks,
                                100_000, 0, 0, 3.0)
            self.assertGreaterEqual(r["attacks"], 4, tokens)  # past the window
            c = sheet["crit_chance"] / 100
            d = sheet["crit_damage"] / 100
            if len(tokens) == 1:  # no bonus crit damage: the live 160%
                self.assertAlmostEqual(0.8 * d, 1.6)
            ev = 1 + c * (d - 1)
            window_ev = c * d + (1 - c) * 0.8 * d
            self.assertGreater(window_ev, ev)
            ad = sheet["ad"]
            self.assertAlmostEqual(
                r["breakdown"]["auto"],
                ad * (3 * window_ev + (r["attacks"] - 3) * ev), places=6, msg=tokens)
            self.assertAlmostEqual(r["breakdown"]["barrage"],
                                   3 * c * 0.15 * ad * d, places=6, msg=tokens)
            # no ult, no window: plain crit EV on every attack and no rider
            no_r = builds.simulate(sheet, self.kit, fx, 16, ranks,
                                   100_000, 0, 0, 3.0, use_ult=False)
            self.assertNotIn("barrage", no_r["breakdown"])
            self.assertAlmostEqual(no_r["breakdown"]["auto"],
                                   ad * no_r["attacks"] * ev, places=6, msg=tokens)

    def test_exclusive_groups_come_from_the_game_bin(self):
        # the groups are Riot's own mItemGroups, so assert the memberships
        # that actually bite, including the two that hand-curation missed
        groups, caps = builds.load_exclusive_groups()
        self.assertTrue(groups, "no item groups loaded")

        def named(label):
            return {i for i, gs in groups.items()
                    if any(builds.group_name(g) == label for g in gs)}
        lw = named("Last Whisper")
        for iid in (3036, 3033, 6694, 3302, 3071):  # incl. Terminus, Cleaver
            self.assertIn(iid, lw, f"{iid} should be a Last Whisper item")
        # Terminus sits in two groups at once; the old one-group-per-item
        # model could not express this
        self.assertIn(3302, named("Void Pen"))
        self.assertIn(3040, named("Lifeline Items"))  # Seraph's, also missed
        for g in groups.get(3036, ()):
            self.assertEqual(caps[g], 1)

    def test_enumerator_respects_exclusive_groups(self):
        # candidates stacked with Last Whisper items, including Terminus and
        # Black Cleaver: no result may hold two of any capped group
        champ = fake_champ()
        cands = [3036, 3033, 6694, 3302, 3071, 3031, 3032, 6676, 3115]
        results, count = enum_one(
            champ, self.pool, self.effects, self.kit, 16,
            builds.skill_ranks(16), 2800, 110, 60, 8, candidates=cands)
        groups, caps = builds.load_exclusive_groups()
        self.assertTrue(results)
        for ids, _, _ in results:
            self.assertTrue(builds.build_is_legal(ids, groups, caps),
                            f"unbuyable build survived: {ids}")

    def test_pool_is_buyable_with_gold_alone(self):
        # Feats of Strength boots (Gunmetal Greaves, Spellslinger's, ...) and
        # the support-quest line still read as purchasable map-11 items in
        # ddragon; only the item bin's currency flag keeps them out
        gated = builds.load_gated_items()
        self.assertTrue(gated, "no currency-gated items loaded")
        offenders = [(i, self.pool[i]["name"], gated[i])
                     for i in builds.DEFAULT_POOL + builds.BOOTS if i in gated]
        self.assertEqual(offenders, [])
        self.assertIn(3175, gated)  # Spellslinger's Shoes, a known T3 boot

    def test_pool_has_no_retired_items(self):
        # an item ddragon marks unpurchasable while it still has a recipe was
        # pulled from the shop (Opportunity); meraki keeps calling it buyable
        retired = builds.load_retired_items()
        self.assertIn(6701, retired)
        offenders = [(i, self.pool[i]["name"])
                     for i in builds.DEFAULT_POOL + builds.BOOTS
                     if i in retired]
        self.assertEqual(offenders, [])
        # transformations are unpurchasable but legitimate; must NOT be swept up
        for iid in (3040, 3042):  # Seraph's Embrace, Muramana
            self.assertNotIn(iid, retired)

    def test_terminus_and_lord_dominik_never_pair(self):
        groups, caps = builds.load_exclusive_groups()
        self.assertFalse(builds.build_is_legal([3302, 3036], groups, caps))
        self.assertTrue(builds.build_is_legal([3302, 3031], groups, caps))

    def test_pool_has_no_unmapped_stats_or_uncovered_passives(self):
        # every pool item must resolve without stat warnings and leave no
        # unexplained passive in `uncovered`
        for iid in builds.DEFAULT_POOL + builds.BOOTS:
            _, sheet = self.resolve(16, [str(iid)])
            self.assertEqual(sheet["uncovered"], [],
                             f"{self.pool[iid]['name']}: {sheet['uncovered']}")


class TestUltimate(unittest.TestCase):
    """The ult a fight opens with costs its cast time, and a build is ranked
    on its fight with the ult and its fight without it together
    (builds.simulate_both)."""

    @classmethod
    def setUpClass(cls):
        cls.kit = builds.load_kit("kayle")
        cls.patch, cls.pool = builds.load_items()
        cls.idx = builds.item_index(cls.pool)
        cls.effects = builds.load_item_effects()

    def fight(self, level, tokens, both=True, kit=None, hp=2800, armor=80, mr=60,
              duration=builds.FIGHT_LIMIT, **kw):
        ids = [builds.resolve_item(self.pool, self.idx, t) for t in tokens]
        sheet = builds.resolve_stats(fake_champ(), level, ids, self.pool, self.effects)
        run = builds.simulate_both if both else builds.simulate
        return run(sheet, kit or self.kit, builds.merge_effects(ids, self.effects),
                   level, builds.skill_ranks(level), hp, armor, mr, duration, **kw)

    def test_the_opening_cast_takes_its_cast_time(self):
        # Divine Judgment's cast time is 0.5 s and nothing else happens
        # during it: Radiant Blast (180) goes out as it ends, and its 0.25 s
        # lockout puts the first attack at 0.75. Without the ult Q is at 0
        # and the attack at 0.25.
        dummy = dict(both=False, hp=100_000, armor=0, mr=0)
        self.assertEqual(self.fight(16, [], duration=0.49, **dummy)["total"], 0)
        r = self.fight(16, [], duration=0.74, **dummy)
        self.assertEqual((r["attacks"], r["breakdown"]), (0, {"Q": 180.0}))
        self.assertEqual(self.fight(16, [], duration=0.75, **dummy)["attacks"], 1)
        r = self.fight(16, [], duration=0.25, use_ult=False, **dummy)
        self.assertEqual((r["attacks"], r["breakdown"]["Q"]), (1, 180.0))
        # the ult's own damage lands 2.5 s after the press, not after the cast
        self.assertNotIn("R", self.fight(16, [], duration=2.49, **dummy)["breakdown"])
        self.assertIn("R", self.fight(16, [], duration=2.5, **dummy)["breakdown"])

    def test_a_kit_that_states_no_cast_time_keeps_the_flat_lockout(self):
        flat = copy.deepcopy(self.kit)
        del flat["abilities"]["R"]["castTimeS"]
        dummy = dict(both=False, hp=100_000, armor=0, mr=0, kit=flat)
        self.assertEqual(self.fight(16, [], duration=0.24, **dummy)["total"], 0)
        self.assertEqual(self.fight(16, [], duration=0.49, **dummy)["attacks"], 0)
        self.assertEqual(self.fight(16, [], duration=0.5, **dummy)["attacks"], 1)

    def test_every_hand_written_kit_states_its_ult_cast_time(self):
        # the wiki's and Riot's mCastTime: Hemoplague and Spray and Pray have
        # none, so they cost a fight nothing
        self.assertEqual(
            {slug: builds.load_kit(slug)["abilities"]["R"]["castTimeS"]
             for slug in builds.KIT_DRIVERS},
            {"kayle": 0.5, "vladimir": 0, "twitch": 0, "kassadin": 0.25})

    def test_both_fights_are_the_single_ones(self):
        r = self.fight(16, ["berserker", "yun tal"])
        self.assertEqual(r["ult"], self.fight(16, ["berserker", "yun tal"], both=False))
        self.assertEqual(r["no_ult"], self.fight(16, ["berserker", "yun tal"], both=False,
                                                 use_ult=False))
        self.assertEqual(set(r), {"ttk", "ttk_exp", "ttk_eff", "total", "dps", "hp_left",
                                  "ult_share", "ult_pressed", "ult", "no_ult"})

    def test_an_ult_that_only_costs_its_cast_time_is_not_pressed(self):
        # a squishy dead in under two seconds: Divine Judgment lands at 2.5,
        # so pressing it is the same fight half a second later, and the pair
        # is the fight without it
        r = self.fight(18, ["berserker", "infinity edge", "yun tal", "lord dominik",
                            "kraken", "muramana"], hp=2750, armor=125, mr=65,
                       target_bonus_hp=450)
        self.assertLess(r["no_ult"]["ttk"], 2.0)
        self.assertAlmostEqual(r["ult"]["ttk"], r["no_ult"]["ttk"] + 0.5)
        self.assertFalse(r["ult_pressed"])
        for k in ("ttk", "ttk_exp", "ttk_eff", "total", "dps", "hp_left"):
            self.assertEqual(r[k], r["no_ult"][k], k)

    def test_an_ult_worth_pressing_counts_for_the_share_it_is_up(self):
        # a ten-second fight, which the ult's damage shortens by an attack or
        # two: the kill time is the geometric mean of the two fights,
        # weighted by the share of fights an 80 s cooldown is up for
        r = self.fight(16, ["berserker", "yun tal"], hp=2800, armor=110, mr=60)
        self.assertTrue(r["ult_pressed"])
        self.assertEqual(r["ult_share"], 0.69)
        self.assertLess(r["ult"]["ttk_exp"], r["no_ult"]["ttk_exp"])
        for k in ("ttk", "ttk_exp", "ttk_eff"):
            self.assertAlmostEqual(
                r[k], builds.geo_mean([r["ult"][k], r["no_ult"][k]], [0.69, 0.31]), msg=k)
        self.assertAlmostEqual(r["total"], 0.69 * r["ult"]["total"] + 0.31 * r["no_ult"]["total"])
        self.assertAlmostEqual(r["dps"], r["total"] / r["ttk"])
        # an ult that is always up is its own fight; one that never is, the other
        always = self.fight(16, ["berserker", "yun tal"], hp=2800, armor=110, mr=60,
                            ult_up=())
        self.assertEqual((always["ult_share"], always["ttk_exp"]), (1.0, r["ult"]["ttk_exp"]))
        never = self.fight(16, ["berserker", "yun tal"], hp=2800, armor=110, mr=60,
                           ult_up=((0, 0.0),))
        self.assertEqual((never["ult_share"], never["ttk_exp"], never["ult"]),
                         (0.0, r["no_ult"]["ttk_exp"], None))

    def test_the_share_follows_the_cooldown_and_the_builds_haste(self):
        share = lambda *a, **kw: self.fight(*a, **kw)["ult_share"]
        # Divine Judgment: 160 / 120 / 80 s by rank
        self.assertEqual([share(lv, []) for lv in (6, 11, 16)], [0.45, 0.55, 0.69])
        # haste shortens it: Black Cleaver's 20 make it 80 / 1.2 = 66.7 s, on
        # the line between the table's 60 s and 70 s points
        sheet = builds.resolve_stats(fake_champ(), 16, [builds.resolve_item(
            self.pool, self.idx, "black cleaver")], self.pool, self.effects)
        cd = 80 * sheet["ult_cd_mult"]
        self.assertAlmostEqual(cd, 80 / 1.2)
        self.assertAlmostEqual(share(16, ["black cleaver"]),
                               0.78 + (0.73 - 0.78) * (cd - 60) / 10)
        # and ultimate haste on top: Malignance's 15 and 20 make it 80 / 1.35
        self.assertGreater(share(16, ["malignance"]), share(16, ["black cleaver"]))
        # no rank in it, or told not to use it: one fight
        for r in (self.fight(5, []), self.fight(16, [], use_ult=False)):
            self.assertEqual((r["ult_share"], r["ult_pressed"], r["ult"]), (0.0, False, None))
            self.assertEqual(r["ttk_exp"], r["no_ult"]["ttk_exp"])

    def test_the_table_is_measured_shares_falling_with_the_cooldown(self):
        cds, shares = zip(*builds.ULT_UP)
        self.assertEqual(list(cds), sorted(set(cds)))
        self.assertEqual(list(shares), sorted(shares, reverse=True))
        self.assertEqual(shares[0], 1.0)
        self.assertGreater(shares[-1], 0)
        # every ult on the tab is inside it
        for slug in builds.kit_champions():
            for cd in builds.load_kit(slug)["abilities"]["R"]["cooldownS"]:
                self.assertLessEqual(cd, cds[-1], slug)

    def test_a_bound_on_the_pair_cuts_only_pairs_past_it(self):
        # `stop_after` bounds what the two fights rank as, not either fight:
        # a pair comes back whenever its kill time is inside the bound, with
        # the numbers of the unbounded pass, and never when the fights both
        # run past it. Kayle's ult is up for a share of fights; Kassadin's
        # Riftwalk for all of them.
        kass = builds.load_kit("kassadin")
        cases = [(self.kit, fake_champ(), ["berserker", "yun tal"], 2800, 110, 60),
                 (self.kit, fake_champ(), ["berserker", "yun tal"], 4500, 245, 130),
                 (self.kit, fake_champ(), ["berserker", "nashor", "rabadon"], 4500, 245, 130),
                 (self.kit, fake_champ(), ["berserker", "infinity edge", "fiendhunter"],
                  2100, 80, 50),
                 (kass, fake_kassadin(), ["sorcerer", "rabadon"], 2800, 110, 60),
                 (kass, fake_kassadin(), ["sorcerer", "seraph"], 4500, 245, 130)]
        seen = set()
        for kit, champ, tokens, hp, armor, mr in cases:
            ids = [builds.resolve_item(self.pool, self.idx, t) for t in tokens]
            sheet = builds.resolve_stats(champ, 16, ids, self.pool, self.effects, kit=kit)
            args = (sheet, kit, builds.merge_effects(ids, self.effects), 16,
                    builds.skill_ranks(16, builds.kit_max_order(kit)), hp, armor, mr,
                    builds.FIGHT_LIMIT)
            full = builds.simulate_both(*args, breakdown=False)
            at = full["ttk_exp"]
            fights = sorted(f["ttk"] for f in (full["ult"], full["no_ult"]))
            seen.add((full["ult_share"] == 1.0, full["ult_pressed"]))
            for stop in (0.5 * fights[0], 0.999 * fights[0], 1.001 * fights[0], 0.999 * at,
                         1.001 * at, 0.999 * fights[1], 1.001 * fights[1], 3 * fights[1]):
                cut = builds.simulate_both(*args, breakdown=False, stop_after=stop)
                if cut is None:
                    self.assertGreater(at, stop, (tokens, stop))
                    continue
                if at <= stop:
                    self.assertEqual({k: cut[k] for k in self.RANKS},
                                     {k: full[k] for k in self.RANKS}, (tokens, stop))
                else:  # past the bound: whatever it says, it cannot place
                    self.assertGreater(cut["ttk_exp"], stop, (tokens, stop))
            # inside the bound the pair is never dropped
            self.assertIsNotNone(builds.simulate_both(*args, breakdown=False,
                                                      stop_after=at * (1 + 1e-9)))
        # the cases cover an ult pressed and one held, up always and up sometimes
        self.assertEqual(seen, {(False, True), (False, False), (True, True)})

    RANKS = ("ttk", "ttk_exp", "ttk_eff", "total", "dps", "hp_left")


def fake_vlad():
    """A Vladimir-shaped champion snapshot (patch 16.17 ddragon values)."""
    dd = {"name": "Vladimir", "stats": {
        "hp": 600, "hpperlevel": 110, "mp": 2, "mpperlevel": 0,
        "armor": 24, "armorperlevel": 4.5,
        "spellblock": 30, "spellblockperlevel": 1.3,
        "attackdamage": 55, "attackdamageperlevel": 0,
        "attackspeed": 0.658, "attackspeedperlevel": 2,
        "movespeed": 330, "attackrange": 450,
    }}
    mk = {"stats": {"attackSpeedRatio": {"flat": 0.658},
                    "criticalStrikeDamage": {"flat": 175.0}}}
    return {"slug": "vladimir", "dd": dd, "mk": mk, "meta": {"patch": "16.17"}}


class TestVladimirKit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kit = builds.load_kit("vladimir")

    def test_shape(self):
        for slot, ranks in [("Q", 5), ("W", 5), ("E", 5), ("R", 3)]:
            self.assertEqual(len(self.kit["abilities"][slot]["cooldownS"]), ranks)
        e = self.kit["abilities"]["E"]["damage"]
        self.assertEqual(len(e["min"]["base"]), 5)
        self.assertEqual(len(e["max"]["base"]), 5)
        self.assertEqual(self.kit["abilities"]["Q"]["crimsonRush"]["everyNthCast"], 3)
        self.assertTrue(self.kit["manaless"])
        self.assertEqual(builds.kit_max_order(self.kit), ("Q", "E", "W"))
        self.assertEqual(builds.kit_max_order(self.kit, "e,q,w"), ("E", "Q", "W"))

    def test_registered(self):
        self.assertEqual(sorted(builds.KIT_DRIVERS), ["kassadin", "kayle", "twitch", "vladimir"])
        # ranked alongside the reviewed generated kits (test_codegen's TestRegistry)
        self.assertLessEqual(set(builds.KIT_DRIVERS), set(builds.kit_champions()))

    def test_own_health_ratios(self):
        # E at full charge, rank 5: 180 + 80% AP + 6% of OWN max health
        sheet = {"ad": 55.0, "ad_bonus": 0.0, "ap": 100.0, "hp": 3000.0,
                 "hp_bonus": 800.0}
        e = self.kit["abilities"]["E"]["damage"]["max"]
        self.assertAlmostEqual(builds.ability_hit(e, 5, sheet), 180 + 80 + 180)
        # W rank 5 over the pool: 300 + 15% bonus health
        w = self.kit["abilities"]["W"]["damage"]
        self.assertAlmostEqual(builds.ability_hit(w, 5, sheet), 300 + 120)


class TestVladimirEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # the kit as it ships: he attacks in the gaps his casts leave, which
        # pins the driver's channel rules (charge and pool vs attacks)
        cls.kit_autos = builds.load_kit("vladimir")
        # the same kit under attack.never, which it shipped with until
        # 2026-11-27: the rotation alone, and the flag's own behaviour
        cls.kit = copy.deepcopy(cls.kit_autos)
        cls.kit["attack"]["never"] = True
        cls.patch, cls.pool = builds.load_items()
        cls.idx = builds.item_index(cls.pool)
        cls.effects = builds.load_item_effects()

    def resolve(self, level, tokens, effects=None):
        ids = [builds.resolve_item(self.pool, self.idx, t) for t in tokens]
        return ids, builds.resolve_stats(fake_vlad(), level, ids, self.pool,
                                         effects or self.effects, kit=self.kit)

    def sim(self, level, tokens, hp=2800, armor=80, mr=60, duration=8.0,
            use_ult=True, kit=None, effects=None, **kw):
        fx = effects or self.effects
        ids, sheet = self.resolve(level, tokens, fx)
        return builds.simulate(sheet, kit or self.kit,
                               builds.merge_effects(ids, fx), level,
                               builds.skill_ranks(level), hp, armor, mr,
                               duration, use_ult=use_ult, **kw)

    def test_ramp_amps_by_seconds_in_combat(self):
        # Liandry's Suffering: +2% per whole second in combat, capped at 6%.
        # Against the same build with the ramp zeroed, each source's ratio is
        # the average multiplier over its casts: Q at 0 and 4.6 -> 1.03, E at
        # 1.25 and 6.25 -> 1.04, the Crimson Rush Q at 9.2 -> 1.06, the W
        # ticks at 0.25/0.75/1.25/1.75 -> 1.01 (timings as pinned above)
        flat = copy.deepcopy(self.effects)
        flat[6653]["dmgAmp"] = {"pctPerStack": 0, "maxStacks": 3}
        flat[4633]["dmgAmp"] = {"pctPerStack": 0, "maxStacks": 4}
        args = dict(hp=100_000, armor=0, mr=0, duration=10.0, use_ult=False)
        on = self.sim(16, ["liandry"], **args)
        off = self.sim(16, ["liandry"], effects=flat, **args)
        ratio = lambda src: on["breakdown"][src] / off["breakdown"][src]
        self.assertAlmostEqual(ratio("Q"), 1.03)
        self.assertAlmostEqual(ratio("E"), 1.04)
        self.assertAlmostEqual(ratio("Q empowered"), 1.06)
        self.assertAlmostEqual(ratio("W"), 1.01)
        # A cast landing on a second boundary gets that second's stack even
        # when the machine computes the moment a hair short: Riftmaker's 15
        # haste puts Q at 0, 4.6 / 1.15 = 3.9999999999999996 and 8.0, four
        # stacks at 4.0 (1.00 and 1.08 average 1.04), not three
        on = self.sim(16, ["riftmaker"], **args)
        off = self.sim(16, ["riftmaker"], effects=flat, **args)
        self.assertAlmostEqual(ratio("Q"), 1.04)
        self.assertAlmostEqual(ratio("Q empowered"), 1.08)
        # Hemoplague has no cast time, so with the ult opening the fight the
        # first hit is still Q at 0: the burst at 4.0 has been in combat 4s,
        # four stacks
        on = self.sim(16, ["riftmaker"], hp=100_000, armor=0, mr=0, duration=4.0)
        off = self.sim(16, ["riftmaker"], hp=100_000, armor=0, mr=0, duration=4.0,
                       effects=flat)
        self.assertAlmostEqual(ratio("R"), 1.08)
        # The stacks count from the first damage dealt, not from t=0: an ult
        # with a 0.25s cast time holds Q until then, so the burst at 4.0 has
        # been in combat 3.75s, three stacks
        slow = copy.deepcopy(self.kit)
        slow["abilities"]["R"]["castTimeS"] = 0.25
        on = self.sim(16, ["riftmaker"], hp=100_000, armor=0, mr=0, duration=4.0,
                      kit=slow)
        off = self.sim(16, ["riftmaker"], hp=100_000, armor=0, mr=0, duration=4.0,
                       effects=flat, kit=slow)
        self.assertAlmostEqual(ratio("R"), 1.06)

    def test_never_attacks(self):
        # a crit/on-hit/spellblade build gets nothing from its passives:
        # only the rotation and the raw stats count
        r = self.sim(16, ["infinity edge", "kraken slayer", "lich bane"],
                     hp=100_000, duration=8.0)
        self.assertEqual(r["attacks"], 0)
        for src in ("auto", "onhit", "kraken", "spellblade"):
            self.assertNotIn(src, r["breakdown"])
        for src in ("Q", "E", "W", "R"):
            self.assertIn(src, r["breakdown"])
        # and the rotation itself is exactly what it was with autos on
        on = self.sim(16, [], hp=100_000, armor=0, mr=0, duration=10.0,
                      use_ult=False, kit=self.kit_autos)
        off = self.sim(16, [], hp=100_000, armor=0, mr=0, duration=10.0,
                       use_ult=False)
        self.assertIn("auto", on["breakdown"])
        self.assertNotIn("auto", off["breakdown"])
        for src in ("Q", "Q empowered", "E", "W"):
            self.assertAlmostEqual(off["breakdown"][src], on["breakdown"][src])
        # the page says so of a kit that carries the flag, and no kit does
        meta = builds.api_builds_meta()
        by_slug = {c["slug"]: c for c in meta["champions"]}
        self.assertFalse(builds.load_kit("vladimir")["attack"].get("never"))
        for slug in ("vladimir", "kayle"):
            self.assertFalse(any("never auto-attacks" in n
                                 for n in by_slug[slug]["notes"]), slug)
        with mock.patch.object(builds, "load_kit", lambda slug, required=True: self.kit):
            flagged = builds.api_builds_meta()["champions"]
        self.assertTrue(all(any("never auto-attacks" in n for n in c["notes"])
                            for c in flagged))

    def item_stat(self, iid, stat):
        return self.pool[iid]["stats"].get(stat, {}).get("flat", 0.0)

    def test_crimson_pact(self):
        # Rylai's: its AP plus 1 AP per 30 of its health; then 1.6 health per
        # point of AP that did NOT come from the pact itself
        ids, sheet = self.resolve(16, ["rylai"])
        ap_i, hp_i = (self.item_stat(ids[0], k) for k in ("abilityPower", "health"))
        self.assertGreater(hp_i, 0)
        self.assertAlmostEqual(sheet["ap"], ap_i + hp_i / 30)
        base_hp = builds.stat_at(600, 110, 16)
        self.assertAlmostEqual(sheet["hp"], base_hp + hp_i + 1.6 * ap_i)
        self.assertAlmostEqual(sheet["hp_bonus"], hp_i + 1.6 * ap_i)

    def test_crimson_pact_rabadon(self):
        # The wiki's Rabadon's figures: bonus AP = 30% AP + 4.333% bonus
        # health, bonus health = 208% AP + 1.6% bonus health; Rabadon's 30%
        # of the pact's AP is credited to Rabadon's, so it does earn health
        ids, sheet = self.resolve(16, ["rabadons", "rylai"])
        ap_i = sum(self.item_stat(i, "abilityPower") for i in ids)
        hp_i = sum(self.item_stat(i, "health") for i in ids)
        self.assertAlmostEqual(sheet["ap"], 1.30 * ap_i + 1.30 / 30 * hp_i)
        self.assertAlmostEqual(sheet["hp_bonus"],
                               hp_i + 2.08 * ap_i + 0.016 * hp_i)

    def test_crimson_pact_riftmaker_fixed_point(self):
        # Riftmaker's 2% of bonus health counts the pact's health, whose AP
        # grows the health again: the closed form must survive one more
        # pass of the loop unchanged
        ids, sheet = self.resolve(16, ["rabadons", "riftmaker"])
        ap_i = sum(self.item_stat(i, "abilityPower") for i in ids)
        hp_i = sum(self.item_stat(i, "health") for i in ids)
        ap, hp_pact = sheet["ap"], sheet["hp_bonus"] - hp_i
        again = 1.30 * (ap_i + 0.02 * (hp_i + hp_pact) + hp_i / 30)
        self.assertAlmostEqual(ap, again, places=6)
        self.assertAlmostEqual(hp_pact, 1.6 * (ap - hp_i / 30), places=6)
        self.assertAlmostEqual(sheet["ap"], sheet["ap_flat"] * sheet["ap_mult"])

    def test_ad_growth_falls_back_to_meraki(self):
        # ddragon 16.5+ zeroes attackdamageperlevel for everyone; meraki's
        # 3/level stands in (Riot's files agree): 55 + 3 * growth(16)
        champ = fake_vlad()
        champ["mk"]["stats"]["attackDamage"] = {"flat": 55, "perLevel": 3}
        s = builds.resolve_stats(champ, 16, [], {}, effects={}, kit=self.kit)
        self.assertAlmostEqual(s["ad"], 55 + 3 * builds.growth(16))
        # a genuinely flat champion (no meraki growth either) stays flat
        s = builds.resolve_stats(fake_vlad(), 16, [], {}, effects={}, kit=self.kit)
        self.assertAlmostEqual(s["ad"], 55.0)

    def test_level1_hand_computed(self):
        # Q at t=0 (80 magic, 0.25s lockout), one 55-AD auto at 0.25; the
        # next auto (1/0.658 later) is past 1s
        r = self.sim(1, [], hp=10_000, armor=0, mr=0, duration=1.0,
                     use_ult=False, kit=self.kit_autos)
        self.assertEqual(r["attacks"], 1)
        self.assertAlmostEqual(r["breakdown"]["Q"], 80.0)
        self.assertAlmostEqual(r["breakdown"]["auto"], 55.0)
        self.assertAlmostEqual(r["total"], 135.0)

    def test_rotation_hand_computed(self):
        # Level 16 naked, no ult, 0 MR, 10s. Q (4.6s cd) at 0, 4.6, 9.2;
        # the third is Crimson Rush: 160 x 1.85 = 296. E charges at 0.25
        # (Q's cast time) for 1s and lands 180 + 6% of 2192.25 max health;
        # again at 6.25 (5s cd from the release). W rides the first charge:
        # 190 over four ticks. No items, so no amps and no bonus health.
        r = self.sim(16, [], hp=100_000, armor=0, mr=0, duration=10.0,
                     use_ult=False)
        self.assertAlmostEqual(r["breakdown"]["Q"], 320.0)
        self.assertAlmostEqual(r["breakdown"]["Q empowered"], 296.0)
        e_hit = 180 + 0.06 * builds.stat_at(600, 110, 16)
        self.assertAlmostEqual(r["breakdown"]["E"], 2 * e_hit)
        self.assertAlmostEqual(r["breakdown"]["W"], 190.0)
        self.assertAlmostEqual(sum(r["breakdown"].values()), r["total"], places=6)

    def test_e_charge_pauses_attacks(self):
        # Level 1 (Q only): autos at 0.25 and 1.77. Level 2 (Q, E): the auto
        # at 0.25 weaves in ahead of the charge, which then holds attacks
        # until its release at 1.25 plus the cast lockout; the next auto is
        # at 1.5, so a 1.4s window sees one attack instead of two.
        q_only = self.sim(1, [], hp=100_000, armor=0, mr=0, duration=1.8,
                          use_ult=False, kit=self.kit_autos)
        with_e = self.sim(2, [], hp=100_000, armor=0, mr=0, duration=1.4,
                          use_ult=False, kit=self.kit_autos)
        self.assertEqual(q_only["attacks"], 2)
        self.assertEqual(with_e["attacks"], 1)
        self.assertIn("E", with_e["breakdown"])

    def test_hemoplague_amps_everything_including_itself(self):
        # 4s fight at 0 resists: R's 10% holds through its own burst at 4.0s
        # (350 x 1.1 = 385) and every auto inside the window is 55 x 1.1
        r = self.sim(16, [], hp=100_000, armor=0, mr=0, duration=4.0,
                     kit=self.kit_autos)
        self.assertAlmostEqual(r["breakdown"]["R"], 385.0)
        self.assertAlmostEqual(r["breakdown"]["auto"], r["attacks"] * 55 * 1.1)
        off = self.sim(16, [], hp=100_000, armor=0, mr=0, duration=4.0,
                       use_ult=False)
        self.assertNotIn("R", off["breakdown"])

    def test_true_damage_escapes_hemoplague(self):
        # Umbral's opener is true damage: exactly 50 + 1.5 x 18 lethality,
        # untouched by the 10% amp it lands inside of
        r = self.sim(16, ["umbral"], hp=100_000, armor=300, mr=300, duration=4.0,
                     kit=self.kit_autos)
        self.assertAlmostEqual(r["breakdown"]["umbral"], 50 + 1.5 * 18, places=4)

    def test_pool_blocks_casts_but_not_the_charged_release(self):
        # Q at 0, one auto weaves in at 0.25 as the charge and the pool start
        # together; the release still lands inside the pool at 1.25, and
        # nothing else attacks or casts before the pool ends at 2.25
        r = self.sim(16, [], hp=100_000, armor=0, mr=0, duration=2.24,
                     use_ult=False, kit=self.kit_autos)
        self.assertEqual(r["attacks"], 1)
        self.assertIn("E", r["breakdown"])
        self.assertAlmostEqual(r["breakdown"]["W"], 190.0)
        self.assertAlmostEqual(r["breakdown"]["Q"], 160.0)
        longer = self.sim(16, [], hp=100_000, armor=0, mr=0, duration=2.26,
                          use_ult=False, kit=self.kit_autos)
        self.assertEqual(longer["attacks"], 2)

    def test_ability_items_ride_the_casts(self):
        # burns and Luden's ride the casts; spellblade needs the attack the
        # kit never makes (it does fire with autos on)
        r = self.sim(16, ["lich bane", "liandry", "ludens echo"],
                     hp=100_000, duration=8.0)
        for src in ("burn", "ludens"):
            self.assertIn(src, r["breakdown"])
        self.assertNotIn("spellblade", r["breakdown"])
        self.assertAlmostEqual(sum(r["breakdown"].values()), r["total"], places=6)
        on = self.sim(16, ["lich bane"], hp=100_000, duration=8.0,
                      kit=self.kit_autos)
        self.assertIn("spellblade", on["breakdown"])

    def test_manaless_pool(self):
        vlad = builds.champion_pool(self.kit, self.effects)
        kayle = builds.champion_pool(builds.load_kit("kayle"), self.effects)
        self.assertEqual(kayle, builds.DEFAULT_POOL)
        for iid in (3040, 3042, 2522):  # Seraph's, Muramana, Actualizer
            self.assertIn(iid, kayle)
            self.assertNotIn(iid, vlad)
        self.assertEqual(len(vlad), len(builds.DEFAULT_POOL) - 3)
        meta = builds.api_builds_meta()
        by_slug = {c["slug"]: c for c in meta["champions"]}
        self.assertEqual(by_slug["vladimir"]["pool"], vlad)
        self.assertEqual(by_slug["vladimir"]["name"], "Vladimir")
        self.assertTrue(any("mana" in x for x in by_slug["vladimir"]["excluded"]))
        self.assertEqual(by_slug["kayle"]["excluded"], [])

    def test_ranking_prefers_kill_time(self):
        cands = [3089, 3135, 4645, 6653, 4633, 3100, 3115, 3031]
        results, _ = enum_one(
            fake_vlad(), self.pool, self.effects, self.kit, 16,
            builds.skill_ranks(16), 2800, 110, 60, 8, candidates=cands)
        killers = [r for _, _, r in results if r["ttk"] is not None]
        self.assertTrue(killers)
        exp = [r["ttk_exp"] for r in killers]
        self.assertEqual(exp, sorted(exp))


def fake_twitch(riot=True):
    """A Twitch-shaped champion snapshot (patch 16.17 ddragon values), with
    meraki's stale 25.08 AD growth and Riot's own file alongside."""
    dd = {"name": "Twitch", "stats": {
        "hp": 630, "hpperlevel": 98, "mp": 300, "mpperlevel": 40,
        "armor": 27, "armorperlevel": 4,
        "spellblock": 33, "spellblockperlevel": 1.1,
        "attackdamage": 59, "attackdamageperlevel": 0,
        "attackspeed": 0.679, "attackspeedperlevel": 3,
        "movespeed": 330, "attackrange": 550,
    }}
    mk = {"stats": {"attackSpeedRatio": {"flat": 0.679},
                    "criticalStrikeDamage": {"flat": 175.0},
                    "attackDamage": {"flat": 59, "perLevel": 3.1}}}
    return {"slug": "twitch", "dd": dd, "mk": mk, "meta": {"patch": "16.17"},
            "riot": {"damagePerLevel": 3.0} if riot else None}


class TestTwitchKit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kit = builds.load_kit("twitch")

    def test_shape(self):
        for slot, ranks in [("Q", 5), ("W", 5), ("E", 5), ("R", 3)]:
            self.assertEqual(len(self.kit["abilities"][slot]["cooldownS"]), ranks)
        e = self.kit["abilities"]["E"]
        self.assertEqual(e["damage"]["base"], [20, 30, 40, 50, 60])
        self.assertEqual(e["perStack"]["physical"]["base"], [15, 20, 25, 30, 35])
        self.assertEqual(e["perStack"]["physical"]["bonusAdRatio"], 0.35)
        self.assertEqual(e["perStack"]["magic"]["apRatio"], 0.35)
        self.assertEqual(e["maxStacks"], 6)
        self.assertFalse(e["consumesStacks"])
        self.assertEqual(self.kit["abilities"]["R"]["bonusAd"], [30, 45, 60])
        self.assertEqual(self.kit["abilities"]["R"]["durationS"], 6)
        self.assertNotIn("damage", self.kit["abilities"]["R"])
        q = self.kit["abilities"]["Q"]["attackSpeed"]
        self.assertEqual((q["pct"], q["durationS"]), ([40, 45, 50, 55, 60], 6))
        w = self.kit["abilities"]["W"]
        self.assertEqual((w["stacksOnHit"], w["cloud"]["durationS"], w["cloud"]["tickS"]), (1, 3, 1))
        venom = self.kit["passive"]["deadlyVenom"]
        table = venom["perStackPerSecond"]["byLevel"]
        self.assertEqual(len(table), 18)
        # 1/2/3/4/5 at levels 1/5/9/13/17: Riot's breakpoints
        self.assertEqual([table[lv - 1] for lv in (1, 4, 5, 9, 13, 16, 17, 18)],
                         [1, 1, 2, 3, 4, 4, 5, 5])
        self.assertEqual((venom["maxStacks"], venom["durationS"], venom["tickS"]), (6, 6, 1))
        self.assertFalse(self.kit.get("manaless"))
        self.assertFalse(self.kit["attack"].get("never"))
        self.assertEqual(builds.kit_max_order(self.kit), ("E", "Q", "W"))
        self.assertEqual(builds.skill_ranks(16, builds.kit_max_order(self.kit)),
                         {"Q": 5, "W": 3, "E": 5, "R": 3})
        self.assertTrue(self.kit["notes"])


class TestTwitchEngine(unittest.TestCase):
    """Twitch's rotation, hand-computed. Level 16 naked: attack speed 0.679 x
    (1 + 43.4% growth + 60% Ambush) = 1.381, a 0.724 s period; AD 59 + 3 x
    growth(16) = 102.425; the venom deals 4 true damage per stack per
    second; Contaminate (rank 5) is 60 + 6 x (35 + 35% bonus AD) at six
    stacks, its magic half 6 x 35% AP."""

    @classmethod
    def setUpClass(cls):
        cls.kit = builds.load_kit("twitch")
        cls.patch, cls.pool = builds.load_items()
        cls.idx = builds.item_index(cls.pool)
        cls.effects = builds.load_item_effects()
        cls.order = builds.kit_max_order(cls.kit)
        cls.ad16 = 59 + 3 * builds.growth(16)

    def resolve(self, level, tokens, effects=None):
        ids = [builds.resolve_item(self.pool, self.idx, t) for t in tokens]
        return ids, builds.resolve_stats(fake_twitch(), level, ids, self.pool,
                                         effects or self.effects, kit=self.kit)

    def sim(self, level, tokens, hp=100_000, armor=0, mr=0, duration=3.0,
            use_ult=False, kit=None, effects=None, **kw):
        fx = effects or self.effects
        ids, sheet = self.resolve(level, tokens, fx)
        return builds.simulate(sheet, kit or self.kit,
                               builds.merge_effects(ids, fx), level,
                               builds.skill_ranks(level, self.order), hp, armor,
                               mr, duration, use_ult=use_ult, **kw)

    def test_ad_growth_prefers_riot_file_over_stale_meraki(self):
        # ddragon says 0 (its 16.5.1 regression), meraki's 25.08 entry 3.1,
        # Riot's 16.17 file 3: the file wins; meraki stands in only for a
        # snapshot without one; a real ddragon number beats both
        g = builds.growth(16)
        s = builds.resolve_stats(fake_twitch(), 16, [], {}, effects={}, kit=self.kit)
        self.assertAlmostEqual(s["ad"], 59 + 3 * g)
        s = builds.resolve_stats(fake_twitch(riot=False), 16, [], {}, effects={},
                                 kit=self.kit)
        self.assertAlmostEqual(s["ad"], 59 + 3.1 * g)
        champ = fake_twitch()
        champ["dd"]["stats"]["attackdamageperlevel"] = 2
        s = builds.resolve_stats(champ, 16, [], {}, effects={}, kit=self.kit)
        self.assertAlmostEqual(s["ad"], 59 + 2 * g)
        # the archived snapshot carries the file, which agrees with ddragon
        # on everything ddragon publishes
        champ = builds.load_champion("twitch")
        self.assertEqual(champ["riot"]["damagePerLevel"], 3.0)
        self.assertAlmostEqual(builds.champ_base(champ)["ad_per"], 3.0)
        dd = champ["dd"]["stats"]
        for dk, rk in (("hp", "baseHP"), ("hpperlevel", "hpPerLevel"),
                       ("armor", "baseArmor"), ("armorperlevel", "armorPerLevel"),
                       ("spellblock", "baseMR"), ("spellblockperlevel", "mrPerLevel"),
                       ("attackdamage", "baseDamage"), ("attackspeed", "attackSpeed"),
                       ("attackspeedperlevel", "attackSpeedPerLevel"),
                       ("attackrange", "attackRange"), ("movespeed", "baseMoveSpeed")):
            self.assertAlmostEqual(dd[dk], champ["riot"][rk], msg=dk)

    def test_level1_hand_computed(self):
        # Level 1 is one point in Contaminate, which never sees six stacks:
        # autos at 0 and 1/0.679 = 1.473 for 59 each, the one venom stack
        # ticking 1 true damage at 1.0. No Ambush rank, so no buff.
        r = self.sim(1, [], duration=1.5)
        self.assertEqual(r["attacks"], 2)
        self.assertAlmostEqual(r["breakdown"]["auto"], 118.0)
        self.assertAlmostEqual(r["breakdown"]["venom"], 1.0)
        self.assertAlmostEqual(r["total"], 119.0)
        self.assertNotIn("E", r["breakdown"])

    def test_rotation_hand_computed(self):
        # Level 16 naked, no ult, 0 resists. The auto at 0 breaks the
        # camouflage (stack 1); the cask at 0 (stack 2; cloud stacks at 1, 2,
        # 3 s) delays the next auto to 0.974 (stack 3); the cloud's 1.0 tick
        # (stack 4) lands before the venom's first: 4 x 4 = 16. An auto at
        # 1.698 (5), the cloud at 2.0 (6): Contaminate at 2.0 for 60 + 6 x 35
        # = 270 (no bonus AD), its lockout pushing the auto due at 2.422 to
        # 2.672; venom ticks of 24 at 2.0 and 3.0.
        r = self.sim(16, [], duration=1.0)
        self.assertEqual(r["attacks"], 2)
        self.assertAlmostEqual(r["breakdown"]["auto"], 2 * self.ad16)
        self.assertAlmostEqual(r["breakdown"]["venom"], 16.0)
        self.assertNotIn("W", r["breakdown"])  # the cask deals nothing itself
        r = self.sim(16, [], duration=3.0)
        self.assertEqual(r["attacks"], 4)
        self.assertAlmostEqual(r["breakdown"]["E"], 270.0)
        self.assertNotIn("E magic", r["breakdown"])  # no AP: no magic half
        self.assertAlmostEqual(r["breakdown"]["venom"], 64.0)
        self.assertAlmostEqual(r["breakdown"]["auto"], 4 * self.ad16)
        self.assertAlmostEqual(sum(r["breakdown"].values()), r["total"], places=6)
        # over 12 s: the buff ends at 6 (the auto scheduled at 5.568 still
        # lands at 6.292, then 1.027 s apart), Contaminate again at 10.0
        # (8 s cooldown, no haste) with the stacks still at six, the cask
        # never again (its 11 s cooldown is up with six stacks on the
        # target): 14 autos, 540 from E, venom 16 + 11 x 24
        r = self.sim(16, [], duration=12.0)
        self.assertEqual(r["attacks"], 14)
        self.assertAlmostEqual(r["breakdown"]["E"], 540.0)
        self.assertAlmostEqual(r["breakdown"]["venom"], 280.0)

    def test_ambush_attack_speed_runs_six_seconds(self):
        # eight autos in 5.6 s with the buff (0, 0.974, then every 0.724 s
        # around Contaminate's lockout); with the buff zeroed the period is
        # 1.027 s and five land
        self.assertEqual(self.sim(16, [], duration=5.6)["attacks"], 8)
        calm = copy.deepcopy(self.kit)
        calm["abilities"]["Q"]["attackSpeed"]["pct"] = [0, 0, 0, 0, 0]
        self.assertEqual(self.sim(16, [], duration=5.6, kit=calm)["attacks"], 5)

    def test_spray_and_pray_adds_bonus_ad_for_six_seconds(self):
        # R at 0 from camouflage: it has no cast time, so the fight opens as
        # it does without it and the first auto, at 0, deals base AD + 60.
        # Contaminate at 2.0 reads the bonus AD too: 60 + 6 x (35 + 0.35 x
        # 60) = 396; its lockout moves the auto due at 2.422 to 2.672.
        r = self.sim(16, [], duration=0.5, use_ult=True)
        self.assertEqual(r["attacks"], 1)
        self.assertAlmostEqual(r["breakdown"]["auto"], self.ad16 + 60)
        self.assertNotIn("R", r["breakdown"])  # no damage of its own
        r = self.sim(16, [], duration=3.0, use_ult=True)
        self.assertEqual(r["attacks"], 4)
        self.assertAlmostEqual(r["breakdown"]["E"], 396.0)
        self.assertAlmostEqual(r["breakdown"]["auto"], 4 * (self.ad16 + 60))
        # past 6 s the autos are back to the sheet's AD (the one at 6.292
        # already is) and the second Contaminate at 10.0 reads no bonus
        r = self.sim(16, [], duration=12.0, use_ult=True)
        self.assertEqual(r["attacks"], 14)
        self.assertAlmostEqual(r["breakdown"]["auto"], 8 * (self.ad16 + 60) + 6 * self.ad16)
        self.assertAlmostEqual(r["breakdown"]["E"], 396.0 + 270.0)

    def test_venom_is_true_damage(self):
        # 300 armor and MR leave the venom untouched while the autos and
        # Contaminate shrink; the stack timeline is the same, so it is the
        # same number
        a = self.sim(16, [], duration=3.0)
        b = self.sim(16, [], duration=3.0, armor=300, mr=300)
        self.assertAlmostEqual(a["breakdown"]["venom"], b["breakdown"]["venom"])
        self.assertLess(b["breakdown"]["auto"], a["breakdown"]["auto"])
        self.assertLess(b["breakdown"]["E"], a["breakdown"]["E"])

    def test_contaminate_magic_half_scales_with_ap(self):
        # Rabadon's: the physical half is unchanged, "E magic" is 6 x 35% AP,
        # and the venom is 4 + 3% AP per stack over the same 16 stack-ticks
        ids, sheet = self.resolve(16, ["rabadons"])
        r = self.sim(16, ["rabadons"], duration=3.0)
        self.assertAlmostEqual(r["breakdown"]["E"], 270.0)
        self.assertAlmostEqual(r["breakdown"]["E magic"], 6 * 0.35 * sheet["ap"])
        self.assertAlmostEqual(r["breakdown"]["venom"], 16 * (4 + 0.03 * sheet["ap"]))

    def test_phantom_hits_apply_stacks(self):
        # Guinsoo's phantom hits are on-hits, so each adds a stack: with the
        # cap lifted (a kit copy stacking without limit, Contaminate never
        # due) the venom counts every one, and Wrath's phantom switched off
        # leaves the attack speed stacks alone but loses those stacks
        loose = copy.deepcopy(self.kit)
        loose["passive"]["deadlyVenom"]["maxStacks"] = 1000
        loose["abilities"]["E"]["maxStacks"] = 1000
        r = self.sim(16, ["guinsoo"], duration=6.0, kit=loose)
        self.assertGreater(r["phantom_hits"], 0)
        self.assertNotIn("E", r["breakdown"])
        calm = copy.deepcopy(self.effects)
        del calm[3124]["phantom"]
        off = self.sim(16, ["guinsoo"], duration=6.0, kit=loose, effects=calm)
        self.assertEqual(off["phantom_hits"], 0)
        self.assertEqual(off["attacks"], r["attacks"])
        self.assertGreater(r["breakdown"]["venom"], off["breakdown"]["venom"])

    def test_ability_items_ride_contaminate_not_the_venom(self):
        # Liandry's burn and Luden's ride Contaminate (ability damage); the
        # venom, the cask and the ult are not ability damage, so with
        # Contaminate never due nothing of theirs fires
        r = self.sim(16, ["liandry", "ludens echo"], duration=3.0, use_ult=True)
        for src in ("burn", "ludens"):
            self.assertIn(src, r["breakdown"])
        quiet = copy.deepcopy(self.kit)
        quiet["abilities"]["E"]["maxStacks"] = 1000
        r = self.sim(16, ["liandry", "ludens echo"], duration=3.0, use_ult=True,
                     kit=quiet)
        for src in ("E", "burn", "ludens"):
            self.assertNotIn(src, r["breakdown"])
        self.assertIn("venom", r["breakdown"])

    def test_item_actives_read_the_ult_ad(self):
        # Profane Hydra's Cleave at 80% AD fires on engage, after Spray and
        # Pray: 0.8 x (AD + 60) with the ult, 0.8 x AD without (Kayle's and
        # Vladimir's actives keep the sheet's AD: the golden fixtures pin it)
        ids, sheet = self.resolve(16, ["profane hydra"])
        r = self.sim(16, ["profane hydra"], duration=0.1, use_ult=True)
        self.assertAlmostEqual(r["breakdown"]["active"], 0.8 * (sheet["ad"] + 60))
        r = self.sim(16, ["profane hydra"], duration=0.1, use_ult=False)
        self.assertAlmostEqual(r["breakdown"]["active"], 0.8 * sheet["ad"])

    def test_dusk_and_dawn_lands_the_on_hits_again_later(self):
        # Spray and Pray primes Spellblade at the opening and the attack at
        # t = 0 spends it. Dusk and Dawn applies the on-hit effects again
        # reapplyDelayS later (meraki: "after a 0.2-second delay"), not with
        # the attack: Nashor's Tooth procs once until then, twice from then on
        items = ["dusk and dawn", "nashors tooth"]
        _, sheet = self.resolve(16, items)
        oh = self.effects[3115]["onhit"][0]
        nashors = oh["base"] + oh["apRatio"] * sheet["ap"]
        delay = self.effects[2510]["spellblade"]["reapplyDelayS"]
        self.assertEqual(delay, 0.2)
        for t, procs in ((0.0, 1), (delay - 0.01, 1), (delay, 2)):
            r = self.sim(16, items, duration=t, use_ult=True)
            self.assertEqual(r["attacks"], 1, t)
            self.assertIn("spellblade", r["breakdown"])
            self.assertAlmostEqual(r["breakdown"]["onhit"], procs * nashors, places=9, msg=t)

    def test_dusk_and_dawn_delay_must_end_inside_spellblade_cooldown(self):
        # one second pass is due at a time only while the delay is shorter
        # than the cooldown between empowered attacks
        effects = copy.deepcopy(self.effects)
        effects[2510]["spellblade"]["reapplyDelayS"] = effects[2510]["spellblade"]["icdS"]
        with self.assertRaisesRegex(ValueError, "reapplyDelayS"):
            self.sim(16, ["dusk and dawn"], duration=1.0, effects=effects)

    def test_full_pool_and_dashboard_notes(self):
        self.assertEqual(builds.champion_pool(self.kit, self.effects), builds.DEFAULT_POOL)
        meta = builds.api_builds_meta()
        by_slug = {c["slug"]: c for c in meta["champions"]}
        self.assertEqual(by_slug["twitch"]["name"], "Twitch")
        self.assertEqual(by_slug["twitch"]["excluded"], [])
        self.assertEqual(by_slug["twitch"]["notes"], self.kit["notes"])
        self.assertTrue(any("Ambush" in n for n in by_slug["twitch"]["notes"]))

    def test_ranking_prefers_kill_time(self):
        cands = [3031, 6672, 3153, 3124, 3036, 3032, 3046, 6675]
        results, _ = enum_one(
            fake_twitch(), self.pool, self.effects, self.kit, 16,
            builds.skill_ranks(16, self.order), 2800, 110, 60, 8, candidates=cands)
        killers = [r for _, _, r in results if r["ttk"] is not None]
        self.assertTrue(killers)
        exp = [r["ttk_exp"] for r in killers]
        self.assertEqual(exp, sorted(exp))


def fake_kassadin():
    """A Kassadin-shaped champion snapshot (patch 16.18 ddragon values), with
    Riot's own file for the AD growth ddragon publishes as 0."""
    dd = {"name": "Kassadin", "stats": {
        "hp": 646, "hpperlevel": 113, "mp": 400, "mpperlevel": 87,
        "armor": 21, "armorperlevel": 4,
        "spellblock": 30, "spellblockperlevel": 1.3,
        "attackdamage": 59, "attackdamageperlevel": 0,
        "attackspeed": 0.64, "attackspeedperlevel": 3.7,
        "movespeed": 335, "attackrange": 150,
    }}
    mk = {"stats": {"attackSpeedRatio": {"flat": 0.64},
                    "criticalStrikeDamage": {"flat": 175.0}}}
    return {"slug": "kassadin", "dd": dd, "mk": mk, "meta": {"patch": "16.18"},
            "riot": {"damagePerLevel": 3.9}}


class TestKassadinKit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kit = builds.load_kit("kassadin")

    def test_shape(self):
        # Riot's 16.18 character bin (ranks 1-5; its rank-0 entries dropped)
        ab = self.kit["abilities"]
        for slot, ranks in [("Q", 5), ("W", 5), ("E", 5), ("R", 3)]:
            self.assertEqual(len(ab[slot]["cooldownS"]), ranks)
            self.assertEqual(len(ab[slot]["mana"]), ranks)
        self.assertEqual(ab["Q"]["cooldownS"], [9, 8.5, 8, 7.5, 7])
        self.assertEqual(ab["Q"]["damage"]["base"], [65, 95, 125, 155, 185])
        self.assertEqual(ab["Q"]["damage"]["apRatio"], 0.8)  # V26.18: 70% -> 80%
        self.assertEqual(ab["W"]["onhit"]["base"], [25] * 5)  # V26.11: 20 -> 25
        self.assertEqual(ab["W"]["onhit"]["apRatio"], 0.1)
        em = ab["W"]["empowered"]
        self.assertEqual(em["damage"]["base"], [50, 75, 100, 125, 150])
        self.assertEqual(em["damage"]["apRatio"], 0.8)
        self.assertEqual((em["windowS"], em["championMult"]), (5, 5))
        self.assertEqual(em["missingManaPct"], [4, 4.5, 5, 5.5, 6])
        self.assertEqual(ab["W"]["cooldownS"], [7] * 5)
        self.assertEqual(ab["E"]["cooldownS"], [21, 20, 19, 18, 17])
        self.assertEqual(ab["E"]["damage"]["base"], [70, 100, 130, 160, 190])
        self.assertEqual(ab["E"]["damage"]["apRatio"], 0.7)
        self.assertEqual(ab["E"]["cooldownReductionPerCastS"], 0.75)
        self.assertEqual(ab["R"]["cooldownS"], [5, 3.5, 2])
        self.assertEqual(ab["R"]["mana"], [40, 40, 40])
        rw = ab["R"]["riftwalk"]
        self.assertEqual(rw["base"]["base"], [80, 95, 110])  # V26.18: 70-110 -> 80-110
        self.assertEqual((rw["base"]["apRatio"], rw["base"]["maxManaRatio"]), (0.5, 2))
        self.assertEqual(rw["perStack"]["base"], [35, 45, 55])
        self.assertEqual((rw["perStack"]["apRatio"], rw["perStack"]["maxManaRatio"]),
                         (0.07, 1))
        self.assertEqual((rw["maxStacks"], rw["stackDurationS"], rw["manaCostMult"]),
                         (4, 15, 2))
        # the engine's single scheduled ult impact must stay out of it
        self.assertNotIn("damage", ab["R"])
        self.assertEqual(self.kit["attack"]["windupFraction"], 0.15)
        self.assertFalse(self.kit.get("manaless"))
        self.assertFalse(self.kit["attack"].get("never"))
        # Riot's recommendation and 16.18's most played order
        self.assertEqual(builds.kit_max_order(self.kit), ("E", "W", "Q"))
        self.assertEqual(builds.skill_ranks(16, builds.kit_max_order(self.kit)),
                         {"Q": 3, "W": 5, "E": 5, "R": 3})
        self.assertTrue(self.kit["notes"])

    def test_snapshot_agrees_with_riots_file(self):
        # the archived 16.18 snapshot: AD growth from Riot's file (ddragon
        # says 0), everything ddragon does publish matching the file
        champ = builds.load_champion("kassadin")
        self.assertEqual(champ["meta"]["patch"], "16.18")
        self.assertEqual(champ["riot"]["damagePerLevel"], 3.9)
        self.assertAlmostEqual(builds.champ_base(champ)["ad_per"], 3.9)
        dd = champ["dd"]["stats"]
        for dk, rk in (("hp", "baseHP"), ("hpperlevel", "hpPerLevel"),
                       ("armor", "baseArmor"), ("spellblock", "baseMR"),
                       ("spellblockperlevel", "mrPerLevel"),
                       ("attackdamage", "baseDamage"), ("attackspeed", "attackSpeed"),
                       ("attackspeedperlevel", "attackSpeedPerLevel"),
                       ("attackrange", "attackRange"), ("movespeed", "baseMoveSpeed")):
            self.assertAlmostEqual(dd[dk], champ["riot"][rk], msg=dk)
        # the windup is 30% + Riot's attack cast offset
        self.assertAlmostEqual(0.3 + champ["riot"]["attackDelayCastOffsetPercent"],
                               self.kit["attack"]["windupFraction"])


class TestKassadinEngine(unittest.TestCase):
    """Kassadin's rotation, hand-computed at level 16 naked against 0
    resists: AD 59 + 3.9 x growth(16) = 115.4525, mana 400 + 87 x growth(16)
    = 1659.325, attack speed 0.64 x 1.535575 = 0.98277 (a 1.0175 s period,
    a 0.1526 s windup). E > W > Q gives Null Sphere rank 3 (125, 8 s, 70
    mana), Force Pulse rank 5 (190, 17 s, 80 mana), Nether Blade rank 5 (150
    on the empowered attack, which refunds 30% of the missing mana, plus 25
    on every hit); Riftwalk rank 3 is 110 + 2% mana = 143.1865 plus 55 + 1%
    mana = 71.59325 a stack. The opening: R at 0 (its 0.25 s cast holds
    everything), Q at 0.25, the auto at 0.5 then W (the reset) and E at 0.5,
    whose cast puts the empowered attack at 0.75."""

    @classmethod
    def setUpClass(cls):
        cls.kit = builds.load_kit("kassadin")
        cls.patch, cls.pool = builds.load_items()
        cls.idx = builds.item_index(cls.pool)
        cls.effects = builds.load_item_effects()
        cls.order = builds.kit_max_order(cls.kit)
        g = builds.growth(16)
        cls.ad16 = 59 + 3.9 * g
        cls.mana16 = 400 + 87 * g
        cls.r0 = 110 + 2 / 100 * cls.mana16
        cls.rs = 55 + 1 / 100 * cls.mana16

    def resolve(self, level, tokens, effects=None):
        ids = [builds.resolve_item(self.pool, self.idx, t) for t in tokens]
        return ids, builds.resolve_stats(fake_kassadin(), level, ids, self.pool,
                                         effects or self.effects, kit=self.kit)

    def sim(self, level, tokens, hp=100_000, armor=0, mr=0, duration=3.0,
            use_ult=True, kit=None, effects=None, **kw):
        fx = effects or self.effects
        ids, sheet = self.resolve(level, tokens, fx)
        return builds.simulate(sheet, kit or self.kit,
                               builds.merge_effects(ids, fx), level,
                               builds.skill_ranks(level, self.order), hp, armor,
                               mr, duration, use_ult=use_ult, **kw)

    def riftwalks(self, n):
        """n Riftwalks in a row: the stacks standing before each cast, capped
        at four."""
        return sum(self.r0 + min(k, 4) * self.rs for k in range(n))

    def test_opening_hand_computed(self):
        r = self.sim(16, [], duration=0.5)
        self.assertEqual(r["attacks"], 1)
        bd = r["breakdown"]
        self.assertAlmostEqual(bd["R"], self.r0)
        self.assertAlmostEqual(bd["Q"], 125.0)
        self.assertAlmostEqual(bd["E"], 190.0)
        self.assertAlmostEqual(bd["auto"], self.ad16)
        self.assertAlmostEqual(bd["W onhit"], 25.0)
        self.assertNotIn("W", bd)  # armed at 0.5, not landed yet
        # the empowered attack at 0.75: the reset pulled it to 0.5 + windup,
        # Force Pulse's cast animation to 0.75; it carries both halves
        r = self.sim(16, [], duration=0.75)
        self.assertEqual(r["attacks"], 2)
        self.assertAlmostEqual(r["breakdown"]["W"], 150.0)
        self.assertAlmostEqual(r["breakdown"]["W onhit"], 50.0)
        self.assertAlmostEqual(sum(r["breakdown"].values()), r["total"], places=6)

    def test_riftwalk_every_cooldown(self):
        # R every 2 s, each counting the stacks standing before it, capped at
        # four: casts at 0/2/4/6/8 and on to 14 inside a 15 s fight. Nothing
        # holds them back: mana is not modelled, so the 40 x 2^stacks cost
        # is read and never binds (test_mana_never_falls_below_its_maximum)
        r = self.sim(16, [], duration=8.0)
        self.assertAlmostEqual(r["breakdown"]["R"], self.riftwalks(5))
        self.assertAlmostEqual(r["breakdown"]["Q"], 125.0)  # the next at 8.25
        self.assertAlmostEqual(r["breakdown"]["W"], 2 * 150.0)
        self.assertEqual(r["attacks"], 9)
        self.assertAlmostEqual(r["breakdown"]["auto"], 9 * self.ad16)
        self.assertAlmostEqual(r["breakdown"]["W onhit"], 9 * 25.0)
        # 0/2/4/6/8/10/12/14: eight casts, the last four at the stack cap
        r = self.sim(16, [], duration=14.9)
        self.assertAlmostEqual(r["breakdown"]["R"], self.riftwalks(8))
        self.assertAlmostEqual(r["breakdown"]["Q"], 2 * 125.0)
        r = self.sim(16, [], duration=15.0)
        self.assertAlmostEqual(r["breakdown"]["W"], 3 * 150.0)  # 0.5/7.5/14.5
        self.assertAlmostEqual(r["breakdown"]["R"], self.riftwalks(8))
        # the squishy preset: 60 MR, all five by its 8 s
        r = self.sim(16, [], hp=2800, armor=110, mr=60, duration=8.0)
        self.assertAlmostEqual(r["breakdown"]["R"], self.riftwalks(5) * 100 / 160)

    def test_force_pulse_cooldown_shaved_by_casts(self):
        # cast at 0.5, back at 17.5 on its own; every cast after it takes
        # 0.75 s off: R at 2/4/6/8/10, Nether Blade at 7.5 and Null Sphere
        # at 8.25, seven of them, so 17.5 - 5.25 = 12.25 exactly
        self.assertAlmostEqual(self.sim(16, [], duration=12.24)["breakdown"]["E"], 190.0)
        self.assertAlmostEqual(self.sim(16, [], duration=12.25)["breakdown"]["E"], 380.0)

    def test_mana_never_falls_below_its_maximum(self):
        # mana is not modelled: the pool sits at the sheet's maximum and
        # nothing ever spends from it, so a cast the champion can pay for on
        # a full bar is payable for ever. Riftwalk at 100 costs 1600 at the
        # four-stack cap, inside the naked 1659.325 pool, and the fight comes
        # out exactly as it does with the real 40
        base = self.sim(16, [], duration=15.0)
        dear = copy.deepcopy(self.kit)
        dear["abilities"]["R"]["mana"] = [100, 100, 100]
        self.assertEqual(self.sim(16, [], duration=15.0, kit=dear)["total"], base["total"])
        # the refund has nothing to give back, so taking it away changes
        # nothing either
        dry = copy.deepcopy(dear)
        dry["abilities"]["W"]["empowered"]["missingManaPct"] = [0] * 5
        self.assertEqual(self.sim(16, [], duration=15.0, kit=dry)["total"], base["total"])
        # but the maximum is still a ceiling: 520 x 2^4 = 8320 is more than
        # the bar has ever held, and a full bar cannot pay it either
        over = copy.deepcopy(self.kit)
        over["abilities"]["R"]["mana"] = [520, 520, 520]
        self.assertLess(self.sim(16, [], duration=15.0, kit=over)["total"], base["total"])

    def test_no_ult_no_riftwalk(self):
        # Null Sphere opens at 0 and is back at 8.0
        r = self.sim(16, [], duration=8.1, use_ult=False)
        self.assertNotIn("R", r["breakdown"])
        self.assertAlmostEqual(r["breakdown"]["Q"], 2 * 125.0)
        self.assertIn("W", r["breakdown"])
        # below level 6 there is no rank to cast either way; level 1 is one
        # point in Force Pulse (70), cast right after the auto at 0
        r = self.sim(1, [], duration=0.25)
        self.assertEqual(r["attacks"], 1)
        self.assertAlmostEqual(r["breakdown"]["auto"], 59.0)
        self.assertAlmostEqual(r["breakdown"]["E"], 70.0)
        self.assertNotIn("Q", r["breakdown"])
        self.assertNotIn("W onhit", r["breakdown"])  # no rank in W yet

    def test_ultimate_haste_speeds_riftwalk(self):
        # Hexplate's 30 ultimate haste: the sheet keeps it apart from ability
        # haste, and the second Riftwalk comes at 2 x 100/130 = 1.538 s
        ids, sheet = self.resolve(16, ["experimental hexplate"])
        self.assertAlmostEqual(sheet["cd_mult"], 1.0)
        self.assertAlmostEqual(sheet["ult_cd_mult"], 100 / 130)
        self.assertAlmostEqual(
            self.sim(16, ["experimental hexplate"], duration=1.6)["breakdown"]["R"],
            self.riftwalks(2))
        calm = copy.deepcopy(self.effects)
        del calm[3073]["ultimateAbilityHaste"]
        self.assertAlmostEqual(
            self.sim(16, ["experimental hexplate"], duration=1.6, effects=calm)
            ["breakdown"]["R"], self.riftwalks(1))
        # Malignance: 15 ability haste for everything, 20 more for the ult
        ids, sheet = self.resolve(16, ["malignance"])
        self.assertAlmostEqual(sheet["cd_mult"], 100 / 115)
        self.assertAlmostEqual(sheet["ult_cd_mult"], 100 / 135)

    def test_hatefog_refreshes_and_keeps_its_cadence(self):
        # Malignance: Riftwalks at 0, 1.481 and 2.963. The first opens the
        # zone after its own hit (60 MR), the later ones land inside it (50
        # MR) and only push its end back, so it ticks every 0.25 s from 0.25:
        # twelve ticks of (180 + 15% AP) / 12 = 16.125 by 3.0
        ids, sheet = self.resolve(16, ["malignance"])
        mana, ap = sheet["mana"], sheet["ap"]
        r0 = 110 + 0.5 * ap + 2 / 100 * mana
        rs = 55 + 0.07 * ap + 1 / 100 * mana
        r = self.sim(16, ["malignance"], mr=60, duration=3.0)
        self.assertAlmostEqual(r["breakdown"]["malignance"], 12 * 16.125 * 100 / 150)
        self.assertAlmostEqual(r["breakdown"]["R"],
                               r0 * 100 / 160 + (2 * r0 + 3 * rs) * 100 / 150)

    def test_actualizer_cost_increase_is_inert(self):
        # Mana Made Real doubles what casts cost for 8 s. With no budget to
        # empty that changes nothing; its amp and faster basic cooldowns are
        # still modelled, which is why the two fights are not trivial
        free = copy.deepcopy(self.effects)
        free[2522]["manaActive"]["costIncreasePct"] = 0
        paid = self.sim(16, ["actualizer"], duration=15.0)
        unpaid = self.sim(16, ["actualizer"], duration=15.0, effects=free)
        self.assertEqual(paid["breakdown"]["R"], unpaid["breakdown"]["R"])
        self.assertEqual(paid["total"], unpaid["total"])

    def test_recasts_do_not_reopen_the_on_ult_windows(self):
        # Opening Barrage has a 45 s cooldown: the opening Riftwalk empowers
        # the next three attacks (all in by 3 s) and the four more casts by
        # 8 s (every 1.54 s with the item's 30 ultimate haste) add nothing
        a = self.sim(16, ["fiendhunter bolts"], duration=3.0)
        b = self.sim(16, ["fiendhunter bolts"], duration=8.0)
        self.assertGreaterEqual(a["attacks"], 3)
        self.assertGreater(b["breakdown"]["R"], self.riftwalks(4))
        self.assertGreater(a["breakdown"]["barrage"], 0)
        self.assertEqual(a["breakdown"]["barrage"], b["breakdown"]["barrage"])

    def test_full_pool_and_dashboard_notes(self):
        self.assertEqual(builds.champion_pool(self.kit, self.effects), builds.DEFAULT_POOL)
        meta = builds.api_builds_meta()
        by_slug = {c["slug"]: c for c in meta["champions"]}
        self.assertEqual(by_slug["kassadin"]["name"], "Kassadin")
        self.assertEqual(by_slug["kassadin"]["excluded"], [])
        self.assertEqual(by_slug["kassadin"]["notes"], self.kit["notes"])
        self.assertTrue(any("Riftwalk" in n for n in by_slug["kassadin"]["notes"]))


class TestScenarioCache(unittest.TestCase):
    """The precomputed-cell layer: tiers, warm order, cache paths, read-only
    access, compute, and the warm lock, on a tiny item pool in a temp cache
    dir, so every cell is instant and the real .cache/builds/ is never
    touched."""
    # Rabadon, Void Staff, Shadowflame, Liandry, Riftmaker, Nashor, Muramana
    TINY_POOL = [3089, 3135, 4645, 6653, 4633, 3115, 3042]
    # a budget tier that doesn't ship, to exercise the multi-tier paths:
    # warm order (cheap before full) and per-tier cache invalidation
    PROBE = {"probe-squishy": dict(label="Probe vs squishy", tier="probe",
                                   target="squishy", level=9, targetHp=1900,
                                   armor=50, mr=40, duration=8, budget=4500,
                                   targetBonusHp=400)}
    # the tiers that ship, as SCENARIOS lists them: the items of a build,
    # boots aside
    SIZES = {"full": 5, "one": 1, "two": 2, "three": 3, "four": 4}

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        for name, value in (("SCENARIO_CACHE_DIR", self.tmp),
                            ("DEFAULT_POOL", self.TINY_POOL)):
            patcher = mock.patch.object(builds, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_scenarios_form_tiers(self):
        # every scenario belongs to a tier; a tier's targets share the level
        # and budget its overall cell carries (one pass = one stat sheet per
        # build), and an overall cell only exists where there is something
        # to average (two or more targets) and is listed last
        for key, sc in builds.SCENARIOS.items():
            self.assertIn("tier", sc, key)
            self.assertEqual("target" in sc, not sc.get("overall"), key)
        # a tier per build size, each with the same four fights; the full
        # build is listed first, and the dashboard opens on the first scenario
        self.assertEqual(list(builds.SCENARIOS),
                         [f"{tier}-{fight}" for tier in self.SIZES
                          for fight in ("squishy", "bruiser", "tank", "overall")])
        self.assertEqual(builds.tiers(), ["one", "two", "three", "four", "full"])
        for tier in builds.tiers():
            keys = builds.tier_scenarios(tier)
            targets = builds.tier_targets(tier)
            self.assertTrue(targets)
            overall = [k for k in keys if k not in targets]
            self.assertLessEqual(len(overall), 1)
            if overall:
                self.assertEqual(keys[-1], overall[0])
                self.assertGreaterEqual(len(targets), 2)
            for k in keys:
                self.assertEqual(builds.SCENARIOS[k]["level"],
                                 builds.SCENARIOS[keys[0]]["level"], k)
                self.assertEqual(builds.SCENARIOS[k].get("budget"),
                                 builds.SCENARIOS[keys[0]].get("budget"), k)
                self.assertEqual(builds.SCENARIOS[k].get("slots"),
                                 builds.SCENARIOS[keys[0]].get("slots"), k)
            # a tier fights at the level players hold its number of items
            # at, and every smaller number, a stage of its buy order, has
            # a lower level of its own
            self.assertEqual(builds.SCENARIOS[keys[0]]["level"],
                             builds.ITEM_LEVELS[builds.tier_slots(tier) - 1], tier)
        self.assertEqual(builds.tier_targets("full"),
                         ["full-squishy", "full-bruiser", "full-tank"])
        self.assertEqual(builds.tier_scenarios("full")[-1], "full-overall")
        # one level per number of items owned, none to five, for every role
        # and champion: measured, rising, and 18 with a full build
        self.assertEqual(builds.ITEM_LEVELS, (5, 10, 13, 15, 17, 18))
        self.assertEqual(sorted(set(builds.ITEM_LEVELS)), list(builds.ITEM_LEVELS))
        # and one dummy of each class per number of items, measured the same
        # way: every stat grows with the game, and at every size the tank
        # outlasts the bruiser, which outlasts the squishy
        self.assertEqual(list(builds.TARGET_STATS), ["squishy", "bruiser", "tank"])
        for name, rows in builds.TARGET_STATS.items():
            self.assertEqual(len(rows), len(builds.ITEM_LEVELS), name)
            for lo, hi in zip(rows, rows[1:]):
                for a, b in zip(lo, hi):
                    self.assertLessEqual(a, b, name)
        for squishy, bruiser, tank in zip(*builds.TARGET_STATS.values()):
            for a, b, c in zip(squishy, bruiser, tank):
                self.assertTrue(a <= b <= c, (squishy, bruiser, tank))
        self.assertEqual(builds.target_at("tank", 5),
                         dict(targetHp=TANK_FULL[0], armor=TANK_FULL[1],
                              mr=TANK_FULL[2], targetBonusHp=TANK_FULL[3],
                              weight=0.10))
        # and what each dummy counts for in an overall ranking: the share
        # of a player's damage that goes to its class, measured too, and
        # one set for every size. The three split the whole, the squishy
        # takes the most and the tank a tenth
        self.assertEqual(builds.TARGET_WEIGHTS,
                         {"squishy": 0.53, "bruiser": 0.37, "tank": 0.10})
        self.assertEqual(list(builds.TARGET_WEIGHTS), list(builds.TARGET_STATS))
        self.assertAlmostEqual(sum(builds.TARGET_WEIGHTS.values()), 1.0)
        for tier in builds.tiers():
            self.assertEqual({t: builds.SCENARIOS[f"{tier}-{t}"]["weight"]
                              for t in builds.TARGET_STATS},
                             builds.TARGET_WEIGHTS, tier)
        # every size is the same four fights at its own level against its
        # own dummies; only the full build leaves its slots to the default
        self.assertEqual({tier: builds.tier_slots(tier) - 1 for tier in builds.tiers()},
                         self.SIZES)
        for tier, items in self.SIZES.items():
            name = "Full build" if tier == "full" else f"{tier.capitalize()}-item build"
            size = {} if tier == "full" else {"slots": items + 1}
            for target in builds.TARGET_STATS:
                self.assertEqual(
                    builds.SCENARIOS[f"{tier}-{target}"],
                    dict(label=f"{name} vs {target}", tier=tier, target=target,
                         level=builds.ITEM_LEVELS[items], duration=builds.FIGHT_LIMIT,
                         **builds.target_at(target, items), **size))
            self.assertEqual(builds.SCENARIOS[f"{tier}-overall"],
                             dict(label=f"{name}: overall", tier=tier, overall=True,
                                  level=builds.ITEM_LEVELS[items], **size))
        # every fight runs to the kill under one time limit, two minutes
        self.assertEqual(builds.FIGHT_LIMIT, 120)
        for key, sc in builds.SCENARIOS.items():
            if not sc.get("overall"):
                self.assertEqual(sc["duration"], builds.FIGHT_LIMIT, key)
        # the page tells the scenarios apart by their labels
        labels = [sc["label"] for sc in builds.SCENARIOS.values()]
        self.assertEqual(len(set(labels)), len(labels))
        self.assertEqual([builds.SCENARIOS[k]["label"] for k in
                          ("one-squishy", "three-overall", "full-tank", "four-bruiser")],
                         ["One-item build vs squishy", "Three-item build: overall",
                          "Full build vs tank", "Four-item build vs bruiser"])

    def test_cells_cheapest_first(self):
        champs = builds.kit_champions()
        cs = builds.cells()
        self.assertEqual(len(cs), len(champs) * len(builds.SCENARIOS))
        self.assertEqual(len(set(cs)), len(cs))
        self.assertEqual(cs[0], (champs[0], "one-squishy"))
        # every champion's builds of one size before anyone's of the next
        # size up: each further item multiplies the builds
        sizes = sorted(self.SIZES, key=self.SIZES.get)
        self.assertEqual([k for _, k in cs],
                         [k for tier in sizes for _ in champs
                          for k in builds.tier_scenarios(tier)])
        # with a budget tier in the mix: tier by tier, budget presets before
        # full builds (seconds, not half an hour), smaller builds before
        # larger, shorter total fights first; every champion gets a tier's
        # cells before anyone gets a costlier tier's; and one champion's
        # cells of a tier are adjacent, since they come from one pass
        with mock.patch.dict(builds.SCENARIOS, self.PROBE):
            self.assertEqual(builds.tiers(), ["probe", *sizes])
            cs = builds.cells()
            self.assertEqual(len(cs), len(champs) * len(builds.SCENARIOS))

            def cost(key):
                tier = builds.SCENARIOS[key]["tier"]
                ts = builds.tier_targets(tier)
                return (builds.SCENARIOS[ts[0]].get("budget") is None,
                        builds.tier_slots(tier),
                        sum(builds.SCENARIOS[k]["duration"] for k in ts))
            costs = [cost(k) for _, k in cs]
            self.assertEqual(costs, sorted(costs))
            groups = [(slug, builds.SCENARIOS[k]["tier"]) for slug, k in cs]
            runs = 1 + sum(a != b for a, b in zip(groups, groups[1:]))
            self.assertEqual(runs, len(set(groups)))
            for tier in builds.tiers():
                self.assertEqual(
                    [s for s, t in dict.fromkeys(groups) if t == tier], champs)
            self.assertEqual(cs[:len(champs)],
                             [(s, "probe-squishy") for s in champs])

    def test_cell_paths_cover_code_and_inputs(self):
        paths = builds.cell_paths()
        self.assertEqual(set(paths), set(builds.cells()))
        self.assertTrue(all(p.startswith(self.tmp) for p in paths.values()))
        self.assertEqual(len(set(paths.values())), len(paths))
        self.assertFalse(builds.source_stale())
        with mock.patch.object(builds, "SOURCE_HASH", "0" * 64):
            self.assertTrue(builds.source_stale())
        # the cells key on the engine's core (and this module), not on the
        # generated drivers: a change to it reaches every cell ...
        with mock.patch.object(builds, "CORE_HASH", "0" * 64):
            other = builds.cell_paths()
        self.assertTrue(set(other.values()).isdisjoint(paths.values()))
        # ... and a change to one generated driver only its champion's
        generated = sorted({slug for slug, _ in paths} & set(builds.GENERATED_HASHES))
        if generated:
            with mock.patch.dict(builds.GENERATED_HASHES, {generated[0]: "0" * 64}):
                other = builds.cell_paths()
            self.assertEqual({c[0] for c in paths if other[c] != paths[c]}, {generated[0]})
        # a target's change reaches every cell of its tier (they come from
        # the same pass, and the overall cell depends on all of them) and
        # no cell of any other tier; and the shipped cells don't care
        # whether another tier exists
        with mock.patch.dict(builds.SCENARIOS, self.PROBE):
            both = builds.cell_paths()
            self.assertEqual({c: both[c] for c in paths}, paths)
            with mock.patch.dict(builds.SCENARIOS["probe-squishy"],
                                 {"armor": 51}):
                changed = builds.cell_paths()
            for cell in both:
                same = builds.SCENARIOS[cell[1]]["tier"] != "probe"
                self.assertEqual(changed[cell] == both[cell], same, cell)
            with mock.patch.dict(builds.SCENARIOS["full-squishy"],
                                 {"armor": 111}):
                changed = builds.cell_paths()
            for cell in both:
                same = builds.SCENARIOS[cell[1]]["tier"] != "full"
                self.assertEqual(changed[cell] == both[cell], same, cell)

    def test_read_only_then_compute(self):
        cell = ("kayle", "full-squishy")
        paths = builds.cell_paths()
        with mock.patch.object(builds, "enumerate_builds",
                               side_effect=AssertionError("simulated on read")):
            self.assertIsNone(builds.cached_scenario(*cell))
        self.assertRaises(ValueError, builds.cached_scenario, "kayle", "nope")
        self.assertRaises(ValueError, builds.cached_scenario, "notachampion", "full-squishy")
        self.assertRaises(ValueError, builds.cached_scenario, "kayle", "first-item")
        stale = os.path.join(self.tmp, "kayle-full-squishy-0000000000000000.json")
        open(stale, "w").close()
        d = builds.compute_scenario(*cell, paths)
        self.assertTrue(os.path.exists(paths[cell]))
        self.assertFalse(os.path.exists(stale))  # older generation retired
        self.assertFalse(os.path.exists(paths[cell] + ".tmp"))
        self.assertEqual(builds.cached_scenario(*cell), d)
        self.assertEqual(d["champion"], "kayle")
        self.assertEqual(d["scenario"]["key"], "full-squishy")
        self.assertEqual(d["scenario"]["tier"], "full")
        self.assertEqual([t["key"] for t in d["scenario"]["targets"]],
                         ["full-squishy", "full-bruiser", "full-tank"])
        self.assertEqual([r["rank"] for r in d["rows"]],
                         list(range(1, len(d["rows"]) + 1)))
        self.assertTrue(d["rows"])
        for r in d["rows"]:
            self.assertEqual(len(r["items"]), 6)
            # every target of the tier is under vs, keyed by its name; the
            # row's own is the squishy one
            self.assertEqual(list(r["vs"]), ["squishy", "bruiser", "tank"])
            v = r["vs"]["squishy"]
            self.assertEqual((v["ttkExp"], v["dps"], v["total"]),
                             (r["ttkExp"], r["dps"], r["total"]))
            # a target is two fights, with the ult and without it, each with
            # its own breakdown; the row keeps none of its own
            self.assertNotIn("breakdown", r)
            for fight in (v["ult"], v["noUlt"]):
                self.assertAlmostEqual(sum(fight["breakdown"].values()), fight["total"],
                                       delta=len(fight["breakdown"]))  # rounding
            # what the two rank as: the fight without the ult when pressing
            # it is no better, and a time between the two when it is
            self.assertGreater(v["ultShare"], 0)
            self.assertLessEqual(v["ultShare"], 1)
            if v["ultPressed"]:
                self.assertLess(v["ult"]["ttkExp"], v["noUlt"]["ttkExp"] + 0.005)
                self.assertGreaterEqual(v["ttkExp"], v["ult"]["ttkExp"])
                self.assertLessEqual(v["ttkExp"], v["noUlt"]["ttkExp"])
            else:
                self.assertEqual(v["ttkExp"], v["noUlt"]["ttkExp"])
            self.assertGreaterEqual(v["loss"], 1.0)
            # one kill time a fight, the one the build is ranked by, and the
            # DPS is the damage over it (both rounded here)
            self.assertNotIn("ttk", r)
            self.assertNotIn("ttk", v)
            self.assertAlmostEqual(r["dps"], r["total"] / r["ttkExp"],
                                   delta=1 + 0.01 * r["dps"])
        ttks = [r["ttkExp"] for r in d["rows"] if r["ttkExp"] is not None]
        self.assertEqual(ttks, sorted(ttks))
        if ttks:  # rank 1 is the fastest kill: loss 1.0 by definition
            self.assertEqual(d["rows"][0]["vs"]["squishy"]["loss"], 1.0)
        self.assertIn("computedAt", d)
        self.assertGreaterEqual(d["computeSeconds"], 0)

    def test_vladimir_cell_drops_mana_items(self):
        cell = ("vladimir", "full-tank")
        d = builds.compute_scenario(*cell, builds.cell_paths())
        self.assertEqual(d["championName"], "Vladimir")
        kit = builds.load_kit("vladimir")
        self.assertEqual(d["ranks"],  # the full build's level: everything maxed
                         builds.skill_ranks(18, builds.kit_max_order(kit)))
        self.assertTrue(d["rows"])
        for r in d["rows"]:
            self.assertNotIn("Muramana", r["items"])

    def test_each_tier_ranks_boots_and_its_number_of_items(self):
        paths = builds.cell_paths()
        champ = builds.load_champion("kayle")
        _, pool = builds.load_items()
        effects = builds.load_item_effects()
        kit = builds.load_kit("kayle")
        boots = {pool[b]["name"] for b in builds.BOOTS}
        cold = set(self.SIZES)
        for tier in builds.tiers():
            items = self.SIZES[tier]
            with self.subTest(tier=tier):
                outs = builds.compute_tier("kayle", tier, paths)
                cold.remove(tier)
                self.assertEqual(list(outs), builds.tier_scenarios(tier))
                for key, d in outs.items():
                    self.assertTrue(os.path.exists(paths[("kayle", key)]))
                    self.assertEqual(
                        (d["scenario"]["tier"],
                         d["scenario"].get("slots", builds.DEFAULT_SLOTS)),
                        (tier, items + 1))
                    self.assertEqual([t["key"] for t in d["scenario"]["targets"]],
                                     builds.tier_targets(tier))
                    self.assertEqual(
                        d["buildsEvaluated"],
                        len(builds.BOOTS) * math.comb(len(self.TINY_POOL), items))
                    self.assertTrue(d["rows"])
                    for r in d["rows"]:
                        self.assertEqual(len(set(r["items"])), items + 1)
                        self.assertIn(r["items"][0], boots)
                        self.assertEqual(list(r["vs"]), ["squishy", "bruiser", "tank"])
                # each per-target cell is what a pass of that size over that
                # target alone ranks
                for key in builds.tier_targets(tier):
                    sc = builds.SCENARIOS[key]
                    single, count = enum_one(
                        champ, pool, effects, kit, sc["level"],
                        builds.skill_ranks(sc["level"], builds.kit_max_order(kit)),
                        sc["targetHp"], sc["armor"], sc["mr"], sc["duration"],
                        bonus_hp=sc["targetBonusHp"], slots=items + 1,
                        candidates=builds.champion_pool(kit, effects))
                    self.assertEqual(outs[key]["buildsEvaluated"], count)
                    self.assertEqual([r["items"] for r in outs[key]["rows"]],
                                     [[pool[i]["name"] for i in ids]
                                      for ids, _, _ in single[:builds.CACHED_ROWS]])
                # the sizes still to come are other passes: cold
                for other in cold:
                    for key in builds.tier_scenarios(other):
                        self.assertFalse(os.path.exists(paths[("kayle", key)]), key)

    def test_a_fight_runs_to_the_kill_and_the_limit_ends_one_that_has_not(self):
        key = "one-tank"
        full = builds.compute_tier("kayle", "one", builds.cell_paths())[key]["rows"]
        # boots and one item mostly need longer than the 8 to 15 seconds a
        # fight used to get, and every one of them gets there
        times = [r["ttkExp"] for r in full]
        self.assertNotIn(None, times)
        self.assertGreater(min(times), 8)
        self.assertGreater(statistics.median(times), 15)
        self.assertLess(max(times), builds.FIGHT_LIMIT)
        self.assertEqual(times, sorted(times))
        # under a limit half of them miss, a fight the limit ends has no kill
        # time: those builds come after every kill, most damage first
        distinct = sorted(set(times))
        middle = len(distinct) // 2
        limit = (distinct[middle - 1] + distinct[middle]) / 2
        with mock.patch.dict(builds.SCENARIOS[key], {"duration": limit}):
            cut = builds.compute_tier("kayle", "one", builds.cell_paths())[key]
        self.assertEqual(cut["scenario"]["duration"], limit)
        rows = cut["rows"]
        kills = [r for r in rows if r["ttkExp"] is not None]
        short = [r for r in rows if r["ttkExp"] is None]
        self.assertTrue(kills and short)
        self.assertEqual(rows, kills + short)
        # a kill inside the limit is the same pair of fights, in the same
        # place. A build has to kill both ways to count as a kill, and the
        # fight without the ult is never the faster of a pair it is pressed
        # in: a build kills inside the limit when that fight does
        strip = lambda r: {k: v for k, v in r.items() if k not in ("rank", "vs", "buyOrder")}
        inside = [r for r in full if r["vs"]["tank"]["noUlt"]["ttkExp"] < limit]
        self.assertEqual([strip(r) for r in kills], [strip(r) for r in inside])
        # the ult is why some builds are quicker than the limit and still
        # miss it: with the ult they kill in time, without it they do not
        late = [r for r in full if r["ttkExp"] < limit and r not in inside]
        self.assertTrue(late)
        for r in late:
            self.assertTrue(r["vs"]["tank"]["ultPressed"])
            self.assertLess(r["vs"]["tank"]["ult"]["ttkExp"], limit)
        totals = [r["total"] for r in short]
        self.assertEqual(totals, sorted(totals, reverse=True))
        hp = builds.SCENARIOS[key]["targetHp"]
        for r in short:
            self.assertLess(r["total"], hp)
            own = r["vs"]["tank"]
            self.assertIsNone(own["ttkExp"])
            # the time its average damage would have needed: past the limit
            self.assertAlmostEqual(own["killTime"], limit * hp / own["total"], delta=0.05)
            self.assertGreater(own["killTime"], limit)

    def test_top_rows_carry_buy_orders(self):
        self.check_buy_orders("full")

    def test_smaller_builds_carry_buy_orders(self):
        for tier in ("two", "three", "four"):
            with self.subTest(tier=tier):
                self.check_buy_orders(tier)

    def test_a_one_item_row_buys_its_item(self):
        # nothing to order, and the rule that keeps Muramana from going
        # first has no say over a build that holds nothing else
        outs = builds.compute_tier("kayle", "one", builds.cell_paths())
        bought = set()
        for d in outs.values():
            self.assertGreater(len(d["rows"]), builds.BUY_ORDER_ROWS)
            for r in d["rows"][builds.BUY_ORDER_ROWS:]:
                self.assertNotIn("buyOrder", r)
            for r in d["rows"][:builds.BUY_ORDER_ROWS]:
                self.assertEqual(r["buyOrder"], r["items"][1:])
                self.assertEqual(len(r["buyOrder"]), 1)
                bought.update(r["buyOrder"])
        self.assertIn("Muramana", bought)

    def check_buy_orders(self, tier):
        outs = builds.compute_tier("kayle", tier, builds.cell_paths())
        champ = builds.load_champion("kayle")
        _, pool = builds.load_items()
        effects = builds.load_item_effects()
        kit = builds.load_kit("kayle")
        targets = {k: builds.SCENARIOS[k] for k in builds.tier_targets(tier)}
        squishy, _, tank = targets
        n_items = builds.tier_slots(tier) - 1
        ids_of = {pool[i]["name"]: i for i in [*self.TINY_POOL, *builds.BOOTS]}
        cost = lambda i: pool[i]["shop"]["prices"]["total"]
        for key, d in outs.items():
            rows = d["rows"]
            self.assertGreater(len(rows), builds.BUY_ORDER_ROWS)
            for r in rows[builds.BUY_ORDER_ROWS:]:
                self.assertNotIn("buyOrder", r)
            for r in rows[:builds.BUY_ORDER_ROWS]:
                # the items after the boots, reordered; the boots stay first
                # and `items` keeps the enumeration's order (seeds read it)
                self.assertCountEqual(r["buyOrder"], r["items"][1:])
                self.assertNotEqual(r["buyOrder"][0], "Muramana")  # Tear first
                # no allowed order does better along the way: each stage's
                # kill time (the cell's own target, or for overall the
                # weighted mean over all three) times the next item's gold
                ids = [ids_of[n] for n in r["items"]]
                stages = builds.stage_times(champ, kit, pool, effects, ids, targets)
                self.assertEqual(len(stages), 2 ** n_items - 1)  # every partial build
                for ts in stages.values():  # each stage fights its own enemies
                    self.assertLess(ts[squishy], ts[tank])
                if d["scenario"].get("overall"):
                    def own(ts):
                        ws = [builds.TARGET_WEIGHTS[targets[k]["target"]]
                              for k in ts]
                        return math.exp(sum(w * math.log(t)
                                            for w, t in zip(ws, ts.values()))
                                        / sum(ws))
                else:
                    own = lambda ts: ts[key]

                def score(order):
                    return sum(own(stages[frozenset(order[:k])]) * cost(i)
                               for k, i in enumerate(order))
                allowed = [o for o in itertools.permutations(ids[1:])
                           if o[0] not in builds.BUY_NOT_FIRST]
                chosen = score([ids_of[n] for n in r["buyOrder"]])
                self.assertLessEqual(chosen, min(map(score, allowed)) * (1 + 1e-9))

    def test_warm_computes_cold_cells_once_and_respects_lock(self):
        # a cell of a scenario that no longer ships is swept, not kept forever
        stray = os.path.join(self.tmp, "kayle-mid-squishy-0123456789abcdef.json")
        open(stray, "w").close()
        log = []
        self.assertEqual(builds.warm(log=log.append), len(builds.cells()))
        self.assertFalse(os.path.exists(stray))
        self.assertTrue(all(builds.cell_ready().values()))
        # one pass per (champion, tier), announced with the cells it fills
        heads = [l for l in log if l.startswith("[")]
        self.assertEqual(len(heads),
                         len(builds.tiers()) * len(builds.kit_champions()))
        self.assertTrue(any("full-overall" in h for h in heads))
        # every champion's builds of a size are in before anyone's of the next
        self.assertEqual([h.split()[1].split("/")[1] for h in heads],
                         [t for t in builds.tiers() for _ in builds.kit_champions()])
        self.assertEqual(builds.warm(log=log.append), 0)  # nothing cold now
        lock = builds.warm_lock()
        try:
            self.assertTrue(builds.warm_running())
            self.assertIsNone(builds.warm(log=log.append))
        finally:
            lock.close()
        self.assertFalse(builds.warm_running())


class TestSimCommand(unittest.TestCase):
    """`cli.py builds sim`: one build's fights, in the dashboard's words."""

    def run_sim(self, **kw):
        args = SimpleNamespace(
            name="kayle", level=16, patch=None, max_order=None,
            prestacked=False, items=["Berserker's Greaves", "Yun Tal Wildarrows"],
            **{**dict(target_hp=2800, armor=110, mr=60, target_bonus_hp=300,
                      duration=builds.FIGHT_LIMIT, no_ult=False), **kw})
        out = io.StringIO()
        with redirect_stdout(out):
            builds.cmd_sim(args)
        return out.getvalue()

    def test_a_fight_runs_to_the_kill_inside_its_limit(self):
        out = self.run_sim()
        self.assertIn("vs 2800hp 110armor 60mr, 120s at most", out)
        died = re.findall(r"\(target dies at (\d+\.\d\d)s\)", out)
        self.assertEqual(len(died), 2, out)  # with the ult, and without it
        # a limit both fights outlast: said as it is on the Builds tab
        cut = self.run_sim(duration=min(map(float, died)) / 2)
        self.assertEqual(len(re.findall(r"\(can't kill in [\d.]+s: \d+ hp left\)", cut)), 2)
        self.assertIn("Ranked as unable to kill in", cut)
        self.assertNotIn("survive", out + cut)

    def test_both_fights_are_shown_under_what_they_rank_as(self):
        out = self.run_sim()
        ranked = re.search(r"^Ranked at (\d+\.\d\d)s: R is up for (\d+)% of fights, and "
                           r"pressing it is (the better fight|no better, so it is held)\.$",
                           out, re.M)
        self.assertTrue(ranked, out)
        # rank 3 at level 16, no haste: an 80 s cooldown
        self.assertEqual(ranked.group(2), "69")
        with_ult, without = map(float, re.findall(r"target dies at (\d+\.\d\d)s", out))
        self.assertLess(out.index("R pressed at the opening:"), out.index("R not pressed:"))
        at = float(ranked.group(1))
        if "better" in ranked.group(3):
            self.assertLess(with_ult, without)
            self.assertTrue(with_ult <= at <= without, out)
        else:
            self.assertEqual(at, without)
        # a build that never has one fights once, and says nothing of it
        alone = self.run_sim(no_ult=True)
        self.assertEqual(len(re.findall(r"target dies at", alone)), 1)
        self.assertNotIn("Ranked", alone)
        self.assertNotIn("pressed", alone)
        self.assertIn(f"(target dies at {without:.2f}s)", alone)

    # a build with an execute: the fight the engine ran ends at 3.00s, and the
    # kill time it is ranked at is 3.40s
    EXECUTE = {"ttk": 3.0, "ttk_exp": 3.4, "ttk_eff": 2.9, "total": 1500.0,
               "dps": 500.0, "attacks": 5, "phantom_hits": 0, "hp_left": 0.0,
               "breakdown": {"auto": 1400.0, "execute": 100.0}}
    RANKS = ("ttk", "ttk_exp", "ttk_eff", "total", "dps", "hp_left")

    @classmethod
    def alone(cls, fight):
        """`fight` as simulate_both returns it for a build without an ult."""
        return {**{k: fight[k] for k in cls.RANKS}, "ult_share": 0.0,
                "ult_pressed": False, "ult": None, "no_ult": fight}

    def test_a_fight_has_one_kill_time_and_its_dps_is_over_it(self):
        with mock.patch.object(builds, "simulate_both",
                               return_value=self.alone(self.EXECUTE)):
            out = self.run_sim()
        self.assertIn("1500 damage, 441 DPS (target dies at 3.40s)", out)
        self.assertNotIn("3.00", out)

    def test_optimize_lists_one_kill_time_a_build(self):
        _, pool = builds.load_items()
        idx = builds.item_index(pool)
        ids = [builds.resolve_item(pool, idx, name)
               for name in ("Berserker's Greaves", "The Collector")]
        short = dict(self.EXECUTE, ttk=None, ttk_exp=None, ttk_eff=None,
                     total=960.0, dps=8.0, hp_left=540.0)
        ranked = {"target": [(ids, {"gold": 4100}, {"target": self.alone(self.EXECUTE)}),
                             (ids[:1], {"gold": 1100}, {"target": self.alone(short)})]}
        args = SimpleNamespace(
            name="kayle", level=16, patch=None, max_order=None, no_ult=False,
            prestacked=False, pool=None, require=None, budget=None, slots=2,
            top=15, target_hp=1500, armor=110, mr=60, target_bonus_hp=300,
            duration=builds.FIGHT_LIMIT)
        out = io.StringIO()
        with mock.patch.object(builds, "enumerate_builds", return_value=(ranked, 2)), \
                redirect_stdout(out):
            builds.cmd_optimize(args)
        table = [line.split() for line in out.getvalue().splitlines()[2:5]]
        self.assertEqual(table[0], ["#", "ttk", "dps", "total", "gold", "items"])
        self.assertEqual(table[1], ["1", "3.40", "441", "1500", "4100", "Berserker's,", "The"])
        self.assertEqual(table[2], ["2", "-", "8", "960", "1100", "Berserker's"])


class TestOverallRanking(unittest.TestCase):
    """The cross-target 'overall' cell: its sort key, and the tier pass that
    fills it alongside the per-target cells it must agree with."""

    def test_kill_time_extends_past_a_survived_fight(self):
        dead = {"ttk": 3.0, "ttk_exp": 3.4, "ttk_eff": 2.9, "hp_left": 0.0,
                "dps": 500.0, "total": 1500.0}
        alive = {"ttk": None, "ttk_exp": None, "ttk_eff": None,
                 "hp_left": 500.0, "dps": 100.0, "total": 800.0}
        self.assertEqual(builds.kill_time(dead, 8), 3.4)
        # an 8s fight with 500 hp left at 100 DPS: five more seconds
        self.assertAlmostEqual(builds.kill_time(alive, 8), 13.0)
        self.assertIsNone(builds.kill_time(dict(alive, dps=0.0), 8))

    def test_dps_is_the_damage_over_the_kill_time(self):
        # an execute ends the fight the engine ran (3.0s) sooner than the
        # kill time the build is ranked at (3.4s): the DPS is over the latter
        dead = {"ttk": 3.0, "ttk_exp": 3.4, "dps": 500.0, "total": 1500.0}
        self.assertEqual(builds.fight_dps(dead), 1500.0 / 3.4)
        # no execute: the engine's own figure
        self.assertEqual(builds.fight_dps(dict(dead, ttk_exp=3.0)), 500.0)
        # a target still standing: its damage over the whole limit
        alive = {"ttk": None, "ttk_exp": None, "dps": 100.0, "total": 800.0}
        self.assertEqual(builds.fight_dps(alive), 100.0)
        # dead the instant the fight starts: no rate to give
        instant = {"ttk": 0.0, "ttk_exp": 0.0, "dps": 0.0, "total": 900.0}
        self.assertEqual(builds.fight_dps(instant), 0.0)

    @staticmethod
    def fight(ttk, eff=None, hp_left=0.0, dps=100.0):
        return {"ttk": ttk, "ttk_exp": ttk,
                "ttk_eff": eff if eff is not None else ttk,
                "hp_left": hp_left, "dps": dps, "total": 1000.0}

    def test_overall_key_kills_first_then_geometric_mean(self):
        T = {"a": {"duration": 8}, "b": {"duration": 12}}
        f = self.fight
        both = {"a": f(2.0), "b": f(8.0)}   # geometric mean 4.0
        slow = {"a": f(4.0), "b": f(9.0)}   # 6.0
        # fastest on a, but leaves b standing: 12s + 100hp / 100dps = 13s
        fails = {"a": f(1.0), "b": f(None, hp_left=100.0)}
        k_both, k_slow, k_fails = (builds.overall_key(rs, T)
                                   for rs in (both, slow, fails))
        self.assertEqual(k_both[0], 0)
        self.assertAlmostEqual(k_both[1], 4.0)
        self.assertEqual(k_fails[0], 1)
        self.assertAlmostEqual(k_fails[1], math.sqrt(13.0))
        self.assertEqual(sorted([k_fails, k_slow, k_both]),
                         [k_both, k_slow, k_fails])
        # percentage-symmetric: 10% slower on one target and 10% faster on
        # the other is level pegging
        level = {"a": f(2.0 * 1.1), "b": f(8.0 / 1.1)}
        self.assertAlmostEqual(builds.overall_key(level, T)[1], 4.0)
        # equal expected times: damage to spare (the interpolated time) wins
        spare = {"a": f(2.0, eff=1.5), "b": f(8.0, eff=7.0)}
        self.assertLess(builds.overall_key(spare, T), k_both)
        # a build that never damages a target can't be placed: last
        nothing = {"a": f(2.0), "b": f(None, hp_left=3800.0, dps=0.0)}
        self.assertGreater(builds.overall_key(nothing, T), k_fails)

    def test_overall_key_weighs_each_target_by_its_share(self):
        f = self.fight
        # a counts three times what b does: (2 * 2 * 2 * 8) ** (1 / 4)
        T = {"a": {"duration": 8, "weight": 0.75},
             "b": {"duration": 12, "weight": 0.25}}
        both = {"a": f(2.0), "b": f(8.0)}
        self.assertAlmostEqual(builds.overall_key(both, T)[1], 64 ** 0.25)
        # 10% slower on the light target buys 3.2% on the heavy one, level
        # pegging; an even trade of percentages now favours the heavy side
        level = {"a": f(2.0 / 1.1 ** (1 / 3)), "b": f(8.0 * 1.1)}
        self.assertAlmostEqual(builds.overall_key(level, T)[1], 64 ** 0.25)
        heavy = {"a": f(2.0 / 1.1), "b": f(8.0 * 1.1)}
        light = {"a": f(2.0 * 1.1), "b": f(8.0 / 1.1)}
        self.assertLess(builds.overall_key(heavy, T), builds.overall_key(both, T))
        self.assertGreater(builds.overall_key(light, T), builds.overall_key(both, T))
        # the weights' proportions are all that count, the tie-break is
        # weighted the same way, and a target left standing still comes first
        scaled = {k: dict(t, weight=t["weight"] * 40) for k, t in T.items()}
        self.assertAlmostEqual(builds.overall_key(both, scaled)[1], 64 ** 0.25)
        spare = {"a": f(2.0, eff=1.0), "b": f(8.0, eff=8.0)}
        self.assertAlmostEqual(builds.overall_key(spare, T)[2], 8 ** 0.25)
        fails = {"a": f(0.1), "b": f(None, hp_left=100.0)}
        self.assertGreater(builds.overall_key(fails, T), builds.overall_key(light, T))
        # targets that carry no weight count alike, as they always did
        plain = {k: {"duration": t["duration"]} for k, t in T.items()}
        self.assertEqual(builds.overall_key(both, plain),
                         builds.overall_key(both, {k: dict(t, weight=1.0)
                                                   for k, t in plain.items()}))
        self.assertAlmostEqual(builds.overall_key(both, plain)[1], 4.0)
        self.assertEqual(builds.target_weights(T), [0.75, 0.25])
        self.assertEqual(builds.target_weights(plain), [1.0, 1.0])

    def test_tier_pass_agrees_with_single_target_passes(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        with mock.patch.object(builds, "SCENARIO_CACHE_DIR", tmp), \
             mock.patch.object(builds, "DEFAULT_POOL",
                               TestScenarioCache.TINY_POOL):
            paths = builds.cell_paths()
            outs = builds.compute_tier("kayle", "full", paths)
            self.assertEqual(set(outs), {"full-squishy", "full-bruiser",
                                         "full-tank", "full-overall"})
            for key in outs:
                self.assertTrue(os.path.exists(paths[("kayle", key)]))
            champ = builds.load_champion("kayle")
            _, pool = builds.load_items()
            effects = builds.load_item_effects()
            kit = builds.load_kit("kayle")
            cands = builds.champion_pool(kit, effects)
            # each per-target cell is exactly what a pass over that target
            # alone ranks: the shared pass changes nothing but the cost
            targets = builds.tier_targets("full")
            names = [builds.SCENARIOS[k]["target"] for k in targets]
            for key in targets:
                sc = builds.SCENARIOS[key]
                single, count = enum_one(
                    champ, pool, effects, kit, sc["level"],
                    builds.skill_ranks(sc["level"], builds.kit_max_order(kit)),
                    sc["targetHp"], sc["armor"], sc["mr"], sc["duration"],
                    bonus_hp=sc["targetBonusHp"], budget=sc.get("budget"),
                    candidates=cands)
                d = outs[key]
                self.assertEqual(d["buildsEvaluated"], count)
                single = single[:builds.CACHED_ROWS]
                self.assertEqual([r["items"] for r in d["rows"]],
                                 [[pool[i]["name"] for i in ids]
                                  for ids, _, _ in single])
                self.assertEqual(
                    [r["ttkExp"] for r in d["rows"]],
                    [round(r["ttk_exp"], 2) if r["ttk_exp"] is not None
                     else None for _, _, r in single])
                top = d["rows"][0]
                if top["ttkExp"] is not None:
                    self.assertEqual(top["vs"][sc["target"]]["loss"], 1.0)
        ov = outs["full-overall"]
        self.assertTrue(ov["scenario"]["overall"])
        self.assertEqual([t["key"] for t in ov["scenario"]["targets"]], targets)
        rows = ov["rows"]
        self.assertTrue(rows)
        # the tiny pool fits in one cell, so every list holds every build
        self.assertEqual(len(rows), len(outs[targets[0]]["rows"]))
        # the mean is the tier's weighted one: each target for its share
        weights = [builds.SCENARIOS[k]["weight"] for k in targets]
        self.assertEqual([t["weight"] for t in ov["scenario"]["targets"]], weights)
        geo = lambda xs: math.exp(sum(w * math.log(x) for w, x in zip(weights, xs))
                                  / sum(weights))
        order = [(-r["kills"], r["mean"]) for r in rows]
        self.assertEqual(order, sorted(order))
        for r in rows:
            times = [r["vs"][t]["killTime"] for t in names]
            self.assertAlmostEqual(r["mean"], geo(times), delta=0.02)  # rounded
            for t in names:
                self.assertGreaterEqual(r["vs"][t]["loss"], 1.0)
            self.assertEqual(r["kills"],
                             sum(r["vs"][t]["ttkExp"] is not None for t in names))
        # the winner's fights are the same ones its per-target rows report
        best = rows[0]
        for key, t in zip(targets, names):
            twin = next(r for r in outs[key]["rows"]
                        if r["items"] == best["items"])
            self.assertEqual(twin["vs"], best["vs"])
            self.assertEqual(twin["ttkExp"], best["vs"][t]["ttkExp"])
        # no per-target row beats the overall winner on the mean: the winner
        # is the minimum of the mean over the whole (shared) universe
        for key in targets:
            for r in outs[key]["rows"]:
                kills = sum(r["vs"][t]["ttkExp"] is not None for t in names)
                times = [r["vs"][t]["killTime"] for t in names]
                self.assertLessEqual((-best["kills"], best["mean"]),
                                     (-kills, round(geo(times), 2) + 0.02))


class TestBuyOrder(unittest.TestCase):
    """The suggested buy order on the top rows of a cell: builds.buy_order
    picks among orders, builds.stage_target sizes each stage's enemy."""

    def test_each_stage_weighs_by_the_gold_to_the_next_item(self):
        # b alone kills faster, but a is cheap: 10 s for 1,000 gold, then
        # 6 s for 3,000 (28,000) beats 10 s for 3,000, then 4 s for 1,000
        # (34,000)
        times = {frozenset(): 10.0, frozenset({"a"}): 6.0, frozenset({"b"}): 4.0}
        self.assertEqual(builds.buy_order(["a", "b"], times, {"a": 1000, "b": 3000}),
                         ("a", "b"))
        # at one price the stronger item goes first: 42,000 against 48,000
        self.assertEqual(builds.buy_order(["a", "b"], times, {"a": 3000, "b": 3000}),
                         ("b", "a"))

    def test_rules_ties_and_stages_without_damage(self):
        times = {frozenset(s): 5.0 for n in range(3)
                 for s in itertools.combinations("abc", n)}
        cost = dict.fromkeys("abc", 1000)
        self.assertEqual(builds.buy_order(list("abc"), times, cost), ("a", "b", "c"),
                         "ties keep pool order")
        self.assertEqual(builds.buy_order(list("abc"), times, cost, first={"c"}),
                         ("c", "a", "b"))
        self.assertEqual(builds.buy_order(list("abc"), times, cost, not_first={"a"}),
                         ("b", "a", "c"))
        self.assertEqual(builds.buy_order(["a"], {frozenset(): 5.0}, cost,
                                          not_first={"a"}), ("a",),
                         "a lone not-first item is still bought")
        times[frozenset({"a"})] = None  # owning just a deals nothing
        self.assertEqual(builds.buy_order(list("abc"), times, cost)[0], "b")

    def test_a_stage_fights_what_a_build_of_its_size_fights(self):
        # owning two items of a full build: the two-item tier's tank
        tank = builds.SCENARIOS["full-tank"]
        stage = builds.stage_target(tank, 2)
        self.assertEqual(stage, dict(builds.target_at("tank", 2), duration=tank["duration"]))
        for k in ("targetHp", "armor", "mr", "targetBonusHp", "duration"):
            self.assertEqual(stage[k], builds.SCENARIOS["two-tank"][k], k)
        # before the first item it is the enemy of the first minutes
        early = builds.stage_target(tank, 0)
        self.assertLess(early["targetHp"], stage["targetHp"])
        self.assertLess(stage["targetHp"], tank["targetHp"])
        # a stage no earlier than its scenario keeps the scenario's own
        # target (a tier's last stage always owns fewer items than the tier),
        # as does a target that is not one of the measured classes
        own = {k: tank[k] for k in stage}
        self.assertEqual(builds.stage_target(dict(tank, level=9), 1), own)
        self.assertEqual(builds.stage_target(dict(tank, target="wall"), 1), own)
        bare = builds.stage_target(dict(targetHp=900, armor=10, mr=10, duration=5,
                                        level=18), 0)
        self.assertEqual(bare["targetBonusHp"], 0.0)


class TestBootsClasses(unittest.TestCase):
    """Every tier-2 boots is enumerated; boots that differ only in stats the
    engine never reads share one simulation."""

    def setUp(self):
        _, self.pool = builds.load_items()
        self.effects = builds.load_item_effects()
        self.kit = builds.load_kit("kayle")

    def test_shipped_boots_are_every_tier_two_pair_gold_can_buy(self):
        self.assertEqual(
            [self.pool[b]["name"] for b in builds.BOOTS],
            ["Berserker's Greaves", "Sorcerer's Shoes",
             "Ionian Boots of Lucidity", "Boots of Swiftness",
             "Mercury's Treads", "Plated Steelcaps", "Gluttonous Greaves"])
        gated = builds.load_gated_items()
        for b in builds.BOOTS:
            self.assertTrue(self.pool[b]["shop"]["purchasable"], b)
            self.assertNotIn(b, gated)

    def test_classes_merge_only_engine_ignored_stats(self):
        # Mercury's (MR, tenacity), Steelcaps (armor) and Gluttonous
        # (omnivamp) are one class: 45 move speed and nothing the engine
        # reads. Swiftness stays apart (Energized items charge with move
        # speed), as do the three with an offensive stat.
        classes = builds.boots_classes(self.pool, self.effects)
        self.assertEqual(
            [[self.pool[b]["name"] for b in c] for c in classes],
            [["Berserker's Greaves"], ["Sorcerer's Shoes"],
             ["Ionian Boots of Lucidity"], ["Boots of Swiftness"],
             ["Mercury's Treads", "Plated Steelcaps", "Gluttonous Greaves"]])
        # any modeled effect on a boots would split it off
        effects = {**self.effects, 3047: {**self.effects.get(3047, {}),
                                          "apMult": 0.1}}
        self.assertEqual(len(builds.boots_classes(self.pool, effects)), 6)

    def test_engine_never_reads_an_ignored_stat(self):
        # the merge is only sound while the engine (and every kit driver)
        # leaves these sheet fields alone; move speed it does read
        read = set()
        for name in ("fight.rs", "drivers.rs", "num.rs"):
            with open(os.path.join(builds.ENGINE_DIR, "src", name)) as f:
                read |= set(re.findall(r"sheet\.(\w+)", f.read()))
        with open(builds.__file__) as f:
            read |= set(re.findall(r'sheet\["(\w+)"\]', f.read()))
        self.assertFalse(read & builds.ENGINE_IGNORES, read & builds.ENGINE_IGNORES)
        self.assertIn("move_speed", read)

    def test_class_members_fight_identically(self):
        # with an Energized item in the build, so move speed matters: the
        # three 45-speed defensive boots fight to the same decimal; their
        # sheets differ only in the ignored stats, gold and names
        champ = fake_champ()
        idx = builds.item_index(self.pool)
        it_ids = [builds.resolve_item(self.pool, idx, n)
                  for n in ("Stormrazor", "Infinity Edge", "Kraken Slayer")]
        ranks = builds.skill_ranks(16)

        def fight(boots):
            ids = [boots, *it_ids]
            sheet = builds.resolve_stats(champ, 16, ids, self.pool,
                                         self.effects, kit=self.kit)
            fx = builds.merge_effects(ids, self.effects)
            return sheet, builds.simulate(sheet, self.kit, fx, 16, ranks,
                                          4800, 220, 160, 15)
        (sa, a), (sb, b), (sc, c) = fight(3111), fight(3047), fight(3008)
        for x in (b, c):
            self.assertEqual((a["total"], a["ttk"], a["ttk_exp"], a["breakdown"]),
                             (x["total"], x["ttk"], x["ttk_exp"], x["breakdown"]))
        skip = builds.ENGINE_IGNORES | {"gold", "items", "uncovered"}
        for x in (sb, sc):
            self.assertEqual({k: v for k, v in sa.items() if k not in skip},
                             {k: v for k, v in x.items() if k not in skip})
        self.assertNotEqual(sa["mr"], sb["mr"])
        self.assertNotEqual(sa["armor"], sb["armor"])

    def test_enumerator_ranks_every_member_with_the_shared_fight(self):
        tiny = TestScenarioCache.TINY_POOL
        champ = builds.load_champion("kayle")
        target = dict(targetHp=2800, armor=110, mr=60, duration=8)
        lists, count = builds.enumerate_builds(
            champ, self.pool, self.effects, self.kit, 16,
            builds.skill_ranks(16), {"t": target}, candidates=tiny,
            keep=10_000)
        rows = lists["t"]
        self.assertEqual(count, len(builds.BOOTS) * math.comb(len(tiny), 5))
        self.assertEqual(len(rows), count)
        cls = {b: i for i, ms in enumerate(builds.boots_classes(self.pool, self.effects))
               for b in ms}
        by_rest = {}
        for ids, sheet, rs in rows:
            by_rest.setdefault(tuple(ids[1:]), {})[ids[0]] = (
                sheet["gold"], rs["t"]["total"], rs["t"]["ttk_exp"],
                rs["t"]["ult"]["breakdown"], rs["t"]["no_ult"]["breakdown"])
        for rest, per_boots in by_rest.items():
            self.assertEqual(set(per_boots), set(builds.BOOTS), rest)
            for a in per_boots:
                for b in per_boots:
                    if cls[a] == cls[b]:
                        self.assertEqual(per_boots[a][1:], per_boots[b][1:])
            # each member keeps its own sheet: Mercury's costs 50 more
            self.assertEqual(per_boots[3111][0] - per_boots[3047][0], 50)


class TestEnumeratorPruning(unittest.TestCase):
    """The exact pruning in enumerate_builds: bounds from the lists as they
    fill, fights stopped once they can't matter, per-build boots classes,
    seeds, and the checked guess behind the overall bound; every one of them
    has to leave the result exactly what an unpruned pass ranks. On a
    9-item pool (126 combinations), so it runs in a second."""

    @classmethod
    def setUpClass(cls):
        cls.champ = builds.load_champion("kayle")
        _, cls.pool = builds.load_items()
        cls.effects = builds.load_item_effects()
        cls.kit = builds.load_kit("kayle")
        cls.ranks = builds.skill_ranks(16, builds.kit_max_order(cls.kit))
        full = builds.champion_pool(cls.kit, cls.effects)
        charged = [i for i in full if "energized" in cls.effects.get(i, {})]
        cls.energized = charged[0]
        cls.tiny = [i for i in full if i not in charged][:8] + [cls.energized]
        cls.keys = builds.tier_scenarios("full")
        cls.targets = {k: builds.SCENARIOS[k] for k in builds.tier_targets("full")}
        cls.overall = "full-overall"

    def enum(self, **kw):
        kw.setdefault("candidates", self.tiny)
        kw.setdefault("overall", self.overall)
        kw.setdefault("keep", 20)
        return builds.enumerate_builds(self.champ, self.pool, self.effects,
                                       self.kit, 16, self.ranks, self.targets,
                                       **kw)

    @classmethod
    def reference(cls):
        """The unpruned ranking: keep more than there are builds, so no
        bound ever forms, then cut to 20."""
        if not hasattr(cls, "_ref"):
            lists, count = builds.enumerate_builds(
                cls.champ, cls.pool, cls.effects, cls.kit, 16, cls.ranks,
                cls.targets, candidates=cls.tiny, overall=cls.overall,
                keep=10_000)
            assert count == 7 * math.comb(len(cls.tiny), 5)
            assert all(len(lst) == count for lst in lists.values())
            cls._ref = ({k: lst[:20] for k, lst in lists.items()}, count)
        return cls._ref

    def assertSameRanking(self, lists, count):
        ref, ref_count = self.reference()
        self.assertEqual(count, ref_count)
        for k in self.keys:
            self.assertEqual([ids for ids, _, _ in lists[k]],
                             [ids for ids, _, _ in ref[k]], k)
            for (_, sheet, rs), (_, ref_sheet, ref_rs) in zip(lists[k], ref[k]):
                self.assertEqual(sheet, ref_sheet)
                self.assertEqual(rs, ref_rs)

    def test_pruned_pass_ranks_like_an_unpruned_one(self):
        lists, count = self.enum()
        self.assertSameRanking(lists, count)
        # and the rows carry both fights against every target in full,
        # breakdowns included
        for k in self.keys:
            for _, _, rs in lists[k]:
                for t in self.targets:
                    for fight in ("ult", "no_ult"):
                        self.assertTrue(rs[t][fight]["breakdown"], (k, t, fight))

    def test_forked_pass_ranks_like_a_sequential_one(self):
        with mock.patch.object(builds, "FORK_ABOVE", 0):
            lists, count = self.enum(workers=3)
        self.assertSameRanking(lists, count)

    def test_overall_list_is_ranked_by_the_weighted_key(self):
        # the engine's order is overall_key's, target weights included: the
        # tier's targets count for different shares, and ranking them level
        # would put the builds in another order
        self.assertEqual(len(set(builds.target_weights(self.targets))), 3)
        lists, _ = self.enum(keep=10_000)
        rows = lists[self.overall]
        keys = [builds.overall_key(rs, self.targets) for _, _, rs in rows]
        self.assertEqual(keys, sorted(keys))
        level = {k: {x: v for x, v in t.items() if x != "weight"}
                 for k, t in self.targets.items()}
        flat = [builds.overall_key(rs, level) for _, _, rs in rows]
        self.assertNotEqual(flat, sorted(flat))
        # and a pass told to rank them level does
        plain, _ = builds.enumerate_builds(
            self.champ, self.pool, self.effects, self.kit, 16, self.ranks,
            level, candidates=self.tiny, overall=self.overall, keep=10_000)
        flat = [builds.overall_key(rs, level) for _, _, rs in plain[self.overall]]
        self.assertEqual(flat, sorted(flat))
        self.assertNotEqual([ids for ids, _, _ in plain[self.overall]],
                            [ids for ids, _, _ in rows])

    def test_a_seven_slot_pass_is_pruned_as_exactly(self):
        # one slot more than any tier ships (`builds optimize --slots 7`):
        # boots and six items, sequential and forked
        ref, count = builds.enumerate_builds(
            self.champ, self.pool, self.effects, self.kit, 16, self.ranks,
            self.targets, slots=7, candidates=self.tiny, overall=self.overall,
            keep=10_000)
        self.assertEqual(count, 7 * math.comb(len(self.tiny), 6))
        for workers, fork_above in ((None, builds.FORK_ABOVE), (3, 0)):
            with mock.patch.object(builds, "FORK_ABOVE", fork_above):
                lists, n = self.enum(slots=7, workers=workers)
            self.assertEqual(n, count)
            for k in self.keys:
                self.assertEqual([ids for ids, _, _ in lists[k]],
                                 [ids for ids, _, _ in ref[k][:20]], k)
                self.assertEqual({len(ids) for ids, _, _ in lists[k]}, {7}, k)

    def test_smaller_passes_are_pruned_as_exactly(self):
        # the tiers below the full build: boots and one item to boots and
        # four, sequential and forked
        for slots in (2, 3, 4, 5):
            ref, count = builds.enumerate_builds(
                self.champ, self.pool, self.effects, self.kit, 16, self.ranks,
                self.targets, slots=slots, candidates=self.tiny,
                overall=self.overall, keep=10_000)
            self.assertEqual(count, 7 * math.comb(len(self.tiny), slots - 1))
            for workers, fork_above in ((None, builds.FORK_ABOVE), (3, 0)):
                with self.subTest(slots=slots, workers=workers), \
                     mock.patch.object(builds, "FORK_ABOVE", fork_above):
                    lists, n = self.enum(slots=slots, workers=workers)
                    self.assertEqual(n, count)
                    for k in self.keys:
                        self.assertEqual([ids for ids, _, _ in lists[k]],
                                         [ids for ids, _, _ in ref[k][:20]], k)
                        self.assertEqual({len(ids) for ids, _, _ in lists[k]},
                                         {slots}, k)
                        for (_, sheet, rs), (_, ref_sheet, ref_rs) in zip(lists[k], ref[k]):
                            self.assertEqual((sheet, rs), (ref_sheet, ref_rs))

    def test_every_id_of_a_seven_item_build_breaks_an_overall_tie(self):
        # Targets nobody kills (more health than ten seconds can take off,
        # where the scenarios' own fights run to the kill): every build
        # leaves all three standing, so the overall bound carries the keep-th
        # row's ids to break ties with, and boots of one class tie on
        # everything else. A seed puts a class's last boots on the bound; its
        # earlier boots rank ahead of it and have to displace it, which a
        # bound one id short of the build would stop them doing.
        targets = {k: dict(sc, targetHp=10 ** 7, duration=10)
                   for k, sc in self.targets.items()}

        def enum(**kw):
            return builds.enumerate_builds(
                self.champ, self.pool, self.effects, self.kit, 16, self.ranks,
                targets, slots=7, candidates=self.tiny, overall=self.overall,
                **kw)[0]
        ref = enum(keep=10_000)
        rows = ref[self.overall]
        self.assertTrue(all(rs[k]["ttk"] is None for _, _, rs in rows for k in targets))
        tied = lambda a, b: a[0][1:] == b[0][1:] and a[2] == b[2]
        at = next(n for n, (a, b) in enumerate(zip(rows, rows[1:])) if tied(a, b))
        last = list(itertools.takewhile(lambda row: tied(rows[at], row), rows[at:]))[-1]
        seeds = [ids for ids, _, _ in rows[:at]] + [last[0]]
        lists = enum(keep=at + 1, seeds=seeds)
        for k in self.keys:
            self.assertEqual([ids for ids, _, _ in lists[k]],
                             [ids for ids, _, _ in ref[k][:at + 1]], k)

    def test_an_engine_without_room_for_the_ids_is_refused(self):
        # an engine built before the bounds table grew holds six ids, which
        # can't break a seven-item build's tie: say so instead of misranking
        with mock.patch.object(builds._Bounds, "WIDTH", 8):
            with self.assertRaises(SystemExit) as refused:
                self.enum(slots=7)
        self.assertIn("build-engine.sh", str(refused.exception))

    def test_a_wrong_guess_is_caught_and_the_pass_redone(self):
        # a bound above the true fastest kill would cut builds that belong on
        # the overall list; the end-of-pass check must notice and rerun
        log = []
        with mock.patch.object(builds, "MIN_KILL_GUESS", 2.0):
            lists, count = self.enum(log=log.append)
        self.assertTrue(any("faster than assumed" in line for line in log), log)
        self.assertSameRanking(lists, count)

    def test_seeds_only_change_the_order_of_work(self):
        ref, _ = self.reference()
        seeds = [ids for k in self.keys for ids, _, _ in ref[k][:3]]
        seeds += [[3006, 9999999, *self.tiny[:4]],  # not in the pool
                  [self.tiny[0], *self.tiny[1:6]],  # no boots
                  [3006, *self.tiny[:4]],           # too short
                  [3006, self.tiny[0], self.tiny[0], *self.tiny[1:4]]]  # a dupe
        lists, count = self.enum(seeds=seeds)
        self.assertSameRanking(lists, count)

    def test_progress_is_logged(self):
        log = []
        self.enum(log=log.append)
        self.assertTrue(log and "100.0%" in log[-1], log)
        self.assertIn(f"{7 * math.comb(len(self.tiny), 5):,} builds", log[-1])

    def test_stop_after_cuts_a_fight_that_cannot_matter(self):
        ids = [3006, *self.tiny[:5]]
        sheet = builds.resolve_stats(self.champ, 16, ids, self.pool,
                                     self.effects, kit=self.kit)
        fx = builds.merge_effects(ids, self.effects)
        sc = self.targets["full-tank"]
        args = (sheet, self.kit, fx, 16, self.ranks, sc["targetHp"],
                sc["armor"], sc["mr"], sc["duration"])
        full = builds.simulate(*args, target_bonus_hp=sc["targetBonusHp"])
        self.assertIsNotNone(full["ttk"])
        # the clock passes the cut before the kill: nothing to report
        self.assertIsNone(builds.simulate(*args, target_bonus_hp=sc["targetBonusHp"],
                                          stop_after=full["ttk"] / 2))
        # the kill comes first: the fight is the full one
        self.assertEqual(builds.simulate(*args, target_bonus_hp=sc["targetBonusHp"],
                                         stop_after=full["ttk"]), full)
        # no breakdown wanted: the numbers don't change
        lean = builds.simulate(*args, target_bonus_hp=sc["targetBonusHp"],
                               breakdown=False)
        self.assertEqual(lean["breakdown"], {})
        self.assertEqual({k: v for k, v in lean.items() if k != "breakdown"},
                         {k: v for k, v in full.items() if k != "breakdown"})

    def test_cached_builds_seed_from_any_cell_file(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        names = lambda ids: [self.pool[i]["name"] for i in ids]
        a, b = [3006, *self.tiny[:5]], [3020, *self.tiny[1:6]]
        with mock.patch.object(builds, "SCENARIO_CACHE_DIR", tmp):
            with open(os.path.join(tmp, "kayle-full-tank-0000000000000000.json"), "w") as f:
                json.dump({"rows": [{"items": names(a)}, {"items": names(b)},
                                    {"items": names(a)},
                                    {"items": ["No Such Item", *names(a)[1:]]}]}, f)
            with open(os.path.join(tmp, "kayle-full-squishy-1111111111111111.json"), "w") as f:
                f.write("not json")
            with open(os.path.join(tmp, "vladimir-full-tank-0000000000000000.json"), "w") as f:
                json.dump({"rows": [{"items": names(b)}]}, f)
            self.assertEqual(builds.cached_builds("kayle", self.pool), [a, b])
            self.assertEqual(builds.cached_builds("vladimir", self.pool), [b])
            self.assertEqual(builds.cached_builds("teemo", self.pool), [])


class TestGolden(unittest.TestCase):
    """The engine's output pinned bit for bit. lol/data/builds/golden holds
    every fight of a few hundred builds (each item at least twice, every effect
    key, five targets, the flag variants) and three enumeration passes, as
    the pre-Rust Python engine computed them at commit d2922e6. A refactor
    has to reproduce them exactly; a deliberate model change regenerates
    them in the same commit."""

    GOLDEN = os.path.join(builds.BUILDS_DATA_DIR, "golden")

    @classmethod
    def setUpClass(cls):
        cls.effects = builds.load_item_effects()
        cls.pools = {}
        cls.champs = {}
        cls.sheets = {}

    @staticmethod
    def first_diff(exp, got, path=""):
        """The path of the first difference, or None. Exact float equality;
        an int and a float of the same value are the same number (the old
        engine let a kit's integer delay leak through the clock as an int);
        tuples count as lists; dict order doesn't count."""
        if isinstance(exp, bool) or isinstance(got, bool):
            return None if exp is got else f"{path}: {exp!r} != {got!r}"
        if isinstance(exp, (int, float)) and isinstance(got, (int, float)):
            return None if exp == got else f"{path}: {exp!r} != {got!r}"
        if isinstance(exp, list) and isinstance(got, (list, tuple)):
            if len(exp) != len(got):
                return f"{path}: {len(exp)} items != {len(got)}"
            for n, (a, b) in enumerate(zip(exp, got)):
                d = TestGolden.first_diff(a, b, f"{path}[{n}]")
                if d:
                    return d
            return None
        if isinstance(exp, dict) and isinstance(got, dict):
            if set(exp) != set(got):
                return f"{path}: keys {sorted(set(exp) ^ set(got))}"
            for k in exp:
                d = TestGolden.first_diff(exp[k], got[k], f"{path}.{k}")
                if d:
                    return d
            return None
        return None if exp == got else f"{path}: {exp!r} != {got!r}"

    def pool_for(self, patch):
        if patch not in self.pools:
            self.pools[patch] = builds.load_items(patch)
        return self.pools[patch]

    def champ(self, slug, patch):
        key = (slug, patch)
        if key not in self.champs:
            kit = builds.load_kit(slug)
            self.champs[key] = (kit, builds.load_champion(slug, patch),
                                builds.kit_max_order(kit))
        return self.champs[key]

    def sheet(self, slug, level, ids, patch):
        key = (slug, level, tuple(ids), patch)
        if key not in self.sheets:
            _, pool = self.pool_for(patch)
            kit, champ, _ = self.champ(slug, patch)
            self.sheets[key] = builds.resolve_stats(champ, level, list(ids),
                                                    pool, self.effects,
                                                    kit=kit)
        return self.sheets[key]

    def test_fights(self):
        with open(os.path.join(self.GOLDEN, "engine-fights.json")) as f:
            doc = json.load(f)
        patch, _ = self.pool_for(doc["patch"])
        self.assertEqual(doc["patch"], patch)
        for case in doc["cases"]:
            slug, level, ids = case["champion"], case["level"], case["ids"]
            kit, _, order = self.champ(slug, doc["patch"])
            sheet = self.sheet(slug, level, ids, doc["patch"])
            fx = builds.merge_effects(list(ids), self.effects)
            ranks = builds.skill_ranks(level, order)
            slim = {k: v for k, v in sheet.items() if k != "uncovered"}
            for what, exp, got in (("sheet", case["sheet"], slim),
                                   ("fx", case["fx"], fx),
                                   ("ranks", case["ranks"], ranks)):
                self.assertIsNone(self.first_diff(exp, got, what),
                                  (case["id"], case["items"]))
            stop = (math.inf if case["stop_after"] is None
                    else case["stop_after"])
            got = builds.simulate(
                sheet, kit, fx, level, ranks, case["targetHp"], case["armor"],
                case["mr"], case["duration"], use_ult=case["use_ult"],
                prestacked=case["prestacked"],
                target_bonus_hp=case["targetBonusHp"], stop_after=stop,
                breakdown=case["breakdown"], _blend=case["blend"])
            self.assertIsNone(self.first_diff(case["result"], got, "result"),
                              (case["id"], case["items"], case["target"]))

    def test_enumerate(self):
        with open(os.path.join(self.GOLDEN, "enumerate.json")) as f:
            doc = json.load(f)
        patch, pool = self.pool_for(doc["patch"])
        self.assertEqual(doc["patch"], patch)
        for run in doc["runs"]:
            kit, champ, order = self.champ(run["champion"], doc["patch"])
            lists, count = builds.enumerate_builds(
                champ, pool, self.effects, kit, run["level"],
                builds.skill_ranks(run["level"], order), doc["targets"],
                candidates=list(run["pool"]), overall=run["overall"],
                keep=run["keep"], workers=run["workers"],
                patch=doc["patch"])
            self.assertEqual(count, run["count"], run["name"])
            self.assertEqual(set(lists), set(run["lists"]), run["name"])
            for key, rows in run["lists"].items():
                got = lists[key]
                self.assertEqual([r["ids"] for r in rows],
                                 [list(ids) for ids, _, _ in got],
                                 (run["name"], key))
                for n, (r, (_, sheet, fights)) in enumerate(zip(rows, got)):
                    slim = {k: sheet[k] for k in run["sheet_keys"]}
                    self.assertIsNone(
                        self.first_diff(r["sheet"], slim, "sheet"),
                        (run["name"], key, n))
                    self.assertIsNone(
                        self.first_diff(r["fights"], fights, "fights"),
                        (run["name"], key, n, r["ids"]))


class TestBootsPartitions(unittest.TestCase):
    """Boots classes per build: move speed only charges Energized items, so
    without one Swiftness fights like the 45-speed boots; a kit that never
    attacks reads neither move speed nor attack speed, so Berserker's joins
    them too."""

    @classmethod
    def setUpClass(cls):
        _, cls.pool = builds.load_items()
        cls.effects = builds.load_item_effects()
        cls.kayle, cls.vlad = builds.load_kit("kayle"), builds.load_kit("vladimir")
        # a kit that never attacks: Vladimir's, as it shipped until 2026-11-27
        cls.caster = copy.deepcopy(cls.vlad)
        cls.caster["attack"]["never"] = True
        cls.name = lambda self, b: self.pool[b]["name"]

    def classes(self, kit, calm):
        return [[self.pool[b]["name"] for b in c]
                for c in builds.boots_partitions(self.pool, self.effects, kit)[calm]]

    def test_kayle_without_an_energized_item_merges_swiftness(self):
        self.assertEqual(self.classes(self.kayle, True), [
            ["Berserker's Greaves"], ["Sorcerer's Shoes"],
            ["Ionian Boots of Lucidity"],
            ["Boots of Swiftness", "Mercury's Treads", "Plated Steelcaps",
             "Gluttonous Greaves"]])
        self.assertEqual(self.classes(self.kayle, False),
                         [[self.pool[b]["name"] for b in c]
                          for c in builds.boots_classes(self.pool, self.effects)])

    def test_twitch_attacks_so_his_boots_partition_like_kayles(self):
        twitch = builds.load_kit("twitch")
        for calm in (True, False):
            self.assertEqual(self.classes(twitch, calm), self.classes(self.kayle, calm))

    def test_vladimir_attacks_so_his_boots_partition_like_kayles(self):
        for calm in (True, False):
            self.assertEqual(self.classes(self.vlad, calm), self.classes(self.kayle, calm))

    def test_a_kit_that_never_attacks_tells_boots_apart_by_pen_and_haste_alone(self):
        for calm in (True, False):
            self.assertEqual(self.classes(self.caster, calm), [
                ["Berserker's Greaves", "Boots of Swiftness", "Mercury's Treads",
                 "Plated Steelcaps", "Gluttonous Greaves"],
                ["Sorcerer's Shoes"], ["Ionian Boots of Lucidity"]])

    def fight(self, slug, kit, ids, hp=4800, duration=15):
        champ = builds.load_champion(slug)
        ranks = builds.skill_ranks(16, builds.kit_max_order(kit))
        sheet = builds.resolve_stats(champ, 16, ids, self.pool, self.effects, kit=kit)
        r = builds.simulate(sheet, kit, builds.merge_effects(ids, self.effects), 16,
                            ranks, hp, 220, 160, duration, target_bonus_hp=1500)
        return (r["total"], r["ttk"], r["ttk_exp"], r["breakdown"])

    def test_the_merged_boots_really_fight_alike(self):
        idx = builds.item_index(self.pool)
        item = lambda n: builds.resolve_item(self.pool, idx, n)
        calm = [item(n) for n in ("Infinity Edge", "Kraken Slayer",
                                  "Lord Dominik's Regards", "Nashor's Tooth")]
        charged = [item("Rapid Firecannon"), *calm]
        # Kayle, no Energized item: Swiftness = Steelcaps
        self.assertEqual(self.fight("kayle", self.kayle, [3009, *calm]),
                         self.fight("kayle", self.kayle, [3047, *calm]))
        # with one, the 10 extra move speed charges it sooner: against a
        # target that outlives the fight, a proc lands earlier or once more
        # (the tank dummy dies before the two builds part ways, which takes
        # them half a minute, and a single fight length can end between two
        # procs)
        self.assertTrue(any(
            self.fight("kayle", self.kayle, [3009, *charged], hp=1e6, duration=d)
            != self.fight("kayle", self.kayle, [3047, *charged], hp=1e6, duration=d)
            for d in (10, 20, 30, 40, 50, 60)))
        for d in (5, 15, 30):
            self.assertEqual(self.fight("kayle", self.kayle, [3009, *calm], hp=1e6, duration=d),
                             self.fight("kayle", self.kayle, [3047, *calm], hp=1e6, duration=d))
        # a kit that never attacks: Berserker's = Steelcaps, even with an
        # Energized item
        vlad = [item(n) for n in ("Rabadon's Deathcap", "Void Staff", "Liandry's Torment")]
        self.assertEqual(self.fight("vladimir", self.caster, [3006, *vlad]),
                         self.fight("vladimir", self.caster, [3047, *vlad]))
        self.assertEqual(self.fight("vladimir", self.caster, [3006, item("Stormrazor"), *vlad[:2]]),
                         self.fight("vladimir", self.caster, [3009, item("Stormrazor"), *vlad[:2]]))
        # Vladimir himself attacks, so Berserker's attack speed tells
        self.assertNotEqual(self.fight("vladimir", self.vlad, [3006, *vlad]),
                            self.fight("vladimir", self.vlad, [3047, *vlad]))


# ---------------------------------------------------------------------------
# Leaderboard tests (consolidated from test_builds_leaderboard.py)
# ---------------------------------------------------------------------------

def _lb_fight(ttk, total=3000, duration=8):
    """One fight of a cell row's `vs` map, as builds._fight_row writes it:
    a kill at `ttk`, or (None) a target that outlived the fight."""
    dps = total / (ttk or duration)
    kill_time = ttk if ttk is not None else round(duration + (5000 - total) / dps, 2)
    return {"ttkExp": ttk, "killTime": kill_time, "loss": 1.0,
            "dps": round(dps), "total": total, "attacks": 3, "breakdown": {"Q": total}}


def target_row(ttk, total=3000, row_items=("Boots", "Item")):
    """The top row of a per-target cell: its own fight flat, every target's
    under `vs`."""
    own = _lb_fight(ttk, total)
    return {"rank": 1, "items": list(row_items), "gold": 3000, "ap": 0, "ad": 100,
            "attackSpeed": 1.0, "vs": {"squishy": own, "bruiser": _lb_fight(9.0),
                                       "tank": _lb_fight(None, 4000)},
            "ttkExp": own["ttkExp"], "ttkEff": own["ttkExp"],
            "dps": own["dps"], "total": own["total"], "attacks": 3,
            "breakdown": own["breakdown"], "buyOrder": list(row_items[1:])}


def overall_row(times, mean):
    """The top row of an overall cell: a fight per target, `kills`, `mean`."""
    return {"rank": 1, "items": ["Boots", "Item"], "gold": 3000, "ap": 0, "ad": 100,
            "attackSpeed": 1.0, "kills": sum(t is not None for t in times),
            "mean": mean, "vs": dict(zip(("squishy", "bruiser", "tank"),
                                         (_lb_fight(t) for t in times)))}


class TestLeaderboard(unittest.TestCase):
    """Ranking over cells written by hand: one champion a kit file."""
    KITS = {"ahri": {"name": "Ahri"}, "kayle": {"name": "Kayle"}, "garen": {"name": "Garen"},
            "zed": {"name": "Zed"}, "annie": {"name": "Annie"}}

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.paths = {(slug, key): os.path.join(self.tmp, f"{slug}-{key}-{'0' * 16}.json")
                      for slug in self.KITS for key in builds.SCENARIOS}
        for name, value in (("kit_champions", lambda: list(self.KITS)),
                            ("load_kit", lambda slug: self.KITS[slug]),
                            # nothing here may simulate
                            ("compute_tier", mock.Mock(side_effect=AssertionError)),
                            ("enumerate_builds", mock.Mock(side_effect=AssertionError))):
            patcher = mock.patch.object(builds, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def write(self, slug, key, rows, **extra):
        with open(self.paths[(slug, key)], "w") as f:
            json.dump({"champion": slug, "championName": self.KITS[slug]["name"],
                       "kitPatch": "16.18", "buildsEvaluated": 1234,
                       "computedAt": "2026-09-20T00:00:00+00:00", "rows": rows,
                       **extra}, f)

    def board(self, key):
        return leaderboard.cached_leaderboard(key, self.paths)

    def test_scenarios(self):
        self.assertEqual(leaderboard.leaderboard_scenarios(),
                         [f"{tier}-{fight}"
                          for tier in ("full", "one", "two", "three", "four")
                          for fight in ("squishy", "bruiser", "tank", "overall")])
        for key in ("mid-squishy", "nope"):
            with self.assertRaises(ValueError):
                self.board(key)

    def test_target_board(self):
        key = "full-squishy"
        self.write("kayle", key, [target_row(1.07, row_items=("Boots", "IE", "LDR")),
                                  target_row(0.5)])  # only the top row counts
        self.write("ahri", key, [target_row(0.0)])
        self.write("zed", key, [target_row(1.07)])  # as fast as Kayle
        self.write("garen", key, [target_row(None, total=2500)])  # never kills
        self.write("annie", key, [target_row(None, total=2700)])
        d = self.board(key)
        self.assertEqual([(r["rank"], r["champion"]) for r in d["rows"]],
                         [(1, "ahri"), (2, "kayle"), (2, "zed"),  # a tie, by name
                          (4, "annie"), (5, "garen")])  # most damage first
        self.assertTrue(d["complete"])
        self.assertEqual((d["readyCount"], d["expectedCount"]), (5, 5))
        self.assertEqual((d["pending"], d["failed"]), ([], []))
        kayle = d["rows"][1]
        # the cell's top row, whole, with who it is
        self.assertEqual(kayle["items"], ["Boots", "IE", "LDR"])
        self.assertEqual(kayle["buyOrder"], ["IE", "LDR"])
        self.assertEqual(kayle["vs"]["bruiser"]["ttkExp"], 9.0)
        self.assertEqual(kayle["championName"], "Kayle")
        self.assertEqual((kayle["kitPatch"], kayle["buildsEvaluated"]), ("16.18", 1234))
        # nothing to flag: every champion on the board has a reviewed kit
        self.assertFalse([r for r in d["rows"] if {"generated", "reviewed"} & set(r)])
        # the scenario is a cell's: the page reads its targets the same way
        self.assertEqual(d["scenario"]["key"], key)
        self.assertEqual([t["target"] for t in d["scenario"]["targets"]],
                         ["squishy", "bruiser", "tank"])
        json.dumps(d)  # serve sends it as is

    def test_overall_board(self):
        key = "full-overall"
        self.write("kayle", key, [overall_row((1.2, 2.5, 4.2), 2.33)])
        self.write("ahri", key, [overall_row((0.0, 4.5, 7.7), 0.0)])
        # a faster mean that leaves the tank standing ranks below every full kill
        self.write("zed", key, [overall_row((0.5, 1.0, None), 1.9)])
        self.write("garen", key, [overall_row((3.0, 5.0, 7.0), 4.72)])
        # no damage at all on a target: no time to average
        self.write("annie", key, [overall_row((None, None, None), None)])
        d = self.board(key)
        self.assertEqual([(r["rank"], r["champion"]) for r in d["rows"]],
                         [(1, "ahri"), (2, "kayle"), (3, "garen"), (4, "zed"), (5, "annie")])
        self.assertTrue(d["scenario"]["overall"])

    def test_pending_and_failed(self):
        key = "full-tank"
        self.write("kayle", key, [target_row(4.2)])
        self.write("zed", key, [target_row(3.1)])
        # a generated driver that failed in the enumeration (builds.warm)
        self.write("ahri", key, [], error="PanicException: index out of bounds")
        self.write("annie", key, [])
        d = self.board(key)  # garen's cell is cold
        self.assertEqual([r["champion"] for r in d["rows"]], ["zed", "kayle"])
        self.assertFalse(d["complete"])
        self.assertEqual((d["readyCount"], d["expectedCount"]), (4, 5))
        self.assertEqual(d["pending"], [{"champion": "garen", "championName": "Garen"}])
        self.assertEqual([(f["champion"], f["error"]) for f in d["failed"]],
                         [("ahri", "PanicException: index out of bounds"),
                          ("annie", "no build was ranked")])

    def test_corrupt_cells_are_reported_without_hiding_healthy_champions(self):
        damaged = {"ahri": b"", "garen": b'{"rows":[', "zed": b"\xff"}
        for key in leaderboard.leaderboard_scenarios():
            with self.subTest(key=key):
                row = (overall_row((1.0, 2.0, 3.0), 1.82)
                       if builds.SCENARIOS[key].get("overall") else target_row(1.0))
                for slug in self.KITS:
                    self.write(slug, key, [row])
                for slug, content in damaged.items():
                    with open(self.paths[(slug, key)], "wb") as f:
                        f.write(content)
                board = self.board(key)
                self.assertEqual([r["champion"] for r in board["rows"]], ["annie", "kayle"])
                self.assertTrue(board["complete"])
                self.assertEqual((board["readyCount"], board["expectedCount"]), (5, 5))
                self.assertEqual(board["pending"], [])
                self.assertCountEqual([f["champion"] for f in board["failed"]], damaged)
                for failure in board["failed"]:
                    self.assertIn("Saved result could not be read:", failure["error"])
                # A repaired file is read again by the same running process.
                for slug in damaged:
                    self.write(slug, key, [row])
                repaired = self.board(key)
                self.assertEqual(len(repaired["rows"]), 5)
                self.assertEqual(repaired["failed"], [])

    def test_cell_removed_between_stat_and_read_is_pending(self):
        key = "full-squishy"
        self.write("kayle", key, [target_row(1.0)])
        self.write("ahri", key, [target_row(2.0)])
        read = leaderboard._cell_best

        def removed(path, *metadata):
            if path == self.paths[("ahri", key)]:
                os.remove(path)
            return read(path, *metadata)

        with mock.patch.object(leaderboard, "_cell_best", side_effect=removed):
            board = self.board(key)
        self.assertEqual([r["champion"] for r in board["rows"]], ["kayle"])
        self.assertIn("ahri", [p["champion"] for p in board["pending"]])
        self.assertFalse(board["complete"])
        self.assertEqual(board["readyCount"], 1)
        self.assertEqual(board["failed"], [])

    def test_a_recomputed_cell_is_read_again(self):
        key = "full-squishy"
        self.write("kayle", key, [target_row(2.0)])
        self.write("zed", key, [target_row(1.0)])
        first = self.board(key)
        self.assertEqual([r["champion"] for r in first["rows"]], ["zed", "kayle"])
        self.assertEqual(first["rows"][0]["rank"], 1)
        # the memo hands the same rows out again, unchanged by the ranking
        self.assertEqual(self.board(key), first)
        self.write("kayle", key, [target_row(0.75, row_items=("Boots", "A", "B", "C"))])
        again = self.board(key)
        self.assertEqual([(r["champion"], r["ttkExp"]) for r in again["rows"]],
                         [("kayle", 0.75), ("zed", 1.0)])


class TestRealCells(unittest.TestCase):
    """End to end on cells builds.compute_tier writes: every ranked champion
    on a tiny pool, in a temp cache."""
    TINY_POOL = [3089, 3135, 4645, 6653, 4633, 3115, 3042]  # test_builds' pool

    def test_board_of_computed_cells(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        for name, value in (("SCENARIO_CACHE_DIR", tmp), ("DEFAULT_POOL", self.TINY_POOL)):
            patcher = mock.patch.object(builds, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        paths = builds.cell_paths()
        champions = builds.kit_champions()
        self.assertGreaterEqual(len(champions), 4)
        cells = {}
        for slug in champions[1:]:
            for tier in builds.tiers():
                cells.update({(slug, k): out for k, out in
                              builds.compute_tier(slug, tier, paths).items()})
        for key in leaderboard.leaderboard_scenarios():
            sc = builds.SCENARIOS[key]
            d = leaderboard.cached_leaderboard(key)  # paths: the current cells'
            self.assertFalse(d["complete"])
            self.assertEqual([p["champion"] for p in d["pending"]], champions[:1])
            self.assertCountEqual([r["champion"] for r in d["rows"]], champions[1:])
            for row in d["rows"]:
                top = cells[(row["champion"], key)]["rows"][0]
                self.assertEqual(top["rank"], 1)
                for field in ("items", "buyOrder", "gold", "vs"):
                    self.assertEqual(row[field], top[field], (key, row["champion"], field))
            # best first on the scenario's own metric, as the cells rank
            # builds; a fight runs to the kill, and at every size each
            # champion's best build gets there
            if sc.get("overall"):
                self.assertTrue(all(r["kills"] == len(r["vs"]) for r in d["rows"]))
                keys = [r["mean"] for r in d["rows"]]
            else:
                keys = [r["ttkExp"] for r in d["rows"]]
                self.assertNotIn(None, keys)
            self.assertEqual(keys, sorted(keys))
            self.assertEqual([r["rank"] for r in d["rows"]][0], 1)
        # and once every cell is in, the board is complete
        builds.compute_tier(champions[0], "full", paths)
        d = leaderboard.cached_leaderboard("full-overall")
        self.assertTrue(d["complete"])
        self.assertEqual(len(d["rows"]), len(champions))


# ---------------------------------------------------------------------------
# Leaderboard HTTP route tests (consolidated from test_builds_serving.py)
# ---------------------------------------------------------------------------

class TestLeaderboardRoutes(unittest.TestCase):
    def setUp(self):
        args = SimpleNamespace(no_warm=True, no_open=True, host="127.0.0.1", port=0)
        with mock.patch.object(server, "AutoWarm"), \
             mock.patch.object(server, "TftResponses"), \
             mock.patch("http.server.ThreadingHTTPServer") as http_server, \
             mock.patch.object(server.signal, "signal"), \
             redirect_stdout(io.StringIO()):
            server.cmd_serve(args)
        handler_class = http_server.call_args.args[1]
        self.handler = object.__new__(handler_class)
        self.handler._json = mock.Mock()

    def request(self, key):
        self.handler.path = f"/api/builds/leaderboard/{key}.json"
        self.handler.do_GET()
        return self.handler._json.call_args

    def test_known_scenario_uses_leaderboard_route_before_champion_route(self):
        board = {"scenario": {"key": "full-squishy"}, "rows": []}
        with mock.patch.object(server.builds_leaderboard, "cached_leaderboard", return_value=board) as mock_lb, \
             mock.patch.object(server.builds, "cached_scenario", side_effect=AssertionError("champion route")):
            response = self.request("full-squishy")
        self.assertEqual(response.args, (board,))
        mock_lb.assert_called_once_with("full-squishy")

    def test_unknown_scenario_returns_404_without_reading_cells(self):
        with mock.patch.object(server.builds_leaderboard, "cached_leaderboard") as mock_lb:
            response = self.request("missing")
        self.assertEqual(response.args, ({"error": "unknown leaderboard scenario 'missing'"}, 404))
        mock_lb.assert_not_called()

    def test_invalid_saved_data_returns_500_instead_of_404(self):
        with mock.patch.object(server.builds_leaderboard, "cached_leaderboard",
                               side_effect=ValueError("invalid saved leaderboard data")):
            response = self.request("full-overall")
        self.assertEqual(response.args, ({"error": "invalid saved leaderboard data"}, 500))


if __name__ == "__main__":
    unittest.main()
