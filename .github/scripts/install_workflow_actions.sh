#!/usr/bin/env bash
set -euo pipefail

# Called from the NBS checkout, after checking out this CI repository separately.
test -d trusted-actions/.github/actions
test -d trusted-actions/.github/scripts
# PR-controlled config is data. Refuse paths that could redirect helper installation
# or cause trusted scripts to read configuration outside the source checkout.
test ! -L .github
test ! -L .github/config
if [ -d .github/config ]; then
    if [ -n "$(find .github/config -type l -print -quit)" ]; then
        echo "Source configuration must not contain symlinks" >&2
        exit 1
    fi
fi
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
