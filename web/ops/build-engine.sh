#!/usr/bin/env bash
# Builds the two Rust extensions in release mode and installs them inside
# their respective game packages: lol/engine -> lol/lol_engine.abi3.so and
# tft/engine -> tft/lol_tft.abi3.so. They land there rather than in
# site-packages because the nix Python env is immutable: Python imports
# them from the checkout alongside the rest of each game package.
#
#   web/ops/build-engine.sh [builds|tft] [--dev]    (default: both, release)
#
# --dev builds cargo's dev profile instead and installs it the same way. It
# is for iterating on engine code: unoptimized, so it compiles in seconds
# after an edit where the release build (fat LTO, one codegen unit) takes
# minutes, and it runs single fights and the test suites comfortably. The
# TFT engine computes the same bits either way (neither profile has
# fast-math or FMA: the golden fights and a sweep of every unit of both
# sets come out byte for byte the same); the builds engine has not been
# compared. Both profiles report the same SOURCE_HASH, which only covers the
# sources, so nothing downstream can tell a dev module from a release one:
# build without --dev before warming caches or measuring anything.
set -euo pipefail
cd "$(dirname "$0")/../.."

# pyo3's build script runs an interpreter to settle the ABI. Name it, so the
# answer never depends on what nix-shell happens to put on PATH.
export PYO3_PYTHON=/run/current-system/sw/bin/python3

which=both
profile=release
for arg in "$@"; do
  case "$arg" in
    builds|tft|both) which=$arg ;;
    --dev) profile=dev ;;
    *) echo "usage: $0 [builds|tft|both] [--dev]" >&2; exit 2 ;;
  esac
done

if [ "$profile" = dev ]; then
  cargo_flags=""
  target=debug
  # Debug info doubles the build's memory (about 3.4 GB against 2.0 GB for
  # the TFT engine) and quadruples the module, and a panic names its file
  # and line without it. Set CARGO_PROFILE_DEV_DEBUG yourself to keep it.
  export CARGO_PROFILE_DEV_DEBUG=${CARGO_PROFILE_DEV_DEBUG:-0}
else
  cargo_flags="--release"
  target=release
fi

# One engine build at a time on this host, across every checkout and
# worktree. A cold build holds gigabytes (AGENTS.md, Memory Budget) and
# several agents building at once in their own worktrees would not fit;
# later callers wait their turn here instead.
lock="${XDG_RUNTIME_DIR:-/tmp}/lol-analysis-engine-build.lock"
if command -v flock >/dev/null 2>&1; then
  exec 9>"$lock"
  if ! flock -n 9; then
    echo "another engine build is running on this host; waiting for it ..." >&2
    flock 9
  fi
fi

build() {  # build <crate dir> <lib name> <module file>
  local dir=$1 lib=$2 mod=$3
  # cargo is not installed system-wide; nix-shell fetches it from the store.
  if command -v cargo >/dev/null 2>&1; then
    cargo build $cargo_flags --manifest-path "$dir/Cargo.toml"
  else
    nix-shell -p cargo rustc --run "cargo build $cargo_flags --manifest-path $dir/Cargo.toml"
  fi
  # Swap the .so in atomically: an import racing the build sees the old
  # module or the new one, never a half-written file.
  cp "$dir/target/$target/lib$lib.so" "$mod.tmp"
  mv -f "$mod.tmp" "$mod"
}

if [ "$which" = both ] || [ "$which" = builds ]; then
  build lol/engine lol_engine lol/lol_engine.abi3.so
  python3 -c 'from lol import lol_engine; print("lol_engine", lol_engine.SOURCE_HASH)'
fi
if [ "$which" = both ] || [ "$which" = tft ]; then
  build tft/engine lol_tft tft/lol_tft.abi3.so
  python3 -c 'from tft import lol_tft; print("lol_tft", lol_tft.SOURCE_HASH)'
fi
if [ "$profile" = dev ]; then
  echo "dev profile installed: unoptimized, for iteration. Build without --dev before warming or measuring." >&2
fi
