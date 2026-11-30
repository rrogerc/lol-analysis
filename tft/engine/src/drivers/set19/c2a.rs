//! Set 19 drivers, slice c2a: 2-cost units, first half.
//!
//! Each driver is the shape of one ability, its numbers read from the
//! unit's own rows and calcs. What the engine cannot express (allies,
//! positioning, the player's economy, trait states a driver cannot see) is
//! named in the doc comment above the struct and in the unit's note in
//! `tft/data/set19/kits.d/c2a.json`. Helpers only this slice needs stay in
//! this file and stay private.

use crate::driver::Driver;
use crate::drivers::set19::helpers::{falloff, hold_mana, line_through, shield_lock, shield_lock_broke,
                                     Every, HasShieldLock, ShieldLock};
use crate::fight::{Deal, Fight, Sel};
use crate::kit::{CalcId, Kit, RowId};
use crate::pyf::{pyint, pymax, pymin};
use crate::spec::UnitSpec;

/// Annie (DA_Annie19): cost 2, Magic Tank.
/// Ability: We DID Start the Fire.
///
/// A shield (ShieldCalc1) for ShieldDuration seconds, then a cone of fire:
/// the cast's magic damage over the target and the packed frontline in the
/// clump, the target alone spread out (a cone has no stated radius: the Set
/// 19 line rule, `helpers::line_through`), and a Burn of
/// BurnLevel percent of each enemy's max health per second for
/// BurnDuration seconds on everyone it hits. Mana stays locked while the
/// shield holds, for its duration at most (TFTraits: "The mana lock lasts
/// as long as the shield holds, at most 4.00 s. Attacks continue."; a third
/// party, adopted like Set 18's shield tanks, not verified in game; the
/// four seconds are the kit's ShieldDuration). Wound does nothing to a
/// dummy. Tibbers is a shop unit of his own and the hero augment variant
/// is not fielded, so neither is here.
#[derive(Clone)]
pub struct Annie19 {
    lock: ShieldLock,
    shield_dur: RowId,
    burn_level: RowId,
    burn_dur: RowId,
    shield: CalcId,
    fire: CalcId,
}

impl HasShieldLock for Annie19 {
    fn shield_lock_mut(&mut self) -> &mut ShieldLock {
        &mut self.lock
    }
}

impl Driver for Annie19 {
    const NAME: &'static str = "Annie19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Annie19 { lock: ShieldLock::default(), shield_dur: k.row("ShieldDuration"),
                  burn_level: k.row("BurnLevel"), burn_dur: k.row("BurnDuration"),
                  shield: k.calc("ShieldCalc1"), fire: k.calc("MagicDamageCalc1") }
    }

    fn cast(f: &mut Fight<Self>) {
        let amount = f.calc(f.drv.shield);
        let dur = f.row(f.drv.shield_dur);
        shield_lock(f, amount, dur, "shield");
        // BurnLevel is the tooltip's "1% Burn": a percent, so 1 is 0.01.
        let pct = f.row(f.drv.burn_level) / 100.0;
        let burn = f.row(f.drv.burn_dur);
        let cone = f.target().map_or(Sel::default(), |t| line_through(f, t, None, false));
        for d in cone.iter() {
            f.hit_ability(f.drv.fire, Some(d), "cone", 1.0);
            if f.d(d).alive {
                f.burn(d, pct, burn, false);
            }
        }
    }

    fn hit(f: &mut Fight<Self>, _attacker: Option<usize>, _damage: f64) {
        shield_lock_broke(f);
    }
}

/// An attack replaced by arrows: ability damage that still carries the
/// attack's on-hit effects (Set 18's Xayah feathers: it crits only with
/// Precision, like every attack replacement).
const ASHE19_ARROW: Deal = Deal { applies_on_attack: true, applies_on_spell: false, ..Deal::ABILITY };

/// Ashe (DA_Ashe19): cost 2, Attack Marksman.
/// Ability: Feelin' Shot Shot Shot.
///
/// The next NumFlurryAttacks attacks gain AttackSpeedCalc1 attack speed and
/// each is replaced by a flurry of ArrowsPerFlurry arrows at the enemy
/// attacked, every arrow dealing PhysicalDamageCalc1. The arrows are the
/// ability's damage with the attack's on-hit effects, so they crit only
/// with Precision; the data's 60% on-hit effectiveness per arrow
/// (OnHitEffectivenessPerFlurryArrow) has no engine counterpart, and the
/// on-hit effects the engine has (sunder, shred, burn) apply in full on
/// every arrow while the per-attack item stacks count once per flurry.
///
/// Mana is held until the last flurry, and the attack speed goes on as the
/// cast starts, so the first flurry already has it: Set 19's rule for every
/// "next N attacks" kit (driver guide, section 3). TFTraits' Set 19 entry
/// gives only the 0.33 s cast animation, but it marks no empowered-attack
/// lock for any Set 19 unit, where Set 18's marked five; cast-timing.json's
/// `_corrections` records the change. Without the lock a 60 mana Ashe at 10
/// mana an attack refills during her six flurries and never leaves them.
#[derive(Clone)]
pub struct Ashe19 {
    flurries: i64,
    num_flurries: RowId,
    arrows: RowId,
    speed: CalcId,
    arrow: CalcId,
}

impl Driver for Ashe19 {
    const NAME: &'static str = "Ashe19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Ashe19 { flurries: 0, num_flurries: k.row("NumFlurryAttacks"), arrows: k.row("ArrowsPerFlurry"),
                 speed: k.calc("AttackSpeedCalc1"), arrow: k.calc("PhysicalDamageCalc1") }
    }

    fn cast_started(f: &mut Fight<Self>, _lands: f64) {
        // Without a cast timeline the engine times the first flurry right
        // after the attack that filled the bar: the speed must be on by then.
        f.as_extra = f.calc(f.drv.speed);
        f.as_extra_until = 1e9;
    }

    fn cast(f: &mut Fight<Self>) {
        f.drv.flurries = pyint(f.row(f.drv.num_flurries));
        f.lock_until = 1e9;
    }

    fn attack(f: &mut Fight<Self>, target: usize) {
        let n = f.drv.flurries;
        if n <= 0 {
            f.hit_attack(target, 1.0, "auto");
            return;
        }
        f.drv.flurries = n - 1;
        let arrows = pyint(f.row(f.drv.arrows));
        let dtype = f.kit.calc_dtype(f.drv.arrow);
        for _ in 0..arrows {
            let amount = f.calc(f.drv.arrow);
            f.deal(amount, dtype, Some(target), "flurry", ASHE19_ARROW);
        }
        if n - 1 == 0 {
            f.as_extra = 0.0;
            f.as_extra_until = f.t;
            // Attack mana is processed before this hook, so the last
            // flurry grants none; mana comes in again from here.
            f.lock_until = f.t;
        }
    }
}

/// Camille (DA_Camille19): cost 2, Attack Fighter.
/// Ability: Hookshot Through the Heart.
///
/// Active: a sweeping kick, PhysicalDamageCalc1 over the target and the
/// packed frontline in the clump, the target alone spread out (a cone has no
/// stated radius: the Set 19 line rule, `helpers::line_through`). Passive:
/// when her target dies she hookshots to the next and deals
/// PhysicalDamageCalc2 to it. A death that is not her target's (a
/// kick's collateral) does not hook. The hookshot rides the engine's melee
/// approach like Set 18's Brambleback leap: with the approach delay on it
/// lands when she arrives, which the hook does not shorten; without it, at
/// once.
#[derive(Clone)]
pub struct Camille19 {
    /// The enemy she is on: the one her last attack or kick was aimed at,
    /// or the one a hookshot took her to.
    focus: Option<usize>,
    kick: CalcId,
    hook: CalcId,
}

impl Driver for Camille19 {
    const NAME: &'static str = "Camille19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Camille19 { focus: None, kick: k.calc("PhysicalDamageCalc1"), hook: k.calc("PhysicalDamageCalc2") }
    }

    fn attack(f: &mut Fight<Self>, target: usize) {
        f.drv.focus = Some(target);
        f.hit_attack(target, 1.0, "auto");
    }

    fn cast(f: &mut Fight<Self>) {
        f.drv.focus = f.target();
        let cone = f.target().map_or(Sel::default(), |t| line_through(f, t, None, false));
        for d in cone.iter() {
            f.hit_ability(f.drv.kick, Some(d), "kick", 1.0);
        }
    }

    fn kill(f: &mut Fight<Self>, target: usize) {
        if f.drv.focus != Some(target) {
            return;
        }
        let next = f.target();
        f.drv.focus = next;
        // With the approach delay on, `target_changed` hooks on arrival.
        if f.movement_delay() == 0.0 && next.is_some() {
            f.hit_ability(f.drv.hook, next, "hookshot", 1.0);
        }
    }

    fn target_changed(f: &mut Fight<Self>, _old_target: usize, new_target: usize) {
        f.drv.focus = Some(new_target);
        f.hit_ability(f.drv.hook, Some(new_target), "hookshot", 1.0);
    }
}

/// Ezreal (DA_Ezreal19): cost 2, Attack Caster.
/// Ability: Bite the Bullet.
///
/// The missile marks the target and the second blast detonates it, as one
/// landing: PhysicalDamageCalc1 to the target and PhysicalDamageCalc2 (the
/// data's 33% of it) to every other enemy within ExplosionHexRadius hexes
/// of the target, a radius the tooltip states ("enemies within 1 hex") and
/// kits.d transcribes. The splash is chosen before the blast, so a lethal
/// blast still splashes around where its target stood.
///
/// Heartsteel Upgrade (`f.trait_upgrade`: Heartsteel active at a Bias
/// breakpoint, Ezreal taken as the Bias): the detonation, on the target and
/// the splash alike, deals `HeartsteelStan_PercentIncreasedAbilityDamage`
/// more, and every third cast splashes the enemies within
/// HeartsteelExplosionHexRadius hexes instead (2: the tooltip's number,
/// transcribed in kits.d).
///
/// Encore: the missile and the blast that detonates it are the projectiles
/// of one detonation, so Encore's extra one is a second detonation on the
/// same enemies at `f.fx.encore` of the first's damage, landing with it.
#[derive(Clone)]
pub struct Ezreal19 {
    upgrade: bool,
    casts: Every,
    /// Area radii in hexes; kits.d/c2a.json records where the numbers come from.
    radius: RowId,
    upgrade_radius: RowId,
    upgrade_amp: RowId,
    blast: CalcId,
    splash: CalcId,
}

/// "Every 3rd cast hits enemies in a 2 hex radius instead": the count is
/// in the Heartsteel Upgrade's text alone, with no curve row.
const EZREAL19_WIDE_EVERY: i64 = 3;

impl Driver for Ezreal19 {
    const NAME: &'static str = "Ezreal19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Ezreal19 { upgrade: false, casts: Every::default(), radius: k.row("ExplosionHexRadius"),
                   upgrade_radius: k.row("HeartsteelExplosionHexRadius"),
                   upgrade_amp: k.row("HeartsteelStan_PercentIncreasedAbilityDamage"),
                   blast: k.calc("PhysicalDamageCalc1"), splash: k.calc("PhysicalDamageCalc2") }
    }

    fn init(f: &mut Fight<Self>) {
        f.drv.upgrade = f.trait_upgrade("DA_Heartsteel19");
    }

    fn cast(f: &mut Fight<Self>) {
        let d = match f.target() {
            Some(d) => d,
            None => return,
        };
        let (radius, mult) = if f.drv.upgrade {
            let wide = f.drv.casts.hit(EZREAL19_WIDE_EVERY);
            (f.row(if wide { f.drv.upgrade_radius } else { f.drv.radius }), 1.0 + f.row(f.drv.upgrade_amp))
        } else {
            (f.row(f.drv.radius), 1.0)
        };
        let near = f.within(radius, Some(d), true);
        f.hit_ability(f.drv.blast, Some(d), "detonation", mult);
        for n in near.iter() {
            f.hit_ability(f.drv.splash, Some(n), "splash", mult);
        }
        let encore = f.fx.encore;
        if encore > 0.0 {
            f.hit_ability(f.drv.blast, Some(d), "encore", mult * encore);
            for n in near.iter() {
                f.hit_ability(f.drv.splash, Some(n), "encore", mult * encore);
            }
        }
    }
}

const GRAGAS19_HEAL: u32 = 1;

/// Gragas (DA_Gragas19): cost 2, Magic Tank.
/// Ability: Fan Clubbing.
///
/// Boisterous for Duration seconds from the landing: he heals HealthCalc1
/// per second, paid every HealTickRate seconds at his stats of the moment,
/// and every attack he makes meanwhile adds MagicDamageCalc1 as bonus magic
/// damage (the ability's, so it crits only with Precision). Mana stays
/// locked for as long as he is boisterous. TFTraits files that lock as
/// "shieldHolds" with an upper bound of 5 s, but the ability grants no
/// shield and its source is the effect's own removal
/// ("WaitForGameplayEffectRemoved"), so it is the effect-long lock
/// (cast-timing.json's `_corrections` records the change). The
/// K/DA increase counts 3-star K/DA allies, and a lone unit has none; his
/// own stars are not counted, since the text says "ally".
#[derive(Clone)]
pub struct Gragas19 {
    /// The boisterous state ends here.
    until: f64,
    /// Heal payments still due, and whether one is queued.
    heals_left: i64,
    queued: bool,
    duration: RowId,
    rate: RowId,
    heal: CalcId,
    bonus: CalcId,
}

impl Driver for Gragas19 {
    const NAME: &'static str = "Gragas19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Gragas19 { until: 0.0, heals_left: 0, queued: false, duration: k.row("Duration"),
                   rate: k.row("HealTickRate"), heal: k.calc("HealthCalc1"),
                   bonus: k.calc("MagicDamageCalc1") }
    }

    fn cast(f: &mut Fight<Self>) {
        let (dur, rate) = (f.row(f.drv.duration), f.row(f.drv.rate));
        f.drv.until = f.t + dur;
        // A count from a division: guard against 19.999999999999996.
        f.drv.heals_left = pyint(dur / rate + 1e-9);
        if !f.drv.queued && f.drv.heals_left > 0 {
            f.drv.queued = true;
            f.after(rate, GRAGAS19_HEAL);
        }
        hold_mana(f, dur);
    }

    fn event(f: &mut Fight<Self>, tag: u32) {
        if tag != GRAGAS19_HEAL {
            return;
        }
        let rate = f.row(f.drv.rate);
        let amount = f.calc(f.drv.heal) * rate;
        f.heal(amount, "boisterous");
        f.drv.heals_left -= 1;
        if f.drv.heals_left > 0 {
            f.after(rate, GRAGAS19_HEAL);
        } else {
            f.drv.queued = false;
        }
    }

    fn attack(f: &mut Fight<Self>, target: usize) {
        f.hit_attack(target, 1.0, "auto");
        if f.t < f.drv.until - 1e-9 {
            f.hit_ability(f.drv.bonus, Some(target), "boisterous", 1.0);
        }
    }
}

/// "deal ... magic damage in a 2 hex line": the line's length is in the
/// ability text alone, with no curve row.
const ILLAOI19_LINE_HEXES: f64 = 2.0;

/// Illaoi (DA_Illaoi19): cost 2, Magic Tank.
/// Ability: Smash-Hit Royalties.
///
/// Active: she heals HealthCalc1 and deals MagicDamageCalc1 in a 2 hex
/// line (the Set 19 line rule, `helpers::line_through`): the target and the
/// packed frontline beside it in the clump, the target alone spread out, and
/// two hexes hold two enemies at most. Quest: Fame is
/// earned across player combats and depends on the player's gold, so the
/// fight starts without Platinum and its Durability (DurabilityCalc1) and
/// gold are left out.
#[derive(Clone)]
pub struct Illaoi19 {
    heal: CalcId,
    slam: CalcId,
}

impl Driver for Illaoi19 {
    const NAME: &'static str = "Illaoi19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Illaoi19 { heal: k.calc("HealthCalc1"), slam: k.calc("MagicDamageCalc1") }
    }

    fn cast(f: &mut Fight<Self>) {
        let line = f.target().map_or(Sel::default(),
                                     |t| line_through(f, t, Some(ILLAOI19_LINE_HEXES), false));
        let heal = f.calc(f.drv.heal);
        f.heal(heal, "heal");
        for d in line.iter() {
            f.hit_ability(f.drv.slam, Some(d), "line", 1.0);
        }
    }
}

/// Jax (DA_Jax19): cost 2, Magic Fighter.
/// Ability: Instant Crush.
///
/// Bash the current target for MagicDamageCalc1, heal PercentHeal of the
/// damage it dealt (what landed: an overkill counts the health the target
/// had, as the engine's omnivamp does), and gain ASOnCast attack speed for ASDuration seconds
/// ("for the rest of combat"), stacking with every cast. The data's
/// ShieldCalc1 reads two rows Jax's table lacks (APShield, HPShield) and
/// folds to 0; neither the ability text nor its footer grants a shield, so
/// none is modeled.
///
/// EDM Upgrade (`f.trait_upgrade`: EDM active, at 2): after the bash, a beam
/// at each of the `EDM_NumBeams` nearest enemies (picked when the bash has
/// landed, all lines before any beam deals damage). A beam passes through
/// enemies along the Set 19 line rule aimed at its enemy (it, then the rest
/// of the packed frontline in the clump; it alone spread out), each enemy
/// after the first taking `EDM_DamageReductionPerEnemyHit` less of
/// `MagicDamageCalc2`, the repository's linear falloff (`helpers::falloff`,
/// as Jhin's and Miss Fortune's), never below nothing. `EDM_AttackSpeed`
/// is in no text and is not read.
#[derive(Clone)]
pub struct Jax19 {
    upgrade: bool,
    heal_pct: RowId,
    as_gain: RowId,
    as_dur: RowId,
    n_beams: RowId,
    beam_fall: RowId,
    bash: CalcId,
    beam: CalcId,
}

impl Driver for Jax19 {
    const NAME: &'static str = "Jax19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Jax19 { upgrade: false, heal_pct: k.row("PercentHeal"), as_gain: k.row("ASOnCast"),
                as_dur: k.row("ASDuration"), n_beams: k.row("EDM_NumBeams"),
                beam_fall: k.row("EDM_DamageReductionPerEnemyHit"), bash: k.calc("MagicDamageCalc1"),
                beam: k.calc("MagicDamageCalc2") }
    }

    fn init(f: &mut Fight<Self>) {
        f.drv.upgrade = f.trait_upgrade("DA_EDM19");
    }

    fn cast(f: &mut Fight<Self>) {
        let target = f.target();
        let before = target.map(|d| (f.d(d).hp, f.d(d).immortal));
        let dealt = f.hit_ability(f.drv.bash, target, "bash", 1.0);
        // `hit_ability` returns the hit before the target's health caps it
        let landed = match before {
            Some((hp, false)) => pymin(dealt, hp),
            _ => dealt,
        };
        let heal = landed * f.row(f.drv.heal_pct);
        f.heal(heal, "bash");
        f.as_extra += f.row(f.drv.as_gain);
        f.as_extra_until = pymax(f.as_extra_until, f.t + f.row(f.drv.as_dur));
        if f.drv.upgrade {
            let aims = f.nearest(f.row(f.drv.n_beams));
            let lines: Vec<Sel> = aims.iter().map(|aim| line_through(f, aim, None, false)).collect();
            let fall = f.row(f.drv.beam_fall);
            for line in lines {
                for (i, d) in line.iter().enumerate() {
                    f.hit_ability(f.drv.beam, Some(d), "edm beams", falloff(i, fall, 0.0));
                }
            }
        }
    }
}

const KARTHUS19_RECAST: u32 = 1;

/// Karthus (DA_Karthus19): cost 2, Magic Caster.
/// Ability: Requiem.
///
/// After the cast's delay (the timeline's effect point), MagicDamageCalc1
/// on the current target. If that kills it, the ability is cast again at
/// PercentDamageOfPreviousCast of the previous one's damage (70%, then 49%,
/// ...) on the next current target, after the same delay. A recast is not a
/// new cast: it costs no mana, opens no cast window and counts toward
/// nothing cast-based. The data gives a recast no timing of its own.
#[derive(Clone)]
pub struct Karthus19 {
    /// The brief delay: how long the cast took from its start to landing.
    delay: f64,
    /// Recasts queued, by damage multiplier, oldest first.
    pending: Vec<f64>,
    recast: RowId,
    requiem: CalcId,
}

impl Karthus19 {
    fn requiem(f: &mut Fight<Self>, mult: f64) {
        let d = match f.target() {
            Some(d) => d,
            None => return,
        };
        f.hit_ability(f.drv.requiem, Some(d), "requiem", mult);
        if !f.d(d).alive && f.target().is_some() {
            let next = mult * f.row(f.drv.recast);
            f.drv.pending.push(next);
            f.after(f.drv.delay, KARTHUS19_RECAST);
        }
    }
}

impl Driver for Karthus19 {
    const NAME: &'static str = "Karthus19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Karthus19 { delay: 0.0, pending: Vec::new(), recast: k.row("PercentDamageOfPreviousCast"),
                    requiem: k.calc("MagicDamageCalc1") }
    }

    fn cast_started(f: &mut Fight<Self>, lands: f64) {
        f.drv.delay = lands;
    }

    fn cast(f: &mut Fight<Self>) {
        Self::requiem(f, 1.0);
    }

    fn event(f: &mut Fight<Self>, tag: u32) {
        if tag == KARTHUS19_RECAST && !f.drv.pending.is_empty() {
            let mult = f.drv.pending.remove(0);
            Self::requiem(f, mult);
        }
    }
}

/// "fire 2 shots at target": the shot count is in the ability text alone,
/// with no curve row.
const LUCIAN19_SHOTS: i64 = 2;

/// Lucian (DA_Lucian19): cost 2, Attack Caster.
/// Ability: Relentless Pursuit.
///
/// Two shots of PhysicalDamageCalc1 at the target the cast lands on, both
/// at it and landing together, so a lethal first shot wastes the second.
/// The dash to a nearby hex (MinDashDistance) is positioning, which the
/// fight does not have.
///
/// Encore: a shot is the projectile his ability fires, so Encore's extra
/// one is a third shot at the same target at `f.fx.encore` of a shot's
/// damage, landing with the other two.
#[derive(Clone)]
pub struct Lucian19 {
    shot: CalcId,
}

impl Driver for Lucian19 {
    const NAME: &'static str = "Lucian19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Lucian19 { shot: k.calc("PhysicalDamageCalc1") }
    }

    fn cast(f: &mut Fight<Self>) {
        let d = match f.target() {
            Some(d) => d,
            None => return,
        };
        for _ in 0..LUCIAN19_SHOTS {
            f.hit_ability(f.drv.shot, Some(d), "shots", 1.0);
        }
        let encore = f.fx.encore;
        if encore > 0.0 {
            f.hit_ability(f.drv.shot, Some(d), "encore", encore);
        }
    }
}
