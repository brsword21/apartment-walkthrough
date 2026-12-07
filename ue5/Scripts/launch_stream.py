"""Detached launcher for Pixel Streaming 2 SignallingWebServer + UE 5.8 -game -RenderOffscreen on RTX 4060 PC.

Runs via pc-blender and exits cleanly in ~6 seconds while both services stay alive
in detached Windows process groups with logs written to C:\\work\\ue5\\logs\\.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

IN = Path(os.environ.get("PC_IN_DIR", "."))
OUT = Path(os.environ.get("PC_OUT_DIR", "out"))
OUT.mkdir(parents=True, exist_ok=True)

argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
ACTION = argv[argv.index("--action") + 1] if "--action" in argv else "start"
APT_ID = argv[argv.index("--apt") + 1] if "--apt" in argv else "a27"

NODE_BIN = Path(os.environ.get("NODE_BIN", r"C:\tools\nodejs\node.EXE"))
PS_DIR = Path(r"C:\work\ue5\ps_infra\SignallingWebServer")
PS_INDEX = PS_DIR / "dist" / "index.js"
# UE_ROOT = Unreal Engine install folder on the PC (default: the Epic Games Launcher location)
UE_ROOT = Path(os.environ.get("UE_ROOT", r"C:\Program Files\Epic Games\UE_5.8"))
UE_EDITOR = UE_ROOT / "Engine" / "Binaries" / "Win64" / "UnrealEditor.exe"
UPROJECT = Path(r"C:\work\ue5\ArchVizUE5\ArchVizUE5.uproject")
LOGS_DIR = Path(r"C:\work\ue5\logs")
LOGS_DIR.mkdir(parents=True, exist_ok=True)
PID_FILE = LOGS_DIR / "stream_pids.json"

# Sync config files if launched as folder bundle
for rel in ("ArchVizUE5.uproject", "Config/DefaultEngine.ini", "Config/DefaultGame.ini", "Config/DefaultRemoteControl.ini"):
    src = IN / rel
    if src.exists():
        dst = UPROJECT.parent / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        print(f"[launcher] Synced {rel} -> {dst}", flush=True)

DETACHED = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS


def port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.25):
            return True
    except OSError:
        return False


def stop_existing() -> None:
    if PID_FILE.exists():
        try:
            pids = json.loads(PID_FILE.read_text(encoding="utf-8"))
            for k in ("ue_pid", "sig_pid"):
                pid = pids.get(k)
                if pid:
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)
                    print(f"[launcher] Killed previous {k}={pid}", flush=True)
        except Exception as e:
            print(f"[launcher] pid cleanup note: {e}", flush=True)
    # Also ensure no stale UnrealEditor running ArchVizUE5
    subprocess.run(["taskkill", "/F", "/IM", "UnrealEditor.exe"], capture_output=True)
    time.sleep(1.5)


def inspect_sig_help() -> str:
    try:
        r = subprocess.run([str(NODE_BIN), str(PS_INDEX), "--help"], cwd=str(PS_DIR), capture_output=True, text=True, timeout=10)
        return (r.stdout or "") + "\n" + (r.stderr or "")
    except Exception as e:
        return str(e)


if ACTION == "stop":
    stop_existing()
    (OUT / "status.json").write_text(json.dumps({"stopped": True}), encoding="utf-8")
    sys.exit(0)

if ACTION == "status":
    info = {
        "port_8080_signalling": port_open(8080),
        "port_8888_streamer": port_open(8888),
        "port_30010_rc_http": port_open(30010),
        "port_30020_rc_ws": port_open(30020),
        "pids": json.loads(PID_FILE.read_text(encoding="utf-8")) if PID_FILE.exists() else {},
    }
    for name in ("signalling.log", "ue5_game.log"):
        lp = LOGS_DIR / name
        if lp.exists():
            info[name + "_tail"] = lp.read_text(encoding="utf-8", errors="replace").splitlines()[-30:]
    print(json.dumps(info, indent=2), flush=True)
    (OUT / "status.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    sys.exit(0)

# ACTION == "start"
stop_existing()

help_txt = inspect_sig_help()
print("[launcher] SignallingWebServer --help excerpt:", flush=True)
for line in help_txt.splitlines()[:25]:
    print("  " + line, flush=True)

# Pick flags supported by UE5.7 PixelStreamingInfrastructure SignallingWebServer
sig_cmd = [str(NODE_BIN), str(PS_INDEX)]
if "--serve" in help_txt:
    sig_cmd.append("--serve")
if "--player_port" in help_txt:
    sig_cmd += ["--player_port", "8080"]
elif "--http_port" in help_txt:
    sig_cmd += ["--http_port", "8080"]
if "--streamer_port" in help_txt:
    sig_cmd += ["--streamer_port", "8888"]
if "--http_root" in help_txt:
    www_dir = PS_DIR / "www"
    if www_dir.exists():
        sig_cmd += ["--http_root", str(www_dir)]

sig_log_path = LOGS_DIR / "signalling.log"
sig_log = open(sig_log_path, "wb")
sig_proc = subprocess.Popen(
    sig_cmd,
    cwd=str(PS_DIR),
    stdin=subprocess.DEVNULL,
    stdout=sig_log,
    stderr=subprocess.STDOUT,
    creationflags=DETACHED,
    close_fds=True,
)
sig_log.close()
print(f"[launcher] Spawned SignallingWebServer PID={sig_proc.pid}: {' '.join(sig_cmd)}", flush=True)

for _ in range(15):
    if port_open(8080) or port_open(8888):
        break
    time.sleep(0.5)

print(f"[launcher] Ports after signalling start: 8080={port_open(8080)} 8888={port_open(8888)}", flush=True)
if sig_log_path.exists():
    print("[launcher] signalling.log:", flush=True)
    for l in sig_log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-15:]:
        print("  " + l, flush=True)

# Launch UE 5.8 -game -RenderOffscreen with Pixel Streaming 2 + RemoteControl
map_arg = f"/Game/Maps/Apartment_{APT_ID}"
ue_log_path = LOGS_DIR / "ue5_game.log"
ue_cmd = [
    str(UE_EDITOR),
    str(UPROJECT),
    map_arg,
    "-game",
    "-RenderOffscreen",
    "-ResX=1920",
    "-ResY=1080",
    "-ForceRes",
    "-PixelStreamingConnectionURL=ws://127.0.0.1:8888",
    "-PixelStreamingEncoderCodec=H264",
    # Streaming over the internet (home uplink): bitrate adapts to the connection (WebRTC estimation), no fixed quality.
    # Previously a fixed 16 Mb/s target, 8 Mb/s minimum and MaxQP 22 (= MinQuality 56) choked the encoder during camera moves
    # (about 13 fps and 0.3–1.2 s latency in a measurement on 06.12).
    "-PixelStreamingEncoderTargetBitrate=-1",
    "-PixelStreamingWebRTCMaxBitrate=16000000",
    "-PixelStreamingWebRTCMinBitrate=3000000",
    "-PixelStreamingWebRTCStartBitrate=8000000",
    "-PixelStreamingAllowPixelStreamingCommands",
    "-RCWebControlEnable",
    "-Unattended",
    "-NoSplash",
    "-NoSound",
    f"-abslog={ue_log_path}",
    "-ExecCmds=DisableAllScreenMessages, r.Shadow.Virtual.AllowScreenOverflowMessages 0, r.Streaming.PoolSize 2400, r.ScreenPercentage 85, r.ToneMapper.Sharpen 0.65, t.MaxFPS 60, WebControl.StartServer",
]
ue_stdout_path = LOGS_DIR / "ue5_stdout.log"
ue_out = open(ue_stdout_path, "wb")
ue_proc = subprocess.Popen(
    ue_cmd,
    cwd=str(UPROJECT.parent),
    stdin=subprocess.DEVNULL,
    stdout=ue_out,
    stderr=subprocess.STDOUT,
    creationflags=DETACHED,
    close_fds=True,
)
ue_out.close()
print(f"[launcher] Spawned UE 5.8 -game PID={ue_proc.pid}", flush=True)

PID_FILE.write_text(json.dumps({"sig_pid": sig_proc.pid, "ue_pid": ue_proc.pid, "apt_id": APT_ID}, indent=2), encoding="utf-8")

# Wait up to 25s for UE 5.8 RemoteControl HTTP (30010) to come online!
rc_ready = False
for i in range(25):
    if port_open(30010):
        rc_ready = True
        print(f"[launcher] UE 5.8 RemoteControl port 30010 ONLINE after {i+1}s!", flush=True)
        break
    time.sleep(0.8)

status = {
    "sig_pid": sig_proc.pid,
    "ue_pid": ue_proc.pid,
    "apt_id": APT_ID,
    "port_8080_signalling": port_open(8080),
    "port_8888_streamer": port_open(8888),
    "port_30010_rc_http": rc_ready or port_open(30010),
    "port_30020_rc_ws": port_open(30020),
}
for name in ("signalling.log", "ue5_game.log"):
    lp = LOGS_DIR / name
    if lp.exists():
        status[name + "_tail"] = lp.read_text(encoding="utf-8", errors="replace").splitlines()[-25:]
print(json.dumps(status, indent=2), flush=True)
(OUT / "status.json").write_text(json.dumps(status, indent=2), encoding="utf-8")
