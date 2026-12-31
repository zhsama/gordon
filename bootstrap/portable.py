#!/usr/bin/env python3
"""Launch the bundled Gordan tools from a relocated POSIX installation."""

import os
from pathlib import Path
import runpy
import sys

if sys.version_info < (3, 11):
    sys.exit("error: Gordan requires Python 3.11+")

sys.dont_write_bytecode = True
root = Path(__file__).resolve().parents[1]
# Resolve a relative override before workspace commands change directories.
compiler = os.environ.get("GORDANC") or root / "bin/gordanc"
os.environ["GORDANC"] = str(Path(compiler).absolute())
sys.path.insert(0, str(root / "tools"))
runpy.run_path(str(root / "tools/cli.py"), run_name="__main__")
