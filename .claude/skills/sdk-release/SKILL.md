---
name: sdk-release
description: >
  Use when releasing anything from this repository: the Go modules (go/vX.Y.Z and the nested
  modules' tags), a Supervisor release (go/opampsupervisor/vX.Y.Z: GitHub Release archives with
  checksums and provenance), the collector extension, or the SDK packages for PyPI, npm, Maven
  Central and NuGet (sdk/vX.Y.Z). Covers tag naming, who pushes tags, scripts/sdk_release.py,
  native_dist.py, collector_release.py, the release.yml and registries.yml workflows, and how to
  check a release once it is out.
---

# Release the SDKs, the Supervisor and the collector extension

Every release starts from a tag: SDK and Go module tags on `main`, a Supervisor tag on `main` or on
a patch branch cut from the last Supervisor tag (section 3). Only the maintainer (`strawgate`)
creates tags. Prepare the commit, then hand over the command, one tag per call:
```bash
gh api repos/pydantic/opamp-clients/git/refs -f ref=refs/tags/go/opampsupervisor/vX.Y.Z -f sha=<full-sha>
```
Merges are squash merges. Public-repo rules: [`steward`](../steward/SKILL.md). Core releases are
not made here: see [`core-bump`](../core-bump/SKILL.md).

## 1. What each tag releases

| Tag | Workflow | What gets published |
|---|---|---|
| `go/vX.Y.Z` | none | the client module `github.com/pydantic/opamp-clients/go`, served by proxy.golang.org |
| `go/opampotel/vX.Y.Z`, `go/opampextension/vX.Y.Z` | none | those nested modules (the extension is used through an ocb manifest) |
| `go/opampsupervisor/vX.Y.Z` | `release.yml` | the module, plus a GitHub Release: six archives (linux, darwin, windows x amd64, arm64) with Cosign signatures, the deb, rpm, `.pkg` and `.msi` installers, `SHA256SUMS`, `SHA256SUMS.installers`, a provenance attestation per file; then `ghcr.io/pydantic/opamp-supervisor` |
| `sdk/vX.Y.Z` | `registries.yml` | PyPI, npm, Maven Central, NuGet, each from its own environment, only once `SDK_REGISTRIES` names it |
| `core/vX.Y.Z` | not here | the core release the lock pins |

The collector extension has no artifact of its own: it ships as the `go/opampextension` module. No
apt or yum repository is hosted (`packaging/publish.sh` exists; nothing runs it).

**Order across a core change**: the core's release, then the lock-bump PR here
([`core-bump`](../core-bump/SKILL.md)), then the SDK and Supervisor releases that ship it.
`release.yml` and `registries.yml` refuse a commit whose lock pins a core prerelease
(`X.Y.Z-dev.N`). While `main` pins one, SDK releases wait for the core's release, and a
Supervisor fix ships as a patch from the last Supervisor tag (section 3).

## 2. Go modules

1. In a PR, make every nested `go.mod` (`go/opampotel`, `go/opampextension`,
   `go/opampsupervisor`) `require github.com/pydantic/opamp-clients/go vX.Y.Z`, the version about
   to be tagged. Keep each `replace ... => ../`: consumers ignore it, but a `v0.0.0` require breaks
   them.
2. Check the merge commit's `opamp-core.lock.json` pins a core release, not a prerelease: the
   module embeds the core, and nothing refuses a Go tag on its own.
3. Tag the merge commit, the client first and the Supervisor last. Pushed with git, at most three
   tags per push (GitHub sends no push event for more):
   ```bash
   for t in go go/opampotel go/opampextension go/opampsupervisor; do git tag "$t/vX.Y.Z" <merge-sha>; done
   git push origin go/vX.Y.Z go/opampotel/vX.Y.Z go/opampextension/vX.Y.Z
   git push origin go/opampsupervisor/vX.Y.Z      # alone: it triggers release.yml
   ```
4. Check that the proxy serves them:
   ```bash
   for m in go go/opampotel go/opampextension go/opampsupervisor; do
     GOFLAGS=-mod=mod go list -m -json github.com/pydantic/opamp-clients/$m@vX.Y.Z; done
   ```
   The proxy caches a tag for good: a wrong tag is fixed by the next version, never by moving it.
   `go install` of the Supervisor is refused (its `go.mod` has a `replace`), which is why it ships
   as archives.

## 3. Supervisor release (release.yml)

### Which commit

From `main` when its lock pins a core release and everything on it since the last Supervisor
release should ship. Otherwise, cut a patch release from the last tag:

1. Land the fix on `main` in its own PR.
2. Branch from the last tag (`git switch -c supervisor-X.Y.Z go/opampsupervisor/vPREV`) and
   cherry-pick the fix. Add one commit, `Supervisor X.Y.Z: <what it fixes>`, with the CHANGELOG
   section (section 6). The branch never merges into `main`.
3. CI runs on `main` and PRs only, so dispatch it on the branch and wait for it to pass:
   `gh api -X POST repos/pydantic/opamp-clients/actions/workflows/ci.yml/dispatches -f ref=supervisor-X.Y.Z`.
4. Tag the branch head.
5. After the release, a PR to `main` adds the same CHANGELOG section and moves the fix's line out
   of `Unreleased`.

### The workflow

Runs on a `go/opampsupervisor/v*` tag, or by `workflow_dispatch` with `version` for a tag already
pushed (for when a push carried more than three tags and no event fired). Each matrix job checks
out the tag and runs `packaging/archive.sh` from the workflow's own commit. The release job writes
`SHA256SUMS`, attests, and creates the release (or replaces its assets on a rerun). The installers
build on a matching OS; `installers-only: true` adds them to an existing release. The `container`
job then pushes `ghcr.io/pydantic/opamp-supervisor:<version>` and `:latest` (amd64, arm64) from the
Linux archives, signed with Cosign and attested.

Build one archive locally:
```bash
VERSION=X.Y.Z GOOS=linux GOARCH=amd64 go/opampsupervisor/packaging/archive.sh   # -> packaging/dist/
```
Check a published release (use `gh api`: `gh release view/download` go through GraphQL):
```bash
gh api 'repos/pydantic/opamp-clients/releases/tags/go%2Fopampsupervisor%2FvX.Y.Z' --jq '[.assets[].name]'
curl -fsSLO https://github.com/pydantic/opamp-clients/releases/download/go%2Fopampsupervisor%2FvX.Y.Z/SHA256SUMS
curl -fsSLO https://github.com/pydantic/opamp-clients/releases/download/go%2Fopampsupervisor%2FvX.Y.Z/pydantic-opamp-supervisor_X.Y.Z_linux_amd64.tar.gz
sha256sum --check --ignore-missing SHA256SUMS
gh attestation verify pydantic-opamp-supervisor_X.Y.Z_linux_amd64.tar.gz --repo pydantic/opamp-clients
tar -xzf pydantic-opamp-supervisor_X.Y.Z_linux_amd64.tar.gz
./pydantic-opamp-supervisor_X.Y.Z_linux_amd64/otelcol components | grep -A1 'name: opamp'
docker buildx imagetools inspect ghcr.io/pydantic/opamp-supervisor:X.Y.Z
gh attestation verify oci://ghcr.io/pydantic/opamp-supervisor:X.Y.Z --repo pydantic/opamp-clients
```

## 4. Moving the collector pins

The extension and Supervisor are forks of contrib's `extension/opampextension` and
`cmd/opampsupervisor` at one release; ocb needs every component on that release.
```bash
python3 scripts/collector_release.py pins                  # every pin names one release
python3 scripts/collector_release.py latest --report-only  # whether contrib has a newer one
```
`latest` without `--report-only` fails when contrib is newer and prints the upstream files changed
since our release. Port that diff (`port vX.Y.Z`), then move every pin together (the `go.mod`
requires under `go/`, the ocb manifests, each `builder@vX` in CI, `archive.sh` and
docs/collector.md) in one PR.

The Collector the packages ship is pinned separately, in `packaging/contrib.json`: a new
`otelcol-contrib` release means new hashes there, each archive checked with `cosign verify-blob`
against its `.sigstore.json` first.

## 5. SDK packages (registries.yml)

The workflow publishes from an `sdk/vX.Y.Z` tag on `main` only; started by hand, it runs for the
tag it is started from. The manifests on `main` stay at `0.1.0`: the workflow stamps the tag's
version. Each registry's job runs in its own environment (`pypi`, `npm`, `maven`, `nuget`) and
uploads only once the repository variable `SDK_REGISTRIES` names it. A new registry or package name
needs the setup in
[docs/sdk-registries.md](../../../docs/sdk-registries.md#what-the-maintainer-sets-up-before-the-first-release).

What the workflow runs, in order (a PR touching it, the scripts, the poms or the lock runs it all at
0.0.0 as a dry run that uploads nothing):
```bash
python3 scripts/fetch_core.py fetch --all-platforms   # every platform's native library
python3 scripts/sdk_release.py stamp X.Y.Z            # every manifest at X.Y.Z, ours pinned exactly
python3 scripts/native_dist.py build                  # dist/native: runtimes/<rid>/native/, wheels/
python3 scripts/native_dist.py pack                   # dist/native/nuget (needs dotnet)
python3 scripts/native_dist.py check
python3 scripts/sdk_release.py pack                   # dist/sdk: otel wheel, npm tarballs, Maven jars (-Prelease: sources, javadoc), .NET plugin
python3 scripts/sdk_release.py check                  # all there, no sdist, no core sources, what Central requires of each pom
twine check --strict dist/native/wheels/*.whl dist/sdk/wheels/*.whl
# then, in the maven job, with the key imported:
python3 scripts/sdk_release.py bundle dist/sdk/maven central-bundle.zip   # Central's layout, .md5/.sha1/.asc
```
`native_dist.py check` fails with `0 Logfire.Fleet.Core.Native packages, not 1` until `pack` has
run. Don't run `stamp` in a working tree you'll commit from: it rewrites tracked manifests (and
drops npm's `private` flag). `bundle --unsigned` makes the bundle without signatures, as the dry
run does. `native_dist.py smoke` installs and runs the packages in Docker.

Each registry takes the packages in the order they pin each other (the core, the client, then
what is built on the client), and a rerun skips what a registry already has, so rerunning a
failed job fixes a partial upload. Maven Central takes one bundle for both artifacts.

To release: merge what ships, with its CHANGELOG section; check the lock on that commit pins a core
release; tag it `sdk/vX.Y.Z`; approve each environment's deployment. The Rust client is not
published. A bad version is fixed by the next one; docs/sdk-registries.md, "A bad release", says
how to keep users off it meanwhile.

## 6. After a release

- **CHANGELOG.md**: the release's lines move from `Unreleased` into `## <Package> X.Y.Z
  (YYYY-MM-DD)` (`## Supervisor X.Y.Z`, `## SDKs X.Y.Z`), whose first line names the tag and the
  core it carries, and for a patch release what it was cut from.
- **Docs that name a version**: the Supervisor's download and image examples in
  `docs/collector.md` and `go/opampsupervisor/packaging/README.md`.
- **The Logfire SDKs**: `logfire`'s `fleet` extra and `@pydantic/logfire-node`'s peer dependency
  accept `logfire-fleet-otel` within a version range. A new SDK minor needs both ranges raised, in
  pydantic/logfire and pydantic/logfire-js.

## 7. Tests

```bash
python3 -m unittest scripts/test_sdk_release.py scripts/test_collector_release.py \
  scripts/test_native_dist.py scripts/test_redact_mutants.py scripts/test_public_check.py
```

## Gotchas

- More than three tags in one `git push` fires no workflow; dispatch `release.yml` with `version`.
- A release is public at once, notes included. Notes describe this repository's code only.
- Registries keep every version for good, and a name on a registry can't be taken back: every
  scope or prefix (`logfire-fleet-*`, `@pydantic/logfire-fleet-*`, `dev.pydantic`, `Logfire.Fleet.*`) must
  be ours first.
