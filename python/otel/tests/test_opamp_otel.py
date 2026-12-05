# Copyright (c) 2026 Pydantic Services Inc.
# SPDX-License-Identifier: MIT

import io
import logging
import json
import os
import tempfile
import subprocess
import sys
import textwrap
import threading
import time
import uuid
import warnings
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import MappingProxyType

import pytest
from logfire_fleet_client import Notification, opamp_pb2
from logfire_fleet_client.sdk import SdkSettings, settings_pb2
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.sdk.trace.sampling import ALWAYS_OFF, ALWAYS_ON, ParentBased, TraceIdRatioBased

import logfire_fleet_otel
from _globals import sdk_globals
from _policy import FILE, V1, config_map, layer_decide, full, off, overrides, overrides_in, policy
from kept import keep_applied
from logfire_fleet_otel import Agent, Controls, Setup, disabled_instrumentations

APPLIED = opamp_pb2.RemoteConfigStatuses_APPLIED
FAILED = opamp_pb2.RemoteConfigStatuses_FAILED
LAYER = SdkSettings()


@pytest.fixture(autouse=True)
def _own_state_home(tmp_path_factory, monkeypatch):
    """The default state directory (and every child process's) under the test's own home."""
    home = tmp_path_factory.mktemp("state-home")
    monkeypatch.setenv("XDG_STATE_HOME", str(home))
    monkeypatch.setenv("LOCALAPPDATA", str(home))
    monkeypatch.setenv("HOME", str(home))


def settings(doc: str):
    """The settings as the layer hands them to the package where it built the SDK."""
    d = layer_decide(LAYER, config(doc), logfire_fleet_otel.sdk_host())
    assert d.apply is not None, d.status.error_message
    return d.apply


def config(body: str | None) -> opamp_pb2.AgentRemoteConfig:
    return opamp_pb2.AgentRemoteConfig(config=config_map(body), config_hash=(body or "").encode())


def effective(agent: Agent) -> dict:
    """The controls the agent's effective config reports overridden."""
    return overrides(agent.effective)


def prepared(tmp_path, **extra) -> tuple[Agent, dict]:
    env = {"OTEL_OPAMP_ENDPOINT": "http://server/v1/opamp", "OTEL_OPAMP_STATE_DIR": str(tmp_path), **extra}
    agent = Agent()
    agent.prepare(env)
    # Each call is a start of its own process: its state directory's lock is let go at once, as that
    # process ending would, so the next call is the restart that takes it back.
    if agent.setup is not None and agent.setup.state_lock is not None:
        os.close(agent.setup.state_lock)
        agent.setup.state_lock = None
    return agent, env


def private(path) -> bool:
    """Whether the file is its user's only: a mode of 0600, or on Windows a list allowing the user alone."""
    if os.name == "nt":
        from logfire_fleet_client import _windows

        return _windows.dacl(str(path)) == _windows.canonical(_windows.user_only())
    return path.stat().st_mode & 0o777 == 0o600


def test_the_sdks_sampler_until_a_rate_is_set_and_again_when_it_is_withdrawn():
    c = Controls()
    c.sampler.wrap(ALWAYS_OFF)
    assert c.sampler.current is ALWAYS_OFF
    c.apply(settings(policy(head_sampling={"ratio": 0.25})))
    assert c.sampler.current.get_description() == ParentBased(TraceIdRatioBased(0.25)).get_description()
    c.apply(settings(policy()))
    assert c.sampler.current is ALWAYS_OFF


def test_a_rate_set_before_the_sdk_builds_its_sampler_still_holds():
    c = Controls()
    c.apply(settings(policy(head_sampling={"ratio": 0})))
    c.sampler.wrap(ALWAYS_ON)
    assert c.sampler.current.get_description() == ParentBased(TraceIdRatioBased(0.0)).get_description()


def test_spans_stop_and_start_with_send_traces_and_a_rate_of_0_samples_nothing():
    c = Controls()
    out = InMemorySpanExporter()
    tracer = TracerProvider(sampler=c.sampler.wrap(ALWAYS_ON))
    tracer.add_span_processor(SimpleSpanProcessor(c.spans(out)))
    t = tracer.get_tracer("t")
    t.start_span("one").end()
    c.apply(settings(policy(signal_exports=off("traces"))))
    t.start_span("dropped").end()
    c.apply(settings(policy(head_sampling={"ratio": 0})))
    for _ in range(50):
        t.start_span("unsampled").end()
    c.apply(settings(policy()))
    t.start_span("two").end()
    assert [s.name for s in out.get_finished_spans()] == ["one", "two"]


def test_next_start_settings_become_the_instrumentations_switch():
    switch = policy(instrumentations={"disabled": ["requests", "flask"]})
    assert disabled_instrumentations(settings(switch), "urllib, requests") == "urllib,requests,flask"
    assert disabled_instrumentations(settings(policy(instrumentations={"all_disabled": True})), "x") == "*"
    assert disabled_instrumentations(settings(policy(instrumentations={"all_disabled": False})), "x") is None
    assert disabled_instrumentations(settings(policy()), "") is None


class _Told:
    """An agent for an endpoint, built with a service name, without a client: what it says of the
    notifications it is told. `in_use`: the endpoint the client would say it uses now."""

    def __init__(self, url: str, service: str = "", env: dict | None = None, **given) -> None:
        self.agent = logfire_fleet_otel.Agent()
        self.agent.prepare({"OTEL_OPAMP_ENDPOINT": url, "OTEL_OPAMP_STATE_DIR": "none", **(env or {})}, **given)
        with self.agent._lock:
            self.agent._built(service)
        self.uid = self.agent.uid
        self.in_use: str | None = None

    def notified(self, n: Notification) -> None:
        self.agent.tell(n, self.in_use)


def _reachability(endpoint: str, service: str = "") -> _Told:
    return _Told(endpoint, service)


def test_settings_read_as_the_sdk_reads_its_own():
    def env(**more):
        return {"OTEL_OPAMP_ENDPOINT": "http://s", "OTEL_OPAMP_STATE_DIR": "none", **more}

    assert Setup.from_env(env(OTEL_OPAMP_HEADERS="Authorization=Bearer%20abc, x=1=2,broken")).headers \
        == {"Authorization": "Bearer abc", "x": "1=2"}
    assert [Setup.from_env(env(OTEL_OPAMP_HEARTBEAT_INTERVAL=v)).heartbeat_ms for v in ["1500", "500ms", "30s", "2m"]] \
        == [1500, 500, 30_000, 120_000]
    assert Setup.from_env({}) is None
    s = Setup.from_env({"OTEL_OPAMP_ENDPOINT": " ws://s/v1/opamp ", "OTEL_OPAMP_HEARTBEAT_INTERVAL": "1s"})
    assert (s.endpoint, s.state_dir, s.heartbeat_ms) == ("ws://s/v1/opamp", None, 1000)


def test_a_bad_heartbeat_interval_warns_and_is_the_default(server, caplog):
    # As under opentelemetry-instrument, where an exception would skip all auto-instrumentation.
    for bad in ["soon", "-5s", "1h"]:
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="logfire_fleet_otel"):
            s = Setup.from_env({"OTEL_OPAMP_ENDPOINT": "http://s/v1/opamp", "OTEL_OPAMP_HEARTBEAT_INTERVAL": bad})
        assert s.heartbeat_ms == 0
        assert caplog.messages == [f'OpAMP: OTEL_OPAMP_HEARTBEAT_INTERVAL "{bad}" is not a duration (as 1500, '
                                   "500ms, 30s or 2m): using the default"]
    # Longer than a day: a day, the longest.
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="logfire_fleet_otel"):
        s = Setup.from_env({"OTEL_OPAMP_ENDPOINT": "http://s/v1/opamp", "OTEL_OPAMP_HEARTBEAT_INTERVAL": str(2**53)})
    assert s.heartbeat_ms == 86_400_000
    assert caplog.messages == [f'OpAMP: OTEL_OPAMP_HEARTBEAT_INTERVAL "{2**53}" is more than a day: a day it is, the longest']
    # A bad percent escape in the headers leaves that header out, with a warning naming it.
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="logfire_fleet_otel"):
        s = Setup.from_env({"OTEL_OPAMP_ENDPOINT": "http://s", "OTEL_OPAMP_STATE_DIR": "none",
                            "OTEL_OPAMP_HEADERS": "a=x%zzy,b=%,c=%e9,d=ok%21"})
    assert s.headers == {"d": "ok!"}
    assert caplog.messages == [f'OpAMP: OTEL_OPAMP_HEADERS: the value of "{k}" has a percent escape that can\'t be '
                               "decoded, so it is left out" for k in "abc"]
    # And the application is still managed, at the default.
    agent = Agent()
    try:
        agent.prepare({"OTEL_OPAMP_ENDPOINT": server.endpoint, "OTEL_OPAMP_HEARTBEAT_INTERVAL": "soon",
                       "OTEL_OPAMP_HEADERS": "x=%zz"})
        agent.start(Resource.create({"service.name": "checkout"}))
        server.wait(lambda: len(server.got) >= 1)
        assert agent.client is not None and agent.setup.heartbeat_ms == 0
    finally:
        agent.stop()


def test_live_settings_are_applied_at_once_and_reported_and_the_package_saves_nothing(tmp_path):
    agent, _ = prepared(tmp_path)
    doc = policy(head_sampling={"ratio": 0.5}, signal_exports=off("logs"))
    s = agent.remote_config(config(doc))
    assert s.status == APPLIED and s.last_remote_config_hash == doc.encode()
    assert not agent.controls.send_logs
    assert effective(agent) == {"head_sampling": {"ratio": 0.5}, "signal_exports": off("logs")}
    # The client keeps the config applied, in its own state: nothing of the package's own.


def described(server, configured: bool, tmp_path) -> dict:
    """The policy attributes of the description an agent's first message carries: a string's
    text, an array's strings."""
    agent, _ = prepared(tmp_path, OTEL_OPAMP_ENDPOINT=server.endpoint)
    agent.configured = configured
    agent.start(Resource.create({"service.name": "checkout"}))
    try:
        server.wait(lambda: any(m.HasField("agent_description") and m.instance_uid == agent.uid.bytes
                                for m in server.got))
    finally:
        agent.stop()
    desc = next(m.agent_description for m in server.got
                if m.HasField("agent_description") and m.instance_uid == agent.uid.bytes)
    out = {}
    for kv in desc.non_identifying_attributes:
        if kv.key.startswith("logfire.opamp."):
            v = kv.value
            out[kv.key] = ([x.string_value for x in v.array_value.values] if v.WhichOneof("value") == "array_value"
                           else v.string_value)
    return out


def test_the_description_names_the_policy_formats_and_the_controls_this_sdk_carries_out(server, tmp_path,
                                                                                      monkeypatch):
    sdk_globals(monkeypatch)
    ours = described(server, True, tmp_path / "ours")
    assert ours["logfire.opamp.config_format"] == V1
    assert {"head_sampling", "signal_exports.traces", "sampling_rules", "debug", "app_settings",
            "instrumentations"} <= set(ours["logfire.opamp.supported_controls"])
    # Under another configurator the sampler is not this package's; the gates are, on its SDK.
    other = described(server, False, tmp_path / "other")["logfire.opamp.supported_controls"]
    assert "head_sampling" not in other and "debug" not in other
    assert {"signal_exports.traces", "attribute_redaction", "app_settings"} <= set(other)
    # With no SDK behind the global providers there is nothing to gate either.
    monkeypatch.undo()
    bare = described(server, False, tmp_path / "bare")["logfire.opamp.supported_controls"]
    assert "signal_exports.traces" not in bare and "app_settings" in bare


def test_a_next_start_change_is_applied_where_the_client_keeps_state_and_refused_where_none_is(tmp_path):
    agent, _ = prepared(tmp_path)
    urllib = policy(instrumentations={"disabled": ["urllib"]})
    assert agent.remote_config(config(urllib)).status == APPLIED
    agent, _ = prepared("none")
    s = agent.remote_config(config(urllib))
    assert s.status == FAILED and "needs somewhere to keep state" in s.error_message


def test_the_settings_to_start_with_are_the_config_the_client_kept_applied(tmp_path):
    agent, _ = prepared(tmp_path)
    assert agent.controls.sampler._rate is None and effective(agent) == {}
    keep_applied(tmp_path, policy(head_sampling={"ratio": 0.5}).encode())
    agent, _ = prepared(tmp_path)
    assert agent.controls.sampler._rate == 0.5 and effective(agent) == {"head_sampling": {"ratio": 0.5}}
    # A config applied with no policy: every setting the SDK's own.
    keep_applied(tmp_path, None)
    agent, _ = prepared(tmp_path)
    assert agent.controls.sampler._rate is None and effective(agent) == {}
    # A client state that doesn't read: the SDK's own too.
    (tmp_path / "opamp-state").write_bytes(b"\xff\xff")
    agent, _ = prepared(tmp_path)
    assert agent.controls.sampler._rate is None


def test_a_config_applied_through_the_server_is_where_the_next_start_begins(tmp_path, monkeypatch):
    sdk_globals(monkeypatch)
    # The server hears APPLIED once the client has saved the config with its state: a start after
    # that comes back to it, with no file of the package's own.
    offer = config(policy(head_sampling={"ratio": 0.5}, signal_exports=off("logs")))
    server = _Server(reply=lambda msg: opamp_pb2.ServerToAgent(instance_uid=msg.instance_uid, remote_config=offer)
                     if msg.HasField("agent_description") else None)
    applied = lambda m: m.HasField("remote_config_status") and m.remote_config_status.status == APPLIED  # noqa: E731
    agent = Agent()
    agent.configured = True
    try:
        agent.prepare({"OTEL_OPAMP_ENDPOINT": server.endpoint, "OTEL_OPAMP_STATE_DIR": str(tmp_path),
                       "OTEL_OPAMP_HEARTBEAT_INTERVAL": "1s"})
        agent.start(Resource.create({"service.name": "checkout"}))
        server.wait(lambda: any(applied(m) for m in server.got))
    finally:
        agent.stop()
        server.close()
    again = Agent()
    again.prepare({"OTEL_OPAMP_ENDPOINT": server.endpoint, "OTEL_OPAMP_STATE_DIR": str(tmp_path)})
    assert again.controls.sampler._rate == 0.5 and not again.controls.send_logs
    assert effective(again) == {"head_sampling": {"ratio": 0.5}, "signal_exports": off("logs")}


def test_a_wrong_config_is_failed_and_changes_nothing(tmp_path):
    agent, _ = prepared(tmp_path)
    agent.remote_config(config(policy(signal_exports=off("traces"))))
    s = agent.remote_config(config(policy(head_sampling={"ratio": 2})))
    assert s.status == FAILED and s.error_message.startswith("head_sampling:")
    assert not agent.controls.send_traces
    assert effective(agent) == {"signal_exports": off("traces")}


def test_next_start_settings_wait_for_the_restart_then_switch_instrumentations_off(tmp_path):
    agent, _ = prepared(tmp_path)
    switch = policy(instrumentations={"disabled": ["urllib"]})
    assert agent.remote_config(config(switch)).status == APPLIED
    assert effective(agent) == {}
    keep_applied(tmp_path, switch.encode())  # as the client does, before APPLIED goes out
    _, env = prepared(tmp_path, OTEL_PYTHON_DISABLED_INSTRUMENTATIONS="requests")
    assert env["OTEL_PYTHON_DISABLED_INSTRUMENTATIONS"] == "requests,urllib"


def test_without_a_state_directory_a_next_start_change_is_failed():
    agent = Agent()
    agent.prepare({"OTEL_OPAMP_ENDPOINT": "http://server/v1/opamp"})
    s = agent.remote_config(config(policy(instrumentations={"all_disabled": True})))
    assert s.status == FAILED
    assert s.error_message == ("instrumentations: takes effect at the next start, which needs somewhere to keep "
                               "state")
    assert agent.remote_config(config(policy(head_sampling={"ratio": 0.5}))).status == APPLIED


def test_one_uid_names_the_instance_and_is_kept_and_the_exporters_are_left_as_named(tmp_path):
    first, env1 = prepared(tmp_path, OTEL_RESOURCE_ATTRIBUTES="deployment.environment.name=prod,service.instance.id=x")
    assert first.uid.version == 7
    # The exporters are the SDK's to build; the gates go in front of them once they are built.
    assert "OTEL_METRICS_EXPORTER" not in env1
    # The user's only (docs/state-file.md): a mode of 0600, or on Windows an access-control list.
    assert private(tmp_path / "instance-uid")
    second, _ = prepared(tmp_path, OTEL_METRICS_EXPORTER="console,otlp")
    assert second.uid == first.uid
    # Without state, a UUID the user gave is used.
    given = uuid.uuid4()
    a = Agent()
    a.prepare({"OTEL_OPAMP_ENDPOINT": "http://s", "OTEL_RESOURCE_ATTRIBUTES": f"service.instance.id={given}"})
    assert a.uid == given


def test_a_state_directory_it_cant_save_in_keeps_a_given_uuid(tmp_path):
    """Issue #218: with a state directory nothing can be saved in, no UID is kept, so a UUID
    service.instance.id names the instance at every start, as without a state directory; not a
    new UID each start."""
    (tmp_path / "file").write_text("")
    given = uuid.uuid4()
    for _ in range(2):
        agent, _ = prepared(tmp_path / "file" / "state", OTEL_RESOURCE_ATTRIBUTES=f"service.instance.id={given}")
        assert agent.uid == given
    # Nothing given: a new one each start (there is nowhere to keep it).
    agent, _ = prepared(tmp_path / "file" / "state")
    assert agent.uid.version == 7


def test_send_metrics_is_carried_out_beside_a_metric_reader_that_cant_be_stopped(tmp_path):
    # A pull reader (prometheus) can't be gated: it is reported ungoverned once the SDK is built
    # (test_inventory.py), and the policy is in force on every exporter that can.
    agent, _ = prepared(tmp_path, OTEL_METRICS_EXPORTER="console,prometheus")
    s = agent.remote_config(config(policy(signal_exports=off("metrics", "logs"))))
    assert s.status == APPLIED, s.error_message
    assert not agent.controls.send_metrics and not agent.controls.send_logs


def test_without_an_endpoint_nothing_changes():
    env = {"OTEL_METRICS_EXPORTER": "otlp"}
    a = Agent()
    a.prepare(env)
    assert not a.on and env == {"OTEL_METRICS_EXPORTER": "otlp"}
    assert logfire_fleet_otel.AGENT is not a


class _Recording:
    """An exporter that records what reaches it."""

    def __init__(self) -> None:
        self.batches = []

    def export(self, batch, *args, **kwargs):
        self.batches.append(batch)
        return "exported"

    def shutdown(self, *args, **kwargs):
        pass

    def force_flush(self, *args, **kwargs):
        return True


def test_a_retried_logfire_export_is_decided_and_counted_once_and_redacted_each_time():
    """Regression: Logfire's RetryFewerSpansSpanExporter wrapped the gate, so halves re-sent after a
    body-too-large error went through it again: the log cap charged twice dropped admitted log
    spans, counted as both failed and filtered. The gate now sits above the retries, redaction
    under them."""
    from logfire._internal.exporters.otlp import BodyTooLargeError, RetryFewerSpansSpanExporter
    from opentelemetry.sdk.trace import ReadableSpan
    from opentelemetry.sdk.trace.export import SpanExportResult
    from opentelemetry.sdk.util.instrumentation import InstrumentationScope

    from logfire_fleet_otel._logfire import _gated_spans

    class Sender(_Recording):
        def export(self, batch, *args, **kwargs):
            if len(batch) > 2:
                raise BodyTooLargeError(len(batch), 2)
            self.batches.append(list(batch))
            return SpanExportResult.SUCCESS

    log = lambda name: ReadableSpan(name=name, attributes={"logfire.span_type": "log", "logfire.level_num": 9, "k": "v"},  # noqa: E731
                                    instrumentation_scope=InstrumentationScope("logfire"))
    c = Controls(clock=lambda: 0)
    c.apply(settings(policy(log_rate_limit={"records_per_second": 4}, attribute_redaction={"mask": ["k"]})))
    sender = Sender()
    assert _gated_spans(c, RetryFewerSpansSpanExporter, sender).export([log(n) for n in "abcd"]) \
        is SpanExportResult.SUCCESS
    assert [[s.name for s in b] for b in sender.batches] == [["a", "b"], ["c", "d"]]
    assert {s.attributes["k"] for b in sender.batches for s in b} == {"[REDACTED]"}
    logs = c.counts().logs
    assert (logs.exports_ok, logs.exports_failed, logs.items_failed, logs.items_filtered) == (1, 0, 0, 0)


def test_logs_stop_and_start_with_send_logs():
    from opentelemetry.sdk._logs.export import LogRecordExportResult

    c = Controls()
    inner = _Recording()
    gated = c.logs(inner)
    assert gated.export(["a"]) == "exported"
    c.apply(settings(policy(signal_exports=off("logs"))))
    assert gated.export(["b"]) == LogRecordExportResult.SUCCESS
    assert inner.batches == [["a"]]


def test_the_logfire_sdks_logs_go_through_the_log_controls_not_the_trace_ones():
    """Regression: the Logfire SDK's logs are spans (logfire.span_type log), so the log controls
    did nothing to them while Fleet said Applied. With log_spans they pass the log gate: off,
    the level (per scope by the Python logger), the rate cap; and send_traces leaves them be."""
    from opentelemetry.sdk.trace import ReadableSpan
    from opentelemetry.sdk.util.instrumentation import InstrumentationScope

    def span(name, level=None, logger=None, kind="log"):
        attrs = {"logfire.span_type": kind}
        if level is not None:
            attrs["logfire.level_num"] = level
        if logger is not None:
            attrs["logfire.logger_name"] = logger
        return ReadableSpan(name=name, attributes=attrs, instrumentation_scope=InstrumentationScope("logfire"))

    request = span("GET /", kind="span")
    info, warn, noisy_error = span("info", 9), span("warn", 13), span("noisy", 17, logger="noisy.lib")
    batch = [request, info, warn, noisy_error]
    c = Controls()
    inner = _Recording()
    gated = c.spans(inner, log_spans=True)

    c.apply(settings(policy(log_levels={"level": "warn", "scopes": {"noisy.lib": "off"}})))
    gated.export(batch)
    assert [s.name for s in inner.batches[-1]] == ["GET /", "warn"]
    assert c.counts().logs.items_filtered == 2

    c.apply(settings(policy(signal_exports=off("logs"))))
    gated.export(batch)
    assert [s.name for s in inner.batches[-1]] == ["GET /"]

    c.apply(settings(policy(signal_exports=off("traces"))))
    gated.export(batch)
    assert [s.name for s in inner.batches[-1]] == ["info", "warn", "noisy"]

    c.apply(settings(policy(log_rate_limit={"records_per_second": 1})))
    gated.export(batch)
    assert [s.name for s in inner.batches[-1]] == ["GET /", "info"]

    # The OpenTelemetry SDK's own span gate has no Logfire logs: everything is a span to it.
    plain = Controls()
    plain_inner = _Recording()
    plain.apply(settings(policy(signal_exports=off("logs"))))
    plain.spans(plain_inner).export(batch)
    assert plain_inner.batches == [batch]


def test_send_logs_level_drops_records_below_it_live():
    from opentelemetry._logs import LogRecord, SeverityNumber
    from opentelemetry.sdk._logs import ReadableLogRecord
    from opentelemetry.sdk._logs.export import LogRecordExportResult

    def record(severity):
        return ReadableLogRecord(LogRecord(body="m", severity_number=severity), Resource.create({}))

    debug, info, warn, error = (record(SeverityNumber[n]) for n in ("DEBUG", "INFO", "WARN", "ERROR"))
    unspecified, unset = record(SeverityNumber.UNSPECIFIED), record(None)
    batch = [debug, info, warn, error, unspecified, unset]
    c = Controls()
    inner = _Recording()
    gated = c.logs(inner)
    c.apply(settings(policy(log_levels={"level": "warn"})))
    assert c.logs_min_severity == 13
    gated.export(batch)
    assert inner.batches[-1] == [warn, error, unspecified, unset]
    # A batch with nothing at or above the level doesn't reach the exporter.
    assert gated.export([debug, info]) == LogRecordExportResult.SUCCESS
    assert len(inner.batches) == 1
    c.apply(settings(policy(log_levels={"level": "warn"}, signal_exports=off("logs"))))
    assert gated.export(batch) == LogRecordExportResult.SUCCESS
    assert len(inner.batches) == 1
    c.apply(settings(policy()))
    assert c.logs_min_severity is None
    gated.export(batch)
    assert inner.batches[-1] == batch


def test_send_logs_level_is_not_declared_with_send_logs_when_another_configurator_built_the_sdk():
    live = list(logfire_fleet_otel.sdk_host(configured=False, governed=False).live)
    assert "send_logs" not in live and "send_logs_level" not in live
    assert "send_logs_level" in logfire_fleet_otel.sdk_host().live


def test_the_metric_gate_stops_its_exporter_with_send_metrics():
    from opentelemetry.sdk.metrics.export import MetricExportResult

    inner = _Recording()
    gated = logfire_fleet_otel.GatedMetricExporter(inner)
    logfire_fleet_otel.AGENT.controls.apply(settings(policy(signal_exports=off("metrics"))))
    try:
        assert gated.export("m") == MetricExportResult.SUCCESS
        assert inner.batches == []
    finally:
        logfire_fleet_otel.AGENT.controls.apply(settings(policy()))
    assert gated.export("m") == "exported"


def test_the_clients_own_requests_are_not_traced(tmp_path):
    # aiohttp (the client's HTTP library) instrumented before the client starts: every request it
    # made would be a span, were it not the agent's own.
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from opentelemetry import trace
    from opentelemetry.instrumentation.aiohttp_client import AioHttpClientInstrumentor
    from opentelemetry.sdk.resources import Resource

    seen = []

    class OpAMP(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            seen.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "application/x-protobuf")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), OpAMP)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    out = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(out))
    trace.set_tracer_provider(provider)
    AioHttpClientInstrumentor().instrument()
    try:
        agent = Agent()
        agent.prepare({"OTEL_OPAMP_ENDPOINT": f"http://127.0.0.1:{server.server_port}/v1/opamp",
                       "OTEL_OPAMP_HEARTBEAT_INTERVAL": "1s"})
        agent.start(Resource.create({"service.name": "checkout"}))
        deadline = time.time() + 10
        while len(seen) < 3 and time.time() < deadline:
            time.sleep(0.1)
        agent.stop()
    finally:
        AioHttpClientInstrumentor().uninstrument()
        server.shutdown()
    assert len(seen) >= 3
    assert [s.name for s in out.get_finished_spans()] == []


class _Server:
    """An OpAMP server over plain HTTP: keeps every message, answers with `reply` (or nothing)."""

    def __init__(self, reply=None) -> None:
        self.got: list[opamp_pb2.AgentToServer] = []
        #: Each request's headers, names lowercased.
        self.headers: list[dict[str, str]] = []
        got, seen = self.got, self.headers

        class OpAMP(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                msg = opamp_pb2.AgentToServer.FromString(self.rfile.read(int(self.headers["Content-Length"])))
                got.append(msg)
                seen.append({k.lower(): v for k, v in self.headers.items()})
                answer = (reply and reply(msg)) or opamp_pb2.ServerToAgent(instance_uid=msg.instance_uid)
                body = answer.SerializeToString()
                self.send_response(200)
                self.send_header("Content-Type", "application/x-protobuf")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self._http = ThreadingHTTPServer(("127.0.0.1", 0), OpAMP)
        threading.Thread(target=self._http.serve_forever, daemon=True).start()
        self.port = self._http.server_port
        self.endpoint = f"http://127.0.0.1:{self.port}/v1/opamp"

    def wait(self, cond, seconds: float = 10) -> None:
        deadline = time.time() + seconds
        while not cond() and time.time() < deadline:
            time.sleep(0.05)
        assert cond()

    def close(self) -> None:
        self._http.shutdown()
        self._http.server_close()


@pytest.fixture
def server():
    s = _Server()
    yield s
    s.close()


def test_a_remote_config_offered_at_once_is_answered_however_late_the_starting_thread_wakes(monkeypatch):
    # The first reply offers a config. The client hands the notification over on its own loop as
    # soon as it has started; the thread that started it may not have run again by then (a loaded
    # machine). The offer must still be carried out and answered, not dropped.
    offer = config(policy(signal_exports=off("traces")))
    server = _Server(reply=lambda msg: opamp_pb2.ServerToAgent(instance_uid=msg.instance_uid, remote_config=offer)
                     if msg.HasField("agent_description") else None)

    def status(msg, st):
        return msg.HasField("remote_config_status") and msg.remote_config_status.status == st

    real = logfire_fleet_otel.asyncio.run_coroutine_threadsafe

    class Late:
        """The starting thread's wait, woken only once the agent has told the server APPLYING:
        the notification is out by then."""

        def __init__(self, fut) -> None:
            self._fut = fut

        def result(self, timeout=None):
            out = self._fut.result(timeout)
            server.wait(lambda: any(status(m, opamp_pb2.RemoteConfigStatuses_APPLYING) for m in server.got))
            return out

    monkeypatch.setattr(logfire_fleet_otel.asyncio, "run_coroutine_threadsafe", lambda coro, loop: Late(real(coro, loop)))
    agent = Agent()
    agent.configured = True  # as when the package's Configurator built the SDK
    try:
        agent.prepare({"OTEL_OPAMP_ENDPOINT": server.endpoint, "OTEL_OPAMP_HEARTBEAT_INTERVAL": "1s"})
        agent.start(Resource.create({"service.name": "checkout"}))
        server.wait(lambda: any(status(m, APPLIED) for m in server.got))
        assert not agent.controls.send_traces
    finally:
        monkeypatch.undo()
        agent.stop()
        server.close()


def test_the_goodbye_reaches_a_server_named_by_host_at_exit(server):
    # By the time atexit runs, the thread pool that resolves host names takes no more work: the
    # goodbye goes before it shuts down, and exit raises nothing either way.
    child = textwrap.dedent(f"""
        import time, logfire_fleet_otel
        from opentelemetry.sdk.resources import Resource
        agent = logfire_fleet_otel.AGENT
        agent.prepare({{"OTEL_OPAMP_ENDPOINT": "http://localhost:{server.port}/v1/opamp"}})
        agent.start(Resource.create({{"service.name": "checkout"}}))
        while not agent.client._x._session:
            time.sleep(0.05)
        time.sleep(0.5)
        agent.client._x._session.connector.clear_dns_cache()  # as once aiohttp's 10 s cache expires
    """)
    run = subprocess.run([sys.executable, "-c", child], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0 and "Traceback" not in run.stderr, run.stderr
    assert server.got and server.got[-1].HasField("agent_disconnect")


def test_the_uid_reaches_the_sdk_not_the_environment_so_a_child_process_is_not_the_same_instance(monkeypatch):
    env = {"OTEL_OPAMP_ENDPOINT": "http://server/v1/opamp",
           "OTEL_RESOURCE_ATTRIBUTES": "deployment.environment.name=prod"}
    agent = Agent()
    agent.prepare(env)
    assert env["OTEL_RESOURCE_ATTRIBUTES"] == "deployment.environment.name=prod"
    child = Agent()
    child.prepare(dict(env))  # a child process under opentelemetry-instrument, with the parent's environment
    assert child.uid != agent.uid
    # The configurator gives it to the SDK, over what the environment says.
    built = {}
    monkeypatch.setattr(logfire_fleet_otel._OTelSDKConfigurator, "_configure", lambda self, **kw: built.update(kw))
    monkeypatch.setattr(logfire_fleet_otel, "AGENT", agent)
    logfire_fleet_otel.Configurator()._configure(resource_attributes={"a": "b", "service.instance.id": "mine"})
    assert built["resource_attributes"] == {"a": "b", "service.instance.id": str(agent.uid)}
    assert agent.configured


def test_a_forked_child_drops_the_parents_client_and_the_parent_carries_on(server, tmp_path):
    if not hasattr(os, "fork"):
        pytest.skip("no fork")
    agent, _ = prepared(tmp_path, OTEL_OPAMP_ENDPOINT=server.endpoint, OTEL_OPAMP_HEARTBEAT_INTERVAL="100ms")
    agent.start(Resource.create({"service.name": "checkout"}))
    server.wait(lambda: len(server.got) >= 1)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)  # forking with threads
        pid = os.fork()
    if pid == 0:
        ok = False
        try:
            began = time.monotonic()
            agent.stop()
            ok = agent.client is None and time.monotonic() - began < 1
        finally:
            os._exit(0 if ok else 1)
    _, status = os.waitpid(pid, 0)
    assert os.waitstatus_to_exitcode(status) == 0
    before = len(server.got)
    server.wait(lambda: len(server.got) > before)  # the parent still checks in
    agent.stop()
    assert [m.HasField("agent_disconnect") for m in server.got].count(True) == 1


def test_a_forked_worker_follows_the_live_settings_its_parent_is_given(server, tmp_path):
    """gunicorn's model: the parent is the instance, its forked workers serve. A setting the
    server sends the parent after the fork reaches every worker."""
    if not hasattr(os, "fork"):
        pytest.skip("no fork")
    agent, _ = prepared(tmp_path, OTEL_OPAMP_ENDPOINT=server.endpoint, OTEL_OPAMP_HEARTBEAT_INTERVAL="100ms")
    agent.configured = True  # the package's Configurator built the SDK
    agent.start(Resource.create({"service.name": "checkout"}))
    server.wait(lambda: len(server.got) >= 1)
    assert agent._relay is None  # nothing is made for a process that never forks
    agent.remote_config(config(policy(head_sampling={"ratio": 0.5})))
    ready_r, ready_w = os.pipe()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)  # forking with threads
        pid = os.fork()
    if pid == 0:
        ok = False
        try:
            c = agent.controls
            forked_with = (c.sampler._rate, c.send_traces)
            os.write(ready_w, b"x")
            deadline = time.monotonic() + 10
            while (c.sampler._rate, c.send_traces) != (0.25, False) and time.monotonic() < deadline:
                time.sleep(0.05)
            ok = forked_with == (0.5, True) and (c.sampler._rate, c.send_traces) == (0.25, False)
            ok = ok and agent.client is None  # a worker never talks to the server
        finally:
            os._exit(0 if ok else 1)
    os.read(ready_r, 1)
    relay = agent._relay
    assert relay is not None and relay.exists()
    agent.remote_config(config(policy(head_sampling={"ratio": 0.25}, signal_exports=off("traces"))))
    _, status = os.waitpid(pid, 0)
    assert os.waitstatus_to_exitcode(status) == 0
    agent.stop()
    assert not relay.parent.exists()  # the parent cleans up; its workers keep what's in force
    # One instance: the workers never said hello or goodbye.
    assert {m.instance_uid for m in server.got} == {agent.uid.bytes}


def test_a_forked_worker_never_waits_on_a_lock_its_parent_held(tmp_path):
    """A thread of the parent's that held a gate's or the sampler's lock as the parent forked (an
    export, a capped sampling decision) isn't in the worker: the worker's locks are its own, and
    the trace cap, the log cap, the counts and the application's settings go on working there.
    They used to be the parent's, held for ever in the worker: its first capped span waited."""
    if not hasattr(os, "fork"):
        pytest.skip("no fork")
    controls = Controls(clock=lambda: 0)
    controls.apply(settings_pb2.Settings(sampling_traces_per_second=5, send_logs_per_second=5))
    held = [controls.sampler._cap._lock, controls.logs_cap._lock, controls.traces._lock, controls.app._telling]
    taken, release = threading.Event(), threading.Event()

    def hold():
        for lock in held:
            lock.acquire()
        taken.set()
        release.wait()
        for lock in reversed(held):
            lock.release()

    threading.Thread(target=hold, daemon=True).start()
    taken.wait()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)  # forking with threads
        pid = os.fork()
    if pid == 0:
        done = threading.Event()

        def use():
            controls.sampler._cap.take(1)
            controls.logs_cap.admitted([object()], object())
            controls.traces.exported(1, None)
            controls.app.put({"flag": "on"})
            done.set()

        threading.Thread(target=use, daemon=True).start()
        os._exit(0 if done.wait(5) else 1)
    _, status = os.waitpid(pid, 0)
    release.set()
    assert os.waitstatus_to_exitcode(status) == 0


def test_a_worker_keeps_its_settings_when_the_relay_is_gone(tmp_path):
    agent = Agent()
    relay = tmp_path / "live-settings.pb"
    relay.write_bytes(settings_pb2.Settings(sampling_rate=0.1, send_logs=False).SerializeToString())
    follower = threading.Thread(target=agent._follow, args=(relay, 0.01), daemon=True)
    follower.start()
    deadline = time.monotonic() + 5
    while agent.controls.sampler._rate != 0.1 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert (agent.controls.sampler._rate, agent.controls.send_logs) == (0.1, False)
    # A foreign file: read again, not applied. Put in place whole, as the parent puts its own
    # (save_state renames a new file over the old one). Written in place it is empty for a moment,
    # and an empty file is a message, every setting at its default: caught then (the follower
    # looks every 10 ms here), the worker took the defaults, and the rate was None.
    garbage = tmp_path / "garbage"
    garbage.write_bytes(b"\xff\xff not a message")
    os.replace(garbage, relay)
    time.sleep(0.1)
    assert agent.controls.sampler._rate == 0.1
    relay.unlink()
    follower.join(5)
    assert not follower.is_alive()
    assert agent.controls.sampler._rate == 0.1


def test_settings_another_configurator_would_not_carry_out_are_refused(server, tmp_path):
    agent, _ = prepared(tmp_path, OTEL_OPAMP_ENDPOINT=server.endpoint)
    agent.start(Resource.create({"service.name": "checkout"}))  # our Configurator never ran
    try:
        s = agent.remote_config(config(policy(head_sampling={"ratio": 0.5},
                                              signal_exports=off("traces", "metrics", "logs"))))
        metrics = agent.remote_config(config(policy(signal_exports=off("metrics"))))
    finally:
        agent.stop()
    assert s.status == FAILED
    assert s.error_message == "head_sampling: this SDK cannot apply the requested override"
    # The gated metric exporter is still the SDK's.
    assert metrics.status == APPLIED and effective(agent) == {"signal_exports": off("metrics")}
    ours, _ = prepared(tmp_path / "ours", OTEL_OPAMP_ENDPOINT=server.endpoint)
    ours.configured = True
    ours.start(Resource.create({"service.name": "checkout"}))
    try:
        ours.remote_config(config(policy(head_sampling={"ratio": 0.5}, signal_exports=off("traces"))))
    finally:
        ours.stop()
    assert effective(ours) == {"head_sampling": {"ratio": 0.5}, "signal_exports": off("traces")}


def test_built_again_by_this_package_the_host_is_what_it_carries_out_now(server, tmp_path, monkeypatch):
    # manage() under the application's own SDK, then configure_logfire(): the second build's
    # sampler is the package's, so a rate the server sends is carried out. The host used to stay
    # the first build's, and the rate was refused for as long as the process ran.
    sdk_globals(monkeypatch)
    agent, _ = prepared(tmp_path, OTEL_OPAMP_ENDPOINT=server.endpoint)
    agent.start(Resource.create({"service.name": "checkout"}), tracer_provider=TracerProvider())
    try:
        before = agent.remote_config(config(policy(head_sampling={"ratio": 0.5})))
        agent.configured = True  # as configure_logfire() sets it, before building its SDK
        agent.start(Resource.create({"service.name": "checkout"}), tracer_provider=TracerProvider())
        after = agent.remote_config(config(policy(head_sampling={"ratio": 0.5})))
    finally:
        agent.stop()
    assert before.status == FAILED and after.status == APPLIED, after.error_message
    assert set(logfire_fleet_otel.SAMPLER) <= set(agent.host.live)


def test_with_a_configuration_file_the_instance_is_managed_and_gated_but_the_sampler_isnt_ours(server, tmp_path,
                                                                                               monkeypatch):
    sdk_globals(monkeypatch)
    monkeypatch.setenv("OTEL_CONFIG_FILE", str(tmp_path / "otel.yaml"))
    agent, _ = prepared(tmp_path, OTEL_OPAMP_ENDPOINT=server.endpoint)
    agent.start(Resource.create({"service.name": "checkout"}))  # what the Configurator does after the file's SDK
    agent.start(Resource.create({"service.name": "checkout"}))  # once only, should upstream's hook run too
    try:
        s = agent.remote_config(config(policy(head_sampling={"ratio": 0.5},
                                              signal_exports=off("traces", "metrics", "logs"),
                                              instrumentations={"disabled": ["requests"]})))
        switch = agent.remote_config(config(policy(instrumentations={"disabled": ["requests"]})))
    finally:
        agent.stop()
    assert s.status == FAILED
    assert s.error_message == "head_sampling: this SDK cannot apply the requested override"
    assert switch.status == APPLIED
    # The file's sampler isn't the package's; the gates go in front of the file's exporters.
    assert not set(agent.host.live) & {*logfire_fleet_otel.SAMPLER, *logfire_fleet_otel.DEBUG}
    assert {"custom", "send_traces", "mask_attributes"} <= set(agent.host.live)
    assert list(agent.host.next_start) == ["deactivate_instrumentations", "deactivate_all_instrumentations"]
    assert effective(agent) == {}  # the switch is pending the next start, which reads it


def test_a_uid_the_server_assigns_is_kept_for_the_next_start(tmp_path):
    assigned = uuid.uuid4()

    def reply(msg):
        if msg.instance_uid != assigned.bytes:
            return opamp_pb2.ServerToAgent(instance_uid=msg.instance_uid,
                                           agent_identification=opamp_pb2.AgentIdentification(
                                               new_instance_uid=assigned.bytes))
        return None

    server = _Server(reply)
    try:
        first, _ = prepared(tmp_path, OTEL_OPAMP_ENDPOINT=server.endpoint, OTEL_OPAMP_HEARTBEAT_INTERVAL="100ms")
        first.start(Resource.create({"service.name": "checkout"}))
        server.wait(lambda: (tmp_path / "instance-uid").read_text(encoding="utf-8") == str(assigned))
        first.stop()
        assert private(tmp_path / "instance-uid")
        second, _ = prepared(tmp_path, OTEL_OPAMP_ENDPOINT=server.endpoint)
        assert second.uid == assigned
        before = len(server.got)
        second.start(Resource.create({"service.name": "checkout"}))
        server.wait(lambda: len(server.got) > before)
        second.stop()
        assert {m.instance_uid for m in server.got[before:]} == {assigned.bytes}
    finally:
        server.close()


def test_the_instance_uid_changed_notification_is_saved(tmp_path):
    agent, _ = prepared(tmp_path)
    new = uuid.uuid4()
    agent._notified(Notification("instance_uid_changed", instance_uid=new.bytes))
    assert agent.uid == new and (tmp_path / "instance-uid").read_text(encoding="utf-8") == str(new)


def test_a_state_from_a_newer_version_is_warned_about(tmp_path, caplog):
    agent, _ = prepared(tmp_path)
    with caplog.at_level(logging.WARNING, logger="logfire_fleet_otel"):
        agent._notified(Notification("state_from_newer_version", state_version=2))
    assert caplog.messages == ["OpAMP: the saved state was written by a newer version of this SDK (state format 2), "
                               "which this one can't read: it is kept as it is, and this run saves nothing"]


def test_under_gevent_the_client_leaves_the_applications_own_event_loop_free(server):
    """Locust's model: gevent patches threading, so a thread is a greenlet on the one OS thread,
    and asyncio runs one loop there at a time. The client's loop must not be that one: an asyncio
    loop the application runs in a greenlet (locust-plugins' Playwright users) still runs, and the
    client still checks in."""
    pytest.importorskip("gevent")
    child = textwrap.dedent(f"""
        from gevent import monkey
        monkey.patch_all()
        import asyncio, gevent, logfire_fleet_otel
        from opentelemetry.sdk.resources import Resource
        agent = logfire_fleet_otel.AGENT
        agent.prepare({{"OTEL_OPAMP_ENDPOINT": "http://127.0.0.1:{server.port}/v1/opamp",
                        "OTEL_OPAMP_HEARTBEAT_INTERVAL": "100ms"}})
        agent.start(Resource.create({{"service.name": "load-generator"}}))
        gevent.sleep(0.5)
        loop = asyncio.new_event_loop()
        ran = []
        loop.call_soon(lambda: (ran.append(True), loop.stop()))
        g = gevent.spawn(loop.run_forever)
        g.join(timeout=5)
        assert g.successful() and ran, g.exception
        loop.close()  # (left to the collector, Windows' proactor loop fails closing under gevent)
        gevent.sleep(0.5)
        agent.stop()
    """)
    run = subprocess.run([sys.executable, "-c", child], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0 and "Traceback" not in run.stderr, run.stderr
    assert len(server.got) >= 3
    assert server.got[-1].HasField("agent_disconnect")


def _child_env(**extra) -> dict:
    """The environment of a child process, with no OTEL_* of the test run's own."""
    return {**{k: v for k, v in os.environ.items() if not k.startswith("OTEL_")}, **extra}


def test_configure_sets_an_sdk_up_in_code_under_the_server(tmp_path):
    """An application that sets its SDK up in code, not under opentelemetry-instrument (Locust's
    gevent rules that out): one call builds the SDK the OTEL_* variables describe and puts it
    under the server, the live sampler and gated exporters included."""
    ready, answered = tmp_path / "ready", tmp_path / "answered"
    offer = config(policy(head_sampling={"ratio": 0.5}, signal_exports=off("traces", "metrics")))

    def reply(msg):
        if msg.remote_config_status.status == APPLIED:
            answered.touch()  # the child waits for this, so it can't stop before the answer goes out
        return opamp_pb2.ServerToAgent(instance_uid=msg.instance_uid, remote_config=offer) if ready.exists() else None

    server = _Server(reply=reply)
    child = textwrap.dedent(f"""
        import pathlib, time, logfire_fleet_otel
        from opentelemetry import metrics, trace
        # The server given in code, as an application with its settings in its own config would.
        logfire_fleet_otel.configure(endpoint={server.endpoint!r}, heartbeat_interval=0.1)
        agent = logfire_fleet_otel.AGENT
        tracer = trace.get_tracer("t")
        tracer.start_span("before").end()
        trace.get_tracer_provider().force_flush()
        pathlib.Path({str(ready)!r}).touch()
        deadline = time.monotonic() + 10
        while agent.controls.send_traces and time.monotonic() < deadline:
            time.sleep(0.05)
        while not pathlib.Path({str(answered)!r}).exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        tracer.start_span("after").end()
        trace.get_tracer_provider().force_flush()
        provider = trace.get_tracer_provider()
        assert provider.resource.attributes["service.instance.id"] == str(agent.uid)
        assert provider.sampler is agent.controls.sampler and agent.controls.sampler._rate == 0.5
        assert "deactivate_instrumentations" not in agent.host.next_start  # it instruments nothing
        (reader,) = metrics.get_meter_provider()._metric_readers
        assert isinstance(reader._exporter, logfire_fleet_otel.GatedMetricExporter)
        print("uid", agent.uid)
    """)
    try:
        run = subprocess.run([sys.executable, "-c", child], capture_output=True, text=True, timeout=60,
                             env=_child_env(OTEL_SERVICE_NAME="load-generator", OTEL_TRACES_EXPORTER="console",
                                            OTEL_LOGS_EXPORTER="none",
                                            OTEL_EXPORTER_OTLP_ENDPOINT="http://127.0.0.1:9"))
    finally:
        server.close()
    assert run.returncode == 0, run.stderr
    assert '"name": "before"' in run.stdout and '"name": "after"' not in run.stdout
    uid = uuid.UUID(run.stdout.split("uid ")[-1].strip())
    assert {m.instance_uid for m in server.got} == {uid.bytes}
    assert any(m.remote_config_status.status == APPLIED for m in server.got)
    assert server.got[-1].HasField("agent_disconnect")


@pytest.mark.parametrize("given, variables, said", [
    # In code, all four, over variables that would each be noticed: another server, another
    # header, another directory, an interval too long to see.
    ({"headers": {"Authorization": "Bearer code"}, "state_dir": "{tmp}/code", "heartbeat_interval": "100ms"},
     {"OTEL_OPAMP_ENDPOINT": "http://127.0.0.1:9/v1/opamp", "OTEL_OPAMP_HEADERS": "Authorization=Bearer%20env,X-Env=1",
      "OTEL_OPAMP_STATE_DIR": "{tmp}/env", "OTEL_OPAMP_HEARTBEAT_INTERVAL": "2m"}, []),
    # None of them usable but the endpoint: warned about, and the application runs, managed.
    ({"headers": "Authorization=Bearer code", "state_dir": 5, "heartbeat_interval": -1},
     {"OTEL_OPAMP_HEADERS": "X-Env=1"},
     ["headers should map names", "state_dir should be a path", "heartbeat_interval (-1000 ms) is no interval"]),
])
def test_configure_takes_the_server_in_code_end_to_end(tmp_path, given, variables, said):
    server = _Server()
    given = {k: v.format(tmp=tmp_path) if isinstance(v, str) else v for k, v in given.items()}
    child = textwrap.dedent(f"""
        import time, logfire_fleet_otel
        logfire_fleet_otel.configure(endpoint={server.endpoint!r}, **{given!r})
        time.sleep(1.5)
        print("state_dir", logfire_fleet_otel.AGENT.setup.state_dir)
    """)
    try:
        run = subprocess.run([sys.executable, "-c", child], capture_output=True, text=True, timeout=60,
                             env=_child_env(**{k: v.format(tmp=tmp_path) for k, v in variables.items()},
                                            OTEL_TRACES_EXPORTER="none", OTEL_METRICS_EXPORTER="none",
                                            OTEL_LOGS_EXPORTER="none"))
    finally:
        server.close()
    assert run.returncode == 0 and "Traceback" not in run.stderr, run.stderr
    for words in said:
        assert words in run.stderr
    assert server.got and server.got[-1].HasField("agent_disconnect")
    # Only the headers given in code, and nothing of the variable's.
    assert not any("x-env" in h for h in server.headers)
    assert {h.get("authorization") for h in server.headers} == {"Bearer code" if said == [] else None}
    if said == []:
        assert (tmp_path / "code" / "instance-uid").exists() and not (tmp_path / "env").exists()
        assert len(server.got) >= 4  # every 100 ms, not every 2 minutes
    else:
        assert "state_dir None" not in run.stdout  # the default one, as without OTEL_OPAMP_STATE_DIR


def test_configure_without_an_endpoint_is_the_sdks_own_setup():
    child = textwrap.dedent("""
        import os, logfire_fleet_otel
        from opentelemetry import metrics, trace
        from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.trace.sampling import ALWAYS_OFF
        logfire_fleet_otel.configure(sampler=ALWAYS_OFF, resource_attributes={"a": "b"})
        provider = trace.get_tracer_provider()
        assert provider.sampler is ALWAYS_OFF
        assert provider.resource.attributes["a"] == "b"
        (spans,) = provider._active_span_processor._span_processors
        assert type(spans._batch_processor._exporter) is OTLPSpanExporter
        (reader,) = metrics.get_meter_provider()._metric_readers
        assert type(reader._exporter) is OTLPMetricExporter
        assert os.environ["OTEL_METRICS_EXPORTER"] == "otlp" and logfire_fleet_otel.AGENT.client is None
    """)
    run = subprocess.run([sys.executable, "-c", child], capture_output=True, text=True, timeout=60,
                         env=_child_env(OTEL_EXPORTER_OTLP_ENDPOINT="http://127.0.0.1:9",
                                        OTEL_METRIC_EXPORT_TIMEOUT="1"))
    assert run.returncode == 0, run.stderr


def test_in_code_the_instrumentation_switches_are_refused(tmp_path):
    # The application instruments itself: nothing reads OTEL_PYTHON_DISABLED_INSTRUMENTATIONS.
    keep_applied(tmp_path, policy(instrumentations={"disabled": ["urllib"]}).encode())
    env = {"OTEL_OPAMP_ENDPOINT": "http://server/v1/opamp", "OTEL_OPAMP_STATE_DIR": str(tmp_path)}
    agent = Agent()
    agent.prepare(env, auto_instrumented=False)
    assert "OTEL_PYTHON_DISABLED_INSTRUMENTATIONS" not in env
    s = agent.remote_config(config(policy(instrumentations={"all_disabled": True}, signal_exports=off("logs"))))
    assert s.status == FAILED
    assert s.error_message == "instrumentations: all_disabled: this SDK cannot apply the requested override"
    assert effective(agent) == {}
    host = logfire_fleet_otel.sdk_host(configured=False, auto_instrumented=False, governed=False)
    assert (list(host.live), list(host.next_start)) == (["custom"], [])


def test_processors_and_exporters_passed_in_code_get_the_gates_too(tmp_path):
    """configure()'s own span processor and a metric exporter named in code get the package's gates
    once the SDK is built, as every exporter does: a policy that turns the traces and metrics off
    and redacts is APPLIED and in force on them."""
    answered, ended = tmp_path / "answered", tmp_path / "ended"
    offer = config(policy(signal_exports=off("traces", "metrics", "logs"), attribute_redaction={"drop": ["x"]}))

    def reply(msg):
        if msg.HasField("remote_config_status") and msg.remote_config_status.status == APPLIED:
            answered.touch()
        if msg.HasField("remote_config_status") and msg.remote_config_status.last_remote_config_hash:
            return None
        # Offered once the first span has ended: before that, the policy could reach it first.
        if not ended.exists():
            return None
        return opamp_pb2.ServerToAgent(instance_uid=msg.instance_uid, remote_config=offer)

    server = _Server(reply=reply)
    child = textwrap.dedent(f"""
        import pathlib, time, logfire_fleet_otel
        from opentelemetry import trace
        from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor
        logfire_fleet_otel.configure(endpoint={server.endpoint!r}, heartbeat_interval=0.1,
                             span_processors=[SimpleSpanProcessor(ConsoleSpanExporter())],
                             metric_exporter_names=["console"])
        agent = logfire_fleet_otel.AGENT
        trace.get_tracer("t").start_span("before", attributes={{"x": "secret"}}).end()
        pathlib.Path({str(ended)!r}).touch()
        deadline = time.monotonic() + 10
        while not pathlib.Path({str(answered)!r}).exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        trace.get_tracer("t").start_span("after").end()
        assert not agent.controls.send_traces and not agent.controls.send_metrics
        print("ungoverned", [e.name for e in agent.exporters if not e.gated])
    """)
    try:
        run = subprocess.run([sys.executable, "-c", child], capture_output=True, text=True, timeout=60,
                             env=_child_env(OTEL_TRACES_EXPORTER="none", OTEL_METRICS_EXPORTER="none",
                                            OTEL_LOGS_EXPORTER="otlp", OTEL_EXPORTER_OTLP_ENDPOINT="http://127.0.0.1:9"))
    finally:
        server.close()
    assert run.returncode == 0, run.stderr
    # The span processor given in code is gated: before the policy it exports, after it nothing.
    assert '"name": "before"' in run.stdout and '"name": "after"' not in run.stdout
    assert "ungoverned []" in run.stdout
    assert any(m.remote_config_status.status == APPLIED for m in server.got)
    assert not any(m.remote_config_status.status == FAILED for m in server.got)


def test_a_processor_added_once_the_sdk_is_built_gets_the_gates_and_the_policy_stays(tmp_path):
    """A span or log record processor the application adds to the SDK after the configurator built
    it gets the gate in front of its exporter at once: the overrides stay in force and the new
    exporter is reported as governed (#431 set them aside before)."""
    answered = tmp_path / "answered"
    offer = config(policy(head_sampling={"ratio": 1}, signal_exports=off("traces", "logs"),
                          attribute_redaction={"drop": ["x"]}))

    def reply(msg):
        if msg.HasField("remote_config_status") and msg.remote_config_status.status == APPLIED:
            answered.touch()
        if msg.HasField("available_components") and not msg.available_components.components:
            # Sent only their hash: asked for in full, as a server that doesn't know them does.
            return opamp_pb2.ServerToAgent(instance_uid=msg.instance_uid,
                                           flags=opamp_pb2.ServerToAgentFlags_ReportAvailableComponents)
        if msg.HasField("remote_config_status") and msg.remote_config_status.last_remote_config_hash:
            return None
        return opamp_pb2.ServerToAgent(instance_uid=msg.instance_uid, remote_config=offer)

    server = _Server(reply=reply)
    child = textwrap.dedent(f"""
        import json, pathlib, time, logfire_fleet_otel
        from opentelemetry import _logs, trace
        from opentelemetry.sdk._logs.export import BatchLogRecordProcessor, ConsoleLogExporter
        from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor
        logfire_fleet_otel.configure(endpoint={server.endpoint!r}, heartbeat_interval=0.1)
        agent = logfire_fleet_otel.AGENT
        deadline = time.monotonic() + 10
        while not pathlib.Path({str(answered)!r}).exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        trace.get_tracer_provider().add_span_processor(span_processor=SimpleSpanProcessor(ConsoleSpanExporter()))
        _logs.get_logger_provider().add_log_record_processor(BatchLogRecordProcessor(ConsoleLogExporter()))
        trace.get_tracer("t").start_span("after").end()
        assert not agent.controls.send_traces and not agent.controls.send_logs
        print("effective", agent.effective.config_map.config_map[{FILE!r}].body.decode())
        print("exporters", sorted((e.signal, e.name, e.gated) for e in agent.exporters))
        time.sleep(0.5)  # the next heartbeat carries the components
    """)
    try:
        run = subprocess.run([sys.executable, "-c", child], capture_output=True, text=True, timeout=60,
                             env=_child_env(OTEL_TRACES_EXPORTER="none", OTEL_METRICS_EXPORTER="none",
                                            OTEL_LOGS_EXPORTER="none"))
    finally:
        server.close()
    assert run.returncode == 0, run.stderr
    lines = dict(line.split(" ", 1) for line in run.stdout.splitlines() if line.split(" ", 1)[0] in
                 ("effective", "exporters"))
    assert overrides_in(json.loads(lines["effective"])) == {
        "head_sampling": {"ratio": 1}, "signal_exports": off("traces", "logs"), "attribute_redaction": {"drop": ["x"]}}
    assert lines["exporters"] == "[('logs', 'console', True), ('traces', 'console', True)]"
    assert '"name": "after"' not in run.stdout  # the new processor's exporter is behind the gate
    assert "past this package's gate" not in run.stderr
    # The server is told the new exporters: the last components list them.
    components = [m.available_components for m in server.got if m.available_components.components]
    assert set(components[-1].components["exporters"].sub_component_map) == {"traces", "logs"}


# An application that set its SDK up itself (contrib's way: a TracerProvider with its own
# processor, set as the global one) and then puts it under the server: with manage(), or with
# configure(), which finds the SDK set up and does what manage() does instead of building a second
# one that couldn't become the global one (its policy APPLIED while the application's spans went
# past every gate).
@pytest.mark.parametrize("call", ["manage", "configure"])
def test_an_sdk_the_application_set_up_itself_is_put_under_the_server(tmp_path, call):
    answered = tmp_path / "answered"
    offer = config(policy(attribute_redaction={"drop": ["x"]}))

    def reply(msg):
        if msg.HasField("remote_config_status") and msg.remote_config_status.status == APPLIED:
            answered.touch()
        if msg.HasField("remote_config_status") and msg.remote_config_status.last_remote_config_hash:
            return None
        return opamp_pb2.ServerToAgent(instance_uid=msg.instance_uid, remote_config=offer)

    server = _Server(reply=reply)
    child = textwrap.dedent(f"""
        import pathlib, time, logfire_fleet_otel
        from opentelemetry import trace
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor
        provider = TracerProvider(resource=Resource.create({{"service.name": "mine"}}))
        provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
        trace.set_tracer_provider(provider)
        logfire_fleet_otel.{call}(endpoint={server.endpoint!r}, heartbeat_interval=0.1)
        agent = logfire_fleet_otel.AGENT
        deadline = time.monotonic() + 10
        while not pathlib.Path({str(answered)!r}).exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        # One the application adds later gets the gate too.
        class Late(ConsoleSpanExporter):
            def export(self, spans):
                for s in spans:
                    print("LATE", dict(s.attributes))
                return super().export([])
        provider.add_span_processor(SimpleSpanProcessor(Late()))
        trace.get_tracer("t").start_span("after", attributes={{"x": "secret", "y": "kept"}}).end()
        print("exporters", sorted((e.signal, e.name, e.gated) for e in agent.exporters))
        print("live", sorted(agent.host.live))
    """)
    try:
        run = subprocess.run([sys.executable, "-c", child], capture_output=True, text=True, timeout=60,
                             env=_child_env())
    finally:
        server.close()
    assert run.returncode == 0, run.stderr
    assert "Overriding of current TracerProvider" not in run.stderr
    assert ("configure() builds none" in run.stderr) == (call == "configure")
    # The application's own exporter is behind the gate: the policy's redaction reaches it.
    assert '"name": "after"' in run.stdout and "secret" not in run.stdout and '"y": "kept"' in run.stdout
    assert "LATE {'y': 'kept'}" in run.stdout
    assert "('traces', 'console', True)" in run.stdout and "False" not in run.stdout.split("exporters", 1)[1]
    # Its sampler is the application's: the sampling controls and debug mode aren't declared.
    live = run.stdout.split("live ", 1)[1]
    assert "sampling_rate" not in live and "debug_until" not in live and "send_traces" in live
    assert "manage() keeps the application's own sampler" in run.stderr
    assert any(m.remote_config_status.status == APPLIED for m in server.got)
    # The instance is described by the application's own resource.
    desc = next(m.agent_description for m in server.got if m.HasField("agent_description"))
    assert {kv.key: kv.value.string_value for kv in desc.identifying_attributes}["service.name"] == "mine"


def test_manage_refuses_a_policy_that_overrides_the_applications_sampler(tmp_path):
    """Under manage() the sampler is the application's: a policy that overrides head_sampling is
    refused (FAILED, naming it), and nothing of it is put in force."""
    offer = config(policy(head_sampling={"ratio": 0.5}, attribute_redaction={"drop": ["x"]}))

    def reply(msg):
        if msg.HasField("remote_config_status") and msg.remote_config_status.last_remote_config_hash:
            return None
        return opamp_pb2.ServerToAgent(instance_uid=msg.instance_uid, remote_config=offer)

    server = _Server(reply=reply)
    child = textwrap.dedent(f"""
        import time, logfire_fleet_otel
        from opentelemetry import trace
        from opentelemetry.sdk.trace import TracerProvider
        trace.set_tracer_provider(TracerProvider())
        logfire_fleet_otel.manage(endpoint={server.endpoint!r}, heartbeat_interval=0.1)
        time.sleep(1.5)
    """)
    try:
        run = subprocess.run([sys.executable, "-c", child], capture_output=True, text=True, timeout=60,
                             env=_child_env())
    finally:
        server.close()
    assert run.returncode == 0, run.stderr
    failed = [m.remote_config_status for m in server.got if m.remote_config_status.status == FAILED]
    assert failed and "head_sampling" in failed[0].error_message
    assert not any(m.remote_config_status.status == APPLIED for m in server.got)


def test_manage_without_an_sdk_says_how_to_call_it(tmp_path):
    server = _Server(reply=lambda msg: None)
    child = textwrap.dedent(f"""
        import time
        import logfire_fleet_otel
        logfire_fleet_otel.manage(endpoint={server.endpoint!r})
        time.sleep(1)
    """)
    try:
        run = subprocess.run([sys.executable, "-c", child], capture_output=True, text=True, timeout=60,
                             env=_child_env())
    finally:
        server.close()
    assert run.returncode == 0, run.stderr
    assert "manage() found no OpenTelemetry SDK set up" in run.stderr
    # It doesn't join the fleet as an instance with nothing to govern.
    assert server.got == []


def test_a_state_directory_that_cant_be_written_is_the_clients_to_keep_trying(tmp_path):
    # The package saves nothing: the client keeps the config applied with its state, and until
    # that save lands the server hears APPLYING, not APPLIED (the client's own tests). The same
    # in every language.
    (tmp_path / "file").write_text("")
    agent, _ = prepared(tmp_path / "file" / "state")
    s = agent.remote_config(config(policy(head_sampling={"ratio": 0.5})))
    assert s.status == APPLIED and agent.controls.sampler._rate == 0.5


def _released(setup: Setup | None) -> None:
    """The process that held the default state directory ends."""
    if setup is not None and setup.state_lock is not None:
        os.close(setup.state_lock)


# The server given in code (configure()'s arguments, through Setup.from_env), against the
# OTEL_OPAMP_* variables. DEFAULT_DIR: the user's own default state directory.
DEFAULT_DIR = object()
# Named state directories it can make and lock (it does both, as a process starting would).
_NAMED = Path(tempfile.mkdtemp(prefix="opamp-otel-named-"))
CODE_DIR, ENV_DIR = str(_NAMED / "code" / "opamp"), str(_NAMED / "env" / "opamp")
OPTIONS = {
    # option: (its variable, a value in code, a value of the variable, read from code, read from the variable,
    #          the default)
    "endpoint": ("OTEL_OPAMP_ENDPOINT", " https://code/v1/opamp ", "http://env/v1/opamp",
                 "https://code/v1/opamp", "http://env/v1/opamp", None),
    # In code the values are sent as given, not percent-decoded as the variable's are.
    "headers": ("OTEL_OPAMP_HEADERS", {"Authorization": "Bearer code%20k"}, "Authorization=Bearer%20env,X-Env=1",
                {"Authorization": "Bearer code%20k"}, {"Authorization": "Bearer env", "X-Env": "1"}, {}),
    "state_dir": ("OTEL_OPAMP_STATE_DIR", CODE_DIR, ENV_DIR, Path(CODE_DIR), Path(ENV_DIR), DEFAULT_DIR),
    "heartbeat_interval": ("OTEL_OPAMP_HEARTBEAT_INTERVAL", timedelta(seconds=2), "5s", 2000, 5000, 0),
}


def _from_code(tmp_path, option: str, given: dict, variables: dict):
    """Setup.from_env with `option` as given in code (if at all) and `variables`; the other options in
    code are fixed (an endpoint, no state directory), so only this one varies. (setup, what it read)."""
    env = {"XDG_STATE_HOME": str(tmp_path), "HOME": str(tmp_path), "LOCALAPPDATA": str(tmp_path), **variables}
    kwargs = {"endpoint": "http://base/v1/opamp", "state_dir": "none"}
    kwargs.pop(option, None)
    setup = Setup.from_env(env, **kwargs, **given)
    read = None if setup is None else {"endpoint": setup.endpoint, "headers": setup.headers,
                                       "state_dir": setup.state_dir, "heartbeat_interval": setup.heartbeat_ms}[option]
    return setup, read


def _expect(tmp_path, read, expected) -> None:
    if expected is DEFAULT_DIR:
        # Under the base directory each OS has (docs/default-state-dir.md), all set to tmp_path.
        base = tmp_path / "Library" / "Application Support" if sys.platform == "darwin" else tmp_path
        assert read is not None and read.is_relative_to(base / "opamp")
    else:
        assert read == expected


@pytest.mark.parametrize("given", ["code", "variable", "both", "neither"])
@pytest.mark.parametrize("option", OPTIONS)
def test_each_option_in_code_wins_over_its_variable_and_either_over_the_default(tmp_path, caplog, option, given):
    variable, in_code, as_variable, from_code, from_variable, default = OPTIONS[option]
    with caplog.at_level(logging.WARNING, logger="logfire_fleet_otel"):
        setup, read = _from_code(tmp_path, option, {option: in_code} if given in ("code", "both") else {},
                                 {variable: as_variable} if given in ("variable", "both") else {})
    try:
        _expect(tmp_path, read, {"code": from_code, "both": from_code, "variable": from_variable,
                                 "neither": default}[given])
    finally:
        _released(setup)
    assert caplog.messages == []


@pytest.mark.parametrize("option, in_code, expected", [
    ("endpoint", "wss://code/v1/opamp", "wss://code/v1/opamp"),
    ("endpoint", "HTTPS://code/v1/opamp", "HTTPS://code/v1/opamp"),
    # In place of the variable's, not merged with it: none at all, too.
    ("headers", {}, {}),
    ("headers", MappingProxyType({"a": "1", "b": "x=y,z"}), {"a": "1", "b": "x=y,z"}),
    ("state_dir", Path(CODE_DIR), Path(CODE_DIR)),
    ("state_dir", f" {CODE_DIR} ", Path(CODE_DIR)),
    # "none" wins over the variable too: no state directory, not even the default one.
    ("state_dir", "none", None),
    ("state_dir", " NONE ", None),
    ("heartbeat_interval", 2, 2000),
    ("heartbeat_interval", 0.5, 500),
    ("heartbeat_interval", 0.0001, 1),  # rounded, but never to 0 (the default)
    ("heartbeat_interval", timedelta(minutes=1, milliseconds=500), 60_500),
    ("heartbeat_interval", "2m", 120_000),
    ("heartbeat_interval", " 30s ", 30_000),
    ("heartbeat_interval", "250ms", 250),
    ("heartbeat_interval", "1500", 1500),  # milliseconds, as the variable
])
def test_the_forms_each_option_takes_in_code(tmp_path, caplog, option, in_code, expected):
    variable, _, as_variable, *_ = OPTIONS[option]
    with caplog.at_level(logging.WARNING, logger="logfire_fleet_otel"):
        setup, read = _from_code(tmp_path, option, {option: in_code}, {variable: as_variable})
    _released(setup)
    assert read == expected
    assert caplog.messages == []


@pytest.mark.parametrize("blank", ["", " ", "\t\n"])
@pytest.mark.parametrize("option", ["endpoint", "state_dir", "heartbeat_interval"])
def test_blank_in_code_is_not_given(tmp_path, caplog, option, blank):
    variable, _, as_variable, _, from_variable, default = OPTIONS[option]
    with caplog.at_level(logging.WARNING, logger="logfire_fleet_otel"):
        setup, read = _from_code(tmp_path, option, {option: blank}, {variable: as_variable})
        _released(setup)
        assert read == from_variable  # the variable's
        setup, read = _from_code(tmp_path, option, {option: blank}, {})
        try:
            _expect(tmp_path, read, default)  # or the default
        finally:
            _released(setup)
    assert caplog.messages == []


@pytest.mark.parametrize("option, in_code, expected, warning", [
    # Not a string: not managed, rather than managed somewhere the application didn't mean.
    ("endpoint", 4320, None, "OpAMP: endpoint should be a string, not int: this SDK is not managed"),
    ("endpoint", b"http://code/v1/opamp", None,
     "OpAMP: endpoint should be a string, not bytes: this SDK is not managed"),
    # A string it can't use is still the endpoint (as the variable): the client says it can't reach it.
    ("endpoint", "ftp://code/v1/opamp", "ftp://code/v1/opamp",
     'OpAMP: the endpoint given to configure() "ftp://code/v1/opamp" is not http(s):// or ws(s)://, so the '
     "client can't reach it"),
    # Without a scheme: refused, as taken as http:// its key would go in the clear.
    ("endpoint", "code:4320/v1/opamp", None,
     ('OpAMP: off, as the endpoint given to configure() "code:4320/v1/opamp" has no scheme: no OpAMP client is started; '
      "name it in full, as https://host/v1/opamp or wss://host/v1/opamp")),
    *[("headers", bad, {}, "OpAMP: headers should map names to values, all strings: none are sent")
      for bad in ["Authorization=Bearer k", [("Authorization", "Bearer k")], {"Authorization": b"Bearer k"},
                  {"Authorization": None}, {"Retries": 3}, {1: "Bearer k"}]],
    ("state_dir", 4320, DEFAULT_DIR, "OpAMP: state_dir should be a path, not int: using the default"),
    ("state_dir", b"/srv/code", DEFAULT_DIR, "OpAMP: state_dir should be a path, not bytes: using the default"),
    *[("heartbeat_interval", bad, 0, (f"OpAMP: heartbeat_interval {bad!r} is not a positive duration: using the "
                                      "default"))
      for bad in [float("nan"), float("inf"), True, [5], b"5s", {"seconds": 5}]],
    *[("heartbeat_interval", bad, 0, f"OpAMP: heartbeat_interval ({ms} ms) is no interval: using the default")
      for bad, ms in [(0, 0), (-1, -1000), (0.0, 0), (timedelta(0), 0), (timedelta(days=-1), -86_400_000)]],
    *[("heartbeat_interval", bad, 0, (f'OpAMP: heartbeat_interval "{bad.strip()}" is not a duration (as 1500, '
                                      "500ms, 30s or 2m): using the default"))
      for bad in ["soon", "-5s", "1.5s", "1h", " 30 seconds "]],
])
def test_a_value_in_code_it_cannot_use_warns_and_is_the_default_never_raising(tmp_path, caplog, option, in_code,
                                                                                expected, warning):
    # With the variable set too: the value in code displaced it, as a bad variable is the default.
    variable, _, as_variable, *_ = OPTIONS[option]
    with caplog.at_level(logging.WARNING, logger="logfire_fleet_otel"):
        setup, read = _from_code(tmp_path, option, {option: in_code}, {variable: as_variable})
    try:
        _expect(tmp_path, read, expected)
    finally:
        _released(setup)
    assert caplog.messages == [warning]
    assert "Bearer" not in caplog.text  # a header's value may be a secret


def test_by_default_an_instance_keeps_its_uid_across_restarts(tmp_path):
    env = {"OTEL_OPAMP_ENDPOINT": "http://s/v1/opamp", "OTEL_SERVICE_NAME": "checkout", "XDG_STATE_HOME": str(tmp_path),
           "HOME": str(tmp_path), "LOCALAPPDATA": str(tmp_path)}
    first = Agent()
    first.prepare(dict(env))
    assert first.setup.state_dir is not None and first.setup.state_dir.parent.name.startswith("checkout-")
    # Another process of it, running at once: a slot of its own, so an identity of its own.
    other = Agent()
    other.prepare(dict(env))
    assert other.setup.state_dir != first.setup.state_dir and other.uid != first.uid
    _released(first.setup)
    _released(other.setup)
    again = Agent()
    again.prepare(dict(env))
    assert again.setup.state_dir == first.setup.state_dir and again.uid == first.uid
    _released(again.setup)
    # Another service is another instance.
    elsewhere = Agent()
    elsewhere.prepare({**env, "OTEL_SERVICE_NAME": "billing"})
    assert elsewhere.uid != first.uid
    _released(elsewhere.setup)


def test_set_up_again_in_one_process_is_the_same_instance(tmp_path):
    # manage() before the SDK is set up, then again once it is (as its docs say), or
    # configure_logfire() called twice: the second call keeps the first one's slot, UID and flow.
    # It used to take the next slot of the default state directory, so another instance UID.
    env = {"OTEL_OPAMP_ENDPOINT": "http://s/v1/opamp", "OTEL_SERVICE_NAME": "checkout", "XDG_STATE_HOME": str(tmp_path),
           "HOME": str(tmp_path), "LOCALAPPDATA": str(tmp_path)}
    agent = Agent()
    agent.prepare(dict(env))
    setup, uid, layer = agent.setup, agent.uid, agent.layer
    agent.prepare(dict(env), endpoint="http://elsewhere/v1/opamp")
    assert (agent.setup, agent.uid, agent.layer) == (setup, uid, layer)
    assert sorted(p.name for p in setup.state_dir.parent.iterdir()) == [setup.state_dir.name]
    _released(setup)


def test_processes_sharing_a_named_state_directory_each_keep_their_own_instance(tmp_path, caplog):
    # Workers a server spawns (uvicorn --workers, a multiprocessing pool) inherit
    # OTEL_OPAMP_STATE_DIR. They used to read and write one state, so joined the fleet as one
    # instance UID. Now the first keeps the directory and the UID already in it; the others take
    # numbered folders in it, each its own UID, taken back at their next start.
    named = tmp_path / "mine"
    env = {"OTEL_OPAMP_ENDPOINT": "http://s/v1/opamp", "OTEL_SERVICE_NAME": "checkout",
           "OTEL_OPAMP_STATE_DIR": str(named)}
    before = Agent()
    before.prepare(dict(env))
    assert before.setup.state_dir == named
    _released(before.setup)
    first, second, third = Agent(), Agent(), Agent()
    for a in (first, second, third):
        a.prepare(dict(env))
    assert [a.setup.state_dir for a in (first, second, third)] == [named, named / "2", named / "3"]
    assert first.uid == before.uid and len({first.uid, second.uid, third.uid}) == 3
    _released(second.setup)
    again = Agent()
    again.prepare(dict(env))
    assert (again.setup.state_dir, again.uid) == (named / "2", second.uid)
    for a in (first, third, again):
        _released(a.setup)
    # Every slot taken: a new instance each start, said once at INFO.
    held = [Setup.from_env(dict(env)) for _ in range(16)]
    with caplog.at_level(logging.INFO, logger="logfire_fleet_otel"):
        assert Setup.from_env(dict(env)).state_dir is None
    assert caplog.messages == [f"OpAMP: 16 processes already keep their identity in {named}: this one is a new "
                               "instance each start"]
    for h in held:
        _released(h)
    # One that can't be used: said at WARNING (the default one's only at DEBUG), a new instance each start.
    (tmp_path / "file").write_text("")
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="logfire_fleet_otel"):
        assert Setup.from_env({**env, "OTEL_OPAMP_STATE_DIR": str(tmp_path / "file")}).state_dir is None
    assert [r.levelno for r in caplog.records] == [logging.WARNING]
    assert caplog.messages[0].startswith(f"OpAMP: the state directory {tmp_path / 'file'} can't be used (")


def test_a_service_instance_id_that_isnt_a_uuid_keeps_the_default_state_directory(tmp_path):
    # It can't be the instance UID, so it is replaced by one: kept in the default directory, the
    # same at every start, rather than a new one each time.
    env = {"OTEL_OPAMP_ENDPOINT": "http://s", "XDG_STATE_HOME": str(tmp_path), "HOME": str(tmp_path),
           "LOCALAPPDATA": str(tmp_path), "OTEL_SERVICE_NAME": "web", "OTEL_RESOURCE_ATTRIBUTES": "service.instance.id=web-1"}
    uids = []
    for _ in range(2):
        a = Agent()
        a.prepare(dict(env))
        assert a.setup.state_dir is not None and a.setup.state_dir.is_relative_to(tmp_path)
        uids.append(a.uid)
        _released(a.setup)  # as the process exiting would
    assert uids[0] == uids[1]


def test_the_default_state_directory_gives_way(tmp_path):
    base = {"OTEL_OPAMP_ENDPOINT": "http://s", "XDG_STATE_HOME": str(tmp_path), "HOME": str(tmp_path),
            "LOCALAPPDATA": str(tmp_path)}
    # Turned off, or a service.instance.id the application chose (a UUID, so the instance UID): none.
    assert Setup.from_env({**base, "OTEL_OPAMP_STATE_DIR": "none"}).state_dir is None
    chosen = f"service.instance.id={uuid.uuid4()}"
    assert Setup.from_env({**base, "OTEL_RESOURCE_ATTRIBUTES": chosen}).state_dir is None
    # Named: that one, locked as the default one is.
    named = Setup.from_env({**base, "OTEL_OPAMP_STATE_DIR": str(tmp_path / "mine")})
    assert named.state_dir == tmp_path / "mine" and named.state_lock is not None
    _released(named)
    # Nowhere to keep it: none, and no error.
    assert Setup.from_env({"OTEL_OPAMP_ENDPOINT": "http://s"}).state_dir is None
    (tmp_path / "file").write_text("")
    assert Setup.from_env({"OTEL_OPAMP_ENDPOINT": "http://s", "XDG_STATE_HOME": str(tmp_path / "file"),
                           "HOME": str(tmp_path / "file"), "LOCALAPPDATA": str(tmp_path / "file")}).state_dir is None
    # Every slot taken: none.
    held = [Setup.from_env(base) for _ in range(16)]
    assert all(h.state_dir is not None for h in held)
    assert Setup.from_env(base).state_dir is None
    for h in held:
        _released(h)


def test_connecting_failing_and_recovering_are_each_said_once(caplog):
    caplog.set_level(logging.DEBUG, logger="logfire_fleet_otel")
    r = _reachability("https://user:secret@opamp.example.com/v1/opamp?token=x", "checkout")
    uid = r.uid
    r.notified(Notification("connect_failed", status=401, detail="HTTP 401"))
    r.notified(Notification("connect_failed", status=401, detail="HTTP 401"))
    r.notified(Notification("connected"))
    r.notified(Notification("connected"))
    r.notified(Notification("connect_failed", detail="connection refused"))
    r.notified(Notification("connected"))
    said = [(rec.levelno, rec.getMessage()) for rec in caplog.records if rec.levelno >= logging.INFO]
    assert said == [
        (logging.ERROR, "OpAMP: Fleet connection key rejected (HTTP 401): the server refused this agent's credentials: check OTEL_OPAMP_HEADERS (Authorization=Bearer <token>). Check whether the key was revoked. Retrying in the background"),
        (logging.INFO, f"OpAMP: connected to https://opamp.example.com/v1/opamp; this SDK is managed as checkout, "
                       f"instance {uid}"),
        (logging.WARNING, "OpAMP: can't reach https://opamp.example.com/v1/opamp (connection refused): check "
                          "OTEL_OPAMP_ENDPOINT and that the server is up. Retrying in the background; the SDK keeps "
                          "its current settings meanwhile"),
        (logging.INFO, "OpAMP: connected to https://opamp.example.com/v1/opamp again"),
    ]
    assert "secret" not in caplog.text and "token=x" not in caplog.text


def test_the_first_connection_reaches_stderr_without_logging_of_the_applications(monkeypatch, capsys):
    """With INFO off and no handler of the application's, the first connection still shows, once, so
    that a working SDK doesn't look like one not loaded; later lines stay at INFO. An application
    with a handler of its own decides."""
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [])
    monkeypatch.setattr(root, "level", logging.WARNING)
    monkeypatch.setattr(logging.getLogger("logfire_fleet_otel"), "level", logging.NOTSET)
    r = _reachability("https://opamp.example.com/v1/opamp", "checkout")
    r.notified(Notification("connected"))
    r.notified(Notification("connect_failed", detail="connection refused"))
    capsys.readouterr()
    r.notified(Notification("connected"))
    assert capsys.readouterr().err == "OpAMP: connected to https://opamp.example.com/v1/opamp again\n"
    r = _reachability("https://opamp.example.com/v1/opamp", "checkout")
    capsys.readouterr()
    r.notified(Notification("connected"))
    assert capsys.readouterr().err == ("OpAMP: connected to https://opamp.example.com/v1/opamp; this SDK is managed "
                                       f"as checkout, instance {r.uid}\n")
    own = logging.StreamHandler(io.StringIO())
    own.setLevel(logging.WARNING)
    monkeypatch.setattr(root, "handlers", [own])
    r = _reachability("https://opamp.example.com/v1/opamp", "checkout")
    capsys.readouterr()
    r.notified(Notification("connected"))
    assert capsys.readouterr().err == "" and own.stream.getvalue() == ""


def test_what_is_said_names_the_endpoint_in_use(caplog):
    """After the server moved the agent to another endpoint, what it says names the one the client
    uses now (logged without credentials), not the one configured."""
    caplog.set_level(logging.INFO, logger="logfire_fleet_otel")
    r = _reachability("https://a.example.com/v1/opamp")
    r.notified(Notification("connected"))  # none in use yet: the configured one
    r.in_use = "https://user:secret@b.example.com/v1/opamp?token=x"
    r.notified(Notification("connect_failed", detail="connection refused"))
    r.notified(Notification("connected"))
    said = [rec.getMessage() for rec in caplog.records if rec.levelno >= logging.INFO]
    assert said[0].startswith("OpAMP: connected to https://a.example.com/v1/opamp;")
    assert said[1].startswith("OpAMP: can't reach https://b.example.com/v1/opamp (connection refused)")
    assert said[2:] == ["OpAMP: connected to https://b.example.com/v1/opamp again"]
    assert "secret" not in caplog.text and "token=x" not in caplog.text


@pytest.mark.parametrize("given, endpoint_from, headers_from", [
    ({}, "OTEL_OPAMP_ENDPOINT", "OTEL_OPAMP_HEADERS"),
    # Given in code, each wins over its variable, and the warning names the argument.
    ({"endpoint": "http://s/v1/opamp", "headers": {"Authorization": "Bearer k"}},
     "the endpoint given to configure()", "the headers given to configure()"),
    ({"endpoint": "http://s/v1/opamp"}, "the endpoint given to configure()", "OTEL_OPAMP_HEADERS"),
    ({"headers": {}}, "OTEL_OPAMP_ENDPOINT", "the headers given to configure()"),
])
def test_the_warning_names_what_gave_the_server(caplog, given, endpoint_from, headers_from):
    r = _Told("http://other/v1/opamp", env={"OTEL_OPAMP_HEADERS": "a=b"}, **given)
    caplog.clear()
    for status in (401, 404, None):
        r.notified(Notification("connect_failed", status=status))
        r.notified(Notification("connected"))
    said = [rec.getMessage() for rec in caplog.records if rec.levelno >= logging.WARNING]
    assert len(said) == 3
    assert f"check {headers_from} (Authorization=Bearer <token>)" in said[0]
    assert f"check {endpoint_from} (it usually ends in /v1/opamp)" in said[1]
    assert f"check {endpoint_from} and that the server is up" in said[2]


def test_an_endpoint_without_a_scheme_is_refused_and_one_the_client_cannot_speak_is_warned_about(caplog):
    # Without a scheme: no client starts, and the warning says why (taken as http://, the key would
    # go in the clear).
    assert logfire_fleet_otel.Setup.from_env({"OTEL_OPAMP_ENDPOINT": "u:p@opamp.example.com:4320/v1/opamp?k=v"}) is None
    assert caplog.messages == ['OpAMP: off, as OTEL_OPAMP_ENDPOINT "opamp.example.com:4320/v1/opamp" has no scheme: no '
                               "OpAMP client is started; name it in full, as https://host/v1/opamp or wss://host/v1/opamp"]
    # A scheme the client doesn't speak: warned about at start, not only at each failed connect.
    caplog.clear()
    assert logfire_fleet_otel.Setup.from_env({"OTEL_OPAMP_ENDPOINT": "ftp://u:p@opamp.example.com/v1/opamp?k=v"}) is not None
    assert caplog.messages == ['OpAMP: OTEL_OPAMP_ENDPOINT "ftp://opamp.example.com/v1/opamp" is not http(s):// or '
                               "ws(s)://, so the client can't reach it"]


_ROOT_HANDLERS = {
    # logging auto-instrumentation: the OpenTelemetry handler alone on the root logger
    "otel": "from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler\n"
            "logging.getLogger().addHandler(LoggingHandler(logger_provider=LoggerProvider()))",
    "none": "",
    "stderr": "logging.basicConfig(format='app: %(message)s')",
    "otel+stderr": "from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler\n"
                   "logging.basicConfig(format='app: %(message)s')\n"
                   "logging.getLogger().addHandler(LoggingHandler(logger_provider=LoggerProvider()))",
    "errors only": "logging.basicConfig(level=logging.ERROR, format='app: %(message)s')\n"
                   "logging.getLogger().handlers[0].setLevel(logging.ERROR)",
}


@pytest.mark.parametrize("root", list(_ROOT_HANDLERS))
def test_a_warning_reaches_stderr_once_whatever_the_root_logger_has(root):
    """The package's warnings say what to fix. The OpenTelemetry log handler on the root logger
    (OTEL_PYTHON_LOGGING_AUTO_INSTRUMENTATION_ENABLED) used to swallow them: Python's last resort is
    skipped once any handler exists. Each shows on stderr exactly once, by the application's handler
    where it has one that takes warnings; an application that turned warnings off sees none."""
    program = "import logging\n" + _ROOT_HANDLERS[root] + "\nimport logfire_fleet_otel\nlogfire_fleet_otel._log.warning('OpAMP: fix me')\n"
    err = subprocess.run([sys.executable, "-c", program], capture_output=True, text=True, timeout=60).stderr
    assert err.count("OpAMP: fix me") == (0 if root == "errors only" else 1), err
    assert ("app: OpAMP: fix me" in err) == (root in ("stderr", "otel+stderr")), err


@pytest.mark.parametrize(("library", "reason"), [(None, "isn't installed"), (b"not a library", "can't be loaded")])
def test_a_core_that_cant_be_loaded_is_said_once_and_the_sdk_runs_unmanaged(tmp_path, library, reason):
    # An logfire_fleet_core package without its library, or with a file that isn't one: the import and
    # configure() go through, the SDK works on its own settings, and one line says why.
    core = tmp_path / "logfire_fleet_core"
    core.mkdir()
    (core / "__init__.py").write_text("")
    if library is not None:
        from logfire_fleet_client import _native
        (core / _native._lib_name()).write_bytes(library)
    child = textwrap.dedent("""
        import logfire_fleet_otel
        from opentelemetry import trace
        from opentelemetry.sdk.trace.export import SimpleSpanProcessor
        from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
        logfire_fleet_otel.configure(endpoint="http://127.0.0.1:9/v1/opamp")
        logfire_fleet_otel.AGENT.prepare()  # set up again: not said again
        exporter = InMemorySpanExporter()
        trace.get_tracer_provider().add_span_processor(SimpleSpanProcessor(exporter))
        with trace.get_tracer("app").start_as_current_span("work"):
            pass
        assert [s.name for s in exporter.get_finished_spans()] == ["work"]
        assert logfire_fleet_otel.AGENT.setup is None and logfire_fleet_otel.AGENT.client is None
    """)
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(tmp_path), *filter(None, [os.environ.get("PYTHONPATH")])]),
           "OTEL_TRACES_EXPORTER": "none", "OTEL_METRICS_EXPORTER": "none", "OTEL_LOGS_EXPORTER": "none"}
    run = subprocess.run([sys.executable, "-c", child], capture_output=True, text=True, timeout=60, env=env)
    assert run.returncode == 0, run.stderr
    said = [line for line in run.stderr.splitlines() if "OpAMP" in line]
    assert len(said) == 1, run.stderr
    assert said[0].startswith("OpAMP: the core can't be loaded on ") and "; the SDK runs unmanaged: " in said[0]
    assert reason in said[0], said


_OFF = json.loads((Path(__file__).parents[3] / "tests" / "shell-tables" / "off.json").read_text(encoding="utf-8"))["cases"]


@pytest.mark.parametrize("case", _OFF, ids=[c["id"] for c in _OFF])
def test_the_off_switch_table_through_configure(case):
    """tests/shell-tables/off.json, each case through configure() in a process given its
    environment: off, no client starts and the reason is said once, at WARNING; on, the client
    starts and the server hears from it. Every endpoint of a case is the test server."""
    server = _Server()
    local = lambda v: server.endpoint if v.startswith(("http://", "https://")) else v  # noqa: E731
    endpoint = None if case["code_endpoint"] is None else local(case["code_endpoint"])
    child = textwrap.dedent(f"""
        import logging, sys
        logging.basicConfig(stream=sys.stdout, format="%(levelname)s %(message)s")
        import logfire_fleet_otel
        logfire_fleet_otel.configure(endpoint={endpoint!r})
        print("client", logfire_fleet_otel.AGENT.client is not None)
    """)
    try:
        run = subprocess.run([sys.executable, "-c", child], capture_output=True, text=True, timeout=60,
                             env=_child_env(OTEL_OPAMP_STATE_DIR="none", OTEL_TRACES_EXPORTER="none",
                                            OTEL_METRICS_EXPORTER="none", OTEL_LOGS_EXPORTER="none",
                                            **{k: local(v) for k, v in case["env"].items()}))
    finally:
        server.close()
    assert run.returncode == 0, run.stderr
    assert f"client {not case['off']}" in run.stdout, run.stdout + run.stderr
    assert bool(server.got) is not case["off"], server.got
    said = [line for line in run.stdout.splitlines() if "OpAMP: off" in line]
    assert said == ([f"WARNING OpAMP: {case['reason']}"] if case["reason"] else []), run.stdout

@pytest.mark.parametrize("values", [
    {"OTEL_OPAMP_HEADERS": "Authorization=Bearer%20"},
    {"OTEL_OPAMP_TOKEN": ""},
    {"OTEL_OPAMP_TOKEN": "  "},
])
def test_invalid_bearer_is_rejected_at_setup(values, monkeypatch, caplog, capsys):
    with caplog.at_level(logging.WARNING, logger="logfire_fleet_otel"):
        assert Setup.from_env({"OTEL_OPAMP_ENDPOINT": "http://s", **values}) is None
    assert [r.levelno for r in caplog.records] == [logging.ERROR]
    assert caplog.messages[0].startswith("OpAMP: ")
    monkeypatch.setattr(logging.getLogger(), "handlers", [logging.NullHandler()])
    assert Setup.from_env({"OTEL_OPAMP_ENDPOINT": "http://s", **values}) is None
    assert capsys.readouterr().err.startswith("OpAMP: ")


def test_raw_token_overrides_only_authorization():
    setup = Setup.from_env({"OTEL_OPAMP_ENDPOINT": "http://s", "OTEL_OPAMP_STATE_DIR": "none",
                            "OTEL_OPAMP_TOKEN": "literal%20key",
                            "OTEL_OPAMP_HEADERS": "authorization=Bearer%20old,X-Tenant=blue"})
    assert setup.headers == {"Authorization": "Bearer literal%20key", "X-Tenant": "blue"}
    trimmed = Setup.from_env({"OTEL_OPAMP_ENDPOINT": "http://s", "OTEL_OPAMP_STATE_DIR": "none",
                              "OTEL_OPAMP_TOKEN": "literal%20key\n"})
    assert trimmed.headers == {"Authorization": "Bearer literal%20key"}
