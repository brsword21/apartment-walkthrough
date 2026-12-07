"""Developer sheet for the sketch in the buyer's mini-map: the floor-plan page (PDF) as an image + a conversion from plan
metres to PDF points, so the original can show "you are here" and clickable rooms.

  python3 pipeline/plan_sheet.py data/apartments/loft

Reads floorplan.pdf and plan.json, writes plan_sheet.png (2 px per PDF point) and plan_sheet.json. The conversion reproduces
the cropping from pipeline/parse_raster_plan.py (0–5 m scale bar, plan area, load-bearing wall outline).
"""
import json
import sys
from pathlib import Path

import fitz
import numpy as np

apt = Path(sys.argv[1])
pdf = apt / "floorplan.pdf"
doc = fitz.open(pdf)
page = doc[0]
W_pt, H_pt = page.rect.width, page.rect.height

# reproduce the calibration from parse_raster_plan.py (300 dpi)
dpi = 300
scale = dpi / 72.0
pix = page.get_pixmap(dpi=dpi)
arr = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3]
sb = arr[int(452 * scale) : int(466 * scale), int(42 * scale) : int(215 * scale)]
dark = sb.mean(axis=2) < 120
bar_row = int(np.argmax(dark.sum(axis=1)))
xs_bar = np.where(dark[bar_row])[0] + int(42 * scale)
ppm = float(xs_bar[-1] - xs_bar[0]) / 5.0 if len(xs_bar) > 20 else 118.4
roi_y0, roi_x0 = int(72 * scale), int(120 * scale)
roi = arr[roi_y0 : int(408 * scale), roi_x0 : int(488 * scale)]
R, G, B = roi[:, :, 0].astype(int), roi[:, :, 1].astype(int), roi[:, :, 2].astype(int)
burg = (R > 50) & (R < 140) & (G < 58) & (B > 22) & (B < 92) & ((R - G) > 32)
ys, xs = np.where(burg)
pad = int(round(0.5 * ppm))
cx0, cy0 = max(0, int(xs.min()) - pad), max(0, int(ys.min()) - pad)

# plan metres -> PDF points: pt = (m * ppm + roi + crop) / scale
k = ppm / scale
ox = (roi_x0 + cx0) / scale
oy = (roi_y0 + cy0) / scale
plan = json.loads((apt / "plan.json").read_text())
check = abs(round(ppm / scale, 3) - plan.get("scale_pt_per_m", 0)) < 0.05

page.get_pixmap(matrix=fitz.Matrix(2, 2)).save(str(apt / "plan_sheet.png"))
(apt / "plan_sheet.json").write_text(json.dumps({
    "image": "plan_sheet.png", "page_pt": [round(W_pt, 2), round(H_pt, 2)], "px_per_pt": 2,
    "m_to_pt": {"k": round(k, 4), "ox": round(ox, 3), "oy": round(oy, 3)},
    "scale_matches_plan": check, "source": pdf.name,
}, indent=1))
print("page", W_pt, H_pt, "k", round(k, 3), "plan scale", plan.get("scale_pt_per_m"), "ok" if check else "MISMATCH", "origin", round(ox, 1), round(oy, 1))
