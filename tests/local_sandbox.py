"""Test-only stand-in for the container sandbox: runs the same worker/check.py
against a temporary copy of the snapshot on the host. Never used by the CLI."""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def docker_ready(image):
    try:
        return subprocess.run(["docker", "image", "inspect", image], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def local_sandbox(cfg, snapshot, commands, image, timeout, tail_bytes=4800):
    with tempfile.TemporaryDirectory() as job:
        shutil.copytree(snapshot, job, dirs_exist_ok=True)
        env = {**os.environ, "FACTORY_SOURCE": str(snapshot), "PYTHONPATH": job, "HOME": job}
        try:
            p = subprocess.run(
                [sys.executable, str(Path(snapshot) / "_factory_check.py")],
                cwd=job, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            raise RuntimeError("Worker timed out")
        tail = p.stdout[-tail_bytes:].decode("utf8", "replace")
        if p.returncode:
            raise RuntimeError(tail or f"Worker exited {p.returncode}")
        return tail


def install(module, image):
    """Patch ``module.sandbox`` unless the real worker image is available."""
    if not docker_ready(image):
        module.sandbox = local_sandbox
        return "local"
    return "docker"
