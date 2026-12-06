"""Bounded, identity-aware plugin control. Kontakt uses its exposed host parameters.

Opaque state files are private functional presets, not diagnostic attachments.
No Kontakt scripting/editor API is implied by this VST3 host interface.
"""

from typing import Any, Annotated

from mcp.server.mcpserver import MCPServer
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from .client import LemonClient
from .control_common import EDIT, READ, PluginUID, UInt32, UInt64, absolute_file, invoke, reject

ParameterIDs = Annotated[list[UInt32], Field(min_length=1, max_length=128)]
PageLimit = Annotated[int, Field(strict=True, ge=1, le=128)]
Query = Annotated[str, Field(max_length=200)]
OperationID = Annotated[str, Field(pattern=r"^[0-9a-f]{16}$")]


class ParameterChange(BaseModel):
    """A plugin's real parameter ID and normalized value, not its list index."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    id: UInt32 = Field(description="Parameter ID returned by lemon_plugin_params.")
    value: Annotated[float, Field(strict=True, ge=0, le=1, allow_inf_nan=False)] = Field(
        description="Normalized host value in [0, 1]; read the display text after applying.")


def register_plugin_tools(mcp: MCPServer, client: LemonClient) -> None:
    @mcp.tool(annotations=READ)
    async def lemon_plugin_capabilities(owner: UInt32) -> dict[str, Any]:
        """Inspect an instrument channel or effect-slot plugin before controlling it.

        Returns plugin_uid, instance, parameter_count, params_max_limit, value_source, stopped_only,
        state_format/state_max_bytes and lua_bridge. Keep the identity for guarded edits.
        Kontakt library internals that are not exposed as host parameters remain unavailable.
        """
        return await invoke(client, "plugin_capabilities", owner=owner)

    @mcp.tool(annotations=READ)
    async def lemon_plugin_params(
        owner: UInt32,
        ids: ParameterIDs | None = None,
        offset: UInt32 | None = None,
        limit: PageLimit | None = None,
        query: Query | None = None,
        named_only: StrictBool | None = None,
        refresh: StrictBool | None = None,
        plugin_uid: PluginUID | None = None,
        instance: UInt64 | None = None,
    ) -> dict[str, Any]:
        """Read a bounded page or exact IDs of observed plugin controller parameters.

        Playback/export must be stopped. Default page size is 64 (maximum 128).
        ids cannot be combined with offset, limit, query, named_only or refresh=true; IDs must be unique.
        offset and next_offset are raw plugin parameter indices, not filtered-result counts.
        Continue with next_offset until null, keeping the same filters and identity guards.
        Read bounded pages first to discover the IDs needed for exact-ID reads and edits.
        refresh=true clears the internal ID lookup after external metadata changes; subsequent
        pages repopulate it. Exact-ID lookup never scans all metadata: PARAM_INDEX_NOT_CACHED
        requires page discovery again. Values and returned metadata are always read afresh.
        Returns params (including normalized values and display text), total, offset,
        next_offset, plugin_uid, instance, value_source=controller and metadata_cached=false.
        A controller value is an observation, not verification of the rendered sound.
        """
        if ids is not None:
            if (len(set(ids)) != len(ids) or refresh is True
                    or any(v is not None for v in (offset, limit, query, named_only))):
                reject()
        else:
            offset = 0 if offset is None else offset
            limit = 64 if limit is None else limit
        # Older hosts have an unbounded params method and silently ignore pagination/guards.
        # Check support BEFORE calling it, and pin the observed instance between these two reads.
        capability = await invoke(client, "plugin_capabilities", owner=owner,
                                  plugin_uid=plugin_uid, instance=instance)
        maximum = capability.get("params_max_limit")
        if (type(maximum) is not int or not 1 <= maximum <= 128
                or capability.get("value_source") != "controller"
                or not isinstance(capability.get("plugin_uid"), str)
                or type(capability.get("instance")) is not int):
            reject("CAPABILITY_UNAVAILABLE")
        plugin_uid = capability["plugin_uid"] if plugin_uid is None else plugin_uid
        instance = capability["instance"] if instance is None else instance
        return await invoke(client, "params", owner=owner, ids=ids, offset=offset,
                            limit=limit, query=query, named_only=named_only, refresh=refresh,
                            plugin_uid=plugin_uid, instance=instance)

    @mcp.tool(annotations=EDIT)
    async def lemon_plugin_params_set(
        owner: UInt32,
        plugin_uid: PluginUID,
        instance: UInt64,
        changes: Annotated[list[ParameterChange], Field(min_length=1, max_length=128)],
    ) -> dict[str, Any]:
        """Queue one guarded plugin-parameter edit while playback/export is stopped.

        Obtain plugin_uid/instance from capabilities or params immediately before editing.
        Discover IDs through bounded parameter pages first; all must be unique, writable and
        current. PARAM_INDEX_NOT_CACHED requires page discovery again, without an automatic
        edit retry. Values are normalized 0..1.
        Returns status=queued, operation, identity, requested values and pending readback.
        Query lemon_plugin_operation_status; after applied, read these exact IDs with
        lemon_plugin_params. Applied means host acceptance, not an audio-quality verdict.
        A plugin can reject a setter after earlier setters succeeded: failed operations expose
        applied_count. Inspect readback or use undo; do not assume an atomic plugin rollback.
        A lost response is not retried automatically; inspect current state before another edit.
        """
        if len({change.id for change in changes}) != len(changes):
            reject()
        return await invoke(client, "plugin_params_set", mutation=True, owner=owner,
                            plugin_uid=plugin_uid, instance=instance,
                            changes=[change.model_dump() for change in changes])

    @mcp.tool(annotations=READ)
    async def lemon_plugin_operation_status(operation: OperationID) -> dict[str, Any]:
        """Read a queued parameter/state operation using its 16-character lowercase hex ID.

        Returns queued/applied/failed, applied_count, safe error_code and identity.
        Only the latest operation per owner is retained, up to 64 owners.

        Applied reports the host processed the operation. Read controller parameters separately
        and audition/export to assess sound. Do not equate applied with a verified audible result.
        """
        return await invoke(client, "plugin_operation_status", operation=operation)

    @mcp.tool(annotations=EDIT)
    async def lemon_plugin_state_save(
        owner: UInt32, path: str, plugin_uid: PluginUID, instance: UInt64,
        overwrite: StrictBool = False,
    ) -> dict[str, Any]:
        """Save opaque plugin state to a private absolute .lemonstate preset file.

        Requires stopped playback/export, edit permission and the host's trusted write root.
        Supply plugin_uid/instance from a fresh capability read to reject stale targets.
        Maximum state payload is 16 MiB. Returns identity, saved path and bytes.
        Does not create a Kontakt .nki/.nksn file or export licensed samples.
        Do not attach state files to diagnostics, tests or source-control reviews.
        """
        return await invoke(client, "plugin_state_save", mutation=True, owner=owner,
                            path=absolute_file(path, (".lemonstate",)), overwrite=overwrite,
                            plugin_uid=plugin_uid, instance=instance)

    @mcp.tool(annotations=EDIT)
    async def lemon_plugin_state_load(
        owner: UInt32, path: str, plugin_uid: PluginUID, instance: UInt64,
    ) -> dict[str, Any]:
        """Queue restoration of a compatible absolute .lemonstate file as an undoable edit.

        Requires stopped playback/export and edit permission. Supply identity guards from a
        fresh capability read. Returns status=queued and operation; query operation status
        before reading parameters. The response does not claim the sound has been verified.
        Applied means the native plugin accepted its state; Kontakt may still be loading samples.
        Allow loading to settle and validate a short audio render before the final export.
        """
        return await invoke(client, "plugin_state_load", mutation=True, owner=owner,
                            path=absolute_file(path, (".lemonstate",)),
                            plugin_uid=plugin_uid, instance=instance)
