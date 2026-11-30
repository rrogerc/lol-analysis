# Writing a TFT unit driver

A driver is the shape of one unit's ability: who it hits, over how long, what repeats. Every number comes from the unit's data. This guide is what you need to turn a Set 19 stub into a real driver without rediscovering the engine. It describes the engine as it is in `tft/engine/src/`; where a rule is adopted rather than known, it says so.

Read sections 1 to 4 once. Sections 5 to 8 are reference. Section 9 is the workflow for a slice, section 10 the registry table.

## 1. The model in one page

**A fight** is one unit against a board of stat dummies, alone. There are no allies and no enemy champions. The unit attacks at its attack speed, each attack grants mana by its role, a full bar starts a cast, and the driver says what the cast does. Time advances from event to event (an attack, a queued effect, an incoming hit) with a tick every 0.25 s for everything continuous. Nothing is random: crit is an expected value (25% for 1.4x reads as 1.1x on every hit), and a chance in an ability's text becomes its expected value.

**The board** is six slots, indices 0 to 5, in this order: four frontliners, then two backliners.

| | slot 0 | slot 1 | slot 2 | slot 3 | slot 4 | slot 5 |
|---|---|---|---|---|---|---|
| line | front | front | front | front | back | back |
| clump (lane, row) | 2, 0 | 3, 0 | 4, 0 | 5, 0 | 2, 2 | 4, 2 |
| spread (lane, row) | 0, 0 | 2, 0 | 4, 0 | 6, 0 | 1, 2 | 5, 2 |

Slot 0 is a fixed benchmark tank (3000 health, 110 armor, 110 magic resist). The other frontliners are the median tank of the set at 2 stars, the backliners the median non-tank. The frontline is `nearby`, the backline is not. Every unit is ranked in both geometries; "clump" and "spread" differ only in where the slots stand. In a carry's or fighter's production fight every target also carries the team's permanent Sunder and Shred (30% each); the test bench leaves that off so a test sees the resists it wrote.

**The current target** is the first slot still standing, lowest index first (`f.target()`). When it dies the next one becomes the target. A unit with range 2 or less pays a half-second approach at the start and after each target's death (`meleeRepositionSeconds`; not in a tank's fight, and the test bench sets it to zero).

**Who an ability reaches** is the driver's choice among four rules. Pick by what the tooltip says:

- A stated radius ("within 2 hexes", "adjacent"): `f.within(radius, center, exclude_center)`. Distance between two slots is `|dlane| + |drow|`. From slot 0 the reach is:

  | radius | clump | spread |
  |---|---|---|
  | 1 | slots 0, 1 | slot 0 |
  | 2 | slots 0, 1, 2, 4 | slots 0, 1 |
  | 3 | slots 0, 1, 2, 3, 4 | slots 0, 1, 4 |
  | 4 | all six | slots 0, 1, 2, 4 |

  The epicenter is the current target unless you name one. It is never "the spot that catches the most enemies".
- A line, a cone, a pierce, anything with no stated radius: `helpers::line_through(f, target, count, exclude_target)`, Set 19's line rule. It reaches the enemy it is aimed at, then the rest of the standing frontline in the clump; spread out, that enemy alone. A stated length caps it at one enemy per hex (`Some(2.0)` for "a 2 hex line"), and `exclude_target` gives the others alone (a split off the bolt that struck the target, the rest of a cone beside the attack's own hit).

  The engine's own `f.aoe_all()` and `f.aoe(count, exclude_primary)` are Set 18's rule and return frontliners (`nearby` slots) only, in both geometries: the standing frontline in the clump (up to `count`), the current target spread out only while it stands in the frontline. Once the target is a backliner they return nobody, so a line through them aimed at it hits nothing. Set 18's drivers keep them (the golden fixtures pin them); Set 19's drivers use `line_through`.
- "The N nearest enemies", "N random enemies", a bounce to another enemy: `f.nearest(count)`. The current target first, then the rest in slot order, backline included, whatever the geometry.
- Everyone on the board: `f.alive()`.

**What a unit is scored on** follows the second word of its role:

| role | objective | the fight |
|---|---|---|
| Marksman, Caster, Specialist | carry | dummies never hit back; 30 s; ranked by time to kill all six, then damage |
| Fighter, Assassin | fighter | the four frontliners attack and cast back with the set's median numbers; the unit can die; 30 s; ranked by kill time, then damage before dying |
| Tank | tank | dummies cannot die; the frontline and two calibrated backline carries hit the unit, with constant Wound, Sunder and Shred on it; 60 s; ranked by how long it holds |

The unit's recommended-items table wins over its role when it names another one (`DA_RecommendedItemsTable_AttackFighter`): in 19.1 that makes Smeech, an Attack Specialist, a fighter. The snippet in section 2 prints the objective the unit ends up with.

So a tank's driver is judged on healing, shields, durability, resists, stuns (`f.stun` denies the stunned dummy's attacks) and bodies left behind. Its damage only breaks ties. A carry's driver is judged on damage and on reaching the backline.

**"Modeled"** means the unit has a registered driver. Every Set 19 shop unit has a real one, written by the slices of section 10 (each started from a stub that attacks and whose cast does nothing). What a driver does and does not capture goes in the unit's kit note (section 9), which the dashboard shows next to its builds.

## 2. Where a driver's numbers come from

Python (`tft.kit_spec`) resolves the unit's data at one star level into a `Kit`:

- `kit.stats`: base attack speed, armor, magic resist, mana, initial mana, range, crit.
- `kit.base_ad`, `kit.hp_star`: attack damage and health at this star (x1.5 and x1.8 per star).
- rows: every row of the unit's curve table at this star, by name. A row with no value at a star holds the last star's value.
- calcs: the ability's calculations (`MagicDamageCalc1`, `HealthCalc2`, `ShieldCalc1`, ...), each a list of terms with this star's coefficients.

A driver resolves the names it needs into ids once, in `new`, and reads them in the fight:

```rust
pub struct Example19 { radius: RowId, stun: RowId, dmg: CalcId }

fn new(k: &Kit, _u: &UnitSpec) -> Self {
    Example19 { radius: k.row("HexRadius"), stun: k.row("StunDuration"), dmg: k.calc("MagicDamageCalc1") }
}

fn cast(f: &mut Fight<Self>) {
    let reach = f.within(f.row(f.drv.radius), None, false);
    for d in reach.iter() {
        f.hit_ability(f.drv.dmg, Some(d), "ability", 1.0);
    }
    f.stun(&reach, f.row(f.drv.stun));
}
```

`k.row(name)` and `k.calc(name)` never fail: a name the kit lacks comes back as `RowId::MISSING` / `CalcId::MISSING`, and reading that id in the fight panics with the unit's name. That is the right failure for a row you depend on: a patch that drops it must not turn into a silent zero. For a row that is optional in the data itself, compare against `RowId::MISSING` or use `helpers::row_or`, and say why at the call.

### What a calc is

A calc is the data's own formula for one tooltip number. The engine folds its terms left to right at the unit's stats **now**: `f.calc(id)`. Each term has an operation (`add`, `override`, `multiply`, `divide`) and is one of:

- flat: a number.
- scaled: `coefficient * (scaling + preAdd) + postAdd`, where the scaling is
  - `AttackDamage`: the coefficient is the damage at base attack damage for this star and scales with the attack damage the unit has (120 at base AD is 180 at 1.5 times it);
  - `AbilityPower`: per 100 ability power (every unit starts with 100);
  - `HealthMax`, `Armor`, `MagicResist`, `BasicAttackDamage`: a fraction of that stat;
  - another calc of the kit (`PhysicalDamageCalc1`): chained;
  - `Stack`: a count the driver supplies;
  - anything else the data names (`AttackSpeed`, `ManaPerAttack`, `Level` in 19.1): the engine does not compute it. It reads as 0 unless the driver supplies it under that name.
- runtime: a value the driver supplies, under the term's row name or `"runtime"`.

Supplying values:

```rust
let stacks = f.drv.stacks as f64;
let v = f.calc_rt(f.drv.dmg, Runtime { values: &[("Stack", stacks), ("AttackSpeed", f.attack_speed())] });
```

The damage type comes from the calc's name: `Physical...` is physical, `True...` is true, everything else magic. `f.hit_ability` uses it; `f.hit_ability_typed` overrides it.

Data defects you will meet in 19.1, and what to do: a term whose row is missing from the table (`missingRow`: Graves' `PhysicalDamageCalc2`, Jax's `ShieldCalc1`) contributes 0, so the calc is wrong as it stands. Do not paper over it with a literal. Model the ability with that part at the data's value (zero), say so in the kit note, and report it: the fix is a `curve` entry in `tft/data/set19/19.1/overrides.json` with its source, which is not yours to edit. A term's `postAddRow` is ignored (the data's own card values leave it out).

### Listing a unit's text, calcs and rows

Run this from the worktree root with a unit's name, slug or api name. It prints the ability text, every calc with its terms, every row at 1/2/3 stars, the unique trait's rows, the extra abilities, related units (forms, summons) and the cast timeline.

```bash
python3 - "Elise" <<'EOF'
import json, sys
from tft import sim as tft

snap = tft.load_snapshot(19, "19.1")
unit = snap.unit(sys.argv[1])
raw = {u["apiName"]: u for u in snap.raw["units"]}

def show(title, entry, base=None):
    print(f"\n== {title}")
    if entry.get("stats"):
        print("   stats:", {k: v for k, v in entry["stats"].items() if v is not None})
    text = entry.get("desc") or (entry.get("ability") or {}).get("desc") or ""
    print("   text:", " ".join(text.split()))
    for name, calc in entry["calcs"].items():
        print(f"   calc {name.split('.')[-1]:<22} card values {calc.get('values')}")
        for term in calc.get("terms") or []:
            print("        ", {k: v for k, v in term.items() if k != "table"})
    for name, row in sorted(entry["curve"].items()):
        if base is None or base.get(name) != row:
            print(f"   row  {name:<34}", [tft.curve_at(row, s) for s in (1, 2, 3)] if row else row)

print(unit["api"], "| slug", unit["slug"], "| cost", unit["cost"], "|", unit["roleName"],
      "| resource", unit["resource"], "| objective", unit["objective"], "| driver", tft.driver_name(unit))
print("ability:", unit["ability"]["name"])
show("the unit's own kit", unit)
for api in unit["traitApis"]:
    trait = snap.traits[api]
    if trait["type"] == "unique":
        print(f"\n== unique trait {trait['name']} ({api}): rows reach the driver as Unique.<Row>")
        print("   text:", " ".join(trait["desc"].split()))
        for name, row in sorted({**trait["values"], **trait["curve"]}.items()):
            print(f"   row  Unique.{name:<27}", row)
for key, variant in unit["variants"].items():
    show(f"extra ability {key} (EXTRAS key)", variant, unit["curve"])
core = tft.api_core(unit["api"], snap.set_no).split("_")[0].lower()
table = raw[unit["api"]].get("curve")
for api, extra in snap.extras.items():
    if core in api.lower() or (table and raw[api].get("curve") == table):
        show(f"related unit {api} (EXTRAS key): {extra['name']}, {extra['ability']['name']}", extra)
        for key, variant in extra["variants"].items():
            show(f"extra ability {key} of {api} (EXTRAS key)", variant, extra["curve"])
timing = tft.load_cast_timing(snap.set_no).get("units", {}).get(unit["api"])
print("\ncast timing:", json.dumps({k: v for k, v in (timing or {}).items() if k != "source"}))
EOF
```

"card values" are the numbers the tooltip shows at 100 ability power and base stats, per star. They are your check that you read a calc right. A summon or form the name match misses (a trait's summon, say) is still reachable: `sorted(snap.extras)` lists every non-shop unit.

### The unit's unique trait

Nineteen Set 19 shop units carry a single-unit trait (type `unique`: Amumu's Emo, Nunu's Disco, Rakan's Boy Band, ...). It is always active while the unit is fielded, so it is part of the kit and **its driver models it**. Its rows are in the kit under a prefix, for any unit that has one, with no table to edit:

- `Unique.<Row>`: the trait's row read like a unit row, at the fight's star (holding the last column at or below it). A row the tooltip prints as "a / b / c" by star level reads a, b, c at 1, 2, 3 stars; a row with one value reads that value at every star.
- `Unique.<Row>@<column>`: one literal column of the row, for a row whose columns are not stars (a list of thresholds: `Unique.BreakpointToPoints@3`).

Most unique traits share the unit's own curve table, so the same row is also there under its plain name; five in 19.1 exist only on the trait (Dr. Mundo, Nunu, Rakan's clone rows, Sona, Teemo). Use the `Unique.` name when the number is the trait's: it says where it came from. Regular traits (origins and classes) are not a driver's business; the trait effects file handles them.

### Other units' kits: forms, summons, extra abilities

A driver that needs another unit's numbers declares it, and gets a full `Kit` for each at the fight's star:

```rust
pub struct Shifter19 { form: Arc<Kit>, bite: CalcId }

impl Driver for Shifter19 {
    const NAME: &'static str = "Shifter19";
    const EXTRAS: &'static [&'static str] = &["TFT19_Elise", "DA_Elise19_Spider"];

    fn new(_k: &Kit, u: &UnitSpec) -> Self {
        let form = u.kit("TFT19_Elise");            // Arc<Kit>: cheap to keep and to clone
        let bite = form.calc("MagicDamageCalc1");   // an id is only valid in the kit it came from
        Shifter19 { form, bite }
    }
}
```

An `EXTRAS` key is one of:

- the api name of any unit in the snapshot: a non-shop unit (`TFT19_Nidalee_Cougar`, `TFT19_Seraphine`, `TFT_Shyvana19`, `DA_19_Pentakill_Ghoul`, `TFT19_BaronNashor_Drum`) or another shop unit (`DA_Tibbers19`);
- the key of one extra ability (`DA_Elise19_Spider`, `DA_Rell19_3StarHorse`, `DA_Sona19_KDA`, `DA_SeraphineSuperstar19`): that ability's calcs, rows and stats laid over its owner's.

The kit carries `stats`, `base_ad`, `hp_star`, rows (its own unit's `Unique.` rows included) and calcs. In the fight:

```rust
let form = Arc::clone(&f.drv.form);
let value = f.calc_of(&form, f.drv.bite);                       // folded at the unit's current stats
helpers::hit_from(f, &form, f.drv.bite, f.target(), "bite", 1.0);  // f.hit_ability for another kit
let seconds = form.row_value(form.row("Duration"));
```

A key the snapshot does not have fails when the spec is built, with the driver and the key in the message. `u.kit` on a key you did not declare panics. Keep the `Arc`: a driver must stay `Send + Sync`, so no `Rc`.

For a transformation, `helpers::swap_base_stats(f, from, to)` replaces base attack damage, attack speed, armor and magic resist with the form's and keeps everything items and traits added. Health, mana and range are yours to set from what the ability says (`f.gain_max_hp`, `f.sheet.mana_max`, `f.sheet.range`).

`u.extra_stats(api)` (base stats only, every non-shop unit) is Set 18's older route and still works.

### Numbers stay data

No ability number is written in Rust. If the tooltip says "every 3rd attack" and the data carries a 3 (a row, the ammo count in `kit.stats.mana`, a calc), read it. A literal is allowed only when the data truly has no number for something the text states, and then it carries a comment quoting the text it came from:

```rust
/// "Every third attack" is spelled out in the ability text and has no curve row.
const DOUBLE_EVERY: i64 = 3;
```

An area radius that exists only in tooltip prose goes in the kit fragment instead (section 9), with the sentence as evidence; it then arrives as a row. Durations, counts, thresholds, percentages: always from rows or calcs. A row's units are whatever the tooltip format says (a "percent" row holds 0.3 or 30; a "percentMinusOne" row holds 1.3): check the card values and the text before using one.

## 3. The Driver trait

```rust
pub trait Driver: Clone + Sized + Send {
    const NAME: &'static str;                       // the struct's own name; do not change it
    const LANDS_AT_START: bool = false;
    const EXTRAS: &'static [&'static str] = &[];
    const OPENING_AT_START: bool = /* the registry's: true for Set 19 */;
    fn new(kit: &Kit, unit: &UnitSpec) -> Self;
    fn init(f: &mut Fight<Self>) {}
    fn cast_time(f: &Fight<Self>) -> f64 { f.default_cast_time() }
    fn cast_started(f: &mut Fight<Self>, lands: f64) {}
    fn attack(f: &mut Fight<Self>, target: usize) { f.hit_attack(target, 1.0, "auto"); }
    fn cast(f: &mut Fight<Self>) {}
    fn tick(f: &mut Fight<Self>) {}
    fn hit(f: &mut Fight<Self>, attacker: Option<usize>, damage: f64) {}
    fn kill(f: &mut Fight<Self>, target: usize) {}
    fn target_changed(f: &mut Fight<Self>, old_target: usize, new_target: usize) {}
    fn died(f: &mut Fight<Self>) {}
    fn event(f: &mut Fight<Self>, tag: u32) {}
}
```

The driver is a plain struct: ids resolved in `new`, plus whatever state the ability keeps (a counter, a deadline). It is built once per kit and **cloned for every fight**, so state set in `new` is the state every fight starts from. The hooks are associated functions that get the whole fight; the driver's own state is `f.drv`.

| hook | when it runs |
|---|---|
| `new` | Once per kit, before any fight. Resolve rows and calcs; read `unit.kit(...)`. No fight exists yet. |
| `init` | Once, at the start of each fight, before the first event. Passives that start with combat: a stat bonus, omnivamp, `f.no_attacks`, a first `f.after`. The sheet the dashboard shows is read right after it, all of it for a Set 19 driver: a form, a bar or an omnivamp the fight changes later (Elise's Spider bar, Nidalee's Cougar bar, Mordekaiser's ultimate) is not shown as an opening stat. `Driver::OPENING_AT_START` decides this; the registry turns it on for every driver `set19_drivers!` lists, so no slice sets it. Set 18's drivers keep their old sheet (crit, precision, omnivamp, form and the mana bar as they stand after the whole fight, `enumerate::run_fight_raw`), which the golden fixtures pin. |
| `attack` | Every basic attack, after the engine has counted it, advanced per-attack item stacks and granted attack mana. The default deals the attack. Override it for attack replacements, on-attack effects, counting. |
| `cast_time` | When a cast begins. Return the ability's own channel length from a row, or leave the default (the cast timeline, or 0.25 s). |
| `cast_started` | When a cast begins, after the engine has opened the cast window. `lands` is how long until `cast` runs. For effects that hold during the animation (untargetable while leaping). |
| `cast` | When the ability takes effect: after the animation, or at the start of the cast with `LANDS_AT_START`. This is where almost every driver lives. |
| `tick` | Every 0.25 s, after the engine's own tick work (mana regen, burns, damage over time, shields) and before the tick's "is the bar full" check. Timers, decays, per-second passives. |
| `hit` | Each time the unit takes damage, after it is applied and before the engine checks for death. `damage` is post-mitigation. Reactive effects: a shield that breaks, a threshold crossed, a death prevented (restore `f.hp` here and the unit lives). There is no hook before the damage lands: a flat reduction per hit is modeled here by giving part of `damage` back with `helpers::give_back` (to health first, then to the shield that took it, counted as mitigated), and the note says so. Attacks that cannot target the unit are not given back: that is `f.untargetable_by_attacks` (section 4). |
| `kill` | When a dummy dies to the unit's damage. |
| `target_changed` | A melee unit arrives at its next target after the old one died. Only with the approach delay on; see Brambleback and Akali for abilities that continue on arrival. |
| `died` | The unit falls. Leave a body behind (`f.add_body`) or count an on-death effect. |
| `event` | Something queued with `f.after(delay, tag)` comes due. |

Slice-private tags: `const NAME_THING: u32 = 1;` at file level, prefixed with the driver's name, private.

### One attack, in order

1. The engine counts the attack, records an `attack` event, advances per-attack item stacks.
2. It grants attack mana: the role's (Assassin, Fighter, Marksman 10; Caster 7; Tank 5; Specialist 0) plus items'. Nothing during a mana lock, nothing for a unit without a mana bar.
3. `attack` runs.
4. If the bar is now full, a cast starts: at once without a cast timeline, at the end of the attack's recovery with one.
5. The next attack is one attack period later, at the attack speed the unit has now.

So an `attack` hook sees the mana of this attack already on the bar. An attack-speed buff applied in `cast_started` counts from the next attack. One applied in `cast` counts from the next attack only with a cast timeline (the window ends in a fresh attack, timed at the speed of that moment); without one, the cast starts in step 4, step 5 times the next attack before the ability lands, and the buff counts from the attack after it.

### The cast window and the mana lock

A cast begins when the bar is full (or a cast was requested, section 5) and the unit has a target and is not walking. The engine then:

- takes the bar's cost and keeps the overflow, up to one bar;
- calls `cast_time`, opens the window by writing `f.casting_until` (no attacks before it) and `f.lock_until` (no mana before it);
- calls `cast_started`, then runs `cast` when the ability lands.

How long the window is depends on what the unit has on file:

| the unit has | `cast_time` | attacks held | mana locked | `cast` runs |
|---|---|---|---|---|
| a cast timeline | the default | animation + channel | the same, or the timeline's `manaLock` if that is longer and its rule is a fixed one | at the timeline's `effectAt` (0.25 s in when the entry has none) |
| a cast timeline | the driver's own `T` | the longer of `T` and the window | the same, or `manaLock` as above | after `T` (at once for `T = 0`) |
| no timeline | the default | 0.25 s | 1 s from the start of the cast | after 0.25 s |
| no timeline | the driver's own `T` | `T` | `T` + 1 s (1 s for `T` up to 0.25) | after `T` |

86 of Set 19's 94 units have a timeline in `tft/data/set19/cast-timing.json`. The bench's `run` and `spec_for` leave timelines out unless you pass `timed=True`, so tests see the "no timeline" rows by default. With `LANDS_AT_START`, `cast` runs when the cast begins, whatever the row. After a window the next attack starts fresh: with a timeline it lands its attack delay after the window ends.

The engine never overrules what a driver writes to `f.casting_until` or `f.lock_until` afterwards. That is how every longer lock is done, and the unit's timeline entry (`lockRule`, printed by the snippet) says which applies:

| `lockRule` | meaning | who does it |
|---|---|---|
| `castAnimation`, `channel`, `untilEffectEnds` | a fixed time from the start of the cast | the engine, from the file |
| `effectDuration` | locked while the effect runs | the driver: `helpers::hold_mana(f, duration)` in `cast` (Set 18: Tristana, Vi, Brambleback) |
| `shieldHolds` | locked while the shield stands | the driver: `helpers::shield_lock` in `cast`, `shield_lock_broke` in `hit` (Set 18: Rammus, Ornn, Malphite) |
| `empoweredAttacks` ("the next N attacks ...") | locked until they are spent | the driver: `f.lock_until = 1e9` in `cast`, `f.lock_until = f.t` on the last one (Set 18: Xayah, Murkwolf, Shen, Azir; Set 19: below) |

An effect-long lock counts from when the ability lands (`f.t` inside `cast`), not from the start of the cast. These rules come from TFTraits' timelines, a third party: adopted, not verified in game. Follow the entry; if the ability text contradicts it, follow the text and say so in the note. Where this repository has corrected an entry, cast-timing.json lists the change and its reason under `_corrections` (Gragas' shieldHolds is an effect-long lock: his ability has no shield), so a re-transcription does not silently undo it.

**Empowered attacks, Set 19's convention.** TFTraits marks no Set 19 unit `empoweredAttacks`, where it marked every such Set 18 unit, so the rule is applied to every "next N attacks" kit and recorded in `_corrections`: Ashe, Briar, Graves, Twisted Fate and Vayne. The driver:

- locks the bar in `cast`: `f.lock_until = 1e9`;
- on the last empowered attack releases it, `f.lock_until = f.t` (that attack's own mana came in before the hook, so it grants none), and ends any bonus attack speed, `f.as_extra_until = f.t`;
- grants a bonus attack speed for those attacks in `cast_started`, not `cast`: without a cast timeline the engine times the first of them right after the attack that filled the bar, before the ability lands ("One attack, in order", above).

A kit whose attacks are replaced for a time rather than a count (Mordekaiser's slams, Kayle's swords, Gragas' bonus damage) holds the effect-long lock instead.

A channel that plays out over time sets `LANDS_AT_START`, returns its length from `cast_time`, starts in `cast` and spreads its effect through `tick` or `f.after` (Aphelios, Sett, Fiddlesticks, Pebbles).

## 4. The Fight API

`f` is `&mut Fight<Self>`. Dummies are addressed by slot index (`usize`); a set of them is a `Sel` (`iter()`, `len()`, `is_empty()`, `get(i)`, `last()`, `take(n)`, `Sel::one(i)`). Sources (`src`) are `&'static str` labels: they name the lines of the damage breakdown and the events of the trace, so give each distinct part of the ability its own.

### Targets

| call | meaning | see |
|---|---|---|
| `f.target()` | the current target, `None` when all are dead | everywhere |
| `f.alive()` | every standing dummy | Alune (full moon) |
| `f.alive_of(&sel)` | the members of a selection still standing | Diana |
| `f.within(radius, center, exclude_center)` | standing dummies within `radius` hexes of the target (or `Some(center)`) | Ahri, Rammus, LeBlanc, Karma |
| `f.aoe(count, exclude_primary)`, `f.aoe_all()` | Set 18's line rule, frontliners (`nearby`) only: the standing frontline in the clump, the target spread out only while it is a frontliner, nobody once it is a backliner. Set 19 drivers use `helpers::line_through` (below) | Ashe, Lux, Yunara |
| `f.nearest(count)` | the target, then the next nearest, any line | Alune, Fiddlesticks, Teemo |
| `f.adjacent(attacker)` | enemies in melee reach of the unit: the packed frontline in the clump, the attacker (or the target) spread. For a tooltip's "adjacent enemies" prefer `f.within(1.0, ...)` | the engine's thorns (`fight.rs`) |
| `f.min_by(&sel, \|d\| d.hp)` | the first minimal dummy by a key | Murkwolf, Rengar |
| `f.d(i)`, `f.dm(i)` | the dummy: `hp`, `max_hp`, `armor`, `mr`, `alive`, `is_tank`, `burning(t)`, `dots` | KhaZix, Akali |
| `f.dm(i).mark`, `.mark_times` | driver scratch on a dummy (a flag, a list of times); reset when the slot's occupant changes | Soraka, Morgana |
| `helpers::line_through(f, target, count, exclude_target)` | Set 19's line rule (section 1): `target`, then the rest of the standing frontline in the clump (`f.aoe_around`), `target` alone spread out; at most `count` in all; the others alone with `exclude_target`. A fallen `target` still anchors the rest | Kayn19, Annie19, Aphelios19 |

Select before you deal damage when the ability's targets are fixed at cast time: a lethal first hit moves `f.target()` (LeBlanc, Kayle, Yunara do this).

### Damage

| call | meaning | see |
|---|---|---|
| `f.hit_ability(calc, target, src, mult)` | ability damage: the calc now, times `mult`, typed by the calc's name. Returns the hit's post-mitigation amount before it is capped at the dummy's health: an overkill returns more than the dummy had left (what landed is the health it had), a dummy already down returns 0 | Ahri |
| `f.hit_ability_typed(calc, target, src, mult, dtype)` | the same with an explicit type | Draven |
| `f.hit_attack(target, mult, src)` | a basic attack's damage (`mult` times attack damage), with crit | Kayle, ElderDragon |
| `f.dot_ability(calc, target, duration, src, mult)` | the calc's value spread evenly over `duration` | Cassiopeia, Kennen |
| `f.dot(total, duration, dtype, target, src, true)` | raw damage over time | Ashe (max-health share) |
| `f.deal(amount, dtype, target, src, Deal::ABILITY)` | raw pre-mitigation damage; returns what `hit_ability` returns, the post-mitigation amount uncapped by the dummy's health. `Deal::ATTACK` is a basic attack's mode; an ability hit that should apply on-attack item effects writes the mode out: `Deal { applies_on_attack: true, applies_on_spell: false, ..Deal::ABILITY }` | Draven (cash-out), Scuttlecrab (dance) |
| `f.simulated_attack(target)` | an ability hit that counts as an attack for per-attack stacks | Aphelios |
| `f.execute(target, src)` | remove a dummy outright (never an immortal one) | Gnar, ElderDragon |
| `f.calc(id)`, `f.row(id)` | read numbers | everywhere |
| `f.calc_rt(id, runtime)` | a calc with values the driver supplies (section 2) | `kit.rs` tests; no Set 18 driver needed one |
| `f.calc_of(&kit, id)`, `helpers::hit_from`, `helpers::dot_from` | the same for a kit from `EXTRAS` | section 2 |

Every damage call applies the target's resists (with sunder and shred), then damage amp, and credits the breakdown. Ability damage crits only with Precision (an item or trait); attack damage always carries the crit expected value. A damage-over-time source that should count as discrete hits for item procs needs a `dotCritPeriods` entry in the kit fragment (section 9).

### Effects on dummies

| call | meaning | see |
|---|---|---|
| `f.stun(&sel, seconds)` | stun, knock up, any hard control: the dummy's attacks in the window are denied | Leona, Amumu |
| `f.sleep(&sel, duration, threshold, fraction)` | sleep that damage wakes | Lillia |
| `f.sunder(i, pct, dur)`, `f.shred(i, pct, dur)` | armor / magic resist reduction by a fraction; the strongest active one applies | Kayle |
| `f.dm(i).armor_flat += x`, `.mr_flat += x` | flat resist strip, permanent | Xayah, Gnar, Pebbles |
| `f.burn(i, pct, dur, false)` | burn: a share of max health per second as true damage | Brambleback |
| `f.reave_mana(i, amount)` | raise the dummy's next cast cost | Sentinel |
| `f.dm(i).ad`, `.as_`, `.ability` | what the dummy hits back with (attack damage, attacks per second, damage per cast), writable: a steal or a weaken scales them. Only matters where dummies hit back | |
| `f.captivate(&sel, seconds)` | Captivate: marks the standing dummies Captivated until `f.t + seconds` (a longer one already running is kept), and records a `captivate` trace event per slot | Katarina19, Thresh19, Vladimir19 |
| `f.captivated(i)`, `f.captivated_count()` | whether slot `i` is Captivated now; how many standing dummies are | Thresh19, Vladimir19 |

Wound and movement slows do nothing to a dummy. Leave them out and say so in the note.

**Captivate** (Set 19's Classical units: Jhin, Katarina, Nasus, Renata Glasc, Samira, Thresh, Vladimir; no other unit's text or variant Captivates) is a state, not a control: a Captivated dummy keeps attacking. Call `f.captivate` wherever the ability text Captivates, for the duration its row gives (`CaptivateDuration` and the like); call it whether or not Classical is active, since the trait code, not the driver, decides what Captivation does. Captivate after the hit that comes with it, so an enemy that hit kills is not Captivated (and throws no roses). With Classical active (`DA_Virtuosos19` in the cell's traits) the engine applies the trait's text: a Captivated enemy's attacks and spells deal `CaptivateDamageReduction` less, the unit's damage amp grows by `DAFromCaptivating` for every `SecondsPerDA` of Captivation (each Captivated enemy's seconds counted, checked every 0.25 s tick), and from Classical (4) a Captivated enemy's death heals the unit `VirtuosoHeal` of its max health. The state lives per slot for the whole fight and is not shared with other units in team encounters.

How the seven read their text: Katarina, Renata Glasc and Vladimir's cast Captivate whom they hit (Renata's long duration needs a star level above the board's 2-star enemies); Jhin's violins Captivate his target on every attack; Nasus' field Captivates, each pulse, the enemies in it with less max health than he has; Thresh's passive takes the farthest free enemy every `CaptivateTimer`. Samira's is on critical strikes, and crit is an expected value, so she counts them: each hit that can crit adds her crit chance, and each whole crit Captivates. Vladimir's passive Captivates every debuffed enemy, read from the debuffs a dummy carries (Sunder and Shred, timed or standing, flat resist strips, Burn, Mana Reave): a production board's standing team Sunder and Shred make every enemy debuffed from the start.

### Traits the unit fights with

The cell's active traits (the "low" or "high" context, or none) are the engine's to apply; a driver only asks about one when the ability's own text depends on it, as in an "<Trait> Upgrade:" line (`TFTConditionalStyle tag="Set19.Trait.EDM.TwoPieceActive"`, `"...Heartsteel.SelectedANDUpgradeTierIsActive"`).

| call | meaning |
|---|---|
| `f.trait_upgrade(api) -> bool` | the unit's "<Trait> Upgrade" line applies: the trait is active and its `abilityUpgrade` row in `tft/data/set19/trait-effects.json` is above zero at this breakpoint. EDM (`DA_EDM19`): at 2. Heartsteel (`DA_Heartsteel19`): from its first Bias (3) on, the fighting unit taken as the chosen Bias |
| `f.trait_level(api) -> Option<f64>` | the breakpoint simulated (a unit count; K/DA's is a star count), or None when the trait is not active |
| `f.trait_column(api) -> Option<usize>` | the trait's curve column at that breakpoint (1 is its first level), or None |

`api` is the trait's api name (`DA_EDM19`), not its display name. Each is a scan of the cell's few traits: read it once in `init` and keep the answer in the driver's state. Prefer `trait_upgrade`: the assumption of which unit is the Heartsteel Bias is made in one place. So an upgrade is off in the bare context and wherever the trait sits below its breakpoint (Heartsteel (1)), and on from it (EDM (2); Heartsteel (3), (5), (7)). The upgrades wired: EDM's Jax19 and Vi19; Heartsteel's Kayn19, Sett19, Ezreal19, Alune19, KSante19, Yone19, Aphelios19, and Sona19's Heartsteel variant (off in all her own cells: Heartsteel is not one of her traits). An upgrade's numbers are its rows (`HeartsteelStan_*`, `EDM*`), like the rest of the ability.

**Encore** ("When Encore champions fire projectiles with their Abilities, they fire an extra one with reduced effectiveness") is also a driver's to fire: `f.fx.encore` is the effectiveness (0.25 at Encore 2, 0.5 at 4, 0 without Encore; a plain field, read it where you fire). The convention: the extra projectile is one more of the ability's own projectile, fired with it at the same enemies, dealing `f.fx.encore` times the projectile's damage, under the source label `"encore"`; when the projectile does more than damage (a disc that stacks, a stream that credits a kill) the extra one does it too, at that effectiveness where it is a number. What counts as the projectile is the text's: Ezreal19's detonation (missile and blast), Jhin19's empowered fourth shot (his violins are summons, his other attacks attacks), Lucian19's shot, Neeko19's confetti stream, Taliyah19's rock (her surf is not a projectile), Varus19's hail of arrows, Yuumi19's disc.

### The unit's own body

| call | meaning | see |
|---|---|---|
| `f.hp`, `f.max_hp()`, `f.hp_frac()`, `f.alive_unit` | health now | Sett, Murkwolf |
| `f.heal(amount, src)` | heal: items' healing and shielding amp multiplies it first (Set 19's Crownguard, +25%), then Wound cuts it, capped at missing health; returns what landed | Yorick, Vi |
| `helpers::heal_over_time` + `tick_heal` | a heal spread over a window | Kobuko, Hecarim |
| `f.shield(amount, duration, src, decays)` | a shield, multiplied by the same items' amp as `f.heal` (a decaying one decays from the amplified amount); returns its index to watch | Kennen, Camille |
| `helpers::track_shield`, `shield_broke` | tell a spent shield from an expired one | Diana |
| `f.buff_resists(armor, mr, duration)` | timed bonus resists | Rammus |
| `f.armor_extra`, `f.mr_extra` | bonus resists the driver adds and removes itself | Leona |
| `f.buff_durability(pct, duration)` | timed damage reduction | Vi, Scuttlecrab |
| `f.gain_max_hp(amount)` | bonus max health, filled | Krug, Gnar |
| `f.untargetable(duration)` | dummies cannot hit the unit: their attacks are denied and their spells wait for the window to end | ElderDragon |
| `f.untargetable_by_attacks(duration)` | the dummies' attacks cannot target the unit (each one in the window is denied, counted in `denied`, and grants its dummy no mana) while their spells still land: "untargetable by attacks". Shared team fights know only full untargetability and read this window as that | AkaliTrueDamage19, Gwen19, Evelynn19 |
| `f.cc_immune_until` | crowd-control immunity (shared fights) | Vi |
| `f.add_body(hp, armor, mr, name)` | from `died`: a summon that holds the enemies after the unit falls | Yorick, Krug |
| `f.heal_ally(x)`, `f.heal_allies(x, n)`, `f.shield_ally_for(x, dur)` | effects on allies: counted in the result, not simulated | Alistar, Ivern |

### Stats, mana, time

| call | meaning | see |
|---|---|---|
| `f.ad()`, `f.ap()`, `f.attack_speed()`, `f.armor_now()`, `f.mr_now()` | stats now, everything included | Aphelios |
| `f.buff_as(pct, duration)` | bonus attack speed for a while (one such buff at a time) | Tristana, Vi |
| `f.as_extra`, `f.as_extra_until` | the same fields, for stacking or open-ended buffs (`1e9`) | Ezreal, Xayah |
| `f.ad_extra`, `f.ap_extra` | bonus attack damage (a fraction of base) and ability power (points) the driver adds, and removes if it is temporary | Brambleback, Kennen, Veigar (kills) |
| `f.ap_stack += points` | ability power from a stacking source | Gromp |
| `f.amp_extra` | bonus damage amp | |
| `f.sheet.omnivamp`, `.crit_chance`, `.precision`, `.range`, `.mana_max`, `.base_ad`, `.base_as` | the sheet, writable | Morgana, Murkwolf |
| `f.mana`, `f.gain_mana(x)`, `f.gain_mana_opt(x, false)` | the bar itself (`f.mana += x` bypasses the lock and the mana multiplier); mana that respects both; mana that ignores the lock (a refund) | Sett, KhaZix, Ashe |
| `f.lock_until`, `f.casting_until` | the mana lock and the attack hold (section 3) | Xayah, Pebbles |
| `f.request_cast()`, `f.time_bar`, `f.no_attacks` | resources that are not mana (section 5) | |
| `f.after(delay, tag)` | queue `event(f, tag)`; due events run before anything else at that instant | Aphelios, Sett |
| `f.t`, `f.duration`, `f.clump`, `f.pressure` | the clock, the horizon, the geometry, whether dummies hit back | Draven, Sivir |
| `f.sheet.star`, `f.sheet.form`, `f.unit.api`, `f.unit.resource` | what is fighting | Kayle |
| `f.fx.*` | what items and traits composed (read only, with care) | Pebbles |

A timed stat bonus you add yourself must be removed yourself, by a deadline checked in `tick` (Brambleback) or by a queued event. `1e9` is the engine's "until further notice".

Summons that attack are modeled as the summoner's own damage on a schedule the driver keeps (Zyra: a list of volleys paid out in `tick`; Azir and MamaBeak: extra damage riding on the unit's attacks). Summons that tank are bodies (`f.add_body`). A summon's own numbers come from its kit (`EXTRAS`).

## 5. Set 19: resources, cost 7, Hybrid

**Resources.** The role's `resourceType` reaches the fight as `f.unit.resource`, and only `Mana` has a mana bar.

| resource | units in 19.1 | what the engine does | what the driver does |
|---|---|---|---|
| `Mana` | 89 | fills the bar from attacks, regeneration and damage taken; casts when full | the ability |
| `Time` | Smeech | fills `f.time_bar` by the clock, `ResourcePerSecond` (1 without the row) per second up to `kit.stats.mana`, then starts a cast like a full mana bar would | the ability, in `cast` |
| `Ammo` | Gnar, Jhin | no bar, never casts | counts attacks in `attack` (`helpers::Every`) and replaces the Nth |
| `None` (Role.Manaless) | Kennen, Olaf | no bar, never casts | everything in `attack`, `tick`, `hit`, `died` |

For every resource but Mana the fight opens with `f.sheet.mana_max == 0`: attack mana, mana regen and mana items do nothing, and `cast` never runs unless something asks. The data's number is still there: `f.kit.stats.mana` is the ammo count or the bar's length, and `f.kit.stats.initial_mana` what the data starts it at. An Ammo, Time or None unit also opens with `f.mana` at that starting number (held to the bar's length), with none of the items' combat-start mana (Blue Buff's 10, Protector's Vow's); the opening sheet still reports the composed `manaStart`. The data does not say whether an ammo bar counts up to full or down to empty, so which attack is the special one is the driver's to settle from the ability text, and to state in the note.

A driver that runs its own resource and wants a real cast (the cast window, the cast count, the `cast` hook) calls `f.request_cast()`. The cast then starts exactly where a full mana bar's would: at the unlock point of the attack in progress when called from `attack`, otherwise at the next tick or arrival that finds the unit free. `helpers::Meter` is a bar to feed from `tick` or `attack`.

The Time rule is provisional in two places the data does not settle: the bar keeps filling during the cast window and under a mana lock (the text gives a period, "Every 4 seconds, cast"), and no mana item speeds it. A driver can hold or adjust the timer by writing `f.time_bar`.

**A Specialist on Mana** (Nunu, Sona) has a bar and gets nothing for it from the engine: Specialists have no attack mana ("Specialists generate resources in a unique way"). The driver grants the mana its kit describes with `f.gain_mana` from `tick`, `event` or `attack`. A calc that scales with `ManaPerAttack` takes it from the driver: `("ManaPerAttack", f.sheet.mana_per_attack + f.fx.mana_per_attack)`.

**A unit that cannot attack**: set `f.no_attacks = true` in `init`. No attacks happen at all: no attack events, no attack mana, no per-attack item stacks, no `attack` hook. Casts are untouched.

**Cost 7** (Baron Nashor, Rakan, Smeech, Sona) changes nothing for a driver. They are simulated at 1 and 2 stars like 4- and 5-costs. Many of their rows carry joke values at 3 stars; those are never read.

**Role.Hybrid** (Gnar) is a label: `f.unit.attack` is false for it, and the unit is a carry like any Specialist.

**Names.** A unit is looked up by api name, slug, display name or the champion part of its api name: `snap.unit("ahri")`, `snap.unit("DA_19_Ahri")`, `snap.unit("akalikda")`. "Akali" alone is two units and an error. Slugs are the display name reduced to lowercase letters and digits (`nunuwillump`, `drmundo`, `seraphine`), except the two Akalis: `akalikda` and `akalitruedamage`.

## 6. Float determinism

The golden fixtures pin the engine's output bit for bit, and a dev build must compute what the release build computes. The rules:

- No fast-math, no `mul_add`, no `powi` / `powf` in place of explicit multiplications. Write `a * b + c` as `a * b + c`.
- Keep one order of operations. `(a + b) + c` and `a + (b + c)` are different numbers; pick the order the formula reads in and leave it.
- Use the `pyf` helpers where a comparison or a rounding decides something: `pymax(a, b)` and `pymin(a, b)` keep the first operand on a tie and never let NaN win; `pyint(x)` truncates toward zero (a row holding a count: `pyint(f.row(id))`); `pyround(x)` rounds half to even; `pysum(iter)` is a compensated sum for adding many terms.
- Compare times with the engine's tolerance: `f.t >= deadline - 1e-9`.
- Never iterate a `HashMap` in a fight (its order changes from run to run). Keep per-target state in arrays or `Vec`s indexed by slot.
- No randomness, no clocks, no threads. A chance is an expected value; "between 1 and 4 per attack" is its mean, said so in the note.
- A count that comes from a division needs a guard against `2.9999999999999996` (see Aphelios' `+ 1e-9` and its comment).

## 7. Testing a driver

Tests are Python, in `tft/tests/test_s19_<slice>.py`, on the Set 19 bench: `from tft.tests.helpers19 import ...`. The bench pins the 19.1 snapshot and mirrors the Set 18 one (`tft/tests/helpers.py`) name for name.

| helper | what it gives |
|---|---|
| `run(name, star=2, items=(), fx=(), geometry="clump", dummy=None, duration=None, pressure=None, driver=None, timed=False)` | one traced fight: `(sheet, result)` |
| `sim(name, items, star, geometry, ...)` | the same through the public path, with the cast timelines, no trace |
| `spec_for(name, ...)` | the spec `run` would simulate, to edit first; then `ENGINE.simulate(spec, True)` or `carry_result(spec)` |
| `events(result, kind, src, target)` | trace events filtered |
| `uniform_board(hp, armor, mr)` | the standard six slots at stated numbers (default: unkillable, no resists). They still hit back in a fighter's or tank's fight: pass `pressure=False` to `run` when you are pinning damage |
| `immortal(DUMMY)` | the real board, unkillable |
| `one_hitter(pre, period, attackers)` | unkillable dummies that hit for a known amount |
| `generic_targets(target_hp=, target_armor=, target_mr=, target_count=, incoming_dps=, ...)` | synthetic targets with staggered pressure |
| `fixture(name, hp=(...), geometry=, duration=)` + `flat(spec, calc, value)` + `rows(spec, Row=value)` | the unit with its own driver and everything else neutral (no attack damage, every calc zero, a full bar, three targets), to test shape with numbers you choose. The full bar means nothing to a unit whose resource is not mana |
| `kit(name, star)` | the kit as the engine gets it: `["rows"]`, `["calcs"]`, `["stats"]`, `["baseAd"]`, `["hpStar"]` |
| `calc(name, calc_name, star, ad=, ap=, runtime=)` | one calc folded by the engine at stats you choose |
| `fx_of(name, items=...)` | what items and traits compose for the unit |

`timed=False` (the default of `run` and `spec_for`) drops the cast timelines, so a cast takes the flat 0.25 s and locks mana for 1 s: simplest for arithmetic. `timed=True` uses `cast-timing.json`, as production does. `fx=[{...}]` adds a synthetic item: `{"startingMana": 100}` to cast at once, `{"precision": 1}`, `{"adds": [["ap", 50.0]]}`, `{"stats": [["asPct", 0.5]]}`.

**The trace** is a list of `(t, kind, amount, target, src, hp)`:

| kind | means | fields |
|---|---|---|
| `attack` | a basic attack begins | target |
| `damage` | damage dealt | post-mitigation amount, target slot, src |
| `cast` | a cast begins | amount is the mana on the bar |
| `land` | the ability takes effect (`cast` hook) | |
| `kill` | a dummy died | target, src of the killing blow |
| `take` | the unit took damage | post-mitigation amount, attacker slot |
| `heal`, `shield` | on the unit | amount, src |
| `died` | the unit fell | |
| `move`, `arrive` | melee approach | target |

`hp` is the unit's health after the event. The result also has `total`, `breakdown` (damage by src), `casts`, `castTimes`, `attacks`, `killTime`, `left` (health left per slot), `aliveTime`, `healed`, `shielded`, `denied`, `ccTime`, `allyHeal`, `allyShield` and `probe` (`mana`, `lockUntil`, `castingUntil`, `maxHp`, ...).

To read a fight in the terminal:

```bash
python3 - <<'EOF'
from tft.tests.helpers19 import run, uniform_board
sheet, res = run("ahri", dummy=uniform_board(), duration=10.0)
for event in res["trace"]:
    print("%7.2f %-7s %9.1f %3d %-16s hp %.0f" % event)
print({k: res[k] for k in ("total", "casts", "castTimes", "attacks", "breakdown")})
EOF
```

`python3 cli.py tft sim "<name>" --set 19 --star 2 --trace` prints the same with the production board and the fight's setup, but `cli.py` imports the League engine too, so it needs `./web/ops/build-engine.sh builds` run once in the worktree.

**What each driver's tests must include.** At least:

1. One test that pins a number computed by hand from the data. Write the arithmetic in the test from the tooltip's card values, as a literal, not by calling the engine for the expected value. The shape, with `N` standing for the card value you read off the snippet's output:

   ```python
   def test_first_cast_deals_the_two_star_number(self):
       # <Calc> is N per 100 ability power at 2 stars; no resists, no amp
       _, res = run("<unit>", fx=[{"startingMana": 500}], dummy=uniform_board(), duration=2.0, pressure=False)
       hit = events(res, "damage", "<src>")[0]
       self.assertAlmostEqual(hit[2], N)
       # and through 50 magic resist: N * 100 / 150
       _, res = run("<unit>", fx=[{"startingMana": 500}], dummy=uniform_board(mr=50.0), duration=2.0,
                    pressure=False)
       self.assertAlmostEqual(events(res, "damage", "<src>")[0][2], N * 100 / 150)
   ```

   Set 18's version of this is `TestDamage.test_magic_damage_through_first_target_resist`: "Ahri's 2 star orb deals 640 magic damage before the first target's 110 MR", asserted as `640 * 100 / 210`. Use `uniform_board` or `generic_targets` for known resists. Do not hard-code the real board's median resists: they move when a unit's stats are corrected. Slot 0's 3000 / 110 / 110 is fixed and safe. For attack damage remember the crit expected value (`* (1 + 0.25 * 0.4)` at base crit) and star scaling (x1.5 per star).
2. One test that pins the shape: how many targets in each geometry, which slots, when the hits land, how often it casts, that a lock holds.

   ```python
   def test_the_blast_reaches_two_hexes(self):
       for geometry, slots in (("clump", {0, 1, 2, 4}), ("spread", {0, 1})):
           _, res = run("<unit>", fx=[{"startingMana": 500}], geometry=geometry, dummy=uniform_board(),
                        duration=2.0, pressure=False)
           land = events(res, "land")[0][0]
           hit = {e[3] for e in events(res, "damage", "blast") if e[0] == land}
           self.assertEqual(hit, slots)
   ```

Add a test for anything conditional (a threshold, a kill, a transformation, a second form) and for every lock you wrote by hand.

Set 18 tests worth reading for patterns, all in `tft/tests/`:

- a hand-computed hit through resists: `test_sim.py` `TestDamage.test_magic_damage_through_first_target_resist`, `TestCalcs`;
- radius against geometry: `test_sim.py` `TestDamage.test_aoe_geometry`, `TestAbilityRadii`;
- target identity when the first hit kills: `test_drivers.py` `TestImpactIdentity`, `TestKayleAttackIdentity`;
- nearest-N selection: `test_drivers.py` `TestFiddlesticksNearest`, `TestIndependentTargeting`;
- effect-long and shield locks: `test_drivers.py` `TestEffectDurationLocks`, `TestShieldTankLocks`, `TestChargeAndFeatherLocks`;
- empowered attacks: `test_drivers.py` `TestMurkwolf`, `TestShenKiStrikeLock`;
- a channel paid out over time: `test_drivers.py` `TestPebblesDrain`, `TestScuttlecrabBurrow`;
- an attack replacement on a counter: `test_sim.py` `TestDrivers.test_caitlyn_headshots_every_third_attack`;
- shape with chosen numbers (`fixture`, `flat`, `rows`): `test_drivers.py` `TestSivirBounces`.

`tft/tests/test_set19_foundation.py` already checks, for every unit, that it fights at every legal star in both geometries with and without items, and that the registry, names and slice files stay as they were cut. Run it with your own tests; it must keep passing.

## 8. Shared helpers (`drivers/set19/helpers.rs`)

Import with `use crate::drivers::set19::helpers::{...};`. You may not edit the file.

| helper | use |
|---|---|
| `row_or(f, id, default)` | a row that is optional in the data |
| `line_through(f, target, count, exclude_target)` | Set 19's line rule for a line, cone, pierce or any area with no stated radius (section 1); always reaches the enemy it is aimed at |
| `give_back(f, amount, damage, shielded)` | from `hit`: undo part of the hit just taken, to health and to the shield that took it (Kennen's reduction); an attack immunity is `f.untargetable_by_attacks` instead |
| `falloff(index, fall, floor)` | the share a pierce or bounce keeps on its `index`-th enemy |
| `share(count)` | one part of a total split evenly; 0 for nobody |
| `Every` (`hit(period)`, `count()`, `reset()`) | every Nth attack or cast |
| `Meter` (`fill(amount, max)`, `value`, `reset()`) | a bar the driver fills; pair with `f.request_cast()` |
| `hit_from`, `dot_from` | ability damage from a kit in `EXTRAS` |
| `hold_mana(f, seconds)` | the effect-long mana lock |
| `swap_base_stats(f, from, to)` | a transformation's base attack and defense stats |
| `heal_over_time`, `tick_heal`, `HasHot`, `Hot` | a heal spread over a window (Set 18's) |
| `track_shield`, `shield_broke` | watch one shield (Set 18's) |
| `shield_lock`, `shield_lock_broke`, `HasShieldLock`, `ShieldLock` | the shield mana lock (Set 18's) |

## 9. Working on a slice

**You edit three files and nothing else:**

1. `tft/engine/src/drivers/set19/<slice>.rs`: your drivers.
2. `tft/tests/test_s19_<slice>.py`: their tests (new file).
3. `tft/data/set19/kits.d/<slice>.json`: their kit entries (new file; create the `kits.d` directory if it is not there yet).

Not `mod.rs`, not `helpers.rs`, not `fight.rs` or any other engine file, not `tft/sim.py`, not the test helpers, not `kits.json`, not another slice. The registry already lists your drivers; twelve slices merge back without a conflict only if everyone holds to this.

**In the slice file**

- Keep every struct's name and its `NAME`. Give the struct fields, replace `new`, add hooks. Do not make the struct generic or wrap it.
- Delete the `STUB(set19)` comment line above a struct when its driver is real. It is how the remaining work is counted.
- Rewrite the doc comment above the struct to say what the driver models, in the manner of Set 18's: the ability's shape, what is approximated, any adopted rule with its source.
- Helpers and constants only your slice needs go in your file, private (no `pub`), constants prefixed with the driver's name.
- Imports you will want: `crate::fight::{Deal, Fight, Sel, TICK_S}`, `crate::kit::{CalcId, DType, Kit, RowId, Runtime}`, `crate::pyf::{pyint, pymax, pymin, pyround}`, `crate::spec::{Resource, UnitSpec}`, `std::sync::Arc`.

**The kit fragment** uses the per-unit schema of `tft/data/set18/kits.json`, under `units`:

```json
{
 "units": {
  "DA_Example19": {
   "note": "What the driver models, then what it does not, in plain sentences. Shown on the dashboard.",
   "radii": {
    "BlastHexRadius": {"shape": "radius", "hexes": 2, "source": "tooltip",
                       "evidence": "\"deals ... magic damage to enemies within 2 hexes\""},
    "HexRadius": {"shape": "radius", "hexes": 3, "source": "row",
                  "evidence": "curve row HexRadius: \"... in a 3 hex radius\""}
   },
   "dotCritPeriods": {"poison": 0.5, "zone": {"row": "TickRate"}}
  }
 }
}
```

- `note` is required for every unit of the slice. An ability whose several hits (bullets, slams, strikes, missiles) the driver lands in one instant, where the game spaces them out, says so: "all landing together".
- `radii`: one entry per radius the driver uses. `source: "row"` documents a row the data publishes (the driver reads it by that name). `source: "tooltip"` is a radius that exists only in the ability's prose: the entry **creates** the kit row under the name you chose, so `k.row("BlastHexRadius")` works. Quote the sentence as evidence.
- `dotCritPeriods`: for a damage-over-time source (by its `src` label) that lands as discrete hits, the seconds between hits, as a number the text states or a row. Leave it out for a continuous effect.
- Entries take effect as soon as the file exists (`tft.load_kits` merges `kits.d/*.json`). A unit may appear in one fragment only. An entry keyed by an `EXTRAS` key adds tooltip radii to that kit.

**Build and test**

```bash
# from the root of your worktree; the first build is cold (about 20 s, 2 GB), later ones take seconds
systemd-run --user --scope -q -p MemoryMax=8G -p MemorySwapMax=0 -- ./web/ops/build-engine.sh tft --dev
systemd-run --user --scope -q -p MemoryMax=8G -p MemorySwapMax=0 -- \
    python3 -m unittest tft.tests.test_s19_<slice> tft.tests.test_set19_foundation
```

- Always through `systemd-run` with the memory cap: an out-of-memory kill outside a scope takes the whole session with it.
- `--dev` is an unoptimized build that computes the same bits as the release build. Do not run the release build (minutes, and far more memory) and do not run enumerations or `tft warm` on a dev build. The script queues behind any other engine build on the host, so a wait at "another engine build is running" is normal.
- A compile error names the file and line. A panic in a fight surfaces in Python as `pyo3_runtime.PanicException` with the message (`a driver read a curve row the kit does not have`, `the spec carries no kit for ...`).
- `python3 -m unittest tft.tests.test_s19_<slice> -k name` runs one test. The Set 18 suites and the golden comparison are run after the slices merge; you do not need them, and you have not touched anything they cover.

**When the engine cannot express a mechanic**

Allies' buffs, enemy movement, positioning, the shop, anything between rounds: the engine has none of it. Do not drop such a part silently and do not edit the engine to add it.

1. Model the closest honest approximation with what exists. An ally heal is `f.heal_ally` (counted, not simulated). An "enemy that dealt the most damage" is the current target. A chance is its expected value. An economy effect is nothing.
2. State exactly what is and is not modeled in the kit `note`, in the unit's own terms.
3. Report it when you finish: the unit, the sentence of the ability, what you did instead, and what the engine would need. Also report data defects (a missing row, a calc that folds to nothing, a text that contradicts its timeline).

**Before you report**: your tests and the foundation tests pass on a dev build; `grep -n "STUB(set19)" tft/engine/src/drivers/set19/<slice>.rs` lists only what you deliberately left; every unit has a `note`; the build prints no warnings from your file.

## 10. The registry: api name, driver, slice

Driver names are the champion's CamelCase name plus `19`. The table is `set19_drivers!` in `drivers/set19/mod.rs`, checked against the snapshot by the foundation tests.

| slice | unit | api name | driver | slug | cost | role | notes |
|---|---|---|---|---|---|---|---|
| c1a | Elise | `DA_Elise19` | `Elise19` | elise | 1 | Magic Tank |  |
| c1a | Gnar | `DA_Gnar19` | `Gnar19` | gnar | 1 | Hybrid Specialist | resource Ammo; no cast animation on file |
| c1a | Katarina | `DA_Katarina19` | `Katarina19` | katarina | 1 | Magic Fighter |  |
| c1a | Kayn | `DA_Kayn19` | `Kayn19` | kayn | 1 | Attack Fighter |  |
| c1a | Kennen | `DA_Kennen19` | `Kennen19` | kennen | 1 | Magic Tank | resource None |
| c1a | Kobuko | `DA_Kobuko19` | `Kobuko19` | kobuko | 1 | Magic Tank | lock rule effectDuration |
| c1a | Lillia | `DA_Lillia19` | `Lillia19` | lillia | 1 | Magic Tank |  |
| c1a | Neeko | `DA_Neeko19` | `Neeko19` | neeko | 1 | Magic Caster |  |
| c1b | Olaf | `DA_Olaf19` | `Olaf19` | olaf | 1 | Attack Tank | resource None |
| c1b | Sett | `DA_Sett19` | `Sett19` | sett | 1 | Attack Tank |  |
| c1b | Taric | `DA_Taric19` | `Taric19` | taric | 1 | Magic Tank | lock rule shieldHolds |
| c1b | Varus | `DA_Varus19` | `Varus19` | varus | 1 | Attack Caster |  |
| c1b | Yunara | `DA_Yunara19` | `Yunara19` | yunara | 1 | Attack Marksman | no cast animation on file |
| c1b | Ziggs | `DA_Ziggs19` | `Ziggs19` | ziggs | 1 | Magic Marksman |  |
| c1b | Zoe | `DA_Zoe19` | `Zoe19` | zoe | 1 | Magic Caster |  |
| c2a | Annie | `DA_Annie19` | `Annie19` | annie | 2 | Magic Tank | lock rule shieldHolds |
| c2a | Ashe | `DA_Ashe19` | `Ashe19` | ashe | 2 | Attack Marksman | lock rule empoweredAttacks |
| c2a | Camille | `DA_Camille19` | `Camille19` | camille | 2 | Attack Fighter |  |
| c2a | Ezreal | `DA_Ezreal19` | `Ezreal19` | ezreal | 2 | Attack Caster |  |
| c2a | Gragas | `DA_Gragas19` | `Gragas19` | gragas | 2 | Magic Tank | lock rule effectDuration |
| c2a | Illaoi | `DA_Illaoi19` | `Illaoi19` | illaoi | 2 | Magic Tank |  |
| c2a | Jax | `DA_Jax19` | `Jax19` | jax | 2 | Magic Fighter |  |
| c2a | Karthus | `DA_Karthus19` | `Karthus19` | karthus | 2 | Magic Caster |  |
| c2a | Lucian | `DA_Lucian19` | `Lucian19` | lucian | 2 | Attack Caster |  |
| c2b | Lulu | `DA_Lulu19` | `Lulu19` | lulu | 2 | Magic Caster |  |
| c2b | Lux | `DA_Lux19` | `Lux19` | lux | 2 | Magic Caster |  |
| c2b | Nasus | `DA_Nasus19` | `Nasus19` | nasus | 2 | Magic Tank |  |
| c2b | Qiyana | `DA_Qiyana19` | `Qiyana19` | qiyana | 2 | Attack Fighter |  |
| c2b | Renata Glasc | `DA_RenataGlasc19` | `RenataGlasc19` | renataglasc | 2 | Magic Caster |  |
| c2b | Renekton | `DA_Renekton19` | `Renekton19` | renekton | 2 | Attack Tank |  |
| c2b | Samira | `DA_Samira19` | `Samira19` | samira | 2 | Attack Caster |  |
| c2b | Seraphine | `DA_Seraphine19_Indie` | `Seraphine19` | seraphine | 2 | Magic Caster | unique trait Indie |
| c2b | Tristana | `DA_Tristana19` | `Tristana19` | tristana | 2 | Attack Caster |  |
| c3a | Amumu | `DA_Amumu19` | `Amumu19` | amumu | 3 | Magic Tank | unique trait Emo |
| c3a | Bard | `DA_Bard19` | `Bard19` | bard | 3 | Magic Marksman |  |
| c3a | Braum | `DA_Braum19` | `Braum19` | braum | 3 | Magic Tank | lock rule shieldHolds |
| c3a | Briar | `DA_Briar19` | `Briar19` | briar | 3 | Attack Assassin | lock rule empoweredAttacks |
| c3a | Draven | `DA_Draven19` | `Draven19` | draven | 3 | Attack Caster |  |
| c3a | Ekko | `DA_Ekko19` | `Ekko19` | ekko | 3 | Magic Tank |  |
| c3a | Evelynn | `DA_Evelynn19` | `Evelynn19` | evelynn | 3 | Magic Fighter |  |
| c3a | Galio | `DA_Galio19` | `Galio19` | galio | 3 | Magic Tank | lock rule shieldHolds |
| c3b | K'Sante | `DA_KSante19` | `KSante19` | ksante | 3 | Attack Tank | lock rule shieldHolds |
| c3b | Kai'Sa | `DA_Kaisa19` | `Kaisa19` | kaisa | 3 | Attack Marksman | no cast animation on file |
| c3b | Malzahar | `DA_Malzahar19` | `Malzahar19` | malzahar | 3 | Magic Caster | unique trait Composer |
| c3b | Senna | `DA_Senna19` | `Senna19` | senna | 3 | Attack Caster |  |
| c3b | Swain | `DA_Swain19` | `Swain19` | swain | 3 | Magic Tank |  |
| c3b | Syndra | `DA_Syndra19` | `Syndra19` | syndra | 3 | Magic Caster |  |
| c3b | Tibbers | `DA_Tibbers19` | `Tibbers19` | tibbers | 3 | Attack Tank | lock rule shieldHolds |
| c3b | Viego | `DA_Viego19` | `Viego19` | viego | 3 | Attack Fighter |  |
| c4a | Ahri | `DA_19_Ahri` | `Ahri19` | ahri | 4 | Magic Caster |  |
| c4a | Alistar | `DA_Alistar19` | `Alistar19` | alistar | 4 | Magic Tank | unique trait Country |
| c4a | Alune | `DA_Alune19` | `Alune19` | alune | 4 | Magic Caster |  |
| c4a | Aurora | `DA_Aurora19` | `Aurora19` | aurora | 4 | Magic Caster |  |
| c4a | Garen | `DA_Garen19` | `Garen19` | garen | 4 | Attack Tank | unique trait Synthwave |
| c4a | Graves | `DA_Graves19` | `Graves19` | graves | 4 | Attack Fighter | lock rule empoweredAttacks; no cast animation on file |
| c4a | Jhin | `DA_Jhin19` | `Jhin19` | jhin | 4 | Attack Specialist | resource Ammo |
| c4a | Jinx | `DA_Jinx19` | `Jinx19` | jinx | 4 | Attack Marksman |  |
| c4b | Kayle | `DA_Kayle19` | `Kayle19` | kayle | 4 | Magic Marksman | lock rule effectDuration |
| c4b | Leona | `DA_Leona19` | `Leona19` | leona | 4 | Magic Tank | lock rule shieldHolds |
| c4b | Locke | `DA_Locke19` | `Locke19` | locke | 4 | Magic Assassin |  |
| c4b | Mel | `DA_Mel19` | `Mel19` | mel | 4 | Magic Caster |  |
| c4b | Shyvana | `DA_Shyvana19` | `Shyvana19` | shyvana | 4 | Magic Tank | no cast animation on file |
| c4b | Thresh | `DA_Thresh19` | `Thresh19` | thresh | 4 | Magic Tank |  |
| c4b | Vayne | `DA_Vayne19` | `Vayne19` | vayne | 4 | Attack Marksman | lock rule empoweredAttacks |
| c4c | Wukong | `DA_Wukong19` | `Wukong19` | wukong | 4 | Attack Tank |  |
| c4c | Xayah | `DA_Xayah19` | `Xayah19` | xayah | 4 | Attack Caster |  |
| c4c | Yasuo | `DA_Yasuo19` | `Yasuo19` | yasuo | 4 | Attack Fighter |  |
| c4c | Yone | `DA_Yone19` | `Yone19` | yone | 4 | Attack Fighter |  |
| c4c | Yorick | `DA_Yorick19` | `Yorick19` | yorick | 4 | Magic Tank |  |
| c4c | Yuumi | `DA_Yuumi19` | `Yuumi19` | yuumi | 4 | Magic Caster |  |
| c4c | Zac | `DA_Zac19` | `Zac19` | zac | 4 | Magic Tank |  |
| c5a | Akali | `DA_AkaliKDA19` | `AkaliKDA19` | akalikda | 5 | Attack Assassin |  |
| c5a | Akali | `DA_Akali_TrueDamage19` | `AkaliTrueDamage19` | akalitruedamage | 5 | Magic Fighter | unique trait Freestyle; extra abilities `DA_Akali_TrueDamage19_3StarCopy` |
| c5a | Aphelios | `DA_Aphelios19` | `Aphelios19` | aphelios | 5 | Attack Marksman | lock rule effectDuration |
| c5a | Dr. Mundo | `DA_DrMundo19` | `DrMundo19` | drmundo | 5 | Magic Tank | unique trait Record Mogul; lock rule effectDuration |
| c5a | Gwen | `DA_Gwen19` | `Gwen19` | gwen | 5 | Magic Fighter | unique trait Melodic Heart |
| c5a | Janna | `DA_Janna19` | `Janna19` | janna | 5 | Magic Caster | unique trait Windblessed |
| c5a | Lee Sin | `DA_LeeSin19` | `LeeSin19` | leesin | 5 | Attack Fighter |  |
| c5a | Miss Fortune | `DA_MissFortune19` | `MissFortune19` | missfortune | 5 | Attack Caster | unique trait 8-Bit |
| c5a | Mordekaiser | `DA_Mordekaiser19` | `Mordekaiser19` | mordekaiser | 5 | Magic Fighter | lock rule effectDuration |
| c5a | Nidalee | `DA_Nidalee19` | `Nidalee19` | nidalee | 5 | Magic Fighter | unique trait Mariachi |
| c5b | Nunu & Willump | `DA_Nunu19` | `Nunu19` | nunuwillump | 5 | Magic Specialist | unique trait Disco |
| c5b | Pyke | `DA_Pyke19` | `Pyke19` | pyke | 5 | Attack Fighter |  |
| c5b | Rell | `DA_Rell19` | `Rell19` | rell | 5 | Magic Tank | unique trait Beat Master; lock rule effectDuration; extra abilities `DA_Rell19_3StarHorse` |
| c5b | Taliyah | `DA_Taliyah19` | `Taliyah19` | taliyah | 5 | Magic Caster |  |
| c5b | Teemo | `DA_Teemo19` | `Teemo19` | teemo | 5 | Magic Caster | unique trait Hype Man |
| c5b | Twisted Fate | `DA_TwistedFate19` | `TwistedFate19` | twistedfate | 5 | Magic Marksman | unique trait Tango; lock rule empoweredAttacks; no cast animation on file |
| c5b | Vi | `DA_Vi19` | `Vi19` | vi | 5 | Attack Fighter | lock rule shieldHolds |
| c5b | Vladimir | `DA_Vladimir19` | `Vladimir19` | vladimir | 5 | Magic Fighter |  |
| c5b | Zeri | `DA_Zeri19` | `Zeri19` | zeri | 5 | Attack Caster | unique trait Goth |
| c7 | Baron Nashor | `DA_BaronNashor19` | `BaronNashor19` | baronnashor | 7 | Attack Fighter | unique trait One Monster Band |
| c7 | Rakan | `DA_Rakan19` | `Rakan19` | rakan | 7 | Magic Assassin | unique trait Boy Band |
| c7 | Smeech | `DA_Smeech19` | `Smeech19` | smeech | 7 | Attack Specialist | resource Time; objective fighter (recommended items) |
| c7 | Sona | `DA_Sona19` | `Sona19` | sona | 7 | Magic Specialist | unique trait Producer; extra abilities `DA_Sona19_Heartsteel`, `DA_Sona19_IonicSpark`, `DA_Sona19_KDA`, `DA_Sona19_Pentakill`, `DA_Sona19_TrueDamage` |

Notes are read from the data and the timing file: a resource that is not mana, an objective the role does not give (section 1), a unique trait (its rows are `Unique.<Row>`), a mana lock the driver has to hold itself (section 3, with this repository's `_corrections` applied; the fixed rules are the engine's and are not listed), a unit with no cast animation on file (it keeps the flat cast rules), and the unit's extra abilities by `EXTRAS` key. Hero augment overrides are left out; nothing fields them.
