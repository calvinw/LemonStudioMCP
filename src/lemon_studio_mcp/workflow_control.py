"""Live DAW operations with explicit export identities and bounded status queries."""

from typing import Any, Annotated, Literal

from mcp.server.mcpserver import MCPServer
from pydantic import Field, StrictBool

from .client import LemonClient
from .control_common import EDIT, READ, UInt32, UInt64, absolute_file, invoke, reject

RequestID = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")]
SampleRate = Literal[44100, 48000, 88200, 96000, 192000]


def register_workflow_tools(mcp: MCPServer, client: LemonClient) -> None:
    @mcp.tool(annotations=READ)
    async def lemon_workflow_capabilities() -> dict[str, Any]:
        """Check live_export, export_cancel, plugin_editor, scoped_writes and save_project.

        rate_semantics=output_resample means the exported WAV rate may differ from the audio
        device rate; plugins still process at the device rate. A caller cannot grant write scope.
        Also returns stopped-only flags, process-scoped operation history and the conservative
        estimated_render_bytes_limit; this is a workload preflight, not a process-memory guarantee.
        """
        return await invoke(client, "workflow_capabilities")

    @mcp.tool(annotations=EDIT)
    async def lemon_export_start(
        request_id: RequestID,
        path: str,
        mode: Literal["song", "pattern"],
        pattern: UInt32 | None = None,
        range_ticks: tuple[UInt32, UInt32] | None = None,
        tail: Literal["cut", "ring", "wrap"] = "ring",
        depth: Literal[24, "float32"] = "float32",
        rate: SampleRate | None = None,
        split: StrictBool = False,
        split_master: StrictBool = True,
        insert_fx: StrictBool = True,
        master_fx: StrictBool = True,
        hq: StrictBool = True,
        overwrite: StrictBool = False,
    ) -> dict[str, Any]:
        """Export the current live GUI project, including its loaded plugin instances, to WAV.

        Requires stopped playback, no pending plugin edits, edit permission and an absolute
        .wav inside the host's trusted write root.
        After Kontakt state recall, sample loading may outlast applied status; validate a short
        audio render before the final export. Host acceptance does not imply sample readiness.
        pattern is required only in pattern mode and must be omitted in song mode.
        range_ticks is [start, end), in unsigned 32-bit project ticks. Use tail=cut for a strict
        range: ring/wrap may render later playlist material during the current host's tail window.
        rate changes OUTPUT resampling; plugins continue running at the audio-device rate.
        Keep request_id: identical payloads reuse its record; changed payloads conflict.
        Failed/cancelled records also keep their ID; an intentional retry needs a new request_id.
        With split=true and split_master=false, no master WAV is produced; inspect files.
        Returns operation, request_id, status and progress. Completed includes output files;
        failed publication may include partial=true and files that were already published.
        This call never waits for completion. Poll lemon_export_status, including by request_id
        after a lost start response. Never automatically repeat an uncertain mutation.
        """
        if (mode == "pattern") != (pattern is not None):
            reject()
        if range_ticks is not None and range_ticks[0] >= range_ticks[1]:
            reject()
        return await invoke(client, "export_start", mutation=True, request_id=request_id,
                            path=absolute_file(path, (".wav",)), mode=mode, pattern=pattern,
                            range=list(range_ticks) if range_ticks is not None else None,
                            tail=tail, depth=depth, rate=rate, split=split,
                            split_master=split_master, insert_fx=insert_fx,
                            master_fx=master_fx, hq=hq, overwrite=overwrite)

    @mcp.tool(annotations=READ)
    async def lemon_export_status(operation: UInt64 | None = None,
                                  request_id: RequestID | None = None) -> dict[str, Any]:
        """Read one live export's status/progress; provide exactly one operation or request_id.

        Use request_id to reconcile a lost start response. Completed returns files and seconds;
        failed returns a safe error_code and may include partial=true with published files.
        Running or cancelled does not mean output is complete. The host keeps 64 recent records.
        """
        if (operation is None) == (request_id is None):
            reject()
        return await invoke(client, "export_status", operation=operation, request_id=request_id)

    @mcp.tool(annotations=EDIT)
    async def lemon_export_cancel(operation: UInt64) -> dict[str, Any]:
        """Request cancellation of a live export and return its current record.

        Cancelling an already completed job is a no-op. Inspect the returned status or query
        status again; the request alone is not evidence that cancellation has finished.
        """
        return await invoke(client, "export_cancel", mutation=True, operation=operation)

    @mcp.tool(annotations=EDIT)
    async def lemon_save_project(path: str, overwrite: StrictBool = False) -> dict[str, Any]:
        """Save the open project directly to an absolute .lemon or .flp path, without a dialog.

        Requires stopped playback, settled plugin edits, edit permission and the host's trusted
        write root. Existing files are refused
        unless overwrite is explicit. Returns status=saved and saved path only after the save.
        """
        return await invoke(client, "save_project", mutation=True,
                            path=absolute_file(path, (".lemon", ".flp")), overwrite=overwrite)

    @mcp.tool(annotations=EDIT)
    async def lemon_plugin_editor(owner: UInt32, open: StrictBool) -> dict[str, Any]:
        """Open or close the exact channel/effect-slot plugin editor in the GUI.

        Returns owner and open. This selects the host editor only; it does not click or script
        Kontakt's internal controls. Check workflow capabilities if the host has no editor support.
        """
        return await invoke(client, "plugin_editor", mutation=True, owner=owner, open=open)
