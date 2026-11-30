#!/usr/bin/env bash
# name: Refresh TFT data and builds
# schedule: every 6h at :41 (systemd user timer)
# Checks Riot's current patch and dated hotfixes for the default set
# (tft.DEFAULT_SET), applies unambiguous balance changes, and prepares
# champion builds, early-game planners, and compressed dashboard responses
# before activating them together. Before Riot publishes a set's notes, its
# PBE data is published labelled unverified once every unit fights.
# The dashboard serves only the last complete generation; opening it does
# not start TFT calculations. Unchanged calculations/responses are reused.
# Unrecognized changes retain the previous builds and report a review status.
# Logs: journalctl --user -u lol-tft-refresh
set -euo pipefail
cd "$(dirname "$0")/../.."

# No --set: the refresh follows tft.DEFAULT_SET, so changing sets is that one constant.
exec python3 cli.py tft refresh
