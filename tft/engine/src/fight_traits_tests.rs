//! Set 19's trait mechanics that face the drivers: Captivate (what a
//! Classical champion's ability applies and the Classical trait reads), the
//! cell's trait state (`trait_level`, `trait_column`, `trait_upgrade`), and
//! the timed trait grants. Drivers that exist only here, on specs built by
//! hand; tft/tests/test_s19_traits.py covers the trait specs Python builds.

use std::collections::HashMap;

use crate::driver::{Driver, Plain};
use crate::enumerate::{run_fight, Drivers};
use crate::fight::{Fight, FightResult, Opening};
use crate::fx::{RoleFx, TraitFx, TraitPulse};
use crate::kit::{Kit, Stats};
use crate::spec::{CellSpec, DummySpec, EnemyDebuffs, Kind, Objective, Resource, TargetDebuffs, UnitSpec};

/// 100 attack damage once a second, no crit, a bar of 30, 1000 health.
fn kit() -> Kit {
    Kit::for_test(Stats { as_: 1.0, armor: 20.0, mr: 20.0, mana: 30.0, initial_mana: 0.0, range: 4.0,
                          crit_chance: 0.0, crit_mult: 1.4 }, 100.0, 1000.0, &[], Vec::new())
}

/// A target with no resists; `ad` > 0 makes it attack once a second from 0.5 s.
fn dummy(hp: f64, ad: f64) -> DummySpec {
    DummySpec { hp, armor: 0.0, mr: 0.0, is_tank: true, nearby: true, position: None,
                ad, as_: if ad > 0.0 { 1.0 } else { 0.0 }, ability: 0.0, phys_share: 1.0, mana_max: 0.0,
                mana_start: 0.0, mana_per_attack: 0.0, mana_from_damage: false,
                attack_start: if ad > 0.0 { Some(0.5) } else { None },
                cast_interval: 0.0, cast_start: None, streams: 1 }
}

fn spec(dummies: Vec<DummySpec>, traits: Vec<TraitFx>, pressure: bool, immortal: bool) -> CellSpec {
    CellSpec {
        unit: UnitSpec { api: "Test_Unit".to_string(), name: "Test".to_string(), kind: Kind::Marksman,
                         attack: true, objective: Objective::Carry, range: 4.0, cast_time: None,
                         timing: None, timing_ad: None, timing_ap: None, has_forms: false,
                         resource: Resource::Mana, extras: HashMap::new(), extra_kits: HashMap::new() },
        star: 1, kit_base: kit(), kit_ad: None, kit_ap: None, clump: true, duration: 10.0,
        melee_reposition_seconds: 0.0, pressure, auto_pressure: false,
        enemy_debuffs: EnemyDebuffs::default(), target_debuffs: TargetDebuffs::default(),
        immortal, dummies, crit_ev: 1.0, role: RoleFx::default(),
        traits, pool: Vec::new(), items: Vec::new(), driver: String::new(),
    }
}

fn fight<D: Driver>(spec: &CellSpec) -> (Opening, FightResult) {
    run_fight::<D>(spec, &Drivers::<D>::new(spec), &[], true)
}

fn classical() -> TraitFx {
    TraitFx { api: "DA_Virtuosos19".to_string(), name: "Classical".to_string(),
              captivate: Some((0.1, 0.01, 6.0, 0.1)), ..TraitFx::default() }
}

fn damage(res: &FightResult, src: &str) -> f64 {
    res.breakdown.iter().filter(|(s, _)| *s == src).map(|(_, v)| *v).sum()
}

fn events(res: &FightResult, kind: &str, src: &str) -> Vec<(f64, f64)> {
    res.trace.as_ref().unwrap().iter().filter(|e| e.kind == kind && e.src == src)
        .map(|e| (e.t, e.amount)).collect()
}

/// Captivates every enemy for the whole fight at combat start.
#[derive(Clone)]
struct Captivator;

impl Driver for Captivator {
    const NAME: &'static str = "Captivator";

    fn new(_k: &Kit, _u: &UnitSpec) -> Self {
        Captivator
    }

    fn init(f: &mut Fight<Self>) {
        let all = f.alive();
        f.captivate(&all, 100.0);
        assert!(f.captivated(0));
        assert_eq!(f.captivated_count(), all.len());
    }
}

#[test]
fn captivated_enemies_deal_less_with_classical_and_nothing_changes_without_it() {
    let board = || vec![dummy(1e6, 100.0)];
    let (_, plain) = fight::<Captivator>(&spec(board(), Vec::new(), true, true));
    let (_, classical) = fight::<Captivator>(&spec(board(), vec![classical()], true, true));
    // 100 a hit at 20 armor is 100 / 1.2; Captivated, 10% less of it
    let hits = events(&plain, "take", "physical");
    assert_eq!(hits.len(), 10);
    for ((_, before), (_, after)) in hits.iter().zip(events(&classical, "take", "physical")) {
        assert!((before - 100.0 / 1.2).abs() < 1e-9);
        assert!((after - 0.9 * before).abs() < 1e-9);
    }
}

#[test]
fn classical_damage_amp_grows_per_period_of_captivation() {
    let (_, res) = fight::<Captivator>(&spec(vec![dummy(1e6, 0.0)], vec![classical()], false, true));
    // one enemy Captivated from 0: six seconds of it by the tick at 6.0, 1% amp
    assert_eq!(events(&res, "trait amp", "captivate"), vec![(6.0, 0.01)]);
    // attacks at 0..9: six at 100, the four from 6.0 on (after that tick) at 101
    assert!((res.total - (600.0 + 4.0 * 101.0)).abs() < 1e-9);
}

#[test]
fn a_captivated_enemy_throws_roses_on_death() {
    // the dummy hits for 200 at 0.5 and 1.5 (333.33 after armor); it dies to
    // the third attack at 2.0 while Captivated: heal 10% of 1000
    let mut board = vec![dummy(300.0, 200.0)];
    board.push(dummy(1e6, 0.0));
    let (_, res) = fight::<Captivator>(&spec(board, vec![classical()], true, false));
    assert_eq!(events(&res, "heal", "roses"), vec![(2.0, 100.0)]);
}

/// Doubles its damage when the cell says its "EDM Upgrade" applies.
#[derive(Clone)]
struct Upgraded;

impl Driver for Upgraded {
    const NAME: &'static str = "Upgraded";

    fn new(_k: &Kit, _u: &UnitSpec) -> Self {
        Upgraded
    }

    fn init(f: &mut Fight<Self>) {
        if f.trait_upgrade("DA_EDM19") {
            assert_eq!(f.trait_level("DA_EDM19"), Some(2.0));
            assert_eq!(f.trait_column("DA_EDM19"), Some(1));
            f.amp_extra = 1.0;
        } else {
            assert_eq!(f.trait_column("DA_EDM19"), None);
        }
        assert_eq!(f.trait_level("DA_Heartsteel19"), None);
        assert!(!f.trait_upgrade("DA_Heartsteel19"));
    }
}

#[test]
fn a_driver_reads_the_cells_traits() {
    let edm = TraitFx { api: "DA_EDM19".to_string(), name: "EDM".to_string(), level: 2.0, column: 1.0,
                        ability_upgrade: true, ..TraitFx::default() };
    let (_, without) = fight::<Upgraded>(&spec(vec![dummy(1e6, 0.0)], Vec::new(), false, true));
    let (_, with) = fight::<Upgraded>(&spec(vec![dummy(1e6, 0.0)], vec![edm], false, true));
    assert_eq!(without.total, 1000.0);
    assert_eq!(with.total, 2000.0);
}

#[test]
fn a_trait_pulse_grants_at_its_times() {
    let pulse = TraitPulse { after: 0.0, interval: 8.0, count: 2.0, shield_pct: 0.1, shield_duration: 8.0,
                             decaying_as: (0.45, 8.0), stun_all: 0.8, max_hp_dot: (0.1, 8.0),
                             mana_cost: 0.1, ..TraitPulse::default() };
    let kda = TraitFx { api: "DA_KDA19".to_string(), name: "K/DA".to_string(), pulses: vec![pulse],
                        ..TraitFx::default() };
    let (opening, res) = fight::<Plain>(&spec(vec![dummy(1e6, 0.0)], vec![kda], false, true));
    // combat start and 8 s later, twice in all. The start's grant is made
    // while the fight is built, before the trace begins: the opening bar,
    // the stun time and the damage below show it.
    let pulses: Vec<f64> = events(&res, "trait pulse", "trait pulse").iter().map(|e| e.0).collect();
    assert_eq!(pulses, vec![8.0]);
    let shields = events(&res, "shield", "trait shield");
    assert_eq!(shields.len(), 1);
    assert!((shields[0].1 - 100.0).abs() < 1e-9);
    // the bar of 30 costs 10% of it less at the start, 10% more less at 8 s
    // (the opening reports the bar as it stands after the fight)
    assert!((opening.mana_max - 24.0).abs() < 1e-9);
    assert!((res.cc_time - 1.6).abs() < 1e-12);
    // 10% of a million over 8 s, twice: all of the first, 2 s of the second
    assert!((damage(&res, "trait damage") - (100_000.0 + 25_000.0)).abs() < 1e-6);
    // the second attack comes at 45% more attack speed
    let attacks: Vec<f64> = res.trace.as_ref().unwrap().iter().filter(|e| e.kind == "attack")
        .map(|e| e.t).collect();
    assert_eq!(attacks[1], 1.0 / 1.45);
}

#[test]
fn a_trait_executes_only_its_first_few() {
    let pentakill = TraitFx { api: "DA_Pentakill19".to_string(), name: "Pentakill".to_string(),
                              trait_execute: Some((0.5, 1.0)), ..TraitFx::default() };
    let board = vec![dummy(300.0, 0.0), dummy(300.0, 0.0)];
    let (_, res) = fight::<Plain>(&spec(board, vec![pentakill], false, false));
    // the first falls to 100 of 300 at t = 1 (its second attack) and is
    // executed; the second goes the whole way: 1.0, 2.0, 3.0
    assert_eq!(damage(&res, "trait execute"), 100.0);
    assert_eq!(res.kill_time, Some(4.0));
}

#[test]
fn ricochets_and_bonus_damage_are_shares_of_each_hit() {
    let trickshot = TraitFx { api: "DA_Trickshot19".to_string(), name: "Trickshot".to_string(),
                              ricochet: Some((2.0, 0.25)), ..TraitFx::default() };
    let true_damage = TraitFx { api: "DA_TrueDamage19".to_string(), name: "True Damage".to_string(),
                                bonus_damage: vec![(0.18, crate::kit::DType::True, "true damage")],
                                ..TraitFx::default() };
    let board = || vec![dummy(1e6, 0.0), dummy(1e6, 0.0), dummy(1e6, 0.0)];
    let (_, res) = fight::<Plain>(&spec(board(), vec![trickshot, true_damage], false, true));
    // ten attacks of 100; each bounces for 25 and then 6.25; every one of
    // those three hits brings 18% of itself as true damage
    assert_eq!(damage(&res, "auto"), 1000.0);
    assert_eq!(damage(&res, "ricochet"), 10.0 * (25.0 + 6.25));
    assert!((damage(&res, "true damage") - 0.18 * (1000.0 + 312.5)).abs() < 1e-9);
}
