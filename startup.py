# -*- coding: UTF-8 -*-
"""
Revit MCP Extension Startup
Registers all MCP routes and initializes the API
"""

import os
import sys

# Ensure this extension's own folder is on sys.path so that the local
# `revit_mcp` package can be imported regardless of how pyRevit loads this
# startup script. Without this, imports like `from revit_mcp.status import ...`
# raise "No module named revit_mcp.status" and NO routes get registered,
# which surfaces downstream as "Route does not exist: GET revit_mcp/status/".
_EXT_DIR = os.path.dirname(os.path.abspath(__file__))
_PKG_DIR = os.path.join(_EXT_DIR, "revit_mcp")
# Extension root → lets `from revit_mcp.x import ...` and `from .utils import ...` work.
# revit_mcp folder → lets the bare `from utils import ...` style (used by several
# modules) resolve. Both are needed because the modules mix import styles.
for _p in (_EXT_DIR, _PKG_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from pyrevit import routes
import logging

logger = logging.getLogger(__name__)

# Initialize the main API
api = routes.API("revit_mcp")


def register_routes():
    """Register all MCP route modules"""
    try:
        # Import and register status routes
        from revit_mcp.status import register_status_routes

        register_status_routes(api)

        from revit_mcp.model_info import register_model_info_routes

        register_model_info_routes(api)

        from revit_mcp.views import register_views_routes

        register_views_routes(api)

        from revit_mcp.placement import register_placement_routes

        register_placement_routes(api)

        from revit_mcp.colors import register_color_routes

        register_color_routes(api)

        from revit_mcp.code_execution import register_code_execution_routes

        register_code_execution_routes(api)

        from revit_mcp.family_creation import register_family_creation_routes

        register_family_creation_routes(api)

        logger.info("All MCP routes registered successfully")

    except Exception as e:
        logger.error("Failed to register MCP routes: %s", str(e))
        raise


# Register all routes when the extension loads
register_routes()
