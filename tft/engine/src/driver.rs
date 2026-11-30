//! The driver: a unit's ability shape, plugged into the fight through
//! these hooks (the port of tft.Driver). A driver is a plain struct of its
//! own state, built once per kit from the rows and calcs it reads
//! (`new`), cloned for every fight; the hooks are associated functions
//! that get the whole fight, with the driver's state at `f.drv`.
//!
//! Hooks: `init` at the start, `cast_time`, `attack` (default: a plain
//! attack on the target), `cast` (when the ability lands: after the
//! animation unless `LANDS_AT_START`), `tick` every 0.25 s, `hit` after
//! the unit takes damage, `kill` when a dummy dies to the unit, `died`
//! when the unit falls, `event` for anything queued with `f.after`.
//!
//! The fight opens the cast's window (no attacks, no mana) before calling
//! `cast_started` and `cast`, and never overrules `f.casting_until` or
//! `f.lock_until` after a driver has written them; `fight.rs`'s module doc
//! has the rule and the convention for an effect-long lock.

use crate::fight::Fight;
use crate::kit::Kit;
use crate::spec::UnitSpec;

pub trait Driver: Clone + Sized + Send {
    /// The Python driver class's name, as the cell payload reports it and
    /// `with_driver!` dispatches on it.
    const NAME: &'static str;
    /// A channel whose driver spreads its effect over the cast itself
    /// (through `tick` and `f.after`): `cast` runs when the cast starts.
    const LANDS_AT_START: bool = false;
    /// The other kits this driver reads: a summon, a transformed form, a
    /// variant ability. Each entry is a unit api name of the set (shop unit
    /// or not) or the key of an `extraAbilities` entry; tft.cell_spec
    /// resolves them at the fight's star and `UnitSpec::kit` hands them out.
    /// A key the snapshot does not have is an error when the spec is built.
    const EXTRAS: &'static [&'static str] = &[];
    /// What the opening sheet reports for crit, crit multiplier, precision,
    /// omnivamp, form and the mana bar (`manaStart`, `manaMax`). True: their
    /// values right after `init`, like the rest of the sheet, so a form or
    /// a bar the fight changes later (Elise's Spider bar, Nidalee's Cougar
    /// bar, Mordekaiser's ultimate omnivamp) is not shown as an opening
    /// stat. False: their values after the whole fight, Set 18's behavior,
    /// which its golden fixtures pin (`enumerate::run_fight_raw`). The
    /// default is the registry's: true for every driver `set19_drivers!`
    /// lists, false for every other, so no slice file sets it.
    const OPENING_AT_START: bool = crate::drivers::set19::registered(Self::NAME);

    fn new(kit: &Kit, unit: &UnitSpec) -> Self;

    fn init(_f: &mut Fight<Self>) {}

    fn cast_time(f: &Fight<Self>) -> f64 {
        f.default_cast_time()
    }

    /// Effects explicitly active during the already-modeled cast window.
    /// This does not add a second animation or move the landing callback.
    /// `lands` is how long from now the ability takes effect — the cast
    /// window's `effectAt` where the unit has a timeline, the driver's own
    /// channel where it declares one, the bin's cast time otherwise.
    fn cast_started(_f: &mut Fight<Self>, _lands: f64) {}

    fn attack(f: &mut Fight<Self>, target: usize) {
        f.hit_attack(target, 1.0, "auto");
    }

    fn cast(_f: &mut Fight<Self>) {}

    fn tick(_f: &mut Fight<Self>) {}

    fn hit(_f: &mut Fight<Self>, _attacker: Option<usize>, _damage: f64) {}

    fn kill(_f: &mut Fight<Self>, _target: usize) {}

    /// A moving melee actor reaches its new focus after its old focus dies.
    /// This is separate from kill credit: an off-target kill is not a move.
    /// Stationary workloads retain their existing kill callbacks.
    fn target_changed(_f: &mut Fight<Self>, _old_target: usize, _new_target: usize) {}

    fn died(_f: &mut Fight<Self>) {}

    fn event(_f: &mut Fight<Self>, _tag: u32) {}
}

/// tft.Driver itself: attacks are plain, the cast does nothing.
#[derive(Clone, Debug, Default)]
pub struct Plain;

impl Driver for Plain {
    const NAME: &'static str = "Driver";

    fn new(_kit: &Kit, _unit: &UnitSpec) -> Self {
        Plain
    }
}
