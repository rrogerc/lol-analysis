//! Set 19 drivers, slice c2b: 2-cost units, second half.
//!
//! Lulu, Lux, Nasus, Qiyana, Renata Glasc, Renekton, Samira, Seraphine and
//! Tristana. Helpers only this slice needs stay in this file and stay
//! private.
//!
//! Captivate (Nasus, Renata Glasc, Samira) is a state the engine keeps per
//! enemy (`f.captivate`): these drivers apply it where the text does, for
//! the rows' durations, and the Classical trait, when active, decides what
//! it does.

use crate::driver::Driver;
use crate::drivers::set19::helpers::line_through;
use crate::fight::{Fight, Sel};
use crate::kit::{CalcId, Kit, RowId};
use crate::pyf::{pyint, pymin};
use crate::spec::UnitSpec;

/// Hype Girl: the casts alternate between Whimsy and Wild Growth, Whimsy
/// first, and both land on an ally. The fight has no ally, so a stand-in
/// receives them, taken to fight the current target.
///
/// Whimsy: for WhimsyDuration seconds the stand-in attacks at Lulu's own
/// base attack speed (the data's, before items) plus AttackSpeedCalc1,
/// decaying linearly to nothing, and each of its attacks deals
/// MagicDamageCalc3 to the current target. The attacks are paid as their
/// expected number over each tick, since the stand-in's swing timer is
/// unknown.
///
/// Wild Growth: the stand-in's bonus health (HealthCalc1, for
/// WildGrowthDuration) is counted as an ally shield, and every
/// WildGrowthTickInterval it pulses MagicDamageCalc2 on the enemies within a
/// hex of the current target, GenericCalc1 times (the duration over the
/// interval). Pulses of an earlier Wild Growth keep running if the next one
/// comes before they end.
#[derive(Clone)]
pub struct Lulu19 {
    casts: i64,
    /// Whimsy on the stand-in: (cast at, ends at, attack speed bonus at the cast).
    whimsy: Option<(f64, f64, f64)>,
    /// Whimsy is paid through this time.
    whimsy_paid: f64,
    /// Pulses left per Wild Growth, indexed by its event tag.
    growth: Vec<i64>,
    /// Area radius in hexes; kits.d/c2b.json records where the number comes from.
    radius: RowId,
    whimsy_dur: RowId,
    growth_dur: RowId,
    growth_interval: RowId,
    whimsy_as: CalcId,
    whimsy_hit: CalcId,
    growth_pulses: CalcId,
    growth_hp: CalcId,
    growth_hit: CalcId,
}

impl Lulu19 {
    /// Pay the stand-in's Whimsy attacks from where they were paid up to now.
    fn pay_whimsy(f: &mut Fight<Self>) {
        let (start, until, bonus) = match f.drv.whimsy {
            Some(w) => w,
            None => return,
        };
        let end = pymin(f.t, until);
        let span = end - f.drv.whimsy_paid;
        if span > 0.0 {
            // The decay is linear, so the rate at the span's middle is its mean.
            let mid = (f.drv.whimsy_paid + end) / 2.0;
            let left = (until - mid) / (until - start);
            let attacks = f.kit.stats.as_ * (1.0 + bonus * left) * span;
            f.drv.whimsy_paid = end;
            f.hit_ability(f.drv.whimsy_hit, f.target(), "whimsy", attacks);
        }
        if f.t >= until - 1e-9 {
            f.drv.whimsy = None;
        }
    }
}

impl Driver for Lulu19 {
    const NAME: &'static str = "Lulu19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Lulu19 { casts: 0, whimsy: None, whimsy_paid: 0.0, growth: Vec::new(),
                 radius: k.row("WildGrowthHexRadius"), whimsy_dur: k.row("WhimsyDuration"),
                 growth_dur: k.row("WildGrowthDuration"),
                 growth_interval: k.row("WildGrowthTickInterval"),
                 whimsy_as: k.calc("AttackSpeedCalc1"), whimsy_hit: k.calc("MagicDamageCalc3"),
                 growth_pulses: k.calc("GenericCalc1"), growth_hp: k.calc("HealthCalc1"),
                 growth_hit: k.calc("MagicDamageCalc2") }
    }

    fn cast(f: &mut Fight<Self>) {
        f.drv.casts += 1;
        if f.drv.casts % 2 == 1 {
            Self::pay_whimsy(f);
            let dur = f.row(f.drv.whimsy_dur);
            if dur > 0.0 {
                let bonus = f.calc(f.drv.whimsy_as);
                f.drv.whimsy = Some((f.t, f.t + dur, bonus));
                f.drv.whimsy_paid = f.t;
            }
            return;
        }
        let dur = f.row(f.drv.growth_dur);
        let hp = f.calc(f.drv.growth_hp);
        f.shield_ally_for(hp, dur);
        // A count from a division (duration over interval): guard 4.999...
        let pulses = pyint(f.calc(f.drv.growth_pulses) + 1e-9);
        if pulses <= 0 {
            return;
        }
        let tag = f.drv.growth.len() as u32;
        f.drv.growth.push(pulses);
        let interval = f.row(f.drv.growth_interval);
        f.after(interval, tag);
    }

    fn tick(f: &mut Fight<Self>) {
        Self::pay_whimsy(f);
    }

    fn event(f: &mut Fight<Self>, tag: u32) {
        let i = tag as usize;
        if i >= f.drv.growth.len() || f.drv.growth[i] <= 0 {
            return;
        }
        f.drv.growth[i] -= 1;
        let tg = f.within(f.row(f.drv.radius), None, false);
        for d in tg.iter() {
            f.hit_ability(f.drv.growth_hit, Some(d), "wild growth", 1.0);
        }
        if f.drv.growth[i] > 0 {
            let interval = f.row(f.drv.growth_interval);
            f.after(interval, tag);
        }
    }
}

/// Lux Lux Beam!: MagicDamageCalc1 to the target and MagicDamageCalc2 to
/// NumSecondaryTargets other enemies, the nearest first (both picked before
/// the beam lands). Each of them the beam kills refunds ManaRefundOnKill
/// mana; the refund lands inside the cast's own lock and ignores it, or it
/// could never be gained.
#[derive(Clone)]
pub struct Lux19 {
    secondary: RowId,
    refund: RowId,
    beam: CalcId,
    split: CalcId,
}

impl Driver for Lux19 {
    const NAME: &'static str = "Lux19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Lux19 { secondary: k.row("NumSecondaryTargets"), refund: k.row("ManaRefundOnKill"),
                beam: k.calc("MagicDamageCalc1"), split: k.calc("MagicDamageCalc2") }
    }

    fn cast(f: &mut Fight<Self>) {
        // The target first, then the others in nearest order.
        let picks = f.nearest(f.row(f.drv.secondary) + 1.0);
        let mut kills = 0;
        for (i, d) in picks.iter().enumerate() {
            let was = f.d(d).alive;
            if i == 0 {
                f.hit_ability(f.drv.beam, Some(d), "beam", 1.0);
            } else {
                f.hit_ability(f.drv.split, Some(d), "split beam", 1.0);
            }
            if was && !f.d(d).alive {
                kills += 1;
            }
        }
        for _ in 0..kills {
            let refund = f.row(f.drv.refund);
            f.gain_mana_opt(refund, false);
        }
    }
}

/// Patron of the Arts: a field of FieldHexRange hexes, fixed where it was
/// cast (centred on the target of the cast, the hex Nasus fights from being
/// next to it), that pulses every FieldTickRate seconds for FieldDuration.
/// Each pulse heals Nasus GenericCalc1 and deals MagicDamageCalc1 to every
/// enemy in the field, both per second and so times the tick rate, and
/// heals one ally HealthCalc2 per second the same way (counted, not
/// simulated; the text gives no count of allies in the field). Fields from
/// successive casts overlap and each runs its own course. Each pulse also
/// Captivates, for CaptivateDuration, every enemy it struck that is still
/// standing and has less max health than Nasus has then (the row, 0.55 s,
/// outlasts the 0.5 s between pulses, so an enemy stays Captivated while
/// the field holds it). BonusPerCaptivated is 0 and in no text.
#[derive(Clone)]
pub struct Nasus19 {
    /// (the field's centre, pulses left) per field, indexed by its event tag.
    fields: Vec<(usize, i64)>,
    /// Area radius in hexes; kits.d/c2b.json records where the number comes from.
    radius: RowId,
    duration: RowId,
    rate: RowId,
    captivate: RowId,
    self_heal: CalcId,
    ally_heal: CalcId,
    damage: CalcId,
}

impl Driver for Nasus19 {
    const NAME: &'static str = "Nasus19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Nasus19 { fields: Vec::new(), radius: k.row("FieldHexRange"),
                  duration: k.row("FieldDuration"), rate: k.row("FieldTickRate"),
                  captivate: k.row("CaptivateDuration"), self_heal: k.calc("GenericCalc1"),
                  ally_heal: k.calc("HealthCalc2"), damage: k.calc("MagicDamageCalc1") }
    }

    fn cast(f: &mut Fight<Self>) {
        let center = match f.target() {
            Some(d) => d,
            None => return,
        };
        let rate = f.row(f.drv.rate);
        // A count from a division (duration over tick rate): guard 9.999...
        let pulses = pyint(f.row(f.drv.duration) / rate + 1e-9);
        if pulses <= 0 {
            return;
        }
        let tag = f.drv.fields.len() as u32;
        f.drv.fields.push((center, pulses));
        f.after(rate, tag);
    }

    fn event(f: &mut Fight<Self>, tag: u32) {
        let i = tag as usize;
        if i >= f.drv.fields.len() || f.drv.fields[i].1 <= 0 {
            return;
        }
        f.drv.fields[i].1 -= 1;
        let (center, left) = f.drv.fields[i];
        let rate = f.row(f.drv.rate);
        let heal = f.calc(f.drv.self_heal) * rate;
        f.heal(heal, "field");
        let ally = f.calc(f.drv.ally_heal) * rate;
        f.heal_ally(ally);
        let tg = f.within(f.row(f.drv.radius), Some(center), false);
        for d in tg.iter() {
            f.hit_ability(f.drv.damage, Some(d), "field", rate);
        }
        // "Captivated if they have less max Health than Nasus"
        let mine = f.max_hp();
        let mut smaller = Sel::default();
        for d in tg.iter() {
            if f.d(d).max_hp < mine {
                smaller.push(d);
            }
        }
        f.captivate(&smaller, f.row(f.drv.captivate));
        if left > 0 {
            f.after(rate, tag);
        }
    }
}

/// Shuffled Playlist: a dash through a line, PhysicalDamageCalc1 to the
/// target and PhysicalDamageCalc2 to the others the line reaches (the Set 19
/// line rule, `helpers::line_through`: the packed frontline in the clump,
/// nobody else spread out), capped like Kayn's, Yasuo's and Illaoi's at one
/// enemy per hex: WaveNumHexesBehindTarget is how many hexes the line runs
/// past the target, so it holds the target and at most that many others.
/// All the hits land together. The ring's colour at the cast is a
/// chance, so all three effects apply at their expected value, each colour
/// by its weight over the three weights: Red's bonus damage multiplies every
/// hit, Green heals that share of the damage dealt (what landed: an overkill
/// counts the health the enemy had, as the engine's omnivamp does), Blue
/// refunds that share of its mana (inside the cast's lock, which it
/// ignores). Gold only adds gold and then uses one of the other three, so it
/// changes nothing here.
#[derive(Clone)]
pub struct Qiyana19 {
    behind: RowId,
    red: RowId,
    green: RowId,
    blue: RowId,
    red_weight: RowId,
    green_weight: RowId,
    blue_weight: RowId,
    dash: CalcId,
    line: CalcId,
}

impl Qiyana19 {
    /// One hit, returning what landed: `hit_ability` returns the hit before
    /// the enemy's health caps it.
    fn landed(f: &mut Fight<Self>, calc: CalcId, d: usize, src: &'static str, mult: f64) -> f64 {
        let (hp, immortal) = (f.d(d).hp, f.d(d).immortal);
        let dealt = f.hit_ability(calc, Some(d), src, mult);
        if immortal { dealt } else { pymin(dealt, hp) }
    }
}

impl Driver for Qiyana19 {
    const NAME: &'static str = "Qiyana19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Qiyana19 { behind: k.row("WaveNumHexesBehindTarget"), red: k.row("RedBonusDamagePercent"),
                   green: k.row("GreenHealPercent"),
                   blue: k.row("BlueManaRefund"), red_weight: k.row("RedWeight"),
                   green_weight: k.row("GreenWeight"), blue_weight: k.row("BlueWeight"),
                   dash: k.calc("PhysicalDamageCalc1"), line: k.calc("PhysicalDamageCalc2") }
    }

    fn cast(f: &mut Fight<Self>) {
        let target = match f.target() {
            Some(d) => d,
            None => return,
        };
        // the others alone, one per hex the line runs past the target
        let others = line_through(f, target, Some(f.row(f.drv.behind)), true);
        let (rw, gw, bw) = (f.row(f.drv.red_weight), f.row(f.drv.green_weight),
                            f.row(f.drv.blue_weight));
        let weights = rw + gw + bw;
        let mult = 1.0 + f.row(f.drv.red) * rw / weights;
        let mut dealt = Self::landed(f, f.drv.dash, target, "dash", mult);
        for d in others.iter() {
            dealt += Self::landed(f, f.drv.line, d, "dash line", mult);
        }
        let heal = dealt * f.row(f.drv.green) * gw / weights;
        f.heal(heal, "green ring");
        let refund = f.row(f.drv.blue) * bw / weights;
        f.gain_mana_opt(refund, false);
    }
}

/// Hostile Measures: PrimaryTargetStacks of Toxin on the target and
/// SecondaryTargetStacks on NumSecondaryTargets other enemies, unpoisoned
/// ones first, each group in nearest order. Every stack deals
/// MagicDamageCalc3 over ToxinDuration on its own clock; stacks add up.
/// Every enemy that takes Toxin is Captivated for CaptivateDurationShort,
/// or CaptivateDurationLong when its star level is below hers: the board's
/// enemies are all built at 2 stars, so only a 3-star Renata gets the long
/// one.
#[derive(Clone)]
pub struct RenataGlasc19 {
    primary_stacks: RowId,
    secondary_stacks: RowId,
    secondary: RowId,
    duration: RowId,
    captivate_short: RowId,
    captivate_long: RowId,
    toxin: CalcId,
}

/// The star level of every enemy on the board: `tft.sim.DUMMY_STAR`, the
/// star the dummies' stats are taken at, which the spec does not carry.
/// Renata's "if their star level is less than Renata's" compares with it.
const RENATAGLASC19_ENEMY_STAR: i64 = 2;

impl RenataGlasc19 {
    /// A live Toxin on the enemy, not a history of one.
    fn poisoned(f: &Fight<Self>, d: usize) -> bool {
        f.d(d).dots.iter().any(|dot| dot.src == "toxin" && dot.until > f.t)
    }
}

impl Driver for RenataGlasc19 {
    const NAME: &'static str = "RenataGlasc19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        RenataGlasc19 { primary_stacks: k.row("PrimaryTargetStacks"),
                        secondary_stacks: k.row("SecondaryTargetStacks"),
                        secondary: k.row("NumSecondaryTargets"), duration: k.row("ToxinDuration"),
                        captivate_short: k.row("CaptivateDurationShort"),
                        captivate_long: k.row("CaptivateDurationLong"),
                        toxin: k.calc("MagicDamageCalc3") }
    }

    fn cast(f: &mut Fight<Self>) {
        let target = match f.target() {
            Some(d) => d,
            None => return,
        };
        let alive = f.alive();
        let mut picks: Vec<usize> = Vec::new();
        for want in [false, true] {
            for d in alive.iter() {
                if d != target && Self::poisoned(f, d) == want {
                    picks.push(d);
                }
            }
        }
        picks.truncate(pyint(f.row(f.drv.secondary)).max(0) as usize);
        let dur = f.row(f.drv.duration);
        let stacks = f.row(f.drv.primary_stacks);
        f.dot_ability(f.drv.toxin, Some(target), dur, "toxin", stacks);
        let stacks = f.row(f.drv.secondary_stacks);
        let mut poisoned = Sel::one(target);
        for d in picks {
            f.dot_ability(f.drv.toxin, Some(d), dur, "toxin", stacks);
            poisoned.push(d);
        }
        // "Captivated ... upon Toxin application, increased ... if their
        // star level is less than Renata's"
        let long = f.sheet.star > RENATAGLASC19_ENEMY_STAR;
        let secs = f.row(if long { f.drv.captivate_long } else { f.drv.captivate_short });
        f.captivate(&poisoned, secs);
    }
}

/// Crocodile Rock: HealthCalc1 bonus max health for the rest of the fight,
/// stacking with every cast, then a spin dealing PhysicalDamageCalc1 (a
/// share of max health, the new health included, plus attack damage) to
/// the enemies within AOEHexRange of the target he stands against.
#[derive(Clone)]
pub struct Renekton19 {
    /// Area radius in hexes; kits.d/c2b.json records where the number comes from.
    radius: RowId,
    bonus_hp: CalcId,
    spin: CalcId,
}

impl Driver for Renekton19 {
    const NAME: &'static str = "Renekton19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Renekton19 { radius: k.row("AOEHexRange"), bonus_hp: k.calc("HealthCalc1"),
                     spin: k.calc("PhysicalDamageCalc1") }
    }

    fn cast(f: &mut Fight<Self>) {
        let hp = f.calc(f.drv.bonus_hp);
        f.gain_max_hp(hp);
        let tg = f.within(f.row(f.drv.radius), None, false);
        for d in tg.iter() {
            f.hit_ability(f.drv.spin, Some(d), "spin", 1.0);
        }
    }
}

/// Bullets N' Roses: NumBullets bullets of PhysicalDamageCalc1, all landing
/// together when the cast takes effect (the data gives no firing interval),
/// each at the current target as it stands, so the ones after a kill go on
/// to the next.
///
/// Passive: a critical strike Captivates the enemy struck for
/// CaptivateDuration. Crit is an expected value in the engine, so the crits
/// are counted by it: every hit that can crit (each attack; a bullet only
/// with Precision) adds her crit chance to a running count, and each time
/// the count passes a whole crit, that hit's enemy is Captivated (if the hit
/// left it standing). At 25% crit that is every fourth attack.
#[derive(Clone)]
pub struct Samira19 {
    /// Expected crits not yet spent on a Captivate.
    crits: f64,
    bullets: RowId,
    captivate: RowId,
    bullet: CalcId,
}

impl Samira19 {
    /// One hit that can crit has landed on `d`.
    fn may_crit(f: &mut Fight<Self>, d: usize) {
        f.drv.crits += pymin(f.sheet.crit_chance, 1.0);
        if f.drv.crits >= 1.0 - 1e-9 {
            f.drv.crits -= 1.0;
            f.captivate(&Sel::one(d), f.row(f.drv.captivate));
        }
    }
}

impl Driver for Samira19 {
    const NAME: &'static str = "Samira19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Samira19 { crits: 0.0, bullets: k.row("NumBullets"), captivate: k.row("CaptivateDuration"),
                   bullet: k.calc("PhysicalDamageCalc1") }
    }

    fn attack(f: &mut Fight<Self>, target: usize) {
        f.hit_attack(target, 1.0, "auto");
        Self::may_crit(f, target);
    }

    fn cast(f: &mut Fight<Self>) {
        for _ in 0..pyint(f.row(f.drv.bullets)) {
            let d = match f.target() {
                Some(d) => d,
                None => return,
            };
            f.hit_ability(f.drv.bullet, Some(d), "bullets", 1.0);
            if f.sheet.precision {
                Self::may_crit(f, d);
            }
        }
    }
}

/// "dealing ... magic damage over 2.5 seconds": the stream's length is
/// spelled out in the ability text and has no curve row.
const SERAPHINE_STREAM_S: f64 = 2.5;

/// Livestream of Note, Indie form: MagicDamageCalc1 spread over the stream
/// on the target of the cast. The stream runs past her 0.91 s cast window,
/// so she attacks again while it plays. Her later forms (Rising Star,
/// Superstar) come from 3-starring champions over a game, so they are not
/// simulated, and Indie's followers are economy.
#[derive(Clone)]
pub struct Seraphine19 {
    stream: CalcId,
}

impl Driver for Seraphine19 {
    const NAME: &'static str = "Seraphine19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Seraphine19 { stream: k.calc("MagicDamageCalc1") }
    }

    fn cast(f: &mut Fight<Self>) {
        let d = f.target();
        f.dot_ability(f.drv.stream, d, SERAPHINE_STREAM_S, "notes", 1.0);
    }
}

/// "Throw bombs at 3 nearby enemies": the count is spelled out in the
/// ability text and has no curve row.
const TRISTANA_BOMBS: f64 = 3.0;

/// Head Banger: a bomb on each of the 3 nearest enemies, the target first,
/// PhysicalDamageCalc1 each, and the last one thrown is the final blast,
/// PhysicalDamageCalc2 instead. With fewer enemies standing there are fewer
/// bombs, and the last of them is still the final blast.
#[derive(Clone)]
pub struct Tristana19 {
    bomb: CalcId,
    final_blast: CalcId,
}

impl Driver for Tristana19 {
    const NAME: &'static str = "Tristana19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Tristana19 { bomb: k.calc("PhysicalDamageCalc1"), final_blast: k.calc("PhysicalDamageCalc2") }
    }

    fn cast(f: &mut Fight<Self>) {
        let tg = f.nearest(TRISTANA_BOMBS);
        let n = tg.len();
        for (i, d) in tg.iter().enumerate() {
            if i + 1 == n {
                f.hit_ability(f.drv.final_blast, Some(d), "final blast", 1.0);
            } else {
                f.hit_ability(f.drv.bomb, Some(d), "bombs", 1.0);
            }
        }
    }
}
