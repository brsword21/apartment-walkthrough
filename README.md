# Apartment Walkthrough

[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](LICENSE)
![Unreal Engine 5.8](https://img.shields.io/badge/Unreal%20Engine-5.8-black?logo=unrealengine)
![Pixel Streaming 2](https://img.shields.io/badge/Pixel%20Streaming-2-0a7)
![MCP server](https://img.shields.io/badge/MCP-server-8a5cf6)

Put a live, photoreal walk through your apartment on its listing. Upload the floor plan and a few photos, and buyers get a 3D walkthrough they open straight from the listing page or a link, in any browser, with nothing to install.

![A buyer walking through a sample apartment](docs/screenshots/walk.png)

**New here? Start with the [Masterclass](docs/MASTERCLASS.md)**: a step-by-step tutorial from installation to a published walkthrough.

## What you get

Every apartment ends up as a live stream of a furnished interior that the buyer controls: mouse to look around, W A S D or the on-screen keys to move, walls and furniture in the way like in a real flat. You publish it in one of two ways:

- **Embed it on the apartment page** with one line of HTML:
  ```html
  <iframe src="https://<your-server>/?apt=<id>" allow="fullscreen; autoplay" style="width:100%;aspect-ratio:16/9;border:0"></iframe>
  ```
- **Share a link.** `https://<your-server>/?apt=<id>` opens the walk full screen. Paste it into a listing on a property portal, a social media post or a message to a buyer.

Under the hood the apartment is rendered in Unreal Engine 5 on a GPU machine and sent to the browser as video, which is why it looks like a render and still runs on a phone or an old laptop.

## Who it is for

- **Developers** selling off plan: a walk for every unit on the sales page and in the sales office, made from the sales sheets you already have, before anything is built.
- **People selling or renting their own flat**: a link in the portal listing or the social media post that lets buyers walk through the apartment, furnished in a style that sells it, instead of scrolling through photos.

You run it yourself on one PC with an NVIDIA RTX card or on a rented cloud GPU ([SETUP.md](SETUP.md) covers both).

## How it works

![From a new apartment to a live walk on your listing](docs/screenshots/how-it-works.png)

1. **Start** with "New apartment" in the developer panel, or ask Claude to do it through the MCP server.
2. **Inputs**: the floor plan (PDF sales sheet, DXF or DWG), photos or renders of the interior, the address and the floor.
3. **3D models**: furniture from the photos is turned into 3D models with Tripo (image to 3D), and props come from Sketchfab and Poly Haven.
4. **The scene engine**, the core of the project: it reads walls, rooms, doors and windows from the plan, lays out every room in the chosen style and generates the real view from the windows for that address and floor.
5. **Blender** builds walls, finishes, furniture and the walkable area on the GPU machine.
6. **Review**: an automatic scene check finds overlapping furniture, objects inside walls and flickering surfaces, with a position on the plan and a fix hint. Claude reads the report through MCP.
7. **Unreal Engine 5** lights the scene with Lumen and streams it with Pixel Streaming.
8. **Result**: the live walk, embedded on the listing or opened from a link.

| Developer panel | Automatic scene review | Window view for the address |
|---|---|---|
| ![Panel](docs/screenshots/panel.png) | ![QA review](docs/screenshots/qa.png) | ![Window view](docs/screenshots/window-view.png) |

## What is in the box

- **Pipeline** (`pipeline/`): floor plan parsing, furniture staging, window view generation, Blender export, scene QA, all driven by one command.
- **Unreal Engine project** (`ue5/`): project settings and Python scripts that build the level headlessly (Lumen hardware ray tracing, materials, lights, cameras) and start the stream. No engine code or binaries are included.
- **Web app** (`web/`): the buyer view (`/?apt=<id>`) with first-person walking, finish and lighting switches, window view and camera tours, plus a developer panel (`/panel`) to add apartments, follow the pipeline and publish a walk. A small Node API (`web/server/proxy.mjs`, port 4000) sits between the browser, the pipeline and the GPU machine.
- **MCP server** (`mcp/`): drive the same API from Claude Desktop or Claude Code ("add this apartment, tell me when it is ready").
- **GPU worker** (`pc-bridge/`): a tiny HTTP job runner for the Windows GPU machine and a client CLI to send it Blender and Unreal jobs.
- **Sample data** (`data/apartments/`): three sample apartments (`a27`, `a210`, `loft`) with parsed geometry, furniture layouts, window panoramas and build metadata.

## Quick start

You need a Windows machine with an NVIDIA RTX GPU (Unreal Engine 5.8, Blender 5.3, the worker from `pc-bridge/`) and a panel server with Node 22, pnpm and Python 3.10+. They can be the same machine. [SETUP.md](SETUP.md) walks through every step, including a cloud GPU on AWS.

```bash
git clone https://github.com/brsword21/apartment-walkthrough.git archviz-ue5
cd archviz-ue5
python3 -m pip install pymupdf numpy pillow scipy ezdxf
cd web && pnpm install && cd ..

# point the panel at the GPU machine and start a sample apartment
PC_HOST=<gpu-host> ./start_demo.sh a27
```

Then open `http://localhost:5173/?apt=a27` for the walk and `http://localhost:5173/panel` for the developer panel.

Add an apartment from the command line:

```bash
python3 pipeline/run_workflow.py \
  --apt my-apartment \
  --input /path/to/floorplan.pdf \
  --address "Street 1, Warsaw" --building addr-my-apartment \
  --floor 3 --azimuth 90 \
  --mood warm_walnut_boucle \
  --gen-views
```

`--dry-run` runs only the local stages (parse, staging, window view) without the GPU machine.

## Pipeline stages in detail

Each apartment goes through eight stages. Progress is written to `data/apartments/<id>/workflow_run.json` and streamed to the panel.

1. **Intake.** The address is geocoded with OpenStreetMap Nominatim; floor, window direction and style are stored.
2. **Parse the floor plan** (`parse_plan.py` for vector PDFs, `parse_dxf.py` for DWG/DXF, `parse_raster_plan.py` for images). Walls, rooms with areas, doors, windows and the drawn furniture become `plan.json`.
3. **Staging** (`stage_apartment.py`, optional `higgsfield_stage.py`). A zone solver places kitchen, sofa, dining, TV, bed and bathroom fittings for the chosen style and writes `furniture.json`. Generated furniture models are cached, so a rerun costs nothing.
4. **Window view** (`window_view.py`). From the building coordinates, floor height and window azimuth it works out which landmarks are visible and in which direction, then generates matching day and night panoramas (locally with mflux, or in the cloud with fal). It also computes the sun position for the time-of-day slider.
5. **3D export** (`export_for_ue5.py`, runs in Blender on the GPU machine). Builds walls, floors, ceilings, trims, doors, kitchen, furniture, props and the window backdrop, and computes the walkable area.
6. **Unreal build** (`ue5/Scripts/build_apartment_ue5.py`, headless). Imports the models and textures, creates materials and material instances for each finish, lights, cameras and Lumen settings, and exports `ue5_actors.json` for the web app.
7. **Scene review** (`qa_review.py`). Finds overlapping furniture, objects inside walls, z-fighting and floating items, with a position on the plan and a fix hint.
8. **Deploy** (`ue5/Scripts/launch_stream.py`). Starts the signalling server and Unreal in offscreen mode with Remote Control enabled.

After review you can move furniture in `furniture.json` and run `pipeline/rebuild.sh <id>`.

## Repository map

```
pipeline/          Python stages, rebuild and QA helpers
ue5/               Unreal project file, config and editor Python scripts
web/               React + Vite app (buyer view, developer panel) and the Node API in web/server/
mcp/               MCP server for Claude Desktop / Claude Code
pc-bridge/         Job worker for the GPU machine (pc_worker.py) and its client (pc-blender)
data/apartments/   Sample apartments: plan.json, furniture.json, window views, ue_meta/
data/window_views/ Shared window panoramas used when an apartment has none of its own
docs/MASTERCLASS.md Step-by-step tutorial
docs/screenshots/  Images used in the README and the masterclass
start_demo.sh      Starts the stream and the web app for one apartment
```

The sample apartments ship without their source floor plan sheets (those belong to their publishers). `plan.json` and `furniture.json` are enough to rebuild the scene with `pipeline/rebuild.sh <id>`. To run the full pipeline, use your own plan with `--input`.

## Known limitations

- One GPU machine streams one walk at a time. Switching the apartment switches it for every viewer.
- The PDF parser is calibrated on sales sheets with a 0 to 5 m scale bar. Other layouts may need DWG/DXF.
- Ceiling height is not read from the plan; the default is 2.93 m unless the sheet states it.
- The landmark catalogue for window views covers Warsaw.
- The GPU worker and the Unreal scripts assume Windows.
- Photos uploaded with an apartment are stored with it; turning their furniture into 3D models (Tripo through Higgsfield) currently needs the photo crops listed in `higgsfield_spec.json`.
- The panel and MCP parse PDF plans. DXF works from the command line with `--dxf-unit`; convert DWG to DXF first.

## Roadmap

- Several concurrent walks per GPU machine, or an autoscaling pool of cloud instances.
- A landmark catalogue built from OpenStreetMap data, so window views work in any city.
- Ceiling height and window sill detection from the plan.
- A Linux GPU worker.
- Automated tests for the parsers and the staging solver.

## FAQ

**Can I turn a 2D floor plan into a 3D virtual tour automatically?**
Yes. Give it a PDF sales sheet or a DXF drawing and a few photos, and it builds walls, doors, windows and furniture, then publishes a first-person walk you embed with an iframe or share as a link.

**Can I put the walk in a listing on a property portal or social media?**
Yes. Most portals and social networks do not allow iframes, so paste the link instead: it opens the walk full screen on any phone or computer.

**Does the buyer need a gaming PC or a plugin?**
No. Unreal Engine runs on the GPU machine and Pixel Streaming sends video to any modern browser over WebRTC. Mouse to look, W A S D or the on-screen keys to move.

**Which GPU do I need?**
One NVIDIA RTX card runs the whole pipeline and one live walk. The sample apartments were built on an RTX 4060. For production, [SETUP.md](SETUP.md) shows a cloud GPU on AWS.

**Can Claude or another AI agent run it?**
Yes. The MCP server in `mcp/` exposes eight tools (add an apartment, follow the pipeline, read the QA report, publish the walk), so Claude Desktop or Claude Code can drive it in plain language.

**Is it free for commercial use?**
The code is Apache 2.0. Unreal Engine, the AI models and the asset sources have their own terms, listed in [THIRD_PARTY.md](THIRD_PARTY.md).

## Credits

Built by [@brsword21](https://github.com/brsword21). The window-view generator (landmark selection, day and night prompts, local mflux generation) comes from [Zuzanna (@zmichalczyk207)](https://github.com/zmichalczyk207). See [AUTHORS.md](AUTHORS.md).

## Licence

Code is released under the [Apache License 2.0](LICENSE); see [NOTICE](NOTICE) and [AUTHORS.md](AUTHORS.md). Third-party assets, services and tools have their own terms: see [THIRD_PARTY.md](THIRD_PARTY.md). Unreal Engine is not included; you need your own installation under the Epic Games EULA.

Contributions are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md). Security reports: [SECURITY.md](SECURITY.md).
