//! Set 19's drivers: one file per slice of champions (c1a … c7, by cost),
//! each driver a struct named after the champion plus `19`, so nothing
//! collides with Set 18's (`Ahri` and `Ahri19` are different units with
//! different kits). Shared helpers are in `helpers`.
//!
//! `set19_drivers!` is the set's half of the registry (see `drivers/mod.rs`):
//! unit api name => driver type, in slice order. A driver exists for every
//! shop unit of the set, so neither this list nor `drivers/mod.rs` changes
//! while the slices are filled in.

pub mod c1a;
pub mod c1b;
pub mod c2a;
pub mod c2b;
pub mod c3a;
pub mod c3b;
pub mod c4a;
pub mod c4b;
pub mod c4c;
pub mod c5a;
pub mod c5b;
pub mod c7;
pub mod helpers;

/// Every Set 19 driver's name, in registry order (`set19_drivers!`).
pub const NAMES: &[&str] = crate::set19_drivers!(__set19_names []);

/// Whether `name` is a driver `set19_drivers!` registers: the default of
/// `Driver::OPENING_AT_START`, so the registry, not each slice file, turns
/// Set 19's opening sheet on. Evaluated at compile time.
pub const fn registered(name: &str) -> bool {
    let mut i = 0;
    while i < NAMES.len() {
        if same_str(NAMES[i], name) {
            return true;
        }
        i += 1;
    }
    false
}

/// `a == b` for strings, in a `const fn`.
const fn same_str(a: &str, b: &str) -> bool {
    let (a, b) = (a.as_bytes(), b.as_bytes());
    if a.len() != b.len() {
        return false;
    }
    let mut i = 0;
    while i < a.len() {
        if a[i] != b[i] {
            return false;
        }
        i += 1;
    }
    true
}

#[doc(hidden)]
#[macro_export]
macro_rules! __set19_names {
    ([] 19 { $( $api:literal => $t:ident ),* $(,)? }) => {
        &[ $( <$crate::drivers::$t as $crate::driver::Driver>::NAME, )* ]
    };
}

/// Set 19: unit api name => driver type.
#[macro_export]
macro_rules! set19_drivers {
    ($next:ident $($rest:tt)*) => {
        $crate::$next! { $($rest)*
            19 {
                // c1a
                "DA_Elise19" => Elise19, "DA_Gnar19" => Gnar19, "DA_Katarina19" => Katarina19,
                "DA_Kayn19" => Kayn19, "DA_Kennen19" => Kennen19, "DA_Kobuko19" => Kobuko19,
                "DA_Lillia19" => Lillia19, "DA_Neeko19" => Neeko19,
                // c1b
                "DA_Olaf19" => Olaf19, "DA_Sett19" => Sett19, "DA_Taric19" => Taric19,
                "DA_Varus19" => Varus19, "DA_Yunara19" => Yunara19, "DA_Ziggs19" => Ziggs19,
                "DA_Zoe19" => Zoe19,
                // c2a
                "DA_Annie19" => Annie19, "DA_Ashe19" => Ashe19, "DA_Camille19" => Camille19,
                "DA_Ezreal19" => Ezreal19, "DA_Gragas19" => Gragas19, "DA_Illaoi19" => Illaoi19,
                "DA_Jax19" => Jax19, "DA_Karthus19" => Karthus19, "DA_Lucian19" => Lucian19,
                // c2b
                "DA_Lulu19" => Lulu19, "DA_Lux19" => Lux19, "DA_Nasus19" => Nasus19,
                "DA_Qiyana19" => Qiyana19, "DA_RenataGlasc19" => RenataGlasc19,
                "DA_Renekton19" => Renekton19, "DA_Samira19" => Samira19,
                "DA_Seraphine19_Indie" => Seraphine19, "DA_Tristana19" => Tristana19,
                // c3a
                "DA_Amumu19" => Amumu19, "DA_Bard19" => Bard19, "DA_Braum19" => Braum19,
                "DA_Briar19" => Briar19, "DA_Draven19" => Draven19, "DA_Ekko19" => Ekko19,
                "DA_Evelynn19" => Evelynn19, "DA_Galio19" => Galio19,
                // c3b
                "DA_KSante19" => KSante19, "DA_Kaisa19" => Kaisa19, "DA_Malzahar19" => Malzahar19,
                "DA_Senna19" => Senna19, "DA_Swain19" => Swain19, "DA_Syndra19" => Syndra19,
                "DA_Tibbers19" => Tibbers19, "DA_Viego19" => Viego19,
                // c4a
                "DA_19_Ahri" => Ahri19, "DA_Alistar19" => Alistar19, "DA_Alune19" => Alune19,
                "DA_Aurora19" => Aurora19, "DA_Garen19" => Garen19, "DA_Graves19" => Graves19,
                "DA_Jhin19" => Jhin19, "DA_Jinx19" => Jinx19,
                // c4b
                "DA_Kayle19" => Kayle19, "DA_Leona19" => Leona19, "DA_Locke19" => Locke19,
                "DA_Mel19" => Mel19, "DA_Shyvana19" => Shyvana19, "DA_Thresh19" => Thresh19,
                "DA_Vayne19" => Vayne19,
                // c4c
                "DA_Wukong19" => Wukong19, "DA_Xayah19" => Xayah19, "DA_Yasuo19" => Yasuo19,
                "DA_Yone19" => Yone19, "DA_Yorick19" => Yorick19, "DA_Yuumi19" => Yuumi19,
                "DA_Zac19" => Zac19,
                // c5a
                "DA_AkaliKDA19" => AkaliKDA19, "DA_Akali_TrueDamage19" => AkaliTrueDamage19,
                "DA_Aphelios19" => Aphelios19, "DA_DrMundo19" => DrMundo19, "DA_Gwen19" => Gwen19,
                "DA_Janna19" => Janna19, "DA_LeeSin19" => LeeSin19,
                "DA_MissFortune19" => MissFortune19, "DA_Mordekaiser19" => Mordekaiser19,
                "DA_Nidalee19" => Nidalee19,
                // c5b
                "DA_Nunu19" => Nunu19, "DA_Pyke19" => Pyke19, "DA_Rell19" => Rell19,
                "DA_Taliyah19" => Taliyah19, "DA_Teemo19" => Teemo19,
                "DA_TwistedFate19" => TwistedFate19, "DA_Vi19" => Vi19,
                "DA_Vladimir19" => Vladimir19, "DA_Zeri19" => Zeri19,
                // c7
                "DA_BaronNashor19" => BaronNashor19, "DA_Rakan19" => Rakan19,
                "DA_Smeech19" => Smeech19, "DA_Sona19" => Sona19,
            }
        }
    };
}
