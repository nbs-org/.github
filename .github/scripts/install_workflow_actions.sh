#!/usr/bin/env bash
set -euo pipefail

# Called from the NBS checkout, after checking out this CI repository separately.
test -d trusted-actions/.github/actions
test -d trusted-actions/.github/scripts
source_config=$(mktemp -d)
trap 'rm -rf "$source_config"' EXIT
if [ -d .github/config ]; then
    cp -a .github/config "$source_config/config"
fi
rm -rf .github
cp -a trusted-actions/.github .github
# Muted tests belong to the exact NBS revision being tested.
rm -rf .github/config
mkdir -p .github/config
if [ -d "$source_config/config" ]; then
    cp -a "$source_config/config/." .github/config/
fi
rm -rf trusted-actions
