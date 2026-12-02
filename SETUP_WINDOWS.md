# Windows Setup — Revit 2026 + pyRevit + Claude Desktop (metric)

This guide wires up: **Claude Desktop → MCP server (via `uv`) → pyRevit Routes → Revit 2026**,
so Claude can read your model, place families, and **author new parametric family (`.rfa`) files**.

It is written for a machine where the Windows user folder is `C:\Users\User`.
If your username differs, substitute your own path everywhere you see `C:\Users\User`.

---

## 0. Prerequisites (you already have these)

- [x] Revit 2026 installed and licensed
- [x] pyRevit 7.0.1 installed
- [x] `uv` installed (verify in a **fresh** PowerShell: `uv --version`)
- [x] Claude Desktop installed (free plan is fine to start)

---

## 1. Get this repo onto your PC

In PowerShell:

```powershell
cd $HOME\Documents
git clone https://github.com/torgusonyan/revit-mcp-python.git
cd revit-mcp-python
```

You now have the project at: `C:\Users\User\Documents\revit-mcp-python`

---

## 2. Install the pyRevit extension (the Revit side)

pyRevit loads an extension from a folder whose name ends in `.extension`. This repo
*is* that extension's contents, so we register its folder as a **custom extension**.

1. Open **Revit 2026** and open (or start) a project document.
2. Go to the **pyRevit** tab → **Settings**.
3. Under **Custom Extension Directories**, click **Add Folder** and select the folder
   that *contains* this repo — i.e. `C:\Users\User\Documents` — **not** the repo folder
   itself. (pyRevit scans a directory for `*.extension` folders.)
   - Because this repo folder is named `revit-mcp-python` (no `.extension` suffix),
     do **one** of these so pyRevit recognizes it:
     - **Option A (simplest):** rename the folder to `revit-mcp-python.extension`, then
       add `C:\Users\User\Documents` as the custom extension directory.
     - **Option B:** add the repo folder directly if your pyRevit version accepts a
       direct extension path.
4. Click **Save Settings**, then **Reload** pyRevit (pyRevit tab → Reload). Restart
   Revit if the extension doesn't appear.

### Activate the Routes server

1. pyRevit tab → **Settings** → **Routes**.
2. Enable **Routes Server**.
3. Save and reload. pyRevit now listens on `http://localhost:48884/`.

---

## 3. Prove the Revit side works (before touching Claude)

With Revit open and a document loaded, open this URL in your browser:

```
http://localhost:48884/revit_mcp/status/
```

You should see something like:

```json
{"status": "active", "health": "healthy", "revit_available": true,
 "document_title": "YourModelName", "api_name": "revit_mcp"}
```

If you see that, **the hardest part is done** — Revit is listening. If not, see
Troubleshooting below.

---

## 4. Connect Claude Desktop (the client side)

1. Open **Claude Desktop** → **Settings** → **Developer** → **Edit Config**.
   This opens `claude_desktop_config.json`.
2. Paste this (merge into any existing `mcpServers`). Adjust the path if you cloned
   elsewhere:

```json
{
  "mcpServers": {
    "Revit Connector": {
      "command": "C:\\Users\\User\\.local\\bin\\uv.exe",
      "args": [
        "run",
        "--with",
        "mcp[cli]<2",
        "--with",
        "httpx",
        "mcp",
        "run",
        "C:\\Users\\User\\Documents\\Revit_MCP\\revit-mcp-python.extension\\main.py"
      ]
    }
  }
}
```

Two important details learned from real setup:
- **Use the full path to `uv.exe`** (`C:\\Users\\User\\.local\\bin\\uv.exe`), not just `"uv"` —
  Claude Desktop launches with a limited PATH and often cannot find bare `uv`.
- **Pin `mcp[cli]<2`** — `main.py` uses the v1 API (`mcp.server.fastmcp.FastMCP`).
  mcp 2.x renamed `FastMCP` to `MCPServer` and breaks the code, so cap below v2.
- The `main.py` path includes the `.extension` folder name; match your actual folder.

3. Save the file and **fully quit and reopen Claude Desktop** (use the tray icon →
   Quit, not just the window X).

### If Claude says it can't find `uv`

Claude launches `uv` from the system PATH. If it fails, replace `"command": "uv"`
with the full path to `uv.exe`:

```json
      "command": "C:\\Users\\User\\.local\\bin\\uv.exe",
```

---

## 5. Test end to end

In a new Claude Desktop chat (make sure Revit is open with a document):

1. Ask: **"Check the Revit status."** → it should call `get_revit_status` and report healthy.
2. Ask: **"List the family templates available."** → confirms family authoring can find a `.rft`.
3. Ask: **"Create a parametric box family 600 x 400 x 900 mm named TestBox and load it into the project."**
   → it should author the `.rfa`, save it (to `%TEMP%` by default), and load it in.

---

## Units

All family-creation tools take **millimetres**. Revit stores lengths internally in
feet; the server converts for you. You never pass feet.

---

## Troubleshooting

- **`status/` URL fails / connection refused** → Routes Server not enabled, or no
  document open, or Revit not running. Re-check step 2's Routes activation.
- **Extension doesn't show in pyRevit** → folder must end in `.extension` (Option A),
  and the *parent* directory is the one registered. Reload pyRevit / restart Revit.
- **Claude shows no Revit tools** → config path wrong, or Claude not fully restarted,
  or `uv` not on PATH (use full `uv.exe` path).
- **`create_parametric_box` can't find a template** → run the `list_family_templates`
  tool, copy a Generic Model `.rft` path, and pass it as `template_path`.
- **Width/Depth reported static in warnings** → the box still works and Height flexes;
  in-plane labeling is the fragile step and we iterate on it separately. Report the
  warning text back and it can be refined.

---

## What's included

- `get_revit_status`, model info, views, levels — read/inspect the model
- `place_family`, `list_families`, `list_family_categories` — place existing families
- `color_splash` — visualize by parameter
- `execute_revit_code` — run IronPython in Revit (great for prototyping new tools)
- **`create_parametric_box`, `list_family_templates`** — author NEW parametric `.rfa`
  families (added for this project)

## Security note

The pyRevit Routes API has **no authentication** and listens on localhost. Keep it to
your own machine; don't expose port 48884 to a network.
