"""Reproducible single-core benchmark scheduler, verifier, and reporter.

Staged in build/upstream-run/ and designed for clean relocation into bench/upstream/
without touching bench/*.py or invalidating legacy runner_sha256 manifests.
"""

__version__ = "0.2.0"
SCHEMA_VERSION = "upstream-bench-v2"
