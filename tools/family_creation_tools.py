# -*- coding: utf-8 -*-
"""Family-authoring tools for the MCP server.

Exposes tools that create NEW loadable families (.rfa) from scratch in Revit,
including a metric parametric box. All dimensions are in MILLIMETRES.
"""

import json

from mcp.server.fastmcp import Context


def _as_text(response):
    """Return the full JSON reply so the client sees every field.

    The shared format_response() helper only shows message/result/data, which
    hid the template list, the flex results and the warnings.
    """
    if isinstance(response, dict):
        return json.dumps(response, indent=2, ensure_ascii=False)
    return str(response)


def register_family_creation_tools(mcp, revit_get, revit_post):
    """Register family-authoring tools with the MCP server."""

    @mcp.tool()
    async def list_family_templates(ctx: Context = None) -> str:
        """
        List the Revit family templates (.rft) on this machine and show which
        one create_parametric_box will use ("selected_template").
        """
        response = await revit_get("/list_family_templates/", ctx)
        return _as_text(response)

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
        Create a NEW box family (Generic Model), save it as .rfa and load it
        into the open Revit project. All dimensions are in MILLIMETRES.

        The origin is the centre of the box's bottom face. With parametric=true
        the family gets Width, Depth and Height type parameters. Each one is
        flex-tested (set to 125 %, measured, restored); the reply's
        "parametric" field says which ones really drive the geometry and
        whether the box stays centred. A failed parametric step is rolled back
        on its own, so the box is still created, saved and loaded.

        Args:
            family_name: Family name and .rfa file name.
            width: Box width in millimetres (X). Default 600.
            depth: Box depth in millimetres (Y). Default 400.
            height: Box height in millimetres (Z). Default 900.
            parametric: Add Width/Depth/Height parameters.
            load_into_project: Load the saved family into the open project.
            save_path: Absolute .rfa path. Empty = %TEMP%\\<family_name>.rfa.
            template_path: Absolute .rft path. Empty = Metric Generic Model.rft
                (matched by exact file name).

        Returns:
            JSON with "summary", "parametric", "saved_to",
            "loaded_into_project", per-step "stages" and any "warnings".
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
        return _as_text(response)
