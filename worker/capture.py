import base64
import subprocess
from pathlib import Path

subprocess.run(
    ["godot", "--headless", "--import"], check=True, stdout=subprocess.DEVNULL
)
subprocess.run(
    [
        "xvfb-run",
        "-a",
        "godot",
        "--rendering-method",
        "gl_compatibility",
        "--audio-driver",
        "Dummy",
        "--resolution",
        "320x180",
        "--write-movie",
        "/tmp/frame.png",
        "--fixed-fps",
        "30",
        "--quit-after",
        "12",
    ],
    check=True,
    stdout=subprocess.DEVNULL,
)
frames = sorted(Path("/tmp").glob("frame*.png"))
if not frames:
    raise RuntimeError("Godot produced no movie frames")
print("FACTORY_FRAME " + base64.b64encode(frames[-1].read_bytes()).decode())
