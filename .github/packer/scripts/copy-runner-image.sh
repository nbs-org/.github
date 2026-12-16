#!/usr/bin/env bash
set -euo pipefail

source_project=$1
source_image=$2
destination_project=$3
shift 3

[[ "$source_project" =~ ^project-[a-z0-9]+$ ]]
[[ "$source_image" =~ ^computeimage-[a-z0-9]+$ ]]
[[ "$destination_project" =~ ^project-[a-z0-9]+$ && "$destination_project" != "$source_project" ]]

cli=(nebius "$@" --no-browser --no-check-update --no-progress --timeout 20m --format json)
family=ubuntu22.04-nbs-org-github-ci
source=$("${cli[@]}" compute image get --id "$source_image")
minimum_size=$(jq -er --arg project "$source_project" --arg family "$family" '
  select(.metadata.parent_id == $project and .spec.image_family == $family and
         .spec.cpu_architecture == "AMD64" and .status.state == "READY") |
  .status.min_disk_size_bytes | select(tonumber > 0)
' <<< "$source")

name="nbs-runner-copy-$source_image"
disk_id=$("${cli[@]}" compute disk list --all --parent-id "$destination_project" |
  jq -er --arg name "$name" --arg source "$source_image" '
    [.items[]? | select(.metadata.name == $name)] |
    if length == 0 then ""
    elif length == 1 and .[0].metadata.labels["runner-source-image"] == $source then .[0].metadata.id
    else error("Existing copy disk does not belong to this runner image")
    end
  ')
trap 'if [[ -n "$disk_id" ]]; then "${cli[@]}" compute disk delete --id "$disk_id" >/dev/null || exit 1; fi' EXIT

existing=$("${cli[@]}" compute image list --all --parent-id "$destination_project" |
  jq -ce --arg name "$name" '[.items[]? | select(.metadata.name == $name)] | first // {}')
if [[ "$existing" != '{}' ]]; then
  jq -er --arg family "$family" --arg version "$source_image" \
    'select(.spec.image_family == $family and .spec.version == $version and .status.state == "READY") | .metadata.id' <<< "$existing"
  exit
fi

if [[ -z "$disk_id" ]]; then
  disk_id=$("${cli[@]}" compute disk create --parent-id "$destination_project" \
    --name "$name" --type network_ssd --size-bytes "$minimum_size" --source-image-id "$source_image" \
    --labels "runner-source-image=$source_image" | jq -er '.metadata.id')
fi

"${cli[@]}" compute image create --parent-id "$destination_project" \
  --name "$name" --source-disk-id "$disk_id" --cpu-architecture amd64 \
  --image-family "$family" --image-family-human-readable 'Ubuntu 22.04 nbs-org GitHub runner' \
  --version "$source_image" |
  jq -er --arg project "$destination_project" --arg family "$family" '
    select(.metadata.parent_id == $project and .spec.image_family == $family and
           .status.state == "READY") | .metadata.id
  '
