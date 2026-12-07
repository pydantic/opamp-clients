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

Every release here starts from a tag: an SDK or Go module tag on `main`, a Supervisor tag on
`main` or on a patch branch cut from the last Supervisor tag (section 3). **Only the maintainer
(`strawgate`) creates tags**: sessions get HTTP 403 on `git push` of a tag and on `POST git/refs`.
Never work around it. Prepare the commit, then give the maintainer the exact command, one tag per
call, which needs no local checkout:
```bash
gh api repos/pydantic/opamp-clients/git/refs -f ref=refs/tags/go/opampsupervisor/vX.Y.Z -f sha=<full-sha>
```
Merges here are squash merges only, and a merge or release needs the maintainer's own words in the thread that does it. Never open
an issue in this repository; track release work where the steward skill says. Public-repo rules:
[`steward`](../steward/SKILL.md). Core releases are not made here: see [`core-bump`](../core-bump/SKILL.md).

## 1. What each tag releases

| Tag | Workflow | What gets published |
|---|---|---|
| `go/vX.Y.Z` | none | the client module `github.com/pydantic/opamp-clients/go`, served by proxy.golang.org |
| `go/opampotel/vX.Y.Z`, `go/opampextension/vX.Y.Z` | none | those nested modules (the extension is used through an ocb manifest) |
| `go/opampsupervisor/vX.Y.Z` | `release.yml` | the module, plus a GitHub Release: six archives (linux, darwin, windows x amd64, arm64), `SHA256SUMS`, a provenance attestation per archive |
| `sdk/vX.Y.Z` | `registries.yml` | PyPI, npm, Maven Central, NuGet, each from its own environment, only once `SDK_REGISTRIES` names it |
| `core/vX.Y.Z` | not here | the core release the lock pins; never cut by a session in this repository |

The collector extension has no artifact of its own: it ships as the `go/opampextension` module.
The Supervisor's release also carries its installers (deb, rpm, `.pkg`, `.msi`, with
`SHA256SUMS.installers`), a Cosign signature per archive, and the container image
`ghcr.io/pydantic/opamp-supervisor`. No apt or yum repository is hosted yet
(`packaging/publish.sh` exists, nothing runs it).

**The order across a core change**: the core's release, then the lock-bump PR here
([`core-bump`](../core-bump/SKILL.md)), then the SDK and Supervisor releases that ship it.
`release.yml` and `registries.yml` refuse a commit whose lock pins a core prerelease
(`X.Y.Z-dev.N`), so while `main` pins one, an SDK release waits for the core's release, and a
Supervisor fix ships as a patch from the last Supervisor tag (section 3).

## 2. Go modules

1. In a PR, make every nested `go.mod` (`go/opampotel`, `go/opampextension`,
   `go/opampsupervisor`) `require github.com/pydantic/opamp-clients/go
   vX.Y.Z`, the version about to be tagged. Keep each
   `replace ... => ../`: consumers ignore it, but a `v0.0.0` require breaks them. See
   [docs/sdk-registries.md](../../../docs/sdk-registries.md) (Go row). Squash-merge on the maintainer's line.
2. Check the merge commit's `opamp-core.lock.json` pins a core **release**, not a prerelease
   (`X.Y.Z-dev.N`): the module embeds the core, and nothing refuses a Go tag on its own (the
   Supervisor's `release.yml` and `registries.yml` do refuse). If it pins a prerelease, the core's
   release and a lock bump to it come first.
3. Hand the maintainer the tags for the merge commit, at most three per push (GitHub sends no push event
   for more), the client first and the Supervisor alone:
   ```bash
   git fetch origin main
   for t in go go/opampotel go/opampextension go/opampsupervisor; do git tag "$t/vX.Y.Z" <merge-sha>; done
   git push origin go/vX.Y.Z go/opampotel/vX.Y.Z go/opampextension/vX.Y.Z
   git push origin go/opampsupervisor/vX.Y.Z      # alone: it triggers release.yml
   ```
4. Check that the proxy serves them (each prints Path, Version, Time):
   ```bash
   for m in go go/opampotel go/opampextension go/opampsupervisor; do
     GOFLAGS=-mod=mod go list -m -json github.com/pydantic/opamp-clients/$m@vX.Y.Z; done
   ```
   The proxy caches a tag for good: a wrong tag is fixed by the next version, never by moving it.
   `go install` of the Supervisor stays refused (its `go.mod` has a `replace`), which is why it
   ships as archives.

## 3. Supervisor release (release.yml)

### Which commit

From `main` when its lock pins a core release and everything on it since the last Supervisor
release is meant to ship. Otherwise (main pins a core prerelease, or carries changes not ready to
ship), a patch release is cut from the last tag, as 0.10.1 to 0.10.4 were:

1. Land the fix on `main` in its own PR as usual (or, when it can't merge first, in parallel).
2. Branch from the last tag, e.g. `git switch -c claude/supervisor-X.Y.Z go/opampsupervisor/vPREV`
   (fetch the tag first), and cherry-pick the fix. Add one commit titled
   `Supervisor X.Y.Z: <what it fixes>` carrying the CHANGELOG section (below); its body names the
   previous version and the PRs it takes. Nothing from this branch merges into `main`.
3. CI runs on `main` and PRs only: dispatch it on the branch,
   `gh api -X POST repos/pydantic/opamp-clients/actions/workflows/ci.yml/dispatches -f ref=claude/supervisor-X.Y.Z`,
   and wait for it to pass.
4. Hand the maintainer the `gh api .../git/refs` line above with the branch head's full SHA.
5. After the release, a PR to `main` adds the same CHANGELOG section (below `Unreleased`; the
   fix's own line moves out of `Unreleased` into it).

The section's first line says what it is cut from and what it carries, e.g.
"`go/opampsupervisor/vX.Y.Z`: X.Y.W and one Windows installer fix, cut from the X.Y.W tag so it
carries nothing else from main. Same Collector and core as X.Y.0."

### The workflow

On a `go/opampsupervisor/v*` tag push, or `workflow_dispatch` with `version` for a tag already
pushed (the fix when the push carried more than three tags and no event fired). Each matrix job
checks out the tag, takes `packaging/archive.sh` from the workflow's own commit (so v0.1.0, which
predates the script, still builds), and runs it; the release job writes `SHA256SUMS`, attests, and
creates the release (or `--clobber`s the assets on a rerun). Build one archive locally (from the
script's header; not run in the sandbox):
```bash
VERSION=0.1.0 GOOS=linux GOARCH=amd64 go/opampsupervisor/packaging/archive.sh   # -> packaging/dist/
```
Check a published one (done for 0.1.0: checksum OK, attestation verifies, `otelcol components`
lists the `opamp` extension):
```bash
gh api 'repos/pydantic/opamp-clients/releases/tags/go%2Fopampsupervisor%2Fv0.1.0' --jq '[.assets[].name]'
curl -fsSLO https://github.com/pydantic/opamp-clients/releases/download/go%2Fopampsupervisor%2Fv0.1.0/SHA256SUMS
curl -fsSLO https://github.com/pydantic/opamp-clients/releases/download/go%2Fopampsupervisor%2Fv0.1.0/pydantic-opamp-supervisor_0.1.0_linux_amd64.tar.gz
sha256sum --check --ignore-missing SHA256SUMS
gh attestation verify pydantic-opamp-supervisor_0.1.0_linux_amd64.tar.gz --repo pydantic/opamp-clients
tar -xzf pydantic-opamp-supervisor_0.1.0_linux_amd64.tar.gz
./pydantic-opamp-supervisor_0.1.0_linux_amd64/otelcol components | grep -A1 'name: opamp'
```
Use REST (`gh api`): `gh release view` and `gh release download` go through GraphQL and get 403
in sessions. The archives are ~42-48 MB each.

The release also builds the installers on a matching OS (`installers-only: true` on a dispatch
adds them to an existing release, keeping its archives) and signs each archive with Cosign
(`<archive>.sigstore.json`). After the release, the `container` job pushes
`ghcr.io/pydantic/opamp-supervisor:<version>` and `:latest` (amd64, arm64) from the Linux archives (`packaging/container/build.sh`), signs it with
Cosign and attests it. CI's packages job already runs the image (`container_test.go`). Check a
published one:
```bash
docker buildx imagetools inspect ghcr.io/pydantic/opamp-supervisor:0.8.0
gh attestation verify oci://ghcr.io/pydantic/opamp-supervisor:0.8.0 --repo pydantic/opamp-clients
```

## 4. Before moving the collector pins

The extension and Supervisor are forks of contrib's `extension/opampextension` and
`cmd/opampsupervisor` at one release; ocb needs every component on that release.
```bash
python3 scripts/collector_release.py pins                  # "every pin names contrib v0.164.1" (offline)
python3 scripts/collector_release.py latest --report-only  # "contrib v0.164.1 is the newest release" (~1 s)
```
`latest` without `--report-only` fails when contrib is newer and prints the upstream files changed
since our release: port that diff, then move every pin together (the `go.mod` requires under `go/`,
the ocb manifests, each `builder@vX` in CI, `archive.sh` and docs/collector.md), in one PR.

## 5. SDK packages (registries.yml)

Released this way: 0.1.0 to 0.2.1 (0.2.0 renamed the packages `logfire-fleet-*`). The manifests on
`main` stay at `0.1.0`: the workflow stamps the tag's version at release time. The workflow
publishes from an `sdk/vX.Y.Z` tag on `main` only: by hand it takes no version and
runs only when started from such a tag (Use workflow from: the tag). Each registry's job runs in
its own environment (`pypi`, `npm`, `maven`, `nuget`), and uploads only once the repository
variable `SDK_REGISTRIES` names it. Before the first release, the maintainer sets up what
[docs/sdk-registries.md](../../../docs/sdk-registries.md#what-the-maintainer-sets-up-before-the-first-release)
lists; it was done for 0.2.0 (all four registries publish). It matters again only for a new
registry or a new package name. In short:
- GitHub: the four environments, each limited to `sdk/v*` tags with a required reviewer; in
  `maven` the secrets `MAVEN_CENTRAL_USERNAME`, `MAVEN_CENTRAL_PASSWORD`, `MAVEN_GPG_PRIVATE_KEY`
  and `MAVEN_GPG_PASSPHRASE`; in `nuget` the variable `NUGET_USER`; `SDK_REGISTRIES`; and a tag
  ruleset.
- PyPI: three pending trusted publishers.
- npm: the `@pydantic` organization, a first publish by hand of each package, then a trusted
  publisher on each.
- Maven Central: the `dev.pydantic` namespace verified, a user token, and a GPG key on a public
  keyserver.
- NuGet: the `Logfire.Fleet` prefix reserved, and a trusted publishing policy.

Sessions can't read Actions variables, environments or secrets (403): ask the maintainer what is
set up rather than assuming.

What the workflow runs, in order (a PR touching it, the scripts, the poms or the lock runs it all at
0.0.0 as a dry run that uploads nothing):
```bash
python3 scripts/fetch_core.py fetch --all-platforms   # every platform's native library
python3 scripts/sdk_release.py stamp X.Y.Z            # every manifest at X.Y.Z, ours pinned exactly
python3 scripts/native_dist.py build                  # dist/native: runtimes/<rid>/native/, wheels/ (~8 s here)
python3 scripts/native_dist.py pack                   # dist/native/nuget (needs dotnet)
python3 scripts/native_dist.py check
python3 scripts/sdk_release.py pack                   # dist/sdk: otel wheel, npm tarballs, Maven jars (-Prelease: sources, javadoc), .NET plugin
python3 scripts/sdk_release.py check                  # all there, no sdist, no core sources, what Central requires of each pom
twine check --strict dist/native/wheels/*.whl dist/sdk/wheels/*.whl
# then, in the maven job, with the key imported:
python3 scripts/sdk_release.py bundle dist/sdk/maven central-bundle.zip   # Central's layout, .md5/.sha1/.asc
```
Locally, `native_dist.py build` works after `fetch --all-platforms`; `check` then fails with
`0 Logfire.Fleet.Core.Native packages, not 1` until `pack` has run, which needs the .NET SDK
(refused in the sandbox: CI only). Don't run `stamp` in a working tree you'll commit from: it
rewrites tracked manifests (and drops npm's `private` flag). Its behavior is covered by the tests.
`bundle --unsigned` makes the bundle without signatures, as the dry run does.
`native_dist.py smoke` installs and runs the packages in Docker.

Each registry takes the packages in the order they pin each other (the core, the client, then
what is built on the client), and a rerun skips what a registry already has, so rerunning a
failed job is the fix for a partial upload. Maven Central takes one bundle for both artifacts.

Release: merge what ships (with the CHANGELOG section, below), check the lock on that commit pins
a core release, then the maintainer creates `sdk/vX.Y.Z` on it (the `gh api .../git/refs` line
above, or `git push origin sdk/vX.Y.Z` alone) and approves each environment's deployment. Go has
nothing to upload (section 2), and the Rust client is not published. A bad version is fixed by the next one; how to keep users off it meanwhile, per
registry: docs/sdk-registries.md, "A bad release".

## 6. After a release

- **CHANGELOG.md**: the release's lines move from `Unreleased` into `## <Package> X.Y.Z
  (YYYY-MM-DD)` (e.g. `## Supervisor 0.10.4`, `## SDKs 0.2.1`), with a first line naming the tag
  and the core it carries. For a release from `main`, in the PR that ships it; for a patch branch,
  in the branch's release commit and a PR to `main` afterwards.
- **Docs that name a version**: the Supervisor's download and image examples in
  `docs/collector.md` and `go/opampsupervisor/packaging/README.md` move to the new version.
- **The Logfire SDKs** take the SDK packages within a range: `logfire`'s `fleet` extra pins
  `logfire-fleet-otel` (`>= 0.2.1, < 0.3` for 0.2.x), and `@pydantic/logfire-node` has a peer
  range on `@pydantic/logfire-fleet-otel` (`^0.2.1`). A new minor (0.3.0) is outside both: raise
  them in pydantic/logfire and pydantic/logfire-js once it is on the registries.
- Check the release (sections 2, 3 above; registries: each package page shows the version).

## 7. Tests

```bash
python3 -m unittest scripts/test_sdk_release.py scripts/test_collector_release.py \
  scripts/test_native_dist.py scripts/test_redact_mutants.py scripts/test_public_check.py   # 75 tests, ~1 s
```

## Gotchas

- More than three tags in one push fires no workflow. The Go v0.1.0 tags went up four at once, so
  the Supervisor's release had to be run by hand with `version: 0.1.0`.
- A release is public at once, notes included. Notes describe this repository's code only.
- Registries keep every version for good, and a name on a registry can't be taken back: every
  scope or prefix (`logfire-fleet-*`, `@pydantic/logfire-fleet-*`, `dev.pydantic`, `Logfire.Fleet.*`) must
  be ours first.
- The bundled collector is upstream's `otelcol-contrib` (packaging/contrib.json); a new contrib
  release means new pinned hashes there, checked against its Sigstore bundles.
- Workflow runs, environments and variables: read-only REST at best; dispatching a workflow is a
  release step that needs the maintainer's in-thread words.
