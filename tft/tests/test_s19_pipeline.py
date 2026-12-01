"""The pipeline before and at a set's launch, on the archived Set 19 PBE
snapshot: a PBE fetch with no Riot notes, its publication checks and change
record, the stub guard, the hand-over to the notes when they appear (synthetic
notes, through the real parser), icons, the refresh heartbeat and the CLI.

Every test that publishes stands the stub guard down (check_drivers_modeled),
so the tests hold whether Set 19's drivers are stubs or real; the guard has
its own tests.
"""

import contextlib
import copy
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError

import cli
from tft import site as tft_site
from tft import sim as tft
from tft import update as tft_update
from tft.update import ReviewRequired
from web import server

CHECK_DRIVERS_MODELED = tft.check_drivers_modeled
ARCHIVED = tft.load_snapshot(19, "19.1")
# The scheduled refresh rewrites the archived snapshot with every PBE build,
# so the tests name builds relative to the one it holds.
ARCHIVED_RELEASE = ARCHIVED.raw["_metadata"]["release"]
ARCHIVED_BUILD = tft.lookup_release(ARCHIVED.raw)[1]
SET18 = tft.load_snapshot(18, "18.1d")

# The launch article: plain bullets that describe the set, and an arrow line
# in a category outside the combat model.
LAUNCH_HTML = """
<h2>Prismatic Tour</h2>
<ul><li>Prismatic Tour features 94 units, with 32 of them locked behind in-game quest conditions.</li>
<li>Prismatic Quests grant the prismatic tier of a trait.</li></ul>
<h2>Large Changes</h2>
<h4>Augments Adjusted</h4>
<ul><li>Cursed Crown Health Loss: 20 ⇒ 15</li></ul>
"""
ASHE_LINE = "Ashe Ability Damage: 35/53/80 ⇒ 40/60/90 AD"


def hotfix_html(*bullets):
    """The launch article with one dated update (so patch 19.1b)."""
    items = "".join(f"<li>{b}</li>" for b in bullets)
    return LAUNCH_HTML + f"<h2>Mid-Patch Updates</h2><h3>December 4th</h3><h4>Champions</h4><ul>{items}</ul>"


def release(build, patch="19.1"):
    """The release string of a PBE build of that patch."""
    return f"rls-{patch}.0.{build}.Set19.Shipping.pbe"


def unit_raw(raw, api):
    return next(u for u in raw["units"] if u["apiName"] == api)


def set_row(raw, api, row, values):
    """A unit curve row and every calculation term that reads it, as the
    lookup would ship a changed number."""
    unit = unit_raw(raw, api)
    unit["curveTable"][row] = [[s, v] for s, v in zip(range(1, 5), values)]
    for calcs in (unit.get("attributeCalcs") or {}, (unit.get("ability") or {}).get("attributeCalcs") or {}):
        for calc in calcs.values():
            terms = calc.get("terms") or []
            for term in terms:
                if term.get("row") == row:
                    term["coefficient"] = list(values)
            if len(terms) == 1 and terms[0].get("row") == row:
                calc["values"] = list(values)


class PipelineBase(unittest.TestCase):
    """A temporary copy of tft/data/set19 (hand files and the 19.1 PBE
    snapshot) with the downloads mocked."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.data = self.root / "data"
        shutil.copytree(tft.set_dir(19), self.data / "set19",
                        ignore=shutil.ignore_patterns(".pending", ".fetch-*", "patch-reviews"))
        self.active = self.data / "set19" / "19.1"
        self.cache = self.root / "cache"
        self.cache.mkdir()
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(tft, "TFT_DATA_DIR", str(self.data)))
        self.stack.enter_context(patch.object(tft, "CACHE_DIR", str(self.cache)))
        self.stack.enter_context(patch.object(tft, "REFRESH_STATE_FILE", str(self.root / "refresh-tft.json")))
        self.stack.enter_context(patch.object(tft, "_SNAP", {}))
        self.modeled = self.stack.enter_context(patch.object(tft, "check_drivers_modeled", return_value=[]))
        # CommunityDragon's League tree: Set 18 and no Set 19
        self.cdragon = {"setData": [{"number": 18, "champions": [], "traits": [], "items": []}], "items": []}
        self.raw = copy.deepcopy(ARCHIVED.raw)
        self.published = []

    def downloads(self, raw=None, html=None, *, slug=None, notes_404=False):
        source = {"url": "https://example.invalid/data", "lastModified": None, "sha256": "test"}
        stack = ExitStack()
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        stack.enter_context(patch.object(tft, "latest_patch_slug", return_value=slug))
        if notes_404:
            error = HTTPError(tft.PATCH_NOTES_URL.format(slug="19-1"), 404, "Not Found", {}, None)
            stack.enter_context(patch.object(tft, "fetch_bytes", side_effect=error))
        else:
            stack.enter_context(patch.object(tft, "fetch_bytes", return_value=(html or "").encode()))
        self.fetch_source = stack.enter_context(patch.object(tft, "fetch_source", side_effect=[
            (copy.deepcopy(raw if raw is not None else self.raw), dict(source)), (self.cdragon, dict(source))]))
        # no character bin is requested from a tree that has no export for the set
        stack.enter_context(patch.object(tft, "fetch_json", side_effect=AssertionError("bin requested")))
        return stack

    def refresh(self, raw=None, html=None, *, slug=None, patch_label=None):
        """An automatic run that publishes (prepare records the candidate)."""
        with self.downloads(raw, html, slug=slug):
            return tft.cmd_fetch(SimpleNamespace(set=19, patch=patch_label, force=True), automatic=True,
                                 prepare=lambda candidate: self.published.append(candidate.patch))

    def files(self, directory):
        return {p.name: p.read_bytes() for p in Path(directory).iterdir() if p.is_file()}

    def notes(self, html):
        return tft.patch_notes_document(html, "19.1")


class TestPbeFetch(PipelineBase):
    def test_fetch_with_no_notes_reproduces_the_archived_pbe_snapshot(self):
        before = self.files(self.active)
        with self.downloads():
            snap = tft.cmd_fetch(SimpleNamespace(set=19, patch=None, force=True))
        self.assertEqual(snap.dir, str(self.active))
        after = self.files(self.active)
        self.assertEqual(sorted(after), ["bins.json", "meta.json", "metatft.json", "overrides.json", "patchnotes.json"])
        self.assertEqual(after["overrides.json"], before["overrides.json"])     # the hand file is kept as is
        self.assertEqual(after["metatft.json"], before["metatft.json"])
        self.assertEqual(json.loads(after["patchnotes.json"]), json.loads(before["patchnotes.json"]))
        self.assertEqual(json.loads(after["patchnotes.json"]), tft.pbe_notes("19.1"))
        self.assertEqual(json.loads(after["bins.json"]), {})
        meta = json.loads(after["meta.json"])
        self.assertTrue(meta["pbe"] and meta["unverified"])
        self.assertNotIn("verifiedAt", meta)
        self.assertIsNone(meta["sources"]["patchNotes"])
        self.assertIn("no set 19", meta["sources"]["communitydragon"]["missing"])
        self.assertEqual([c.args[0] for c in self.fetch_source.call_args_list],
                         [tft.METATFT_URL.format(set=19), tft.CDRAGON_PBE_TFT])     # PBE's own export
        self.assertEqual(meta["sources"]["bins"]["url"], tft.CDRAGON_PBE_BIN)
        self.assertIn("missing", meta["sources"]["bins"])
        self.assertEqual(meta["metatft"]["release"], ARCHIVED_RELEASE)
        self.assertEqual(tft.snapshot_status(snap), {"set": 19, "patch": "19.1", "pbe": True, "unverified": True,
                                                     "setStart": False, "release": meta["metatft"]["release"]})
        self.assertEqual(len(snap.units), 94)

    def test_a_requested_patch_with_no_notes_page_is_pbe(self):
        with self.downloads(notes_404=True):
            snap = tft.cmd_fetch(SimpleNamespace(set=19, patch="19.1", force=True))
        self.assertTrue(snap.meta["pbe"])

    def test_the_release_names_the_patch_and_a_request_must_match_it(self):
        raw = copy.deepcopy(self.raw)
        raw["_metadata"]["release"] = release(ARCHIVED_BUILD + 50000, "19.2")
        snap = self.refresh(raw)
        self.assertEqual((snap.patch, self.published), ("19.2", ["19.2"]))
        # an automatic run carries the previous snapshot's hand corrections forward
        self.assertEqual(snap.unit("Locke")["stats"]["hp"], 1000)
        self.assertEqual(tft.patch_dirs(19), ["19.1", "19.2"])
        with self.downloads(raw, notes_404=True), self.assertRaisesRegex(ValueError, "describes 19.2, not requested 19.1"):
            tft.cmd_fetch(SimpleNamespace(set=19, patch="19.1", force=True))
        del raw["_metadata"]["release"]
        with self.downloads(raw), self.assertRaisesRegex(ValueError, "names no release: pass --patch"):
            tft.cmd_fetch(SimpleNamespace(set=19, patch=None, force=True))

    def test_a_set_that_has_been_live_never_falls_back_to_pbe(self):
        shutil.copytree(SET18.dir, self.data / "set18" / "18.1d")
        with self.downloads(), self.assertRaises(SystemExit) as stop:
            tft.cmd_fetch(SimpleNamespace(set=18, patch=None, force=True))
        self.assertIn("No patch notes found for set 18", str(stop.exception.code))
        with self.downloads(notes_404=True), self.assertRaises(HTTPError):
            tft.cmd_fetch(SimpleNamespace(set=18, patch="18.1", force=True))

    def test_an_export_that_carried_the_set_cannot_lose_it(self):
        (self.active / "communitydragon.json").write_text(json.dumps({"champions": [], "traits": [], "items": []}))
        with self.downloads(), self.assertRaisesRegex(ValueError, "expected one CommunityDragon set 19, found 0"):
            tft.cmd_fetch(SimpleNamespace(set=19, patch=None, force=True))

    def test_lookup_release(self):
        self.assertEqual(tft.lookup_release({"_metadata": {"release": "rls-19.1.0.6045507.Set19.Shipping.pbe"}}),
                         ("19.1", 6045507))
        self.assertEqual(tft.lookup_release(self.raw), ("19.1", ARCHIVED_BUILD))
        self.assertEqual(ARCHIVED_RELEASE, release(ARCHIVED_BUILD))
        self.assertEqual(tft.lookup_release({"_metadata": {"patch": "pbe"}}), (None, None))


class TestPbePublication(PipelineBase):
    def changed_build(self):
        raw = copy.deepcopy(self.raw)
        raw["_metadata"]["release"] = release(ARCHIVED_BUILD + 1000)
        unit_raw(raw, "DA_Ashe19")["stats"]["hp"] = 600
        set_row(raw, "DA_Ashe19", "ArrowDamageAD", [38, 57, 85, 135])
        unit_raw(raw, "DA_Ashe19")["ability"]["desc"] += " Now with more arrows."
        unit_raw(raw, "DA_Locke19")["stats"]["hp"] = 1100       # under the hand correction (1000)
        return raw

    def test_a_pbe_build_publishes_unverified_and_records_what_changed(self):
        snap = self.refresh(self.changed_build())
        self.assertEqual(self.published, ["19.1"])
        self.assertTrue(snap.meta["pbe"] and snap.meta["unverified"])
        self.assertNotIn("verifiedAt", snap.meta)
        self.assertFalse(os.path.exists(os.path.join(snap.dir, "audit.json")))
        record = snap.meta["dataChanges"][-1]
        self.assertEqual((record["from"]["release"], record["to"]["release"]),
                         (ARCHIVED_RELEASE, release(ARCHIVED_BUILD + 1000)))
        units = {u["api"]: {c["field"]: c for c in u["changes"]} for u in record["units"]["changed"]}
        self.assertEqual(set(units), {"DA_Ashe19", "DA_Locke19"})
        self.assertEqual((units["DA_Ashe19"]["stats.hp"]["old"], units["DA_Ashe19"]["stats.hp"]["new"]), (550, 600))
        self.assertEqual(units["DA_Ashe19"]["curve.ArrowDamageAD"]["new"], [38, 57, 85, 135])
        self.assertIn("Now with more arrows", units["DA_Ashe19"]["ability"]["new"])
        self.assertTrue(units["DA_Ashe19"]["calc.TFTCalculationAttributes.PhysicalDamageCalc1"]["changed"])
        self.assertNotIn("pinned", units["DA_Ashe19"]["stats.hp"])
        self.assertTrue(units["DA_Locke19"]["stats.hp"]["pinned"])      # recorded, not gated, on PBE
        self.assertEqual(snap.unit("Locke")["stats"]["hp"], 1000)
        self.assertEqual(record["count"], 5)

    def test_an_unchanged_build_adds_no_record_and_the_history_is_bounded(self):
        meta = json.loads((self.active / "meta.json").read_text())
        meta["dataChanges"] = [{"count": 1, "n": n} for n in range(tft.DATA_CHANGE_HISTORY)]
        (self.active / "meta.json").write_text(json.dumps(meta))
        snap = self.refresh()
        self.assertEqual(snap.meta["dataChanges"], meta["dataChanges"])
        snap = self.refresh(self.changed_build())
        self.assertEqual(len(snap.meta["dataChanges"]), tft.DATA_CHANGE_HISTORY)
        self.assertEqual(snap.meta["dataChanges"][0], {"count": 1, "n": 1})
        self.assertEqual(snap.meta["dataChanges"][-1]["count"], 5)

    def test_an_older_build_is_not_published(self):
        raw = copy.deepcopy(self.raw)
        raw["_metadata"]["release"] = release(ARCHIVED_BUILD - 1000)
        before = self.files(self.active)
        with self.assertRaisesRegex(ReviewRequired, f"older build {ARCHIVED_BUILD - 1000} of 19.1; keeping build {ARCHIVED_BUILD}"):
            self.refresh(raw)
        self.assertEqual((self.files(self.active), self.published), (before, []))

    def test_structural_breaks_stop_with_the_unit_and_the_file_to_look_at(self):
        def removed(raw):
            raw["units"] = [u for u in raw["units"] if u["apiName"] != "DA_Kobuko19"]

        def added(raw):
            unit = copy.deepcopy(unit_raw(raw, "DA_Ashe19"))
            unit.update(apiName="DA_Newcomer19", name="Newcomer", characterName="DA_Newcomer19")
            raw["units"].append(unit)

        def no_health(raw):
            del unit_raw(raw, "DA_Ashe19")["stats"]["hp"]

        def lost_row(raw):
            helm = next(i for i in raw["items"] if i["apiName"] == "DA_AdaptiveHelm")
            for table in ("curveTable", "curveValues"):
                helm[table].pop("ManaMultiplierFromAllSources", None)

        cases = {"removed": (removed, r"DA_Kobuko19 has a driver \(Kobuko19\) but is not a shop unit"),
                 "added": (added, r"Newcomer \(DA_Newcomer19\) is a shop unit with no driver"),
                 "no health": (no_health, r"Ashe \(DA_Ashe19\) has no health .*19\.1/overrides\.json"),
                 "lost row": (lost_row, r"item Adaptive Helm \(DA_AdaptiveHelm\) in .*item-effects\.json: "
                                        r"KeyError: .*ManaMultiplierFromAllSources")}
        before = self.files(self.active)
        for name, (edit, message) in cases.items():
            with self.subTest(case=name):
                raw = copy.deepcopy(self.raw)
                edit(raw)
                tft._SNAP.clear()
                with self.assertRaisesRegex(ReviewRequired, "cannot be published") as caught:
                    self.refresh(raw)
                self.assertRegex(str(caught.exception), message)
                self.assertIn("cli.py tft check --set 19", str(caught.exception))
                self.assertEqual((self.files(self.active), self.published), (before, []))
                self.assertTrue((self.data / "set19" / ".pending" / "19.1" / "metatft.json").exists())

    def test_a_manual_fetch_archives_with_warnings_and_records_them(self):
        raw = copy.deepcopy(self.raw)
        unit_raw(raw, "DA_Ashe19")["stats"].pop("hp")
        err = io.StringIO()
        with self.downloads(raw), contextlib.redirect_stderr(err):
            snap = tft.cmd_fetch(SimpleNamespace(set=19, patch=None, force=True))
        self.assertIn("Ashe (DA_Ashe19) has no health", err.getvalue())
        self.assertTrue(any("Ashe (DA_Ashe19)" in p for p in snap.meta["publicationProblems"]))

    def test_the_stub_guard_refuses_publication(self):
        ashe = ARCHIVED.unit("Ashe")
        with patch.object(tft, "check_drivers_modeled", CHECK_DRIVERS_MODELED), \
                patch.object(tft, "plain_drivers", return_value=[ashe]), \
                self.assertRaisesRegex(ReviewRequired, r"1 unit fight exactly like the plain base driver, so "
                                                       r"their drivers model nothing yet: Ashe \(DA_Ashe19\)"):
            self.refresh()
        self.assertEqual(self.published, [])


class TestStubGuard(unittest.TestCase):
    def test_every_set18_driver_models_something(self):
        self.assertEqual(tft.plain_drivers(tft.load_snapshot(18)), [])
        self.assertEqual(tft.check_drivers_modeled(tft.load_snapshot(18)), [])

    def test_a_unit_on_the_plain_driver_is_caught_and_still_counts_as_modeled(self):
        snap = tft.load_snapshot(18)
        real = tft.driver_name
        with patch.object(tft, "driver_name", side_effect=lambda u: "Driver" if u["api"] == "TFT18_Ahri" else real(u)):
            self.assertEqual([u["api"] for u in tft.plain_drivers(snap)], ["TFT18_Ahri"])
            self.assertRegex(tft.check_drivers_modeled(snap)[0], r"^1 unit fight .*: Ahri \(TFT18_Ahri\);")
            self.assertEqual(len(tft.modeled_units(snap)), len(snap.units))

    def test_every_set19_driver_models_something(self):
        # Every Set 19 slice is real now; none fights like the plain driver.
        self.assertEqual(tft.plain_drivers(ARCHIVED), [])

    def test_a_kit_that_only_reacts_to_damage_is_not_a_stub(self):
        # Olaf heals on attack and revives on death: against dummies that never
        # hit back his fight equals the plain driver's, so the probe also runs
        # one where they do.
        olaf = ARCHIVED.unit("Olaf")
        spec = tft.cell_spec(ARCHIVED, olaf, 2, "clump", [], tft.dummies_for(ARCHIVED), tft.FIGHT_DURATION,
                             False, tft.load_item_effects(19), tft.load_trait_effects(19))
        self.assertEqual(tft.engine().simulate(spec, True),
                         tft.engine().simulate(dict(spec, driver="Driver"), True))
        self.assertNotIn("DA_Olaf19", [u["api"] for u in tft.plain_drivers(ARCHIVED)])

    def test_set19_stubs_count_as_modeled_until_publication(self):
        plain = tft.plain_drivers(ARCHIVED)
        self.assertEqual(len(tft.modeled_units(ARCHIVED)), 94)
        problems = tft.check_drivers_modeled(ARCHIVED)
        self.assertEqual(bool(problems), bool(plain))
        if plain:
            self.assertIn(f"{len(plain)} unit", problems[0])

    def test_tft_units_marks_stubs(self):
        out = io.StringIO()
        with patch.object(tft, "plain_drivers", return_value=[ARCHIVED.unit("Ashe")]), contextlib.redirect_stdout(out):
            tft.cmd_units(SimpleNamespace(set=19, patch="19.1"))
        lines = {line.split()[1]: line for line in out.getvalue().splitlines()}
        self.assertEqual(lines["Ashe"].split()[2], "stub")
        self.assertEqual(lines["Annie"].split()[2], "driver")


class TestLaunch(PipelineBase):
    """The hand-over: Riot's first notes for the set appear."""

    def test_the_first_notes_take_over_and_publish_a_set_start_audit(self):
        raw = copy.deepcopy(self.raw)
        set_row(raw, "DA_Annie19", "TargetDamageAP", [85, 125, 190, 300])     # no note says so
        snap = self.refresh(raw, LAUNCH_HTML, slug="19-1")
        self.assertEqual((snap.patch, self.published), ("19.1", ["19.1"]))
        meta, audit = snap.meta, snap.audit
        self.assertTrue(meta["setStart"] and meta["verifiedAt"])
        self.assertNotIn("pbe", meta)
        self.assertEqual(tft.snapshot_status(snap)["unverified"], False)
        self.assertEqual(meta["sources"]["patchNotes"], tft.PATCH_NOTES_URL.format(slug="19-1"))
        self.assertEqual(audit["checks"], [])
        self.assertEqual(audit["setStart"]["baselineRelease"], ARCHIVED_RELEASE)
        self.assertEqual(audit["automatic"]["policy"], "set-start")
        self.assertEqual([u["api"] for u in audit["automatic"]["unreviewedLookupChanges"]["units"]["changed"]],
                         ["DA_Annie19"])
        reasons = [r["reason"] for r in audit["automatic"]["outOfScope"]]
        self.assertEqual(reasons.count(tft_update.LAUNCH_BULLET_REASON), 2)
        self.assertIn("category is outside the craftable-item combat model", reasons)
        # Every hand correction the notes do not confirm stays unresolved:
        # the four health values and Beach Pop's breakpoints (a trait override).
        self.assertEqual(sorted(u["api"] for u in audit["unresolved"]),
                         ["DA_Locke19", "DA_OceanSong19", "DA_Shyvana19", "DA_Sona19", "DA_Tibbers19"])
        self.assertIn("_comment", json.loads((self.active / "overrides.json").read_text()))
        self.assertEqual(snap.unit("Locke")["stats"]["hp"], 1000)
        self.assertEqual(tft.check_patch_notes(snap)[0], [])          # tft check: nothing stale
        self.assertEqual(snap.meta["dataChanges"][-1]["units"]["changed"][0]["api"], "DA_Annie19")

    def test_a_hotfix_line_the_lookup_agrees_with_becomes_a_check(self):
        raw = copy.deepcopy(self.raw)
        set_row(raw, "DA_Ashe19", "ArrowDamageAD", [40, 60, 90, 135])
        snap = self.refresh(raw, hotfix_html(ASHE_LINE), slug="19-1")
        self.assertEqual((snap.patch, self.published), ("19.1b", ["19.1b"]))
        self.assertEqual(tft.patch_dirs(19), ["19.1", "19.1b"])
        check, = snap.audit["checks"]
        self.assertEqual((check["target"], check["expected"]),
                         ({"kind": "unit", "api": "DA_Ashe19", "row": "ArrowDamageAD", "stars": [1, 2, 3]}, [40, 60, 90]))
        self.assertTrue(tft.load_snapshot(19, "19.1").meta["pbe"])       # the PBE snapshot is untouched

    def test_a_lookup_that_lags_the_notes_gets_the_correction(self):
        snap = self.refresh(None, hotfix_html(ASHE_LINE), slug="19-1")
        self.assertEqual([tft.curve_at(snap.unit("Ashe")["curve"]["ArrowDamageAD"], s) for s in (1, 2, 3)], [40, 60, 90])
        overrides = json.loads((Path(snap.dir) / "overrides.json").read_text())
        self.assertEqual(overrides["units"]["DA_Ashe19"]["curve"]["ArrowDamageAD"], [40, 60, 90, 135])

    def test_a_number_the_notes_contradict_stops_with_the_review_file_and_its_bindings(self):
        raw = copy.deepcopy(self.raw)
        set_row(raw, "DA_Ashe19", "ArrowDamageAD", [99, 99, 99, 99])
        with self.assertRaises(ReviewRequired) as caught:
            self.refresh(raw, hotfix_html(ASHE_LINE), slug="19-1")
        message = str(caught.exception)
        self.assertIn("continuity gap", message)
        self.assertRegex(message, r"answer it in .*set19/patch-reviews/19\.1b\.json \(schema 1, patch 19\.1b, "
                                  r"previousPatch 19\.1, source https://teamfighttactics")
        self.assertIn('"previousAuditHash"', message)
        self.assertEqual(self.published, [])

    def test_a_dated_update_bullet_needs_a_review_and_the_named_file_answers_it(self):
        html = hotfix_html("Ashe's arrows now pierce the first enemy hit.")
        with self.assertRaisesRegex(ReviewRequired, "new unreviewed mechanics bullet") as caught:
            self.refresh(None, html, slug="19-1")
        message = str(caught.exception)
        path = (Path(tft.BASE_DIR) / re.search(r"answer it in (\S+\.json)", message).group(1)).resolve()
        self.assertEqual(path, (self.data / "set19" / "patch-reviews" / "19.1b.json").resolve())
        notes = self.notes(html)
        bullet = next(n for n in notes["notes"] if n.get("update"))
        path.parent.mkdir()
        path.write_text(json.dumps({
            "schema": 1, "patch": "19.1b", "previousPatch": "19.1", "source": notes["url"],
            "bindings": json.loads(re.search(r"bindings (\{.*\})", message).group(1)),
            "dispositions": [{"note": bullet, "disposition": "modeled by the driver",
                              "reason": "The driver already pierces; no number changed."}]}))
        tft._SNAP.clear()
        snap = self.refresh(None, html, slug="19-1")
        self.assertEqual(snap.patch, "19.1b")
        self.assertEqual(snap.audit["reviews"][0]["dispositions"][0]["note"], bullet)

    def test_a_hand_correction_the_lookup_moved_under_stops_with_the_overrides_file(self):
        raw = copy.deepcopy(self.raw)
        unit_raw(raw, "DA_Locke19")["stats"]["hp"] = 1100
        with self.assertRaisesRegex(ReviewRequired, r"DA_Locke19 stats hp: the lookup moved it from None to 1100 "
                                                    r"under the hand correction \(1000\) in .*19\.1/overrides\.json") \
                as caught:
            self.refresh(raw, LAUNCH_HTML, slug="19-1")
        # keeping the correction against the lookup is a decision the named review file records
        message = str(caught.exception)
        path = (Path(tft.BASE_DIR) / re.search(r"lookupChanges record .* in (\S+\.json)", message).group(1)).resolve()
        self.assertEqual(path, (self.data / "set19" / "patch-reviews" / "19.1.json").resolve())
        bindings = json.loads(re.search(r"bindings (\{.*\})", message).group(1))
        path.parent.mkdir()
        path.write_text(json.dumps({
            "schema": 1, "patch": "19.1", "previousPatch": "19.1", "source": tft.PATCH_NOTES_URL.format(slug="19-1"),
            "bindings": bindings,
            "lookupChanges": [{"target": {"kind": "unit", "api": "DA_Locke19", "stat": "hp"}, "observedBefore": [1000],
                               "lookup": [1100], "expected": [1000], "decision": "keep-reviewed-value",
                               "reason": "The lookup's 1100 is a known export error.", "evidence": ["fixture"]}]}))
        tft._SNAP.clear()
        snap = self.refresh(raw, LAUNCH_HTML, slug="19-1")
        self.assertEqual(snap.unit("Locke")["stats"]["hp"], 1000)
        self.assertEqual([c["target"]["api"] for c in snap.audit["checks"]], ["DA_Locke19"])
        self.assertNotIn("DA_Locke19", [u["api"] for u in snap.audit["unresolved"]])
        shutil.rmtree(path.parent)
        # the lookup now says what the correction said: the correction retires
        shutil.rmtree(self.active)
        shutil.copytree(ARCHIVED.dir, self.active)
        unit_raw(raw, "DA_Locke19")["stats"]["hp"] = 1000
        tft._SNAP.clear()
        snap = self.refresh(raw, LAUNCH_HTML, slug="19-1")
        locke = json.loads((Path(snap.dir) / "overrides.json").read_text())["units"]["DA_Locke19"]
        self.assertNotIn("hp", locke.get("stats", {}))
        self.assertEqual([r["target"]["api"] for r in snap.audit["automatic"]["retiredStatCorrections"]], ["DA_Locke19"])
        self.assertNotIn("DA_Locke19", [u["api"] for u in snap.audit["unresolved"]])

    def test_after_the_set_start_a_hotfix_gets_the_full_review(self):
        self.refresh(None, LAUNCH_HTML, slug="19-1")
        tft._SNAP.clear()
        raw = copy.deepcopy(self.raw)
        set_row(raw, "DA_Ashe19", "ArrowDamageAD", [40, 60, 90, 135])
        snap = self.refresh(raw, hotfix_html(ASHE_LINE), slug="19-1")
        self.assertEqual(snap.patch, "19.1b")
        self.assertNotIn("policy", snap.audit["automatic"])                # the normal reconcile
        self.assertEqual(snap.audit["automatic"]["previousPatch"], "19.1")
        self.assertEqual([c["target"]["api"] for c in snap.audit["checks"]], ["DA_Ashe19"])
        # a value no note announces is a definition change the full review refuses
        tft._SNAP.clear()
        set_row(raw, "DA_Annie19", "TargetDamageAP", [85, 125, 190, 300])
        with self.assertRaises(ReviewRequired):
            self.refresh(raw, hotfix_html(ASHE_LINE), slug="19-1")

    def test_a_regenerated_lookup_under_the_launch_notes_stays_on_the_set_start_policy(self):
        self.refresh(None, LAUNCH_HTML, slug="19-1")
        first = json.loads((self.active / "audit.json").read_text())
        tft._SNAP.clear()
        raw = copy.deepcopy(self.raw)
        raw["_metadata"]["generated"] = "2026-12-02T09:00:00.000Z"
        set_row(raw, "DA_Annie19", "TargetDamageAP", [85, 125, 190, 300])
        snap = self.refresh(raw, LAUNCH_HTML, slug="19-1")
        self.assertEqual(snap.audit["automatic"]["policy"], "set-start")
        self.assertEqual(snap.audit["automaticHistory"][-1], first["automatic"])
        self.assertEqual(snap.audit["setStart"], first["setStart"])
        changed = snap.audit["automatic"]["unreviewedLookupChanges"]["units"]["changed"]
        self.assertEqual([u["api"] for u in changed], ["DA_Annie19"])

    def test_with_no_pbe_snapshot_the_first_notes_still_start_the_set(self):
        shutil.rmtree(self.active)
        with self.assertRaisesRegex(ReviewRequired, r"Locke \(DA_Locke19\) has no health .*overrides\.json"):
            self.refresh(None, LAUNCH_HTML, slug="19-1")

    def test_a_build_pool_change_at_the_set_start_is_recorded_not_refused(self):
        raw = copy.deepcopy(self.raw)
        item = copy.deepcopy(next(i for i in raw["items"] if i["apiName"] == "DA_InfinityEdge"))
        item.update(apiName="DA_NewBlade", name="New Blade")
        raw["items"].append(item)
        snap = self.refresh(raw, LAUNCH_HTML, slug="19-1")
        self.assertIn("DA_NewBlade", tft.pool_items(snap, tft.load_item_effects(19)))
        added = snap.audit["automatic"]["unreviewedLookupChanges"]["items"]["added"]
        self.assertEqual(added, [{"api": "DA_NewBlade", "name": "New Blade"}])

    def test_a_launch_article_needs_no_arrow_line(self):
        notes = self.notes(LAUNCH_HTML.split("<h2>Large Changes</h2>")[0])
        self.assertEqual(notes["changes"], [])
        self.assertEqual(len(notes["notes"]), 2)

    def test_launch_applies_only_until_the_notes_move_on(self):
        snap = self.refresh(None, LAUNCH_HTML, slug="19-1")
        notes = self.notes(LAUNCH_HTML)
        self.assertTrue(tft_update.launch_applies(snap, snap, notes, set_audited=True))
        self.assertFalse(tft_update.launch_applies(snap, snap, self.notes(hotfix_html(ASHE_LINE)), set_audited=True))
        self.assertTrue(tft_update.launch_applies(None, snap, notes, set_audited=False))
        self.assertTrue(tft_update.launch_applies(ARCHIVED, snap, notes, set_audited=False))
        self.assertFalse(tft_update.launch_applies(ARCHIVED, snap, notes, set_audited=True))
        self.assertFalse(tft_update.launch_applies(SET18, SET18, notes, set_audited=True))


class TestRefreshState(PipelineBase):
    def setUp(self):
        super().setUp()
        self.snap = tft.load_snapshot(19, "19.1")
        self.stack.enter_context(patch.object(tft_site, "prepare", side_effect=lambda snap: {
            "siteGeneration": "test", "baselineRevision": tft.snapshot_revision(snap), "manifestHash": "test"}))
        self.stack.enter_context(patch.object(tft_site, "load"))
        self.stack.enter_context(patch.object(tft, "warm", return_value=0))
        self.stack.enter_context(patch.object(tft, "cell_ready", return_value={"cell": True}))
        self.marker = self.cache / ".dashboard-ready"

    def fake_fetch(self, args, *, automatic, prepare, progress):
        progress(phase="fetching", targetPatch="19.1")
        prepare(self.snap)
        return self.snap

    def run(self, result=None):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return super().run(result)

    def test_the_heartbeat_and_status_carry_set_patch_and_the_pbe_label(self):
        with patch.object(tft, "cmd_fetch", side_effect=self.fake_fetch):
            tft.cmd_refresh(SimpleNamespace(set=19, patch=None))
        state = tft.refresh_state()
        self.assertEqual((state["status"], state["set"], state["activeSet"], state["activePatch"]), ("ok", 19, 19, "19.1"))
        self.assertEqual(state["published"], tft.snapshot_status(self.snap))
        self.assertTrue(state["published"]["pbe"] and state["published"]["unverified"])
        self.assertIn("PBE data with no Riot notes yet", state["message"])
        self.assertEqual(state["history"][-1]["set"], 19)
        self.assertEqual(json.loads(self.marker.read_text())["set"], 19)
        # the Data tab's job row (web/server.py local_jobs) carries them
        with patch.object(server, "OPS_STATE_DIR", str(self.root)):
            job = next(j for j in server.local_jobs() if j["file"] == "web/ops/refresh-tft.sh")
        self.assertEqual((job["set"], job["published"]), (19, state["published"]))

    def test_a_failed_run_keeps_reporting_what_the_dashboard_serves(self):
        with patch.object(tft, "cmd_fetch", side_effect=self.fake_fetch):
            tft.cmd_refresh(SimpleNamespace(set=19, patch=None))
        published = tft.refresh_state()["published"]
        with patch.object(tft, "cmd_fetch", side_effect=ReviewRequired("A unit changed.")), \
                self.assertRaises(SystemExit) as stop:
            tft.cmd_refresh(SimpleNamespace(set=19, patch=None))
        self.assertEqual(stop.exception.code, 2)
        state = tft.refresh_state()
        self.assertEqual((state["status"], state["published"], state["activePatch"]), ("needs-review", published, "19.1"))

    def test_a_new_default_set_reports_the_old_publication_until_it_publishes(self):
        tft.write_json_atomic(str(self.marker), {"revision": "r", "set": 18, "patch": "18.4b", "cacheFiles": [], "site": {}})
        with patch.object(tft, "cmd_fetch", side_effect=ReviewRequired("Stub drivers.")), \
                self.assertRaises(SystemExit):
            tft.cmd_refresh(SimpleNamespace(set=19, patch=None))
        state = tft.refresh_state()
        self.assertEqual((state["set"], state["activeSet"], state["activePatch"]), (19, 18, "18.4b"))
        self.assertEqual(json.loads(self.marker.read_text())["patch"], "18.4b")


class TestIconsAndMeta(unittest.TestCase):
    def test_a_snapshot_without_communitydragon_takes_metatft_icons_by_api_name(self):
        units, traits, items = tft.ui_icons(ARCHIVED, items=True)
        self.assertEqual(units["DA_19_Ahri"], "https://cdn.metatft.com/file/metatft/champions/da_19_ahri.png")
        self.assertEqual(units["DA_Akali_TrueDamage19"],
                         "https://cdn.metatft.com/file/metatft/champions/da_akali_truedamage19.png")
        self.assertEqual(traits["DA_KDA19"], "https://cdn.metatft.com/file/metatft/traits/da_kda19.png")
        self.assertEqual(items["DA_InfinityEdge"], "https://cdn.metatft.com/file/metatft/items/da_infinityedge.png")
        self.assertTrue(all(units.values()) and all(traits.values()) and all(items.values()))
        self.assertEqual(set(units), set(ARCHIVED.units))
        self.assertEqual(tft.ui_icons(ARCHIVED), (units, traits))

    def test_an_archived_set_resolves_exactly_as_before(self):
        units, traits, items = tft.ui_icons(SET18, items=True)
        self.assertEqual(tft.ui_icons(SET18), (units, traits))
        for url in [*units.values(), *traits.values()]:
            self.assertTrue(url.startswith("https://raw.communitydragon.org/latest/game/assets/"), url)
        self.assertFalse(any("metatft" in (url or "") for url in items.values()))

    def test_only_api_names_become_metatft_urls(self):
        for api in ("da_x/../y", "DA X", "", None, "https://example.com/a.png"):
            self.assertIsNone(tft.metatft_image_url("champions", api))
        self.assertIsNone(tft.metatft_image_url("augments", "DA_X"))

    def test_api_meta_carries_the_labels_and_icons(self):
        with patch.object(tft, "check_drivers_modeled", return_value=[]):
            meta = tft.api_meta(ARCHIVED)
        self.assertEqual((meta["set"], meta["patch"], meta["pbe"], meta["unverified"], meta["setStart"]),
                         (19, "19.1", True, True, False))
        self.assertEqual(meta["release"], ARCHIVED_RELEASE)
        self.assertTrue(all(u["icon"].startswith("https://cdn.metatft.com/") for u in meta["units"]))
        self.assertTrue(all(t["icon"].startswith("https://cdn.metatft.com/") for t in meta["traits"]))
        self.assertEqual(set(meta["itemIcons"]), {i["api"] for i in meta["items"]})
        set18 = tft.api_meta(SET18)
        self.assertEqual((set18["pbe"], set18["unverified"], set18["setStart"]), (False, False, False))


class TestCli(unittest.TestCase):
    def run_cli(self, *argv):
        out = io.StringIO()
        with patch.object(sys, "argv", ["cli.py", *argv]), contextlib.redirect_stdout(out):
            try:
                cli.main()
            except SystemExit as stop:
                return stop.code, out.getvalue()
        return 0, out.getvalue()

    def test_set_defaults_and_help_follow_default_set(self):
        for command in ("fetch", "refresh", "check", "units", "sim", "top", "warm"):
            with self.subTest(command=command):
                code, text = self.run_cli("tft", command, "--help")
                self.assertEqual(code, 0)
                self.assertIn(f"(default {tft.DEFAULT_SET})", " ".join(text.split()))
        with patch.object(tft, "cmd_warm") as warm:
            self.run_cli("tft", "warm")
            self.run_cli("tft", "warm", "--set", "19", "--unit", "ashe")
        self.assertEqual([(c.args[0].set, c.args[0].unit) for c in warm.call_args_list],
                         [(tft.DEFAULT_SET, None), (19, "ashe")])

    def test_warming_another_set_does_not_prune_the_default_sets_cells(self):
        other = 19 if tft.DEFAULT_SET != 19 else 18
        with patch.object(tft, "warm", return_value=0) as warm, contextlib.redirect_stdout(io.StringIO()):
            tft.cmd_warm(SimpleNamespace(set=other, unit=None))
            tft.cmd_warm(SimpleNamespace(set=tft.DEFAULT_SET, unit=None))
        self.assertEqual([(c.kwargs["snap"].set_no, c.kwargs["prune"]) for c in warm.call_args_list],
                         [(other, False), (tft.DEFAULT_SET, True)])

    def test_an_ambiguous_unit_is_one_line_listing_the_candidates(self):
        result = subprocess.run([sys.executable, "cli.py", "tft", "sim", "akali", "--set", "19"],
                                cwd=tft.BASE_DIR, capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(result.stderr.strip().splitlines()[-1],
                         "'akali' names 2 units in set 19 patch 19.1: DA_AkaliKDA19 (akalikda), "
                         "DA_Akali_TrueDamage19 (akalitruedamage)")
        code, _ = self.run_cli("tft", "top", "nobody", "--set", "19")
        self.assertEqual(code, "no unit 'nobody' in set 19 patch 19.1")
        code, _ = self.run_cli("tft", "sim", "ashe", "--set", "19", "--items", "Nothing Here")
        self.assertEqual(code, "no item 'Nothing Here' in set 19 patch 19.1")

    def test_star_levels_come_from_the_data_and_the_sets_rules(self):
        code, _ = self.run_cli("tft", "sim", "ashe", "--set", "19", "--star", "5")
        self.assertEqual(code, "Ashe has star levels 1 to 4 in the data; --star 5 is not one")
        code, text = self.run_cli("tft", "sim", "baron nashor", "--set", "19", "--star", "3")
        self.assertEqual(code, 0)
        self.assertIn("ranks 7-cost units at 1★/2★ only; 3★ is a what-if", text)
        self.assertIn("Baron Nashor 3★", text)

    def test_the_refresh_script_follows_the_default_set(self):
        script = (Path(tft.BASE_DIR) / "web" / "ops" / "refresh-tft.sh").read_text()
        self.assertEqual(script.rstrip().splitlines()[-1], "exec python3 cli.py tft refresh")


if __name__ == "__main__":
    unittest.main()
