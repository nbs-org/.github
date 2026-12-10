The [light runner image workflow](../workflows/build-light-runner-image.yaml)
builds the NBS image recipe on a private light runner in
`github-ci-scaleset-light`. The Flux repository dispatches the build and
reads `runner-image.json` from its successful run. The main-only
`runner-image-build` environment uses GitHub OIDC to authenticate as a
dedicated Nebius image-builder service account. Set
`NEBIUS_BUILDER_SERVICE_ACCOUNT_ID`, `NEBIUS_BUILDER_PROJECT_ID`, and
`NEBIUS_BUILDER_SUBNET_ID` in that environment.
For a build subnet in the shared VPC, set `NEBIUS_BUILDER_SECURITY_GROUP_ID`
to a group owned by the light project in that VPC that allows SSH from the
light runners. An empty value uses the VPC's default security group.
The workflow builds and installs the Nebius Packer plugin from a pinned
commit in the [nbs-org fork](https://github.com/nbs-org/packer-plugin-nebius).
Set `OPERATOR_SSH_PUBLIC_KEY` to one OpenSSH public key without a comment or
options. The image installs this key for both `github` and `debug` and disables
SSH password authentication. `debug` can run commands as root through sudo
without a password. Network access to TCP/22 is managed separately.
The controller owns the JIT runner lifecycle. Packer owns its temporary build VM
and disk.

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
4. Check out the plugin commit pinned in the workflow. From that checkout,
   build and install the plugin.

   ```sh
   go build -trimpath \
     -ldflags '-X github.com/hashicorp/packer-plugin-nebius/version.Version=0.0.9' \
     -o ./packer-plugin-nebius .
   packer plugins install --path ./packer-plugin-nebius github.com/nbs-org/nebius
   ```

5. Run `packer init .` from `.github/packer`.
