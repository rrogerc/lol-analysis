//! Set 19 drivers, slice c1a: 1-cost units, first half.
//!
//! Elise, Gnar, Katarina, Kayn, Kennen, Kobuko, Lillia and Neeko. Every
//! number comes from the unit's rows and calcs; the few literals left say
//! which sentence of the ability text they come from. Helpers only this
//! slice needs stay in this file and stay private.

use std::sync::Arc;

use crate::driver::Driver;
use crate::drivers::set19::helpers::{give_back, hold_mana, line_through, swap_base_stats, Every};
use crate::fight::{Fight, Sel};
use crate::kit::{CalcId, DType, Kit, RowId};
use crate::pyf::{pyint, pymax};
use crate::spec::UnitSpec;

/// Elise (DA_Elise19): cost 1, Magic Tank. Cocoon.
///
/// The first cast transforms her into Spider Form: bonus max health
/// (`HealthCalc2`), and from then on the Spider Form's own stats, which
/// differ from hers only in the bar (`DA_Elise19_Spider`: 100 mana against
/// 120), so every later cast costs the Spider Form's mana. Every later cast
/// heals (`HealthCalc1`) first. Every cast then fires webbing that stuns and
/// damages the first enemy it hits. The text aims it at "the enemy that dealt
/// the most damage this round"; the web stops at the first enemy in its
/// path, which for a melee unit standing in the enemy line is her current
/// target, so the current target takes it.
#[derive(Clone)]
pub struct Elise19 {
    spider: bool,
    form: Arc<Kit>,
    stun: RowId,
    bonus_hp: CalcId,
    heal: CalcId,
    web: CalcId,
}

impl Driver for Elise19 {
    const NAME: &'static str = "Elise19";
    const EXTRAS: &'static [&'static str] = &["DA_Elise19_Spider"];

    fn new(k: &Kit, u: &UnitSpec) -> Self {
        Elise19 { spider: false, form: u.kit("DA_Elise19_Spider"), stun: k.row("StunDuration"),
                  bonus_hp: k.calc("HealthCalc2"), heal: k.calc("HealthCalc1"),
                  web: k.calc("MagicDamageCalc1") }
    }

    fn cast(f: &mut Fight<Self>) {
        if !f.drv.spider {
            f.drv.spider = true;
            let hp = f.calc(f.drv.bonus_hp);
            f.gain_max_hp(hp);
            let form = Arc::clone(&f.drv.form);
            let from: &Kit = f.kit;
            swap_base_stats(f, from, &form);
            if f.sheet.mana_max > 0.0 {
                f.sheet.mana_max += form.stats.mana - from.stats.mana;
            }
        } else {
            let heal = f.calc(f.drv.heal);
            f.heal(heal, "cocoon heal");
        }
        let d = f.target();
        f.hit_ability(f.drv.web, d, "webbing", 1.0);
        if let Some(i) = d {
            let dur = f.row(f.drv.stun);
            f.stun(&Sel::one(i), dur);
        }
    }
}

/// Gnar (DA_Gnar19): cost 1, Hybrid Specialist, resource Ammo. Hard Rock.
///
/// No mana and no cast. Every third attack (the ammo count, `stats.mana`)
/// is replaced by a rock: ability damage to the attack's target
/// (`PhysicalDamageCalc1`, physical, scaling with attack damage) and
/// attack speed for the rest of combat (`AttackSpeedCalc1`, read as the
/// tooltip formats it, "percent minus one"). The text gives no duration and
/// no cap, so each rock adds its share on top of the last.
#[derive(Clone)]
pub struct Gnar19 {
    rocks: Every,
    rock: CalcId,
    speed: CalcId,
}

impl Driver for Gnar19 {
    const NAME: &'static str = "Gnar19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Gnar19 { rocks: Every::default(), rock: k.calc("PhysicalDamageCalc1"),
                 speed: k.calc("AttackSpeedCalc1") }
    }

    fn attack(f: &mut Fight<Self>, target: usize) {
        let every = pyint(f.kit.stats.mana);
        if !f.drv.rocks.hit(every) {
            f.hit_attack(target, 1.0, "auto");
            return;
        }
        f.hit_ability(f.drv.rock, Some(target), "rock", 1.0);
        // AttackSpeedCalc1 is 1 plus the bonus ("percentminusone": 1.09 is
        // +9%), so the bonus is what it holds above one.
        let bonus = f.calc(f.drv.speed) - 1.0;
        f.as_extra += bonus;
        f.as_extra_until = 1e9;
    }
}

/// Katarina (DA_Katarina19): cost 1, Magic Fighter. Blade Sonata.
///
/// A twirl hits the enemies adjacent to her (`AoERadius`, measured from her
/// target, the engine's stand-in for her own hex), then she eviscerates her
/// current target. Targets are fixed when the ability lands: when the twirl
/// kills her target, the eviscerate goes to her next target if the twirl
/// reached it (it is adjacent, so in reach), and is lost otherwise. Every
/// enemy hit and still standing is then Captivated for `CaptivateDuration`
/// (`f.captivate`); an enemy the hit killed is not. What Captivation does
/// is the Classical trait's (the engine applies it when Classical is active).
#[derive(Clone)]
pub struct Katarina19 {
    radius: RowId,
    captivate: RowId,
    twirl: CalcId,
    eviscerate: CalcId,
}

impl Driver for Katarina19 {
    const NAME: &'static str = "Katarina19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Katarina19 { radius: k.row("AoERadius"), captivate: k.row("CaptivateDuration"),
                     twirl: k.calc("MagicDamageCalc1"), eviscerate: k.calc("MagicDamageCalc2") }
    }

    fn cast(f: &mut Fight<Self>) {
        let Some(primary) = f.target() else { return };
        let around = f.within(f.row(f.drv.radius), Some(primary), false);
        for d in around.iter() {
            f.hit_ability(f.drv.twirl, Some(d), "twirl", 1.0);
        }
        let victim = if f.d(primary).alive {
            Some(primary)
        } else {
            f.target().filter(|&next| around.iter().any(|d| d == next))
        };
        f.hit_ability(f.drv.eviscerate, victim, "eviscerate", 1.0);
        // "Enemies hit are Captivated": the eviscerate's victim is in the twirl
        f.captivate(&around, f.row(f.drv.captivate));
    }
}

/// Kayn (DA_Kayn19): cost 1, Attack Fighter. Shadow of the Night.
///
/// A swipe along a line of `SpellHexLength` hexes, one enemy per hex at
/// most (the Set 19 line rule, `helpers::line_through`): his target, then
/// the packed frontline next to it in the clump up to that count, his
/// target alone spread out.
///
/// Heartsteel Upgrade (`f.trait_upgrade`: Heartsteel active at a Bias
/// breakpoint, Kayn taken as the Bias): the first time a hit leaves him at
/// `HeartsteelStan_PercentHealthTrigger` of his max Health or less he turns
/// into the Shadow Assassin, and from then on every hit he deals adds
/// `HeartsteelStan_MagicDamagePostTransform` of its damage as bonus magic
/// damage (the engine's bonus-damage rule, `fx.bonus_damage`, which True
/// Damage's bonus uses too). "Briefly becoming untargetable" has no
/// duration in the data, so it is left out.
#[derive(Clone)]
pub struct Kayn19 {
    upgrade: bool,
    shadow: bool,
    length: RowId,
    trigger: RowId,
    shadow_bonus: RowId,
    swipe: CalcId,
}

impl Driver for Kayn19 {
    const NAME: &'static str = "Kayn19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Kayn19 { upgrade: false, shadow: false, length: k.row("SpellHexLength"),
                 trigger: k.row("HeartsteelStan_PercentHealthTrigger"),
                 shadow_bonus: k.row("HeartsteelStan_MagicDamagePostTransform"),
                 swipe: k.calc("PhysicalDamageCalc1") }
    }

    fn init(f: &mut Fight<Self>) {
        f.drv.upgrade = f.trait_upgrade("DA_Heartsteel19");
    }

    fn hit(f: &mut Fight<Self>, _attacker: Option<usize>, _damage: f64) {
        if f.drv.upgrade && !f.drv.shadow && f.hp > 0.0 && f.hp_frac() <= f.row(f.drv.trigger) {
            f.drv.shadow = true;
            let bonus = f.row(f.drv.shadow_bonus);
            f.fx.bonus_damage.push((bonus, DType::Magic, "shadow assassin"));
        }
    }

    fn cast(f: &mut Fight<Self>) {
        let Some(primary) = f.target() else { return };
        // the line rule, one enemy per hex of its length
        let swiped = line_through(f, primary, Some(f.row(f.drv.length)), false);
        for d in swiped.iter() {
            f.hit_ability(f.drv.swipe, Some(d), "swipe", 1.0);
        }
    }
}

/// Kennen (DA_Kennen19): cost 1, Magic Tank, resource None. Electric Shock.
///
/// No mana and no cast. Every hit he takes is reduced by a flat amount
/// (`GenericCalc2`, scaling with ability power), after resists, up to the
/// whole hit. The engine has no hook before damage lands, so the reduction
/// is given back right after it: to his health for the part of the hit that
/// reached health, the rest to the shield that took the hit; it counts as
/// mitigated, not taken. Every hit is reduced, attacks and spells alike
/// (`NonAutoAttackCooldown` has no text and is not used). Every
/// `RefreshDuration` seconds (the text: "Every second") he zaps the enemies
/// adjacent to him, measured from his target.
#[derive(Clone)]
pub struct Kennen19 {
    shield_seen: f64,
    radius: RowId,
    period: RowId,
    reduction: CalcId,
    zap: CalcId,
}

const KENNEN19_ZAP: u32 = 1;

impl Driver for Kennen19 {
    const NAME: &'static str = "Kennen19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Kennen19 { shield_seen: 0.0, radius: k.row("ZapHexRadius"), period: k.row("RefreshDuration"),
                   reduction: k.calc("GenericCalc2"), zap: k.calc("MagicDamageCalc1") }
    }

    fn init(f: &mut Fight<Self>) {
        f.drv.shield_seen = f.shield_used;
        let period = f.row(f.drv.period);
        if period > 0.0 {
            f.after(period, KENNEN19_ZAP);
        }
    }

    fn event(f: &mut Fight<Self>, tag: u32) {
        if tag != KENNEN19_ZAP || !f.alive_unit {
            return;
        }
        let tg = f.within(f.row(f.drv.radius), None, false);
        for d in tg.iter() {
            f.hit_ability(f.drv.zap, Some(d), "zap", 1.0);
        }
        let period = f.row(f.drv.period);
        f.after(period, KENNEN19_ZAP);
    }

    fn hit(f: &mut Fight<Self>, _attacker: Option<usize>, damage: f64) {
        // The reduction comes off the hit before shields and health share
        // it: what reached health comes back first, and the rest stays in
        // the shield that took the end of the hit (`helpers::give_back`).
        let shielded = pymax(0.0, f.shield_used - f.drv.shield_seen);
        let reduction = f.calc(f.drv.reduction);
        give_back(f, reduction, damage, shielded);
        f.drv.shield_seen = f.shield_used;
    }
}

/// Kobuko (DA_Kobuko19): cost 1, Magic Tank. Pump It Up!.
///
/// The active heals `HealthCalc1` (ability power plus a share of his max
/// health, read at each heal) once a second for `Duration` seconds, the
/// first a second after it lands, and holds his mana for the same
/// `Duration` (TFTraits: "The mana lock lasts the 8.00 s the effect runs.
/// Attacks continue."). A new cast restarts the heals rather than adding a
/// second set. The passive's bonus health is a share of the player's
/// Hyperpop Hype, which builds over the game; the fight has none of it.
#[derive(Clone)]
pub struct Kobuko19 {
    heals_left: i64,
    next_heal: f64,
    duration: RowId,
    heal: CalcId,
}

const KOBUKO19_HEAL: u32 = 1;

impl Kobuko19 {
    /// "healing ... each second": the period is in the text, with no row.
    const HEAL_EVERY: f64 = 1.0;
}

impl Driver for Kobuko19 {
    const NAME: &'static str = "Kobuko19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Kobuko19 { heals_left: 0, next_heal: 0.0, duration: k.row("Duration"),
                   heal: k.calc("HealthCalc1") }
    }

    fn cast(f: &mut Fight<Self>) {
        let duration = f.row(f.drv.duration);
        hold_mana(f, duration);
        // a whole number of seconds in the data; the guard keeps 7.999… at 8
        f.drv.heals_left = pyint(duration / Self::HEAL_EVERY + 1e-9);
        f.drv.next_heal = f.t + Self::HEAL_EVERY;
        f.after(Self::HEAL_EVERY, KOBUKO19_HEAL);
    }

    fn event(f: &mut Fight<Self>, tag: u32) {
        // A heal queued by an earlier cast comes due before the restarted
        // chain's next heal and is dropped here.
        if tag != KOBUKO19_HEAL || f.drv.heals_left <= 0 || f.t < f.drv.next_heal - 1e-9 {
            return;
        }
        let amount = f.calc(f.drv.heal);
        f.heal(amount, "pump it up");
        f.drv.heals_left -= 1;
        f.drv.next_heal += Self::HEAL_EVERY;
        if f.drv.heals_left > 0 {
            f.after(Self::HEAL_EVERY, KOBUKO19_HEAL);
        }
    }
}

/// Lillia (DA_Lillia19): cost 1, Magic Tank. We Love You K/DA.
///
/// Heals herself (`HealthCalc1`), then strikes her target, damaging the
/// enemies within 1 hex of it (the radius is the tooltip's) and Weakening
/// them: "reduce Damage Amp" by `WeakenPercent` for `WeakenDuration`
/// seconds, modeled as that share off the attack damage and ability damage
/// they hit back with. A new Weaken on a weakened enemy refreshes it.
#[derive(Clone)]
pub struct Lillia19 {
    /// When each slot's Weaken ends; 0 when it has none.
    weak_until: Vec<f64>,
    /// Each weakened slot's attack damage and ability damage before it.
    weak_from: Vec<(f64, f64)>,
    radius: RowId,
    weaken_pct: RowId,
    weaken_dur: RowId,
    heal: CalcId,
    strike: CalcId,
}

const LILLIA19_WEAKEN_ENDS: u32 = 1;

impl Driver for Lillia19 {
    const NAME: &'static str = "Lillia19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Lillia19 { weak_until: Vec::new(), weak_from: Vec::new(), radius: k.row("StrikeHexRadius"),
                   weaken_pct: k.row("WeakenPercent"), weaken_dur: k.row("WeakenDuration"),
                   heal: k.calc("HealthCalc1"), strike: k.calc("MagicDamageCalc1") }
    }

    fn init(f: &mut Fight<Self>) {
        let n = f.targets.len();
        f.drv.weak_until = vec![0.0; n];
        f.drv.weak_from = vec![(0.0, 0.0); n];
    }

    fn cast(f: &mut Fight<Self>) {
        let heal = f.calc(f.drv.heal);
        f.heal(heal, "lillia heal");
        let tg = f.within(f.row(f.drv.radius), None, false);
        for d in tg.iter() {
            f.hit_ability(f.drv.strike, Some(d), "strike", 1.0);
        }
        // WeakenPercent is printed with a "%" after it: 10 is 10%.
        let keep = 1.0 - f.row(f.drv.weaken_pct) / 100.0;
        let dur = f.row(f.drv.weaken_dur);
        let until = f.t + dur;
        for d in f.alive_of(&tg).iter() {
            if f.drv.weak_until[d] == 0.0 {
                let dummy = f.dm(d);
                let from = (dummy.ad, dummy.ability);
                dummy.ad = from.0 * keep;
                dummy.ability = from.1 * keep;
                f.drv.weak_from[d] = from;
            }
            f.drv.weak_until[d] = until;
        }
        f.after(dur, LILLIA19_WEAKEN_ENDS);
    }

    fn event(f: &mut Fight<Self>, tag: u32) {
        if tag != LILLIA19_WEAKEN_ENDS {
            return;
        }
        for d in 0..f.drv.weak_until.len() {
            let until = f.drv.weak_until[d];
            if until > 0.0 && f.t >= until - 1e-9 {
                let (ad, ability) = f.drv.weak_from[d];
                let dummy = f.dm(d);
                dummy.ad = ad;
                dummy.ability = ability;
                f.drv.weak_until[d] = 0.0;
            }
        }
    }
}

/// Neeko (DA_Neeko19): cost 1, Magic Caster. K/DA Fan Club.
///
/// `NumProjectiles` confetti streams at her target, each dealing
/// `MagicDamageCalc1`; they land together, so streams after a lethal one
/// are lost. A target that dies within `KillBuffer` seconds of a stream
/// hitting it grants `APGain` ability power (0.01 is 1 point of the 100
/// every unit starts with) for the rest of combat. What earlier rounds
/// banked ("permanently") is game state the fight starts without.
///
/// Encore: a confetti stream is the projectile her ability throws, so
/// Encore's extra one is one more stream at the target, at `f.fx.encore`
/// of a stream's damage, landing with the others (and crediting a kill
/// like them).
#[derive(Clone)]
pub struct Neeko19 {
    /// When a stream last hit each slot.
    hit_at: Vec<f64>,
    streams: RowId,
    buffer: RowId,
    gain: RowId,
    confetti: CalcId,
}

impl Driver for Neeko19 {
    const NAME: &'static str = "Neeko19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Neeko19 { hit_at: Vec::new(), streams: k.row("NumProjectiles"), buffer: k.row("KillBuffer"),
                  gain: k.row("APGain"), confetti: k.calc("MagicDamageCalc1") }
    }

    fn init(f: &mut Fight<Self>) {
        f.drv.hit_at = vec![f64::NEG_INFINITY; f.targets.len()];
    }

    fn cast(f: &mut Fight<Self>) {
        let Some(target) = f.target() else { return };
        for _ in 0..pyint(f.row(f.drv.streams)) {
            // stamped first: a lethal stream credits the kill inside the hit
            f.drv.hit_at[target] = f.t;
            f.hit_ability(f.drv.confetti, Some(target), "confetti", 1.0);
        }
        let encore = f.fx.encore;
        if encore > 0.0 {
            f.drv.hit_at[target] = f.t;
            f.hit_ability(f.drv.confetti, Some(target), "encore", encore);
        }
    }

    fn kill(f: &mut Fight<Self>, target: usize) {
        if f.t <= f.drv.hit_at[target] + f.row(f.drv.buffer) + 1e-9 {
            // APGain is a fraction of ability power; ability power is in points
            f.ap_stack += f.row(f.drv.gain) * 100.0;
        }
    }
}
