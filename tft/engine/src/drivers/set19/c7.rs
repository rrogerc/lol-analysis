//! Set 19 drivers, slice c7: the four 7-cost units. They fight at 1 and 2
//! stars only; many of their 3-star rows hold joke values and no driver
//! here reads one at 3 stars on purpose.
//!
//! Helpers only this slice needs stay in this file and stay private.

use crate::driver::Driver;
use crate::drivers::set19::helpers::share;
use crate::fight::{Deal, Fight, CRIT_EXCESS_TO_DAMAGE, TICK_S};
use crate::kit::{CalcId, DType, Kit, RowId, Runtime};
use crate::pyf::{pyint, pymax, pymin};
use crate::spec::UnitSpec;

// ---------------------------------------------------------------------------
// Baron Nashor
// ---------------------------------------------------------------------------

/// "Summon an 8-man orchestra and a Riff Herald": the eight players and the
/// one Herald are spelled out in the ability text and have no row.
const BARON_ORCHESTRA: i64 = 8;
const BARON_HERALD: i64 = 1;

/// Baron Nashor (DA_BaronNashor19): cost 7, Attack Fighter.
/// Ability: Assemble the Ensemble. The cast knocks up every standing enemy
/// for `KnockupDuration` and splits its physical and magic damage evenly
/// over them. It summons the orchestra and the Riff Herald, each of whom
/// attacks `NumAttacksPerSummon` times for the per-attack calc. Their
/// attack speed is the combat records' own (`TFT19_BaronNashor_Drum` for
/// the orchestra, `TFT19_BaronNashor_RiftHerald` for the Herald); the first
/// attack lands on the summon, like Set 18's Zyra plants. The text does not
/// say whom they attack: they take turns over the nearest
/// `NumEnemiesToTarget` enemies, the one row naming a target count.
///
/// One Monster Band, his unique trait, makes him unstoppable from the start
/// (immune to crowd control in shared fights) and, after his first cast,
/// steals `UniqueTrait_StatSteal` of every standing enemy's attack damage,
/// attack speed and ability damage. He gains the same share of his own:
/// that much bonus attack damage and attack speed, that many hundredths of
/// ability power, and that much crit chance (past 100% it turns into crit
/// damage, as the sheet does it). The data's `GenericCalc1` and
/// `GenericCalc2` (1 plus the steal) have no text and are not read.
#[derive(Clone)]
pub struct BaronNashor19 {
    /// Minions still playing, one entry per group that attacks together:
    /// (the second its next attack is due, attacks left, players, seconds
    /// between attacks).
    bands: Vec<(f64, i64, i64, f64)>,
    /// Minion attacks dealt so far: they take turns over their targets.
    minion_hits: usize,
    /// One Monster Band's song has started (it does after the first cast).
    song: bool,
    orchestra_period: f64,
    herald_period: f64,
    knockup: RowId,
    n_attacks: RowId,
    n_targets: RowId,
    steal: RowId,
    split_physical: CalcId,
    split_magic: CalcId,
    minion: CalcId,
}

impl Driver for BaronNashor19 {
    const NAME: &'static str = "BaronNashor19";
    const EXTRAS: &'static [&'static str] = &["TFT19_BaronNashor_Drum", "TFT19_BaronNashor_RiftHerald"];

    fn new(k: &Kit, u: &UnitSpec) -> Self {
        let orchestra = u.kit("TFT19_BaronNashor_Drum");
        let herald = u.kit("TFT19_BaronNashor_RiftHerald");
        BaronNashor19 {
            bands: Vec::new(),
            minion_hits: 0,
            song: false,
            orchestra_period: 1.0 / orchestra.stats.as_,
            herald_period: 1.0 / herald.stats.as_,
            knockup: k.row("KnockupDuration"),
            n_attacks: k.row("NumAttacksPerSummon"),
            n_targets: k.row("NumEnemiesToTarget"),
            steal: k.row("Unique.UniqueTrait_StatSteal"),
            split_physical: k.calc("PhysicalDamageCalc2"),
            split_magic: k.calc("MagicDamageCalc1"),
            minion: k.calc("PhysicalDamageCalc1"),
        }
    }

    fn init(f: &mut Fight<Self>) {
        // One Monster Band: "Baron Nashor takes up 2 team slots and is unstoppable."
        f.cc_immune_until = 1e9;
    }

    fn cast(f: &mut Fight<Self>) {
        let all = f.alive();
        f.stun(&all, f.row(f.drv.knockup));
        let part = share(all.len());
        for d in all.iter() {
            f.hit_ability(f.drv.split_physical, Some(d), "ensemble", part);
            f.hit_ability(f.drv.split_magic, Some(d), "ensemble", part);
        }
        let attacks = pyint(f.row(f.drv.n_attacks));
        let t = f.t;
        let (orchestra, herald) = (f.drv.orchestra_period, f.drv.herald_period);
        f.drv.bands.push((t, attacks, BARON_ORCHESTRA, orchestra));
        f.drv.bands.push((t, attacks, BARON_HERALD, herald));
        if !f.drv.song {
            f.drv.song = true;
            baron_song(f);
        }
    }

    fn tick(f: &mut Fight<Self>) {
        if f.drv.bands.is_empty() {
            return;
        }
        let mut bands = std::mem::take(&mut f.drv.bands);
        for band in bands.iter_mut() {
            while band.1 > 0 && f.t >= band.0 - 1e-9 {
                for _ in 0..band.2 {
                    baron_minion_attack(f);
                }
                band.0 += band.3;
                band.1 -= 1;
            }
        }
        bands.retain(|band| band.1 > 0);
        f.drv.bands = bands;
    }
}

/// One minion's attack, on the next of the nearest few in turn.
fn baron_minion_attack(f: &mut Fight<BaronNashor19>) {
    let reach = f.nearest(f.row(f.drv.n_targets));
    if reach.is_empty() {
        return;
    }
    let d = reach.get(f.drv.minion_hits % reach.len());
    f.drv.minion_hits += 1;
    f.hit_ability(f.drv.minion, Some(d), "orchestra", 1.0);
}

/// One Monster Band: "stealing 5% Attack Damage, Ability Power, Attack
/// Speed, and Critical Strike Chance from all enemies", the share being the
/// trait's row.
fn baron_song(f: &mut Fight<BaronNashor19>) {
    let steal = f.row(f.drv.steal);
    let keep = 1.0 - steal;
    for d in f.alive().iter() {
        let dummy = f.dm(d);
        dummy.ad *= keep;
        dummy.as_ *= keep;
        dummy.ability *= keep;
    }
    f.ad_extra += steal;
    f.ap_extra += steal * 100.0;
    f.as_extra = steal;
    f.as_extra_until = 1e9;
    let crit = f.sheet.crit_chance + steal;
    f.sheet.crit_mult += pymax(0.0, crit - 1.0) * CRIT_EXCESS_TO_DAMAGE;
    f.sheet.crit_chance = pymin(crit, 1.0);
}

// ---------------------------------------------------------------------------
// Rakan
// ---------------------------------------------------------------------------

/// A clone's attack: its share of Rakan's attack damage with his crit, and
/// none of his own on-hit procs (each clone has its own copies of his
/// items, whose stacks and mana stay with it).
const RAKAN_CLONE_ATTACK: Deal = Deal { proc_hits: 0, ..Deal::ATTACK };

/// Rakan (DA_Rakan19): cost 7, Magic Assassin.
/// Ability: Fly like a Peacock. Every Rakan flings `NumFeathers` feathers
/// split amongst the enemies within 1 hex of where he lands, each dealing
/// the ability's calc; the feathers go to them in turn, the next standing
/// one each time. The main Rakan also knocks up the enemies within 2 hexes
/// for `KnockupDuration`; the text gives that hit no damage of its own, so
/// it deals none. Both radii are in the text only (kits.d/c7.json). Where
/// he lands is his current target, the engine's epicentre.
///
/// Boy Band, his unique trait: `NumClones` clones with `CloneDamageMultiplier`
/// of his damage. The engine has no allies, so while he stands the clones
/// ride on him: each of his attacks brings one attack from each clone at
/// that share of his attack damage (crit included, no on-hit procs of his),
/// and each cast brings a feather cast from each clone at that share,
/// within 1 hex and without the knock-up, as if their bars filled with his.
/// When he falls they stay: each becomes a body with
/// `CloneHealthMulitiplier` of his max health and his armor and magic
/// resist that holds the enemies, and while any stands they keep attacking
/// at his last attack speed and cast feathers when their own bar (his
/// attack mana and regeneration, starting from his bar) fills. Their cast
/// windows and the share of the enemies' attacks they would draw while he
/// stands are not modeled. The trait's other `Unique.` rows are Garen's
/// Synthwave table and are not read.
#[derive(Clone)]
pub struct Rakan19 {
    /// After he falls: when the clones' next attack is due, the seconds
    /// between their attacks, and the mana on their bars.
    clone_next: f64,
    clone_period: f64,
    clone_mana: f64,
    n_clones: RowId,
    clone_damage: RowId,
    clone_health: RowId,
    n_feathers: RowId,
    knockup: RowId,
    /// Area radii in hexes; kits.d/c7.json records where the numbers come from.
    feather_radius: RowId,
    knockup_radius: RowId,
    feather: CalcId,
}

impl Driver for Rakan19 {
    const NAME: &'static str = "Rakan19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Rakan19 {
            clone_next: 0.0,
            clone_period: 0.0,
            clone_mana: 0.0,
            n_clones: k.row("Unique.NumClones"),
            clone_damage: k.row("Unique.CloneDamageMultiplier"),
            clone_health: k.row("Unique.CloneHealthMulitiplier"),
            n_feathers: k.row("NumFeathers"),
            knockup: k.row("KnockupDuration"),
            feather_radius: k.row("FeatherHexRadius"),
            knockup_radius: k.row("KnockupHexRadius"),
            feather: k.calc("MagicDamageCalc1"),
        }
    }

    fn attack(f: &mut Fight<Self>, target: usize) {
        f.hit_attack(target, 1.0, "auto");
        let clones = pyint(f.row(f.drv.n_clones));
        rakan_clone_attacks(f, clones);
    }

    fn cast(f: &mut Fight<Self>) {
        let lifted = f.within(f.row(f.drv.knockup_radius), None, false);
        f.stun(&lifted, f.row(f.drv.knockup));
        rakan_feathers(f, 1.0, "feathers");
        let mult = f.row(f.drv.clone_damage);
        for _ in 0..pyint(f.row(f.drv.n_clones)) {
            rakan_feathers(f, mult, "clone feathers");
        }
    }

    fn died(f: &mut Fight<Self>) {
        let hp = f.max_hp() * f.row(f.drv.clone_health);
        let (armor, mr) = (f.sheet.armor, f.sheet.mr);
        for _ in 0..pyint(f.row(f.drv.n_clones)) {
            f.add_body(hp, armor, mr, "clone");
        }
        f.drv.clone_mana = f.mana;
        f.drv.clone_period = 1.0 / f.attack_speed();
        f.drv.clone_next = f.t + f.drv.clone_period;
    }

    fn tick(f: &mut Fight<Self>) {
        if f.alive_unit || f.drv.clone_period <= 0.0 {
            return;
        }
        let standing = (f.body.is_some() as i64) + (f.bodies.len() as i64);
        if standing == 0 {
            return;
        }
        f.drv.clone_mana += f.fx.mana_regen * TICK_S * f.fx.mana_mult;
        while f.t >= f.drv.clone_next - 1e-9 {
            rakan_clone_attacks(f, standing);
            f.drv.clone_mana += (f.sheet.mana_per_attack + f.fx.mana_per_attack) * f.fx.mana_mult;
            if f.sheet.mana_max > 0.0 && f.drv.clone_mana >= f.sheet.mana_max {
                f.drv.clone_mana -= f.sheet.mana_max;
                let mult = f.row(f.drv.clone_damage);
                for _ in 0..standing {
                    rakan_feathers(f, mult, "clone feathers");
                }
            }
            f.drv.clone_next += f.drv.clone_period;
        }
    }
}

/// One attack from each of `clones` clones on the current target.
fn rakan_clone_attacks(f: &mut Fight<Rakan19>, clones: i64) {
    let mult = f.row(f.drv.clone_damage);
    for _ in 0..clones {
        let Some(d) = f.target() else { return };
        let amount = f.ad() * mult;
        f.deal(amount, DType::Physical, Some(d), "clone attacks", RAKAN_CLONE_ATTACK);
    }
}

/// One Rakan's feathers: split amongst the enemies within the feather
/// radius of his target, each to the next one still standing.
fn rakan_feathers(f: &mut Fight<Rakan19>, mult: f64, src: &'static str) {
    let reach = f.within(f.row(f.drv.feather_radius), None, false);
    let n = pyint(f.row(f.drv.n_feathers));
    for k in 0..n.max(0) as usize {
        let live = f.alive_of(&reach);
        if live.is_empty() {
            return;
        }
        let d = live.get(k % live.len());
        f.hit_ability(f.drv.feather, Some(d), src, mult);
    }
}

// ---------------------------------------------------------------------------
// Smeech
// ---------------------------------------------------------------------------

/// Smeech (DA_Smeech19): cost 7, Attack Specialist, resource Time.
/// Ability: Upswing. His bar is the engine's Time bar: "Every 4 seconds,
/// cast", `ResourcePerSecond` filling `kit.stats.mana` (4), running through
/// the cast window (the engine's provisional rule). TFTraits' timeline
/// treats him as a 4-mana bar filled by attacks; the text wins.
///
/// Each attack adds "between 1 and 4 Beats": their mean, (`BeatGainMin` +
/// `BeatGainMax`) / 2, every attack. The cast gives him the shield for
/// `ShieldDuration`, deals the burst calc to the enemies within 2 hexes
/// (the text's radius, kits.d/c7.json; centred on his target, the engine
/// having no position for him), then strikes the current target
/// `MaxStrikes` times, each for the strike calc plus the per-Beat calc
/// times the Beats he holds, which the cast unleashes (back to zero). A
/// strike that kills moves the rest to the next target. The emblem reward
/// for unleashed Beats is economy. `MagicDamageCalc3` and its
/// `SpecialEnemy*` rows have no text and are not read.
#[derive(Clone)]
pub struct Smeech19 {
    beats: f64,
    beat_min: RowId,
    beat_max: RowId,
    /// Area radius in hexes; kits.d/c7.json records where the number comes from.
    radius: RowId,
    strikes: RowId,
    shield_duration: RowId,
    shield: CalcId,
    burst: CalcId,
    strike: CalcId,
    per_beat: CalcId,
}

impl Driver for Smeech19 {
    const NAME: &'static str = "Smeech19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Smeech19 {
            beats: 0.0,
            beat_min: k.row("BeatGainMin"),
            beat_max: k.row("BeatGainMax"),
            radius: k.row("UpswingHexRadius"),
            strikes: k.row("MaxStrikes"),
            shield_duration: k.row("ShieldDuration"),
            shield: k.calc("ShieldCalc1"),
            burst: k.calc("PhysicalDamageCalc1"),
            strike: k.calc("PhysicalDamageCalc3"),
            per_beat: k.calc("PhysicalDamageCalc2"),
        }
    }

    fn attack(f: &mut Fight<Self>, target: usize) {
        f.hit_attack(target, 1.0, "auto");
        f.drv.beats += (f.row(f.drv.beat_min) + f.row(f.drv.beat_max)) / 2.0;
    }

    fn cast(f: &mut Fight<Self>) {
        let amount = f.calc(f.drv.shield);
        f.shield(amount, f.row(f.drv.shield_duration), "upswing", false);
        let reach = f.within(f.row(f.drv.radius), None, false);
        for d in reach.iter() {
            f.hit_ability(f.drv.burst, Some(d), "upswing", 1.0);
        }
        let beats = f.drv.beats;
        f.drv.beats = 0.0;
        let dtype = f.kit.calc_dtype(f.drv.strike);
        for _ in 0..pyint(f.row(f.drv.strikes)) {
            let Some(d) = f.target() else { break };
            let amount = f.calc(f.drv.strike) + f.calc(f.drv.per_beat) * beats;
            f.deal(amount, dtype, Some(d), "strikes", Deal::ABILITY);
        }
    }
}

// ---------------------------------------------------------------------------
// Sona
// ---------------------------------------------------------------------------

const SONA_PASSIVE: u32 = 1;

/// Sona (DA_Sona19): cost 7, Magic Specialist.
/// Ability: feat. Sona. She cannot attack. Every `PassiveCadence` seconds
/// from the start she gains `ManaCalc1` mana (`ManaPerPassiveTick` plus her
/// mana per attack: none from her role, what items give), deals the passive
/// calc to each of the `PassiveNumEnemies` nearest enemies, and shields
/// `PassiveNumAllies` allies for `PassiveDuration` (counted, not
/// simulated). A full bar casts the sonic wave: the active calc split
/// evenly over every standing enemy, all of them stunned for
/// `ActiveStunDuration`, and the wave's shield for the allies (one total,
/// split amongst them: counted once). She is unstoppable (immune to crowd
/// control in shared fights).
///
/// Producer, her unique trait, converts all her bonus attack damage and
/// attack speed into ability power at `StatConversionMult` (1% of either
/// is that many points), refreshed every tick and before each passive, so
/// items and stacking attack speed count as they come.
///
/// This is the base kit, with no band featured. The five band variants
/// (`DA_Sona19_KDA`, `_Heartsteel`, `_IonicSpark`, `_Pentakill`,
/// `_TrueDamage`) carry the same calcs and rows; a featured band adds its
/// trait (the trait effects' business, not the driver's). The Heartsteel
/// variant's upgrade line, `HeartsteelManaRegen` mana regeneration, is wired
/// to `f.trait_upgrade` like every Heartsteel Bias's (from combat start,
/// through the engine's regeneration rule): it is on only in a cell that
/// fields Heartsteel at a Bias breakpoint, which none of hers does, since
/// featuring a band is not modeled and Heartsteel is not one of her traits.
#[derive(Clone)]
pub struct Sona19 {
    /// The ability power Producer grants now.
    produced: f64,
    heartsteel_regen: RowId,
    cadence: RowId,
    n_enemies: RowId,
    n_allies: RowId,
    passive_duration: RowId,
    stun: RowId,
    wave_shield_duration: RowId,
    conversion: RowId,
    mana: CalcId,
    passive: CalcId,
    wave: CalcId,
    passive_shield: CalcId,
    wave_shield: CalcId,
}

impl Driver for Sona19 {
    const NAME: &'static str = "Sona19";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Sona19 {
            produced: 0.0,
            heartsteel_regen: k.row("HeartsteelManaRegen"),
            cadence: k.row("PassiveCadence"),
            n_enemies: k.row("PassiveNumEnemies"),
            n_allies: k.row("PassiveNumAllies"),
            passive_duration: k.row("PassiveDuration"),
            stun: k.row("ActiveStunDuration"),
            wave_shield_duration: k.row("ActiveShieldDuration"),
            conversion: k.row("StatConversionMult"),
            mana: k.calc("ManaCalc1"),
            passive: k.calc("MagicDamageCalc2"),
            wave: k.calc("MagicDamageCalc1"),
            passive_shield: k.calc("ShieldCalc1"),
            wave_shield: k.calc("ShieldCalc2"),
        }
    }

    fn init(f: &mut Fight<Self>) {
        // "Passive: Cannot attack ... Sona is Unstoppable."
        f.no_attacks = true;
        f.cc_immune_until = 1e9;
        if f.trait_upgrade("DA_Heartsteel19") {
            // "Heartsteel Upgrade: Gain 2 Mana Regen" (the Heartsteel variant)
            f.fx.mana_regen += f.row(f.drv.heartsteel_regen);
        }
        sona_produce(f);
        f.after(f.row(f.drv.cadence), SONA_PASSIVE);
    }

    fn event(f: &mut Fight<Self>, tag: u32) {
        if tag != SONA_PASSIVE || !f.alive_unit {
            return;
        }
        sona_produce(f);
        let per_attack = f.sheet.mana_per_attack + f.fx.mana_per_attack;
        let mana = f.calc_rt(f.drv.mana, Runtime { values: &[("ManaPerAttack", per_attack)] });
        f.gain_mana(mana);
        let reach = f.nearest(f.row(f.drv.n_enemies));
        for d in reach.iter() {
            f.hit_ability(f.drv.passive, Some(d), "passive", 1.0);
        }
        let shield = f.calc(f.drv.passive_shield);
        let duration = f.row(f.drv.passive_duration);
        for _ in 0..pyint(f.row(f.drv.n_allies)) {
            f.shield_ally_for(shield, duration);
        }
        f.after(f.row(f.drv.cadence), SONA_PASSIVE);
    }

    fn cast(f: &mut Fight<Self>) {
        let all = f.alive();
        let part = share(all.len());
        for d in all.iter() {
            f.hit_ability(f.drv.wave, Some(d), "sonic wave", part);
        }
        f.stun(&all, f.row(f.drv.stun));
        let shield = f.calc(f.drv.wave_shield);
        f.shield_ally_for(shield, f.row(f.drv.wave_shield_duration));
    }

    fn tick(f: &mut Fight<Self>) {
        sona_produce(f);
    }
}

/// Producer: her bonus attack damage and attack speed as ability power.
/// Her base attack damage is 0, so the attack damage bonus is read as the
/// multiple a base of 1 would have now (items, stacks and Hand of Justice
/// included), less the base, and without Blue Buff's multiplier, which the
/// ability power it becomes then gets once.
fn sona_produce(f: &mut Fight<Sona19>) {
    let base = f.sheet.base_ad;
    f.sheet.base_ad = 1.0;
    let at_unit_base = f.ad();
    f.sheet.base_ad = base;
    let bonus_ad = if f.sheet.adap_mult != 0.0 { (at_unit_base - 1.0) / f.sheet.adap_mult } else { 0.0 };
    let bonus_as = if f.sheet.base_as > 0.0 { f.attack_speed() / f.sheet.base_as - 1.0 } else { 0.0 };
    let produced = f.row(f.drv.conversion) * (bonus_ad + bonus_as) * 100.0;
    f.ap_extra += produced - f.drv.produced;
    f.drv.produced = produced;
}
