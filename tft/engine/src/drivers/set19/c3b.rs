//! Set 19 drivers, slice c3b: 3-cost units, second half. K'Sante, Kai'Sa,
//! Malzahar, Senna, Swain, Syndra, Tibbers and Viego.
//!
//! Every number is read from the unit's rows and calcs; what each driver
//! models and leaves out is in its doc comment and, for the dashboard, in
//! `tft/data/set19/kits.d/c3b.json`. Helpers only this slice needs stay in
//! this file and stay private.

use crate::driver::Driver;
use crate::drivers::set19::helpers::{line_through, shield_lock, shield_lock_broke, Every,
                                     HasShieldLock, ShieldLock};
use crate::fight::{Deal, Fight};
use crate::kit::{CalcId, Kit, RowId};
use crate::pyf::{pyint, pymax};
use crate::spec::UnitSpec;

/// K'Sante, In Your House!: a shield (ShieldCalc1 for ShieldDuration), then
/// a charge that pushes the target through the enemies in its path,
/// stunning the target and everyone it hits for StunDuration, and a slam on
/// the target for PhysicalDamageCalc1. The charge states no width, so it is
/// a line (the Set 19 line rule, `helpers::line_through`): the target and
/// the packed frontline in the clump, the target alone spread out.
/// The shield holds his mana while it stands, ShieldDuration at most
/// (TFTraits' shieldHolds rule, the `ShieldLock` helper).
///
/// Heartsteel Upgrade (`f.trait_upgrade`: Heartsteel active at a Bias
/// breakpoint, K'Sante taken as the Bias): `HeartsteelStan_ArmorMR` armor
/// and magic resist for the whole fight (the line names no duration and no
/// trigger, so it is read as a standing bonus), and every attack adds
/// PhysicalDamageCalc2, a share of his armor and magic resist at that
/// moment, as ability damage on the attack's target.
///
/// Left out: the taunt after the charge (every dummy of a tank's fight is
/// already on him).
#[derive(Clone)]
pub struct KSante19 {
    lock: ShieldLock,
    upgrade: bool,
    shield_dur: RowId,
    stun_dur: RowId,
    upgrade_resists: RowId,
    shield: CalcId,
    slam: CalcId,
    on_attack: CalcId,
}

impl HasShieldLock for KSante19 {
    fn shield_lock_mut(&mut self) -> &mut ShieldLock {
        &mut self.lock
    }
}

impl Driver for KSante19 {
    const NAME: &'static str = "KSante19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        KSante19 { lock: ShieldLock::default(), upgrade: false, shield_dur: k.row("ShieldDuration"),
                   stun_dur: k.row("StunDuration"), upgrade_resists: k.row("HeartsteelStan_ArmorMR"),
                   shield: k.calc("ShieldCalc1"), slam: k.calc("PhysicalDamageCalc1"),
                   on_attack: k.calc("PhysicalDamageCalc2") }
    }

    fn init(f: &mut Fight<Self>) {
        f.drv.upgrade = f.trait_upgrade("DA_Heartsteel19");
        if f.drv.upgrade {
            let resists = f.row(f.drv.upgrade_resists);
            f.armor_extra += resists;
            f.mr_extra += resists;
        }
    }

    fn attack(f: &mut Fight<Self>, target: usize) {
        f.hit_attack(target, 1.0, "auto");
        if f.drv.upgrade {
            f.hit_ability(f.drv.on_attack, Some(target), "heartsteel", 1.0);
        }
    }

    fn cast(f: &mut Fight<Self>) {
        let amount = f.calc(f.drv.shield);
        let dur = f.row(f.drv.shield_dur);
        shield_lock(f, amount, dur, "shield");
        let target = match f.target() {
            Some(t) => t,
            None => return,
        };
        // the target always, then whoever stands in the charge's path
        let charged = line_through(f, target, None, false);
        let stun = f.row(f.drv.stun_dur);
        f.stun(&charged, stun);
        f.hit_ability(f.drv.slam, Some(target), "slam", 1.0);
    }

    fn hit(f: &mut Fight<Self>, _attacker: Option<usize>, _damage: f64) {
        shield_lock_broke(f);
    }
}

/// Kai'Sa, Make it Rain. Passive: every NumAttacksForMissiles-th attack
/// also fires NumMissiles missiles of PhysicalDamageCalc1 each. The text
/// names no targets; the rows do: PercentMissilesOnCurrentTarget of them
/// go to the current target and the rest to at most MaxSecondaryTargets
/// other enemies within HexSearchRangeAroundCurrentTarget hexes of it. A
/// missile's pick is read as a chance, so each volley pays its expected
/// split: the target's share as one hit, the rest evenly over the
/// secondaries in reach, and all of it on the target when none is.
/// Active: ASOnCast attack speed for ASDuration, which outlasts any fight
/// ("for the rest of combat"); casts stack.
///
/// The cast has no animation on file (TFTraits: none in the game files),
/// and it is a self buff, so it takes no time and holds no attack; the
/// mana bar keeps its one-second lock.
#[derive(Clone)]
pub struct Kaisa19 {
    volleys: Every,
    period: RowId,
    missiles: RowId,
    on_target: RowId,
    search: RowId,
    secondaries: RowId,
    speed: RowId,
    speed_dur: RowId,
    missile: CalcId,
}

impl Driver for Kaisa19 {
    const NAME: &'static str = "Kaisa19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Kaisa19 { volleys: Every::default(), period: k.row("NumAttacksForMissiles"),
                  missiles: k.row("NumMissiles"), on_target: k.row("PercentMissilesOnCurrentTarget"),
                  search: k.row("HexSearchRangeAroundCurrentTarget"),
                  secondaries: k.row("MaxSecondaryTargets"), speed: k.row("ASOnCast"),
                  speed_dur: k.row("ASDuration"), missile: k.calc("PhysicalDamageCalc1") }
    }

    fn cast_time(_f: &Fight<Self>) -> f64 {
        0.0
    }

    fn attack(f: &mut Fight<Self>, target: usize) {
        f.hit_attack(target, 1.0, "auto");
        let period = pyint(f.row(f.drv.period));
        if f.drv.volleys.hit(period) {
            kaisa_volley(f);
        }
    }

    fn cast(f: &mut Fight<Self>) {
        let gain = f.row(f.drv.speed);
        let until = f.t + f.row(f.drv.speed_dur);
        f.as_extra += gain;
        f.as_extra_until = pymax(f.as_extra_until, until);
    }
}

/// One volley of Kai'Sa's missiles at whoever is the target once the
/// attack that fired them has landed. The secondaries are picked before
/// any missile lands, so a lethal share on the target moves nothing.
fn kaisa_volley(f: &mut Fight<Kaisa19>) {
    let primary = match f.target() {
        Some(t) => t,
        None => return,
    };
    let count = f.row(f.drv.missiles);
    let reach = pyint(f.row(f.drv.secondaries)).max(0) as usize;
    let others = f.within(f.row(f.drv.search), Some(primary), true).take(reach);
    let (main, each) = if others.is_empty() {
        (count, 0.0)
    } else {
        let share = f.row(f.drv.on_target);
        (count * share, count * (1.0 - share) / (others.len() as f64))
    };
    f.hit_ability(f.drv.missile, Some(primary), "missiles", main);
    for d in others.iter() {
        f.hit_ability(f.drv.missile, Some(d), "missiles", each);
    }
}

/// Malzahar's explosions: the tag is this plus the slot the area centers
/// on, so a later cast cannot move an earlier cast's blasts.
const MALZAHAR_BLAST: u32 = 100;
/// "The energy rhythmically explodes 4 times" is spelled out in the
/// ability text and has no curve row.
const MALZAHAR_EXPLOSIONS: i64 = 4;
/// Composer counts the Mystical Instruments the player holds, which is
/// game state a single fight does not have (the shop, the bench). The
/// benchmark holds none, so the trait's ability power is zero here.
const MALZAHAR_INSTRUMENTS: f64 = 0.0;

/// Malzahar, Forbidden Cacophony: a beam on the target for
/// DamageOverSecondsDONTCHANGE seconds paying MagicDamageCalc1 in all, in
/// hits every PrimaryTickRate (the kit fragment's dot period). The energy
/// explodes four times, evenly over the beam (at the end of each quarter:
/// the text says only "rhythmically"), each time ShredPercent shredding
/// every enemy within AOEHexRange of the beam's target for ShredDuration
/// and then dealing MagicDamageCalc2 to them. The area stays where the
/// target stood if it dies.
///
/// Composer, his unique trait: per Mystical Instrument held, the team gains
/// UniqueTrait_APPerInstrument ability power and he gains
/// (1 + UniqueTrait_MalzaharBonusAPPercent) times that. The instruments
/// are bought in the shop and never fight; the fight has no shop, so it
/// holds none and the bonus is zero. The masterpiece (60000 damage and all
/// five instruments unlock Baron Nashor) is between rounds.
#[derive(Clone)]
pub struct Malzahar19 {
    beam_secs: RowId,
    radius: RowId,
    shred_pct: RowId,
    shred_dur: RowId,
    ap_per: RowId,
    own_bonus: RowId,
    beam: CalcId,
    blast: CalcId,
}

impl Driver for Malzahar19 {
    const NAME: &'static str = "Malzahar19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Malzahar19 { beam_secs: k.row("DamageOverSecondsDONTCHANGE"), radius: k.row("AOEHexRange"),
                     shred_pct: k.row("ShredPercent"), shred_dur: k.row("ShredDuration"),
                     ap_per: k.row("Unique.UniqueTrait_APPerInstrument"),
                     own_bonus: k.row("Unique.UniqueTrait_MalzaharBonusAPPercent"),
                     beam: k.calc("MagicDamageCalc1"), blast: k.calc("MagicDamageCalc2") }
    }

    fn init(f: &mut Fight<Self>) {
        // ability power in points: a fraction of the 100 every unit starts with
        let per = f.row(f.drv.ap_per) * (1.0 + f.row(f.drv.own_bonus));
        f.ap_extra += 100.0 * per * MALZAHAR_INSTRUMENTS;
    }

    fn cast(f: &mut Fight<Self>) {
        let target = match f.target() {
            Some(t) => t,
            None => return,
        };
        let secs = f.row(f.drv.beam_secs);
        f.dot_ability(f.drv.beam, Some(target), secs, "beam", 1.0);
        let step = secs / (MALZAHAR_EXPLOSIONS as f64);
        for k in 1..=MALZAHAR_EXPLOSIONS {
            f.after(step * (k as f64), MALZAHAR_BLAST + target as u32);
        }
    }

    fn event(f: &mut Fight<Self>, tag: u32) {
        if tag < MALZAHAR_BLAST {
            return;
        }
        let center = (tag - MALZAHAR_BLAST) as usize;
        let area = f.within(f.row(f.drv.radius), Some(center), false);
        // the row is the tooltip's percent: 30 is 30%
        let pct = f.row(f.drv.shred_pct) / 100.0;
        let dur = f.row(f.drv.shred_dur);
        for d in area.iter() {
            f.shred(d, pct, dur);
        }
        for d in area.iter() {
            f.hit_ability(f.drv.blast, Some(d), "explosions", 1.0);
        }
    }
}

/// Senna, Reverberation Devastation: an unmarked target takes
/// PhysicalDamageCalc1 and is marked for Duration seconds; a marked one is
/// detonated instead for PhysicalDamageCalc2 (the data's 1.5 times the
/// blast). Each detonation, and each marked enemy she kills, grants
/// BonusDA damage amp for the rest of combat. The amp counts from after
/// the detonation's own damage. A detonation clears the mark first, so a
/// lethal one is one stack, not two.
///
/// The text names no area for either hit; the data's AOERange row (1) is
/// not read.
#[derive(Clone)]
pub struct Senna19 {
    mark_dur: RowId,
    amp: RowId,
    blast: CalcId,
    detonate: CalcId,
}

/// Whether Senna's mark is on `d` and has not run out (the dummy's scratch:
/// `mark`, and the mark's end as `mark_times[0]`).
fn senna_marked(f: &Fight<Senna19>, d: usize) -> bool {
    let dummy = f.d(d);
    dummy.mark && dummy.mark_times.first().map_or(false, |&until| f.t < until - 1e-9)
}

impl Driver for Senna19 {
    const NAME: &'static str = "Senna19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Senna19 { mark_dur: k.row("Duration"), amp: k.row("BonusDA"),
                  blast: k.calc("PhysicalDamageCalc1"), detonate: k.calc("PhysicalDamageCalc2") }
    }

    fn cast(f: &mut Fight<Self>) {
        let target = match f.target() {
            Some(t) => t,
            None => return,
        };
        if senna_marked(f, target) {
            f.dm(target).mark = false;
            f.hit_ability(f.drv.detonate, Some(target), "detonation", 1.0);
            f.amp_extra += f.row(f.drv.amp);
        } else {
            f.hit_ability(f.drv.blast, Some(target), "blast", 1.0);
            if f.d(target).alive {
                let until = f.t + f.row(f.drv.mark_dur);
                let dummy = f.dm(target);
                dummy.mark = true;
                dummy.mark_times.clear();
                dummy.mark_times.push(until);
            }
        }
    }

    fn kill(f: &mut Fight<Self>, target: usize) {
        if senna_marked(f, target) {
            f.dm(target).mark = false;
            f.amp_extra += f.row(f.drv.amp);
        }
    }
}

/// Swain's Demon Form pulse.
const SWAIN_PULSE: u32 = 1;

/// Swain, A Cruel Devil's Thesis. The first cast enters Demon Form for the
/// rest of combat: HealthCalc1 max health (filled), and MagicDamageCalc1
/// magic damage a second to adjacent enemies (AdjacentHexRadius, the
/// tooltip's "adjacent", around his target). Each later cast heals
/// HealthCalc2 at once and adds MagicDamageCalc2 to that damage a second.
///
/// The text says "every second"; the data's HealAndDamageTickRate is 0.5.
/// Both hold here: the damage a second is the text's, paid in pulses every
/// HealAndDamageTickRate seconds, the first one a pulse after he
/// transforms.
#[derive(Clone)]
pub struct Swain19 {
    casts: i64,
    rate: RowId,
    radius: RowId,
    grow: CalcId,
    heal: CalcId,
    aura: CalcId,
    step: CalcId,
}

impl Driver for Swain19 {
    const NAME: &'static str = "Swain19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Swain19 { casts: 0, rate: k.row("HealAndDamageTickRate"), radius: k.row("AdjacentHexRadius"),
                  grow: k.calc("HealthCalc1"), heal: k.calc("HealthCalc2"),
                  aura: k.calc("MagicDamageCalc1"), step: k.calc("MagicDamageCalc2") }
    }

    fn cast(f: &mut Fight<Self>) {
        f.drv.casts += 1;
        if f.drv.casts == 1 {
            let gain = f.calc(f.drv.grow);
            f.gain_max_hp(gain);
            let rate = f.row(f.drv.rate);
            f.after(rate, SWAIN_PULSE);
        } else {
            let amount = f.calc(f.drv.heal);
            f.heal(amount, "demon heal");
        }
    }

    fn event(f: &mut Fight<Self>, tag: u32) {
        if tag != SWAIN_PULSE || !f.alive_unit {
            return;
        }
        let rate = f.row(f.drv.rate);
        let later = (f.drv.casts - 1) as f64;
        let per_second = f.calc(f.drv.aura) + later * f.calc(f.drv.step);
        let dtype = f.kit.calc_dtype(f.drv.aura);
        let area = f.within(f.row(f.drv.radius), None, false);
        for d in area.iter() {
            f.deal(per_second * rate, dtype, Some(d), "demon form", Deal::ABILITY);
        }
        f.after(rate, SWAIN_PULSE);
    }
}

/// Syndra, Serve's Up: MagicDamageCalc1 on the target, then a bounce for
/// MagicDamageCalc2 to an enemy behind it with the fewest items. Dummies
/// carry no items, so that tie goes to the nearest. "Behind" a frontliner
/// is the backline; with nobody behind (the target is a backliner, or the
/// backline has fallen) the search widens, as the data's growing bounce
/// angle does, to the nearest other standing enemy. The bounce is chosen
/// before the spike lands, so a lethal spike still bounces.
///
/// The data's ShredPercent (20) has a ShredDuration of 0 and is not in the
/// text: no shred.
#[derive(Clone)]
pub struct Syndra19 {
    spike: CalcId,
    bounce: CalcId,
}

/// The enemy Syndra's ball bounces to from `target`: the nearest standing
/// one behind it (by the board's positions; slot order where a board has
/// none, or on a tie), else the nearest other standing one.
fn syndra_bounce(f: &Fight<Syndra19>, target: usize) -> Option<usize> {
    let origin = f.d(target).position;
    let front = f.d(target).nearby;
    let standing = f.alive();
    for behind_only in [true, false] {
        let mut best: Option<(usize, i64)> = None;
        for d in standing.iter() {
            if d == target || (behind_only && !(front && !f.d(d).nearby)) {
                continue;
            }
            let dist = match (origin, f.d(d).position) {
                (Some(a), Some(b)) => (a.0 - b.0).abs() + (a.1 - b.1).abs(),
                _ => 0,
            };
            if best.map_or(true, |(_, nearest)| dist < nearest) {
                best = Some((d, dist));
            }
        }
        if let Some((d, _)) = best {
            return Some(d);
        }
    }
    None
}

impl Driver for Syndra19 {
    const NAME: &'static str = "Syndra19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Syndra19 { spike: k.calc("MagicDamageCalc1"), bounce: k.calc("MagicDamageCalc2") }
    }

    fn cast(f: &mut Fight<Self>) {
        let target = match f.target() {
            Some(t) => t,
            None => return,
        };
        let next = syndra_bounce(f, target);
        f.hit_ability(f.drv.spike, Some(target), "spike", 1.0);
        if let Some(d) = next {
            f.hit_ability(f.drv.bounce, Some(d), "bounce", 1.0);
        }
    }
}

/// Tibbers, Girl's Best Friend. Passive: the first time a hit leaves him at
/// or below EnrageThreshold of his max health (and alive), he enrages:
/// EnrageHealth max health (filled), EnrageAD attack damage for the rest of
/// combat, and EnrageAS attack speed that decays linearly to nothing over
/// DecayOverSeconds (stepped on the 0.25 s ticks). Active: a ShieldCalc1
/// shield for ShieldDuration, and if enraged the decaying attack speed
/// starts over at full. The shield holds his mana while it stands,
/// ShieldDuration at most (TFTraits' shieldHolds rule).
///
/// The other trigger, "when your strongest Annie dies", needs an ally and
/// is left out. The data's AttackSpeedCalc1 (EnrageAS + 1) is not in the
/// text; the text's EnrageAS row is what he gains.
#[derive(Clone)]
pub struct Tibbers19 {
    lock: ShieldLock,
    enraged: bool,
    /// When the decaying attack speed last started at full.
    rage_at: f64,
    threshold: RowId,
    health: RowId,
    ad: RowId,
    speed: RowId,
    decay: RowId,
    shield_dur: RowId,
    shield: CalcId,
}

impl HasShieldLock for Tibbers19 {
    fn shield_lock_mut(&mut self) -> &mut ShieldLock {
        &mut self.lock
    }
}

/// Tibbers' enrage attack speed now: EnrageAS, less the share of
/// DecayOverSeconds that has passed since it last started.
fn tibbers_speed(f: &mut Fight<Tibbers19>) {
    let left = 1.0 - (f.t - f.drv.rage_at) / f.row(f.drv.decay);
    f.as_extra = f.row(f.drv.speed) * pymax(0.0, left);
    f.as_extra_until = 1e9;
}

impl Driver for Tibbers19 {
    const NAME: &'static str = "Tibbers19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Tibbers19 { lock: ShieldLock::default(), enraged: false, rage_at: 0.0,
                    threshold: k.row("EnrageThreshold"), health: k.row("EnrageHealth"),
                    ad: k.row("EnrageAD"), speed: k.row("EnrageAS"), decay: k.row("DecayOverSeconds"),
                    shield_dur: k.row("ShieldDuration"), shield: k.calc("ShieldCalc1") }
    }

    fn cast(f: &mut Fight<Self>) {
        let amount = f.calc(f.drv.shield);
        let dur = f.row(f.drv.shield_dur);
        shield_lock(f, amount, dur, "shield");
        if f.drv.enraged {
            f.drv.rage_at = f.t;
            tibbers_speed(f);
        }
    }

    fn hit(f: &mut Fight<Self>, _attacker: Option<usize>, _damage: f64) {
        shield_lock_broke(f);
        if !f.drv.enraged && f.hp > 0.0 && f.hp <= f.row(f.drv.threshold) * f.max_hp() {
            f.drv.enraged = true;
            f.drv.rage_at = f.t;
            let health = f.row(f.drv.health);
            f.gain_max_hp(health);
            f.ad_extra += f.row(f.drv.ad);
            tibbers_speed(f);
        }
    }

    fn tick(f: &mut Fight<Self>) {
        if f.drv.enraged {
            tibbers_speed(f);
        }
    }
}

/// Viego, Singled Out: swords around the target, then each impales it for
/// PhysicalDamageCalc1, one hit per sword. The count is NumBaseSwords plus
/// SwordPerStack for every KillsToGainSword takedowns. The data's own count,
/// GenericCalc1, adds a GenericCalc2 the data does not have, so the driver
/// adds the same rows itself.
///
/// Takedowns are kept across a whole game; the fight starts from none, and
/// counts its own kills, which on a six-enemy board never reach a sword.
#[derive(Clone)]
pub struct Viego19 {
    kills: i64,
    base: RowId,
    per_kills: RowId,
    per_stack: RowId,
    sword: CalcId,
}

impl Driver for Viego19 {
    const NAME: &'static str = "Viego19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Viego19 { kills: 0, base: k.row("NumBaseSwords"), per_kills: k.row("KillsToGainSword"),
                  per_stack: k.row("SwordPerStack"), sword: k.calc("PhysicalDamageCalc1") }
    }

    fn cast(f: &mut Fight<Self>) {
        let target = match f.target() {
            Some(t) => t,
            None => return,
        };
        let per_kills = pyint(f.row(f.drv.per_kills));
        let earned = if per_kills > 0 { f.drv.kills / per_kills } else { 0 };
        let swords = pyint(f.row(f.drv.base)) + earned * pyint(f.row(f.drv.per_stack));
        for _ in 0..swords {
            f.hit_ability(f.drv.sword, Some(target), "swords", 1.0);
        }
    }

    fn kill(f: &mut Fight<Self>, _target: usize) {
        f.drv.kills += 1;
    }
}
