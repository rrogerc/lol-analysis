//! Unit drivers: the shape of each ability (how many targets, over how
//! long, what repeats), with every number read from the unit's own
//! calculations and curve rows. See `crate::driver::Driver` for the hooks,
//! `crate::fight` for the helpers a driver calls and
//! tft/engine/driver-guide.md for the whole picture.
//!
//! Set 18's drivers are the files of this directory (the port of
//! tft_kits.py, one file per slice); Set 19's are in `set19/`, one file per
//! slice of champions.
//!
//! The registry is one list per set, `unit api name => driver type`:
//! `set18_drivers!` below and `set19_drivers!` in set19/mod.rs. Everything
//! else is generated from the two: `DRIVERS` (api name → driver name, what
//! Python reads), `NAMES`, `SETS`, `EXTRAS`, and the dispatch of
//! `with_driver!`, which turns a driver's name into its type for a generic
//! body. A driver's name is its `Driver::NAME`, and the tests hold that to
//! the struct's own name.

pub mod a;
pub mod carries;
pub mod fighters;
pub mod frontline;
pub mod frontline2;
pub mod helpers;
pub mod late;
pub mod set19;

pub use crate::driver::Plain;
pub use a::*;
pub use carries::*;
pub use fighters::*;
pub use frontline::*;
pub use frontline2::*;
pub use late::*;
pub use set19::{c1a::*, c1b::*, c2a::*, c2b::*, c3a::*, c3b::*, c4a::*, c4b::*, c4c::*, c5a::*,
                c5b::*, c7::*};

/// Set 18: unit api name => driver type, in tft_kits.DRIVERS order.
///
/// A registry macro takes the name of the macro to hand the lists to, then
/// whatever that macro wants passed along, and appends its own set's block.
#[macro_export]
macro_rules! set18_drivers {
    ($next:ident $($rest:tt)*) => {
        $crate::$next! { $($rest)*
            18 {
                "TFT18_Ahri" => Ahri, "TFT18_Akali" => Akali, "TFT18_Alistar" => Alistar,
                "TFT18_Alune" => Alune, "TFT18_Amumu" => Amumu, "TFT18_Aphelios" => Aphelios,
                "TFT18_Ashe" => Ashe, "TFT18_Azir" => Azir, "TFT18_Brambleback" => Brambleback,
                "TFT18_Caitlyn" => Caitlyn, "TFT18_Camille" => Camille,
                "TFT18_Cassiopeia" => Cassiopeia, "TFT18_Cinderling" => Cinderling,
                "TFT18_Diana" => Diana, "TFT18_Draven" => Draven,
                "TFT18_ElderDragon" => ElderDragon, "TFT18_Elise" => Elise,
                "TFT18_Ezreal" => Ezreal, "TFT18_Fiddlesticks" => Fiddlesticks,
                "TFT18_Gnar" => Gnar, "TFT18_Gromp" => Gromp, "TFT18_Hecarim" => Hecarim,
                "TFT18_Ivern" => Ivern, "TFT18_Karma" => Karma, "TFT18_Kayle" => Kayle,
                "TFT18_Kennen" => Kennen, "TFT18_KhaZix" => KhaZix, "TFT18_Kobuko" => Kobuko,
                "TFT18_KogMaw" => KogMaw, "TFT18_Krug" => Krug, "TFT18_LeBlanc" => LeBlanc,
                "TFT18_Leona" => Leona, "TFT18_Lillia" => Lillia, "TFT18_Lux_Base" => Lux,
                "TFT18_Malphite" => Malphite, "TFT18_MamaBeak" => MamaBeak,
                "TFT18_Maokai" => Maokai, "TFT18_MasterYi" => MasterYi, "TFT18_Morgana" => Morgana,
                "TFT18_Murkwolf" => Murkwolf, "TFT18_Nidalee" => Nidalee, "TFT18_Ornn" => Ornn,
                "TFT18_Pebbles" => Pebbles, "TFT18_Rakan" => Rakan, "TFT18_Rammus" => Rammus,
                "TFT18_RekSai" => RekSai, "TFT18_Rengar" => Rengar,
                "TFT18_Scuttlecrab" => Scuttlecrab, "TFT18_Sejuani" => Sejuani,
                "TFT18_Sentinel" => Sentinel, "TFT18_Sett" => Sett, "TFT18_Shen" => Shen,
                "TFT18_Sivir" => Sivir, "TFT18_Soraka" => Soraka, "TFT18_Taric" => Taric,
                "TFT18_Teemo" => Teemo, "TFT18_Tristana" => Tristana, "TFT18_Varus" => Varus,
                "TFT18_Veigar" => Veigar, "TFT18_Vi" => Vi, "TFT18_Warwick" => Warwick,
                "TFT18_Xayah" => Xayah, "TFT18_Yorick" => Yorick, "TFT18_Yunara" => Yunara,
                "TFT18_Zyra" => Zyra,
            }
        }
    };
}

/// Both sets' lists, handed to `$cb!` as
/// `[args] 18 { "api" => Type, ... } 19 { "api" => Type, ... }`.
#[macro_export]
macro_rules! registry {
    ($cb:ident $($args:tt)*) => {
        $crate::set18_drivers! { set19_drivers $cb [$($args)*] }
    };
}

#[doc(hidden)]
#[macro_export]
macro_rules! __driver_pairs {
    ([] $( $set:literal { $( $api:literal => $t:ident ),* $(,)? } )*) => {
        &[ $( $( ($api, <$crate::drivers::$t as $crate::driver::Driver>::NAME), )* )* ]
    };
}

#[doc(hidden)]
#[macro_export]
macro_rules! __driver_sets {
    ([] $( $set:literal { $( $api:literal => $t:ident ),* $(,)? } )*) => {
        &[ $( ($set, &[ $( ($api, <$crate::drivers::$t as $crate::driver::Driver>::NAME), )* ]), )* ]
    };
}

#[doc(hidden)]
#[macro_export]
macro_rules! __driver_names {
    ([] $( $set:literal { $( $api:literal => $t:ident ),* $(,)? } )*) => {
        &[ <$crate::drivers::Plain as $crate::driver::Driver>::NAME,
           $( $( <$crate::drivers::$t as $crate::driver::Driver>::NAME, )* )* ]
    };
}

#[doc(hidden)]
#[macro_export]
macro_rules! __driver_extras {
    ([] $( $set:literal { $( $api:literal => $t:ident ),* $(,)? } )*) => {
        &[ $( $( (<$crate::drivers::$t as $crate::driver::Driver>::NAME,
                  <$crate::drivers::$t as $crate::driver::Driver>::EXTRAS), )* )* ]
    };
}

#[doc(hidden)]
#[macro_export]
macro_rules! __driver_dispatch {
    ([$arm:ident ($name:expr)] $( $set:literal { $( $api:literal => $t:ident ),* $(,)? } )*) => {{
        let wanted: &str = $name;
        if wanted == <$crate::drivers::Plain as $crate::driver::Driver>::NAME {
            $arm!($crate::drivers::Plain)
        }
        $( $( else if wanted == <$crate::drivers::$t as $crate::driver::Driver>::NAME {
            $arm!($crate::drivers::$t)
        } )* )*
        else {
            Err(pyo3::exceptions::PyValueError::new_err(format!("no driver named {wanted:?}")))
        }
    }};
}

/// Unit api name → driver name, Set 18 first, each set in its list's order.
pub const DRIVERS: &[(&str, &str)] = registry!(__driver_pairs);

/// The same pairs by set number.
pub const SETS: &[(i64, &[(&str, &str)])] = registry!(__driver_sets);

/// Every driver name the crate can dispatch, for the module's listing.
pub const NAMES: &[&str] = registry!(__driver_names);

/// Driver name → the other kits it reads (`Driver::EXTRAS`).
pub const EXTRAS: &[(&str, &[&str])] = registry!(__driver_extras);

/// Run `$body` with `$D` bound to the driver type named by `$name`
/// (`"Driver"` is the plain base driver: attacks only). `$body` must
/// evaluate to a `PyResult<_>`; an unknown name is a ValueError.
#[macro_export]
macro_rules! with_driver {
    ($name:expr, $D:ident, $body:block) => {{
        macro_rules! arm { ($t:ty) => {{ type $D = $t; $body }} }
        $crate::registry!(__driver_dispatch arm ($name))
    }};
}

#[cfg(test)]
#[doc(hidden)]
#[macro_export]
macro_rules! __driver_type_names {
    ([] $( $set:literal { $( $api:literal => $t:ident ),* $(,)? } )*) => {
        vec![ $( $( (std::any::type_name::<$crate::drivers::$t>(),
                     <$crate::drivers::$t as $crate::driver::Driver>::NAME), )* )* ]
    };
}

#[cfg(test)]
mod tests {
    use std::collections::HashSet;

    use super::*;

    #[test]
    fn every_driver_is_named_after_its_struct() {
        let named: Vec<(&str, &str)> = registry!(__driver_type_names);
        assert_eq!(named.len(), DRIVERS.len());
        for (type_name, name) in named {
            assert_eq!(type_name.rsplit("::").next().unwrap(), name,
                       "{type_name} declares NAME {name:?}");
        }
    }

    #[test]
    fn api_names_and_driver_names_are_unique() {
        let apis: HashSet<&str> = DRIVERS.iter().map(|(api, _)| *api).collect();
        assert_eq!(apis.len(), DRIVERS.len(), "a unit api name is registered twice");
        let names: HashSet<&str> = NAMES.iter().copied().collect();
        assert_eq!(names.len(), NAMES.len(), "two drivers share a name");
        assert_eq!(NAMES.len(), DRIVERS.len() + 1);
        assert_eq!(NAMES[0], "Driver");
    }

    #[test]
    fn the_sets_are_the_whole_registry_in_order() {
        let flat: Vec<(&str, &str)> = SETS.iter().flat_map(|(_, pairs)| pairs.iter().copied()).collect();
        assert_eq!(flat, DRIVERS);
        assert_eq!(SETS.iter().map(|(set, _)| *set).collect::<Vec<_>>(), vec![18, 19]);
        assert_eq!(SETS[0].1.len(), 65);
        assert_eq!(SETS[0].1[0], ("TFT18_Ahri", "Ahri"));
        assert_eq!(SETS[0].1[64], ("TFT18_Zyra", "Zyra"));
    }

    #[test]
    fn dispatch_finds_every_name_and_rejects_the_rest() {
        fn name_of(name: &str) -> pyo3::PyResult<&'static str> {
            with_driver!(name, D, { Ok(<D as crate::driver::Driver>::NAME) })
        }
        for name in NAMES {
            assert_eq!(name_of(name).unwrap(), *name);
        }
        assert!(name_of("NoSuchDriver").is_err());
    }
}
