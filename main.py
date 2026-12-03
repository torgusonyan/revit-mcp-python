# -*- coding: utf-8 -*-
import httpx
from mcp.server.fastmcp import FastMCP, Image, Context
import base64
from typing import Optional, Dict, Any, Union

# Create a generic MCP server for interacting with Revit
mcp = FastMCP("Revit MCP Server")

# Configuration
REVIT_HOST = "localhost"
REVIT_PORT = 48884  # Default pyRevit Routes port
BASE_URL = f"http://{REVIT_HOST}:{REVIT_PORT}/revit_mcp"
# Seconds to wait for Revit. Creating, saving and loading a family takes a few
# seconds; the old 30 s limit was too tight once Revit was slightly busy.
REQUEST_TIMEOUT = 120.0


def _describe_error(e: Exception, timeout: float) -> str:
    """Turn an httpx exception into a message a person can act on.

    httpx timeout exceptions usually have an EMPTY message, so the old
    f"Error: {e}" produced the blank "Error: " that Claude reported.
    """
    if isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout)):
        return (
            f"Error: cannot reach Revit at {BASE_URL}. Make sure Revit is open "
            "with a project and the pyRevit Routes server is enabled."
        )
    if isinstance(e, httpx.TimeoutException):
        return (
            f"Error: Revit did not answer within {timeout:.0f} seconds. Revit is "
            "probably showing a dialog box (it can be hidden behind other "
            "windows) or is still busy. Switch to Revit, close any open dialog, "
            "then try again."
        )
    return f"Error: {type(e).__name__}: {e}"


async def revit_get(endpoint: str, ctx: Context = None, **kwargs) -> Union[Dict, str]:
    """Simple GET request to Revit API"""
    return await _revit_call("GET", endpoint, ctx=ctx, **kwargs)


async def revit_post(endpoint: str, data: Dict[str, Any], ctx: Context = None, **kwargs) -> Union[Dict, str]:
    """Simple POST request to Revit API"""
    return await _revit_call("POST", endpoint, data=data, ctx=ctx, **kwargs)


async def revit_image(endpoint: str, ctx: Context = None) -> Union[Image, str]:
    """GET request that returns an Image object"""
    try:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
            response = await client.get(f"{BASE_URL}{endpoint}")
            
            if response.status_code == 200:
                data = response.json()
                image_bytes = base64.b64decode(data["image_data"])
                return Image(data=image_bytes, format="png")
            else:
                return f"Error: {response.status_code} - {response.text}"
    except Exception as e:
        return _describe_error(e, REQUEST_TIMEOUT)


async def _revit_call(method: str, endpoint: str, data: Dict = None, ctx: Context = None, 
                     timeout: float = REQUEST_TIMEOUT, params: Dict = None) -> Union[Dict, str]:
    """Internal function handling all HTTP calls"""
    url = f"{BASE_URL}{endpoint}"
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            if method == "GET":
                response = await client.get(url, params=params)
            else:  # POST
                response = await client.post(url, json=data, headers={"Content-Type": "application/json"})
    except Exception as e:
        return _describe_error(e, timeout)

    if response.status_code != 200:
        return f"Error: {response.status_code} - {response.text}"
    try:
        return response.json()
    except ValueError:
        return f"Error: Revit sent a reply that is not JSON: {response.text[:500]}"


# Register all tools BEFORE the main block
from tools import register_tools
register_tools(mcp, revit_get, revit_post, revit_image)


if __name__ == "__main__":
    mcp.run(transport="stdio")