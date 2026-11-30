//! Set 19 drivers, slice c5a: 5-cost units, first half.
//!
//! The two Akalis, Aphelios, Dr. Mundo, Gwen, Janna, Lee Sin, Miss
//! Fortune, Mordekaiser and Nidalee. Every number is read from the unit's
//! rows and calcs; each struct's doc says what the driver models and what
//! it approximates, and `tft/data/set19/kits.d/c5a.json` says the same for
//! the dashboard. Helpers only this slice needs stay in this file and stay
//! private.

use std::sync::Arc;

use crate::driver::Driver;
use crate::drivers::set19::helpers::{falloff, heal_over_time, hold_mana, line_through, share,
                                     swap_base_stats, tick_heal, Every, HasHot, Hot};
use crate::fight::{Deal, Fight, Sel};
use crate::kit::{CalcId, DType, Kit, RowId};
use crate::pyf::{pyint, pymax};
use crate::spec::UnitSpec;

/// Akali (DA_AkaliKDA19): cost 5, Attack Assassin. Ability: Sk8er Gurl.
///
/// A skate along a line through the enemies not yet painted, physical
/// damage to each (`PhysicalDamageCalc1` on the first, `PhysicalDamageCalc2`
/// on the rest) and paint on all of them. The line is the engine's: the
/// target and the packed frontline in the clump, the target alone spread
/// out. When that line holds no unpainted enemy the skate takes the
/// unpainted ones elsewhere (all of them in the clump, the nearest spread
/// out); when everyone is painted it repeats the line. Painted enemies are
/// `VunerablePercent` Vulnerable to everything Akali deals, attacks
/// included, as a multiplier on her own hits; the paint is never removed.
/// Every `NumCastsForMegaCast`-th cast then ignites the paint:
/// `PhysicalDamageCalc3` to every painted enemy still standing. Painted
/// hexes add nothing: the dummies never move into them.
#[derive(Clone)]
pub struct AkaliKDA19 {
    casts: Every,
    vulnerable: RowId,
    ignite_every: RowId,
    skate: CalcId,
    skate_rest: CalcId,
    ignite: CalcId,
}

impl AkaliKDA19 {
    /// What one of Akali's hits on `d` is worth: painted enemies are
    /// Vulnerable. The tooltip prints the row as "<n>% Vulnerable", so it
    /// holds 10 for 10%.
    fn vulnerable(f: &Fight<Self>, d: usize) -> f64 {
        if f.d(d).mark { 1.0 + f.row(f.drv.vulnerable) / 100.0 } else { 1.0 }
    }

    fn unpainted(f: &Fight<Self>, sel: &Sel) -> Sel {
        let mut out = Sel::default();
        for d in sel.iter() {
            if f.d(d).alive && !f.d(d).mark {
                out.push(d);
            }
        }
        out
    }

    /// "The longest line of unpainted enemies".
    fn path(f: &Fight<Self>) -> Sel {
        let line = f.target().map_or(Sel::default(), |t| line_through(f, t, None, false));
        let ahead = Self::unpainted(f, &line);
        if !ahead.is_empty() {
            return ahead;
        }
        let elsewhere = Self::unpainted(f, &f.nearest(f.targets.len() as f64));
        if !elsewhere.is_empty() {
            return if f.clump { elsewhere } else { elsewhere.take(1) };
        }
        line
    }
}

impl Driver for AkaliKDA19 {
    const NAME: &'static str = "AkaliKDA19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        AkaliKDA19 { casts: Every::default(), vulnerable: k.row("VunerablePercent"),
                     ignite_every: k.row("NumCastsForMegaCast"), skate: k.calc("PhysicalDamageCalc1"),
                     skate_rest: k.calc("PhysicalDamageCalc2"), ignite: k.calc("PhysicalDamageCalc3") }
    }

    fn attack(f: &mut Fight<Self>, target: usize) {
        let mult = Self::vulnerable(f, target);
        f.hit_attack(target, mult, "auto");
    }

    fn cast(f: &mut Fight<Self>) {
        let path = Self::path(f);
        for (i, d) in path.iter().enumerate() {
            let calc = if i == 0 { f.drv.skate } else { f.drv.skate_rest };
            let mult = Self::vulnerable(f, d);
            f.hit_ability(calc, Some(d), "skate", mult);
            f.dm(d).mark = true;
        }
        if f.drv.casts.hit(pyint(f.row(f.drv.ignite_every))) {
            let standing = f.alive();
            for d in standing.iter() {
                if f.d(d).mark {
                    let mult = Self::vulnerable(f, d);
                    f.hit_ability(f.drv.ignite, Some(d), "ignite", mult);
                }
            }
        }
    }
}

/// Akali (DA_Akali_TrueDamage19): cost 5, Magic Fighter. Ability: Killin'
/// Like Domino.
///
/// `NumSlashes` slashes on the target chosen at the cast, spread evenly
/// over `StrikeDuration` (the first as the ability lands), together
/// `MagicDamageCalc1` (`MagicDamageCalc2` each), times `TankDamageIncrease`
/// against a tank; a slash after that target has died is lost. Akali does
/// not attack while she slashes. When the strike ends, the bomb:
/// `MagicDamageCalc3` split over every enemy within `ShroudHexRadius` of
/// that target. From the landing, `ShroudDurability` Durability for
/// `ShroudDuration`, and for as long the dummies' attacks cannot target her
/// (`f.untargetable_by_attacks`) while their spells still land, as the text
/// says ("untargetable by attacks"). The B-Side passive (Player Health) and
/// Freestyle (gold or Player Health) are economy: nothing in a fight.
#[derive(Clone)]
pub struct AkaliTrueDamage19 {
    victim: Option<usize>,
    n_slashes: RowId,
    strike: RowId,
    shroud: RowId,
    durability: RowId,
    radius: RowId,
    vs_tank: RowId,
    slash: CalcId,
    bomb: CalcId,
}

const AKALITRUEDAMAGE19_SLASH: u32 = 1;
const AKALITRUEDAMAGE19_BOMB: u32 = 2;

impl AkaliTrueDamage19 {
    fn slash(f: &mut Fight<Self>) {
        if let Some(d) = f.drv.victim {
            let mult = if f.d(d).is_tank { f.row(f.drv.vs_tank) } else { 1.0 };
            f.hit_ability(f.drv.slash, Some(d), "slashes", mult);
        }
    }

    fn bomb(f: &mut Fight<Self>) {
        let center = match f.drv.victim.take() {
            Some(d) => d,
            None => return,
        };
        // "blink over the target": the area stays anchored on it, dead or not
        let reach = f.within(f.row(f.drv.radius), Some(center), false);
        let part = share(reach.len());
        for d in reach.iter() {
            f.hit_ability(f.drv.bomb, Some(d), "bomb", part);
        }
    }
}

impl Driver for AkaliTrueDamage19 {
    const NAME: &'static str = "AkaliTrueDamage19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        AkaliTrueDamage19 { victim: None, n_slashes: k.row("NumSlashes"), strike: k.row("StrikeDuration"),
                            shroud: k.row("ShroudDuration"), durability: k.row("ShroudDurability"),
                            radius: k.row("ShroudHexRadius"), vs_tank: k.row("TankDamageIncrease"),
                            slash: k.calc("MagicDamageCalc2"), bomb: k.calc("MagicDamageCalc3") }
    }

    fn cast(f: &mut Fight<Self>) {
        let d = match f.target() {
            Some(d) => d,
            None => return,
        };
        let shroud = f.row(f.drv.shroud);
        f.buff_durability(f.row(f.drv.durability), shroud);
        f.untargetable_by_attacks(shroud);
        let strike = f.row(f.drv.strike);
        f.casting_until = pymax(f.casting_until, f.t + strike);
        f.drv.victim = Some(d);
        let n = pyint(f.row(f.drv.n_slashes));
        if n > 0 {
            Self::slash(f);
        }
        for k in 1..n {
            f.after(strike * (k as f64) / (n as f64), AKALITRUEDAMAGE19_SLASH);
        }
        f.after(strike, AKALITRUEDAMAGE19_BOMB);
    }

    fn event(f: &mut Fight<Self>, tag: u32) {
        match tag {
            AKALITRUEDAMAGE19_SLASH => Self::slash(f),
            AKALITRUEDAMAGE19_BOMB => Self::bomb(f),
            _ => {}
        }
    }
}

/// Aphelios (DA_Aphelios19): cost 5, Attack Marksman. Ability: BANG BANG
/// BANGERS.
///
/// Passive: a Chakram every `HeartsteelStan_NumAttacksForChakram` attacks,
/// up to `HeartsteelStan_MaxChakrams`; every attack adds
/// `PhysicalDamageCalc3` per Chakram held (the Chakram an attack earns
/// counts from the next one); the last Chakram adds `MaxChakramsExtraAD`
/// attack damage. Combat starts with none, or, with the Heartsteel Upgrade
/// (`f.trait_upgrade`: Heartsteel active at a Bias breakpoint, Aphelios
/// taken as the Bias), with `HeartsteelStan_CombatStartChakrams` (never past
/// the maximum); the attack count toward the next one starts at zero either
/// way.
/// Active: a bolt at each of the `NumEnemies` nearest enemies
/// (`PhysicalDamageCalc1`), each then splitting into bolts that pass
/// through the enemies the Set 19 line rule puts around the one struck
/// (`helpers::line_through` without it: the rest of the packed frontline in
/// the clump, nobody spread out),
/// one split bolt (`PhysicalDamageCalc2`) per enemy and at most
/// `NumBoltsToSplitTo`; then `PostCaseAS` attack speed for
/// `PostCaseASDuration` seconds, which also holds the mana bar (TFTraits'
/// effectDuration lock). The infinite range at full Chakrams changes
/// nothing in the engine.
#[derive(Clone)]
pub struct Aphelios19 {
    attacks: Every,
    chakrams: i64,
    per_chakram: RowId,
    max_chakrams: RowId,
    start_chakrams: RowId,
    full_ad: RowId,
    n_enemies: RowId,
    n_split: RowId,
    post_as: RowId,
    post_as_secs: RowId,
    bolt: CalcId,
    split: CalcId,
    chakram: CalcId,
}

impl Driver for Aphelios19 {
    const NAME: &'static str = "Aphelios19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Aphelios19 { attacks: Every::default(), chakrams: 0,
                     per_chakram: k.row("HeartsteelStan_NumAttacksForChakram"),
                     max_chakrams: k.row("HeartsteelStan_MaxChakrams"),
                     start_chakrams: k.row("HeartsteelStan_CombatStartChakrams"),
                     full_ad: k.row("MaxChakramsExtraAD"),
                     n_enemies: k.row("NumEnemies"), n_split: k.row("NumBoltsToSplitTo"),
                     post_as: k.row("PostCaseAS"), post_as_secs: k.row("PostCaseASDuration"),
                     bolt: k.calc("PhysicalDamageCalc1"), split: k.calc("PhysicalDamageCalc2"),
                     chakram: k.calc("PhysicalDamageCalc3") }
    }

    fn init(f: &mut Fight<Self>) {
        if f.trait_upgrade("DA_Heartsteel19") {
            let most = pyint(f.row(f.drv.max_chakrams));
            f.drv.chakrams = pyint(f.row(f.drv.start_chakrams)).clamp(0, most.max(0));
            if most > 0 && f.drv.chakrams == most {
                f.ad_extra += f.row(f.drv.full_ad);
            }
        }
    }

    fn attack(f: &mut Fight<Self>, target: usize) {
        f.hit_attack(target, 1.0, "auto");
        let held = f.drv.chakrams;
        if held > 0 {
            f.hit_ability(f.drv.chakram, Some(target), "chakrams", held as f64);
        }
        let most = pyint(f.row(f.drv.max_chakrams));
        if held < most && f.drv.attacks.hit(pyint(f.row(f.drv.per_chakram))) {
            f.drv.chakrams = held + 1;
            if held + 1 == most {
                f.ad_extra += f.row(f.drv.full_ad);
            }
        }
    }

    fn cast(f: &mut Fight<Self>) {
        let bolts = f.nearest(f.row(f.drv.n_enemies));
        let n_split = f.row(f.drv.n_split);
        for p in bolts.iter() {
            // the split's reach is fixed by where the bolt lands, before it kills
            let split = line_through(f, p, Some(n_split), true);
            f.hit_ability(f.drv.bolt, Some(p), "bolts", 1.0);
            for d in split.iter() {
                f.hit_ability(f.drv.split, Some(d), "split bolts", 1.0);
            }
        }
        let secs = f.row(f.drv.post_as_secs);
        f.buff_as(f.row(f.drv.post_as), secs);
        hold_mana(f, secs);
    }
}

/// Dr. Mundo (DA_DrMundo19): cost 5, Magic Tank. Ability: Big Business.
///
/// Passive: from the moment his max Health reaches `PumpedUp_MaxHealthReq`
/// (checked at combat start and every tick) he is Pumped Up for good: max
/// Health times `PumpedUp_PercentHealthGain`, and every attack adds
/// `MagicDamageCalc1`. Active: `GenericCalc1` Health, the
/// `ActiveHealInitialPercent` share at once and the
/// `ActiveHealOverTimePercent` share spread over `Duration` seconds, and
/// every `TickRate` seconds of that `MagicDamageCalc2` to each enemy within
/// `AOEHexRadius` hexes of his target (the engine measures areas from a
/// dummy, and he stands beside it). The mana bar is held for `Duration`
/// (TFTraits' effectDuration lock). Record Mogul does nothing here: the
/// Record Contract's Damage Amp goes to whichever champion the player
/// contracts, and its permanent Health accrues between rounds.
#[derive(Clone)]
pub struct DrMundo19 {
    hot: Option<Hot>,
    pumped: bool,
    pump_at: RowId,
    pump_gain: RowId,
    duration: RowId,
    tick_rate: RowId,
    radius: RowId,
    heal_now: RowId,
    heal_later: RowId,
    pumped_hit: CalcId,
    heal: CalcId,
    aura: CalcId,
}

const DRMUNDO19_AURA: u32 = 1;

impl HasHot for DrMundo19 {
    fn hot_mut(&mut self) -> &mut Option<Hot> {
        &mut self.hot
    }
}

impl DrMundo19 {
    fn pump(f: &mut Fight<Self>) {
        if !f.drv.pumped && f.max_hp() >= f.row(f.drv.pump_at) {
            f.drv.pumped = true;
            // the row is printed "percentMinusOne": 1.25 is 25% more
            let extra = f.max_hp() * (f.row(f.drv.pump_gain) - 1.0);
            f.gain_max_hp(extra);
        }
    }
}

impl Driver for DrMundo19 {
    const NAME: &'static str = "DrMundo19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        DrMundo19 { hot: None, pumped: false, pump_at: k.row("PumpedUp_MaxHealthReq"),
                    pump_gain: k.row("PumpedUp_PercentHealthGain"), duration: k.row("Duration"),
                    tick_rate: k.row("TickRate"), radius: k.row("AOEHexRadius"),
                    heal_now: k.row("ActiveHealInitialPercent"), heal_later: k.row("ActiveHealOverTimePercent"),
                    pumped_hit: k.calc("MagicDamageCalc1"), heal: k.calc("GenericCalc1"),
                    aura: k.calc("MagicDamageCalc2") }
    }

    fn init(f: &mut Fight<Self>) {
        Self::pump(f);
    }

    fn tick(f: &mut Fight<Self>) {
        tick_heal(f);
        Self::pump(f);
    }

    fn attack(f: &mut Fight<Self>, target: usize) {
        f.hit_attack(target, 1.0, "auto");
        if f.drv.pumped {
            f.hit_ability(f.drv.pumped_hit, Some(target), "pumped up", 1.0);
        }
    }

    fn cast(f: &mut Fight<Self>) {
        let total = f.calc(f.drv.heal);
        let secs = f.row(f.drv.duration);
        f.heal(total * f.row(f.drv.heal_now), "big business");
        heal_over_time(f, total * f.row(f.drv.heal_later), secs, "big business");
        let every = f.row(f.drv.tick_rate);
        // guarded like Set 18's Aphelios: 5 / 1 must stay 5
        let ticks = pyint(secs / every + 1e-9);
        for k in 1..=ticks {
            f.after(every * (k as f64), DRMUNDO19_AURA);
        }
        hold_mana(f, secs);
    }

    fn event(f: &mut Fight<Self>, tag: u32) {
        if tag == DRMUNDO19_AURA {
            let reach = f.within(f.row(f.drv.radius), None, false);
            for d in reach.iter() {
                f.hit_ability(f.drv.aura, Some(d), "aura", 1.0);
            }
        }
    }
}

/// Gwen (DA_Gwen19): cost 5, Magic Fighter. Ability: Glimmer in the Night.
///
/// Passive: every attack adds `MagicDamageCalc1` to the target and
/// `MagicDamageCalc2` to the others in its cone (the Set 19 line rule
/// without the target: the rest of the packed frontline in the clump, nobody
/// spread out).
/// Active: a snip along a line through the target (the target and the
/// packed frontline in the clump, the target alone spread out), each enemy
/// on it taking `MagicDamageCalc3` plus its share of `GenericCalc1`; when
/// it hits `RefundManaNumEnemies` or fewer, `RefundManaAmount` mana comes
/// back at once, through any lock. Melodic Heart: for the first
/// `UniqueTraitSeconds` of combat the dummies' attacks cannot target her
/// (`f.untargetable_by_attacks`) while their spells still land, as the text
/// says ("cannot be targeted by attacks"); the Mist's Durability is for
/// allies, of whom the fight has none. "Dash to new targets" is the
/// engine's ordinary melee approach.
#[derive(Clone)]
pub struct Gwen19 {
    mist: RowId,
    refund_at: RowId,
    refund: RowId,
    on_hit: CalcId,
    cone: CalcId,
    snip: CalcId,
    snip_split: CalcId,
}

impl Driver for Gwen19 {
    const NAME: &'static str = "Gwen19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Gwen19 { mist: k.row("Unique.UniqueTraitSeconds"), refund_at: k.row("RefundManaNumEnemies"),
                 refund: k.row("RefundManaAmount"), on_hit: k.calc("MagicDamageCalc1"),
                 cone: k.calc("MagicDamageCalc2"), snip: k.calc("MagicDamageCalc3"),
                 snip_split: k.calc("GenericCalc1") }
    }

    fn init(f: &mut Fight<Self>) {
        f.untargetable_by_attacks(f.row(f.drv.mist));
    }

    fn attack(f: &mut Fight<Self>, target: usize) {
        let cone = line_through(f, target, None, true);
        f.hit_attack(target, 1.0, "auto");
        f.hit_ability(f.drv.on_hit, Some(target), "on-hit", 1.0);
        for d in cone.iter() {
            f.hit_ability(f.drv.cone, Some(d), "cone", 1.0);
        }
    }

    fn cast(f: &mut Fight<Self>) {
        let cut = f.target().map_or(Sel::default(), |t| line_through(f, t, None, false));
        let part = share(cut.len());
        let dtype = f.kit.calc_dtype(f.drv.snip);
        for d in cut.iter() {
            // one blade: the flat part and the shared part land as one hit
            let amount = f.calc(f.drv.snip) + f.calc(f.drv.snip_split) * part;
            f.deal(amount, dtype, Some(d), "snip", Deal::ABILITY);
        }
        if (cut.len() as f64) <= f.row(f.drv.refund_at) {
            f.gain_mana_opt(f.row(f.drv.refund), false);
        }
    }
}

/// Janna (DA_Janna19): cost 5, Magic Caster. Ability: Hymn of the Heaven's
/// Gale.
///
/// Celestial dragons at up to `NumMissiles` enemies within
/// `MissileHexRange` hexes of the target, target first, `MagicDamageCalc2`
/// each. The `NumCastsForStorm`-th cast also starts the Heaven's Gale,
/// once a combat: `MagicDamageCalc1` to every enemy standing, spread over
/// `StormDuration` seconds (folded when it starts, ticking every
/// `StormTickRate` for item procs). Windblessed: at combat start a tornado
/// knocks up the enemies on a line through the target for
/// `UniqueKnockupDuration` seconds.
#[derive(Clone)]
pub struct Janna19 {
    casts: i64,
    gale: bool,
    n_dragons: RowId,
    dragon_range: RowId,
    gale_after: RowId,
    gale_secs: RowId,
    tornado: RowId,
    dragon: CalcId,
    gale_damage: CalcId,
}

impl Driver for Janna19 {
    const NAME: &'static str = "Janna19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Janna19 { casts: 0, gale: false, n_dragons: k.row("NumMissiles"), dragon_range: k.row("MissileHexRange"),
                  gale_after: k.row("NumCastsForStorm"), gale_secs: k.row("StormDuration"),
                  tornado: k.row("Unique.UniqueKnockupDuration"), dragon: k.calc("MagicDamageCalc2"),
                  gale_damage: k.calc("MagicDamageCalc1") }
    }

    fn init(f: &mut Fight<Self>) {
        let path = f.target().map_or(Sel::default(), |t| line_through(f, t, None, false));
        f.stun(&path, f.row(f.drv.tornado));
    }

    fn cast(f: &mut Fight<Self>) {
        let n = pyint(f.row(f.drv.n_dragons)).max(0) as usize;
        let reach = f.within(f.row(f.drv.dragon_range), None, false).take(n);
        for d in reach.iter() {
            f.hit_ability(f.drv.dragon, Some(d), "dragons", 1.0);
        }
        f.drv.casts += 1;
        if !f.drv.gale && f.drv.casts >= pyint(f.row(f.drv.gale_after)) {
            f.drv.gale = true;
            let secs = f.row(f.drv.gale_secs);
            let everyone = f.alive();
            for d in everyone.iter() {
                f.dot_ability(f.drv.gale_damage, Some(d), secs, "gale", 1.0);
            }
        }
    }
}

/// Lee Sin (DA_LeeSin19): cost 5, Attack Fighter. Ability: Celestial Combo
/// To Impress The Heavens.
///
/// A combo of `GenericCalc2` moves on the first cast and `ExtraMovesPerCast`
/// more on each one after, always from Dragon Slam: Slam, Spin, Punch,
/// Slam, ... all as the ability lands, each on the current target. Dragon
/// Slam: `PhysicalDamageCalc1`, and `SlamAOEPercent` of it to the others
/// within `SlamHexRange`. Tempest Spin: `PhysicalDamageCalc2` as
/// `SpinDamageSplitOverNHits` hits of `GenericCalc1` (physical), the
/// others within `SpinHexRange` taking `SpinAOEPercent` of each, and a
/// `SpinKnockupDuration` knock-up on the target. Celestial Punch:
/// `PhysicalDamageCalc3` and a mark; the `PunchesForBonus`-th punch on the
/// same enemy (one already marked) strikes the core instead of marking,
/// adding `PunchBonusPercent` times the punch as true damage and clearing
/// the mark. When the target dies mid-combo the rest of it continues on
/// the next target after the engine's melee approach.
#[derive(Clone)]
pub struct LeeSin19 {
    casts: i64,
    /// (next move, moves in the combo) while Lee walks to a new target.
    pending: Option<(i64, i64)>,
    first_combo: CalcId,
    more_moves: RowId,
    slam_range: RowId,
    slam_share: RowId,
    spin_range: RowId,
    spin_share: RowId,
    spin_hits: RowId,
    knockup: RowId,
    core: RowId,
    punches_for_core: RowId,
    slam: CalcId,
    spin_hit: CalcId,
    punch: CalcId,
}

/// Dragon Slam, Tempest Spin, Celestial Punch: the three moves the text
/// names and performs "in sequence". No row counts them.
const LEESIN19_MOVES: i64 = 3;

impl LeeSin19 {
    fn slam(f: &mut Fight<Self>, d: usize) {
        let others = f.within(f.row(f.drv.slam_range), Some(d), true);
        let splash = f.row(f.drv.slam_share);
        f.hit_ability(f.drv.slam, Some(d), "dragon slam", 1.0);
        for o in others.iter() {
            f.hit_ability(f.drv.slam, Some(o), "dragon slam", splash);
        }
    }

    fn spin(f: &mut Fight<Self>, d: usize) {
        let others = f.within(f.row(f.drv.spin_range), Some(d), true);
        let splash = f.row(f.drv.spin_share);
        // GenericCalc1 is one third of PhysicalDamageCalc2; its name would
        // make it magic, the move deals physical damage
        for _ in 0..pyint(f.row(f.drv.spin_hits)) {
            f.hit_ability_typed(f.drv.spin_hit, Some(d), "tempest spin", 1.0, DType::Physical);
            for o in others.iter() {
                f.hit_ability_typed(f.drv.spin_hit, Some(o), "tempest spin", splash, DType::Physical);
            }
        }
        f.stun(&Sel::one(d), f.row(f.drv.knockup));
    }

    fn punch(f: &mut Fight<Self>, d: usize) {
        let core = (f.d(d).mark_times.len() as i64) + 1 >= pyint(f.row(f.drv.punches_for_core));
        let raw = f.calc(f.drv.punch);
        f.hit_ability(f.drv.punch, Some(d), "celestial punch", 1.0);
        if core {
            f.deal(raw * f.row(f.drv.core), DType::True, Some(d), "core strike", Deal::ABILITY);
            f.dm(d).mark_times.clear();
        } else {
            let t = f.t;
            f.dm(d).mark_times.push(t);
        }
    }

    fn combo(f: &mut Fight<Self>, from: i64, moves: i64) {
        for m in from..moves {
            let d = match f.target() {
                Some(d) => d,
                None => return,
            };
            if f.movement_ready_at() > f.t {
                // walking to the next target: carry on when Lee arrives
                f.drv.pending = Some((m, moves));
                return;
            }
            match m % LEESIN19_MOVES {
                0 => Self::slam(f, d),
                1 => Self::spin(f, d),
                _ => Self::punch(f, d),
            }
        }
    }
}

impl Driver for LeeSin19 {
    const NAME: &'static str = "LeeSin19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        LeeSin19 { casts: 0, pending: None, first_combo: k.calc("GenericCalc2"),
                   more_moves: k.row("ExtraMovesPerCast"), slam_range: k.row("SlamHexRange"),
                   slam_share: k.row("SlamAOEPercent"), spin_range: k.row("SpinHexRange"),
                   spin_share: k.row("SpinAOEPercent"), spin_hits: k.row("SpinDamageSplitOverNHits"),
                   knockup: k.row("SpinKnockupDuration"), core: k.row("PunchBonusPercent"),
                   punches_for_core: k.row("PunchesForBonus"), slam: k.calc("PhysicalDamageCalc1"),
                   spin_hit: k.calc("GenericCalc1"), punch: k.calc("PhysicalDamageCalc3") }
    }

    fn cast(f: &mut Fight<Self>) {
        f.drv.casts += 1;
        let moves = pyint(f.calc(f.drv.first_combo)) + pyint(f.row(f.drv.more_moves)) * (f.drv.casts - 1);
        f.drv.pending = None;
        Self::combo(f, 0, moves);
    }

    fn target_changed(f: &mut Fight<Self>, _old_target: usize, _new_target: usize) {
        if let Some((from, moves)) = f.drv.pending.take() {
            Self::combo(f, from, moves);
        }
    }
}

/// Miss Fortune (DA_MissFortune19): cost 5, Attack Caster. Ability:
/// Pinball Wizard.
///
/// A pinball that damages enemies `ProjectileHitNumBeforeExpire` times as
/// the ability lands: the target first, then the others in the engine's
/// bounce order (nearest first, backline included, whatever the
/// geometry), round again from the target, skipping the fallen; with one
/// enemy left it keeps hitting that one. Each hit is `PhysicalDamageCalc1`
/// less `DamageReductionPerHit` for every hit before it, never below
/// `MinimumDamagePercent` (the shared linear falloff). 8-Bit is a score
/// kept across rounds for prizes: nothing in a fight.
#[derive(Clone)]
pub struct MissFortune19 {
    hits: RowId,
    fall: RowId,
    floor: RowId,
    ball: CalcId,
}

impl Driver for MissFortune19 {
    const NAME: &'static str = "MissFortune19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        MissFortune19 { hits: k.row("ProjectileHitNumBeforeExpire"), fall: k.row("DamageReductionPerHit"),
                        floor: k.row("MinimumDamagePercent"), ball: k.calc("PhysicalDamageCalc1") }
    }

    fn cast(f: &mut Fight<Self>) {
        let order = f.nearest(f.targets.len() as f64);
        let (fall, floor) = (f.row(f.drv.fall), f.row(f.drv.floor));
        let mut next = 0usize;
        for k in 0..pyint(f.row(f.drv.hits)).max(0) as usize {
            let mut pick = None;
            for step in 0..order.len() {
                let d = order.get((next + step) % order.len());
                if f.d(d).alive {
                    pick = Some(d);
                    next = (next + step + 1) % order.len();
                    break;
                }
            }
            let d = match pick {
                Some(d) => d,
                None => break,
            };
            f.hit_ability(f.drv.ball, Some(d), "pinball", falloff(k, fall, floor));
        }
    }
}

/// Mordekaiser (DA_Mordekaiser19): cost 5, Magic Fighter. Ability: Hand of
/// Doom.
///
/// `Durability` Durability for the cast animation ("briefly" has no number
/// of its own). The claw: `MagicDamageCalc3` along a line through the
/// target (the target and the packed frontline in the clump, the target
/// alone spread out); of those, the `NumToYeet` nearest take
/// `ClawBonusDamageAmp` more of it and are pulled, the pull modeled as a
/// `StunDuration` stun (the dummies stay where they stand). Then for
/// `UltDuration` (the rest of combat): `Omnivamp` omnivamp, `RangeBonus`
/// range (which changes nothing in the engine), and every attack replaced
/// by a slam, `MagicDamageCalc1` to the target and `MagicDamageCalc2` to
/// the others within `SlamRadius`, the slam on the target carrying the
/// attack's on-hit effects. The mana bar is held for `UltDuration`
/// (TFTraits' effectDuration lock, its manaLock 60), so he casts once.
#[derive(Clone)]
pub struct Mordekaiser19 {
    empowered_until: f64,
    durability: RowId,
    n_yeet: RowId,
    claw_amp: RowId,
    pull_stun: RowId,
    omnivamp: RowId,
    range: RowId,
    slam_radius: RowId,
    ult: RowId,
    slam: CalcId,
    slam_aoe: CalcId,
    claw: CalcId,
}

const MORDEKAISER19_END: u32 = 1;

impl Driver for Mordekaiser19 {
    const NAME: &'static str = "Mordekaiser19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Mordekaiser19 { empowered_until: 0.0, durability: k.row("Durability"), n_yeet: k.row("NumToYeet"),
                        claw_amp: k.row("ClawBonusDamageAmp"), pull_stun: k.row("StunDuration"),
                        omnivamp: k.row("Omnivamp"), range: k.row("RangeBonus"), slam_radius: k.row("SlamRadius"),
                        ult: k.row("UltDuration"), slam: k.calc("MagicDamageCalc1"),
                        slam_aoe: k.calc("MagicDamageCalc2"), claw: k.calc("MagicDamageCalc3") }
    }

    fn cast_started(f: &mut Fight<Self>, _lands: f64) {
        // the engine has opened the cast window: "briefly" is its length
        let brief = f.casting_until - f.t;
        f.buff_durability(f.row(f.drv.durability), brief);
    }

    fn cast(f: &mut Fight<Self>) {
        let reach = f.target().map_or(Sel::default(), |t| line_through(f, t, None, false));
        let closest = f.nearest(f.row(f.drv.n_yeet));
        let amp = 1.0 + f.row(f.drv.claw_amp);
        let mut pulled = Sel::default();
        for d in reach.iter() {
            let yeeted = closest.iter().any(|c| c == d);
            if yeeted {
                pulled.push(d);
            }
            f.hit_ability(f.drv.claw, Some(d), "claw", if yeeted { amp } else { 1.0 });
        }
        f.stun(&pulled, f.row(f.drv.pull_stun));
        if f.drv.empowered_until <= f.t {
            f.sheet.omnivamp += f.row(f.drv.omnivamp);
            f.sheet.range += f.row(f.drv.range);
        }
        let secs = f.row(f.drv.ult);
        f.drv.empowered_until = f.t + secs;
        f.after(secs, MORDEKAISER19_END);
        hold_mana(f, secs);
    }

    fn attack(f: &mut Fight<Self>, target: usize) {
        if f.t >= f.drv.empowered_until {
            f.hit_attack(target, 1.0, "auto");
            return;
        }
        let others = f.within(f.row(f.drv.slam_radius), Some(target), true);
        let dtype = f.kit.calc_dtype(f.drv.slam);
        let amount = f.calc(f.drv.slam);
        f.deal(amount, dtype, Some(target), "slam",
               Deal { applies_on_attack: true, applies_on_spell: false, ..Deal::ABILITY });
        for d in others.iter() {
            f.hit_ability(f.drv.slam_aoe, Some(d), "slam splash", 1.0);
        }
    }

    fn event(f: &mut Fight<Self>, tag: u32) {
        if tag == MORDEKAISER19_END && f.t >= f.drv.empowered_until - 1e-9 {
            f.sheet.omnivamp -= f.row(f.drv.omnivamp);
            f.sheet.range -= f.row(f.drv.range);
        }
    }
}

/// Nidalee (DA_Nidalee19): cost 5, Magic Fighter. Ability: Pounce
/// Party/Dance of Life.
///
/// Mariachi decides each cast as it starts: above `HealthThresholdCougar`
/// Health she becomes the Cougar (`TFT19_Nidalee_Cougar`'s base attack
/// damage, attack speed, armor and magic resist, range 1, a bar
/// `CougarManaReduction` shorter) and casts Pounce Party; otherwise she is
/// (or turns back) human and casts Dance of Life. Below
/// `HealthThresholdHuman` Health the Cougar leaps away and turns human.
/// Health is not swapped (no text says it changes) and the leap is not a
/// movement. Pounce Party: `NumPounces` pounces, the k-th dealing
/// `MagicDamageCalc2` times 1 + k `ExtraDamagePercentPerPounce`, going
/// round the enemies within `PounceSearchRadius` of the target. Dance of
/// Life: heal `HealthCalc1`, a javelin of `MagicDamageCalc1` on the
/// target, and `NumFlowers` flowers that each deal `MagicDamageCalc3` to
/// every enemy within `AOEHexRange` of the target, landing with the javelin (the
/// "brief delay" has no number). The engine's melee approach is set at
/// combat start from her human range, so the Cougar never walks.
#[derive(Clone)]
pub struct Nidalee19 {
    cougar_kit: Arc<Kit>,
    cougar: bool,
    pounce_next: bool,
    human_mana: f64,
    to_cougar_above: RowId,
    to_human_below: RowId,
    mana_cut: RowId,
    n_pounces: RowId,
    ramp: RowId,
    pounce_radius: RowId,
    n_flowers: RowId,
    flower_radius: RowId,
    pounce: CalcId,
    heal: CalcId,
    javelin: CalcId,
    flower: CalcId,
}

impl Nidalee19 {
    fn become_cougar(f: &mut Fight<Self>) {
        let cougar = Arc::clone(&f.drv.cougar_kit);
        let human: &Kit = f.kit;
        swap_base_stats(f, human, &cougar);
        f.sheet.mana_max = f.drv.human_mana - f.row(f.drv.mana_cut);
        f.sheet.range = cougar.stats.range;
        f.drv.cougar = true;
    }

    fn become_human(f: &mut Fight<Self>) {
        let cougar = Arc::clone(&f.drv.cougar_kit);
        let human: &Kit = f.kit;
        swap_base_stats(f, &cougar, human);
        f.sheet.mana_max = f.drv.human_mana;
        f.sheet.range = human.stats.range;
        f.drv.cougar = false;
    }

    fn pounce_party(f: &mut Fight<Self>) {
        let ramp = f.row(f.drv.ramp);
        let radius = f.row(f.drv.pounce_radius);
        for k in 0..pyint(f.row(f.drv.n_pounces)) {
            let d = match f.target() {
                Some(d) => d,
                None => return,
            };
            let near = f.within(radius, Some(d), false);
            let e = if near.is_empty() { d } else { near.get((k as usize) % near.len()) };
            f.hit_ability(f.drv.pounce, Some(e), "pounce party", 1.0 + ramp * (k as f64));
        }
    }

    fn dance_of_life(f: &mut Fight<Self>) {
        let amount = f.calc(f.drv.heal);
        f.heal(amount, "dance of life");
        let d = match f.target() {
            Some(d) => d,
            None => return,
        };
        let bloom = f.within(f.row(f.drv.flower_radius), Some(d), false);
        f.hit_ability(f.drv.javelin, Some(d), "javelin", 1.0);
        for _ in 0..pyint(f.row(f.drv.n_flowers)) {
            for e in bloom.iter() {
                f.hit_ability(f.drv.flower, Some(e), "flowers", 1.0);
            }
        }
    }
}

impl Driver for Nidalee19 {
    const NAME: &'static str = "Nidalee19";
    const EXTRAS: &'static [&'static str] = &["TFT19_Nidalee_Cougar"];

    fn new(k: &Kit, u: &UnitSpec) -> Self {
        Nidalee19 { cougar_kit: u.kit("TFT19_Nidalee_Cougar"), cougar: false, pounce_next: false,
                    human_mana: 0.0, to_cougar_above: k.row("Unique.HealthThresholdCougar"),
                    to_human_below: k.row("Unique.HealthThresholdHuman"), mana_cut: k.row("CougarManaReduction"),
                    n_pounces: k.row("NumPounces"), ramp: k.row("ExtraDamagePercentPerPounce"),
                    pounce_radius: k.row("PounceSearchRadius"), n_flowers: k.row("NumFlowers"),
                    flower_radius: k.row("AOEHexRange"), pounce: k.calc("MagicDamageCalc2"),
                    heal: k.calc("HealthCalc1"), javelin: k.calc("MagicDamageCalc1"),
                    flower: k.calc("MagicDamageCalc3") }
    }

    fn init(f: &mut Fight<Self>) {
        f.drv.human_mana = f.sheet.mana_max;
    }

    fn cast_started(f: &mut Fight<Self>, _lands: f64) {
        f.drv.pounce_next = f.hp_frac() > f.row(f.drv.to_cougar_above);
    }

    fn cast(f: &mut Fight<Self>) {
        if f.drv.pounce_next {
            if !f.drv.cougar {
                Self::become_cougar(f);
            }
            Self::pounce_party(f);
        } else {
            if f.drv.cougar {
                Self::become_human(f);
            }
            Self::dance_of_life(f);
        }
    }

    fn hit(f: &mut Fight<Self>, _attacker: Option<usize>, _damage: f64) {
        if f.drv.cougar && f.alive_unit && f.hp_frac() < f.row(f.drv.to_human_below) {
            Self::become_human(f);
        }
    }
}
