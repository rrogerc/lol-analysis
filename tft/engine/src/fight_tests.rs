//! The driver-facing hooks that came with Set 19, exercised by drivers that
//! exist only in this file: a unit whose resource is not mana opens without
//! a mana bar, a Time bar casts by the clock, a driver that owns its
//! resource asks for casts, a unit can be told not to attack, and a driver
//! reads another unit's kit. Everything runs through `enumerate::run_fight`, the
//! path a real fight takes, on specs built by hand (Python builds the real
//! ones, and tft/tests/test_set19_foundation.py covers that half).

use std::collections::HashMap;
use std::sync::Arc;

use crate::driver::{Driver, Plain};
use crate::drivers::set19::helpers::{hit_from, swap_base_stats, Every, Meter};
use crate::enumerate::{run_fight, Drivers};
use crate::fight::{Fight, FightResult, Opening, TICK_S};
use crate::fx::RoleFx;
use crate::kit::{Calc, CalcId, DType, Kit, Op, RowId, Scaling, Stats, Term, TermKind};
use crate::spec::{CastTiming, CastWindow, CellSpec, DummySpec, EnemyDebuffs, Kind, Objective,
                  Resource, TargetDebuffs, UnitSpec};

fn flat(name: &str, dtype: DType, value: f64) -> Calc {
    Calc { name: name.to_string(), dtype,
           terms: vec![Term { kind: TermKind::Flat(value), op: Op::Add }] }
}

/// 100 attack damage once a second, no crit, a bar of `mana`.
fn stats(mana: f64) -> Stats {
    Stats { as_: 1.0, armor: 20.0, mr: 20.0, mana, initial_mana: 0.0, range: 4.0,
            crit_chance: 0.0, crit_mult: 1.4 }
}

/// One immortal target with no resists that never hits back.
fn target() -> DummySpec {
    DummySpec { hp: 1e6, armor: 0.0, mr: 0.0, is_tank: true, nearby: true, position: None,
                ad: 0.0, as_: 0.0, ability: 0.0, phys_share: 1.0, mana_max: 0.0, mana_start: 0.0,
                mana_per_attack: 0.0, mana_from_damage: false, attack_start: None,
                cast_interval: 0.0, cast_start: None, streams: 1 }
}

fn spec(resource: Resource, kit: Kit, timing: Option<CastTiming>,
        extra_kits: HashMap<String, Arc<Kit>>) -> CellSpec {
    CellSpec {
        unit: UnitSpec { api: "Test_Unit".to_string(), name: "Test".to_string(),
                         // a marksman: ten mana an attack when the bar is the engine's
                         kind: Kind::Marksman, attack: true, objective: Objective::Carry,
                         range: 4.0, cast_time: None, timing, timing_ad: None, timing_ap: None,
                         has_forms: false, resource, extras: HashMap::new(), extra_kits },
        star: 1, kit_base: kit, kit_ad: None, kit_ap: None, clump: true, duration: 10.0,
        melee_reposition_seconds: 0.0, pressure: false, auto_pressure: false,
        enemy_debuffs: EnemyDebuffs::default(), target_debuffs: TargetDebuffs::default(),
        immortal: true, dummies: vec![target()], crit_ev: 1.0, role: RoleFx::default(),
        traits: Vec::new(), pool: Vec::new(), items: Vec::new(), driver: String::new(),
    }
}

fn fight<D: Driver>(spec: &CellSpec) -> (Opening, FightResult) {
    run_fight::<D>(spec, &Drivers::<D>::new(spec), &[], true)
}

fn damage(res: &FightResult, src: &str) -> f64 {
    res.breakdown.iter().filter(|(s, _)| *s == src).map(|(_, v)| *v).sum()
}

fn base_kit(mana: f64) -> Kit {
    Kit::for_test(stats(mana), 100.0, 1000.0, &[("PerSecond", 1.0)],
                  vec![flat("MagicDamageCalc1", DType::Magic, 250.0)])
}

#[test]
fn a_mana_unit_fills_its_bar_and_casts() {
    let spec = spec(Resource::Mana, base_kit(30.0), None, HashMap::new());
    let (opening, res) = fight::<Plain>(&spec);
    assert_eq!(opening.mana_max, 30.0);
    // ten mana an attack: the third attack fills the bar
    assert_eq!(res.cast_times.first().copied(), Some(2.0));
    assert!(res.casts >= 2);
}

#[test]
fn a_resource_the_driver_owns_opens_without_a_bar_and_never_casts_by_itself() {
    for resource in [Resource::Ammo, Resource::Rage, Resource::None, Resource::Other] {
        let spec = spec(resource, base_kit(30.0), None, HashMap::new());
        let (opening, res) = fight::<Plain>(&spec);
        assert_eq!(opening.mana_max, 0.0, "{resource:?}");
        assert_eq!(res.casts, 0, "{resource:?}");
        assert_eq!(res.probe.mana, 0.0, "{resource:?}");
        // nothing interrupts the attacks: one a second from t = 0
        assert_eq!(res.attacks, 10, "{resource:?}");
        assert_eq!(res.total, 1000.0, "{resource:?}");
    }
}

#[test]
fn a_time_bar_casts_by_the_clock() {
    // a bar of four at one a second: "every 4 seconds, cast"
    let spec = spec(Resource::Time, base_kit(4.0), None, HashMap::new());
    let (opening, res) = fight::<Plain>(&spec);
    assert_eq!(opening.mana_max, 0.0);
    assert_eq!(res.cast_times, vec![4.0, 8.0]);
    // ten mana an attack went nowhere, and each cast held one attack back
    assert_eq!(res.probe.mana, 0.0);
    assert_eq!(res.attacks, 10);
}

#[test]
fn a_time_bar_fills_at_the_kits_own_rate() {
    let kit = Kit::for_test(stats(4.0), 100.0, 1000.0, &[("ResourcePerSecond", 2.0)], Vec::new());
    let spec = spec(Resource::Time, kit, None, HashMap::new());
    let (_, res) = fight::<Plain>(&spec);
    // every two seconds, the last on the tick that ends the ten-second fight
    assert_eq!(res.cast_times, vec![2.0, 4.0, 6.0, 8.0, 10.0]);
}

#[test]
fn a_time_bar_keeps_running_through_the_cast_window() {
    // a 1.5 s cast window (no attacks, mana locked) does not push the next
    // cast back: the period is the bar's, cast to cast
    let timing = CastTiming { attack_delay: 0.1, attack_recovery: 0.2,
                              cast: Some(CastWindow { busy: 1.5, effect_at: Some(0.5), mana_lock: 0.0 }) };
    let spec = spec(Resource::Time, base_kit(4.0), Some(timing), HashMap::new());
    let (_, res) = fight::<Plain>(&spec);
    assert_eq!(res.cast_times, vec![4.0, 8.0]);
}

/// A bar the driver fills itself: `PerSecond` a second up to the data's bar
/// size (`kit.stats.mana`), then a cast.
#[derive(Clone)]
struct Timed {
    bar: Meter,
    per_second: RowId,
    blast: CalcId,
}

impl Driver for Timed {
    const NAME: &'static str = "Timed";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Timed { bar: Meter::default(), per_second: k.row("PerSecond"), blast: k.calc("MagicDamageCalc1") }
    }

    fn tick(f: &mut Fight<Self>) {
        let (amount, max) = (f.row(f.drv.per_second) * TICK_S, f.kit.stats.mana);
        if f.drv.bar.fill(amount, max) {
            f.request_cast();
        }
    }

    fn cast(f: &mut Fight<Self>) {
        f.hit_ability(f.drv.blast, f.target(), "blast", 1.0);
    }
}

#[test]
fn a_driver_owned_bar_casts_when_the_driver_asks() {
    let spec = spec(Resource::Rage, base_kit(4.0), None, HashMap::new());
    let (opening, res) = fight::<Timed>(&spec);
    assert_eq!(opening.mana_max, 0.0);
    // the four-second bar fills on the ticks at 4 s and 8 s; each cast is
    // the engine's own (the flat quarter-second animation, then the hook)
    assert_eq!(res.cast_times, vec![4.0, 8.0]);
    assert_eq!(res.casts, 2);
    assert_eq!(damage(&res, "blast"), 500.0);
    let lands: Vec<f64> = res.trace.as_ref().unwrap().iter()
        .filter(|e| e.kind == "land").map(|e| e.t).collect();
    assert_eq!(lands, vec![4.25, 8.25]);
    // attack mana never reached the bar the engine does not keep
    assert_eq!(res.probe.mana, 0.0);
}

/// Ammo: every Nth attack asks for a cast, N being the data's bar size.
#[derive(Clone)]
struct Clip {
    shots: Every,
    blast: CalcId,
}

impl Driver for Clip {
    const NAME: &'static str = "Clip";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Clip { shots: Every::default(), blast: k.calc("MagicDamageCalc1") }
    }

    fn attack(f: &mut Fight<Self>, target: usize) {
        f.hit_attack(target, 1.0, "auto");
        let every = f.kit.stats.mana as i64;
        if f.drv.shots.hit(every) {
            f.request_cast();
            assert!(f.cast_requested());
        }
    }

    fn cast(f: &mut Fight<Self>) {
        assert!(!f.cast_requested(), "the request is spent when the cast starts");
        f.hit_ability(f.drv.blast, f.target(), "blast", 1.0);
    }
}

#[test]
fn a_cast_asked_for_during_an_attack_starts_at_that_attack() {
    let spec = spec(Resource::Ammo, base_kit(3.0), None, HashMap::new());
    let (_, res) = fight::<Clip>(&spec);
    // no cast timeline: the third attack lands at 2 s and the cast starts there
    assert_eq!(res.cast_times.first().copied(), Some(2.0));
    assert!(damage(&res, "blast") >= 250.0);
}

#[test]
fn with_a_cast_timeline_it_starts_at_the_attacks_unlock_point() {
    let timing = CastTiming { attack_delay: 0.1, attack_recovery: 0.2,
                              cast: Some(CastWindow { busy: 0.5, effect_at: Some(0.3), mana_lock: 0.0 }) };
    let spec = spec(Resource::Ammo, base_kit(3.0), Some(timing), HashMap::new());
    let (_, res) = fight::<Clip>(&spec);
    // attacks land at 0.1, 1.1 and 2.1 s; the third's recovery ends at 2.3 s,
    // where the cast begins, and the ability takes effect 0.3 s into it
    assert_eq!(res.cast_times.first().copied(), Some(2.1 + 0.2));
    let trace = res.trace.as_ref().unwrap();
    let landed = trace.iter().find(|e| e.kind == "land").unwrap().t;
    assert!((landed - 2.6).abs() < 1e-9, "landed at {landed}");
}

/// Never attacks: mana comes in on a timer the driver keeps, and the cast
/// is all it does.
#[derive(Clone)]
struct Mute {
    blast: CalcId,
}

const MUTE_PULSE: u32 = 1;

impl Driver for Mute {
    const NAME: &'static str = "Mute";

    fn new(k: &Kit, _u: &UnitSpec) -> Self {
        Mute { blast: k.calc("MagicDamageCalc1") }
    }

    fn init(f: &mut Fight<Self>) {
        f.no_attacks = true;
        f.after(3.0, MUTE_PULSE);
    }

    fn attack(_f: &mut Fight<Self>, _target: usize) {
        panic!("a unit that does not attack reached its attack hook");
    }

    fn event(f: &mut Fight<Self>, tag: u32) {
        if tag == MUTE_PULSE {
            f.gain_mana(30.0);
            f.after(3.0, MUTE_PULSE);
        }
    }

    fn cast(f: &mut Fight<Self>) {
        f.hit_ability(f.drv.blast, f.target(), "blast", 1.0);
    }
}

#[test]
fn a_unit_told_not_to_attack_only_casts() {
    let spec = spec(Resource::Mana, base_kit(60.0), None, HashMap::new());
    let (_, res) = fight::<Mute>(&spec);
    assert_eq!(res.attacks, 0);
    assert!(res.trace.as_ref().unwrap().iter().all(|e| e.kind != "attack"));
    // thirty mana at 3 s and at 6 s fill the bar of sixty; nothing else does
    assert_eq!(res.cast_times, vec![6.0]);
    assert_eq!(res.total, 250.0);
    assert_eq!(damage(&res, "blast"), 250.0);
}

/// Reads another unit's kit: a form whose calc scales with ability power
/// and whose base stats replace the unit's own.
#[derive(Clone)]
struct Shifter {
    form: Arc<Kit>,
    bite: CalcId,
}

impl Driver for Shifter {
    const NAME: &'static str = "Shifter";
    const EXTRAS: &'static [&'static str] = &["Test_Form"];

    fn new(_k: &Kit, u: &UnitSpec) -> Self {
        let form = u.kit("Test_Form");
        let bite = form.calc("MagicDamageCalc1");
        Shifter { form, bite }
    }

    fn init(f: &mut Fight<Self>) {
        let (own, form) = (f.kit, Arc::clone(&f.drv.form));
        swap_base_stats(f, own, &form);
    }

    fn cast(f: &mut Fight<Self>) {
        let form = Arc::clone(&f.drv.form);
        hit_from(f, &form, f.drv.bite, f.target(), "bite", 2.0);
    }
}

#[test]
fn a_driver_reads_the_kits_it_declared() {
    let form = Kit::for_test(
        Stats { as_: 0.5, armor: 50.0, mr: 5.0, ..stats(0.0) }, 40.0, 500.0, &[],
        vec![Calc { name: "MagicDamageCalc1".to_string(), dtype: DType::Magic,
                    terms: vec![Term { kind: TermKind::Scaled { coef: 60.0, scaling: Scaling::AbilityPower,
                                                               pre_add: None, post_add: None },
                                       op: Op::Add }] }]);
    let mut extra = HashMap::new();
    extra.insert("Test_Form".to_string(), Arc::new(form));
    let spec = spec(Resource::Mana, base_kit(20.0), None, extra);
    let (opening, res) = fight::<Shifter>(&spec);
    // the form's attack stats and resists, on top of nothing else
    assert_eq!(opening.ad, 40.0);
    assert_eq!(opening.as_, 0.5);
    assert_eq!(opening.armor, 50.0);
    assert_eq!(opening.mr, 5.0);
    // health, mana and range stay the unit's own
    assert_eq!(opening.hp, 1000.0);
    assert_eq!(opening.mana_max, 20.0);
    assert_eq!(opening.range, 4.0);
    // 60 per 100 ability power, at the base 100, twice over, into no resists
    assert!(res.casts >= 1);
    assert_eq!(damage(&res, "bite"), 120.0 * (res.casts as f64));
}

#[test]
#[should_panic(expected = "carries no kit for Test_Form")]
fn asking_for_an_undeclared_kit_fails_loudly() {
    let spec = spec(Resource::Mana, base_kit(20.0), None, HashMap::new());
    fight::<Shifter>(&spec);
}
