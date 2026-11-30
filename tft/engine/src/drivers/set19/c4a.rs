//! Set 19 drivers, slice c4a: 4-cost units, first third.
//!
//! Ahri (fox-fires that grow into a flow state), Alistar (heal, knock-up
//! slam, Country's durability), Alune (spotlight with a split and overkill),
//! Aurora (a line blast that favours the two healthiest), Garen (heal, wave,
//! weaken, Synthwave's low-health shield), Graves (empowered shotgun
//! attacks), Jhin (an ammo passive with violins and a fourth shot) and Jinx
//! (a missile barrage that grows with bonus attack speed).
//!
//! Lines and cones here take the Set 19 line rule (`helpers::line_through`):
//! the target first, then the other standing frontliners in the clump, so
//! they always reach the target, a backliner included. Each is chosen before
//! any damage, so a lethal first hit does not move it.

use crate::driver::Driver;
use crate::drivers::set19::helpers::{falloff, heal_over_time, line_through, share, tick_heal, Every,
                                     HasHot, Hot};
use crate::fight::{Deal, Fight, Sel};
use crate::kit::{CalcId, Kit, RowId};
use crate::pyf::{pyint, pymax, pymin, pyround};
use crate::spec::UnitSpec;

/// Ahri (DA_19_Ahri): Burn it Down. Fox-fires are a count she keeps: the
/// combat opens with `BaseFoxFires`, and each cast adds `FoxFiresPerCast`
/// after it lands, up to `MaxFoxFires`. A cast launches every fox-fire at
/// the target, one hit of MagicDamageCalc1 each. Once the count is at the
/// maximum she is in the flow, and every later cast instead launches a
/// heart at the target (MagicDamageCalc2) and splits the fox-fires one by
/// one, round robin from the target, over the enemies within
/// `HexRangeAroundTarget` hexes of it. Targets are fixed when the cast
/// lands, so fox-fires launched at a target that dies on the way are lost.
/// The flow's faster movement does nothing against stationary dummies.
#[derive(Clone)]
pub struct Ahri19 {
    fires: i64,
    flow: bool,
    base: RowId,
    per_cast: RowId,
    max: RowId,
    radius: RowId,
    fire: CalcId,
    heart: CalcId,
}

impl Driver for Ahri19 {
    const NAME: &'static str = "Ahri19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Ahri19 { fires: 0, flow: false, base: k.row("BaseFoxFires"), per_cast: k.row("FoxFiresPerCast"),
                 max: k.row("MaxFoxFires"), radius: k.row("HexRangeAroundTarget"),
                 fire: k.calc("MagicDamageCalc1"), heart: k.calc("MagicDamageCalc2") }
    }

    fn init(f: &mut Fight<Self>) {
        f.drv.fires = pyint(f.row(f.drv.base));
        f.drv.flow = false;
    }

    fn cast(f: &mut Fight<Self>) {
        let target = match f.target() {
            Some(d) => d,
            None => return,
        };
        let n = f.drv.fires;
        if f.drv.flow {
            // The area is the standing slots in slot order; the target is
            // the first standing slot, so the round robin starts on it.
            let area = f.within(f.row(f.drv.radius), Some(target), false);
            f.hit_ability(f.drv.heart, Some(target), "heart", 1.0);
            for i in 0..n {
                let d = area.get((i as usize) % area.len());
                f.hit_ability(f.drv.fire, Some(d), "fox-fires", 1.0);
            }
        } else {
            for _ in 0..n {
                f.hit_ability(f.drv.fire, Some(target), "fox-fires", 1.0);
            }
        }
        let max = pyint(f.row(f.drv.max));
        f.drv.fires = (n + pyint(f.row(f.drv.per_cast))).min(max);
        if f.drv.fires >= max {
            f.drv.flow = true;
        }
    }
}

/// Alistar (DA_Alistar19): Blue Cow Crying in the Rain. The heal is
/// HealthCalc1 raised by `HealingIncreaseBasedOnMissingHealthMax` times
/// the share of his health missing when the ability lands (up to double at
/// zero health). Then the slam: every enemy within `HexRange` hexes of the
/// target is knocked up for `StunDuration` (their attacks and spells in
/// that window are denied) and takes MagicDamageCalc1.
///
/// Country, his unique trait: at combat start, more than
/// `Unique.Country_HealthThreshold` bonus health (his maximum over his
/// star's base health, so items and traits) gives
/// `Unique.Country_Durability` durability for the whole fight.
#[derive(Clone)]
pub struct Alistar19 {
    heal: CalcId,
    slam: CalcId,
    missing_bonus: RowId,
    radius: RowId,
    stun: RowId,
    threshold: RowId,
    durability: RowId,
}

impl Driver for Alistar19 {
    const NAME: &'static str = "Alistar19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Alistar19 { heal: k.calc("HealthCalc1"), slam: k.calc("MagicDamageCalc1"),
                    missing_bonus: k.row("HealingIncreaseBasedOnMissingHealthMax"),
                    radius: k.row("HexRange"), stun: k.row("StunDuration"),
                    threshold: k.row("Unique.Country_HealthThreshold"),
                    durability: k.row("Unique.Country_Durability") }
    }

    fn init(f: &mut Fight<Self>) {
        let bonus = f.max_hp() - f.kit.hp_star;
        if bonus > f.row(f.drv.threshold) {
            let pct = f.row(f.drv.durability);
            f.buff_durability(pct, 1e9);
        }
    }

    fn cast(f: &mut Fight<Self>) {
        let missing = 1.0 - f.hp_frac();
        let amount = f.calc(f.drv.heal) * (1.0 + f.row(f.drv.missing_bonus) * missing);
        f.heal(amount, "heal");
        let hit = f.within(f.row(f.drv.radius), None, false);
        f.stun(&hit, f.row(f.drv.stun));
        for d in hit.iter() {
            f.hit_ability(f.drv.slam, Some(d), "slam", 1.0);
        }
    }
}

/// Alune (DA_Alune19): Spotlight. MagicDamageCalc1 on the target, then
/// MagicDamageCalc3 split evenly over every enemy within `HexRadius` hexes
/// of it (the target included), the area chosen when the ability lands. If
/// the target dies, what the spotlight and its share of the split had left
/// over, in pre-mitigation terms, is split between the `OverkillNumTargets`
/// nearest enemies as magic damage.
///
/// Heartsteel Upgrade (`f.trait_upgrade`: Heartsteel active at a Bias
/// breakpoint, Alune taken as the Bias): then `HeartsteelStan_NumMissiles`
/// blasts of MagicDamageCalc2, all landing with the cast, each at the
/// current target as it stands, so the ones after a kill go on to the next.
///
/// The row `MinimumDamage` (0.2) appears in no tooltip and is not read;
/// read as a floor on each enemy's share of the split it would never bind
/// here (at most five enemies share it).
#[derive(Clone)]
pub struct Alune19 {
    upgrade: bool,
    radius: RowId,
    overkill: RowId,
    n_blasts: RowId,
    spot: CalcId,
    split: CalcId,
    blast: CalcId,
}

impl Alune19 {
    /// One hit of `calc` times `mult` on `d`, returning the part of its
    /// pre-mitigation amount that went past the dummy's health (all of it
    /// when the dummy was already down). The engine adds a hit's full
    /// post-mitigation amount to `raw_total` and then takes at most the
    /// dummy's health from it, and a lethal hit triggers nothing else that
    /// deals damage to that dummy, so the health it had is what landed and
    /// the rest is the share left over.
    fn strike(f: &mut Fight<Self>, calc: CalcId, d: usize, src: &'static str, mult: f64) -> f64 {
        let pre = f.calc(calc) * mult;
        if !f.d(d).alive {
            return pre;
        }
        let (raw_before, hp_before) = (f.raw_total, f.d(d).hp);
        f.hit_ability(calc, Some(d), src, mult);
        if f.d(d).alive {
            return 0.0;
        }
        let full = f.raw_total - raw_before;
        if full <= 0.0 {
            return 0.0;
        }
        pre * pymax(0.0, full - hp_before) / full
    }
}

impl Driver for Alune19 {
    const NAME: &'static str = "Alune19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Alune19 { upgrade: false, radius: k.row("HexRadius"), overkill: k.row("OverkillNumTargets"),
                  n_blasts: k.row("HeartsteelStan_NumMissiles"), spot: k.calc("MagicDamageCalc1"),
                  split: k.calc("MagicDamageCalc3"), blast: k.calc("MagicDamageCalc2") }
    }

    fn init(f: &mut Fight<Self>) {
        f.drv.upgrade = f.trait_upgrade("DA_Heartsteel19");
    }

    fn cast(f: &mut Fight<Self>) {
        let target = match f.target() {
            Some(d) => d,
            None => return,
        };
        let area = f.within(f.row(f.drv.radius), Some(target), false);
        let part = share(area.len());
        let mut excess = Self::strike(f, f.drv.spot, target, "spotlight", 1.0);
        for d in area.iter() {
            let left = Self::strike(f, f.drv.split, d, "split", part);
            if d == target {
                excess += left;
            }
        }
        if excess > 0.0 {
            let dtype = f.kit.calc_dtype(f.drv.spot);
            let nearest = f.nearest(f.row(f.drv.overkill));
            let each = excess * share(nearest.len());
            for d in nearest.iter() {
                f.deal(each, dtype, Some(d), "overkill", Deal::ABILITY);
            }
        }
        if f.drv.upgrade {
            for _ in 0..pyint(f.row(f.drv.n_blasts)) {
                let Some(d) = f.target() else { break };
                f.hit_ability(f.drv.blast, Some(d), "heartsteel blasts", 1.0);
            }
        }
    }
}

/// "The 2 highest Health enemies" is spelled out in the ability text and
/// has no curve row.
const AURORA19_PRIMARY_TARGETS: usize = 2;

/// Aurora (DA_Aurora19): Between Worlds Apart. The blast goes through a
/// line toward the current target: the target and, in the clump, the
/// other standing frontliners. The two of them with the most health when
/// it lands (the first in slot order on a tie) take MagicDamageCalc2, the
/// rest MagicDamageCalc1. "The best line" is not searched for: the line is
/// the one the engine models, which never reaches the backline past a
/// standing frontline. The blinks move her and do nothing to the fight.
#[derive(Clone)]
pub struct Aurora19 {
    primary: CalcId,
    rest: CalcId,
}

impl Driver for Aurora19 {
    const NAME: &'static str = "Aurora19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Aurora19 { primary: k.calc("MagicDamageCalc2"), rest: k.calc("MagicDamageCalc1") }
    }

    fn cast(f: &mut Fight<Self>) {
        let target = match f.target() {
            Some(d) => d,
            None => return,
        };
        let hit = line_through(f, target, None, false);
        let mut top: [Option<usize>; AURORA19_PRIMARY_TARGETS] = [None; AURORA19_PRIMARY_TARGETS];
        for slot in 0..AURORA19_PRIMARY_TARGETS {
            let mut best: Option<usize> = None;
            for d in hit.iter() {
                if top.contains(&Some(d)) {
                    continue;
                }
                match best {
                    Some(b) if !(f.d(d).hp > f.d(b).hp) => {}
                    _ => best = Some(d),
                }
            }
            top[slot] = best;
        }
        for d in hit.iter() {
            if top.contains(&Some(d)) {
                f.hit_ability(f.drv.primary, Some(d), "blast", 1.0);
            } else {
                f.hit_ability(f.drv.rest, Some(d), "blast (rest)", 1.0);
            }
        }
    }
}

const GAREN19_WEAKEN_ENDS: u32 = 1;

/// Garen (DA_Garen19): Sword of Truth. HealthCalc1 heals
/// `PercentHealUpFront` of itself when the ability lands and the rest over
/// `HealOverSeconds`. The wave goes toward the current target: the target
/// and, in the clump, the other standing frontliners take
/// PhysicalDamageCalc1 and are Weakened by `WeakenPercent` percent for
/// `WeakenDuration` seconds: their attack damage and spell damage are
/// scaled down for that long (a recast refreshes it, it does not stack).
///
/// Synthwave, his unique trait: the first time a hit leaves him alive at
/// or below `Unique.UniqueTrait_HealthThreshold` of his health, a shield
/// for `Unique.UniqueTrait_ShieldDuration` seconds worth
/// `Unique.UniqueTrait_PercentHealShieldRepeat` of the healing he has
/// received (what landed) plus the shields he has received. A shield is
/// counted at its size when the driver first sees it, at the start of the
/// fight, on each hit and on each tick, so a shield an item grants in the
/// middle of a hit counts without what that hit took from it.
#[derive(Clone)]
pub struct Garen19 {
    hot: Option<Hot>,
    /// Per slot while Weakened: (until, its attack damage, its spell damage).
    weak: Vec<Option<(f64, f64, f64)>>,
    synthwave_fired: bool,
    shields_seen: usize,
    shielding: f64,
    heal: CalcId,
    wave: CalcId,
    up_front: RowId,
    over: RowId,
    weaken_pct: RowId,
    weaken_dur: RowId,
    threshold: RowId,
    repeat: RowId,
    shield_dur: RowId,
}

impl HasHot for Garen19 {
    fn hot_mut(&mut self) -> &mut Option<Hot> {
        &mut self.hot
    }
}

impl Garen19 {
    fn see_shields(f: &mut Fight<Self>) {
        while f.drv.shields_seen < f.shields.len() {
            f.drv.shielding += f.shields[f.drv.shields_seen].amount;
            f.drv.shields_seen += 1;
        }
    }

    fn weaken(f: &mut Fight<Self>, d: usize, pct: f64, until: f64) {
        let (ad, ability) = match f.drv.weak[d] {
            Some((_, ad, ability)) => (ad, ability),
            None => (f.d(d).ad, f.d(d).ability),
        };
        f.drv.weak[d] = Some((until, ad, ability));
        let dummy = f.dm(d);
        dummy.ad = ad * (1.0 - pct);
        dummy.ability = ability * (1.0 - pct);
    }
}

impl Driver for Garen19 {
    const NAME: &'static str = "Garen19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Garen19 { hot: None, weak: Vec::new(), synthwave_fired: false, shields_seen: 0, shielding: 0.0,
                  heal: k.calc("HealthCalc1"), wave: k.calc("PhysicalDamageCalc1"),
                  up_front: k.row("PercentHealUpFront"), over: k.row("HealOverSeconds"),
                  weaken_pct: k.row("WeakenPercent"), weaken_dur: k.row("WeakenDuration"),
                  threshold: k.row("Unique.UniqueTrait_HealthThreshold"),
                  repeat: k.row("Unique.UniqueTrait_PercentHealShieldRepeat"),
                  shield_dur: k.row("Unique.UniqueTrait_ShieldDuration") }
    }

    fn init(f: &mut Fight<Self>) {
        f.drv.weak = vec![None; f.targets.len()];
        Self::see_shields(f);
    }

    fn cast(f: &mut Fight<Self>) {
        let total = f.calc(f.drv.heal);
        let now = total * f.row(f.drv.up_front);
        f.heal(now, "heal");
        let over = f.row(f.drv.over);
        heal_over_time(f, total - now, over, "heal");
        let target = match f.target() {
            Some(d) => d,
            None => return,
        };
        let hit = line_through(f, target, None, false);
        // "WeakenPercent" is printed as "{n}%" with no percent format: 10 is 10%.
        let pct = f.row(f.drv.weaken_pct) / 100.0;
        let dur = f.row(f.drv.weaken_dur);
        let until = f.t + dur;
        for d in hit.iter() {
            f.hit_ability(f.drv.wave, Some(d), "wave", 1.0);
            if f.d(d).alive {
                Self::weaken(f, d, pct, until);
            }
        }
        f.after(dur, GAREN19_WEAKEN_ENDS);
    }

    fn tick(f: &mut Fight<Self>) {
        tick_heal(f);
        Self::see_shields(f);
    }

    fn hit(f: &mut Fight<Self>, _attacker: Option<usize>, _damage: f64) {
        Self::see_shields(f);
        if !f.drv.synthwave_fired && f.hp > 0.0 && f.hp_frac() <= f.row(f.drv.threshold) {
            f.drv.synthwave_fired = true;
            let amount = f.row(f.drv.repeat) * (f.healed + f.drv.shielding);
            let dur = f.row(f.drv.shield_dur);
            f.shield(amount, dur, "synthwave", false);
            Self::see_shields(f);
        }
    }

    fn event(f: &mut Fight<Self>, tag: u32) {
        if tag != GAREN19_WEAKEN_ENDS {
            return;
        }
        for d in 0..f.drv.weak.len() {
            if let Some((until, ad, ability)) = f.drv.weak[d] {
                if f.t >= until - 1e-9 {
                    f.drv.weak[d] = None;
                    let dummy = f.dm(d);
                    dummy.ad = ad;
                    dummy.ability = ability;
                }
            }
        }
    }
}

/// Graves (DA_Graves19): Left Hand Free. For the next `NumAttacks`
/// attacks he has `AttackSpeed` (125%) bonus attack speed, and each attack
/// becomes a cone of `NumMissiles` bullets: every bullet hits the attack's
/// target for PhysicalDamageCalc1 and every other enemy in the cone (the
/// other standing frontliners in the clump, nobody spread out) for
/// PhysicalDamageCalc2. A kill by the bullets empowers `ExtraAttackPerKill`
/// more attacks. The bullets are ability damage (crit only with
/// Precision) that applies on-attack effects at `OnHitEffectivenessPerBullet`
/// each: the first round(bullets x effectiveness) of each volley carry
/// them. Mana is locked until the last empowered attack, and the attack
/// speed is granted as the cast starts, so the engine's timer for the first
/// empowered attack (set right after the attack that filled the bar)
/// already runs at it: Set 19's rule for every "next N attacks" kit (driver
/// guide, section 3). TFTraits has no cast animation for him, so the flat
/// cast rules hold otherwise. The dash to each target is not modeled:
/// he still pays the engine's approach after a kill.
///
/// PhysicalDamageCalc2 scales PhysicalDamageCalc1 by the row
/// `PercentDamageToOtherUnitsHit`, which his table does not have: it folds
/// to zero and the other enemies in the cone take nothing until the data
/// supplies the row.
#[derive(Clone)]
pub struct Graves19 {
    left: i64,
    volley: bool,
    attacks: RowId,
    speed: RowId,
    bullets: RowId,
    per_kill: RowId,
    on_hit: RowId,
    bullet: CalcId,
    splash: CalcId,
}

impl Driver for Graves19 {
    const NAME: &'static str = "Graves19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Graves19 { left: 0, volley: false, attacks: k.row("NumAttacks"), speed: k.row("AttackSpeed"),
                   bullets: k.row("NumMissiles"), per_kill: k.row("ExtraAttackPerKill"),
                   on_hit: k.row("OnHitEffectivenessPerBullet"),
                   bullet: k.calc("PhysicalDamageCalc1"), splash: k.calc("PhysicalDamageCalc2") }
    }

    fn cast_started(f: &mut Fight<Self>, _lands: f64) {
        f.as_extra = f.row(f.drv.speed);
        f.as_extra_until = 1e9;
    }

    fn cast(f: &mut Fight<Self>) {
        f.drv.left = pyint(f.row(f.drv.attacks));
        f.lock_until = 1e9;
    }

    fn attack(f: &mut Fight<Self>, target: usize) {
        if f.drv.left <= 0 {
            f.hit_attack(target, 1.0, "auto");
            return;
        }
        f.drv.left -= 1;
        let hit = line_through(f, target, None, false);
        let bullets = pyint(f.row(f.drv.bullets));
        let procs = pyint(pyround((bullets as f64) * f.row(f.drv.on_hit)));
        let dtype = f.kit.calc_dtype(f.drv.bullet);
        f.drv.volley = true;
        for b in 0..bullets {
            let mode = Deal { applies_on_attack: true, applies_on_spell: false,
                              proc_hits: if b < procs { 1 } else { 0 }, ..Deal::ABILITY };
            for (i, d) in hit.iter().enumerate() {
                let (calc, src) = if i == 0 { (f.drv.bullet, "bullets") } else { (f.drv.splash, "bullets (cone)") };
                let amount = f.calc(calc);
                f.deal(amount, dtype, Some(d), src, mode);
            }
        }
        f.drv.volley = false;
        if f.drv.left <= 0 {
            f.as_extra_until = f.t;
            // Attack mana came in before this hook, so the last empowered
            // attack grants none; it flows again from here.
            f.lock_until = f.t;
        }
    }

    fn kill(f: &mut Fight<Self>, _target: usize) {
        if f.drv.volley {
            f.drv.left += pyint(f.row(f.drv.per_kill));
        }
    }
}

/// Jhin (DA_Jhin19): String Quartet. Ammo, no cast: the ammo count
/// (`kit.stats.mana`, 4) is the length of a sequence of attacks, and the
/// last attack of each ("every 4th attack") is empowered: it deals
/// PhysicalDamageCalc2 instead of his attack, with on-attack effects and
/// crit only with Precision. Each attack summons a violin, up to one per
/// attack of the sequence, and on every attack all the violins out strike
/// the target in unison for PhysicalDamageCalc1 each: one, two, three,
/// then four on the empowered shot, which resets them. That is the reading
/// adopted for "Attacks summon violins that attack in unison": the text
/// does not say whether the newest violin strikes at once or whether the
/// empowered shot summons one. After `Num4thShotsToAscend` empowered shots
/// the violins are no longer reset (so four strike on every attack once a
/// sequence has built them up again) and his attacks and empowered shots
/// pierce: the target, then the other standing frontliners in the clump,
/// each `DamageReductionPerHit` weaker than the one before, never below
/// `MinDamagePercent`. Infinite range changes nothing here.
///
/// His base attack speed is the `BaseAttackSpeed` row, and bonus attack
/// speed becomes attack damage at `ASToADRatio`: the sheet's percentage
/// at the start, and the per-second and per-attack stacks as they come.
/// Not converted: timed attack speed buffs and an item's attack speed at
/// maximum stacks.
///
/// The violins' strike Captivates the target for `CaptivateDuration` on
/// every attack (all of them strike it, so once an attack), if it is still
/// standing; what Captivation does is the Classical trait's.
///
/// Encore: the empowered fourth shot is the one projectile Jhin's ability
/// fires (the violins are summons that strike, and his other attacks are
/// attacks), so Encore's extra one is a second fourth shot along the same
/// path at `f.fx.encore` of its damage, as ability damage without the
/// attack's on-hit effects, landing with it.
#[derive(Clone)]
pub struct Jhin19 {
    ammo: i64,
    shots: Every,
    sequences: i64,
    violins: i64,
    base_as: RowId,
    ratio: RowId,
    ascend: RowId,
    fall: RowId,
    floor: RowId,
    captivate: RowId,
    violin: CalcId,
    shot: CalcId,
}

impl Jhin19 {
    fn convert(f: &mut Fight<Self>) {
        let bonus = f.sheet.as_pct + f.as_stack + f.as_attack_stack;
        if bonus != 0.0 {
            f.ad_extra += f.row(f.drv.ratio) * bonus;
            f.sheet.as_pct = 0.0;
            f.as_stack = 0.0;
            f.as_attack_stack = 0.0;
        }
    }
}

impl Driver for Jhin19 {
    const NAME: &'static str = "Jhin19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Jhin19 { ammo: pyint(k.stats.mana), shots: Every::default(), sequences: 0, violins: 0,
                 base_as: k.row("BaseAttackSpeed"), ratio: k.row("ASToADRatio"),
                 ascend: k.row("Num4thShotsToAscend"), fall: k.row("DamageReductionPerHit"),
                 floor: k.row("MinDamagePercent"), captivate: k.row("CaptivateDuration"),
                 violin: k.calc("PhysicalDamageCalc1"), shot: k.calc("PhysicalDamageCalc2") }
    }

    fn init(f: &mut Fight<Self>) {
        f.sheet.base_as = f.row(f.drv.base_as);
        Self::convert(f);
    }

    fn tick(f: &mut Fight<Self>) {
        Self::convert(f);
    }

    fn attack(f: &mut Fight<Self>, target: usize) {
        Self::convert(f);
        let ascended = f.drv.sequences >= pyint(f.row(f.drv.ascend));
        f.drv.violins = (f.drv.violins + 1).min(f.drv.ammo);
        let empowered = f.drv.shots.hit(f.drv.ammo);
        let line = if ascended { line_through(f, target, None, false) } else { Sel::one(target) };
        let (fall, floor) = (f.row(f.drv.fall), f.row(f.drv.floor));
        let dtype = f.kit.calc_dtype(f.drv.shot);
        for (i, d) in line.iter().enumerate() {
            let mult = falloff(i, fall, floor);
            if empowered {
                let amount = f.calc(f.drv.shot) * mult;
                f.deal(amount, dtype, Some(d), "fourth shot",
                       Deal { applies_on_attack: true, applies_on_spell: false, ..Deal::ABILITY });
            } else {
                f.hit_attack(d, mult, "auto");
            }
        }
        let encore = f.fx.encore;
        if empowered && encore > 0.0 {
            for (i, d) in line.iter().enumerate() {
                let amount = f.calc(f.drv.shot) * falloff(i, fall, floor) * encore;
                f.deal(amount, dtype, Some(d), "encore", Deal::ABILITY);
            }
        }
        for _ in 0..f.drv.violins {
            f.hit_ability(f.drv.violin, Some(target), "violins", 1.0);
        }
        // "dealing ... physical damage and Captivating the target"
        f.captivate(&Sel::one(target), f.row(f.drv.captivate));
        if empowered {
            if !ascended {
                f.drv.violins = 0;
            }
            f.drv.sequences += 1;
        }
    }
}

/// One cast's missiles, paid out over the rest of the cast window.
#[derive(Clone, Copy, Debug)]
struct JinxBarrage {
    start: f64,
    end: f64,
    total: i64,
}

const JINX19_BARRAGE_ENDS: u32 = 1;

/// Jinx (DA_Jinx19): Boom Boom POW POW. The cast fires AttackSpeedCalc1
/// missiles, which the tooltip's footer defines as `BaseMissiles` plus one
/// per `BonusASPerBonusMissile` (35%) of bonus attack speed, whole
/// missiles, counted when the ability lands. Each deals PhysicalDamageCalc1.
/// They go out evenly from the moment the ability lands to the end of the
/// cast window ("rapidly fire"; all at once without a cast timeline). Every
/// `NumMissilesPerSimulatedAuto` missiles count as one attack for the
/// per-attack stacks.
///
/// Where each missile goes follows the rows' shares: the current target
/// `PercentMissilesOnCurrentTarget`, the enemies within `NHex` hexes of it
/// `PercentMissilesOnNHexWithinTarget`, everyone else
/// `PercentMissilesEveryoneElse`. The split is dealt out missile by missile
/// to whichever group is furthest behind its share, round robin inside a
/// group, so the counts match the shares as closely as whole missiles can;
/// a group with nobody in it passes its missile to the current target.
/// GenericCalc2 (attack speed times one) is in no tooltip and is not read.
#[derive(Clone)]
pub struct Jinx19 {
    barrage: Option<JinxBarrage>,
    /// Missiles sent to the target, the near group and everyone else.
    groups: [i64; 3],
    base: RowId,
    per_as: RowId,
    radius: RowId,
    on_target: RowId,
    on_near: RowId,
    on_rest: RowId,
    per_auto: RowId,
    missile: CalcId,
}

impl Jinx19 {
    /// Fire one missile; false when nobody is left to hit.
    fn missile(f: &mut Fight<Self>) -> bool {
        let target = match f.target() {
            Some(d) => d,
            None => return false,
        };
        let near = f.within(f.row(f.drv.radius), Some(target), true);
        let mut rest = Sel::default();
        for d in f.alive().iter() {
            if d != target && !near.iter().any(|n| n == d) {
                rest.push(d);
            }
        }
        let fired = f.drv.groups[0] + f.drv.groups[1] + f.drv.groups[2];
        let k = (fired + 1) as f64;
        let shares = [f.row(f.drv.on_target), f.row(f.drv.on_near), f.row(f.drv.on_rest)];
        let mut group = 0;
        let mut behind = shares[0] * k - (f.drv.groups[0] as f64);
        for g in 1..3 {
            let b = shares[g] * k - (f.drv.groups[g] as f64);
            if b > behind {
                behind = b;
                group = g;
            }
        }
        let index = f.drv.groups[group] as usize;
        f.drv.groups[group] += 1;
        let d = match group {
            1 if !near.is_empty() => near.get(index % near.len()),
            2 if !rest.is_empty() => rest.get(index % rest.len()),
            _ => target,
        };
        f.hit_ability(f.drv.missile, Some(d), "missiles", 1.0);
        let per_auto = pyint(f.row(f.drv.per_auto));
        if per_auto > 0 && (fired + 1) % per_auto == 0 {
            f.simulated_attack(d);
        }
        true
    }

    /// Fire the missiles due by now: the elapsed share of the barrage, or
    /// all that are left when `all`.
    fn pay(f: &mut Fight<Self>, all: bool) {
        let b = match f.drv.barrage {
            Some(b) => b,
            None => return,
        };
        let due = if all || b.end <= b.start {
            b.total
        } else {
            pyint(pyround((b.total as f64) * pymin(1.0, (f.t - b.start) / (b.end - b.start))))
        };
        while f.drv.groups[0] + f.drv.groups[1] + f.drv.groups[2] < due {
            if !Self::missile(f) {
                break;
            }
        }
        if all {
            f.drv.barrage = None;
        }
    }
}

impl Driver for Jinx19 {
    const NAME: &'static str = "Jinx19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Jinx19 { barrage: None, groups: [0; 3], base: k.row("BaseMissiles"),
                 per_as: k.row("BonusASPerBonusMissile"), radius: k.row("NHex"),
                 on_target: k.row("PercentMissilesOnCurrentTarget"),
                 on_near: k.row("PercentMissilesOnNHexWithinTarget"),
                 on_rest: k.row("PercentMissilesEveryoneElse"),
                 per_auto: k.row("NumMissilesPerSimulatedAuto"), missile: k.calc("PhysicalDamageCalc1") }
    }

    fn cast(f: &mut Fight<Self>) {
        // a barrage still running (never, while its window locks the bar)
        // finishes before the next one starts
        Self::pay(f, true);
        let bonus = pymax(0.0, f.attack_speed() / f.sheet.base_as - 1.0);
        // The nudge keeps an exact multiple whole (Aphelios' guard).
        let total = pyint(f.row(f.drv.base)) + pyint(bonus / f.row(f.drv.per_as) + 1e-9);
        let end = pymax(f.t, f.casting_until);
        f.drv.groups = [0; 3];
        f.drv.barrage = Some(JinxBarrage { start: f.t, end, total });
        if end > f.t + 1e-9 {
            f.after(end - f.t, JINX19_BARRAGE_ENDS);
        } else {
            Self::pay(f, true);
        }
    }

    fn tick(f: &mut Fight<Self>) {
        Self::pay(f, false);
    }

    fn event(f: &mut Fight<Self>, tag: u32) {
        // only the running barrage's own end flushes it
        let ends = f.drv.barrage.map(|b| f.t >= b.end - 1e-9).unwrap_or(false);
        if tag == JINX19_BARRAGE_ENDS && ends {
            Self::pay(f, true);
        }
    }
}
