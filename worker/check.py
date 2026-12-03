import json
import subprocess
import sys
import tempfile
from pathlib import Path

for cmd in json.loads(Path("/source/_factory_commands.json").read_text()):
    print("+", json.dumps(cmd), flush=True)
    with tempfile.TemporaryFile() as out:
        proc = subprocess.run(cmd, stdout=out, stderr=subprocess.STDOUT)
        out.seek(0)
        bad = False
        for line in out:
            if cmd[0] == "godot" and (b"SCRIPT ERROR:" in line or b"ERROR:" in line):
                bad = True
            sys.stdout.buffer.write(line)
        if proc.returncode or bad:
            sys.exit(proc.returncode or 1)
