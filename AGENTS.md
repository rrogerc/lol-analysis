# AGENTS.md

Engineering reference for `lol-analysis`: League of Legends and Teamfight Tactics analytics, two Rust combat engines, and a buildless web dashboard. Three top-level packages (`lol/`, `tft/`, `web/`) sit behind one CLI (`cli.py`) and one SQLite database (`lol.db`, gitignored and rebuilt from committed archives).

## Setup

- **Python**: System Nix Python at `/run/current-system/sw/bin/python3`, the same environment the services run on (defined in `/home/rogerc/dotfiles/nixos/python-env.nix`: `numpy`, `pyarrow`, `scikit-learn`, `scipy`). There is no `.venv` or `requirements.txt`; add packages there.
- **Rust**: `cargo` and `rustc` are not on `PATH`. Build both extensions with `./web/ops/build-engine.sh` (`builds`, `tft`, or default `both`). It sets `PYO3_PYTHON`, enters `nix-shell -p cargo rustc` when needed, and atomically swaps `lol/lol_engine.abi3.so` and `tft/lol_tft.abi3.so`. Both `.so` files are gitignored, so a fresh checkout needs this first. `--dev` builds cargo's dev profile instead: the TFT engine compiles in about 20 s cold and seconds after an edit (release: about 6 minutes, 3.6 GB peak) and computes the same bits, so use it to iterate, and build release before warming caches or measuring anything. The script holds a host-wide lock (`$XDG_RUNTIME_DIR/lol-analysis-engine-build.lock`), so builds from several worktrees queue instead of running at once.
- **Node**: `/run/current-system/sw/bin/node` runs the CJS UI and worker suites directly. No npm dependencies.
- **Database**: `python3 cli.py import-json` rebuilds `lol.db` from `lol/data/`. With a sibling `../lol-quant` checkout, sync instead: `scaling sync --db-only`, `onetricks sync`, `matchups sync --db-only`.

## Common Commands

```bash
python3 cli.py serve --port 8399 --no-warm --no-open   # smoke test; never use 8321 (see below)
python3 cli.py export --out _site
python3 cli.py status

python3 cli.py scaling report --scaling
python3 cli.py matchups champion yasuo
python3 cli.py items fetch
python3 cli.py builds sim kayle --items "Nashor's Tooth" "Rabadon's Deathcap"
python3 cli.py builds optimize kayle --slots 6
python3 cli.py builds warm

python3 cli.py tft sim ashe --star 2 --items "Guinsoo's Rageblade" "Infinity Edge" "Kraken's Fury"
python3 cli.py tft top ashe --star 2
python3 cli.py tft refresh
python3 cli.py tft fetch-lobby-stats
```

`python3 cli.py <command> --help` lists the rest.

## Repository Map

- `cli.py`: Argparse entrypoint dispatching `serve`, `export`, `status`, `import-json`, `scaling`, `onetricks`, `matchups`, `items`, `builds`, and `tft`.
- `lol/`: Summoner's Rift analytics and theoretical build simulator.
  - `ladder.py`: Game-length win-rate scaling (`stats`, `match_counts` tables; archive in `lol/data/scaling/`) and Master+ one-trick aggregation (`onetricks`, `onetrick_sync` tables) from `../lol-quant` parquet files.
  - `matchups.py`: Thematic counters, comp-adjusted kit synergies, Master+ behavioral trait fingerprints, and 14 unsupervised interaction archetypes (`matchups_snapshot` table; archive in `lol/data/matchups/`).
  - `items.py`: Patch-versioned item snapshots in `lol/data/items/<patch>/`: `ddragon.json` (Data Dragon stats), `meraki.json` (structured stats and passives), and `groups.json` (shop and exclusivity rules distilled from CommunityDragon's item bin).
  - `builds.py`: Champion stat sheets, single-build fight simulation, exhaustive build enumeration, and the `.cache/builds/` cell warmer.
  - `leaderboard.py`: Cross-champion DPS leaderboards read from `.cache/builds/` cells. Never simulates.
  - `codegen/`: Champion kit pipeline (`sources.py`, `dossier.py`, `driver.py`, `golden.py`, plus `dossier-prompt.md` and `driver-guide.md`).
  - `engine/`: Rust PyO3 extension `lol_engine`. Hand-written drivers in `src/drivers.rs`; generated drivers in `src/generated/`.
  - `data/`: `scaling/`, `matchups/`, `items/`, and `builds/` (`item-effects.json`, `kits/<slug>.json`, `champions/<patch>/`, `dossiers/`, `sources/`, `golden/`).
  - `tests/`: `test_ladder.py`, `test_matchups.py`, `test_builds.py`, `test_codegen.py`, `test_ui.cjs`.
- `tft/`: Teamfight Tactics combat simulator, planners, and publisher. The dashboard serves one set, `sim.DEFAULT_SET` (19, Prismatic Tour); Set 18 stays fully supported as the engine's regression archive.
  - `sim.py`: Snapshot loading (`tft/data/set<N>/<patch>/`), unit fight specs, 3-item cell enumeration, 2-item core comparisons, unit leaderboards, `tft fetch` (including PBE mode) and `tft refresh` orchestration (including its exit codes, heartbeat and publication checks).
  - `board.py`: Hex placement, trait breakpoints and emblems, and symmetric team encounter evaluation.
  - `early.py`: Item-free stage-two board planner (levels 4 and 5) tested against fixed early reference boards (`tft/data/set<N>/early-opponents.json`), cached in `.cache/tft-early/`.
  - `flex.py`: Combat-free Trait Flex catalog (`catalog(snap)`), the per-set shop and trait rules (`SET_RULES`, `trait_rules`), and lobby population profiles fetched into `tft/data/set<N>/lobby-stats-<patch>.json`.
  - `update.py`: Bounded HTTP retry client (`get`, `FetchError`), Riot patch-note reconciliation, the set-start reconciliation against a PBE snapshot (`reconcile_launch`), PBE build-to-build change records (`data_changes`), and bound patch reviews (`tft/data/set<N>/patch-reviews/*.json`, `ReviewRequired`).
  - `site.py`: Immutable pre-compressed HTTP bundle builder (`.cache/tft-site/g-<sha256>/`).
  - `golden.py`: Golden fixture generator and comparator: Set 18's in `tft/data/golden/`, later sets' in `tft/data/golden/set<N>/` (`--set`).
  - `engine/`: Rust PyO3 extension `lol_tft`. Set 18 drivers in `src/drivers/*.rs`, Set 19 drivers in `src/drivers/set19/<slice>.rs` (one slice file per group of units, shared helpers in `helpers.rs`). `driver-guide.md` is the reference for writing a driver.
  - `data/set<N>/`: per-set hand files: `item-effects.json`, `trait-effects.json`, `kits.json` plus `kits.d/*.json` fragments (merged), `cast-timing.json`, `team-planner.json`, `shop-model.json`, `early-opponents.json`.
  - `tests/`: Set 18 suites (`helpers.py`, `test_sim.py`, `test_drivers.py`, `test_items_traits.py`, `test_encounters.py`, `test_planner.py`, `test_update.py`, `test_site.py`), Set 19 suites (`helpers19.py`, `fixtures.py`, `test_set19_foundation.py`, `test_s19_*.py`), and `test_ui.cjs`.
- `web/`: HTTP server, static exporter, buildless frontend, and ops scripts.
  - `db.py`: SQLite schema, `db_connect()`, `patch_key()`, and repo path constants.
  - `server.py`: `cmd_serve` and `cmd_export` with identical `/api/*` JSON shapes, `AutoWarm` for cold LoL build cells, and `TftResponses` for zero-compute TFT serving.
  - `static/`: `index.html`, `styles.css`, `tft-flex-worker.js`, `app.js`, `lol.js`, `tft.js`.
  - `ops/`: `build-engine.sh` and the timer scripts `refresh-items.sh`, `refresh-tft.sh`, `sync-scaling.sh`.
  - `tests/`: `harness.cjs`, the shared VM/DOM test harness.

## Live Host Services (NixOS)

Declared in `/home/rogerc/dotfiles/nixos/services/lol-analysis.nix`. Commits on `main` go live automatically, so treat a commit as a deploy.

- `lol-dashboard.service` (system): `cli.py serve --host 0.0.0.0 --port 8321 --no-open` over Tailscale. **Never bind port `8321` manually.** The unit gives up after 5 failed starts in 5 minutes, so a stray process on that port leaves the real dashboard `failed` while the stray one answers. Smoke-test on a temporary port such as `--port 8399 --no-warm --no-open`.
- `lol-dashboard-reload.path` (system): watches `.git/logs/HEAD` and `.cache/tft/.dashboard-ready`, restarting the dashboard after a 10s debounce.
- User timers (`systemctl --user`):
  - `lol-items-refresh.timer` (daily `07:23`): `web/ops/refresh-items.sh` snapshots item data into `lol/data/items/` and, when it changes, commits only that path in this checkout and pushes (with `pull --rebase --autostash` if GitHub moved). Expect `items:` commits to land under you; pull before pushing.
  - `lol-scaling-sync.timer` (every 6h at `:30`): `web/ops/sync-scaling.sh` runs `scaling sync --db-only` and `onetricks sync`, plus `matchups sync --db-only` when `../lol-quant/data/models/meta.json` exists. `--db-only` leaves the committed archives to deliberate hand-run syncs.
  - `lol-tft-refresh.timer` (every 6h at `:41`): `web/ops/refresh-tft.sh` execs `cli.py tft refresh`, which exits `75` on exhausted temporary fetch failures, `2` when a patch change needs manual review, and `1` otherwise. Before Riot publishes notes for a new set, it runs in PBE mode: the patch comes from MetaTFT's release string, the snapshot is marked `pbe` and `unverified`, and only structural checks gate publication (exit `2` names the unit and the file). The first notes for the set reconcile against that PBE snapshot as a set start; normal patch reconciliation follows from the next patch or dated update. systemd retries only `75`, 5 minutes apart, at most 3 starts per 30 minutes; `1` and `2` stay failed and visible.
- Heartbeats land in `.cache/ops/<script>.json` and feed the Data tab health table via `web/server.py:local_jobs()`. The items and scaling scripts write theirs from an `EXIT` trap; `tft refresh` writes `refresh-tft.json` itself. `local_jobs()` lists any `web/ops/*.sh` whose header has `# name:` and `# schedule:` comments.

## Memory Budget

The host has 32 GB of RAM, shared with the dashboard, the timers, and the `../lol-quant` crawler. Swap is zram (compressed RAM), so it buys headroom, not capacity. Each tmux pane is a systemd scope with `OOMPolicy=stop`: one OOM kill inside a pane stops everything in it, the agent session included.

- **Cap heavy ad-hoc jobs in their own scope.** Anything that forks workers or reads `../lol-quant` data runs as `systemd-run --user --scope -p MemoryMax=8G -p MemorySwapMax=0 -- <command>`. Past the cap the job dies alone, the way `lol-scaling-sync.service` does, and the pane survives.
- **Engine builds and Rust tests are heavy.** A release TFT build peaks near 3.6 GB and `cargo test` for it near 3.5 GB; a dev build near 2 GB. Run them through `build-engine.sh` (it queues behind the host-wide lock) and cap `cargo test` the same way, behind the same lock.
- **Measure one worker before fanning out.** Take a single worker's peak RSS (`resource.getrusage`), multiply by the pool size, and keep the total under the cap. A two-worker test says nothing about twelve.
- **Stream `../lol-quant` data.** Filter parquet a batch at a time (`ParquetFile.iter_batches`, or the chunked scans in `lol/ladder.py`): a `pyarrow.dataset` scan with a filter reads far ahead of it and holds gigabytes per process. Timeline files (`../lol-quant/data/timelines/<platform>/`, 500 games each) are about 350 MB of JSON once decompressed, so parse them one line at a time.
- **Keep big scans out of a parent that forks.** pyarrow holds on to what it allocated, so a parent that scanned the crawl stays gigabytes large for the rest of the job. Do that scan in a process of its own.

## Architectural Invariants

### Floating-point determinism (both Rust engines)
- Preserve strict IEEE-754 order of operations: never enable fast-math, never rewrite `a * b + c` as `mul_add`, never replace explicit multiplications with `powi`. The golden suites pin engine output bit for bit, so any reordering fails them.
- Both `build.rs` scripts hash `Cargo.toml` and every file under `src/` into `SOURCE_HASH`, so Rust edits invalidate downstream `.cache/` artifacts on their own. `lol_engine` also exports `CORE_HASH` (everything except `src/generated/`) and per-champion `GENERATED_HASHES`.

### LoL build cache and kits
- A champion's cells key on `builds.CORE_HASH` (the bytes of `builds.py` plus `lol_engine.CORE_HASH`), plus that champion's own generated driver hash if it has one. Rewriting one generated driver recomputes only that champion; editing `builds.py` or any hand-written engine source recomputes everyone. Presentation and ranking code therefore belongs in `lol/leaderboard.py`.
- Every champion gets five tiers of cells (`builds.SCENARIOS`), one per build size: `one` to `four`, and `full` (boots plus five items, the inventory as it comes). Every tier fights at its size's level against its size's dummies, `builds.ITEM_LEVELS` and `builds.TARGET_STATS`: one entry per number of items owned, the same for every role and champion, both measured from the `../lol-quant` timelines (the level players hold that many items at, and the average squishy, bruiser and tank across from them at that point). A buy-order stage that owns as many items fights the same level and dummies. A tier's overall cell ranks by the geometric mean of its three kill times, each weighted by `builds.TARGET_WEIGHTS`, one set for every size: measured from the same timelines, the share of the damage players deal to enemies who then die that lands on each class (53% squishy, 37% bruiser, 10% tank). The Builds tab's Items buttons, 1 to 5, switch between them. Tiers warm smallest first: `one` to `four` together take under a minute for eight champions on this host, and `full` a few minutes more. No tier ranks a sixth item: few games reach one, the item that fills the slot is bought for utility or survival, and it is about twelve times the combinations of five (around half an hour for the roster).
- A fight runs until the dummy dies. `builds.FIGHT_LIMIT`, two minutes and every target's `duration`, only ends one that has not: that build ranks below every kill, most damage first, and the Builds tab lists it as "can't kill". The golden fixtures keep the fight lengths they were generated with (see their README).
- A build's fight against a target is two (`builds.simulate_both`, `Prep::fight_both` in the engine): the ultimate pressed at the opening, and never pressed. The clock runs from that press, and the engine holds the first attack for the ult's cast time, the kit's `abilities.R.castTimeS` (the flat 0.25 s lockout where a kit states none, as the generated ones, whose drivers time their own casts). With the ult up the build takes the better of the two fights, so an ult that only costs its cast time is not pressed. That counts for the share of fights the ult is up for, `builds.ULT_UP` at its cooldown after the build's haste (measured from the `../lol-quant` timelines, one table for every size), and the fight without it for the rest; kill times mix as a weighted geometric mean, and a row's `vs` keeps both fights. `builds.simulate` stays the single fight, the one the golden fights and the driver tests pin. A driver must fight sensibly when `cast_r` is never called.
- Kit encodings live in `lol/data/builds/kits/<slug>.json`. `builds._paths_stamp()` watches `KITS_DIR`, `BUILDS_DATA_DIR`, and `ITEMS_DATA_DIR`, so kit or item snapshot changes invalidate memoized cell paths.
- The Builds tab ranks reviewed kits only (`builds.kit_champions()`): hand-encoded kits and generated kits marked `"reviewed": true`. A draft from `lol.codegen.driver write` (`"generated": true, "reviewed": false`) stays off the tab until a person reviews it.
- Generated drivers read their kit by dotted path (`kit.num`, `kit.hit`, …) in `Driver::new`, which the enumerator calls once per boots class, tens of millions of times per champion. Keep each `Kit` accessor in `engine/src/kit.rs` to one hash probe, with no path formatting and no copying beyond the Vec that `list` returns (damage blocks are parsed when the kit loads).
- `kits/jax.json` and `src/generated/jax.rs` are the reference example `driver.py write` shows the model and the codegen tests' fixture, not a ranked build. Keep them.
- Golden fixtures in `lol/data/builds/golden/` record their exact `patch` (e.g. `16.18`), and golden tests pass `doc["patch"]` explicitly so routine item snapshots never break historical verification. After a deliberate model change, regenerate at that same patch (`python3 -m lol.codegen.golden --patch <patch>`) so only the model moves, and record in `lol/data/builds/golden/README.md` which cases changed and why.
- Driver codegen (`python3 -m lol.codegen.driver`) compiles candidate drivers in an isolated temp `CARGO_TARGET_DIR` and benchmarks them via `_bench --so-dir`, overriding `sys.modules["lol.lol_engine"]` before importing `lol.builds`.
- Dossier runs (`lol.codegen.dossier`) measure what a model derives from archived sources alone. Each call is `claude -p --tools ""` from a temp directory, with the sources pasted into the prompt, so the model can't read the repo and doesn't auto-load this file. Keep the cwd outside the repo, and keep champion-specific math out of this file.

### TFT sets, drivers and data
- Each set's drivers are one registry list (`set18_drivers!` in `drivers/mod.rs`, `set19_drivers!` in `drivers/set19/mod.rs`); `DRIVERS`, `NAMES`, `SET_DRIVERS`, `DRIVER_EXTRAS` and the `with_driver!` dispatch are generated from them. A driver struct's name equals its `Driver::NAME`.
- Ability numbers stay data: a driver reads rows and calcs from its kit (`Kit::row`, `Kit::calc`, unique-trait rows as `Unique.<Row>`, other units' kits through `Driver::EXTRAS`). A literal is allowed only where the data has no number for something the text states, with the text quoted beside it. Every unit has a kit `note` saying what is and is not modeled, shown on the dashboard.
- Set 18 is the regression archive: its drivers, data and golden fixtures (`tft/data/golden/`) must stay bit-identical. New engine effects are additive and inert unless a Set 19 spec turns them on. Set 18 tests name their snapshot (`load_snapshot(18, ...)`), never the default.
- Trait rows read by set: Set 19 interpolates linearly between sparse column keys, Set 18 steps (`TRAIT_HOLD_SETS`); read them with `trait_value`. Unit rows always step on the star axis.
- Publication refuses a snapshot whose roster differs from the engine's registry, a unit without health, a spec or fight that fails, or a driver that fights exactly like the plain base driver (`check_publication`, `plain_drivers`). A stub driver therefore cannot reach the dashboard.

### TFT publication and combat-free Trait Flex
- `TftResponses` in `web/server.py` never runs simulations, snapshot loads, or leaderboard assembly on a request. It pins `.cache/tft/.dashboard-ready` at startup and serves immutable identity/gzip files from `.cache/tft-site/g-<sha256>/` with `ETag` and `If-None-Match`. New TFT data reaches the dashboard only through `tft refresh` publishing a new bundle. (`cli.py export` is the exception: it warms and dumps TFT cells itself.)
- `tft/flex.py` must stay free of combat-engine imports (`lol_tft`, `tft.sim.engine`, item/trait combat effects).
- Single-player gold estimation (`tftFlexGoldEstimate`) and full-lobby Markov/Monte Carlo estimation (`tftFlexLobbyEstimate`) share one file, `web/static/tft-flex-worker.js`, loaded as a browser Web Worker and via `require()` in Node tests. Keep it loadable in both.

### Buildless frontend (`web/static/`)
- Classic `<script defer>` tags load in strict order: `tft-flex-worker.js`, `app.js`, `lol.js`, `tft.js`. `init()` runs at the end of `tft.js` unless `globalThis.__LOL_NO_AUTO_INIT__` is set (as `web/tests/harness.cjs` does).
- Every relative `api(...)` fetch must resolve identically under `cli.py serve` and a `cli.py export` static bake.

## Verification

Run what your change touches; run all of it before committing anything that spans packages.

1. After any Rust edit, rebuild: `./web/ops/build-engine.sh` (`--dev` while iterating)
2. Rust unit tests: `nix-shell -p cargo rustc --run "cargo test --manifest-path lol/engine/Cargo.toml --no-default-features && cargo test --manifest-path tft/engine/Cargo.toml --no-default-features"`
3. Python unit and golden suites: `python3 -m unittest`
4. TFT golden replays, both sets: `python3 -m tft.golden compare` and `python3 -m tft.golden compare --set 19`
5. Frontend and worker suites: `node lol/tests/test_ui.cjs && node tft/tests/test_ui.cjs`
