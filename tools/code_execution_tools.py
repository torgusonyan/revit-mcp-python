# -*- coding: utf-8 -*-
"""Code execution tools for the MCP server."""

from mcp.server.fastmcp import Context
from .utils import format_response


def register_code_execution_tools(mcp, revit_get, revit_post, revit_image=None):
    """Register code execution tools with the MCP server."""
    # Note: revit_get and revit_image are unused but kept for interface consistency
    _ = revit_get, revit_image  # Acknowledge unused parameters

    @mcp.tool()
    async def execute_revit_code(
        code: str,
        description: str = "Code execution",
        use_transaction: bool = True,
        ctx: Context = None,
    ) -> str:
        """
        Run IronPython 2.7 code inside Revit. Use this to read or change ANY
        element: parameters, walls, floors, views, sheets, families, and so on.

        Available names: doc (active document), app (Revit Application),
        DB (Autodesk.Revit.DB), revit (pyRevit module). Only what the code
        prints is returned, so print every result you need.
        IronPython 2.7 rules: no f-strings; use "{}".format(...).
        Lengths in the Revit API are in feet (mm / 304.8).

        Transactions:
        - use_transaction=True (default): the code already runs inside one
          transaction on doc. Do NOT create your own Transaction.
        - use_transaction=False: no transaction is opened. The code must open
          its own. Required for doc.EditFamily, family.LoadFamily and
          app.NewFamilyDocument.

        Revit warnings are dismissed automatically and listed in the result.
        If Revit reports an error, all changes from the call are rolled back.
        Every committed change can be undone in Revit with Ctrl+Z.

        Args:
            code: The IronPython code to execute.
            description: Short description; also used as the undo entry name.
            use_transaction: See "Transactions" above.

        Example:
            walls = DB.FilteredElementCollector(doc).OfCategory(
                DB.BuiltInCategory.OST_Walls).WhereElementIsNotElementType().ToElements()
            for w in walls:
                p = w.LookupParameter("Comments")
                if p and not p.IsReadOnly:
                    p.Set("checked by MCP")
            print("Updated {} walls".format(len(walls)))
        """
        try:
            payload = {
                "code": code,
                "description": description,
                "use_transaction": use_transaction,
            }

            if ctx:
                ctx.info("Executing code: {}".format(description))

            response = await revit_post("/execute_code/", payload, ctx)
            return format_response(response)

        except (ConnectionError, ValueError, RuntimeError) as e:
            error_msg = "Error during code execution: {}".format(str(e))
            if ctx:
                ctx.error(error_msg)
            return error_msg
