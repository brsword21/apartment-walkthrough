# Setup

What to do once, so that you can then add apartments one after another, from the panel or straight from Claude.

The same click-by-click guide is built into the panel at `/panel/setup` (the "Setup guide" button).

## How it works

```
Panel (/panel) or Claude (MCP)            Panel server (web/)                  GPU machine
  address, floor, windows, plan, style --> API :4000, job queue          -->   Blender 5.3 (3D scene)
                                           pipeline/run_workflow.py            Unreal Engine 5.8 (lighting, walk)
  buyer view (/?apt=<id>)             <--  video stream from UE (WebRTC) <--   Pixel Streaming 2
```

Each apartment goes through these stages in order:

1. Intake: the address is turned into coordinates (OpenStreetMap).
2. Floor plan.
3. Staging.
4. Window view.
5. 3D scene.
6. Unreal build.
7. Review.
8. Publishing.

This usually takes about 12 minutes.

## 1. Hardware and accounts

| What | Why | Minimum |
|---|---|---|
| Windows PC with an NVIDIA RTX GPU | Blender, Unreal, stream encoding | RTX 4060 8 GB, 32 GB RAM, 200 GB SSD |
| Panel server (Mac, Linux or the same PC) | panel, API, job queue | Node 22, pnpm, Python 3.10+ |
| Network between them | jobs to the PC and the stream | same LAN; for remote access a VPN such as Tailscale or WireGuard |
| mflux on an Apple Silicon Mac (`brew install uv && uv tool install --upgrade mflux`) | window panoramas for an address, generated locally (Z-Image Turbo) | free; the first run downloads the model weights (several GB) |
| fal.ai account (`FAL_KEY`, production only) | the same panoramas from a cloud model (`--view-backend fal`) | about $0.30 per apartment |
| Sketchfab account (API key) | props for staging (books, tableware, plants) | free; only CC BY and CC0 models |
| Higgsfield account (optional) | custom furniture generated from photos | the Starter plan covers a few apartments |

Walk latency is about 0.1 s on the same network and about 0.2 s over the internet. For a public walk embedded on a sales website, put the GPU machine in the cloud close to the buyers (for example AWS g5 or g6). One machine serves one walk at a time.

## 2. Cloud GPU (production)

In production the walks are rendered by a GPU instance on AWS. The steps below use Frankfurt (eu-central-1); pick the region closest to your buyers.

1. **GPU quota.** A new AWS account has a quota of 0, so request it first: Service Quotas › Amazon EC2 › "Running On-Demand G and VT instances" › Request increase › 8. The answer arrives by e-mail, usually within a few hours to two days.
2. **Instance.** EC2 › Launch instance:
   - name `archviz-gpu`;
   - AMI from AWS Marketplace "NVIDIA RTX Virtual Workstation WinServer 2022" (NVIDIA drivers included);
   - type `g5.2xlarge` (NVIDIA A10G 24 GB, 8 vCPU, 32 GB RAM);
   - a new `.pem` key pair;
   - 200 GiB gp3 disk.
3. **Firewall (security group):**

   | Type | Port | Source | Why |
   |---|---|---|---|
   | RDP | 3389 | your IP | remote desktop |
   | TCP | 8765 | panel server IP | jobs |
   | TCP | 30010–30020 | panel server IP | camera control |
   | TCP | 80, 8080, 8888 | anywhere | stream signalling |
   | UDP | 49152–65535 | anywhere | walk video (WebRTC) |

4. **Static address:** Elastic IPs › Allocate › Associate with `archviz-gpu`. This is your `PC_HOST`.
5. **Remote desktop:** Connect › RDP client › Get password (upload the `.pem`) › Download remote desktop file.
6. **Cost:** the hourly price is shown when you pick the instance type. When nobody is watching walks, stop the instance (Instance state › Stop); you then pay only for the disk.
7. **When to add a TURN server:** if some buyers cannot connect to the video (corporate networks). The Pixel Streaming infrastructure includes one.

One machine runs one walk at a time. More parallel walks need more instances.

## 3. Software on the GPU machine (once)

1. Install **Unreal Engine 5.8** from the Epic Games Launcher. The project enables the Pixel Streaming 2 and Remote Control plugins (see `ue5/ArchVizUE5.uproject`). If you install it somewhere other than `C:\Program Files\Epic Games\UE_5.8`, set the `UE_ROOT` environment variable on this machine to the install folder.
2. Install **Blender 5.3** (`C:\Program Files\Blender Foundation\Blender 5.3`).
3. Install **Python 3.11** and **Node 22** (`C:\tools\nodejs`), then the Pixel Streaming 2 signalling server in `C:\work\ue5\ps_infra\SignallingWebServer` (from Epic's `PixelStreamingInfrastructure` repository, UE5.8 branch).
4. Copy the project: `ue5\` from this repository to `C:\work\ue5\ArchVizUE5\` and `ue5\Scripts\` to `C:\work\ue5\Scripts\`.
5. Start the job worker from `pc-bridge\pc_worker.py`:
   ```
   python pc_worker.py --host 0.0.0.0 --port 8765 --token <make-up-a-long-token>
   ```
   Ideally as a Windows startup task (Task Scheduler, "At log on").
6. In Blender enable the **Blender MCP** add-on and enter your Sketchfab API key there. The key stays on the PC; `pipeline/sketchfab_fetch.py` downloads models through that add-on.
7. Open these ports in the firewall for your LAN or VPN:
   - 8765: jobs;
   - 8080 and 8888: signalling server;
   - 30010 and 30020: Remote Control;
   - UDP for WebRTC.

## 4. Panel server (once)

```bash
git clone https://github.com/brsword21/apartment-walkthrough.git archviz-ue5
cd archviz-ue5
python3 -m pip install pymupdf numpy pillow scipy ezdxf
cp pc-bridge/pc-blender /usr/local/bin/pc-blender     # job client for the GPU machine
cd web && pnpm install
```

Put the environment variables in `web/.env.local`. The API loads it on `pnpm dev`, and the file is in `.gitignore`.

| Variable | Example | Meaning |
|---|---|---|
| `PC_HOST` | `192.0.2.10` | address of the GPU machine |
| `PC_WORKER_HOST` | `192.0.2.10` | the same address, read by the `pc-blender` client |
| `PC_WORKER_TOKEN` | a long random string | the same value as the worker's `--token`, read by `pc-blender` |
| `FAL_KEY` | from the fal.ai dashboard | production only: window views from the cloud model (`WINDOW_VIEW_BACKEND=fal`); locally mflux generates them for free |
| `FAL_KEY_FILE` | `~/.config/archviz/fal_key` | alternative to `FAL_KEY`: path to a file (chmod 600) that holds the key |
| `NOMINATIM_USER_AGENT` | `my-company-archviz/1.0 (contact@example.com)` | identifies your install to OpenStreetMap Nominatim when an address is geocoded; their usage policy asks for a contact |
| `WINDOW_VIEW_BACKEND` | `mflux` or `fal` | which generator to use for window views |
| `APT_ID` | `a27` | apartment that starts in the walk |
| `PC_BLENDER_BIN` | `/usr/local/bin/pc-blender` | path to the job client, if it is not on `PATH` |
| `HIGGSFIELD_API_KEY`, `HIGGSFIELD_API_SECRET` | from the Higgsfield dashboard | optional: generated furniture |
| `MFLUX_BIN`, `MFLUX_MODEL` | `mflux-generate-z-image-turbo` | optional: override the local window view generator |
| `API_HOST` | `127.0.0.1` | interface the API listens on; the default keeps it on this machine. `0.0.0.0` opens it to the network (no authentication: only behind a firewall or VPN) |
| `API_PORT`, `PC_WORKER_PORT`, `UE_RC_PORT`, `UE_RC_WS_PORT`, `UE_PS_PORT` | `4000`, `8765`, `30010`, `30020`, `8080` | optional: non-default ports |

Start: `pnpm dev` in `web/`. Panel: `http://<server>:5173/panel`, buyer view: `http://<server>:5173/?apt=<id>`.

To check that everything can see each other, run `pc-blender status`. It should print `ONLINE`, the GPU model and Blender 5.3.

## 5. Claude (MCP, optional)

With this you can add apartments with one sentence in Claude, without the panel. Guide and tool list: [`mcp/README.md`](mcp/README.md). In short:

```bash
cd mcp && npm install
claude mcp add archviz -e ARCHVIZ_API=http://<server>:4000 -e ARCHVIZ_PUBLIC_URL=http://<server>:5173/ -- node /path/to/archviz-ue5/mcp/server.mjs
```

Example prompt: "Add an apartment: Street 1, Warsaw, floor 3, windows facing east, plan ~/Downloads/unit-12.pdf, style warm minimalism. Tell me when it is ready and show me the review notes."

## 6. Production: one apartment after another

1. **New apartment:** the "New apartment" button in the panel, or `create_apartment` in Claude. You provide:
   - the address;
   - the floor;
   - the direction of the main windows;
   - the floor plan (a PDF sales sheet or DWG/DXF from the architect);
   - optionally photos or renders and a style description.
2. **Pipeline:** the stages run on their own, one after another. The panel shows which one is running, how long is left and what each finished stage did.
3. **Review:** after the build an automatic review lists fixes with their position on the plan. Fix red and yellow ones before publishing (move a piece of furniture in `data/apartments/<id>/furniture.json`, then run `pipeline/rebuild.sh <id>`); grey ones are cosmetic.
4. **Publishing:** "Publish and open" switches the walk to this apartment, and "Copy embed code" copies a ready snippet. Paste it on the apartment page:
   ```html
   <iframe src="https://<server>/?apt=<id>" allow="fullscreen; autoplay" style="width:100%;aspect-ratio:16/9;border:0"></iframe>
   ```
5. **Licences:** the panel lists the authors of CC BY models used in the scene. Show that list on the apartment page (for example in the footer of the walk). See [THIRD_PARTY.md](THIRD_PARTY.md).

## 7. Useful commands

| Command | What it does |
|---|---|
| `python3 pipeline/run_workflow.py --apt <id> --address "<address>" --building addr-<id> --floor 3 --azimuth 90 --input plan.pdf --gen-views` | the whole pipeline from the command line |
| `pipeline/rebuild.sh <id>` | rebuild the scene after furniture changes (about 10 min, stops the stream) |
| `pipeline/walk_grid.sh <id> 20` | recompute the walk collision grid (1 min) |
| `pipeline/qa_review.sh <id>` | run the scene review again (30 s) |
| `node pipeline/stream_shots.mjs <id> <folder> all` | screenshots from every walk camera |
| `python3 pipeline/plan_sheet.py data/apartments/<id>` | render the source sheet for the plan sketch in the buyer view |

## 8. Known limitations

- One GPU machine is one live walk at a time. Switching the apartment switches it for everyone watching. More apartments at once need more instances (for example in the cloud).
- Reading a plan from PDF is calibrated on sales sheets with a 0 to 5 m scale bar. A different layout may need DWG/DXF.
- The plan does not state ceiling height: the default is 2.93 m if the sheet does not give it.
- Sketchfab models are in the repository only as a list (`props/props_manifest.json`); the files are downloaded on the GPU machine.
