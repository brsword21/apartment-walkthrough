"""Syncs UE5 project configs & build script on RTX 4060 PC and runs UnrealEditor-Cmd headless build."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

T0 = time.time()
IN = Path(os.environ.get("PC_IN_DIR", "."))
OUT = Path(os.environ.get("PC_OUT_DIR", "out"))
OUT.mkdir(parents=True, exist_ok=True)

argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
APT_ID = argv[argv.index("--apt") + 1] if "--apt" in argv else "a27"
REIMPORT = argv[argv.index("--reimport") + 1] if "--reimport" in argv else ""

# Ensure no live UnrealEditor.exe holds file locks on .uasset / .umap during headless rebuild
subprocess.run(["taskkill", "/F", "/IM", "UnrealEditor.exe"], capture_output=True)
time.sleep(1.0)

# UE_ROOT = Unreal Engine install folder on the PC (default: the Epic Games Launcher location)
UE_ROOT = Path(os.environ.get("UE_ROOT", r"C:\Program Files\Epic Games\UE_5.8"))
UE_BIN = UE_ROOT / "Engine" / "Binaries" / "Win64" / "UnrealEditor-Cmd.exe"
PROJ_DIR = Path(r"C:\work\ue5\ArchVizUE5")
SCRIPTS_DIR = Path(r"C:\work\ue5\Scripts")
APT_DIR = Path(rf"C:\work\ue5\apartments\{APT_ID}")
LOGS_DIR = Path(r"C:\work\ue5\logs")

for d in (PROJ_DIR / "Config", PROJ_DIR / "Content", SCRIPTS_DIR, LOGS_DIR):
    d.mkdir(parents=True, exist_ok=True)

# Sync project files from bundle
for rel, dst in [
    ("ArchVizUE5.uproject", PROJ_DIR / "ArchVizUE5.uproject"),
    ("Config/DefaultEngine.ini", PROJ_DIR / "Config" / "DefaultEngine.ini"),
    ("Config/DefaultGame.ini", PROJ_DIR / "Config" / "DefaultGame.ini"),
    ("Config/DefaultRemoteControl.ini", PROJ_DIR / "Config" / "DefaultRemoteControl.ini"),
    ("Scripts/build_apartment_ue5.py", SCRIPTS_DIR / "build_apartment_ue5.py"),
]:
    src = IN / rel
    if src.exists():
        shutil.copy2(src, dst)
        print(f"[sync] {rel} -> {dst}", flush=True)

env = os.environ.copy()
env["UE_APT_ID"] = APT_ID
env["UE_APT_DIR"] = str(APT_DIR)
env["UE_TEX_DIR"] = r"C:\work\ue5\textures"
if REIMPORT:
    env["UE_REIMPORT_MODULES"] = REIMPORT

actors_json = APT_DIR / "ue5_actors.json"
if actors_json.exists():
    actors_json.unlink()

log_file = LOGS_DIR / f"build_{APT_ID}.log"
cmd = [
    str(UE_BIN),
    str(PROJ_DIR / "ArchVizUE5.uproject"),
    f"-ExecutePythonScript={SCRIPTS_DIR / 'build_apartment_ue5.py'}",
    "-nullrhi",
    "-unattended",
    "-nop4",
    "-nosplash",
    "-stdout",
    "-FullStdOutLogOutput",
    f"-abslog={log_file}",
]
print(f"[ue5-build] Running: {' '.join(cmd)}", flush=True)
proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", env=env)
assert proc.stdout is not None
py_err = False
for line in proc.stdout:
    if "Python script executed with errors" in line:
        py_err = True
    if any(k in line for k in ("[ArchVizUE5]", "LogPython", "Error:", "Warning:", "Interchange")):
        print(line.rstrip(), flush=True)
rc = proc.wait()
print(f"[ue5-build] UnrealEditor-Cmd exited rc={rc} py_err={py_err} in {time.time() - T0:.1f}s", flush=True)

if actors_json.exists() and not py_err:
    shutil.copy2(actors_json, OUT / "ue5_actors.json")
    print(f"[ue5-build] Copied {actors_json} to {OUT / 'ue5_actors.json'}", flush=True)
else:
    print(f"[ue5-build] ERROR: build failed (exists={actors_json.exists()}, py_err={py_err})", flush=True)
    if log_file.exists():
        shutil.copy2(log_file, OUT / f"build_{APT_ID}.log")
    sys.exit(rc if rc != 0 else 1)

if rc != 0:
    sys.exit(rc)
