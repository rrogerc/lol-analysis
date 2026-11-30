"""Trait Flex for Set 19: the combat-free catalog, shop model, lobby statistics
guard and Team Planner export, plus pins that keep Set 18 byte for byte."""

from argparse import Namespace
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tft import early as tft_early, flex as tft_flex, sim as tft, site as tft_site


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


# sha256 of each Set 18 catalog without `revision`, taken before any Set 19
# change. `revision` hashes flex.py's own bytes, so it moves with every edit;
# everything else must not.
SET18_CATALOGS = {
    "18.1": "faa66e1f10ee277ef52399f7c1d2ca433e56bdc01ca224546f81b1e048890f8d",
    "18.1d": "39ba8c77f047afb3a2986639e36e28f9b0716a6a90043aeee689bd9aa888c5cc",
    "18.2": "0a8152a0a6e0fc30a074d20e5c99635c04323237ae97c1c97eab0d300d9323b1",
    "18.2b": "b51870a24be46d9dc5fc121f831c17a44178808441f425f09a793f4035981458",
    "18.3": "a6ec9a6c67372082ffb6361990bf082570d0d4e50853a885aa2ce91a4304e2d7",
    "18.4b": "321293133ad49d6521d0e47d637b2aa433f95a6cec8ba05be6239003359c5e65",
}
SET18_PLANNER = "3c21f39e871871054875d7b254e4bdb545b906b184fe19d104b9d59f12b05ca5"


class TestSet18Unchanged(unittest.TestCase):
    def test_every_set18_catalog_is_byte_for_byte_unchanged(self):
        for patch, expected in SET18_CATALOGS.items():
            snap = tft.load_snapshot(18, patch)
            with self.subTest(patch=patch):
                catalog = tft_flex.catalog(snap)
                body = {k: v for k, v in catalog.items() if k != "revision"}
                if not snap.communitydragon:
                    # 18.1 has no Community Dragon export, so its icons were all
                    # None and now take the MetaTFT fallback (tft.sim's rule);
                    # nothing else may move.
                    for row, kind in [*((unit, "champions") for unit in body["units"]),
                                      *((trait, "traits") for trait in body["traits"])]:
                        self.assertEqual(row["icon"], f"https://cdn.metatft.com/file/metatft/{kind}/{row['api'].lower()}.png")
                    body = dict(body, units=[dict(unit, icon=None) for unit in body["units"]],
                                traits=[dict(trait, icon=None) for trait in body["traits"]])
                self.assertEqual(_digest(body), expected)

    def test_set18_team_planner_payload_is_unchanged(self):
        for patch_name in SET18_CATALOGS:
            with self.subTest(patch=patch_name):
                self.assertEqual(_digest(tft_site._team_planner(tft.load_snapshot(18, patch_name))), SET18_PLANNER)

    def test_set18_trait_rules_keep_every_trait_scored_and_counted_by_units(self):
        snap = tft.load_snapshot(18, "18.4b")
        rules = tft_flex.trait_rules(snap)
        self.assertTrue(all(rule["scored"] and rule["count"] == "units" and not rule["questLevels"]
                            for rule in rules.values()))
        # Set 18's prismatic tiers are reached by counting, so they stay breakpoints.
        self.assertEqual(rules["DA_18_Blossom"]["levels"], [3, 5, 7, 9, 11])


class TestSet19Catalog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snap = tft.load_snapshot(19, "19.1")
        cls.catalog = tft_flex.catalog(cls.snap)
        cls.units = {unit["slug"]: unit for unit in cls.catalog["units"]}
        cls.traits = {trait["name"]: trait for trait in cls.catalog["traits"]}

    def test_catalog_covers_the_roster_without_combat_or_item_models(self):
        with patch.object(tft, "engine", side_effect=AssertionError("combat")), \
                patch.object(tft, "has_driver", side_effect=AssertionError("combat support")), \
                patch.object(tft, "load_item_effects", side_effect=AssertionError("items")), \
                patch.object(tft, "load_trait_effects", side_effect=AssertionError("trait effects")):
            result = tft_flex.catalog(self.snap)
        self.assertEqual(len(result["units"]), 94)
        self.assertEqual({unit["api"] for unit in result["units"]}, set(self.snap.units))
        self.assertEqual(len({unit["slug"] for unit in result["units"]}), 94, "Every unit has its own slug")
        self.assertEqual(self.units["akalikda"]["api"], "DA_AkaliKDA19")
        self.assertEqual(self.units["akalitruedamage"]["api"], "DA_Akali_TrueDamage19")
        self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)
        self.assertEqual(result, self.catalog, "The catalog is deterministic")

    def test_seven_costs_roll_in_tier_five_and_baron_takes_two_slots(self):
        sevens = {slug: unit for slug, unit in self.units.items() if unit["cost"] == 7}
        self.assertEqual(set(sevens), {"baronnashor", "rakan", "smeech", "sona"})
        for slug, unit in sevens.items():
            with self.subTest(unit=slug):
                self.assertEqual(unit["tier"], 5)
                self.assertTrue(unit["locked"])
                self.assertEqual(unit["slotCost"], 2 if slug == "baronnashor" else 1)
        self.assertTrue(all("tier" not in unit for unit in self.units.values() if unit["cost"] <= 5),
                        "A unit that rolls at its own cost carries no tier field")
        self.assertEqual(tft_flex.unit_slots("DA_BaronNashor19"), 2)
        self.assertEqual(tft_flex.unit_slots("TFT18_ElderDragon"), 2)
        self.assertEqual(tft_flex.unit_slots("DA_Rakan19"), 1, "No source gives Rakan's clones a slot")

    def test_locked_units_carry_their_quest_and_leave_the_open_shop(self):
        locked = [unit for unit in self.units.values() if unit.get("locked")]
        self.assertEqual(len(locked), 32)
        self.assertTrue(all(unit["unlock"]["conditions"] for unit in locked))
        self.assertEqual(self.units["smeech"]["unlock"],
                         {"conditions": "Activate 9 or more non-unique traits.", "levelRequired": 9})
        self.assertNotIn("levelRequired", self.units["kobuko"]["unlock"])
        self.assertTrue(all("locked" not in unit and "unlock" not in unit for unit in self.units.values()
                            if not unit.get("locked")))
        shop = self.catalog["shop"]
        self.assertEqual(shop["championCounts"], [14, 13, 14, 13, 8], "Open roster per shop tier")
        self.assertEqual(shop["lockedCounts"], [1, 5, 2, 9, 15], "Locked units per tier, the four 7-costs in tier 5")
        self.assertEqual(shop["visibleSlots"], [5], "Set 19 has no Wisp")
        self.assertEqual(shop["bagCopies"], [30, 25, 18, 10, 9])

    def test_trait_breakpoints_follow_set19_rules(self):
        traits = self.traits
        self.assertEqual(traits["Beach Pop"]["levels"], [3, 5, 7], "Riot's 3/5/7 replaces MetaTFT's placeholder")
        self.assertEqual(traits["K/DA"]["count"], "stars")
        self.assertEqual(traits["K/DA"]["levels"], [3, 5, 7, 10, 13, 15])
        self.assertEqual(traits["K/DA"]["questLevels"], [21])
        self.assertEqual(traits["Ionic Spark"]["levels"], [3, 5, 7])
        self.assertEqual(traits["Ionic Spark"]["questLevels"], [10])
        self.assertEqual(traits["True Damage"]["levels"], [3, 5], "Same-count sides collapse to one breakpoint")
        self.assertEqual(traits["Heartsteel"]["levels"], [1, 3, 5, 7], "The gold 7 stays beside its prismatic variant")
        self.assertEqual(traits["Pentakill"]["levels"], [3, 5, 7])
        self.assertEqual(traits["Mystical Instrument"]["levels"], [])
        for name in ("Heartsteel", "Pentakill", "True Damage", "Beach Pop", "Arcanist"):
            with self.subTest(trait=name):
                self.assertNotIn("questLevels", traits[name])
                self.assertNotIn("count", traits[name])
                self.assertNotIn("scored", traits[name])
        unique = [trait for trait in self.catalog["traits"] if trait.get("scored") is False]
        self.assertEqual(len(unique), 21)
        self.assertEqual({trait["api"] for trait in unique},
                         {api for api, trait in self.snap.traits.items() if trait["type"] == "unique"})
        self.assertTrue(all(trait["levels"] == [1] for trait in unique), "Unique traits stay visible on their unit")
        self.assertIn("DA_BaronNashor19_UniqueTrait", self.units["baronnashor"]["traitApis"])

    def test_trait_rules_honor_snapshot_and_override_fields_first(self):
        snap = deepcopy(self.snap)
        snap.overrides["traits"]["DA_OceanSong19"] = {"levels": [2, 4, 6]}
        snap.overrides["traits"]["DA_KDA19"] = {"count": "units"}
        snap.traits["DA_TrueDamage19"]["levels"] = [3, 5]
        snap.traits["DA_Jazz19"]["count"] = "stars"
        rules = tft_flex.trait_rules(snap)
        self.assertEqual(rules["DA_OceanSong19"]["levels"], [2, 4, 6], "An overrides.json levels entry wins")
        self.assertEqual(rules["DA_KDA19"]["count"], "units", "An overrides.json count wins over the set's facts")
        self.assertEqual(rules["DA_KDA19"]["questLevels"], [21], "Quest tiers come from the effects whatever the source")
        self.assertEqual(rules["DA_TrueDamage19"]["levels"], [3, 5], "Already deduplicated snapshot levels stay as they are")
        self.assertEqual(rules["DA_Jazz19"]["count"], "stars", "A snapshot trait's count is read")
        snap.traits["DA_OceanSong19"]["levels"] = [3, 5, 7]
        del snap.overrides["traits"]["DA_OceanSong19"]
        self.assertEqual(tft_flex.trait_rules(snap)["DA_OceanSong19"]["levels"], [3, 5, 7])
        snap.overrides["traits"]["DA_Jazz19"] = {"count": "items"}
        with self.assertRaisesRegex(ValueError, "unknown trait count"):
            tft_flex.trait_rules(snap)

    def test_icons_use_the_metatft_fallback_without_a_community_dragon_export(self):
        self.assertEqual(self.snap.communitydragon, {})
        self.assertEqual(self.units["baronnashor"]["icon"],
                         "https://cdn.metatft.com/file/metatft/champions/da_baronnashor19.png")
        self.assertEqual(self.traits["K/DA"]["icon"], "https://cdn.metatft.com/file/metatft/traits/da_kda19.png")

    def test_limitations_state_what_is_not_modeled(self):
        text = " ".join(self.catalog["limitations"])
        for phrase in ("32 champions are locked", "7-cost champions cost 7 gold", "low-confidence",
                       "Ionic Spark 10, K/DA 21 (star levels)", "Rakan's clones", "Level 11 shops",
                       "Collab members change every game", "Riot's last published odds"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, text)
        self.assertNotIn("{", text)
        self.assertNotIn("—", text, "No em dashes in UI text")
        self.assertNotIn("limitations", tft_flex.catalog(tft.load_snapshot(18, "18.4b")))

    def test_lobby_statistics_are_plainly_unavailable_for_set19(self):
        stats = self.catalog["lobbyStats"]
        self.assertEqual(stats["profiles"], [])
        self.assertIsNone(stats["defaultProfile"])
        self.assertIn("not available for Set 19 yet", stats["unavailable"])
        self.assertNotIn("unavailable", tft_flex.catalog(tft.load_snapshot(18, "18.4b"))["lobbyStats"])


class TestSet19LobbyRoutes(unittest.TestCase):
    def test_patch_codes_and_routes_are_set_generic(self):
        self.assertEqual(tft_flex.patch_code("18.7"), 16230)
        self.assertEqual(tft_flex.patch_code("19.1"), 16240, "19.1 continues League 16.24 (extrapolated)")
        self.assertEqual(tft_flex.patch_set("19.1"), 19)
        self.assertIsNone(tft_flex.patch_set("latest"))
        self.assertEqual(tft_flex.source_url("19.1", "all"), "https://tactics.tools/units/19.1/all")
        self.assertEqual(tft_flex.source_url("19.1", "diamond_plus", "DA_19_Ahri"), "https://tactics.tools/units/da_19_ahri/19.1")
        for value in ("20.1", "19", "19.1x"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                tft_flex.patch_code(value)
        self.assertTrue(tft_flex.routes_verified(18))
        self.assertFalse(tft_flex.routes_verified(19), "Set 19 routes stay unverified until checked live")

    def test_fetch_refuses_set19_before_loading_or_fetching_anything(self):
        args = Namespace(set=19, patch="19.1", rank=None, output=None, cache_dir=Path("/nonexistent"), refresh=False)
        with patch.object(tft_flex, "fetch_page", side_effect=AssertionError("fetched")), \
                patch.object(tft, "load_snapshot", side_effect=AssertionError("loaded")), \
                self.assertRaises(SystemExit) as raised:
            tft_flex.cmd_fetch_lobby_stats(args)
        message = str(raised.exception.code)
        self.assertIn("Refusing to fetch Set 19 lobby statistics", message)
        self.assertIn("Set 18 patch 18.7", message)
        self.assertIn("VERIFIED_ROUTE_SETS", message)
        with patch.object(tft, "DEFAULT_SET", 19), \
                patch.object(tft_flex, "fetch_page", side_effect=AssertionError("fetched")), \
                self.assertRaises(SystemExit):
            tft_flex.cmd_fetch_lobby_stats(Namespace(**dict(vars(args), set=None)))

    def test_a_silent_set18_page_for_a_set19_patch_is_rejected(self):
        page = {"aperture": {"patch": {"_0": 16230}, "rankGroup": 1, "queue": 1100, "gameType": 0}}
        with self.assertRaisesRegex(ValueError, "patch mismatch"):
            tft_flex.validate_page(page, "19.1", "diamond_plus")
        page["aperture"]["patch"]["_0"] = 16240
        self.assertIs(tft_flex.validate_page(page, "19.1", "diamond_plus"), page)

    def test_normalization_is_set_generic_once_routes_exist(self):
        aperture = {"patch": {"_0": 16240}, "rankGroup": 1, "gameType": 0, "queue": 1100}
        snap = SimpleNamespace(set_no=19, patch="19.1", units={"DA_19_Ahri": {"name": "Ahri", "cost": 4, "slug": "ahri"}},
                               raw={"units": [{"apiName": "DA_19_Ahri", "assetNames": ["DA_19_Ahri"]}]}, dir="/unused/set19/19.1")
        overview = {"aperture": deepcopy(aperture), "statsData": {"totalEntries": 8, "lastUpdated": 1795000000,
                                                                   "units": {"DA_19_Ahri": {"count": 2}}}}
        details = {"DA_19_Ahri": {"aperture": deepcopy(aperture), "unitId": "DA_19_Ahri", "starLevel": 0,
                                  "unitData": {"unitId": "DA_19_Ahri", "starLevel": 0, "base": {"count": 2},
                                               "starLevelData": [{"id": 2, "count": 2}]}}}
        profile = tft_flex.normalize_profile(snap, "diamond_plus", overview, details, "2026-12-03T00:00:00Z")
        self.assertEqual(profile["units"][0]["copiesPerPlayer"], 0.75)
        self.assertEqual(profile["sourceUrl"], "https://tactics.tools/units/19.1")
        mismatched = SimpleNamespace(**dict(vars(snap), set_no=18))
        with self.assertRaisesRegex(ValueError, "does not match Set 18"):
            tft_flex.normalize_profile(mismatched, "diamond_plus", overview, details, "2026-12-03T00:00:00Z")


class TestSet19TeamPlanner(unittest.TestCase):
    def test_export_has_every_unit_and_states_the_unverified_baron_entry(self):
        snap = tft.load_snapshot(19, "19.1")
        planner = tft_site._team_planner(snap)
        self.assertEqual(planner["set"], 19)
        self.assertEqual(set(planner["unitCodes"]), set(snap.units))
        self.assertEqual(len(set(planner["unitCodes"].values())), 94)
        self.assertEqual(planner["unitCodes"]["DA_BaronNashor19"], "3f5", "Baron is one ordinary champion entry")
        self.assertEqual(planner["copyNote"], "Copies champions; items, stars and positions are not included.")
        self.assertEqual(set(planner["unitNotes"]), {"DA_BaronNashor19"})
        self.assertIn("not confirmed", planner["unitNotes"]["DA_BaronNashor19"])
        self.assertNotIn("—", json.dumps(planner, ensure_ascii=False))

    def test_invalid_notes_are_rejected(self):
        snap = tft.load_snapshot(19, "19.1")
        catalog = json.loads((Path(tft.set_dir(19)) / "team-planner.json").read_bytes())
        for key, value in (("copyNote", ""), ("copyNote", 3), ("unitNotes", {"DA_Unknown19": "note"}),
                           ("unitNotes", {"DA_BaronNashor19": ""}), ("unitNotes", ["note"])):
            with self.subTest(key=key, value=value), tempfile.TemporaryDirectory() as directory, \
                    patch.object(tft, "set_dir", return_value=directory):
                (Path(directory) / "team-planner.json").write_text(json.dumps(dict(catalog, **{key: value})))
                with self.assertRaisesRegex(ValueError, "Team Planner catalog notes"):
                    tft_site._team_planner(snap)

    def test_presentation_hash_includes_the_set19_trait_catalog(self):
        snap = tft.load_snapshot(19, "19.1")
        # Set 19's early boards are a prepared artifact of their own (as in
        # test_site.py, which leaves them out the same way).
        with patch.object(tft_early, "supports", return_value=False):
            before = tft_site._presentation_hash(snap)
            changed = deepcopy(snap)
            changed.overrides["traits"]["DA_OceanSong19"] = {"levels": [2, 4, 6]}
            self.assertNotEqual(tft_site._presentation_hash(changed), before)


if __name__ == "__main__":
    unittest.main()
