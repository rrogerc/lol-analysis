//! Set 19 drivers, slice c4b: 4-cost units, second third.
//!
//! Helpers only this slice needs stay in this file and stay private.

use crate::driver::Driver;
use crate::drivers::set19::helpers::{hold_mana, share, shield_lock, shield_lock_broke, Every,
                                     HasShieldLock, ShieldLock};
use crate::fight::{Deal, Fight, Sel};
use crate::kit::{CalcId, DType, Kit, RowId};
use crate::pyf::{pyint, pymax, pyround};
use crate::spec::UnitSpec;

/// Stairway to Hell. Passive: every attack adds the passive calc as magic
/// damage to its target. Active: for `Duration` seconds from the landing she
/// gains `BonusAttackSpeed` and summons a sword with each attack; when the
/// time is up the swords rain on the current target, the area calc to every
/// enemy within `AOEHexRange` of it and the per-sword calc once per sword to
/// the target. Mana is held while the active runs (TFTraits' effectDuration
/// rule, adopted). "Infinite range" changes nothing here: at range 4 she
/// already reaches every slot without walking.
#[derive(Clone)]
pub struct Kayle19 {
    /// Area radius in hexes; the kit fragment records where it comes from.
    radius: RowId,
    duration: RowId,
    speed: RowId,
    on_hit: CalcId,
    area: CalcId,
    sword: CalcId,
    /// Swords summoned in the active running now; `None` outside it.
    swords: Option<i64>,
}

const KAYLE_RAIN: u32 = 1;

impl Driver for Kayle19 {
    const NAME: &'static str = "Kayle19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Kayle19 { radius: k.row("AOEHexRange"), duration: k.row("Duration"),
                  speed: k.row("BonusAttackSpeed"), on_hit: k.calc("MagicDamageCalc1"),
                  area: k.calc("MagicDamageCalc2"), sword: k.calc("MagicDamageCalc3"), swords: None }
    }

    fn cast(f: &mut Fight<Self>) {
        let dur = f.row(f.drv.duration);
        let pct = f.row(f.drv.speed);
        f.buff_as(pct, dur);
        hold_mana(f, dur);
        f.drv.swords = Some(0);
        f.after(dur, KAYLE_RAIN);
    }

    fn attack(f: &mut Fight<Self>, target: usize) {
        f.hit_attack(target, 1.0, "auto");
        let on_hit = f.drv.on_hit;
        f.hit_ability(on_hit, Some(target), "passive", 1.0);
        if let Some(n) = f.drv.swords.as_mut() {
            *n += 1;
        }
    }

    fn event(f: &mut Fight<Self>, tag: u32) {
        if tag != KAYLE_RAIN {
            return;
        }
        let swords = f.drv.swords.take().unwrap_or(0);
        if !f.alive_unit {
            return;
        }
        // Both parts aim at the target the rain starts on, even if the area
        // part kills it first.
        let target = f.target();
        let reach = f.within(f.row(f.drv.radius), None, false);
        let (area, sword) = (f.drv.area, f.drv.sword);
        for d in reach.iter() {
            f.hit_ability(area, Some(d), "sword rain", 1.0);
        }
        if swords > 0 {
            f.hit_ability(sword, target, "swords", swords as f64);
        }
    }
}

/// Coordinated Light Show: a shield for `ShieldDuration`, which holds her
/// mana while it stands (the `ShieldLock` rule, TFTraits' shieldHolds), then
/// `NumLasers` beams on the enemies within `LaserShowHexRange` of her target.
/// Which enemy a beam picks is not stated, so each enemy in reach takes an
/// even share of the beams (their expected number), as one hit of the beam
/// calc times that share, and loses `MRShred` flat magic resist per beam for
/// the rest of the fight. `LaserShowFallbackN` never applies: her own target
/// is always in reach.
#[derive(Clone)]
pub struct Leona19 {
    lock: ShieldLock,
    /// Area radius in hexes; the kit fragment records where it comes from.
    radius: RowId,
    beams: RowId,
    strip: RowId,
    shield_dur: RowId,
    shield: CalcId,
    beam: CalcId,
}

impl HasShieldLock for Leona19 {
    fn shield_lock_mut(&mut self) -> &mut ShieldLock {
        &mut self.lock
    }
}

impl Driver for Leona19 {
    const NAME: &'static str = "Leona19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Leona19 { lock: ShieldLock::default(), radius: k.row("LaserShowHexRange"),
                  beams: k.row("NumLasers"), strip: k.row("MRShred"),
                  shield_dur: k.row("ShieldDuration"), shield: k.calc("ShieldCalc1"),
                  beam: k.calc("MagicDamageCalc1") }
    }

    fn cast(f: &mut Fight<Self>) {
        let amount = f.calc(f.drv.shield);
        let dur = f.row(f.drv.shield_dur);
        shield_lock(f, amount, dur, "shield");
        let reach = f.within(f.row(f.drv.radius), None, false);
        let each = f.row(f.drv.beams) * share(reach.len());
        let strip = f.row(f.drv.strip) * each;
        let beam = f.drv.beam;
        for d in reach.iter() {
            f.hit_ability(beam, Some(d), "beams", each);
            f.dm(d).mr_flat += strip;
        }
    }

    fn hit(f: &mut Fight<Self>, _attacker: Option<usize>, _damage: f64) {
        shield_lock_broke(f);
    }
}

/// Pursue Sin. Passive: every attack adds the on-attack calc as magic damage,
/// and everything he deals to an enemy is amplified by `BonusPercentPerNail`
/// per mark he has put on it (added to his damage amp for that hit; a damage
/// over time or burn an item starts does not carry it). Active: three Soul
/// Nails at the farthest standing enemy within `SearchHexRange` of his
/// target, each dealing the nail calc and then marking it, and the teleport
/// strike on the same enemy. The teleport does not move his attacks: they stay
/// on the current target, as every attack in the engine does, so the marks
/// pay off on his attacks only once the marked enemy is the target.
#[derive(Clone)]
pub struct Locke19 {
    /// Search radius in hexes; the kit fragment records where it comes from.
    reach: RowId,
    per_mark: RowId,
    on_hit: CalcId,
    nail: CalcId,
    strike: CalcId,
}

/// "Hurl 3 Soul Nails" is spelled out in the ability text and has no curve row.
const LOCKE_NAILS: i64 = 3;

impl Locke19 {
    /// One of his own hits on `target`, with the marks on it added to his
    /// damage amp for that hit alone. The marks are the dummy's `mark_times`
    /// (one entry per mark), which the engine clears when a slot changes
    /// occupant.
    fn marked(f: &mut Fight<Self>, target: usize, hit: impl FnOnce(&mut Fight<Self>) -> f64) -> f64 {
        let marks = f.d(target).mark_times.len() as f64;
        let saved = f.amp_extra;
        f.amp_extra = saved + f.row(f.drv.per_mark) * marks;
        let dealt = hit(f);
        f.amp_extra = saved;
        dealt
    }

    /// The standing enemy farthest from his target within the search radius:
    /// the first of the farthest in slot order. A board without positions
    /// takes the last enemy in reach.
    fn farthest(f: &Fight<Self>) -> Option<usize> {
        let reach = f.within(f.row(f.drv.reach), None, false);
        let origin = match f.target().and_then(|t| f.d(t).position) {
            Some(origin) => origin,
            None => return reach.last(),
        };
        let mut best: Option<(usize, i64)> = None;
        for i in reach.iter() {
            let away = match f.d(i).position {
                Some(p) => (p.0 - origin.0).abs() + (p.1 - origin.1).abs(),
                None => 0,
            };
            match best {
                Some((_, far)) if away <= far => {}
                _ => best = Some((i, away)),
            }
        }
        best.map(|(i, _)| i)
    }
}

impl Driver for Locke19 {
    const NAME: &'static str = "Locke19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Locke19 { reach: k.row("SearchHexRange"), per_mark: k.row("BonusPercentPerNail"),
                  on_hit: k.calc("MagicDamageCalc2"), nail: k.calc("MagicDamageCalc1"),
                  strike: k.calc("MagicDamageCalc3") }
    }

    fn attack(f: &mut Fight<Self>, target: usize) {
        Self::marked(f, target, |f| f.hit_attack(target, 1.0, "auto"));
        let on_hit = f.drv.on_hit;
        Self::marked(f, target, |f| f.hit_ability(on_hit, Some(target), "passive", 1.0));
    }

    fn cast(f: &mut Fight<Self>) {
        let far = match Self::farthest(f) {
            Some(i) => i,
            None => return,
        };
        let (nail, strike) = (f.drv.nail, f.drv.strike);
        for _ in 0..LOCKE_NAILS {
            Self::marked(f, far, |f| f.hit_ability(nail, Some(far), "soul nails", 1.0));
            let t = f.t;
            f.dm(far).mark_times.push(t);
        }
        Self::marked(f, far, |f| f.hit_ability(strike, Some(far), "teleport", 1.0));
    }
}

/// Chain of Blues: `NumMissiles` missiles split between the `NumEnemies`
/// nearest enemies, each dealing the missile calc and then adding a stack of
/// Blues to its enemy. The split is the data's: the current target takes
/// `PercentDamageOnCurrentTarget` of the missiles (rounded to whole ones) and
/// the rest go round the others in turn; alone, the target takes them all. A
/// missile whose enemy has already fallen goes to the current target. Every
/// `RadianceStacksForNegativeDR` stacks on an enemy make it take
/// `NegativeDRForRadianceBundle` more from the missiles, for the rest of the
/// fight. Every missile lands when the ability does.
#[derive(Clone)]
pub struct Mel19 {
    missiles: RowId,
    enemies: RowId,
    on_target: RowId,
    per_bundle: RowId,
    bundle: RowId,
    missile: CalcId,
}

impl Driver for Mel19 {
    const NAME: &'static str = "Mel19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Mel19 { missiles: k.row("NumMissiles"), enemies: k.row("NumEnemies"),
                on_target: k.row("PercentDamageOnCurrentTarget"),
                per_bundle: k.row("RadianceStacksForNegativeDR"),
                bundle: k.row("NegativeDRForRadianceBundle"), missile: k.calc("MagicDamageCalc1") }
    }

    fn cast(f: &mut Fight<Self>) {
        // the enemies are picked when the ability lands, before any missile
        // can kill one and move the target
        let picked = f.nearest(f.row(f.drv.enemies));
        if picked.is_empty() {
            return;
        }
        let first = picked.get(0);
        let others = picked.len() - 1;
        let total = pyint(f.row(f.drv.missiles));
        let on_first = if others == 0 { total }
                       else { pyint(pyround(total as f64 * f.row(f.drv.on_target))) };
        let (per_bundle, bundle, missile) = (f.row(f.drv.per_bundle), f.row(f.drv.bundle), f.drv.missile);
        for m in 0..total {
            let aimed = if m < on_first { first }
                        else { picked.get(1 + ((m - on_first) as usize) % others) };
            let d = if f.d(aimed).alive { aimed } else {
                match f.target() {
                    Some(i) => i,
                    None => return,
                }
            };
            // whole stacks only, so the division is exact at a bundle's edge
            let stacks = f.d(d).mark_times.len() as f64;
            let bundles = pyint(stacks / per_bundle + 1e-9) as f64;
            f.hit_ability(missile, Some(d), "missiles", 1.0 + bundle * bundles);
            let t = f.t;
            f.dm(d).mark_times.push(t);
        }
    }
}

/// Dragon Force. Passive: the first time a hit leaves her at or below
/// `TransformHealthThreshold` of her health she becomes the dragon for the
/// rest of the fight: `DragonHealth` more max health (filled), `DragonAttackSpeed`
/// more attack speed, and every `NumAttacksDragon`-th attack from then on
/// also deals the passive calc to every enemy within one hex of its target.
/// Active: a shield of the shield calc (ability power plus a share of her max
/// health now) for `ShieldDuration`. She has no cast animation on file, so
/// the cast keeps the flat rules. The `TFT_Shyvana19` record is not used: it
/// has her base stats and ability text, not a form's.
#[derive(Clone)]
pub struct Shyvana19 {
    threshold: RowId,
    health: RowId,
    speed: RowId,
    period: RowId,
    /// Splash radius in hexes; the kit fragment records where it comes from.
    radius: RowId,
    shield_dur: RowId,
    splash: CalcId,
    shield: CalcId,
    dragon: bool,
    /// Attacks made as the dragon.
    attacks: Every,
}

impl Driver for Shyvana19 {
    const NAME: &'static str = "Shyvana19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Shyvana19 { threshold: k.row("TransformHealthThreshold"), health: k.row("DragonHealth"),
                    speed: k.row("DragonAttackSpeed"), period: k.row("NumAttacksDragon"),
                    radius: k.row("DragonHexRadius"), shield_dur: k.row("ShieldDuration"),
                    splash: k.calc("MagicDamageCalc1"), shield: k.calc("ShieldCalc1"),
                    dragon: false, attacks: Every::default() }
    }

    fn attack(f: &mut Fight<Self>, target: usize) {
        // the splash reaches whoever stands around the target as the attack
        // lands, even if the attack itself kills it
        let splash = f.drv.dragon && {
            let period = pyint(f.row(f.drv.period));
            f.drv.attacks.hit(period)
        };
        let reach = if splash { f.within(f.row(f.drv.radius), Some(target), false) } else { Sel::default() };
        f.hit_attack(target, 1.0, "auto");
        let calc = f.drv.splash;
        for d in reach.iter() {
            f.hit_ability(calc, Some(d), "dragon splash", 1.0);
        }
    }

    fn cast(f: &mut Fight<Self>) {
        let amount = f.calc(f.drv.shield);
        let dur = f.row(f.drv.shield_dur);
        f.shield(amount, dur, "shield", false);
    }

    fn hit(f: &mut Fight<Self>, _attacker: Option<usize>, _damage: f64) {
        // a hit that kills her outright does not transform her
        if f.drv.dragon || f.hp <= 0.0 || f.hp_frac() > f.row(f.drv.threshold) {
            return;
        }
        f.drv.dragon = true;
        let health = f.row(f.drv.health);
        f.gain_max_hp(health);
        f.as_extra = f.row(f.drv.speed);
        f.as_extra_until = 1e9;
    }
}

/// Dark Passage (Reprise): a heal of the heal calc when the ability lands,
/// then the drain: for `DrainDuration`, every `TickRate` seconds, each of up
/// to `NumEnemiesToDrain` enemies within `SearchHexRange` of his target (picked
/// when the drain starts) loses the per-tick calc as true damage and he gains
/// as much max health, filled. He has `Durability` while it drains. The drain
/// is the channel of his cast window, so it ends with the window where he has
/// a cast timeline and starts at the landing where he has none.
///
/// Passive: every `CaptivateTimer` seconds from the start of combat (the
/// first after one period, as the text's "every" reads elsewhere) he
/// Captivates the farthest standing enemy not already Captivated for
/// `CaptivateDuration`. Farthest is measured in hexes from his target, the
/// engine's stand-in for his own hex, a tie going to the later slot (the
/// back of the board); a board without positions takes the last slot. What
/// Captivation does is the Classical trait's.
#[derive(Clone)]
pub struct Thresh19 {
    heal: CalcId,
    per_tick: CalcId,
    drain_dur: RowId,
    tick_rate: RowId,
    count: RowId,
    /// Search radius in hexes; the kit fragment records where it comes from.
    radius: RowId,
    durability: RowId,
    captivate_every: RowId,
    captivate_for: RowId,
    /// The enemies being drained, and the drain ticks still to come.
    drained: Sel,
    ticks_left: i64,
}

const THRESH_DRAIN: u32 = 1;
const THRESH_DRAIN_TICK: u32 = 2;
const THRESH_CAPTIVATE: u32 = 3;

impl Thresh19 {
    /// The farthest standing enemy not Captivated now, if any.
    fn farthest(f: &Fight<Self>) -> Option<usize> {
        let from = f.target().and_then(|t| f.d(t).position);
        let mut best: Option<(usize, i64)> = None;
        for d in f.alive().iter() {
            if f.captivated(d) {
                continue;
            }
            let hexes = match (from, f.d(d).position) {
                (Some(p), Some(q)) => (p.0 - q.0).abs() + (p.1 - q.1).abs(),
                _ => 0,
            };
            match best {
                Some((_, most)) if hexes < most => {}
                _ => best = Some((d, hexes)),
            }
        }
        best.map(|(d, _)| d)
    }
}

impl Driver for Thresh19 {
    const NAME: &'static str = "Thresh19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Thresh19 { heal: k.calc("HealthCalc1"), per_tick: k.calc("GenericCalc1"),
                   drain_dur: k.row("DrainDuration"), tick_rate: k.row("TickRate"),
                   count: k.row("NumEnemiesToDrain"), radius: k.row("SearchHexRange"),
                   durability: k.row("Durability"), captivate_every: k.row("CaptivateTimer"),
                   captivate_for: k.row("CaptivateDuration"), drained: Sel::default(), ticks_left: 0 }
    }

    fn init(f: &mut Fight<Self>) {
        f.after(f.row(f.drv.captivate_every), THRESH_CAPTIVATE);
    }

    fn cast(f: &mut Fight<Self>) {
        let heal = f.calc(f.drv.heal);
        f.heal(heal, "heal");
        let dur = f.row(f.drv.drain_dur);
        let start = pymax(0.0, f.casting_until - dur - f.t);
        f.after(start, THRESH_DRAIN);
    }

    fn event(f: &mut Fight<Self>, tag: u32) {
        // a drain he does not live to finish stops with him
        if !f.alive_unit {
            return;
        }
        match tag {
            THRESH_DRAIN => {
                let dur = f.row(f.drv.drain_dur);
                let rate = f.row(f.drv.tick_rate);
                let count = pyint(f.row(f.drv.count)).max(0) as usize;
                f.drv.drained = f.within(f.row(f.drv.radius), None, false).take(count);
                // a count from a division: guard against 11.999999999999998
                f.drv.ticks_left = if rate > 0.0 { pyint(dur / rate + 1e-9) } else { 0 };
                let durability = f.row(f.drv.durability);
                f.buff_durability(durability, dur);
                if f.drv.ticks_left > 0 {
                    f.after(rate, THRESH_DRAIN_TICK);
                }
            }
            THRESH_DRAIN_TICK => {
                let amount = f.calc(f.drv.per_tick);
                let drained = f.drv.drained;
                for d in drained.iter() {
                    if f.d(d).alive {
                        f.deal(amount, DType::True, Some(d), "drain", Deal::ABILITY);
                        f.gain_max_hp(amount);
                    }
                }
                f.drv.ticks_left -= 1;
                if f.drv.ticks_left > 0 {
                    let rate = f.row(f.drv.tick_rate);
                    f.after(rate, THRESH_DRAIN_TICK);
                }
            }
            THRESH_CAPTIVATE => {
                if let Some(d) = Self::farthest(f) {
                    f.captivate(&Sel::one(d), f.row(f.drv.captivate_for));
                }
                f.after(f.row(f.drv.captivate_every), THRESH_CAPTIVATE);
            }
            _ => {}
        }
    }
}

/// Darkest Hour. Active: the next `NumAttacks` attacks are replaced by the
/// physical calc (ability damage that applies on-attack effects; it crits
/// only with Precision, like every attack replacement) plus
/// `PercentMaxHealthDamage` of the target's max health as true damage. A
/// recast before they are spent sets the count back to `NumAttacks`. She
/// gains no mana until the last of them, which grants none either: Set 19's
/// rule for every "next N attacks" kit (driver guide, section 3), Set 18's
/// before it. TFTraits gives her only a cast-animation lock, but it marks no
/// Set 19 unit with empowered attacks, which reads as a gap in the source,
/// not a different rule; cast-timing.json's `_corrections` records it. Passive:
/// on a cast or when hit, the tumble grants the durability calc for
/// `DurabilityDuration`, at most once per the cooldown calc. The tumble's
/// movement is not modeled; in a carry's fight nothing hits her, so only the
/// cast's tumble happens and it changes nothing.
#[derive(Clone)]
pub struct Vayne19 {
    count: RowId,
    max_hp_pct: RowId,
    tumble_dur: RowId,
    bolt: CalcId,
    durability: CalcId,
    cooldown: CalcId,
    /// Empowered attacks left.
    left: i64,
    /// When the tumble is next ready.
    tumble_ready: f64,
}

impl Vayne19 {
    fn tumble(f: &mut Fight<Self>) {
        if f.t < f.drv.tumble_ready - 1e-9 {
            return;
        }
        let pct = f.calc(f.drv.durability);
        let dur = f.row(f.drv.tumble_dur);
        f.buff_durability(pct, dur);
        f.drv.tumble_ready = f.t + f.calc(f.drv.cooldown);
    }
}

impl Driver for Vayne19 {
    const NAME: &'static str = "Vayne19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Vayne19 { count: k.row("NumAttacks"), max_hp_pct: k.row("PercentMaxHealthDamage"),
                  tumble_dur: k.row("DurabilityDuration"), bolt: k.calc("PhysicalDamageCalc1"),
                  durability: k.calc("GenericCalc1"), cooldown: k.calc("GenericCalc3"),
                  left: 0, tumble_ready: 0.0 }
    }

    fn cast(f: &mut Fight<Self>) {
        f.drv.left = pyint(f.row(f.drv.count));
        // locked until the empowered attacks are spent (the empowered-attack
        // lock: Set 18's Xayah, Murkwolf, Shen, Azir)
        if f.drv.left > 0 {
            f.lock_until = 1e9;
        }
        Self::tumble(f);
    }

    fn attack(f: &mut Fight<Self>, target: usize) {
        if f.drv.left <= 0 {
            f.hit_attack(target, 1.0, "auto");
            return;
        }
        f.drv.left -= 1;
        let empowered = Deal { applies_on_attack: true, applies_on_spell: false, ..Deal::ABILITY };
        let amount = f.calc(f.drv.bolt);
        f.deal(amount, DType::Physical, Some(target), "darkest hour", empowered);
        // the same attack's second part: no second chance at on-hit effects
        let share = f.row(f.drv.max_hp_pct) * f.d(target).max_hp;
        f.deal(share, DType::True, Some(target), "darkest hour true", Deal { proc_hits: 0, ..empowered });
        if f.drv.left == 0 {
            // Attack mana is granted before this hook, so the last empowered
            // attack grants none; mana comes in again from here.
            f.lock_until = f.t;
        }
    }

    fn hit(f: &mut Fight<Self>, _attacker: Option<usize>, _damage: f64) {
        Self::tumble(f);
    }
}
