"""The Set 19 test bench: `helpers.py`'s names on the 19.1 snapshot.

Same functions, same signatures (`fixtures.Bench`): `spec_for`, `run`,
`sim`, `events`, `fx_of`, `immortal`, `one_hitter`, `uniform_board`,
`generic_targets`, `item`, `fixture`, `flat`, `rows`, `carry_result`,
`plain_spec`, `body_spec`, `ally`, `flat_calc`, `match`, `match_events`.
A unit is named by display name, slug or api name ("Ahri", "akalikda",
"DA_Akali_TrueDamage19"); "Akali" alone is two units and an error.

`kit` and `calc` read a unit's numbers the way its driver sees them, for
writing the expected value of a test by hand; tft/engine/driver-guide.md
shows how they are meant to be used.
"""

from tft import sim as tft
from tft.tests.fixtures import Bench

_BENCH = Bench(19, "19.1")

SNAP = _BENCH.SNAP
ENGINE = _BENCH.ENGINE
ITEM_FX = _BENCH.ITEM_FX
TRAIT_FX = _BENCH.TRAIT_FX
DUMMY = _BENCH.DUMMY

immortal = _BENCH.immortal
one_hitter = _BENCH.one_hitter
uniform_board = _BENCH.uniform_board
item = _BENCH.item
spec_for = _BENCH.spec_for
run = _BENCH.run
fx_of = _BENCH.fx_of
events = _BENCH.events
sim = _BENCH.sim
generic_targets = _BENCH.generic_targets
plain_spec = _BENCH.plain_spec
body_spec = _BENCH.body_spec
ally = _BENCH.ally
flat_calc = _BENCH.flat_calc
match = _BENCH.match
match_events = _BENCH.match_events
fixture = _BENCH.fixture
flat = _BENCH.flat
rows = _BENCH.rows
carry_result = _BENCH.carry_result


def kit(unit_name, star=2, key="base"):
    """The kit the engine gets for `unit_name` at `star`: {"stats", "baseAd",
    "hpStar", "rows", "calcs"}. `key` picks a form ("AD"/"AP") or one of the
    kits the unit's driver declared in `Driver::EXTRAS`."""
    spec = spec_for(unit_name, star=star)
    if key in spec["kits"]:
        return spec["kits"][key]
    return spec["unit"]["extraKits"][key]


def calc(unit_name, name, star=2, *, ad=None, ap=100.0, max_hp=None, armor=None, mr=None,
         runtime=None, key="base"):
    """One of the unit's calcs folded at the given stats, by the engine's
    own folding. Stats left out are the unit's base ones at `star`, so
    `calc("Ahri", "MagicDamageCalc1")` is the tooltip number at 2 stars."""
    k = kit(unit_name, star, key)
    stats = k["stats"]
    return ENGINE.calc_value(k, name, k["baseAd"] if ad is None else ad, ap,
                             k["hpStar"] if max_hp is None else max_hp,
                             stats["armor"] if armor is None else armor,
                             stats["mr"] if mr is None else mr, k["baseAd"], runtime)


def stub_units():
    """The api names of the shop units whose driver is still a stub, read
    from the slice files' markers: what is left to do."""
    import os
    import re
    root = os.path.join(tft.TFT_ENGINE_DIR, "src", "drivers", "set19")
    names = set()
    for filename in sorted(os.listdir(root)):
        if not re.fullmatch(r"c\d[a-z]?\.rs", filename):
            continue
        with open(os.path.join(root, filename)) as f:
            text = f.read()
        names.update(re.findall(r"// STUB\(set19\)[^\n]*\n(?:[^\n]*\n)*?pub struct (\w+)", text))
    return {api for api, name in ENGINE.SET_DRIVERS[19].items() if name in names}
