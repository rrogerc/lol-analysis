"""Shared test fixtures and simulation helpers for the TFT test suite: the
Set 18 bench.

Mechanics regressions pin patch 18.1d so publishing newer patches does not
silently shift hand-computed values. Live snapshots are checked separately.
The helpers themselves are `fixtures.Bench`'s, shared with the Set 19 bench
(`helpers19.py`); only the fixtures that lean on a Set 18 kit are defined
here.
"""

from tft.tests.fixtures import Bench

_BENCH = Bench(18, "18.1d")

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


def caster(name="Ahri", damage=100, **changes):
    member = ally(name, driver=name, cast=True, **changes)
    flat_calc(member, "MagicDamageCalc1", damage)
    if name == "Ahri":
        member["spec"]["kits"]["base"]["rows"].update(ChannelTime=0.25, HexPercentDamageFalloffTooltip=0.0)
    if name == "Leona":
        flat_calc(member, "GenericCalc1", 0)
        member["spec"]["kits"]["base"]["rows"]["StunDuration"] = 0.0
    return member


def gnar_spec(*, immortal=True, targets=1, target_hp=3000, incoming=0,
              transform=100, fx=()):
    dummy = generic_targets(incoming_dps=incoming, physical_share=1,
                            target_hp=target_hp, target_armor=0, target_mr=0,
                            target_count=targets)
    spec = spec_for("Gnar", star=2, geometry="spread" if targets == 1 else "clump",
                    duration=4.5, pressure=incoming > 0, dummy=dummy, fx=fx)
    spec.update(immortal=immortal, autoPressure=False, enemyDebuffs={}, targetDebuffs={})
    spec["role"] = {"manaRegen": 0, "asPct": 0}
    spec["unit"]["castTime"] = 0.25
    kit = spec["kits"]["base"]
    kit.update(baseAd=0, hpStar=1000)
    kit["stats"].update(hp=1000, armor=0, mr=0, ad=0, critChance=0, critMult=1,
                        mana=10, initialMana=0)
    kit["stats"]["as"] = 1
    kit["rows"].update(RagePerAttack=1, TransformRageMax=1, RagePerSecond=0, StunDuration=0)
    for name, damage in (("HealthCalc1", 0), ("GenericCalc1", 0),
                         ("PhysicalDamageCalc3", transform),
                         ("PhysicalDamageCalc1", 200), ("PhysicalDamageCalc2", 50)):
        kit["calcs"][name] = {"dtype": "physical", "terms": [
            {"type": "flat", "value": damage, "op": "add"}]}
    return spec
