# Golden fixtures — the damage engine's output, pinned

`engine-fights.json` and `enumerate.json` pin the **exact** output of the
engine (item patch 16.18). Kayle's and Vladimir's cases are what the pre-Rust
Python engine (`builds.py` at commit **d2922e6**) computed, and they proved
the Rust port bit-identical; when the fixtures were regenerated on 2026-09-07
to add Twitch (`lol_engine 6979fdd6…`, on top of commit e291d15) every one of
those 2,565 cases and the three original enumeration runs came out byte for
byte the same, and the file's provenance now names the Rust engine.
Regenerated again later on 2026-09-07 for the Fiendhunter Bolts model
(Opening Barrage's crit-weighted empowered crit and its true-damage rider,
`lol_engine fb379dd8…`): 167 of the 3,870 fight cases changed, every one of
them a build holding the item (92 Kayle, 75 Twitch; Vladimir's kit never
auto-attacks), and every other case came out byte for byte the same. No
enumeration run's pool holds the item, so `enumerate.json` changed only in
its provenance header.
Regenerated on 2026-09-18 to add Kassadin (`lol_engine 6f54b786…`, on top of
commit ba1a3a3), which also moved the fixtures to item patch 16.18: the
16.18 snapshot (ba1a3a3) had left `TestGolden.test_fights` failing on the
patch label alone. Before regenerating, every one of the 3,870 old cases was
replayed with the new engine at 16.17 and came out bit-identical (the only
differences were the new data key `costIncreasePct` in the 239 Actualizer
cases' merged effects); regenerated at 16.18 every old case keeps its build,
sheet and result byte for byte (the pool's numbers did not move between the
two patches) and the four old enumeration runs are identical. What changed
in the old cases is shape only: sheets gained `ult_cd_mult` (ultimate
haste, read by a kit that recasts its ult) and Actualizer's `manaActive`
gained `costIncreasePct`.
`engine-fights.json` holds one case per (build, target, flag-variant): its
inputs plus the `sheet`, `fx`, `ranks` and `simulate` result (5,249 cases:
129 Kayle builds, 126 Vladimir, 129 Twitch, 131 Kassadin). `enumerate.json`
holds five `enumerate_builds` runs (a Kayle test fixture and a 12-item pool
per champion) with their ordered result rows. Floats are stored as Python
`repr`, which round-trips exactly; a non-finite value would be stored as the
string `"inf"` / `"-inf"` / `"nan"` (none occur today).

Replayed by `test_builds.TestGolden`, which re-runs every case through the
engine and diffs bit for bit (an int and a float of equal value count as the
same number: the Python engine let Vladimir's integer ult delay leak through
the clock as `4`, the Rust engine says `4.0`). Regenerate with
`python3 -m lol.codegen.golden`. **These files are not regenerated on a whim: any
deliberate model change must regenerate them in the same commit** — a silent
drift means the golden files no longer describe the engine.

Regenerated on 2026-09-22 for two deliberate changes in one commit: Actualizer
left the damage pool and mana stopped being spent by every champion, so
every bar stays at its maximum (Roger's call both times). Before regenerating, the
old fixtures were replayed against the new engine to see how far the change
reached: of `engine-fights.json`'s 5,249 cases, **449 of Kassadin's 1,379
moved and all 3,870 Kayle, Twitch and Vladimir cases came out byte for byte
the same** — he is the only one of the four whose kit ever spent mana. The new
`engine-fights.json` holds 5,220 cases rather than 5,249: four hand-picked
builds (`shred-mana` for Kayle, Twitch and Kassadin, and Kassadin's
`mana-pool`) name Actualizer, which `champion_pool` no longer offers, so the
generator skips them and the item's effect key is no longer exercised here —
`test_builds.TestKassadinEngine.test_actualizer_cost_increase_is_inert` still
pins it. `enumerate.json`'s five runs are regenerated over the 75-item pool.

Actualizer returned to the pool on 2026-11-28 (Roger's call again), making it
76 items. Nothing was regenerated: pool membership is not a model change, and
both files carry their own item lists, so they replay bit for bit. The next
regeneration will pick the four skipped hand-picked builds back up and run
`enumerate.json` over the larger pool.

`survival.json`, which pinned the Survival tier's fights (Dr. Mundo builds
against Kayle's and Kassadin's), was removed with that tier on 2026-11-10.
Neither file above was regenerated for it: both replayed bit for bit against
the engine without the defender.

Regenerated on 2026-11-10, after that removal, for two deliberate model
corrections in one commit, at the fixtures' own item patch (`--patch 16.18`,
an option added for this, so that nothing but the model moved):

- Base critical strike damage is 200%, not 175%. The game went back to 200%
  in V26.01 and Riot's character files carry `critDamageMultiplier` 2.0;
  meraki still publishes 175, which the sheet no longer reads. Fiendhunter
  Bolts' empowered crit became 80% of a whole critical strike (Riot's
  `CritModifier` 0.8) where it was 80% of the crit bonus: the old formula
  only landed on the live 160% because of the old base.
- Eclipse deals 8% (melee) or 5% (ranged) of maximum health, the V26.16
  values, on two hits within 2 s, then has a 6 s cooldown. The old model
  had 6% / 4% on every second hit with no cooldown.

Before regenerating, the old fixtures were replayed against the new engine:
**2,685 of `engine-fights.json`'s 5,220 cases moved** (Kayle 874, Vladimir
186, Twitch 782, Kassadin 843), every one of them a build with crit chance
(2,253), Eclipse (138) or both (294). All 1,686 cases with neither came out
byte for byte the same, and so did 849 cases whose fight never uses what
the build holds: Vladimir never attacks, a fight can end on one Sundered Sky
attack (its guaranteed crit is a fixed 160%), and a stop-after variant can
end before a second hit. Sheets changed in `crit_damage` and nothing else;
merged effects changed in exactly the 470 cases that hold Eclipse. Of the
five enumeration runs, Vladimir's is identical and the other four reordered.
The new `engine-fights.json` holds the same 508 builds in 5,224 cases rather
than 5,220: two Twitch builds now kill the tank dummy inside the fight and
gain their two stop-after variants.

Regenerated on 2026-11-12 for three deliberate corrections to Kayle's model
in one commit, at the fixtures' own item patch (`--patch 16.18`):

- Aflame's wave base is 20 through level 11, then +3 a level to 41 at 18
  (Riot's `PassiveWaveDamage` table; the wiki's "20 + 3 for every level
  starting from level 11"). The kit had a line from level 1, which has the
  same two ends but put 32.35 at level 11 and 38.53 at 16.
- Radiant Blast's shred lands after the hit that inflicts it ("The
  resistance reduction is applied after the damage has been dealt"): the
  Q's own hit, and the Muramana and Eclipse procs it sets off, no longer
  see their own 15% reduction.
- Starfire Spellblade's cooldown starts when the empowered attack lands
  (`cdstart = post-effect`), not at the cast a windup earlier.

Before regenerating, the old fixtures were replayed against the new engine
and kit: **1,253 of Kayle's 1,353 cases moved and all 3,871 Vladimir, Twitch
and Kassadin cases came out byte for byte the same**. Each correction alone
moved 1,119 (the wave, none below level 11), 1,252 (the shred) and 287 (the
cooldown), and together exactly their union. The 100 Kayle cases that did
not move are 99 stop-after variants cut off before the kill either way and
one fight that ends at t = 0 against magic resistance that flat penetration
already takes to zero. Sheets, merged effects and ranks did not move. The
new `engine-fights.json` holds the same 5,224 cases; 20 more Kayle cases
changed only in `stop_after`, which the generator sets from the base
fight's kill time, and still return `None`. Of the five enumeration runs,
Vladimir's, Twitch's and Kassadin's are identical and Kayle's two reordered.

The scenarios' fights got one two-minute time limit on 2026-11-27
(`builds.FIGHT_LIMIT`; they ran 8, 12 and 15 seconds before). Neither file
was regenerated for it: the engine did not change, each fixture carries its
own targets, and both replay bit for bit. The generator takes its three
scenario targets from `builds.SCENARIOS`, so the next regeneration will fight
them under the two-minute limit, and every case whose fight the old lengths
ended will move for that reason alone: replay the old fixtures against the
new engine first, as above, to tell that apart from the change being made.

Regenerated on 2026-11-27 for one deliberate model change, at the fixtures'
own item patch (`--patch 16.18`): Vladimir's kit dropped `attack.never`
(Roger's call), so he now auto-attacks in the gaps his casts leave: not
while Tides of Blood charges, not inside Sanguine Pool, not during a cast's
lockout. The engine did not change; the driver always held those rules, and
`TestVladimirEngine` pinned them with the flag lifted.

Before regenerating, the old fixtures were replayed against the new kit:
**1,184 of Vladimir's 1,204 cases moved and all 4,020 Kayle, Twitch and
Kassadin cases came out byte for byte the same**. Sheets, merged effects and
ranks did not move. The 20 Vladimir cases that held are 11 fights against the
600 HP `tiny` target that end before an attack lands and 9 stop-after
variants cut off before the kill either way. Of the five enumeration runs,
Vladimir's reordered and the other four were identical.

This is also the first regeneration since the scenarios' targets changed, and
the generator takes its three scenario targets from `builds.SCENARIOS`: they
now fight under the two-minute limit (8, 12 and 15 seconds before) and carry
300, 700 and 1,200 bonus health (800, 1,500 and 1,500 before, lowered the
same day). So the new files differ from the old ones for those two reasons
as well, in the scenario targets only. Matching the 4,620 full fights of the
old and new files by build and target (the same 508 builds in both):

- every fight against `tiny` and `wall`, whose targets the generator owns, is
  identical for Kayle, Twitch and Kassadin (1,388 fights);
- of their 2,082 fights against the scenario targets, 1,595 are identical
  and 487 moved: 378 that the old time limit had ended short of the kill
  (58 Kayle, 221 Twitch, 99 Kassadin) and now run to it, and 109 builds
  holding Lord Dominik's Regards, whose Giant Slayer reads the lower bonus
  health (47, 29 and 33);
- Vladimir's 1,150 full fights all moved but 10 of the `tiny` ones.

The new `engine-fights.json` holds 5,452 cases rather than 5,224: fights that
now end in a kill gain their stop-after variants (624 for the scenario
targets, 396 before; Vladimir's went from 2 to 156). Kayle's test-fixture
enumeration run is identical; the four 12-item runs reordered.

The scenarios got measured levels and dummies on 2026-11-27
(`builds.ITEM_LEVELS`, `builds.TARGET_STATS`). The full build fights at level
18 rather than 16, and its squishy, bruiser and tank went from 2,800/110/60,
3,800/180/120 and 4,800/220/160 (health/armor/magic resistance) to
2,750/125/65, 3,400/175/95 and 5,000/275/140, with 450, 950 and 2,600 bonus
health rather than 300, 700 and 1,200. Neither file was regenerated for it:
the engine did not change, each fixture carries its own levels and targets,
and both replay bit for bit. The generator still fights at its own levels
(16, and 9, 11 and 13) but takes its three scenario targets from
`builds.SCENARIOS`, so the next regeneration will fight the new dummies and
every fight against them will move for that reason alone: replay the old
fixtures against the new engine first, as above, to tell that apart from the
change being made.

Regenerated on 2026-12-01 for two deliberate model changes in one commit, at
the fixtures' own item patch (`--patch 16.18`), both about what an ultimate
costs a fight (Roger's call):

- The ult a fight opens with holds the first attack for its own cast time,
  `abilities.R.castTimeS`, where the engine had charged every one the flat
  0.25 s lockout. The four kits here state theirs from the wiki and Riot's
  `mCastTime`: Divine Judgment 0.5 s (and Radiant Blast now waits for that
  cast to end, where it went out inside it), Riftwalk 0.25 s, Hemoplague and
  Spray and Pray none. A kit that states none keeps the flat lockout.
- A build is ranked on two fights against each target, the ult pressed at
  the opening and never pressed (`builds.simulate_both`). With the ult up it
  takes the better of the two; that counts for the share of fights the ult
  is up for (`builds.ULT_UP` at its cooldown after the build's haste) and
  the fight without it for the rest. `simulate` itself, one fight, is as it
  was, and `engine-fights.json` still pins it; `enumerate.json`'s rows now
  carry what `simulate_both` returns for each target, both fights included,
  which is why the file went from 6.7 MB to 15.4 MB.

Before regenerating, the old fixtures were replayed against the new engine
and kits to see how far the first change reached: **3,323 of
`engine-fights.json`'s 5,452 cases moved, every one of them a fight that
opens with the ult** (Kayle 1,118 of 1,233, Twitch 1,128 of 1,233, Vladimir
1,077 of 1,228). All 520 fights without the ult came out byte for byte the
same, and so did all 1,368 of Kassadin's, whose 0.25 s is what the engine
already charged. The 371 ult fights of the other three that held are 288
stop-after variants cut off before the kill either way and 83 full fights
the shifted opening changes nothing in: 82 against `wall`, where the same
hits land inside its 20 s either way, and one of Twitch's against the tank,
which ends on the same tick. Sheets, merged effects and ranks did not move.

The new files differ from the old ones for two more reasons, neither a
change to the engine, both foretold above. The generator takes its three
scenario targets from `builds.SCENARIOS`, which got measured dummies on
2026-11-27 (2,750/125/65, 3,400/175/95 and 5,000/275/140, with 450, 950 and
2,600 bonus health), so every fight against them moved for that alone. And
Actualizer is back in the pool, which now has 76 items: the random and
coverage builds are drawn from it, so Kayle, Twitch and Kassadin fight
different builds than before (11, 11 and 12 of theirs are in both files;
Vladimir's manaless pool did not change, and all 126 of his are). The new
`engine-fights.json` holds 515 builds in 5,497 cases (129 Kayle, 126
Vladimir, 129 Twitch, 131 Kassadin): the four hand-picked Actualizer builds
are back, and the three champions that can buy it have a coverage build
more each. Of the fights the two files share, those against `tiny` and
`wall`, whose targets the generator owns, are identical wherever the model
did not move: Vladimir's 52 without the ult and Kassadin's 24. All five
enumeration runs changed: their rows have a new shape.

Regenerated on 2026-12-08 for one deliberate model change, at the fixtures'
own item patch (`--patch 16.18`): Dusk and Dawn's Spellblade applies the
empowered attack's on-hit effects a second time 0.2 s after it (meraki:
"applies on-hit effects to the target again after a 0.2-second delay", now
the item's `reapplyDelayS`), where the engine had applied them with the
attack. The engine schedules that second pass as an event of its own
(`Kind::Reapply`), after every other named kind at an instant, so no old tie
moves. Kai'Sa's and Smolder's generated drivers, which these fixtures do not
cover, take the same delay (`Engine::queue_onhit_reapply` for Super Scorcher
Breath, and Kai'Sa's look-ahead); `test_codegen` pins them.

Before regenerating, the old fixtures were replayed against the new engine:
**171 of `engine-fights.json`'s 5,497 cases moved, every one of them a build
holding Dusk and Dawn** (Kayle 95 of 114, Kassadin 55 of 91, Twitch 19 of 79,
Vladimir 2 of 58), and all 5,155 cases without it came out byte for byte the
same. The 171 Dusk and Dawn cases that held are 31 stop-after variants cut
off before the kill either way, 13 fights in which Spellblade never procs,
and 127 the delay does not change: the second pass lands before the kill and
nothing reads when (108 show Spellblade's proc in their breakdown; 19 are
recorded without one). Sheets and ranks did not move; merged effects gained
`reapplyDelayS` in all 342 Dusk and Dawn cases. The new `engine-fights.json`
holds the same 5,497 cases, and two Kayle stop-after variants also changed
`stop_after`, which the generator sets from the base fight's kill time. No
enumeration run's pool holds the item, so `enumerate.json` changed only in
its provenance header.
