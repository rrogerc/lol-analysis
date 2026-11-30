//! Set 19 drivers, slice c4c: 4-cost units, last third.
//!
//! Wukong's clones, Xayah's feather volley, Yasuo's thrust and its
//! third-cast knock-up, Yone's two-sided assault, Yorick's solo, Yuumi's
//! disc stacks and Zac's charged leap. Helpers only this slice needs stay
//! in this file and stay private.

use crate::driver::Driver;
use crate::drivers::set19::helpers::{heal_over_time, line_through, share, tick_heal, Every, HasHot,
                                     Hot};
use crate::fight::{Deal, Fight, Sel, MAX_COMBAT_TARGETS, TICK_S};
use crate::kit::{CalcId, DType, Kit, RowId};
use crate::pyf::{pyint, pymax};
use crate::spec::UnitSpec;

/// Per-slot state is kept in arrays this long: every board the engine
/// builds has at most this many enemies.
const SLOTS: usize = MAX_COMBAT_TARGETS;

/// Wukong (DA_Wukong19): cost 4, Attack Tank.
/// Ability: The Tricks of the Many Mythical Tricksters.
///
/// A heal, then the clones run out over a 2-hex circle and come back.
/// Every enemy within the circle (measured from the current target, the
/// engine's epicenter) is passed through once: it loses `ResistStealPerHit`
/// armor and magic resist for the rest of the fight, then takes the clone
/// damage. Wukong keeps everything stolen, also for the rest of the fight,
/// from the moment the clones land (they "quickly return"; no row says how
/// quickly). The heal lands whole at the cast: the data's
/// `HealPercentInitial` (30%) suggests part of it comes later, but nothing
/// says over how long.
#[derive(Clone)]
pub struct Wukong19 {
    /// "in a 2 Hex circle": a tooltip radius, kits.d/c4c.json.
    radius: RowId,
    steal: RowId,
    heal: CalcId,
    strike: CalcId,
}

impl Driver for Wukong19 {
    const NAME: &'static str = "Wukong19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Wukong19 { radius: k.row("CloneHexRadius"), steal: k.row("ResistStealPerHit"),
                   heal: k.calc("HealthCalc1"), strike: k.calc("PhysicalDamageCalc1") }
    }

    fn cast(f: &mut Fight<Self>) {
        if f.target().is_none() {
            return;
        }
        let heal = f.calc(f.drv.heal);
        f.heal(heal, "tricksters");
        // The circle is fixed when the clones set out.
        let passed = f.within(f.row(f.drv.radius), None, false);
        let steal = f.row(f.drv.steal);
        for d in passed.iter() {
            f.dm(d).armor_flat += steal;
            f.dm(d).mr_flat += steal;
            f.hit_ability(f.drv.strike, Some(d), "clones", 1.0);
        }
        let gained = steal * (passed.len() as f64);
        f.armor_extra += gained;
        f.mr_extra += gained;
    }
}

/// Xayah (DA_Xayah19): cost 4, Attack Caster.
/// Ability: Feathers Flying Like Leaves on the Wind.
///
/// `NumFeathers` feathers strike the target one after another, each
/// dealing the feather damage and then stripping `ArmorReduction` flat
/// armor for the rest of the fight, so every feather lands through the
/// strips of the ones before it. The volley is spread evenly from the
/// moment the ability takes effect to the end of its cast window
/// (TFTraits' timeline: 0.25 s to 2.12 s; a unit without a timeline lands
/// them all at once). A feather strikes whoever is the target when it
/// lands, so the volley moves on when the target dies. The data's
/// `PhysicalDamageCalc2` and `PhysicalDamageCalc3` (retraction and tank
/// bonus) fold to zero and the text has neither.
#[derive(Clone)]
pub struct Xayah19 {
    /// Feathers still to land, and the time between two of them.
    left: i64,
    gap: f64,
    /// The end of the cast window, read when the cast begins.
    window_end: f64,
    /// The volley in flight: its feathers' event tag. A feather queued by
    /// an earlier volley (held up by a stun in a shared fight) is dropped.
    volley: u32,
    feathers: RowId,
    strip: RowId,
    feather: CalcId,
}

impl Xayah19 {
    /// One feather on the current target.
    fn feather(f: &mut Fight<Self>) {
        let Some(d) = f.target() else {
            f.drv.left = 0;
            return;
        };
        f.drv.left -= 1;
        f.hit_ability(f.drv.feather, Some(d), "feathers", 1.0);
        let strip = f.row(f.drv.strip);
        f.dm(d).armor_flat += strip;
    }
}

impl Driver for Xayah19 {
    const NAME: &'static str = "Xayah19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Xayah19 { left: 0, gap: 0.0, window_end: 0.0, volley: 0, feathers: k.row("NumFeathers"),
                  strip: k.row("ArmorReduction"), feather: k.calc("PhysicalDamageCalc1") }
    }

    fn cast_started(f: &mut Fight<Self>, _lands: f64) {
        f.drv.window_end = f.casting_until;
    }

    fn cast(f: &mut Fight<Self>) {
        let count = pyint(f.row(f.drv.feathers));
        f.drv.volley = f.drv.volley.wrapping_add(1);
        f.drv.left = count.max(0);
        if count <= 0 {
            return;
        }
        let span = f.drv.window_end - f.t;
        if span <= 1e-9 {
            while f.drv.left > 0 {
                Self::feather(f);
            }
            return;
        }
        f.drv.gap = span / (count as f64);
        Self::feather(f);
        if f.drv.left > 0 {
            let (gap, volley) = (f.drv.gap, f.drv.volley);
            f.after(gap, volley);
        }
    }

    fn event(f: &mut Fight<Self>, tag: u32) {
        if tag != f.drv.volley || f.drv.left <= 0 || !f.alive_unit {
            return;
        }
        Self::feather(f);
        if f.drv.left > 0 {
            let (gap, volley) = (f.drv.gap, f.drv.volley);
            f.after(gap, volley);
        }
    }
}

/// Yasuo (DA_Yasuo19): cost 4, Attack Fighter.
/// Ability: Last Breath.
///
/// Every cast thrusts through a line `SlashHexLength` hexes long, read as
/// the most enemies it holds (the Set 19 line rule,
/// `helpers::line_through`): the target and, in the clump, the next
/// frontliner; spread out, the target alone. Every `NumCastsToUlt`-th cast
/// also knocks the target up for `UltKnockupDuration` (its attacks are
/// denied) with the knock-up damage, and slams it down when the knock-up
/// ends: the slam damage on every enemy within `AOEHexRadius` of it. The
/// dash moves nobody.
#[derive(Clone)]
pub struct Yasuo19 {
    casts: Every,
    /// Who the pending slam comes down on.
    slam_on: Option<usize>,
    length: RowId,
    every: RowId,
    knockup: RowId,
    radius: RowId,
    thrust: CalcId,
    lift: CalcId,
    slam: CalcId,
}

const YASUO_SLAM: u32 = 1;

impl Driver for Yasuo19 {
    const NAME: &'static str = "Yasuo19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Yasuo19 { casts: Every::default(), slam_on: None, length: k.row("SlashHexLength"),
                  every: k.row("NumCastsToUlt"), knockup: k.row("UltKnockupDuration"),
                  radius: k.row("AOEHexRadius"), thrust: k.calc("PhysicalDamageCalc1"),
                  lift: k.calc("PhysicalDamageCalc2"), slam: k.calc("PhysicalDamageCalc3") }
    }

    fn cast(f: &mut Fight<Self>) {
        let Some(primary) = f.target() else { return };
        let line = line_through(f, primary, Some(f.row(f.drv.length)), false);
        for d in line.iter() {
            f.hit_ability(f.drv.thrust, Some(d), "thrust", 1.0);
        }
        let period = pyint(f.row(f.drv.every));
        if !f.drv.casts.hit(period) {
            return;
        }
        // "knock up the target": the thrust's own target, or whoever
        // stands next if the thrust killed it.
        let lifted = if f.d(primary).alive { Some(primary) } else { f.target() };
        let Some(lifted) = lifted else { return };
        let up = f.row(f.drv.knockup);
        f.stun(&Sel::one(lifted), up);
        f.hit_ability(f.drv.lift, Some(lifted), "last breath", 1.0);
        f.drv.slam_on = Some(lifted);
        f.after(up, YASUO_SLAM);
    }

    fn event(f: &mut Fight<Self>, tag: u32) {
        if tag != YASUO_SLAM || !f.alive_unit {
            return;
        }
        let Some(center) = f.drv.slam_on.take() else { return };
        // A center that died in the air still anchors the slam.
        let reach = f.within(f.row(f.drv.radius), Some(center), false);
        for d in reach.iter() {
            f.hit_ability(f.drv.slam, Some(d), "slam", 1.0);
        }
    }
}

/// Yone (DA_Yone19): cost 4, Attack Fighter.
/// Ability: Two Sides.
///
/// The ability and his attacks scale with attack damage or ability power,
/// whichever gives more: each number is the larger of its physical calc
/// and its magic twin, always dealt as physical damage, as the text says.
/// The cast strikes `NumSpirits` times at once: `PercentStrikesOnTarget`
/// of them on the target, the rest split evenly over up to
/// `NumBonusEnemies` other enemies within `AOERangeAroundCurrentTarget`
/// hexes of it, and all of them on the target when nobody else is in
/// reach. A share that is not a whole number of strikes lands as one
/// smaller hit. Then the slash on the target. All of it lands together.
///
/// Heartsteel Upgrade (`f.trait_upgrade`: Heartsteel active at a Bias
/// breakpoint, Yone taken as the Bias): `HeartsteelStan_ExtraClones` more
/// strikes, shared out like the rest, and the cast's strikes and slash
/// ignore `HeartsteelStan_ArmorIgnore` of the armor they meet (his attacks
/// do not: the line says "casts").
#[derive(Clone)]
pub struct Yone19 {
    upgrade: bool,
    spirits: RowId,
    on_target: RowId,
    bonus: RowId,
    reach: RowId,
    extra_strikes: RowId,
    armor_ignore: RowId,
    /// (attack-damage calc, ability-power calc) for each number.
    strike: (CalcId, CalcId),
    slash: (CalcId, CalcId),
    attack: (CalcId, CalcId),
}

impl Yone19 {
    /// The larger of a pair: whichever of attack damage and ability power
    /// gives more.
    fn higher(f: &Fight<Self>, pair: (CalcId, CalcId)) -> f64 {
        pymax(f.calc(pair.0), f.calc(pair.1))
    }

    /// `count` strikes of `each` on `d`: one hit per whole strike, and what
    /// is left of a strike as one smaller hit.
    fn strikes(f: &mut Fight<Self>, d: usize, count: f64, each: f64) {
        // (a count from a division: 7.5 must not read as 7.4999...)
        let whole = pyint(count + 1e-9).max(0);
        for _ in 0..whole {
            f.deal(each, DType::Physical, Some(d), "spirits", Deal::ABILITY);
        }
        let part = count - (whole as f64);
        if part > 1e-9 {
            f.deal(each * part, DType::Physical, Some(d), "spirits", Deal::ABILITY);
        }
    }
}

impl Driver for Yone19 {
    const NAME: &'static str = "Yone19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Yone19 { upgrade: false, spirits: k.row("NumSpirits"), on_target: k.row("PercentStrikesOnTarget"),
                 bonus: k.row("NumBonusEnemies"), reach: k.row("AOERangeAroundCurrentTarget"),
                 extra_strikes: k.row("HeartsteelStan_ExtraClones"),
                 armor_ignore: k.row("HeartsteelStan_ArmorIgnore"),
                 strike: (k.calc("PhysicalDamageCalc1"), k.calc("MagicDamageCalc1")),
                 slash: (k.calc("PhysicalDamageCalc2"), k.calc("MagicDamageCalc2")),
                 attack: (k.calc("PhysicalDamageCalc3"), k.calc("MagicDamageCalc3")) }
    }

    fn init(f: &mut Fight<Self>) {
        f.drv.upgrade = f.trait_upgrade("DA_Heartsteel19");
    }

    fn attack(f: &mut Fight<Self>, target: usize) {
        let amount = Self::higher(f, f.drv.attack);
        f.deal(amount, DType::Physical, Some(target), "auto", Deal::ATTACK);
    }

    fn cast(f: &mut Fight<Self>) {
        let Some(primary) = f.target() else { return };
        // The strikes' targets are fixed before the first one lands.
        let room = pyint(f.row(f.drv.bonus)).max(0) as usize;
        let others = f.within(f.row(f.drv.reach), Some(primary), true).take(room);
        let mut total = f.row(f.drv.spirits);
        // the upgrade's armor penetration, for this cast's hits only
        let mut pen_slot = None;
        if f.drv.upgrade {
            total += f.row(f.drv.extra_strikes);
            pen_slot = Some(f.armor_ignore_buffs.len());
            let pen = f.row(f.drv.armor_ignore);
            f.armor_ignore_buffs.push((pen, 1e9));
        }
        let mut on_target = total * f.row(f.drv.on_target);
        let rest = total - on_target;
        if others.is_empty() {
            on_target = total;
        }
        let each = Self::higher(f, f.drv.strike);
        Self::strikes(f, primary, on_target, each);
        let per_other = rest * share(others.len());
        for d in others.iter() {
            Self::strikes(f, d, per_other, each);
        }
        let slashed = if f.d(primary).alive { Some(primary) } else { f.target() };
        let slash = Self::higher(f, f.drv.slash);
        f.deal(slash, DType::Physical, slashed, "slash", Deal::ABILITY);
        if let Some(slot) = pen_slot {
            f.armor_ignore_buffs.remove(slot);
        }
    }
}

/// Yorick (DA_Yorick19): cost 4, Magic Tank.
/// Ability: Danse Macabre.
///
/// The solo lasts the cast window (TFTraits' timeline: 2.71 s, the effect
/// at 0.15 s); no row gives its length. When it takes effect he restores
/// `UpfrontHealPercent` of the heal at once and the rest evenly over the
/// solo, and a zone of `HexRange` hexes around the target deals the
/// per-second damage every `ZoneTickRate` seconds to everyone inside. The
/// final note, at the end of the window, deals the note damage to everyone
/// in the zone and slows their attack speed by `ChillAmount` percent for
/// `DebuffDuration` seconds. Without a timeline the window ends as the
/// ability lands: the whole heal and the note at once, no zone ticks.
#[derive(Clone)]
pub struct Yorick19 {
    hot: Option<Hot>,
    /// The end of the cast window, read when the cast begins.
    solo_end: f64,
    /// The solo playing: its events carry `2 * solo` (a zone tick) or
    /// `2 * solo + 1` (the note), so one queued by an earlier solo (held up
    /// by a stun in a shared fight) is dropped.
    solo: u32,
    /// The slot the zone is centered on.
    zone_at: usize,
    /// Per slot: when its slow wears off (0 for none), and the attack speed
    /// it had before.
    chill_until: [f64; SLOTS],
    chill_base: [f64; SLOTS],
    radius: RowId,
    upfront: RowId,
    tick_rate: RowId,
    chill: RowId,
    chill_dur: RowId,
    heal: CalcId,
    note: CalcId,
    zone: CalcId,
}

impl HasHot for Yorick19 {
    fn hot_mut(&mut self) -> &mut Option<Hot> {
        &mut self.hot
    }
}

impl Yorick19 {
    /// The final note: damage and the attack-speed slow on everyone in the
    /// zone.
    fn final_note(f: &mut Fight<Self>) {
        let inside = f.within(f.row(f.drv.radius), Some(f.drv.zone_at), false);
        for d in inside.iter() {
            f.hit_ability(f.drv.note, Some(d), "final note", 1.0);
        }
        // The text prints the row followed by "%": 20 is 20%.
        let slow = f.row(f.drv.chill) / 100.0;
        let until = f.t + f.row(f.drv.chill_dur);
        for d in f.alive_of(&inside).iter() {
            if f.drv.chill_until[d] <= 0.0 {
                f.drv.chill_base[d] = f.d(d).as_;
            }
            let base = f.drv.chill_base[d];
            f.dm(d).as_ = base * (1.0 - slow);
            f.drv.chill_until[d] = until;
        }
    }
}

impl Driver for Yorick19 {
    const NAME: &'static str = "Yorick19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Yorick19 { hot: None, solo_end: 0.0, solo: 0, zone_at: 0, chill_until: [0.0; SLOTS],
                   chill_base: [0.0; SLOTS], radius: k.row("HexRange"),
                   upfront: k.row("UpfrontHealPercent"), tick_rate: k.row("ZoneTickRate"),
                   chill: k.row("ChillAmount"), chill_dur: k.row("DebuffDuration"),
                   heal: k.calc("HealthCalc1"), note: k.calc("MagicDamageCalc1"),
                   zone: k.calc("MagicDamageCalc2") }
    }

    fn cast_started(f: &mut Fight<Self>, _lands: f64) {
        f.drv.solo_end = f.casting_until;
    }

    fn cast(f: &mut Fight<Self>) {
        let Some(center) = f.target() else { return };
        f.drv.zone_at = center;
        // (kept to 31 bits, so the tag's doubling cannot overflow)
        f.drv.solo = f.drv.solo.wrapping_add(1) & (u32::MAX >> 1);
        let heal = f.calc(f.drv.heal);
        let span = f.drv.solo_end - f.t;
        if span <= 1e-9 {
            f.heal(heal, "danse macabre");
            Self::final_note(f);
            return;
        }
        let upfront = f.row(f.drv.upfront);
        f.heal(heal * upfront, "danse macabre");
        heal_over_time(f, heal * (1.0 - upfront), span, "danse macabre");
        let rate = f.row(f.drv.tick_rate);
        let zone_tag = 2 * f.drv.solo;
        if rate > 0.0 && rate < span - 1e-9 {
            f.after(rate, zone_tag);
        }
        f.after(span, zone_tag + 1);
    }

    fn event(f: &mut Fight<Self>, tag: u32) {
        if !f.alive_unit || tag >> 1 != f.drv.solo {
            return;
        }
        if tag & 1 == 1 {
            Self::final_note(f);
            return;
        }
        let rate = f.row(f.drv.tick_rate);
        let inside = f.within(f.row(f.drv.radius), Some(f.drv.zone_at), false);
        for d in inside.iter() {
            f.hit_ability(f.drv.zone, Some(d), "zone", rate);
        }
        if f.t + rate < f.drv.solo_end - 1e-9 {
            f.after(rate, tag);
        }
    }

    fn tick(f: &mut Fight<Self>) {
        tick_heal(f);
        let n = f.targets.len().min(SLOTS);
        for d in 0..n {
            let until = f.drv.chill_until[d];
            if until > 0.0 && f.t >= until - 1e-9 {
                let base = f.drv.chill_base[d];
                f.dm(d).as_ = base;
                f.drv.chill_until[d] = 0.0;
            }
        }
    }
}

/// Yuumi (DA_Yuumi19): cost 4, Magic Caster.
/// Ability: Girl, Put Your Records On (Your Head).
///
/// Each cast throws a disc at the target for the disc damage on impact
/// (the text's "deals"; the data's `DoTDuration` of 999 s is not used), and
/// the disc stays on its head: every disc there strips `MRShredPerSecond`
/// flat magic resist a second, for the rest of the fight. When a head
/// holds `GenericCalc1` discs the stack topples:
/// `PoppedDotPercentToMainTarget` of the discs' total damage (as thrown,
/// before resists) to it, and `PoppedDotPercentToOtherTargets` split
/// evenly over up to `NumTargetsToDistributeDiscs` other enemies, nearest
/// first. A dummy that dies holding discs passes them to the next target.
/// Nothing in the Set 19 text acts on allies.
///
/// Encore: the disc is the projectile her ability throws, so Encore's extra
/// one is a second disc at the same target, right after the first, at
/// `f.fx.encore` effectiveness: that share of the disc's damage on impact,
/// carried into the stack's total, and of its magic resist strip a second.
/// It is a disc on the head like any other, so it counts toward the
/// topple. It is lost if the first disc killed the target.
#[derive(Clone)]
pub struct Yuumi19 {
    /// Per slot: discs on its head, their total damage as thrown, and their
    /// total effectiveness (1 a disc, Encore's share for an Encore disc),
    /// which the strip reads.
    discs: [i64; SLOTS],
    stacked: [f64; SLOTS],
    weight: [f64; SLOTS],
    shred: RowId,
    main_share: RowId,
    other_share: RowId,
    others: RowId,
    pop_at: CalcId,
    disc: CalcId,
}

impl Yuumi19 {
    /// The stack on `holder` topples, if it holds enough discs.
    fn topple_if_full(f: &mut Fight<Self>, holder: usize) {
        let full = pyint(f.calc(f.drv.pop_at));
        if f.drv.discs[holder] < full.max(1) {
            return;
        }
        let total = f.drv.stacked[holder];
        f.drv.discs[holder] = 0;
        f.drv.stacked[holder] = 0.0;
        f.drv.weight[holder] = 0.0;
        // The others are the nearest enemies but the holder, chosen before
        // anything lands.
        let room = pyint(f.row(f.drv.others)).max(0) as usize;
        let mut others = Sel::default();
        for d in f.nearest((room + 1) as f64).iter() {
            if d != holder && others.len() < room {
                others.push(d);
            }
        }
        let main = total * f.row(f.drv.main_share);
        f.deal(main, DType::Magic, Some(holder), "topple", Deal::ABILITY);
        let split = total * f.row(f.drv.other_share) * share(others.len());
        for d in others.iter() {
            f.deal(split, DType::Magic, Some(d), "topple", Deal::ABILITY);
        }
    }
}

impl Driver for Yuumi19 {
    const NAME: &'static str = "Yuumi19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Yuumi19 { discs: [0; SLOTS], stacked: [0.0; SLOTS], weight: [0.0; SLOTS],
                  shred: k.row("MRShredPerSecond"),
                  main_share: k.row("PoppedDotPercentToMainTarget"),
                  other_share: k.row("PoppedDotPercentToOtherTargets"),
                  others: k.row("NumTargetsToDistributeDiscs"), pop_at: k.calc("GenericCalc1"),
                  disc: k.calc("MagicDamageCalc1") }
    }

    fn cast(f: &mut Fight<Self>) {
        let Some(d) = f.target() else { return };
        let thrown = f.calc(f.drv.disc);
        let dtype = f.kit.calc_dtype(f.drv.disc);
        // The disc is on the head before its impact lands, so a lethal
        // impact passes it on with the rest.
        f.drv.discs[d] += 1;
        f.drv.stacked[d] += thrown;
        f.drv.weight[d] += 1.0;
        f.deal(thrown, dtype, Some(d), "disc", Deal::ABILITY);
        if f.d(d).alive {
            Self::topple_if_full(f, d);
        }
        let encore = f.fx.encore;
        if encore > 0.0 && f.d(d).alive {
            let extra = thrown * encore;
            f.drv.discs[d] += 1;
            f.drv.stacked[d] += extra;
            f.drv.weight[d] += encore;
            f.deal(extra, dtype, Some(d), "encore", Deal::ABILITY);
            if f.d(d).alive {
                Self::topple_if_full(f, d);
            }
        }
    }

    fn kill(f: &mut Fight<Self>, target: usize) {
        if target >= SLOTS || f.drv.discs[target] == 0 {
            return;
        }
        let (count, total, weight) = (f.drv.discs[target], f.drv.stacked[target], f.drv.weight[target]);
        f.drv.discs[target] = 0;
        f.drv.stacked[target] = 0.0;
        f.drv.weight[target] = 0.0;
        let Some(next) = f.target() else { return };
        if next >= SLOTS {
            return;
        }
        f.drv.discs[next] += count;
        f.drv.stacked[next] += total;
        f.drv.weight[next] += weight;
        Self::topple_if_full(f, next);
    }

    fn tick(f: &mut Fight<Self>) {
        let per_disc = f.row(f.drv.shred) * TICK_S;
        let n = f.targets.len().min(SLOTS);
        for d in 0..n {
            // a sum of whole discs is exact, so without Encore this is the
            // disc count, as before
            let weight = f.drv.weight[d];
            if f.drv.discs[d] > 0 && f.d(d).alive {
                f.dm(d).mr_flat += per_disc * weight;
            }
        }
    }
}

/// Zac (DA_Zac19): cost 4, Magic Tank.
/// Ability: Cannonball!.
///
/// The charge is the cast's own channel, `ChargeDuration` seconds
/// (TFTraits times the same two seconds, with the effect at their end).
/// While it lasts he has `Durability` durability, and the heal comes
/// `HealPercentInitial` at once and the rest evenly over the charge, on
/// the engine's quarter-second ticks (the data's `HealTickRate`). Then he
/// lands on the target: the crash damage to every enemy within
/// `HexRangeAOE` of it ("adjacent enemies"), knocked up for
/// `KnockupDuration`.
#[derive(Clone)]
pub struct Zac19 {
    hot: Option<Hot>,
    charge: RowId,
    durability: RowId,
    upfront: RowId,
    radius: RowId,
    knockup: RowId,
    heal: CalcId,
    crash: CalcId,
}

impl HasHot for Zac19 {
    fn hot_mut(&mut self) -> &mut Option<Hot> {
        &mut self.hot
    }
}

impl Driver for Zac19 {
    const NAME: &'static str = "Zac19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Zac19 { hot: None, charge: k.row("ChargeDuration"), durability: k.row("Durability"),
                upfront: k.row("HealPercentInitial"), radius: k.row("HexRangeAOE"),
                knockup: k.row("KnockupDuration"), heal: k.calc("HealthCalc1"),
                crash: k.calc("MagicDamageCalc1") }
    }

    fn cast_time(f: &Fight<Self>) -> f64 {
        f.row(f.drv.charge)
    }

    fn cast_started(f: &mut Fight<Self>, _lands: f64) {
        let charge = f.row(f.drv.charge);
        let durability = f.row(f.drv.durability);
        f.buff_durability(durability, charge);
        let heal = f.calc(f.drv.heal);
        if charge <= 0.0 {
            f.heal(heal, "cannonball");
            return;
        }
        let upfront = f.row(f.drv.upfront);
        f.heal(heal * upfront, "cannonball");
        heal_over_time(f, heal * (1.0 - upfront), charge, "cannonball");
    }

    fn cast(f: &mut Fight<Self>) {
        if !f.alive_unit || f.target().is_none() {
            return;
        }
        let landed = f.within(f.row(f.drv.radius), None, false);
        for d in landed.iter() {
            f.hit_ability(f.drv.crash, Some(d), "cannonball", 1.0);
        }
        let up = f.row(f.drv.knockup);
        f.stun(&landed, up);
    }

    fn tick(f: &mut Fight<Self>) {
        tick_heal(f);
    }
}
