"""Actual MCP stdio and JSON-RPC socket round trip against a synthetic host."""

import json
import os
from pathlib import Path
import socket
import sys
import threading

import anyio
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


NEW_TOOLS = {
    "lemon_plugin_capabilities", "lemon_plugin_params", "lemon_plugin_params_set",
    "lemon_plugin_operation_status", "lemon_plugin_state_save", "lemon_plugin_state_load",
    "lemon_workflow_capabilities", "lemon_export_start", "lemon_export_status",
    "lemon_export_cancel", "lemon_save_project", "lemon_plugin_editor",
}


def test_real_stdio_registration_and_socket_contract(tmp_path):
    # macOS UNIX sockets have a short path limit; pytest's nested temp path can exceed it.
    import tempfile
    with tempfile.TemporaryDirectory(prefix="lmcp-", dir="/tmp") as socket_dir:
        path = str(Path(socket_dir) / "host.sock")
        host = socket.socket(socket.AF_UNIX)
        host.bind(path)
        host.listen(1)
        host.settimeout(0.2)
        stopped = threading.Event()
        calls = []
        identity = {"owner": 12, "plugin_uid": "vst3:synthetic", "instance": 7}
        operation = "0123456789abcdef"
        canary = "CANARY_PRIVATE_STDIO_PAYLOAD"

        def serve():
            while not stopped.is_set():
                try:
                    conn, _ = host.accept()
                except socket.timeout:
                    continue
                except OSError:
                    return
                with conn, conn.makefile("rwb") as stream:
                    for line in stream:
                        request = json.loads(line)
                        method, params = request["method"], request["params"]
                        calls.append((method, params))
                        result = {
                            "hello": {"app": "Synthetic Lemon", "level": "edit"},
                            "plugin_capabilities": {**identity, "parameter_count": 1024, "lua_bridge": False,
                                                    "params_max_limit": 128, "value_source": "controller"},
                            "params": {**identity, "params": [{"id": 501, "value": 0.25, "text": "25%"}],
                                       "total": 1024, "next_offset": 64, "value_source": "controller"},
                            "plugin_params_set": {**identity, "status": "queued", "operation": operation,
                                                  "requested": params.get("changes"), "verification": "pending_controller_readback"},
                            "plugin_operation_status": {**identity, "operation": operation, "status": "applied",
                                                        "error_code": None, "applied_count": 1,
                                                        "verification": "host_acceptance_only"},
                            "workflow_capabilities": {"live_export": True, "scoped_writes": True,
                                                      "rate_semantics": "output_resample", "operation_history": 64},
                            "export_start": {"operation": 5, "request_id": "synthetic_mix", "status": "running", "progress": 0},
                            "export_status": {"operation": 5, "request_id": "synthetic_mix", "status": "completed",
                                              "progress": 1, "files": ["/synthetic/mix.wav"], "seconds": 1},
                        }.get(method, {})
                        response = {"jsonrpc": "2.0", "id": request["id"], "result": result}
                        if method == "params" and params.get("query") == "external-error":
                            response = {"jsonrpc": "2.0", "id": request["id"],
                                        "error": {"code": -32000, "message": canary}}
                        stream.write((json.dumps(response) + "\n").encode())
                        stream.flush()

        worker = threading.Thread(target=serve, daemon=True)
        worker.start()
        env = {**os.environ, "LEMON_SOCKET": path, "LEMON_DIAGNOSTICS_DIR": str(tmp_path / "diagnostics"),
               "LEMON_CLIENT_NAME": "Synthetic test", "PYTHONPATH": str(Path(__file__).parents[1] / "src")}
        for key in ("LEMON_PORT", "LEMON_TOKEN", "LEMON_STUDIO_BIN"):
            env.pop(key, None)
        parameters = StdioServerParameters(command=sys.executable, args=["-m", "lemon_studio_mcp"], env=env)
        # Inspect synthetic stderr via an anonymous pipe; never persist raw process output.
        read_fd, write_fd = os.pipe()
        error_stream = os.fdopen(write_fd, "w")
        leaked = [False]

        def inspect_stderr():
            suffix = b""
            with os.fdopen(read_fd, "rb") as stream:
                while chunk := stream.read(1024):
                    combined = suffix + chunk
                    leaked[0] |= canary.encode() in combined
                    suffix = combined[-len(canary):]

        stderr_worker = threading.Thread(target=inspect_stderr, daemon=True)
        stderr_worker.start()

        async def check():
            async with stdio_client(parameters, errlog=error_stream) as (read, write), ClientSession(read, write) as session:
                await session.initialize()
                tools = (await session.list_tools()).tools
                names = [tool.name for tool in tools]
                assert len(names) == len(set(names))
                assert NEW_TOOLS.issubset(names)
                assert {"get_plugin_params", "set_plugin_param", "save_project", "render_project"}.issubset(names)
                assert all(tool.output_schema is not None for tool in tools if tool.name in NEW_TOOLS)

                async def call(name, **arguments):
                    result = await session.call_tool(name, arguments)
                    assert not result.is_error
                    return result.structured_content

                assert (await call("lemon_plugin_capabilities", owner=12))["lua_bridge"] is False
                params = await call("lemon_plugin_params", **identity, query="Tone")
                assert params["value_source"] == "controller" and params["next_offset"] == 64
                queued = await call("lemon_plugin_params_set", **identity, changes=[{"id": 501, "value": 0.5}])
                assert queued["status"] == "queued" and "verified" not in queued
                status = await call("lemon_plugin_operation_status", operation=queued["operation"])
                assert status["status"] == "applied" and status["verification"] == "host_acceptance_only"
                assert (await call("lemon_workflow_capabilities"))["rate_semantics"] == "output_resample"
                started = await call("lemon_export_start", request_id="synthetic_mix", path="/synthetic/mix.wav", mode="song")
                assert started["status"] == "running"
                completed = await call("lemon_export_status", request_id="synthetic_mix")
                assert completed["status"] == "completed" and completed["files"] == ["/synthetic/mix.wav"]
                invalid = await session.call_tool("lemon_plugin_params", {"owner": canary})
                assert invalid.is_error
                external = await session.call_tool("lemon_plugin_params", {"owner": 12, "query": "external-error"})
                assert external.is_error
                assert "CONTROL_REQUEST_FAILED" in external.content[0].text
                assert canary not in external.content[0].text

        try:
            anyio.run(check)
        finally:
            stopped.set()
            host.close()
            worker.join(timeout=2)
            error_stream.close()
            stderr_worker.join(timeout=2)
        assert not worker.is_alive()
        assert not stderr_worker.is_alive() and not leaked[0]
        params_request = next(args for method, args in calls if method == "params")
        assert params_request == {**identity, "offset": 0, "limit": 64, "query": "Tone"}
        assert [method for method, _ in calls].count("plugin_params_set") == 1
        assert [method for method, _ in calls].count("export_start") == 1
        events = (tmp_path / "diagnostics" / "mcp-events.jsonl").read_text()
        assert all(secret not in events for secret in ("Synthetic test", "vst3:synthetic", "/synthetic/", path, operation, canary))
        assert "CONTROL_REQUESTED" in events and "CONTROL_OBSERVED" in events
