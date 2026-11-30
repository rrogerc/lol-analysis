//! Set 19 drivers, slice c5b: 5-cost units, second half.
//!
//! Helpers only this slice needs stay in this file and stay private.

use crate::driver::Driver;
use crate::drivers::set19::helpers::{falloff, hold_mana, line_through, share, shield_lock,
                                     shield_lock_broke, Every, HasShieldLock, ShieldLock};
use crate::fight::{Deal, Fight, Sel, TICK_S};
use crate::kit::{CalcId, DType, Kit, RowId, Runtime};
use crate::pyf::{pyint, pymax, pymin};
use crate::spec::UnitSpec;

/// Hexes between two slots on the schematic board, |dlane| + |drow| (the
/// distance `f.within` measures). A board without positions (the bench's
/// synthetic fixtures) puts everyone at the epicenter.
fn hex_distance<D: Driver>(f: &Fight<D>, a: usize, b: usize) -> f64 {
    match (f.d(a).position, f.d(b).position) {
        (Some(p), Some(q)) => ((p.0 - q.0).abs() + (p.1 - q.1).abs()) as f64,
        _ => 0.0,
    }
}

/// Nunu & Willump (DA_Nunu19): cost 5, Magic Specialist.
/// It's the Time to Disco!: a Specialist on a plain mana bar, so the engine
/// grants no attack mana and the driver pays the kit's own ManaRegen every
/// tick (the engine's regeneration rule, outside the mana lock). The disco
/// ball rolls from combat start and hits every enemy it passes through once
/// per DamageCooldown: the Set 19 line rule through the current target (the packed
/// frontline in the clump, the target alone spread out). Each cast adds one
/// stack of SizeDamageIncrease to the ball's damage for the rest of combat
/// (MagicDamageCalc1 multiplies by MagicDamageCalc2, whose Stack term the
/// driver feeds with the casts so far). Disco: he heals the trait's share
/// of his max health every PercentHealthTickRate seconds, and after
/// CastRequirement casts Disco Fever grants him PercentAttackSpeed.
#[derive(Clone)]
pub struct Nunu19 {
    regen: RowId,
    cooldown: RowId,
    heal_pct: RowId,
    heal_rate: RowId,
    fever_casts: RowId,
    fever_as: RowId,
    ball: CalcId,
    /// Casts so far: the Stack the ball's damage scales with.
    stacks: i64,
    next_roll: f64,
    next_heal: f64,
}

impl Driver for Nunu19 {
    const NAME: &'static str = "Nunu19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Nunu19 { regen: k.row("ManaRegen"), cooldown: k.row("DamageCooldown"),
                 heal_pct: k.row("Unique.PercentHealthPerSecond"),
                 heal_rate: k.row("Unique.PercentHealthTickRate"),
                 fever_casts: k.row("Unique.CastRequirement"),
                 fever_as: k.row("Unique.PercentAttackSpeed"),
                 ball: k.calc("MagicDamageCalc1"), stacks: 0, next_roll: 0.0, next_heal: 0.0 }
    }

    fn init(f: &mut Fight<Self>) {
        f.drv.next_roll = f.row(f.drv.cooldown);
        f.drv.next_heal = f.row(f.drv.heal_rate);
    }

    fn tick(f: &mut Fight<Self>) {
        // (a standalone fight still ticks a fallen unit; his ball stops with him)
        if !f.alive_unit {
            return;
        }
        // "Gain 10 Mana Regen": the engine's own regeneration arithmetic,
        // for the part of the tick outside the mana lock.
        let free = f.t - pymax(f.t - TICK_S, f.lock_until);
        if free > 0.0 {
            let regen = f.row(f.drv.regen);
            f.gain_mana(regen * free);
        }
        let cooldown = f.row(f.drv.cooldown);
        while cooldown > 0.0 && f.t >= f.drv.next_roll - 1e-9 {
            f.drv.next_roll += cooldown;
            let Some(target) = f.target() else { break };
            let reach = line_through(f, target, None, false);
            let stacks = f.drv.stacks as f64;
            let dtype = f.kit.calc_dtype(f.drv.ball);
            for d in reach.iter() {
                let amount = f.calc_rt(f.drv.ball, Runtime { values: &[("Stack", stacks)] });
                f.deal(amount, dtype, Some(d), "disco ball", Deal::ABILITY);
            }
        }
        let rate = f.row(f.drv.heal_rate);
        while rate > 0.0 && f.t >= f.drv.next_heal - 1e-9 {
            f.drv.next_heal += rate;
            // "heals for 0.8% max Health per second", paid every tick period
            let amount = f.row(f.drv.heal_pct) * rate * f.max_hp();
            f.heal(amount, "disco");
        }
    }

    fn cast(f: &mut Fight<Self>) {
        f.drv.stacks += 1;
        if f.drv.stacks == pyint(f.row(f.drv.fever_casts)) {
            f.as_extra = f.row(f.drv.fever_as);
            f.as_extra_until = 1e9;
        }
    }
}

/// Pyke (DA_Pyke19): cost 5, Attack Fighter.
/// Execute Gon' Give it to Ya: PhysicalDamageCalc1 to the target and
/// PhysicalDamageCalc2 to the others in the X (an area with no stated
/// radius: the Set 19 line rule without its target, the packed frontline in
/// the clump, nobody spread out), then every enemy it struck that is under
/// GenericCalc1 of its max health is executed. The passive: whenever an
/// enemy is under that share, he casts on it at once, for free, with the X
/// around it. The driver looks for such an enemy after every attack, every
/// cast and every tick (burns and other damage over time land there).
#[derive(Clone)]
pub struct Pyke19 {
    threshold: CalcId,
    main: CalcId,
    x: CalcId,
}

/// The ability on `center`: the main hit, the X around it, the executions.
fn pyke_strike(f: &mut Fight<Pyke19>, center: usize, src: &'static str) {
    let others = line_through(f, center, None, true);
    f.hit_ability(f.drv.main, Some(center), src, 1.0);
    for d in others.iter() {
        f.hit_ability(f.drv.x, Some(d), "x shape", 1.0);
    }
    let mut struck = Sel::one(center);
    for d in others.iter() {
        struck.push(d);
    }
    let threshold = f.calc(f.drv.threshold);
    for d in struck.iter() {
        let victim = f.d(d);
        if victim.alive && !victim.immortal && victim.hp < threshold * victim.max_hp {
            f.execute(d, "execute");
        }
    }
}

/// The passive: a free cast on each enemy under the threshold. Each strike
/// executes the enemy it is aimed at, so the loop ends; the bound is a guard.
fn pyke_passive(f: &mut Fight<Pyke19>) {
    for _ in 0..f.targets.len() {
        if !f.alive_unit {
            return;
        }
        let threshold = f.calc(f.drv.threshold);
        let low = (0..f.targets.len()).find(|&i| {
            let d = f.d(i);
            d.alive && !d.immortal && d.hp < threshold * d.max_hp
        });
        match low {
            Some(i) => pyke_strike(f, i, "passive"),
            None => return,
        }
    }
}

impl Driver for Pyke19 {
    const NAME: &'static str = "Pyke19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Pyke19 { threshold: k.calc("GenericCalc1"), main: k.calc("PhysicalDamageCalc1"),
                 x: k.calc("PhysicalDamageCalc2") }
    }

    fn attack(f: &mut Fight<Self>, target: usize) {
        f.hit_attack(target, 1.0, "auto");
        pyke_passive(f);
    }

    fn cast(f: &mut Fight<Self>) {
        if let Some(target) = f.target() {
            pyke_strike(f, target, "ability");
        }
        pyke_passive(f);
    }

    fn tick(f: &mut Fight<Self>) {
        pyke_passive(f);
    }
}

/// "summon 3 speakers": the count is in the ability text and has no row.
const RELL19_SPEAKERS: usize = 3;
/// "Each second, they blast a wave of sound": the period is in the text
/// (SpeakerAttackSpeed is 0 at every star and does not give it).
const RELL19_WAVE_S: f64 = 1.0;
/// Beat Master: "every 3rd attack deals ...": in the trait text, no row.
const RELL19_LINE_EVERY: i64 = 3;
const RELL19_WAVE: u32 = 1;

/// Rell (DA_Rell19): cost 5, Magic Tank.
/// Rhythm Blaster / Metal Pony Club. Unmounted, the cast shields ShieldCalc1
/// for ShieldDuration and summons three speakers; each second of that
/// window every speaker blasts a wave (MagicDamageCalc1, her armor plus
/// magic resist at that moment) through the line rule. The mana lock lasts
/// the ShieldDuration the effect runs, from when it lands (TFTraits'
/// effectDuration rule, adopted). Beat Master: the first time a hit leaves
/// her at or under Trait_PercentHealthTransform she mounts, heals what she
/// is missing over Trait_ReviveTime (the share of the remaining window
/// every tick, so she ends it full), loses Trait_MaxManaReduction max mana,
/// and every third attack from then on adds the trait's line damage, a
/// share of her armor plus magic resist by star (Level1, Level2, Level3).
/// A cast begun mounted is Metal Pony Club: MagicDamageCalc3 to the target
/// and MagicDamageCalc2 split among the enemies within two hexes of it, the
/// target included. Which of the two a cast is is settled when it begins: a
/// Rhythm Blaster whose animation she mounts during still lands as one.
#[derive(Clone)]
pub struct Rell19 {
    shield_dur: RowId,
    transform: RowId,
    revive: RowId,
    mana_cut: RowId,
    line: [RowId; 3],
    pony_radius: RowId,
    shield: CalcId,
    wave: CalcId,
    slam_split: CalcId,
    slam_center: CalcId,
    mounted: bool,
    /// Whether the cast under way began mounted.
    pony_cast: bool,
    mounted_attacks: Every,
    /// The mount's heal: (when she is full again, the last tick paid).
    mount_heal: Option<(f64, f64)>,
}

fn rell_wave(f: &mut Fight<Rell19>) {
    for _ in 0..RELL19_SPEAKERS {
        let Some(target) = f.target() else { return };
        let reach = line_through(f, target, None, false);
        for d in reach.iter() {
            f.hit_ability(f.drv.wave, Some(d), "speakers", 1.0);
        }
    }
}

impl Driver for Rell19 {
    const NAME: &'static str = "Rell19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Rell19 { shield_dur: k.row("ShieldDuration"),
                 transform: k.row("Unique.Trait_PercentHealthTransform"),
                 revive: k.row("Unique.Trait_ReviveTime"),
                 mana_cut: k.row("Unique.Trait_MaxManaReduction"),
                 line: [k.row("Unique.Trait_LineDamagePercentArmorMR_Level1"),
                        k.row("Unique.Trait_LineDamagePercentArmorMR_Level2"),
                        k.row("Unique.Trait_LineDamagePercentArmorMR_Level3")],
                 pony_radius: k.row("PonyHexRadius"), shield: k.calc("ShieldCalc1"),
                 wave: k.calc("MagicDamageCalc1"), slam_split: k.calc("MagicDamageCalc2"),
                 slam_center: k.calc("MagicDamageCalc3"), mounted: false,
                 pony_cast: false, mounted_attacks: Every::default(), mount_heal: None }
    }

    fn attack(f: &mut Fight<Self>, target: usize) {
        f.hit_attack(target, 1.0, "auto");
        if f.drv.mounted && f.drv.mounted_attacks.hit(RELL19_LINE_EVERY) {
            let star = f.sheet.star.clamp(1, 3) as usize;
            let share_of = f.row(f.drv.line[star - 1]);
            let amount = share_of * (f.armor_now() + f.mr_now());
            if let Some(aim) = f.target() {
                let reach = line_through(f, aim, None, false);
                for d in reach.iter() {
                    f.deal(amount, DType::Magic, Some(d), "beat master", Deal::ABILITY);
                }
            }
        }
    }

    fn cast_started(f: &mut Fight<Self>, _lands: f64) {
        f.drv.pony_cast = f.drv.mounted;
    }

    fn cast(f: &mut Fight<Self>) {
        if f.drv.pony_cast {
            let Some(center) = f.target() else { return };
            let reach = f.within(f.row(f.drv.pony_radius), Some(center), false);
            let part = share(reach.len());
            f.hit_ability(f.drv.slam_center, Some(center), "pony slam", 1.0);
            for d in reach.iter() {
                f.hit_ability(f.drv.slam_split, Some(d), "pony split", part);
            }
            return;
        }
        let dur = f.row(f.drv.shield_dur);
        let amount = f.calc(f.drv.shield);
        f.shield(amount, dur, "rhythm blaster", false);
        let waves = pyint(dur / RELL19_WAVE_S + 1e-9);
        for k in 1..=waves {
            f.after(RELL19_WAVE_S * (k as f64), RELL19_WAVE);
        }
        hold_mana(f, dur);
    }

    fn event(f: &mut Fight<Self>, tag: u32) {
        if tag == RELL19_WAVE {
            rell_wave(f);
        }
    }

    fn hit(f: &mut Fight<Self>, _attacker: Option<usize>, _damage: f64) {
        if f.drv.mounted || !f.alive_unit || f.hp <= 0.0 || f.hp_frac() > f.row(f.drv.transform) {
            return;
        }
        f.drv.mounted = true;
        f.drv.mounted_attacks.reset();
        let cut = f.row(f.drv.mana_cut);
        f.sheet.mana_max = pymax(0.0, f.sheet.mana_max - cut);
        let revive = f.row(f.drv.revive);
        f.drv.mount_heal = Some((f.t + revive, f.t));
    }

    fn tick(f: &mut Fight<Self>) {
        if let Some((until, last)) = f.drv.mount_heal {
            let span = pymin(f.t, until) - last;
            let left = until - last;
            if span > 0.0 && left > 0.0 {
                let missing = f.max_hp() - f.hp;
                f.heal(missing * (span / left), "mount up");
            }
            f.drv.mount_heal = if f.t >= until - 1e-9 { None } else { Some((until, f.t)) };
        }
    }
}

/// Taliyah (DA_Taliyah19): cost 5, Magic Caster.
/// Crowd Surfing: SmallSpellNumRocks rocks at the target, each
/// MagicDamageCalc2, all landing together with the cast. Every
/// WaveEveryNthCast-th cast is the surf instead: MagicDamageCalc1 plus
/// GenericCalc1 of each enemy's max health, through the line rule aimed at
/// the target, and a KnockupDuration knock-up on the enemies it leaves
/// standing. The 3-star treasure rows are 0 at 1 and 2 stars.
///
/// Encore: a rock is the projectile her ability throws, so Encore's extra
/// one is one more rock at the target at `f.fx.encore` of a rock's damage,
/// landing with the others. The surf is Taliyah herself riding a wave, not
/// a projectile, so it gets none.
#[derive(Clone)]
pub struct Taliyah19 {
    rocks: RowId,
    wave_every: RowId,
    knockup: RowId,
    rock: CalcId,
    surf: CalcId,
    surf_pct: CalcId,
    casts: Every,
}

impl Driver for Taliyah19 {
    const NAME: &'static str = "Taliyah19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Taliyah19 { rocks: k.row("SmallSpellNumRocks"), wave_every: k.row("WaveEveryNthCast"),
                    knockup: k.row("KnockupDuration"), rock: k.calc("MagicDamageCalc2"),
                    surf: k.calc("MagicDamageCalc1"), surf_pct: k.calc("GenericCalc1"),
                    casts: Every::default() }
    }

    fn cast(f: &mut Fight<Self>) {
        let Some(target) = f.target() else { return };
        let every = pyint(f.row(f.drv.wave_every));
        if f.drv.casts.hit(every) {
            let reach = line_through(f, target, None, false);
            let pct = f.calc(f.drv.surf_pct);
            for d in reach.iter() {
                let amount = f.calc(f.drv.surf) + pct * f.d(d).max_hp;
                f.deal(amount, DType::Magic, Some(d), "surf", Deal::ABILITY);
            }
            let standing = f.alive_of(&reach);
            let knockup = f.row(f.drv.knockup);
            f.stun(&standing, knockup);
            return;
        }
        for _ in 0..pyint(f.row(f.drv.rocks)) {
            f.hit_ability(f.drv.rock, Some(target), "rocks", 1.0);
        }
        let encore = f.fx.encore;
        if encore > 0.0 {
            f.hit_ability(f.drv.rock, Some(target), "encore", encore);
        }
    }
}

/// Teemo (DA_Teemo19): cost 5, Magic Caster.
/// Going Viral: every attack applies Viral, MagicDamageCalc1 over
/// ViralDuration, and each application is its own instance. An enemy that
/// dies while infected becomes a zombie that explodes on the first
/// uninfected enemy (the current target, then slot order; the current
/// target if everyone is infected), dealing MagicDamageCalc2 to it and the
/// enemies adjacent to it and infecting them, at once. The mushroom infects
/// every enemy within 3 hexes of the target, then deals MagicDamageCalc3,
/// PercentReductionFromCenter less per hex from the target. Hype Man is
/// economy.
#[derive(Clone)]
pub struct Teemo19 {
    viral_dur: RowId,
    shroom_radius: RowId,
    shroom_fall: RowId,
    zombie_radius: RowId,
    viral: CalcId,
    zombie: CalcId,
    shroom: CalcId,
    /// When each slot's Viral runs out (paired with the dummy's `mark`, which
    /// the engine clears when a slot's occupant changes).
    infected: Vec<f64>,
}

fn teemo_infected(f: &Fight<Teemo19>, i: usize) -> bool {
    f.d(i).mark && i < f.drv.infected.len() && f.t < f.drv.infected[i]
}

fn teemo_infect(f: &mut Fight<Teemo19>, i: usize) {
    if !f.d(i).alive {
        return;
    }
    let dur = f.row(f.drv.viral_dur);
    f.dot_ability(f.drv.viral, Some(i), dur, "viral", 1.0);
    f.dm(i).mark = true;
    if i < f.drv.infected.len() {
        f.drv.infected[i] = f.t + dur;
    }
}

impl Driver for Teemo19 {
    const NAME: &'static str = "Teemo19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Teemo19 { viral_dur: k.row("ViralDuration"), shroom_radius: k.row("MushroomHexRadius"),
                  shroom_fall: k.row("PercentReductionFromCenter"),
                  zombie_radius: k.row("ZombieHexRadius"), viral: k.calc("MagicDamageCalc1"),
                  zombie: k.calc("MagicDamageCalc2"), shroom: k.calc("MagicDamageCalc3"),
                  infected: Vec::new() }
    }

    fn init(f: &mut Fight<Self>) {
        f.drv.infected = vec![0.0; f.targets.len()];
    }

    fn attack(f: &mut Fight<Self>, target: usize) {
        f.hit_attack(target, 1.0, "auto");
        teemo_infect(f, target);
    }

    fn cast(f: &mut Fight<Self>) {
        let Some(center) = f.target() else { return };
        let reach = f.within(f.row(f.drv.shroom_radius), Some(center), false);
        for d in reach.iter() {
            teemo_infect(f, d);
        }
        let fall = f.row(f.drv.shroom_fall);
        for d in reach.iter() {
            let mult = pymax(0.0, 1.0 - fall * hex_distance(f, center, d));
            f.hit_ability(f.drv.shroom, Some(d), "mushroom", mult);
        }
    }

    fn kill(f: &mut Fight<Self>, target: usize) {
        if !teemo_infected(f, target) {
            return;
        }
        let order = f.nearest(f.targets.len() as f64);
        let fresh = order.iter().find(|&d| !teemo_infected(f, d));
        let Some(dest) = fresh.or_else(|| f.target()) else { return };
        let reach = f.within(f.row(f.drv.zombie_radius), Some(dest), false);
        for d in reach.iter() {
            f.hit_ability(f.drv.zombie, Some(d), "zombie", 1.0);
        }
        for d in reach.iter() {
            teemo_infect(f, d);
        }
    }
}

/// "The next 5 attacks": the count is in the ability text and has no row.
const TWISTEDFATE19_CARDS: i64 = 5;
/// "to 2 nearby enemies": in the text, no row.
const TWISTEDFATE19_SPLASH: usize = 2;
/// A card replaces an attack: ability damage (it crits only with
/// Precision) that applies on-attack effects like the attack it replaces.
const TWISTEDFATE19_CARD_HIT: Deal = Deal { applies_on_attack: true, applies_on_spell: false,
                                             ..Deal::ABILITY };

/// Twisted Fate (DA_TwistedFate19): cost 5, Magic Marksman.
/// Wildcard Cortado: the next five attacks gain AttackSpeedCalc1 attack
/// speed and become cards, MagicDamageCalc2 to the target and
/// MagicDamageCalc1 to the two nearest other enemies. He is casting until
/// the cards are spent, so they grant no mana; mana comes in again from the
/// fifth card on. The attack speed goes on as the cast starts: with no cast
/// animation on file the cast keeps the flat rules, and the engine times the
/// first card right after the attack that filled the bar. Both are Set 19's
/// rule for every "next N attacks" kit (driver guide, section 3). The shop draw
/// is economy and Tango buffs an ally: neither is simulated.
#[derive(Clone)]
pub struct TwistedFate19 {
    speed: CalcId,
    card: CalcId,
    splash: CalcId,
    cards: i64,
}

impl Driver for TwistedFate19 {
    const NAME: &'static str = "TwistedFate19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        TwistedFate19 { speed: k.calc("AttackSpeedCalc1"), card: k.calc("MagicDamageCalc2"),
                        splash: k.calc("MagicDamageCalc1"), cards: 0 }
    }

    fn cast_started(f: &mut Fight<Self>, _lands: f64) {
        f.as_extra = f.calc(f.drv.speed);
        f.as_extra_until = 1e9;
    }

    fn cast(f: &mut Fight<Self>) {
        f.drv.cards = TWISTEDFATE19_CARDS;
        f.lock_until = 1e9;
    }

    fn attack(f: &mut Fight<Self>, target: usize) {
        let left = f.drv.cards;
        if left <= 0 {
            f.hit_attack(target, 1.0, "auto");
            return;
        }
        f.drv.cards = left - 1;
        let mut others = Sel::default();
        for d in f.nearest((TWISTEDFATE19_SPLASH + 1) as f64).iter() {
            if d != target && others.len() < TWISTEDFATE19_SPLASH {
                others.push(d);
            }
        }
        let amount = f.calc(f.drv.card);
        let dtype = f.kit.calc_dtype(f.drv.card);
        f.deal(amount, dtype, Some(target), "cards", TWISTEDFATE19_CARD_HIT);
        for d in others.iter() {
            f.hit_ability(f.drv.splash, Some(d), "card splash", 1.0);
        }
        if left - 1 == 0 {
            f.as_extra_until = f.t;
            // Attack mana is granted before this hook, so the last card
            // grants none; regeneration resumes for the time after it.
            f.lock_until = f.t;
        }
    }
}

/// Vi (DA_Vi19): cost 5, Attack Fighter.
/// Drop the Beatdown: ShieldCalc1 for ShieldDuration, ShieldCalc2 to
/// NumBonusAlliesForShield allies (counted, not simulated), then
/// BoardSlamsTotal slams, all landing with the cast: each PhysicalDamageCalc1
/// to the current target and PhysicalDamageCalc2 to every other enemy within
/// 2 hexes of it; every NumStrikesForSimulatedAuto-th slam counts as an
/// attack for on-attack stacks. Mana is locked while the shield holds
/// (TFTraits' shieldHolds rule, adopted).
///
/// EDM Upgrade (`f.trait_upgrade`: EDM active, at 2): EDMExtraSlams more
/// slams, landing with the rest, and when they have landed she heals
/// EDMUpgradeHealPercent of the damage the ability dealt (what landed: an
/// overkill counts the health the enemy had, as the engine's omnivamp does).
#[derive(Clone)]
pub struct Vi19 {
    lock: ShieldLock,
    upgrade: bool,
    shield_dur: RowId,
    allies: RowId,
    slams: RowId,
    per_auto: RowId,
    radius: RowId,
    extra_slams: RowId,
    upgrade_heal: RowId,
    shield: CalcId,
    ally_shield: CalcId,
    slam: CalcId,
    splash: CalcId,
}

impl Vi19 {
    /// One hit, returning what landed: `hit_ability` returns the hit before
    /// the enemy's health caps it.
    fn landed(f: &mut Fight<Self>, calc: CalcId, d: usize, src: &'static str) -> f64 {
        let (hp, immortal) = (f.d(d).hp, f.d(d).immortal);
        let dealt = f.hit_ability(calc, Some(d), src, 1.0);
        if immortal { dealt } else { pymin(dealt, hp) }
    }
}

impl HasShieldLock for Vi19 {
    fn shield_lock_mut(&mut self) -> &mut ShieldLock {
        &mut self.lock
    }
}

impl Driver for Vi19 {
    const NAME: &'static str = "Vi19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Vi19 { lock: ShieldLock::default(), upgrade: false, shield_dur: k.row("ShieldDuration"),
               allies: k.row("NumBonusAlliesForShield"), slams: k.row("BoardSlamsTotal"),
               per_auto: k.row("NumStrikesForSimulatedAuto"), radius: k.row("SlamHexRadius"),
               extra_slams: k.row("EDMExtraSlams"), upgrade_heal: k.row("EDMUpgradeHealPercent"),
               shield: k.calc("ShieldCalc1"), ally_shield: k.calc("ShieldCalc2"),
               slam: k.calc("PhysicalDamageCalc1"), splash: k.calc("PhysicalDamageCalc2") }
    }

    fn init(f: &mut Fight<Self>) {
        f.drv.upgrade = f.trait_upgrade("DA_EDM19");
    }

    fn cast(f: &mut Fight<Self>) {
        let dur = f.row(f.drv.shield_dur);
        let amount = f.calc(f.drv.shield);
        shield_lock(f, amount, dur, "shield");
        let ally = f.calc(f.drv.ally_shield);
        for _ in 0..pyint(f.row(f.drv.allies)) {
            f.shield_ally_for(ally, dur);
        }
        let per_auto = pyint(f.row(f.drv.per_auto));
        let radius = f.row(f.drv.radius);
        let mut slams = pyint(f.row(f.drv.slams));
        if f.drv.upgrade {
            slams += pyint(f.row(f.drv.extra_slams));
        }
        let mut strikes = Every::default();
        let mut dealt = 0.0;
        for _ in 0..slams {
            let Some(target) = f.target() else { break };
            let splash = f.within(radius, Some(target), true);
            dealt += Self::landed(f, f.drv.slam, target, "slams");
            for d in splash.iter() {
                dealt += Self::landed(f, f.drv.splash, d, "slam splash");
            }
            if strikes.hit(per_auto) {
                f.simulated_attack(target);
            }
        }
        if f.drv.upgrade {
            let heal = dealt * f.row(f.drv.upgrade_heal);
            f.heal(heal, "edm heal");
        }
    }

    fn hit(f: &mut Fight<Self>, _attacker: Option<usize>, _damage: f64) {
        shield_lock_broke(f);
    }
}

/// Vladimir (DA_Vladimir19): cost 5, Magic Fighter.
/// The Opera Phantom: PassiveOmnivamp omnivamp from the start. The cast
/// deals MagicDamageCalc1 to the NumEnemiesMainCast nearest enemies, and
/// every NumCastsForChandelier-th cast also drops the chandelier on the
/// target: MagicDamageCalc2 to every enemy, DamageReductionPerHexFromCenter
/// less per hex from the target, never under DamageMinimumPercent. The
/// cast Captivates the struck enemies still standing for
/// CaptivateSpellDuration.
///
/// Passive: "Debuffed enemies are Captivated". From the start and every
/// tick, a standing enemy that carries a debuff the engine keeps (Sunder or
/// Shred, timed or the team's standing ones, a flat armor or magic resist
/// strip, a Burn, a Mana Reave) and is not Captivated is Captivated for
/// CaptivateDuration. A production fight's board carries the team's
/// Sunder and Shred on every enemy, so there every enemy is Captivated from
/// the start; the bench's board carries none. Wound, Slow, Weaken and
/// Vulnerable leave no state on a dummy the passive could read. What
/// Captivation does is the Classical trait's.
#[derive(Clone)]
pub struct Vladimir19 {
    omnivamp: RowId,
    n_enemies: RowId,
    every: RowId,
    fall: RowId,
    floor: RowId,
    captivate_debuffed: RowId,
    captivate_cast: RowId,
    main: CalcId,
    chandelier: CalcId,
    casts: Every,
}

impl Vladimir19 {
    /// Whether slot `d` carries a debuff the engine keeps on a dummy.
    fn debuffed(f: &Fight<Self>, d: usize) -> bool {
        let tg = f.d(d);
        let t = f.t;
        tg.baseline_sunder > 0.0 || tg.baseline_shred > 0.0
            || (tg.sunder > 0.0 && t < tg.sunder_until) || (tg.shred > 0.0 && t < tg.shred_until)
            || tg.armor_flat > 0.0 || tg.mr_flat > 0.0
            || (tg.burn_pct > 0.0 && t <= tg.burn_until)
            || (tg.burn_stack > 0.0 && t <= tg.burn_stack_until)
            || tg.mana_reave > 0.0
    }

    /// The passive: Captivate every debuffed enemy not Captivated now.
    fn captivate_debuffed(f: &mut Fight<Self>) {
        let mut found = Sel::default();
        for d in f.alive().iter() {
            if !f.captivated(d) && Self::debuffed(f, d) {
                found.push(d);
            }
        }
        if !found.is_empty() {
            f.captivate(&found, f.row(f.drv.captivate_debuffed));
        }
    }
}

impl Driver for Vladimir19 {
    const NAME: &'static str = "Vladimir19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Vladimir19 { omnivamp: k.row("PassiveOmnivamp"), n_enemies: k.row("NumEnemiesMainCast"),
                     every: k.row("NumCastsForChandelier"),
                     fall: k.row("DamageReductionPerHexFromCenter"),
                     floor: k.row("DamageMinimumPercent"),
                     captivate_debuffed: k.row("CaptivateDuration"),
                     captivate_cast: k.row("CaptivateSpellDuration"), main: k.calc("MagicDamageCalc1"),
                     chandelier: k.calc("MagicDamageCalc2"), casts: Every::default() }
    }

    fn init(f: &mut Fight<Self>) {
        f.sheet.omnivamp += f.row(f.drv.omnivamp);
        Self::captivate_debuffed(f);
    }

    fn tick(f: &mut Fight<Self>) {
        Self::captivate_debuffed(f);
    }

    fn cast(f: &mut Fight<Self>) {
        let Some(center) = f.target() else { return };
        let struck = f.nearest(f.row(f.drv.n_enemies));
        let everyone = f.alive();
        let chandelier = f.drv.casts.hit(pyint(f.row(f.drv.every)));
        for d in struck.iter() {
            f.hit_ability(f.drv.main, Some(d), "phantom", 1.0);
        }
        // "... to the 3 nearest enemies and Captivate them"
        f.captivate(&struck, f.row(f.drv.captivate_cast));
        if chandelier {
            let (fall, floor) = (f.row(f.drv.fall), f.row(f.drv.floor));
            for d in everyone.iter() {
                let hexes = pyint(hex_distance(f, center, d)).max(0) as usize;
                f.hit_ability(f.drv.chandelier, Some(d), "chandelier", falloff(hexes, fall, floor));
            }
        }
    }
}

/// Zeri (DA_Zeri19): cost 5, Attack Caster.
/// Lasers After Midnight: NumLasers lasers in a row, all landing with the
/// cast, each a line aimed at the current target (the packed frontline
/// through it in the clump, the target alone spread out) for
/// PhysicalDamageCalc1, ignoring ArmorPen of the armor they meet. Every
/// SimulateAutoEveryXLasers-th laser counts as an attack for on-attack
/// stacks. Goth: the first time she damages an enemy the bats steal
/// UniqueTraitADSteal attack damage from it (the dummy hits back that much
/// weaker) and give it to her.
#[derive(Clone)]
pub struct Zeri19 {
    lasers: RowId,
    pen: RowId,
    sim_every: RowId,
    steal: RowId,
    laser: CalcId,
    stolen: bool,
}

/// Goth, once per fight: on the first enemy she damages.
fn zeri_goth(f: &mut Fight<Zeri19>, victim: usize) {
    if f.drv.stolen {
        return;
    }
    f.drv.stolen = true;
    let steal = f.row(f.drv.steal);
    f.ad_extra += steal;
    let d = f.dm(victim);
    d.ad *= 1.0 - steal;
}

impl Driver for Zeri19 {
    const NAME: &'static str = "Zeri19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Zeri19 { lasers: k.row("NumLasers"), pen: k.row("ArmorPen"),
                 sim_every: k.row("SimulateAutoEveryXLasers"),
                 steal: k.row("Unique.UniqueTraitADSteal"), laser: k.calc("PhysicalDamageCalc1"),
                 stolen: false }
    }

    fn attack(f: &mut Fight<Self>, target: usize) {
        if f.hit_attack(target, 1.0, "auto") > 0.0 {
            zeri_goth(f, target);
        }
    }

    fn cast(f: &mut Fight<Self>) {
        let pen = f.row(f.drv.pen);
        let every = pyint(f.row(f.drv.sim_every));
        let mut fired = Every::default();
        for _ in 0..pyint(f.row(f.drv.lasers)) {
            let Some(target) = f.target() else { break };
            let reach = line_through(f, target, None, false);
            // the lasers' own armor penetration, for these hits only
            let slot = f.armor_ignore_buffs.len();
            f.armor_ignore_buffs.push((pen, 1e9));
            let mut dealt = 0.0;
            for d in reach.iter() {
                dealt += f.hit_ability(f.drv.laser, Some(d), "lasers", 1.0);
            }
            f.armor_ignore_buffs.remove(slot);
            if dealt > 0.0 {
                zeri_goth(f, target);
            }
            if fired.hit(every) {
                f.simulated_attack(target);
            }
        }
    }
}
