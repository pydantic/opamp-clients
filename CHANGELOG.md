# Changelog

What each release of this repository's packages changes for the people who run them. Every
release is a tag: `go/opampsupervisor/vX.Y.Z` (the Supervisor and its installers),
`go/<module>/vX.Y.Z` (the Go modules), and `sdk/vX.Y.Z` (the SDKs on PyPI, npm, Maven Central and
NuGet).
The core every package carries is a `core/vX.Y.Z` release of this repository, pinned in
`opamp-core.lock.json`.

How a version moves: each package follows [Semantic Versioning](https://semver.org/). Before 1.0 a
minor release may break you, and says how under **Breaking**. A fix ships in a new release of the
latest version only; there are no backports ([SECURITY.md](SECURITY.md)).

How to add to it: a pull request that changes what a user of a package sees (behavior, options,
defaults, supported versions, the core it carries, a security fix) adds a line under
**Unreleased**, in the group it belongs to (**Breaking**, **Added**, **Changed**, **Fixed**,
**Security**), naming the package and the pull request. A release moves those lines under its tag
and date. Tests, CI and docs alone don't need a line.

## Unreleased

### Added

- Supervisor: `opampsupervisor status` says whether the server has taken this host since it
  started (`accepted` in `--json`, an "Accepted" line in the text). A server that takes the
  connection but not the credentials (a used-up enrollment key, say) closes it unanswered, and
  the host read as connected and healthy; it now reads "not yet", and `--require-accepted` makes
  `status` exit 1 and `--wait` wait for it. Without the flag `--wait` exits as before, but gives
  the server up to 10 seconds after connecting to answer before it prints (#150).
- Supervisor: `opampsupervisor status` says what became of the server's own telemetry settings
  (`own_telemetry` in `--json`, an "Own telemetry" line: APPLIED, or REFUSED and why). With
  `--restricted`, settings that send the Collector's own telemetry to an endpoint the policy
  doesn't allow were refused with an error line at each connection and nothing else said so; the
  status says it now, and the same refusal is logged at error once, then at debug (#150).
- Supervisor: `opampsupervisor status` says how the enrollment of a host the server doesn't take
  goes (`enrollment` in `--json`): the credentials offered, why none is in use, and when the host
  tries again. It exits 1 then, and `--wait --require-accepted` doesn't wait past it (#160).
- Supervisor: `opampsupervisor status` says when the client's state can't be saved (`save_error` in
  `--json`), and exits 1: a restart would lose the host's credentials (#150).
- Supervisor installers: the uninstall helpers (Linux, macOS, Windows) tell the server the host is
  being removed, so it can tell an uninstalled host from one that is down. The running Supervisor
  sends it, with the credentials it connects with, as the helper stops it; the helper prints whether
  the server was told, and the removal goes on either way. Told, the host's saved identity and
  credentials go, and a reinstall enrolls it as a new host. It needs a server with
  `POST /v1/fleet/installations/self/uninstall/` (#157).
- Supervisor: the agent description reports `pydantic.fleet.host_key`, a UUID derived from the
  host's machine ID as systemd derives an application-specific one (on Linux,
  `systemd-id128 machine-id --app-specific=c8fe2a9e-5d40-4615-8f88-fd606391a0ca --uuid`; the
  machine ID itself isn't reported), the same for as long as the host keeps its machine ID, so a server can tie a host
  enrolled again to the one it replaces. Upgraded hosts report it once the new Supervisor runs (#151).
- Supervisor: the Collector is given the host key as `pydantic.fleet.host_key` in
  `OTEL_RESOURCE_ATTRIBUTES`, so a config whose `resourcedetection` processor lists the `env`
  detector stamps it on the host's data, which a server can then match to the host it enrolled.
  It needs no environment reference in the config, so restricted hosts take it too (#151).
- Supervisor installers and container image: the Collector runs with
  `--feature-gates=telemetry.newPipelineTelemetry`, so its own metrics count the items every
  receiver, processor (`batch` too) and exporter takes in and passes on. A Prometheus reader of
  those metrics fails when a component is in more than one pipeline (packaging/README.md,
  "Pipeline item counts") (#120).

### Changed

- Supervisor: a Supervisor without `agent::remote_config_policy` says once at start, at info,
  that the remote config is unrestricted, and how to limit it (`--restricted` on the enrollment
  helpers). It was a warning at each start, though it is the default and nothing is wrong (#163).
- Supervisor: on core 0.17.0, which the clients now pin. Core 0.15.0 decides which exporters the SDK
  policy governs and how each is named (#109); 0.16.0 names the generated Java and .NET types after
  Logfire Fleet (#126); 0.17.0 carries only what every SDK uses (#129). In 0.17.0 an empty or
  malformed `Authorization: Bearer` header (one word only: `Bearer a b` is refused) turns the client
  off at start with an `ERROR` line instead of being sent, and a server's 401 or 403 is logged at
  `ERROR` on the first failure and at least once a minute while retries keep failing.
- Supervisor: `pydantic-opamp-enroll` ends with a full sentence (`Enrolled with ... The Supervisor is
  running and connected (...)`), and `status` says `Remote config  none received yet`, so a host that
  just connected and is about to get its config doesn't read as broken (#113).
- Supervisor: forked from contrib v0.164.1 (the Collector's v0.164.0 modules,
  v1.70.0 for the stable ones), was v0.163.0. The extension takes upstream's `reports_heartbeat`
  (default true) and health attributes; the Supervisor upstream's `agent::stop_grace_period` (#105).

### Fixed

- Supervisor: on core 0.17.0, a message could go over `max_send_bytes` when the application's
  components hash was long, and attribute arrays and key-value lists in a description or component
  metadata weren't counted towards nesting, so a message the server couldn't decode could go out. A
  field that doesn't fit is now left out (the application is told once), and a custom message waits
  for the next message rather than crowd out a status field.
- Supervisor: a host whose own credential the server offers and then refuses (it keeps the host's
  identity for another enrollment, say) went back to its enrollment token at once and every time,
  was offered another credential each time (18 connections in 14 seconds, to the server's limit of
  16), and read as accepted; `pydantic-opamp-enroll` said "Enrolled" and exited 0. A host is
  accepted once the server has answered it on the credential it issued. One the server doesn't
  take stops trying: for an hour if its identity is bound to another installation, else for a
  minute (5 seconds after a lost connection), doubling to an hour. One whose offered endpoint can't
  be reached keeps that credential and tries it again, in a minute and then less often, and takes no
  other, a restart or not (it took 16 in under 40 seconds); the status and the helper name the endpoint's
  host. A host the server took and then closed for policy isn't accepted any more, and one whose enrollment key is used up or revoked
  isn't well (`status` exits 1). The status says why, `--wait --require-accepted` has the host
  accepted and connected for 3 seconds (every enrollment takes that much longer), and
  `pydantic-opamp-enroll` (Linux, macOS, Windows) fails with it (#160).
- Supervisor installers: `pydantic-opamp-enroll` (Linux, macOS, Windows) run on an enrolled host with a
  token the server doesn't take (a used-up one, say) replaced the one the host was enrolled with, and
  the credentials the server issued for it were not used any more: the host stayed off the server. It
  now keeps the enrollment the host had until the server takes the new one, and otherwise goes back to
  it and exits 1 (#160).
- Supervisor installers (Linux): `pydantic-opamp-uninstall --purge` left the unit's
  `telemetry.conf` drop-in, which names the telemetry credential the purge deletes, so a later
  enrollment without a telemetry token failed to start the service (243/CREDENTIALS). The purge
  removes it, and `pydantic-opamp-enroll` removes one an older package left, if it is as the package
  writes it: another that an administrator wrote, or added to, stays, and enrolling with a
  telemetry token doesn't write over it (#158).
- Supervisor: `opampsupervisor status` keeps a remote config the policy refused as FAILED, and
  says which config runs instead (`running_config` in `--json`). It showed the config still
  running as APPLIED once the Supervisor reported it again, at a restart or a retarget, so a
  refused config read as applied. The server's view was right (#150).
- Supervisor installers: a host deleted on the server and enrolled again over its kept data with
  the same token could never connect: the client kept the host's own issued credentials, which
  the delete revoked, and doesn't fall back from them to the token. `pydantic-opamp-enroll` (not
  `--refresh`) now asks the Supervisor, when the server refuses them as not valid three times or more
  in a row (HTTP 401; not a 403, which can mean a missing permission, nor a refusal of another token),
  to set them aside, and the instance UID kept with them, and start again from the token, once, as a new
  host. They stay on the host, under a name of their own, until its data is removed:
  `opampsupervisor status` lists them, and when the new enrollment fails the helper says the command
  that puts them back (a server that refused them for a while only). A new token already worked: it is
  used in their place (#150).
- Supervisor installers: `pydantic-opamp-enroll` (Linux, macOS, Windows) fails an install whose
  enrollment token the server refuses (used up, expired, revoked), saying so, where it reported
  "running and connected" and exited 0: it waits with `opampsupervisor status --require-accepted`.
  On Windows a service that fails at once (a config it can't load) gives the "failed to start"
  message and its log, where `Restart-Service` failed with its own error (#150).
- Supervisor on Windows: `opampsupervisor status --wait`, which the enrollment helper runs, ended
  with "can't connect" (exit 1) when it read the status file just as the Supervisor replaced it (a
  sharing violation), though the host connected a second later. Such a read is now tried again
  until the wait is up, and for 2 seconds by the plain `status` (#150).
- Supervisor installers and container image: with `--restricted` (`-Restricted`, the restricted image config), a remote config may use the
  `transform` processor, so a policy can make records readable (the macOS unified log's JSON
  bodies, say). It changes only the records passing through: OTTL reads no file, environment or
  network. An upgrade brings it to enrolled hosts through `--refresh` (#150).
- Supervisor on macOS: the Collector's own log is sampled by default (in each minute the first 5
  lines with the same level and message, then one in 500), as upstream's unified log receiver logs
  "Running log command" at info for each poll, about once a second on a busy Mac. A remote config
  that sets `service::telemetry::logs::sampling` keeps its own (#150).
- Supervisor: a reinstall with a new enrollment key over kept data logged a warning ("Ignoring a
  message to the local OpAMP server with another instance UID") for each message of the
  Collector still running with the previous instance UID. The server's new UID is now said once at
  info, with the previous one, and those messages go at debug (#150).
- Supervisor on Linux: with `--restricted`, `pydantic-opamp-enroll --host-logs` also lets the
  server's configs read the journal, with a `journald` receiver (not its `journalctl_path`,
  `root_path`, `directory`, `files` or `merge`, which stay the local config's). On RHEL-family
  hosts the syslog files are root's alone, so a restricted host could send none of its system
  logs (#152).
- Supervisor: `opampsupervisor status` names each file the Collector's log receivers couldn't
  open (a file receiver that can't read its files is healthy and sends nothing), and says to read
  the journal where the syslog files are root's alone (#152).
- Supervisor: a Windows upgrade from 0.10.3 or older no longer shuts down programs that have one
  of the package's files open (an antivirus or a log viewer, say) and no longer fails with 1601,
  leaving the Supervisor stopped. The `.msi` installs its files before it removes the old version.
  After such a failure, installing the new `.msi` again finishes the upgrade (#162).
- Supervisor on macOS: `pydantic-opamp-enroll` (`--refresh` too), ended by a signal (Ctrl-C, a lost
  ssh connection) while it restarts the service, starts it again before it ends. It left the
  service unloaded until the Mac started again (#159).
- Supervisor: `pydantic-opamp-enroll` (Linux, macOS, Windows) says when the Supervisor service
  failed to start, and gives the command that shows its log. It used to say the Supervisor can't
  connect yet and keeps retrying, as for a running service that can't reach its server (#147).
- Supervisor: the Collector's log file, `agent.log` in the storage directory, is held to 10 MiB
  while the Collector runs (past that it is copied to `agent.log.1` and emptied), and a Collector
  start keeps the logs of the two runs before it as `agent.log.1` and `agent.log.2`. It grew
  without limit, and each start emptied it, so the log of a Collector that failed was gone once
  the next one started. (#148)
- Supervisor: one told to stop while it starts (a service stopped seconds after it was started,
  say) stops the Collector it started. It ended at once and left that Collector running with no
  parent, and the next start ran a second Collector beside it. On macOS, launchd also gives the
  Supervisor 25 seconds to stop, where it killed it after 20. (#148)
- Supervisor on macOS: `pydantic-opamp-enroll`, run on a Mac whose Supervisor runs (`--refresh`
  too, which an upgrade runs), waits for launchd to finish unloading the service before it loads
  it again. It could fail with "Bootstrap failed: 5: Input/output error" and leave the service
  unloaded. (#148)
- Supervisor on Windows: the service logs at its config's `telemetry::logs::level` (info unless
  set). It wrote every debug line to the Application event log as an Information event, one each
  heartbeat, which a config that collects that log then sent as telemetry. Its lines there no
  longer begin with a time (the event has one). (#148)
- Supervisor on macOS: with `--restricted`, `pydantic-opamp-enroll --host-logs` also lets the
  server's configs read the files under `/var/log` (`/private/var/log`), and keep read positions
  with `file_storage` in `/opt/pydantic-opamp/var/collector`, as it does on Linux. It allowed the
  unified log receiver only, so a config that reads log files was refused. Run the enroll script
  again, or upgrade the package, to get the wider policy. (#148)
- Supervisor on Windows: `pydantic-opamp-uninstall.ps1` says what it removed and what it kept, and
  how to delete the kept data later, as the Linux and macOS script does. It printed nothing. (#148)
- Supervisor on Linux and macOS: the command `pydantic-opamp-uninstall` prints for deleting the
  kept data begins with `sudo`. As printed it failed with "Permission denied" for anyone but root.
  (#148)
- Supervisor: stopping the Collector no longer races a restart. When the Collector exited just
  as the stop's kill deadline passed, the deadline's goroutine read the command a restart was
  replacing, and could have killed the new Collector. It now signals the process it was stopping
  (#124).
- Supervisor: on core 0.14.0, which the clients now pin. A WebSocket connection given up after the
  server said nothing for two heartbeat intervals now says goodbye first (`agent_disconnect`), as
  every other close the client makes does; before, the server saw it end without one.
- Supervisor: on core 0.13.0 (#104). Over WebSocket, a connection the server has said nothing on for two heartbeat intervals
  (60 s with heartbeats off) is given up and made again, as after a drop, with a
  `ConnectFailed`; before, a client behind a proxy that lost its upstream could stay on a dead
  link for hours. Telemetry settings the application refused are offered to it again when the
  server sends them again (once per connection), and after a restart the client starts from the
  settings it last applied and keeps reporting the refusal.

### Security

- Dependencies with known advisories updated: OpenTelemetry Go 1.47.0 (`go/opampotel` and the Go
  examples; `otel/sdk/log` 1.47.0 in the Supervisor and the Collector extension), for
  GHSA-q7gw-24fr-5p69, and OpenTelemetry Python 1.45.2 (`python/otel`'s lock, for its tests), for
  GHSA-mf5v-w3w3-f6cg (#149).
- Supervisor: the packages, archives and container image carry otelcol-contrib v0.166.0 (was
  v0.164.0), past the fix for GHSA-vf52-ppm4-c35w: the OTLP receivers decoded zstd without a
  window limit, so a request of a few bytes could make the Collector allocate about 0.5 GiB
  (unauthenticated over gRPC). Signatures of all six archives checked with `cosign verify-blob`.

## SDKs 0.3.0 and Go modules 0.3.0 (2026-12-10)

`sdk/v0.3.0` for Python, Node.js, Java and .NET, and `go/v0.3.0`, `go/opampotel/v0.3.0` and
`go/opampextension/v0.3.0`, on core 0.17.0.

### Breaking

- Python, Node.js, Java, .NET: the clients do only what every SDK uses. The server's packages
  and downloads, custom messages, server commands and renewed auth headers are gone from them;
  platform mode and connection settings stay (#129).
- Go: `go/opamp` is the SDK client and does the same. What only the Supervisor and the Collector's
  extension use moved to the new package `go/opamp/collector`: `AuthHeader`, `AcceptPackages`,
  `MaxPackageBytes`, `DownloadTimeout`, `NoSpliceDownloads`, `Status.CustomCapabilities`,
  `SetCustomCapabilities`, `SendCustomMessage`, `PackageInstalled`, `PackageRemoved`,
  `FailedForNow`, `FailedLeavingUnknown`, and the kinds `Command`, `CustomMessage`,
  `ServerCustomCapabilities`, `CustomMessageNotSent`, `InstallPackage`, `RemovePackage`. Its types
  embed package `opamp`'s, so code that used them switches the import and the type names (#129).
- Go, Python, Node.js, Java, .NET: the SDK settings an earlier release kept itself
  (`sdk-settings.json` in the state directory) are no longer read at start. The settings to start
  with are the config the client kept applied; a state directory with only the old file starts
  with the SDK's own settings until the server sends a config (#129).
- Go, Java, .NET: an HTTP client of the application's no longer switches the client to platform
  mode silently. Platform mode is an advanced option and must be named (`Mode: opamp.ModePlatform`,
  `mode(OpampClient.Mode.PLATFORM)`, `Mode = OpAmpMode.Platform`); an HTTP client without it is
  refused at start, saying what to set (#109).
- Go: the `go/logfirepolicyprocessor` module is gone; its last release is v0.2.0 (#80).
- Go, Python, Node.js, Java, .NET: an OpAMP endpoint without a scheme (`opamp.example.com/v1/opamp`)
  is refused. OpAMP stays off, the SDK runs unmanaged, and the core's warning names the setting.
  Add `https://` or `wss://`. On core 0.12.0, which the clients now pin (#92).
- Go, Python, Node.js, Java, .NET: the SDK policy governs every exporter the SDK exports through,
  not just the ones the integration builds: the console, a processor added later, another
  plugin's OTLP exporter, the Logfire SDK's console and OTLP exporters. A policy that was FAILED or
  set aside because another exporter was there is now APPLIED and in force on all of them, and one
  decision per span or log record holds for every exporter it reaches (one rate cap budget per
  process). What the gates can't reach (a processor that holds its own exporter, a pulled metric
  reader, a global provider of the application's own, a non-OTLP exporter in .NET) is reported
  ungoverned instead of narrowing what the SDK declares: `gated: false` in the inventory and the
  status `ungoverned`, healthy, in export health. Only another sampler in place of the SDK's still
  leaves the sampler's controls undeclared.
- Go, Python, Node.js, Java, .NET: an exporter's inventory key is its identity, its name and
  `@host:port` where it sends somewhere known (`otlp@api.honeycomb.io:443`), with the metadata
  `destination` (`scheme://host:port`, never a path or credentials); a server that read `otlp`
  reads `otlp@...`. Export health lists every exporter under its signal, `governed` or
  `ungoverned`. Needs core 0.15.0.

### Added

- Python, Node.js, Go, Java, .NET: `OTEL_OPAMP_TOKEN` (`otel.opamp.token` in Java), a raw Fleet
  connection key, sent as `Authorization: Bearer <key>`. Whitespace around it is trimmed; an empty
  key, or one with inner whitespace, control or non-ASCII characters, turns the client off at start
  with an `ERROR` line. It replaces only the `Authorization` header of `OTEL_OPAMP_HEADERS`; headers
  given in code replace both (#165).
- Go: `Client.Standing()` and `Client.StandingChanged()`: in platform mode, whether the server took
  the agent, the credentials it offered it and why none is in use, and its last error response and
  wait. `Config.KeepUnreached` keeps an agent on an offered credential whose endpoint couldn't be
  reached. It tells a server that took the agent from one that took the connection and closed it
  unanswered, or that only offers credentials it then refuses (#160).
- Go: `Client.UsedIssued()`, whether the latest request or connection was made with credentials a
  server issued rather than the configured ones (platform mode), and `Client.SaveError()` with
  `Client.Saves()`, why the last save of the state failed (#150).
- Go: `opamp.Client.Do` sends a request to the server's origin with the client's connection (TLS,
  proxy) and the headers it sends the server, so an application can tell the server something
  outside OpAMP without holding the credentials; `opamp.ErrNoServer` before the client has
  reached it (platform mode only) (#157).
- Go: an install's or a removal's error can say how it failed: `opamp.FailedForNow(err)` (an
  outage or a timeout: not reported failed, and tried again after a wait) or
  `opamp.FailedLeavingUnknown(err)` (reported failed, and what the agent has is uncertain), with
  `opamp.IsFailedForNow` and `opamp.IsFailedLeavingUnknown` to read them. A plain error fails the
  version for good, as before (#81).

### Changed

- Go, Python, Node.js, Java, .NET: every SDK runs the settings layer's agent flow, so what an
  SDK does around a policy is the same in each language: when debug mode ends, when export health
  is sent, and the lines it logs about reaching the server (#129).
- Go, Python, Node.js, Java, .NET: on core 0.17.0, which the clients now pin. Core
  0.15.0 decides which exporters the SDK policy governs and how each is named (#109); 0.16.0 names
  the generated Java and .NET types after Logfire Fleet (#126); 0.17.0 carries only what every SDK
  uses (#129). In 0.17.0 an empty or malformed `Authorization: Bearer` header (one word only:
  `Bearer a b` is refused) turns the client off at start with an `ERROR` line instead of being sent,
  and a server's 401 or 403 is logged at `ERROR` on the first failure and at least once a minute
  while retries keep failing.
- Go, Python, Node.js, Java, .NET: the name each exporter is listed under, where it sends, and the
  warning for each ungoverned one are decided by the core's new `Exporters` call, the same in every
  language. An OTLP exporter built from the variables now lists its signal's path under HTTP
  (`http://localhost:4318/v1/traces`); the identity (`otlp@localhost:4318`) is unchanged. The
  warnings read the same in every SDK. On core 0.15.0 (#109).
- Collector extension: forked from contrib v0.164.1 (the Collector's v0.164.0 modules,
  v1.70.0 for the stable ones), was v0.163.0. The extension takes upstream's `reports_heartbeat`
  (default true) and health attributes; the Supervisor upstream's `agent::stop_grace_period` (#105).
- Go, Python, Node.js, Java, .NET: a state file saved by a newer core is left as it was (that run
  saves nothing), and the client says so once with the new `state_from_newer_version`
  notification, which every integration and the collector extension log as a warning (#92).
- Go: `go/opampotel` needs Go 1.26 or later (Go 1.25 is out of support), to take golang.org/x/net
  0.60.0.
- Go: `go/opampotel` needs OpenTelemetry Go 1.47.0 or later (`otel/log` and `otel/sdk/log` 1.47.0,
  up from 0.22.0), the first release with the fix for GHSA-q7gw-24fr-5p69 (#149).

### Fixed

- Go, Python, Node.js, Java, .NET: on core 0.17.0, a message could go over `max_send_bytes` when the
  application's components hash was long, and attribute arrays and key-value lists in a description
  or component metadata weren't counted towards nesting, so a message the server couldn't decode
  could go out. A field that doesn't fit is now left out (the application is told once), and a
  custom message waits for the next message rather than crowd out a status field.
- Python, Node.js: setting the SDK up again in one process (Python's `configure_logfire()` or
  `manage()`, Node.js's `manage()`, called a second time) keeps the instance it joined the fleet
  as. It used to start over: another instance UID (a second slot of the default state directory)
  beside the client's, in Node.js a second client with the first never stopped, and the SDK's own
  settings back in force, so a policy's redaction stopped applying until the server sent it again
  (#138).
- Python, Node.js: an argument of a Logfire SDK span that the policy drops, masks or scrubs is out
  of the span's message (`logfire.msg`) too, which is exported as its template. The message kept
  the argument's value as the application gave it (#138).
- Python: a worker forked while a thread of its parent's held a lock of the gates, the sampler's
  trace cap or the application settings no longer waits on it for ever; the worker's locks are
  its own (#138).
- Python, Node.js, .NET, Java, Go: processes sharing a state directory named by
  `OTEL_OPAMP_STATE_DIR` (uvicorn or gunicorn workers, a multiprocessing pool, a Node.js cluster or
  PM2, a child process) each keep their own instance. They used to join the fleet as one instance
  UID, each reading and writing the other's state; in .NET all but the first ran unmanaged. The
  directory is now locked as the default one is: the first process keeps it and its UID, as
  before, and the others take numbered folders in it (`2` to `16`). A named directory that can't be
  made or locked is now said as a warning, and each start is then a new instance; in .NET the SDK
  used to run unmanaged. Python also lets the lock go when the SDK is shut down (#138).
- Node.js: the Logfire SDK's `configure({ fleet })` after its `shutdown()` joins Fleet again. The
  client stayed stopped, so the SDK looked managed with no client running (#135).
- Go, Python, Node.js, Java, .NET: on core 0.14.0, which the clients now pin.
  A WebSocket connection given up after the server said nothing for two heartbeat intervals now
  says goodbye first (`agent_disconnect`), as every other close the client makes does; before, the
  server saw it end without one.
- Go, Python, Node.js, Java, .NET: on core 0.13.0 (#104). Over WebSocket, a connection the server has said nothing on for two heartbeat intervals
  (60 s with heartbeats off) is given up and made again, as after a drop, with a
  `ConnectFailed`; before, a client behind a proxy that lost its upstream could stay on a dead
  link for hours. Telemetry settings the application refused are offered to it again when the
  server sends them again (once per connection), and after a restart the client starts from the
  settings it last applied and keeps reporting the refusal.

### Security

- Go: golang.org/x/net 0.62.0 in `go/opampotel` (and the Go examples and conformance server), for
  GO-2026-6860 and GO-2026-6866.
- Go: `github.com/gorilla/websocket` goes to the commit the Supervisor already used
  (v1.5.4-0.20250319132907-e064f32e3674), past the fix for GO-2026-6278, in `go`,
  `go/opampextension`, `go/opampotel`, the examples and the conformance drivers (#164).
- Go, Python, Node.js, Java, .NET (platform mode): the client certificate configured for the OpAMP
  server is presented only when a package file is at the server's own origin; a file anywhere else
  is fetched without it (and, in Go, without skipping verification). It was presented to every
  download host (#81).
- Go, Python, Node.js, Java, .NET (core mode): the same in core mode. Each TLS
  handshake the core asks for says whether it is with the server's own origin; only then is the
  client certificate presented (and, in Go, verification skipped where it is for the server). A
  file elsewhere, and TLS to an https:// proxy, get neither; the CAs still apply. On core
  0.11.0, which the clients now pin (#87).
- Dependencies with known advisories updated: golang.org/x/net 0.60.0 (`go/opampotel`, the
  examples, the conformance server), google.golang.org/grpc 1.83.1 and OpenTelemetry Go 1.45.0
  (the Go example, the conformance server), aiohttp 3.14.5 and OpenTelemetry Python 1.45.1
  (Python), ip-address 10.7.4 (Node.js), jackson-databind 2.22.3 (Java tests). Every lockfile is
  now checked against OSV on every change and nightly (`scripts/deps_scan.py`).
- Dependencies with known advisories updated: OpenTelemetry Go 1.47.0 (`go/opampotel` and the Go
  examples; `otel/sdk/log` 1.47.0 in the Supervisor and the Collector extension), for
  GHSA-q7gw-24fr-5p69, and OpenTelemetry Python 1.45.2 (`python/otel`'s lock, for its tests), for
  GHSA-mf5v-w3w3-f6cg (#149).
- Node.js: `@pydantic/logfire-fleet-client` takes ws 8.23.1, past GHSA-37g9-w4hg-h9qr; glob
  14.0.8 and minimatch 11.0.10 in the otel package's lockfile and the examples'.

## Supervisor 0.10.4 (2026-11-07)

`go/opampsupervisor/v0.10.4`: 0.10.3 and one Windows installer fix, cut from the 0.10.3 tag so it
carries nothing else from main. Same Collector (otelcol-contrib v0.164.0) and core (0.14.0) as 0.10.0.

### Fixed

- Supervisor on Windows: a quiet install, upgrade or removal of the `.msi` no longer shuts down
  other programs that have one of its files open (the Restart Manager did, with no word); such a
  file is replaced at the next restart. `pydantic-opamp-uninstall.ps1` asks the same of a package
  installed by an older release (#144).

## Supervisor 0.10.3 (2026-11-07)

`go/opampsupervisor/v0.10.3`: 0.10.2 and two packaging fixes, cut from the 0.10.2 tag so it
carries nothing else from main. Same Collector (otelcol-contrib v0.164.0) and core (0.14.0) as 0.10.0.

### Fixed

- Supervisor on macOS: upgrading the `.pkg` over an installed Supervisor waits for launchd to
  finish unloading the old service (up to 30 seconds) before replacing its files. `launchctl
  bootout` can return while launchd still holds the service, so the upgrade's restart could fail
  and leave the Supervisor stopped. A failed stop, a failed check or the timeout now aborts the
  installation instead of replacing files under a service that may still be running. Fresh
  installs, Linux and Windows are unchanged (#142).
- Supervisor installers and container image: the Collector has 30 seconds, not upstream's 3, to
  start and connect back to the Supervisor (`agent.bootstrap_timeout: 30s` in the packaged
  configs). The 420 MB Collector a virus scanner checks on its first launch, or one on a slow disk,
  could miss 3 seconds, and the Supervisor then stopped and was restarted by the service manager.
  An upgrade's refresh sets it on a config nobody edited (#143).

## Supervisor 0.10.2 (2026-11-07)

`go/opampsupervisor/v0.10.2`: 0.10.1 and one packaging fix, cut from the 0.10.1 tag so it carries
nothing else from main. Same Collector (otelcol-contrib v0.164.0) and core (0.14.0) as 0.10.0.

### Fixed

- Supervisor on Windows: `pydantic-opamp-enroll.ps1` (and so an upgrade's refresh) sets the service
  to start again when the Supervisor stops with an error (a start that failed, such as a Collector
  slow to answer at boot), after 5 seconds, then 5, then every 30, as systemd and launchd already
  did on Linux and macOS. It stayed stopped until someone started it (#139).

## Supervisor 0.10.1 (2026-11-07)

`go/opampsupervisor/v0.10.1`: 0.10.0 and one packaging fix, cut from the 0.10.0 tag so it carries
nothing else from main. Same Collector (otelcol-contrib v0.164.0) and core (0.14.0) as 0.10.0.

### Fixed

- Supervisor installers and container image: a remote config naming a component the Collector
  isn't built with (a receiver it doesn't have, say) is refused before it runs, FAILED with the
  Collector's reason, and the Collector keeps running the config it had. The configs turn on
  `agent.validate_config` (upstream's `otelcol validate` check); the Collector used to start on
  such a config and exit 1. The container image's configs also turn on
  `agent.automatic_config_rollback` and `agent.collector_crash_log_snippet_kib: 4`, as the host
  installers' do: a config the Collector fails on there used to crash-loop until the server sent
  another (#137).

## SDKs 0.2.1 (2026-11-06)

`sdk/v0.2.1`, on core 0.16.0, for Python, Node.js, Java and .NET. Only Python and Node.js change.

### Added

- Python, Node.js: `logfire_fleet()` / `logfireFleet()` and `LogfireFleet`, what the Logfire
  SDK's own `fleet` option calls (`logfire.configure(fleet=True)` with `logfire[fleet]`;
  `configure({ fleet: true })` in `@pydantic/logfire-node` with this package beside it). The
  Logfire SDK builds its own SDK and hands this package its head sampler, its resource and (in
  Python) its export to Logfire at the points `configure_logfire()` uses, so nothing reads the
  Logfire SDK's private modules and, unlike `manage()`, the sampling controls are carried out. A
  versioned contract (`LOGFIRE_FLEET_CONTRACT`); a second `configure()` is governed under the same
  client, and in Node.js the server is told of the exporters it has then (#127).

## SDKs 0.2.0 (2026-11-05)

`sdk/v0.2.0`, on core 0.16.0, for Python, Node.js, Java and .NET.

### Breaking

- Python, Node.js, Java, .NET: the packages take Logfire Fleet's names. The 0.1.x names get no new
  versions; install the new ones and change the imports:

  | Was (0.1.x) | Now |
  | --- | --- |
  | PyPI `pydantic-opamp-otel`, `pydantic-opamp-client`, `pydantic-opamp-core` | `logfire-fleet-otel`, `logfire-fleet-client`, `logfire-fleet-core` |
  | `import pydantic_opamp_otel`, `pydantic_opamp_client` | `import logfire_fleet_otel`, `logfire_fleet_client` |
  | npm `@pydantic/opamp-otel`, `@pydantic/opamp-client` | `@pydantic/logfire-fleet-otel`, `@pydantic/logfire-fleet-client` |
  | Maven `dev.pydantic:opamp-client`, `dev.pydantic:opamp-javaagent-extension` | `dev.pydantic:logfire-fleet-client`, `dev.pydantic:logfire-fleet-javaagent-extension` |
  | Java packages `dev.pydantic.opamp.*` | `dev.pydantic.logfire.fleet.*` |
  | NuGet and namespaces `Pydantic.OpAmp.*` | `Logfire.Fleet.*` |
  | .NET `AddPydanticOpAmp()` | `AddLogfireFleet()` |
  | `OTEL_DOTNET_AUTO_PLUGINS="Pydantic.OpAmp.AutoInstrumentation.Plugin, Pydantic.OpAmp.AutoInstrumentation"` | `"Logfire.Fleet.AutoInstrumentation.Plugin, Logfire.Fleet.AutoInstrumentation"` |

  The Python entry points keep their names (`OTEL_PYTHON_DISTRO=opamp`,
  `OTEL_PYTHON_CONFIGURATOR=opamp`), and the Go modules keep their paths.

These entries in **Unreleased** above are in 0.2.0. They stay there because they also apply to
Go or the Supervisor, which have not had a release with them:

- The SDK policy governs every exporter the SDK exports through (**Breaking**). The first
  redaction or log policy no longer fails because the Logfire SDK's console or .NET's
  `AddConsoleExporter` is there. What the gates can't reach is reported ungoverned (#109).
- An exporter's inventory key is its identity (`otlp@host:port`) (**Breaking**), and the core
  names each exporter and its warning, the same in every language (#109).
- Java, .NET: an HTTP client of the application's no longer switches to platform mode silently
  (**Breaking**) (#109).
- On core 0.16.0.

### Added

- Python, Node.js: `manage()` puts an SDK the application has already set up under the server, as
  it is: one built in code (contrib's way), the application's own NodeSDK, or the Logfire SDK's
  (`logfire.configure()`, in Node.js too). Call it after that setup. The policy governs that SDK's
  exporters; its sampler stays the application's, so the sampling controls, debug mode and the
  instrumentation switches are refused. In Node.js the Logfire SDK's logs (spans of
  `logfire.span_type` `log`) go through the log controls. Needs core 0.15.0 (#114).

### Changed

- Python: `configure()` called once the application has set its SDK up already puts that SDK
  under the server, as `manage()` does, and warns. Before, it built a second SDK that couldn't
  become the global one: the server heard APPLIED while the application's spans went past every
  gate, and the instance was described as `unknown_service` (#114).
- Python, Node.js, Java, .NET: every package page and guide installs from its registry (`pip
  install logfire-fleet-otel`, `npm install @pydantic/logfire-fleet-otel`, Maven Central, `dotnet add
  package`) in place of building from a checkout, and the READMEs PyPI and npm show link to the
  docs on GitHub. The NuGet packages carry their README, Pydantic as author, the project URL and
  tags (#124).

## Supervisor 0.10.0 (2026-11-04)

`go/opampsupervisor/v0.10.0`, on core 0.14.0. The Go modules are not released with it.

### Changed

- Supervisor installers: the Collector the packages ship (deb, rpm, `.pkg`, `.msi`, the release
  archives and the container image) is upstream's OpenTelemetry Collector Contrib (`otelcol-contrib`
  v0.164.0) as released, pinned by SHA-256, in place of our own build of about 20 components. A
  config the server sends can use any contrib component. The packages are about 100 MB larger (#123).

### Fixed

- Supervisor installers: an upgrade in place (apt, dnf, the `.pkg`, the `.msi`) keeps the host
  running. Before, the Linux packages stopped and disabled the Supervisor during an upgrade, and the
  `.msi` left it stopped and set to start on demand. After an upgrade the package runs the new
  `pydantic-opamp-enroll --refresh` (`-Refresh` on Windows). It writes the config again with this
  version's settings, such as the Collector's own logs, and the last enrollment's options, keeping
  the issued credentials, and starts the Supervisor again. A config edited by hand is kept, and so
  is a `--restricted` one written by 0.9.0 or earlier (#122).
- Supervisor: the Collector's own telemetry settings (from a server's `own_metrics`, `own_logs` and
  `own_traces` offers) are in the current declarative config format, so the Collector no longer
  warns on every start that they use the deprecated v0.2.0 format (#119).
- Supervisor installers: the bundled Collector reports its version (its contrib release, 0.164.0)
  as `service.version` on its own telemetry; it was empty (#119).

## Supervisor 0.9.0 (2026-11-04)

`go/opampsupervisor/v0.9.0`, on core 0.14.0. The Go modules are not released with it.

### Changed

- Supervisor installers (Linux, macOS, Windows, container image): the Supervisor declares
  ReportsOwnMetrics and ReportsOwnLogs, so a server's `own_metrics` and `own_logs` offers send the
  Collector's own metrics and logs where it says. A host enrolled before keeps its config until
  the enroll script runs again (#116).
- Supervisor: forked from contrib v0.164.1, was v0.163.0; takes upstream's
  `agent::stop_grace_period` (#105).

### Fixed

- Supervisor Linux installers: `pydantic-opamp-enroll --ca-file` copies the bundle to
  `/etc/pydantic-opamp/ca.pem` and points the config there. Before, a bundle under `/tmp` (which
  the service can't see: it has a private `/tmp`) or in a home directory kept the Supervisor
  from starting, and enrolling only said it hadn't reported its status (#111).
- Supervisor: on core 0.14.0 (was 0.12.0). Over WebSocket, a connection the server has said
  nothing on for two heartbeat intervals is given up (saying goodbye first) and made again, so a
  host behind a proxy that lost its upstream no longer stays on a dead link for hours (#104, #106).

The core and contrib entries in **Unreleased** stay there because they also apply to packages
that have not had a release with them.

## SDKs 0.1.1 (2026-11-04)

The first release of the SDKs on their registries, from the tag `sdk/v0.1.1`, on core 0.14.0.

- Python on PyPI: `pydantic-opamp-core`, `pydantic-opamp-client` and `pydantic-opamp-otel`.
- Node.js on npm: `@pydantic/opamp-client` and `@pydantic/opamp-otel`, with provenance. The npm
  packages also have a 0.1.0. It has the same contents, was published by hand, and has no
  provenance. Use 0.1.1.
- Java on Maven Central: `dev.pydantic:opamp-client` and `dev.pydantic:opamp-javaagent-extension`
  (with its `app-settings` jar).
- .NET on NuGet: `Pydantic.OpAmp.Client`, `Pydantic.OpAmp.Core.Native`,
  `Pydantic.OpAmp.AutoInstrumentation` and `Pydantic.OpAmp.Extensions.Hosting`.

This is the first release of these packages, so it lists no changes. Some entries in the
**Unreleased** section above also apply to the SDKs. Version 0.1.1 already includes those
changes. The entries stay in **Unreleased** because they also apply to Go or the Supervisor, which
have not had a release with them.

## Supervisor 0.8.0 (2026-10-29)

`go/opampsupervisor/v0.8.0`, on core 0.12.0. The Go modules are not released with it.

### Fixed

- Supervisor installers: a FAILED remote config's status carries the end of the Collector's log
  (`agent.collector_crash_log_snippet_kib: 4`), for a timeout as well as a crash, so the server can
  show why it failed; before, the restored config's start overwrote the log. Its rollback note is
  its own sentence (#102).
- Supervisor: `opampsupervisor status` no longer prints "unhealthy since …: " with an empty
  reason; before the first remote config it says the Collector is waiting for it (#102).
- Supervisor: `pydantic-opamp-uninstall` says what it removed and kept, and how to purge; a macOS
  purge also removes the empty /opt/pydantic-opamp (#102).

### Changed

- Supervisor Linux packages: the `pydantic-opamp` user joins `adm` and `systemd-journal` where
  they exist, once per host, so host configs can read /var/log/syslog, auth.log and the journal.
  Remove it from a group to opt out; upgrades leave it out (#102).

## Supervisor 0.7.0 (2026-10-28)

`go/opampsupervisor/v0.7.0`, on core 0.12.0. The Go modules are not released with it.

### Breaking

- Supervisor installers: a host runs any config the server sends, with any component, exporter
  or destination. The remote config policy is now opt-in: `--restricted` (`-Restricted` on
  Windows) writes it, and `--exporter-endpoint`, `--log-path` and `--host-logs` are refused
  without it. The container image runs open too; `--config
  /etc/pydantic-opamp/supervisor-restricted.yaml` restricts it. Enroll again with `--restricted`
  to keep a host's policy (#99).
- Supervisor: with a remote config policy, a `file_storage` extension in the server's config
  must name a directory under `allowed_storage_directories`. A host that allowed `file_storage`
  in `allowed_components` by hand needs that list too (#94).

### Added

- Supervisor installers: `--host-logs` (`-HostLogs` on Windows) lets the server's configs read
  the host's system logs: `macos_unified_logging` on macOS, `windows_event_log` on Windows, and
  the files under `/var/log` on Linux, with `file_storage` keeping read positions in the
  Supervisor's own directory. The remote config policy has `allowed_storage_directories`, and
  refuses a `remote` event log receiver and a unified logging `archive_path` (#94).
- Supervisor installers: the collector has the `resource` processor, and the policy allows it,
  so a server's config can name the service its data comes from (#94).
- Supervisor: `opampsupervisor status --wait 30s --since UNIX` waits for a freshly started
  Supervisor to connect, and a connection refused for a certificate the host doesn't trust says to
  pass `--ca-file` (#97).
- Supervisor installers: `pydantic-opamp-uninstall` (`pydantic-opamp-uninstall.ps1` on
  Windows) stops the service and removes the package; it keeps the config and state for a
  reinstall unless given `--purge` (`-Purge`), and `--dry-run` shows what it would do (#96).

### Fixed

- Supervisor: the collector it runs before the server sends a config no longer binds
  `localhost:8888` for its internal metrics, so it no longer exits when that port is taken (#94).

### Changed

- Supervisor installers (`pydantic-opamp-enroll` on Linux, macOS and Windows): enrolling waits up
  to 30 seconds for the Supervisor to connect, and fails with its status and what to check when it
  can't (an untrusted server certificate, a refused key), instead of reporting success. The service
  keeps retrying (#97).
- Supervisor installers: the config turns on `agent.automatic_config_rollback`. A remote config the
  Collector fails on is replaced by the last one that ran healthy, and stays FAILED, so a bad policy
  no longer stops a host's telemetry until a fix is published (#97).

### Security

- Supervisor: go-jose 4.1.6, for GHSA-mgcc-cww5-fp2q (#100).

## Supervisor 0.6.0 (2026-10-26)

`go/opampsupervisor/v0.6.0`, on core 0.12.0. The Go modules are not released with it.

### Added

- Supervisor: a container image, `ghcr.io/pydantic/opamp-supervisor`, for amd64 and arm64, with
  the collector, configured with environment variables and keeping its state on a volume; each
  Supervisor release publishes it, signed with Cosign (#93).
- Supervisor: `opampsupervisor status` prints how the running Supervisor is: the OpAMP
  connection (with what to check when it can't connect), the collector's health and the last
  remote config's status, from a status file it keeps in its storage directory. It exits 0 when
  all is well, so scripts and probes can use it (#93).

### Changed

- Supervisor: a server it can't reach is logged once a run of failures, naming what to check
  (`server.endpoint`, `server.headers` or `server.auth`, by the server's answer) and the endpoint
  without credentials; the retries go at debug, and getting through again is logged once. Before,
  every retry logged an error (#93).
- Supervisor: a state file saved by a newer version is left as it was (that run saves nothing),
  and the Supervisor logs a warning saying so, once (#92).

## Supervisor 0.5.0 (2026-10-25)

`go/opampsupervisor/v0.5.0`, on core 0.11.0. The Go modules are not released with it.

### Breaking

- Collector: the `logfirepolicy` processor (`go/logfirepolicyprocessor`) is gone, and collectors
  no longer take the Logfire SDK policy: a collector's remote config is its YAML. The Supervisor
  answers FAILED to a remote config holding `logfire-sdk-policy.json`, no longer puts the
  processor in the collector's pipelines, and no longer sets `logfire.opamp.config_format` or
  `logfire.opamp.supported_controls` in the agent description. The packaged collector doesn't
  carry the processor (#80).

### Changed

- Supervisor: hosts enrolled with `pydantic-opamp-enroll` (Linux, macOS, Windows) accept the server's
  restart command (`accepts_restart_command`), so the server can restart the host's collector
  (#88).
- Supervisor: a collector package whose signature Cosign can't check for now (Sigstore's trusted
  root or the transparency log unreachable) is tried again after a wait instead of being reported
  failed for good, and a rollback that can't put the previous executable back is reported failed
  (what the host has unknown) instead of not being reported at all (#81).

### Security

- The client certificate configured for the OpAMP server is presented only on TLS with the
  server's own origin; a package file elsewhere, and TLS to an https:// proxy, get neither (it was
  presented to every download host). The CAs still apply (#87).

## Supervisor 0.4.0 and the Go modules 0.2.0 (2026-10-22)

`go/opampsupervisor/v0.4.0`, `go/v0.2.0`, `go/opampotel/v0.2.0`, `go/opampextension/v0.2.0`,
`go/logfirepolicyprocessor/v0.2.0`, on core 0.10.0.

### Added

- Scrubbing: the Logfire SDK's default scrubbing patterns, plus globs, in every SDK integration,
  set by the server's policy (#71).
- Collector: the `logfirepolicy` processor carries out the Logfire SDK policy on what goes through
  the collector; the Supervisor sends it the policy (#63).

### Changed

- The Supervisor drops capability filters the core now applies itself (#74).
- Every integration and driver declares the capability bits it reports (#68).

### Fixed

- Supervisor: the host's OTLP environment variables are kept from the collector (#70).
- Collector extension: the health start time is kept (#70).

## Supervisor 0.3.0 (2026-10-21)

`go/opampsupervisor/v0.3.0`, on core 0.9.0.

### Fixed

- The config the Supervisor starts on is answered on the new collector's health; a failed first
  start is tried again (#66).
- Bound credentials are permitted in remote configs, and resumed offers are acknowledged (#60).
- A config sent as the Supervisor starts is kept (#57).
- The collector starts on what the OpAMP client resumes (#53, #54).
- No install over an update a start couldn't undo; APPLIED only for a running collector; a failed
  restart is tried again (#51).
- Safe own telemetry, no secrets in the effective config, and collector updates that survive a
  crash (#50); only what the running collector loaded and was healthy on is reported (#49).

## Earlier

`go/v0.1.0` (2026-10-16) and `go/opampsupervisor/v0.2.0` (2026-10-18) were the first tags. The
old `go/otel/v0.1.0` tag is of a module path that no longer exists (it is `go/opampotel` now).
