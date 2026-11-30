//! Set 19 drivers, slice c1b: 1-cost units, second half.
//!
//! Olaf has no mana: his whole kit rides on his attacks and on the hit that
//! would kill him. The others cast on mana: Sett and Taric are tanks, Varus,
//! Yunara, Ziggs and Zoe carries. Helpers only this slice needs stay in this
//! file and stay private.

use crate::driver::Driver;
use crate::drivers::set19::helpers::{shield_lock, shield_lock_broke, HasShieldLock, ShieldLock};
use crate::fight::Fight;
use crate::kit::{CalcId, DType, Kit, RowId};
use crate::pyf::pyint;
use crate::spec::UnitSpec;

/// Olaf (DA_Olaf19): cost 1, Attack Tank, resource None.
/// Ability: Ragnarok 'n' Roll, all passive. Every attack heals him
/// (`HealthCalc1`: ability power plus a share of max health). The first
/// hit that would kill him instead heals him to full and gives him
/// `BonusAS` bonus attack speed for the rest of combat; from then on he
/// loses `HealthDrainPercent` of his max health each second, in steps of
/// `HealthDrainTickRate` seconds starting `HealthDrainTimer` seconds after
/// the revive, until something kills him for good.
///
/// The data spreads the revive heal over `ReviveHealOverTimeDuration`
/// starting from `ReviveInitialHealPercent` (0) of his health. The fight
/// has no revive state that protects him meanwhile, so at no health the
/// next incoming hit would kill him again, which the text ("instead heal to
/// full") rules out: the heal lands at once. It is an ordinary heal, so
/// Wound cuts it. The drain is health lost, not damage taken: durability
/// and shields do not reduce it. The step that empties his health ends the
/// fight through the engine's own death path.
#[derive(Clone)]
pub struct Olaf19 {
    revived: bool,
    bonus_as: RowId,
    drain_pct: RowId,
    drain_step: RowId,
    drain_delay: RowId,
    heal: CalcId,
}

const OLAF_DRAIN: u32 = 1;

impl Driver for Olaf19 {
    const NAME: &'static str = "Olaf19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Olaf19 { revived: false, bonus_as: k.row("BonusAS"), drain_pct: k.row("HealthDrainPercent"),
                 drain_step: k.row("HealthDrainTickRate"), drain_delay: k.row("HealthDrainTimer"),
                 heal: k.calc("HealthCalc1") }
    }

    fn attack(f: &mut Fight<Self>, target: usize) {
        f.hit_attack(target, 1.0, "auto");
        let heal = f.calc(f.drv.heal);
        f.heal(heal, "on attack");
    }

    fn hit(f: &mut Fight<Self>, _attacker: Option<usize>, _damage: f64) {
        if f.drv.revived || f.hp > 0.0 || !f.alive_unit {
            return;
        }
        f.drv.revived = true;
        f.hp = 0.0;
        let full = f.max_hp();
        f.heal(full, "revive");
        f.as_extra = f.row(f.drv.bonus_as);
        f.as_extra_until = 1e9;
        let delay = f.row(f.drv.drain_delay);
        f.after(delay, OLAF_DRAIN);
    }

    fn event(f: &mut Fight<Self>, tag: u32) {
        if tag != OLAF_DRAIN || !f.alive_unit {
            return;
        }
        let step = f.row(f.drv.drain_step);
        let loss = f.row(f.drv.drain_pct) * step * f.max_hp();
        if f.hp - loss > 0.0 {
            f.hp -= loss;
        } else {
            // Empty: the smallest true hit runs the engine's death check
            // (items that answer a lethal blow still get their say).
            f.hp = 0.0;
            f.take(f64::MIN_POSITIVE, DType::True, None, false);
        }
        if f.alive_unit {
            f.after(step, OLAF_DRAIN);
        }
    }
}

/// Sett (DA_Sett19): cost 1, Attack Tank.
/// Ability: Live My Life. Passive: `BonusMaxHealth` times the max health he
/// opens the fight with (base, items and traits). Active: heal
/// `HealthCalc1`, then strike the target twice for `PhysicalDamageCalc1`
/// (a share of max health) each, both hits where the ability lands.
///
/// Max health gained during the fight (a timed trait grant) is not
/// multiplied.
///
/// Heartsteel Upgrade (`f.trait_upgrade`: Heartsteel active at a Bias
/// breakpoint, Sett taken as the Bias): every `HeartsteelStan_RefreshDuration`
/// seconds from the start he heals `HealthCalc2` (a share of his max health
/// now), raised by `HeartsteelStan_PercentIncreaseMaxBasedOnMissingHealth`
/// times the share of his health missing (up to double at zero health).
#[derive(Clone)]
pub struct Sett19 {
    upgrade: bool,
    bonus_hp: RowId,
    refresh: RowId,
    missing_bonus: RowId,
    heal: CalcId,
    upgrade_heal: CalcId,
    strike: CalcId,
}

/// "Strike the target twice" is spelled out in the ability text and has
/// no curve row.
const SETT_STRIKES: usize = 2;

const SETT19_HEARTSTEEL: u32 = 1;

impl Driver for Sett19 {
    const NAME: &'static str = "Sett19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Sett19 { upgrade: false, bonus_hp: k.row("BonusMaxHealth"),
                 refresh: k.row("HeartsteelStan_RefreshDuration"),
                 missing_bonus: k.row("HeartsteelStan_PercentIncreaseMaxBasedOnMissingHealth"),
                 heal: k.calc("HealthCalc1"), upgrade_heal: k.calc("HealthCalc2"),
                 strike: k.calc("PhysicalDamageCalc1") }
    }

    fn init(f: &mut Fight<Self>) {
        let extra = f.max_hp() * (f.row(f.drv.bonus_hp) - 1.0);
        f.gain_max_hp(extra);
        f.drv.upgrade = f.trait_upgrade("DA_Heartsteel19");
        if f.drv.upgrade {
            f.after(f.row(f.drv.refresh), SETT19_HEARTSTEEL);
        }
    }

    fn event(f: &mut Fight<Self>, tag: u32) {
        if tag != SETT19_HEARTSTEEL || !f.alive_unit {
            return;
        }
        let missing = 1.0 - f.hp_frac();
        let amount = f.calc(f.drv.upgrade_heal) * (1.0 + f.row(f.drv.missing_bonus) * missing);
        f.heal(amount, "heartsteel");
        f.after(f.row(f.drv.refresh), SETT19_HEARTSTEEL);
    }

    fn cast(f: &mut Fight<Self>) {
        let target = f.target();
        let heal = f.calc(f.drv.heal);
        f.heal(heal, "live my life");
        for _ in 0..SETT_STRIKES {
            f.hit_ability(f.drv.strike, target, "strike", 1.0);
        }
    }
}

/// Taric (DA_Taric19): cost 1, Magic Tank.
/// Ability: Good Reverberations. `ShieldCalc1` on himself for `Duration`
/// seconds, and the same shield on one nearby damaged ally (counted, not
/// simulated; one such ally is assumed to exist). His mana stays locked
/// while his shield stands (TFTraits' shieldHolds rule, at most the
/// shield's own duration).
#[derive(Clone)]
pub struct Taric19 {
    lock: ShieldLock,
    duration: RowId,
    shield: CalcId,
}

impl HasShieldLock for Taric19 {
    fn shield_lock_mut(&mut self) -> &mut ShieldLock {
        &mut self.lock
    }
}

impl Driver for Taric19 {
    const NAME: &'static str = "Taric19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Taric19 { lock: ShieldLock::default(), duration: k.row("Duration"), shield: k.calc("ShieldCalc1") }
    }

    fn cast(f: &mut Fight<Self>) {
        let dur = f.row(f.drv.duration);
        let amount = f.calc(f.drv.shield);
        shield_lock(f, amount, dur, "good reverberations");
        f.shield_ally_for(amount, dur);
    }

    fn hit(f: &mut Fight<Self>, _attacker: Option<usize>, _damage: f64) {
        shield_lock_broke(f);
    }
}

/// Varus (DA_Varus19): cost 1, Attack Caster.
/// Ability: One Thousand Arrows. `PhysicalDamageCalc1` to the target and
/// `PhysicalDamageCalc2` (half of it) to the enemies within `AOEHexRange`
/// of the target, chosen before the first arrow lands.
///
/// Encore: the hail of arrows is the projectile his ability fires, so
/// Encore's extra one is a second hail on the same enemies at `f.fx.encore`
/// of the first's damage, landing with it.
///
/// The attack speed slow does nothing here: a carry's dummies never attack.
#[derive(Clone)]
pub struct Varus19 {
    /// Splash radius in hexes; kits.d/c1b.json records where it comes from.
    radius: RowId,
    main: CalcId,
    splash: CalcId,
}

impl Driver for Varus19 {
    const NAME: &'static str = "Varus19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Varus19 { radius: k.row("AOEHexRange"), main: k.calc("PhysicalDamageCalc1"),
                  splash: k.calc("PhysicalDamageCalc2") }
    }

    fn cast(f: &mut Fight<Self>) {
        let target = f.target();
        let around = f.within(f.row(f.drv.radius), None, true);
        f.hit_ability(f.drv.main, target, "arrows", 1.0);
        for d in around.iter() {
            f.hit_ability(f.drv.splash, Some(d), "arrows splash", 1.0);
        }
        let encore = f.fx.encore;
        if encore > 0.0 {
            f.hit_ability(f.drv.main, target, "encore", encore);
            for d in around.iter() {
                f.hit_ability(f.drv.splash, Some(d), "encore", encore);
            }
        }
    }
}

/// Yunara (DA_Yunara19): cost 1, Attack Marksman.
/// Ability: Cultivation of Teen Spirit. Each cast adds `NumOrbsToAdd` orbs
/// for the rest of combat; every attack after it fires them all at its
/// target, each dealing `PhysicalDamageCalc1` as ability damage (no
/// crit without Precision). An orb aimed at an enemy the attack just
/// killed is lost. She has no cast animation on file, so a cast takes the
/// flat 0.25 s.
#[derive(Clone)]
pub struct Yunara19 {
    orbs: i64,
    per_cast: RowId,
    orb: CalcId,
}

impl Driver for Yunara19 {
    const NAME: &'static str = "Yunara19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Yunara19 { orbs: 0, per_cast: k.row("NumOrbsToAdd"), orb: k.calc("PhysicalDamageCalc1") }
    }

    fn cast(f: &mut Fight<Self>) {
        f.drv.orbs += pyint(f.row(f.drv.per_cast));
    }

    fn attack(f: &mut Fight<Self>, target: usize) {
        f.hit_attack(target, 1.0, "auto");
        for _ in 0..f.drv.orbs {
            f.hit_ability(f.drv.orb, Some(target), "orb", 1.0);
        }
    }
}

/// Ziggs (DA_Ziggs19): cost 1, Magic Marksman.
/// Ability: GlitterBOM3S. Passive: every attack adds `MagicDamageCalc3`
/// magic damage to its target. Active: a bomb deals `MagicDamageCalc1` to
/// the target and `MagicDamageCalc2` to the enemies adjacent to it (a
/// 1-hex radius the tooltip states, chosen before the bomb lands).
#[derive(Clone)]
pub struct Ziggs19 {
    /// Splash radius in hexes; kits.d/c1b.json records where it comes from.
    radius: RowId,
    bomb: CalcId,
    splash: CalcId,
    passive: CalcId,
}

impl Driver for Ziggs19 {
    const NAME: &'static str = "Ziggs19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Ziggs19 { radius: k.row("BombHexRadius"), bomb: k.calc("MagicDamageCalc1"),
                  splash: k.calc("MagicDamageCalc2"), passive: k.calc("MagicDamageCalc3") }
    }

    fn attack(f: &mut Fight<Self>, target: usize) {
        f.hit_attack(target, 1.0, "auto");
        f.hit_ability(f.drv.passive, Some(target), "passive", 1.0);
    }

    fn cast(f: &mut Fight<Self>) {
        let target = f.target();
        let around = f.within(f.row(f.drv.radius), None, true);
        f.hit_ability(f.drv.bomb, target, "bomb", 1.0);
        for d in around.iter() {
            f.hit_ability(f.drv.splash, Some(d), "bomb splash", 1.0);
        }
    }
}

/// Zoe (DA_Zoe19): cost 1, Magic Caster.
/// Ability: Paddle Ball. `MagicDamageCalc1` to the first enemy the ball
/// meets, read as the current target (the ball's path toward the farthest
/// enemy is not modeled; the frontline stands in its way). If that enemy
/// dies, the damage it did not need ricochets once to the next enemy: the
/// same share of the ball, through the new enemy's own resists.
#[derive(Clone)]
pub struct Zoe19 {
    ball: CalcId,
}

impl Driver for Zoe19 {
    const NAME: &'static str = "Zoe19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Zoe19 { ball: k.calc("MagicDamageCalc1") }
    }

    fn cast(f: &mut Fight<Self>) {
        let first = match f.target() {
            Some(i) => i,
            None => return,
        };
        let health = f.d(first).hp;
        let dealt = f.hit_ability(f.drv.ball, Some(first), "paddle ball", 1.0);
        if f.d(first).alive || dealt <= health {
            return;
        }
        let excess = (dealt - health) / dealt;
        if let Some(next) = f.target() {
            f.hit_ability(f.drv.ball, Some(next), "ricochet", excess);
        }
    }
}
