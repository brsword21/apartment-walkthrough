# ArchViz MCP server

Lets a developer drive the apartment engine from their own Claude (Claude Desktop or Claude Code) without the web panel: add an apartment from a floor plan, follow the pipeline, read the QA report, publish the live walk and get an embed snippet.

The server is a thin stdio wrapper over the HTTP API in `web/server/proxy.mjs` (port 4000). The heavy work (3D scene, Unreal build, streaming) still runs on the GPU machine; this server only orchestrates.

## Install

```bash
cd archviz-ue5/mcp
npm install
```

Node 18 or newer. The API must be running: `pnpm dev` in `web/` (or `./start_demo.sh`).

## Claude Code

```bash
claude mcp add archviz \
  -e ARCHVIZ_API=http://localhost:4000 \
  -e ARCHVIZ_PUBLIC_URL=http://localhost:5173/ \
  -- node /path/to/archviz-ue5/mcp/server.mjs
```

## Claude Desktop

Edit `claude_desktop_config.json` (on macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`; on Windows: `%APPDATA%\Claude\claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "archviz": {
      "command": "node",
      "args": ["/path/to/archviz-ue5/mcp/server.mjs"],
      "env": {
        "ARCHVIZ_API": "http://localhost:4000",
        "ARCHVIZ_PUBLIC_URL": "http://localhost:5173/"
      }
    }
  }
}
```

Restart Claude Desktop after editing.

## Environment variables

| Variable | Default | What it is |
| --- | --- | --- |
| `ARCHVIZ_API` | `http://localhost:4000` | Base URL of the engine API. When it is not localhost, plan files and photos are sent as base64 instead of local paths. |
| `ARCHVIZ_PUBLIC_URL` | `http://localhost:5173/` | Public URL of the walk page, used in `publish_walk` and the embed snippet. |
| `ARCHVIZ_ROOT` | parent of `mcp/` | Repository root. Only read (never written) to get the full QA report and intake settings when the API runs on this machine. |

## Tools

| Tool | What it does | Example prompt |
| --- | --- | --- |
| `list_apartments` | All apartments: id, title, live or not, pipeline status, QA counts, Higgsfield credits left. | "Show my apartments and their status." |
| `get_apartment` | One apartment in full: stages in order with time and summary, top QA findings, window view, panoramas, live URL. | "How is apartment a27 doing? Which stage is it at?" |
| `create_apartment` | Intake: title, address, floor, window direction or azimuth, style, floor plan (PDF/DWG/DXF/PNG/JPG), optional reference photos, `dry_run`. Starts the pipeline and returns the id. | "Add an apartment: Street 1, Warsaw, floor 3, windows facing east, plan ~/Downloads/plan.pdf, style: warm minimalism." |
| `wait_for_pipeline` | Waits for the pipeline (polls every 5 s, default 20 min, max 60) and returns stage-by-stage progress. Sends progress notifications when the client asks for them. | "Wait until street-1 is built and tell me how it went." |
| `rerun_pipeline` | Re-runs the pipeline with the apartment's last settings. `restage` redoes the furniture; by default it does not restart the live stream. | "Rebuild a27 with a new furniture layout, without publishing." |
| `generate_window_view` | Regenerates the address-specific window panoramas. Costs about $0.30 per call with the cloud backend. | "Generate a new window view for a27 at Street 1, Warsaw." |
| `publish_walk` | Makes the apartment the live walk and returns the URL and an `<iframe>` snippet. There is one live stream, so this replaces the apartment that is live now. | "Publish the walk for a27 and give me the embed code." |
| `get_qa_report` | QA findings (overlap, in_wall, z_fight, floating), high first, with plan position in metres and a fix hint. Filters: `min_severity`, `kind`, `limit`. | "What needs fixing in a27? Only serious issues." |

Typical flow: `create_apartment` → `wait_for_pipeline` → `get_qa_report` → (fix, `rerun_pipeline`) → `publish_walk`.

## Errors

Tools never return stack traces. A failure comes back as `isError: true` with one line: the cause and what to do, for example `API not reachable at http://localhost:4000. Start it with pnpm dev in web/ (or ./start_demo.sh), or set ARCHVIZ_API.`

## Smoke test

```bash
npm run smoke -- a27                     # list tools, list_apartments, get_apartment / get_qa_report for a27, validation errors
SMOKE_CREATE_DRY=1 npm run smoke -- a27  # also a dry-run intake (creates a new apartment folder in data/apartments)
```

The apartment id defaults to `$SMOKE_APT`, else `loft`. The dry-run intake reads `$SMOKE_PLAN`, else `data/apartments/<id>/floorplan.pdf`. The sample apartments ship without a plan file, so without `SMOKE_PLAN` that step is skipped with a message.

The smoke test never calls `rerun_pipeline`, `publish_walk` or `generate_window_view`.

## Notes

- Long waits: Claude Desktop may cut a tool call after about a minute if it ignores progress notifications. Then call `wait_for_pipeline` again with a short `timeout_min`; nothing is cancelled.
- A new apartment appears in `list_apartments` as "in pipeline" while it runs, and fully after its Unreal build.
