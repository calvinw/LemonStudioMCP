from unittest.mock import Mock

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from lemon_studio_mcp.client import LemonClient, LemonError
from lemon_studio_mcp.workflow_control import register_workflow_tools
from control_fakes import call, make_app, tool_info


@pytest.fixture(autouse=True)
def private_diagnostics(tmp_path, monkeypatch):
    monkeypatch.setenv("LEMON_DIAGNOSTICS_DIR", str(tmp_path / "diagnostics"))


def test_workflow_capability_discovery_is_read_only_and_preserves_rate_semantics():
    capabilities = {"live_export": True, "scoped_writes": False,
                    "rate_semantics": "output_resample", "operation_history": 64}
    app, client = make_app(register_workflow_tools, {"workflow_capabilities": capabilities})
    assert call(app, "lemon_workflow_capabilities") == capabilities
    assert client.calls == [("workflow_capabilities", {})]
    assert tool_info(app, "lemon_workflow_capabilities").annotations.read_only_hint


def test_export_matches_wire_contract_without_waiting_or_claiming_completion():
    running = {"operation": 5, "request_id": "mix_v1", "status": "running", "progress": 0.2}
    app, client = make_app(register_workflow_tools, {"export_start": running})
    result = call(app, "lemon_export_start", request_id="mix_v1", path="/synthetic/mix.wav",
                  mode="pattern", pattern=3, range_ticks=[240, 1920], depth=24, rate=48000)
    assert client.calls == [("export_start", {
        "request_id": "mix_v1", "path": "/synthetic/mix.wav", "mode": "pattern",
        "pattern": 3, "range": [240, 1920], "tail": "ring", "depth": 24, "rate": 48000,
        "split": False, "split_master": True, "insert_fx": True, "master_fx": True,
        "hq": True, "overwrite": False,
    })]
    assert result == running and "files" not in result and "completed" not in result


def test_export_defaults_do_not_invent_device_rate_or_range():
    app, client = make_app(register_workflow_tools)
    call(app, "lemon_export_start", request_id="mix_v2", path="/synthetic/mix.wav", mode="song")
    payload = client.calls[0][1]
    assert payload["depth"] == "float32"
    assert "rate" not in payload and "range" not in payload and "pattern" not in payload


@pytest.mark.parametrize("invalid", [
    {"request_id": ""}, {"request_id": "has spaces"}, {"request_id": "x" * 65},
    {"mode": "pattern"}, {"pattern": 3}, {"range_ticks": [10, 10]}, {"range_ticks": [10, 2]},
    {"range_ticks": [-1, 10]}, {"range_ticks": [0, 2**32]},
    {"depth": 16}, {"rate": 22050}, {"path": "relative.wav"},
    {"path": "/synthetic/mix.mp3"}, {"path": "/synthetic/mix.WAV"}, {"pattern": True},
])
def test_invalid_export_requests_never_reach_host(invalid):
    app, client = make_app(register_workflow_tools)
    args = {"request_id": "mix_v1", "path": "/synthetic/mix.wav", "mode": "song", **invalid}
    with pytest.raises(ToolError):
        call(app, "lemon_export_start", **args)
    assert client.calls == []


@pytest.mark.parametrize("flag", ["split", "split_master", "insert_fx", "master_fx", "hq", "overwrite"])
@pytest.mark.parametrize("value", [1, "yes", "true"])
def test_export_boolean_flags_reject_coercible_non_booleans(flag, value):
    app, client = make_app(register_workflow_tools)
    with pytest.raises(ToolError):
        call(app, "lemon_export_start", request_id="mix_v1", path="/synthetic/mix.wav",
             mode="song", **{flag: value})
    assert client.calls == []


@pytest.mark.parametrize("tool,arguments,flag", [
    ("lemon_save_project", {"path": "/synthetic/project.lemon"}, "overwrite"),
    ("lemon_plugin_editor", {"owner": 15}, "open"),
])
@pytest.mark.parametrize("value", [1, "yes", "true"])
def test_save_and_editor_reject_coercible_non_booleans(tool, arguments, flag, value):
    app, client = make_app(register_workflow_tools)
    with pytest.raises(ToolError):
        call(app, tool, **arguments, **{flag: value})
    assert client.calls == []


def test_lost_start_can_be_reconciled_by_caller_known_request_id():
    record = {"operation": 6, "request_id": "mix_v3", "status": "running", "progress": 0.1}
    app, client = make_app(register_workflow_tools, {
        "export_start": LemonError("OPERATION_RESULT_UNKNOWN: synthetic timeout"),
        "export_status": record,
    })
    with pytest.raises(ToolError, match="OPERATION_RESULT_UNKNOWN"):
        call(app, "lemon_export_start", request_id="mix_v3", path="/synthetic/mix.wav", mode="song")
    assert call(app, "lemon_export_status", request_id="mix_v3") == record
    assert [method for method, _ in client.calls] == ["export_start", "export_status"]
    assert client.calls[-1][1] == {"request_id": "mix_v3"}


@pytest.mark.parametrize("args", [{}, {"operation": 6, "request_id": "mix_v3"}])
def test_export_status_requires_exactly_one_identifier(args):
    app, client = make_app(register_workflow_tools)
    with pytest.raises(ToolError):
        call(app, "lemon_export_status", **args)
    assert client.calls == []


def test_cancel_does_not_claim_completion_and_partial_failure_is_preserved():
    pending = {"operation": 6, "status": "running", "progress": 0.7, "cancel_requested": True}
    partial = {"operation": 6, "status": "failed", "error_code": "EXPORT_PUBLISH_FAILED",
               "partial": True, "files": ["/synthetic/partial.wav"]}
    app, client = make_app(register_workflow_tools, {"export_cancel": pending, "export_status": partial})
    assert call(app, "lemon_export_cancel", operation=6) == pending
    assert call(app, "lemon_export_status", operation=6) == partial
    assert client.calls == [("export_cancel", {"operation": 6}), ("export_status", {"operation": 6})]


def test_direct_save_and_editor_targeting_use_new_host_methods():
    saved = {"status": "saved", "saved": "/synthetic/project.lemon"}
    app, client = make_app(register_workflow_tools, {"save_project": saved})
    assert call(app, "lemon_save_project", path="/synthetic/project.lemon") == saved
    call(app, "lemon_plugin_editor", owner=15, open=False)
    assert client.calls == [
        ("save_project", {"path": "/synthetic/project.lemon", "overwrite": False}),
        ("plugin_editor", {"owner": 15, "open": False}),
    ]


@pytest.mark.parametrize("code", ["WRITE_ROOT_REQUIRED", "WRITE_TARGET_EXISTS", "WRITE_OUTSIDE_ROOT",
                                  "INVALID_WORKFLOW_REQUEST", "INVALID_TRANSPORT_PARAMETER", "PLAYLIST_EMPTY", "REQUEST_ID_CONFLICT", "EXPORT_NOT_FOUND",
                                  "CONTROL_NOT_ALLOWED", "EXPORT_PUBLISH_FAILED", "EXPORT_SIZE_LIMIT"])
def test_safe_workflow_errors_retain_actionable_codes_only(code, tmp_path):
    app, _ = make_app(register_workflow_tools, {"export_status": LemonError(f"{code}: CANARY_PATH", -32002)})
    with pytest.raises(ToolError) as error:
        call(app, "lemon_export_status", operation=6)
    assert code in str(error.value) and "CANARY_PATH" not in str(error.value)
    assert "CANARY_PATH" not in (tmp_path / "diagnostics" / "mcp-events.jsonl").read_text()


@pytest.mark.parametrize("method", ["export_start", "export_cancel", "save_project", "plugin_editor"])
def test_workflow_mutations_never_retry_after_lost_response(method):
    client = LemonClient()
    client._file = Mock()
    client._rpc = Mock(side_effect=TimeoutError("CANARY_SOCKET_PAYLOAD"))
    with pytest.raises(LemonError, match="OPERATION_RESULT_UNKNOWN"):
        client.call(method)
    assert client._rpc.call_count == 1


@pytest.mark.parametrize("method", ["workflow_capabilities", "export_status"])
def test_workflow_reads_can_reconnect_once(method):
    client = LemonClient()
    client._file = Mock()
    client._connect = Mock()
    client._rpc = Mock(side_effect=[TimeoutError("CANARY_SOCKET_PAYLOAD"), {"status": "running"}])
    assert client.call(method) == {"status": "running"}
    assert client._rpc.call_count == 2
