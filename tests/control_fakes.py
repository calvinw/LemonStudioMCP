"""Synthetic host fixtures: no projects, licensed plugins, presets or audio files."""

import anyio
from mcp.server.mcpserver import MCPServer


class FakeClient:
    def __init__(self, responses=None):
        self.calls = []
        self.responses = responses or {}

    def call(self, method, **params):
        params = {key: value for key, value in params.items() if value is not None}
        self.calls.append((method, params))
        response = self.responses.get(method, {})
        if isinstance(response, Exception):
            raise response
        if callable(response):
            return response(params)
        return response


def make_app(register, responses=None):
    app = MCPServer("synthetic-control-test")
    client = FakeClient(responses)
    register(app, client)
    return app, client


def call(app, name, **arguments):
    result = anyio.run(app.call_tool, name, arguments)
    return result.structured_content


def tool_info(app, name):
    return next(tool for tool in anyio.run(app.list_tools) if tool.name == name)
