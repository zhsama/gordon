"""Shared routes, viewports, and pluggable language discovery for bench/dijkstra."""
from __future__ import annotations

import json
from pathlib import Path

BENCH_DIR = Path(__file__).resolve().parent
REPO_ROOT = BENCH_DIR.parent.parent
LANGS_DIR = BENCH_DIR / "langs"
RESULTS_DIR = BENCH_DIR / "results"
DEFAULT_DATA_DIR = Path("/tmp/london-dijkstra-data")

# Exact London routes matching the reference benchmark video
VIEWPORTS = [
    {"key": "route1", "lat": 51.511505, "lon": -0.127597, "zoom": 12.1769, "label_above": False},
    {"key": "route2", "lat": 51.508289, "lon": -0.114459, "zoom": 12.3083, "label_above": True},
    {"key": "route3", "lat": 51.510806, "lon": -0.121419, "zoom": 12.1379, "label_above": False},
]


def discover_languages() -> dict[str, dict]:
    """Auto-discover every language plugin under bench/dijkstra/langs/<id>/lang.json."""
    langs: dict[str, dict] = {}
    if not LANGS_DIR.is_dir():
        return langs
    for entry in sorted(LANGS_DIR.iterdir()):
        meta_file = entry / "lang.json"
        if entry.is_dir() and meta_file.is_file():
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            lang_id = meta.get("id", entry.name)
            meta["id"] = lang_id
            meta["dir"] = str(entry)
            langs[lang_id] = meta
    return langs


def load_graph_meta(data_dir: Path, full: bool = False) -> tuple[Path, dict]:
    if full:
        csr = data_dir / "london_csr.bin"
        meta = json.loads((data_dir / "london_meta.json").read_text(encoding="utf-8"))
    else:
        csr = data_dir / "london_contracted_csr.bin"
        meta = json.loads((data_dir / "london_contracted_meta.json").read_text(encoding="utf-8"))
    return csr, meta
