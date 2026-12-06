# Live DAW workflow control

Call `lemon_workflow_capabilities` before using these extensions. It reports live export, cancellation,
editor support, scoped writes, direct save, output-rate semantics and the export operation-history limit.
An older host can continue using the original MCP tools; it cannot gain these host functions from the
wrapper alone.

| Previously manual action | MCP coverage | Limit |
|---|---|---|
| Select song/pattern, play, pause, stop, show piano roll | Existing transport and `select` tools | Transport edits can be refused while exporting |
| Enter notes, notes lengths/velocities, tempo and arrangement | Existing note/project/playlist tools | Preserve source PPQ and musical intent; no automatic transcription |
| Add instrument/effect, adjust channel/mixer, route sends | Existing channel/effect/mixer tools | Plugin loading/licensing and supported formats remain host responsibilities |
| Read/set a plugin's exposed controls, capture/recall state | [Plugin control](PLUGIN_CONTROL.md) | Stopped-only, guarded target; hidden Kontakt UI is not generically addressable |
| Open/close the intended instrument/effect window | `lemon_plugin_editor` | No internal mouse clicks, accessibility scripting or arbitrary UI automation |
| Save the current project without a file dialog | `lemon_save_project` | Absolute `.lemon`/`.flp` under trusted host write root |
| Render the open project using loaded plugin instances | `lemon_export_start` | GUI host, one active export, WAV output, trusted write root |
| Check export progress or cancel | `lemon_export_status`, `lemon_export_cancel` | Cancellation is a request; completed encoding may win a late race |
| Change audio device, driver, buffer size or microphone permission | Not added by this change | Device settings still require a supported host API or manual setup |
| Import another DAW's native project | Not added by this change | Sample loading and MIDI note writing do not convert a native project |
| Choose an uncaptured hidden Kontakt kit/preset/tuning | Not supported generically | Capture a chosen state or use a host-exposed parameter if available |
| Install/activate plugins or accept license dialogs | Not added by this change | Outside the DAW control interface |

Instrument notes and articulations use `write_notes`; channel mute/gain/pan and routing use
`set_channel`, mixer tools and effect tools. When temporarily muting any channel during export, preserve
its settings and restore them afterward. `add_channel(sample=...)` and `load_sample` load audio into a
sampler; they do not import another DAW's native project or reconstruct its timeline. Existing generic
edits do not unlock hidden plugin controls.

## Live export

Stop playback and wait for queued plugin edits/state loads to finish before exporting or saving.
The host refuses these operations while loading, exporting, or while plugin changes remain pending.
Kontakt can continue loading samples after a state-load operation reports `applied`. An immediate render
may therefore be silent or omit a silent stem. Allow loading to settle and validate a short render's audio
before exporting the final result; neither operation status nor controller values prove sample readiness.
Capability discovery exposes `estimated_render_bytes_limit`: the current host preflights a 512 MiB
estimated render/seek workload budget. `EXPORT_SIZE_LIMIT` means to use a shorter or earlier range, or `split=false`.
This conservative estimate is not a guarantee or hard cap on process RSS; loaded plugins and their
sample libraries can allocate additional memory outside the estimate.

`lemon_export_start` requires a caller-chosen `request_id` containing 1–64 ASCII letters, digits, `_` or `-`.
Keep it until the export is reconciled. Identical request IDs and payloads return the original record; a
changed payload yields `REQUEST_ID_CONFLICT`. The host retains 64 recent operation records, not a durable
history across restarts. A failed or cancelled operation keeps its request ID; retrying the same
request returns that record. Start an intentional replacement export with a new request ID.

Inputs include an absolute lowercase `.wav` path; song or pattern mode; a pattern ID **only** for pattern
mode; optional `[start, end)` ticks (unsigned 32-bit); cut/ring/wrap tail; numeric `24` or string `float32`
depth; optional output rate 44100, 48000, 88200, 96000 or 192000; split, split-master, insert/master effects,
HQ and overwrite flags. The default tail is ring, depth float32, split false and overwrite false.
With a bounded range, ring/wrap tails may include material starting after `end` in the current host
renderer. Use `tail="cut"` for a strict time window. A tail is not an isolated decay-only render.
When `split=true` and `split_master=false`, the master WAV is intentionally omitted; use the returned
`files` list as the actual output manifest. Silent stems may also be omitted.

The output-rate option uses the host's existing **resampler**. Plugins continue processing at the audio
device rate. It does not claim a full engine/device-rate change.

The start tool returns promptly with an operation record. Poll `lemon_export_status` using exactly one of
the numeric operation ID or the original request ID. If the start response was lost, query by request ID;
do not automatically send another mutation. A successful record has `status: completed`, files and duration.
A failed publication can have `partial: true` and already published files; do not discard that evidence or
report the entire export as cleanly completed. A running cancellation may set `cancel_requested: true`;
query status again. Cancelling an already completed job is a no-op.

Use `lemon_save_project` for direct saves through the new scoped host API. The original `save_project`
tool remains a legacy save request and may open a GUI dialog. The original `render_project` starts a
separate headless process, whose support for a loaded third-party instrument can differ from the live GUI.

Writes require a trusted `--control-write-root` configured at **host startup**, plus the connection's edit
permission. No tool parameter can grant this permission. Overwriting an existing destination must be explicit.
Paths are functional inputs and returned results; they are not logged as diagnostics.

No-overwrite publication currently requires hard-link support in the destination filesystem; some
external-drive formats and network shares do not support it. The host returns a publication/save failure
instead of weakening the no-overwrite guarantee. Split overwrite replaces files produced by this export
but leaves older stems with other names; the returned manifest lists only the new outputs. An abnormal
exit can leave a private `.lemon-control-*` staging directory beside the destination. These directories
are functional render/save intermediates, never diagnostic attachments, and are not automatically
included in an export report.

## Verification

The synthetic suite checks discovery/registration, schema limits, exact wire payloads, request-ID recovery,
partial failures, cancellation status, no mutation retry and private allowlisted lifecycle diagnostics. It
also starts this MCP server over stdio and talks to a synthetic JSON-RPC host. These tests verify the bridge;
they do not assert that every plugin renders correctly or that an output sounds good. Real GUI/plugin
integration must be checked in the matching host build.
