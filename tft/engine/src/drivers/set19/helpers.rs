//! Helpers Set 19's drivers share. Slice files use this module and do not
//! edit it: a helper only one slice needs lives in that slice's own file,
//! private. Set 18's shared helpers (`heal_over_time`, `tick_heal`,
//! `track_shield`, `shield_broke`, the shield mana lock) are re-exported
//! here, so a slice imports from one place.
//!
//! Nothing here knows a champion. Each helper is a piece of engine
//! arithmetic several Set 18 drivers spelled out by hand, or a reading of
//! what the Set 19 data adds (driver-owned resources, other units' kits).

// A toolbox: a helper no driver has picked up yet is not dead code.
#![allow(dead_code)]

use crate::driver::Driver;
use crate::fight::{Deal, Fight, Sel};
use crate::kit::{CalcId, Kit, RowId};
use crate::pyf::{pyint, pymax, pymin};

#[allow(unused_imports)]
pub use crate::drivers::helpers::{heal_over_time, shield_broke, shield_lock, shield_lock_broke,
                                  tick_heal, track_shield, HasHot, HasShieldLock, Hot, ShieldLock};

/// A row a patch may not carry: its value, or `default` when the kit has
/// none. (`f.row` on a missing row is a panic, by design: a driver that
/// reads a row the data dropped must fail loudly, so use this only for a
/// row that is optional in the data itself, and say why where you call it.)
pub fn row_or<D: Driver>(f: &Fight<D>, id: RowId, default: f64) -> f64 {
    if id == RowId::MISSING { default } else { f.row(id) }
}

/// Set 19's line rule: who a line, a cone, a pierce, or any ability with no
/// stated radius, aimed at `target`, reaches. `target` first, then the rest
/// of the packed frontline in the clump (the standing `nearby` slots, in slot
/// order, as `f.aoe_around` gives them), and nobody else spread out.
///
/// - `count`: at most this many enemies in all, for an ability that states
///   a length ("a 2 hex line": one enemy per hex). `None` for no cap.
/// - `exclude_target`: the others alone, for a part of the ability that
///   spares the enemy it is aimed at (a split off the bolt that struck it,
///   the rest of a cone beside the attack's own hit). `count` then caps the
///   others.
///
/// The engine's `f.aoe` and `f.aoe_all` keep to the `nearby` slots in both
/// geometries, so through them a line aimed at a backliner (any target once
/// the frontline has fallen) reaches nobody. This rule always reaches the
/// enemy it is aimed at. Set 18's drivers keep `f.aoe`, which the golden
/// fixtures pin. A fallen `target` is left out and still anchors the rest,
/// as `f.aoe_around` does. Select before dealing damage: a lethal first hit
/// moves `f.target()`.
pub fn line_through<D: Driver>(f: &Fight<D>, target: usize, count: Option<f64>,
                               exclude_target: bool) -> Sel {
    let mut reach = Sel::default();
    if target >= f.targets.len() {
        return reach;
    }
    if !exclude_target && f.d(target).alive {
        reach.push(target);
    }
    for d in f.aoe_around(target, None, true).iter() {
        reach.push(d);
    }
    match count {
        Some(count) => reach.take(pyint(count).max(0) as usize),
        None => reach,
    }
}

/// Give back up to `amount` of the hit the unit has just taken, from `hit`:
/// a flat reduction the engine has no hook for before damage lands
/// (Kennen's reduction). Attacks that cannot target the unit at all are
/// `Fight::untargetable_by_attacks`, not a give-back. `damage` is
/// the hook's own argument, the hit after mitigation, and `shielded` the part
/// of it shields absorbed (`f.shield_used` now less its value before the
/// hit, which the driver keeps). What reached health comes back to health
/// first and the rest to the shield that took the end of the hit, so a
/// shield is never spent on damage that did not happen; all of it counts as
/// mitigated, not taken. Returns what was given back.
pub fn give_back<D: Driver>(f: &mut Fight<D>, amount: f64, damage: f64, shielded: f64) -> f64 {
    let cut = pymin(amount, damage);
    if cut <= 0.0 {
        return 0.0;
    }
    let to_hp = pymin(cut, pymax(0.0, damage - shielded));
    let to_shield = cut - to_hp;
    f.hp = pymin(f.hp + to_hp, f.max_hp());
    if to_shield > 0.0 {
        refund_shield(f, to_shield);
        f.shield_used -= to_shield;
    }
    f.taken -= cut;
    f.mitigated += cut;
    cut
}

/// Give `amount` back to the shield a hit ended in: the first standing
/// shield with something left (the engine spends shields in order), or the
/// last standing one when the hit emptied them all.
fn refund_shield<D: Driver>(f: &mut Fight<D>, amount: f64) {
    let t = f.t;
    let mut last = None;
    for (i, sh) in f.shields.iter().enumerate() {
        if sh.dead || sh.until <= t {
            continue;
        }
        last = Some(i);
        if sh.amount > 0.0 {
            break;
        }
    }
    if let Some(i) = last {
        f.shields[i].amount += amount;
    }
}

/// The share of its damage a line, a pierce or a bounce keeps on the
/// `index`-th enemy it reaches (0 for the first): `fall` less for each one
/// before it, never below `floor`. Set 18's Ashe, Lux, Varus and Ezreal
/// write this same expression.
#[inline]
pub fn falloff(index: usize, fall: f64, floor: f64) -> f64 {
    pymax(floor, 1.0 - fall * (index as f64))
}

/// One part of a total split evenly over `count` targets; 0 with nobody to
/// split it over, so the caller's loop can stay unconditional.
#[inline]
pub fn share(count: usize) -> f64 {
    if count == 0 { 0.0 } else { 1.0 / (count as f64) }
}

/// Every Nth attack (or cast): the counter an attack replacement keeps.
/// An ammo unit's N is the data's own number, a curve row where the kit
/// has one and `f.kit.stats.mana` (the ammo count) where it does not.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Every {
    n: i64,
}

impl Every {
    /// Count one; true on every `period`-th (the 3rd, 6th, … for 3).
    pub fn hit(&mut self, period: i64) -> bool {
        self.n += 1;
        period > 0 && self.n % period == 0
    }

    /// How many have been counted.
    pub fn count(&self) -> i64 {
        self.n
    }

    pub fn reset(&mut self) {
        self.n = 0;
    }
}

/// A bar the driver fills itself, for a resource the engine does not run
/// (`spec::Resource`: Time, Rage, anything a passive charges). The engine
/// keeps no bar for such a unit; the driver adds to this one from `tick`,
/// `attack` or `hit` and calls `f.request_cast()` when `fill` says it is
/// full. What fills it, and how fast, is the unit's own rule: read it from
/// the unit's rows.
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Meter {
    pub value: f64,
}

impl Meter {
    /// Add `amount`; true when the bar reaches `max`, which also spends it,
    /// keeping what ran over for the next round. A `max` of zero or less
    /// never fills. The comparison allows the engine's usual 1e-9, so a
    /// bar fed in tick-sized steps fills on the tick it should.
    pub fn fill(&mut self, amount: f64, max: f64) -> bool {
        self.value += amount;
        if max > 0.0 && self.value >= max - 1e-9 {
            self.value = pymax(0.0, self.value - max);
            return true;
        }
        false
    }

    pub fn reset(&mut self) {
        self.value = 0.0;
    }
}

/// Ability damage from a calc of another kit (one of `Driver::EXTRAS`: a
/// transformed form, a summon), at the unit's current stats, typed by the
/// calc's own name: `Fight::hit_ability` for a calc that is not in `f.kit`.
/// `calc` must have been resolved in `kit`.
pub fn hit_from<D: Driver>(f: &mut Fight<D>, kit: &Kit, calc: CalcId, target: Option<usize>,
                           src: &'static str, mult: f64) -> f64 {
    let amount = f.calc_of(kit, calc) * mult;
    f.deal(amount, kit.calc_dtype(calc), target, src, Deal::ABILITY)
}

/// `Fight::dot_ability` for a calc of another kit: `mult` times the calc,
/// spread over `duration` seconds.
pub fn dot_from<D: Driver>(f: &mut Fight<D>, kit: &Kit, calc: CalcId, target: Option<usize>,
                           duration: f64, src: &'static str, mult: f64) {
    let total = f.calc_of(kit, calc) * mult;
    f.dot(total, duration, kit.calc_dtype(calc), target, src, true);
}

/// Hold the mana bar for as long as an effect runs, `seconds` from now,
/// never shortening a lock already in place. This is the effect-long lock
/// of fight.rs's module doc (Set 18's Tristana, Vi, Elise): call it from
/// `cast`, where `f.t` is the moment the effect starts.
pub fn hold_mana<D: Driver>(f: &mut Fight<D>, seconds: f64) {
    f.lock_until = pymax(f.lock_until, f.t + seconds);
}

/// Swap the base attack and defense stats of one form for another's:
/// attack damage, attack speed, armor and magic resist, re-derived the way
/// the sheet derived them, so everything items, traits and stacks added
/// stays on top. `from` is the kit those stats came from (`f.kit` for the
/// first transformation, the previous form's kit after that), `to` the
/// form's kit from `Driver::EXTRAS`.
///
/// Health, mana, range, crit and role are not touched: what a
/// transformation does to those is the ability's own rule, stated in its
/// text (`f.gain_max_hp`, `f.sheet.mana_max`, `f.sheet.range`).
pub fn swap_base_stats<D: Driver>(f: &mut Fight<D>, from: &Kit, to: &Kit) {
    f.sheet.base_ad = to.base_ad;
    f.sheet.base_as = to.stats.as_;
    f.sheet.armor += to.stats.armor - from.stats.armor;
    f.sheet.mr += to.stats.mr - from.stats.mr;
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn falloff_drops_per_enemy_to_its_floor() {
        assert_eq!(falloff(0, 0.3, 0.2), 1.0);
        assert_eq!(falloff(1, 0.3, 0.2), 0.7);
        assert_eq!(falloff(2, 0.3, 0.2), 1.0 - 0.3 * 2.0);
        assert_eq!(falloff(3, 0.3, 0.2), 0.2);
        assert_eq!(falloff(9, 0.3, 0.2), 0.2);
    }

    #[test]
    fn share_splits_evenly_and_survives_nobody() {
        assert_eq!(share(4), 0.25);
        assert_eq!(share(1), 1.0);
        assert_eq!(share(0), 0.0);
    }

    #[test]
    fn every_third_is_the_third_sixth_ninth() {
        let mut every = Every::default();
        let hits: Vec<bool> = (0..7).map(|_| every.hit(3)).collect();
        assert_eq!(hits, [false, false, true, false, false, true, false]);
        assert_eq!(every.count(), 7);
        every.reset();
        assert!(!every.hit(0), "a period of zero never fires");
    }

    #[test]
    fn meter_fills_on_the_tick_it_should_and_keeps_the_overflow() {
        let mut bar = Meter::default();
        // a four-second bar at one a second, fed a quarter second at a time
        let fills: Vec<bool> = (0..32).map(|_| bar.fill(0.25, 4.0)).collect();
        let at: Vec<usize> = fills.iter().enumerate().filter(|(_, x)| **x).map(|(i, _)| i).collect();
        assert_eq!(at, [15, 31]);
        assert_eq!(bar.value, 0.0);
        assert!(bar.fill(5.5, 4.0));
        assert_eq!(bar.value, 1.5);
        let mut never = Meter::default();
        assert!(!never.fill(10.0, 0.0));
    }
}
