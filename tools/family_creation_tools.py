# -*- coding: utf-8 -*-
"""Family-authoring tools for the MCP server.

Exposes tools that create NEW loadable families (.rfa) from scratch in Revit,
including a metric parametric box. All dimensions are in MILLIMETRES.
"""

from mcp.server.fastmcp import Context
from .utils import format_response


def register_family_creation_tools(mcp, revit_get, revit_post):
    """Register family-authoring tools with the MCP server."""

    @mcp.tool()
    async def list_family_templates(ctx: Context = None) -> str:
        """
        List the Revit family templates (.rft) installed on this machine.

        Use this first if create_parametric_box reports it cannot find a
        template, then pass one of the returned paths as `template_path`.
        """
        response = await revit_get("/list_family_templates/", ctx)
        return format_response(response)

    @mcp.tool()
    async def create_parametric_box(
        family_name: str = "MCP_Parametric_Box",
        width: float = 600.0,
        depth: float = 400.0,
        height: float = 900.0,
        parametric: bool = True,
        load_into_project: bool = True,
        save_path: str = "",
        template_path: str = "",
        ctx: Context = None,
    ) -> str:
        """
        Author a NEW parametric box family (Generic Model) and optionally load
        it into the active Revit project. All dimensions are in MILLIMETRES.

        The box is built from a rectangular extrusion centred on the family
        origin. When `parametric` is true, Width/Depth/Height become family
        parameters; Height is driven directly by the extrusion so it always
        flexes, and Width/Depth are labeled via plan dimensions where possible
        (any in-plane labeling that fails is reported as a warning while the
        family stays valid and usable).

        Args:
            family_name: Name for the new family (and default .rfa filename).
            width: Box width in millimetres (X). Default 600.
            depth: Box depth in millimetres (Y). Default 400.
            height: Box height in millimetres (Z). Default 900.
            parametric: If true, add flexing Width/Depth/Height parameters.
            load_into_project: If true, load the saved family into the open project.
            save_path: Absolute .rfa path to save to. If empty, saves to %TEMP%.
            template_path: Explicit .rft template path. If empty, a metric
                Generic Model template is auto-located.

        Returns:
            A summary including where the .rfa was saved, which parameters were
            created, flex-test results, and any warnings worth reviewing.
        """
        payload = {
            "family_name": family_name,
            "width": width,
            "depth": depth,
            "height": height,
            "parametric": parametric,
            "load_into_project": load_into_project,
        }
        if save_path:
            payload["save_path"] = save_path
        if template_path:
            payload["template_path"] = template_path

        response = await revit_post("/create_parametric_box/", payload, ctx)
        return format_response(response)
