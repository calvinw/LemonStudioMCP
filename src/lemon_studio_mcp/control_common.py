"""Small shared boundary for the optional plugin and live-workflow RPCs.

Request/response content is functional data returned to the caller, never diagnostics.
Only known fixed error codes and fixed local lifecycle events cross the diagnostic boundary.
"""

from functools import partial
from pathlib import PurePath
from typing import Annotated, Any

import anyio
from mcp.types import ToolAnnotations
from pydantic import Field

from .client import LemonClient, LemonError
from .safe_diagnostics import record

UInt32 = Annotated[int, Field(strict=True, ge=0, le=2**32 - 1)]
UInt64 = Annotated[int, Field(strict=True, ge=0, le=2**64 - 1)]
PluginUID = Annotated[str, Field(min_length=1, max_length=512)]
READ = ToolAnnotations(read_only_hint=True, destructive_hint=False,
                       idempotent_hint=True, open_world_hint=False)
EDIT = ToolAnnotations(read_only_hint=False, destructive_hint=True,
                       idempotent_hint=False, open_world_hint=False)

# Exact tokens only; never include the remainder of a host/library message.
ERROR_HELP = {
    "CAPABILITY_UNAVAILABLE": "Use a host with the requested plugin or workflow control extensions.",
    "BAD_PARAMS": "Check the tool schema and use current IDs from the host.",
    "PLUGIN_BUSY_PLAYBACK": "Stop playback and wait for any export to finish before querying the plugin.",
    "PLUGIN_BUSY": "Wait until the plugin is idle, then read its status before sending another edit.",
    "PLUGIN_NOT_FOUND": "Refresh the project and select an existing plugin owner.",
    "PLUGIN_IDENTITY_MISMATCH": "Read plugin capabilities again before editing the replacement instance.",
    "EXPORT_BUSY": "Wait for the current export to finish before changing playback or selection.",
    "EXPORT_NOT_FOUND": "The host has no matching export record; inspect outputs before retrying.",
    "REQUEST_ID_CONFLICT": "Use the original payload for this request ID, or a new ID for a new export.",
    "OPERATION_RESULT_UNKNOWN": "Do not automatically repeat this edit; query operation status or inspect current state.",
    "LEMON_NOT_CONNECTED": "Start Lemon Studio with its control socket enabled.",
    "LEMON_CONNECTION_LOST": "Reconnect to Lemon Studio before querying state.",
    "CONTROL_NOT_ALLOWED": "This connection needs the host's local edit permission.",
    "INVALID_WORKFLOW_REQUEST": "The host rejected the request shape; check the tool schema.",
    "INVALID_TRANSPORT_REQUEST": "The host rejected the transport request shape; check the tool schema.",
    "INVALID_TRANSPORT_PARAMETER": "Check transport fields and current pattern/channel IDs.",
    "PLAYLIST_EMPTY": "Place patterns in the playlist before starting song playback.",
    "INVALID_WORKFLOW_PARAMETER": "Check the workflow input schema and current project IDs.",
    "CONTROL_BUSY": "Wait for the current host operation and query its status before another edit.",
    "EXPORT_NOTHING_TO_RENDER": "Select a nonempty song or pattern and a valid tick range.",
    "EXPORT_SIZE_LIMIT": "Choose a shorter or earlier range, or set split=false; the estimated render workload exceeds the host budget.",
    "EXPORT_STAGE_FAILED": "The host could not stage the export; inspect current state and available storage.",
    "EXPORT_FAILED": "The export failed; inspect its status before starting another export.",
    "EXPORT_CANCELLED": "The export was cancelled; its output is not a completed render.",
    "EXPORT_PUBLISH_FAILED": "Check export status for any partially published files before retrying.",
    "SAVE_FAILED": "The host could not save; inspect destination access and available storage.",
    "PLUGIN_EDITOR_UNAVAILABLE": "This host build does not offer plugin editor control.",
    "PLUGIN_EDITOR_FAILED": "The host could not open the editor; inspect plugin availability.",
    "CONTROL_WRITE_ROOT_INVALID": "Start the host with an existing trusted output directory.",
    "PLUGIN_INSTANCE_MISMATCH": "Read fresh capabilities; the owner now refers to a different instance.",
    "PLUGIN_TARGET_INVALID": "Select a currently loaded instrument channel or effect slot.",
    "PLUGIN_OPERATION_PENDING": "Query the existing operation before sending another edit to this owner.",
    "PLUGIN_OPERATION_LIMIT": "Wait for pending plugin operations to finish before another edit.",
    "PLUGIN_OPERATION_UNKNOWN": "Only the latest operation per owner is retained; inspect current state.",
    "PLUGIN_EDIT_FAILED": "Inspect operation status and controller values before deciding how to recover.",
    "PARAM_REQUEST_INVALID": "Use unique IDs or a bounded page; do not combine both modes.",
    "PARAM_NOT_AVAILABLE": "Read the current parameter list; hidden or missing IDs cannot be edited.",
    "PARAM_INDEX_NOT_CACHED": "Read bounded parameter pages to discover the current IDs before exact-ID reads or edits; repeat discovery after metadata changes.",
    "PARAM_READ_ONLY": "This parameter is read-only; choose a writable parameter from the current list.",
    "PARAM_VALUE_INVALID": "Use a finite normalized value from zero to one.",
    "PARAM_COUNT_LIMIT": "This plugin exceeds the host's parameter-count safety limit.",
    "PARAM_METADATA_INVALID": "The plugin returned unusable metadata; do not infer parameter IDs.",
    "PARAM_REJECTED": "The plugin rejected a value; inspect applied_count and controller readback before another edit.",
    "PLUGIN_BATCH_ABORTED": "The remaining setters were skipped after a failure; inspect the operation and current values.",
    "STATE_NOT_READY": "The queued state was not ready; inspect the operation before another recall.",
    "STATE_CAPTURE_FAILED": "The plugin could not capture its state; keep the existing project and preset.",
    "STATE_EXTENSION_REQUIRED": "Use an absolute file ending in .lemonstate.",
    "STATE_IDENTITY_MISMATCH": "The preset belongs to a different plugin; select a compatible instance.",
    "STATE_IDENTITY_INVALID": "The preset identity is invalid; capture a new state from the correct plugin.",
    "STATE_FORMAT_INVALID": "This is not a supported intact .lemonstate file.",
    "STATE_CORRUPT": "The preset checksum failed; use an intact state file.",
    "STATE_SIZE_INVALID": "State must be nonempty and no larger than the host's 16 MiB limit.",
    "STATE_READ_FAILED": "The host could not read this preset; check local file access.",
    "STATE_WRITE_FAILED": "The host could not save this preset; check output access and free space.",
    "STATE_REJECTED": "The plugin rejected the preset; the host reports rollback acceptance. Inspect current state and sound.",
    "STATE_RESTORE_FAILED": "The plugin rejected the preset and rollback failed; inspect or reload the saved project.",
    "WRITE_ROOT_REQUIRED": "Start the host with a trusted --control-write-root directory.",
    "WRITE_ROOT_INVALID": "Choose an existing directory as the host's trusted write root.",
    "WRITE_OUTSIDE_ROOT": "Choose an output inside the host's trusted write root.",
    "WRITE_PATH_ABSOLUTE_REQUIRED": "Use an absolute output path inside the trusted write root.",
    "WRITE_PATH_INVALID": "Choose a valid output filename inside the trusted write root.",
    "WRITE_PARENT_INVALID": "Create the output directory before requesting this operation.",
    "WRITE_TARGET_EXISTS": "Choose a new output filename, or explicitly allow overwriting.",
    "WRITE_TARGET_INVALID": "Choose a regular output file, not a directory or symlink.",
}


def reject(code: str = "BAD_PARAMS") -> None:
    """Reject locally without recording the rejected value."""
    record("CONTROL_INPUT_REJECTED")
    raise LemonError(f"{code}: {ERROR_HELP.get(code, 'Check the tool input schema.')}")


def absolute_file(path: str, suffixes: tuple[str, ...]) -> str:
    """Check shape only; the host enforces permissions, symlinks and trusted roots."""
    value = PurePath(path)
    if "\x00" in path or not value.is_absolute() or value.suffix not in suffixes:
        reject()
    return path


async def invoke(client: LemonClient, method: str, *, mutation: bool = False,
                 **params: Any) -> dict[str, Any]:
    """One RPC attempt at this layer; client retries only explicitly read-only calls."""
    record("CONTROL_REQUESTED" if mutation else "CONTROL_READ")
    try:
        result = await anyio.to_thread.run_sync(partial(client.call, method, **params))
    except LemonError as error:
        token = str(error).partition(":")[0]
        if token not in ERROR_HELP:
            token = ("CAPABILITY_UNAVAILABLE" if error.code == -32601 else
                     "CONTROL_NOT_ALLOWED" if error.code == -32001 else "CONTROL_REQUEST_FAILED")
        record("CONTROL_UNKNOWN" if token == "OPERATION_RESULT_UNKNOWN" else "CONTROL_FAILED")
        help_text = ERROR_HELP.get(token, "Check host capabilities and current state; do not blindly repeat edits.")
        raise LemonError(f"{token}: {help_text}", error.code) from None
    except (OSError, ValueError, TypeError):
        # Defensive boundary for client/decoder failures; never retain exception payloads.
        record("CONTROL_UNKNOWN" if mutation else "CONTROL_FAILED")
        token = "OPERATION_RESULT_UNKNOWN" if mutation else "CONTROL_RESPONSE_INVALID"
        raise LemonError(token) from None
    if not isinstance(result, dict):
        record("CONTROL_UNKNOWN" if mutation else "CONTROL_FAILED")
        raise LemonError("OPERATION_RESULT_UNKNOWN" if mutation else "CONTROL_RESPONSE_INVALID")
    record("CONTROL_ACCEPTED" if mutation else "CONTROL_OBSERVED")
    return result
