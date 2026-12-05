# Troubleshooting

What to look at when an application, a host or a cluster doesn't show up on the OpAMP server,
or a policy doesn't do what you expect. Start with the client's own log: every integration says
when it connects, and says once, with what to check, when it can't.

## Where each integration logs

| Integration | Where | INFO lines shown (the first connection is always shown unless logging was set quieter) |
|---|---|---|
| Python ([python-otel.md](python-otel.md#is-it-working)) | the `logfire_fleet_otel` logger; warnings and the first connection reach stderr | with a handler at INFO |
| Go ([go-otel.md](go-otel.md#is-it-working)) | `slog`'s default logger | at slog's level |
| Node.js ([node-otel.md](node-otel.md#is-it-working)) | OpenTelemetry's `diag` logger; warnings reach stderr | with `OTEL_LOG_LEVEL=info` |
| Java ([javaagent.md](javaagent.md#is-it-working)) | the `java.util.logging` logger `dev.pydantic.logfire.fleet.javaagent.Extension` | at INFO |
| .NET ([dotnet-otel.md](dotnet-otel.md#is-it-working)) | standard error; `WithOpAmp()` logs to the application's logger | with `OTEL_LOG_LEVEL=info` |
| Supervisor ([collector.md](collector.md)) | Linux: the journal (`journalctl -u pydantic-opamp-supervisor`); macOS: `/opt/pydantic-opamp/var/log/supervisor.log`; Windows: the Application event log | always |

The first connection logs:

```
OpAMP: connected to https://opamp.example.com/v1/opamp; this SDK is managed as checkout, instance <uid>
```

If you see nothing at all, check that the integration is loaded (the package installed, the
agent extension or plugin named) and that `OTEL_OPAMP_ENDPOINT` is set: without it every
integration runs as upstream's, unmanaged, and says nothing.

## It can't reach the server

The warning names the endpoint, what went wrong, and what to check. It comes once per run of
failures; the client keeps trying in the background, and the SDK keeps its current settings
meanwhile. Once it's back you see `connected to ... again`.

| The log says | Means | Do |
|---|---|---|
| `Fleet connection key rejected (HTTP 401)` or `(HTTP 403)` (at ERROR, repeated on failed retries at least a minute apart) | the key is wrong, expired or revoked | Check `OTEL_OPAMP_TOKEN` (if set) or `OTEL_OPAMP_HEADERS` (`Authorization=Bearer%20<key>`, with the space percent-encoded). Get a new key from the server if it was revoked or has expired. |
| at start (ERROR): `OTEL_OPAMP_TOKEN is empty or malformed` or `... contains an empty or malformed Bearer credential` | the configured key is blank or contains whitespace / control characters | Set `OTEL_OPAMP_TOKEN` to the raw key (or `OTEL_OPAMP_HEADERS` to `Authorization=Bearer%20<key>`). Until then the SDK runs unmanaged. |
| `(HTTP 404)`: `nothing serves OpAMP at that path: check OTEL_OPAMP_ENDPOINT` | the host answered, but not at that path | Use the endpoint exactly as the server gives it (it usually ends in `/v1/opamp`). |
| `(connection refused)`, a DNS error, or a timeout: `check OTEL_OPAMP_ENDPOINT and that the server is up` | nothing answered | Check the host and port, and that the network (a firewall, an egress policy) lets the process reach it. Behind a proxy, set `HTTPS_PROXY` ([sdks.md](sdks.md) says how each language reads it). |
| a certificate error | the server's certificate isn't trusted | Behind a TLS-inspecting proxy, give the proxy's CA (each client's TLS options, or the Supervisor's `--ca-file`). |
| at start: `off, as ... has no scheme: no OpAMP client is started` | `opamp.example.com/v1/opamp` was given | Write the scheme: `https://` or `wss://`. Until then the SDK runs unmanaged. |

The warning names what you configured: with the endpoint or headers given in code, it says so
instead of naming the variable.

For the Supervisor, `opampsupervisor status` says the same at any time, with the collector's
health and the last remote config's status. Run it as root or an administrator:

| Where it runs | Command |
|---|---|
| Linux packages | `sudo /usr/lib/pydantic-opamp/opampsupervisor status --storage /var/lib/pydantic-opamp` |
| macOS package | `sudo /opt/pydantic-opamp/bin/opampsupervisor status --storage /opt/pydantic-opamp/var` |
| Windows `.msi` | `& "$env:ProgramFiles\pydantic-opamp\opampsupervisor.exe" status --storage "$env:ProgramData\pydantic-opamp\var"` |
| Container image | `docker exec <container> /usr/lib/pydantic-opamp/opampsupervisor status --config /etc/pydantic-opamp/supervisor.yaml` |

It exits 0 when connected, healthy and the last remote config isn't FAILED, and 1 otherwise, so a
script or a probe can use it.

## Connected, but no telemetry arrives

The OpAMP connection and the telemetry are separate: the key that connects the agent doesn't
send telemetry. Check the SDK's own exporter settings (`OTEL_EXPORTER_OTLP_ENDPOINT`, its
headers and protocol). For Logfire, the exporter needs a write token and the region's endpoint
([guides/logfire.md](guides/logfire.md#where-the-telemetry-goes)).

A policy can also stop what is sent: `signal_exports` off for a signal, a log level, or head
sampling at 0. The instance's effective config, on the server, shows the policy in force.

## A policy is FAILED

The SDK answers every policy APPLIED or FAILED, and a FAILED policy changes nothing. The reason
names the control:

| The reason | Means | Do |
|---|---|---|
| `<control>: this SDK cannot apply the requested override` | this integration doesn't carry the control out here. Most often the sampler isn't the integration's (an SDK put under the server with `manage()`, another configurator or a declarative config file), so the sampling controls and debug mode are refused; or the application names its instrumentations in code, so `instrumentations` is. An exporter the gates can't reach doesn't cause this: it is reported ungoverned and the policy still applies | Leave that control `local` in the policy, or set the SDK up with the integration. Each integration's page says which controls it carries out. |
| `instrumentations: takes effect at the next start, which needs somewhere to keep state` | no state directory | Give `OTEL_OPAMP_STATE_DIR` (or drop `none`). |
| a value's problem, such as `head_sampling: ratio must be a number from 0 to 1` | the policy is malformed | Fix the policy. [sdk-settings.md](sdk-settings.md) has every control and its limits. |
| from the Supervisor: `receiver "filelog" reads "/etc/shadow", which ... allowed_log_paths doesn't allow` | the collector config breaks the host's policy | Change the config, or widen the policy on the host ([what the server can do](../go/opampsupervisor/packaging/README.md#what-the-server-can-do-to-this-host)). The server can't widen it. |
| from the Supervisor: `configures receiver "macos_unified_logging", a type agent::remote_config_policy::allowed_components::receivers doesn't allow` (or `windows_event_log`, or extension `file_storage`) | the host was enrolled with `--restricted`, and the host monitoring config reads the system logs, which it didn't allow | Run the enroll script again with `--restricted --host-logs` (`-Restricted -HostLogs` on Windows), or without `--restricted` ([the restricted policy](../go/opampsupervisor/packaging/README.md#the-restricted-policy)). |
| `opampsupervisor status` says `Log files      can't read /var/log/messages (receiver file_log/system): permission denied`, and the host sends no system logs | the Collector's user can't read that file; on RHEL-family hosts (Fedora, RHEL, Rocky, Alma) the syslog files are root's alone | Read the journal instead, with a `journald` receiver (`--host-logs` allows it on a restricted host), or give the `pydantic-opamp` user read access to the file. |
| from the Supervisor: a config holding `logfire-sdk-policy.json` | an SDK policy sent to a collector | Send a collector its YAML. SDK policies are for SDKs. |

`instrumentations` takes effect at the next start in Python, Java and the .NET plugin (at once
in Go and Node.js; `WithOpAmp()` refuses it): the policy is APPLIED, and the effective config
shows the change pending until the process restarts.

## The server shows too many instances

Each instance is one process, named by its instance UID, which the state directory keeps.

- **A new instance at every restart:** the state directory doesn't survive restarts (a
  container's own filesystem, an `emptyDir`), or is `none`. Mount a volume for it. Until then,
  disconnected instances pile up; delete them on the server.
- **Two processes as one instance:** they share a state directory. The Python, Node.js, .NET,
  Java and Go integrations give each running copy of a program its own slot, in the default state
  directory or in one named by `OTEL_OPAMP_STATE_DIR` ([default-state-dir.md](default-state-dir.md));
  an older release of them shares a named one. Upgrade, or give each process its own.
- **Hosts cloned from one image:** the image holds a Supervisor's state directory. Keep it out of
  images and enroll each host on first boot.

## The core can't be loaded

Python and .NET load the core as a native library. On a platform without one
([supported-versions.md](supported-versions.md#platforms)), or when it can't be loaded, the
integration says so once and the application runs unmanaged, on its own settings. Python says:

```
OpAMP: the core can't be loaded on linux-riscv64; the SDK runs unmanaged: ...
```

The application and its telemetry carry on. Run on a supported platform to have it managed.

## Keys that expire

SDKs and the Supervisor take a key of their own on their first connection, from a server that
issues them, and move to a new one before it expires, as long as their state directory survives
restarts. An instance that loses its state starts over from the key it was configured with: if
that one has expired or was revoked, it can't connect (HTTP 401).

A key the server doesn't renew works until it expires, and then its agents disconnect (HTTP 401)
and run on the settings they have. In Logfire that is an application's key (it lasts as long as was
chosen when it was created, up to a year), and the key of the Operator's OpAMP bridge or of a
collector with upstream's `opamp` extension, which take no new keys from a server (90 days). Replace it before then and restart what uses it
([guides/logfire.md](guides/logfire.md#replacing-a-key)).

## Turning it off

`OTEL_OPAMP_DISABLED=true` and a restart turns OpAMP off in any integration: no client starts,
and the SDK runs on its own settings. One warning says so. `OTEL_SDK_DISABLED=true` turns it off
too.

## Still stuck

Open an issue at https://github.com/pydantic/opamp-clients/issues with the integration and its
version, the runtime, the warning as logged (it never contains the key), and for a FAILED
policy, the reason. Report a security problem privately: [SECURITY.md](../SECURITY.md).
