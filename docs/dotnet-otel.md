# OpenTelemetry .NET automatic instrumentation, under an OpAMP server

`dotnet/Logfire.Fleet.AutoInstrumentation` is a plugin for upstream's
[automatic instrumentation](https://github.com/open-telemetry/opentelemetry-dotnet-instrumentation).
With it, the SDK that automatic instrumentation sets up joins an OpAMP server's fleet and takes
its settings from the server: sampling, what to send, which instrumentations run
([sdk-settings.md](sdk-settings.md)). The application needs no code, and the SDK and the
instrumentations stay the upstream ones.

It plugs in through upstream's plugin API (`IPlugin`, `ITelemetryPlugin`, and the OTLP exporter
options hooks). Checked with automatic instrumentation 1.17.0 (OpenTelemetry .NET 1.19.1) on
.NET 8 and .NET 10, Linux (and nightly on macOS and Windows).

Automatic instrumentation has an OpAMP client of its own (`OTEL_DOTNET_AUTO_OPAMP_ENABLED`, off by
default). Leave it off. The plugin brings ours: it keeps its instance UID and state across
restarts, answers the server's requests for a full report, and runs the same core as every other
client here.

## Use it

Add the plugin to the application next to the automatic instrumentation package, and name it in
`OTEL_DOTNET_AUTO_PLUGINS`:

```bash
dotnet add package OpenTelemetry.AutoInstrumentation --version 1.17.0
dotnet add package Logfire.Fleet.AutoInstrumentation
```

```bash
OTEL_DOTNET_AUTO_PLUGINS="Logfire.Fleet.AutoInstrumentation.Plugin, Logfire.Fleet.AutoInstrumentation" \
OTEL_SERVICE_NAME=checkout \
OTEL_OPAMP_ENDPOINT=https://opamp.example.com/v1/opamp \
OTEL_OPAMP_HEADERS="Authorization=Bearer%20<key>" \
OTEL_OPAMP_STATE_DIR=/var/lib/checkout/opamp \
./instrument.sh dotnet Checkout.dll
```

| Variable | |
|---|---|
| `OTEL_OPAMP_DISABLED` | `true` turns OpAMP off: no client starts, whatever else is given (the hosting package's `OpAmp` settings and `WithOpAmp`'s options too; it reads this variable from the configuration as well), and the SDK runs on its own settings. This is the way to take an application off the server in an incident: set it and restart, no deploy. One warning says so (`OpAMP: off, as OTEL_OPAMP_DISABLED=true says: no OpAMP client is started, whatever the code gives`). `false` or blank leaves it to the rest; any other value (`1`, `yes`) is taken as `true`, and the warning says how to write it. |
| `OTEL_SDK_DISABLED` | OpenTelemetry's own: `true` turns OpAMP off too, read as `OTEL_OPAMP_DISABLED` is (here `1` is taken as `true` as well). What the SDK does with it is upstream's. |
| `OTEL_OPAMP_ENDPOINT` | The OpAMP server: `http(s)://.../v1/opamp` polls, `ws(s)://...` keeps a connection open. Without it the plugin does nothing. |
| `OTEL_OPAMP_HEADERS` | Headers for every request, as `OTEL_EXPORTER_OTLP_HEADERS`: `name=value,...`, values percent-encoded. The key the server gave you goes here unless `OTEL_OPAMP_TOKEN` is set. An empty or malformed `Bearer` credential stops OpAMP from starting, at Error. |
| `OTEL_OPAMP_TOKEN` | Raw Fleet connection key, sent as `Authorization: Bearer <key>`. Edge ASCII whitespace (such as a trailing newline from a secret file) is trimmed. It replaces only the `Authorization` header from `OTEL_OPAMP_HEADERS` and preserves other headers. `OpAmp:Headers` / `WithOpAmp()` headers win over both. An empty or malformed token stops OpAMP from starting, at Error. |
| `OTEL_OPAMP_STATE_DIR` | Where to keep state across restarts: the instance UID, the settings for the next start, the client's own state (readable by the application's user only). Without it, the plugin keeps one of the user's own, one per process of the program running at once ([default-state-dir.md](default-state-dir.md); the program is the entry assembly's name), unless `OTEL_RESOURCE_ATTRIBUTES` has a `service.instance.id`; `none` turns that off, and then each start is a new instance and settings that take effect at the next start are refused. Processes given the same directory each keep their own identity (below). |
| `OTEL_OPAMP_HEARTBEAT_INTERVAL` | How often to check in until the server offers an interval (default 30 s): milliseconds, or `500ms`, `30s`, `2m`. A value it can't read is the default, with a warning (`OpAMP: OTEL_OPAMP_HEARTBEAT_INTERVAL "soon" is not a duration (as 1500, 500ms, 30s or 2m): using the default`); longer than a day is a day. |

The core reads these, by the same rules in every language: whether OpAMP is off, the endpoint (one without a scheme is refused, with a warning, and the plugin is off), the headers (one whose escape can't be decoded, or that HTTP can't carry, is left out, with a warning), the interval, which state directory, and the instance UID kept there. The plugin keeps only the I/O: reading the variables, making and locking the state directory's slot, reading and writing its `instance-uid` file, and logging the warnings.

The plugin is compiled against the exact OpenTelemetry versions automatic instrumentation 1.17
ships, as upstream requires of plugins. Upstream tests plugins referenced by the application, as
above; copying one into the automatic instrumentation home directory also works, but its
dependencies (Google.Protobuf, and the native core for the platform) must then go there too, and must
not conflict with the ones automatic instrumentation ships.

## What it does

- **Joins the fleet** with one instance UID: the OpAMP instance UID, and `service.instance.id` on
  every signal's resource (upstream otherwise gives traces and metrics different random ones).
  With a state directory it is kept across restarts, and a UID the server assigns
  (`new_instance_uid`) is saved there for the next start (the running process keeps the
  `service.instance.id` it started with: its resource is built already). Without one, or where the UID
  can't be saved in it, a `service.instance.id` given in `OTEL_RESOURCE_ATTRIBUTES` is used if it
  is a UUID: the same at every start.
- **Takes a key of its own.** An agent enrolled with a shared key (the enrollment key in
  `OTEL_OPAMP_HEADERS`, or `OpAmp:Headers`) is offered a key of its own by a server that hands them
  out ([connection-settings.md](connection-settings.md)). With a state directory the agent says it
  takes OpAMP connection settings (`AcceptsOpAMPConnectionSettings`,
  `ReportsConnectionSettingsStatus`) and takes the offer: it tries the new key (APPLYING), keeps it
  once the server answers with it (APPLIED; the server may then refuse the shared key for it), and
  goes back to the key it had if the server doesn't (FAILED, saying why). The key is kept in the
  state directory, readable by the application's user only, and the next start comes back with it;
  changing the endpoint or the headers it is given starts again from them. An offer may carry an
  interval to check in at (the server's heartbeat interval), which holds until the next start.
  Without a state directory a restart would lose the key, so the agent doesn't say it takes one.
- **Describes itself** from the SDK's resource: `service.name`, `service.namespace` and
  `service.instance.id` identify it, and the rest describes it. The description also names the
  policy formats it reads and the controls it carries out in this process
  ([sdk-settings.md](sdk-settings.md#the-description)).
- **Takes a policy**, the remote config's only file, `logfire-sdk-policy.json`
  ([sdk-settings.md](sdk-settings.md#the-policy)):

  | Control | How |
  |---|---|
  | `head_sampling` | a sampler in place of the configured one (`OTEL_TRACES_SAMPLER`). A span whose parent was sampled, here or by the caller, is sampled at any ratio, 0 included. Local: the configured sampler. |
  | `signal_exports` | each signal's OTLP exporter sends through a gate. `enabled` `false` answers each export with success without sending it, so nothing leaves and nothing is retried. |
  | `log_levels` `level` | at once, at the OTLP logs exporter's gate: each export goes out without its log records below the level (a record with no severity is kept), and one with none left is answered with success without leaving. Local: every severity. |
  | `instrumentations` `disabled` | at the next start, `OTEL_DOTNET_AUTO_{TRACES,METRICS,LOGS}_<NAME>_INSTRUMENTATION_ENABLED=false`. Names are upstream's, lowercase: `httpclient`, `aspnetcore`, `sqlclient`, and so on. Upstream's have no punctuation, so `.`, `-` and `_` are dropped: `http_client` and `asp-net-core` are `httpclient` and `aspnetcore`. |
  | `instrumentations` `all_disabled` | at the next start, every instrumentation's variable set to false (one set to true would otherwise win). |

  The newer controls (rules, per-scope levels, redaction, scrubbing, rate caps, debug mode) and export
  health are [below](#the-settings-that-match-telemetry). No control changes the SDK's own log level.
- **Doesn't trace itself.** The OpAMP client runs inside a `SuppressInstrumentationScope`, as the
  SDK's own exporters do, so its requests (and its goodbye) never show up as the application's
  spans.
- **Answers** each remote config APPLIED or FAILED, and reports the policy in force as its
  effective config ([sdk-settings.md](sdk-settings.md#the-answer)).
- **Says goodbye** (`agent_disconnect`) when the process exits.
- **Never holds the application up.** If the plugin can't start, it says why on standard error
  and the SDK runs unmanaged.

The rules are the SDK settings layer's (`Logfire.Fleet.Client.Sdk`), the same in every
language. The plugin only carries them out on the .NET SDK.

### What the policy governs, and what it reports ungoverned

The policy governs every exporter the gates are in front of: each OTLP exporter automatic
instrumentation builds (`otlp` in `OTEL_{TRACES,METRICS,LOGS}_EXPORTER`, beside any other). The
gate replaces the OTLP exporter's HTTP client. An exporter given a CA or a client certificate
(`OTEL_EXPORTER_OTLP_CERTIFICATE`, `..._CLIENT_CERTIFICATE`, `..._CLIENT_KEY`, PEM files; the SDK
reads no per-signal ones) builds them into its own client, so the gate's client carries the same.

An exporter the gates aren't in front of is reported to the server as ungoverned: listed with
`gated` false in the [inventory](#inventory), and with the status `ungoverned` (healthy all the
same) under its signal in [export health](#export-health). It narrows nothing: every gate's
setting is still declared, a policy that overrides one is APPLIED, and it governs every exporter
the gates are in front of. These are:

- An exporter that isn't OTLP (console, Zipkin, Prometheus). The gate is an HTTP handler in the
  OTLP exporter's client: it can't see another exporter's telemetry.
- Every exporter, when the TLS files can't be used (missing, unreadable, an encrypted key, a
  certificate without its key): the plugin leaves every exporter as it is.
- An exporter another plugin added. A plugin named in `OTEL_DOTNET_AUTO_PLUGINS` beside ours can
  add a processor or an exporter to the providers automatic instrumentation builds (in
  `AfterConfigureTracerProvider`, `TracerProviderInitialized` or
  `ConfigureLogsOptions(OpenTelemetryLoggerOptions)`, say). The plugin reads what each built
  provider exports through, as `WithOpAmp()` does ([below](#in-code-withopamp)), and lists each
  exporter that isn't the gated OTLP one by its name or type. It reads the tracer and meter
  providers as it joins the fleet. Automatic instrumentation builds a logger provider for each
  logger factory the application creates, later. The plugin adds a processor of its own to each,
  which exports nothing. On the provider's first log record, before any exporter has it, the
  plugin reads that provider, and reports the inventory and export health again if it lists
  something new.
- The application's own tracer and meter providers, when automatic instrumentation leaves the SDK
  to it (`OTEL_DOTNET_AUTO_SETUP_SDK=false`): one ungoverned `app_provider` each. The logs are
  still automatic instrumentation's, and governed.
- The file's exporters, with file-based configuration
  (`OTEL_EXPERIMENTAL_FILE_BASED_CONFIGURATION_ENABLED=true`): the file is read before any plugin
  runs, and its exporters' TLS settings can't be kept, so the plugin gates none of them.

What the plugin can't carry out in this process is not declared to the layer, so it refuses a
policy that overrides it (`head_sampling: this SDK cannot apply the requested override`) rather
than answer APPLIED and not do it ([the host](sdk-settings.md#the-host)):

- The sampling controls (`head_sampling`, `sampling_rules`, `trace_rate_limit`, `debug`
  `sampling_ratio`) when the sampler isn't the plugin's: the application runs with no tracer
  provider (traces off), or builds its own (`OTEL_DOTNET_AUTO_SETUP_SDK=false`). With file-based
  configuration, the plugin reads the sampler the file configures from the SDK's builder (an
  internal property) and wraps it, or, if that ever cannot be read, does not carry
  `sampling_rate` out.
- The instrumentation switches, with file-based configuration.

What the plugin can't see: a tracer or meter provider the application builds itself beside
automatic instrumentation's (`Sdk.CreateTracerProviderBuilder()`). It listens to the same
instrumentations, with its own sampler and exporters, and .NET has no way to list the listeners
of an `ActivitySource`. Its telemetry goes on whatever the server says, and the settings stay
answered APPLIED. Add exporters through a plugin instead, or set the SDK up in code with
`WithOpAmp()`.

### One process per state directory

A child process the application starts inherits its environment: `OTEL_OPAMP_STATE_DIR`, and the
instrumentation variables the plugin set at start. Two processes on one state directory would be
one instance to the server (one UID) while each ran and saved its own settings. So the plugin
locks the directory (a `lock` file in it, locked by the operating system while the process runs,
never inherited, gone when the process ends), as it locks the default one's slots. A process that
finds the lock taken, a child say, takes the first free numbered folder in it (`2` to `16`), and an
identity of its own, which it takes back at its next start
([default-state-dir.md](default-state-dir.md#a-directory-named)). The switches the parent set still
hold in the child. A state directory that can't be made or locked (not writable) is said as a
warning, and each start is then a new instance.

### Is it working?

The plugin says so on standard error. When the client first connects it says `OpAMP: connected
to wss://opamp.example.com/v1/opamp; this SDK is managed as checkout, instance <uid>`: when a
WebSocket opens, or the first HTTP poll is answered. It says that line unless `OTEL_LOG_LEVEL` asks
for less than `info`, so a working SDK never looks like one that isn't loaded; the rest of what isn't
a warning needs `OTEL_LOG_LEVEL=info`. When the server rejects credentials (HTTP 401 or 403), it logs an error on the first rejection and
on failed retries at least a minute apart until it connects again:

```
OpAMP: Fleet connection key rejected (HTTP 401): the server refused this agent's credentials: check OTEL_OPAMP_HEADERS (Authorization=Bearer <token>). Check whether the key was revoked. Retrying in the background
```

For other reachability failures, it warns once per run of failures, with what to check, and says
`connected to ... again` once it's back; each failure in between only at `OTEL_LOG_LEVEL=debug`.
The endpoint is said without user info, a query or a fragment. An endpoint without a scheme gets a
warning at start (empty or malformed credentials are refused at start at Error; an endpoint that
isn't a URL at all stops the plugin, which says so). `WithOpAmp()` (below) says the same on the
application's logger, at Information, Warning, Error and Debug, naming `OpAmp:Endpoint` and
`OpAmp:Headers` instead.

## The settings that match telemetry

Each is a control of the policy. Each is carried out at once, in the plugin and in
`WithOpAmp()` alike (the same code), and declared to the layer
([the host](sdk-settings.md#the-host)) only where it is carried out. Elsewhere the agent refuses
a policy that overrides it. What each means is [sdk-settings.md](sdk-settings.md)'s. Here is where
.NET holds it. Each fragment below shows the controls of a policy that it is about.
Every other control of the policy is local.

### `sampling_rules`

```json
{"head_sampling": {"mode": "override", "ratio": 1},
 "sampling_rules": {"mode": "override", "rules": [{"rate": 0, "kind": "server", "path": "/health*"},
                                                  {"rate": 0.1, "name": "GET /api/*"}]}}
```

In the live sampler, before `head_sampling`: a new trace's root span takes the first rule it
matches, else `head_sampling`, else the application's sampler. A span with a parent follows it. A
rule's rate is applied by the SDK's `TraceIdRatioBasedSampler`, so a trace is all or nothing.
Rules match what a span has when it starts, and on .NET 8 that is little:

- ASP.NET Core's request span reaches the sampler with no attributes, its path among them. So for
  a new trace's request the sampler records it, and the ASP.NET Core instrumentation's `Filter`,
  which is given the `HttpContext` as the request starts, decides it with the request's
  `url.path`, `http.request.method`, `url.scheme`, `server.address` and `server.port`: rules,
  rate, the application's sampler and the trace cap, as the sampler would. Turned down, the
  request is not recorded, and its children and outgoing calls follow it unsampled. A `Filter`
  the application set runs first, and its `false` wins. The plugin sets it through
  `IConfigureTracesOptions<AspNetCoreTraceInstrumentationOptions>`; `WithOpAmp()` post-configures
  the options when the application has the instrumentation (by reflection: the package doesn't
  make every application an ASP.NET Core one).
- An `HttpClient` span on .NET 8 starts with no attributes either (it is named
  `System.Net.Http.HttpRequestOut` then): only a rule with neither `path` nor `attributes` can
  match it, by `kind: client` say.
- A span of the application's own `ActivitySource` has the tags it was started with.

Declared wherever the sampler is the plugin's (not where `sampling_rate` is refused).

### `log_levels` `scopes`

```json
{"log_levels": {"mode": "override", "level": "warn",
                "scopes": {"Checkout.Db*": "debug", "Microsoft.*": "error", "Noisy.Library": "off"}}}
```

At the OTLP logs exporter's gate, beside the `level`: a record's scope is its `ILogger`
category, and the entry for exactly that category, else the longest prefix (`name*`) that matches
it, sets its level (`off`: none). Categories are matched as written, case and all. Declared
always; a logs exporter the gate isn't in front of is reported ungoverned.

### `attribute_redaction`

```json
{"attribute_redaction": {"mode": "override", "drop": ["user.email", "secret.*"],
                         "mask": ["http.request.header.authorization", "enduser.id"]}}
```

At the traces and logs gates, in the OTLP bytes as they leave (http/protobuf or gRPC, gzip or
not): a span's attributes, its events' and its links', and a log record's attributes. A dropped
key goes; a masked one keeps its key with the value `[REDACTED]`. Another exporter, or a processor,
sees the telemetry as it was: nothing shared is changed. A log record's body (its message
template) is left alone. An export the gate cannot read (another encoding) is not sent while the
control is overridden: what cannot be read cannot be redacted. Declared always; an exporter the
gates aren't in front of is reported ungoverned.

### `scrubbing`

```json
{"scrubbing": {"mode": "override", "defaults": true, "patterns": ["*@*", "card.*"]}}
```

The Logfire SDK's scrubbing, its matchers ported character for character and held to the core's
by the shared vectors. `defaults: true` takes its default patterns (`password`, `secret`, `auth`,
`api key`, `session`, `cookie`, `jwt` and the others), matched anywhere in a key or a string;
`patterns` are globs matched, ignoring ASCII case, against a whole key or a whole string. An
attribute whose key matches is exported with the string `[Scrubbed due to '<match>']` in place
of its value, whatever its type. Otherwise its string values are scrubbed: a string, each string
in a list, and each member of a map, as an attribute of its own. The Logfire SDK's safe keys
(`http.url`, `db.statement`, `exception.message` and the others) are kept as they are.
[sdk-settings.md](sdk-settings.md#scrubbing) has the rules in full.

At the same gates, in the same OTLP bytes, on what redaction keeps (a masked value is not
scrubbed): a span's attributes, its events' and its links', a log record's attributes, and a log
record's body (a string, or the strings in an array or key-value list). A body or value nested
more than 100 deep can't be scrubbed, so that export is not sent. Declared exactly as
`attribute_redaction` is.

### `trace_rate_limit`, `log_rate_limit`

```json
{"trace_rate_limit": {"mode": "override", "traces_per_second": 50},
 "log_rate_limit": {"mode": "override", "records_per_second": 200}}
```

Token buckets on the process's monotonic clock, full at first, refilled at the rate up to a
second's worth. The trace cap is in the sampler, after the rules and the rate: a root span the
sampler kept, or a span whose remote parent was sampled, takes a token, and without one the
trace is dropped; a local child takes none (an ASP.NET Core request takes its token in the
`Filter`). The log cap is at the logs gate, after the levels: an export keeps its first records,
as many as there are tokens. A cap put back to local is gone. One sent again at the same rate
keeps its bucket. Both stay in force in debug mode. Declared with the sampler and with the logs gate.

### `debug`

```json
{"head_sampling": {"mode": "override", "ratio": 0.05},
 "debug": {"mode": "override", "until": "2026-10-14T17:30:00Z", "sampling_ratio": 1, "log_level": "debug"}}
```

The layer's agent flow decides with the instance's clock and folds the window into the settings
it hands over; the agent runs one timer (`System.Threading.Timer`) for the wake the flow asks for,
on the monotonic clock: the wall clock jumping while the process runs doesn't move it. When it
goes off the agent steps the flow, which puts the settings without debug in force and reports the
effective config: debug mode ends without the server. Each step re-arms it (a generation counter
makes an old timer's call do nothing). Declared always. A policy
that overrides the debug `sampling_ratio` is refused where `sampling_rate` is not declared.

### Export health

No control: the agent's health carries `component_health_map["exporters"]`
([export health](sdk-settings.md#export-health)), the top-level `healthy` staying the
application's (`WithOpAmp()`'s health checks). The gate counts each export attempt: the OTLP
exporter's retry is a new request through it, so a retry that later succeeds briefly shows
`failing`. An HTTP status, gRPC's `grpc-status` (read from the trailers), or an exception (its
message is the `last_error`). Records the levels and the log cap drop, and traces the trace cap
refuses, are `items.filtered`; an export redaction can't read, and so doesn't send, is a failed
one. The agent asks the layer at start (the first report goes with the first message) and every
30 s on the same timer, and sends when the layer says to. Under each signal, every exporter of the
[inventory](#inventory) by its identity, `governed` or `ungoverned` (healthy either way); one
listed since the last report is sent at once.

### Inventory

No control either: once the SDK is built, the agent reports what it runs as its available
components ([what the SDK integrations report](available-components.md#what-the-sdk-integrations-report)),
and the server is sent their hash, and them in full when it asks. It lists:

- `sdk`: the package (`Logfire.Fleet.AutoInstrumentation`, or `Logfire.Fleet.Extensions.Hosting`
  for `WithOpAmp()`) and its version, `telemetry.sdk.language` `dotnet`, and the OpenTelemetry
  SDK's version.
- `instrumentations`: under the names that the `instrumentations` control takes, upstream's lowercase
  (`httpclient`, `aspnetcore`, `netruntime`). The plugin lists every instrumentation automatic
  instrumentation has on .NET, switched off or not (ASP.NET and WCF services, .NET Framework's
  alone, aren't), at automatic instrumentation's version, which they ship with. `WithOpAmp()`
  lists those the application added to its providers, by their packages
  (`OpenTelemetry.Instrumentation.Http` is `httpclient`; another's name after
  `OpenTelemetry.Instrumentation.`, without its punctuation), at each package's version.
- `exporters`: for each signal, the plugin's from `OTEL_{TRACES,METRICS,LOGS}_EXPORTER` (`otlp`,
  `console`, `zipkin`, `prometheus`; `none`, a signal switched off with
  `OTEL_DOTNET_AUTO_{SIGNAL}_ENABLED=false`, and a name automatic instrumentation doesn't know
  list none), then whatever else the built providers export through (another plugin's, the
  file's), and `WithOpAmp()`'s read from the built providers; by those names or, for one they
  don't name, its type (`InMemoryExporter`, or a reader or processor it can't see into). `gated` is
  whether a gate is in front of it ([above](#what-the-policy-governs-and-what-it-reports-ungoverned)).
  An OTLP or Zipkin exporter carries where it sends (read off the exporter, else from
  `OTEL_EXPORTER_OTLP_{SIGNAL}_ENDPOINT`, `OTEL_EXPORTER_OTLP_ENDPOINT` or the protocol's default,
  port 4318), so it is listed as `otlp@host:port`.
- `settings`: the ones it carries out, from the same host it answers by.

It is reported as the agent joins the fleet, and again whenever the providers export through an
exporter not listed before (another plugin's logger provider, or a processor added to a built
provider under `WithOpAmp()`), with export health.

## In code: `WithOpAmp()`

An application that sets its SDK up in code (`services.AddOpenTelemetry()`) gets the same with one
call, from `dotnet/Logfire.Fleet.Extensions.Hosting`:

```csharp
builder.Services.AddOpenTelemetry()
    .WithTracing(t => t.AddAspNetCoreInstrumentation().AddOtlpExporter())
    .WithMetrics(m => m.AddAspNetCoreInstrumentation().AddOtlpExporter())
    .WithOpAmp();
// or: builder.AddLogfireFleet();
```

The server comes from the configuration's `OpAmp` section (`OpAmp:Endpoint`,
`OpAmp:Headers:<name>`, `OpAmp:StateDirectory`, `OpAmp:HeartbeatInterval`), else from the
variables above (`OTEL_OPAMP_ENDPOINT` and the rest); `WithOpAmp(o => ...)` wins over both. With
no endpoint it changes nothing. Without a state directory named, it keeps one of the user's own
by default, as the plugin does; `none` turns that off. A value it can't read never fails the host: a heartbeat interval
it can't read, or a negative one, is the default, with a warning through the application's logger (`OpAMP:
OpAmp:HeartbeatInterval unreadable, using the default: ...`); the core's Setup call then decides from the
settings as the plugin's does from the variables, naming `OpAmp:Endpoint`, `OpAmp:Headers` and
`OpAmp:HeartbeatInterval` in what it says; an endpoint that isn't a URL leaves
the application running unmanaged, with an error saying why (`OpAMP: the client did not start;
the SDK runs unmanaged: OpAmp:Endpoint is not a URL`). It does what the plugin does, with the same code
(`dotnet/shared`, compiled into both): one instance UID (kept in the state directory, and the
resource's `service.instance.id`, over one the application set before `WithOpAmp()`), the live sampler in place of the
application's while `head_sampling` is overridden (the application's again when it is local), and every OTLP
exporter gated, its signal told by each request's path
(`/v1/traces`, or gRPC's `TraceService/Export`; an endpoint with a path of its own isn't gated).
A hosted service starts the client once the SDK is built and says goodbye as the host stops. The
application's health checks, if it has any, are the agent's health, reported when they change.

What it cannot carry out, and so refuses: the `instrumentations` control (the application names
its instrumentations in code); `sampling_rate` with no tracer provider, or when a sampler is set
after `WithOpAmp()` (it says so: call it last). An exporter the gates aren't in front of is
reported ungoverned, as for the plugin: one that isn't OTLP (console, in-memory, Prometheus), an
OTLP exporter given an endpoint with a path of its own, one given an `HttpClientFactory` of its
own, and every exporter when the OTLP CA or client certificate files can't be used. Which these
are is read from the providers once they are built (from the SDK's internals, as the sampler is);
a processor or reader it can't see into counts as one. It doesn't matter where in the builder
the exporter is added, before `WithOpAmp()` or after. The providers are read again before each
remote config is decided, and every 30 s on the health timer, so a processor the application
adds to a built provider (`tracerProvider.AddProcessor`, `loggerProvider.AddProcessor`) is
reported at the next of those; the policy in force stays.
A tracer or meter provider the application builds on its own (`Sdk.CreateTracerProviderBuilder()`)
isn't under `WithOpAmp()`, and isn't seen.
Tests: `dotnet/Logfire.Fleet.Extensions.Hosting.Tests`, a host against an OpAMP server and a
collector on loopback.

## The application's own settings

The server may send the application settings of its own in the policy's `app_settings` control
(a feature flag, a verbosity), which the plugin and `WithOpAmp()` hand on rather than read
([app-settings.md](app-settings.md)). The application reads them through `OpAmpAppSettings`
(namespace `Logfire.Fleet`):

```csharp
using Logfire.Fleet;

if (OpAmpAppSettings.Get("checkout.new_flow", "off") == "on")
{
    // ...
}

var limit = OpAmpAppSettings.GetInt64("checkout.max_items", 50);

var changes = new ConcurrentQueue<IReadOnlySet<string>>();
using var subscription = OpAmpAppSettings.OnChange((settings, changed) => changes.Enqueue(changed));
// The work is done on the application's own thread, from the queue. Disposing it unsubscribes.
```

`Get(key, defaultValue)` is the value in force, exactly as sent, or `defaultValue`, never an
exception: before the first policy, without an OpAMP server, with neither the plugin nor
`WithOpAmp()` there, and when the policy in force does not have the key. `GetBool`, `GetInt64` and
`GetDouble` read one typed, by the rules every language shares, and are the default for anything
else. `Snapshot()` is every value in force, an `IReadOnlyDictionary<string, string>` in key order
that no later change alters. A handler given to `OnChange` gets that map and the keys added,
changed or removed (an `IReadOnlySet<string>`, enumerated in ordinal order), once per change, in
order, one at a time, on the OpAMP client's thread: keep it quick. An exception it throws is caught
and logged as an error (`OpAMP: an application settings handler threw ...`); the other handlers
are still called and the config is still APPLIED. Disposing what `OnChange` returns unsubscribes;
disposing it again does nothing. Any thread may read, subscribe and unsubscribe at any time, and a
reader sees the whole of one map or the whole of the next.

`OpAmpAppSettings` lives in `Logfire.Fleet.Client`, the assembly the plugin and the hosting
package already both depend on, so it is one type whichever of them fills it, and an application
that references either has it; it is a small static class with no dependency of its own, and with
nothing attached it answers every read with its default and never calls a handler. Both declare
`custom` (the setting behind `app_settings`) always, and put it in force after the SDK's settings,
under the same lock, from a load, an APPLIED config or a refresh alike: a handler sees the SDK's
settings of the same policy already in force. A policy whose `app_settings` is wrong is FAILED and
changes nothing.

With a state directory the values in force are saved and loaded again at the next start: the
plugin loads them as automatic instrumentation starts, before the application's `Main`, so they are
in force from its first line whether the server can be reached or not, and a handler it adds is
told of the server's changes from then on, not of those. `WithOpAmp()` loads them when the SDK is
built. A plugin that fails as it starts, after loading them, puts back the values that were in
force before and stops its agent, so it never puts them back later. `examples/dotnet-otel/Program.cs`
reads the flag `example.feature` and requests `/changed` from its main loop for each change it is
told of.

## How it is checked

- Unit tests (`dotnet/Logfire.Fleet.AutoInstrumentation.Tests`):
  - the sampler and the gate, on the real SDK types;
  - the next-start settings become the instrumentation variables;
  - the answers, saving and reporting follow the layer;
  - a policy that overrides what the plugin cannot carry out is refused, with the exact reason, and
    an exporter no gate is in front of is reported ungoverned with every setting still applied;
  - the UID is kept across starts, and a UID the server assigns is the next start's;
  - a second process on the same state directory runs unmanaged;
  - by default (no state directory named) the UID is kept across restarts, a second process at
    once gets a slot and a UID of its own, another service another UID; `none`, a
    `service.instance.id` in `OTEL_RESOURCE_ATTRIBUTES`, no home, one that can't be written and
    every slot taken each mean no state directory;
  - stopping never throws, even when the client stopped on an error;
  - instrumentation names map to upstream's variables whatever their punctuation;
  - the sampler the builder was given is read from it (the internal property);
  - the shared vectors (`testdata/sdk-settings`) through the real code: `sampling.json`
    through the policy and the sampler, `caps.json` through the sampler and the logs gate on an
    injected clock, `logs.json` and `redact.json` through the gate's rewriter, `debug.json` and
    `health.json` through the agent and its timer on injected clocks;
  - the ASP.NET Core `Filter` against a real Kestrel application, as automatic instrumentation's
    initializer sets it up (and under `WithOpAmp()` in the hosting tests): a path rule drops the
    whole trace, a remote parent decides, the application's `Filter` runs first, the cap counts;
  - the shared vectors `components.json` through the client's `SdkSettings.Components`, and the
    inventory each integration builds: names that the `instrumentations` control takes, versions,
    each exporter's name, where it sends, and `gated` true for the gated OTLP one alone (none,
    duplicates, one it doesn't know, file-based configuration), sent by the client to a server
    that asks for it in full;
  - live changes and reverting: rules, levels, caps and redaction come and go, a stale debug timer
    does nothing, the gate counts each attempt by its status;
  - telemetry past the gates (`OwnExportersTests`): another plugin's span exporter is reported
    ungoverned in the inventory and export health, and the policy is applied; the plugin's own
    gated exporter alone is governed; another plugin's log exporter is reported once its provider
    handles a record, with a policy already in force that stays; `OTEL_DOTNET_AUTO_SETUP_SDK=false`
    reports traces and metrics as ungoverned `app_provider`s and leaves the sampler's settings
    undeclared. Under `WithOpAmp()` (the hosting tests), a processor added to a built tracer
    provider is reported at the next decision, and one added to the logger provider at the next
    check, with export health sent at once;
  - the application's own settings (`AppSettingsTests`): reads before any policy and once
    `app_settings` is local; the typed reads against `custom.json`'s `typed` vectors and their edges; every
    `custom.json` case through the .NET wrapper's agent flow and `Controls`, and through the plugin's
    agent; a handler told once per change and never for the same map (sent again, another way, at the
    end of debug mode), in order, one at a time; an exception caught and logged;
    unsubscribing, also from inside a handler; readers and subscribers on other threads, and each
    policy's SDK settings and application values in force together; bad values FAILED with nothing
    changed; restarts with and without a state directory; a plugin that fails as it starts putting
    the values back; and `OpAmpAppSettings` itself filled by the plugin and by `WithOpAmp()` (the
    hosting tests).
- End to end: `python3 examples/dotnet-otel/try.py` (CI's `dotnet-otel` job), the checks every
  integration passes ([javaagent.md](javaagent.md#how-it-is-checked), `examples/integrations.py`).
  A program with no OpenTelemetry code runs under `instrument.sh`, and its HttpClient requests
  are traced. The OpAMP client's requests go through HttpClient too, so the check that they
  aren't traced fails if the suppression is taken out. Then the newer controls, each against the
  reference server, its telemetry through a recording proxy (runs 7 to 9 in the script): a path
  rule for ASP.NET Core requests, a scope level, redaction, the caps and their removal, a debug
  window ending on the agent's timer, and export health through a minute of refused exports. Last,
  `check_app_settings` ([app-settings.md](app-settings.md#how-it-is-checked)): the server turns
  `example.feature` on and off, a bad value is FAILED and changes nothing, the same values again tell
  nothing, and the next start has the saved value from the start. Then `check_truth`
  (`examples/integrations.py`) under two setups (`examples/dotnet-otel/Setups.cs`). The server
  offers one policy per control. A control is set aside when the policy is FAILED as an
  override the plugin can't carry out, or APPLIED with that override reported `local` in the
  effective config. Every other override must show in the telemetry, and the controls set aside
  must be exactly those the setup takes from the plugin. `truth-plugin-exporters`: a plugin of the
  application's own adds a span exporter and a log processor over OTLP to a second sink, reported
  ungoverned, with every control carried out on what reaches the first. `truth-own-sdk`: with
  `OTEL_DOTNET_AUTO_SETUP_SDK=false`, the application builds its own tracer and meter providers:
  the sampler's controls are set aside, and its providers reported as ungoverned `app_provider`s.
  `--local` runs it with this host's .NET SDK and native core instead of Docker.
