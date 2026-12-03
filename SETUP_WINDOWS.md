# Windows Setup: Revit 2026 + pyRevit + Claude Desktop (metric)

This wires up **Claude Desktop → MCP server (via `uv`) → pyRevit Routes → Revit 2026**,
so Claude can read and change your model and author new family (`.rfa`) files.

Paths below assume the Windows user folder `C:\Users\User` and this layout:

```
C:\Users\User\Documents\Revit_MCP\                      <- registered in pyRevit
C:\Users\User\Documents\Revit_MCP\revit-mcp-python.extension\   <- this repo
```

---

## 0. Prerequisites

- Revit 2026, installed and licensed
- pyRevit 7.0.1
- `uv` (check in a new terminal: `uv --version`)
- Git for Windows (Git Bash)
- Claude Desktop (the free plan works but runs out of messages quickly)

---

## 1. Get the repo

In Git Bash:

```bash
mkdir -p ~/Documents/Revit_MCP && cd ~/Documents/Revit_MCP
git clone --branch feat/parametric-family-authoring https://github.com/torgusonyan/revit-mcp-python.git revit-mcp-python.extension
```

pyRevit only loads folders whose name ends in `.extension`, so the clone goes
straight into `revit-mcp-python.extension`.

## 2. Register the extension and turn on Routes

1. Open Revit 2026 and open a project.
2. pyRevit tab → **Settings** → **Custom Extension Directories** → **Add Folder** →
   select `C:\Users\User\Documents\Revit_MCP`. Register the folder that *contains*
   the `.extension` folder, not the `.extension` folder itself.
3. In the same Settings window → **Routes** → enable **Routes Server**.
4. **Save Settings**, then close Revit completely and reopen it.

## 3. Check the Revit side

With a project open, open this in a browser:

```
http://localhost:48884/revit_mcp/status/
```

Expected: `{"status": "active", "health": "healthy", ...}` with your model's name.

## 4. Connect Claude Desktop

Claude Desktop → **Settings** → **Developer** → **Edit Config** opens the folder with
`claude_desktop_config.json`. Open that file in Notepad and set it to:

```json
{
  "mcpServers": {
    "Revit Connector": {
      "command": "C:\\Users\\User\\.local\\bin\\uv.exe",
      "args": [
        "run",
        "--directory",
        "C:\\Users\\User\\Documents\\Revit_MCP\\revit-mcp-python.extension",
        "mcp",
        "run",
        "main.py"
      ]
    }
  }
}
```

If the file already lists other servers, add only the `"Revit Connector"` block.

- Use the full path to `uv.exe`. Claude Desktop starts with a short PATH and often
  can't find a bare `uv`.
- `--directory` makes `uv` use this repo's `pyproject.toml`, which pins `mcp<2`.
  mcp 2.x renamed `FastMCP` and breaks `main.py`.

Then quit Claude completely (Ctrl+Shift+Esc → Claude → **End task**) and reopen it.
Settings → Desktop app → Extensions should show **Revit Connector: Running**.

---

## Updating

Revit loads the route code once at startup, so every update needs a Revit restart.

```bash
cd ~/Documents/Revit_MCP/revit-mcp-python.extension
git fetch origin
git reset --hard origin/feat/parametric-family-authoring
```

This makes the folder match GitHub exactly: it discards local edits to files in the
repo and finishes any stuck merge, with no editor popping up. It leaves `.venv` and
your Claude config alone. Then close Revit completely and reopen it.

Family-tool replies include `"tool_version"`, so you can tell the new code is running.

---

## What Claude can do

- **Change anything:** `execute_revit_code` runs Revit API (IronPython 2.7) code inside
  Revit, so Claude can edit parameters, walls, views, sheets and families.
  - By default the code runs inside one transaction. Code that calls `EditFamily`,
    `LoadFamily` or `NewFamilyDocument` needs `use_transaction=false`.
  - Revit warnings are dismissed automatically and listed in the reply; on an error
    the whole call is rolled back. Committed changes can be undone with Ctrl+Z.
  - Save a copy of your project before asking for big edits.
- **Read the model:** status, model info, levels, views, current view elements.
- **Place families:** `place_family`, `list_families`, `list_family_categories`.
- **Create a parametric box family:** `create_parametric_box` (millimetres). The reply's
  `parametric` field says which of Width/Depth/Height really flex.

Quick test without Claude (Git Bash, Revit open):

```bash
curl.exe -s --max-time 180 -X POST http://localhost:48884/revit_mcp/create_parametric_box/ -H "Content-Type: application/json" -d "{\"family_name\":\"TestBox\",\"width\":600,\"depth\":400,\"height\":900}"
```

---

## Troubleshooting

- **Status URL says "Route does not exist"** → the extension isn't loaded. Check that
  the registered folder is `...\Revit_MCP` (the parent) and the extension is enabled,
  then restart Revit.
- **"Revit did not answer within … seconds"** → Revit is waiting on a dialog box, which
  can be hidden behind other windows. Switch to Revit, close the dialog, try again.
- **"cannot reach Revit"** → Revit is closed, no project is open, or Routes is off.
- **Claude shows "Failed" for Revit Connector** → click **View logs**. Common causes: the
  `uv.exe` path or the `--directory` path is wrong.
- **`create_parametric_box` errors** → run `list_family_templates` and check
  `selected_template`; pass a different `.rft` as `template_path` if needed.

## Security note

The pyRevit Routes API has no authentication and listens on localhost, and
`execute_revit_code` runs any code it receives. Keep port 48884 on your own machine.
