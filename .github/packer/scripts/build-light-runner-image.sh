#!/usr/bin/env bash
set -euo pipefail

[[ "$PARENT_ID" =~ ^project-[a-z0-9]+$ ]]
[[ "$SUBNET_ID" =~ ^vpcsubnet-[a-z0-9]+$ ]]
[[ "$NEBIUS_BUILDER_SERVICE_ACCOUNT_ID" =~ ^serviceaccount-[a-z0-9]+$ ]]
[[ "$RUNNER_VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
[[ "$RUNNER_SHA256_X64" =~ ^[[:xdigit:]]{64}$ ]]
ssh_key_pattern='^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(256|384|521)) [A-Za-z0-9+/=]+$'
if [[ ! "${OPERATOR_SSH_PUBLIC_KEY:-}" =~ $ssh_key_pattern ]]; then
    echo 'Set OPERATOR_SSH_PUBLIC_KEY to one OpenSSH public key without a comment or options.' >&2
    exit 1
fi

umask 077
credentials_dir=$(mktemp -d "$RUNNER_TEMP/nebius-builder.XXXXXX")
trap 'rm -rf -- "$credentials_dir"' EXIT
printf '%s\n' "$OPERATOR_SSH_PUBLIC_KEY" > "$credentials_dir/operator.pub"
ssh-keygen -lf "$credentials_dir/operator.pub" >/dev/null
OPERATOR_SSH_KEY_B64=$(base64 -w 0 "$credentials_dir/operator.pub")
printf '::add-mask::%s\n' "$OPERATOR_SSH_KEY_B64"
unset OPERATOR_SSH_PUBLIC_KEY
cat > "$credentials_dir/config.yaml" <<EOF
default: builder
profiles:
  builder:
    auth-type: service account
    parent-id: $PARENT_ID
    service-account-id: $NEBIUS_BUILDER_SERVICE_ACCOUNT_ID
    federated-subject-credentials-file-path: $credentials_dir/oidc.jwt
EOF

refresh_github_oidc_token() {
    printf 'Authorization: Bearer %s\n' "$ACTIONS_ID_TOKEN_REQUEST_TOKEN" |
        curl --fail --silent --show-error --header @- "$ACTIONS_ID_TOKEN_REQUEST_URL&audience=sts.nebius.com" |
        jq -er '.value | select(type == "string" and length > 0)' > "$credentials_dir/oidc.jwt"
    # Report the subject only. It must match the Nebius binding for this environment.
    python3 - "$credentials_dir/oidc.jwt" <<'PY'
import base64
import json
import sys
from pathlib import Path

payload = Path(sys.argv[1]).read_text().split(".")[1]
claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
print(f"GitHub OIDC subject: {claims['sub']}")
PY
}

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
refresh_github_oidc_token
NEBIUS_IAM_TOKEN=$(nebius_cli iam get-access-token)
test -n "$NEBIUS_IAM_TOKEN"
printf '::add-mask::%s\n' "$NEBIUS_IAM_TOKEN"
build_status=0
NEBIUS_IAM_TOKEN="$NEBIUS_IAM_TOKEN" OPERATOR_SSH_KEY_B64="$OPERATOR_SSH_KEY_B64" GITHUB_TOKEN='' PASSWORD_HASH='' \
    env -u ACTIONS_ID_TOKEN_REQUEST_TOKEN -u ACTIONS_ID_TOKEN_REQUEST_URL \
    timeout --signal=INT --kill-after=8m 75m packer build \
    -var 'ENABLE_DEBUG_ACCESS=false' \
    -var "RUNNER_VERSION=$RUNNER_VERSION" \
    -var "RUNNER_SHA256_X64=$RUNNER_SHA256_X64" github-runner.pkr.hcl || build_status=$?
unset NEBIUS_IAM_TOKEN
refresh_github_oidc_token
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
