"""Extra QA camera shots (plan coordinates in metres) -> extra_cameras.json in UE space, used by stream_shots.mjs."""
import json, math
from pathlib import Path
D = Path(__file__).resolve().parent
plan = json.loads((D / "plan.json").read_text())
CX, CY = plan["size_m"][0] / 2, plan["size_m"][1] / 2
def ue(p): return [100 * (p[0] - CX), 100 * (p[1] - CY), 100 * p[2]]
CAMS = {
    "x_coffee": ([7.25, 4.6, 1.7], [7.25, 5.6, 0.35], 22),
    "x_credenza": ([6.8, 4.9, 1.25], [6.8, 6.9, 0.8], 20),
    "x_kitchen_counter": ([5.6, 3.6, 1.5], [3.9, 3.6, 1.0], 18),
    "x_dining_wall": ([6.9, 5.0, 1.5], [6.9, 0.8, 1.4], 18),
    "x_hall": ([2.9, 6.6, 1.5], [2.3, 5.4, 1.1], 16),
    "x_hall_art": ([2.2, 5.6, 1.5], [2.2, 7.1, 1.45], 16),
    "x_bed_side": ([8.9, 8.3, 1.5], [6.6, 9.9, 0.7], 18),
    "x_bed_credenza": ([7.2, 9.3, 1.4], [7.2, 7.4, 0.8], 18),
    "x_bath_vanity": ([2.5, 9.1, 1.5], [2.5, 7.4, 1.0], 16),
    "x_armchair": ([7.4, 4.9, 1.45], [5.3, 6.3, 0.7], 18),
    "x_loggia": ([10.5, 7.2, 1.5], [10.45, 3.6, 0.5], 18),
    "x_wardrobe": ([8.3, 9.0, 1.45], [5.5, 9.8, 1.3], 16),
}
out = []
for n, (pos, tgt, lens) in CAMS.items():
    p, t = ue(pos), ue(tgt)
    d = [t[i] - p[i] for i in range(3)]
    yaw = math.degrees(math.atan2(d[1], d[0])); pitch = math.degrees(math.atan2(d[2], math.hypot(d[0], d[1])))
    out.append({"name": n, "location": [round(v, 1) for v in p], "rotation": [round(pitch, 2), round(yaw, 2), 0.0], "lens_mm": lens, "aperture": 5.6})
(D / "extra_cameras.json").write_text(json.dumps(out, indent=1))
print(len(out))
