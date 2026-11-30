"""Board capacity, composition trait resolution, and symmetric team combat helpers.

Elder Dragon consumes two team slots and contributes two Riftbeast in total.
Source: Riot's Enchanted Wilds overview (August 2026), Riftbeast section:
https://teamfighttactics.leagueoflegends.com/en-sg/news/game-updates/enchanted-wilds-overview/

Team slots and how each trait counts (one per champion, or Set 19's K/DA by
star level; Prismatic Quest tiers that counting never reaches) are Trait
Flex's reviewed rules (`tft.flex.SLOT_COSTS`, `tft.flex.trait_rules`), so the
planner and the board agree. Set 19's unique traits are part of their
champion's kit: its driver models them, they are active whenever it is
fielded, and a board does not build toward them.
"""

from collections import Counter, OrderedDict
from copy import deepcopy
from itertools import combinations
import math

from tft import flex as tft_flex, sim as tft


ELDER_DRAGON = "TFT18_ElderDragon"
RIFTBEAST = "DA_Riftbeast18"
APEX_PREDATOR = "DA_18_ApexPredator"
SOLAR = "DA_18_Solar"
LUNAR = "DA_18_Lunar"
PRIMAL = "DA_Primal18"

# Set 19 traits whose bonus a board hands out by choice or by count rather
# than to every member (see `_set19_effect`).
HEARTSTEEL = "DA_Heartsteel19"
HITMAKER = "DA_Hitmaker19"
MANAGER = "DA_Manager19"
JAZZ = "DA_Jazz19"

MAX_BOARD_SLOTS = 9
DURATION = 30.0
PREPARED_ACTOR_CACHE_LIMIT = 4096
INITIATIVES = (0, 1)
LANE_ORDER = (3, 1, 5, 2, 4, 0, 6)

# Keep Tiger first to preserve the former default when measured scores tie.
# Ordering breaks exact ties only; it adds no preference to the score.
PRIMAL_BLESSINGS = ("tiger", "turtle", "bear", "phoenix")

_PRIMAL_LIMITATIONS = {
    "tiger": "The current interpretation treats the Primal amount as its total; whether it also receives the team share remains unverified.",
    "turtle": "Only effective healing is credited, after Wound and missing-health limits.",
    "phoenix": "Persistent takedowns and acquired components are outside this fixed-item-budget comparison; economy value is unmeasured here.",
}


def unit_slots(api):
    """Team slots a champion takes: one, or a stated exception shared with
    Trait Flex (Set 18's Elder Dragon, Set 19's Baron Nashor: two)."""
    return tft_flex.unit_slots(api)


def slots_used(roster):
    """Accept champion APIs or resolved member/unit records."""
    return sum(unit_slots(unit["api"] if isinstance(unit, dict) else unit) for unit in roster)


def trait_rules(snap):
    """{trait api: {"levels", "count", "questLevels", "scored"}}: Trait Flex's
    reading of the set's traits (`tft.flex.trait_rules`)."""
    return tft_flex.trait_rules(snap)


def trait_counts(snap, roster, rules=None):
    """Each trait's count on a board. `roster` holds champion APIs or member
    records ({"api", "star"}). A trait that counts star levels (Set 19's
    K/DA) adds each member's star level, a bare API counting as one star;
    every other trait adds one per champion."""
    members = [unit if isinstance(unit, dict) else {"api": unit} for unit in roster]
    rules = trait_rules(snap) if rules is None else rules
    counts = Counter()
    for member in members:
        for trait in set(snap.units[member["api"]]["traitApis"]):
            by_star = rules.get(trait, {}).get("count") == "stars"
            counts[trait] += (member.get("star") or 1) if by_star else 1
    if any(member["api"] == ELDER_DRAGON for member in members):
        # Two total, rather than two additional copies of the listed trait.
        counts[RIFTBEAST] += 1
    return counts


def primal_options(snap, members):
    if PRIMAL not in snap.traits:
        return [()]
    count = trait_counts(snap, members)[PRIMAL]
    choices = sum(count >= threshold for threshold in snap.traits[PRIMAL]["levels"] if threshold > 0)
    return list(combinations(PRIMAL_BLESSINGS, choices)) if choices else [()]


def primal_selection(snap, members, selected=None):
    options = primal_options(snap, members)
    if selected is None:
        return options[0]
    if (not isinstance(selected, (list, tuple)) or any(not isinstance(key, str) for key in selected)
            or len(set(selected)) != len(selected) or any(key not in PRIMAL_BLESSINGS for key in selected)):
        raise ValueError("Primal blessings must be distinct known choices")
    selected = tuple(key for key in PRIMAL_BLESSINGS if key in selected)
    if selected not in options:
        raise ValueError("Primal blessing count must match its active breakpoint")
    return selected


def primal_effect(snap, unit_api, selected):
    curve = snap.traits[PRIMAL]["curve"]
    value = lambda row: tft.curve_at(curve[row], 1)
    member = PRIMAL in snap.units[unit_api]["traitApis"]
    effect = {"api": PRIMAL, "name": snap.traits[PRIMAL]["name"], "stats": []}
    if "tiger" in selected:
        row = "TigerAttackSpeedPrimal" if member else "TigerAttackSpeedTeam"
        effect["timedStats"] = [{"after": value("TigerDelay"), "interval": 0,
                                 "stats": [["asPct", value(row) - 1.0]]}]
    if "turtle" in selected:
        effect["healPerInterval"] = [value("TurtleMaxHealthRatio"), value("TurtlePeriod")]
    if "bear" in selected and member:
        effect["executeBelowHp"] = value("BearExecuteThreshold")
    return effect


# Nonmembers receive only the team share. Member trait_spec entries already
# include it, or replace it with their larger amount (Defender/Juggernaut).
_TEAM_EFFECTS = {
    "DA_18_Brawler": {"stats": {"hp": {"row": "BrawlerTeamHealth", "col": 1}}},
    "DA_18_Defender": {"stats": {
        "armor": {"row": "NonDefenderDefenseGain", "col": 1},
        "mr": {"row": "NonDefenderDefenseGain", "col": 1}}},
    "DA_Juggernaut18": {
        "durability": {"row": "TeamDurability", "minusOne": True, "scale": -1}},
    "DA_18_Invoker": {"stats": {"manaRegen": {"row": "TeamManaRegen"}}},
    "DA_18_Rapidfire": {"stats": {
        "asPct": {"row": "TeamAS", "col": 1, "minusOne": True}}},
    "DA_18_Spellweaver": {"stats": {
        "ap": {"row": "TeamwideAP", "col": 1, "scale": 100}}},
    "DA_18_ZyraUniqueTrait": {
        "durability": {"row": "BaseDurability", "col": 1, "minusOne": True, "scale": -1}},
}


_UNMODELED_NOTES = {
    "DA_18_Blackthorn": "the sacrifice hex is left empty; no unit is sacrificed and no Blackthorn bonus is included",
    "DA_18_Coven": "prior Essence, ritual progress and cashout rewards are not supplied or modeled",
    "DA_18_Elderwood": "placeable plants and their combat effects are not modeled",
    "DA_18_Sprykin": "the Big Furry Friend, its Rider bonuses and its combat effects are not modeled",
    "DA_18_Rival": "prior takedown stacks, chosen evolutions and paired ability bonuses are not modeled",
    "DA_18_LuxUniqueTrait": "no Avatar variant is selected; no chosen trait or doubled trait count is inferred",
    "DA_Emerald18": "the paired ally's bonuses are not applied to another champion",
    "DA_18_Maokai_UniqueTrait": "prior permanent Health stacks are set to zero",
    "DA_18_Greenfather": "no biome, cultivated hexes, occupants or seed history are supplied; their combat bonuses are not included",
    "DA_AluneUniqueTrait18": "Alune's cast-driven moon phases do not grant the team's alternating durability and damage amplification",
    "DA_DravenUniqueTrait18": "bounty progress and rewards affect economy and are outside the fixed-board combat score",
}

_COVERAGE_NOTES = {
    "DA_18_Adaptor": ["form is fixed from equipped bonus AD/AP before other traits; live tie rules and trait-driven form changes are not verified"],
    "DA_18_Battlemage": ["attacker count follows assigned generic pressure sources independently of outgoing area coverage; actual enemy targeting is not represented"],
    "DA_18_Executioner": ["bleed excludes true/raw damage and stops being measured after the holder dies; exact live proc eligibility is not verified"],
    "DA_18_Invoker": ["Invoker mana regeneration is interpreted as the team amount plus InvokerManaBonus; the archived wording does not unambiguously establish the member total"],
    "DA_18_Spellweaver": ["opening member AP is interpreted as TeamwideAP plus SpellweaverAP; the archived wording does not unambiguously establish whether the member row is additional or total"],
}

# Coverage kinds other than supported/partial/unmodeled, by trait.
_COVERAGE_KINDS = {
    APEX_PREDATOR: "structural",
    "DA_DravenUniqueTrait18": "economy",
    # Set 19: unique traits whose effects are rewards between combats
    "DA_MissFortune19_UniqueTrait": "economy",
    "DA_Teemo19_UniqueTrait": "economy",
    "DA_Akali_TrueDamage19_UniqueTrait": "economy",
}

# ---- Set 19 ------------------------------------------------------------------
# A member's own effect is its trait-effects.json entry (tft/data/set19), read
# for the champion fighting (`tft.trait_spec(..., unit)`). The entries below
# are what reaches the rest of the team: the trait text's "Your team gains X"
# share (Arcanist, Bodyguard, Frontman, Prodigy, Swiftstriker), Choreographer's
# undoubled Shield or Damage Amp by row, and R&B (1). Jazz and Heartsteel reach
# every ally and are resolved in `_set19_effect`.
_TEAM_EFFECTS.update({
    # "Your team gains Ability Power, Arcanists gain more."
    "DA_Arcanist19": {"stats": {"ap": {"row": "NonArcanistAP", "scale": 100}}},
    # "While at least one Bodyguard is alive, your team gains 15 Armor and Magic Resist."
    "DA_Bodyguard19": {"stats": {"armor": {"row": "NonBodyguardDefenses"},
                                 "mr": {"row": "NonBodyguardDefenses"}}},
    # "Allies who start in the front 2 rows gain Shield. All other allies gain
    # Damage Amp. Choreographers gain double."
    "DA_Choreographer19": {"byPosition": {
        "back": {"stats": {"amp": {"row": "DamageAmp"}}},
        "front": {"pulses": [{"after": 0, "shield": {"flat": {"row": "Shield"}}}]}}},
    # "Your team gains 100 Health. Frontmen gain more"
    "DA_Frontman19": {"stats": {"hp": {"row": "AllyMaxHealth"}}},
    # "Your team gains 1 Mana Regen. Prodigies gain more."
    "DA_Prodigy19": {"stats": {"manaRegen": {"row": "AllyBonusManaRegen"}}},
    # "Your team gains 10% Attack Speed. Swiftstrikers gain more every 2 seconds"
    "DA_Swiftstriker19": {"stats": {"asPct": {"row": "TeamAS"}}},
    # (1) "Your team takes 6% less damage from Abilities."
    "DA_RnB19": {"abilityDamageReduction": {"row": "AbilityDamageBlocked"}},
})

_UNMODELED_NOTES.update({
    "DA_Illbeats19": "the Decibel mix is the player's choice and what one Decibel is worth is not in the data, so neither the members' stats nor the team's share of the mix is applied",
    "DA_MysticInstrument19": "the instruments cannot be fielded",
})

# What a Set 19 trait does on a board and in a shared fight, and what it does
# not. These replace the trait-effects.json notes, which describe the
# one-unit fight. A trait listed with no notes is fully modeled.
_SET19_NOTES = {
    "DA_OceanSong19": ["every Beach Pop champion is taken to stand next to an instrument; other allies next to one gain no Health regeneration; which instruments the player has and their own effects are not modeled"],
    "DA_Virtuosos19": ["Captivations are shared by the team's Classical champions and a Captivated enemy deals less damage to every ally; the roses heal the Classical champion that scores the kill, else the one with the lowest health share; the chance (6) that a Captivated enemy joins the bench is not modeled"],
    "DA_EDM19": [],
    "DA_Heavenscale19": ["player level 8 is assumed for the stats that grow with it; the Scrolls (4) are not modeled"],
    "DA_Heartsteel19": ["every fielded member's bonus reaches the whole team, and at (7) Heartsteel champions gain the extra share; the Biases go to the damage anchor when it is a member, then to other carries, then by cost; Sona's featured bonus, an emblem holder's Durability and the prismatic tier are not modeled"],
    "DA_GlitterBomb19": ["the Health and Attack Speed that grow with the player's Hype Level, and the Hype rewards, are not modeled"],
    "DA_IonicSpark19": ["a letter reaches every member every 4 seconds and its Attack Speed stacks for the fight; the personalized gift (5) is one 22% Attack Damage or Ability Power bonus by damage type from combat start; the gold and consumables (7) are not modeled, and (10) is a Prismatic Quest tier that counting does not reach"],
    "DA_Jazz19": ["the whole team counts the board's active non-unique traits, Jazz included"],
    "DA_KDA19": ["counts its members' star levels; every song at the breakpoint is granted at combat start and again after 8 seconds; (21) is a Prismatic Quest tier that counting does not reach"],
    "DA_Pentakill19": ["the executed enemies' ghouls and the Iron Maiden (7) are not summoned; the prismatic tier is not modeled"],
    "DA_RnB19": ["the Mel and Rell soul link (2) is not modeled"],
    "DA_DemonVision19": ["the Infernal Idol is not summoned (its attacks, healing (4) and blast (5)); at (7) its bolts are each Rock champion's damage repeated as magic damage on the enemy it hit"],
    "DA_TrueDamage19": ["the A-Side is assumed; Bling and the prismatic tiers are not modeled"],
    "DA_Arcanist19": ["an Arcanist is taken to gain its own share instead of the team's"],
    "DA_Bodyguard19": ["the team keeps its Armor and Magic Resist after the last Bodyguard dies"],
    "DA_Choreographer19": ["front and back follow each champion's fixed row (tanks and fighters in front); the Shield lasts the whole fight"],
    "DA_Collab19": ["only Sona is a member (the others change every game); the copies earned every 7 inspirations are not modeled"],
    "DA_Encore19": [],
    "DA_Frontman19": ["a Frontman gains the team's Health as well as its own share"],
    "DA_Hitmaker19": ["with no items to compare, the Big Shots are the damage anchor when it is a Hitmaker, then other carries, then by cost"],
    "DA_Juggernaut19": ["Durability grows linearly with missing health between the two values"],
    "DA_Manager19": ["the spotlight goes to the damage anchor (else the first carry by cost) whether or not it is a Manager; every grant's Attack Damage and Ability Power stacks; the gold (4) is not modeled"],
    "DA_Prodigy19": ["a Prodigy gains the team's Mana Regen as well as its own; the healing of the lowest Health ally (5) is not modeled"],
    "DA_Renegade19": [],
    "DA_Mosher19": ["the Attack Speed and Omnivamp both grow linearly with missing health, up to double"],
    "DA_Swiftstriker19": ["a Swiftstriker gains the team's Attack Speed as well as its stacks"],
    "DA_Trickshot19": ["each ricochet goes to the standing enemy nearest the one just struck and lands after the action that set it off"],
    # Unique traits: the champion's driver models them. What their text gives
    # other champions does not reach them.
    "DA_Akali_TrueDamage19_UniqueTrait": ["the gold and player health it earns are rewards between combats"],
    "DA_Alistar19_UniqueTrait": [],
    "DA_Amumu19_UniqueTrait": ["Amumu is taken to start combat with no adjacent allies"],
    "DA_BaronNashor19_UniqueTrait": ["Baron Nashor takes two team slots; his stat steal weakens only the one-unit fight's targets, not enemy champions in a shared fight"],
    "DA_DrMundo19_UniqueTrait": ["the Record Contract's Damage Amp and its permanent Health are not modeled"],
    "DA_Garen19_UniqueTrait": [],
    "DA_Gwen19_UniqueTrait": ["allies within the Mist gain no Durability"],
    "DA_Janna19_UniqueTrait": [],
    "DA_Malzahar19_UniqueTrait": ["the Ability Power per instrument reaches only Malzahar, not the rest of the team"],
    "DA_MissFortune19_UniqueTrait": ["the high-score prizes are rewards between combats"],
    "DA_Nidalee19_UniqueTrait": [],
    "DA_Nunu19_UniqueTrait": ["the team healing and Disco Fever's Attack Speed reach only Nunu & Willump"],
    "DA_Rakan19_UniqueTrait": ["the clones ride on Rakan's attacks and casts and become bodies that keep fighting when he falls; they take no team slot and draw no attacks while he stands"],
    "DA_Rell19_UniqueTrait": [],
    "DA_Seraphine19_IndieTrait": ["the followers and the later forms, which depend on 3-starring champions, are not reached"],
    "DA_Seraphine19_RisingStarTrait": [],
    "DA_Seraphine19_SuperstarTrait": [],
    "DA_Sona19_UniqueTrait": ["the featured band does not count Sona toward that band"],
    "DA_Teemo19_UniqueTrait": ["the extra Hype it stores is a reward between combats"],
    "DA_TwistedFate19_UniqueTrait": ["the Tango partner's Attack Speed, Burn and Wound are not applied"],
    "DA_Zeri19_UniqueTrait": ["the stolen Attack Damage weakens only the one-unit fight's targets, not enemy champions in a shared fight"],
}


def _holders(snap, apis, count, carry=None):
    """The `count` champions a chosen bonus goes to (Heartsteel's Biases,
    Hitmaker's Big Shots, Manager's spotlight): the damage anchor first, then
    other carries, then higher cost, then API order."""
    order = sorted(apis, key=lambda api: (api != carry, snap.units[api]["objective"] != "carry",
                                         -snap.units[api]["cost"], api))
    return set(order[:max(0, count)])


def _row_count(trait, row, column):
    """A trait row holding a count, read at a breakpoint column."""
    return int(tft.trait_value(trait, trait["curve"][row], column) + 1e-9)


def _set19_effect(snap, api, column, hand, unit, selected, active, carry):
    """The effect a Set 19 trait whose bonus a board assigns gives `unit`,
    or None. `selected` is {api: unit} for the board, `active` the board's
    active trait APIs."""
    trait = snap.traits[api]
    spec = {key: value for key, value in hand[api].items() if key != "note"}
    member = api in unit["traitApis"]
    members = sorted(other for other, record in selected.items() if api in record["traitApis"])
    if api == HEARTSTEEL:
        # "Heartsteel members grant your team bonuses": each fielded member's.
        bonus = spec["memberBonus"]
        spec["memberBonus"] = {"members": {other: refs for other, refs in bonus["members"].items()
                                           if other in selected}, "allFromCol": 0}
        bias = unit["api"] in _holders(snap, members, _row_count(trait, "NumBiases", column), carry)
        if not member:
            spec.pop("ownMultiplier", None)
        if not (member and bias):
            spec.pop("abilityUpgrade", None)
        return tft.trait_spec(snap, api, column, {api: spec}, unit)
    if api == HITMAKER:
        if not member:
            return None
        if unit["api"] not in _holders(snap, members, _row_count(trait, "NumHitmakers", column), carry):
            spec = {"stats": {"adPct": {"row": "BaseAD"}}}
        return tft.trait_spec(snap, api, column, {api: spec}, unit)
    if api == MANAGER:
        # One spotlight hex, for any ally.
        if unit["api"] not in _holders(snap, selected, 1, carry):
            return None
        return tft.trait_spec(snap, api, column, {api: spec}, unit)
    if api == JAZZ:
        # "For each active trait (except uniques), your team gains ...": the
        # entry multiplies by the unit's own trait count, so it is handed the
        # board's active traits as that unit's.
        board = dict(unit, traitApis=[other for other in active if snap.traits[other]["type"] != "unique"])
        return tft.trait_spec(snap, api, column, {api: spec}, board)
    raise KeyError(api)


_SET19_ASSIGNED = (HEARTSTEEL, HITMAKER, MANAGER, JAZZ)


def _solar_effect(trait, column, three_stars):
    """The archived Solar effect applies to every champion, not just Solars."""
    curve = trait["curve"]
    value = lambda row: tft.curve_at(curve[row], column)
    per_star = value("PercentIncreasePer3Star") * three_stars
    stats = []
    if three_stars >= value("NumThreeStarThreshold1"):
        stats = [["asPct", value("Threshold1AttackSpeed") - 1.0],
                 ["armor", value("Threshold1ArmorMagicResist")],
                 ["mr", value("Threshold1ArmorMagicResist")]]
    bonus = value("BonusMagicDamage") + per_star
    effect = {"api": trait["api"], "name": trait["name"], "stats": stats,
              "bonusMagicPct": bonus,
              "shieldAtStart": [value("ShieldRatio") + per_star, value("ShieldDuration")]}
    if three_stars >= value("NumThreeStarThreshold2"):
        converted = value("Threshold2TrueDamageConversion")
        effect.update(bonusMagicPct=bonus * (1.0 - converted), bonusTruePct=bonus * converted)
    return effect


def resolve_board_traits(snap, members, alpha_holder=None, *, primal_blessings=None, carry=None):
    """Resolve actual trait counts and per-champion combat effects.

    `carry`, the board's damage anchor, takes a bonus the player assigns to
    a few champions first (Set 19's Heartsteel Biases, Hitmaker Big Shots,
    Manager spotlight). A trait entry carries `countBy: "stars"` when its
    count is star levels, `questLevels` for tiers only a Prismatic Quest
    grants, and `scored: false` for a unique trait (Set 19): these keys
    appear only where they apply."""
    members = list(members)
    if len(members) > MAX_BOARD_SLOTS:
        raise ValueError("a composition can use at most nine board slots")
    selected = {}
    stars = {}
    for member in members:
        if not isinstance(member, dict):
            raise ValueError("each composition member needs a champion api and star")
        api, star = member.get("api"), member.get("star")
        if not isinstance(api, str) or api not in snap.units:
            raise ValueError(f"unknown shop champion {api!r}")
        if api in selected:
            raise ValueError(f"duplicate composition champion {api}")
        unit = snap.units[api]
        if type(star) is not int or star not in tft.unit_stars(unit):
            raise ValueError(f"invalid star level {star!r} for {unit['name']}")
        selected[api] = unit
        stars[api] = star

    if slots_used(selected) > MAX_BOARD_SLOTS:
        raise ValueError("a composition can use at most nine board slots")
    if carry is not None and carry not in selected:
        raise ValueError("the damage anchor must be on this board")
    blessings = primal_selection(snap, members, primal_blessings)
    rules = trait_rules(snap)
    counts = trait_counts(snap, members, rules)
    hand = tft.load_trait_effects(snap.set_no)
    traits = []
    for api, trait in sorted(snap.traits.items()):
        rule = rules.get(api, {})
        quest = rule.get("questLevels") or ()
        columns = [column for column, threshold in enumerate(trait["levels"], 1)
                   if threshold > 0 and threshold not in quest and counts[api] >= threshold]
        column = max(columns, key=lambda c: (trait["levels"][c - 1], c)) if columns else None
        driver = tft.driver_modeled_trait(snap, api, hand) is not None
        entry = {"api": api, "name": trait["name"], "count": counts[api],
                 "breakpoint": trait["levels"][column - 1] if column else None,
                 "column": column, "active": column is not None,
                 "modeled": (api in hand and hand[api].get("modeled", True))
                            or api in (SOLAR, APEX_PREDATOR) or driver}
        if rule.get("count", "units") != "units":
            entry["countBy"] = rule["count"]
        if quest:
            entry["questLevels"] = list(quest)
        if rule.get("scored", True) is False:
            entry["scored"] = False
        traits.append(entry)
    by_trait = {trait["api"]: trait for trait in traits}
    active = [trait["api"] for trait in traits if trait["active"]]

    if alpha_holder is not None:
        if (not isinstance(alpha_holder, str) or alpha_holder not in selected
                or RIFTBEAST not in selected[alpha_holder]["traitApis"]):
            raise ValueError("the Alpha Mark holder must be a Riftbeast on this board")
        if not by_trait.get(RIFTBEAST, {}).get("active"):
            raise ValueError("the Alpha Mark requires an active Riftbeast breakpoint")

    effects = {api: [] for api in sorted(selected)}
    limitations = []
    three_stars = sum(star == 3 for star in stars.values())
    for entry in traits:
        if not entry["active"]:
            continue
        api, column = entry["api"], entry["column"]
        trait = snap.traits[api]
        if api == APEX_PREDATOR:
            continue
        if api == SOLAR:
            solar = _solar_effect(trait, column, three_stars)
            for unit_api in effects:
                effects[unit_api].append(deepcopy(solar))
            if three_stars >= tft.curve_at(trait["curve"]["NumThreeStarThreshold3"], column):
                limitations.append("Solar: in-combat ascension to four stars is not modeled")
            continue

        if api == PRIMAL:
            for unit_api in sorted(selected):
                effects[unit_api].append(primal_effect(snap, unit_api, blessings))
            entry["blessings"] = list(blessings)
            limitations.extend("Primal: " + _PRIMAL_LIMITATIONS[key]
                               for key in blessings if key in _PRIMAL_LIMITATIONS)
            continue

        if api in _SET19_NOTES:
            # Set 19: the board's own account replaces the one-unit notes.
            limitations.extend(f"{trait['name']}: {note}" for note in _SET19_NOTES[api])
        if entry["modeled"] and api not in hand:
            continue  # a unique trait its champion's driver models
        if api not in hand or not hand[api].get("modeled", True):
            note = _UNMODELED_NOTES.get(api, hand.get(api, {}).get("note")
                                        or "this trait's combat or economy effects are not modeled")
            limitations.append(f"{trait['name']}: {note}")
            continue

        for unit_api, unit in sorted(selected.items()):
            if api in _SET19_ASSIGNED:
                effect = _set19_effect(snap, api, column, hand, unit, selected, active, carry)
                if effect is not None:
                    effects[unit_api].append(effect)
            elif api in unit["traitApis"]:
                effect = tft.trait_spec(snap, api, column, hand, unit)
                if api == RIFTBEAST:
                    effect["riftbeast"] = unit_api == alpha_holder
                    effect.pop("note", None)
                if api in _SET19_NOTES:
                    effect.pop("note", None)
                effects[unit_api].append(deepcopy(effect))
            elif api in _TEAM_EFFECTS:
                effects[unit_api].append(tft.trait_spec(snap, api, column, _TEAM_EFFECTS, unit))

        if api in _SET19_NOTES:
            pass  # noted above
        elif api == RIFTBEAST:
            if alpha_holder == "TFT18_Scuttlecrab":
                limitations.append("Riftbeast: Scuttlecrab's Alpha team healing is not modeled")
            if entry["breakpoint"] >= 5:
                limitations.append("Riftbeast: overrun shops are not modeled")
            if entry["breakpoint"] >= 10:
                limitations.append("Riftbeast: bonus maximum team size is not modeled")
        elif api == "DA_Juggernaut18":
            for unit_effects in effects.values():
                for effect in unit_effects:
                    if effect["api"] == api:
                        effect.pop("note", None)
        elif hand[api].get("note"):
            limitations.append(f"{trait['name']}: {hand[api]['note']}")
        if api == LUNAR:
            limitations.append("Lunar: adjacent non-Lunar allies receive no bonus because hex positions are not modeled")

    if counts[SOLAR] >= 3 and counts[LUNAR] >= 3:
        limitations.append("Eclipse: the combined Solar/Lunar execute is not modeled")

    for entry in traits:
        prefix = entry["name"] + ": "
        if entry["active"]:
            limitations.extend(prefix + note for note in _COVERAGE_NOTES.get(entry["api"], ()))
            if entry["api"] == "DA_18_Summoner" and "TFT18_Zyra" in selected:
                limitations.append(prefix + "Zyra plant attacks use an assumed one-second cadence; live plant attack timing is not verified")
        notes = sorted({note[len(prefix):] for note in limitations if note.startswith(prefix)})
        entry["coverageNotes"] = notes
        entry["coverage"] = (_COVERAGE_KINDS.get(entry["api"]) or
                             ("unmodeled" if not entry["modeled"] else
                              "partial" if notes else "supported"))

    return {"traits": traits, "effects": effects,
            "limitations": sorted(set(limitations)), "alphaHolder": alpha_holder,
            "primalBlessings": list(blessings)}


def _frontline(spec):
    unit = spec["unit"]
    return unit["objective"] in ("tank", "fighter") or unit["kind"] == "Assassin"


def summarize(results, labels, *, details=True):
    """Summarize actual wins; HP, time and contributions are diagnostics."""
    if not results or len(results) != len(labels):
        raise ValueError("shared results need exactly one label for each encounter")
    if any(result["outcome"] not in ("win", "loss", "draw", "timeout") for result in results):
        raise ValueError("unknown symmetric encounter outcome")
    count = len(results)
    wins = sum(result["outcome"] == "win" for result in results)
    margin = math.fsum(result["allyHpFraction"] - result["enemyHpFraction"] for result in results) / count
    win_times = [result["duration"] for result in results if result["outcome"] == "win"]
    metrics = {"benchmarkWins": wins, "benchmarkCount": count, "benchmarkWinRate": wins / count,
               "benchmarkScore": 100 * wins / count,
               "benchmarkLosses": sum(result["outcome"] == "loss" for result in results),
               "benchmarkDraws": sum(result["outcome"] == "draw" for result in results),
               "benchmarkTimeouts": sum(result["outcome"] == "timeout" for result in results),
               "hpMargin": margin, "clearTime": math.fsum(win_times) / len(win_times) if win_times else DURATION,
               "damageDps": math.fsum(result["damageDps"] for result in results) / count,
               "frontlineTime": math.fsum(result["frontlineTime"] for result in results) / count}
    by_unit = {}
    for result in results if details else ():
        for unit in result["allies"]:
            row = by_unit.setdefault(unit["api"], Counter())
            for field in ("damage", "aliveTime", "damageTaken", "healing", "shielding", "allyHealing", "allyShielding", "attacks", "casts"):
                row[field] += unit.get(field, 0.0) / count
            row["dps"] += unit.get("dps", unit["damage"] / max(result["duration"], tft.TICK_S)) / count
            row["survived"] += bool(unit["alive"]) / count
    matchups = [{**label, **{field: result[field] for field in (
        "outcome", "duration", "enemyHpFraction", "allyHpFraction", "damage", "frontlineTime")}}
                for label, result in zip(labels, results)]
    return {"metrics": metrics, "units": {api: dict(row) for api, row in by_unit.items()}, "matchups": matchups}


class Evaluator:
    """Resolve champion specs and prepared actors for symmetric fights."""

    def __init__(self, snap, geometry="clump"):
        if geometry not in tft.GEOMETRIES:
            raise ValueError("unknown symmetric reference context")
        self.snap, self.geometry = snap, geometry
        self.item_fx = tft.load_item_effects(snap.set_no)
        self.templates, self.items = {}, {}
        self._forms = OrderedDict()
        self._prepared_actors = OrderedDict()
        self.stats = Counter()

    def spec(self, api, star, effects, items, alpha=False):
        items = tuple(sorted(items))
        signature = api, star, tft.json_hash(effects), alpha
        if signature not in self.templates:
            dummy = {"slots": [], "targetDebuffs": {}, "enemyDebuffs": {}}
            result = tft.cell_spec(self.snap, self.snap.units[api], star, self.geometry, [], dummy,
                                   DURATION, True, item_fx=self.item_fx)
            result.update(immortal=False, pressure=True, targetDebuffs={}, enemyDebuffs={}, traits=deepcopy(effects))
            for effect in result["traits"]:
                if effect["api"] == RIFTBEAST:
                    effect["riftbeast"] = bool(alpha)
            self.templates[signature] = result
        for item in items:
            if (api, item) not in self.items:
                self.items[api, item] = tft.item_spec(self.snap, item, self.item_fx, self.snap.units[api])
        result = dict(self.templates[signature], items=[self.items[api, item] for item in items])
        form = None
        if result["unit"]["hasForms"]:
            key = signature, items
            if key not in self._forms:
                probe = dict(result, dummies={"slots": [{"hp": 1.0, "armor": 0.0, "mr": 0.0}]})
                self._forms[key] = tft.engine().compose_fx(probe)["form"]
                while len(self._forms) > PREPARED_ACTOR_CACHE_LIMIT:
                    self._forms.popitem(last=False)
            else:
                self._forms.move_to_end(key)
            form = self._forms[key]
        result["unit"] = dict(result["unit"], form=form)
        if api == "TFT18_Nidalee" and form == "AD":
            result["unit"].update(kind="Assassin", range=result["kits"]["AD"]["stats"]["range"])
        return result

    def _placements(self, members, carry, tank, specs):
        def order(member):
            api = member["api"]
            unit = self.snap.units[api]
            return (0 if api == tank else 1 if unit["objective"] == "tank" else 2 if api == carry else 3, api)
        ordered = sorted(members, key=order)
        positions = {True: iter((*LANE_ORDER, 3, 1)), False: iter((*LANE_ORDER, 3, 1))}
        placements = []
        for priority, member in enumerate(ordered):
            front = _frontline(specs[member["api"]])
            lane = next(positions[front])
            placements.append((member, front, lane, priority))
        return placements

    def _combat_specs(self, members, effects, selected):
        if (not 1 <= len(members) <= MAX_BOARD_SLOTS
            or len({member["api"] for member in members}) != len(members)
            or slots_used(members) > MAX_BOARD_SLOTS):
            raise ValueError("candidate boards require one to nine distinct champions using at most nine slots")
        return {member["api"]: self.spec(member["api"], member["star"], effects[member["api"]],
                                         selected[member["api"]]["items"],
                                         bool(selected[member["api"]].get("alpha")))
                for member in members}

    def allies(self, members, effects, selected, carry, tank, *, prepared=False):
        allies = []
        specs = self._combat_specs(members, effects, selected)
        for member, front, lane, priority in self._placements(members, carry, tank, specs):
            api = member["api"]
            option = selected[api]
            alpha = bool(option.get("alpha", False))
            if prepared:
                key = (api, member["star"], tft.json_hash(effects[api]), tuple(sorted(option["items"])),
                       alpha, specs[api]["unit"]["form"], specs[api]["unit"]["kind"], front, lane, priority)
                if key not in self._prepared_actors:
                    entry = {"spec": specs[api],
                             "frontline": front, "lane": lane, "priority": priority}
                    self._prepared_actors[key] = tft.engine().prepare_actor(entry)
                    self.stats["actorsPrepared"] += 1
                    while len(self._prepared_actors) > PREPARED_ACTOR_CACHE_LIMIT:
                        self._prepared_actors.popitem(last=False)
                else:
                    self._prepared_actors.move_to_end(key)
                    self.stats["preparedActorsReused"] += 1
                allies.append(self._prepared_actors[key])
            else:
                allies.append({"spec": specs[api],
                               "frontline": front, "lane": lane, "priority": priority})
        return allies
