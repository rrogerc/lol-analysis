"""Theoretical build math: exact stat sheets and damage simulation for
champion + item combinations, first principles only, no match data.

The plan for this domain, built up in phases:
  1. stat layer: resolve champion base stats at a level plus an item set
     into a final stat sheet using the real in-game rules
  2. kit encoding: lol/data/builds/kits/<champ>.json, ability formulas
  3. combat engine: deterministic event-based DPS vs a configured target
  4. optimizer: rank builds over a scenario grid (level x target x duration)

The numbers (the sheet, the fight, the enumeration's inner loop) are computed
by the compiled engine in lol/engine/ (Rust, imported as lol.lol_engine; build
it with web/ops/build-engine.sh). This module keeps the data, the parent side
of the enumeration, the cache and the CLI, and wraps the engine's entry points
with the Python-facing contracts (resolve_stats, simulate, simulate_both,
enumerate_builds).
The fixtures under lol/data/builds/golden pin the engine's output bit for bit.

Data sources: the rule everywhere is that ddragon (Riot, patch-versioned) is
canonical wherever it has the number; meraki fills the structural gaps but
can lag patches behind:
- Item stats: numeric stats are parsed from the ddragon snapshot's <stats>
  description block (lol/data/items/<patch>/ddragon.json). Meraki's structured
  stats proved stale in 16.16 (Berserker's 25% AS vs the real 30%) and only
  supply the fallback, plus passives text, prices and nicknames. Passive
  effects that exist only as text (Rabadon's 30%, on-hit riders) live in the
  hand-curated overlay lol/data/builds/item-effects.json; re-check each patch.
- Champion base stats: lol/data/builds/champions/<patch>/<slug>/ddragon.json
  (`builds fetch-champion` snapshots it). Meraki's champion file rides along
  for what ddragon lacks: attack-speed ratio and windup (meta.json records
  how far behind it is), and riot.json, the base-stat record of Riot's own
  character file (CommunityDragon), stands in for the AD growth ddragon has
  published as 0 for everyone since 16.5.1 (meraki lags patches; Twitch's
  25.08 entry still says 3.1 where Riot's 16.17 file says 3).
- Kit encodings were verified against Riot's actual game files
  (raw.communitydragon.org/<patch>/game/data/characters/<champ>/): spell
  base damages, ratios, cooldowns and mana as of 16.16.

Stat formulas follow the League wiki ("Champion statistic", "Armor
penetration"); each is cited at its implementation.
"""

import ctypes
import glob
import hashlib
import itertools
import json
import math
import os
import re
import sys
from datetime import datetime, timezone

from lol import items
from web.db import BASE_DIR, patch_key

try:
    from lol import lol_engine
except ImportError as e:  # the compiled engine: lol/engine/, built by web/ops/build-engine.sh
    raise ImportError("builds needs the compiled engine (lol/lol_engine.abi3.so) "
                      "- run web/ops/build-engine.sh; it uses cargo, or fetches one "
                      "through nix-shell") from e

ENGINE_DIR = os.path.join(BASE_DIR, "lol", "engine")

BUILDS_DATA_DIR = os.path.join(BASE_DIR, "lol", "data", "builds")
KITS_DIR = os.path.join(BUILDS_DATA_DIR, "kits")
CHAMPIONS_DIR = os.path.join(BUILDS_DATA_DIR, "champions")
ITEM_EFFECTS_FILE = os.path.join(BUILDS_DATA_DIR, "item-effects.json")

DDRAGON_CHAMP_INDEX = "https://ddragon.leagueoflegends.com/cdn/{version}/data/en_US/champion.json"
DDRAGON_CHAMP = "https://ddragon.leagueoflegends.com/cdn/{version}/data/en_US/champion/{cid}.json"
MERAKI_CHAMP = "https://cdn.merakianalytics.com/riot/lol/resources/latest/en-US/champions/{cid}.json"
# Riot's own character file for the patch, as CommunityDragon publishes it
RIOT_CHAMP_BIN = ("https://raw.communitydragon.org/{patch}/game/data/characters/"
                  "{name}/{name}.bin.json")
# its CharacterRecords/Root base-stat fields -> riot.json keys
RIOT_BASE_STATS = {
    "baseHPModifiable": "baseHP", "hpPerLevelModifiable": "hpPerLevel",
    "baseDamageModifiable": "baseDamage", "damagePerLevelModifiable": "damagePerLevel",
    "baseArmorModifiable": "baseArmor", "armorPerLevelModifiable": "armorPerLevel",
    "baseMR": "baseMR", "mrPerLevel": "mrPerLevel",
    "baseMoveSpeedModifiable": "baseMoveSpeed", "attackRangeModifiable": "attackRange",
    "attackSpeedModifiable": "attackSpeed", "attackSpeedRatioModifiable": "attackSpeedRatio",
    "attackSpeedPerLevelModifiable": "attackSpeedPerLevel",
}

AS_CAP = 2.5  # attack speed is hard-capped in game (the engine's num.rs agrees)
# Base critical strike damage, in percent: 200 for every champion since V26.01
# (175 from V10.23 until then). Riot's character files carry it as
# critDamageMultiplier 2.0; meraki still publishes 175, so it is not read from
# there. Ashe's file says 1.0, since her critical strikes add nothing of their
# own, but Frost Shot pays the same bonus on every attack (crit chance times
# 100% plus bonus crit damage), which her kit leaves to the standard crit
# math: she takes this number like everyone else.
BASE_CRIT_DAMAGE = 200.0
INF = float("inf")


# ---------------------------------------------------------------------------
# League math primitives
# ---------------------------------------------------------------------------

def growth(level):
    """Riot's per-level stat growth multiplier: stats don't grow linearly,
    early levels grant less. stat(n) = base + g * growth(n), and growth(18)
    is exactly 17 so the level-18 value matches base + 17 * g."""
    return (level - 1) * (0.7025 + 0.0175 * (level - 1))


def stat_at(base, per_level, level):
    return base + per_level * growth(level)


def resist_mult(resist):
    """Post-mitigation damage multiplier for armor/MR, including the
    negative-resist rule (reductions can push resists below zero)."""
    if resist >= 0:
        return 100.0 / (100.0 + resist)
    return 2.0 - 100.0 / (100.0 - resist)


def penetrate(resist, pct_pen=0.0, flat_pen=0.0):
    """Attacker's view of a target resist: percent pen applies before flat
    pen (lethality / flat magic pen), and penetration never takes a resist
    below zero; only reductions (Black Cleaver et al, not modeled yet) can."""
    return max(0.0, resist * (1.0 - pct_pen / 100.0) - flat_pen)


def stack_pct_pen(a, b):
    """Percent penetration from different sources stacks multiplicatively:
    40% + 30% -> 58%, not 70%."""
    return 100.0 * (1.0 - (1.0 - a / 100.0) * (1.0 - b / 100.0))


def eff_resist(base, flat_reduction=0.0, pct_reduction=0.0,
               pct_pen=0.0, flat_pen=0.0):
    """Wiki order of operations: flat reduction -> % reduction -> % pen ->
    flat pen. Reductions may push a resist negative; penetration applies
    only to what's still positive and stops at zero."""
    r = (base - flat_reduction) * (1.0 - pct_reduction / 100.0)
    if r > 0:
        r = max(0.0, r * (1.0 - pct_pen / 100.0) - flat_pen)
    return r


# ---------------------------------------------------------------------------
# kit encodings (ability formulas, lol/data/builds/kits/<slug>.json)
# ---------------------------------------------------------------------------

def load_kit(slug, required=True):
    path = os.path.join(KITS_DIR, f"{slug}.json")
    if not os.path.exists(path):
        if not required:
            return None
        sys.exit(f"No kit encoding at lol/data/builds/kits/{slug}.json: only "
                 f"encoded champions can be simulated.")
    with open(path) as f:
        return json.load(f)


def kit_max_order(kit, override=None):
    """Ability max order for skill_ranks: a CLI override ("Q,E,W"), else the
    kit's declared order, else the Q > E > W default."""
    if override:
        return tuple(override.upper().split(","))
    return tuple(kit.get("maxOrder", ("Q", "E", "W")))


def by_level(spec, level):
    """Evaluate a {'from', 'to', 'curve': 'linear', 'levels': [lo, hi]}
    level-scaled value ('20 - 41 (based on level)' on the wiki)."""
    lo, hi = spec["levels"]
    frac = (min(max(level, lo), hi) - lo) / (hi - lo)
    return spec["from"] + (spec["to"] - spec["from"]) * frac


def ability_hit(dmg, rank, sheet):
    """Raw (pre-mitigation) damage of one ability hit at `rank` (1-5):
    base plus AD/AP ratios, plus ratios on the caster's own health
    (Vladimir's E and W) where the encoding has them."""
    amt = (dmg["base"][rank - 1]
           + dmg.get("bonusAdRatio", 0.0) * sheet["ad_bonus"]
           + dmg.get("adRatio", 0.0) * sheet["ad"]
           + dmg.get("apRatio", 0.0) * sheet["ap"])
    if "maxHpRatio" in dmg:
        amt += dmg["maxHpRatio"] / 100.0 * sheet["hp"]
    if "bonusHpRatio" in dmg:
        amt += dmg["bonusHpRatio"] / 100.0 * sheet["hp_bonus"]
    return amt


# ---------------------------------------------------------------------------
# data loading: champion snapshots, item pool, effects overlay
# ---------------------------------------------------------------------------

def champion_patches():
    if not os.path.isdir(CHAMPIONS_DIR):
        return []
    return sorted(os.listdir(CHAMPIONS_DIR), key=patch_key)


def load_champion(slug, patch=None):
    all_patches = champion_patches()
    if patch:
        patches = reversed([p for p in all_patches if patch_key(p) <= patch_key(patch)])
    else:
        patches = reversed(all_patches)
    for p in patches:
        cdir = os.path.join(CHAMPIONS_DIR, p, slug)
        if not os.path.isdir(cdir):
            continue
        with open(os.path.join(cdir, "ddragon.json")) as f:
            dd = json.load(f)
        mk, riot = None, None
        mk_path = os.path.join(cdir, "meraki.json")
        if os.path.exists(mk_path):
            with open(mk_path) as f:
                mk = json.load(f)
        riot_path = os.path.join(cdir, "riot.json")
        if os.path.exists(riot_path):
            with open(riot_path) as f:
                riot = json.load(f)
        with open(os.path.join(cdir, "meta.json")) as f:
            meta = json.load(f)
        return {"slug": slug, "dd": dd, "mk": mk, "riot": riot, "meta": meta}
    sys.exit(f"No snapshot for '{slug}'"
             + (f" at patch {patch}" if patch else "")
             + f": run `cli.py builds fetch-champion {slug}` first.")


# ddragon's <stats> description block, "80 Ability Power" style, mapped onto
# meraki's schema. ddragon is canonical per patch: meraki item stats can lag
# (16.16: Berserker's 30% AS vs meraki's stale 25%), so parsed ddragon
# values override meraki's, which then only supplies passives and nicknames.
DD_STAT_NAMES = {
    ("Ability Power", False): ("abilityPower", "flat"),
    ("Attack Damage", False): ("attackDamage", "flat"),
    ("Attack Speed", True): ("attackSpeed", "flat"),  # meraki keeps %AS in .flat
    ("Ability Haste", False): ("abilityHaste", "flat"),
    ("Magic Penetration", False): ("magicPenetration", "flat"),
    ("Magic Penetration", True): ("magicPenetration", "percent"),
    ("Armor Penetration", True): ("armorPenetration", "percent"),
    ("Lethality", False): ("lethality", "flat"),
    ("Health", False): ("health", "flat"),
    ("Mana", False): ("mana", "flat"),
    ("Armor", False): ("armor", "flat"),
    ("Magic Resist", False): ("magicResistance", "flat"),
    ("Move Speed", False): ("movespeed", "flat"),
    ("Move Speed", True): ("movespeed", "percent"),
    ("Critical Strike Chance", True): ("criticalStrikeChance", "percent"),
    ("Critical Strike Damage", True): ("criticalStrikeDamage", "percent"),
    ("Life Steal", True): ("lifesteal", "percent"),
    ("Omnivamp", True): ("omnivamp", "percent"),
    ("Tenacity", True): ("tenacity", "percent"),
    ("Heal and Shield Power", False): ("healAndShieldPower", "flat"),
    ("Heal and Shield Power", True): ("healAndShieldPower", "flat"),
}
DD_STAT_IGNORED = ("Base Health Regen", "Base Mana Regen", "Gold Per 10")


def parse_dd_stats(description):
    """The <stats> block of a ddragon item description -> meraki-schema
    stats, or None if any line fails to parse (caller falls back whole)."""
    m = re.search(r"<stats>(.*?)</stats>", description, re.S)
    if not m:
        return None
    out = {}
    for line in re.sub(r"<[^>]+>", " ", m.group(1).replace("<br>", "\n")).splitlines():
        line = " ".join(line.split())
        if not line:
            continue
        lm = re.fullmatch(r"\+?([\d.]+)(%?)\s+(.+)", line)
        if not lm:
            return None
        val, pct, name = float(lm.group(1)), lm.group(2) == "%", lm.group(3)
        if any(name.startswith(i) for i in DD_STAT_IGNORED):
            continue
        key = DD_STAT_NAMES.get((name, pct))
        if not key:
            return None
        out.setdefault(key[0], {})[key[1]] = out.get(key[0], {}).get(key[1], 0.0) + val
    return out


# ---------------------------------------------------------------------------
# item tooltips: ddragon's markup as text the dashboard renders itself
#
# The item icons in the ranked table open a tooltip with the in-game text.
# ddragon ships that text as tag soup (<magicDamage>, <passive>, <br>, an
# unclosed <li>), so it is parsed here into styled runs the page turns into
# elements; no HTML ever reaches the browser.
# ---------------------------------------------------------------------------

DD_ICON_URL = "https://ddragon.leagueoflegends.com/cdn/{version}/img/item/{file}"
_DD_TOKEN = re.compile(r"<(/?)([A-Za-z]+)[^>]*>|([^<]+)")
# a passive/active name that ends its line (an optional "(0s)" cooldown
# after it) names the block that follows; one used mid-sentence ("When
# <passive>Hypershot</passive> is triggered") is a reference, not a heading
_DD_HEADING = re.compile(
    r"<(passive|active)>([^<]*)</\1>\s*(?:\([^)]*\))?\s*(?=<br>|<li>|</mainText>|$)")
_DD_HEADING_STYLE = {"passiveHeading": "passive", "activeHeading": "active"}


def parse_dd_description(markup):
    """A ddragon item description as blocks the page renders without HTML:
    {"stats": [line, ...], "effects": [block, ...]}. A block is a named
    passive or active ({"kind", "name", "text"}) or a plain paragraph
    ({"kind": "text", "name": None, "text"}); `text` is a list of
    [style, text] runs, the style being the innermost ddragon tag around
    the run ("" for plain text), with "\n" between the block's lines."""
    import html as html_mod
    markup = _DD_HEADING.sub(
        lambda h: f"<br><{h.group(1)}Heading>{h.group(2)}</{h.group(1)}Heading>",
        markup)
    lines, stack, in_stats = [{"runs": [], "stats": False}], [], False
    for m in _DD_TOKEN.finditer(markup):
        if m.group(3) is not None:
            text = re.sub(r"\s+", " ", html_mod.unescape(m.group(3)))
            if text:
                lines[-1]["runs"].append([stack[-1] if stack else "", text])
            continue
        closing, tag = m.group(1) == "/", m.group(2)
        if tag == "mainText":
            continue
        if tag in ("br", "li", "stats"):
            if tag == "stats":
                in_stats = not closing
            lines.append({"runs": [["", "• "]] if tag == "li" else [],
                          "stats": in_stats})
        elif closing:
            while stack and stack.pop() != tag:
                pass
        else:
            stack.append(tag)

    def runs_text(runs):
        return " ".join("".join(t for _, t in runs).split())

    def heading(line):
        styled = [r for r in line["runs"] if r[1].strip()]
        if len(styled) == 1 and styled[0][0] in _DD_HEADING_STYLE:
            return _DD_HEADING_STYLE[styled[0][0]], runs_text(styled)
        return None

    stats, blocks, block = [], [], None
    for line in lines:
        text = runs_text(line["runs"])
        if line["stats"]:
            if text:
                stats.append(text)
            continue
        if not text:
            block = None
            continue
        if head := heading(line):
            block = {"kind": head[0], "name": head[1], "text": []}
            blocks.append(block)
            continue
        if block is None:
            block = {"kind": "text", "name": None, "text": []}
            blocks.append(block)
        block["text"].append(line["runs"])
    effects = []
    for b in blocks:
        runs = []
        for i, line in enumerate(b["text"]):
            if i:
                runs.append(["", "\n"])
            runs += line
        # merge same-style neighbours, trim the block's ends and each line
        merged = []
        for style, text in runs:
            if merged and merged[-1][0] == style:
                merged[-1][1] += text
            else:
                merged.append([style, text])
        for r in merged:
            r[1] = re.sub(r" *\n *", "\n", r[1])
        if merged:
            merged[0][1] = merged[0][1].lstrip()
            merged[-1][1] = merged[-1][1].rstrip()
        merged = [r for r in merged if r[1]]
        # "<active>ACTIVE</active>" is a label above the real name: drop it
        if b["name"] and b["name"].upper() == b["name"] and not merged \
                and b["name"].lower() == b["kind"]:
            continue
        effects.append({"kind": b["kind"], "name": b["name"], "text": merged})
    return {"stats": stats, "effects": effects}


def load_ddragon(patch):
    """The snapshot's ddragon items and meta for `patch`: (meta, {str id:
    item}), or (None, None) when the snapshot has no ddragon file."""
    meta = next((m for m in items.snapshots() if m["patch"] == patch), None)
    path = os.path.join(items.ITEMS_DATA_DIR, patch, "ddragon.json")
    if meta is None or not os.path.exists(path):
        return None, None
    with open(path) as f:
        return meta, json.load(f)


def item_catalog(patch, pool, effects, ids):
    """What the dashboard shows for an item beyond its name: the ddragon
    icon and in-game tooltip, and what the engine makes of it: the
    passives item-effects.json accounts for, the ones it leaves as text
    (as resolve_stats reports them), and the file's note."""
    meta, dd = load_ddragon(patch)
    out = []
    for iid in ids:
        if iid not in pool:
            continue
        it = pool[iid]
        entry = {"id": iid, "name": it["name"],
                 "gold": it["shop"]["prices"]["total"],
                 "icon": None, "plaintext": "", "stats": [], "effects": []}
        d = (dd or {}).get(str(iid))
        if d:
            entry["icon"] = DD_ICON_URL.format(version=meta["ddragonVersion"],
                                               file=d["image"]["full"])
            entry["plaintext"] = d.get("plaintext", "")
            entry.update(parse_dd_description(d.get("description", "")))
        fx = effects.get(iid, {})
        covered = set(fx.get("covers", []))
        entry["modeled"] = {
            "covers": list(fx.get("covers", [])),
            "unmodeled": [p["name"] for p in it.get("passives", [])
                          if p.get("name") and p["name"] not in covered],
            "note": fx.get("note"),
        }
        out.append(entry)
    return out


def load_items(patch=None):
    """The item pool as {int id: meraki item}, with each item's `stats`
    replaced by the parsed ddragon <stats> block wherever it parses."""
    metas = items.snapshots()
    if patch:
        metas = [m for m in metas if m["patch"] == patch]
    for m in reversed(metas):
        mk_path = os.path.join(items.ITEMS_DATA_DIR, m["patch"], "meraki.json")
        if not os.path.exists(mk_path):
            continue
        with open(mk_path) as f:
            pool = {int(k): v for k, v in json.load(f).items()}
        dd_path = os.path.join(items.ITEMS_DATA_DIR, m["patch"], "ddragon.json")
        if os.path.exists(dd_path):
            with open(dd_path) as f:
                dd = json.load(f)
            for iid, it in pool.items():
                parsed = parse_dd_stats(dd.get(str(iid), {}).get("description", ""))
                if parsed is not None:
                    it["stats"] = parsed
            # ddragon is canonical: synthesize entries for items meraki
            # hasn't (re)published, e.g. Stormrazor came back as 3095 in
            # 16.17 and meraki still only knew the retired 3097.
            for sid, d in dd.items():
                if int(sid) in pool:
                    continue
                desc = d.get("description", "")
                pool[int(sid)] = {
                    "id": int(sid),
                    "name": d["name"],
                    "stats": parse_dd_stats(desc) or {},
                    "passives": [{"unique": True, "name": n} for n in
                                 re.findall(r"<passive>(.*?)</passive>", desc)],
                    "nicknames": [n for n in d.get("colloq", "").split(";") if n],
                    "shop": {"prices": {"total": d.get("gold", {}).get("total", 0)},
                             "purchasable": d.get("gold", {}).get("purchasable", False)},
                }
        return m["patch"], pool
    sys.exit("No meraki item snapshot: run `cli.py items fetch` first.")


def load_item_effects():
    if not os.path.exists(ITEM_EFFECTS_FILE):
        return {}
    with open(ITEM_EFFECTS_FILE) as f:
        return {int(k): v for k, v in json.load(f)["items"].items()}


def groups_path(patch=None):
    """Newest snapshot carrying the distilled item-bin rules, or None."""
    metas = items.snapshots()
    if patch:
        metas = [m for m in metas if patch_key(m["patch"]) <= patch_key(patch)]
    for m in reversed(metas):
        path = os.path.join(items.ITEMS_DATA_DIR, m["patch"], "groups.json")
        if os.path.exists(path):
            return path
    return None


def load_item_rules(patch=None):
    """Riot's own item rules, captured by `cli.py items fetch`."""
    path = groups_path(patch)
    if path is None:
        print("Warning: no groups.json in any item snapshot; build "
              "exclusivity is NOT enforced. Run `cli.py items fetch --force`.",
              file=sys.stderr)
        return {}, {}, {}, set()
    with open(path) as f:
        g = json.load(f)
    return ({int(k): v for k, v in g["items"].items()},
            g["maxOwnable"],
            {int(k): v for k, v in g.get("currencyGated", {}).items()},
            {int(i) for i in g.get("retired", [])})


def load_exclusive_groups(patch=None):
    """The in-game ownership limits. Returns ({item id: [group, ...]},
    {group: max ownable}): an item can sit in several groups at once
    (Terminus is both a Last Whisper and a Void Pen item)."""
    groups, caps, _, _ = load_item_rules(patch)
    return groups, caps


def load_gated_items(patch=None):
    """{item id: currency} for items gold alone cannot buy: the Feats of
    Strength boots and the support-quest line. They must never enter a pool
    of freely-buyable items."""
    return load_item_rules(patch)[2]


def load_retired_items(patch=None):
    """Ids pulled from the shop whose data ddragon still carries."""
    return load_item_rules(patch)[3]


def group_name(group):
    """'Items/ItemGroups/LastWhisper' -> 'Last Whisper'; unresolved hashes
    stay as-is (they still identify a group, just without a readable name)."""
    tail = group.rsplit("/", 1)[-1]
    if tail.startswith("{"):
        return tail
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", tail)


def build_is_legal(ids, groups, caps):
    """False when a build owns more of a group than the game allows."""
    counts = {}
    for i in ids:
        for g in groups.get(i, ()):
            counts[g] = counts.get(g, 0) + 1
            if counts[g] > caps.get(g, 99):
                return False
    return True


def norm_name(s):
    return "".join(ch for ch in s.lower() if ch.isalnum())


def item_index(pool):
    """Lookup by id, meraki nickname, or normalized name. Purchasable items
    win name collisions with system entries."""
    idx = {}
    for iid, it in sorted(pool.items(),
                          key=lambda kv: kv[1]["shop"]["purchasable"]):
        idx[str(iid)] = iid
        idx[norm_name(it["name"])] = iid
        for nick in it.get("nicknames", []):
            idx.setdefault(norm_name(nick), iid)
    return idx


def resolve_item(pool, idx, token):
    iid = idx.get(norm_name(token)) or idx.get(token)
    if iid is None:
        # unique substring match is good enough: "rabadons" -> Rabadon's Deathcap
        near = {i for k, i in idx.items() if norm_name(token) in k}
        if len(near) == 1:
            return near.pop()
        names = sorted(pool[i]["name"] for i in near)[:8]
        sys.exit(f"Unknown item '{token}'."
                 + (f" Matches several: {', '.join(names)}" if names else ""))
    return iid


# ---------------------------------------------------------------------------
# stat resolution
# ---------------------------------------------------------------------------

# meraki (stat, field) -> how it lands in the sheet. Percent-natured stats
# arrive as percent points (attackSpeed.flat 50.0 == +50% AS). Income and
# regen stats are irrelevant to damage math and deliberately dropped.
ITEM_STAT_MAP = {
    ("abilityHaste", "flat"): "haste",
    ("abilityPower", "flat"): "ap_flat",
    ("armor", "flat"): "armor",
    ("armorPenetration", "percent"): "armor_pen_pct",
    ("attackDamage", "flat"): "ad_bonus",
    ("attackSpeed", "flat"): "bonus_as_pct",
    ("criticalStrikeChance", "percent"): "crit_chance",
    ("criticalStrikeDamage", "percent"): "crit_damage_bonus",
    ("healAndShieldPower", "flat"): "heal_shield_power",
    ("health", "flat"): "hp",
    ("lethality", "flat"): "lethality",
    ("lifesteal", "percent"): "lifesteal",
    ("magicPenetration", "flat"): "magic_pen_flat",
    ("magicPenetration", "percent"): "magic_pen_pct",
    ("magicResistance", "flat"): "mr",
    ("mana", "flat"): "mana",
    ("movespeed", "flat"): "ms_flat",
    ("movespeed", "percent"): "ms_pct",
    ("omnivamp", "percent"): "omnivamp",
    ("tenacity", "percent"): "tenacity",
}
IGNORED_ITEM_STATS = {("goldPer10", "flat"), ("healthRegen", "flat"),
                      ("healthRegen", "percent"), ("manaRegen", "percent")}


def champ_base(champ):
    """The champion base stats the sheet needs, as one flat dict for the
    engine: ddragon's numbers with meraki's attack-speed ratio riding along,
    the game's base crit damage (BASE_CRIT_DAMAGE), and the AD-growth
    fallback resolved. Ddragon 16.5.1 onward
    publishes attackdamageperlevel = 0 for every champion at once (a Data
    Dragon regression, not a game change; Riot's files keep the real growth,
    16.17: Vladimir 3, Kayle 2.5, Twitch 3), so for exactly that case the
    snapshot's riot.json (Riot's own file, see riot_base_stats) stands in,
    and meraki's per-level AD where a snapshot predates riot.json. Meraki
    lags patches (Twitch's 25.08 entry still says 3.1): re-check a champion
    against raw.communitydragon.org when the number matters."""
    dd = champ["dd"]["stats"]
    mk = (champ["mk"] or {}).get("stats", {})
    riot = champ.get("riot") or {}
    ad_growth = dd["attackdamageperlevel"]
    if ad_growth == 0:
        ad_growth = (riot.get("damagePerLevel")
                     or mk.get("attackDamage", {}).get("perLevel", 0.0) or 0.0)
    return dict(
        hp=dd["hp"], hp_per=dd["hpperlevel"], mp=dd["mp"], mp_per=dd["mpperlevel"],
        armor=dd["armor"], armor_per=dd["armorperlevel"],
        mr=dd["spellblock"], mr_per=dd["spellblockperlevel"],
        ad=dd["attackdamage"], ad_per=ad_growth,
        base_as=dd["attackspeed"], as_per=dd["attackspeedperlevel"],
        # ddragon doesn't ship the ratio; without meraki, ratio = base AS
        as_ratio=mk.get("attackSpeedRatio", {}).get("flat", dd["attackspeed"]),
        # items with criticalStrikeDamage add to it
        crit_damage_base=BASE_CRIT_DAMAGE,
        move_speed=dd["movespeed"], attack_range=dd["attackrange"])


def stat_pairs(item):
    """An item's mapped, nonzero stats as (sheet key, value), in the order
    the sheet folds them. Percent-natured stats arrive as percent points
    (attackSpeed.flat 50.0 == +50% AS). Warns about a stat ITEM_STAT_MAP
    doesn't know, so a meraki schema change can't slip past silently."""
    out = []
    for stat, fields in item["stats"].items():
        for field, val in fields.items():
            if not val:
                continue
            key = ITEM_STAT_MAP.get((stat, field))
            if key:
                out.append((key, val))
            elif (stat, field) not in IGNORED_ITEM_STATS:
                print(f"Warning: unmapped item stat {stat}.{field} on "
                      f"{item['name']}; update ITEM_STAT_MAP", file=sys.stderr)
    return out


def resolve_stats(champ, level, item_ids, pool, effects=None, kit=None):
    """Champion base stats at `level` plus `item_ids` -> final stat sheet.
    `kit` (the champion's encoding) supplies stat-converting passives, such as
    Vladimir's Crimson Pact; without it the sheet is items and levels only.

    The numbers come from the engine (lol/engine/src/sheet.rs: the in-game
    rules, the AP multipliers, the stat-granting passives that need the item
    totals, the Crimson Pact / Riftmaker closed form). Returns a flat dict;
    `uncovered` lists item passives that exist only as text and aren't part
    of the sheet (the combat engine's job, or genuinely out of scope) so
    callers can show what the numbers do NOT include.
    """
    effects = effects if effects is not None else load_item_effects()
    entries, names, gold, uncovered = [], [], 0, []
    for iid in item_ids:
        it = pool[iid]
        names.append(it["name"])
        gold += it["shop"]["prices"]["total"]
        fx = effects.get(iid, {})
        entries.append((stat_pairs(it), fx))
        covered = set(fx.get("covers", []))
        uncovered += [f"{p['name']} ({it['name']})" for p in it["passives"]
                      if p.get("name") and p["name"] not in covered]
    pact = (kit or {}).get("passive", {}).get("crimsonPact")
    sheet = lol_engine.resolve_sheet(champ_base(champ), level, entries, pact)
    # base (form-independent) range; the kit's passive may override it
    sheet["base_attack_range"] = champ["dd"]["stats"]["attackrange"]
    sheet.update(champion=champ["slug"], level=level, gold=gold, items=names,
                 uncovered=uncovered)
    return sheet


# ---------------------------------------------------------------------------
# combat engine: deterministic expected-value damage timeline
#
# The fight itself is lol/engine/src/fight.rs; the rotation of each encoded
# champion is a driver in lol/engine/src/drivers.rs. Approximations (all chosen
# to preserve build RANKING, not absolute DPS):
# - crit is expected value, no RNG anywhere
# - projectiles land instantly; the target never moves or acts
# - every ability cast has a flat 0.25s lockout that delays the next auto;
#   the ult a fight opens with holds it for the ult's own cast time instead
#   (a kit's R.castTimeS), and the clock runs from that press
# - a build fights every target twice, pressing the ult at the opening and
#   never pressing it, and is ranked on the two together (simulate_both)
# - an attack reset (Kayle E) lands its empowered attack after one windup
# - stacking buffs (Zeal, Seething, Terminus) never expire mid-fight
# - range-scaled amps (Hexoptics) assume every attack is made at max range
# ---------------------------------------------------------------------------

def skill_ranks(level, max_order=("Q", "E", "W")):
    """Standard leveling: R at 6/11/16, otherwise the next point goes to the
    first ability in max_order below rank 5 and the level's rank ceiling."""
    ranks = {"Q": 0, "W": 0, "E": 0, "R": 0}
    for lv in range(1, level + 1):
        if lv in (6, 11, 16):
            ranks["R"] += 1
            continue
        for ab in max_order:
            if ranks[ab] < min(5, (lv + 1) // 2):
                ranks[ab] += 1
                break
    return ranks


SINGLETON_FX = (
    "spellblade", "asStacking", "phantom", "kraken", "altPen", "magicCrit",
    "ultBurn", "navoriCdr", "flurry", "executePct", "giantSlayer",
    "stormsurge", "abilityManaProc", "abilityProcOnce", "armorShred",
    "mrShred", "abilityAmpStacking", "manaActive", "onUltCast",
    "ultAttackSteroid", "hitPairProc", "nthHitProc", "hypershot",
    "openerLethality", "firstAttackBonus", "firstAttackCritFloorEv",
    "attackAmp")


def merge_effects(item_ids, effects):
    """A build's item effects as one dict (the engine's fx.rs merges the same
    way for the enumeration): list-valued effects concatenate in item order;
    same-named unique passives (two Spellblade items) grant only one instance
    in game, so the first one wins."""
    fx = {"onhit": [], "onhitCurrentHp": [], "dmgAmps": [], "flatAmps": [],
          "burns": [], "activesOnce": [], "energized": []}
    fx.update({k: None for k in SINGLETON_FX})
    for iid in item_ids:
        e = effects.get(iid, {})
        fx["onhit"] += e.get("onhit", [])
        for src, dst in (("onhitCurrentHp", "onhitCurrentHp"),
                         ("dmgAmp", "dmgAmps"), ("flatAmp", "flatAmps"),
                         ("burn", "burns"), ("activeOnce", "activesOnce"),
                         ("energized", "energized")):
            if src in e:
                fx[dst].append(e[src])
        for k in SINGLETON_FX:
            if k in e and fx[k] is None:
                fx[k] = e[k]
    return fx


# the champions the engine has a driver for (lol/engine/src/drivers.rs)
KIT_DRIVERS = tuple(lol_engine.DRIVERS)
# drivers in lol/engine/src/generated/ (lol/codegen/driver.py writes them): a
# kit with one is ranked once a person has reviewed it (kit_champions)
GENERATED_DRIVERS = tuple(getattr(lol_engine, "GENERATED_DRIVERS", ()))


def simulate(sheet, kit, fx, level, ranks, target_hp, target_armor, target_mr,
             duration, use_ult=True, prestacked=False, target_bonus_hp=0.0,
             stop_after=INF, breakdown=True, _blend=True):
    """One fight vs a stat dummy, until it dies or `duration` runs out.
    Returns totals, DPS, time-to-kill (None if the dummy is still standing
    then), and a per-source damage breakdown (empty unless
    `breakdown`: the enumerator skips it and fills it in for the rows that
    place), or None if the clock passed `stop_after` with the dummy still
    standing (the enumerator stops fights whose outcome can no longer
    matter). `ttk_exp` blends an execute's deterministic-crit timeline with
    the one real crit would miss; `_blend=False` skips that second pass."""
    return lol_engine.simulate(sheet, kit, fx, level, ranks, target_hp,
                               target_armor, target_mr, duration, use_ult,
                               prestacked, target_bonus_hp, stop_after,
                               breakdown, _blend)


# ULT_UP is how often an ultimate is up when a fight starts, by its cooldown
# in seconds: (cooldown, share of fights), a straight line between two
# points and the last share past the end. Measured on 7.9k Master+ solo
# queue games (the lol-quant timelines, the four newest files of each of
# six platforms on 2026-12-01), 617k fights. A player's fights are the kills
# they take part in as killer, assist or victim; kills at most 15 s apart
# are one fight, which starts at its first. The ult is pressed at the first
# fight it is up for, and is down for its cooldown from that fight's start.
# The fights are 108 s apart on average, but they come more evenly than
# chance would space them: a cooldown that long is up for 59% of them, not
# half.
#   level       10    13    15    17    18
#    60 s      79%   78%   78%   76%   75%
#    80 s      70%   69%   69%   69%   69%
#   120 s      55%   54%   54%   55%   55%
#   160 s      46%   45%   45%   45%   45%
# The levels builds are fought at (ITEM_LEVELS) are within 6 points of each
# other at every cooldown, and within 2 from 80 s on, so one table serves
# every size. Calling kills up to 30 s apart one fight raises the shares by
# 5 to 9 points between 60 s and 160 s. It is the most an ult can be up:
# one burnt on a fight nobody died in, or held through one, is up for fewer
# of the fights that count.
ULT_UP = ((15, 1.0), (20, 0.96), (25, 0.93), (30, 0.91), (40, 0.86),
          (50, 0.82), (60, 0.78), (70, 0.73), (80, 0.69), (90, 0.65),
          (100, 0.61), (120, 0.55), (140, 0.49), (160, 0.45), (180, 0.41),
          (200, 0.38), (240, 0.34), (300, 0.28))


def simulate_both(sheet, kit, fx, level, ranks, target_hp, target_armor,
                  target_mr, duration, use_ult=True, prestacked=False,
                  target_bonus_hp=0.0, stop_after=INF, breakdown=True,
                  ult_up=ULT_UP):
    """A build's two fights vs a stat dummy and what they rank as together:
    `ult`, the ultimate pressed at the opening, where its cast time comes
    before anything else, and `no_ult`, never pressed (each as simulate
    returns one; `ult` is None without a rank in it, or with `use_ult`
    off). When the ult is up the build takes the better of the two
    (`ult_pressed`: pressing it wins), so an ult that only costs its cast
    time is not pressed. That counts for `ult_share` of fights, the share
    the ult is up for (`ult_up` at its cooldown after the build's haste),
    and the fight without it for the rest. The keys a ranking reads (`ttk`,
    `ttk_exp`, `ttk_eff`, `total`, `dps`, `hp_left`) are the pair's: kill
    times mix as a weighted geometric mean, damage as a plain one, and a
    build has to kill both ways to count as a kill. None if the pair's kill
    time is past `stop_after`, which bounds the pair and not either fight;
    a pair inside the bound may then come back without the fight the bound
    made moot (the enumerator only reads the pair's keys)."""
    return lol_engine.simulate_both(
        sheet, kit, fx, level, ranks, target_hp, target_armor, target_mr,
        duration, [tuple(p) for p in ult_up], use_ult, prestacked,
        target_bonus_hp, stop_after, breakdown)


# ---------------------------------------------------------------------------
# web API: the preset scenarios the dashboard shows
# ---------------------------------------------------------------------------

# A tier is one preset of level, budget and build size (a budget caps the
# build's gold and lets it leave slots empty). Its targets are simulated
# together: one enumeration pass scores every build against each of them,
# which fills the per-target cells and, at no extra cost, the tier's
# "overall" cell, which ranks every build on all of the targets at once (see
# overall_key). Five tiers ship, one per build size: the full build and the
# four smaller sizes below, each at the level and against the dummies of
# its size (ITEM_LEVELS, TARGET_STATS), which its overall cell weighs as
# players' damage is split between them (TARGET_WEIGHTS). A fight against a
# target is two, with the ultimate and without it (simulate_both, ULT_UP).
# targetBonusHp: the item/rune share of the dummy's HP (drives Giant Slayer)
# weight: the target's share of the tier's overall ranking
# duration: the fight's time limit, in seconds (FIGHT_LIMIT for every target)
# slots: the build's size, boots included (DEFAULT_SLOTS where a scenario
# doesn't say)
DEFAULT_SLOTS = 6  # boots and five items: the inventory as it comes
# A fight runs until the dummy dies. The limit only ends one that would not:
# a build still short of the kill after two minutes is listed as one that
# can't kill, below every build that does (rank_key).
FIGHT_LIMIT = 120
# What a build of each size fights at and against: one entry per number of
# finished items owned, boots aside, from none to five, the same for every
# role and champion. Both tables are measured on 121k Master+ solo queue
# games (the lol-quant timelines, patches 16.5 to 16.23), over the minutes a
# top, jungle, mid or bot player holds exactly that many items.
#
# ITEM_LEVELS is that player's level, averaged over the four roles:
#   items      0     1     2     3     4     5
#   top      5.6  11.8  14.9  17.0  18.6  19.7
#   jungle   4.3   9.5  12.7  15.1  16.8  17.8
#   mid      5.2  10.8  13.7  15.7  17.2  17.8
#   bot      4.3   9.0  11.7  13.8  15.4  16.8
# Top runs a level or two ahead of the number used (its role quest lifts
# the cap to 20) and bot as far behind; no patch group moved one by more
# than 0.1.
ITEM_LEVELS = (5, 10, 13, 15, 17, 18)
# TARGET_STATS is the enemies across from that player in those minutes,
# supports aside, by Riot's class for the enemy's champion: mages, marksmen
# and assassins are the squishy, fighters the bruiser and tanks the tank.
# Each entry is (health, armor, magic resistance, bonus health), the class
# average rounded to 50 health and 5 resistance; bonus health is what the
# enemy has above its champion's base at its level, which Giant Slayer
# reads. The enemies are about as far along as the player, though an item
# short by the time the player holds five.
TARGET_STATS = {
    "squishy": ((1050, 40, 35, 150), (1700, 65, 45, 250), (2100, 80, 50, 350),
                (2350, 95, 55, 400), (2550, 110, 60, 400), (2750, 125, 65, 450)),
    "bruiser": ((1150, 50, 40, 150), (1950, 85, 55, 450), (2500, 115, 65, 650),
                (2900, 135, 75, 750), (3150, 155, 85, 850), (3400, 175, 95, 950)),
    "tank": ((1350, 60, 45, 350), (2600, 125, 70, 1050), (3450, 175, 95, 1550),
             (4050, 215, 115, 1950), (4500, 245, 130, 2250), (5000, 275, 140, 2600)),
}


# TARGET_WEIGHTS is where that player's damage goes, and so what each target
# counts for in an overall ranking (overall_key), one set for every size: of
# the damage a top, jungle, mid or bot player dealt to enemies who then
# died, the share that landed on each class, supports aside, averaged over
# the four roles. The damage is what each kill's recap credits its attackers
# with, over 6.9M kills in 116k Master+ solo queue games (the lol-quant
# timelines, patches 15.24 to 16.23), counted at the number of items the
# attacker held. Squishy / bruiser / tank, in percent:
#   items        0         1         2         3         4         5
#   top      22/64/15  37/50/13  48/41/11  50/40/10  51/38/10  52/38/10
#   jungle   53/39/ 7  55/38/ 8  53/38/ 9  53/37/ 9  54/37/ 9  55/37/ 9
#   mid      67/28/ 5  61/32/ 7  55/37/ 9  54/37/ 9  55/36/ 9  56/36/ 8
#   bot      85/12/ 2  70/24/ 5  55/36/10  52/37/11  50/38/12  51/38/11
# The lanes pin early damage on the lane opponent; from two items on every
# role's split is about the same, 53/37/10 on average, and that is the set
# every size uses. It is close to the classes' share of picks (58/33/8):
# the tank takes a little more than its numbers. By the attacker's own
# class the tank's share runs from 8% (assassins) to 11% (marksmen) at two
# items or more, and neither half of the patch range moved a share by more
# than half a point. A recap holds about half of a player's damage to
# champions (53%); what lands on an enemy who gets away is split by victim
# nowhere in the timelines, so a tank that soaks damage and lives counts
# for nothing here.
TARGET_WEIGHTS = {"squishy": 0.53, "bruiser": 0.37, "tank": 0.10}


def target_at(target, items):
    """The stat dummy `target` as a build of `items` items meets it, and
    its `weight` among the three."""
    hp, armor, mr, bonus = TARGET_STATS[target][items]
    return dict(targetHp=hp, armor=armor, mr=mr, targetBonusHp=bonus,
                weight=TARGET_WEIGHTS[target])


def _tier(tier, items):
    """One build size's scenarios: a fight against each target at that
    size's level, then the overall cell. The full build leaves `slots` out
    and takes the inventory as it comes (DEFAULT_SLOTS)."""
    name = "Full build" if tier == "full" else f"{tier.capitalize()}-item build"
    size = {} if tier == "full" else {"slots": items + 1}
    out = {f"{tier}-{target}": dict(
        label=f"{name} vs {target}", tier=tier, target=target,
        level=ITEM_LEVELS[items], **target_at(target, items),
        duration=FIGHT_LIMIT, **size) for target in TARGET_STATS}
    out[f"{tier}-overall"] = dict(label=f"{name}: overall", tier=tier,
                                  overall=True, level=ITEM_LEVELS[items], **size)
    return out


# The full build first (the dashboard opens on the first scenario), then the
# smaller sizes, from boots and one item to boots and four.
# Nothing ranks a sixth item (the bot-lane role quest gives boots a slot of
# their own): few games get that far, and the item that fills the slot is
# bought for utility or survival, which a damage ranking can't weigh.
SIZED_TIERS = {"one": 1, "two": 2, "three": 3, "four": 4}  # items, boots aside
SCENARIOS = _tier("full", DEFAULT_SLOTS - 1)
for _name, _items in SIZED_TIERS.items():
    SCENARIOS.update(_tier(_name, _items))

def tier_scenarios(tier):
    """A tier's scenario keys in SCENARIOS order: its targets, then overall."""
    return [k for k, sc in SCENARIOS.items() if sc["tier"] == tier]


def tier_targets(tier):
    """The scenario keys a tier's builds are simulated against."""
    return [k for k in tier_scenarios(tier) if not SCENARIOS[k].get("overall")]


def tier_slots(tier):
    """The size of a tier's builds, boots included."""
    return SCENARIOS[tier_scenarios(tier)[0]].get("slots", DEFAULT_SLOTS)


def tiers():
    """Tier keys cheapest first: budget presets before full builds (they
    reject nearly every combination before simulating it), smaller builds
    before larger ones (each further item multiplies the combinations),
    shorter fight limits first."""
    def cost(tier):
        ts = tier_targets(tier)
        return (SCENARIOS[ts[0]].get("budget") is None, tier_slots(tier),
                sum(SCENARIOS[k]["duration"] for k in ts))
    return sorted(dict.fromkeys(sc["tier"] for sc in SCENARIOS.values()),
                  key=cost)


def kit_champions():
    """Every champion the dashboard ranks: slugs with a kit
    (lol/data/builds/kits/<slug>.json) and the rotation logic that drives it,
    hand-encoded (KIT_DRIVERS) or generated (GENERATED_DRIVERS). A generated
    kit ("generated": true) is ranked only once a person has reviewed it
    ("reviewed": true): the drafts lol/codegen/driver.py writes, and Jax, the
    reference kit it shows the model, stay off the dashboard until then."""
    slugs = []
    if os.path.isdir(KITS_DIR):
        for fn in sorted(os.listdir(KITS_DIR)):
            if not fn.endswith(".json"):
                continue
            with open(os.path.join(KITS_DIR, fn)) as f:
                kit = json.load(f)
            if "abilities" not in kit or (kit.get("generated") and not kit.get("reviewed")):
                continue
            slug = fn[:-5]
            if slug not in KIT_DRIVERS + GENERATED_DRIVERS:
                print(f"Warning: lol/data/builds/kits/{slug}.json has no engine driver; add "
                      f"one in lol/engine/src/drivers.rs to simulate it", file=sys.stderr)
                continue
            slugs.append(slug)
    return slugs


def champion_pool(kit, effects):
    """The enumeration pool for one champion: DEFAULT_POOL minus the items
    the kit can't use, such as mana-scaling items on a manaless champion (Tear
    stacks by spending mana, which Vladimir never does)."""
    return [i for i in DEFAULT_POOL
            if not (kit.get("manaless") and effects.get(i, {}).get("needsMana"))]


def api_builds_meta():
    patch, pool = load_items()
    effects = load_item_effects()
    champs = []
    for slug in kit_champions():
        kit = load_kit(slug)
        ids = champion_pool(kit, effects)
        name = kit.get("name", slug)
        dropped = [pool[i]["name"] for i in DEFAULT_POOL
                   if i not in ids and i in pool]
        # what the kit's rotation assumes, in the kit's own words, then the
        # flags the pool rules read
        notes = list(kit.get("notes", []))
        if kit.get("attack", {}).get("never"):
            notes.append(f"{name} never auto-attacks in this model, as played: "
                         "on-hit, crit, energized and spellblade passives never "
                         "fire, so those items rank on their raw stats alone.")
        champs.append({
            "slug": slug, "name": name, "kitPatch": kit.get("patch"),
            "pool": ids,
            "excluded": [f"{', '.join(dropped)}: need mana to stack or "
                         f"scale; {name} has none"] if dropped else [],
            "notes": notes,
        })

    def entry(iid):
        return {"id": iid, "name": pool[iid]["name"],
                "gold": pool[iid]["shop"]["prices"]["total"]}

    excluded = []
    if os.path.exists(ITEM_EFFECTS_FILE):
        with open(ITEM_EFFECTS_FILE) as f:
            excluded = sorted((json.load(f).get("excluded") or {}).values())
    # items gold alone can't buy (Feats of Strength boots, support quest
    # line) are excluded by the data itself, not by hand
    gated = load_gated_items()
    by_currency = {}
    for iid, cur in gated.items():
        if iid in pool:
            by_currency.setdefault(cur, []).append(pool[iid]["name"])
    for cur, names in sorted(by_currency.items()):
        excluded.append(f"{', '.join(sorted(names))}: needs {cur}, "
                        f"not buyable with gold alone")
    retired = sorted(pool[i]["name"] for i in load_retired_items() if i in pool)
    if retired:
        excluded.append(f"{', '.join(retired)}: pulled from the shop; "
                        f"ddragon still carries the data")
    return {
        "champions": champs,
        "scenarios": [{"key": k, **v} for k, v in SCENARIOS.items()],
        "pool": sorted((entry(i) for i in DEFAULT_POOL),
                       key=lambda e: e["name"]),
        "boots": [entry(i) for i in BOOTS],
        # icons and tooltips for every item a row can carry
        "items": item_catalog(patch, pool, effects, DEFAULT_POOL + BOOTS),
        "excluded": excluded,
        "itemsPatch": patch,
        "note": "Theoretical damage model: deterministic sim, expected-value "
                "crit, damage only. Runes are not modeled yet.",
    }


# ---------------------------------------------------------------------------
# scenario results: precomputed, never simulated on request
#
# A cell is one (champion, scenario) pair. Its result lives in .cache/builds/
# under a name that hashes every input it depends on, so a change to code or
# data simply makes the cell cold; nothing is ever served stale. The
# dashboard only READS cells (cached_scenario); warm() computes the cold ones,
# one at a time, cheapest first, and `cli.py serve` runs it in the background
# whenever something is cold.
# ---------------------------------------------------------------------------

SCENARIO_CACHE_DIR = os.path.join(BASE_DIR, ".cache", "builds")
CACHED_ROWS = 500  # rows kept per cell (all the enumerator keeps)


# The code is part of every cache key: a result is only valid for the code
# that produced it, this module's source and the engine's (lol_engine bakes
# a hash of lol/engine/src at build time). Hashed once at import, so a serve
# that keeps running after an edit still recognises the results matching the
# code it runs, and can report itself stale (source_stale) instead of chasing
# files it will never see.
def _code_hash(py_bytes, engine_hash):
    return hashlib.sha256(py_bytes + engine_hash.encode()).hexdigest()


with open(os.path.abspath(__file__), "rb") as _f:
    _PY_BYTES = _f.read()
SOURCE_HASH = _code_hash(_PY_BYTES, lol_engine.SOURCE_HASH)
# What a cell's key holds of the code. A machine-written driver
# (lol/engine/src/generated/<slug>.rs) only ever runs for its own champion, so
# a cell keys on this module and the engine's CORE (everything but that
# directory; lol/engine/build.rs stamps it) plus, for a generated champion, its
# own driver: writing or rewriting one driver leaves every other champion's
# cells warm. SOURCE_HASH, the hash of everything, still answers "is the
# running code what is on disk".
CORE_HASH = _code_hash(_PY_BYTES, getattr(lol_engine, "CORE_HASH", lol_engine.SOURCE_HASH))
GENERATED_HASHES = dict(getattr(lol_engine, "GENERATED_HASHES", {}))


def champion_code_hash(slug):
    driver = GENERATED_HASHES.get(slug)
    if driver is None:
        return CORE_HASH
    return hashlib.sha256((CORE_HASH + driver).encode()).hexdigest()


def engine_source_hash():
    """The hash lol/engine/build.rs stamps into the module, recomputed from the
    sources on disk: Cargo.toml and every file under src/, sorted, each as
    its path, a NUL, its length and its bytes."""
    root = ENGINE_DIR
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


def source_stale():
    """Whether the code on disk differs from what this process runs: builds.py
    edited, or lol/engine/ edited without a rebuild (web/ops/build-engine.sh)."""
    with open(os.path.abspath(__file__), "rb") as f:
        return _code_hash(f.read(), engine_source_hash()) != SOURCE_HASH


def cells():
    """Every (champion slug, scenario key) the dashboard shows, in warm
    order: tier by tier, cheapest first (a budget preset would reject nearly
    every combination before simulating it). A tier's cells are computed
    together (its targets share one enumeration pass), so one champion's
    cells of a tier sit side by side. The full-build tier ranks ~130M
    builds against each of its targets (three to five fights per item
    combination and target: boots that fight alike share one, and most
    fights stop early once the build can't place); the tiers of one to
    four items 8M at most, in seconds."""
    champs = kit_champions()
    return [(slug, key) for tier in tiers() for slug in champs
            for key in tier_scenarios(tier)]


def cell_paths():
    """{(slug, key): cache path} for every cell. The path's hash covers every
    input a result depends on: this module's code, the whole tier (its cells
    come from one pass, and the overall cell depends on every target), the
    pool constants, the loaded item and champion data (content, not just
    patch labels, since the daily refresh rewrites a patch's snapshot in
    place), the kit encoding, the hand-curated item passives, and the
    item-bin rules that decide which builds are legal."""
    stamp = _paths_stamp()
    if _PATHS_MEMO.get("stamp") == stamp:
        return dict(_PATHS_MEMO["paths"])
    patch, pool = load_items()
    base = hashlib.sha256()
    for path in (ITEM_EFFECTS_FILE, groups_path()):
        if path and os.path.exists(path):
            with open(path, "rb") as f:
                base.update(f.read())
    base.update(json.dumps([patch, DEFAULT_POOL, BOOTS, pool],
                           sort_keys=True).encode())
    paths = {}
    for slug in kit_champions():
        h_champ = base.copy()
        h_champ.update(champion_code_hash(slug).encode())
        with open(os.path.join(KITS_DIR, f"{slug}.json"), "rb") as f:
            h_champ.update(f.read())
        h_champ.update(json.dumps(load_champion(slug), sort_keys=True).encode())
        for tier in tiers():
            keys = tier_scenarios(tier)
            h = h_champ.copy()
            h.update(json.dumps([[k, SCENARIOS[k]] for k in keys],
                                sort_keys=True).encode())
            for key in keys:
                paths[(slug, key)] = os.path.join(
                    SCENARIO_CACHE_DIR,
                    f"{slug}-{key}-{h.hexdigest()[:16]}.json")
    _PATHS_MEMO.update(stamp=stamp, paths=dict(paths))
    return paths


# cell_paths() reads every kit and champion snapshot: a second or more with
# the whole roster, and the dashboard asks on every status poll. Its answer
# only changes when one of the files it reads does, so it is kept until their
# names, sizes or modification times move.
_PATHS_MEMO = {}


def _paths_stamp():
    # what the answer is computed from besides files: the code handles, where
    # the cells live, the scenarios and the pools
    settings = json.dumps([CORE_HASH, sorted(GENERATED_HASHES.items()), SCENARIO_CACHE_DIR,
                           SCENARIOS, DEFAULT_POOL, BOOTS,
                           KIT_DRIVERS, GENERATED_DRIVERS],
                          sort_keys=True,
                          default=str)
    watched = [ITEM_EFFECTS_FILE, groups_path() or ""]
    for root in (BUILDS_DATA_DIR, KITS_DIR, items.ITEMS_DATA_DIR):
        if os.path.isdir(root):
            watched += [os.path.join(root, n) for n in sorted(os.listdir(root))]
    if os.path.isdir(CHAMPIONS_DIR):
        for patch in sorted(os.listdir(CHAMPIONS_DIR)):
            pdir = os.path.join(CHAMPIONS_DIR, patch)
            for slug in sorted(os.listdir(pdir)):
                cdir = os.path.join(pdir, slug)
                watched += [os.path.join(cdir, n) for n in sorted(os.listdir(cdir))]
    if os.path.isdir(items.ITEMS_DATA_DIR):  # the item snapshots, a few files a patch
        for patch in sorted(os.listdir(items.ITEMS_DATA_DIR)):
            pdir = os.path.join(items.ITEMS_DATA_DIR, patch)
            if os.path.isdir(pdir):
                watched += [os.path.join(pdir, n) for n in sorted(os.listdir(pdir))]
    out = []
    for path in watched:
        try:
            st = os.stat(path)
            out.append((path, st.st_mtime_ns, st.st_size))
        except OSError:
            out.append((path, 0, 0))
    return settings, tuple(out)


def cell_ready():
    """{"slug/key": computed?} for every cell: the dashboard's status."""
    return {f"{slug}/{key}": os.path.exists(path)
            for (slug, key), path in cell_paths().items()}


def cached_scenario(slug, key, paths=None):
    """A cell's precomputed payload, or None if it isn't computed for the
    current code and data. Never computes: that is warm()'s job."""
    paths = paths if paths is not None else cell_paths()
    if (slug, key) not in paths:
        raise ValueError(f"unknown champion or scenario '{slug}/{key}'")
    path = paths[(slug, key)]
    if not os.path.exists(path):
        return None
    with open(path) as f:
        return json.load(f)


def kill_time(r, duration):
    """The expected kill time of one fight, or of the two a build has
    against a target (simulate_both), extended past the time limit for a
    dummy still standing then: the time the average DPS would have needed.
    None if the build dealt no damage at all."""
    if r["ttk"] is not None:
        return r["ttk_exp"]
    return duration + r["hp_left"] / r["dps"] if r["dps"] > 0 else None


def fight_dps(r):
    """One fight's damage per second over its kill time. The engine's `dps`
    is over the fight it ran, which an execute ends sooner than the expected
    time the build is ranked and reported at (`ttk_exp`). A fight the limit
    ended keeps the engine's figure, over the whole limit."""
    return r["total"] / r["ttk_exp"] if r["ttk_exp"] else r["dps"]


def rank_key(r):
    """Sort key of one fight, best first. Rank on the EXPECTED kill time
    (real time, plus the charge-back for an execute that deterministic crit
    guarantees but real crit would not). The interpolated time breaks ties
    inside an attack tick, ordering builds that land on the same attack by
    damage to spare. Builds that never kill come last, most damage first."""
    return ((0, r["ttk_exp"], r["ttk_eff"]) if r["ttk"] is not None
            else (1, INF, -r["total"]))


def geo_mean(xs, weights=None):
    """exp(mean(log x)), floored at 1e-9, each x counted `weights` times
    over (once without them): the engine's, so the workers' ranking keys
    and the parent's are the same bits (its fsum is a port of math.fsum)."""
    return lol_engine.geo_mean(list(xs),
                               None if weights is None else list(weights))


def target_weights(targets):
    """What each of `targets` ({key: scenario-shaped dict}) counts for in
    the mean across them, in their order: its `weight`, 1 where a caller
    ranks its targets level."""
    return [t.get("weight", 1.0) for t in targets.values()]


def overall_key(rs, targets):
    """Sort key across every target of a tier, best first: builds that kill
    all of them come before builds that leave one standing; within that, the
    weighted geometric mean of the kill times (kill_time, so a fight the
    limit ended counts as the time it would have needed). A geometric mean
    reads every target in percentage terms, so the tank's longer fight
    counts for no more than the squishy's short one, and each target's
    weight (target_weights: TARGET_WEIGHTS on the tab) is how much of a
    player's damage lands on that kind of enemy: with the squishy at 53% and
    the tank at 10%, a percent on the squishy counts for about five on the
    tank. Ranking by it is the same as ranking by the weighted mean regret
    against each target's own best build, so no per-target optimum is
    needed to compute it. The interpolated times break ties the same way, so
    builds landing on the same attack tick everywhere are ordered by damage
    to spare."""
    unkilled = sum(rs[k]["ttk"] is None for k in targets)
    times = [kill_time(rs[k], targets[k]["duration"]) for k in targets]
    if None in times:
        return (unkilled, INF, INF)
    effs = [rs[k]["ttk_eff"] if rs[k]["ttk"] is not None else t
            for k, t in zip(targets, times)]
    weights = target_weights(targets)
    return (unkilled, geo_mean(times, weights), geo_mean(effs, weights))


def _one_fight(r):
    """One fight's numbers as a row keeps them: `ttkExp` is its kill time
    (None: the target outlived the fight) and `dps` the damage over it."""
    return {
        "ttkExp": round(r["ttk_exp"], 2) if r["ttk_exp"] is not None else None,
        "dps": round(fight_dps(r)), "total": round(r["total"]),
        "attacks": r["attacks"],
        "breakdown": {k: round(v) for k, v in r["breakdown"].items()},
    }


def _fight_row(r, duration, best):
    """A build's fights against one target (simulate_both) for a row's `vs`
    map. `ttkExp` is the kill time the two rank as together, the only one a
    cell keeps (None: the target outlived a fight), and `dps` the damage
    over it. `loss` is the kill time as a multiple of the target's best
    build's (1.0 = as good as it gets). `noUlt` and `ult` are the two fights
    (`ult` None: no ultimate yet), `ultShare` the share of fights the
    ultimate is up for and `ultPressed` whether pressing it then beats
    holding it."""
    kt = kill_time(r, duration)
    return {
        "ttkExp": round(r["ttk_exp"], 2) if r["ttk_exp"] is not None else None,
        "killTime": round(kt, 2) if kt is not None else None,
        "loss": round(kt / best, 4) if kt is not None and best else None,
        "dps": round(fight_dps(r)), "total": round(r["total"]),
        "ultShare": round(r["ult_share"], 2), "ultPressed": r["ult_pressed"],
        "noUlt": _one_fight(r["no_ult"]),
        "ult": _one_fight(r["ult"]) if r["ult"] else None,
    }


# ---------------------------------------------------------------------------
# suggested buy order, for the top rows of each cell
# ---------------------------------------------------------------------------

BUY_ORDER_ROWS = 10  # rows per cell that get one; the rest keep pool order
# Owning k of a build's items (boots are bought early, so every stage has
# them), the champion fights what a build of k items fights on the tab: at
# ITEM_LEVELS[k], against its targets as TARGET_STATS has them at k items.
# Seraph's and Muramana count as fully stacked, and those stacks come from a
# Tear bought early that needs about an item's time to fill: neither is ever
# the first item completed. (Rod of Ages stacks only once completed, so
# items with stackedStats go first instead.)
BUY_NOT_FIRST = (3040, 3042)


def stage_target(sc, items):
    """Target scenario `sc` as that enemy stands while the attacker owns
    `items` items: the measured dummy of that size. A stage no earlier than
    the scenario itself, or a target that is not one of the measured
    classes, keeps the scenario's own."""
    if sc.get("target") in TARGET_STATS and ITEM_LEVELS[items] < sc["level"]:
        return dict(target_at(sc["target"], items), duration=sc["duration"])
    return dict({k: sc.get(k, 0.0) for k in ("targetHp", "armor", "mr",
                                             "targetBonusHp", "duration")},
                weight=sc.get("weight", 1.0))


def stage_times(champ, kit, pool, effects, ids, targets):
    """{owned items (frozenset): {target key: kill time}} for each partial
    build on the way to `ids` (boots first, owned throughout), fought at
    its stage's level against that stage's targets. Kill times are the
    ranking's (kill_time: None when nothing is dealt)."""
    boots, items = ids[0], ids[1:]
    top = min(sc["level"] for sc in targets.values())
    out = {}
    for k in range(len(items)):
        level = min(ITEM_LEVELS[k], top)
        ranks = skill_ranks(level, kit_max_order(kit))
        stage = {key: stage_target(sc, k) for key, sc in targets.items()}
        for owned in itertools.combinations(items, k):
            build = [boots, *owned]
            sheet = resolve_stats(champ, level, build, pool, effects, kit=kit)
            fx = merge_effects(build, effects)
            out[frozenset(owned)] = {
                key: kill_time(simulate_both(sheet, kit, fx, level, ranks,
                                             t["targetHp"], t["armor"], t["mr"],
                                             t["duration"],
                                             target_bonus_hp=t["targetBonusHp"],
                                             breakdown=False), t["duration"])
                for key, t in stage.items()}
    return out


def buy_order(items, times, cost, first=(), not_first=()):
    """The order to buy `items` in: of the orders that start with the ones
    in `first` and don't start with one in `not_first`, the one whose
    partial builds kill fastest along the way, each stage's kill time
    weighted by the gold of the item bought next, which is how long that
    stage lasts. `times` maps each owned subset to its stage's kill time
    (None: no damage). Five items have 120 orders, and every one is scored;
    ties keep pool order."""
    lead = [i for i in items if i in first]
    rest = [i for i in items if i not in first]
    orders = [a + b for a in itertools.permutations(lead)
              for b in itertools.permutations(rest)]
    allowed = [o for o in orders if not o or o[0] not in not_first] or orders

    def score(order):
        total = 0.0
        for k, i in enumerate(order):
            t = times[frozenset(order[:k])]
            total += INF if t is None else t * cost[i]
        return total
    return min(allowed, key=score)


def cached_builds(slug, pool):
    """Every build on the champion's cached cells, whatever code and data
    they were computed for, as id lists: the seeds of the next pass.
    Yesterday's winners are still good builds, and scoring them first
    gives the enumerator tight pruning bounds from the outset."""
    by_name = {it["name"]: i for i, it in pool.items()}
    seen, out = set(), []
    for path in sorted(glob.glob(os.path.join(SCENARIO_CACHE_DIR,
                                              f"{slug}-*.json"))):
        try:
            with open(path) as f:
                rows = json.load(f).get("rows", [])
        except (OSError, ValueError):
            continue
        for row in rows:
            ids = [by_name.get(name) for name in row.get("items", [])]
            if None in ids or tuple(ids) in seen:
                continue
            seen.add(tuple(ids))
            out.append(ids)
    return out


def compute_tier(slug, tier, paths, log=None):
    """Simulate one champion's tier (every build against each of its
    targets, in one pass) and write every cell of the tier to its path in
    `paths` (cell_paths()): through a temp file and rename, so a killed run
    can never leave a truncated file, then retiring the cell's older
    generations. Returns {key: payload}. Every row carries the build's
    fights against every target of the tier under `vs` (_fight_row: the two
    of each, with the ultimate and without it, and what they rank as);
    per-target cells also keep their own target's ranking numbers flat, and
    the overall cell adds `mean` (the weighted geometric mean it is ranked
    by) and `kills`."""
    import time
    t0 = time.time()
    keys = tier_scenarios(tier)
    targets = {k: SCENARIOS[k] for k in tier_targets(tier)}
    overall = next((k for k in keys if SCENARIOS[k].get("overall")), None)
    level, budget = SCENARIOS[keys[0]]["level"], SCENARIOS[keys[0]].get("budget")
    champ = load_champion(slug)
    patch, pool = load_items()
    effects = load_item_effects()
    kit = load_kit(slug)
    ranks = skill_ranks(level, kit_max_order(kit))
    lists, count = enumerate_builds(
        champ, pool, effects, kit, level, ranks, targets, budget=budget,
        slots=tier_slots(tier), candidates=champion_pool(kit, effects),
        overall=overall, seeds=cached_builds(slug, pool), log=log, patch=patch)
    secs = round(time.time() - t0, 1)
    # each target's best kill time, for the loss column: the top of the
    # target's own list is its fastest kill whenever anything kills at all
    best = {}
    for k, t in targets.items():
        times = [kill_time(rs[k], t["duration"])
                 for lst in lists.values() for _, _, rs in lst]
        times = [x for x in times if x is not None]
        best[k] = min(times) if times else None
    target_meta = [{"key": k, **t} for k, t in targets.items()]
    when = datetime.now(timezone.utc).isoformat(timespec="seconds")
    # the top rows' buy orders; a build topping several cells is fought once
    stages = {}

    def buy_names(ids, key):
        if tuple(ids) not in stages:
            stages[tuple(ids)] = stage_times(champ, kit, pool, effects, ids,
                                             targets)
        overall_cell = SCENARIOS[key].get("overall")
        weights = target_weights(targets)
        times = {owned: ((None if None in ts.values()
                          else geo_mean(list(ts.values()), weights))
                         if overall_cell else ts[key])
                 for owned, ts in stages[tuple(ids)].items()}
        items_ = ids[1:]
        order = buy_order(
            items_, times, {i: pool[i]["shop"]["prices"]["total"] for i in items_},
            first={i for i in items_ if effects.get(i, {}).get("stackedStats")},
            not_first=BUY_NOT_FIRST)
        return [pool[i]["name"] for i in order]

    outs = {}
    for key in keys:
        sc = SCENARIOS[key]
        rows = []
        for n, (ids, sheet, rs) in enumerate(lists[key][:CACHED_ROWS], 1):
            row = {"rank": n, "items": [pool[i]["name"] for i in ids],
                   "gold": sheet["gold"],
                   "ap": round(sheet["ap"]), "ad": round(sheet["ad"]),
                   "attackSpeed": round(sheet["attack_speed"], 2),
                   "vs": {t["target"]: _fight_row(rs[k], t["duration"], best[k])
                          for k, t in targets.items()}}
            if sc.get("overall"):
                times = [kill_time(rs[k], t["duration"])
                         for k, t in targets.items()]
                row["kills"] = sum(rs[k]["ttk"] is not None for k in targets)
                weights = target_weights(targets)
                row["mean"] = (round(geo_mean(times, weights), 2)
                               if None not in times else None)
            else:
                r = rs[key]
                row.update({
                    "ttkExp": (round(r["ttk_exp"], 2)
                               if r["ttk_exp"] is not None else None),
                    "ttkEff": (round(r["ttk_eff"], 3)
                               if r["ttk_eff"] is not None else None),
                    "dps": round(fight_dps(r)), "total": round(r["total"]),
                })
            if n <= BUY_ORDER_ROWS:
                row["buyOrder"] = buy_names(ids, key)
            rows.append(row)
        outs[key] = {
            "champion": slug, "championName": kit.get("name", slug),
            "scenario": {"key": key, **sc, "targets": target_meta},
            "itemsPatch": patch, "championPatch": champ["meta"]["patch"],
            "kitPatch": kit.get("patch"), "buildsEvaluated": count,
            "ranks": ranks, "rows": rows,
            "computedAt": when, "computeSeconds": secs}
    os.makedirs(SCENARIO_CACHE_DIR, exist_ok=True)
    for key, out in outs.items():
        path = paths[(slug, key)]
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(out, f, separators=(",", ":"))
        os.replace(tmp, path)
        for old in glob.glob(os.path.join(SCENARIO_CACHE_DIR,
                                          f"{slug}-{key}-*.json")):
            if old != path:
                os.remove(old)
    return outs


def compute_scenario(slug, key, paths):
    """One cell's payload, computing its whole tier, since a tier's cells
    come from one pass; the siblings are written too. See compute_tier."""
    return compute_tier(slug, SCENARIOS[key]["tier"], paths)[key]


def warm_lock():
    """Take the cache-wide warm lock, or return None if another process holds
    it. One warmer at a time: a single 15-worker pool already saturates the
    machine, and two would do the same work twice for the same files."""
    import fcntl
    os.makedirs(SCENARIO_CACHE_DIR, exist_ok=True)
    f = open(os.path.join(SCENARIO_CACHE_DIR, "lock"), "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def warm_running():
    """Whether some process currently holds the warm lock."""
    lock = warm_lock()
    if lock is None:
        return True
    lock.close()
    return False


def _say(line):
    print(line, flush=True)


def warm(log=_say):
    """Compute every cold cell, cheapest first, a tier at a time, since a
    tier's cells come from one pass. Returns how many cells were computed,
    or None if another warmer holds the lock. Results are keyed to the code
    this process runs (SOURCE_HASH), so an edit to builds.py mid-run doesn't
    disturb it: a serve running that same code keeps a complete matrix, and
    the next serve recomputes under the new hash."""
    import signal
    lock = warm_lock()
    if lock is None:
        return None
    # SIGTERM (pkill, a serve shutting down) would otherwise end the process
    # without unwinding the `with Pool` block, orphaning the workers mid-run.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        for tmp in glob.glob(os.path.join(SCENARIO_CACHE_DIR, "*.tmp")):
            os.remove(tmp)
        paths = cell_paths()
        # cells of a scenario or champion that no longer exists would linger
        # forever (nothing recomputes them); older generations of live cells
        # are left to compute_tier, so a serve on older code keeps serving
        # them until their replacement lands
        for path in glob.glob(os.path.join(SCENARIO_CACHE_DIR, "*.json")):
            m = re.fullmatch(r"([a-z0-9]+)-(.+)-[0-9a-f]{16}\.json",
                             os.path.basename(path))
            if m and (m.group(1), m.group(2)) not in paths:
                os.remove(path)
        champs = kit_champions()
        cold = [(slug, tier) for tier in tiers() for slug in champs
                if any(not os.path.exists(paths[(slug, k)])
                       for k in tier_scenarios(tier))]
        done = 0
        for n, (slug, tier) in enumerate(cold, 1):
            keys = tier_scenarios(tier)
            log(f"[{n}/{len(cold)}] {slug}/{tier} ({', '.join(keys)}) …")
            try:
                outs = compute_tier(slug, tier, paths, log=log)
            except Exception as e:
                if slug not in GENERATED_HASHES:
                    raise
                # a machine-written driver that errors in the enumeration: the
                # cell records it (the page shows it) instead of staying cold,
                # which would respawn this warm for ever
                log(f"  FAILED: {type(e).__name__}: {e}")
                for key in keys:
                    tmp = paths[(slug, key)] + ".tmp"
                    with open(tmp, "w") as f:
                        json.dump({"champion": slug, "scenario": key, "rows": [],
                                   "error": f"{type(e).__name__}: {e}"[:600]}, f)
                    os.replace(tmp, paths[(slug, key)])
                done += len(keys)
                continue
            first = outs[keys[0]]
            log(f"  {first['buildsEvaluated']:,} builds in "
                f"{first['computeSeconds']}s")
            done += len(outs)
        return done
    finally:
        lock.close()


def cmd_warm(args):
    n = warm()
    if n is None:
        print("Another warm is already running (it holds .cache/builds/lock).")
    elif n == 0:
        print("Nothing to do: every scenario is computed for the current "
              "code and data.")
    else:
        print(f"Computed {n} scenario(s).")


# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------

def riot_base_stats(patch, cid):
    """A champion's base stats as Riot's own game files have them: the
    CharacterRecords/Root entry of the character bin CommunityDragon publishes
    per patch, the one source that kept AD growth after ddragon 16.5.1
    started publishing 0 for everyone, and current where meraki lags. Values
    are the bin's 32-bit floats rounded to six places (1.100000023841858 is
    1.1); the attack cast offset (30% + it is the windup share) rides along
    for the kit encoder."""
    name = cid.lower()
    url = RIOT_CHAMP_BIN.format(patch=patch, name=name)
    doc = items.fetch_json(url)
    root = next((v for k, v in doc.items()
                 if k.endswith("/CharacterRecords/Root")), None)
    if root is None:
        raise ValueError("no CharacterRecords/Root entry in the character bin")
    out = {"source": url}
    for field, key in RIOT_BASE_STATS.items():
        v = root.get(field)
        if isinstance(v, dict) and "baseValue" in v:
            out[key] = round(v["baseValue"], 6)
    offset = root.get("basicAttack", {}).get("mAttackDelayCastOffsetPercent")
    if offset is not None:
        out["attackDelayCastOffsetPercent"] = round(offset, 6)
    return out


def cmd_fetch_champion(args):
    versions = items.fetch_json(items.DDRAGON_VERSIONS)
    version = (items.resolve_version(versions, args.version)
               if args.version else versions[0])
    patch = items.short_patch(version)
    slug = norm_name(args.name)

    out_dir = os.path.join(CHAMPIONS_DIR, patch, slug)
    meta_path = os.path.join(out_dir, "meta.json")
    if os.path.exists(meta_path) and not args.force:
        with open(meta_path) as f:
            meta = json.load(f)
        print(f"lol/data/builds/champions/{patch}/{slug} already fetched "
              f"({meta['fetchedAt']}). Use --force to refresh.")
        return

    index = items.fetch_json(DDRAGON_CHAMP_INDEX.format(version=version))["data"]
    by_key = {}
    for cid, c in index.items():
        by_key[cid.lower()] = cid          # MonkeyKing
        by_key[norm_name(c["name"])] = cid  # wukong
    cid = by_key.get(slug)
    if not cid:
        sys.exit(f"No champion matches '{args.name}' in ddragon {version}.")

    dd = items.fetch_json(DDRAGON_CHAMP.format(version=version, cid=cid))["data"][cid]
    mk, mk_note = None, None
    try:
        mk = items.fetch_json(MERAKI_CHAMP.format(cid=cid))
    except Exception as e:
        mk_note = f"meraki fetch failed: {e} (stat sheets fall back to base AS as ratio)"
        print(f"Warning: {mk_note}")
    riot, riot_note = None, None
    try:
        riot = riot_base_stats(patch, cid)
    except Exception as e:
        riot_note = (f"Riot character file fetch failed: {e} (AD growth falls back "
                     f"to meraki where ddragon publishes 0)")
        print(f"Warning: {riot_note}")

    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "ddragon.json"), "w") as f:
        json.dump(dd, f, separators=(",", ":"))
    if mk:
        with open(os.path.join(out_dir, "meraki.json"), "w") as f:
            json.dump(mk, f, separators=(",", ":"))
    if riot:
        with open(os.path.join(out_dir, "riot.json"), "w") as f:
            json.dump(riot, f, indent=2)
    meta = {
        "slug": slug, "championId": cid, "patch": patch,
        "ddragonVersion": version,
        "fetchedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "merakiPatchLastChanged": mk.get("patchLastChanged") if mk else None,
        "riotSource": riot["source"] if riot else None,
    }
    notes = [n for n in (mk_note, riot_note) if n]
    if notes:
        meta["note"] = "; ".join(notes)
    with open(meta_path, "w") as f:
        json.dump(meta, f, indent=2)

    print(f"lol/data/builds/champions/{patch}/{slug}: ddragon {version}"
          + (f", meraki (last changed {meta['merakiPatchLastChanged']})" if mk else "")
          + (", Riot character file" if riot else ""))
    if mk and mk.get("patchLastChanged") != patch:
        print(f"  Note: meraki's champion data is from patch "
              f"{mk['patchLastChanged']}; ddragon is used for base stats, "
              f"meraki only for AS ratio / windup / ability text.")
    print("Commit lol/data/builds/ to archive this snapshot.")


def cmd_stats(args):
    slug = norm_name(args.name)
    champ = load_champion(slug, args.patch)
    patch, pool = load_items(args.patch)
    idx = item_index(pool)
    ids = [resolve_item(pool, idx, t) for t in args.items]
    s = resolve_stats(champ, args.level, ids, pool, kit=load_kit(slug, required=False))

    print(f"{champ['dd']['name']}: level {s['level']}, items patch {patch} "
          f"(champion: {champ['meta']['patch']})")
    if s["items"]:
        print(f"Items ({s['gold']}g): {', '.join(s['items'])}")
    print()
    rows = [
        ("Attack damage", f"{s['ad']:.1f}",
         f"{s['ad_base']:.1f} base + {s['ad_bonus']:.0f} item"),
        ("Ability power", f"{s['ap']:.1f}",
         f"{s['ap_flat']:.0f} flat x {s['ap_mult']:.2f}" if s["ap_mult"] > 1 else ""),
        ("Attack speed", f"{s['attack_speed']:.3f}",
         f"{s['base_as']:.3f} + {s['as_ratio']:.3f} ratio x "
         f"{s['bonus_as_pct']:.1f}% bonus (cap {AS_CAP})"),
        ("Crit", f"{s['crit_chance']:.0f}%", f"{s['crit_damage']:.0f}% damage"),
        ("Ability haste", f"{s['haste']:.0f}",
         f"cooldowns x {s['cd_mult']:.3f}"),
        ("Magic pen", f"{s['magic_pen_flat']:.0f} | {s['magic_pen_pct']:.0f}%",
         "flat | percent"),
        ("Armor pen", f"{s['lethality']:.0f} | {s['armor_pen_pct']:.0f}%",
         "lethality | percent"),
        ("Health", f"{s['hp']:.0f}", ""),
        ("Mana", f"{s['mana']:.0f}", ""),
        ("Armor / MR", f"{s['armor']:.1f} / {s['mr']:.1f}", ""),
        ("Move speed", f"{s['move_speed']:.0f}", ""),
        ("Vamp", f"{s['lifesteal']:.0f}% LS / {s['omnivamp']:.0f}% omni", ""),
    ]
    for label, val, note in rows:
        print(f"  {label:<14} {val:>16}  {note}")
    if s["uncovered"]:
        print("\nNot in these numbers (combat-engine territory):")
        for u in s["uncovered"]:
            print(f"  - {u}")


def sim_setup(args):
    """Shared by sim and optimize: champion, pool, sheet, kit, fx."""
    slug = norm_name(args.name)
    champ = load_champion(slug, args.patch)
    patch, pool = load_items(args.patch)
    idx = item_index(pool)
    ids = [resolve_item(pool, idx, t) for t in args.items]
    groups, caps = load_exclusive_groups(args.patch)
    by_group = {}
    for i in ids:
        for g in groups.get(i, ()):
            by_group.setdefault(g, []).append(pool[i]["name"])
    for g, members in by_group.items():
        cap = caps.get(g, 99)
        if len(members) > cap:
            print(f"Warning: {' + '.join(members)}: the game limits you to "
                  f"{cap} {group_name(g)} item(s); this build is not buyable.",
                  file=sys.stderr)
    effects = load_item_effects()
    kit = load_kit(slug)
    sheet = resolve_stats(champ, args.level, ids, pool, effects, kit=kit)
    return champ, patch, pool, ids, effects, sheet, kit


def _print_fight(r, duration):
    """One fight, as `sim` and `optimize` print it."""
    dead = f"target dies at {r['ttk_exp']:.2f}s" if r["ttk_exp"] is not None else \
           f"can't kill in {duration:g}s: {r['hp_left']:.0f} hp left"
    print(f"  {r['total']:.0f} damage, {fight_dps(r):.0f} DPS ({dead})")
    print(f"  {r['attacks']} attacks"
          + (f", {r['phantom_hits']} phantom hits" if r["phantom_hits"] else ""))
    print()
    for src, dmg in r["breakdown"].items():
        bar = "#" * int(round(dmg / r["total"] * 40))
        print(f"  {src:<12} {dmg:>8.0f}  {dmg / r['total'] * 100:>5.1f}%  {bar}")


def _print_fights(r, duration):
    """A build's fights against one target (simulate_both): what the two
    rank as, then each. A build without an ultimate has only the one."""
    if r["ult"] is None:
        _print_fight(r["no_ult"], duration)
        return
    ranked = (f"Ranked at {r['ttk_exp']:.2f}s" if r["ttk_exp"] is not None
              else f"Ranked as unable to kill in {duration:g}s")
    press = ("pressing it is the better fight" if r["ult_pressed"]
             else "pressing it is no better, so it is held")
    print(f"{ranked}: R is up for {r['ult_share'] * 100:.0f}% of fights, and {press}.")
    for label, fight in (("R pressed at the opening", r["ult"]),
                         ("R not pressed", r["no_ult"])):
        print(f"\n{label}:")
        _print_fight(fight, duration)


def cmd_sim(args):
    champ, patch, pool, ids, effects, sheet, kit = sim_setup(args)
    ranks = skill_ranks(args.level, kit_max_order(kit, args.max_order))
    fx = merge_effects(ids, effects)
    r = simulate_both(sheet, kit, fx, args.level, ranks,
                      args.target_hp, args.armor, args.mr, args.duration,
                      use_ult=not args.no_ult, prestacked=args.prestacked,
                      target_bonus_hp=args.target_bonus_hp)

    print(f"{champ['dd']['name']} lvl {args.level} "
          f"(Q{ranks['Q']} W{ranks['W']} E{ranks['E']} R{ranks['R']}): "
          f"vs {args.target_hp}hp {args.armor}armor {args.mr}mr, {args.duration:g}s at most")
    if sheet["items"]:
        print(f"Items ({sheet['gold']}g): {', '.join(sheet['items'])}")
    print()
    _print_fights(r, args.duration)
    if sheet["uncovered"]:
        print("\nNot modeled: " + "; ".join(sheet["uncovered"]))


# The enumeration pool: every damage item whose effects the engine models
# (or that is pure stats). Items with UNMODELED damage passives are
# deliberately absent; including them would rank them on stats alone and
# misrank them downward. Each exclusion and its reason is documented in
# lol/data/builds/item-effects.json under "excluded".
DEFAULT_POOL = [
    # --- mage ---
    3115,  # Nashor's Tooth
    3089,  # Rabadon's Deathcap
    3135,  # Void Staff
    4645,  # Shadowflame
    3100,  # Lich Bane
    4633,  # Riftmaker
    6653,  # Liandry's Torment
    3118,  # Malignance
    4629,  # Cosmic Drive
    3116,  # Rylai's Crystal Scepter (slow not modeled; damage-irrelevant)
    2503,  # Blackfire Torch
    4646,  # Stormsurge
    2510,  # Dusk and Dawn
    6655,  # Luden's Echo
    3040,  # Seraph's Embrace (fully-stacked Archangel's)
    3157,  # Zhonya's Hourglass
    3102,  # Banshee's Veil
    3165,  # Morellonomicon
    3137,  # Cryptbloom
    4628,  # Horizon Focus
    6657,  # Rod of Ages (assumed fully stacked)
    3041,  # Mejai's Soulstealer (assumed zero stacks)
    8010,  # Bloodletter's Curse
    3152,  # Hextech Rocketbelt
    3146,  # Hextech Gunblade
    2522,  # Actualizer
    8020,  # Abyssal Mask (12% magic amp outweighs its tank statline sometimes)
    # --- on-hit / marksman ---
    3124,  # Guinsoo's Rageblade
    3091,  # Wit's End
    3302,  # Terminus
    6672,  # Kraken Slayer
    3153,  # Blade of the Ruined King
    3031,  # Infinity Edge
    3046,  # Phantom Dancer
    6675,  # Navori Flickerblade
    3032,  # Yun Tal Wildarrows
    6676,  # The Collector
    3036,  # Lord Dominik's Regards
    3085,  # Runaan's Hurricane (single-target: stats only)
    3033,  # Mortal Reminder
    3094,  # Rapid Firecannon
    2523,  # Hexoptics C44 (max-range assumption; see item-effects note)
    3095,  # Stormrazor (was 3097 until 16.16; Riot reissued the id in 16.17)
    3087,  # Statikk Shiv
    3072,  # Bloodthirster
    3508,  # Essence Reaver
    6673,  # Immortal Shieldbow
    3139,  # Mercurial Scimitar
    2512,  # Fiendhunter Bolts
    # --- assassin ---
    3142,  # Youmuu's Ghostblade
    6697,  # Hubris (assumed zero stacks)
    6698,  # Profane Hydra
    6699,  # Voltaic Cyclosword
    6696,  # Axiom Arc
    3814,  # Edge of Night
    6695,  # Serpent's Fang
    3179,  # Umbral Glaive
    6692,  # Eclipse
    6694,  # Serylda's Grudge
    # --- bruiser ---
    3042,  # Muramana (fully-stacked Manamune)
    3071,  # Black Cleaver
    3161,  # Spear of Shojin
    6610,  # Sundered Sky
    6631,  # Stridebreaker
    3074,  # Ravenous Hydra
    3748,  # Titanic Hydra
    6333,  # Death's Dance
    3156,  # Maw of Malmortius
    3073,  # Experimental Hexplate
    2501,  # Overlord's Bloodmail
    3078,  # Trinity Force
    6662,  # Iceborn Gauntlet
    3181,  # Hullbreaker
    6609,  # Chempunk Chainsword
    2517,  # Endless Hunger
    3026,  # Guardian Angel
]
# Every tier-2 boots gold can buy: Berserker's Greaves, Sorcerer's Shoes,
# Ionian Boots of Lucidity, Boots of Swiftness, Mercury's Treads, Plated
# Steelcaps, Gluttonous Greaves. Tier-3 upgrades (Spellslinger's et al) are
# Feats-of-Strength-gated, so they're out by assumption (see "excluded" in
# item-effects.json). Boots that differ only in stats the engine never reads
# share one simulation (boots_classes), so the defensive pairs cost little.
BOOTS = [3006, 3020, 3158, 3009, 3111, 3047, 3008]


_ENUM_CTX = None  # set before forking workers; children inherit via fork


# Stats the combat engine never reads from the attacker's own sheet: the
# fight is the same whatever they are. Move speed is NOT one of them:
# Energized items charge with movement.
ENGINE_IGNORES = frozenset({"armor", "mr", "tenacity", "lifesteal", "omnivamp",
                            "heal_shield_power"})
# item-effects.json fields that describe an entry rather than model anything
EFFECT_META = ("name", "covers", "note")


def boots_classes(pool, effects, boots=None, ignores=ENGINE_IGNORES):
    """Group boots whose damage-relevant stats and modeled effects are
    identical: a list of member lists, in BOOTS order. Stat resolution sums
    each item's contributions, so two such boots give the same sheet, and
    the same fight, alongside any other items: the enumerator simulates
    each class once per item combination and ranks every member with the
    result (Mercury's Treads, Plated Steelcaps and Gluttonous Greaves are
    one class; Swiftness moves faster, Lucidity casts faster). `ignores`
    names the stats that don't tell boots apart (see boots_partitions)."""
    classes = {}
    for b in (BOOTS if boots is None else boots):
        stats = tuple(sorted(
            (key, val) for stat, fields in pool[b]["stats"].items()
            for field, val in fields.items() if val
            for key in [ITEM_STAT_MAP.get((stat, field))]
            if key and key not in ignores))
        modeled = {k: v for k, v in effects.get(b, {}).items()
                   if k not in EFFECT_META}
        sig = (stats, json.dumps(modeled, sort_keys=True))
        classes.setdefault(sig, []).append(b)
    return list(classes.values())


# Stats the engine reads only on a basic attack: attack speed, and move
# speed (Energized items charge with movement, and are spent by an attack).
ATTACK_ONLY_STATS = frozenset({"bonus_as_pct", "ms_flat", "ms_pct"})
MOVE_STATS = frozenset({"ms_flat", "ms_pct"})


def boots_partitions(pool, effects, kit):
    """{no Energized item in the build: boots classes} for one kit. Move
    speed is read only to charge Energized items, so in a build without one
    Swiftness fights exactly like the 45-speed boots; a kit that never
    attacks (`attack.never`, which no shipped kit sets today) never charges
    them and never reads attack speed either, so Berserker's joins them
    too, whatever the build."""
    never = bool(kit.get("attack", {}).get("never"))
    busy = ENGINE_IGNORES | (ATTACK_ONLY_STATS if never else frozenset())
    calm = ENGINE_IGNORES | (ATTACK_ONLY_STATS if never else MOVE_STATS)
    return {False: boots_classes(pool, effects, ignores=busy),
            True: boots_classes(pool, effects, ignores=calm)}


# ---------------------------------------------------------------------------
# enumeration: every build against every target of a tier, pruned exactly
#
# A result list keeps the best `keep` rows, so a build only matters while it
# can still beat the keep-th best. The parent publishes every list's current
# keep-th key in a small table of doubles (_Bounds) that forked workers read
# through shared memory; before each item combination a worker reads it and
# (a) drops results that cannot place, (b) stops a fight the moment its clock
# passes the point past which the build can place neither on that target's
# list nor on the overall list (a survivor ranks below every killer, and a
# kill still to come lands later than the clock). Both cuts only ever discard
# builds that lose to one already found, so the lists come out exactly as an
# unpruned pass ranks them. A stale read of a list's bound is only ever
# looser; the fastest-kill column can be stale-tighter, which the checked
# guess below (second_pass) repairs.
#
# The loop itself (the combinations of a block, each boots class's sheet,
# effects and fights, the cuts, the rows that could still place) is the
# engine's (lol/engine/src/enumerate.rs, Ctx.run_block). This side splits the
# work into blocks, hands them to forked workers, merges what comes back and
# publishes the bounds.
# ---------------------------------------------------------------------------

# A result row is (sort key, ids, {target key: fight}). Rows are ordered by
# key, then by the build's place in the enumeration (items in pool order,
# then boots in BOOTS order), a total order so ties (boots of one class
# share a fight; on a fast kill every boots may) come out the same however
# the work is split into tasks and whichever order those finish in.
def _enum_order(free, required=()):
    """{item id: its place in the enumeration}, for ordering ties."""
    order = {b: i for i, b in enumerate(BOOTS)}
    for i, item in enumerate([*required, *free]):
        order.setdefault(item, len(BOOTS) + i)
    return order


def _place(order, ids):
    """A build's place in the enumeration: its items' places, then its
    boots'."""
    return ([order.get(i, i) for i in ids[1:]],
            order.get(ids[0], ids[0]) if ids else -1)


def _row_key(order):
    return lambda row: (row[0], _place(order, row[1]))


def _cut(lst, keep, order):
    """Sort a result list best-first and cut it to `keep`."""
    lst.sort(key=_row_key(order))
    del lst[keep:]


class _Bounds:
    """Every result list's keep-th best row, flattened into a table of
    doubles (a list, or a multiprocessing.RawArray the workers inherit).
    Per target key: [the latest expected kill time a killer may have (INF:
    any), the least total a survivor needs (-INF: any; INF: none), a lower
    bound on the fastest kill of that target by any build (0: unknown)].
    For the overall key: [the most survivors allowed, the largest weighted
    geometric mean at that count, the keep-th row's ids]; builds that leave
    the same targets standing all tie on the overall key, so the ids that
    break ties travel too. A list that isn't full yet bounds nothing."""
    # Two values and a bound, or two values and a build's ids. The engine
    # reads the table through its address, so the width is the engine's: room
    # for the largest build it holds (an engine built before it exported the
    # constant had 8, room for six ids).
    WIDTH = getattr(lol_engine, "BOUNDS_WIDTH", 8)

    def __init__(self, keys, overall, table):
        self.keys, self.overall, self.table = list(keys), overall, table

    def reset(self):
        for i, k in enumerate(self.keys):
            base = i * self.WIDTH
            self.table[base] = INF
            self.table[base + 1] = INF if k == self.overall else -INF
            for j in range(2, self.WIDTH):
                self.table[base + j] = 0.0

    def update(self, lists, keep, min_kill):
        """Refresh from the parent's lists (each already cut to `keep`) and
        its {target key: lower bound on the fastest kill}. Workers read
        without a lock, so every value has to stay sound on its own and
        across a half-done update: each one only ever tightens, and the
        overall row's ids land before the values they break ties for (an
        older, looser pair of values with newer ids is still right)."""
        for i, k in enumerate(self.keys):
            lst, base = lists[k], i * self.WIDTH
            if k != self.overall:
                self.table[base + 2] = min_kill.get(k, 0.0)
            if len(lst) < keep:
                continue
            thr, ids = lst[keep - 1][0], lst[keep - 1][1]
            if k == self.overall:
                for j in range(self.WIDTH - 2):
                    self.table[base + 2 + j] = float(ids[j]) if j < len(ids) else 0.0
                self.table[base], self.table[base + 1] = thr[0], thr[1]
            elif thr[0] == 0:  # a killer: no survivor can place
                self.table[base], self.table[base + 1] = thr[1], INF
            else:  # a survivor: every killer places, survivors need its total
                self.table[base], self.table[base + 1] = INF, -thr[2]

    def target(self, i):
        base = i * self.WIDTH
        return self.table[base], self.table[base + 1], self.table[base + 2]


# (the slack on the kill-time cuts, where a stopped fight must belong to a
# build worse than the keep-th best by more than rounding could account for,
# is PRUNE_SLACK in lol/engine/src/enumerate.rs)
# the guess behind the overall list's bound: no build kills a target faster
# than this share of the fastest kill seen so far (checked at the end; a
# wrong guess costs a second pass, never a wrong result)
MIN_KILL_GUESS = 0.75
# pools with more builds than this fan out across CPU cores
FORK_ABOVE = 50_000


def _engine_ctx(ctx):
    """The engine's view of an enumeration: every input of the inner loop
    (the pool's stats, effects and prices, the kit, the targets, Riot's
    ownership groups, the boots classes, the enumeration order) parsed once
    into one lol_engine.Ctx that forked workers inherit."""
    pool, effects = ctx["pool"], ctx["effects"]
    ids = set(ctx["free"]) | set(ctx["required"]) | set(BOOTS)
    items = {i: (stat_pairs(pool[i]), effects.get(i, {}),
                 pool[i]["shop"]["prices"]["total"]) for i in ids}
    targets = [(k, t["targetHp"], t["armor"], t["mr"], t["duration"],
                t.get("targetBonusHp", 0.0), t.get("weight", 1.0))
               for k, t in ctx["targets"].items()]
    return lol_engine.Ctx(
        champ_base(ctx["champ"]), ctx["level"], ctx["ranks"], ctx["kit"], items,
        {i: list(ctx["groups"].get(i, ())) for i in ids}, dict(ctx["caps"]),
        targets, ctx["overall"], ctx["keep"], ctx["budget"],
        list(ctx["required"]), list(ctx["free"]), list(BOOTS),
        (ctx["classes"][False], ctx["classes"][True]), sorted(ctx["energized"]),
        dict(ctx["order"]), ctx["use_ult"], ctx["prestacked"],
        [tuple(p) for p in ctx["ult_up"]])


def _enum_task(ctx, task):
    """Simulate one task's builds and return ({key: rows}, ranked count):
    the rows that could still place, given the bounds when they were
    scored. A task is ("block", size, prefix): every combination of `size`
    free items whose first indices are `prefix` (the rest enumerate in the
    engine); or ("builds", [ids, ...]): explicit builds, the seeds. Each
    boots class fights every target once and every member of the class is
    ranked with that fight (boots_partitions). The engine reads the bounds
    table live, through its address."""
    return ctx["engine"].run_block(task, ctypes.addressof(ctx["shared"]))


def _enum_worker(task):
    i, spec = task
    out, n = _enum_task(_ENUM_CTX, spec)
    return i, out, n


def _enum_init():
    if hasattr(os, "nice"):
        os.nice(5)


def _enum_blocks(n_free, sizes):
    """The enumeration in blocks, biggest first (the tail is then made of
    small ones, so the workers all finish at about the same time): the
    combinations of each size, split by their first two indices. Returns
    [(combinations in the block, ("block", size, prefix))]."""
    import itertools
    blocks = []
    for size in sizes:
        p = min(2, size)
        for prefix in itertools.combinations(range(n_free), p):
            tail = n_free - (prefix[-1] + 1 if prefix else 0)
            count = math.comb(tail, size - p)
            if count:
                blocks.append((count, ("block", size, prefix)))
    blocks.sort(key=lambda b: -b[0])
    return blocks


def enumerate_builds(champ, pool, effects, kit, level, ranks, targets,
                     budget=None, slots=DEFAULT_SLOTS, required=(),
                     candidates=None, use_ult=True, prestacked=False, keep=500,
                     overall=None, seeds=(), log=None, workers=None, patch=None,
                     ult_up=ULT_UP):
    """Rank every boots + item combination against each target in one pass.
    A build is `slots` items, boots included, or fewer under a `budget`.
    `targets` is {key: scenario-shaped dict: targetHp, armor, mr,
    duration, targetBonusHp, and optionally the `weight` it has on the
    overall list}. A fight against a target is the build's two, with the
    ultimate and without it, ranked as one (simulate_both; `ult_up` is how
    often the ultimate is up, and `use_ult` off a build that never has
    one). Returns ({key: results}, count): per target
    the top-`keep` (ids, sheet, {target key: fight result}) best-first by
    rank_key, plus, with `overall` set, a list under that key ranked by
    overall_key across every target; and how many builds were ranked (boots
    of one class share a simulation, see boots_classes). Large pools fan
    out across CPU cores (fork) in blocks handed out as workers free up,
    pruned exactly as the lists fill (see _Bounds). `seeds` are builds to
    score before the rest (an earlier result's rows) so the pruning bounds
    are tight from the start. `log` gets a progress line now and then.

    The overall list's bound leans on a guess: that no build kills a target
    faster than three quarters of the fastest kill seen so far. A faster
    kill exposes the guess the moment it lands (a cut fight was never the
    fastest, so the fastest seen is the fastest there is); the blocks that
    could have used the stale guess are then scored again at the end with
    the true minimum, exact either way, only slower."""
    import time
    free = [i for i in (candidates or DEFAULT_POOL) if i not in required]
    n_free = slots - 1 - len(required)  # one slot is always boots
    if n_free < 0:
        sys.exit("more required items than slots allow")
    if overall and slots > _Bounds.WIDTH - 2:
        # the overall bound breaks ties on the keep-th row's ids, all of them
        sys.exit(f"the compiled engine's bounds table has no room for the ids "
                 f"of a {slots}-item build: rebuild it with "
                 f"web/ops/build-engine.sh")
    sizes = list(range(n_free + 1)) if budget else [n_free]
    _groups, _caps = load_exclusive_groups(patch)
    keys = list(targets) + ([overall] if overall else [])
    ctx = dict(
        champ=champ, pool=pool, effects=effects, kit=kit, level=level,
        ranks=ranks, targets=dict(targets), overall=overall, budget=budget,
        required=list(required), free=free, use_ult=use_ult,
        ult_up=ult_up,
        prestacked=prestacked, keep=keep, groups=_groups, caps=_caps,
        classes=boots_partitions(pool, effects, kit),
        order=_enum_order(free, required),
        energized=frozenset(i for i in pool if "energized" in effects.get(i, {})),
        shared=None)
    blocks = _enum_blocks(len(free), sizes)
    total = sum(count for count, _ in blocks)
    combos = len(BOOTS) * total
    pool_ids = set(free) | set(required)
    seeds = list(dict.fromkeys(
        tuple(s) for s in seeds
        if len(set(s)) == len(s) and s[0] in BOOTS
        and set(required) <= set(s[1:]) <= pool_ids
        and len(s) - 1 - len(required) in sizes))
    seeds = [list(s) for s in seeds]
    specs = ([("builds", seeds)] if seeds else []) + [b for _, b in blocks]
    tasks = list(enumerate(specs))
    workers = workers or max(1, os.cpu_count() or 2)
    lists, count = {k: [] for k in keys}, 0
    have = {k: set() for k in keys}  # ids on each list: seeds come round twice
    done, t0, t_log = 0, time.time(), time.time()
    min_kill = {}  # {target key: lower bound on the fastest kill}
    used = {}  # the largest bound each fight was ever cut with
    guessing = True  # a second pass runs with the true minima instead
    finished = 0  # tasks merged so far
    suspect = 0  # tasks (in order) that may have used a wrong guess

    def merge(i, out, n):
        nonlocal count, done, t_log, finished, suspect
        spec = specs[i]
        for k in keys:
            lst, seen, new = lists[k], have[k], []
            for row in out[k]:
                ids = tuple(row[1])
                if ids not in seen:
                    seen.add(ids)
                    new.append(row)
            if new:
                lst += new
                _cut(lst, keep, ctx["order"])
                have[k] = {tuple(row[1]) for row in lst}
        finished += 1
        if guessing:
            for k in targets:
                if lists[k] and lists[k][0][0][0] == 0:
                    best = lists[k][0][0][1]
                    if best < used.get(k, 0.0):
                        # a kill faster than the guess allowed: every task
                        # dispatched so far (those done, and up to one per
                        # worker still running) may have cut a build that
                        # belongs on the overall list
                        suspect = max(suspect, finished + workers)
                        used[k] = 0.0
                    min_kill[k] = MIN_KILL_GUESS * best
                    used[k] = max(used.get(k, 0.0), min_kill[k])
        bounds.update(lists, keep, min_kill)
        if spec[0] == "block" and guessing:
            count += n
            _, size, prefix = spec
            tail = len(free) - (prefix[-1] + 1 if prefix else 0)
            done += math.comb(tail, size - len(prefix))
        if log and (time.time() - t_log >= 30 or done == total):
            t_log = time.time()
            secs = t_log - t0
            eta = secs / done * (total - done) if done else 0.0
            log(f"  {done / total * 100:5.1f}%  {done * len(BOOTS):,} of "
                f"{combos:,} builds, {secs:,.0f}s in, ~{eta:,.0f}s to go")

    def second_pass():
        """The tasks a wrong guess may have spoiled, with the true minima."""
        nonlocal guessing
        if not suspect:
            return []
        guessing = False
        min_kill.clear()
        min_kill.update({k: lists[k][0][0][1] for k in targets
                         if lists[k] and lists[k][0][0][0] == 0})
        bounds.update(lists, keep, min_kill)
        again = tasks[:suspect]
        if log:
            log(f"  a build killed faster than assumed: scoring "
                f"{len(again)} of {len(tasks)} blocks again with the exact bound")
        return again

    import multiprocessing as mp
    # the bounds table is shared memory either way: the engine reads it
    # through its address, so a forked worker sees every tightening live
    ctx["shared"] = mp.RawArray("d", _Bounds.WIDTH * len(keys))
    bounds = _Bounds(keys, overall, ctx["shared"])
    bounds.reset()
    ctx["engine"] = _engine_ctx(ctx)
    if combos > FORK_ABOVE and workers > 1 and hasattr(os, "fork"):
        global _ENUM_CTX
        _ENUM_CTX = ctx
        try:
            # workers on every core, a little nicer than a serve on the same
            # box; the parent only merges
            with mp.get_context("fork").Pool(workers, _enum_init) as p:
                for i, out, n in p.imap_unordered(_enum_worker, tasks):
                    merge(i, out, n)
                for i, out, n in p.imap_unordered(_enum_worker, second_pass()):
                    merge(i, out, n)
        finally:
            _ENUM_CTX = None
    else:
        for i, spec in tasks:
            merge(i, *_enum_task(ctx, spec))
        for i, spec in second_pass():
            merge(i, *_enum_task(ctx, spec))
    # The rows that made it get their sheets and their fights in full: the
    # workers skip the damage breakdown, and a build placing on one target's
    # list may have been cut short on another. Boots of one class still
    # share a fight.
    sheets, fought = {}, {}
    for k in keys:
        rows = []
        for _, ids, rs in lists[k]:
            t_ids = tuple(ids)
            if t_ids not in sheets:
                sheets[t_ids] = resolve_stats(champ, level, ids, pool, effects,
                                              kit=kit)
            if id(rs) not in fought:
                fx = merge_effects(ids, effects)
                fought[id(rs)] = {
                    t: simulate_both(sheets[t_ids], kit, fx, level, ranks,
                                     sc["targetHp"], sc["armor"], sc["mr"],
                                     sc["duration"], use_ult=use_ult,
                                     prestacked=prestacked,
                                     target_bonus_hp=sc.get("targetBonusHp", 0.0),
                                     ult_up=ult_up)
                    for t, sc in targets.items()}
            rows.append((ids, sheets[t_ids], fought[id(rs)]))
        lists[k] = rows
    return lists, count


def cmd_optimize(args):
    import time
    slug = norm_name(args.name)
    champ = load_champion(slug, args.patch)
    patch, pool = load_items(args.patch)
    idx = item_index(pool)
    effects = load_item_effects()
    kit = load_kit(slug)
    ranks = skill_ranks(args.level, kit_max_order(kit, args.max_order))
    candidates = ([resolve_item(pool, idx, t) for t in args.pool]
                  if args.pool else champion_pool(kit, effects))
    required = [resolve_item(pool, idx, t) for t in (args.require or [])]
    target = dict(targetHp=args.target_hp, armor=args.armor, mr=args.mr,
                  duration=args.duration, targetBonusHp=args.target_bonus_hp)

    t0 = time.time()
    lists, count = enumerate_builds(
        champ, pool, effects, kit, args.level, ranks, {"target": target},
        budget=args.budget, slots=args.slots, required=required,
        candidates=candidates, use_ult=not args.no_ult,
        prestacked=args.prestacked, patch=args.patch)
    results = [(ids, sheet, rs["target"]) for ids, sheet, rs in lists["target"]]

    print(f"{champ['dd']['name']} lvl {args.level}: {count} builds "
          f"in {time.time() - t0:.1f}s, vs {args.target_hp}hp {args.armor}armor "
          f"{args.mr}mr, {args.duration:g}s at most"
          + (f", budget {args.budget}g" if args.budget else "") + "\n")
    print(f"  {'#':>3} {'ttk':>6} {'dps':>6} {'total':>7} "
          f"{'gold':>6}  items")
    for n, (ids, sheet, r) in enumerate(results[:args.top], 1):
        names = ", ".join(pool[i]["name"].split()[0] for i in ids)
        ttk = f"{r['ttk_exp']:.2f}" if r["ttk_exp"] is not None else "-"
        print(f"  {n:>3} {ttk:>6} {fight_dps(r):>6.0f} {r['total']:>7.0f} "
              f"{sheet['gold']:>6}  {names}")

    ids, sheet, r = results[0]
    print(f"\nBest: {', '.join(pool[i]['name'] for i in ids)}")
    _print_fights(r, args.duration)


def cmd_items(args):
    patch, pool = load_items(None)
    q = norm_name(args.query)
    hits = [it for it in pool.values()
            if it["shop"]["purchasable"] and it["shop"]["prices"]["total"] > 0
            and (not q or q in norm_name(it["name"])
                 or any(q in norm_name(n) for n in it.get("nicknames", [])))]
    print(f"{len(hits)} purchasable items, patch {patch}:\n")
    for it in sorted(hits, key=lambda x: -x["shop"]["prices"]["total"]):
        stats = []
        for stat, fields in it["stats"].items():
            for field, val in fields.items():
                if val:
                    stats.append(f"{stat} {val:g}{'%' if field == 'percent' else ''}")
        print(f"  {it['id']:<6} {it['name']:<28} {it['shop']['prices']['total']:>5}g  "
              + ", ".join(stats))
