# Masterclass: from a floor plan to a published walkthrough

This tutorial takes you from an empty machine to a furnished apartment that buyers walk through in a browser. It assumes you can use a terminal and install software, nothing more. Click-by-click installation steps live in [SETUP.md](https://github.com/brsword21/apartment-walkthrough/blob/main/SETUP.md) (and in the panel at `/panel/setup`); this document explains what happens, why, and what to do when it goes wrong.

## Contents

1. [What you will build](#1-what-you-will-build)
2. [Prerequisites and costs](#2-prerequisites-and-costs)
3. [Install](#3-install)
4. [Your first apartment](#4-your-first-apartment)
5. [The buyer experience](#5-the-buyer-experience)
6. [Driving it from Claude via MCP](#6-driving-it-from-claude-via-mcp)
7. [Going deeper](#7-going-deeper)
8. [Troubleshooting](#8-troubleshooting)
9. [Known limitations and roadmap](#9-known-limitations-and-roadmap)

## 1. What you will build

You will turn a developer's floor plan, an address, a floor number, the direction the main windows face and a style description into a photoreal Unreal Engine 5.8 interior. The interior is rendered on a GPU machine and streamed to the browser over Pixel Streaming 2, so the buyer needs nothing but a link or an `<iframe>` on the apartment page. They walk with WASD, switch to a top-down 3D model or a plan sketch, try other floors and wall colours, and change the time of day.

![Walking through the sample loft](screenshots/walk.png)

### How the pipeline works

Every apartment passes through eight stages. `pipeline/run_workflow.py` runs them in order and writes progress to `data/apartments/<id>/workflow_run.json`, which the panel and the MCP server read.

1. **Intake.** The address is turned into coordinates with OpenStreetMap Nominatim. Floor, window direction, style and reference photos are stored in `apartment.json`.
2. **Plan.** The floor plan is read into walls, rooms (with areas), doors and windows: `plan.json`.
3. **Staging.** A zone solver places the kitchen, sofa, dining table, TV, bed and bathroom fittings for the chosen style: `furniture.json`.
4. **Window view.** From the building position, floor height and window direction the code works out which landmarks are visible and where, then (optionally) generates day and night panoramas for that view.
5. **3D scene.** Blender on the GPU machine builds walls, floors, trims, doors, kitchen, furniture, props and the window backdrop, and computes where a person can walk.
6. **Unreal build.** Unreal Engine imports everything headlessly, creates materials, lights, cameras and Lumen settings, and exports `ue5_actors.json` for the web app.
7. **QA.** An automatic review finds overlapping furniture, furniture inside walls, flicker (z-fighting) and floating objects, each with a position on the plan and a fix hint.
8. **Publish.** Unreal starts in offscreen mode with Pixel Streaming and Remote Control, and the walk goes live.

```mermaid
flowchart LR
  P["Developer panel /panel"] --> API
  M["Claude via MCP<br/>mcp/server.mjs"] --> API
  API["Node API :4000<br/>web/server/proxy.mjs"] --> WF["pipeline/run_workflow.py"]
  WF -- "jobs (pc-blender)" --> W["GPU worker :8765<br/>pc-bridge/pc_worker.py"]
  W --> BL["Blender 5.3<br/>export_for_ue5.py, walk_grid.py, qa_review.py"]
  W --> UE["Unreal Engine 5.8<br/>build_apartment_ue5.py"]
  BL --> UE
  UE --> PS["Pixel Streaming 2<br/>signalling :8080 / :8888"]
  PS -- "WebRTC video" --> B["Buyer iframe /?apt=id"]
  B -- "walk pose, finishes, light" --> API
  API -- "Remote Control :30010 / :30020" --> UE
```

Two machines are involved (they can be one):

- **Panel server** (Mac or Linux): the web app, the Node API, the Python pipeline stages that do not need a GPU (plan parsing, staging, window view maths) and, on Apple Silicon, the local window view generator.
- **GPU machine** (Windows, NVIDIA RTX): Blender, Unreal Engine, the stream encoder and a small HTTP job worker. The panel server sends it jobs with the `pc-blender` client.

## 2. Prerequisites and costs

### Hardware

| Machine | Needs | Notes |
|---|---|---|
| GPU machine | Windows, NVIDIA RTX GPU, 32 GB RAM, 200 GB SSD | Development ran on an RTX 4060 8 GB. In the cloud, SETUP.md uses an AWS `g5.2xlarge` (A10G 24 GB). One machine streams one walk at a time. |
| Panel server | Node 22, pnpm, Python 3.10+ | A Mac, a Linux box or the GPU machine itself. |
| Apple Silicon Mac (optional) | mflux | Generates window panoramas locally for free. Without it, use the fal cloud backend or the shared panoramas. |

The two machines need to reach each other: the same LAN, a VPN such as Tailscale or WireGuard, or a cloud instance with a firewall that only admits the panel server (ports in SETUP.md, section 2).

### Accounts

| Account | Used for | Required |
|---|---|---|
| Epic Games | Unreal Engine 5.8 | yes |
| Sketchfab (API key) | props: books, tableware, plants | only to download new props |
| fal.ai (`FAL_KEY`) | cloud window panoramas | optional |
| Higgsfield | furniture generated from photos | optional |
| AWS (or another GPU cloud) | a public GPU machine | only for public walks |

### Costs (estimates)

All figures are estimates; check current prices before you commit.

| Item | Rough cost | Source of the figure |
|---|---|---|
| Window panoramas on fal | about $0.30 per apartment (two images at $0.15) | `FAL_PRICE_PER_IMAGE_USD` in `pipeline/window_view.py` |
| Window panoramas with mflux | free, after a download of several GB of model weights | runs on your Mac |
| Cloud GPU (AWS g5.2xlarge, on demand) | roughly $1 to $2 per hour while running, plus disk when stopped | estimate; the console shows the exact hourly price for your region |
| Unreal Engine | free to download; commercial non-game use can require a paid seat above Epic's revenue threshold | read the current Unreal Engine EULA and licensing page |
| Sketchfab and Poly Haven props | free (CC BY needs attribution, CC0 does not) | see [THIRD_PARTY.md](https://github.com/brsword21/apartment-walkthrough/blob/main/THIRD_PARTY.md) |

## 3. Install

Follow [SETUP.md](https://github.com/brsword21/apartment-walkthrough/blob/main/SETUP.md) for the click paths: GPU quota and instance on AWS, Unreal and Blender install locations, the signalling server, Windows firewall rules. The essentials:

**On the GPU machine**

1. Install Unreal Engine 5.8 and Blender 5.3. If Unreal is not in `C:\Program Files\Epic Games\UE_5.8`, set `UE_ROOT`.
2. Install Python 3.11 and Node 22 (`C:\tools\nodejs`, or set `NODE_BIN`), and the Pixel Streaming 2 signalling server in `C:\work\ue5\ps_infra\SignallingWebServer`.
3. Copy `ue5\` to `C:\work\ue5\ArchVizUE5\` and `ue5\Scripts\` to `C:\work\ue5\Scripts\`.
4. Start the worker with a token:
   ```
   python pc_worker.py --host 0.0.0.0 --port 8765 --token <long-random-string>
   ```

**On the panel server**

```bash
git clone https://github.com/brsword21/apartment-walkthrough.git archviz-ue5
cd archviz-ue5
python3 -m pip install pymupdf numpy pillow scipy ezdxf
cd web && pnpm install
```

Put your settings in `web/.env.local` (loaded by `pnpm dev`, ignored by git), then check the link to the GPU machine:

```bash
PC_HOST=<gpu-host> PC_WORKER_TOKEN=<token> pc-bridge/pc-blender status
```

It should print `ONLINE`, the GPU model and the Blender version. Start everything with `pnpm dev` in `web/` (API on 4000, web app on 5173), or with `PC_HOST=<gpu-host> ./start_demo.sh <apartment-id>`, which also starts the stream on the GPU machine if it is not running.

### Environment variables

Each variable below was checked against the code that reads it.

| Variable | Read by | Default | What it does |
|---|---|---|---|
| `PC_HOST` | `web/server/proxy.mjs`, `pc-bridge/pc-blender`, `pc_worker.py`, `stream_shots.mjs` | `localhost` | Address of the GPU machine (Unreal Remote Control, stream, worker). On the worker it is the bind address. |
| `PC_WORKER_TOKEN` | `pc-blender`, `pc_worker.py` | none | Shared secret between client and worker. Always set it. |
| `PC_BLENDER_BIN` | `proxy.mjs`, `run_workflow.py`, `rebuild.sh`, `walk_grid.sh`, `qa_review.sh` | `pc-bridge/pc-blender` (shell scripts, API); `pc-blender` on `PATH` (run_workflow) | Path to the job client. |
| `UE_ROOT` | `ue5/Scripts/run_ue5_build.py`, `launch_stream.py` (GPU machine) | `C:\Program Files\Epic Games\UE_5.8` | Unreal Engine install folder. |
| `BLENDER_BIN` | `pc_worker.py` (GPU machine) | `blender` on `PATH`, then standard install paths | Blender executable for jobs. |
| `CHROME_BIN` | `pipeline/stream_shots.mjs`, `web/scripts/capture_gallery.mjs` | macOS Chrome path | Chrome for screenshot scripts. |
| `API_PORT` | `proxy.mjs` | `4000` | API port. |
| `API_HOST` | `proxy.mjs` | `127.0.0.1` | Interface the API listens on. `0.0.0.0` opens it to the network; it has no authentication, so only behind a firewall or VPN. |
| `APT_ID` | `proxy.mjs` | `a27` | Apartment shown when the API starts. |
| `WINDOW_VIEW_BACKEND` | `proxy.mjs`, `run_workflow.py`, `window_view.py` | `mflux` (`fal` in the API when `FAL_KEY` is set) | Generator for window panoramas. |
| `FAL_KEY` | `window_view.py`, `proxy.mjs` | none | fal.ai key. `FAL_KEY_FILE` can point to a chmod 600 file instead. |
| `NOMINATIM_USER_AGENT` | `window_view.py` | `apartment-walkthrough/1.0 (+repo URL)` | User-Agent sent to OpenStreetMap Nominatim when geocoding. Put your own name and contact here. |
| `MFLUX_BIN` | `window_view.py`, `proxy.mjs` | `mflux-generate-z-image-turbo` | mflux executable. |
| `MFLUX_MODEL` | `window_view.py` | `filipstrand/Z-Image-Turbo-mflux-4bit` | Model for local generation (check its licence, see THIRD_PARTY.md). |
| `ARCHVIZ_API` | `mcp/server.mjs` | `http://localhost:4000` | API the MCP server talks to. |
| `ARCHVIZ_PUBLIC_URL` | `mcp/server.mjs` | `http://localhost:5173/` | Public walk URL used in links and embed snippets. |

Less common: `PC_WORKER_HOST` and `PC_WORKER_PORT` (client side), `UE_RC_PORT`, `UE_RC_WS_PORT`, `UE_PS_PORT` (API), `PC_WORK_DIR` (worker, default `C:\work`), `HIGGSFIELD_API_KEY` and `HIGGSFIELD_API_SECRET` (optional furniture generation), `ARCHVIZ_ROOT` (MCP).

## 4. Your first apartment

You can add an apartment from the panel, from the command line or from Claude. The panel is the easiest place to start.

### 4.1 The wizard

Open `http://localhost:5173/panel` and click **New apartment**.

**Address.** Enter the building address (it is geocoded with OpenStreetMap, so use a form Nominatim understands), an optional display name, the floor, optionally the number of floors in the building (sets the eye height for the window view) and the direction the main windows face on the compass.

![Wizard step 1: address, floor and window direction](screenshots/wizard-1-address.png)

**Plans.** Drop the unit plan. The first PDF (or DXF) is parsed; other files are kept in `data/apartments/<id>/plans/` for reference.

![Wizard step 2: the plan file is attached](screenshots/wizard-2-plans.png)

**Photos and style.** Optional reference photos go to `photos/`. The style text is mapped to the closest staging preset (walnut, japandi, dark, Milanese and so on; see `moodFromStyle` in `web/server/proxy.mjs`), and the full text is kept in `apartment.json`.

![Wizard step 3: photos and interior style](screenshots/wizard-3-style.png)

**Review.** Check the summary and click **Start production**. The panel switches to the new apartment and follows the stages live.

![Wizard step 4: review before production starts](screenshots/wizard-4-review.png)

The same intake from the command line:

```bash
python3 pipeline/run_workflow.py \
  --apt riverside-12 \
  --input ~/plans/unit-12.pdf \
  --address "Plac Defilad 1, Warszawa" --building addr-riverside-12 \
  --floor 3 --building-floors 9 --azimuth 90 \
  --mood warm_walnut_boucle \
  --gen-views
```

`--azimuth` is the window direction in degrees (0 north, 90 east). `--building addr-<id>` tells the pipeline to geocode `--address` instead of using a built-in sample building. Add `--dry-run` to run only intake, plan, staging and window view on the panel server, with no GPU job: a cheap way to check a new plan.

### 4.2 The production line

![Developer panel: the production line for one apartment](screenshots/panel.png)

The line shows each stage with its duration; click a stage to read what it does and what comes next. Times below were measured on an RTX 4060 when re-running the sample apartments (plan and staging already present); a first run adds texture and model imports.

| Stage | What it does | Typical time | Output in `data/apartments/<id>/` |
|---|---|---|---|
| Details (intake) | geocodes the address, stores the brief | seconds | `apartment.json`, `geocode.json` |
| Plan | `parse_plan.py` for vector PDFs, falls back to `parse_raster_plan.py` for image-only sales sheets; `parse_dxf.py` for DXF (needs `--dxf-unit`) | seconds | `floorplan.<ext>`, `plan.json`, `plan_sheet.png/json` when the source is a PDF |
| Staging | `stage_apartment.py` places furniture for the mood; `higgsfield_stage.py` checks the generated-furniture budget | under a second | `furniture.json`, `furniture_spec.json`, `staging_qa.json` |
| Window view | `window_view.py` computes visible landmarks and the sun; with `--gen-views` it generates `warsaw_day.jpg` and `warsaw_night.jpg` | seconds without generation; generation adds minutes (mflux) or one paid cloud call (fal) | `window_view.json`, `window_views/` |
| 3D scene | `export_for_ue5.py` in Blender on the GPU machine, then `walk_grid.sh` | about 1.5 to 2 min | `ue_meta/scene_manifest.json`, `ue_meta/walk_grid.json`, `ue_meta/walk_grid.png` |
| Unreal | `ue5/Scripts/run_ue5_build.py` runs `build_apartment_ue5.py` headlessly | about 0.5 to 2 min | `ue_meta/ue5_actors.json` (map `/Game/Maps/Apartment_<id>`) |
| QA | `qa_review.sh` runs `qa_review.py` in Blender on the GPU machine | about 30 s | `ue_meta/qa_review.json`, `ue_meta/qa_review.png` |
| Publish | `ue5/Scripts/launch_stream.py --action start` | about 15 s | `ue_meta/stream_status/` |

Only one pipeline runs at a time; the API refuses a second run while one is active.

### 4.3 Reading and fixing the QA report

![QA stage and the Fixes card](screenshots/qa.png)

The **Fixes** card lists high (red) and medium (yellow) findings with a position on the plan in metres; low (grey) findings are counted but hidden. The sample loft above has only minor findings. The full list is in `ue_meta/qa_review.json`, one object per finding:

```json
{
  "kind": "overlap",
  "severity": "high",
  "items": ["sofa", "coffee_table"],
  "plan_xy_m": [5.2, 3.8],
  "fix_hint": "..."
}
```

`kind` is one of `overlap` (furniture interpenetrating by more than 1.5 cm), `in_wall` (sunk into a wall by more than 3 cm), `z_fight` (coplanar faces that flicker) or `floating` (more than 3 cm above whatever is below). `ue_meta/qa_review.png` is a top-down plan with the findings marked.

To fix a furniture finding:

1. Open `data/apartments/<id>/furniture.json` and find the item named in `items`. Positions are plan metres (`x`, `y`, measured like `plan_xy_m`), `rot` is degrees, and model items are scaled to `fit_size` metres along `fit` (`width` or `depth`).
2. Move, rotate or shrink it, or delete it.
3. Rebuild without re-parsing or re-staging. Pass the apartment's mood as the second argument, because the script defaults to `milanese`:
   ```bash
   pipeline/rebuild.sh <id> <mood>
   ```
   This stops the stream, runs the Blender export, the walk grid and the Unreal build, and starts the stream again (about 4 to 10 minutes).
4. Review again: `pipeline/qa_review.sh <id>`. Thresholds can be tuned, for example `pipeline/qa_review.sh <id> --overlap 0.02 --zarea 40`.

Flicker inside the generated shell (`shell_walls`, `shell_trim`, window frames) comes from the shell generator, not from your layout; it is usually low severity and can wait.

### 4.4 Window view

![Window view card in the panel](screenshots/window-view.png)

The panel shows the panoramas in use and the landmarks visible from the windows. To regenerate them for an existing apartment, use the MCP tool `generate_window_view`, or call the script directly:

```bash
python3 pipeline/window_view.py --building addr-<id> --address "<address>" \
  --floor 3 --floors 9 --azimuth 90 \
  --out-dir data/apartments/<id>/window_views --generate --backend mflux
```

Previous images are kept as `*_old.jpg`. Then rebuild so Unreal picks up the new images.

### 4.5 Publishing and embedding

**Publish and open** switches the live stream to this apartment (there is one stream per GPU machine, so this replaces what everyone sees). **Copy embed code** copies:

```html
<iframe src="https://<your-server>/?apt=<id>" title="Walkthrough: <title>" allow="fullscreen; autoplay" style="width:100%;aspect-ratio:16/9;border:0"></iframe>
```

**Or share the link itself.** `https://<your-server>/?apt=<id>` opens the buyer view full screen. Most property portals and social networks do not accept iframes, so this is the way to put the walk into a listing description or a post.

Opening `/?apt=<id>` also switches the stream to that apartment if it is not live yet. If the scene contains CC BY Sketchfab props, the panel's **Models and licences** card lists the credits; show them on the apartment page.

## 5. The buyer experience

The buyer view has three modes at the top and three panels at the bottom.

**Walk.** First-person at 1.65 m eye height. Hold W, A, S, D (or the on-screen keys, bottom right) to move, Shift to move faster, Space to jump. Drag to look around, or click once to lock the mouse (Esc releases it); a two-finger trackpad scroll also turns the view, and the arrow keys turn left and right. Walls and furniture block movement using the walk grid computed during the 3D stage.

![Walk mode after holding W for a second](screenshots/walk-moving.png)

**3D plan.** A top-down model of the whole apartment. Drag to rotate; W and S (or the wheel) zoom, A and D rotate.

![3D plan mode](screenshots/plan3d.png)

**Sketch.** The plan with room names and areas, an orange dot where you stand and a wedge for where you look. Click a room to jump there.

![Sketch mode](screenshots/sketch.png)

**Finishes** (key F) switches floors and wall paint live in Unreal. **Light** (key L) sets the time of day (morning, midday, golden hour, night) and toggles ceiling, kitchen and lamp groups. **Views** (key C) has saved camera views and a guided tour.

![Finishes panel](screenshots/finishes.png)

## 6. Driving it from Claude via MCP

The MCP server in `mcp/` wraps the same API, so Claude Desktop or Claude Code can add apartments, follow the pipeline, read QA and publish. Full details are in [mcp/README.md](https://github.com/brsword21/apartment-walkthrough/blob/main/mcp/README.md).

```bash
cd mcp && npm install
claude mcp add archviz \
  -e ARCHVIZ_API=http://localhost:4000 \
  -e ARCHVIZ_PUBLIC_URL=http://localhost:5173/ \
  -- node /path/to/archviz-ue5/mcp/server.mjs
```

For Claude Desktop, add the same command, arguments and environment to `claude_desktop_config.json` (example in mcp/README.md) and restart the app.

| Tool | What it does |
|---|---|
| `list_apartments` | all apartments with live status, pipeline status and QA counts |
| `get_apartment` | one apartment: stages, top QA findings, window view, live URL |
| `create_apartment` | intake from a plan file, address, floor, window direction and style; `dry_run` for local stages only |
| `wait_for_pipeline` | polls until the run finishes and reports stage by stage |
| `rerun_pipeline` | re-runs with the last settings; `restage` redoes the furniture |
| `generate_window_view` | regenerates panoramas (about $0.30 per call on the cloud backend) |
| `publish_walk` | makes the apartment live and returns the URL and `<iframe>` |
| `get_qa_report` | findings filtered by severity and kind |

Example prompts:

- "Add an apartment: Plac Defilad 1, Warsaw, floor 3, windows facing east, plan ~/Downloads/unit-12.pdf, style warm minimalism. Tell me when it is ready and show me the review notes."
- "What needs fixing in riverside-12? Only serious issues."
- "Rebuild riverside-12 with a new furniture layout, without publishing."
- "Publish the walk for riverside-12 and give me the embed code."

Check the connection without touching the GPU machine with the smoke test (read-only tools and validation errors; set `SMOKE_CREATE_DRY=1` and `SMOKE_PLAN=/path/to/plan.pdf` to add a dry-run intake):

```bash
cd mcp && ARCHVIZ_API=http://localhost:4000 node smoke.mjs <apartment-id>
```

![MCP smoke test output (excerpt)](screenshots/mcp.png)

## 7. Going deeper

### Custom styles (mood presets)

A mood is a named style used by several stages. To add one, keep the same id in each place:

1. `pipeline/mood_presets.py`, `MOODS`: label, description, `default_floor`, `default_wall`, crown molding and skirting height, default sun angles and the `prompt_style` used for generated furniture.
2. `pipeline/run_workflow.py`: add the id to the `--mood` choices.
3. `ue5/Scripts/build_apartment_ue5.py`, `MOOD_DEFAULTS`: default floor and wall preset in Unreal.
4. `pipeline/stage_apartment.py`: the solver picks walnut or oak and dark accents from the mood id; extend those checks if your style needs it.
5. Optional: `moodFromStyle` in `web/server/proxy.mjs` (style text to mood) and `MOODS` in `web/src/components/WorkflowStudio.tsx` (labels).

Floors and wall paints offered in the Finishes panel are the presets in `build_apartment_ue5.py` (the floor and wall catalogue at the top of the file).

### Adding props from Sketchfab

Props are downloaded on the GPU machine through the Blender MCP add-on (it holds your Sketchfab API key and listens on port 9876), so Blender must be running there with the add-on enabled.

1. Find a model with a CC BY or CC0 licence and note its uid (the hex string at the end of its URL).
2. Download it as a GLB into the apartment:
   ```bash
   pc-bridge/pc-blender run -o data/apartments/<id>/props/glb pipeline/sketchfab_fetch.py -- \
     --items '[{"name":"espresso_machine","uid":"<uid>"}]'
   ```
   `fetch_report.json` next to the GLB gives its dimensions in metres and triangle count.
3. Add an entry under `models` in `data/apartments/<id>/props/props_manifest.json` (`name`, `file`, `uid`, `title`, `author`, `license`, `url`), so the panel lists the credit.
4. Place it in `furniture.json`, for example:
   ```json
   {"local_glb": "props/glb/espresso_machine.glb", "name": "espresso_machine", "x": 3.1, "y": 1.2, "z": 0.92, "rot": 90, "fit": "width", "fit_size": 0.3}
   ```
5. Run `pipeline/rebuild.sh <id> <mood>`.

GLB files are ignored by git; the manifest is what you commit.

### Window views: mflux locally or fal in the cloud

`window_view.py` works out which landmarks fall inside a 90 degree view from the building at the floor's eye height, places them by real bearing, and writes one prompt for day and one for night.

- **mflux** (default): Z-Image Turbo on an Apple Silicon Mac, 9 steps at 1536 x 864, the same seed for day and night. Install with `brew install uv && uv tool install --upgrade mflux`. Free; the first run downloads the weights.
- **fal**: set `FAL_KEY` and use `--view-backend fal` (or `WINDOW_VIEW_BACKEND=fal`). The night image is an edit of the day image, so the geometry matches. About $0.30 per apartment.

The landmark catalogue covers Warsaw (`LANDMARKS` and `RESIDENTIAL_TOWERS` in `window_view.py`). For another city, replace those lists with your own names, coordinates, heights and short descriptions.

### Lighting looks per apartment

`LOOKS` in `ue5/Scripts/build_apartment_ue5.py` overrides `LOOK_DEFAULT` for one apartment id: sun and sky intensity, sun colour temperature, spot, rect and point light strength, white balance, exposure bias, bloom, contrast, saturation, window brightness (`window_gain`) and `sun_azimuth_offset` (rotates the daily sun arc so it shines through that apartment's main windows). Add an entry for your id and rebuild. The sample loft shows a bright-daylight setup with 3000 K lamps as accents.

### Walk collision

`pipeline/walk_grid.py` projects walls, windows, built-ins and furniture between 0.15 m and 1.85 m height onto a 4 cm grid, adds open door leaves, inflates obstacles by a body radius and keeps only the floor reachable from the start point. Run it alone with:

```bash
pipeline/walk_grid.sh <id> [body radius in cm, default 20]
```

`ue_meta/walk_grid.png` shows the result: black obstacles, grey body margin, green reachable floor, yellow free but unreachable floor, red start points. The trade-off: a larger radius keeps the camera further from walls (fewer close-up clipping views) but closes narrow passages between furniture; a smaller one opens them but lets the camera get very close to surfaces. `rebuild.sh` reads `BODY_CM` for the same setting.

### Stream latency

`ue5/Scripts/launch_stream.py` lets WebRTC adapt the bitrate to the connection (`-PixelStreamingEncoderTargetBitrate=-1`) between 3 and 16 Mb/s, starting at 8 Mb/s, at 1920 x 1080 and up to 60 fps with H.264. A fixed high bitrate and a strict quality floor were tried earlier and made the encoder drop to about 13 fps during camera moves on a home uplink. If your buyers are on fast networks, raise `-PixelStreamingWebRTCMinBitrate`; on weak uplinks, lower `-PixelStreamingWebRTCMaxBitrate` or `-ResX/-ResY`.

On the browser side, `web/src/main.tsx` sets `jitterBufferTarget = 0` (and `playoutDelayHint = 0` where available) on incoming WebRTC tracks, asking for immediate playout instead of the default buffer of about 80 ms. This makes the walk feel more responsive at the cost of occasional stutter on unstable connections; remove it if smoothness matters more than latency.

## 8. Troubleshooting

| Symptom | Likely cause | What to do |
|---|---|---|
| Black screen or a spinner in the buyer view | the stream is down, or Unreal is still loading the map | `curl http://<gpu-host>:30010/remote/info` must answer. If not, start it: `pc-bridge/pc-blender run --script Scripts/launch_stream.py -o data/apartments/<id>/ue_meta/stream_status ue5 -- --action start --apt <id>` (or `./start_demo.sh <id>`). Check that UDP ports for WebRTC are open on the GPU machine. |
| "UE runtime or ArchvizCineCam not ready" from `/api/walk/activate` | `ue_meta/ue5_actors.json` is missing (the Unreal stage did not finish) or Unreal is not running yet | re-run the build (`pipeline/rebuild.sh <id> <mood>`), wait for the stream, reload the page |
| A stage stays "running" for a long time | a GPU job is stuck or the worker is busy with another job (it runs one heavy job at a time) | `pc-bridge/pc-blender status`; read the API log (lines start with `[workflow:<id>]`); restart the worker if needed and re-run |
| Rooms cannot be reached in the walk | furniture blocks a passage, or the body radius is too large | open `ue_meta/walk_grid.png`: yellow areas are free but unreachable. Move the blocking item in `furniture.json` or lower the radius (`pipeline/walk_grid.sh <id> 15`), then rebuild |
| Plan stage fails on a PDF | the sheet does not match the parser's assumptions (it is calibrated on sales sheets with a 0 to 5 m scale bar) | get a DXF from the architect and run from the command line with `--input plan.dxf --dxf-unit <unit number>` (the unit number from the drawing, for example `F3`) |
| Plan stage fails on a DWG or an image | only PDF and DXF reach a parser | convert DWG to DXF (for example with the free ODA File Converter) and use `--dxf-unit` |
| Window view stage uses shared panoramas | no generator available (no mflux on `PATH`, no `FAL_KEY`) | install mflux or set `FAL_KEY`, then `generate_window_view` or `window_view.py --generate` |
| The panel shows an empty "Unit plan" area | no `plan_sheet.png` (the samples ship without their source sheets) | expected; it appears when you parse your own PDF |

## 9. Known limitations and roadmap

**Limitations**

- One GPU machine streams one walk at a time; switching the apartment switches it for every viewer.
- The panel and MCP intake parse PDF plans only. DXF needs the command line (`--dxf-unit`); DWG and images are stored but not parsed.
- The PDF parser is calibrated on sales sheets with a 0 to 5 m scale bar; other layouts may need DXF.
- Ceiling height is not read from the plan (2.93 m by default for PDFs, 2.80 m for DXF).
- The landmark catalogue for window views covers Warsaw only.
- The GPU worker and the Unreal scripts assume Windows and the `C:\work` layout.
- The API has no authentication; it listens on localhost unless you set `API_HOST`.
- QA fix hints in the bundled sample report are still in Polish (they come from an older run).

**Roadmap**

- Several walks per GPU machine, or an autoscaling pool of cloud instances.
- A landmark catalogue built from OpenStreetMap data, so window views work in any city.
- Ceiling height and window sill detection from the plan.
- DXF unit selection and DWG conversion in the panel.
- A Linux GPU worker.
- Automated tests for the parsers and the staging solver.
