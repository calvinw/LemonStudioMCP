# Plugin and Kontakt control

These tools require a Lemon host implementing `plugin_capabilities`, bounded `params`,
`plugin_params_set`, `plugin_operation_status`, `plugin_state_save` and `plugin_state_load`.
The MCP wrapper does not add capabilities to an older host. Discovery fails with
`CAPABILITY_UNAVAILABLE` when that host API is missing; legacy tools remain registered.
`lemon_plugin_params` checks bounded-read capability before sending `params`, so it never
falls back to an older host's unbounded enumeration. Each read pins the observed plugin identity.

## Supported surface

| Action | Tool | Evidence and boundary |
|---|---|---|
| Identify the current instrument or effect instance | `lemon_plugin_capabilities` | Current owner, plugin UID and instance token; no persisted owner assumptions |
| Inspect host-exposed controls | `lemon_plugin_params` | Bounded raw-index pages or up to 128 previously discovered exact IDs; controller values and display text |
| Set host-exposed controls | `lemon_plugin_params_set` | Identity checked before enqueueing and again by the host when consuming the edit |
| Check a queued edit | `lemon_plugin_operation_status` | `queued`, `applied` or `failed`, with `applied_count`; never an audio-quality verdict |
| Capture a complete plugin preset | `lemon_plugin_state_save` | Private opaque `.lemonstate`, maximum 16 MiB payload, plugin identity and integrity envelope |
| Recall a captured preset | `lemon_plugin_state_load` | Guarded, undoable queued state recall; status must be checked |
| Open or close the specified owner's plugin editor | `lemon_plugin_editor` | Host window targeting; see [workflow control](WORKFLOW_CONTROL.md) |
| Load an arbitrary Kontakt library or choose an uncaptured internal snapshot | Unavailable unless exposed as a host parameter | No supported Lua bridge was demonstrated in the installed Kontakt 8 Player |
| Change protected KSP internals, hidden kit choices, mic routing or tuning | Only if the library exposes the control as a host parameter | Do not infer an API from a visible Kontakt widget or guess normalized values |
| Export Kontakt `.nki` / `.nksn` or licensed samples | Unavailable | `.lemonstate` is a host-state container, not a Kontakt file-format implementation |

This is **not full arbitrary Kontakt UI control**. A captured state can recall choices previously made
inside the library, but it does not make each hidden choice independently addressable. The host reports
`lua_bridge: false`. Full snapshots may also contain plugin-specific paths or library references: keep them
private and outside version control, diagnostics and review attachments.

## Safe edit sequence

1. Stop playback and wait for any export or project load to finish.
2. Read the project to obtain the channel/effect-slot owner, then call `lemon_plugin_capabilities`.
3. Read a bounded page with `lemon_plugin_params(owner=..., query=..., named_only=true)`.
   The default raw-index page is 64 entries; maximum 128. Filtering may produce an empty page while
   `next_offset` is non-null. Continue with that exact cursor and the same filters/identity.
   Pages populate the host's internal ID-to-index lookup for subsequent exact-ID reads and edits.
   `refresh=true` clears that lookup after external metadata changes; it cannot be combined with
   exact `ids`. Read bounded pages again to
   repopulate it. Uncached or stale exact IDs return `PARAM_INDEX_NOT_CACHED` without scanning the
   plugin's full metadata. Discover the relevant IDs again before deciding to repeat a read or edit.
   Values and returned metadata are fresh controller queries.
4. Use the returned **parameter ID**, not its list position, and the current `plugin_uid` and `instance`.
   Queue up to 128 unique writable parameter changes. Values are finite normalized numbers in `[0, 1]`.
5. Query the returned 16-character lowercase hexadecimal operation ID. Only the latest operation per
   owner is retained, with a maximum of 64 owners. A later edit can replace its previous status record.
6. After `applied`, read the exact parameter IDs again with identity guards. These are **observed controller
   values**, which may quantize or differ from the requested values. Audition or export to assess the sound.

Host parameter setters may reject a change after earlier setters succeeded. `failed` plus `applied_count`
is deliberately not reported as an atomic rollback. Inspect current values or use undo. If a state load is
rejected, the host attempts restoration of its captured previous state; a rollback failure is distinct.

Reads, capture and edits are stopped-only. `PLUGIN_BUSY_PLAYBACK` is a reason to stop/wait, not to hammer
the plugin with retries. A lost mutation response produces `OPERATION_RESULT_UNKNOWN`. The wrapper never
automatically repeats it; inspect current state before deciding what to do next.

State capture requires a trusted output directory configured in the **host startup** with
`--control-write-root`. A tool argument cannot grant that permission. Both state tools require fresh identity
guards in MCP. Save is synchronous; load is queued.

An `applied` state load means the native plugin accepted the state, not that Kontakt finished loading its
samples. In live validation, an immediate render omitted a still-silent drum stem; a later bounded render
contained it. Allow loading to settle and validate a short audio render before the final export. The bridge
does not expose a universal Kontakt sample-ready signal, and controller readback alone cannot prove readiness.

## Library profiles

Profiles below are observations from the installed libraries, not immutable plugin contracts. A library
update, remap or replacement instance can change the result. Discover capabilities and read back each session.

### GGD Invasion 1.3, Kontakt 8 Player

The factory **Invasion** mapping was inspected directly in Settings → Mappings → Load Preset on 2026-12-05.
Use numeric MIDI keys. Kontakt displayed C3 for MIDI 60; another DAW can label the same key differently.
Secondary assignments were unassigned in that inspected preset. The table records triggers only, not verified
host-automation IDs for kit selection, tuning or mixer controls.

| Articulation | MIDI key |
|---|---:|
| Kick right / left / auto double kick | 24 / 23 / 22 |
| Snare hit / flam / ruff / wires off / sidestick | 26 / 27 / 28 / 29 / 30 |
| Rack toms 1 / 2 / 3 | 33 / 34 / 35 |
| Floor toms 1 / 2 / 3 | 36 / 37 / 38 |
| Hat tip tight / edge tight / tip closed / edge closed | 41 / 42 / 43 / 44 |
| Hat open 1 / 2 / 3 / pedal | 45 / 46 / 47 / 48 |
| Hat CC articulation note trigger | 17 |
| Main crash left hit / choke, right hit / choke | 52 / 53, 54 / 55 |
| Wide crash left hit / choke, right hit / choke | 56 / 57, 58 / 59 |
| Ride bell / bow / edge | 61 / 62 / 63 |
| China left hit / choke, right hit / choke | 65 / 66, 67 / 68 |
| X-hat closed / open | 70 / 71 |
| Splash left hit / choke, center hit / choke | 73 / 74, 75 / 76 |
| Stack hit / bell left / bell right | 78 / 79 / 80 |

A single-foot kick part uses 24; do not alternate 23/24 or enable auto double kick without intent.
Normal snare is 26; 29 is wires off and 28 is a ruff. Hat tip closed is 43; 52 is a crash.
The hat CC articulation row is a **note trigger**, not evidence that openness uses controller CC17.
No Yamaha/Ludwig kit choice or tuning parameter is asserted by this profile.

### GGD Nolly Bass, Kontakt 8 Player

Previously observed exposed controls were Master, Sub, Tone, Alt-Picking, Fretting Logic, Humanize,
Mutes, Bass Sound, Vel Response, MIDI Transpose, Pitch Coarse and Tune. Discover their current IDs and
display text through `lemon_plugin_params`; the wrapper intentionally contains no hard-coded IDs or
normalized-value recipe for a desired tone. A displayed string such as a tuning or picking mode cannot
be safely derived from an unverified normalized number.

The bass instrument, its downstream distortion effect, and the mixer track are different owners. Target
each explicitly. Note-off timing and overlapping MIDI notes are host/arrangement concerns, not a reason
to change a Kontakt control blindly. Whole-state presets capture the selected library state for recall.

## Diagnostics and tests

The shared RPC boundary emits fixed lifecycle codes only. It does not persist owner IDs, parameter names,
values, request IDs, preset paths, plugin state, user audio, or exception payloads. Functional responses go
to the requesting MCP client and are not diagnostic attachments. The bounded local diagnostics use the
private writer; there is no automatic upload. Power loss, SIGKILL and OS crash reports are outside
the coverage of these runtime events.

Synthetic tests exercise schema bounds, raw-index pagination, identity propagation, queued-versus-observed
responses, no mutation retry, safe failure codes and a real MCP stdio/socket round trip. They do not stand in
for a real-plugin sound-quality test. No licensed states, libraries, project files or audio are test fixtures.

The writer follows the host's `OPENSTUDIO_USER_DIR`, or the platform's per-user settings directory,
with `LEMON_DIAGNOSTICS_DIR` as an absolute override. At the default location it never creates the app's user
folder: Lemon Studio moves old settings there only while that folder is missing, so logging starts once the app
has created it. It keeps at most two 256 KiB event files
(plus one bounded event per file), using a private directory and regular, single-link files. It never
changes permissions on an existing directory or follows a log symlink. A non-private destination is
refused. Filesystem logging is disabled when secure Unix no-follow, directory-relative opens are not
available, including Windows; MCP operations still work. Windows persistent event capture is not
implemented. Unix core dumps are disabled where the operating system permits it; OS crash reporters
remain outside this boundary. Legacy diagnostic files from earlier versions are not migrated or
removed automatically.

Installing diagnostic hooks happens at server startup, not at module import. Hooks replace raw exception
printing and application launch/render subprocess output is discarded instead of being persisted. The
launcher no longer returns a log path. `render_project` returns `completed` on success and fixed failure
codes rather than raw process output. `lemon_status` reports `TRANSPORT_UNAVAILABLE` when that method is
missing; this does not prove the host is headless. Mutations are never automatically replayed after a lost
connection, including a stale connection after a host restart; inspect state before deciding to retry.
