#!/usr/bin/env bash
set -euo pipefail

legacy_acl=$1
shift

# Prefix-scoped artifacts use the bucket's private access policy.
if [ -n "${S3_OBJECT_PREFIX:-}" ]; then
    exec aws s3 sync "$@"
fi
exec aws s3 sync --acl "$legacy_acl" "$@"
