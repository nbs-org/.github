# NBS CI on Nebius scale sets

Independent CI repository for NBS, adapted from `ydb-platform/nbs` revision
`e155e2a3c37d3765e4e13e5c8cb057a8b19d0f90`. Workflows, composite actions,
Python/JavaScript helpers and tests, reporting templates, policy examples,
image recipes, the yatool editor extension, and the pre-commit configuration
were copied from the local NBS checkout. The source repository is unchanged.

## Running builds

Dispatch [Build and test NBS](.github/workflows/build_and_test.yaml) in this
repository. `source_repository` and `source_ref` select the NBS repository and
branch, tag, or commit. Empty inputs use `NBS_REPOSITORY` and `NBS_REF` repository
variables, falling back to `ydb-platform/nbs` and `main`.

The [planner](.github/workflows/build_and_test_proxy.yaml) resolves the source
and workflow code to separate commit SHAs before splitting work. Each build
checks out the resolved source SHA, then installs this
repository's actions. The NBS revision's `.github/config` is retained, including
its muted-test list; an absent source config does not fall back to this copy's
mute list. Build and test run together in one job, including retries of the test command.

Nightly workflows use the configured NBS repository/ref.
[Check github workflow](.github/workflows/pr-github-actions.yaml) tests changes
to this CI repository against the configured NBS source and produces Actions
results and S3 reports. The resource-mirror workflow checks out NBS separately
and produces a patch for that source checkout.

These workflows do not subscribe to events in another repository. To test an
NBS change, dispatch `build_and_test.yaml` with its repository and commit SHA.
Nested `workflow_call` files are internal to this repository; calling them
directly from NBS would require an explicit CI-repository checkout contract.

The [NBS App CI entry point](.github/workflows/pr.yaml) is dispatched by
the separate `nbs-org/github-integration` App for source NBS PRs. It validates the
numeric App actor, exact workflow release and source commits, a bounded typed plan,
and first-run-only execution. Configure `NBS_CI_APP_BOT_ID` and protect the workflow
release tag before enabling it. Set `NBS_CI_SOURCE_REPOSITORY` for installations
that dispatch from a source other than `ydb-platform/nbs`. The App owns source
checks, plaque comments and approval;
these workflows receive neither its private key nor its source write token.

`pr.yaml` runs component/sanitizer/large-test/ARM builds and workflow, shell,
Python, and JavaScript validation. It calls `pre-commit.yaml` and the shared
ya build/test workflow directly. The App path uses at most six unsplit build
workloads, with two parallel workloads, and separately scoped
`NBS_CI_CACHE_READ_USERNAME`/`NBS_CI_CACHE_READ_PASSWORD` secrets. It shares the
normal build matrix when workflow validation also matches. Native Actions reruns
are denied in execution jobs; request a new attempt through the App's `recheck`
label. Existing manual/nightly workflows keep their own entry points and planner.
The smoke workflow remains available while installations switch their pinned
dispatch entry point to `pr.yaml`.

## Controller and runner setup

Deploy `nebius-scaleset` separately with GitHub scope covering this repository
and both exact scale-set names:

| Scale set | Jobs |
| --- | --- |
| `light-x86_64-22.04` | Planning, CI checks, approvals, PR/nightly polling, resource mirroring |
| `heavy-x86_64-22.04` | NBS build/test, heavy-report rendering/indexing |

Each `runs-on` selects one scale-set name. The controller owns JIT registration,
VMs, disks, per-VM S3 keys, TTL/draining, and cleanup. Workflows receive no
controller compute or key-management credentials. Thread counts use the CPUs
actually available to the runner: all CPUs for builds, at most one test worker
per four CPUs (six for large tests), with at least one worker.

Use prepared Ubuntu 22.04 x86-64 NBS runner images with AWS CLI, Python, GNU
utilities, build/test dependencies, and the image-installed cleanup/log hooks.
The retained [Packer recipe](.github/packer/README.md) is separate image tooling.
The ARM Grace workflow cross-compiles on x86 and does not run ARM tests.

Keep the controller's admitted job-duration budget at least as long as the
longest enabled job, plus its separate completion margin. Build/test jobs allow
480 minutes; the inherited nightly-result collector allows 540 minutes, so
enabling it requires at least a 9-hour `s3.job_runtime_budget`. This is separate
from the 24-hour drain threshold. Polling stays on light runners so it cannot
hold the heavy capacity needed by the jobs it awaits.

The example controller deployment has not established live tenant behavior.
Verify image startup, effective storage permissions, uploads, JIT one-job
retirement and cleanup in an isolated deployment before enabling the schedules.

## Repository settings

| Setting | Purpose |
| --- | --- |
| `NBS_REPOSITORY`, `NBS_REF` variables | Default source repository and revision |
| `NBS_READ_TOKEN` secret, optional | Read-only access to private NBS source/submodules; public source uses `github.token` |
| `POOLED_LIGHT_AWS_BUCKET`, `POOLED_HEAVY_AWS_BUCKET` | Existing light/heavy artifact buckets; variable names retained for migration |
| `POOLED_LIGHT_AWS_ENDPOINT`, `POOLED_HEAVY_AWS_ENDPOINT` | Must match the controller-provided S3 endpoint |
| `POOLED_LIGHT_AWS_WEBSITE_SUFFIX`, `POOLED_HEAVY_AWS_WEBSITE_SUFFIX` | Public report URL suffixes |
| `POOLED_HEAVY_BAZEL_REMOTE_CACHE_URL` | Existing remote build cache |
| `REMOTE_CACHE_USERNAME`, `REMOTE_CACHE_PASSWORD` secrets | Workload cache credentials |
| `SYNC_TO_S3` | Existing test action's upload control |
| `NEBIUS_SPLIT_RUNNERS` and sanitizer variants | Existing component workload splitting controls |
| `NBS_CI_APP_BOT_ID`, `NBS_CI_SOURCE_REPOSITORY` | App bot ID and allowed source for the App PR workflow |
| `GH_PERSONAL_ACCESS_TOKEN` secret | Existing org-membership, approval and optional nightly dispatch/collection APIs; not runner registration |
| `LABELS_ALLOWED_TO_TRIGGER_PR_CHECKS` | JSON array of labels allowed to trigger checks, such as `ok-to-test` and `recheck` |
| `APPROVAL_ORG`, `APPROVAL_LEFT_TEAM`, `APPROVAL_RIGHT_TEAM` | Approval-team lookup; defaults to this repository's owner and the copied `nbs_nebius`/`nbs_yandex` slugs |

Review the copied [approval rules](.github/workflows/approvals.yaml) and
[policy examples](.github/policy/README.md) for the destination organization.
Source actor IDs, approval exemptions and bypass IDs are retained as explicit
migration inputs. Policy JSON files are disabled examples and are not applied
by CI. No GitHub settings or secrets are provisioned by this copy.

The S3 action consumes `AWS_SHARED_CREDENTIALS_FILE`, `AWS_REGION`, and
`AWS_ENDPOINT_URL_S3` supplied by the controller. It validates private file
permissions, creates only nonsecret AWS configuration in `RUNNER_TEMP`, and
rejects static environment credentials or a conflicting endpoint/region.
Do not supply the old `POOLED_*_AWS_KEY_ID`, `POOLED_*_AWS_SECRET_KEY`, or
`*_NEBIUS_CONFIG_YAML` secrets. It neither rewrites the credential file nor
lists all account buckets.

Storage grants must cover the preserved NBS layout:
`<CI repository>/<workflow>/<run>/<attempt>/...` and
`reports/<CI repository>/<workflow file>/<run>/<attempt>/...`. The controller's
sample `light/` and `heavy/` prefixes do not automatically authorize these
paths. Grant each storage identity the required bucket/prefix operations.
The optional nightly collector on light needs read access to heavy summaries;
the heavy renderer/indexer needs heavy-report read/write and index-retention
delete access. Mirroring uploads needs access to `nbs-yatool-resources`.
Existing uploads use public-read object ACLs and website URLs. Verify those
tenant capabilities and grants explicitly; none is changed by this repository.

## Migration differences

The old `on_demand`, `pooled`, and `hybrid` build entrypoints are replaced by
`build_and_test.yaml` and `scaleset_build_and_test_ya.yaml`. Their workload
splitting, sanitizer variants, retries, reports, traces, and cache behavior are
retained. Legacy scheduling labels/configuration map to one scale-set workload
instead of duplicating jobs. `NEBIUS_SCHEDULING_TYPE`, per-workflow VM presets,
and `allow_downgrade` no longer select infrastructure; configure profiles in
the controller.

Excluded: `orchestrator*.yaml`, `scheduler.yaml`, `packer.yaml`,
`nightly-packer-build.yaml`, their VM create/remove/populate actions, Python
runner/pool/TTL managers, registration-token cloud-init, and the legacy
Ansible/bastion deployment. Image recipes and their helper scripts remain,
but there is no workflow-driven image build or runner smoke-VM creation.

Scale-set workflow correlation uses the optional bounded `scaleset-trace`
helper. Existing ya/workflow HTML trace reports are retained; see the
[workflow notes](.github/workflows/README.md). Missing guest telemetry does not
fail a build, and a workflow result does not confirm controller-side cleanup.

## Local verification

Python 3.10 or newer, Node, GNU `find`/`tar`, and the pinned workflow lint tools
from [github-release-tools.txt](.github/packer/scripts/github-release-tools.txt)
are required. No test command below starts a controller or creates cloud VMs.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r .github/scripts/requirements.txt \
  -r .github/packer/scripts/requirements_dev.txt
PYTHONPATH=.github python -m pytest -q .github/scripts
node .github/scripts/tracing/trace_report_js_test.js
node .github/vscode-yatool-extension/test/run-tests.js
black --check .github
actionlint -config-file .github/actionlint.yml -shellcheck= -pyflakes=
python .github/scripts/shell_extractor.py
bash .github/scripts/list_shell_files.sh | xargs -0 shellcheck -e SC2155,SC2086
PYTHONPATH=.github python -m scripts.policy.validate
```

On macOS, put GNU `find` and `tar`, plus the virtual environment's `python3`,
ahead of system tools on `PATH`. Generated Python caches, shell extracts, local
environments, and test results are ignored. Local tests do not establish live
GitHub dispatch, NBS compilation, Nebius provisioning, or storage permissions.
