The [runner image workflow](../workflows/build-runner-image.yaml)
builds the NBS image recipe on a private light runner in
`github-ci-scaleset-light`. The Flux repository dispatches the build and
reads `runner-image.json` from its successful run. It owns image promotion
and cleanup of older images in the runner family. The main-only
`runner-image-build` environment uses GitHub OIDC to authenticate as a
dedicated Nebius image-builder service account. Set
`NEBIUS_BUILDER_SERVICE_ACCOUNT_ID`, `NEBIUS_BUILDER_PROJECT_ID`, and
`NEBIUS_BUILDER_SUBNET_ID` in that environment.
For a build subnet in the shared VPC, set `NEBIUS_BUILDER_SECURITY_GROUP_ID`
to a group owned by the light project in that VPC that allows SSH from the
light runners. An empty value uses the VPC's default security group.
The workflow uses `packer init` to install the pinned upstream Nebius Packer
plugin. It authenticates to GitHub for plugin downloads in that step. Version
`0.0.9` accepts the build VM security group through
`network.security_groups`. [Nebius Packer plugin v0.0.9](https://github.com/nebius/packer-plugin-nebius/releases/tag/v0.0.9)
Set the repository Actions variable `OPERATOR_SSH_KEYS` to one or more OpenSSH
public keys, one per line. Comments are allowed. Leave out authorized-key
options. The image installs the keys for both `github` and `debug` and disables
SSH password authentication. `debug` can run commands as root through sudo
without a password. Network access to TCP/22 is managed separately.
The controller owns the JIT runner lifecycle. Packer owns its temporary build VM
and disk.

The image includes Soft-RoCE for RDMA tests. `soft-roce.service` creates
`rxe0` on the default IPv4 network interface at boot and removes it at shutdown.

When Flux supplies `copy_project_id`, the build workflow copies the verified
image to the heavy runner project through a temporary disk. The result includes
both image IDs for promotion.

For a manual build with the legacy debug login configuration:

1. Install packer https://developer.hashicorp.com/packer/tutorials/docker-get-started/get-started-install-cli
2. Obtain token:
```
export NEBIUS_IAM_TOKEN=$(nebius iam get-access-token)
export GITHUB_TOKEN=$(gh auth token)
```
3. Set environmental variables:
```
export ORG=ydb-platform
export TEAM=nbs_nebius
export PARENT_ID="<Nebius project ID>"
export SUBNET_ID="<Nebius subnet ID>"
export VM_USER_PASSWD=$(openssl passwd -6 -salt xyz  yourpass)
```
4. Run `PACKER_GITHUB_API_TOKEN="$GITHUB_TOKEN" packer init .` from
   `.github/packer`.
