The [light runner image workflow](../workflows/build-light-runner-image.yaml)
builds the NBS image recipe on a private light runner in
`github-ci-scaleset-light`. The Flux repository dispatches the build and
reads `runner-image.json` from its successful run. Use a separate Nebius
service account for the `NEBIUS_BUILDER_CREDENTIALS` secret in the
`runner-image-build` environment. Restrict that environment to the main branch
and set `NEBIUS_BUILDER_PROJECT_ID` and `NEBIUS_BUILDER_SUBNET_ID` there.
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
4. Init packer
```
packer init .
```
