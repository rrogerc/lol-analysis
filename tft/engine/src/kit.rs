//! A unit's numbers for one star level and one form, resolved by Python
//! (tft.kit_spec): the stats, every curve row at that star, and the
//! ability's calculations with the star's coefficients, plus the
//! calculation folding itself (tft.calc_value's port).
//!
//! Drivers resolve the rows and calcs they read into ids once, in
//! `Driver::new`, and read them by id in the fight.

use std::collections::HashMap;

use pyo3::prelude::*;
use pyo3::types::PyDict;

use crate::pyget::*;

pub const BASE_AP: f64 = 100.0;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum DType {
    Physical,
    Magic,
    True,
}

impl DType {
    pub fn name(self) -> &'static str {
        match self {
            DType::Physical => "physical",
            DType::Magic => "magic",
            DType::True => "true",
        }
    }

    pub fn parse(s: &str) -> PyResult<DType> {
        Ok(match s {
            "physical" => DType::Physical,
            "magic" => DType::Magic,
            "true" => DType::True,
            _ => return Err(pyo3::exceptions::PyValueError::new_err(format!("damage type {s:?}"))),
        })
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub struct RowId(pub u32);

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub struct CalcId(pub u32);

impl RowId {
    pub const MISSING: RowId = RowId(u32::MAX);
}

impl CalcId {
    pub const MISSING: CalcId = CalcId(u32::MAX);
}

#[derive(Clone, Debug)]
pub enum Scaling {
    /// The coefficient is the damage at the unit's base attack damage for
    /// the star; it scales with the attack damage it has.
    AttackDamage,
    /// Flat per 100 ability power.
    AbilityPower,
    HealthMax,
    Armor,
    MagicResist,
    /// A fraction of the current attack damage.
    BasicAttackDamage,
    /// A runtime stack count.
    Stack,
    /// Another calc of the kit.
    Calc(CalcId),
    /// No scaling: the coefficient itself.
    None,
    /// A scaling the engine does not compute itself (the data's
    /// `AttackSpeed`, `ManaPerAttack`, `Level`, …): the driver hands the
    /// value to `calc_rt` under the scaling's own name, and without one it
    /// reads as 0 (Python warned once).
    Named(String),
    /// A calc reference the kit cannot resolve: an error when evaluated,
    /// as Python's KeyError was.
    MissingCalc,
}

#[derive(Clone, Copy, Debug)]
pub enum Op {
    Add,
    Override,
    Multiply,
    Divide,
    Ignore,
}

#[derive(Clone, Debug)]
pub enum TermKind {
    /// A value the driver supplies at runtime, by key.
    Runtime(String),
    /// A value already resolved at this star.
    Flat(f64),
    /// `coef * (scaling + pre_add) + post_add`.
    Scaled { coef: f64, scaling: Scaling, pre_add: Option<f64>, post_add: Option<f64> },
}

#[derive(Clone, Debug)]
pub struct Term {
    pub kind: TermKind,
    pub op: Op,
}

#[derive(Clone, Debug)]
pub struct Calc {
    pub name: String,
    pub dtype: DType,
    pub terms: Vec<Term>,
}

/// The base stats of the unit in this form (tft.Sheet's `stats`); the
/// star-scaled health and attack damage are the kit's `hp_star` and
/// `base_ad`, computed by Python so the engine never raises a float to a
/// power.
#[derive(Clone, Debug, Default)]
pub struct Stats {
    pub as_: f64,
    pub armor: f64,
    pub mr: f64,
    pub mana: f64,
    pub initial_mana: f64,
    pub range: f64,
    pub crit_chance: f64,
    pub crit_mult: f64,
}

impl Stats {
    pub fn from_py(d: &Bound<'_, PyDict>) -> PyResult<Stats> {
        let _ = getf(d, "hp", 0.0)?;
        let _ = getf(d, "ad", 0.0)?;
        Ok(Stats {
            as_: getf(d, "as", 0.7)?,
            armor: getf(d, "armor", 0.0)?,
            mr: getf(d, "mr", 0.0)?,
            mana: getf(d, "mana", 0.0)?,
            initial_mana: getf(d, "initialMana", 0.0)?,
            range: getf(d, "range", 1.0)?,
            crit_chance: getf(d, "critChance", 0.25)?,
            crit_mult: getf(d, "critMult", 1.4)?,
        })
    }
}

/// Values a driver hands to `calc` for runtime terms and the Stack scaling.
#[derive(Clone, Copy, Debug, Default)]
pub struct Runtime<'a> {
    pub values: &'a [(&'a str, f64)],
}

impl<'a> Runtime<'a> {
    pub const NONE: Runtime<'static> = Runtime { values: &[] };

    fn get(&self, key: &str) -> Option<f64> {
        self.values.iter().find(|(k, _)| *k == key).map(|(_, v)| *v)
    }
}

#[derive(Clone, Debug)]
pub struct Kit {
    pub unit_name: String,
    pub stats: Stats,
    /// Base attack damage at this star (and form): what an AttackDamage
    /// coefficient is the damage at.
    pub base_ad: f64,
    /// Base health at this star, before items.
    pub hp_star: f64,
    /// Verified gameplay damage periods, separate from numerical integration.
    pub dot_crit_periods: HashMap<String, f64>,
    rows: Vec<f64>,
    row_names: HashMap<String, u32>,
    calcs: Vec<Calc>,
    calc_names: HashMap<String, u32>,
}

impl Kit {
    pub fn from_py(d: &Bound<'_, PyDict>, unit_name: &str) -> PyResult<Kit> {
        let stats = Stats::from_py(&reqd(d, "stats")?)?;
        let base_ad = reqf(d, "baseAd")?;
        let hp_star = reqf(d, "hpStar")?;
        let mut dot_crit_periods = HashMap::new();
        if let Some(periods) = get(d, "dotCritPeriods")? {
            for (name, period) in dict_of(&periods)?.iter() {
                let name: String = name.extract()?;
                let period: f64 = period.extract()?;
                if !period.is_finite() || period <= 0.0 {
                    return Err(pyo3::exceptions::PyValueError::new_err(
                        format!("{unit_name} {name}: periodic crit interval must be positive and finite")));
                }
                dot_crit_periods.insert(name, period);
            }
        }
        let mut rows = Vec::new();
        let mut row_names = HashMap::new();
        for (k, v) in reqd(d, "rows")?.iter() {
            let name: String = k.extract()?;
            row_names.insert(name, rows.len() as u32);
            rows.push(v.extract::<f64>()?);
        }
        // calcs may reference each other: name them first, then read terms
        let calcs_d = reqd(d, "calcs")?;
        let mut names: Vec<String> = Vec::new();
        let mut calc_names = HashMap::new();
        for (k, _) in calcs_d.iter() {
            let name: String = k.extract()?;
            calc_names.insert(name.clone(), names.len() as u32);
            names.push(name);
        }
        let mut calcs = Vec::new();
        for name in &names {
            let cd = reqd(&calcs_d, name)?;
            let dtype = DType::parse(&reqs(&cd, "dtype")?)?;
            let mut terms = Vec::new();
            for t in getlist(&cd, "terms")? {
                let t = dict_of(&t)?;
                let op = match gets(&t, "op", "")?.as_str() {
                    "add" => Op::Add,
                    "override" => Op::Override,
                    "multiply" => Op::Multiply,
                    "divide" => Op::Divide,
                    _ => Op::Ignore,
                };
                let kind = match gets(&t, "type", "scaled")?.as_str() {
                    "runtime" => TermKind::Runtime(gets(&t, "row", "runtime")?),
                    "flat" => TermKind::Flat(reqf(&t, "value")?),
                    _ => {
                        let scaling = match get(&t, "scaling")? {
                            None => Scaling::None,
                            Some(s) => {
                                let s: String = s.extract()?;
                                match s.as_str() {
                                    "AttackDamage" => Scaling::AttackDamage,
                                    "AbilityPower" => Scaling::AbilityPower,
                                    "HealthMax" => Scaling::HealthMax,
                                    "Armor" => Scaling::Armor,
                                    "MagicResist" => Scaling::MagicResist,
                                    "BasicAttackDamage" => Scaling::BasicAttackDamage,
                                    "Stack" => Scaling::Stack,
                                    other => {
                                        let is_calc = ["Calc1", "Calc2", "Calc3", "Calc4"]
                                            .iter().any(|suf| other.ends_with(suf));
                                        if is_calc {
                                            match calc_names.get(other) {
                                                Some(&i) => Scaling::Calc(CalcId(i)),
                                                None => Scaling::MissingCalc,
                                            }
                                        } else {
                                            Scaling::Named(other.to_string())
                                        }
                                    }
                                }
                            }
                        };
                        let pre_add = match get(&t, "preAdd")? {
                            Some(v) => Some(v.extract::<f64>()?),
                            None => None,
                        };
                        let post_add = match get(&t, "postAdd")? {
                            Some(v) => Some(v.extract::<f64>()?),
                            None => None,
                        };
                        TermKind::Scaled { coef: reqf(&t, "coef")?, scaling, pre_add, post_add }
                    }
                };
                terms.push(Term { kind, op });
            }
            calcs.push(Calc { name: name.clone(), dtype, terms });
        }
        Ok(Kit { unit_name: unit_name.to_string(), stats, base_ad, hp_star, dot_crit_periods, rows, row_names,
                 calcs, calc_names })
    }

    /// A kit built by hand, for the engine's own tests (Python builds every
    /// real one): the stats, the star's attack damage and health, rows by
    /// name and whole calcs.
    #[cfg(test)]
    pub fn for_test(stats: Stats, base_ad: f64, hp_star: f64, rows: &[(&str, f64)],
                    calcs: Vec<Calc>) -> Kit {
        let mut row_names = HashMap::new();
        let mut values = Vec::new();
        for (name, value) in rows {
            row_names.insert(name.to_string(), values.len() as u32);
            values.push(*value);
        }
        let mut calc_names = HashMap::new();
        for (index, calc) in calcs.iter().enumerate() {
            calc_names.insert(calc.name.clone(), index as u32);
        }
        Kit { unit_name: "test".to_string(), stats, base_ad, hp_star,
              dot_crit_periods: HashMap::new(), rows: values, row_names, calcs, calc_names }
    }

    /// The id of a curve row, `RowId::MISSING` when the kit has none by
    /// that name (reading it in the fight is an error, as in Python).
    pub fn row(&self, name: &str) -> RowId {
        match self.row_names.get(name) {
            Some(&i) => RowId(i),
            None => RowId::MISSING,
        }
    }

    pub fn calc(&self, name: &str) -> CalcId {
        let short = name.strip_prefix("TFTCalculationAttributes.").unwrap_or(name);
        match self.calc_names.get(short) {
            Some(&i) => CalcId(i),
            None => CalcId::MISSING,
        }
    }

    #[inline]
    pub fn row_value(&self, id: RowId) -> f64 {
        match self.rows.get(id.0 as usize) {
            Some(v) => *v,
            None => panic!("{}: a driver read a curve row the kit does not have", self.unit_name),
        }
    }

    pub fn calc_dtype(&self, id: CalcId) -> DType {
        self.calc_ref(id).dtype
    }

    fn calc_ref(&self, id: CalcId) -> &Calc {
        match self.calcs.get(id.0 as usize) {
            Some(c) => c,
            None => panic!("{}: a driver read a calc the kit does not have", self.unit_name),
        }
    }

    /// tft.calc_value: fold a calculation at the given stats.
    pub fn calc_value(&self, id: CalcId, ad: f64, ap: f64, max_hp: f64, armor: f64, mr: f64,
                      base_ad: f64, runtime: Runtime<'_>) -> f64 {
        let calc = self.calc_ref(id);
        let mut acc = 0.0;
        for term in &calc.terms {
            let v = match &term.kind {
                TermKind::Runtime(key) => match runtime.get(key) {
                    Some(v) => v,
                    None => runtime.get("runtime").unwrap_or(0.0),
                },
                TermKind::Flat(v) => *v,
                TermKind::Scaled { coef, scaling, pre_add, post_add } => {
                    let mut x = match scaling {
                        Scaling::AttackDamage => if base_ad != 0.0 { ad / base_ad } else { 1.0 },
                        Scaling::AbilityPower => ap / 100.0,
                        Scaling::HealthMax => max_hp,
                        Scaling::Armor => armor,
                        Scaling::MagicResist => mr,
                        Scaling::BasicAttackDamage => ad,
                        Scaling::Stack => runtime.get("Stack").unwrap_or(0.0),
                        Scaling::Calc(other) => self.calc_value(*other, ad, ap, max_hp, armor, mr,
                                                                base_ad, runtime),
                        Scaling::None => 1.0,
                        Scaling::Named(name) => runtime.get(name).unwrap_or(0.0),
                        Scaling::MissingCalc => panic!("{}: {} scales with a calc the kit does not have",
                                                       self.unit_name, calc.name),
                    };
                    if let Some(p) = pre_add {
                        x += p;
                    }
                    match post_add {
                        Some(p) => coef * x + p,
                        None => coef * x,
                    }
                }
            };
            match term.op {
                Op::Add => acc += v,
                Op::Override => acc = v,
                Op::Multiply => acc *= v,
                Op::Divide => acc = if v != 0.0 { acc / v } else { 0.0 },
                Op::Ignore => {}
            }
        }
        acc
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn scaled(coef: f64, scaling: Scaling, pre_add: Option<f64>, post_add: Option<f64>, op: Op) -> Term {
        Term { kind: TermKind::Scaled { coef, scaling, pre_add, post_add }, op }
    }

    fn kit(calcs: Vec<Calc>) -> Kit {
        Kit::for_test(Stats::default(), 50.0, 1000.0, &[("Duration", 3.0)], calcs)
    }

    fn fold(kit: &Kit, name: &str, runtime: Runtime<'_>) -> f64 {
        // 75 attack damage on a base of 50, 150 ability power, 2000 health
        kit.calc_value(kit.calc(name), 75.0, 150.0, 2000.0, 40.0, 30.0, 50.0, runtime)
    }

    #[test]
    fn the_engines_own_scalings() {
        let k = kit(vec![
            Calc { name: "PhysicalDamageCalc1".into(), dtype: DType::Physical,
                   terms: vec![scaled(200.0, Scaling::AttackDamage, None, None, Op::Add),
                               scaled(40.0, Scaling::AbilityPower, None, None, Op::Add)] },
            Calc { name: "HealthCalc1".into(), dtype: DType::Magic,
                   terms: vec![scaled(0.1, Scaling::HealthMax, None, None, Op::Add),
                               scaled(2.0, Scaling::Armor, None, None, Op::Add),
                               scaled(1.0, Scaling::MagicResist, None, None, Op::Add)] },
        ]);
        // 200 at base attack damage is 300 at 1.5 times it; 40 per 100 ability power
        assert_eq!(fold(&k, "PhysicalDamageCalc1", Runtime::NONE), 300.0 + 60.0);
        assert_eq!(fold(&k, "TFTCalculationAttributes.PhysicalDamageCalc1", Runtime::NONE), 360.0);
        assert_eq!(fold(&k, "HealthCalc1", Runtime::NONE), 200.0 + 80.0 + 30.0);
        assert_eq!(k.calc("NoSuchCalc"), CalcId::MISSING);
        assert_eq!(k.row("NoSuchRow"), RowId::MISSING);
        assert_eq!(k.row_value(k.row("Duration")), 3.0);
    }

    #[test]
    fn a_scaling_the_engine_does_not_compute_comes_from_the_driver() {
        let k = kit(vec![Calc { name: "GenericCalc1".into(), dtype: DType::Magic,
                                terms: vec![scaled(2.0, Scaling::Named("AttackSpeed".into()), None, None, Op::Add)] }]);
        assert_eq!(fold(&k, "GenericCalc1", Runtime::NONE), 0.0);
        assert_eq!(fold(&k, "GenericCalc1", Runtime { values: &[("AttackSpeed", 1.25)] }), 2.5);
    }

    #[test]
    fn pre_add_goes_inside_the_coefficient_and_post_add_outside() {
        let k = kit(vec![
            // 0.3 a stack, plus one: a multiplier that starts at 1
            Calc { name: "GenericCalc1".into(), dtype: DType::Magic,
                   terms: vec![scaled(0.3, Scaling::Stack, None, Some(1.0), Op::Add)] },
            // (ability power / 100 - 1) * 4: only the bonus counts
            Calc { name: "GenericCalc2".into(), dtype: DType::Magic,
                   terms: vec![scaled(4.0, Scaling::AbilityPower, Some(-1.0), None, Op::Add)] },
            Calc { name: "MagicDamageCalc1".into(), dtype: DType::Magic,
                   terms: vec![Term { kind: TermKind::Flat(100.0), op: Op::Add },
                               scaled(1.0, Scaling::Calc(CalcId(0)), None, None, Op::Multiply)] },
        ]);
        assert_eq!(fold(&k, "GenericCalc1", Runtime::NONE), 1.0);
        assert_eq!(fold(&k, "GenericCalc1", Runtime { values: &[("Stack", 2.0)] }), 0.3 * 2.0 + 1.0);
        assert_eq!(fold(&k, "GenericCalc2", Runtime::NONE), 2.0);
        // a calc scaling with another calc sees the same runtime values
        assert_eq!(fold(&k, "MagicDamageCalc1", Runtime { values: &[("Stack", 2.0)] }), 100.0 * 1.6);
    }

    #[test]
    fn a_runtime_term_reads_its_own_key_then_the_generic_one() {
        let k = kit(vec![Calc { name: "GenericCalc1".into(), dtype: DType::Magic,
                                terms: vec![Term { kind: TermKind::Runtime("runtime".into()), op: Op::Add }] }]);
        assert_eq!(fold(&k, "GenericCalc1", Runtime::NONE), 0.0);
        assert_eq!(fold(&k, "GenericCalc1", Runtime { values: &[("runtime", 7.0)] }), 7.0);
    }
}
