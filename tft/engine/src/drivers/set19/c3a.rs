//! Set 19 drivers, slice c3a: 3-cost units, first half.
//!
//! Amumu, Bard, Braum, Briar, Draven, Ekko, Evelynn and Galio. Every
//! number is read from the unit's rows and calcs; the doc comment above
//! each struct says what its driver models and what it approximates.
//! Helpers only this slice needs stay in this file and stay private.

use crate::driver::Driver;
use crate::drivers::set19::helpers::{falloff, line_through, share, shield_lock, shield_lock_broke,
                                     HasShieldLock, ShieldLock};
use crate::fight::{resist_mult, Deal, Fight, Sel, TICK_S};
use crate::kit::{CalcId, Kit, RowId};
use crate::pyf::{pyint, pymax};
use crate::spec::UnitSpec;

/// So Sad and Lorn: heal HealthCalc1, then bandages at the NumTargets
/// nearest enemies, MagicDamageCalc1 each and a StunDuration stun. The
/// targets are fixed when the cast lands (the current target, then the rest
/// in slot order, backline included).
///
/// Emo, his unique trait: Unique.BonusArmorMR armor and magic resist "if
/// he starts combat with no adjacent allies". The fight has no allies, so
/// the condition holds and the bonus is on from the start for the whole
/// fight; a board that puts an ally next to him would not get it.
#[derive(Clone)]
pub struct Amumu19 {
    targets: RowId,
    stun: RowId,
    emo: RowId,
    heal: CalcId,
    bandage: CalcId,
}

impl Driver for Amumu19 {
    const NAME: &'static str = "Amumu19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Amumu19 { targets: k.row("NumTargets"), stun: k.row("StunDuration"),
                  emo: k.row("Unique.BonusArmorMR"), heal: k.calc("HealthCalc1"),
                  bandage: k.calc("MagicDamageCalc1") }
    }

    fn init(f: &mut Fight<Self>) {
        let bonus = f.row(f.drv.emo);
        f.armor_extra += bonus;
        f.mr_extra += bonus;
    }

    fn cast(f: &mut Fight<Self>) {
        let heal = f.calc(f.drv.heal);
        f.heal(heal, "so sad");
        let tg = f.nearest(f.row(f.drv.targets));
        for d in tg.iter() {
            f.hit_ability(f.drv.bandage, Some(d), "bandages", 1.0);
        }
        let stun = f.row(f.drv.stun);
        f.stun(&tg, stun);
    }
}

/// Come Chime With Me: a wave of meeps through the line, MagicDamageCalc1
/// on the first enemy and FalloffPerUnit less for each one it passed
/// through, never below MinimumDamagePercent (the shared `falloff`, as Set
/// 18's Lux). A wave has no stated radius, so it takes the Set 19 line rule
/// (`helpers::line_through`): the target first, then the rest of the
/// standing frontline in the clump, the target alone spread out or once it
/// is a backliner.
///
/// The passive's Horn of the Traveler (DA_Bard19_UniqueItem) is not
/// modeled: while Bard holds it his cast costs 130 more mana and launches a
/// meep onto the bench to sell for XP instead of the wave, and his attacks
/// grant ManaCalc1 bonus mana. That is an economy mode with no damage in
/// the fight; the driver is Bard with the horn removed (benched), which is
/// the Bard whose items matter for damage.
#[derive(Clone)]
pub struct Bard19 {
    fall: RowId,
    floor: RowId,
    wave: CalcId,
}

impl Driver for Bard19 {
    const NAME: &'static str = "Bard19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Bard19 { fall: k.row("FalloffPerUnit"), floor: k.row("MinimumDamagePercent"),
                 wave: k.calc("MagicDamageCalc1") }
    }

    fn cast(f: &mut Fight<Self>) {
        let Some(target) = f.target() else { return };
        let tg = line_through(f, target, None, false);
        let (fall, floor) = (f.row(f.drv.fall), f.row(f.drv.floor));
        for (i, d) in tg.iter().enumerate() {
            f.hit_ability(f.drv.wave, Some(d), "meeps", falloff(i, fall, floor));
        }
    }
}

/// Percussive Slam: a ShieldCalc1 shield for ShieldDuration, then a slam on
/// the adjacent enemies (one hex around the current target, the guide's
/// reading of "adjacent"): MagicDamageCalc1 each and a StunDuration stun.
/// Mana stays locked while the shield stands, for ShieldDuration at most
/// (TFTraits' shieldHolds rule for him, the `ShieldLock` helper).
#[derive(Clone)]
pub struct Braum19 {
    lock: ShieldLock,
    /// Area radius in hexes; the kit fragment records where it comes from.
    radius: RowId,
    duration: RowId,
    stun: RowId,
    shield: CalcId,
    slam: CalcId,
}

impl HasShieldLock for Braum19 {
    fn shield_lock_mut(&mut self) -> &mut ShieldLock {
        &mut self.lock
    }
}

impl Driver for Braum19 {
    const NAME: &'static str = "Braum19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Braum19 { lock: ShieldLock::default(), radius: k.row("SlamHexRadius"),
                  duration: k.row("ShieldDuration"), stun: k.row("StunDuration"),
                  shield: k.calc("ShieldCalc1"), slam: k.calc("MagicDamageCalc1") }
    }

    fn cast(f: &mut Fight<Self>) {
        let amount = f.calc(f.drv.shield);
        let duration = f.row(f.drv.duration);
        shield_lock(f, amount, duration, "percussive shield");
        let tg = f.within(f.row(f.drv.radius), None, false);
        for d in tg.iter() {
            f.hit_ability(f.drv.slam, Some(d), "slam", 1.0);
        }
        let stun = f.row(f.drv.stun);
        f.stun(&tg, stun);
    }

    fn hit(f: &mut Fight<Self>, _attacker: Option<usize>, _damage: f64) {
        shield_lock_broke(f);
    }
}

/// Snack Attack: heal HealthCalc1, kick the snack at the furthest enemy
/// within HexRangeSnack hexes and dash to it for PhysicalDamageCalc1 on
/// everyone within HexRangeAOE of it, then FrenzyAS bonus attack speed for
/// the next NumFrenzyAttacks attacks, each replaced by a PhysicalDamageCalc2
/// slash (ability damage: it crits only with Precision, like every attack
/// replacement).
///
/// Distances are measured from the current target, the guide's epicenter,
/// since Briar herself has no slot; of the enemies at the same distance the
/// later slot is taken, a backliner over a frontliner, as the one further
/// from her. The slashes stay on the engine's current target: the dash
/// moves her, but the fight cannot change whom she attacks.
///
/// Mana stays locked from the cast until the last slash, which grants none,
/// and the attack speed goes on as the cast starts, so the first slash
/// already has it (Set 19's rule for "the next N attacks", driver guide
/// section 3). TFTraits' timeline says castAnimation, but it marked every
/// Set 18 "next N attacks" unit empoweredAttacks and marks no Set 19 unit
/// with that rule at all, so the entry reads as the source's gap, not as a
/// statement; cast-timing.json's `_corrections` records the change. Without
/// the lock the three slashes refill her 30 mana and she never attacks
/// unempowered again.
#[derive(Clone)]
pub struct Briar19 {
    frenzy: i64,
    snack_range: RowId,
    aoe_range: RowId,
    frenzy_as: RowId,
    frenzy_attacks: RowId,
    heal: CalcId,
    dash: CalcId,
    slash: CalcId,
}

impl Briar19 {
    /// The furthest standing enemy within `range` hexes of the current
    /// target, by the board's own positions; the target itself when no one
    /// else is in range, and the last of the reach on a board without
    /// positions.
    fn snack_target(f: &Fight<Self>, range: f64) -> Option<usize> {
        let origin = f.target()?;
        let from = f.d(origin).position;
        let mut best: Option<(usize, i64)> = None;
        for d in f.within(range, None, false).iter() {
            let distance = match (from, f.d(d).position) {
                (Some(a), Some(b)) => (a.0 - b.0).abs() + (a.1 - b.1).abs(),
                _ => 0,
            };
            match best {
                Some((_, far)) if distance < far => {}
                _ => best = Some((d, distance)),
            }
        }
        best.map(|(d, _)| d).or(Some(origin))
    }
}

impl Driver for Briar19 {
    const NAME: &'static str = "Briar19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Briar19 { frenzy: 0, snack_range: k.row("HexRangeSnack"), aoe_range: k.row("HexRangeAOE"),
                  frenzy_as: k.row("FrenzyAS"), frenzy_attacks: k.row("NumFrenzyAttacks"),
                  heal: k.calc("HealthCalc1"), dash: k.calc("PhysicalDamageCalc1"),
                  slash: k.calc("PhysicalDamageCalc2") }
    }

    fn cast(f: &mut Fight<Self>) {
        let heal = f.calc(f.drv.heal);
        f.heal(heal, "snack");
        if let Some(snack) = Self::snack_target(f, f.row(f.drv.snack_range)) {
            let tg = f.within(f.row(f.drv.aoe_range), Some(snack), false);
            for d in tg.iter() {
                f.hit_ability(f.drv.dash, Some(d), "snack dash", 1.0);
            }
        }
        let n = pyint(f.row(f.drv.frenzy_attacks));
        f.drv.frenzy = n;
        if n > 0 {
            f.lock_until = 1e9;
        } else {
            f.as_extra_until = f.t;
        }
    }

    fn cast_started(f: &mut Fight<Self>, _lands: f64) {
        // Without a cast timeline the engine times the first slash right
        // after the attack that filled the bar: the speed must be on by then.
        f.as_extra = f.row(f.drv.frenzy_as);
        f.as_extra_until = 1e9;
    }

    fn attack(f: &mut Fight<Self>, target: usize) {
        if f.drv.frenzy <= 0 {
            f.hit_attack(target, 1.0, "auto");
            return;
        }
        f.drv.frenzy -= 1;
        f.hit_ability(f.drv.slash, Some(target), "slash", 1.0);
        if f.drv.frenzy == 0 {
            // the bonus speeds the slashes; the attack after them comes at
            // her own speed again. Attack mana is processed before this
            // hook, so the last slash grants none; mana comes in from here.
            f.as_extra_until = f.t;
            f.lock_until = f.t;
        }
    }
}

/// One of Draven's vortices: where it stands and the window it deals in.
#[derive(Clone, Copy, Debug)]
struct Vortex {
    center: usize,
    start: f64,
    end: f64,
}

/// You Spin Me Round (Like An Axe): a record at the current target for
/// PhysicalDamageCalc1, then a vortex where it landed for Duration seconds,
/// PhysicalDamageCalc2 physical damage per second (its attack-damage and
/// ability-power parts both) split evenly among the enemies within one hex
/// of that spot. The vortex stays where it landed if its first victim dies,
/// is paid every 0.25 s tick from the stats Draven has then, and counts no
/// item hits per tick, like the engine's own damage over time. Two vortices
/// at once both deal.
#[derive(Clone)]
pub struct Draven19 {
    vortices: Vec<Vortex>,
    /// Area radius in hexes; the kit fragment records where it comes from.
    radius: RowId,
    duration: RowId,
    record: CalcId,
    rift: CalcId,
}

impl Driver for Draven19 {
    const NAME: &'static str = "Draven19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Draven19 { vortices: Vec::new(), radius: k.row("VortexHexRadius"),
                   duration: k.row("Duration"), record: k.calc("PhysicalDamageCalc1"),
                   rift: k.calc("PhysicalDamageCalc2") }
    }

    fn cast(f: &mut Fight<Self>) {
        let Some(center) = f.target() else { return };
        f.hit_ability(f.drv.record, Some(center), "record", 1.0);
        let end = f.t + f.row(f.drv.duration);
        f.drv.vortices.push(Vortex { center, start: f.t, end });
    }

    fn tick(f: &mut Fight<Self>) {
        if f.drv.vortices.is_empty() {
            return;
        }
        let radius = f.row(f.drv.radius);
        let dtype = f.kit.calc_dtype(f.drv.rift);
        for i in 0..f.drv.vortices.len() {
            let v = f.drv.vortices[i];
            if !(f.t > v.start + 1e-9 && f.t <= v.end + 1e-9) {
                continue;
            }
            let tg = f.within(radius, Some(v.center), false);
            let part = f.calc(f.drv.rift) * TICK_S * share(tg.len());
            for d in tg.iter() {
                f.deal(part, dtype, Some(d), "vortex", Deal { proc_hits: 0, ..Deal::ABILITY });
            }
        }
        let t = f.t;
        f.drv.vortices.retain(|v| t < v.end - 1e-9);
    }
}

/// Turn Back Time. Passive: RewindPercent of every hit he takes (after
/// mitigation) comes back as healing over the next RewindOverTime seconds,
/// in equal parts every RewindTickRate seconds. The active heals at once
/// everything still waiting to come back plus HealthCalc1, then whacks the
/// current target for MagicDamageCalc1. All of it is healing, so Wound
/// cuts it. DamageRewindPercent is 0 at every star and the text never
/// mentions it, so it is not read.
#[derive(Clone)]
pub struct Ekko19 {
    /// Rewind still to come, one entry per payout: `due[next]` is paid next.
    due: Vec<f64>,
    next: usize,
    /// Time since the last payout.
    since: f64,
    pct: RowId,
    rate: RowId,
    heal: CalcId,
    whack: CalcId,
}

impl Ekko19 {
    fn pay(f: &mut Fight<Self>) {
        let n = f.drv.due.len();
        let i = f.drv.next;
        let amount = f.drv.due[i];
        f.drv.due[i] = 0.0;
        f.drv.next = (i + 1) % n;
        if amount > 0.0 {
            f.heal(amount, "rewind");
        }
    }
}

impl Driver for Ekko19 {
    const NAME: &'static str = "Ekko19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        let (over, rate) = (k.row("RewindOverTime"), k.row("RewindTickRate"));
        // a count from a division: guard 15.999999999999998
        let payouts = pyint(k.row_value(over) / k.row_value(rate) + 1e-9).max(1) as usize;
        Ekko19 { due: vec![0.0; payouts], next: 0, since: 0.0, pct: k.row("RewindPercent"),
                 rate, heal: k.calc("HealthCalc1"), whack: k.calc("MagicDamageCalc1") }
    }

    fn hit(f: &mut Fight<Self>, _attacker: Option<usize>, damage: f64) {
        if damage <= 0.0 || !f.alive_unit {
            return;
        }
        let n = f.drv.due.len();
        let part = f.row(f.drv.pct) * damage / (n as f64);
        let next = f.drv.next;
        for k in 0..n {
            f.drv.due[(next + k) % n] += part;
        }
    }

    fn tick(f: &mut Fight<Self>) {
        if !f.alive_unit {
            return;
        }
        let rate = f.row(f.drv.rate);
        f.drv.since += TICK_S;
        while f.drv.since >= rate - 1e-9 {
            f.drv.since -= rate;
            Self::pay(f);
        }
    }

    fn cast(f: &mut Fight<Self>) {
        let n = f.drv.due.len();
        let mut rewound = 0.0;
        for k in 0..n {
            let i = (f.drv.next + k) % n;
            rewound += f.drv.due[i];
            f.drv.due[i] = 0.0;
        }
        f.heal(rewound, "rewind");
        let heal = f.calc(f.drv.heal);
        f.heal(heal, "turn back time");
        let d = f.target();
        f.hit_ability(f.drv.whack, d, "whack", 1.0);
    }
}

/// Villainous. Passive: for PassiveDuration seconds from the start of
/// combat she is enshrouded: the enemies' attacks cannot target her
/// (`f.untargetable_by_attacks`: each is denied, while their spells still
/// land), and she has 1 - PassiveDurability Durability (the row is an
/// invertedPercent, the damage she still takes). The text grants the
/// Durability while at least PassiveNumAllies other allies live; the fight
/// has no allies, so the driver takes a full board's opening seconds and
/// grants it for the whole shroud.
///
/// Active: MagicDamageCalc1 on the current target and MagicDamageCalc2 on
/// the other enemies within SemiCircleHex of it, both ignoring
/// MRPercentIgnore of the magic resist left after shred.
///
/// The teleport behind the target is not modeled: she still walks to her
/// first target like any melee unit.
#[derive(Clone)]
pub struct Evelynn19 {
    /// Area radius in hexes; the kit fragment records where it comes from.
    semicircle: RowId,
    ignore: RowId,
    shroud: RowId,
    taken: RowId,
    main: CalcId,
    others: CalcId,
}

impl Evelynn19 {
    /// What ignoring `ignore` of the target's magic resist multiplies a hit
    /// by, on top of the resist the engine applies: the magic resist is
    /// read the way `Fight::deal` reads it, shred and flat reduction first.
    fn penetration(f: &Fight<Self>, d: usize, ignore: f64) -> f64 {
        let tg = f.d(d);
        let shred = pymax(tg.baseline_shred, if f.t < tg.shred_until { tg.shred } else { 0.0 });
        let r = tg.mr * (1.0 - shred) - tg.mr_flat;
        resist_mult(pymax(r * (1.0 - ignore), 0.0)) / resist_mult(pymax(r, 0.0))
    }
}

impl Driver for Evelynn19 {
    const NAME: &'static str = "Evelynn19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Evelynn19 { semicircle: k.row("SemiCircleHex"),
                    ignore: k.row("MRPercentIgnore"), shroud: k.row("PassiveDuration"),
                    taken: k.row("PassiveDurability"), main: k.calc("MagicDamageCalc1"),
                    others: k.calc("MagicDamageCalc2") }
    }

    fn init(f: &mut Fight<Self>) {
        let duration = f.row(f.drv.shroud);
        f.untargetable_by_attacks(duration);
        let durability = 1.0 - f.row(f.drv.taken);
        f.buff_durability(durability, duration);
    }

    fn cast(f: &mut Fight<Self>) {
        let Some(main) = f.target() else { return };
        let others = f.within(f.row(f.drv.semicircle), Some(main), true);
        let ignore = f.row(f.drv.ignore);
        let mult = Self::penetration(f, main, ignore);
        f.hit_ability(f.drv.main, Some(main), "villainous", mult);
        for d in others.iter() {
            let mult = Self::penetration(f, d, ignore);
            f.hit_ability(f.drv.others, Some(d), "semicircle", mult);
        }
    }
}

/// Blow Up a Storm: a ShieldCalc1 shield for ShieldDuration, then a
/// StunDuration stun and MagicDamageCalc1 on the enemy that has dealt the
/// most damage this combat. The fight sees only the damage dealt to Galio,
/// so that is what picks the enemy (counted after mitigation, by attacker,
/// first slot on a tie); before anyone has hit him it is the current
/// target. Mana stays locked while the shield stands, for ShieldDuration at
/// most (TFTraits' shieldHolds rule for him, the `ShieldLock` helper).
#[derive(Clone)]
pub struct Galio19 {
    lock: ShieldLock,
    /// Damage each slot has dealt to him.
    dealt: Vec<f64>,
    duration: RowId,
    stun: RowId,
    shield: CalcId,
    storm: CalcId,
}

impl HasShieldLock for Galio19 {
    fn shield_lock_mut(&mut self) -> &mut ShieldLock {
        &mut self.lock
    }
}

impl Galio19 {
    /// The standing enemy that has dealt him the most, or the current
    /// target when no one has.
    fn threat(f: &Fight<Self>) -> Option<usize> {
        let mut best: Option<(usize, f64)> = None;
        for d in f.alive().iter() {
            let dealt = f.drv.dealt.get(d).copied().unwrap_or(0.0);
            match best {
                Some((_, most)) if !(dealt > most) => {}
                _ => best = Some((d, dealt)),
            }
        }
        match best {
            Some((d, most)) if most > 0.0 => Some(d),
            _ => f.target(),
        }
    }
}

impl Driver for Galio19 {
    const NAME: &'static str = "Galio19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Galio19 { lock: ShieldLock::default(), dealt: Vec::new(), duration: k.row("ShieldDuration"),
                  stun: k.row("StunDuration"), shield: k.calc("ShieldCalc1"),
                  storm: k.calc("MagicDamageCalc1") }
    }

    fn init(f: &mut Fight<Self>) {
        f.drv.dealt = vec![0.0; f.targets.len()];
    }

    fn cast(f: &mut Fight<Self>) {
        let amount = f.calc(f.drv.shield);
        let duration = f.row(f.drv.duration);
        shield_lock(f, amount, duration, "storm shield");
        let Some(d) = Self::threat(f) else { return };
        let stun = f.row(f.drv.stun);
        f.stun(&Sel::one(d), stun);
        f.hit_ability(f.drv.storm, Some(d), "storm", 1.0);
    }

    fn hit(f: &mut Fight<Self>, attacker: Option<usize>, damage: f64) {
        shield_lock_broke(f);
        if let Some(a) = attacker {
            if a < f.drv.dealt.len() {
                f.drv.dealt[a] += damage;
            }
        }
    }
}
