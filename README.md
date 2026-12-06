# LemonStudioMCP

An MCP server that lets Claude (or any MCP client) make music in
[Lemon Studio](https://github.com/ItsAlphaNeon/Lemon-Studio), the open-source FL Studio-style DAW written in Rust.

## How it works

Lemon Studio has a built-in control plane: started with `--control <socket>`, it listens on a local Unix socket and
answers JSON-RPC 2.0 requests, one per line. This server is an MCP front end for that socket:

```
Claude ──MCP──▶ lemon-studio-mcp ──JSON-RPC over /tmp/lemon.sock──▶ Lemon Studio
```

- **Reading.** `get_project_state` returns the whole project in one call: tempo, channels, mixer tracks, patterns and
  the playlist. Everything has a stable id that stays the same when other things are added, moved or deleted, and
  every other tool refers to things by those ids.
- **Editing.** Each edit tool sends one `apply` request of one or more commands (`set_notes`, `add_channel`,
  `add_clip`, …). Lemon Studio applies the batch all or nothing and records it as **one undo step** named after the
  client ("Claude: Write notes"), so you can undo it with Cmd+Z like any edit of your own.
- **Units.** Tools take positions and lengths in beats and convert them to ticks with the project's `ppq`. Notes are
  MIDI numbers (60 = middle C).
- **Playing.** `play`, `pause` and `stop` drive the transport the same way the toolbar buttons do.
- **Changes from the app.** `get_changes` lists what changed since a given point, including your own edits in the
  window, so Claude can catch up on what you did.
- **Errors.** When Lemon Studio refuses a command ("no pattern 99999"), the message comes back to Claude as a tool
  error.

Nothing needs installing inside the app: the control plane is part of Lemon Studio.

## Requirements

- macOS (Linux works too), Python 3.10+
- Lemon Studio built from source, **with the `play` / `pause` / `stop` / `transport` control methods**. Until they
  are upstream, build it from the `control-plane-transport` branch of
  [calvinw/Lemon-Studio](https://github.com/calvinw/Lemon-Studio/tree/control-plane-transport):

  ```bash
  git clone -b control-plane-transport https://github.com/calvinw/Lemon-Studio.git
  cd Lemon-Studio && cargo build -p os-app --release
  ```

  Upstream Lemon Studio works too, without the transport and view tools (`play`, `pause`, `stop`,
  `transport_status`, `select`).

## Install

```bash
cd LemonStudioMCP
./install.sh /path/to/Lemon-Studio/target/release/lemonstudio
```

The installer creates `.venv`, installs the package, and registers the server with Claude Code (`claude mcp add`)
with `LEMON_STUDIO_BIN` pointing at the app so Claude can start it.

## Use

Start Lemon Studio listening on the socket:

```bash
lemonstudio --control /tmp/lemon.sock            # with its window
lemonstudio --serve /tmp/lemon.sock song.flp     # no window
```

or just ask Claude: the `lemon_launch` tool starts it. Then, for example: *"Make a 4-bar lo-fi beat at 85 BPM with a
Lemon Trio bass line and play it."*

### Claude.ai (remote connector)

Run the server over HTTP and expose it through a tunnel:

```bash
.venv/bin/python -m lemon_studio_mcp --transport http --port 8000 --host 0.0.0.0
cloudflared tunnel --url http://localhost:8000
```

Add `https://<random>.trycloudflare.com/mcp` as a custom connector at claude.ai/customize/connectors. Only the MCP
server is exposed; the app's socket stays local. The tunnel URL gives anyone who has it control of the app, so stop
the tunnel when you are done.

## Settings (environment)

| Variable | Default | Meaning |
|---|---|---|
| `LEMON_SOCKET` | `/tmp/lemon.sock` | The app's control socket |
| `LEMON_PORT`, `LEMON_TOKEN` | | Use a local TCP port instead (the app prints the token) |
| `LEMON_STUDIO_BIN` | `lemonstudio` on PATH | The app, for `lemon_launch` and `render_project` |
| `LEMON_CLIENT_NAME` | `Claude` | The name on undo steps |
| `OPENSTUDIO_USER_DIR` | Host platform settings folder | Shared host/MCP user boundary |
| `LEMON_DIAGNOSTICS_DIR` | `<user folder>/Logs` | Absolute private directory for bounded safe events (Unix only) |

To have every change confirmed in the app, start Lemon Studio with `--control-level propose` and ask Claude to use
`propose_commands`.

## Tools

| Area | Tools |
|---|---|
| Connection | `lemon_launch`, `lemon_status` |
| Reading | `get_project_state`, `get_notes`, `list_plugins`, `get_plugin_params`, `get_history`, `get_changes` |
| Notes | `write_notes` (replace or add), `clear_notes` |
| Channels | `add_channel`, `set_channel`, `delete_channel`, `load_sample` |
| Patterns, playlist | `add_pattern`, `set_pattern`, `delete_pattern`, `place_pattern`, `set_clip`, `delete_clip` |
| Mixer, plugins | `add_mixer_track`, `set_mixer_track`, `route_mixer`, `set_eq`, `add_effect`, `set_effect`, `remove_effect`, `set_plugin_param` |
| Project | `set_tempo`, `set_time_signature`, `set_project_settings`, `save_project`, `render_project` |
| Transport, view | `play`, `pause`, `stop`, `transport_status`, `select` (show a pattern and channel in the piano roll) |
| Undo, raw | `undo`, `redo`, `apply_commands`, `propose_commands` |
| Plugin control extensions | `lemon_plugin_capabilities`, `lemon_plugin_params`, `lemon_plugin_params_set`, `lemon_plugin_operation_status`, `lemon_plugin_state_save`, `lemon_plugin_state_load` |
| Live workflow extensions | `lemon_workflow_capabilities`, `lemon_export_start`, `lemon_export_status`, `lemon_export_cancel`, `lemon_save_project`, `lemon_plugin_editor` |

Positions and lengths are in beats by default (`unit="ticks"` for raw ticks). Note keys are MIDI numbers, 60 =
middle C.

The extension tools require a matching host implementation. Start with capability discovery; an older
host returns `CAPABILITY_UNAVAILABLE` while the legacy tools remain available. Bounded parameter reads
check support before asking for parameters; they never fall back to an unbounded older API. See
[plugin/Kontakt control](docs/PLUGIN_CONTROL.md) and [live workflow control](docs/WORKFLOW_CONTROL.md)
for the exact supported surface, queued edit/readback semantics, and trusted output directory setup.
This does not provide arbitrary control of hidden Kontakt widgets or protected library scripts.
The diagnostics and compatibility section in that guide describes the platform limits and changed
launch/render responses. Windows can connect through `LEMON_PORT`; Unix filesystem event capture
is unavailable there, and Windows execution has not been validated by the local test suite.


## Lemon Studio changes

The control plane had no transport control and no way to change what the window shows. Five methods were added to
Lemon Studio in the
[`control-plane-transport`](https://github.com/calvinw/Lemon-Studio/tree/control-plane-transport) branch of the fork
(`crates/os-app/src/control/rpc.rs`, with tests, documented in `docs/control-plane.md`). They are not yet proposed
upstream.

| Method | Level | |
|---|---|---|
| `transport` | read | state (playing / paused / stopped), mode, current pattern, position, ppq, bpm |
| `play` | edit | `mode`, `pattern`, `from` optional; as the Play button |
| `pause`, `stop` | edit | as the Pause and Stop buttons |
| `select` | edit | `pattern`, `channel`, `piano_roll` optional; makes the pattern current, selects the channel, opens the piano roll scrolled to its notes |

## Not yet

What Lemon Studio's control plane doesn't offer yet: automation clips, markers, channel envelopes, note
fields beyond key/velocity/pan, and pushed change events (the `get_changes` tool polls). Without the host workflow
extensions it also cannot render the open project without saving it first (see
[docs/WORKFLOW_CONTROL.md](docs/WORKFLOW_CONTROL.md)).

Found while using it:

- **Plugin-internal choices.** The extensions can capture/recall whole plugin states and edit exposed host
  parameters. Unexposed internal preset browsers, kit selectors and protected scripts still need a supported
  plugin interface or an initial manual selection.
- **Live export.** Available only with the matching host workflow extensions.

## Development

[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) covers both repositories and the fork branch, the local clone setup, the
Lemon Studio change in detail, how the server is built, known gaps, and next steps.

## Tests

Synthetic bridge tests do not need Lemon Studio, licensed plugins or user audio:

```bash
PYTHONPATH=src .venv/bin/python -m pytest -q
```

The stdio integration test uses a temporary local socket and an in-memory synthetic host. If a restricted
test environment prohibits socket creation, run that test in an environment allowing local UNIX sockets.
[Ten read-only discovery evaluations](docs/CONTROL_EVALUATIONS.xml) use tool schemas/descriptions only.

Optional real-host tests:

```bash
LEMON_STUDIO_BIN=/path/to/lemonstudio .venv/bin/pytest -v
```

They start Lemon Studio headless on a temporary socket and drive it through a real MCP client over stdio.
