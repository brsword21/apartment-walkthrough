#!/usr/bin/env python3
"""
Lightweight Blender render & script worker for a GPU machine (LAN, VPN such as Tailscale, or cloud).
Zero external dependencies (Python stdlib only — can be run with Blender's bundled Python).
"""

from __future__ import annotations

import argparse
import glob
import io
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

WORK_ROOT = Path(os.environ.get("PC_WORK_DIR", r"C:\work"))
JOBS_ROOT = WORK_ROOT / "jobs"
JOBS_ROOT.mkdir(parents=True, exist_ok=True)

JOBS = {}
JOBS_LOCK = threading.Lock()
RENDER_SEMAPHORE = threading.Semaphore(1)  # One heavy GPU job at a time


def find_blender() -> str:
    env_bin = os.environ.get("BLENDER_BIN")
    if env_bin and Path(env_bin).exists():
        return env_bin
    in_path = shutil.which("blender")
    if in_path:
        return in_path
    candidates = sorted(
        glob.glob(r"C:\Program Files\Blender Foundation\**\blender.exe", recursive=True),
        reverse=True,
    )
    if candidates:
        return candidates[0]
    raise FileNotFoundError("Could not locate blender.exe. Pass --blender PATH.")


def get_gpu_name() -> str:
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total", "--format=csv,noheader"],
            text=True,
            timeout=3,
            stderr=subprocess.DEVNULL,
        ).strip()
        return out or "unknown"
    except Exception:
        return "unknown"


def get_blender_version(blender_bin: str) -> str:
    try:
        out = subprocess.check_output([blender_bin, "--version"], text=True, timeout=10)
        return out.splitlines()[0].strip() if out else "unknown"
    except Exception as exc:
        return f"error: {exc}"


def build_gpu_helper_script(device: str, samples: int | None, fmt: str | None) -> str:
    lines = [
        "import bpy",
        "scene = bpy.context.scene",
    ]
    if device and device.upper() != "SCENE":
        dev = device.upper()
        if dev == "CPU":
            lines += [
                "if scene.render.engine == 'CYCLES':",
                "    scene.cycles.device = 'CPU'",
                "    print('[pc-worker] Cycles device: CPU', flush=True)",
            ]
        else:
            lines += [
                "if scene.render.engine == 'CYCLES':",
                "    prefs = bpy.context.preferences.addons['cycles'].preferences",
                f"    for backend in ({dev!r}, 'CUDA'):",
                "        try:",
                "            prefs.compute_device_type = backend",
                "            prefs.get_devices()",
                "            gpu_devs = [d for d in prefs.devices if d.type == backend]",
                "            if gpu_devs:",
                "                for d in prefs.devices:",
                "                    d.use = (d.type == backend)",
                "                scene.cycles.device = 'GPU'",
                "                print(f'[pc-worker] Cycles GPU ({backend}):', [d.name for d in gpu_devs], flush=True)",
                "                break",
                "        except Exception as e:",
                "            print(f'[pc-worker] Backend {backend} skipped: {e}', flush=True)",
            ]
    if samples is not None:
        lines += [
            "if scene.render.engine == 'CYCLES':",
            f"    scene.cycles.samples = {int(samples)}",
            f"    print('[pc-worker] Cycles samples set to {int(samples)}', flush=True)",
        ]
    if fmt:
        lines += [
            f"scene.render.image_settings.file_format = {fmt.upper()!r}",
        ]
    return "\n".join(lines) + "\n"


def safe_extract_zip(zip_path: Path, dest_dir: Path) -> None:
    dest_resolved = dest_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            target = (dest_dir / member.filename).resolve()
            if not str(target).startswith(str(dest_resolved)):
                raise ValueError(f"Unsafe path in zip: {member.filename}")
        zf.extractall(dest_dir)


def run_job_thread(job_id: str, cmd: list[str], cwd: Path, env: dict[str, str]) -> None:
    with JOBS_LOCK:
        job = JOBS[job_id]
        job["status"] = "queued"

    with RENDER_SEMAPHORE:
        with JOBS_LOCK:
            if job.get("cancelled"):
                job["status"] = "cancelled"
                return
            job["status"] = "running"
            job["started_at"] = time.time()

        log_path = Path(job["dir"]) / "job.log"
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(cwd),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
            with JOBS_LOCK:
                job["proc"] = proc

            with open(log_path, "w", encoding="utf-8", errors="replace") as lf:
                assert proc.stdout is not None
                for line in proc.stdout:
                    lf.write(line)
                    lf.flush()
                    with JOBS_LOCK:
                        job["logs"].append(line)

            rc = proc.wait()
            with JOBS_LOCK:
                job["returncode"] = rc
                job["finished_at"] = time.time()
                job["proc"] = None
                if job.get("cancelled"):
                    job["status"] = "cancelled"
                elif rc == 0:
                    job["status"] = "done"
                else:
                    job["status"] = "error"
        except Exception as exc:
            with JOBS_LOCK:
                job["logs"].append(f"[pc-worker] ERROR: {exc}\n")
                job["status"] = "error"
                job["returncode"] = -1
                job["finished_at"] = time.time()
                job["proc"] = None


class WorkerHandler(BaseHTTPRequestHandler):
    blender_bin: str = ""
    blender_version: str = ""
    auth_token: str | None = None

    def log_message(self, fmt: str, *args) -> None:
        sys.stdout.write(f"[http] {self.address_string()} - {fmt % args}\n")
        sys.stdout.flush()

    def _check_auth(self) -> bool:
        if not self.auth_token:
            return True
        if self.headers.get("X-Worker-Token") == self.auth_token:
            return True
        self._send_json(401, {"error": "unauthorized"})
        return False

    def _send_json(self, code: int, payload: dict) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _read_body_to_file(self, dest: Path) -> int:
        length = int(self.headers.get("Content-Length", "0"))
        remaining = length
        with open(dest, "wb") as f:
            while remaining > 0:
                chunk = self.rfile.read(min(remaining, 1024 * 1024))
                if not chunk:
                    break
                f.write(chunk)
                remaining -= len(chunk)
        return length - remaining

    def do_GET(self) -> None:
        if not self._check_auth():
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/health":
            with JOBS_LOCK:
                active = sum(1 for j in JOBS.values() if j["status"] in ("queued", "running"))
            self._send_json(
                200,
                {
                    "ok": True,
                    "blender": self.blender_version,
                    "blender_bin": self.blender_bin,
                    "gpu": get_gpu_name(),
                    "active_jobs": active,
                    "work_dir": str(WORK_ROOT),
                },
            )
            return

        parts = [p for p in path.split("/") if p]
        if len(parts) == 3 and parts[0] == "jobs":
            job_id, action = parts[1], parts[2]
            with JOBS_LOCK:
                job = JOBS.get(job_id)
            if not job:
                self._send_json(404, {"error": "job not found"})
                return

            if action == "status":
                offset = int(qs.get("offset", ["0"])[0])
                out_dir = Path(job["out_dir"])
                files = sorted(
                    str(p.relative_to(out_dir)).replace("\\", "/")
                    for p in out_dir.rglob("*")
                    if p.is_file()
                )
                with JOBS_LOCK:
                    new_lines = job["logs"][offset:]
                    next_offset = len(job["logs"])
                    payload = {
                        "job_id": job_id,
                        "status": job["status"],
                        "returncode": job.get("returncode"),
                        "next_offset": next_offset,
                        "logs": "".join(new_lines),
                        "files": files,
                    }
                self._send_json(200, payload)
                return

            if action == "download":
                out_dir = Path(job["out_dir"])
                files = sorted(p for p in out_dir.rglob("*") if p.is_file())
                if not files:
                    self._send_json(404, {"error": "no output files produced"})
                    return
                if len(files) == 1:
                    target = files[0]
                    size = target.stat().st_size
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length", str(size))
                    self.send_header("X-Filename", target.name)
                    self.send_header("X-Is-Zip", "0")
                    self.end_headers()
                    with open(target, "rb") as f:
                        shutil.copyfileobj(f, self.wfile, 1024 * 1024)
                    return
                # Multiple files -> pack as zip in memory/temp file
                zip_out = Path(job["dir"]) / "result.zip"
                with zipfile.ZipFile(zip_out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                    for fp in files:
                        zf.write(fp, fp.relative_to(out_dir))
                size = zip_out.stat().st_size
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Length", str(size))
                self.send_header("X-Filename", f"{job_id}_out.zip")
                self.send_header("X-Is-Zip", "1")
                self.end_headers()
                with open(zip_out, "rb") as f:
                    shutil.copyfileobj(f, self.wfile, 1024 * 1024)
                return

        self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:
        if not self._check_auth():
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        parts = [p for p in path.split("/") if p]
        if len(parts) == 3 and parts[0] == "jobs" and parts[2] == "cancel":
            job_id = parts[1]
            with JOBS_LOCK:
                job = JOBS.get(job_id)
                if not job:
                    self._send_json(404, {"error": "job not found"})
                    return
                job["cancelled"] = True
                proc = job.get("proc")
            if proc is not None:
                try:
                    proc.terminate()
                except Exception:
                    pass
            self._send_json(200, {"ok": True, "job_id": job_id})
            return

        if path not in ("/jobs/render", "/jobs/script"):
            self._send_json(404, {"error": "not found"})
            return

        job_id = time.strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:6]
        job_dir = JOBS_ROOT / job_id
        in_dir = job_dir / "in"
        out_dir = job_dir / "out"
        in_dir.mkdir(parents=True, exist_ok=True)
        out_dir.mkdir(parents=True, exist_ok=True)

        filename = Path(qs.get("filename", ["upload.bin"])[0]).name
        upload_path = in_dir / filename
        self._read_body_to_file(upload_path)

        if filename.lower().endswith(".zip"):
            try:
                safe_extract_zip(upload_path, in_dir)
                upload_path.unlink(missing_ok=True)
            except Exception as exc:
                self._send_json(400, {"error": f"bad zip: {exc}"})
                return

        device = qs.get("device", ["OPTIX"])[0]
        samples_raw = qs.get("samples", [None])[0]
        samples = int(samples_raw) if samples_raw else None
        fmt = qs.get("format", [None])[0]

        helper_path = job_dir / "_pc_gpu_helper.py"
        helper_path.write_text(build_gpu_helper_script(device, samples, fmt), encoding="utf-8")

        env = os.environ.copy()
        env["PC_OUT_DIR"] = str(out_dir)
        env["PC_IN_DIR"] = str(in_dir)
        env["PYTHONIOENCODING"] = "utf-8"

        if path == "/jobs/render":
            blend_rel = qs.get("blend", [None])[0]
            if blend_rel:
                blend_path = (in_dir / blend_rel).resolve()
            else:
                blends = sorted(in_dir.rglob("*.blend"))
                if not blends:
                    self._send_json(400, {"error": "no .blend file found in upload"})
                    return
                blend_path = blends[0]

            out_prefix = str(out_dir / "frame_####")
            cmd = [
                self.blender_bin,
                "-b",
                str(blend_path),
                "-P",
                str(helper_path),
                "-o",
                out_prefix,
            ]
            if fmt:
                cmd += ["-F", fmt.upper()]

            if qs.get("anim", ["0"])[0] == "1":
                if "start" in qs:
                    cmd += ["-s", qs["start"][0]]
                if "end" in qs:
                    cmd += ["-e", qs["end"][0]]
                cmd.append("-a")
            else:
                frame = qs.get("frame", ["1"])[0]
                cmd += ["-f", frame]

        else:  # /jobs/script
            script_rel = qs.get("script", [None])[0]
            if script_rel:
                script_path = (in_dir / script_rel).resolve()
            else:
                pys = sorted(in_dir.rglob("*.py"))
                if not pys:
                    self._send_json(400, {"error": "no .py script found in upload"})
                    return
                script_path = pys[0]

            blend_rel = qs.get("blend", [None])[0]
            cmd = [self.blender_bin, "-b"]
            if blend_rel:
                cmd.append(str((in_dir / blend_rel).resolve()))
            else:
                blends = sorted(in_dir.rglob("*.blend"))
                if blends:
                    cmd.append(str(blends[0]))
            cmd += ["-P", str(helper_path), "-P", str(script_path)]

            extra = qs.get("extra", [None])[0]
            if extra:
                cmd += ["--"] + json.loads(extra)

        with JOBS_LOCK:
            JOBS[job_id] = {
                "id": job_id,
                "status": "queued",
                "dir": str(job_dir),
                "out_dir": str(out_dir),
                "logs": [f"[pc-worker] Starting job {job_id}\n", f"[pc-worker] CMD: {' '.join(cmd)}\n"],
                "proc": None,
                "returncode": None,
                "cancelled": False,
            }

        t = threading.Thread(target=run_job_thread, args=(job_id, cmd, in_dir, env), daemon=True)
        t.start()
        self._send_json(202, {"job_id": job_id})


def main() -> None:
    parser = argparse.ArgumentParser(description="GPU machine Blender worker (HTTP)")
    parser.add_argument("--host", default=os.environ.get("PC_HOST") or "127.0.0.1", help="Bind IP (default: $PC_HOST, else 127.0.0.1; use the machine's LAN or VPN IP to accept jobs from the panel server)")
    parser.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765)")
    parser.add_argument("--blender", default=None, help="Path to blender.exe")
    parser.add_argument("--token", default=os.environ.get("PC_WORKER_TOKEN"), help="Optional shared token")
    args = parser.parse_args()

    blender_bin = args.blender or find_blender()
    blender_ver = get_blender_version(blender_bin)

    WorkerHandler.blender_bin = blender_bin
    WorkerHandler.blender_version = blender_ver
    WorkerHandler.auth_token = args.token

    server = ThreadingHTTPServer((args.host, args.port), WorkerHandler)
    print("==========================================", flush=True)
    print(f" PC Blender Worker listening on http://{args.host}:{args.port}", flush=True)
    print(f" Blender : {blender_ver}", flush=True)
    print(f" GPU     : {get_gpu_name()}", flush=True)
    print(f" Workdir : {WORK_ROOT}", flush=True)
    print("==========================================", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[pc-worker] Shutting down.", flush=True)
        server.server_close()


if __name__ == "__main__":
    main()
