"""Replay Set 19's golden fixtures bit for bit (tft/data/golden/set19/).

Every golden fight, and a sample of ranked cells (every cell with
TFT_GOLDEN_ALL=1), at the patch the fixtures recorded. Regenerate after a
deliberate model change with `python3 -m tft.golden gen --set 19 --reason ...`,
which keeps that patch, and say in tft/data/golden/README.md what moved."""

import json
import os
import unittest

from tft import golden
from tft import sim as tft

DIRECTORY = golden.golden_dir(19)


def fixture(name):
    with open(os.path.join(DIRECTORY, name)) as f:
        return json.load(f)


class TestSet19Golden(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fights = fixture("fights.json")
        # The fixtures' own frozen copy of the snapshot, not the live archive,
        # which every PBE build and the launch notes rewrite.
        cls.snap = golden.fixture_snapshot(cls.fights["provenance"], DIRECTORY)
        cls.item_fx = tft.load_item_effects(19)
        cls.trait_fx = tft.load_trait_effects(19)

    def test_the_fixtures_are_set_19s_and_their_dummies_current(self):
        for name in ("fights.json", "cells.json"):
            with self.subTest(fixture=name):
                provenance = fixture(name)["provenance"] if name == "cells.json" else self.fights["provenance"]
                self.assertEqual(provenance["set"], 19)
                self.assertEqual(provenance["snapshotDir"], golden.SNAPSHOT_DIR)
                self.assertEqual(provenance["snapshotHash"], self.snap.hash_inputs())
                self.assertEqual(provenance["dummy"], tft.dummies_for(self.snap))
                self.assertEqual(provenance["tankDummies"],
                                 {key: tft.dummies_for(self.snap, threat=key) for key in tft.TANK_THREATS})

    def test_fights(self):
        provenance, cases = self.fights["provenance"], self.fights["cases"]
        self.assertGreater(len(cases), 10000)
        # Every unit is covered.
        self.assertEqual({case["unit"] for case in cases}, set(self.snap.units))
        bad = []
        for case in cases:
            unit = self.snap.units[case["unit"]]
            dummy = provenance["tankDummies"].get(case.get("threat"), provenance["dummy"])
            sheet, res = tft.simulate(self.snap, unit, case["star"], case["items"], case["geometry"],
                                      [tuple(x) for x in case["ctxTraits"]], dummy, None,
                                      self.item_fx, self.trait_fx)
            found = golden.diffs(case["sheet"], sheet, golden.SHEET_KEYS) + golden.diffs(case["result"], res,
                                                                                          golden.RESULT_KEYS)
            if found:
                bad.append((unit["name"], case["scenario"], case["items"], found[0]))
        self.assertEqual(bad[:5], [], f"{len(bad)} of {len(cases)} Set 19 golden fights differ")

    def test_cells(self):
        doc = fixture("cells.json")
        provenance, cells = doc["provenance"], doc["cells"]
        keys = sorted(cells)
        if not os.environ.get("TFT_GOLDEN_ALL"):
            keys = keys[::23]
        pool = tft.pool_items(self.snap, self.item_fx)
        for key in keys:
            _, scenario = key.split("/")
            unit = self.snap.units[cells[key]["unit"]]
            sc = tft.SCENARIOS[scenario]
            dummy = provenance["tankDummies"][sc["threat"]] if unit["objective"] == "tank" else provenance["dummy"]
            contexts, _ = tft.unit_trait_contexts(self.snap, unit, self.trait_fx)
            out, count = tft.enumerate_builds(self.snap, unit, sc["star"], sc["geometry"],
                                              contexts[sc["traits"]], dummy, pool,
                                              item_fx=self.item_fx, trait_fx=self.trait_fx)
            self.assertEqual(count, cells[key]["buildsEvaluated"], key)
            self.assertEqual(tft.cell_rows(self.snap, unit, out, len(cells[key]["rows"])), cells[key]["rows"], key)
            self.assertEqual(tft.driver_name(unit), cells[key]["driver"], key)


if __name__ == "__main__":
    unittest.main()
