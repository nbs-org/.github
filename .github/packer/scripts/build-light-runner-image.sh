#!/usr/bin/env bash
set -euo pipefail

: "${NEBIUS_BUILDER_CREDENTIALS:?Configure the runner-image-build environment secret}"
[[ "$PARENT_ID" =~ ^project-[a-z0-9]+$ ]]
[[ "$SUBNET_ID" =~ ^vpcsubnet-[a-z0-9]+$ ]]
[[ "$RUNNER_VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
[[ "$RUNNER_SHA256_X64" =~ ^[[:xdigit:]]{64}$ ]]

umask 077
credentials_dir=$(mktemp -d "$RUNNER_TEMP/nebius-builder.XXXXXX")
trap 'rm -rf -- "$credentials_dir"' EXIT
printf '%s' "$NEBIUS_BUILDER_CREDENTIALS" > "$credentials_dir/credentials.json"
unset NEBIUS_BUILDER_CREDENTIALS
cat > "$credentials_dir/config.yaml" <<EOF
default: builder
profiles:
  builder:
    auth-type: service account
    parent-id: $PARENT_ID
    service-account-credentials-file-path: $credentials_dir/credentials.json
EOF

nebius_cli() {
    nebius --config "$credentials_dir/config.yaml" --profile builder --no-browser "$@"
}

build_label="${GITHUB_REPOSITORY_OWNER}.${GITHUB_REPOSITORY#*/}.na.${GITHUB_RUN_ID}.${GITHUB_RUN_ATTEMPT}"
cleanup_build() {
    local resource ids id
    for resource in instance disk; do
        ids=$(nebius_cli compute "$resource" list --parent-id "$PARENT_ID" --all --format json |
            jq -r --arg build "$build_label" '.items[]? | select(.metadata.labels.packer_build == $build) | .metadata.id') || return 1
        while IFS= read -r id; do
            if [[ -n "$id" ]]; then
                nebius_cli compute "$resource" delete --id "$id" >/dev/null || return 1
            fi
        done <<< "$ids"
    done
}

packer init github-runner.pkr.hcl
NEBIUS_IAM_TOKEN=$(nebius_cli iam get-access-token)
test -n "$NEBIUS_IAM_TOKEN"
printf '::add-mask::%s\n' "$NEBIUS_IAM_TOKEN"
build_status=0
NEBIUS_IAM_TOKEN="$NEBIUS_IAM_TOKEN" GITHUB_TOKEN='' PASSWORD_HASH='' \
    timeout --signal=INT --kill-after=8m 75m packer build \
    -var 'ENABLE_DEBUG_ACCESS=false' \
    -var "RUNNER_VERSION=$RUNNER_VERSION" \
    -var "RUNNER_SHA256_X64=$RUNNER_SHA256_X64" github-runner.pkr.hcl || build_status=$?
unset NEBIUS_IAM_TOKEN
cleanup_build
if (( build_status != 0 )); then
    exit "$build_status"
fi

image_id=$(jq -er '.builds[-1].artifact_id | select(test("^computeimage-[a-z0-9]+$"))' reports/manifest.json)
project_fingerprint=$(printf '%s' "$PARENT_ID" | sha256sum | cut -d ' ' -f 1)
nebius_cli compute image get --id "$image_id" --format json |
    jq -e --arg id "$image_id" --arg project "$PARENT_ID" --arg fingerprint "$project_fingerprint" \
        'select(.metadata.id == $id and .metadata.parent_id == $project and .status.state == "READY") |
        {image_id: .metadata.id, project_fingerprint: $fingerprint}' > "$RUNNER_TEMP/runner-image.json"
printf 'Built %s.\n' "$image_id" >> "$GITHUB_STEP_SUMMARY"
