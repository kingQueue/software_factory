import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

# Godot prints these at exit for harmless leaks in short test runs; they are not defects.
BENIGN = (b"leaked", b"still in use at exit", b"ObjectDB instances", b"RID allocations")

for index, cmd in enumerate(json.loads(Path(os.environ.get("FACTORY_SOURCE", "/source"), "_factory_commands.json").read_text())):
    print("+", json.dumps(cmd), flush=True)
    with tempfile.TemporaryFile() as out:
        proc = subprocess.run(cmd, stdout=out, stderr=subprocess.STDOUT)
        out.seek(0)
        bad = False
        for line in out:
            if cmd[0] == "godot" and (b"SCRIPT ERROR:" in line or b"ERROR:" in line):
                bad = bad or not any(b in line for b in BENIGN)
            sys.stdout.buffer.write(line)
        sys.stdout.flush()
        if proc.returncode or bad:
            print("\nFACTORY_FAILED_STEP", index, json.dumps(cmd), flush=True)
            sys.exit(proc.returncode or 1)
