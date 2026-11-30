"""The Set 19 scaffold: every shop unit has a registered driver and fights,
the registry is the one the slices were cut from, and the set-generic
pieces the drivers lean on (resources, cost 7, slugs, unique-trait rows,
other units' kits, the hand files) hold for the 19.1 snapshot.

These tests are about the scaffold, not about any champion's ability: they
pass with every driver a stub and must keep passing as the slices fill in.
"""

import json
import os
import re
import tempfile
import unittest
from unittest import mock

from tft import sim as tft
from tft.tests import helpers19 as h
from tft.tests.helpers19 import DUMMY, ENGINE, SNAP, calc, kit, spec_for

# Set 18's registry as it stood before Set 19's drivers were added, in order.
SET18_DRIVERS = [
    ("TFT18_Ahri", "Ahri"), ("TFT18_Akali", "Akali"), ("TFT18_Alistar", "Alistar"),
    ("TFT18_Alune", "Alune"), ("TFT18_Amumu", "Amumu"), ("TFT18_Aphelios", "Aphelios"),
    ("TFT18_Ashe", "Ashe"), ("TFT18_Azir", "Azir"), ("TFT18_Brambleback", "Brambleback"),
    ("TFT18_Caitlyn", "Caitlyn"), ("TFT18_Camille", "Camille"), ("TFT18_Cassiopeia", "Cassiopeia"),
    ("TFT18_Cinderling", "Cinderling"), ("TFT18_Diana", "Diana"), ("TFT18_Draven", "Draven"),
    ("TFT18_ElderDragon", "ElderDragon"), ("TFT18_Elise", "Elise"), ("TFT18_Ezreal", "Ezreal"),
    ("TFT18_Fiddlesticks", "Fiddlesticks"), ("TFT18_Gnar", "Gnar"), ("TFT18_Gromp", "Gromp"),
    ("TFT18_Hecarim", "Hecarim"), ("TFT18_Ivern", "Ivern"), ("TFT18_Karma", "Karma"),
    ("TFT18_Kayle", "Kayle"), ("TFT18_Kennen", "Kennen"), ("TFT18_KhaZix", "KhaZix"),
    ("TFT18_Kobuko", "Kobuko"), ("TFT18_KogMaw", "KogMaw"), ("TFT18_Krug", "Krug"),
    ("TFT18_LeBlanc", "LeBlanc"), ("TFT18_Leona", "Leona"), ("TFT18_Lillia", "Lillia"),
    ("TFT18_Lux_Base", "Lux"), ("TFT18_Malphite", "Malphite"), ("TFT18_MamaBeak", "MamaBeak"),
    ("TFT18_Maokai", "Maokai"), ("TFT18_MasterYi", "MasterYi"), ("TFT18_Morgana", "Morgana"),
    ("TFT18_Murkwolf", "Murkwolf"), ("TFT18_Nidalee", "Nidalee"), ("TFT18_Ornn", "Ornn"),
    ("TFT18_Pebbles", "Pebbles"), ("TFT18_Rakan", "Rakan"), ("TFT18_Rammus", "Rammus"),
    ("TFT18_RekSai", "RekSai"), ("TFT18_Rengar", "Rengar"), ("TFT18_Scuttlecrab", "Scuttlecrab"),
    ("TFT18_Sejuani", "Sejuani"), ("TFT18_Sentinel", "Sentinel"), ("TFT18_Sett", "Sett"),
    ("TFT18_Shen", "Shen"), ("TFT18_Sivir", "Sivir"), ("TFT18_Soraka", "Soraka"),
    ("TFT18_Taric", "Taric"), ("TFT18_Teemo", "Teemo"), ("TFT18_Tristana", "Tristana"),
    ("TFT18_Varus", "Varus"), ("TFT18_Veigar", "Veigar"), ("TFT18_Vi", "Vi"),
    ("TFT18_Warwick", "Warwick"), ("TFT18_Xayah", "Xayah"), ("TFT18_Yorick", "Yorick"),
    ("TFT18_Yunara", "Yunara"), ("TFT18_Zyra", "Zyra"),
]

# Which slice file owns which unit: unit api name -> driver name. A slice
# agent edits its own file and nothing else, so a driver never moves.
SLICES = {
    "c1a": {
        "DA_Elise19": "Elise19", "DA_Gnar19": "Gnar19", "DA_Katarina19": "Katarina19",
        "DA_Kayn19": "Kayn19", "DA_Kennen19": "Kennen19", "DA_Kobuko19": "Kobuko19",
        "DA_Lillia19": "Lillia19", "DA_Neeko19": "Neeko19",
    },
    "c1b": {
        "DA_Olaf19": "Olaf19", "DA_Sett19": "Sett19", "DA_Taric19": "Taric19", "DA_Varus19": "Varus19",
        "DA_Yunara19": "Yunara19", "DA_Ziggs19": "Ziggs19", "DA_Zoe19": "Zoe19",
    },
    "c2a": {
        "DA_Annie19": "Annie19", "DA_Ashe19": "Ashe19", "DA_Camille19": "Camille19",
        "DA_Ezreal19": "Ezreal19", "DA_Gragas19": "Gragas19", "DA_Illaoi19": "Illaoi19",
        "DA_Jax19": "Jax19", "DA_Karthus19": "Karthus19", "DA_Lucian19": "Lucian19",
    },
    "c2b": {
        "DA_Lulu19": "Lulu19", "DA_Lux19": "Lux19", "DA_Nasus19": "Nasus19", "DA_Qiyana19": "Qiyana19",
        "DA_RenataGlasc19": "RenataGlasc19", "DA_Renekton19": "Renekton19", "DA_Samira19": "Samira19",
        "DA_Seraphine19_Indie": "Seraphine19", "DA_Tristana19": "Tristana19",
    },
    "c3a": {
        "DA_Amumu19": "Amumu19", "DA_Bard19": "Bard19", "DA_Braum19": "Braum19", "DA_Briar19": "Briar19",
        "DA_Draven19": "Draven19", "DA_Ekko19": "Ekko19", "DA_Evelynn19": "Evelynn19",
        "DA_Galio19": "Galio19",
    },
    "c3b": {
        "DA_KSante19": "KSante19", "DA_Kaisa19": "Kaisa19", "DA_Malzahar19": "Malzahar19",
        "DA_Senna19": "Senna19", "DA_Swain19": "Swain19", "DA_Syndra19": "Syndra19",
        "DA_Tibbers19": "Tibbers19", "DA_Viego19": "Viego19",
    },
    "c4a": {
        "DA_19_Ahri": "Ahri19", "DA_Alistar19": "Alistar19", "DA_Alune19": "Alune19",
        "DA_Aurora19": "Aurora19", "DA_Garen19": "Garen19", "DA_Graves19": "Graves19",
        "DA_Jhin19": "Jhin19", "DA_Jinx19": "Jinx19",
    },
    "c4b": {
        "DA_Kayle19": "Kayle19", "DA_Leona19": "Leona19", "DA_Locke19": "Locke19", "DA_Mel19": "Mel19",
        "DA_Shyvana19": "Shyvana19", "DA_Thresh19": "Thresh19", "DA_Vayne19": "Vayne19",
    },
    "c4c": {
        "DA_Wukong19": "Wukong19", "DA_Xayah19": "Xayah19", "DA_Yasuo19": "Yasuo19", "DA_Yone19": "Yone19",
        "DA_Yorick19": "Yorick19", "DA_Yuumi19": "Yuumi19", "DA_Zac19": "Zac19",
    },
    "c5a": {
        "DA_AkaliKDA19": "AkaliKDA19", "DA_Akali_TrueDamage19": "AkaliTrueDamage19",
        "DA_Aphelios19": "Aphelios19", "DA_DrMundo19": "DrMundo19", "DA_Gwen19": "Gwen19",
        "DA_Janna19": "Janna19", "DA_LeeSin19": "LeeSin19", "DA_MissFortune19": "MissFortune19",
        "DA_Mordekaiser19": "Mordekaiser19", "DA_Nidalee19": "Nidalee19",
    },
    "c5b": {
        "DA_Nunu19": "Nunu19", "DA_Pyke19": "Pyke19", "DA_Rell19": "Rell19", "DA_Taliyah19": "Taliyah19",
        "DA_Teemo19": "Teemo19", "DA_TwistedFate19": "TwistedFate19", "DA_Vi19": "Vi19",
        "DA_Vladimir19": "Vladimir19", "DA_Zeri19": "Zeri19",
    },
    "c7": {
        "DA_BaronNashor19": "BaronNashor19", "DA_Rakan19": "Rakan19", "DA_Smeech19": "Smeech19",
        "DA_Sona19": "Sona19",
    },
}
SLICE_DIR = os.path.join(tft.TFT_ENGINE_DIR, "src", "drivers", "set19")
# One build for every unit: a mana item, a damage item and a sustain item.
BUILD = ("DA_SpearOfShojin", "DA_InfinityEdge", "DA_Bloodthirster")


def shop_apis():
    return {u["apiName"] for u in tft.real_units(SNAP.raw)}


class TestRegistry(unittest.TestCase):
    def test_set18_registry_is_unchanged(self):
        self.assertEqual(list(ENGINE.SET_DRIVERS[18].items()), SET18_DRIVERS)
        self.assertEqual(len(SET18_DRIVERS), 65)
        # and it is still exactly the Set 18 shop roster
        snap18 = tft.load_snapshot(18, "18.1d")
        self.assertEqual(set(ENGINE.SET_DRIVERS[18]), set(snap18.units))

    def test_every_set19_shop_unit_has_a_registered_driver(self):
        self.assertEqual(set(ENGINE.SET_DRIVERS[19]), shop_apis())
        self.assertEqual(len(ENGINE.SET_DRIVERS[19]), 94)
        for unit in SNAP.units.values():
            with self.subTest(unit=unit["api"]):
                self.assertTrue(tft.has_driver(unit))
                self.assertEqual(tft.driver_name(unit), ENGINE.SET_DRIVERS[19][unit["api"]])
                self.assertIn(tft.driver_name(unit), ENGINE.NAMES)
        self.assertEqual({u["api"] for u in tft.modeled_units(SNAP)}, set(SNAP.units))

    def test_the_registry_is_the_union_of_the_sets(self):
        self.assertEqual(sorted(ENGINE.SET_DRIVERS), [18, 19])
        merged = {**ENGINE.SET_DRIVERS[18], **ENGINE.SET_DRIVERS[19]}
        self.assertEqual(dict(ENGINE.DRIVERS), merged)
        self.assertEqual(list(ENGINE.DRIVERS), list(ENGINE.SET_DRIVERS[18]) + list(ENGINE.SET_DRIVERS[19]))
        self.assertEqual(list(ENGINE.NAMES), ["Driver"] + list(ENGINE.DRIVERS.values()))

    def test_driver_names_are_unique_and_set19s_end_in_19(self):
        names = list(ENGINE.NAMES)
        self.assertEqual(len(names), len(set(names)))
        set18 = set(ENGINE.SET_DRIVERS[18].values())
        for api, name in ENGINE.SET_DRIVERS[19].items():
            with self.subTest(unit=api):
                self.assertRegex(name, r"^[A-Z][A-Za-z]*19$")
                self.assertNotIn(name, set18)

    def test_each_slice_file_holds_its_own_drivers_named_after_their_structs(self):
        self.assertEqual({api: name for units in SLICES.values() for api, name in units.items()},
                         dict(ENGINE.SET_DRIVERS[19]))
        files = sorted(f[:-3] for f in os.listdir(SLICE_DIR) if re.fullmatch(r"c\d[a-z]?\.rs", f))
        self.assertEqual(files, sorted(SLICES))
        for name, units in SLICES.items():
            with self.subTest(slice=name):
                with open(os.path.join(SLICE_DIR, name + ".rs")) as f:
                    text = f.read()
                impls = re.split(r"\bimpl Driver for (\w+) \{", text)[1:]
                structs = impls[0::2]
                self.assertEqual(sorted(structs), sorted(units.values()))
                for struct, body in zip(structs, impls[1::2]):
                    declared = re.search(r"const NAME: &'static str = \"(\w+)\";", body)
                    self.assertIsNotNone(declared, struct)
                    self.assertEqual(declared.group(1), struct)
                    self.assertRegex(text, rf"pub struct {struct}\b")

    def test_every_registered_name_dispatches(self):
        # `driver=` runs the fight on the named driver: a name the dispatch
        # does not know is a ValueError. Each driver runs on its own unit's
        # kit: a real driver reads its own rows, which another kit lacks.
        for api, name in ENGINE.SET_DRIVERS[19].items():
            with self.subTest(driver=name):
                tft.simulate(SNAP, SNAP.units[api], 1, [], "clump", [], DUMMY, 1.0, driver=name)
        ashe = SNAP.unit("Ashe")
        with self.assertRaisesRegex(ValueError, "no driver named"):
            tft.simulate(SNAP, ashe, 1, [], "clump", [], DUMMY, 1.0, driver="NoSuchDriver19")

    def test_the_stub_markers_name_what_is_left(self):
        marked = 0
        for name in SLICES:
            with open(os.path.join(SLICE_DIR, name + ".rs")) as f:
                marked += sum("STUB(set19)" in line for line in f)
        stubs = h.stub_units()
        self.assertEqual(len(stubs), marked)
        self.assertLessEqual(stubs, set(ENGINE.SET_DRIVERS[19]))

    def test_every_extra_kit_a_driver_declares_exists(self):
        for driver, keys in ENGINE.DRIVER_EXTRAS.items():
            for key in keys:
                with self.subTest(driver=driver, key=key):
                    snap = SNAP if driver in ENGINE.SET_DRIVERS[19].values() else tft.load_snapshot(18)
                    snap.kit_source(key)


class TestEveryUnitFights(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.item_fx = tft.load_item_effects(19)
        cls.trait_fx = tft.load_trait_effects(19)
        cls.damage_board = tft.dummies_for(SNAP)
        cls.tank_boards = {key: tft.dummies_for(SNAP, threat=key) for key in tft.TANK_THREATS}

    def fight(self, unit, star, geometry, items, threat="mixed"):
        board = self.tank_boards[threat] if unit["objective"] == "tank" else self.damage_board
        return tft.simulate(SNAP, unit, star, list(items), geometry, [], board, None,
                            self.item_fx, self.trait_fx)

    def test_every_unit_fights_at_every_legal_star_in_both_geometries(self):
        self.assertEqual(len(SNAP.units), 94, "a shop unit has no stats: see the load warnings")
        fights = 0
        for unit in SNAP.units.values():
            for star in tft.unit_stars(unit):
                for geometry in tft.GEOMETRIES:
                    for items in ((), BUILD):
                        with self.subTest(unit=unit["api"], star=star, geometry=geometry, items=items):
                            sheet, res = self.fight(unit, star, geometry, items)
                            fights += 1
                            self.assertGreater(res["t"], 0.0)
                            self.assertEqual(sheet["objective"], unit["objective"])
                            if unit["stats"]["ad"] > 0:
                                # a stub attacks; a real driver only adds to it
                                self.assertGreater(res["attacks"], 0)
                                self.assertGreater(res["total"], 0.0)
                            if unit["objective"] in tft.PRESSURED:
                                self.assertGreater(res["aliveTime"], 0.0)
                                self.assertGreater(res["absorbed"], 0.0)
        self.assertGreaterEqual(fights, 94 * 2 * 2 * 2)

    def test_tanks_fight_every_threat_profile(self):
        tanks = [u for u in SNAP.units.values() if u["objective"] == "tank"]
        self.assertGreater(len(tanks), 20)
        for unit in tanks:
            for threat in tft.TANK_THREATS:
                with self.subTest(unit=unit["api"], threat=threat):
                    _, res = self.fight(unit, 2, "clump", BUILD, threat)
                    self.assertGreater(res["aliveTime"], 0.0)
                    self.assertGreater(res["absorbed"], 0.0)

    def test_every_unit_has_its_cells_and_enumerates_a_small_pool(self):
        paths = tft.cell_paths(SNAP)
        self.assertEqual(len(paths), sum(len(tft.unit_scenarios(u)) for u in SNAP.units.values()))
        self.assertEqual(len(set(paths.values())), len(paths))
        pool = ["DA_InfinityEdge", "DA_SpearOfShojin", "DA_Bloodthirster", "DA_WarmogsArmor"]
        for name in ("Ahri", "akalikda", "Kennen", "Smeech", "Baron Nashor"):
            unit = SNAP.unit(name)
            board = self.tank_boards["mixed"] if unit["objective"] == "tank" else self.damage_board
            with self.subTest(unit=unit["api"]):
                rows, count = tft.enumerate_builds(SNAP, unit, 2, "clump", [], board, pool, top=5, workers=2,
                                                   item_fx=self.item_fx, trait_fx=self.trait_fx)
                self.assertEqual(count, 20)   # multisets of three from four items
                self.assertEqual(len(rows), 5)


class TestCostsAndStars(unittest.TestCase):
    def test_the_set_has_six_costs_and_seven_costs_stop_at_two_stars(self):
        costs = {}
        for unit in SNAP.units.values():
            costs.setdefault(unit["cost"], []).append(unit)
        self.assertEqual(sorted(costs), [1, 2, 3, 4, 5, 7])
        self.assertEqual({u["name"] for u in costs[7]}, {"Baron Nashor", "Rakan", "Smeech", "Sona"})
        for cost, units in costs.items():
            expected = (1, 2, 3) if cost <= 3 else (1, 2)
            for unit in units:
                with self.subTest(unit=unit["api"]):
                    self.assertEqual(tft.unit_stars(unit), expected)
                    stars = {sc["star"] for sc in tft.unit_scenarios(unit).values()}
                    self.assertEqual(stars, set(expected))
        self.assertEqual(tft.STARS_BY_COST[7], (1, 2))


class TestResources(unittest.TestCase):
    NOT_MANA = {"DA_Gnar19": "Ammo", "DA_Jhin19": "Ammo", "DA_Kennen19": "None", "DA_Olaf19": "None",
                "DA_Smeech19": "Time"}

    def test_the_snapshot_names_each_units_resource(self):
        found = {api: u["resource"] for api, u in SNAP.units.items() if u["resource"] != "Mana"}
        self.assertEqual(found, self.NOT_MANA)
        for api, resource in self.NOT_MANA.items():
            self.assertEqual(spec_for(api)["unit"]["resource"], resource)
        self.assertEqual(spec_for("Ahri")["unit"]["resource"], "Mana")
        manaless = {api for api, u in SNAP.units.items() if "Role.Manaless" in u["roleTags"]}
        self.assertEqual(manaless, {"DA_Kennen19", "DA_Olaf19"})

    # every mana source at once: per attack, regeneration, the multiplier
    MANA_ITEMS = ("Spear of Shojin", "Blue Buff", "Adaptive Helm")

    def test_a_unit_without_a_mana_bar_never_gains_mana(self):
        for api in self.NOT_MANA:
            unit = SNAP.units[api]
            for build in ((), self.MANA_ITEMS):
                with self.subTest(unit=api, items=build):
                    sheet, res = h.run(api, items=build, driver="Driver", dummy=h.uniform_board(),
                                       duration=10.0, pressure=False)
                    self.assertEqual(sheet["manaMax"], 0.0)
                    # what the data starts the bar at is still there (Jhin
                    # opens on 4 of 4) and nothing was ever added to it
                    start = min(unit["stats"]["initialMana"], unit["stats"]["mana"])
                    self.assertEqual(res["probe"]["mana"], start)
                    # the data's own numbers for the bar stay readable to the driver
                    self.assertEqual(kit(api)["stats"]["mana"], unit["stats"]["mana"])
                    self.assertEqual(kit(api)["stats"]["initialMana"], unit["stats"]["initialMana"])

    def test_ammo_and_manaless_units_cast_only_if_their_driver_says_so(self):
        for api, resource in self.NOT_MANA.items():
            if resource == "Time":
                continue
            for build in ((), self.MANA_ITEMS):
                with self.subTest(unit=api, items=build):
                    _, res = h.run(api, items=build, driver="Driver", dummy=h.uniform_board(),
                                   duration=10.0, pressure=False)
                    self.assertEqual(res["casts"], 0)
                    self.assertEqual(h.events(res, "cast"), [])

    def test_a_time_bar_casts_by_the_clock_whatever_the_items(self):
        # Smeech: "Every 4 seconds, cast", on a bar of 4 filling 1 a second.
        smeech = kit("Smeech")
        self.assertEqual(smeech["stats"]["mana"], 4)
        self.assertEqual((smeech["rows"]["ResourcePerSecond"], smeech["rows"]["PassiveDuration"]), (1.0, 4.0))
        for build in ((), self.MANA_ITEMS):
            with self.subTest(items=build):
                _, res = h.run("Smeech", items=build, driver="Driver", dummy=h.uniform_board(),
                               duration=10.0, pressure=False)
                self.assertEqual(res["castTimes"], [4.0, 8.0])
        # the cast window of his timeline does not push the next cast back
        _, res = h.run("Smeech", driver="Driver", dummy=h.uniform_board(), duration=10.0,
                       pressure=False, timed=True)
        self.assertEqual(res["castTimes"], [4.0, 8.0])

    def test_a_mana_unit_still_fills_its_bar(self):
        sheet, res = h.run("Ashe", driver="Driver", dummy=h.uniform_board(), duration=10.0)
        self.assertEqual(sheet["manaMax"], SNAP.unit("Ashe")["stats"]["mana"])
        self.assertGreater(res["casts"], 0)

    def test_a_mana_specialist_gets_no_mana_from_the_engine(self):
        # "Specialists generate resources in a unique way": a Mana-resource
        # Specialist has a bar, and only its driver (or an item) feeds it.
        unit = SNAP.unit("Nunu")
        self.assertEqual((unit["kind"], unit["resource"]), ("Specialist", "Mana"))
        sheet, res = h.run("Nunu", driver="Driver", dummy=h.uniform_board(), duration=10.0, pressure=False)
        self.assertEqual(sheet["manaMax"], unit["stats"]["mana"])
        self.assertEqual(res["casts"], 0)

    def test_dummy_mana_medians_come_from_mana_units_only(self):
        board = tft.dummies_for(SNAP)
        for group, kinds in (("tank", ("Tank",)), ("other", ("Assassin", "Fighter", "Marksman", "Caster"))):
            casters = [u for u in SNAP.units.values()
                       if u["kind"] in kinds and u["resource"] == "Mana" and u["stats"]["mana"] > 0]
            import statistics
            self.assertEqual(board[group]["manaMax"], statistics.median(u["stats"]["mana"] for u in casters))


class TestHybridRole(unittest.TestCase):
    def test_gnar_is_the_hybrid_and_counts_half_physical(self):
        hybrids = [u for u in SNAP.units.values() if u["hybrid"]]
        self.assertEqual([u["api"] for u in hybrids], ["DA_Gnar19"])
        gnar = hybrids[0]
        self.assertFalse(gnar["attack"])
        self.assertEqual(gnar["roleName"], "Hybrid Specialist")
        self.assertEqual((gnar["kind"], gnar["objective"]), ("Specialist", "carry"))
        others = [u for u in SNAP.units.values() if u["kind"] != "Tank"]
        attack = sum(1 for u in others if u["attack"])
        self.assertEqual(tft.dummies_for(SNAP)["other"]["physicalShare"],
                         round((attack + 0.5) / len(others), 2))

    def test_set18_has_no_hybrid_so_its_dummies_are_what_they_were(self):
        snap18 = tft.load_snapshot(18, "18.1d")
        self.assertFalse(any(u["hybrid"] for u in snap18.units.values()))
        others = [u for u in snap18.units.values() if u["kind"] != "Tank"]
        self.assertEqual(tft.dummies_for(snap18)["other"]["physicalShare"],
                         round(sum(1 for u in others if u["attack"]) / len(others), 2))


class TestNamesAndSlugs(unittest.TestCase):
    def test_slugs_are_unique_and_url_safe(self):
        slugs = [tft.unit_slug(u) for u in SNAP.units.values()]
        self.assertEqual(len(slugs), len(set(slugs)))
        for slug in slugs:
            self.assertRegex(slug, r"^[a-z0-9]+$")
        self.assertEqual(sorted(slug for slug in slugs if slug.startswith("akali")),
                         ["akalikda", "akalitruedamage"])
        self.assertEqual(tft.unit_slug(SNAP.units["DA_Seraphine19_Indie"]), "seraphine")
        self.assertEqual(tft.unit_slug(SNAP.units["DA_19_Ahri"]), "ahri")
        self.assertEqual(tft.unit_slug(SNAP.units["DA_Nunu19"]), "nunuwillump")
        self.assertEqual(tft.unit_slug(SNAP.units["DA_KSante19"]), "ksante")

    def test_slugs_do_not_depend_on_which_units_loaded(self):
        slugs = tft.unit_slugs(tft.real_units(SNAP.raw), 19)
        self.assertEqual({api: u["slug"] for api, u in SNAP.units.items()}, slugs)

    def test_set18_slugs_are_the_display_names_as_before(self):
        snap18 = tft.load_snapshot(18, "18.1d")
        for unit in snap18.units.values():
            self.assertEqual(tft.unit_slug(unit), re.sub(r"[^a-z0-9]", "", unit["name"].lower()))

    def test_a_unit_is_found_by_name_slug_api_or_champion_part(self):
        cases = {"Ahri": "DA_19_Ahri", "ahri": "DA_19_Ahri", "DA_19_Ahri": "DA_19_Ahri",
                 "da_19_ahri": "DA_19_Ahri", "Elise": "DA_Elise19", "elise19": "DA_Elise19",
                 "akalikda": "DA_AkaliKDA19", "AkaliKDA": "DA_AkaliKDA19",
                 "Akali_TrueDamage": "DA_Akali_TrueDamage19", "akalitruedamage": "DA_Akali_TrueDamage19",
                 "Dr. Mundo": "DA_DrMundo19", "drmundo": "DA_DrMundo19", "Kai'Sa": "DA_Kaisa19",
                 "kaisa": "DA_Kaisa19", "K'Sante": "DA_KSante19", "Nunu": "DA_Nunu19",
                 "Nunu & Willump": "DA_Nunu19", "Renata Glasc": "DA_RenataGlasc19",
                 "renataglasc": "DA_RenataGlasc19", "Seraphine": "DA_Seraphine19_Indie",
                 "Twisted Fate": "DA_TwistedFate19", "Baron Nashor": "DA_BaronNashor19"}
        for key, api in cases.items():
            with self.subTest(key=key):
                self.assertEqual(SNAP.unit(key)["api"], api)

    def test_a_shared_display_name_is_an_error_that_lists_the_units(self):
        with self.assertRaises(KeyError) as raised:
            SNAP.unit("Akali")
        message = str(raised.exception)
        self.assertIn("DA_AkaliKDA19 (akalikda)", message)
        self.assertIn("DA_Akali_TrueDamage19 (akalitruedamage)", message)
        with self.assertRaisesRegex(KeyError, "no unit 'Teemoo'"):
            SNAP.unit("Teemoo")

    def test_api_core_strips_every_way_riot_spelled_the_set(self):
        for api, set_no, core in (("TFT18_Ahri", 18, "Ahri"), ("TFT18_Lux_Base", 18, "Lux_Base"),
                                  ("DA_Elise19", 19, "Elise"), ("DA_19_Ahri", 19, "Ahri"),
                                  ("DA_Akali_TrueDamage19", 19, "Akali_TrueDamage"),
                                  ("DA_Seraphine19_Indie", 19, "Seraphine_Indie"),
                                  ("TFT19_Nidalee_Cougar", 19, "Nidalee_Cougar"),
                                  ("TFT_Shyvana19", 19, "Shyvana")):
            self.assertEqual(tft.api_core(api, set_no), core)


class TestUniqueTraitRows(unittest.TestCase):
    def test_amumus_trait_rows_follow_his_star(self):
        # "Amumu gains 25/40/55 Armor and Magic Resist if he starts combat
        # with no adjacent allies": the trait's row, by star.
        for star, value in ((1, 25.0), (2, 40.0), (3, 55.0)):
            rows = kit("Amumu", star)["rows"]
            self.assertEqual(rows["Unique.BonusArmorMR"], value)
            self.assertEqual([rows[f"Unique.BonusArmorMR@{c}"] for c in (1, 2, 3)], [25.0, 40.0, 55.0])

    def test_rows_only_the_trait_carries_reach_the_driver(self):
        # Nunu's Disco, Teemo's Hype Man and Dr. Mundo's Record Mogul have
        # tables of their own, not their champion's.
        nunu = kit("Nunu")["rows"]
        self.assertNotIn("CastRequirement", nunu)
        self.assertEqual(nunu["Unique.CastRequirement"], 6.0)
        self.assertEqual(nunu["Unique.PercentAttackSpeed"], 1.25)
        self.assertEqual(nunu["Unique.PercentHealthPerSecond"], 0.008)
        self.assertEqual(nunu["Unique.CastRequirement@0"], 6.0)
        teemo = kit("Teemo")["rows"]
        self.assertEqual(teemo["Unique.DamageDealtPerHype"], 2500.0)
        mundo = kit("Dr. Mundo")["rows"]
        self.assertEqual((mundo["Unique.PermanentHealth"], mundo["Unique.HeadlinerDA"]), (25.0, 0.05))

    def test_rows_only_the_tooltip_references_are_included(self):
        # Rakan's clone rows exist in the trait's curveValues alone.
        for star, clones in ((1, 2.0), (2, 2.0)):
            rows = kit("Rakan", star)["rows"]
            self.assertEqual(rows["Unique.NumClones"], clones)
            self.assertEqual(rows["Unique.CloneHealthMulitiplier"], 0.5)
            self.assertEqual(rows["Unique.CloneDamageMultiplier"], 0.3)
        self.assertEqual(kit("Rakan")["rows"]["Unique.NumClones@3"], 9.0)

    def test_every_unique_trait_row_is_there_for_every_holder(self):
        holders = set()
        for unit in SNAP.units.values():
            unique = [SNAP.traits[api] for api in unit["traitApis"]
                      if api in SNAP.traits and SNAP.traits[api]["type"] == "unique"]
            for star in tft.unit_stars(unit):
                rows = kit(unit["api"], star)["rows"]
                if not unique:
                    self.assertFalse([name for name in rows if name.startswith("Unique.")], unit["api"])
                    continue
                trait = unique[0]
                table = {**trait["values"], **trait["curve"]}
                for name, row in table.items():
                    with self.subTest(unit=unit["api"], star=star, row=name):
                        self.assertEqual(rows[f"Unique.{name}"], float(tft.curve_at(row, star)))
            if unique:
                holders.add(unit["api"])
        # nineteen shop units carry one (Seraphine's two later forms are not
        # shop units): everyone a unique trait lists
        listed = {api for t in SNAP.traits.values() if t["type"] == "unique" for api in t["units"]}
        self.assertEqual(holders, listed)
        self.assertEqual(len(holders), 19)

    def test_a_unit_row_of_the_same_name_is_untouched(self):
        # Amumu's table is his trait's table too: both names read the same.
        rows = kit("Amumu", 2)["rows"]
        self.assertEqual(rows["StunDuration"], rows["Unique.StunDuration"])
        self.assertEqual(rows["StunDuration"], 1.5)


class TestExtraKits(unittest.TestCase):
    def test_kit_source_finds_units_forms_summons_and_extra_abilities(self):
        for key in ("TFT19_Elise", "TFT19_Nidalee_Cougar", "TFT19_Seraphine", "TFT_Shyvana19",
                    "DA_19_Pentakill_Ghoul", "TFT19_BaronNashor_Drum", "DA_BaronNashor19_Trumpet",
                    "TFT19_Demonvision_InfernalIdol", "DA_Tibbers19", "Meep"):
            with self.subTest(key=key):
                unit, variant = SNAP.kit_source(key)
                self.assertEqual((unit["api"], variant), (key, None))
        for key, owner in (("DA_Elise19_Spider", "TFT19_Elise"), ("DA_Rell19_3StarHorse", "DA_Rell19"),
                           ("DA_Sona19_KDA", "DA_Sona19"), ("DA_SeraphineSuperstar19", "TFT19_Seraphine"),
                           ("DA_Akali_TrueDamage19_3StarCopy", "DA_Akali_TrueDamage19"),
                           ("DA_Pentakill19_Ghoul_Moshpit", "DA_19_Pentakill_Ghoul")):
            with self.subTest(key=key):
                unit, variant = SNAP.kit_source(key)
                self.assertEqual((unit["api"], variant), (owner, key))
        with self.assertRaisesRegex(KeyError, "no unit or extra ability"):
            SNAP.kit_source("TFT19_NoSuchThing")

    # The plain driver stands in for one that declares kits: what a real
    # Set 19 driver declares is its slice's business and changes over time.
    def spec_with(self, name, keys, star=2):
        with mock.patch.dict(ENGINE.DRIVER_EXTRAS, {"Driver": list(keys)}):
            return tft.cell_spec(SNAP, SNAP.unit(name), star, "clump", [], DUMMY, driver="Driver")

    def test_a_drivers_declared_kits_arrive_resolved_at_the_fights_star(self):
        spec = self.spec_with("Elise", ["TFT19_Elise", "DA_Elise19_Spider"])
        kits = spec["unit"]["extraKits"]
        self.assertEqual(sorted(kits), ["DA_Elise19_Spider", "TFT19_Elise"])
        form = kits["TFT19_Elise"]
        # the transformed unit's own stat line, star-scaled like any unit
        self.assertEqual(form["stats"]["as"], 0.7)
        self.assertEqual(form["baseAd"], 40 * 1.5)
        self.assertEqual(form["hpStar"], 700 * 1.8)
        self.assertEqual(sorted(form["calcs"]), ["MagicDamageCalc1", "MagicDamageCalc2"])
        # the extra ability laid over its owner: its stats, rows and calcs
        spider = kits["DA_Elise19_Spider"]
        self.assertEqual(spider["stats"]["as"], 0.6)
        self.assertEqual(spider["stats"]["mana"], 100)
        self.assertEqual(spider["baseAd"], 50 * 1.5)
        self.assertIn("HealthCalc2", spider["calcs"])
        self.assertGreaterEqual(set(spider["rows"]), set(form["rows"]))
        # the engine takes the spec as it is, and folds a calc of such a kit
        _, res = ENGINE.simulate(spec, False)
        self.assertGreater(res["total"], 0.0)
        self.assertEqual(ENGINE.calc_value(form, "MagicDamageCalc1", 60.0, 100.0, 1260.0, 40.0, 40.0, 60.0), 375.0)
        # one star down the same keys resolve to the one-star numbers
        one = self.spec_with("Elise", ["TFT19_Elise"], star=1)["unit"]["extraKits"]["TFT19_Elise"]
        self.assertEqual((one["baseAd"], one["hpStar"]), (40.0, 700.0))

    def test_nothing_is_sent_for_a_driver_that_declared_nothing(self):
        for unit in SNAP.units.values():
            driver = tft.driver_name(unit)
            declared = sorted(ENGINE.DRIVER_EXTRAS.get(driver, ()))
            spec = tft.cell_spec(SNAP, unit, 2, "clump", [], DUMMY)
            self.assertEqual(sorted(spec["unit"]["extraKits"]), declared, unit["api"])

    def test_an_extra_kit_carries_its_own_units_unique_rows(self):
        spec = self.spec_with("Seraphine", ["TFT19_Seraphine"])
        rows = spec["unit"]["extraKits"]["TFT19_Seraphine"]["rows"]
        self.assertEqual(rows["Unique.RisingStarExtraNotes"], rows["RisingStarExtraNotes"])

    def test_a_shop_unit_can_be_another_drivers_extra_kit(self):
        spec = self.spec_with("Annie", ["DA_Tibbers19"])
        tibbers = spec["unit"]["extraKits"]["DA_Tibbers19"]
        self.assertEqual(tibbers["stats"]["armor"], SNAP.units["DA_Tibbers19"]["stats"]["armor"])
        self.assertEqual(tibbers["hpStar"], SNAP.units["DA_Tibbers19"]["stats"]["hp"] * 1.8)

    def test_a_key_the_snapshot_lacks_fails_when_the_spec_is_built(self):
        with self.assertRaisesRegex(ValueError, "driver Driver declares the extra kit 'TFT19_Elis'"):
            self.spec_with("Elise", ["TFT19_Elis"])


class TestCalcFolding(unittest.TestCase):
    def test_a_scaling_the_engine_does_not_compute_is_the_drivers_to_supply(self):
        # Jinx's GenericCalc2 is her attack speed times one.
        terms = kit("Jinx")["calcs"]["GenericCalc2"]["terms"]
        self.assertEqual([(t["scaling"], t["coef"]) for t in terms], [("AttackSpeed", 1.0)])
        self.assertEqual(calc("Jinx", "GenericCalc2"), 0.0)
        self.assertEqual(calc("Jinx", "GenericCalc2", runtime={"AttackSpeed": 1.5}), 1.5)

    def test_post_add_is_added_after_the_coefficient(self):
        # Nunu's size multiplier: 0.3 a stack, plus one.
        term, = kit("Nunu")["calcs"]["MagicDamageCalc2"]["terms"]
        self.assertEqual((term["coef"], term["scaling"], term["postAdd"]), (0.3, "Stack", 1.0))
        self.assertEqual(calc("Nunu", "MagicDamageCalc2"), 1.0)
        self.assertEqual(calc("Nunu", "MagicDamageCalc2", runtime={"Stack": 2.0}), 0.3 * 2.0 + 1.0)
        # and the damage that multiplies by it: 180 at 2 stars and 100 AP
        self.assertEqual(calc("Nunu", "MagicDamageCalc1"), 180.0)
        self.assertEqual(calc("Nunu", "MagicDamageCalc1", runtime={"Stack": 2.0}), 180.0 * 1.6)

    def test_a_tooltip_number_folds_from_the_data(self):
        # Seraphine's stream of notes: 550/825/1240 per 100 ability power.
        for star, value in ((1, 550.0), (2, 825.0), (3, 1240.0)):
            self.assertEqual(calc("Seraphine", "MagicDamageCalc1", star), value)
        self.assertEqual(calc("Seraphine", "MagicDamageCalc1", 2, ap=150.0), 825.0 * 1.5)


class TestHandFiles(unittest.TestCase):
    def test_the_item_pool_resolves_for_every_role(self):
        item_fx = tft.load_item_effects(19)
        pool = tft.pool_items(SNAP, item_fx)
        self.assertGreater(len(pool), 30)
        for name in ("Ahri", "Leona", "Jinx", "Kayn", "Smeech"):
            unit = SNAP.unit(name)
            for api in pool:
                with self.subTest(unit=name, item=api):
                    tft.item_spec(SNAP, api, item_fx, unit)
        for api in list(item_fx["items"]) + list(item_fx["excluded"]):
            self.assertIn(api, SNAP.items)

    def test_adaptive_helms_mana_row_changed_convention(self):
        # 1.15 in Set 18, 0.15 in 19.1: the engine wants the factor either way
        helm = tft.item_spec(SNAP, "DA_AdaptiveHelm", tft.load_item_effects(19), SNAP.unit("Ahri"))
        self.assertEqual(helm["manaMult"], 1.15)
        snap18 = tft.load_snapshot(18, "18.4b")
        helm18 = tft.item_spec(snap18, "DA_AdaptiveHelm", tft.load_item_effects(18), snap18.unit("Ahri"))
        self.assertEqual(helm18["manaMult"], 1.15)

    def test_trait_effects_and_kits_only_name_what_the_snapshot_has(self):
        for api in tft.load_trait_effects(19):
            if not api.startswith("_"):
                self.assertIn(api, SNAP.traits)
        kits = tft.load_kits(19)
        known = set(SNAP.units) | set(SNAP.extras) | {key for group in (SNAP.units, SNAP.extras)
                                                      for u in group.values() for key in u["variants"]}
        for api in kits.get("units", {}):
            self.assertIn(api, known)

    def test_a_set_with_no_hand_files_has_empty_tables(self):
        with tempfile.TemporaryDirectory() as root, mock.patch.object(tft, "TFT_DATA_DIR", root):
            self.assertEqual(tft.load_item_effects(42), {})
            self.assertEqual(tft.load_trait_effects(42), {})
            self.assertEqual(tft.load_kits(42), {})
            self.assertEqual(tft.load_cast_timing(42), {})
            self.assertEqual(tft.kit_files(42), [])

    def test_a_fight_needs_none_of_them(self):
        unit = SNAP.unit("Ashe")
        spec = tft.cell_spec(SNAP, unit, 2, "clump", [], DUMMY, item_fx={}, trait_fx={},
                             cast_timing={}, kit_hand={}, items=["DA_InfinityEdge"])
        self.assertIsNone(spec["unit"]["timing"])
        _, res = ENGINE.simulate(spec, False)
        self.assertGreater(res["total"], 0.0)

    def test_kit_fragments_merge_with_kits_json(self):
        with tempfile.TemporaryDirectory() as root, mock.patch.object(tft, "TFT_DATA_DIR", root):
            base = os.path.join(root, "set42")
            os.makedirs(os.path.join(base, "kits.d"))

            def write(relative, content):
                with open(os.path.join(base, relative), "w") as f:
                    json.dump(content, f)

            write("kits.json", {"_comment": "base", "units": {"A": {"note": "from kits.json"}}})
            write("kits.d/c1a.json", {"units": {"B": {"note": "slice a", "radii": {
                "BlastHexRadius": {"shape": "radius", "hexes": 2, "source": "tooltip", "evidence": "..."}}}}})
            write("kits.d/c1b.json", {"units": {"C": {"note": "slice b"}}})
            kits = tft.load_kits(42)
            self.assertEqual(kits["_comment"], "base")
            self.assertEqual(sorted(kits["units"]), ["A", "B", "C"])
            self.assertEqual([os.path.basename(p) for p in tft.kit_files(42)],
                             ["kits.json", "c1a.json", "c1b.json"])
            # a tooltip radius in a fragment becomes a kit row like any other
            self.assertEqual(tft.ability_radius_rows({"api": "B"}, kits), {"BlastHexRadius": 2.0})
            # fragments alone are enough
            os.remove(os.path.join(base, "kits.json"))
            self.assertEqual(sorted(tft.load_kits(42)["units"]), ["B", "C"])
            # one unit, one file
            write("kits.d/c1c.json", {"units": {"C": {"note": "again"}}})
            with self.assertRaisesRegex(ValueError, "C has a kit entry in both"):
                tft.load_kits(42)

    def test_a_kit_fragment_changes_the_cell_cache_key(self):
        with tempfile.TemporaryDirectory() as root:
            fragment = os.path.join(root, "kits.d", "c1a.json")
            os.makedirs(os.path.dirname(fragment))
            with open(fragment, "w") as f:
                json.dump({"units": {"DA_Elise19": {"note": "x"}}}, f)
            real = tft.kit_files
            before = tft.cell_paths(SNAP)
            with mock.patch.object(tft, "kit_files", lambda set_no: real(set_no) + [fragment]):
                after = tft.cell_paths(SNAP)
        self.assertEqual(set(before), set(after))
        self.assertTrue(all(before[key] != after[key] for key in before))


class TestTankBenchmark(unittest.TestCase):
    def test_set19_names_two_reference_carries_that_exist(self):
        # Provisional picks, to Set 18's description: a 4-cost Attack
        # Marksman and a 4-cost Magic Caster in Set 18's two item sets. A
        # confirmed pair that differs changes this test with it.
        references = tft.TANK_REFERENCE_CARRIES[19]
        self.assertEqual(len(references), 2)
        roles = []
        for name, items in references:
            unit = SNAP.unit(name)
            roles.append((unit["cost"], unit["roleName"]))
            for api in items:
                self.assertIn(api, SNAP.items)
        self.assertEqual(roles, [(4, "Attack Marksman"), (4, "Magic Caster")])
        self.assertEqual([items for _, items in references], [items for _, items in tft.TANK_REFERENCE_CARRIES[18]])

    def test_the_backline_budget_is_the_reference_carries_measured_damage(self):
        profile = tft.tank_threats(SNAP)[0]
        self.assertEqual([r["api"] for r in profile["referenceCarries"]], ["DA_Jinx19", "DA_19_Ahri"])
        for reference in profile["referenceCarries"]:
            self.assertGreater(reference["dps"], 0.0)
        self.assertAlmostEqual(profile["backlineDps"], sum(r["dps"] for r in profile["referenceCarries"]))

    def test_a_set_without_reference_carries_says_so(self):
        with mock.patch.dict(tft.TANK_REFERENCE_CARRIES, clear=True):
            with self.assertRaisesRegex(ValueError, "no tank reference carries"):
                tft.tank_threats(SNAP)

    def test_the_default_set_is_19(self):
        self.assertEqual(tft.DEFAULT_SET, 19)


if __name__ == "__main__":
    unittest.main()
