#!/usr/bin/env python3
"""Exercise an unpacked Gordon SDK on its own host, without downloading tools."""

import argparse
from http.client import parse_headers
from io import BytesIO
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SUFFIX = ".exe" if os.name == "nt" else ""
CLI = ROOT / "bin" / ("gordon" + SUFFIX)
EXAMPLE = Path("examples/frequencies")


def gordon(cwd, command, *args, data=b"", timeout=None):
    print("+ gordon", command, *args, flush=True)
    result = subprocess.run([CLI, command, *args], cwd=cwd, input=data, stdout=subprocess.PIPE,
                            timeout=timeout)
    if result.stdout and (result.returncode or command not in {"run", "lsp"}):
        sys.stdout.buffer.write(result.stdout)
    result.check_returncode()
    return result.stdout


def frame(method, **fields):
    body = json.dumps({"jsonrpc": "2.0", "method": method, **fields}).encode()
    return f"Content-Length: {len(body)}\r\n\r\n".encode() + body


def check_lsp(project):
    symbol = "frequencies_count"
    requests = (
        frame("initialize", id=1, params={"rootUri": project.as_uri(), "capabilities": {}})
        + frame("initialized", params={})
        + frame("workspace/symbol", id=2, params={"query": symbol})
        + frame("shutdown", id=3)
        + frame("exit")
    )
    stream = BytesIO(gordon(project, "lsp", "--stdio", data=requests, timeout=30))

    def response(number):
        length = int(parse_headers(stream).get("Content-Length", "-1"))
        body = stream.read(length)
        if length != len(body):
            raise ValueError(f"invalid LSP frame for request {number}")
        msg = json.loads(body)
        if msg.get("jsonrpc") != "2.0" or msg.get("id") != number or "result" not in msg:
            raise ValueError(f"unexpected LSP response: {msg!r}")
        return msg["result"]

    if not response(1).get("capabilities", {}).get("workspaceSymbolProvider"):
        raise ValueError("LSP workspace symbols unavailable")
    uri = (project / "src/main.gd").as_uri()
    if not any(item["name"] == symbol and item["location"]["uri"] == uri for item in response(2)):
        raise ValueError(f"LSP could not locate {symbol} in {uri}")
    if response(3) is not None or stream.read():
        raise ValueError("unexpected LSP shutdown response")


def check(work, backend, verify):
    flags = "--backend", backend
    gordon(work, "doctor")
    if b"stage1 = stage2" not in gordon(work, "bootstrap", *flags):
        raise ValueError("expected the first two compiler stages to match")

    # Keep the locked relative dependency and exclude any existing build outputs.
    for package in ("std", EXAMPLE):
        destination = work / package
        destination.mkdir(parents=True)
        for name in ("gordon.toml", "gordon.lock"):
            shutil.copyfile(ROOT / package / name, destination / name)
        shutil.copytree(ROOT / package / "src", destination / "src")
    project = work / EXAMPLE
    shutil.copytree(ROOT / EXAMPLE / "tests", project / "tests")
    gordon(project, "build", "--locked", *flags)
    output = gordon(project, "run", "--locked", *flags, data=b"7 2 7 -1 2 7\n")
    if output != b"7 3\n2 2\n-1 1\n":
        raise ValueError(f"unexpected frequencies output: {output!r}")
    tests = gordon(project, "test", "--locked", *flags)
    if not re.search(rb"(?m)^[1-9]\d* passed,", tests):
        raise ValueError("no frequencies tests passed")
    check_lsp(project)

    if verify:
        source = ROOT / "examples/proofs/verified.gd"
        binary = work / ("verified" + SUFFIX)
        trace = work / "proof record"
        gordon(work, "verify", source, "--total", *flags, "-o", binary, "--emit-smt", trace)
        gordon(work, "replay", trace, "--source", source, "--binary", binary)
        subprocess.run([binary], cwd=work, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--backend", choices=("auto", "native", "llvm", "c"), default="auto")
    parser.add_argument("--verify", action="store_true", help="also prove and replay a program (requires Z3)")
    args = parser.parse_args()
    # Exercise the bundled compiler even if the caller has selected a different SDK.
    os.environ.pop("GORDONC", None)
    for key in ("GORDON_CC", "GORDON_CLANG", "GORDON_ZIG", "GORDON_Z3", "GORDON_PYTHON"):
        if os.path.dirname(os.environ.get(key, "")):
            os.environ[key] = os.path.abspath(os.environ[key])
    with tempfile.TemporaryDirectory(prefix="gordon host ") as directory:
        check(Path(directory).resolve(), args.backend, args.verify)
    print("Host checks passed.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"check_host: {exc}")
