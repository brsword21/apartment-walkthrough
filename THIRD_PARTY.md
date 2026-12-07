# Third-party software, assets and services

The code in this repository is licensed under the Apache License 2.0 (see [LICENSE](LICENSE)). This file lists what the project depends on or ships that comes from someone else, and what you need to do to comply. When in doubt, the original licence text wins over this summary.

## External tools (not included)

| Tool | Licence | Notes |
|---|---|---|
| Unreal Engine 5.8 (Epic Games) | [Unreal Engine EULA](https://www.unrealengine.com/eula) | The repository ships only a project file, config files and Python scripts that drive the editor. It contains no Engine Code and no engine binaries. Install Unreal Engine yourself through the Epic Games Launcher and follow the EULA and Epic's current licensing terms for your use case (for example, non-game commercial use by larger companies may require a paid seat). Plugins used: Pixel Streaming 2, Remote Control, Python Editor Script Plugin, Editor Scripting Utilities, Sun Position, Sequencer Scripting. |
| Pixel Streaming Infrastructure (Epic Games) | MIT | Signalling server and the `@epicgames-ps/lib-pixelstreamingfrontend-ue5.7` frontend library, from [EpicGamesExt/PixelStreamingInfrastructure](https://github.com/EpicGamesExt/PixelStreamingInfrastructure). |
| Blender 5.3 | GPL-2.0-or-later | Used as an external program on the GPU machine. Scripts that run inside Blender (`pipeline/export_for_ue5.py`, `pipeline/qa_review.py`, `pipeline/walk_grid.py`, `pipeline/sketchfab_fetch.py`) use the `bpy` API; Apache-2.0 is compatible with GPL-3.0, so distributing them together with Blender (GPL-2.0-or-later) makes the combination GPL-3.0. |
| Blender MCP add-on (`blender_mcp`) | MIT (verify the version you install) | Used by `pipeline/sketchfab_fetch.py` to download Sketchfab models inside Blender. |
| mflux | MIT | Local image generation on Apple Silicon for window views. |
| PyMuPDF | AGPL-3.0 or commercial (Artifex) | Installed by the user (`pip install pymupdf`), used to read PDF floor plans. If you offer a modified version of this project as a network service, check your AGPL obligations or buy a commercial PyMuPDF licence. |

Other runtime dependencies (React, Vite, Tailwind CSS, lucide-react, the MCP SDK, zod, numpy, scipy, Pillow, ezdxf) are installed from npm or PyPI under their own permissive licences. See `web/package.json`, `mcp/package.json` and the `pip install` line in SETUP.md.

## Fonts

The web app loads Inter, Geist and Geist Mono from Google Fonts (SIL Open Font License 1.1). Loading fonts from Google sends visitor IP addresses to Google; self-host the fonts if that matters for your deployment.

## Assets included in this repository

### Textures: ambientCG (CC0 1.0)

`data/apartments/a27/public/textures/` and `data/apartments/a210/public/textures/` contain 52 downscaled materials from [ambientCG](https://ambientcg.com), released under CC0 1.0. The folder name is the ambientCG material id. `cane001` was generated procedurally by the project authors and is licensed under Apache-2.0 like the code. The pipeline also downloads ambientCG materials at build time (`pipeline/export_for_ue5.py`).

### Artwork: Cleveland Museum of Art Open Access (CC0 1.0)

Images in `data/apartments/loft/props/art/` (and the `*_crop.jpg` versions) come from the [Cleveland Museum of Art Open Access](https://www.clevelandart.org/open-access) collection, released under CC0. Credit is not required but is given here:

| File | Artwork | Source |
|---|---|---|
| `art_dining_large.jpg` | Ogata Kōrin, *Chrysanthemums by a Stream*, c. 1715–30 | https://clevelandart.org/art/1958.206.2 |
| `art_dining_large_alt.jpg` | Kaihō Yūshō, *Winter and Summer Flowers*, c. 1600 | https://clevelandart.org/art/1987.40.2 |
| `art_hall_pair_a.jpg` | Katsushika Hokusai, *South Wind, Clear Sky*, from *Thirty-Six Views of Mount Fuji* | https://clevelandart.org/art/1930.189 |
| `art_hall_pair_b.jpg` | Katsushika Hokusai, *Rain Below the Mountain*, from *Thirty-Six Views of Mount Fuji* | https://clevelandart.org/art/1940.1002 |
| `art_bedroom.jpg` | Piet Mondrian, *Chrysanthemum* | https://clevelandart.org/art/1958.38 |
| `art_living_mondrian.jpg` | Piet Mondrian, *Composition with Red, Yellow, and Blue* | https://clevelandart.org/art/1967.215 |
| `art_living_freundlich.jpg` | Otto Freundlich, *Composition* | https://clevelandart.org/art/1992.277 |

`art_wc_crop.jpg` (in the same folder), `data/apartments/a27/art/art1.jpg` and `data/apartments/a210/art/art1.jpg` are crops of the Otto Freundlich image. `art_bedroom_panel_crop.jpg` is a crop of the Kaihō Yūshō screen.

### AI-generated images

These images were generated with AI models. Depending on the jurisdiction, such images may not be protected by copyright; they are provided as they are, and each provider's terms apply to how they were made.

| Files | Generator |
|---|---|
| `data/window_views/warsaw_*.jpg` and their identical copies: everything in `data/apartments/a27/window_views/` and `data/apartments/a210/window_views/`, plus `warsaw_park_*` and `warsaw_*_old` in `data/apartments/loft/window_views/` | AI image model; the embedded C2PA manifest is signed by Google |
| `data/apartments/loft/window_views/warsaw_day_fal.jpg`, `warsaw_night_fal.jpg`, `data/window_views/loft/*` | `fal-ai/nano-banana-pro` and `fal-ai/nano-banana-pro/edit` on fal.ai |
| `data/apartments/loft/window_views/warsaw_day.jpg`, `warsaw_night.jpg` | Z-Image Turbo (4-bit) through mflux |
| `data/apartments/loft/higgsfield_assets/textures/tex_*.jpg` | Higgsfield image generation |

The landmark selection and prompt logic in `pipeline/window_view.py` is adapted from code by Zuzanna ([@zmichalczyk207](https://github.com/zmichalczyk207)), who also made the two mflux panoramas listed above. See [AUTHORS.md](AUTHORS.md).

### Renders

`web/public/gallery/` contains stills rendered by this project in Unreal Engine. Some of them show third-party props listed below; keep the attribution with them if you reuse the images.

## Assets downloaded by the user (not included)

### Sketchfab models (CC BY 4.0)

`data/apartments/*/props/props_manifest.json` lists the Sketchfab models used for props, with author, title, URL and licence for each. All listed models are "CC Attribution". The model files are not in the repository: `pipeline/sketchfab_fetch.py` downloads them with your own Sketchfab account and API key.

CC BY requires attribution wherever you show the result, including a public walk: name the author, the model title, link to the model and state the licence. The developer panel builds this list for each apartment; put it next to the embedded walk.

### Poly Haven (CC0 1.0)

Plants, vases, food and other small props listed under `polyhaven` in the props manifest, plus HDRIs and textures, are downloaded from [Poly Haven](https://polyhaven.com) at build time and cached on the GPU machine. CC0, no attribution required.

### Higgsfield and Tripo 3D models

Furniture generated with Higgsfield (image to 3D) is listed in `higgsfield_assets/higgsfield_manifest.json`, but the GLB files are not included and the download links are removed. Regenerate them with your own account; outputs are subject to the provider's terms.

## Services

| Service | Terms | What the code does |
|---|---|---|
| OpenStreetMap Nominatim | [Usage policy](https://operations.osmfoundation.org/policies/nominatim/), data under ODbL | Geocodes one address per apartment (`pipeline/window_view.py`). The policy allows at most 1 request per second, requires an identifying User-Agent (set a value with your contact, not a library default), asks you to cache results and discourages bulk geocoding. Building coordinates stored in `window_view.json` come from OpenStreetMap: credit "© OpenStreetMap contributors" where you show them. For heavy use, run your own Nominatim instance. |
| fal.ai | fal terms of service and the licence of each model | Optional cloud backend for window views (`FAL_KEY`). |
| Z-Image Turbo | Apache-2.0 for [Tongyi-MAI/Z-Image-Turbo](https://huggingface.co/Tongyi-MAI/Z-Image-Turbo) | The default local model is the 4-bit conversion [filipstrand/Z-Image-Turbo-mflux-4bit](https://huggingface.co/filipstrand/Z-Image-Turbo-mflux-4bit), whose model card declares a different licence ("other", tongyi-qianwen-license). Verify which terms apply before commercial use, or point `MFLUX_MODEL` at the Apache-2.0 weights. |
| Higgsfield | Higgsfield terms of service | Optional furniture generation (`HIGGSFIELD_API_KEY`, `HIGGSFIELD_API_SECRET`). |
| Sketchfab | Sketchfab terms of use and each model's licence | Prop downloads (see above). |
| Google Fonts | Google Fonts terms | Web fonts (see above). |
