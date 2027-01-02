# Release Units Contract

This contract describes the independent platform and CLI release lines. Read it
before changing release tags, GitHub workflows, GoReleaser outputs, installer/
updater discovery, platform images, or Helm rollout inputs.

## Release Intent

Release intent is expressed by tag namespace, not inferred from changed-file
path filters. GitHub does not apply path filters to tag pushes, and this mixed
Go/Vue repository does not add a monorepo release framework to infer intent.

| Release unit | Normal tag namespace | Published outputs | Excluded outputs |
| --- | --- | --- | --- |
| Platform | `vX.Y.Z` or `vX.Y.Z-prerelease` | Embedded frontend/backend artifacts, backend bundle, GHCR image, platform GitHub Release, Helm-consumed image tag | CLI artifacts |
| CLI | `ae-cli/vX.Y.Z` or `ae-cli/vX.Y.Z-prerelease` | Cross-platform CLI archives, checksum, CLI GitHub Release | Backend bundle, GHCR image, Helm rollout |

The frontend remains embedded in the backend platform delivery. It is not a
third independent release unit. A CLI-only change does not create a platform
tag or trigger a Helm rollout.

The [private rehearsal controller](../../deploy/ae-private-controller.md) uses a new candidate and a new integration branch in an approved private repository. CI checks the PR and the subsequent push to `ae-private/*/integration` separately. The [public rehearsal controller](../../deploy/ae-public-controller.md) requires a separate signed grant for this public repository and an exact pair of new refs. The public PR and the squash push to `ae-rehearsal/*/integration` each require the four standard hosted jobs, with package caches and credential persistence disabled. A branch creation cannot count as a landing. Both controllers keep the default branch read-only and grant no release, tagging, package or production authority.

## Documentation-only CI

For PRs targeting `main` and ordinary pushes to `main`, [CI](../../.github/workflows/ci.yml)
keeps all four required jobs. Each verifies the checkout and
[classifies the complete diff](../../test/ci-scope.py). PRs compare the tested
merge commit with its base. Pushes compare the commits before and after the
entire push.

The fast path applies only to a nonempty set of regular, non-executable
`.md` files at the repository root, anywhere under `docs/`, directly under
`deploy/`, or at `ae-cli/README.md` and `deploy/observability/README.md`.
Renames must qualify at both paths. Mixed changes, uncertain comparisons,
forced pushes and rehearsal branches run the full checks.

The **Docs only** summary means `deploy-static` passed the
[documentation policy](../../test/documentation-path-policy-test.sh).
Report the documentation check as passed and the builds and test suites as
skipped, even when all four jobs are green. Release workflows keep their own
validation.

## Platform Release

For staging and production, follow the
[release authorization rules](../../deploy/ae-delivery.md#发布授权与协调). AE requires no separate email
approval. Permission to test a staging candidate covers only the agreed tests
and environment. Publishing a platform tag or rolling out to production
requires authorization for that action.

The platform workflow accepts the normal `v*` namespace and explicitly excludes
the legacy `v*-cli.*` shape. It validates backend, frontend embedding, and
deploy assets; publishes the multi-architecture platform image and backend
bundle; and owns the repository-level latest release under normal operation.

Platform releases start at the current tip of `origin/main`. Before tagging,
verify the merged PR, the four successful CI jobs for the main push, and the
deployed commit's ancestry for the target. If the live history diverges,
reconcile it through a PR that preserves the original production commit.

The [platform workflow](../../.github/workflows/release.yml) checks the event
commit and checkout against the remote main tip. A pushed tag must resolve to
that commit. Manual dispatch runs from `main` and may create a missing tag at
the verified commit after validation. It cannot move an existing tag or
recreate one observed at preparation and deleted during validation.

All validation and publication jobs check out the same commit SHA. The
[source check](../../deploy/platform-release-source.sh) reads main and the
tag again before tagging and before each image or binary publication step.
If main has advanced, verify its new tip and use a fresh tag. Do not rerun
release workflows from older branches or tags. Platform artifacts exclude
the CLI.

## CLI Release

The CLI workflow accepts only semantic `ae-cli/v*` tags. Manual dispatch reruns
an already existing tag; it does not create one.

Before publication, the workflow:

1. Checks out the exact CLI tag.
2. Runs CLI and installer tests.
3. Builds only CLI archives and checksums through the CLI GoReleaser config.
4. Unpacks a Linux artifact and verifies that `ae-cli version` matches the tag
   after removing the `ae-cli/` namespace.
5. Creates the GitHub Release on the original namespaced tag with
   repository-latest disabled.

The workflow uses GoReleaser snapshot building plus explicit GitHub Release
creation so the OSS tool does not have to interpret the slash-prefixed tag as a
normal release version.

## CLI Discovery and Installation

The repository-level `/releases/latest` endpoint belongs to the platform line.
CLI installers and the self-updater list GitHub Releases in publication order,
select the first valid `ae-cli/v*` tag, and follow `Link: rel="next"` pagination
until one is found. A platform tag is never CLI latest.

Normal pinned installation accepts the `ae-cli/v*` namespace only. The
installer downloads assets and installer source from that exact tag. The
self-updater compares normalized CLI versions and invokes the installer only
from the official install location; Windows self-install remains a direction
to rerun the PowerShell installer.

## One-Time Bridge

`v0.2.0-cli.1` is the only legacy bridge exception. Its dedicated workflow:

- Accepts only that exact tag.
- Reuses the CLI-only build/test path.
- Publishes no backend bundle, image, or Helm input.
- Intentionally made the bridge repository latest so older CLIs that read only
  `/releases/latest` could install a version that understands `ae-cli/v*`.

The bridge is not a reusable CLI namespace and is not considered by current CLI
latest discovery. Any later normal platform release may and does reclaim
repository latest.

## Coordinated Changes

Platform and CLI versions are independent and do not imply compatibility by
sharing a number.

- A CLI that requires a new platform API states its minimum platform version.
- A platform change that breaks old CLIs states the minimum CLI or migration.
- When one side remains backward compatible, release that side first.
- When neither side is independently compatible, deliver a compatibility
  expansion first, then the platform and CLI releases in an explicit sequence.
- Capability or endpoint detection is preferred to broad version branching.

## Verification and Safety

- Platform tags cannot trigger the CLI workflow; CLI tags cannot trigger the
  platform workflow.
- The bridge tag cannot trigger platform image or backend-bundle publication.
- CLI releases explicitly remain outside repository latest and contain no
  image or deployment output.
- Artifact smoke checks verify the embedded version before publication.
- Release-workflow contract tests guard trigger, latest, artifact, installer,
  and bridge boundaries.
- Tag creation, GitHub Release publication, image publication, and Helm rollout
  remain explicit delivery actions. Documentation or CI validation alone does
  not authorize them.
