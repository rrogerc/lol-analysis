"""Teamfight Tactics build math: optimal item combinations per unit, from
first principles: no match data.

Numbers come from data, mechanics from code:

- tft/data/set<N>/<patch>/metatft.json: MetaTFT's public lookup file for
  the set: every unit's base stats, per-star curve tables and ability
  formulas (Riot's own calculation terms), every item's stat line and
  curve table, every trait's per-breakpoint values, and Riot's role tags.
  The current CommunityDragon export lacks Set 18's ability calculations;
  this structured lookup supplies them, with live corrections below.
- communitydragon.json: the archived Set 18 export for asset references
  and source comparison. Its base stats can lag hotfixes, so they never
  silently replace the corrected simulation inputs.
- tft/data/set<N>/<patch>/bins.json: per-unit timings distilled from
  Community Dragon's character bins: ability cast time, attack windup.
- tft/data/set<N>/<patch>/patchnotes.json: every "old ⇒ new" line of the
  patch's notes, so `cli.py tft check` can flag a snapshot value the notes
  say has changed (MetaTFT's file has lagged the live patch before).
- tft/data/set<N>/<patch>/overrides.json: corrections with provenance,
  applied on top of that patch's snapshot (typically: patch-note values
  the snapshot doesn't have yet). Automatic refreshes reconcile them
  against new notes and source changes before carrying them forward.
- tft/data/set<N>/item-effects.json, trait-effects.json: which item
  passives and trait bonuses the engine models, as references to the
  data's own rows (so a number change in the data flows through).
- tft/data/set<N>/kits.json and kits.d/*.json: per-unit model notes, the
  area radii Riot states only in tooltip prose, and DoT hit periods. kits.d/
  holds one fragment per slice of drivers while a set is being built
  (load_kits merges them).
- tft/data/set<N>/cast-timing.json: every unit's cast and attack timeline
  (cast animation, channel, when the ability takes effect, attack delay
  and recovery), transcribed from TFTraits: a third-party source adopted
  as a model rule, not verified in game.
- tft/engine/: the compiled engine (Rust, imported as lol_tft from
  tft/lol_tft.abi3.so; web/ops/build-engine.sh builds it): the
  fight, the item and trait effects, and one short driver per unit: the
  ability's shape (how many targets, over how long, what repeats), reading
  its numbers from the unit's calcs and curve rows. This module resolves
  every number the data holds into a spec the engine consumes (kit_spec,
  item_spec, trait_spec, cell_spec), so numbers stay data and mechanics
  stay code.

The fight is a unit's mana cycle against stat dummies derived from
the set's own units: attacks at the unit's attack speed grant role-based
mana, the ability casts when the bar fills: for the length of its cast
animation (and channel) the unit neither attacks nor gains mana, then a
fresh attack starts: damage goes through the
armor/MR formula with sunder, shred, crit, Precision and post-mitigation
damage amp. The benchmark has four frontliners screening two backliners.
"clump" puts the frontliners in adjacent lanes; "spread" separates them
by two lanes. An ability's stated radius determines which positions it
reaches. Nearby-only effects cover the frontline, global spells reach all
six, and nearest-N spells keep their stated target count. The carry
leaderboard uses only the clumped benchmark.
Carry and fighter targets start with permanent Sunder and Shred supplied
by the rest of the team. Reapplying the same effect does not reduce their
resistances again; the strongest active percentage applies.

What a unit is scored on follows Riot's role label for it (the second word
of "Attack Caster", "Magic Tank", …):

- Marksman, Caster, Specialist: a carry: the dummies never hit back and
  the build is ranked by the time to kill all six, then by damage.
- Fighter, Assassin: a frontliner: the four frontliners hit back with the
  set's median attacks and abilities and the unit can die; the backline is
  a damage target only. Ranked by kill time, then by damage dealt before
  dying.
- Tank: the same four frontliners screen two backline damage dealers.
  Nearby effects reach the frontline; here the backline applies physical,
  mixed, or magic-burst pressure, with continuous Wound, Sunder and Shred. Builds rank by hold
  time, including on-death bodies. Survivors of the 60-second benchmark
  are compared again at twice the damage; surviving both is a tie.

Every 3-item combination is simulated and ranked that way.
"""

import glob
from contextvars import ContextVar
from functools import lru_cache
import hashlib
import itertools
import json
import math
import os
import re
import statistics
import sys
import time
import urllib.request
from urllib.error import HTTPError
import shutil
import tempfile
from types import SimpleNamespace
from datetime import datetime, timezone
from html import unescape
from html.parser import HTMLParser

from web.db import BASE_DIR, OPS_STATE_DIR
from tft import update as tft_update

TFT_DATA_DIR = os.path.join(BASE_DIR, "tft", "data")
TFT_ENGINE_DIR = os.path.join(BASE_DIR, "tft", "engine")
CACHE_DIR = os.path.join(BASE_DIR, ".cache", "tft")
REFRESH_STATE_FILE = os.path.join(OPS_STATE_DIR, "refresh-tft.json")
REFRESH_HISTORY_LIMIT = 10
# Match the user service's RestartSec; longer server delays use the stored guard.
REFRESH_RETRY_DELAY_SECONDS = 5 * 60
_FETCH_PROGRESS = ContextVar("tft_fetch_progress", default=None)
DEFAULT_SET = 19

METATFT_URL = "https://data.metatft.com/lookups/TFTSet{set}_latest_en_us.json"
CDRAGON_BIN = ("https://raw.communitydragon.org/latest/game/characters/"
               "{name}.cdtb.bin.json")
CDRAGON_TFT = "https://raw.communitydragon.org/latest/cdragon/tft/en_us.json"
# Before a set has Riot notes it exists only on PBE, where CommunityDragon
# would export it first.
CDRAGON_PBE_BIN = ("https://raw.communitydragon.org/pbe/game/characters/"
                   "{name}.cdtb.bin.json")
CDRAGON_PBE_TFT = "https://raw.communitydragon.org/pbe/cdragon/tft/en_us.json"
# Icons by api name, lowercased: kind is champions, traits or items. For a
# snapshot with no CommunityDragon export (ui_icons).
METATFT_ICON_URL = "https://cdn.metatft.com/file/metatft/{kind}/{api}.png"
DATA_CHANGE_HISTORY = 10   # change records a snapshot's meta.json keeps (tft_update.data_changes)
PATCH_NOTES_INDEX = "https://teamfighttactics.leagueoflegends.com/en-us/news/game-updates/"
PATCH_NOTES_URL = PATCH_NOTES_INDEX + "teamfight-tactics-patch-{slug}/"
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) lol-analysis/0.1 (+github.com/rrogerc/lol-analysis)"

# --- the rules of the set that are not in the data ------------------------
AD_PER_STAR = 1.5      # attack damage multiplies by this per star above one
HP_PER_STAR = 1.8      # max health likewise
AS_CAP = 5.0           # attacks per second, soft cap
# Crit chance over 100% becomes crit damage at this rate: Riot's patch 12.23
# introduced the conversion "at a 2:1 ratio" (0.5), patch 13.18 raised it
# "from 50% to 80% conversion": the latest primary statement. TFTips' Set 18
# page says x0.5 and the wiki's stale wording reads as 1:1 (this constant's
# old value). Unverified for Set 18; the engine's fight.rs carries the number.
CRIT_EXCESS_TO_DAMAGE = 0.8
# The flat cast rules, for the units cast-timing.json has no timeline for
# (the manaless kits, summons, synthetic fixtures) and for the dummies:
MANA_LOCK_S = 1.0      # no mana for a second after a cast starts
CAST_TIME_DEFAULT = 0.25  # when the character bin has no cast time
# cast-timing.json's lock rules that are a fixed time from the start of the
# cast, which the engine applies itself; the others (effectDuration,
# shieldHolds, empoweredAttacks, none) follow the fight and are the driver's.
FIXED_LOCK_RULES = ("castAnimation", "channel", "untilEffectEnds")
TICK_S = 0.25          # granularity of regen, burns and timed stacks
# fighters gain attack speed by stage: "5-30% (based on Stage)"; the
# per-stage curve is patch 15.4's "Stage 2-6: 5/10/20/30/30%"
FIGHTER_AS_BY_STAGE = {1: 0.05, 2: 0.05, 3: 0.10, 4: 0.20, 5: 0.30, 6: 0.30}
STAGE = 4              # fighters' role bonus scales with the stage
# per-role mana per attack (Riot's role descriptions); casters also regenerate
ROLE_MANA = {"Assassin": 10, "Fighter": 10, "Marksman": 10, "Caster": 7,
             "Tank": 5}
CASTER_MANA_REGEN = 2.0
# tanks also "gain Mana from taking damage": the long-standing community
# formula, 1% of pre-mitigation plus 3% of post-mitigation damage, capped
# per hit (Riot publishes no numbers for it)
TANK_MANA_PER_PREMIT = 0.01
TANK_MANA_PER_POSTMIT = 0.03
TANK_MANA_PER_HIT_CAP = 42.5
# assassins "take 15% less damage from all enemies except the current target"
ASSASSIN_OFFTARGET_REDUCTION = 0.15
PRISMATIC_STYLE = 5    # trait breakpoint styles at or above this are chase tiers

FIGHT_DURATION = 30.0  # carries and frontliners: six finite targets
TANK_DURATION = 60.0   # tanks are scored on how long they last, so longer
# User-selected shared approximation, not a decoded champion animation.
# Applies to the first engagement and each current-target death, at equipped
# range <= 2. Cooldowns overlap; immortal composition probes stay stationary.
MELEE_REPOSITION_SECONDS = 0.5
DUMMY_STAR = 2
# The first enemy is a tougher benchmark; the other slots keep set medians.
FRONT_TANK_DEFENSES = {"hp": 3000, "armor": 110, "mr": 110}
BOARD_SIZE = 8         # the enemy board at STAGE: what a tank ("more likely
                       # to be targeted") is hit by; a fighter fights the
                       # four dummies in front of it
CACHED_ROWS = 250
CORE_TOLERANCE_PCT = 5.0
CORE_CANDIDATES = 6

# One formation for every fight: four nearest frontliners screen two damage
# dealers. Only the frontline is within reach of a nearby area effect, so an
# ability's own radius is what a clump can and cannot cover; whole-board and
# nearest-N spells still reach the backline (Roger's call, 2026-09-21: the
# damage board used to be three dummies all inside every 1-hex effect, which
# paid an area unit for covering every enemy that had to die).
# Carry pressure is calibrated with itemized references in the Rust engine;
# the three tank presets vary backline damage type/timing at one DPS budget.
FRONTLINERS = 4
BACKLINERS = 2
# Where those slots stand, so an ability with a stated radius measures a
# formation instead of a boolean. Lanes run across the board and rows back
# from the frontline; the distance between two slots is |dlane| + |drow|.
# Clumped frontliners stand shoulder to shoulder, spread ones two hexes
# apart, and the backline sits BACK_ROW rows behind either way. Real hex
# movement is not simulated and the epicenter is always the current target,
# never the placement that would catch the most enemies: this is the same
# fixed-lane approximation the symmetric match already makes, one step less
# coarse than the nearby flag it replaces for those abilities.
FRONT_LANES = {"clump": (2, 3, 4, 5), "spread": (0, 2, 4, 6)}
# Archived composition probes and mechanics fixtures retain their original
# three-frontliner positions; they do not define the active benchmark.
LEGACY_FRONT_LANES = {"clump": (2, 3, 4), "spread": (0, 3, 6)}
BACK_LANES = {"clump": (2, 4), "spread": (1, 5)}
BACK_ROW = 2
TANK_REFERENCE_DURATION = 20.0
# The two itemized 2★ carries whose measured damage sizes the tank
# benchmark's backline (tank_threats), per set: a 4-cost Attack Marksman with
# Guinsoo's, Kraken's and Infinity Edge and a 4-cost Magic Caster with
# Shojin, Jeweled Gauntlet and Archangel's. Set 18's pair was chosen by hand
# and nothing recorded why those two; Set 19's is PROVISIONAL, picked to the
# same description (the set's first 4-cost Attack Marksman by name, and Ahri
# again) so the benchmark runs at all. Their drivers are still stubs, so the
# budget they measure is plain attacks until slice c4a fills them in, and it
# moves when it does: confirm the pair before any tank ranking is published.
TANK_REFERENCE_CARRIES = {
    18: (("Aphelios", ("DA_GuinsoosRageblade", "DA_KrakensFury", "DA_InfinityEdge")),
         ("Ahri", ("DA_SpearOfShojin", "DA_JeweledGauntlet", "DA_ArchangelsStaff"))),
    19: (("DA_Jinx19", ("DA_GuinsoosRageblade", "DA_KrakensFury", "DA_InfinityEdge")),
         ("DA_19_Ahri", ("DA_SpearOfShojin", "DA_JeweledGauntlet", "DA_ArchangelsStaff"))),
}
TANK_THREATS = {
    "mixed": {"label": "Mixed damage", "attackShare": 0.5,
              "spellPhysicalShare": 0.0, "attackInterval": 1.0,
              "castInterval": 4.0, "burst": False,
              "description": "Frontliners screen carries dealing half physical attacks and half staggered magic spells."},
    "physical": {"label": "Physical attacks", "attackShare": 0.85,
                 "spellPhysicalShare": 1.0, "attackInterval": 0.75,
                 "castInterval": 4.0, "burst": False,
                 "description": "Frontliners screen carries dealing physical damage: 85% attacks and 15% spells."},
    "magic": {"label": "Magic burst", "attackShare": 0.15,
              "spellPhysicalShare": 0.0, "attackInterval": 1.5,
              "castInterval": 4.0, "burst": True,
              "description": "Frontliners screen carries dealing 15% physical attacks and 85% magic damage in four-second bursts."},
}
# Game values come from the corrected snapshot, just like item passives.
# These benchmark debuffs have full uptime from combat start. They reduce
# healing and total resists, without reducing shields or granting extra burn.
TANK_DEBUFF_ROWS = {
    "wound": ("DA_Morellonomicon", "WoundPercent"),
    "sunder": ("DA_LastWhisper", "SunderPercent"),
    "shred": ("DA_VoidStaff", "ShredPercent"),
}

# What a unit is scored on, from the team-role half of Riot's label
# ("Attack Fighter" -> Fighter). recommendedItems can point a Specialist
# at another role's table; that wins (Master Yi and Gnar itemize as Fighters,
# Caitlyn as a Marksman).
OBJECTIVE_BY_KIND = {"Tank": "tank", "Fighter": "fighter", "Assassin": "fighter",
                     "Marksman": "carry", "Caster": "carry", "Specialist": "carry"}
OBJECTIVES = {
    "carry": "four frontliners screen two backliners and none of them hit back; an ability with a stated radius reaches the slots within it (kits.json records each one and its source), a line or a cone reaches the packed frontline, whole-board spells reach all six, and nearest-N spells keep their stated target count; ranked by time to kill all six, then damage dealt",
    "fighter": "four frontliners screen two backliners; only the frontline hits back and the unit can die; ranked by kill time, then damage dealt before dying",
    "tank": "four frontliners screen two backline damage dealers, with continuous heal cut, Sunder and Shred; an ability with a stated radius reaches the slots within it (kits.json records each one and its source), a line or a cone reaches the packed frontline, whole-board spells reach all six, and nearest-N spells keep their stated target count; the backline keeps attacking; ranked by hold time including on-death bodies, with 60-second survivors compared at double damage and builds surviving both tied",
}
PRESSURED = ("fighter", "tank")   # objectives whose fights have the dummies attacking

# Scenario axes. A cell is one (star, geometry, trait context). Every unit
# is simulated at 1★ and 2★, the 1–3 costs at 3★ as well: a 3★ 4- or
# 5-cost is an auto-win, not a build question (Roger's call, 2026-09-05).
STARS = (1, 2, 3)
# Set 19 adds cost 7 (four units, sold from the 5-cost shop tier with a
# 5-cost's pool of nine copies): the same call as a 5-cost, only more so. Any
# cost this table does not name gets 1★ and 2★ too (unit_stars).
STARS_BY_COST = {1: (1, 2, 3), 2: (1, 2, 3), 3: (1, 2, 3), 4: (1, 2), 5: (1, 2), 7: (1, 2)}
GEOMETRIES = {
    "spread": "four frontliners two lanes apart; area hits depend on the spell radius",
    "clump": "four adjacent frontliners and two backliners; area hits depend on the spell radius",
}
TRAIT_CONTEXTS = {
    "bare": "no traits active",
    "low": "the unit's own modeled traits at their first breakpoint",
    "high": "the unit's own modeled traits at their highest breakpoint",
}


def scenarios():
    """{key: scenario} in warm order: every star level any unit is
    simulated at, both geometries, three trait contexts. `unit_scenarios`
    picks a unit's own cells out of these."""
    out = {}
    for star in STARS:
        for geo in GEOMETRIES:
            for ctx in TRAIT_CONTEXTS:
                key = f"s{star}-{geo}-{ctx}"
                out[key] = {"key": key, "star": star, "geometry": geo,
                            "traits": ctx, "threat": "mixed",
                            "label": f"{star}★ · {geo} · traits {ctx}"}
                for threat, profile in TANK_THREATS.items():
                    if threat != "mixed":
                        variant = f"{key}-{threat}"
                        out[variant] = {**out[key], "key": variant, "threat": threat,
                                        "label": f"{out[key]['label']} · {profile['label']}"}
    return out


def fight_duration(unit):
    return TANK_DURATION if unit["objective"] == "tank" else FIGHT_DURATION


SCENARIOS = scenarios()


def unit_stars(unit):
    """The star levels a unit is simulated at, by its cost."""
    return STARS_BY_COST.get(unit["cost"], (1, 2))


def unit_scenarios(unit):
    """The cells a unit has: its star levels × geometries × trait
    contexts, with three incoming damage profiles for tanks."""
    stars = unit_stars(unit)
    return {k: sc for k, sc in SCENARIOS.items() if sc["star"] in stars
            and (unit["objective"] == "tank" or sc["threat"] == "mixed")}


# ---------------------------------------------------------------------------
# snapshots: fetch and load
# ---------------------------------------------------------------------------

def _fetch_response(url):
    """Retry only transport operations; callers parse the returned raw bytes."""
    last_retry = None

    def retry(event):
        nonlocal last_retry
        last_retry = event
        cause = f"HTTP {event['status']}" if event["status"] else event["errorType"]
        print(f"TFT download {event['url']}: {cause} on attempt "
              f"{event['attempt']}/{event['maxAttempts']}; retrying in {event['delay']:g}s.", flush=True)
        report = _FETCH_PROGRESS.get()
        if report:
            report(transport={"state": "retrying", **event})

    try:
        response = tft_update.get(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"},
                                opener=urllib.request.urlopen, on_retry=retry)
    except urllib.error.URLError as error:
        # Distinguish an exhausted GET from, for example, a warm-time timeout.
        error.tft_fetch_error = True
        raise
    if last_retry and (report := _FETCH_PROGRESS.get()):
        report(transport={"state": "recovered", "url": last_retry["url"],
                          "attempts": response.attempts, "maxAttempts": last_retry["maxAttempts"]})
    return response


def fetch_bytes(url):
    return _fetch_response(url).body


def fetch_json(url):
    return json.loads(fetch_bytes(url))


def json_hash(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def set_dir(set_no):
    return os.path.join(TFT_DATA_DIR, f"set{set_no}")


def patch_dirs(set_no):
    """Archived patches of a set, oldest first."""
    d = set_dir(set_no)
    if not os.path.isdir(d):
        return []
    return sorted((p for p in os.listdir(d)
                   if re.fullmatch(r"\d+\.\d+[a-z]?", p)
                   and os.path.exists(os.path.join(d, p, "metatft.json"))
                   and os.path.exists(os.path.join(d, p, "meta.json"))),
                  key=tft_patch_key)


def tft_patch_key(patch):
    """Order TFT hotfixes after their base patch, before the next patch."""
    match = re.fullmatch(r"(\d+)\.(\d+)([a-z]?)", patch)
    if not match:
        raise ValueError(f"invalid TFT patch {patch!r}; expected e.g. 18.1d")
    major, minor, suffix = match.groups()
    return int(major), int(minor), ord(suffix) - ord("a") + 1 if suffix else 0


_MID_PATCH_MAJOR = re.compile(r"mid-?\s*patch\s+updates?", re.I)
_DATED_HEADING = re.compile(r"(?:january|february|march|april|may|june|july|august|september|october|"
                            r"november|december)\s+\d{1,2}(?:st|nd|rd|th)?\b", re.I)


class PatchNotesParser(HTMLParser):
    """Keep update dates, sections and parent item names with each change.

    Riot has used two shapes for a hotfix block. 18.1: <h2>Mid-Patch Updates</h2>
    with one <h3> per dated update and <h4> sections beneath it. 18.2:
    <h2>MID-PATCH UPDATE</h2> with the date as an <h4> ("SEPTEMBER 14") ahead of
    the <h4> sections; 18.4 uses the ordinal date "OCTOBER 7TH" in that shape.
    Both are a dated update: the second shape used to leave
    `updates` empty, so the 18.2 hotfix kept the label 18.2 and its notes reached
    the reconciler as an unlabelled same-patch revision.
    """

    def __init__(self):
        super().__init__()
        self.major = self.section = self.update = ""
        self.heading = None
        self.heading_text = []
        self.updates = []
        self.entries = []
        self.stack = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        if self.skip:
            return
        if tag in ("h2", "h3", "h4"):
            self.heading, self.heading_text = tag, []
        elif tag == "li":
            parent = " ".join("".join(self.stack[-1]["text"]).split()).rstrip(":") if self.stack else ""
            if self.stack and self.stack[-1]["parent"]:
                parent = self.stack[-1]["parent"] + " " + parent
            self.stack.append({"text": [], "parent": parent, "section": self.section,
                               "update": self.update, "major": self.major})
        elif tag == "br" and self.stack:
            self.stack[-1]["text"].append(" ")

    def handle_data(self, data):
        if self.skip:
            return
        if self.heading:
            self.heading_text.append(data)
        if self.stack:
            self.stack[-1]["text"].append(data)

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
            return
        if self.skip:
            return
        if tag == self.heading:
            label = " ".join("".join(self.heading_text).split())
            mid_patch = bool(_MID_PATCH_MAJOR.fullmatch(self.major.strip()))
            if tag == "h2":
                self.major = self.section = label
                self.update = ""
            elif mid_patch and (tag == "h3" or _DATED_HEADING.match(label)):
                # Any <h3> names an update (Riot has also written "18.1e UPDATE");
                # a lower heading does only when it is a date, never a section.
                self.update = label
                if label and label not in self.updates:
                    self.updates.append(label)
            else:
                self.section = label
            self.heading = None
        elif tag == "li" and self.stack:
            entry = self.stack.pop()
            entry["text"] = " ".join("".join(entry["text"]).split())
            self.entries.append(entry)


def patch_entry_changes(entry):
    """Extract each numeric statement, retaining nested labels and context.

    A form label can itself contain a colon ("Master Yi AP Form: Ability
    Damage: ..."). Stop extending the label once the old value starts with
    a number; expressions such as ratios remain intact for review.
    """
    text = entry["text"]
    changes = []
    for part in re.split(r"\.\s+(?=[A-Z][^⇒]*?:)", text):
        match = re.fullmatch(r"(.+?):\s*(.*?)\s*⇒\s*(.+)", part)
        if not match:
            continue
        what, old, new = match.groups()
        while ":" in old and not re.match(r"^[+-]?(?:\d|\.\d)", old.lstrip()):
            qualifier, old = old.split(":", 1)
            what += ": " + qualifier.strip()
            old = old.strip()
        if entry.get("parent"):
            what = entry["parent"] + " " + what
        changes.append({"what": what, "old": old, "new": new,
                        **{key: entry.get(key, "") for key in ("section", "update", "major")}})
    return changes


def patch_notes_document(html, base_patch):
    """Riot lists newest hotfix sections first; first update is B, then C/D."""
    parser = PatchNotesParser()
    parser.feed(html)
    explicit = re.findall(rf"\b{re.escape(base_patch)}([b-z])\b", unescape(html), re.I)
    suffix = max((s.lower() for s in explicit), default="")
    if not suffix and parser.updates:
        suffix = chr(ord("a") + len(parser.updates))
    patch = base_patch + suffix
    changes = []
    # Riot rotates the recommendations beneath the article independently
    # of patch changes. Only the article's own sections belong to the audit.
    entries = [entry for entry in parser.entries if entry["major"]
               and entry["major"].lower() != "related articles" and entry["text"]]
    for entry in entries:
        changes.extend(patch_entry_changes(entry))
    # A set's launch article can have bullets and no arrow line; whether that
    # is enough is the reconciler's call (reconcile requires changes,
    # reconcile_launch does not). A page with no bullets is not an article.
    if not changes and not entries:
        raise ValueError("Riot patch notes contained no readable balance changes")
    return {"patch": patch, "basePatch": base_patch, "updates": parser.updates,
            "revisionSource": "explicit label" if explicit else "dated mid-patch update sequence",
            "url": PATCH_NOTES_URL.format(slug=base_patch.replace(".", "-")),
            "changes": changes, "notes": entries}


def latest_patch_slug(set_no):
    """The newest `teamfight-tactics-patch-<set>-<n>` on the news index."""
    html = fetch_bytes(PATCH_NOTES_INDEX).decode("utf-8", "ignore")
    slugs = set(re.findall(rf"teamfight-tactics-patch-({set_no}-\d+)", html))
    if not slugs:
        return None
    return max(slugs, key=lambda s: int(s.split("-")[1]))


def fetch_source(url):
    response = _fetch_response(url)
    raw = response.body
    source = {"url": url, "lastModified": response.headers.get("Last-Modified"),
              "sha256": hashlib.sha256(raw).hexdigest()}
    return json.loads(raw), source


def communitydragon_set(data, set_no):
    sets = [s for s in data.get("setData", []) if s.get("number") == set_no]
    if len(sets) != 1:
        raise ValueError(f"expected one CommunityDragon set {set_no}, found {len(sets)}")
    selected = sets[0]
    item_ids = set(selected.get("items", []))
    return {"set": set_no, "mutator": selected.get("mutator"),
            "champions": selected["champions"], "traits": selected["traits"],
            "items": [item for item in data.get("items", []) if item["apiName"] in item_ids]}


def distill_bin(b):
    """The few timings we need from a character bin."""
    out = {"castTime": None, "attackWindup": None, "missileSpeed": None}
    for key, v in b.items():
        if not isinstance(v, dict) or v.get("__type") != "SpellObject":
            continue
        sp = v.get("mSpell") or {}
        leaf = key.split("/")[-1]
        if leaf.endswith("Spell") or "Ability" in leaf:
            if sp.get("mCastTime") is not None:
                out["castTime"] = sp["mCastTime"]
        elif leaf.endswith("BasicAttack"):
            out["attackWindup"] = sp.get("spellCastTime")
            out["missileSpeed"] = sp.get("missileSpeed")
    return out


def _exchange_directories(left, right):
    """Atomically replace an existing archive on Linux, including on SIGKILL."""
    import ctypes
    libc = ctypes.CDLL(None, use_errno=True)
    renameat2 = libc.renameat2
    renameat2.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int,
                         ctypes.c_char_p, ctypes.c_uint]
    renameat2.restype = ctypes.c_int
    if renameat2(-100, os.fsencode(left), -100, os.fsencode(right), 2):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), right)


def lookup_release(data):
    """(patch, build) that the lookup's release string names:
    "rls-19.1.0.6045507.Set19.Shipping.pbe" is ("19.1", 6045507). (None,
    None) when it names none. MetaTFT extracts every lookup from the PBE
    client, live sets included (every Set 18 lookup says "pbe"), so the
    string dates the data; it never says whether the set is live."""
    release = str((data.get("_metadata") or {}).get("release") or "")
    match = re.match(r"rls-(\d+)\.(\d+)\.\d+\.(\d+)", release)
    if not match:
        return None, None
    return f"{match.group(1)}.{match.group(2)}", int(match.group(3))


def pbe_notes(patch):
    """patchnotes.json for a snapshot Riot has published no notes for."""
    return {"patch": patch, "basePatch": patch, "updates": [], "url": None, "changes": [], "notes": [],
            "revisionSource": "pbe: Riot has published no patch notes for this set yet"}


def _set_history(set_no):
    """What the set's archived snapshots had: an audit (so the set has been
    live and checked against notes) and a CommunityDragon export."""
    archived = patch_dirs(set_no)
    had = lambda name: any(os.path.exists(os.path.join(set_dir(set_no), p, name)) for p in archived)
    return {"audited": had("audit.json"), "communitydragon": had("communitydragon.json")}


def _fetch_lookup(set_no):
    print(f"Fetching MetaTFT lookup for set {set_no} …")
    data, source = fetch_source(METATFT_URL.format(set=set_no))
    if data.get("_metadata", {}).get("set") != f"TFTSet{set_no}":
        raise ValueError("the lookup returned the wrong TFT set")
    units = real_units(data)
    if not units:
        raise ValueError("the lookup contains no shop champions")
    print(f"  {len(units)} units, {len(data['items'])} items, "
          f"{len(data['traits'])} traits; MetaTFT stamp: "
          f"{data.get('_metadata', {}).get('patch')} generated "
          f"{data.get('_metadata', {}).get('generated')}")
    source["use"] = "stats, roles and ability/item/trait calculations, with audited corrections"
    return data, source


def _publication_summary(set_no, patch, problems):
    shown = "; ".join(problems[:3]) + (f"; and {len(problems) - 3} more" if len(problems) > 3 else "")
    return (f"Set {set_no} patch {patch} cannot be published ({len(problems)} problem"
            f"{'s' if len(problems) != 1 else ''}): {shown}. `cli.py tft check --set {set_no}` "
            "lists them all; the dashboard keeps its current publication.")


def cmd_fetch(args, *, automatic=False, prepare=None, progress=None):
    """Fetch, validate and publish; prepare can warm staged data first.

    With Riot notes for the patch the snapshot is reconciled against them
    (automatic runs; the set's first notes by tft_update.reconcile_launch) or
    needs an audit. A set with no notes yet that has never had an audited
    snapshot is on PBE: the lookup's release names the patch, the snapshot is
    recorded as PBE and unverified, and its changes against the previous one
    are recorded instead of reviewed. Every snapshot then has to pass
    check_publication; an automatic or preparing run refuses one that fails.
    """
    report = progress or (lambda **fields: None)
    set_no = args.set
    history = _set_history(set_no)
    previous = load_snapshot(set_no) if automatic and patch_dirs(set_no) else None
    requested = args.patch
    notes = base_patch = None
    if requested:
        tft_patch_key(requested)
        base_patch = re.sub(r"[a-z]$", "", requested)
    else:
        slug = latest_patch_slug(set_no)
        if slug:
            base_patch = slug.replace("-", ".")
        elif history["audited"]:
            sys.exit(f"No patch notes found for set {set_no} on the news "
                     f"index: pass --patch explicitly (e.g. {set_no}.1).")
    if base_patch is not None:
        if int(base_patch.split(".")[0]) != set_no:
            raise ValueError(f"patch {base_patch} does not belong to set {set_no}")
        print(f"Fetching Riot's patch {base_patch} notes and mid-patch updates …")
        try:
            html = fetch_bytes(PATCH_NOTES_URL.format(slug=base_patch.replace(".", "-")))
        except HTTPError as error:
            # A set's first notes appear shortly before it goes live: until
            # then it is on PBE. A set that has been live always has notes.
            if error.code != 404 or history["audited"]:
                raise
            print(f"  no notes for {base_patch} yet (HTTP 404): treating set {set_no} as PBE")
            html = None
        if html is not None:
            notes = patch_notes_document(html.decode("utf-8"), base_patch)
    pbe = notes is None
    data = lookup_source = None
    if pbe:
        data, lookup_source = _fetch_lookup(set_no)
        patch, _ = lookup_release(data)
        if requested and patch not in (None, base_patch):
            raise ValueError(f"the lookup describes {patch}, not requested {requested}")
        patch = patch or base_patch
        if patch is None:
            raise ValueError(f"Riot has no notes for set {set_no} and the lookup names no release: "
                             f"pass --patch (e.g. {set_no}.1)")
        if requested and requested != patch:
            raise ValueError(f"set {set_no} has no notes yet, so there is no hotfix {requested}; use {patch}")
        tft_patch_key(patch)
        if int(patch.split(".")[0]) != set_no:
            raise ValueError(f"the lookup's release {patch} does not belong to set {set_no}")
        print(f"No Riot notes for set {set_no} yet: PBE snapshot {patch} from release "
              f"{data.get('_metadata', {}).get('release')}")
    else:
        patch = notes["patch"]
    report(phase="fetching", targetPatch=patch, message=f"Downloading data for {patch}.")
    if automatic and previous is not None and tft_patch_key(patch) < tft_patch_key(previous.patch):
        raise tft_update.ReviewRequired(
            f"The source reports older patch {patch}; keeping {previous.patch} and retrying on the next check.")
    if requested and not pbe and requested not in (base_patch, patch):
        raise ValueError(f"the current sources describe {patch}, not requested {requested}; "
                         "use an archived snapshot for historical patches")
    if automatic and pbe and previous is not None and previous.patch == patch:
        (_, build), (_, before) = lookup_release(data), lookup_release(previous.raw)
        if build is not None and before is not None and build < before:
            raise tft_update.ReviewRequired(
                f"The lookup reports older build {build} of {patch}; keeping build {before} and retrying on the next check.")
    out_dir = os.path.join(set_dir(set_no), patch)
    if os.path.exists(os.path.join(out_dir, "metatft.json")) and not args.force:
        print(f"Set {set_no} patch {patch} is already archived at "
              f"{os.path.relpath(out_dir)} (use --force to refetch).")
        return
    if data is None:
        data, lookup_source = _fetch_lookup(set_no)
    units = real_units(data)
    cdragon_url, bin_url = (CDRAGON_PBE_TFT, CDRAGON_PBE_BIN) if pbe else (CDRAGON_TFT, CDRAGON_BIN)
    print("Fetching CommunityDragon's set export for source comparison and assets …")
    cdragon_raw, cdragon_source = fetch_source(cdragon_url)
    cdragon_source["use"] = "asset references and cross-checks; ability calculations are incomplete"
    cdragon = None
    if history["communitydragon"] or any(s.get("number") == set_no for s in cdragon_raw.get("setData", [])):
        # A set the export has carried before must still be there.
        cdragon = communitydragon_set(cdragon_raw, set_no)
    else:
        # TFT left the League client in 18.6 and CommunityDragon's League tree
        # stops at Set 18: a set it never had is a missing source.
        cdragon_source["missing"] = (f"the export has no set {set_no} (checked "
                                     f"{datetime.now(timezone.utc).date().isoformat()})")
        print(f"  no set {set_no} in the export: recorded as a missing source")
    bins = {}
    if cdragon is None:
        print("Skipping character bins: they come from the same CommunityDragon tree, which has no export for this set.")
        bin_source = {"url": bin_url, "missing": "not requested: CommunityDragon has no export for this set"}
    else:
        print("Fetching character bins from Community Dragon …")
        for u in units:
            for asset in u.get("assetNames") or []:
                name = asset.lower()
                try:
                    bins[asset] = distill_bin(fetch_json(bin_url.format(name=name)))
                except HTTPError as e:
                    if e.code != 404:
                        raise
                    bins[asset] = {"error": "HTTP Error 404: Not Found"}
        ok = sum(1 for b in bins.values() if b.get("castTime") is not None)
        print(f"  {len(bins)} bins, {ok} with a cast time")
        bin_source = bin_url if not bins or any("error" not in b for b in bins.values()) \
            else {"url": bin_url, "missing": "every character bin returned HTTP 404"}
    meta = {"set": set_no, "patch": patch,
            "fetchedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "metatft": data.get("_metadata"),
            "sources": {"metatft": lookup_source, "communitydragon": cdragon_source,
                        "bins": bin_source, "patchNotes": notes["url"] if notes else None},
            "patchNotesUpdates": notes["updates"] if notes else []}
    if pbe:
        meta["pbe"] = True
        lookup_source["use"] = "stats, roles and ability/item/trait calculations (PBE: no notes to audit against)"
    # Download and check in a staging directory. A failed fetch/check must
    # never replace the snapshot that the dashboard is currently using.
    os.makedirs(set_dir(set_no), exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".fetch-", dir=set_dir(set_no)) as staging:
        downloaded = [("metatft.json", data), ("communitydragon.json", cdragon), ("bins.json", bins),
                      ("patchnotes.json", notes or pbe_notes(patch)), ("meta.json", meta)]
        for name, content in downloaded:
            if content is None:
                continue
            with open(os.path.join(staging, name), "w") as f:
                json.dump(content, f, separators=(",", ":"), sort_keys=True)
        # Corrections and the review are patch-specific. Never copy them
        # automatically to another patch/hotfix and call it verified.
        for name in ("overrides.json", "audit.json"):
            source = os.path.join(out_dir, name)
            if os.path.exists(source):
                shutil.copyfile(source, os.path.join(staging, name))
            elif automatic and name == "overrides.json" and previous is not None:
                source = os.path.join(previous.dir, name)
                if os.path.exists(source):
                    # Used only to evaluate the candidate. Reconciliation
                    # must validate every carried correction before publication.
                    shutil.copyfile(source, os.path.join(staging, name))

        def park():
            pending = os.path.join(set_dir(set_no), ".pending", patch)
            shutil.copytree(staging, pending, dirs_exist_ok=True)
            return pending

        def unsettled(snapshot):
            """Audit findings that are not current, plus any base-stat disagreement with
            the freshly downloaded CommunityDragon export that a reconciled audit does
            not know: the export can change while the lookup and the notes stand still."""
            findings, _ = check_patch_notes(snapshot)
            sources = check_sources(snapshot)
            return ([f for f in findings if f["status"] != "current"]
                    + [d for d in sources["disagreements"] if sources["audited"] and d["status"] == "unreviewed"])

        candidate = Snapshot(set_no, patch, directory=staging)
        if pbe:
            report(phase="validating", message=f"Checking PBE data for {patch}; Riot has no notes for it yet.")
        else:
            report(phase="validating", message=f"Checking {patch} against the active snapshot and patch notes.")
            needs_review = unsettled(candidate)
            if automatic and (not candidate.audit or needs_review):
                try:
                    if tft_update.launch_applies(previous, candidate, notes, set_audited=history["audited"]):
                        overrides, audit = tft_update.reconcile_launch(candidate, previous, notes)
                    else:
                        overrides, audit = tft_update.reconcile(candidate, previous, notes)
                        audit.setdefault("baselineReviewedAt", previous.audit.get("checkedAt"))
                    audit["checkedAt"] = meta["fetchedAt"]
                    # Keep the hand file's own notes (`_comment`) with its corrections.
                    staged = os.path.join(staging, "overrides.json")
                    kept = {}
                    if os.path.exists(staged):
                        with open(staged) as f:
                            kept = {k: v for k, v in json.load(f).items() if k.startswith("_")}
                    for name, content in (("overrides.json", {**kept, **overrides}), ("audit.json", audit)):
                        with open(os.path.join(staging, name), "w") as f:
                            json.dump(content, f, indent=2)
                    candidate = Snapshot(set_no, patch, directory=staging)
                    needs_review = unsettled(candidate)
                except Exception:
                    park()
                    raise
            if not candidate.audit or needs_review:
                pending = park()
                raise ValueError(f"{patch} needs a patch audit before it can be published; "
                                 f"add/update {out_dir}/audit.json and overrides.json, or let "
                                 f"`cli.py tft refresh` reconcile it. Downloaded candidate: {pending}. "
                                 "The previous snapshot is unchanged.")
            meta["verifiedAt"] = meta["fetchedAt"]
            meta["verification"] = "published patch-note checks passed; see audit.json for remaining source limitations"
            if candidate.audit.get("setStart"):
                meta["setStart"] = True
                meta["verification"] = ("set start: the set's first Riot notes agree with the lookup or became "
                                        "corrections; values no note mentions come from the lookup (see audit.json "
                                        "automatic.unreviewedLookupChanges and its source limitations)")
        # A lookup no review stands behind (PBE, or what a set start accepts
        # from it) gets the structural checks; every publication the stub guard.
        problems = check_publication(candidate, full=pbe or bool((candidate.audit or {}).get("setStart")))
        if problems:
            summary = _publication_summary(set_no, patch, problems)
            if automatic or prepare:
                park()
                raise tft_update.ReviewRequired(summary)
            print(f"Warning: {summary}", file=sys.stderr)
            for problem in problems:
                print(f"  - {problem}", file=sys.stderr)
            meta["publicationProblems"] = problems
        if not pbe and (len(candidate.units) != len(units) or len(modeled_units(candidate)) != len(units)):
            raise ValueError("The new snapshot has missing champion stats or unsupported champions; keeping current builds.")
        if pbe:
            meta["unverified"] = True
            meta["verification"] = (f"PBE data: Riot has published no notes for set {set_no}, so nothing was "
                                    "checked against notes; " + (
                                        "every unit's spec was built and fought at each simulated star" if not problems
                                        else f"{len(problems)} publication problems keep it off the dashboard "
                                             "(publicationProblems)"))
        # What this lookup changed since the snapshot it replaces, kept with
        # the earlier records: the Data tab's account of unannounced changes.
        baseline = previous if previous is not None else load_snapshot(set_no) if patch_dirs(set_no) else None
        changes = list((baseline.meta.get("dataChanges") if baseline is not None else None) or [])
        record = tft_update.data_changes(baseline, candidate) if baseline is not None else None
        if record and record["count"]:
            changes = (changes + [dict(record, fetchedAt=meta["fetchedAt"])])[-DATA_CHANGE_HISTORY:]
        if changes:
            meta["dataChanges"] = changes
        # Prepared HTTP metadata describes the same snapshot that will be
        # activated. The active archive is still untouched if preparation fails.
        candidate.meta = dict(meta)
        if prepare:
            try:
                prepare(candidate)
            except BaseException:
                park()
                raise
        with open(os.path.join(staging, "meta.json"), "w") as f:
            json.dump(meta, f, indent=1)
        if os.path.exists(out_dir):
            # Preserve extra archive files (for example review notes), then
            # swap the whole directory. An interruption cannot leave a
            # partly published archive. TemporaryDirectory removes the old
            # generation after the exchange.
            for name in os.listdir(out_dir):
                source, dest = os.path.join(out_dir, name), os.path.join(staging, name)
                if not os.path.exists(dest):
                    if os.path.isdir(source):
                        shutil.copytree(source, dest)
                    else:
                        shutil.copy2(source, dest)
            shutil.copymode(out_dir, staging)
            _exchange_directories(staging, out_dir)
        else:
            os.chmod(staging, 0o755)
            os.rename(staging, out_dir)
    print(f"Archived under {os.path.relpath(out_dir)}/")
    _SNAP.pop((set_no, patch), None)
    return load_snapshot(set_no, patch)


def real_units(data):
    """The set's shop champions. The file flags them (`shopUnit`); it also
    lists summons, transformed forms, props and monsters, some of which
    carry a cost and traits, so the flag is the only reliable test. An
    older file without the flag falls back to costed-with-traits."""
    units = data["units"]
    if any("shopUnit" in u for u in units):
        return [u for u in units if u.get("shopUnit")]
    return [u for u in units
            if u.get("traits") and u.get("cost") in (1, 2, 3, 4, 5)
            and "hp" in (u.get("stats") or {})]


def name_slug(name):
    """A display name as the lowercase letters and digits a URL, a cache
    file name and the frontend key a unit by."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


def api_core(api, set_no):
    """The champion's part of a unit api name, without the set's decoration:
    TFT18_Ahri -> Ahri, TFT18_Lux_Base -> Lux_Base, DA_Elise19 -> Elise,
    DA_19_Ahri -> Ahri, DA_Akali_TrueDamage19 -> Akali_TrueDamage,
    DA_Seraphine19_Indie -> Seraphine_Indie. Riot has spelled the set into
    the name three ways so far (prefix, infix, suffix)."""
    core = re.sub(rf"^(?:TFT{set_no}_|TFT_|DA_{set_no}_|DA_)", "", api)
    return re.sub(rf"{set_no}(?=_|$)", "", core).strip("_")


def unit_slugs(shop_units, set_no):
    """{api: slug} for a set's shop units. A unit's slug is its display name
    (`name_slug`); where two shop units share a name (Set 19's two Akalis)
    each takes the champion part of its api name instead (akalikda,
    akalitruedamage). Decided over every shop unit of the file, with or
    without stats, so a unit's slug never depends on which others loaded."""
    by_name = {}
    for u in shop_units:
        by_name.setdefault(name_slug(u["name"]), []).append(u["apiName"])
    slugs = {}
    for slug, apis in by_name.items():
        for api in apis:
            slugs[api] = slug if len(apis) == 1 else name_slug(api_core(api, set_no))
    taken = {}
    for api, slug in slugs.items():
        if not slug or slug in taken:
            raise ValueError(f"units {taken.get(slug)} and {api} of set {set_no} share the slug {slug!r}")
        taken[slug] = api
    return slugs


def role_kind(tags):
    """The team-role half of a role: Assassin, Fighter, Marksman, Caster,
    Tank or Specialist."""
    for kind in ("Assassin", "Fighter", "Marksman", "Caster", "Tank", "Specialist"):
        if f"Role.{kind}" in tags:
            return kind
    return "Specialist"


def curve_at(curve, star):
    """A curve table row's value at a star level. Rows list breakpoints as
    [star, value]; a missing star holds the previous breakpoint's value
    (the resolved per-star coefficients in the data show it: a row
    [[1, .3], [3, .5]] resolves to .3, .3, .5). Below the first breakpoint
    the first value applies."""
    val = None
    for s, v in curve:
        if s <= star:
            val = v
        else:
            break
    if val is None:
        val = curve[0][1]
    return val


def override_curve(row, vals):
    """A curve row with hand values applied: one value makes the row that
    constant at every star; several replace the first stars in order and
    leave the higher ones as they were."""
    if len(vals) == 1:
        return [[1, vals[0]], [4, vals[0]]]
    have = [curve_at(row, s) for s in range(1, 5)] if row else [vals[0]] * 4
    for i, v in enumerate(vals[:4]):
        have[i] = v
    return [[s, v] for s, v in zip(range(1, 5), have)]


def override_trait_curve(row, vals):
    """A trait row with hand values: `vals` maps breakpoint columns (as
    strings, column 1 being the first breakpoint; column 0 is the inactive
    value) to new values; other columns keep what they were."""
    have = {int(c): v for c, v in (row or [])}
    for c, v in vals.items():
        have[int(c)] = v
    return [[c, have[c]] for c in sorted(have)]


# How a set's trait tables read. From Set 19 on a trait row lists only some
# of its columns and the game interpolates linearly between the keys it has:
# all 13 tooltip cells where holding and interpolating disagree in 19.1 show
# the interpolated value on the wiki (Encore (2) 25%, Pentakill (3) 15%,
# Arcanist (2) 25%, Renegade (3) 20%, ...), and a trait's levels are its
# distinct breakpoints, with same-count variants listed apart (True Damage's
# A-Side and B-Side, the prismatic tiers). The sets named here keep the
# reading their archived results were made with: a column holds the last key
# at or before it, and `levels` has one entry per effect in data order (Set
# 18's Rival is [1, 1, 2]). Interpolating would move 37 Set 18 breakpoint
# cells in 11 traits (Riftbeast's capstone rows read nonzero at 3 and 5,
# Invoker's team regen at 3, Spellweaver, Vanguard, Summoner, Inferno, ...;
# tft/tests/test_s19_traits.py pins them), so Set 18 keeps holding by set,
# not because anyone checked that its game held.
TRAIT_HOLD_SETS = frozenset({18})


def trait_curve_at(row, column, interpolate=True):
    """A trait row's value at a breakpoint column (column 1 is the first
    breakpoint, column 0 the inactive value). Between two keys the value is
    interpolated linearly when `interpolate`, else held from the key before;
    before the first key the first value applies, after the last the last.
    A trait's own reading is `Snapshot._trait`'s `interpolate` flag; unit rows
    and a unique trait's star-indexed rows always hold (`curve_at`)."""
    if not interpolate:
        return curve_at(row, column)
    before = None
    for c, v in row:
        if c == column:
            return v
        if c > column:
            if before is None:
                return v
            c0, v0 = before
            return v0 + (v - v0) * (column - c0) / (c - c0)
        before = (c, v)
    return before[1]


def trait_value(trait, row, column):
    """One row of a loaded trait at a breakpoint column, read the way that
    trait's table reads (`trait["interpolate"]`)."""
    return trait_curve_at(row, column, trait.get("interpolate", False))


_TOOLTIP_COLUMN = re.compile(r'<TFTCurveTable\b[^>]*?\bcolumn="(\d+)"', re.I)
_STAR_COUNT = re.compile(r'^\s*\(\d+\s*<img id="icon\.Star"\s*/>\)', re.I)


class Snapshot:
    """One archived patch of a set, with hand overrides applied."""

    def __init__(self, set_no, patch, directory=None):
        self.set_no, self.patch = set_no, patch
        self.dir = directory or os.path.join(set_dir(set_no), patch)
        with open(os.path.join(self.dir, "metatft.json")) as f:
            self.raw = json.load(f)
        with open(os.path.join(self.dir, "meta.json")) as f:
            self.meta = json.load(f)
        audit_path = os.path.join(self.dir, "audit.json")
        self.audit = None
        if os.path.exists(audit_path):
            with open(audit_path) as f:
                self.audit = json.load(f)
        cdragon_path = os.path.join(self.dir, "communitydragon.json")
        self.communitydragon = {}
        if os.path.exists(cdragon_path):
            with open(cdragon_path) as f:
                self.communitydragon = json.load(f)
        bins_path = os.path.join(self.dir, "bins.json")
        self.bins = {}
        if os.path.exists(bins_path):
            with open(bins_path) as f:
                self.bins = json.load(f)
        self.overrides = {"units": {}, "items": {}, "traits": {}}
        opath = os.path.join(self.dir, "overrides.json")
        if os.path.exists(opath):
            with open(opath) as f:
                o = json.load(f)
            for k in self.overrides:
                self.overrides[k] = o.get(k) or {}
        self.roles = self.raw.get("roleData") or {}
        self.role_names = self.raw.get("roles") or {}
        self.units = {}
        # shop units the data gives no health for: not simulated, but still
        # units of the set a driver may read (`kit_source`)
        self.unfielded = {}
        shop = real_units(self.raw)
        slugs = unit_slugs(shop, set_no)
        for u in shop:
            unit = self._unit(u)
            unit["slug"] = slugs[u["apiName"]]
            if unit["stats"]["hp"] is None:
                print(f"Warning: {u['apiName']} has no health in the data or in "
                      f"overrides.json (\"stats\": {{\"hp\": …}}); skipped", file=sys.stderr)
                self.unfielded[u["apiName"]] = unit
                continue
            self.units[u["apiName"]] = unit
        # the rest of the file: summons, transformed forms, monsters: kept
        # for drivers that need a summon's numbers
        shop_apis = {u["apiName"] for u in shop}
        self.extras = {u["apiName"]: self._unit(u) for u in self.raw["units"]
                       if u["apiName"] not in shop_apis}
        for api in self.overrides["units"]:
            if api not in self.units and api not in self.extras:
                print(f"Warning: overrides.json names unknown unit {api}", file=sys.stderr)
        self.items = {i["apiName"]: self._item(i) for i in self.raw["items"]}
        self.traits = {t["apiName"]: self._trait(t) for t in self.raw["traits"]}
        # A running dashboard keeps this loaded generation until reload.
        # Re-reading replaced files here would pair old stats with new caches.
        self._input_hash = json_hash([self.raw, self.bins, self.overrides])

    def _stats(self, s, curve, ov):
        def stat(key, default):
            v = s.get(key)
            return default if v is None else v
        ad = s.get("damage")
        if ad is None:  # a few units only carry their attack damage as a curve row
            for row in ("AutoAttackDamage", "BasicAttackDamage", "AutoAttackDamageSmall"):
                if row in curve:
                    ad = curve_at(curve[row], 1)
                    break
        stats = {"hp": s.get("hp"), "ad": 0.0 if ad is None else ad,
                 "as": stat("attackSpeed", 0.7),
                 "armor": stat("armor", 0.0), "mr": stat("magicResist", 0.0),
                 "mana": stat("mana", 0.0), "initialMana": stat("initialMana", 0.0),
                 "range": stat("range", 1), "critChance": stat("critChance", 0.25),
                 "critMult": stat("critMultiplier", 1.4)}
        stats.update(ov.get("stats") or {})
        return stats

    def _curve(self, u, ov):
        # curveValues carries rows the tooltip references that curveTable
        # lacks (Elise's spider rows, Kog'Maw's threshold); curveTable wins
        curve = dict(u.get("curveValues") or {})
        curve.update(u.get("curveTable") or {})
        for row, vals in (ov.get("curve") or {}).items():
            curve[row] = override_curve(curve.get(row), vals)
        return curve

    def _calcs(self, calcs, curve, ov):
        """The ability's calculations, with every overridden curve row
        written into the terms that carry that row: the data resolves each
        scaled term's per-star coefficient list from its row (they are
        identical for every term in the set), and the engine reads the
        list, so a hand correction has to reach both or it changes the
        tooltip check and not the damage."""
        rows = set(ov.get("curve") or {})
        out = {}
        for name, calc in (calcs or {}).items():
            terms = []
            for term in calc.get("terms") or []:
                row = term.get("row")
                if row in rows and row in curve and term.get("coefficient") is not None:
                    term = dict(term, coefficient=[curve_at(curve[row], s) for s in range(1, 5)])
                terms.append(term)
            out[name] = dict(calc, terms=terms)
        # A reviewed additive AD/AP formula can replace malformed lookup
        # terms. Resolve both combat coefficients and card values from the
        # corrected rows, so future numeric patches reach both consumers.
        for name, formula in (ov.get("damageFormulas") or {}).items():
            if name not in out or not formula:
                raise ValueError(f"damage formula override names missing calculation {name}")
            terms = []
            for term in formula:
                row, scaling = term.get("row"), term.get("scaling")
                if row not in curve or scaling not in ("AttackDamage", "AbilityPower"):
                    raise ValueError(f"unsupported damage formula override for {name}: {term}")
                terms.append({"type": "scaled", "op": "add", "row": row,
                              "scaling": scaling,
                              "coefficient": [curve_at(curve[row], s) for s in range(1, 5)]})
            # On the source's base-stat card, AD/base AD and AP/100 are 1.
            out[name] = dict(out[name], terms=terms,
                             values=[sum(t["coefficient"][s] for t in terms) for s in range(4)])
        return out

    def _unit(self, u):
        s = u.get("stats") or {}
        ov = self.overrides["units"].get(u["apiName"]) or {}
        curve = self._curve(u, ov)
        calcs = self._calcs((u.get("ability") or {}).get("attributeCalcs"), curve, ov)
        stats = self._stats(s, curve, ov)
        assets = u.get("assetNames") or []
        b = next((self.bins[a] for a in assets if a in self.bins
                  and self.bins[a].get("castTime") is not None), {})
        # Riot's role: the unit's own tag list is inconsistent (Akali lacks
        # Role.Attack, Rengar's tags say Assassin while his role says
        # Fighter), so the role's own definition is the source of truth
        role = u.get("role")
        rd = self.roles.get(role) or {}
        tags = list(rd.get("roleTags") or u.get("roleTags") or [])
        kind = role_kind(tags)
        rec = u.get("recommendedItems") or ""
        rec_kind = None
        m = re.match(r"DA_RecommendedItemsTable_(?:Attack|Magic|Hybrid)(\w+)$", rec)
        if m and m.group(1) in OBJECTIVE_BY_KIND:
            rec_kind = m.group(1)
        # Adaptor forms: the AD and AP kits (Lux's extra abilities are her
        # Avatar trait variants, not forms)
        forms = {}
        for v in (u.get("extraAbilities") or {}).values():
            if v.get("variant") not in ("AD", "AP"):
                continue
            fov = (ov.get("forms") or {}).get(v["variant"]) or {}
            fcurve = self._curve(v, fov)
            forms[v["variant"]] = {
                "name": v.get("name"), "desc": v.get("desc"),
                "calcs": self._calcs(v.get("attributeCalcs"), fcurve, fov), "curve": fcurve,
                "stats": self._stats(v["stats"], fcurve, fov) if v.get("stats") else None,
            }
        # Every extra ability by its own key, the Adaptor forms included: a
        # transformed form's kit, a 3★ variant, a summon's second ability.
        # A driver names the ones it reads in `Driver::EXTRAS` (kit_source).
        variants = {}
        for key, v in (u.get("extraAbilities") or {}).items():
            vov = (ov.get("variants") or {}).get(key) or {}
            vcurve = self._curve(v, vov)
            variants[key] = {
                "name": v.get("name"), "desc": v.get("desc"), "variant": v.get("variant"),
                "calcs": self._calcs(v.get("attributeCalcs"), vcurve, vov), "curve": vcurve,
                "stats": self._stats(v["stats"], vcurve, vov) if v.get("stats") else None,
            }
        return {
            "api": u["apiName"], "name": u["name"], "cost": u["cost"],
            "role": role, "roleName": rd.get("name") or self.role_names.get(role) or role,
            "roleTags": tags, "kind": kind, "attack": "Role.Attack" in tags,
            # Role.Hybrid (Set 19's Gnar): neither an Attack nor a Magic role.
            # `attack` stays the engine's either/or (false), and the dummies'
            # physical share counts a hybrid as half of each (dummies_for).
            "hybrid": "Role.Hybrid" in tags,
            "resource": (rd.get("resourceType") or "Mana").split(".")[-1],
            "itemKind": rec_kind or kind,
            "objective": OBJECTIVE_BY_KIND[rec_kind or kind],
            "traits": list(u.get("traits") or []),
            "traitApis": list(u.get("traitApiNames") or []),
            "stats": stats, "curve": curve, "calcs": calcs, "forms": forms,
            "variants": variants,
            "ability": {"name": (u.get("ability") or {}).get("name"),
                        "desc": (u.get("ability") or {}).get("desc")},
            "castTime": ov.get("castTime", b.get("castTime")),
            "assets": assets,
        }

    def _item(self, i):
        curve = dict(i.get("curveTable") or {})
        ov = self.overrides["items"].get(i["apiName"]) or {}
        for row, v in (ov.get("curve") or {}).items():
            curve[row] = [[1, v]]
        return {"api": i["apiName"], "name": i["name"],
                "composition": i.get("composition") or [],
                "unique": bool(i.get("unique")), "curve": curve,
                "statLine": i.get("statLine") or "", "desc": i.get("desc") or "",
                "tags": i.get("tags") or []}

    def _trait(self, t):
        """One trait, with its hand overrides. Besides the data's own fields:

        - `levels`: the breakpoints, ascending and distinct: the counts at
          which the trait's tier changes. Column N of every curve row is the
          Nth level (`columns[N - 1]`, which is N), so a context's breakpoint
          index and the column it reads are the same number.
        - `styles`: one per level, the style of that level's base variant
          (1 bronze, 3 silver, 4 gold, 5 prismatic, 6 unique).
        - `columns`: the curve column each level reads.
        - `variants`: every effect of the data, in data order, as {"level",
          "column", "style", "prismatic", "base", "desc"}. A level can have
          several effects whose `minUnits`/`maxUnits` range is empty on
          purpose: state-selected variants at one count (True Damage's A-Side
          and B-Side at 3 and 5 and their prismatic records; Heartsteel's and
          Pentakill's prismatic 7). The level's base variant is its first
          non-prismatic effect; another variant reads the one column its own
          tooltip names (True Damage's prismatic 5 reads column 3), else its
          level's column. `prismatic` is style 5 and up: a chase tier that in
          Set 19 a Prismatic Quest grants, never reached by count alone.
        - `count`: what the levels count, "units" or "stars" (K/DA counts its
          members' total star levels: every effect's tooltip opens with
          "(N<star icon>)").
        - `interpolate`: whether a column between two keys of a row is read
          linearly (Set 19 on) or held from the key before (TRAIT_HOLD_SETS,
          and every unique trait, whose table is its unit's star-indexed one).
          Read rows with `trait_value(trait, row, column)`.

        overrides.json `traits` -> `<api>` may give `curve` (columns to
        replace), `levels` with `styles` (breakpoints the data lacks: Beach
        Pop has only a placeholder effect at 0; every level then reads its own
        column and is its own base variant), and `count`.

        The sets in TRAIT_HOLD_SETS keep their archived shape instead: one
        level and one style per effect in data order (Set 18's Rival is
        [1, 1, 2]), each variant its own base reading the column of its index.
        """
        curve = dict(t.get("curveTable") or {})
        ov = self.overrides["traits"].get(t["apiName"]) or {}
        for row, vals in (ov.get("curve") or {}).items():
            curve[row] = override_trait_curve(curve.get(row), vals)
        effects = t.get("effects") or []
        legacy = self.set_no in TRAIT_HOLD_SETS

        def variant(e, level, column, base):
            style = e.get("style", 0)
            return {"level": level, "column": column, "style": style,
                    "prismatic": style >= PRISMATIC_STYLE, "base": base,
                    "desc": e.get("desc")}
        if ov.get("levels") is not None:
            levels = [int(level) for level in ov["levels"]]
            styles = [int(style) for style in ov.get("styles") or []]
            if len(styles) != len(levels) or levels != sorted(set(levels)):
                raise ValueError(f"overrides.json traits {t['apiName']}: `levels` must be ascending "
                                 f"and distinct, with one `styles` entry per level")
            variants = [variant({"style": style}, level, i, True)
                        for i, (level, style) in enumerate(zip(levels, styles), 1)]
        elif legacy:
            levels = [e["minUnits"] for e in effects]
            styles = [e.get("style", 0) for e in effects]
            variants = [variant(e, e["minUnits"], i, True) for i, e in enumerate(effects, 1)]
        else:
            levels = sorted({e["minUnits"] for e in effects})
            bases = {}
            for e in effects:
                current = bases.get(e["minUnits"])
                if current is None or (current.get("style", 0) >= PRISMATIC_STYLE
                                       and e.get("style", 0) < PRISMATIC_STYLE):
                    bases[e["minUnits"]] = e
            styles = [bases[level].get("style", 0) for level in levels]
            variants = []
            for e in effects:
                own = levels.index(e["minUnits"]) + 1
                named = {int(c) for c in _TOOLTIP_COLUMN.findall(e.get("desc") or "")}
                base = e is bases[e["minUnits"]]
                column = own if base or len(named) != 1 else named.pop()
                variants.append(variant(e, e["minUnits"], column, base))
        descs = [(e.get("desc") or "").strip() for e in effects]
        stars = bool(descs) and all(_STAR_COUNT.match(d) for d in descs)
        return {"api": t["apiName"], "name": t["name"], "type": t.get("type"),
                "desc": t.get("desc") or "", "curve": curve, "levels": levels,
                "styles": styles, "columns": list(range(1, len(levels) + 1)),
                "variants": variants, "count": ov.get("count") or ("stars" if stars else "units"),
                "interpolate": not legacy and t.get("type") != "unique",
                # rows only the tooltip references (Rakan's clone rows); the
                # curve table wins where both carry one (unique_trait_rows)
                "values": dict(t.get("curveValues") or {}),
                "units": [x["unit"] for x in t.get("units") or []]}

    def unit(self, key):
        """A unit by api name, display name, slug, or the champion part of
        its api name (case-insensitive; "ahri" finds TFT18_Ahri and
        DA_19_Ahri alike). A name two shop units share (Set 19's two
        Akalis) is an error that lists them: ask by slug or api name."""
        if key in self.units:
            return self.units[key]
        low = key.lower()
        squashed = name_slug(key)
        found = {}
        for u in self.units.values():
            api = u["api"].lower()
            if (u["name"].lower() == low or api == low or api.split("_", 1)[-1] == low
                    or (squashed and squashed in (u.get("slug"),
                                                  name_slug(api_core(u["api"], self.set_no))))):
                found[u["api"]] = u
        if len(found) == 1:
            return next(iter(found.values()))
        if found:
            raise KeyError(f"{key!r} names {len(found)} units in set {self.set_no} patch {self.patch}: "
                           + ", ".join(f"{api} ({u['slug']})" for api, u in found.items()))
        raise KeyError(f"no unit {key!r} in set {self.set_no} patch {self.patch}")

    def kit_source(self, key):
        """What a driver's `EXTRAS` key names: (unit, variant key or None).

        The key is the api name of any unit in the file (a shop unit, a
        summon, a transformed form, one the data has no health for) or the
        key of one `extraAbilities` entry, which belongs to exactly one
        unit. A name that is both, or neither, is a KeyError."""
        unit = self.units.get(key) or self.extras.get(key) or self.unfielded.get(key)
        owners = [u for group in (self.units, self.extras, self.unfielded) for u in group.values()
                  if key in (u.get("variants") or {})]
        if unit is not None and not owners:
            return unit, None
        if unit is None and len(owners) == 1:
            return owners[0], key
        if unit is None and not owners:
            raise KeyError(f"no unit or extra ability {key!r} in set {self.set_no} patch {self.patch}")
        raise KeyError(f"{key!r} is ambiguous in set {self.set_no} patch {self.patch}: "
                       + ", ".join([unit["api"]] * (unit is not None) + [u["api"] for u in owners]))

    def item(self, key):
        if key in self.items:
            return self.items[key]
        low = key.lower().replace("'", "").replace(" ", "")
        for it in self.items.values():
            if it["name"].lower().replace("'", "").replace(" ", "") == low \
                    or it["api"].lower() == low:
                return it
        raise KeyError(f"no item {key!r}")

    def hash_inputs(self):
        """The simulation inputs captured when this snapshot was loaded."""
        return self._input_hash


_SNAP = {}


def load_snapshot(set_no=None, patch=None):
    set_no = set_no or DEFAULT_SET
    patches = patch_dirs(set_no)
    if not patches:
        sys.exit(f"No TFT snapshot for set {set_no}: run `cli.py tft fetch` first.")
    if patch is None:
        patch = patches[-1]
    elif patch not in patches:
        sys.exit(f"No snapshot for set {set_no} patch {patch}; have {', '.join(patches)}")
    key = (set_no, patch)
    if key not in _SNAP:
        _SNAP[key] = Snapshot(set_no, patch)
    return _SNAP[key]


# ---------------------------------------------------------------------------
# hand-curated effect tables (numbers stay in the data, referenced by row)
# ---------------------------------------------------------------------------

def _hand_file(set_no, name):
    path = os.path.join(set_dir(set_no), name)
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        return json.load(f)


def load_item_effects(set_no):
    return _hand_file(set_no, "item-effects.json")


def load_trait_effects(set_no):
    return _hand_file(set_no, "trait-effects.json")


def kit_files(set_no):
    """kits.json, then every fragment under kits.d/ in name order: the files
    load_kits merges and cell_paths hashes."""
    base = os.path.join(set_dir(set_no), "kits.json")
    return ([base] if os.path.exists(base) else []) + sorted(
        glob.glob(os.path.join(set_dir(set_no), "kits.d", "*.json")))


@lru_cache(maxsize=4)
def _kits(stamps):
    merged, owner = {"units": {}}, {}
    for path, _, _ in stamps:
        with open(path) as f:
            doc = json.load(f)
        for key, value in doc.items():
            if key != "units":
                merged.setdefault(key, value)
        for api, entry in (doc.get("units") or {}).items():
            if api in owner:
                raise ValueError(f"{api} has a kit entry in both {os.path.relpath(owner[api])} "
                                 f"and {os.path.relpath(path)}; a unit belongs to one file")
            owner[api] = path
            merged["units"][api] = entry
    return merged


def load_kits(set_no):
    """The per-unit model notes, stated radii and DoT periods: kits.json
    merged with the fragments of kits.d/ (one file per slice of drivers, each
    `{"units": {api: entry}}` in kits.json's own per-unit schema), so a
    slice's entries count from the moment its file exists. A unit may be in
    one file only. Every cell_spec reads this, so the merged table is kept
    while the files are unchanged on disk; callers must not modify what they
    get. A set with neither file has no hand entries."""
    stamps = []
    for path in kit_files(set_no):
        st = os.stat(path)
        stamps.append((path, st.st_mtime_ns, st.st_size))
    if not stamps:
        return {}
    return _kits(tuple(stamps))


@lru_cache(maxsize=4)
def _cast_timing_file(path, mtime_ns, size):
    with open(path) as f:
        return json.load(f)


def load_cast_timing(set_no):
    """cast-timing.json: every unit's cast and attack timeline as TFTraits
    publishes it. Every cell_spec reads it, so the parsed file is kept while
    it is unchanged on disk; callers must not modify what they get."""
    path = os.path.join(set_dir(set_no), "cast-timing.json")
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return {}
    return _cast_timing_file(path, st.st_mtime_ns, st.st_size)


def cast_timing_spec(unit, cast_timing):
    """The unit's timelines for the engine, {"base": ..., "AD": ..., "AP":
    ...} with only the numbers it reads, or None when the file has nothing
    to time (no entry, a manaless kit): the engine then keeps its flat rules
   : the bin's cast time, a one-second lock, attacks landing when due.

    `base` is the form TFTraits lists first, `AD`/`AP` the Adaptor's other
    form. A form takes its cast fields from its own entry when that has a
    cast animation (or says it has none) and its attack fields when it has
    an attack delay; whatever it lacks comes from the base entry, since
    TFTraits only repeats what differs. manaLock goes along only under the
    rules that are a fixed time from the start of the cast."""
    entry = ((cast_timing or {}).get("units") or {}).get(unit["api"]) or {}
    base = entry.get("base") or {}

    def resolve(own):
        cast = own if "castAnimation" in own or own.get("noCastAnimation") else base
        attack = own if "attackDelay" in own else base
        out = {}
        if cast.get("castAnimation") is not None:
            out = {k: float(cast[k]) for k in ("castAnimation", "channel", "effectAt")
                   if cast.get(k) is not None}
            if cast.get("lockRule") in FIXED_LOCK_RULES and cast.get("manaLock") is not None:
                out["manaLock"] = float(cast["manaLock"])
        out.update({k: float(attack[k]) for k in ("attackDelay", "attackRecovery")
                    if attack.get(k) is not None})
        return out

    forms = {"base": resolve(base)}
    for form in unit.get("forms") or {}:
        forms[form] = resolve(entry.get(form) or {})
    forms = {form: timing for form, timing in forms.items() if timing}
    return forms or None


def cast_timing_note(snap):
    """What the dashboard can say about the cast rule: the source, its date
    and standing, and how many of the modeled units it covers (the rest
    keep the flat `manaLock` second and the bins' cast time)."""
    table = load_cast_timing(snap.set_no)
    timed = [u["api"] for u in modeled_units(snap)
             if any("castAnimation" in form for form in (cast_timing_spec(u, table) or {}).values())]
    return {"source": table.get("source"), "retrieved": table.get("retrieved"),
            "unitsWithCastWindow": len(timed), "fixedLockRules": list(FIXED_LOCK_RULES),
            "rule": "While a unit's cast animation (and channel) plays it neither attacks nor gains mana; "
                    "a cast made possible by an attack starts at that attack's unlock point, a fresh attack "
                    "starts when the window ends, and attack delay and recovery scale with attack speed. "
                    "Third-party timelines (TFTraits), adopted as a model rule and not verified in game; "
                    "a unit without one keeps a one-second mana lock after a 0.25 s cast."}


def row_value(curve, spec, star=1):
    """Resolve a hand-file reference: a number, or {"row": name, "scale":
    k, "minusOne": bool, "mult": m, "col": breakpoint index}."""
    if isinstance(spec, (int, float)):
        return float(spec)
    row = curve.get(spec["row"])
    if row is None:
        raise KeyError(f"row {spec['row']!r} missing from curve table")
    v = curve_at(row, spec.get("col", star))
    if spec.get("minusOne"):
        v -= 1.0
    v *= spec.get("scale", 1.0)
    v *= spec.get("mult", 1.0)
    if "min" in spec:   # a multiplier row that is 0 below its breakpoint
        v = max(v, spec["min"])
    return v


# stat line icons -> engine stat keys, with the value convention per format
_ICON_STAT = {"ad": "adPct", "ap": "ap", "as": "asPct", "critchance": "crit",
              "damageamp": "amp", "health": "hp", "armor": "armor",
              "mr": "mr", "manaregen": "manaRegen", "omnivamp": "omnivamp",
              "dura": "durability"}


def parse_stat_line(item):
    """An item's stat line, as {stat: value} in engine units: adPct and
    crit and amp as fractions, ap as flat ability power, asPct as a
    fraction of base attack speed, hp/armor/mr/manaRegen flat. The data
    writes each row in whichever convention its tooltip formatter expects,
    so the format attribute decides how to read it."""
    stats = {}
    for m in re.finditer(r"<TFT(?:CurveTable|Attribute)\s+([^>]*)/>", item["statLine"]):
        attrs = dict(re.findall(r'(\w+)="([^"]*)"', m.group(1)))
        if attrs.get("type") != "stat":
            continue
        row = attrs.get("row") or attrs.get("fallbackRow")
        icon = (attrs.get("icon") or "").split(".")[-1].lower()
        key = _ICON_STAT.get(icon)
        if not key or row not in item["curve"]:
            continue
        v = curve_at(item["curve"][row], 1)
        fmt = (attrs.get("format") or "").lower()   # the data spells it three ways
        if key == "adPct":
            v = v if fmt == "percent" else v / 100.0
        elif key == "ap":
            v = v * 100.0 if fmt == "percent" else v
        elif key == "asPct":
            v = v - 1.0 if fmt == "percentminusone" else (v if fmt == "percent" else v / 100.0)
        elif key in ("crit", "amp", "omnivamp"):
            v = v if fmt == "percent" else v / 100.0
        elif key == "durability":
            # "invertedPercent" rows hold the damage multiplier (0.92 = 8%)
            v = 1.0 - v if fmt == "invertedpercent" else (v if fmt == "percent" else v / 100.0)
        stats[key] = stats.get(key, 0.0) + v
    return stats


# ---------------------------------------------------------------------------
# the fight: sheet + effects + engine
# ---------------------------------------------------------------------------

def unit_role_kind(unit):
    return unit.get("kind") or role_kind(unit.get("roleTags") or [])


# A set's trait-effects.json sets this to say that a single-unit trait (type
# `unique`) is part of its champion's kit: the unit's driver models it from
# the trait's rows (`unique_trait_rows`), so the trait is neither a context
# trait nor unmodeled. Set 19's drivers are written that way; Set 18's were
# not, and its file leaves the key out.
UNIQUE_TRAITS_IN_KIT = "_uniqueTraitsModeledByDriver"


def driver_modeled_trait(snap, api, trait_fx, unit=None):
    """The unit whose driver models trait `api`, or None: a unique trait
    with exactly one unit (that one, when `unit` is given) in a set whose
    trait-effects.json says unique traits are part of the kit, and with no
    entry of its own there (an entry means the trait code applies it)."""
    trait = snap.traits.get(api)
    if (not trait_fx.get(UNIQUE_TRAITS_IN_KIT) or trait is None or api in trait_fx
            or trait["type"] != "unique" or len(trait["units"]) != 1):
        return None
    owner = trait["units"][0]
    if unit is not None and unit["api"] != owner:
        return None
    return snap.units.get(owner) or snap.unfielded.get(owner) or {"api": owner, "name": owner}


def unit_trait_contexts(snap, unit, trait_fx):
    """{context: [(trait api, breakpoint)]} for the unit's own traits that
    have a modeled effect; a breakpoint is an index into the trait's
    `levels` (1 is the first), which is also the curve column it reads.
    Unmodeled traits are reported; a unique trait the unit's driver models
    (`driver_modeled_trait`) is neither.

    "low" is each trait's first level. "high" is its highest level whose
    base variant is not a prismatic chase tier (style 5+): Set 18's need
    emblems or a whole board of the trait, Set 19's a Prismatic Quest on top
    (Heartsteel 7, Pentakill 7, True Damage 5 are same-count variants that
    never become a level of their own; K/DA 21 and Ionic Spark 10 are levels
    whose only variant is prismatic). Levels are distinct, so K/DA's "high"
    is 15 stars whatever the stars are spread over."""
    modeled, unmodeled = [], []
    for api in unit["traitApis"]:
        t = snap.traits.get(api)
        if t is None:
            continue
        if api in trait_fx and t["levels"] and trait_fx[api].get("modeled", True):
            modeled.append(api)
        elif driver_modeled_trait(snap, api, trait_fx, unit) is None:
            unmodeled.append(t["name"])
    out = {"bare": [], "low": [], "high": []}
    for api in modeled:
        t = snap.traits[api]
        # "high" stops short of the prismatic chase tiers (style 5+), which
        # need emblems or a whole board of the trait
        reachable = [i for i, st in enumerate(t["styles"], 1) if st < PRISMATIC_STYLE]
        out["low"].append((api, 1))
        out["high"].append((api, max(reachable) if reachable else len(t["levels"])))
    return out, unmodeled


def calc_type(name):
    n = name.split(".")[-1]
    if n.startswith("Physical"):
        return "physical"
    if n.startswith("Magic"):
        return "magic"
    if n.startswith("True"):
        return "true"
    return "magic"




_WARNED_SCALINGS = set()


def _warn_scaling(unit_name, calc_name, scaling):
    """A scaling the engine does not compute contributes nothing unless the
    unit's driver hands it in at runtime under the scaling's name; say so
    once rather than fold a silent zero into a fight."""
    key = (unit_name, calc_name, scaling)
    if key not in _WARNED_SCALINGS:
        _WARNED_SCALINGS.add(key)
        print(f"Warning: {unit_name} {calc_name.split('.')[-1]} scales with {scaling!r}, "
              f"which the engine does not compute (read as 0 unless the driver supplies it)",
              file=sys.stderr)


def unit_primary_damage(unit, star):
    """The biggest damage number on the unit's ability card at `star`, as
    the data resolves it (100 ability power, first-star base stats)."""
    best = 0.0
    for name, calc in unit["calcs"].items():
        if "Damage" not in name.split(".")[-1]:
            continue
        vals = calc.get("values") or []
        if len(vals) >= star and vals[star - 1] is not None:
            best = max(best, float(vals[star - 1]))
    return best


def tank_debuffs(snap):
    """Continuous enemy debuffs at the corrected snapshot's item values."""
    return {name: curve_at(snap.items[api]["curve"][row], 1) * 0.01
            for name, (api, row) in TANK_DEBUFF_ROWS.items()}


def target_debuffs(snap):
    """Team-supplied resistance reduction on every carry/fighter target.
    Read the same corrected item rows as the tank benchmark, without Wound.
    The dummy's armor/MR remain base values; Rust applies the strongest
    active reduction once, including these permanent baseline percentages.
    """
    return {name: value for name, value in tank_debuffs(snap).items()
            if name in ("sunder", "shred")}


@lru_cache(maxsize=32)
def _reference_carry_dps(spec_json):
    """Cache by the complete resolved inputs, so snapshot/model edits reprice it."""
    spec = json.loads(spec_json)
    _, result = engine().simulate(spec, False)
    return result["total"] / spec["duration"]


def tank_threats(snap, star=DUMMY_STAR):
    """Equal-budget profiles: median frontline damage plus two itemized carries.

    Reference fights measure pre-mitigation damage against one immortal tank
    with zero resists, no traits, and a fixed 20-second window. We retain the
    synthetic backline cadence/split to compare tank builds consistently.
    """
    carries = TANK_REFERENCE_CARRIES.get(snap.set_no)
    if not carries:
        raise ValueError(f"set {snap.set_no} has no tank reference carries: name two itemized carries "
                         "in tft.TANK_REFERENCE_CARRIES before simulating its tanks")
    references = []
    for name, items in carries:
        unit = snap.unit(name)
        dummy = {"slots": [{"hp": FRONT_TANK_DEFENSES["hp"], "armor": 0.0,
                             "mr": 0.0, "kind": "tank"}], "targetDebuffs": {}}
        spec = cell_spec(snap, unit, 2, "spread", [], dummy,
                         duration=TANK_REFERENCE_DURATION, pressure=False, items=items)
        spec["immortal"] = True
        references.append({"name": unit["name"], "api": unit["api"], "star": 2,
                           "itemApis": list(items), "items": [snap.items[api]["name"] for api in items],
                           "duration": TANK_REFERENCE_DURATION,
                           "dps": _reference_carry_dps(json.dumps(spec, sort_keys=True))})
    dummy = dummies_for(snap, star=star)
    tank = dummy["tank"]
    mana_rate = tank["manaPerAttack"] * tank["as"]
    cast_interval = tank["manaMax"] / mana_rate + MANA_LOCK_S
    front_attacks = FRONTLINERS * tank["ad"] * dummy["critEv"] * tank["as"]
    front_spells = FRONTLINERS * tank["ability"] / cast_interval
    frontline_dps = front_attacks + front_spells
    backline_dps = sum(reference["dps"] for reference in references)
    total_dps = frontline_dps + backline_dps
    profiles = []
    for key, profile in TANK_THREATS.items():
        back_attacks = backline_dps * profile["attackShare"]
        back_spells = backline_dps - back_attacks
        physical_spells = front_spells * tank["physicalShare"] + back_spells * profile["spellPhysicalShare"]
        profiles.append(dict(profile, key=key,
                             attackers=FRONTLINERS + BACKLINERS,
                             frontlineAttackers=FRONTLINERS, backlineAttackers=BACKLINERS,
                             dps=total_dps, frontlineDps=frontline_dps, backlineDps=backline_dps,
                             frontlineAttackInterval=1.0 / tank["as"], frontlineCastInterval=cast_interval,
                             backlineAttackShare=profile["attackShare"],
                             backlineSpellPhysicalShare=profile["spellPhysicalShare"],
                             attackShare=(front_attacks + back_attacks) / total_dps,
                             spellPhysicalShare=physical_spells / (front_spells + back_spells),
                             physicalShare=(front_attacks + back_attacks + physical_spells) / total_dps,
                             referenceCarries=references))
    return profiles


def dummies_for(snap, star=DUMMY_STAR, threat=None):
    """FRONTLINERS median tanks, the heaviest first, screening BACKLINERS
    median non-tanks. The first tank uses fixed benchmark health/armor/MR;
    other defenses come from the set's units at `star`. Tank-only effects
    (Giant Slayer's amp) apply to the frontline, not to everything. Each
    carries its group's median offense too, for the fights where the dummies
    hit back: attack damage and speed, the ability's biggest number on its
    mana cadence, split physical/magic by the group's share of Attack-type
    roles.

    Only the frontline is `nearby`; stated radii instead measure the slots'
    positions and can also reach backliners. Global spells reach all six;
    nearest-N spells retain their declared count. On the damage board the
    backline is a target only (`streams` 0): a fighter takes attacks from
    the four frontliners. A tank `threat` arms the backline instead,
    with two protected sources calibrated against itemized carry damage."""
    if threat is not None and threat not in TANK_THREATS:
        raise ValueError(f"unknown tank threat {threat!r}")
    tanks = [u for u in snap.units.values() if u["kind"] == "Tank"]
    others = [u for u in snap.units.values() if u["kind"] != "Tank"]
    if not tanks or not others:
        raise SystemExit("the snapshot has no tank-role or non-tank units")

    def median_of(units, kind):
        med = lambda xs: statistics.median(list(xs))
        # the units whose bar the engine fills from attacks: `stats.mana` of an
        # Ammo or Time unit is a count of attacks or seconds, not a mana cost
        casters = [u for u in units if u["stats"]["mana"] > 0 and ROLE_MANA.get(u["kind"], 0) > 0
                   and u.get("resource", "Mana") == "Mana"]
        return {"kind": kind,
                "hp": round(med(u["stats"]["hp"] * HP_PER_STAR ** (star - 1) for u in units)),
                "armor": med(u["stats"]["armor"] for u in units),
                "mr": med(u["stats"]["mr"] for u in units),
                "ad": round(med(u["stats"]["ad"] * AD_PER_STAR ** (star - 1) for u in units), 1),
                "as": med(u["stats"]["as"] for u in units),
                "ability": round(med(unit_primary_damage(u, star) for u in units)),
                # Attack roles deal physical damage, Magic roles magic; a
                # Hybrid role is counted as half of each (provisional: Set 18
                # had none, and the data only tags the role)
                "physicalShare": round(sum(1.0 if u["attack"] else 0.5 if u.get("hybrid") else 0.0
                                           for u in units) / len(units), 2),
                "manaMax": med(u["stats"]["mana"] for u in casters),
                "manaStart": med(u["stats"]["initialMana"] for u in casters),
                "manaPerAttack": med(ROLE_MANA[u["kind"]] for u in casters),
                "manaFromDamage": kind == "tank"}
    tank, other = median_of(tanks, "tank"), median_of(others, "non-tank")
    # The damage board's own formation. A tank `threat` replaces these slots
    # below with armed ones; everything before that point is shared.
    slots = ([dict(tank, nearby=True, line="frontline", streams=1)
              for _ in range(FRONTLINERS)]
             + [dict(other, nearby=False, line="backline", streams=0)
                for _ in range(BACKLINERS)])
    slots[0].update(FRONT_TANK_DEFENSES)
    slots[0]["fixedDefenses"] = True
    n = len(slots)
    crit_ev = 1.0 + 0.25 * 0.4    # every unit's base crit
    # a tank is hit by the whole enemy board: BOARD_SIZE units split by the
    # set's tank share, the tanks over the frontline, the rest behind
    n_tanks = round(BOARD_SIZE * len(tanks) / (len(tanks) + len(others)))
    board = [0] * n
    for i in range(n_tanks):
        board[i % FRONTLINERS] += 1
    for i in range(BOARD_SIZE - n_tanks):
        board[FRONTLINERS + i % BACKLINERS] += 1

    def dps(streams):   # pre-mitigation damage per second, casting on attacks alone
        out = 0.0
        for s, k in zip(slots, streams):
            rate = s["manaPerAttack"] * s["as"]
            out += k * (s["ad"] * crit_ev * s["as"]
                        + (s["ability"] / (s["manaMax"] / rate + MANA_LOCK_S) if rate else 0.0))
        return round(out)
    out = {"count": n, "star": star, "slots": slots, "tank": tank, "other": other,
           "targetDebuffs": target_debuffs(snap) if threat is None else {},
           "tanks": len(tanks), "others": len(others),
           "totalHp": sum(s["hp"] for s in slots),
           "critEv": crit_ev, "pressureDps": dps([s["streams"] for s in slots]),
           "board": board, "boardSize": BOARD_SIZE, "boardPressureDps": dps(board)}
    if threat is None:
        out["meleeRepositionSeconds"] = MELEE_REPOSITION_SECONDS
    if threat is not None:
        profile = next(p for p in tank_threats(snap, star) if p["key"] == threat)
        front = [dict(tank, nearby=True, line="frontline", label=f"Frontliner {i + 1}")
                 for i in range(FRONTLINERS)]
        front[0].update(FRONT_TANK_DEFENSES, fixedDefenses=True)
        for i, slot in enumerate(front):
            slot.update({
                "attackStart": (i + 1) * profile["frontlineAttackInterval"] / FRONTLINERS,
                "castInterval": profile["frontlineCastInterval"],
                "castStart": (slot["manaMax"] - slot["manaStart"]) / (slot["manaPerAttack"] * slot["as"])
                             + i * profile["frontlineAttackInterval"] / FRONTLINERS,
                "manaStart": 0.0, "manaPerAttack": 0.0, "manaFromDamage": False,
            })
        back = [dict(other, nearby=False, line="backline", label=f"Backline carry {i + 1}")
                for i in range(BACKLINERS)]
        per_attacker = profile["backlineDps"] / BACKLINERS
        for i, slot in enumerate(back):
            slot.update({
                "ad": per_attacker * profile["backlineAttackShare"] * profile["attackInterval"] / crit_ev,
                "as": 1.0 / profile["attackInterval"],
                "attackStart": (i + 1) * profile["attackInterval"] / BACKLINERS,
                "ability": per_attacker * (1.0 - profile["backlineAttackShare"]) * profile["castInterval"],
                "physicalShare": profile["backlineSpellPhysicalShare"],
                "castInterval": profile["castInterval"],
                "castStart": profile["castInterval"] if profile["burst"]
                             else (i + 1) * profile["castInterval"] / BACKLINERS,
                "manaStart": 0.0, "manaPerAttack": 0.0, "manaFromDamage": False,
            })
        slots = front + back
        out.update(threat=profile, enemyDebuffs=tank_debuffs(snap), slots=slots,
                   count=len(slots), totalHp=sum(slot["hp"] for slot in slots),
                   board=[1] * len(slots), boardSize=len(slots),
                   pressureDps=profile["dps"], boardPressureDps=profile["dps"])
    return out


# ---------------------------------------------------------------------------
# the compiled engine: specs that hand Rust every number resolved
# ---------------------------------------------------------------------------

try:
    from tft import lol_tft as _lol_tft
except ImportError:   # fetch, check and status work without it; a fight does not
    _lol_tft = None


def engine():
    """The compiled engine (tft/engine/, imported as tft.lol_tft);
    a missing build says how to make one."""
    if _lol_tft is None:
        raise ImportError("the TFT engine is not built (tft/lol_tft.abi3.so): "
                          "run web/ops/build-engine.sh tft (it uses cargo, or fetches one "
                          "through nix-shell)")
    return _lol_tft


def engine_source_hash():
    """The hash tft/engine/build.rs stamps into the module, recomputed from
    the sources on disk: Cargo.toml and every file under src/, sorted,
    each as its path, a NUL, its length and its bytes."""
    root = TFT_ENGINE_DIR
    files = [os.path.join(root, "Cargo.toml")]
    for d, _, names in os.walk(os.path.join(root, "src")):
        files += [os.path.join(d, n) for n in names]
    h = hashlib.sha256()
    for path in sorted(files):
        with open(path, "rb") as f:
            data = f.read()
        h.update(os.path.relpath(path, root).encode())
        h.update(b"\0")
        h.update(len(data).to_bytes(8, "little"))
        h.update(data)
    return h.hexdigest()


def _code_hash(py_bytes, engine_hash):
    return hashlib.sha256(py_bytes + engine_hash.encode()).hexdigest()


# The code is part of every cache key: a result is only valid for the code
# that produced it: this module's source and the engine's (lol_tft bakes a
# hash of tft/engine/src at build time). Hashed once at import, so a serve
# that keeps running after an edit still recognises the results matching
# the code it runs: and can report itself stale (source_stale).
with open(os.path.abspath(__file__), "rb") as _f:
    SOURCE_HASH = _code_hash(_f.read(), _lol_tft.SOURCE_HASH if _lol_tft else engine_source_hash())


def source_stale():
    """Whether the code on disk differs from what this process runs: tft/sim.py
    edited, or tft/engine/ edited without a rebuild (web/ops/build-engine.sh)."""
    with open(os.path.abspath(__file__), "rb") as f:
        return _code_hash(f.read(), engine_source_hash()) != SOURCE_HASH


_KNOWN_SCALINGS = ("AttackDamage", "AbilityPower", "HealthMax", "Armor", "MagicResist",
                   "BasicAttackDamage", "Stack")


def kit_spec(unit, star, form=None, extra_rows=None, variant=None):
    """A unit's kit for the engine at one star level and form (the merge
    tft.Sheet did): the stats with health and attack damage already
    star-scaled, every curve row at the star, and each calc's terms with
    the star's coefficient: so the engine folds calcs exactly as
    calc_value did without touching a curve or a power.

    `extra_rows` are rows the data does not publish but a hand file states
    with its evidence, currently only the area radii Riot prints in tooltip
    prose with no curve row behind it (`ability_radius_rows`). A row the
    data does publish always wins, so a later patch that adds one takes
    over from the transcription. The unit's own unique-trait rows arrive the
    same way (`unique_trait_rows`).

    `variant` names one of the unit's extra abilities by its key
    (`unit["variants"]`): its calcs, rows and stats laid over the unit's
    own, the way a form's are."""
    calcs, curve, s = unit["calcs"], unit["curve"], unit.get("stats") or {}
    if form is not None and form in (unit.get("forms") or {}):
        fm = unit["forms"][form]
        calcs = {**calcs, **fm["calcs"]}
        curve = {**curve, **fm["curve"]}
        if fm["stats"]:
            s = {**s, **{k: v for k, v in fm["stats"].items() if v is not None}}
    if variant is not None:
        vm = unit["variants"][variant]
        calcs = {**calcs, **vm["calcs"]}
        curve = {**curve, **vm["curve"]}
        if vm["stats"]:
            s = {**s, **{k: v for k, v in vm["stats"].items() if v is not None}}
    base_ad = s.get("ad") or 0.0
    row = {"AD": "AutoAttackDamage", "AP": "AutoAttackDamageAP"}.get(form)
    if row and row in curve:
        base_ad = curve_at(curve[row], 1)
    base_ad = base_ad * AD_PER_STAR ** (star - 1)
    hp_star = (s.get("hp") or 0.0) * HP_PER_STAR ** (star - 1)
    rows = {}
    for name, value in (extra_rows or {}).items():
        rows[name] = float(value)
    for name, r in curve.items():
        v = curve_at(r, star) if r else None
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            rows[name] = float(v)
    out_calcs = {}
    for full, calc in calcs.items():
        short = full.split(".")[-1]
        terms = []
        for term in calc.get("terms") or []:
            ttype = term.get("type")
            op = term.get("op")
            if ttype == "runtime":
                terms.append({"type": "runtime", "row": term.get("row") or "runtime", "op": op})
            elif ttype == "flat":
                r = term.get("row")
                if r in curve:
                    v = curve_at(curve[r], star)
                else:
                    vals = term.get("coefficient") or term.get("values") or [0.0]
                    v = float(vals[min(star, len(vals)) - 1] or 0.0)
                terms.append({"type": "flat", "value": float(v), "op": op})
            else:
                coefs = term.get("coefficient")
                if coefs is None and term.get("row") in curve:
                    coef = curve_at(curve[term["row"]], star)
                elif coefs is None:
                    coef = 0.0
                else:
                    coef = coefs[min(star, len(coefs)) - 1]
                    if coef is None:
                        coef = 0.0
                scaling = term.get("scaling")
                if not (scaling is None or scaling in _KNOWN_SCALINGS
                        or scaling.endswith(("Calc1", "Calc2", "Calc3", "Calc4"))):
                    # passed on by name: a driver can supply the value at
                    # runtime (`f.calc_rt`), and it is 0 when none does
                    _warn_scaling(unit["name"], full, scaling)
                pre = term.get("preAdd")
                if pre is not None:
                    pre = float(pre[min(star, len(pre)) - 1] or 0.0)
                scaled = {"type": "scaled", "coef": float(coef), "scaling": scaling,
                          "preAdd": pre, "op": op}
                # coef * (scaling + preAdd) + postAdd; `postAddRow` names a
                # row no table carries and the data's own resolved values
                # leave it out, so it is not read
                post = term.get("postAdd")
                if post is not None:
                    scaled["postAdd"] = float(post[min(star, len(post)) - 1] or 0.0)
                terms.append(scaled)
        out_calcs[short] = {"dtype": calc_type(full), "terms": terms}
    stats = {k: s.get(k) for k in ("hp", "ad", "as", "armor", "mr", "mana", "initialMana",
                                   "range", "critChance", "critMult")}
    return {"stats": stats, "baseAd": base_ad, "hpStar": hp_star, "rows": rows, "calcs": out_calcs}


def item_spec(snap, api, item_fx, unit):
    """One item for the engine: its stat line as (key, value) pairs in the
    line's order and its modeled passive as plain numbers, with the range
    and role gates of apply_item applied for `unit`. Form-dependent aura
    reach is retained for the engine to resolve after equipping the build."""
    item = snap.items[api]
    spec = (item_fx.get("items") or {}).get(api) or {}
    c = item["curve"]

    def rv(s):
        if isinstance(s, list):
            return sum(rv(x) for x in s)
        return row_value(c, s)
    out = {"api": api, "name": item["name"], "unique": bool(item["unique"]),
           "stats": [[k, v] for k, v in parse_stat_line(item).items()]}
    if spec.get("precision"):
        out["precision"] = int(spec["precision"])
    if "ampVsTank" in spec:
        out["ampVsTank"] = rv(spec["ampVsTank"])
    if "asPerSecond" in spec:
        out["asPerSecond"] = [rv(spec["asPerSecond"]),
                              rv(spec["asStackDuration"]) if "asStackDuration" in spec else None]
    if "adPerAttack" in spec:
        out["adPerAttack"] = [rv(spec["adPerAttack"]), rv(spec["maxStacks"]),
                              rv(spec["asAtMax"]) if "asAtMax" in spec else 0.0]
    if "adapPerAttack" in spec:
        out["adapPerAttack"] = [rv(spec["adapPerAttack"]), rv(spec["maxStacks"]),
                                rv(spec["ampAtMax"]) if "ampAtMax" in spec else 0.0]
    if "apPerInterval" in spec:
        out["apPerInterval"] = [rv(spec["apPerInterval"]), rv(spec["interval"])]
    if "apAfter" in spec:
        out["apAfter"] = [rv(spec["apAfter"]), rv(spec["at"])]
    if "ampPerCrit" in spec:
        out["ampPerCrit"] = [rv(spec["ampPerCrit"]), rv(spec["ampDuration"]), rv(spec["maxStacks"])]
    for k in ("manaPerAttack", "manaPerCrit", "manaMult", "adapMult", "startingMana"):
        if k in spec:
            out[k] = rv(spec[k])
    adds = []
    for k in ("adPct", "ap", "asPct", "crit", "amp", "armor", "mr", "manaRegen"):
        if k in spec:
            adds.append([k, rv(spec[k])])
    if "byRole" in spec:
        kind = unit_role_kind(unit)
        branch = spec["byRole"]["tankOrFighter" if kind in ("Tank", "Fighter") else "other"]
        for k, s in branch.items():
            adds.append([k, rv(s)])
    out["adds"] = adds
    for k in ("sunderOnHit", "shredOnHit", "burnOnHit"):
        if k in spec:
            out[k] = [rv(spec[k]["pct"]), rv(spec[k]["duration"])]
    if spec.get("burnRequiresAttackOrSpell"):
        out["burnRequiresAttackOrSpell"] = True
    rng = unit["stats"]["range"]
    for name in ("sunderAura", "shredAura"):
        if name in spec:
            aura = spec[name]
            if unit.get("forms"):
                out[name + "ByRange"] = [rv(aura["pct"]), rv(aura["hexes"])]
            elif rng <= rv(aura["hexes"]):
                out[name] = rv(aura["pct"])
    if "burnAura" in spec:
        aura = spec["burnAura"]
        if "interval" in aura:
            # Keep each copy's application clock and range for the engine.
            # The equipped form, rather than the base form, decides reach.
            if unit.get("forms") or rng <= rv(aura["hexes"]):
                out["sunfireAura"] = [rv(aura["pct"]), rv(aura["duration"]),
                                      rv(aura["interval"]), rv(aura["hexes"])]
    for k in ("hpMult", "hpCompoundMult", "durability", "attackDamageTaken", "regenMissingPct", "allyHealPct", "ccImmuneDuration"):
        if k in spec:
            out[k] = rv(spec[k])
    if "durabilityByHealth" in spec:
        db = spec["durabilityByHealth"]
        out["durabilityByHealth"] = [rv(db["below"]), rv(db["above"]), rv(db["threshold"])]
    if "thorns" in spec:
        out["thorns"] = [rv(spec["thorns"]["damage"]), rv(spec["thorns"]["cooldown"])]
    if "resistsPerAttacker" in spec:
        out["resistsPerAttacker"] = [rv(spec["resistsPerAttacker"]["armor"]),
                                     rv(spec["resistsPerAttacker"]["mr"])]
    if "healPerInterval" in spec:
        out["healPerInterval"] = [rv(spec["healPerInterval"]["pct"]), rv(spec["healPerInterval"]["interval"])]
    if "shieldAtHp" in spec:
        sh = spec["shieldAtHp"]
        out["shieldAtHp"] = [rv(sh["threshold"]), rv(sh["pct"]),
                             rv(sh["duration"]) if "duration" in sh else 1e9,
                             1.0 if sh.get("decays") else 0.0]
    if "shieldAtStart" in spec:
        out["shieldAtStart"] = [rv(spec["shieldAtStart"]["pct"]), rv(spec["shieldAtStart"]["duration"])]
    if "resistsAtStart" in spec:
        rs = spec["resistsAtStart"]
        out["resistsAtStart"] = [rv(rs["armor"]), rv(rs["mr"]), rv(rs["duration"])]
    if "untargetableAtHp" in spec:
        un = spec["untargetableAtHp"]
        out["untargetableAtHp"] = [rv(un["threshold"]), rv(un["duration"]), rv(un["healMissing"])]
    if "manaAtHp" in spec:
        out["manaAtHp"] = [rv(spec["manaAtHp"]["threshold"]), rv(spec["manaAtHp"]["mana"])]
    if spec.get("adapPerHit"):
        out["adapPerHit"] = True
    if spec.get("unstoppableAtMaxStacks"):
        out["unstoppableAtMaxStacks"] = True
    if "ionicSpark" in spec:
        spark = spec["ionicSpark"]
        if unit.get("forms"):
            out["ionicSparkByRange"] = [rv(spark["pct"]), rv(spark["hexes"])]
        elif rng <= rv(spark["hexes"]):
            out["ionicSpark"] = rv(spark["pct"])
    if "hoj" in spec:
        h = spec["hoj"]
        out["hoj"] = [rv(h["adPct"]), rv(h["ap"]), rv(h["omnivamp"]), rv(h["threshold"])]
    # Set 19 items: adMult / apMult are factors like adapMult; healShieldAmp
    # a fraction; omnivampAfterShield rides on the item's own shieldAtHp and
    # hpAtMaxStacks on its own adapPerAttack, so each needs its partner.
    for k, partner in (("adMult", None), ("apMult", None), ("healShieldAmp", None),
                       ("omnivampAfterShield", "shieldAtHp"), ("hpAtMaxStacks", "adapPerAttack")):
        if k in spec:
            if partner and partner not in spec:
                raise KeyError(f"{api}: {k} needs the item's own {partner}")
            out[k] = rv(spec[k])
    if spec.get("note"):
        out["note"] = spec["note"]
    return out


def _unit_position(unit):
    """Where a unit starts for a positional trait: tanks and fighters in
    the front two rows, carries behind them (the benchmark's own layout:
    the unit fights the frontline, a carry from range)."""
    return "back" if (unit or {}).get("objective", "carry") == "carry" else "front"


def _trait_fx_entry(spec, unit):
    """A trait-effects.json entry with its `byPosition` branch for `unit`
    folded in: the branch's `stats` join the entry's, its `pulses` follow
    the entry's, any other key it names replaces the entry's."""
    branch = (spec.get("byPosition") or {}).get(_unit_position(unit))
    if not branch:
        return spec
    merged = dict(spec)
    for key, value in branch.items():
        if key == "stats":
            merged["stats"] = {**(spec.get("stats") or {}), **value}
        elif key == "pulses":
            merged["pulses"] = list(spec.get("pulses") or []) + list(value)
        else:
            merged[key] = value
    return merged


def unit_trait_count(snap, unit):
    """The unit's own non-unique traits: what a trait that counts the active
    traits on the board (Jazz) is given in a one-unit fight."""
    return sum(1 for api in dict.fromkeys(unit.get("traitApis") or ())
               if api in snap.traits and snap.traits[api]["type"] != "unique")


def trait_spec(snap, api, col, trait_fx, unit=None):
    """One trait at breakpoint `col` (1 is its first level) for the engine,
    per trait-effects.json. Every row reads the column that level reads
    (`levels`/`columns`), the way the trait's table reads (`trait_value`:
    linear between keys from Set 19 on), unless a reference pins its own
    `col`. A reference is a number, a list (summed) or {"row", "col",
    "minusOne", "scale", "mult", "min", "fromCol", "else", "times",
    "perOwnTrait"}: `fromCol` makes it read `else` (0) below that
    breakpoint column, `times` multiplies it by another reference, and
    `perOwnTrait` by the unit's own non-unique traits (`unit_trait_count`).
    `unit`, the champion fighting, picks the parts that depend on who holds
    the trait (`byPosition`, `memberBonus`, `perOwnTrait`)."""
    t = snap.traits[api]
    spec = _trait_fx_entry(trait_fx[api], unit)
    c = t["curve"]
    column = t["columns"][col - 1] if col - 1 < len(t.get("columns") or ()) else col

    def rv(s):
        if isinstance(s, list):
            return sum(rv(x) for x in s)
        if isinstance(s, dict):
            if column < s.get("fromCol", 0):
                return float(s.get("else", 0.0))
            row = c.get(s["row"]) or (t.get("values") or {}).get(s["row"])
            if row is None:
                raise KeyError(f"row {s['row']!r} missing from curve table")
            v = trait_value(t, row, s.get("col", column))
            if s.get("minusOne"):
                v -= 1.0
            v *= s.get("scale", 1.0)
            v *= s.get("mult", 1.0)
            if "min" in s:   # a multiplier row that is 0 below its breakpoint
                v = max(v, s["min"])
            if "times" in s:
                v *= rv(s["times"])
            if s.get("perOwnTrait"):
                v *= float(unit_trait_count(snap, unit)) if unit is not None else 1.0
            return v
        return float(s)
    own_mult = rv(spec["ownMultiplier"]) if "ownMultiplier" in spec else 1.0
    stats = dict(spec.get("stats") or {})
    if "memberBonus" in spec and unit is not None:
        # Heartsteel: each member grants the team its own bonus. Below
        # `allFromCol` only the fighting member's own bonus is known to be
        # on the board; from it on, every member's is.
        bonus = spec["memberBonus"]
        members = bonus["members"]
        chosen = (list(members) if column >= bonus.get("allFromCol", float("inf"))
                  else [unit["api"]] if unit["api"] in members else [])
        for member in chosen:
            for key, ref in members[member].items():
                stats[f"{key}#{member}"] = ref
    out = {"api": api, "name": t["name"],
           "stats": [[k.split("#")[0], rv(s) * own_mult] for k, s in stats.items()]}
    if "timedStats" in spec:
        out["timedStats"] = []
        for grant in spec["timedStats"]:
            stats = [[key, rv(value) * own_mult] for key, value in grant["stats"].items()]
            if any(value != 0 for _, value in stats):
                out["timedStats"].append({"after": rv(grant["after"]),
                                          "interval": rv(grant.get("interval", 0)), "stats": stats})
    if spec.get("precision"):
        out["precision"] = True
    if "asPerAttackStack" in spec:
        out["asPerAttackStack"] = [rv(spec["asPerAttackStack"]), rv(spec["maxStacks"])]
    if "apPerCast" in spec:
        out["apPerCast"] = rv(spec["apPerCast"]) * 100.0
    if "ampAfterSameTarget" in spec:
        out["ampAfterSameTarget"] = [rv(spec["ampAfterSameTarget"]["amp"]),
                                     rv(spec["ampAfterSameTarget"]["seconds"])]
    for k in ("bleed", "burnOnHit", "caustic"):
        if k in spec:
            out[k] = [rv(spec[k]["pct"]), rv(spec[k]["duration"])]
    for k in ("bonusMagicPct", "durability", "durabilityWhileShielded", "omnivamp"):
        if k in spec:
            out[k] = rv(spec[k])
    if "ravager" in spec:
        out["ravager"] = [rv(spec["ravager"]["amp"]), rv(spec["ravager"]["threshold"]),
                          rv(spec["ravager"]["multiplier"])]
    if "pixies" in spec:
        cnt = spec["pixies"]["count"]
        n = cnt[col - 1] if col - 1 < len(cnt) else cnt[-1]
        out["pixies"] = rv(spec["pixies"]["adapPerPixie"]) * n
    if spec.get("riftbeast"):
        out["riftbeast"] = True
    if "shieldAtStart" in spec:
        out["shieldAtStart"] = [rv(spec["shieldAtStart"]["pct"]), rv(spec["shieldAtStart"]["duration"])]
    if "shieldAtHp" in spec:
        sh = spec["shieldAtHp"]
        out["shieldAtHp"] = [rv(sh["threshold"]), rv(sh["pct"]), rv(sh["duration"])]
    if "resistsPerAttacker" in spec:
        out["resistsPerAttacker"] = [rv(spec["resistsPerAttacker"]["armor"]),
                                     rv(spec["resistsPerAttacker"]["mr"])]
    if "takedown" in spec:
        out["takedown"] = [rv(spec["takedown"].get("healPct", 0.0)), rv(spec["takedown"].get("mana", 0.0))]
    if "faeHeal" in spec:
        cnt = spec["faeHeal"]["count"]
        n = cnt[col - 1] if col - 1 < len(cnt) else cnt[-1]
        out["faeHeal"] = [rv(spec["faeHeal"]["threshold"]), rv(spec["faeHeal"]["healPerPixie"]) * n]
    if "summoner" in spec:
        # An optional row a patch lacks is left out, so the drivers fall
        # back exactly as that patch's trait text does (AzirDamageMult).
        out["summoner"] = {k: rv(s) for k, s in spec["summoner"].items()
                           if not (isinstance(s, dict) and s.get("optional") and s["row"] not in c)}
    # Set 19 traits. The breakpoint itself goes along so a driver can tell
    # an active trait (`Fight::trait_level`: EDM's and Heartsteel's ability
    # upgrades); Set 18's specs stay as they were.
    if snap.set_no not in TRAIT_HOLD_SETS:
        out["level"] = float(t["levels"][col - 1])
        out["column"] = float(column)
    for pulse in spec.get("pulses") or ():
        resolved = trait_pulse(pulse, rv)
        if resolved is not None:
            out.setdefault("pulses", []).append(resolved)
    for extra in spec.get("bonusDamage") or ():
        pct = rv(extra["pct"])
        if pct:
            out.setdefault("bonusDamage", []).append([pct, extra["type"], extra["label"]])
    if "execute" in spec:
        threshold, count = rv(spec["execute"]["threshold"]), rv(spec["execute"]["count"])
        if threshold and count:
            out["traitExecute"] = [threshold, count]
    for key in ("abilityDamageReduction", "hpAfterFirstCast", "encore"):
        if key in spec and rv(spec[key]):
            out[key] = rv(spec[key])
    if "durabilityByMissingHealth" in spec:
        scaling = spec["durabilityByMissingHealth"]
        out["durabilityByMissingHealth"] = [rv(scaling["min"]), rv(scaling["max"])]
    if "missingHealthBonus" in spec:
        bonus = spec["missingHealthBonus"]
        out["missingHealthBonus"] = [rv(bonus.get("asPct", 0.0)), rv(bonus.get("omnivamp", 0.0)),
                                     rv(bonus["max"])]
    if "ricochet" in spec:
        count, pct = rv(spec["ricochet"]["count"]), rv(spec["ricochet"]["pct"])
        if count and pct:
            out["ricochet"] = [count, pct]
    if "adapAfterHits" in spec:
        out["adapAfterHits"] = [rv(spec["adapAfterHits"]["hits"]), rv(spec["adapAfterHits"]["adap"])]
    if "abilityUpgrade" in spec and rv(spec["abilityUpgrade"]) > 0:
        out["abilityUpgrade"] = True
    if "captivate" in spec:
        cap = spec["captivate"]
        out["captivate"] = [rv(cap["damageReduction"]), rv(cap["ampPer"]), rv(cap["seconds"]),
                            rv(cap["healOnDeath"])]
    if spec.get("note"):
        out["note"] = spec["note"]
    return out


def trait_pulse(pulse, rv):
    """One `pulses` entry of trait-effects.json resolved for the engine:
    grants made at `after` seconds (0 is combat start) and every `interval`
    after it (0: once), `count` times in all (0: no limit). A grant is any of
    `stats` (kept for the fight: adPct, ap, adap, asPct, armor, mr, amp, hp),
    `mana`, `healPct` (of max health), `shield` ({pct of max health or flat,
    duration; no duration: the whole fight}), `decayingAs` ({pct, duration}:
    attack speed that falls to nothing over the duration), `stunAll` (seconds,
    every enemy), `maxHpDot` ({pct, duration}: every enemy takes that share of
    its max health as magic damage over the duration) and `manaCost` (the
    ability's mana cost falls by that share of the unit's base bar). None
    when it grants nothing at this breakpoint."""
    out = {"after": rv(pulse.get("after", 0.0)), "interval": rv(pulse.get("interval", 0.0)),
           "count": rv(pulse.get("count", 0.0)), "stats": [], "mana": 0.0, "healPct": 0.0,
           "shield": [0.0, 0.0, 0.0], "decayingAs": [0.0, 0.0], "stunAll": 0.0,
           "maxHpDot": [0.0, 0.0], "manaCost": 0.0}
    for key, ref in (pulse.get("stats") or {}).items():
        value = rv(ref)
        if value:
            out["stats"].append([key, value])
    for key in ("mana", "healPct", "stunAll", "manaCost"):
        if key in pulse:
            out[key] = rv(pulse[key])
    if "shield" in pulse:
        shield = pulse["shield"]
        out["shield"] = [rv(shield.get("pct", 0.0)), rv(shield.get("flat", 0.0)),
                         rv(shield["duration"]) if "duration" in shield else 1e9]
    for key in ("decayingAs", "maxHpDot"):
        if key in pulse:
            out[key] = [rv(pulse[key]["pct"]), rv(pulse[key]["duration"])]
    granted = (out["stats"] or out["mana"] or out["healPct"] or out["shield"][0] or out["shield"][1]
               or out["decayingAs"][0] or out["stunAll"] or out["maxHpDot"][0] or out["manaCost"])
    return out if granted else None


def driver_name(unit):
    """The engine driver for a unit, by the unit's api name."""
    return engine().DRIVERS.get(unit["api"])


def has_driver(unit):
    return unit["api"] in engine().DRIVERS


def ability_radius_rows(unit, kit_hand):
    """The area radii kits.json states for one unit, as extra kit rows.

    Riot publishes some of them as curve rows (`HexRadius`, `BigHexRadius`,
    `FirestormHexRadius`, …) and the engine already reads those; the rest
    appear only in the ability's own tooltip prose with no row behind them,
    so the hand file transcribes the number together with the sentence it
    came from. Only those are returned: a radius the data publishes stays
    the data's, so a later patch that changes it takes effect on its own.
    """
    entry = ((kit_hand.get("units") or {}).get(unit["api"])) or {}
    return {name: float(radius["hexes"])
            for name, radius in (entry.get("radii") or {}).items()
            if radius.get("source") == "tooltip"}


UNIQUE_ROW_PREFIX = "Unique."


def unique_trait_rows(snap, unit, star):
    """The rows of the unit's own single-unit traits, as extra kit rows.

    A trait of type `unique` belongs to one champion and is always active
    while that champion is fielded, so it is part of the kit in everything
    but where Riot stores its numbers. Most of those tables are the unit's
    own curve table again (the rows are already in the kit under their own
    names); the rest exist only on the trait (Dr. Mundo's, Nunu's, Rakan's,
    Sona's, Teemo's in 19.1). Every row of every unique trait the unit
    carries is handed to its driver twice:

    - `Unique.<Row>`: read the way a unit row is read, at the fight's star,
      holding the last column at or below it. Right for the star-indexed
      tables and for the one-breakpoint tables (columns 0 and 1) alike.
    - `Unique.<Row>@<column>`: one literal column, for the rare row whose
      columns are something else (a list of thresholds).

    A row in both `curveTable` and `curveValues` reads from the table. With
    two unique traits on one unit the first in `traitApis` order wins a
    shared row name."""
    rows = {}
    for api in unit.get("traitApis") or ():
        trait = snap.traits.get(api)
        if not trait or trait.get("type") != "unique":
            continue
        for name, row in {**(trait.get("values") or {}), **trait["curve"]}.items():
            if not row:
                continue
            value = curve_at(row, star)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                rows.setdefault(f"{UNIQUE_ROW_PREFIX}{name}", float(value))
            for column, at in row:
                if isinstance(at, (int, float)) and not isinstance(at, bool):
                    rows.setdefault(f"{UNIQUE_ROW_PREFIX}{name}@{column:g}", float(at))
    return rows


def extra_kit_specs(snap, driver, star, kit_hand=None):
    """The other kits a driver reads, {key: kit_spec}: whatever it declared
    in `Driver::EXTRAS` (the engine lists them as DRIVER_EXTRAS), resolved
    against the snapshot at the fight's star. A key is a unit api name or an
    extra ability's key (`Snapshot.kit_source`); one the snapshot lacks is a
    ValueError here, when the spec is built, not a panic mid-fight. Each kit
    carries its own unit's unique-trait rows and any tooltip radii the hand
    file states under that key."""
    keys = getattr(engine(), "DRIVER_EXTRAS", {}).get(driver) or ()
    kits = {}
    for key in keys:
        try:
            unit, variant = snap.kit_source(key)
        except KeyError as error:
            raise ValueError(f"driver {driver} declares the extra kit {key!r}: {error.args[0]}") from None
        extra_rows = {**ability_radius_rows({"api": key}, kit_hand or {}),
                      **unique_trait_rows(snap, unit, star)}
        kits[key] = kit_spec(unit, star, None, extra_rows, variant)
    return kits


def board_positions(slots, geometry):
    """Place the schematic board's slots in lanes and rows, in place.

    Place the standard FRONTLINERS + BACKLINERS board or a frontline alone,
    only when the caller supplied no positions of its own. Legacy three- and
    five-slot mechanics fixtures and archived probes keep their old layouts.
    Any other board keeps no position, preserving its nearby-only selection.
    """
    if geometry not in FRONT_LANES or any("lane" in slot for slot in slots):
        return slots
    if len(slots) in (3, 5):
        front, front_count = LEGACY_FRONT_LANES[geometry], 3
    elif len(slots) in (FRONTLINERS, FRONTLINERS + BACKLINERS):
        front, front_count = FRONT_LANES[geometry], FRONTLINERS
    else:
        return slots
    back = BACK_LANES[geometry]
    for index, slot in enumerate(slots):
        if index < front_count:
            slot["lane"], slot["row"] = front[index], 0
        else:
            slot["lane"], slot["row"] = back[index - front_count], BACK_ROW
    return slots


def set_geometry(spec, geometry):
    """Change a built spec's formation, its slot positions included.

    A spec carries both the flag the engine reads and the lanes and rows
    `board_positions` gave its slots, so moving one without the other would
    leave an area with a radius measuring the formation the spec no longer
    claims. A board that opted out of positions stays opted out.
    """
    if geometry not in GEOMETRIES:
        raise ValueError(f"unknown target geometry {geometry!r}")
    spec["geometry"] = geometry
    slots = spec["dummies"]["slots"]
    if all(slot.get("lane") is not None for slot in slots):
        for slot in slots:
            slot.pop("lane", None)
            slot.pop("row", None)
        board_positions(slots, geometry)
    return spec


def calc_value(unit, name, star, ad, ap, max_hp, armor, mr, runtime=None, base_ad=None):
    """Fold one of the unit's ability calculations at the given stats: the
    engine's calc_value on the unit's kit at `star`. Term conventions (from
    the display values the data resolves them to): an AttackDamage
    coefficient is the damage at the unit's base attack damage for that
    star and scales with the attack damage it has (the rows grow ×1.5 per
    star exactly like base AD, so Warwick's 200/300/450 bite is 500% AD
    throughout); AbilityPower ones are a flat amount per 100 AP;
    HealthMax/Armor/MagicResist/BasicAttackDamage and calc-to-calc
    references are fractions."""
    if base_ad is None:
        base_ad = unit["stats"]["ad"] * AD_PER_STAR ** (star - 1)
    return engine().calc_value(kit_spec(unit, star), name, ad, ap, max_hp, armor, mr, base_ad,
                               runtime or None)


def trait_notes(snap, ctx_traits, trait_fx):
    """What the active traits leave unmodeled: their hand-file notes, in
    context order."""
    return [f"{snap.traits[api]['name']}: {trait_fx[api]['note']}"
            for api, _ in ctx_traits if trait_fx[api].get("note")]


def cell_spec(snap, unit, star, geometry, ctx_traits, dummy_spec, duration=None, pressure=None,
              item_fx=None, trait_fx=None, pool=(), items=(), driver=None, cast_timing=None,
              kit_hand=None):
    """Everything the engine needs for one unit's fights: kits per form,
    dummies (armed and standing for the board per the objective), the
    role's and the traits' contributions, the item pool for an
    enumeration or the build's items for one fight. `cast_timing` replaces
    the set's cast-timing.json ({} = no timelines: the flat cast rules)."""
    item_fx = item_fx if item_fx is not None else load_item_effects(snap.set_no)
    trait_fx = trait_fx if trait_fx is not None else load_trait_effects(snap.set_no)
    cast_timing = cast_timing if cast_timing is not None else load_cast_timing(snap.set_no)
    kit_hand = kit_hand if kit_hand is not None else load_kits(snap.set_no)
    objective = unit.get("objective", "carry")
    auto_pressure = pressure is None
    if pressure is None:
        pressure = objective in PRESSURED
    if duration is None:
        duration = fight_duration(unit)
    board = objective == "tank"
    # A tank fight maps the whole enemy board onto the slots; every other
    # fight takes each slot's own count, which is 0 for the backline (a
    # damage target that never attacks).
    streams = dummy_spec.get("board") if board else None
    slots = board_positions(
        [dict(s, streams=int(streams[i]) if streams else int(s.get("streams", 1)))
         for i, s in enumerate(dummy_spec["slots"])], geometry)
    radii = {**ability_radius_rows(unit, kit_hand), **unique_trait_rows(snap, unit, star)}
    kits = {"base": kit_spec(unit, star, None, radii)}
    if unit.get("forms"):
        kits["AD"] = kit_spec(unit, star, "AD", radii)
        kits["AP"] = kit_spec(unit, star, "AP", radii)
    # Native periodic hits drive item callbacks on the donor and recipient.
    # Numerical integration slices cannot invent Flail or incoming Titan procs.
    dot_periods = (kit_hand.get("units", {}).get(unit["api"], {})
                   .get("dotCritPeriods", {}))
    for kit in kits.values():
        if dot_periods:
            kit["dotCritPeriods"] = {
                src: float(kit["rows"][period["row"]] if isinstance(period, dict) else period)
                for src, period in dot_periods.items()
            }
    kind = unit_role_kind(unit)
    role = {"manaRegen": CASTER_MANA_REGEN if kind == "Caster" else 0.0,
            "asPct": FIGHTER_AS_BY_STAGE[STAGE] if kind == "Fighter" else 0.0}
    driver = driver or driver_name(unit)
    return {
        "unit": {"api": unit["api"], "name": unit["name"], "kind": kind, "attack": bool(unit["attack"]),
                 "objective": objective, "range": unit["stats"]["range"],
                 "castTime": unit.get("castTime"), "timing": cast_timing_spec(unit, cast_timing),
                 "hasForms": bool(unit.get("forms")),
                 # what fills the bar. The engine runs Mana (attacks, regen,
                 # damage taken) and Time (the clock); Ammo, Rage and a
                 # manaless role open without a bar and are the driver's
                 "resource": unit.get("resource") or "Mana",
                 # the kits the driver declared it reads (Driver::EXTRAS)
                 "extraKits": extra_kit_specs(snap, driver, star, kit_hand),
                 # a copy per spec: handing out the snapshot's own stat dicts
                 # let a caller that edited a summon's numbers (a test tuning
                 # Krug's mini) change them for every later fight in the process
                 "extras": {api: dict(e["stats"]) for api, e in snap.extras.items()}},
        "star": star, "kits": kits, "geometry": geometry, "duration": float(duration),
        "meleeRepositionSeconds": dummy_spec.get("meleeRepositionSeconds", 0.0),
        "pressure": bool(pressure), "autoPressure": auto_pressure, "immortal": objective == "tank",
        "enemyDebuffs": dummy_spec.get("enemyDebuffs", tank_debuffs(snap))
                        if board and pressure else {},
        "targetDebuffs": dummy_spec.get("targetDebuffs", target_debuffs(snap)) if not board else {},
        "dummies": {"critEv": dummy_spec.get("critEv", 1.1), "slots": slots},
        "role": role,
        "traits": [trait_spec(snap, api, col, trait_fx, unit) for api, col in ctx_traits],
        "pool": [item_spec(snap, api, item_fx, unit) for api in pool],
        "items": [item_spec(snap, api, item_fx, unit) for api in items],
        "driver": driver,
    }


def simulate(snap, unit, star, item_apis, geometry, ctx_traits, dummy_spec, duration=None,
             item_fx=None, trait_fx=None, driver=None, pressure=None, trace=False, cast_timing=None):
    """One build's fight: (opening sheet, result). The duration and whether
    the dummies hit back follow the unit's objective unless given; `driver`
    names another engine driver ("Driver" is the plain base: attacks only);
    with `trace` the result carries every event as (t, kind, amount,
    target, src, hp)."""
    spec = cell_spec(snap, unit, star, geometry, ctx_traits, dummy_spec, duration, pressure,
                     item_fx, trait_fx, items=list(item_apis), driver=driver, cast_timing=cast_timing)
    return engine().simulate(spec, trace)


def enumerate_builds(snap, unit, star, geometry, ctx_traits, dummy_spec, pool, duration=None,
                     top=None, workers=0, item_fx=None, trait_fx=None, *, include_scores=False):
    """Every multiset of three pool items (unique items at most once),
    simulated on every core and sorted best first (rank_key, ties by the
    build's api names): ([(combo, sheet, result), ...] for the top rows,
    build count). With `include_scores`, also return full-precision compact
    scores for every legal build, from the same enumeration pass."""
    spec = cell_spec(snap, unit, star, geometry, ctx_traits, dummy_spec, duration, None,
                     item_fx, trait_fx, pool=list(pool))
    if include_scores:
        count, rows, scores = engine().analyze_cell(spec, top or CACHED_ROWS, workers)
        if len(scores) != count:
            raise ValueError("core analysis requires every enumerated build")
    else:
        count, rows = engine().run_cell(spec, top or CACHED_ROWS, workers)
    out = [(tuple(pool[i] for i in idx), sheet, res) for idx, sheet, res in rows]
    return (out, count, scores) if include_scores else (out, count)


# ---------------------------------------------------------------------------
# enumeration + ranking
# ---------------------------------------------------------------------------

def pool_items(snap, item_fx):
    """The craftable completed items a build may hold: every standard
    completed item (two components) that isn't excluded by hand."""
    excluded = (item_fx.get("excluded") or {})
    out = []
    for api, it in snap.items.items():
        if not api.startswith("DA_") or api in excluded:
            continue
        if any(x in api for x in ("Artifact", "Radiant", "Emblem", "Component", "Spatula")):
            continue
        if len(it["composition"]) != 2:
            continue
        out.append(api)
    return sorted(out, key=lambda a: snap.items[a]["name"])


def rank_key(res, objective="carry"):
    """Carries and fighters: killers by kill time, ties broken by the
    damage they had to spare (the uncapped total, i.e. overkill); the rest
    after them by damage dealt (a fighter's stops when it dies). Tanks: by
    how long they held the dummies, then by the damage their stuns denied,
    then damage dealt. Capped tanks are compared at double pressure before
    utility; surviving both tests leaves them tied."""
    if objective == "tank":
        capped = res.get("survivalCapped", False)
        stress_capped = capped and res.get("stressCapped", False)
        return (-res.get("aliveTime", 0.0), -int(capped),
                -(res.get("stressAliveTime") or 0.0) if capped else 0.0,
                -int(stress_capped),
                0.0 if stress_capped else -res.get("denied", 0.0),
                0.0 if stress_capped else -res["total"])
    if res["killTime"] is not None:
        return (0, res["killTime"], -res.get("rawTotal", res["total"]))
    return (1, 0.0, -res["total"], -res.get("rawTotal", res["total"]))


def _core_metric(score, objective):
    """Choose a comparable primary outcome, respecting the fight limits.

    Compact scores are (item indices, kill time, damage, hold time, regular
    survival cap, stress hold time, stress survival cap), in engine rank order.
    Secondary ranking tie-breaks do not turn equal primary outcomes into an
    item requirement.
    """
    if objective != "tank":
        return "killTime" if score[1] is not None else "damage"
    if not score[4]:
        return "aliveTime"
    return "capped" if score[6] else "stressAliveTime"


def _core_gap(score, baseline, metric):
    """(status, value, loss percent). A missing clear or survival cap is a
    different outcome, not a made-up kill time or exact survival penalty."""
    if metric == "killTime":
        if score[1] is None:
            return "noClear", None, None
        value, reference = score[1], baseline[1]
        loss = 100.0 * (value - reference) / reference if reference > 0 else None
    elif metric == "damage":
        value, reference = score[2], baseline[2]
        loss = 100.0 * (reference - value) / reference if reference > 0 else None
    elif metric == "aliveTime":
        value, reference = score[3], baseline[3]
        loss = 100.0 * (reference - value) / reference if reference > 0 else None
    elif metric == "stressAliveTime":
        if not score[4]:
            return "shortSurvival", score[3], None
        value, reference = score[5], baseline[5]
        loss = (100.0 * (reference - value) / reference
                if reference and value is not None else None)
    else:  # both survival tests capped: only other double survivors tie
        if not (score[4] and score[6]):
            return "belowCap", score[5] if score[4] else score[3], None
        return "comparable", score[5], 0.0
    return ("comparable", value, max(0.0, loss)) if loss is not None else ("unavailable", value, None)


def _core_performance(score, baseline, metric):
    status, value, loss = _core_gap(score, baseline, metric)
    return {"status": status, "lossPct": loss, "metric": metric, "value": value,
            "killTime": score[1], "total": score[2], "aliveTime": score[3],
            "survivalCapped": score[4], "stressAliveTime": score[5], "stressCapped": score[6]}


def analyze_cores(snap, unit, pool, scores, threshold_pct=CORE_TOLERANCE_PCT, limit=CORE_CANDIDATES,
                  *, pair_scores=None, min_completions=None):
    """Find flexible foundations in ALL full three-item fights, never in
    the truncated display table. Carries/fighters fix two slots; tanks one.

    A completion qualifies when its primary outcome is within the stated
    tolerance of the scenario's best. Carry/fighter cores need at least two
    qualifying third items, before any grouping or display limit is applied;
    tanks need one qualifying completion. With actual two-item `pair_scores`,
    carry/fighter cores sort by that two-item primary outcome, then flexibility.
    We keep only the strongest pair among cores sharing a near-optimal full
    three-item completion. Only kept pairs suppress later suggestions, so
    overlaps do not merge unrelated choices through a chain of weaker pairs.
    Without pair scores (and for tanks), selection uses completion counts.
    These counts describe options, not drop probabilities or match frequency.
    Removing an item bans every copy and reoptimizes the entire build. A
    duplicate core also tests the best build with one fewer copy allowed.
    """
    size = 1 if unit["objective"] == "tank" else 2
    if min_completions is None:
        min_completions = 2 if size == 2 else 1
    if min_completions < 1:
        raise ValueError("core analysis requires at least one qualifying completion")
    use_pairs = size == 2 and pair_scores is not None
    result = {"thresholdPct": threshold_pct, "coreSize": size, "minCompletions": min_completions,
              "metric": None, "status": "empty", "buildsEvaluated": len(scores),
              "nearBuildCount": 0, "qualifyingCoreCount": 0,
              "selectionMode": "twoItemSpike" if use_pairs else "completions",
              "pairBuildsEvaluated": len(pair_scores) if use_pairs else 0,
              "groupedCoreCount": 0,
              "optimal": None, "essentialItems": [], "requiredItems": [], "candidates": [], "coreStats": {}}
    if not scores:
        return result
    baseline = scores[0]
    metric = _core_metric(baseline, unit["objective"])
    result.update(metric=metric, status="noDamage" if metric == "damage" and baseline[2] <= 0 else "ok")
    gaps = [_core_gap(score, baseline, metric) for score in scores]
    near = [status == "comparable" and loss <= threshold_pct + 1e-9
            for status, _, loss in gaps]
    result["nearBuildCount"] = sum(near)

    def core_id(core):
        return "|".join(sorted(pool[i] for i in core))

    def build(index):
        if index is None:
            return None
        score = scores[index]
        apis = [pool[i] for i in score[0]]
        return {"items": [snap.items[api]["name"] for api in apis], "itemApis": apis,
                "performance": _core_performance(score, baseline, metric)}

    def replacement_verdict(index):
        if index is None:
            return False, None
        status = gaps[index][0]
        # A missed clear/cap is observable, but its percentage cost is
        # censored. For example, 59.999s versus 60s+ cannot prove a >5% loss.
        return (status == "comparable" and not near[index],
                {"noClear": "clear", "shortSurvival": "survivalLimit",
                 "belowCap": "bothSurvivalLimits"}.get(status))

    result["optimal"] = build(0)
    groups = {}
    without, fewer = {}, {}
    remaining = set(range(len(pool)))
    remaining_fewer = set(remaining)
    for index, score in enumerate(scores):
        combo = tuple(score[0])
        # AAB contributes AA and AB once apiece, not two votes for AB.
        for core in sorted(set(itertools.combinations(combo, size))):
            groups.setdefault(core, []).append(index)
        if remaining:
            absent = remaining.difference(combo)
            without.update((i, index) for i in absent)
            remaining.difference_update(absent)
        if remaining_fewer:
            allowed = {i for i in remaining_fewer if combo.count(i) < 2}
            fewer.update((i, index) for i in allowed)
            remaining_fewer.difference_update(allowed)

    exclusions = {}
    for i, api in enumerate(pool):
        alternative = without.get(i)
        essential, required_for = replacement_verdict(alternative)
        exclusions[i] = {"item": snap.items[api]["name"], "itemApi": api,
                         "essential": essential, "requiredFor": required_for,
                         "without": build(alternative)}
    ordered = [exclusions[i] for i in sorted(exclusions, key=lambda i: pool[i])]
    result["essentialItems"] = [record for record in ordered if record["essential"]]
    result["requiredItems"] = [record for record in ordered if record["requiredFor"]]

    candidates = []
    for core, indices in groups.items():
        best = indices[0]
        count = sum(near[i] for i in indices)
        stats = {"best": _core_performance(scores[best], baseline, metric),
                 "nearCount": count, "totalCount": len(indices)}
        result["coreStats"][core_id(core)] = stats
        if count >= min_completions:
            candidates.append((core, indices, stats))
    result["qualifyingCoreCount"] = len(candidates)
    if use_pairs:
        pairs = {tuple(sorted(score[0])): score for score in pair_scores}
        if len(pairs) != len(pair_scores) or any(len(core) != 2 for core in pairs):
            raise ValueError("two-item spike analysis requires distinct two-item scores")
        if groups.keys() - pairs.keys():
            raise ValueError("two-item spike analysis requires scores for every candidate pair")

        def pair_rank(score):
            # Compare genuine two-item fights, never their eventual three-item
            # results. Secondary overkill tie-breaks do not imply a better spike.
            return (0, score[1]) if score[1] is not None else (1, -score[2])

        pair_baseline = min(pair_scores, key=pair_rank)
        pair_metric = _core_metric(pair_baseline, unit["objective"])
        candidates.sort(key=lambda entry: (*pair_rank(pairs[entry[0]]), -entry[2]["nearCount"],
                                           entry[2]["best"]["lossPct"], core_id(entry[0])))
        grouped, covered = [], set()
        for entry in candidates:
            near_indices = {i for i in entry[1] if near[i]}
            if not near_indices.isdisjoint(covered):
                continue
            grouped.append(entry)
            covered.update(near_indices)
        candidates = grouped
    else:
        candidates.sort(key=lambda entry: (-entry[2]["nearCount"], entry[2]["best"]["lossPct"], core_id(entry[0])))
    result["groupedCoreCount"] = len(candidates)
    for core, indices, stats in candidates[:limit]:
        best_score = scores[indices[0]]
        local_metric = _core_metric(best_score, unit["objective"])
        completions = []
        for i in indices:
            flex = list(scores[i][0])
            for item in core:
                flex.remove(item)
            apis = [pool[j] for j in flex]
            completions.append({**build(i), "flexItems": [snap.items[api]["name"] for api in apis],
                                "flexApis": apis,
                                "vsCore": _core_performance(scores[i], best_score, local_metric)})
        members = []
        for i in sorted(set(core)):
            record = dict(exclusions[i], copies=core.count(i))
            if core.count(i) > 1:
                alternative = fewer.get(i)
                essential, required_for = replacement_verdict(alternative)
                record.update(fewerCopies=build(alternative),
                              copiesEssential=essential, copiesRequiredFor=required_for)
            members.append(record)
        apis = [pool[i] for i in core]
        candidate = {"id": core_id(core), "items": [snap.items[a]["name"] for a in apis],
                     "itemApis": apis, "best": build(indices[0]),
                     "nearCount": stats["nearCount"], "totalCount": stats["totalCount"],
                     "completions": completions, "exclusions": members}
        if use_pairs:
            candidate["spike"] = _core_performance(pairs[core], pair_baseline, pair_metric)
        result["candidates"].append(candidate)
    return result


def cached_core_contexts(slug, paths=None, *, snap=None):
    """Read scenario comparisons for a champion from the current cache.
    No request-time simulation; missing cells stay explicitly missing.
    coreStats includes every foundation, including those outside a cell's
    six displayed suggestions, so coverage never depends on a display limit.
    """
    snap = snap or load_snapshot()
    paths = paths if paths is not None else cell_paths(snap)
    keys = [key for unit_slug, key in paths if unit_slug == slug]
    if not keys:
        raise ValueError(f"unknown unit {slug}")
    scenarios = []
    for key in keys:
        cell = cached_scenario(slug, key, paths)
        if cell is not None and "coreAnalysis" in cell:
            sc = cell["scenario"]
            analysis = cell["coreAnalysis"]
            scenarios.append({**{k: sc[k] for k in ("key", "label", "star", "geometry", "traits", "threat")},
                              "coreStats": analysis["coreStats"]})
    return {"unit": slug, "revision": snapshot_revision(snap), "thresholdPct": CORE_TOLERANCE_PCT,
            "totalScenarios": len(keys), "scenarios": scenarios}




# ---------------------------------------------------------------------------
# cache + warm (mirrors builds.py: content-addressed cells, one warmer)
# ---------------------------------------------------------------------------

def modeled_units(snap):
    """Units with a driver, in cost then name order."""
    out = [u for u in snap.units.values() if has_driver(u)]
    return sorted(out, key=lambda u: (u["cost"], u["name"]))


def unit_slug(unit):
    """The unit's key in URLs, cache file names and the frontend: the slug
    its snapshot gave it (`unit_slugs`: the display name, or the champion
    part of the api name where two shop units share one)."""
    return unit.get("slug") or name_slug(unit["name"])


def cells(snap=None):
    snap = snap or load_snapshot()
    return [(unit_slug(u), key) for u in modeled_units(snap) for key in unit_scenarios(u)]


def cell_paths(snap=None):
    snap = snap or load_snapshot()
    base = hashlib.sha256(SOURCE_HASH.encode())
    base.update(snap.patch.encode())
    base.update(snap.hash_inputs().encode())
    for fn in ("item-effects.json", "trait-effects.json", "kits.json", "cast-timing.json"):
        p = os.path.join(set_dir(snap.set_no), fn)
        if os.path.exists(p):
            with open(p, "rb") as f:
                base.update(f.read())
    # the slices' kit fragments feed cell_spec exactly as kits.json does
    for p in kit_files(snap.set_no):
        if os.path.basename(os.path.dirname(p)) == "kits.d":
            with open(p, "rb") as f:
                base.update(os.path.basename(p).encode() + b"\0" + f.read())
    base.update(json.dumps([FIGHT_DURATION, TANK_DURATION, FRONTLINERS, BACKLINERS,
                            DUMMY_STAR, STAGE, CACHED_ROWS, sorted(SCENARIOS)]).encode())
    paths = {}
    for u in modeled_units(snap):
        slug = unit_slug(u)
        for key, sc in unit_scenarios(u).items():
            h = base.copy()
            h.update(json.dumps([u["api"], key, sc], sort_keys=True).encode())
            paths[(slug, key)] = os.path.join(
                CACHE_DIR, f"{slug}-{key}-{h.hexdigest()[:16]}.json")
    return paths


def cell_ready(snap=None):
    return {f"{slug}/{key}": os.path.exists(p)
            for (slug, key), p in cell_paths(snap).items()}


def cached_scenario(slug, key, paths=None):
    paths = paths or cell_paths()
    if (slug, key) not in paths:
        raise ValueError(f"unknown cell {slug}/{key}")
    p = paths[(slug, key)]
    if not os.path.exists(p):
        return None
    with open(p) as f:
        return json.load(f)


def leaderboard_scenarios():
    """Fixed comparison conditions; `best` uses each unit's highest legal star."""
    out = {}
    for star, geometry, traits, threat in itertools.product(
            ("best", "s1", "s2", "s3"), GEOMETRIES, TRAIT_CONTEXTS, TANK_THREATS):
        key = f"{star}-{geometry}-{traits}-{threat}"
        out[key] = {"key": key, "star": star, "geometry": geometry,
                    "traits": traits, "threat": threat}
    return out


def leaderboard_rank_key(performance, objective):
    """Compare primary outcomes across champions without awarding overkill.

    The winning items still follow the unit's full build ranking. Equal
    champion outcomes share a rank; tanks surviving both limits stay tied.
    """
    if objective == "tank":
        capped = performance["survivalCapped"]
        return (-performance["aliveTime"], -int(capped),
                -(performance["stressAliveTime"] or 0.0) if capped else 0.0,
                -int(capped and performance["stressCapped"]))
    if performance["killTime"] is not None:
        return (0, performance["killTime"])
    return (1, -performance["total"])


def leaderboard_runner_up(payload):
    """The second ranked three-item build, compared on exact primary outcomes.

    Older cells may already retain its full-precision score in core analysis.
    Match the second display row's item multiset; never infer it from rounded
    times or substitute the next build with a different primary outcome.
    """
    rows, best = payload.get("rows", []), payload.get("best")
    if len(rows) < 2 or not best:
        return None
    items = rows[1].get("items", [])
    if len(items) != 3 or any(not isinstance(item, str) for item in items):
        raise ValueError("invalid second-ranked TFT build")
    wanted = sorted(items)
    if wanted == sorted(rows[0].get("items", [])):
        raise ValueError("second-ranked TFT build repeats the optimal items")
    runner = payload.get("runnerUp")
    if runner is None:
        analysis = payload.get("coreAnalysis", {})
        optimal = analysis.get("optimal")
        if not optimal:
            return None
        if sorted(optimal.get("itemApis", [])) != sorted(best["itemApis"]):
            raise ValueError("TFT core analysis does not match its optimal build")
        pending = [analysis]
        while pending:
            record = pending.pop()
            if isinstance(record, dict):
                if (len(record.get("itemApis", [])) == 3 and "performance" in record
                        and sorted(record.get("items", [])) == wanted):
                    runner = record
                    break
                pending.extend(record.values())
            elif isinstance(record, list):
                pending.extend(record)
    if runner is None:
        return None
    apis = runner.get("itemApis", [])
    if (len(apis) != 3 or any(not isinstance(api, str) for api in apis)
            or sorted(apis) == sorted(best["itemApis"])
            or "items" in runner and sorted(runner["items"]) != wanted):
        raise ValueError("TFT runner-up does not match a distinct second-ranked build")
    objective = payload.get("objective", best.get("objective", "carry"))
    first, second = best["performance"], runner["performance"]
    if leaderboard_rank_key(second, objective) < leaderboard_rank_key(first, objective):
        raise ValueError("TFT runner-up ranks ahead of its optimal build")

    def score(performance):
        return ((), performance["killTime"], performance["total"], performance["aliveTime"],
                performance["survivalCapped"], performance["stressAliveTime"], performance["stressCapped"])

    baseline = score(first)
    return {"items": list(items), "itemApis": list(apis),
            "performance": _core_performance(score(second), baseline, _core_metric(baseline, objective))}


@lru_cache(maxsize=2048)
def _leaderboard_best(path, mtime_ns, size):
    """Retain only a compact winner from each version of a scenario file.

    Request handlers never simulate. File metadata invalidates replaced
    cells, and missing files are checked before calling this cache.
    """
    with open(path) as f:
        payload = json.load(f)
    if not payload.get("rows"):
        return None
    if not payload.get("best"):
        raise ValueError("scenario lacks an exact leaderboard result; recalculate its cache")
    return {"best": payload["best"], "buildsEvaluated": payload["buildsEvaluated"],
            "secondBest": leaderboard_runner_up(payload),
            "computedAt": payload["computedAt"],
            "meleeRepositionSeconds": payload.get("scenario", {}).get("dummy", {}).get("meleeRepositionSeconds", 0.0)}


def cached_leaderboard(key, paths=None, *, snap=None):
    """One optimized build per eligible champion under matching conditions.

    Damage keeps the protected carry / pressured fighter models, resolved
    for the equipped form. Tanks use the selected shared pressure preset.
    Cold winners are listed
    explicitly instead of being replaced with zeroes or another scenario.
    """
    selection = leaderboard_scenarios().get(key)
    if selection is None:
        raise ValueError(f"unknown leaderboard scenario {key}")
    snap = snap or load_snapshot()
    paths = cell_paths(snap) if paths is None else paths
    boards = {"damage": [], "tanks": []}
    pending, expected = [], 0
    for unit in modeled_units(snap):
        stars = unit_stars(unit)
        star = max(stars) if selection["star"] == "best" else int(selection["star"][1:])
        if star not in stars:
            continue
        slug = unit_slug(unit)
        scenario = f"s{star}-{selection['geometry']}-{selection['traits']}"
        if unit["objective"] == "tank" and selection["threat"] != "mixed":
            scenario += "-" + selection["threat"]
        identity = {"unit": slug, "unitName": unit["name"], "cost": unit["cost"],
                    "star": star, "scenario": scenario, "objective": unit["objective"]}
        expected += 1
        path = paths.get((slug, scenario))
        cached = None
        if path:
            try:
                stat = os.stat(path)
                cached = _leaderboard_best(path, stat.st_mtime_ns, stat.st_size)
            except FileNotFoundError:
                pass
        if cached is None:
            pending.append(identity)
            continue
        best = cached["best"]
        entry = {**identity, "unitApi": unit["api"], **equipped_metadata(unit, best),
                 "items": [snap.items[a]["name"] for a in best["itemApis"]],
                 "itemApis": list(best["itemApis"]), "performance": dict(best["performance"]),
                 "score": list(leaderboard_rank_key(best["performance"], unit["objective"])),
                 "buildsEvaluated": cached["buildsEvaluated"], "computedAt": cached["computedAt"]}
        if cached["secondBest"] is not None:
            second = cached["secondBest"]
            entry["secondBest"] = {"items": [snap.items[api]["name"] for api in second["itemApis"]],
                                   "itemApis": list(second["itemApis"]), "performance": dict(second["performance"])}
        if cached["meleeRepositionSeconds"] > 0:
            entry["meleeRepositionSeconds"] = cached["meleeRepositionSeconds"]
        boards["tanks" if unit["objective"] == "tank" else "damage"].append(entry)
    for rows in boards.values():
        rows.sort(key=lambda row: (row["score"], row["unitName"], row["unitApi"]))
        previous_score, rank = None, 0
        for position, row in enumerate(rows, 1):
            if row["score"] != previous_score:
                rank = position
            row["rank"] = rank
            previous_score = row["score"]
    return {"set": snap.set_no, "patch": snap.patch, "revision": snapshot_revision(snap),
            "selection": selection, "complete": not pending, "expectedCount": expected,
            "readyCount": expected - len(pending), "pending": pending, **boards}


def equipped_metadata(unit, measured):
    """Use the measured loadout's form and role, including melee Nidalee."""
    form = measured.get("form")
    kind = measured.get("kind", unit["kind"])
    prefix = "Attack" if form == "AD" else "Magic" if form == "AP" else unit["roleName"].split()[0]
    return {"form": form, "kind": kind, "role": f"{prefix} {kind}",
            "range": measured.get("range", unit["stats"]["range"]),
            "objective": measured.get("objective", unit["objective"]),
            "pressure": measured.get("pressure", unit["objective"] in PRESSURED)}


def cell_rows(snap, unit, out, count=CACHED_ROWS):
    """The cached rows of a cell: the top `count` builds of an enumeration,
    rounded as the dashboard shows them."""
    rows = []
    previous_key, previous_rank = None, None
    for n, (combo, sheet, res) in enumerate(out[:count], 1):
        measured = equipped_metadata(unit, sheet)
        pressured = measured["pressure"]
        key = rank_key(res, unit["objective"])
        rank = previous_rank if unit["objective"] == "tank" and key == previous_key else n
        previous_key, previous_rank = key, rank
        row = {
            **measured,
            "rank": rank, "items": [snap.items[a]["name"] for a in combo],
            "ad": round(sheet["ad"], 1), "ap": round(sheet["ap"]),
            "attackSpeed": round(sheet["as"], 2),
            "crit": round(sheet["crit"] * 100), "precision": sheet["precision"],
            "killTime": round(res["killTime"], 2) if res["killTime"] is not None else None,
            "dps": round(res["dps"]), "total": round(res["total"]),
            "overkill": round(res["rawTotal"] - res["total"]),
            "attacks": res["attacks"], "casts": res["casts"],
            "breakdown": {k: round(v) for k, v in sorted(res["breakdown"].items(),
                                                          key=lambda kv: -kv[1])},
            "left": [round(x) for x in res["left"]],
        }
        if sheet["form"]:
            row["form"] = sheet["form"]
        if "movementTime" in res:
            row.update(movementTime=round(res["movementTime"], 3),
                       repositions=res["repositions"])
        if pressured:
            row.update({
                "hp": round(sheet["hp"]), "armor": round(sheet["armor"]), "mr": round(sheet["mr"]),
                "physicalEhp": round(sheet["physicalEhp"]), "magicEhp": round(sheet["magicEhp"]),
                "durability": round(sheet["durability"] * 100), "omnivamp": round(sheet["omnivamp"] * 100),
                "aliveTime": round(res["aliveTime"], 2), "died": res["died"],
                "diedAt": round(res["diedAt"], 2) if res["diedAt"] is not None else None,
                "hpLeft": round(res["hpLeft"]),
                "survivalCapped": res["survivalCapped"],
                "stressAliveTime": round(res["stressAliveTime"], 2)
                                   if res["stressAliveTime"] is not None else None,
                "stressCapped": res["stressCapped"],
                "absorbed": round(res["absorbed"]), "taken": round(res["taken"]),
                "healed": round(res["healed"]), "shielded": round(res["shielded"]),
                "denied": round(res["denied"]), "ccTime": round(res["ccTime"], 1),
                "allyHeal": round(res["allyHeal"]), "allyShield": round(res["allyShield"]),
            })
        rows.append(row)
    return rows


def compute_cell(snap, unit, key, paths, prune=True):
    sc = unit_scenarios(unit)[key]
    t0 = time.time()
    item_fx = load_item_effects(snap.set_no)
    trait_fx = load_trait_effects(snap.set_no)
    contexts, unmodeled = unit_trait_contexts(snap, unit, trait_fx)
    ctx_traits = contexts[sc["traits"]]
    dummy = dummies_for(snap, threat=sc["threat"] if unit["objective"] == "tank" else None)
    pool = pool_items(snap, item_fx)
    duration = fight_duration(unit)
    out, count, scores = enumerate_builds(snap, unit, sc["star"], sc["geometry"],
                                          ctx_traits, dummy, pool, duration, include_scores=True)
    pair_scores = None
    if scores and unit["objective"] != "tank":
        spec = cell_spec(snap, unit, sc["star"], sc["geometry"], ctx_traits, dummy, duration,
                         item_fx=item_fx, trait_fx=trait_fx, pool=pool)
        pair_scores = engine().score_pairs(spec)
        pair_count = sum(i != j or not snap.items[pool[i]]["unique"]
                         for i in range(len(pool)) for j in range(i, len(pool)))
        if len(pair_scores) != pair_count:
            raise ValueError("two-item spike analysis requires every legal pair")
    core_analysis = analyze_cores(snap, unit, pool, scores, pair_scores=pair_scores)
    secs = round(time.time() - t0, 3)
    pressured = unit["objective"] in PRESSURED
    pressure_by_build = unit["api"] == "TFT18_Nidalee"
    rows = cell_rows(snap, unit, out, CACHED_ROWS)
    fx_notes = trait_notes(snap, ctx_traits, trait_fx)
    if pressure_by_build:
        fx_notes.append("Nidalee's melee AD form receives incoming damage; her ranged AP form is protected.")
    traits_active = [{"trait": snap.traits[api]["name"], "breakpoint": snap.traits[api]["levels"][col - 1]}
                     for api, col in ctx_traits]
    leading_builds = [{"items": [snap.items[api]["name"] for api in combo],
                      "itemApis": list(combo), **equipped_metadata(unit, sheet),
                      "performance": {field: result[field] for field in (
                          "killTime", "total", "dps", "aliveTime", "survivalCapped",
                          "stressAliveTime", "stressCapped")} |
                          {field: result[field] for field in ("movementTime", "repositions") if field in result}}
                     for combo, sheet, result in out[:2]]
    payload = {
        "unit": unit_slug(unit), "unitName": unit["name"], "unitApi": unit["api"],
        "cost": unit["cost"], "role": unit["roleName"], "kind": unit["kind"],
        "objective": unit["objective"], "pressured": None if pressure_by_build else pressured,
        "pressureByBuild": pressure_by_build,
        "scenario": {**sc, "duration": duration, "dummy": dummy, "traitsActive": traits_active,
                     "traitsUnmodeled": unmodeled, "notes": fx_notes,
                     "driver": driver_name(unit)},
        "set": snap.set_no, "patch": snap.patch, "buildsEvaluated": count,
        "rows": rows,
        # The leaderboard must not rank different champions using rounded
        # display times. Keep the actual winning build and its raw metrics.
        "best": leading_builds[0] if leading_builds else None,
        "runnerUp": leading_builds[1] if len(leading_builds) > 1 else None,
        "coreAnalysis": core_analysis,
        "computedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "computeSeconds": secs,
    }
    os.makedirs(CACHE_DIR, exist_ok=True)
    slug = unit_slug(unit)
    path = paths[(slug, key)]
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(payload, f, separators=(",", ":"))
    os.replace(tmp, path)
    if prune:
        for old in glob.glob(os.path.join(CACHE_DIR, f"{slug}-{key}-*.json")):
            # The mixed key is also a prefix of its physical/magic variants.
            if old != path and re.fullmatch(re.escape(f"{slug}-{key}-") + r"[0-9a-f]{16}\.json",
                                            os.path.basename(old)):
                os.remove(old)
    return payload


def warm_lock():
    import fcntl
    os.makedirs(CACHE_DIR, exist_ok=True)
    f = open(os.path.join(CACHE_DIR, "lock"), "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def _say(line):
    print(line, flush=True)


def warm(log=_say, only=None, *, snap=None, prune=True):
    """Compute every cold cell. Returns the count, or None if another
    warmer holds the lock."""
    import signal
    lock = warm_lock()
    if lock is None:
        return None
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        for tmp in glob.glob(os.path.join(CACHE_DIR, "*.tmp")):
            os.remove(tmp)
        snap = snap or load_snapshot()
        paths = cell_paths(snap)
        for path in glob.glob(os.path.join(CACHE_DIR, "*.json")):
            m = re.fullmatch(r"([a-z0-9]+)-(s\d-[a-z]+-[a-z]+(?:-[a-z]+)?)-[0-9a-f]{16}\.json",
                             os.path.basename(path))
            if prune and m and (m.group(1), m.group(2)) not in paths:
                os.remove(path)
        units = modeled_units(snap)
        cold = [(u, key) for u in units for key in unit_scenarios(u)
                if not os.path.exists(paths[(unit_slug(u), key)])
                and (only is None or unit_slug(u) == only)]
        done = 0
        for n, (u, key) in enumerate(cold, 1):
            log(f"[{n}/{len(cold)}] {u['name']} {key} …")
            out = compute_cell(snap, u, key, paths, prune=prune)
            best = out["rows"][0] if out["rows"] else None
            score = "" if not best else (
                f" (held {best['aliveTime']}s{'+' if best['survivalCapped'] else ''})" if out["objective"] == "tank"
                else f" ({best['killTime']}s)" if best["killTime"] is not None
                else f" ({best['total']} dmg)")
            log(f"  {out['buildsEvaluated']:,} builds in {out['computeSeconds']}s"
                + (f": best {', '.join(best['items'])}{score}" if best else ""))
            done += 1
        return done
    finally:
        lock.close()


# ---------------------------------------------------------------------------
# scheduled refresh
# ---------------------------------------------------------------------------

def snapshot_revision(snap=None):
    snap = snap or load_snapshot()
    # Use the same inputs as the build cache, including item/trait models.
    return json_hash([snap.set_no, snap.patch,
                      sorted(os.path.basename(p) for p in cell_paths(snap).values())])


def refresh_state():
    try:
        with open(REFRESH_STATE_FILE) as f:
            state = json.load(f)
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def _refresh_summary(state):
    """A bounded terminal record without recursively copying its history."""
    if not isinstance(state, dict) or state.get("status") not in ("ok", "failed", "needs-review", "waiting-not-before"):
        return None
    fields = ("status", "phase", "failedPhase", "startedAt", "finishedAt", "checkedAt",
              "set", "activePatch", "targetPatch", "exit", "message", "transport", "retryNotBefore")
    result = {key: state[key] for key in fields if key in state}
    if isinstance(result.get("message"), str):
        result["message"] = result["message"][:1000]
    return result


def _review_blocker(state):
    return {"message": state.get("message", "Patch review is required."),
            "targetPatch": state.get("targetPatch"),
            "detectedAt": state.get("finishedAt", state.get("checkedAt")),
            "failedPhase": state.get("failedPhase")}


def _refresh_transport(error):
    if not isinstance(error, urllib.error.URLError):
        return None
    source = getattr(error, "source_url", None) or getattr(error, "url", None)
    # The fallback covers external/mocked URLError instances too, without
    # placing their potentially credential-bearing reason text in status.
    url = tft_update._safe_url(source) if source else None
    context = {"state": "failed", "url": url, "errorType": type(error).__name__,
            "attempts": getattr(error, "attempts", None),
            "maxAttempts": getattr(error, "max_attempts", None),
            "elapsed": getattr(error, "elapsed", None),
            "httpStatus": error.code if isinstance(error, HTTPError) else None,
            "retryable": tft_update.is_transient(error),
            "exhausted": bool(getattr(error, "tft_fetch_error", False))}
    if isinstance(error, HTTPError):
        stamp = time.time()
        delay = tft_update._retry_after(tft_update._headers(error.headers), stamp)
        if delay is not None:
            context["retryAfterSeconds"] = delay if math.isfinite(delay) else None
            if delay > REFRESH_RETRY_DELAY_SECONDS:
                try:
                    context["retryNotBefore"] = datetime.fromtimestamp(stamp + delay, timezone.utc).isoformat()
                except (ValueError, OverflowError, OSError):
                    context["unsupportedRetryAfter"] = True
    return context


def write_json_atomic(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(content, f, sort_keys=True)
    os.replace(tmp, path)


def dashboard_ready(snap=None, *, prepared_site=None):
    """Activate a complete TFT publication, retaining the previous generation."""
    from tft import site as tft_site

    snap = snap or load_snapshot()
    rev = snapshot_revision(snap)
    baseline_ready = cell_ready(snap)
    if not baseline_ready or not all(baseline_ready.values()):
        raise RuntimeError("TFT publication requires complete champion results.")
    site = prepared_site if prepared_site is not None else tft_site.prepare(snap)
    if site.get("baselineRevision") != rev:
        raise RuntimeError("Prepared TFT responses do not match the completed calculations.")
    tft_site.load(site)
    path = os.path.join(CACHE_DIR, ".dashboard-ready")
    try:
        with open(path) as f:
            before = json.load(f)
    except (OSError, ValueError):
        before = None
    if not isinstance(before, dict):
        before = None
    files = sorted(os.path.basename(p) for p in cell_paths(snap).values())
    marker = {"revision": rev, "set": snap.set_no, "patch": snap.patch, "cacheFiles": files, "site": site}
    if before != marker:
        write_json_atomic(path, marker)
    # The old server may still be answering until systemd's reload runs.
    # Keep both complete generations; a later successful run reclaims them.
    if before:
        keep = set(files) | set(before.get("cacheFiles", []))
        for filename in os.listdir(CACHE_DIR):
            if (re.fullmatch(r"[a-z0-9]+-s\d-[a-z]+-[a-z]+(?:-[a-z]+)?-[0-9a-f]{16}\.json", filename)
                    and filename not in keep):
                os.remove(os.path.join(CACHE_DIR, filename))


def _published():
    """{"set", "patch"} of the publication the dashboard serves (its ready
    marker), or None. A marker from before markers named their set has None
    for it."""
    try:
        with open(os.path.join(CACHE_DIR, ".dashboard-ready")) as f:
            marker = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(marker, dict) or not marker.get("patch"):
        return None
    return {"set": marker.get("set"), "patch": marker["patch"]}


def snapshot_status(snap):
    """The publication labels of a snapshot, for the dashboard and the refresh
    heartbeat: {"set", "patch", "pbe", "unverified", "setStart", "release"}."""
    meta = getattr(snap, "meta", None) or {}
    return {"set": snap.set_no, "patch": snap.patch, "pbe": bool(meta.get("pbe")),
            "unverified": bool(meta.get("unverified")) or not meta.get("verifiedAt"),
            "setStart": bool(meta.get("setStart")),
            "release": (meta.get("metatft") or {}).get("release")}


def prepare_dashboard(snap, *, log=_say, progress=None):
    """Prepare active TFT analyses and saved responses before activation."""
    from tft import site as tft_site

    report = progress or (lambda **fields: None)

    def calculate(run, label):
        deadline = time.monotonic() + 20 * 60
        while True:
            count = run()
            if count is not None:
                return count
            if time.monotonic() >= deadline:
                raise RuntimeError(f"Another {label} calculation did not finish in time; will retry on the next check.")
            time.sleep(2)

    report(phase="warming-builds", message=f"Preparing champion builds for {snap.patch}.")
    count = calculate(lambda: warm(log=log, snap=snap, prune=False), "champion build")
    ready = cell_ready(snap)
    if not ready or not all(ready.values()):
        raise RuntimeError("Some champion builds did not finish; keeping the previous snapshot.")
    report(computedCells=count, baselineCellsReady=len(ready),
           phase="preparing-responses", message="Preparing saved responses for the TFT dashboard.")
    site = tft_site.prepare(snap)
    report(phase="publishing", message=f"TFT results are ready for {snap.patch}.")
    return {"computedCells": count, "site": site}


def cmd_refresh(args):
    """Scheduled local update: reconcile, warm, publish, signal and report."""
    import fcntl
    import signal
    ReviewRequired = tft_update.ReviewRequired

    os.makedirs(CACHE_DIR, exist_ok=True)
    with open(os.path.join(CACHE_DIR, "refresh.lock"), "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("A TFT refresh is already running; skipping this duplicate.")
            return
        now = lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")
        previous_state = refresh_state()
        previous_history = previous_state.get("history", [])
        history = ([summary for entry in previous_history if (summary := _refresh_summary(entry))]
                   if isinstance(previous_history, list) else [])
        previous_summary = _refresh_summary(previous_state)
        if previous_summary and (not history or history[-1] != previous_summary):
            history.append(previous_summary)
        blocker = previous_state.get("reviewBlocker")
        if not isinstance(blocker, dict):
            blocker = _review_blocker(previous_state) if previous_state.get("status") == "needs-review" else None
        # What the dashboard serves, carried until a run publishes something
        # else: {"set", "patch", "pbe", "unverified", "setStart", "release"}.
        published = previous_state.get("published")
        state = {"status": "running", "phase": "checking", "startedAt": now(),
                 "message": "Checking Riot's patch notes and current source data.",
                 "lastSuccessAt": previous_state.get("lastSuccessAt"), "exit": None,
                 "history": history[-REFRESH_HISTORY_LIMIT:], "reviewBlocker": blocker,
                 "retryNotBefore": None, "set": args.set,
                 "published": published if isinstance(published, dict) else None}

        def report(**fields):
            state.update(fields)
            write_json_atomic(REFRESH_STATE_FILE, state)

        def finish(**fields):
            state.update(fields)
            state["history"] = (state["history"] + [_refresh_summary(state)])[-REFRESH_HISTORY_LIMIT:]
            report()

        try:
            retry_not_before = datetime.fromisoformat(previous_state.get("retryNotBefore", ""))
        except (TypeError, ValueError):
            retry_not_before = None
        if (retry_not_before is not None and retry_not_before.tzinfo is not None
                and datetime.now(timezone.utc) < retry_not_before):
            finished = now()
            context = previous_state.get("transport")
            context = dict(context) if isinstance(context, dict) else {}
            context["state"] = "waiting-not-before"
            if context.get("url"):
                context["url"] = tft_update._safe_url(context["url"])
            finish(status="waiting-not-before", phase="waiting-not-before", exit=1,
                   activePatch=previous_state.get("activePatch"), targetPatch=previous_state.get("targetPatch"),
                   checkedAt=finished, finishedAt=finished, transport=context,
                   retryNotBefore=retry_not_before.astimezone(timezone.utc).isoformat(),
                   message=f"Waiting until {retry_not_before.astimezone(timezone.utc).isoformat()} "
                           "to honor the source's Retry-After; no download or publication was attempted.")
            print(state["message"], file=sys.stderr)
            raise SystemExit(1)

        old_term = signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
        fetch_progress = _FETCH_PROGRESS.set(report)
        try:
            # The patch the dashboard serves; after a change of DEFAULT_SET that
            # can be the old set's until the new one first publishes.
            active = _published()
            if active is None and patch_dirs(args.set):
                active = {"set": args.set, "patch": load_snapshot(args.set).patch}
            report(activePatch=active and active["patch"], activeSet=active and active["set"])
            prepared = None

            def prepare(candidate):
                nonlocal prepared
                # cmd_fetch calls this only after the staged inputs passed
                # validation. A later computation failure is a separate issue.
                report(reviewBlocker=None, targetPatch=candidate.patch, phase="warming-builds",
                       message=f"Staged patch {candidate.patch} validated; preparing its dashboard.")
                with open(os.path.join(CACHE_DIR, "refresh-warm.log"), "a") as log:
                    def log_line(line):
                        print(line, file=log, flush=True)
                    prepared = prepare_dashboard(candidate, log=log_line, progress=report)

            snap = cmd_fetch(SimpleNamespace(set=args.set, patch=getattr(args, "patch", None), force=True),
                             automatic=True, prepare=prepare, progress=report)
            if prepared is None:
                raise RuntimeError("TFT refresh did not prepare a complete dashboard generation.")
            dashboard_ready(snap, prepared_site=prepared["site"])
            finished = now()
            count = state.get("computedCells", 0)
            labels = snapshot_status(snap)
            finish(status="ok", phase="complete", activePatch=snap.patch, activeSet=snap.set_no,
                   targetPatch=snap.patch, published=labels,
                   checkedAt=finished, finishedAt=finished, lastSuccessAt=finished, exit=0,
                   reviewBlocker=None, retryNotBefore=None,
                   revision=snapshot_revision(snap),
                   message=f"Patch {snap.patch} is ready; {count} champion scenarios recalculated."
                           + (" PBE data with no Riot notes yet: published unverified." if labels["pbe"] else ""))
            print(state["message"])
        except BaseException as error:
            needs_review = isinstance(error, ReviewRequired)
            transport = _refresh_transport(error)
            temporary_fetch = transport is not None and transport["exhausted"] and transport["retryable"]
            deferred = transport is not None and bool(transport.get("retryNotBefore") or transport.get("unsupportedRetryAfter"))
            temporary_fetch = temporary_fetch and not deferred
            interrupted = error.code if isinstance(error, SystemExit) and error.code in (130, 143) else 130 if isinstance(error, KeyboardInterrupt) else None
            code = 2 if needs_review else 75 if temporary_fetch else interrupted or 1
            finished = now()
            failed_phase = state.get("phase")
            if transport and not getattr(error, "source_url", None):
                message = f"{transport['errorType']} while downloading {transport['url'] or 'an HTTP source'}"
                if transport["httpStatus"]:
                    message += f" (HTTP {transport['httpStatus']})"
            else:
                message = str(error)[:1000] or "Refresh interrupted; the previous builds remain available."
            failure = {"status": "needs-review" if needs_review else "failed", "phase": "stopped",
                       "failedPhase": failed_phase, "checkedAt": finished, "finishedAt": finished,
                       "exit": code, "message": message}
            if transport:
                failure["transport"] = transport
                transport["automaticRetry"] = code == 75
                if transport.get("retryNotBefore"):
                    failure["retryNotBefore"] = transport["retryNotBefore"]
                    failure["message"] += f" No immediate retry; the source requires waiting until {transport['retryNotBefore']}."
                elif transport.get("unsupportedRetryAfter"):
                    failure["message"] += " No automatic retry; the source's Retry-After exceeds the supported date range."
            if needs_review:
                failure["reviewBlocker"] = _review_blocker({**state, **failure})
            finish(**failure)
            print(state["message"], file=sys.stderr)
            raise SystemExit(code) from None
        finally:
            _FETCH_PROGRESS.reset(fetch_progress)
            signal.signal(signal.SIGTERM, old_term)


# ---------------------------------------------------------------------------
# web API
# ---------------------------------------------------------------------------

def cdragon_image_url(asset):
    """Resolve an archived game asset without guessing a MetaTFT asset name."""
    if not isinstance(asset, str):
        return None
    path = asset.strip().lower()
    if (not re.fullmatch(r"assets/[a-z0-9_./-]+\.(?:tex|png)", path)
            or any(part in (".", "..") for part in path.split("/"))):
        return None
    return "https://raw.communitydragon.org/latest/game/" + re.sub(r"\.tex$", ".png", path)


def metatft_image_url(kind, api):
    """MetaTFT's CDN icon for a unit (kind "champions"), trait or item, keyed
    by the api name lowercased; None for anything that is not an api name."""
    if kind not in ("champions", "traits", "items") or not isinstance(api, str) \
            or not re.fullmatch(r"[A-Za-z0-9_]+", api):
        return None
    return METATFT_ICON_URL.format(kind=kind, api=api.lower())


def ui_icons(snap, *, items=False):
    """{unit api: url}, {trait api: url} (and {item api: url} with `items`).

    From the archived CommunityDragon export: prefer exact game IDs; a
    display-name fallback must be unambiguous. A snapshot whose meta.json
    records that export as missing (Set 19: TFT left the League client, and
    CommunityDragon's League tree stops at Set 18) takes MetaTFT's CDN icon for
    every api name instead. A snapshot with the export never does, so what an
    archived set resolves to does not change."""
    missing = (((getattr(snap, "meta", None) or {}).get("sources") or {}).get("communitydragon") or {})
    if isinstance(missing, dict) and missing.get("missing"):
        icons = ({api: metatft_image_url("champions", api) for api in snap.units},
                 {api: metatft_image_url("traits", api) for api in snap.traits})
        return icons + ({api: metatft_image_url("items", api) for api in snap.items},) if items else icons
    champions = snap.communitydragon.get("champions", [])
    by_api = {u["apiName"]: u for u in champions}
    units = {}
    for api, unit in snap.units.items():
        match = next((by_api[a] for a in [api, *unit["assets"]] if a in by_api), None)
        if match is None:
            named = [u for u in champions if (u.get("name") or "").casefold() == unit["name"].casefold()]
            match = named[0] if len(named) == 1 else {}
        units[api] = next((url for key in ("squareIcon", "tileIcon", "icon")
                           if (url := cdragon_image_url(match.get(key)))), None)
    traits = {t["apiName"]: cdragon_image_url(t.get("icon"))
              for t in snap.communitydragon.get("traits", [])}
    if items:
        return units, traits, {i["apiName"]: cdragon_image_url(i.get("icon"))
                               for i in snap.communitydragon.get("items", [])}
    return units, traits


def ui_number(value):
    """Keep binary float artifacts out of display-only trait summaries."""
    return f"{round(value, 4):g}"


def trait_description(trait):
    """Render supported tooltip paragraphs from the corrected curve table.

    Dynamic board state and unknown localization tags are omitted with their
    paragraph. No unresolved template is passed to the browser as prose.
    """
    def curve_text(match):
        attrs = {k.lower(): v for k, v in re.findall(r'(\w+)="([^"]*)"', match[1])}
        row = trait["curve"].get(attrs.get("row"))
        if not row:
            raise ValueError("missing tooltip curve")
        columns = ([int(attrs["column"])] if "column" in attrs
                   else list(trait.get("columns") or range(1, len(trait["levels"]) + 1)))
        values = [trait_value(trait, row, column) for column in columns]
        # Set 19's tooltips also spell percent "p" and percentMinusOne "minus1"
        fmt = {"p": "percent", "minus1": "percentminusone"}.get(attrs.get("format", "").lower(),
                                                                attrs.get("format", "").lower())
        if fmt not in ("", "percent", "percentminusone", "invertedpercent"):
            raise ValueError("unknown tooltip format")
        if fmt:
            values = [100 * (v - 1 if fmt == "percentminusone" else 1 - v if fmt == "invertedpercent" else v)
                      for v in values]
        shown = [ui_number(v) for v in values]
        if not shown:
            raise ValueError("missing tooltip columns")
        if len(set(shown)) == 1:
            shown = shown[:1]
        return "/".join(shown) + ("%" if fmt else "")

    paragraphs = []
    text = (trait.get("desc") or "").replace("\\r\\n", "\n").replace("\r", "\n")
    for paragraph in re.split(r"\n\s*\n", text):
        # Runtime trackers appended after a complete sentence are optional;
        # keep that sentence without inventing a current board-state value.
        paragraph = re.sub(r"(?<=[.!?])(?:\s*\{[^{}]*\})+\s*$", "", paragraph)
        try:
            paragraph = re.sub(r"<TFTCurveTable\s+([^>]*?)/>", curve_text, paragraph, flags=re.I)
        except (ValueError, TypeError):
            continue
        if re.search(r"<(?:TFT|img\b)|[{}]|@[^@]*@|%i:", paragraph, re.I):
            continue
        paragraph = re.sub(r"<br\s*/?>", "\n", paragraph, flags=re.I)
        paragraph = unescape(re.sub(r"<[^>]*>", "", paragraph))
        paragraph = " ".join(paragraph.split())
        if paragraph and not paragraph.endswith(":"):
            paragraphs.append(paragraph)
    return "\n\n".join(paragraphs) or None


def trait_modeling(snap, api, trait_fx):
    """The dashboard's {"modeled", "note"} for one trait: its trait-effects
    entry, or the champion whose driver models it, or not modeled."""
    trait = snap.traits[api]
    if api in trait_fx:
        return {"modeled": bool(trait["levels"]) and trait_fx[api].get("modeled", True),
                "note": (trait_fx.get(api) or {}).get("note")}
    owner = driver_modeled_trait(snap, api, trait_fx)
    if owner is not None:
        return {"modeled": True, "note": f"Part of {owner['name']}'s kit: modeled by its driver."}
    return {"modeled": False, "note": "This trait is not modeled in these build results."}


def trait_bonus_notes(snap, unit, api, column, trait_fx):
    """Describe the same resolved values supplied to the combat engine."""
    fx = trait_spec(snap, api, column, trait_fx, unit)
    number = ui_number
    percent = lambda value: number(value * 100) + "%"
    notes = []
    flat = {"ap": "Ability Power", "hp": "Health", "armor": "Armor", "mr": "Magic Resist", "manaRegen": "Mana Regen"}
    ratios = {"adPct": "Attack Damage", "asPct": "Attack Speed", "crit": "Critical Strike Chance", "amp": "Damage Amp"}
    stats = []
    for key, value in fx["stats"]:
        if not value or (key == "hpMult" and value == 1):
            continue
        if key in flat:
            stats.append(f"+{number(value)} {flat[key]}")
        elif key in ratios:
            stats.append(f"+{percent(value)} {ratios[key]}")
        elif key == "hpMult":
            stats.append(f"+{percent(value - 1)} max Health")
        elif key in ("adap", "adOrAp"):
            joiner = "and" if key == "adap" else "or"
            stats.append(f"+{percent(value)} Attack Damage {joiner} +{number(value * 100)} Ability Power")
    if stats:
        notes.append(", ".join(stats) + ".")
    if fx.get("precision"):
        notes.append("Abilities can critically strike.")
    if "asPerAttackStack" in fx:
        amount, count = fx["asPerAttackStack"]
        notes.append(f"+{percent(amount)} Attack Speed per attack, up to {number(count)} stacks.")
    if fx.get("apPerCast"):
        notes.append(f"+{number(fx['apPerCast'])} Ability Power per cast.")
    if "ampAfterSameTarget" in fx:
        amount, seconds = fx["ampAfterSameTarget"]
        notes.append(f"+{percent(amount)} Damage Amp after {number(seconds)} seconds on the same target.")
    for key, label in (("durability", "Durability"), ("omnivamp", "Omnivamp")):
        if fx.get(key):
            notes.append(f"+{percent(fx[key])} {label}.")
    if fx.get("bleed", [0])[0]:
        amount, seconds = fx["bleed"]
        notes.append(f"Deal {percent(amount)} bonus true damage as bleed over {number(seconds)} seconds.")
    if "burnOnHit" in fx:
        amount, seconds = fx["burnOnHit"]
        notes.append(f"Burn enemies for {percent(amount)} max Health per second for {number(seconds)} seconds.")
    if "caustic" in fx:
        amount, seconds = fx["caustic"]
        notes.append(f"Reduce enemy Armor and Magic Resist by {percent(amount)} for {number(seconds)} seconds.")
    if fx.get("bonusMagicPct"):
        notes.append(f"Deal {percent(fx['bonusMagicPct'])} bonus magic damage.")
    if "ravager" in fx:
        amount, threshold, multiplier = fx["ravager"]
        notes.append(f"+{percent(amount)} damage; multiplied by {number(multiplier)} against enemies below {percent(threshold)} Health.")
    if fx.get("pixies"):
        notes.append(f"Pixies grant +{percent(fx['pixies'])} Attack Damage and +{number(fx['pixies'] * 100)} Ability Power.")
    if "faeHeal" in fx:
        threshold, amount = fx["faeHeal"]
        notes.append(f"Heal {percent(amount)} max Health after falling below {percent(threshold)} Health.")
    if "shieldAtStart" in fx:
        amount, seconds = fx["shieldAtStart"]
        notes.append(f"Start combat with a {percent(amount)} max Health shield for {number(seconds)} seconds.")
    if "shieldAtHp" in fx:
        threshold, amount, seconds = fx["shieldAtHp"]
        notes.append(f"Below {percent(threshold)} Health, gain a {percent(amount)} max Health shield for {number(seconds)} seconds.")
    if "resistsPerAttacker" in fx:
        armor, mr = fx["resistsPerAttacker"]
        notes.append(f"+{number(armor)} Armor and +{number(mr)} Magic Resist per enemy targeting this champion.")
    if "takedown" in fx:
        heal, mana = fx["takedown"]
        rewards = ([f"heal {percent(heal)} max Health"] if heal else []) + ([f"restore {number(mana)} Mana"] if mana else [])
        if rewards:
            notes.append("On takedown, " + " and ".join(rewards) + ".")
    if "summoner" in fx:
        bonuses = fx["summoner"]
        own = {"TFT18_Yorick": ("healthMult", "spirit Health"),
               "TFT18_Azir": ("azirDamageMult" if "azirDamageMult" in bonuses else "damageMult",
                             "soldier damage"),
               "TFT18_MamaBeak": ("damageMult", "summon damage")}.get(unit["api"])
        if own:
            notes.append(f"+{percent(bonuses[own[0]] - 1)} {own[1]}.")
        if unit["api"] == "TFT18_Zyra":
            notes.append(f"Plants make {number(bonuses['extraAttacks'])} additional attacks.")
    notes.extend(_set19_trait_bonus_notes(fx))
    notes.extend(trait_notes(snap, [(api, column)], trait_fx))
    return notes


def _set19_trait_bonus_notes(fx):
    """trait_bonus_notes for the effect kinds Set 19's traits added."""
    number = ui_number
    percent = lambda value: number(value * 100) + "%"
    notes = []
    for key, value in fx["stats"]:
        if key == "critDmg" and value:
            notes.append(f"+{percent(value)} Critical Strike Damage.")
        elif key == "omnivamp" and value:
            notes.append(f"+{percent(value)} Omnivamp.")
    labels = {"adPct": ("Attack Damage", True), "ap": ("Ability Power", False), "asPct": ("Attack Speed", True),
              "armor": ("Armor", False), "mr": ("Magic Resist", False), "amp": ("Damage Amp", True),
              "hp": ("Health", False), "adap": ("Attack Damage and Ability Power", True)}
    for pulse in fx.get("pulses") or ():
        grants = [f"+{percent(v) if labels.get(k, ('', False))[1] else number(v)} {labels.get(k, (k,))[0]}"
                  for k, v in pulse["stats"]]
        if pulse["mana"]:
            grants.append(f"{number(pulse['mana'])} Mana")
        if pulse["healPct"]:
            grants.append(f"heal {percent(pulse['healPct'])} max Health")
        pct, flat, duration = pulse["shield"]
        if pct or flat:
            amount = " + ".join(([f"{percent(pct)} max Health"] if pct else []) + ([number(flat)] if flat else []))
            grants.append(f"a {amount} Shield" + (f" for {number(duration)} seconds" if duration < 1e8 else ""))
        if pulse["decayingAs"][0]:
            grants.append(f"+{percent(pulse['decayingAs'][0])} Attack Speed decaying over "
                          f"{number(pulse['decayingAs'][1])} seconds")
        if pulse["stunAll"]:
            grants.append(f"stun every enemy for {number(pulse['stunAll'])} seconds")
        if pulse["maxHpDot"][0]:
            grants.append(f"every enemy takes {percent(pulse['maxHpDot'][0])} max Health magic damage over "
                          f"{number(pulse['maxHpDot'][1])} seconds")
        if pulse["manaCost"]:
            grants.append(f"abilities cost {percent(pulse['manaCost'])} less Mana")
        when = "At combat start" if pulse["after"] == 0 else f"After {number(pulse['after'])} seconds"
        if pulse["interval"]:
            when += f" and every {number(pulse['interval'])} seconds"
        if pulse["count"]:
            when += f" ({number(pulse['count'])} times in all)"
        notes.append(f"{when}: " + ", ".join(grants) + ".")
    for pct, kind, line in fx.get("bonusDamage") or ():
        notes.append(f"{percent(pct)} of the damage dealt again as {kind} damage ({line}).")
    if "traitExecute" in fx:
        threshold, count = fx["traitExecute"]
        notes.append(f"The first {number(count)} enemies below {percent(threshold)} Health are executed.")
    if fx.get("abilityDamageReduction"):
        notes.append(f"Takes {percent(fx['abilityDamageReduction'])} less damage from abilities.")
    if fx.get("hpAfterFirstCast"):
        notes.append(f"+{percent(fx['hpAfterFirstCast'])} more max Health after the first cast.")
    if "durabilityByMissingHealth" in fx:
        low, high = fx["durabilityByMissingHealth"]
        notes.append(f"{percent(low)} to {percent(high)} Durability, growing with missing Health.")
    if "missingHealthBonus" in fx:
        _, _, grow = fx["missingHealthBonus"]
        notes.append(f"The Attack Speed and Omnivamp grow by up to {percent(grow)} with missing Health.")
    if "ricochet" in fx:
        count, pct = fx["ricochet"]
        notes.append(f"Attacks and ability hits ricochet {number(count)} time{'' if count == 1 else 's'}, "
                     f"each for {percent(pct)} of the bounce before.")
    if "adapAfterHits" in fx:
        hits, pct = fx["adapAfterHits"]
        notes.append(f"After dealing or taking damage {number(hits)} times, +{percent(pct)} Attack Damage "
                     f"and +{number(pct * 100)} Ability Power.")
    if fx.get("encore"):
        notes.append(f"Ability projectiles fire an extra one at {percent(fx['encore'])} effectiveness "
                     f"(the unit's driver fires it).")
    if fx.get("abilityUpgrade"):
        notes.append("The ability's trait upgrade applies (the unit's driver applies it).")
    if "captivate" in fx:
        cut, amp, seconds, heal = fx["captivate"]
        notes.append(f"Captivated enemies deal {percent(cut)} less damage; +{percent(amp)} Damage Amp per "
                     f"{number(seconds)} seconds of Captivation" + (f"; a Captivated enemy's death heals "
                                                                     f"{percent(heal)} max Health" if heal else "")
                     + ".")
    return notes


def api_meta(snap=None):
    snap = snap or load_snapshot()
    item_fx = load_item_effects(snap.set_no)
    trait_fx = load_trait_effects(snap.set_no)
    kits = load_kits(snap.set_no)
    unit_icons, trait_icons, item_icons = ui_icons(snap, items=True)
    units = []
    for u in modeled_units(snap):
        contexts, unmodeled = unit_trait_contexts(snap, u, trait_fx)
        units.append({
            "slug": unit_slug(u), "name": u["name"], "api": u["api"],
            "icon": unit_icons.get(u["api"]),
            "cost": u["cost"], "role": u["roleName"], "kind": u["kind"],
            # what fills its bar: the UI words casts by it (Ammo and
            # manaless kits have no mana bar, Time casts on a clock)
            "resource": u.get("resource") or "Mana",
            "attack": u["attack"], "objective": u["objective"],
            "stars": list(unit_stars(u)),
            "duration": fight_duration(u),
            "traits": u["traits"], "ability": u["ability"]["name"],
            "traitApis": u["traitApis"],
            "traitBonuses": {context: [{"api": api, "breakpoint": snap.traits[api]["levels"][column - 1],
                                       "notes": trait_bonus_notes(snap, u, api, column, trait_fx)}
                                      for api, column in active] for context, active in contexts.items()},
            "forms": sorted(u["forms"]) if u.get("forms") else [],
            "traitsModeled": [snap.traits[a]["name"] for a, _ in contexts["high"]],
            "traitsUnmodeled": unmodeled,
            "note": (kits.get("units", {}).get(u["api"]) or {}).get("note"),
        })
    pool = pool_items(snap, item_fx)
    items = []
    for api in pool:
        it = snap.items[api]
        spec = (item_fx.get("items") or {}).get(api) or {}
        items.append({"api": api, "name": it["name"],
                      "stats": parse_stat_line(it),
                      "components": [{"api": component, "name": snap.items[component]["name"]}
                                     for component in it["composition"]],
                      "modeled": [k for k in spec if k not in ("note", "name", "covers")],
                      "note": spec.get("note")})
    traits = [{"api": api, "name": trait["name"], "icon": trait_icons.get(api),
               "description": trait_description(trait), "levels": trait["levels"], "styles": trait["styles"],
               # what the levels count: "units", or "stars" (K/DA's members' total star levels)
               "count": trait.get("count") or "units",
               **trait_modeling(snap, api, trait_fx)}
              for api, trait in sorted(snap.traits.items(), key=lambda pair: pair[1]["name"])]
    return {
        "set": snap.set_no, "patch": snap.patch,
        "revision": snapshot_revision(snap),
        "metatft": snap.meta.get("metatft"), "fetchedAt": snap.meta.get("fetchedAt"),
        "sources": snap.meta.get("sources", {}), "verifiedAt": snap.meta.get("verifiedAt"),
        "verification": snap.meta.get("verification"),
        # what the frontend labels the data with: PBE (Riot has no notes for
        # the set yet) and unverified (nothing checked against notes)
        **snapshot_status(snap),
        "dataChanges": (snap.meta.get("dataChanges") or [])[-3:],
        "itemIcons": {api: item_icons.get(api) for api in pool_items(snap, item_fx)},
        "sourceLimitations": (snap.audit or {}).get("unresolved", []),
        "units": units, "scenarios": list(SCENARIOS.values()),
        "stars": list(STARS), "geometries": GEOMETRIES, "traitContexts": TRAIT_CONTEXTS,
        "tankThreats": tank_threats(snap), "tankDebuffs": tank_debuffs(snap),
        "targetDebuffs": target_debuffs(snap),
        "tankDummies": {key: dummies_for(snap, threat=key) for key in TANK_THREATS},
        "dummy": dummies_for(snap), "items": items, "traits": traits,
        "excluded": item_fx.get("excluded") or {},
        "objectives": OBJECTIVES,
        "rules": {"adPerStar": AD_PER_STAR, "hpPerStar": HP_PER_STAR,
                  "critExcess": CRIT_EXCESS_TO_DAMAGE, "manaLock": MANA_LOCK_S,
                  "castTiming": cast_timing_note(snap),
                  "asCap": AS_CAP, "stage": STAGE, "duration": FIGHT_DURATION,
                  "tankDuration": TANK_DURATION,
                  "tankMana": [TANK_MANA_PER_PREMIT, TANK_MANA_PER_POSTMIT, TANK_MANA_PER_HIT_CAP],
                  "assassinReduction": ASSASSIN_OFFTARGET_REDUCTION},
        "note": item_fx.get("_note") or "",
    }


# ---------------------------------------------------------------------------
# patch-note reconciliation
# ---------------------------------------------------------------------------

def _nums(s):
    return [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", s)]


def check_audit(snap, notes):
    """Check explicit patch-note targets, including forms, percentages and items.

    Bind the review to the exact lookup and dated patch-note document so a
    changed feed or a new hotfix cannot quietly reuse an obsolete review.
    """
    audit = snap.audit
    findings = []
    for name, have, expected in (
        ("patch", audit.get("patch"), snap.patch),
        ("lookupHash", json_hash(snap.raw), audit.get("lookupHash")),
        ("binsHash", json_hash(snap.bins), audit.get("binsHash")),
        ("patchNotesHash", json_hash(notes), audit.get("patchNotesHash")),
    ):
        if have != expected:
            findings.append({"unit": "Source review", "api": "", "what": name,
                             "where": "audit " + name, "have": have, "old": [],
                             "new": expected, "status": "differs"})
    # A set-start audit may have none: the launch article can lack an arrow line
    # that names a modeled field (tft_update.reconcile_launch).
    if not audit.get("checks") and not audit.get("setStart"):
        findings.append({"unit": "Source review", "api": "", "what": "missing numeric checks",
                         "where": "audit checks", "have": [], "old": [], "new": [], "status": "differs"})
    # Reconciliation also addresses summons and transformed non-shop units.
    entities = {"unit": {**snap.units, **snap.extras}, "item": snap.items, "trait": snap.traits}
    for check in audit.get("checks", []):
        target = check["target"]
        entity = entities[target["kind"]].get(target["api"])
        data = entity
        if data and target.get("form"):
            data = entity.get("forms", {}).get(target["form"])
        have = []
        where = "stats " + target["stat"] if "stat" in target else "curve " + target["row"]
        if target.get("form"):
            where = target["form"] + " " + where
        if data:
            if "stat" in target:
                have = [data.get("stats", {}).get(target["stat"])]
            else:
                curve = data.get("curve", {}).get(target["row"])
                if curve:
                    have = [curve_at(curve, x) for x in target.get("stars", target.get("columns", [1]))]
        want = check["expected"]
        findings.append({"unit": entity["name"] if entity else target["api"],
                         "api": target["api"], "what": check["what"], "where": where,
                         "have": have, "old": check.get("observedBefore", []), "new": want,
                         "status": "current" if have == want else "differs"})
    normalize = lambda value: re.sub(r"[^a-z0-9]", "", value.lower())
    covered = {normalize(label) for c in audit.get("checks", [])
               for label in (c["what"], c.get("patchLine", {}).get("what", c["what"]))}
    return findings, [ch for ch in notes.get("changes", []) if normalize(ch["what"]) not in covered]


CROSS_CHECKED_STATS = (("hp", "hp"), ("ad", "damage"), ("as", "attackSpeed"), ("armor", "armor"),
                       ("mr", "magicResist"), ("mana", "mana"), ("initialMana", "initialMana"), ("range", "range"))


def source_disagreements(snap):
    """The base stats a unit fights with, against the archived CommunityDragon export.

    Two independent extractions of the game's files. The lookup supplies every
    simulation input and CommunityDragon used to be read only to FILL missing
    stats, so a lookup that lagged the live game went unnoticed: in the published
    18.2 snapshot Kha'Zix had 850 health (live 950) and Pebbles 30 attack damage
    (live 35), with the export that said so archived next to it.

    CommunityDragon's champion records are keyed by asset name. A unit's first
    asset is its base record; an Adaptor's later asset is its alternate form, and
    the `_AD`/`_AP` suffix of either names the form, which `kit_spec` resolves
    the way the engine does (an AP form attacks with its `AutoAttackDamageAP`
    row, not with `stats.damage`). Other later assets are variants the Snapshot
    does not model (Lux's nine origins): counted, never compared.

    Returns {"compared", "unmodeled", "disagreements"}; each disagreement has the
    unit, the asset, the stat and both values (None = that side has none).
    """
    champions = {c.get("apiName"): c for c in (snap.communitydragon or {}).get("champions") or []}
    compared, unmodeled, found = 0, [], []
    for unit in snap.units.values():
        for index, asset in enumerate(unit["assets"]):
            record = champions.get(asset)
            if record is None:
                continue
            suffix = re.search(r"_(AD|AP)$", asset)
            form = suffix.group(1) if suffix and unit["forms"] else None
            if index and (form is None or form not in unit["forms"]):
                unmodeled.append(asset)
                continue
            compared += 1
            kit = kit_spec(unit, 1, form)
            mine = dict(kit["stats"], ad=kit["baseAd"])
            theirs = record.get("stats") or {}
            for stat, key in CROSS_CHECKED_STATS:
                have, want = mine.get(stat), theirs.get(key)
                if have is None and want is None:
                    continue
                if have is None or want is None or not math.isclose(have, want, rel_tol=1e-6, abs_tol=1e-6):
                    found.append({"api": unit["api"], "name": unit["name"], "asset": asset, "form": form, "stat": stat,
                                  "effective": have, "communitydragon": None if want is None else round(want, 6)})
    return {"compared": compared, "unmodeled": unmodeled, "disagreements": found}


def check_sources(snap):
    """`source_disagreements` with each one's standing in the snapshot's audit:
    "explained" (a review record with its evidence), "inherited" (carried from an
    earlier snapshot, reviewed by nobody) or "unreviewed"."""
    result = source_disagreements(snap)
    recorded = (snap.audit or {}).get("sourceCrossCheck") or {}
    known = {(r["api"], r["asset"], r["stat"]): (group, r)
             for group in ("explained", "inherited") for r in recorded.get(group, [])}
    for item in result["disagreements"]:
        group, record = known.get((item["api"], item["asset"], item["stat"]), (None, None))
        current = record is not None and all(record.get(k) == item[k] for k in ("effective", "communitydragon"))
        item["status"] = group if current else "unreviewed"
        if current and group == "explained":
            item["disposition"], item["reason"] = record.get("disposition"), record.get("reason")
    result["audited"] = "sourceCrossCheck" in (snap.audit or {})
    return result


def check_patch_notes(snap):
    """Compare the snapshot's numbers with the patch notes' 'new' values.
    Returns (findings, unmatched): a finding says whether the snapshot
    already carries the new value, still has the old one, or neither."""
    path = os.path.join(snap.dir, "patchnotes.json")
    if not os.path.exists(path):
        raise ValueError(f"missing patch notes for {snap.patch}; cannot verify the snapshot")
    with open(path) as f:
        notes = json.load(f)
    if snap.audit:
        return check_audit(snap, notes)
    changes = notes.get("changes") or []
    findings, unmatched = [], []
    for ch in changes:
        what = ch["what"]
        unit = next((u for u in snap.units.values()
                     if what.lower().startswith(u["name"].lower())), None)
        if unit is None:
            unmatched.append(ch)
            continue
        old, new = _nums(ch["old"]), _nums(ch["new"])
        label = what[len(unit["name"]):].strip().lower()
        stat_key = None
        for k, words in (("mana", ("mana",)), ("as", ("attack speed", "base as")),
                         ("hp", ("health",)), ("ad", ("attack damage", "base ad")),
                         ("armor", ("resists", "armor")), ("mr", ("magic resist",))):
            if any(w in label for w in words) and "ability" not in label:
                stat_key = k
                break
        found = None
        if stat_key == "mana" and len(new) == 2:
            have = [unit["stats"]["initialMana"], unit["stats"]["mana"]]
            found = ("stats initialMana/mana", have, new)
        elif stat_key == "armor" and "resists" in label and len(new) == 1:
            have = [unit["stats"]["armor"], unit["stats"]["mr"]]
            found = ("stats armor/mr", have, new + new)
        elif stat_key in ("as", "hp", "ad", "armor", "mr") and len(new) == 1:
            have = [unit["stats"][stat_key]]
            found = (f"stats {stat_key}", have, new)
        else:
            # an ability number: the curve row whose per-star values match the old or new values
            for row, curve in unit["curve"].items():
                vals = [curve_at(curve, s) for s in range(1, 5)]
                for cand in (new, old):
                    n = len(cand)
                    if n >= 2 and vals[:n] == cand:
                        found = (f"curve {row}", vals[:n], new)
                        break
                if found:
                    break
        if found is None:
            unmatched.append(ch)
            continue
        where, have, want = found
        status = "current" if have[:len(want)] == want else \
            ("stale" if have[:len(old)] == old else "differs")
        findings.append({"unit": unit["name"], "api": unit["api"], "what": what,
                         "where": where, "have": have, "old": old, "new": want,
                         "status": status})
    return findings, unmatched


PLAIN_DRIVER = "Driver"   # the engine's base driver: attacks only, the cast does nothing


def plain_drivers(snap):
    """The units whose driver models nothing: the unit's own fight, unpressured
    against the damage dummies for the carry benchmark's length with every event
    traced, is identical to the same fight on the plain base driver. A stub driver
    (Set 19's `STUB(set19)` scaffold) is exactly that; every Set 18 driver differs,
    the attack-only kits (Caitlyn, Kayle, Master Yi) included. Read from the
    engine's behavior, not its sources, so it holds whatever a stub looks like."""
    item_fx, trait_fx = load_item_effects(snap.set_no), load_trait_effects(snap.set_no)
    board = dummies_for(snap)
    plain = []
    for unit in modeled_units(snap):
        star = DUMMY_STAR if DUMMY_STAR in unit_stars(unit) else unit_stars(unit)[0]
        try:
            # A kit that only reacts to taking damage (Set 19's Olaf heals on
            # attack and revives on death) is plain against dummies that never
            # hit back, so a unit plain there gets a second probe in which
            # they do. Only a unit plain in both models nothing.
            for pressure in (False, True):
                spec = cell_spec(snap, unit, star, "clump", [], board, FIGHT_DURATION, pressure,
                                 item_fx, trait_fx)
                own = engine().simulate(spec, True)
                base = engine().simulate(dict(spec, driver=PLAIN_DRIVER), True)
                if own != base:
                    break
        except (KeyboardInterrupt, SystemExit):
            raise
        except BaseException:   # an engine panic is a BaseException
            continue            # a fight that fails is check_publication's to report
        if own == base:
            plain.append(unit)
    return plain


def check_publication(snap, *, full=True):
    """What stops a snapshot from being published, as one line per problem (an
    empty list: nothing). Every publication needs the last check; `full` adds
    the structural ones a lookup with no review behind it (PBE, and the
    differences a set start accepts from the lookup) has to pass instead of a
    definition review:

    - the shop roster is the engine's registry for the set: a unit with no
      driver, or a driver whose unit left the lookup (removed, renamed);
    - every shop unit has health (the data or overrides.json);
    - every unit's spec builds at each star it is simulated at, with its own
      traits at their highest breakpoint and every build-pool item's spec, and
      one fight runs: a curve row, calc or extra kit a driver, kits.json or an
      effects file reads that the lookup no longer has fails here;
    - no driver models nothing (plain_drivers)."""
    problems = list(check_drivers_modeled(snap))
    if not full:
        return problems
    rel = lambda path: os.path.relpath(path, BASE_DIR)
    registry = (getattr(engine(), "SET_DRIVERS", None) or {}).get(snap.set_no)
    shop = {**snap.units, **snap.unfielded}
    if registry is None:
        registry = {api: name for api, name in engine().DRIVERS.items() if api in shop}
    for api in sorted(set(shop) - set(registry)):
        problems.append(f"{shop[api]['name']} ({api}) is a shop unit with no driver: add one under "
                        f"{rel(os.path.join(TFT_ENGINE_DIR, 'src', 'drivers'))}/ and rebuild the engine")
    for api in sorted(set(registry) - set(shop)):
        problems.append(f"{api} has a driver ({registry[api]}) but is not a shop unit of the lookup any more "
                        "(removed or renamed): retire or rename its driver")
    for api, unit in sorted(snap.unfielded.items()):
        problems.append(f"{unit['name']} ({api}) has no health in the lookup: add \"stats\": {{\"hp\": …}} for it "
                        f"to {rel(os.path.join(set_dir(snap.set_no), snap.patch, 'overrides.json'))}")
    item_fx, trait_fx = load_item_effects(snap.set_no), load_trait_effects(snap.set_no)
    effects = lambda name: rel(os.path.join(set_dir(snap.set_no), name))
    failure = lambda error: f"{type(error).__name__}: {error}"
    try:
        pool = pool_items(snap, item_fx)
        boards = {"carry": dummies_for(snap), "tank": dummies_for(snap, threat="mixed")}
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException as error:   # dummies_for reports a set it cannot build with sys.exit
        return problems + [f"the benchmark's dummies cannot be built ({failure(error)})"]
    units = sorted((u for u in snap.units.values() if has_driver(u)), key=lambda u: (u["cost"], u["name"], u["api"]))
    # The hand effect files, once per entry: an item for one unit of each role
    # (an item can grant by role), a trait at every breakpoint.
    for api in sorted(set((item_fx.get("items") or {})) - set(snap.items)):
        problems.append(f"{effects('item-effects.json')} models {api}, which the lookup no longer has")
    for api in sorted(set(k for k in trait_fx if not k.startswith("_")) - set(snap.traits)):
        problems.append(f"{effects('trait-effects.json')} models {api}, which the lookup no longer has")
    holders = list({unit_role_kind(u): u for u in units}.values())
    for api in pool:
        try:
            for unit in holders:
                item_spec(snap, api, item_fx, unit)
        except (KeyboardInterrupt, GeneratorExit, SystemExit):
            raise
        except BaseException as error:
            problems.append(f"item {snap.items[api]['name']} ({api}) in {effects('item-effects.json')}: {failure(error)}")
    broken = set()
    for api, trait in sorted(snap.traits.items()):
        if api not in trait_fx or not trait["levels"]:
            continue
        try:
            for column in range(1, len(trait["levels"]) + 1):
                trait_spec(snap, api, column, trait_fx)
        except (KeyboardInterrupt, GeneratorExit, SystemExit):
            raise
        except BaseException as error:
            broken.add(api)
            problems.append(f"trait {trait['name']} ({api}) in {effects('trait-effects.json')}: {failure(error)}")
    # One fight per unit and star, its own traits at their highest breakpoint
    # (without a trait already reported); identical failures are grouped.
    failed = {}
    for unit in units:
        contexts, _ = unit_trait_contexts(snap, unit, trait_fx)
        board = boards["tank" if unit["objective"] == "tank" else "carry"]
        for star in unit_stars(unit):
            try:
                traits = [(api, column) for api, column in contexts["high"] if api not in broken]
                spec = cell_spec(snap, unit, star, "clump", traits, board, None, None, item_fx, trait_fx)
                _, result = engine().simulate(spec, False)
                if not result["t"] > 0:
                    raise ValueError("the fight did not run")
            except (KeyboardInterrupt, GeneratorExit, SystemExit):
                raise
            except BaseException as error:   # an engine panic is a BaseException
                failed.setdefault(failure(error), []).append(f"{unit['name']} ({unit['api']}) {star}★")
    for message, where in failed.items():
        problems.append(", ".join(where[:4]) + (f" and {len(where) - 4} more" if len(where) > 4 else "")
                        + f": {message}")
    return problems


def check_drivers_modeled(snap):
    """The stub guard: [problem] when some unit's driver models nothing
    (plain_drivers), else []. modeled_units still counts such a unit, so a set
    whose drivers are being written can be fetched, warmed and tested; only
    publication refuses it."""
    try:
        plain = plain_drivers(snap)
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException as error:
        return [f"the driver check cannot run ({type(error).__name__}: {error})"]
    if not plain:
        return []
    names = ", ".join(f"{u['name']} ({u['api']})" for u in plain[:8])
    return [f"{len(plain)} unit{'s' if len(plain) != 1 else ''} fight exactly like the plain base driver, "
            f"so their drivers model nothing yet: {names}" + (f" and {len(plain) - 8} more" if len(plain) > 8 else "")
            + f"; finish them under {os.path.relpath(os.path.join(TFT_ENGINE_DIR, 'src', 'drivers'), BASE_DIR)}/"]


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def cmd_status(args):
    published = _published()
    for set_no in sorted(int(d[3:]) for d in os.listdir(TFT_DATA_DIR)
                         if d.startswith("set") and d[3:].isdigit()) if os.path.isdir(TFT_DATA_DIR) else []:
        for patch in patch_dirs(set_no):
            snap = Snapshot(set_no, patch)
            status = snapshot_status(snap)
            label = ("PBE, unverified" if status["pbe"] else "set start" if status["setStart"]
                     else "audited" if snap.audit else "unverified")
            marks = [m for m, on in (("default set", set_no == DEFAULT_SET),
                                      ("on the dashboard", published == {"set": set_no, "patch": patch})) if on]
            print(f"set {set_no} patch {patch}: {len(snap.units)} units, "
                  f"{len(snap.items)} items, {len(snap.traits)} traits, "
                  f"fetched {snap.meta.get('fetchedAt')}, MetaTFT stamp "
                  f"{(snap.meta.get('metatft') or {}).get('patch')}"
                  + (f" {status['release']}" if status["release"] else "")
                  + f"; {label}" + "".join(f"; {m}" for m in marks)
                  + (f"; {len(snap.meta['publicationProblems'])} publication problems"
                     if snap.meta.get("publicationProblems") else ""))


def cmd_check(args):
    snap = load_snapshot(args.set, args.patch)
    status = snapshot_status(snap)
    if status["pbe"]:
        print(f"Set {snap.set_no} patch {snap.patch} is PBE data (release {status['release']}): Riot has "
              "published no notes for it, so there is nothing to check against notes. It is published "
              "unverified once the publication checks below pass.\n")
    findings, unmatched = check_patch_notes(snap)
    stale = [f for f in findings if f["status"] != "current"]
    for f in findings:
        mark = {"current": "ok   ", "stale": "STALE", "differs": "DIFF "}[f["status"]]
        print(f"{mark} {f['unit']:<14} {f['what']:<40} {f['where']:<28} "
              f"have {f['have']} → notes say {f['new']}")
    print(f"\n{len(findings)} matched, {len(stale)} need attention, "
          f"{len(unmatched)} patch-note lines outside the numeric checks:")
    for ch in unmatched[:40]:
        print(f"   ? {ch['what']}: {ch['old']} ⇒ {ch['new']}")
    sources = check_sources(snap)
    unreviewed = [d for d in sources["disagreements"] if d["status"] == "unreviewed"]
    print(f"\nBase stats against CommunityDragon: {sources['compared']} records compared, "
          f"{len(sources['disagreements'])} disagreements, {len(unreviewed)} unreviewed"
          + (f"; {len(sources['unmodeled'])} records describe variants the snapshot does not model" if sources["unmodeled"] else "")
          + (":" if sources["disagreements"] else "."))
    number = lambda value: "none" if value is None else f"{value:g}"
    for d in sources["disagreements"]:
        mark = {"explained": "ok   ", "inherited": "OLD  ", "unreviewed": "SRC  "}[d["status"]]
        why = f"  {d['disposition']}" if d["status"] == "explained" else ""
        print(f"{mark} {d['name']:<14} {d['stat']:<12} snapshot {number(d['effective'])} ≠ CommunityDragon "
              f"{number(d['communitydragon'])} ({d['asset']}){why}")
    if unreviewed and not sources["audited"]:
        print("   This audit predates the source cross-check, so these are reported, not failed. "
              "The next reconciled snapshot has to explain each one.")
    # What `tft refresh` checks before it publishes; for a snapshot with no
    # audit (PBE) these are the checks, so they decide the exit status.
    problems = check_publication(snap, full=not snap.audit or bool(snap.audit.get("setStart")))
    print(f"\nPublication checks: {'passed' if not problems else f'{len(problems)} problem' + 's' * (len(problems) != 1)}"
          + (":" if problems else "."))
    for problem in problems:
        print(f"   ! {problem}")
    for record in (snap.meta.get("dataChanges") or [])[-1:]:
        kinds = ", ".join(f"{len(record[k]['changed'])} {k}" for k in ("units", "traits", "items"))
        print(f"\nLast recorded lookup change: {record['from'].get('release') or record['from']['patch']} → "
              f"{record['to'].get('release') or record['to']['patch']}, {record['count']} changes ({kinds} changed).")
    if snap.audit:
        unresolved = snap.audit.get("unresolved", [])
        print(f"\nPatch-note audit: {len(snap.audit.get('checks', []))} explicit checks; "
              f"{len(unresolved)} source limitations recorded in {snap.dir}/audit.json.")
        if stale or (unreviewed and sources["audited"]):
            sys.exit(2)
        return
    if stale:
        print(f"\nOverride snippet ({os.path.relpath(snap.dir)}/overrides.json):")
        snippet = {"units": {}}
        for f in stale:
            u = snippet["units"].setdefault(f["api"], {})
            if f["where"].startswith("curve "):
                u.setdefault("curve", {})[f["where"][6:]] = f["new"]
            elif f["where"] == "stats initialMana/mana":
                u.setdefault("stats", {}).update({"initialMana": f["new"][0], "mana": f["new"][1]})
            elif f["where"] == "stats armor/mr":
                u.setdefault("stats", {}).update({"armor": f["new"][0], "mr": f["new"][1]})
            else:
                u.setdefault("stats", {})[f["where"].split()[1]] = f["new"][0]
        print(json.dumps(snippet, indent=1))
        # a non-zero exit lets the refresh job's heartbeat flag it
        sys.exit(2)
    if problems:
        sys.exit(2)


def cmd_units(args):
    snap = load_snapshot(args.set, args.patch)
    cast_timing = load_cast_timing(snap.set_no)
    plain = {u["api"] for u in plain_drivers(snap)}
    for u in sorted(snap.units.values(), key=lambda u: (u["cost"], u["name"])):
        # "stub": a registered driver that models nothing yet (plain_drivers)
        drv = "stub" if u["api"] in plain else "driver" if has_driver(u) else "-"
        s = u["stats"]
        # the bin's cast time, and the cast window (animation + channel) of
        # cast-timing.json during which the unit neither attacks nor gains mana
        timing = (cast_timing_spec(u, cast_timing) or {}).get("base") or {}
        window = (f"  window {timing['castAnimation'] + timing.get('channel', 0.0):g}"
                  if "castAnimation" in timing else "")
        print(f"{u['cost']}  {u['name']:<14} {drv:<7} {u['roleName']:<18} {u['objective']:<8} "
              f"{'/'.join(u['traits']):<32} hp {s['hp']:.0f} ad {s['ad']:.0f} as {s['as']:.2f} "
              f"mana {s['initialMana']:.0f}/{s['mana']:.0f} range {s['range']:.0f}"
              f"  cast {u.get('castTime') if u.get('castTime') is not None else '-'}{window}")


def _cli_unit(snap, args):
    """The unit a fight command names, at a star the data has, or a one-line
    exit: an unknown or shared name lists what it could mean."""
    try:
        unit = snap.unit(args.name)
    except KeyError as error:
        sys.exit(error.args[0])
    # The data's per-star columns are the stars a unit can be simulated at;
    # unit_stars are the ones the set's dashboard ranks.
    columns = max((len(term.get("coefficient") or []) for calc in unit["calcs"].values()
                   for term in calc.get("terms") or []), default=0) or 4
    if not 1 <= args.star <= columns:
        sys.exit(f"{unit['name']} has star levels 1 to {columns} in the data; --star {args.star} is not one")
    if args.star not in unit_stars(unit):
        print(f"Note: the dashboard ranks {unit['cost']}-cost units at "
              f"{'/'.join(f'{s}★' for s in unit_stars(unit))} only; {args.star}★ is a what-if.")
    return unit


def cmd_sim(args):
    snap = load_snapshot(args.set, args.patch)
    unit = _cli_unit(snap, args)
    try:
        items = [snap.item(x)["api"] for x in args.items]
    except KeyError as error:
        sys.exit(f"{error.args[0]} in set {snap.set_no} patch {snap.patch}")
    item_fx = load_item_effects(snap.set_no)
    trait_fx = load_trait_effects(snap.set_no)
    contexts, unmodeled = unit_trait_contexts(snap, unit, trait_fx)
    ctx = contexts[args.traits]
    dummy = dummies_for(snap, threat=getattr(args, "threat", "mixed")
                        if unit["objective"] == "tank" else None)
    spec = cell_spec(snap, unit, args.star, args.geometry, ctx, dummy, args.duration, None,
                     item_fx, trait_fx, items=items)
    fx = engine().compose_fx(spec)
    sheet, res = engine().simulate(spec, bool(getattr(args, "trace", False)))
    print(f"{unit['name']} {args.star}★ with {', '.join(snap.items[a]['name'] for a in items) or 'no items'}"
          f" · {args.geometry} · traits {args.traits}"
          + (f" ({', '.join(snap.traits[a]['name'] + ' ' + str(snap.traits[a]['levels'][c-1]) for a, c in ctx)})" if ctx else ""))
    print(f"  {unit['roleName']} → {unit['objective']} fight ({OBJECTIVES[unit['objective']]})"
          + (f" · form {sheet['form']}" if sheet["form"] else ""))
    mana_start = min(sheet["manaStart"], sheet["manaMax"]) if sheet["manaMax"] else sheet["manaStart"]
    per_attack = (ROLE_MANA.get(unit_role_kind(unit), 0) + fx["manaPerAttack"]
                  + fx["manaPerCrit"] * sheet["crit"]) * fx["manaMult"]
    print(f"  AD {sheet['ad']:.1f}  AP {sheet['ap']:.0f}  AS {sheet['as']:.2f}  "
          f"crit {sheet['crit']*100:.0f}% ×{sheet['critMult']:.2f}  precision {sheet['precision']}  "
          f"mana {mana_start:.0f}/{sheet['manaMax']:.0f} +{per_attack:.1f}/attack"
          f" +{fx['manaRegen'] * fx['manaMult']:.1f}/s"
          f"  HP {sheet['hp']:.0f} armor {sheet['armor']:.0f} MR {sheet['mr']:.0f} "
          f"durability {sheet['durability']*100:.0f}% omnivamp {sheet['omnivamp']*100:.0f}%")
    # The cast timeline the fight ran on, so a --trace is readable: the
    # window holds the attacks and the bar, the ability lands inside it.
    forms = spec["unit"]["timing"] or {}
    timing = forms.get(sheet["form"] or "base") or forms.get("base") or {}
    if "castAnimation" in timing:
        print(f"  cast window {timing['castAnimation'] + timing.get('channel', 0.0):g}s"
              f" (no attacks, no mana)"
              + (f", ability at +{timing['effectAt']:g}s" if "effectAt" in timing else "")
              + (f"; attack delay {timing['attackDelay']:g}s / recovery {timing['attackRecovery']:g}s"
                 f" at base attack speed" if "attackDelay" in timing else "")
              + ": TFTraits' timeline, adopted, not verified in game")
    target_fx = spec["targetDebuffs"]
    print("  dummies: " + "; ".join(f"{s['hp']} HP / {s['armor'] * (1 - target_fx.get('sunder', 0)):g} armor / "
                                    f"{s['mr'] * (1 - target_fx.get('shred', 0)):g} MR ({s['kind']}"
                                    + (", backline" if s.get("nearby") is False else "") + ")"
                                    for s in dummy["slots"])
          + f": median {dummy['star']}★ of {dummy['tanks']} tanks and {dummy['others']} others"
          + "; at " + "/".join(
              f"lane {s['lane']} row {s['row']}" if "lane" in s else "no position"
              for s in spec["dummies"]["slots"])
          + ": an ability with a radius reaches what |dlane| + |drow| from the"
            " target covers, the rest keep the frontline rule")
    if target_fx:
        print(f"  all targets: {target_fx.get('sunder', 0):.0%} Sunder and "
              f"{target_fx.get('shred', 0):.0%} Shred active from combat start; "
              "the defenses above include this reduction; repeated effects do not stack")
    if unit["objective"] in PRESSURED:
        board = unit["objective"] == "tank"
        # the same counts the spec carries: a tank's whole board, otherwise
        # each slot's own, which is 0 for the backline of a damage fight
        streams = (dummy["board"] if board
                   else [int(s.get("streams", 1)) for s in dummy["slots"]])
        print("  they hit back: " + "; ".join(
            f"{k}× {s['ad']:.1f} AD at {s['as']:.2f}/s, {s['ability']:.1f} per cast "
            + (f"every {s['castInterval']:g}s" if board else
               f"at {s['manaStart']:.0f}/{s['manaMax']:.0f} mana +{s['manaPerAttack']:.0f}/attack"
               f"{' + damage taken' if s['manaFromDamage'] else ''}")
            + f" ({s['physicalShare']*100:.0f}% physical)"
            for s, k in zip(dummy["slots"], streams) if k)
            + f": about {dummy['boardPressureDps'] if board else dummy['pressureDps']:.0f} pre-mitigation DPS"
            + (f" ({dummy['threat']['label']}, {dummy['boardSize']} attackers)" if board else ""))
        if board:
            debuffs = dummy["enemyDebuffs"]
            print(f"  continuous enemy debuffs: {debuffs['wound']:.0%} heal cut, "
                  f"{debuffs['sunder']:.0%} Sunder, {debuffs['shred']:.0%} Shred; "
                  f"opening EHP {sheet['physicalEhp']:.0f} physical / {sheet['magicEhp']:.0f} magic")
    kt = f"all dead at {res['killTime']:.2f}s" if res["killTime"] is not None else f"survive ({[round(x) for x in res['left']]} HP left)"
    print(f"  {res['total']:.0f} damage, {res['dps']:.0f} DPS, {res['attacks']} attacks, {res['casts']} casts: {kt}")
    for src, v in sorted(res["breakdown"].items(), key=lambda kv: -kv[1]):
        print(f"    {src:<12} {v:8.0f}  {v / max(res['total'], 1e-9) * 100:5.1f}%")
    if unit["objective"] in PRESSURED:
        fate = f"died at {res['diedAt']:.2f}s" if res["died"] else f"alive with {res['hpLeft']:.0f} HP"
        print(f"  {fate}; held the dummies {res['aliveTime']:.2f}s{'+' if res['survivalCapped'] else ''}; took {res['absorbed']:.0f} pre-mitigation "
              f"({res['taken']:.0f} after resists/durability, {res['shielded']:.0f} on shields), healed {res['healed']:.0f}, "
              f"denied {res['denied']:.0f} by CC/untargetability ({res['ccTime']:.1f} stun-seconds)"
              + (f", allies healed {res['allyHeal']:.0f}" if res["allyHeal"] else "")
              + (f", allies shielded {res['allyShield']:.0f}" if res["allyShield"] else ""))
        if res["stressAliveTime"] is not None:
            print(f"  double incoming damage: held {res['stressAliveTime']:.2f}s"
                  + ("+ (survives both tests; tied)" if res["stressCapped"] else ""))
    if unmodeled or fx["notes"]:
        print("  not modeled: " + "; ".join(unmodeled + fx["notes"]))
    if res.get("trace"):
        print("  timeline:")
        for t, kind, amount, target, src, hp in res["trace"]:
            where = f" → #{target}" if target >= 0 else ""
            what = f" {amount:.1f}" if kind in ("damage", "take", "heal", "shield") else (f" (mana {amount:.0f})" if kind == "cast" else "")
            print(f"    {t:6.2f}s {kind:<7}{what}{where} {src}  hp {hp:.0f}")


def cmd_top(args):
    snap = load_snapshot(args.set, args.patch)
    unit = _cli_unit(snap, args)
    item_fx = load_item_effects(snap.set_no)
    trait_fx = load_trait_effects(snap.set_no)
    contexts, _ = unit_trait_contexts(snap, unit, trait_fx)
    pool = pool_items(snap, item_fx)
    dummy = dummies_for(snap, threat=getattr(args, "threat", "mixed")
                        if unit["objective"] == "tank" else None)
    t0 = time.time()
    out, count = enumerate_builds(snap, unit, args.star, args.geometry,
                                  contexts[args.traits], dummy, pool, args.duration)
    print(f"{unit['name']} {args.star}★ · {args.geometry} · traits {args.traits} · "
          f"{unit['roleName']} → {unit['objective']} fight: {count:,} builds in {time.time() - t0:.1f}s")
    if unit["objective"] == "tank":
        print(f"  {dummy['threat']['label']} · {dummy['boardSize']} attackers · "
              f"{dummy['boardPressureDps']:.0f} pre-mitigation DPS · continuous heal cut, Sunder and Shred")
    previous_key, previous_rank = None, None
    for n, (combo, _sheet, res) in enumerate(out[:args.top], 1):
        key = rank_key(res, unit["objective"])
        rank = previous_rank if unit["objective"] == "tank" and key == previous_key else n
        previous_key, previous_rank = key, rank
        kt = f"{res['killTime']:.2f}s" if res["killTime"] is not None else "survive"
        held = (f"  held {res['aliveTime']:5.1f}s{'+' if res['survivalCapped'] else ''}"
                if unit["objective"] in PRESSURED else "")
        if res["stressAliveTime"] is not None:
            held += f" · 2× damage {res['stressAliveTime']:.1f}s{'+' if res['stressCapped'] else ''}"
        print(f"{rank:3} {', '.join(snap.items[a]['name'] for a in combo):<60} {kt:>8}  "
              f"{res['total']:7.0f} dmg  {res['dps']:5.0f} dps  {res['casts']} casts{held}")


def cmd_warm(args):
    set_no = getattr(args, "set", None) or DEFAULT_SET
    # Pruning drops cells the snapshot does not name; warming another set must
    # not drop the default set's, which the dashboard is built from.
    n = warm(only=args.unit, snap=load_snapshot(set_no), prune=set_no == DEFAULT_SET)
    if n is None:
        print("Another warm is already running (it holds .cache/tft/lock).")
    elif n == 0:
        print("Nothing to do: every cell is computed for the current code and data.")
    else:
        print(f"Computed {n} cell(s).")
