import json
from unittest.mock import Mock

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from lemon_studio_mcp.client import LemonClient, LemonError
from lemon_studio_mcp.plugin_control import register_plugin_tools
from control_fakes import call, make_app, tool_info


IDENTITY = {"owner": 12, "plugin_uid": "vst3:synthetic", "instance": 7}


@pytest.fixture(autouse=True)
def private_diagnostics(tmp_path, monkeypatch):
    monkeypatch.setenv("LEMON_DIAGNOSTICS_DIR", str(tmp_path / "diagnostics"))


def test_tools_publish_bounded_input_schemas_and_annotations():
    app, _ = make_app(register_plugin_tools)
    params = tool_info(app, "lemon_plugin_params")
    ids = params.input_schema["properties"]["ids"]["anyOf"][0]
    assert ids["maxItems"] == 128 and ids["minItems"] == 1
    assert params.annotations.read_only_hint
    edit = tool_info(app, "lemon_plugin_params_set")
    assert set(edit.input_schema["required"]) == {"owner", "plugin_uid", "instance", "changes"}
    assert not edit.annotations.read_only_hint
    assert not edit.annotations.idempotent_hint
    assert edit.output_schema is not None


def test_default_read_is_bounded_and_preserves_controller_metadata():
    expected = {**IDENTITY, "params": [{"id": 501, "value": 0.4, "name": "Tone"}],
                "total": 4096, "offset": 0, "next_offset": 80,
                "value_source": "controller", "metadata_cached": False}
    app, client = make_app(register_plugin_tools, {"params": expected})
    result = call(app, "lemon_plugin_params", owner=12)
    assert client.calls == [("plugin_capabilities", {"owner": 12}),
                            ("params", {**IDENTITY, "offset": 0, "limit": 64})]
    assert result == expected
    assert "verified" not in result


def test_filtered_paging_uses_raw_cursor_and_preserves_identity():
    app, client = make_app(register_plugin_tools, {"params": {"next_offset": 1234, "params": []}})
    result = call(app, "lemon_plugin_params", **IDENTITY, offset=1000, limit=32,
                  query="Tone", named_only=True)
    assert result["next_offset"] == 1234
    assert client.calls == [("plugin_capabilities", IDENTITY),
                            ("params", {**IDENTITY, "offset": 1000, "limit": 32,
                                       "query": "Tone", "named_only": True})]


def test_exact_id_read_does_not_send_pagination_defaults():
    app, client = make_app(register_plugin_tools)
    call(app, "lemon_plugin_params", **IDENTITY, ids=[9, 500])
    assert client.calls == [("plugin_capabilities", IDENTITY), ("params", {**IDENTITY, "ids": [9, 500]})]


def test_explicit_metadata_refresh_restarts_bounded_discovery():
    app, client = make_app(register_plugin_tools)
    call(app, "lemon_plugin_params", **IDENTITY, refresh=True)
    assert client.calls == [("plugin_capabilities", IDENTITY),
                            ("params", {**IDENTITY, "offset": 0, "limit": 64, "refresh": True})]


@pytest.mark.parametrize("tool,method,arguments", [
    ("lemon_plugin_params", "params", {"ids": [501]}),
    ("lemon_plugin_params_set", "plugin_params_set", {"changes": [{"id": 501, "value": 0.5}]}),
])
def test_uncached_parameter_ids_require_discovery_without_retry(tool, method, arguments):
    app, client = make_app(register_plugin_tools, {
        method: LemonError("PARAM_INDEX_NOT_CACHED: CANARY_METADATA_PAYLOAD", -32000),
    })
    with pytest.raises(ToolError, match="PARAM_INDEX_NOT_CACHED") as error:
        call(app, tool, **IDENTITY, **arguments)
    assert "Read bounded parameter pages" in str(error.value)
    assert "CANARY_METADATA_PAYLOAD" not in str(error.value)
    assert len(client.calls) == (2 if method == "params" else 1)


@pytest.mark.parametrize("invalid", [
    {"ids": []}, {"ids": list(range(129))}, {"ids": [2, 2]}, {"ids": [2], "limit": 2},
    {"ids": [2], "offset": 0}, {"ids": [2], "query": ""},
    {"ids": [2], "named_only": False}, {"ids": [2], "refresh": True}, {"limit": 0}, {"limit": 129},
    {"offset": -1}, {"owner": True}, {"query": "x" * 201}, {"ids": [2**32]},
])
def test_invalid_reads_never_reach_host(invalid):
    app, client = make_app(register_plugin_tools)
    with pytest.raises(ToolError):
        call(app, "lemon_plugin_params", **{"owner": 12, **invalid})
    assert client.calls == []


@pytest.mark.parametrize("flag", ["named_only", "refresh"])
@pytest.mark.parametrize("value", [1, "yes", "true"])
def test_boolean_query_flags_reject_coercible_non_booleans(flag, value):
    app, client = make_app(register_plugin_tools)
    with pytest.raises(ToolError):
        call(app, "lemon_plugin_params", owner=12, **{flag: value})
    assert client.calls == []


def test_parameter_edit_is_guarded_queued_and_requires_separate_readback():
    changes = [{"id": 501, "value": 0.75}]
    queued = {**IDENTITY, "status": "queued", "operation": "0123456789abcdef",
              "requested": changes, "verification": "pending_controller_readback"}
    app, client = make_app(register_plugin_tools, {"plugin_params_set": queued})
    result = call(app, "lemon_plugin_params_set", **IDENTITY, changes=changes)
    assert client.calls == [("plugin_params_set", {**IDENTITY, "changes": changes})]
    assert result == queued
    assert "observed" not in result and "verified" not in result


def test_partial_host_rejection_keeps_applied_count_without_claiming_rollback():
    partial = {**IDENTITY, "operation": "0123456789abcdef", "status": "failed",
               "error_code": "PARAM_REJECTED", "applied_count": 1, "verification": "host_acceptance_only"}
    app, _ = make_app(register_plugin_tools, {"plugin_operation_status": partial})
    assert call(app, "lemon_plugin_operation_status", operation="0123456789abcdef") == partial


@pytest.mark.parametrize("operation", ["", "synthetic-1", "0123456789ABCDEf", "0" * 17])
def test_invalid_operation_id_never_reaches_host(operation):
    app, client = make_app(register_plugin_tools)
    with pytest.raises(ToolError):
        call(app, "lemon_plugin_operation_status", operation=operation)
    assert client.calls == []


@pytest.mark.parametrize("changes", [
    [], [{"id": 1, "value": -0.1}], [{"id": 1, "value": 1.1}],
    [{"id": 1, "value": float("nan")}], [{"id": 1, "value": float("inf")}],
    [{"id": 1, "value": True}], [{"id": 1, "value": "0.5"}],
    [{"id": 1, "value": 0.5, "extra": "unsupported"}],
    [{"id": 1, "value": 0.5}, {"id": 1, "value": 0.7}],
    [{"id": i, "value": 0.5} for i in range(129)],
])
def test_invalid_edits_never_reach_host(changes):
    app, client = make_app(register_plugin_tools)
    with pytest.raises(ToolError):
        call(app, "lemon_plugin_params_set", **IDENTITY, changes=changes)
    assert client.calls == []


def test_capabilities_and_operation_status_are_observations():
    capability = {**IDENTITY, "lua_bridge": False, "stopped_only": True}
    applied = {"operation": "0123456789abcdef", "status": "applied"}
    app, client = make_app(register_plugin_tools, {"plugin_capabilities": capability,
                                                  "plugin_operation_status": applied})
    assert call(app, "lemon_plugin_capabilities", owner=12) == capability
    assert call(app, "lemon_plugin_operation_status", operation="0123456789abcdef") == applied
    assert [method for method, _ in client.calls] == ["plugin_capabilities", "plugin_operation_status"]


def test_state_presets_are_opaque_private_host_operations():
    queued = {**IDENTITY, "status": "queued", "operation": "fedcba9876543210", "bytes": 40}
    app, client = make_app(register_plugin_tools, {"plugin_state_load": queued})
    call(app, "lemon_plugin_state_save", **IDENTITY, path="/synthetic/preset.lemonstate")
    result = call(app, "lemon_plugin_state_load", **IDENTITY, path="/synthetic/preset.lemonstate")
    assert client.calls == [
        ("plugin_state_save", {**IDENTITY, "path": "/synthetic/preset.lemonstate", "overwrite": False}),
        ("plugin_state_load", {**IDENTITY, "path": "/synthetic/preset.lemonstate"}),
    ]
    assert result == queued
    assert "loaded" not in result and "verified" not in result


@pytest.mark.parametrize("value", [1, "yes", "true"])
def test_state_save_never_coerces_overwrite_permission(value):
    app, client = make_app(register_plugin_tools)
    with pytest.raises(ToolError):
        call(app, "lemon_plugin_state_save", **IDENTITY,
             path="/synthetic/preset.lemonstate", overwrite=value)
    assert client.calls == []


@pytest.mark.parametrize("path", ["relative.lemonstate", "/synthetic/library.nki", "/bad\x00.lemonstate"])
def test_invalid_state_paths_are_rejected_without_local_file_io(path):
    app, client = make_app(register_plugin_tools)
    with pytest.raises(ToolError):
        call(app, "lemon_plugin_state_save", **IDENTITY, path=path)
    assert client.calls == []


@pytest.mark.parametrize("code", ["PLUGIN_BUSY_PLAYBACK", "PLUGIN_BUSY", "PLUGIN_INSTANCE_MISMATCH"])
def test_host_rejections_keep_safe_reason_without_payload(code, tmp_path):
    canary = "CANARY_PLUGIN_PROJECT_CONTENT"
    app, client = make_app(register_plugin_tools, {"params": LemonError(f"{code}: {canary}", -32002)})
    with pytest.raises(ToolError) as error:
        call(app, "lemon_plugin_params", owner=12)
    assert code in str(error.value) and canary not in str(error.value)
    assert len(client.calls) == 2
    records = (tmp_path / "diagnostics" / "mcp-events.jsonl").read_text()
    assert canary not in records and "params" not in records
    assert "CONTROL_FAILED" in records


def test_old_host_and_unknown_external_errors_are_safe(tmp_path):
    app, _ = make_app(register_plugin_tools, {"plugin_capabilities": LemonError("CANARY_PRIVATE", -32601)})
    with pytest.raises(ToolError, match="CAPABILITY_UNAVAILABLE") as error:
        call(app, "lemon_plugin_capabilities", owner=12)
    assert "CANARY_PRIVATE" not in str(error.value)
    app, _ = make_app(register_plugin_tools, {"params": LemonError("CANARY_PRIVATE", -32000)})
    with pytest.raises(ToolError, match="CONTROL_REQUEST_FAILED"):
        call(app, "lemon_plugin_params", owner=12)
    records = [json.loads(line) for line in (tmp_path / "diagnostics" / "mcp-events.jsonl").read_text().splitlines()]
    assert all(set(item) == {"component", "stage", "error_code", "build"} for item in records)


@pytest.mark.parametrize("method", ["plugin_params_set", "plugin_state_save", "plugin_state_load"])
def test_lost_plugin_mutation_response_never_retries(method):
    client = LemonClient()
    client._file = Mock()
    client._rpc = Mock(side_effect=TimeoutError("CANARY_SOCKET_PAYLOAD"))
    with pytest.raises(LemonError, match="OPERATION_RESULT_UNKNOWN"):
        client.call(method)
    assert client._rpc.call_count == 1


@pytest.mark.parametrize("method", ["plugin_capabilities", "plugin_operation_status"])
def test_plugin_read_queries_can_reconnect_once(method):
    client = LemonClient()
    client._file = Mock()
    client._connect = Mock()
    client._rpc = Mock(side_effect=[TimeoutError("CANARY_SOCKET_PAYLOAD"), {"status": "applied"}])
    assert client.call(method) == {"status": "applied"}
    assert client._rpc.call_count == 2 and client._connect.call_count == 1


def test_failed_socket_connect_closes_created_socket(monkeypatch):
    sock = Mock()
    sock.connect.side_effect = OSError("CANARY_CONNECT_PAYLOAD")
    monkeypatch.setattr("lemon_studio_mcp.client.socket.socket", Mock(return_value=sock))
    client = LemonClient(path="/synthetic/not-running.sock")
    with pytest.raises(LemonError, match="LEMON_NOT_CONNECTED"):
        client.call("plugin_capabilities", owner=12)
    sock.close.assert_called_once()


def test_old_host_never_receives_an_unbounded_params_request():
    app, client = make_app(register_plugin_tools, {
        "plugin_capabilities": LemonError("unknown method", -32601),
        "params": {"params": ["would enumerate every parameter"]},
    })
    with pytest.raises(ToolError, match="CAPABILITY_UNAVAILABLE"):
        call(app, "lemon_plugin_params", owner=12)
    assert client.calls == [("plugin_capabilities", {"owner": 12})]


def test_incomplete_capabilities_do_not_allow_legacy_params_fallback():
    app, client = make_app(register_plugin_tools, {"plugin_capabilities": IDENTITY})
    with pytest.raises(ToolError, match="CAPABILITY_UNAVAILABLE"):
        call(app, "lemon_plugin_params", owner=12)
    assert client.calls == [("plugin_capabilities", {"owner": 12})]


def test_permission_error_preserves_a_safe_actionable_reason():
    app, _ = make_app(register_plugin_tools, {
        "plugin_state_load": LemonError("CANARY_PERMISSION_PAYLOAD", -32001),
    })
    with pytest.raises(ToolError, match="CONTROL_NOT_ALLOWED") as error:
        call(app, "lemon_plugin_state_load", **IDENTITY, path="/synthetic/preset.lemonstate")
    assert "CANARY_PERMISSION_PAYLOAD" not in str(error.value)
