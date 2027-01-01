"""Portable handoff cases.json validation, normalization, and participant classification.

Strictly content-driven (zero dependence on local build/ directory names or manifest order)
so local 7-manifest layouts and portable 2-manifest layouts produce identical roles, groups,
tracks, diagnostics, and disclosures.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any

from .disclosures import (
    THREEWAY_TRACK_BY_CASE,
    detect_disclosure_profile_for_item,
    lookup_disclosure,
)

VALID_KINDS = {
    "unmodified": "unmodified",
    "upstream_unmodified": "unmodified",
    "original": "unmodified",
    "untouched_original": "unmodified",
    "variant": "variant",
    "untouched_upstream_variant": "variant",
    "diagnostic_extra": "variant",
    "diagnostic_variant": "diagnostic_variant",
    "non_comparable": "non_comparable",
    "incomparable": "non_comparable",
}

VALID_HOST_TIERS = {"A", "B", "C"}
VALID_ROLES = {"primary", "auxiliary", "historical", "diagnostic", "reference"}
ROLE_ALIASES = {
    "primary": "primary",
    "primary_leaderboard": "primary",
    "auxiliary": "auxiliary",
    "historical": "historical",
    "repro_version": "historical",
    "threeway_historical_repro": "historical",
    "diagnostic": "diagnostic",
    "reference": "reference",
}

VALID_WORK_CLASSES = {
    "standard",
    "compiler_rewritten",
    "representation_optimized",
    "algo_discrepancy",
    "allocator_model_mismatch",
    "same_actual_work",
}

VALID_OUTPUT_MODES = {
    "exact", "normalized_ws", "unordered_lines", "float_tol", "regex", "stdout_sha256",
}

GORDON_ALIASES = {
    "gordan": ("gordon", "native"),
    "gordon": ("gordon", "native"),
    "gordan-native": ("gordon", "native"),
    "gordon-native": ("gordon", "native"),
    "gordan-llvm": ("gordon", "llvm"),
    "gordon-llvm": ("gordon", "llvm"),
    "gordan-c": ("gordon", "c"),
    "gordon-c": ("gordon", "c"),
    "gordan-scalar": ("gordon", "scalar"),
    "gordon-scalar": ("gordon", "scalar"),
    "gordan-sse2": ("gordon", "sse2"),
    "gordon-sse2": ("gordon", "sse2"),
    "gordan-avx2": ("gordon", "avx2"),
    "gordon-avx2": ("gordon", "avx2"),
}

REFERENCE_C_LANGUAGES = {"c", "clang", "gcc", "cc", "c-orig", "orig-c", "original-c"}
SHORT_BACKEND_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,23}$")
HISTORICAL_LANG_RE = re.compile(r"-(?:v?\d+\.\d+(?:\.\d+)?)(?:-[a-z0-9]+)?$", re.IGNORECASE)
VERSION_IN_STR_RE = re.compile(r"\b(?:v)?(\d+\.\d+\.\d+)\b")

SAME_CASE_FLAG_VARIANTS = {
    "thin_lto", "nofma", "overflow_wrap", "no_alg_opt", "no-alg-opt", "no_hw_sha2", "portable",
}
SEPARATE_VARIANT_CASES = {
    "binary-trees-arena": "arena",
    "json_strict": "strict",
    "json-strict": "strict",
}


@dataclass(frozen=True)
class ParticipantInfo:
    canonical_language: str
    backend: str
    backend_description: str | None
    participant_id: str
    display_name: str
    role: str
    is_gordon: bool
    is_gordon_native: bool
    version_label: str | None = None


@dataclass
class OutputCheckSpec:
    mode: str = "exact"
    rel_tol: float = 1e-6
    abs_tol: float = 1e-9
    pattern: str | None = None

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"mode": self.mode}
        if self.mode == "float_tol":
            d["rel_tol"] = self.rel_tol
            d["abs_tol"] = self.abs_tol
        if self.mode == "regex" and self.pattern is not None:
            d["pattern"] = self.pattern
        return d


@dataclass
class ExternalInputSpec:
    path: str
    expected_sha256: str | None = None
    expected_bytes: int | None = None


@dataclass
class CaseEntry:
    suite: str
    case: str
    raw_case: str
    language: str
    argv: list[str]
    cwd: str | None
    env: dict[str, str]
    stdin: str | None
    source: str | list[str] | None
    revision: str
    flags: str
    expected_stdout: str | None

    participant: ParticipantInfo
    tier: str = "A"
    semantic_tier: str | None = None
    track: str | None = None
    kind: str = "unmodified"
    variant_id: str = ""
    raw_variant: str | None = None
    is_primary_declared: bool | None = None
    semantic_signature: str | None = None
    work_class: str = "standard"
    hw_tier: str | None = None
    work_tag: str | None = None
    work_note: str | None = None
    exclude_from_ranking: bool = False
    unranked_reason: str | None = None
    is_reference: bool = False
    expected_stdout_file: str | None = None
    expected_stdout_sha256: str | None = None
    expected_stdout_bytes: int | None = None
    declared_binary_sha256: str | None = None
    declared_source_sha256: str | None = None
    external_inputs: list[ExternalInputSpec] = field(default_factory=list)
    output_check: OutputCheckSpec = field(default_factory=OutputCheckSpec)
    version: str | None = None
    source_tag: str | None = None
    reported_version: str | None = None
    compiler_version: str | None = None
    license: str | None = None
    origin_url: str | None = None
    notes: str | None = None
    reason: str | None = None
    threads: int = 1
    timeout_sec: float = 120.0
    upstream_claimed_ms: float | None = None
    upstream_host_note: str | None = None
    manifest_file: str = ""
    manifest_index: int = 0

    @property
    def group_key(self) -> tuple[str, str, str, str]:
        return (self.suite, self.case, self.kind, self.variant_id)

    @property
    def entry_key(self) -> str:
        suffix = f"@{self.variant_id}" if self.variant_id else ""
        return f"{self.suite}/{self.case}/{self.kind}{suffix}/{self.participant.participant_id}"


@dataclass
class ValidationResult:
    entries: list[CaseEntry] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def normalize_track(raw: Any, suite: str, case: str) -> str | None:
    """Deterministically normalize track regardless of manifest naming or load order."""
    if suite == "threeway" and case in THREEWAY_TRACK_BY_CASE:
        return THREEWAY_TRACK_BY_CASE[case]
    if suite == "blood-clbg":
        return "clbg"
    if suite.lower().endswith(("-control", "_control", "-controls", "_controls")):
        return "control"
    if not isinstance(raw, str) or not raw.strip():
        return None
    low = raw.strip().lower()
    if low in ("codegen", "track1", "track1_codegen", "track1_pure_codegen", "pure_codegen", "core"):
        return "track1_codegen"
    if low in ("stdlib", "track2", "track2_stdlib", "std"):
        return "track2_stdlib"
    return raw.strip()


def _infer_flag_work_class(explicit: str | None, diag_suffix: str | None, flags: str) -> str:
    """Only classify from explicit work_class or explicit diagnostic flags (NEVER free-text notes)."""
    if explicit:
        return explicit
    low_flags = (flags or "").lower()
    low_diag = (diag_suffix or "").lower()
    if (
        "--no-alg-opt" in low_flags
        or "no_alg_opt" in low_diag
        or "no-alg-opt" in low_diag
        or "no_hw_sha2" in low_diag
        or "ichor_no_hw_sha2" in low_flags
        or "portable" in low_diag
        or low_diag in ("overflow_wrap", "nofma")
    ):
        return "same_actual_work"
    return "standard"


def _parse_reported_version(compiler_version: str | None, explicit_reported: str | None) -> str | None:
    if explicit_reported:
        return explicit_reported.strip()
    if not compiler_version:
        return None
    m = VERSION_IN_STR_RE.search(compiler_version)
    return m.group(1) if m else None


def classify_participant(
    language: str,
    *,
    backend: str | None = None,
    role_override: str | None = None,
    tier: str = "A",
    label: str | None = None,
    version: str | None = None,
    flags: str = "",
    work_class: str = "standard",
    diag_suffix: str | None = None,
    is_historical_hint: bool = False,
) -> ParticipantInfo:
    raw_lang = language.strip()
    low_lang = raw_lang.lower()
    raw_backend_str = (backend or "").strip()
    if raw_backend_str and SHORT_BACKEND_RE.match(raw_backend_str):
        short_backend, backend_desc = raw_backend_str.lower(), None
    else:
        short_backend, backend_desc = "", (raw_backend_str or None)

    clean_ver = (version or "").strip() or None
    low_flags = (flags or "").lower()

    is_gordon = False
    if low_lang in GORDON_ALIASES:
        canonical_lang, implied_backend = GORDON_ALIASES[low_lang]
        resolved_backend = short_backend or implied_backend
        is_gordon = True
    elif low_lang.startswith(("gordan-", "gordon-")):
        canonical_lang = "gordon"
        resolved_backend = short_backend or low_lang.split("-", 1)[1]
        is_gordon = True
    else:
        canonical_lang = low_lang
        resolved_backend = short_backend or "default"

    is_gordon_native = is_gordon and resolved_backend == "native"

    if is_gordon:
        role = "diagnostic" if diag_suffix else ("primary" if is_gordon_native else "auxiliary")
        suffix = f":{diag_suffix}" if diag_suffix else ""
        participant_id = f"gordon-{resolved_backend}{suffix}"
        display = label or (
            f"gordon-{resolved_backend} ({diag_suffix})" if diag_suffix else f"gordon-{resolved_backend}"
        )
    else:
        is_diag = bool(diag_suffix) or (
            "no-alg-opt" in low_lang
            or "no_alg_opt" in low_lang
            or "--no-alg-opt" in low_flags
            or work_class == "same_actual_work"
        )
        is_c_ref = canonical_lang in REFERENCE_C_LANGUAGES
        is_historical = is_historical_hint or bool(HISTORICAL_LANG_RE.search(low_lang))

        if role_override in VALID_ROLES:
            role = "diagnostic" if (is_diag and role_override == "primary") else role_override
        elif is_diag:
            role = "diagnostic"
        elif tier in ("B", "C") or is_c_ref:
            role = "reference"
        elif is_historical:
            role = "historical"
        else:
            role = "primary"

        base_id = canonical_lang
        if resolved_backend and resolved_backend != "default":
            base_id = f"{base_id}:{resolved_backend}"
        if diag_suffix:
            clean_diag = diag_suffix.strip().lower().replace(" ", "_")
            if clean_diag not in base_id:
                base_id = f"{base_id}:{clean_diag}"
        elif is_diag and "--no-alg-opt" in low_flags and "no_alg_opt" not in base_id:
            base_id = f"{base_id}:no_alg_opt"

        if label:
            participant_id = label.strip().lower().replace(" ", "-")
            display = label.strip()
        else:
            participant_id = base_id
            if diag_suffix:
                display = f"{raw_lang} ({diag_suffix})"
            elif resolved_backend and resolved_backend != "default":
                display = f"{raw_lang} ({resolved_backend})"
            else:
                display = raw_lang

    return ParticipantInfo(
        canonical_language=canonical_lang,
        backend=resolved_backend,
        backend_description=backend_desc,
        participant_id=participant_id,
        display_name=display,
        role=role,
        is_gordon=is_gordon,
        is_gordon_native=is_gordon_native,
        version_label=clean_ver,
    )


def _parse_output_check(raw: Any, ctx: str, errors: list[str]) -> OutputCheckSpec:
    if raw is None or raw == "exact":
        return OutputCheckSpec(mode="exact")
    if isinstance(raw, str):
        if raw not in VALID_OUTPUT_MODES:
            errors.append(f"{ctx}: invalid output_check mode {raw!r}")
            return OutputCheckSpec(mode="exact")
        return OutputCheckSpec(mode=raw)
    if isinstance(raw, dict):
        mode = str(raw.get("mode", "exact"))
        if mode not in VALID_OUTPUT_MODES:
            errors.append(f"{ctx}: invalid output_check.mode {mode!r}")
            return OutputCheckSpec(mode="exact")
        return OutputCheckSpec(
            mode=mode,
            rel_tol=float(raw.get("rel_tol", 1e-6)),
            abs_tol=float(raw.get("abs_tol", 1e-9)),
            pattern=raw.get("pattern"),
        )
    errors.append(f"{ctx}: output_check must be a string or object")
    return OutputCheckSpec(mode="exact")


def _extract_external_inputs(item: dict[str, Any]) -> list[ExternalInputSpec]:
    specs: list[ExternalInputSpec] = []
    seen: set[str] = set()

    def add(path: Any, sha: Any = None, nbytes: Any = None) -> None:
        if isinstance(path, str) and path.strip() and path not in seen:
            seen.add(path)
            specs.append(
                ExternalInputSpec(
                    path=path,
                    expected_sha256=str(sha).lower() if isinstance(sha, str) and len(sha) == 64 else None,
                    expected_bytes=int(nbytes) if isinstance(nbytes, int) else None,
                )
            )

    add(item.get("input_file"), item.get("input_file_sha256"), item.get("input_file_bytes"))
    add(item.get("external_input"))
    fixture = item.get("fixture")
    if isinstance(fixture, dict):
        add(fixture.get("path"), fixture.get("sha256"), fixture.get("bytes"))
    elif isinstance(fixture, str):
        add(fixture)
    return specs


def _disambiguate_multi_version(entries: list[CaseEntry]) -> None:
    by_group_pid: dict[tuple[tuple[str, str, str, str], str], list[CaseEntry]] = {}
    for e in entries:
        by_group_pid.setdefault((e.group_key, e.participant.participant_id), []).append(e)

    versioned_pids: set[str] = set()
    role_split_pids: set[str] = set()
    for (_, pid), items in by_group_pid.items():
        if len(items) > 1:
            if len({e.version or e.source_tag or "" for e in items}) > 1:
                versioned_pids.add(pid)
            elif len({e.participant.role for e in items}) > 1:
                role_split_pids.add(pid)

    for e in entries:
        p = e.participant
        if p.participant_id in versioned_pids and (e.version or e.source_tag):
            ver = (e.version or e.source_tag or "").strip()
            e.participant = ParticipantInfo(
                canonical_language=p.canonical_language, backend=p.backend,
                backend_description=p.backend_description,
                participant_id=f"{p.participant_id}@{ver}",
                display_name=f"{p.display_name} ({ver})" if ver not in p.display_name else p.display_name,
                role=p.role, is_gordon=p.is_gordon, is_gordon_native=p.is_gordon_native,
                version_label=ver,
            )
        elif p.participant_id in role_split_pids:
            e.participant = ParticipantInfo(
                canonical_language=p.canonical_language, backend=p.backend,
                backend_description=p.backend_description,
                participant_id=f"{p.participant_id}:{p.role}",
                display_name=f"{p.display_name} [{p.role}]",
                role=p.role, is_gordon=p.is_gordon, is_gordon_native=p.is_gordon_native,
                version_label=p.version_label,
            )


def load_and_validate(
    manifest_paths: list[Path],
    *,
    check_files: bool = True,
    strict: bool = False,
    require_oracle: bool = False,
) -> ValidationResult:
    """Load and validate one or more handoff cases.json arrays."""
    result = ValidationResult()
    group_signatures: dict[tuple[str, str, str, str], dict[str, str]] = {}

    for path in manifest_paths:
        mpath = Path(path)
        if not mpath.is_file():
            result.errors.append(f"manifest file not found: {mpath}")
            continue
        try:
            payload = json.loads(mpath.read_text(encoding="utf-8"))
        except Exception as exc:
            result.errors.append(f"{mpath}: failed to parse JSON: {exc}")
            continue
        if not isinstance(payload, list):
            result.errors.append(f"{mpath}: top-level cases.json MUST be a JSON array")
            continue

        for idx, item in enumerate(payload):
            ctx = f"{mpath}[{idx}]"
            if not isinstance(item, dict):
                result.errors.append(f"{ctx}: entry must be a JSON object")
                continue

            suite_str = str(item.get("suite") or "").strip()
            raw_case_str = str(item.get("case") or "").strip()
            language = str(item.get("language") or "").strip()
            for fn, val in (("suite", suite_str), ("case", raw_case_str), ("language", language)):
                if not val:
                    result.errors.append(f"{ctx}: '{fn}' must be a non-empty string")

            base_case_str = str(item.get("base_case") or "").strip() or None
            raw_variant = str(item.get("variant") or "").strip() or None
            is_primary_decl = item.get("is_primary") if isinstance(item.get("is_primary"), bool) else None

            raw_kind_val = (
                item.get("kind") or item.get("variant_kind") or item.get("category")
                or item.get("classification") or "unmodified"
            )
            if not isinstance(raw_kind_val, str) or raw_kind_val.strip().lower() not in VALID_KINDS:
                result.errors.append(f"{ctx}: invalid kind/category/classification {raw_kind_val!r}")
                mapped_kind = "unmodified"
            else:
                mapped_kind = VALID_KINDS[raw_kind_val.strip().lower()]

            raw_host_tier = item.get("host_tier")
            raw_tier_field = item.get("tier")
            semantic_tier: str | None = None
            if raw_host_tier is not None:
                host_tier = str(raw_host_tier).strip().upper()
                if host_tier not in VALID_HOST_TIERS:
                    result.errors.append(f"{ctx}: invalid host_tier {host_tier!r}")
                    host_tier = "A"
                if isinstance(raw_tier_field, str) and raw_tier_field.strip():
                    semantic_tier = raw_tier_field.strip()
            elif isinstance(raw_tier_field, str) and raw_tier_field.strip().upper() in VALID_HOST_TIERS:
                host_tier = raw_tier_field.strip().upper()
            else:
                host_tier = "A"
                if isinstance(raw_tier_field, str) and raw_tier_field.strip():
                    semantic_tier = raw_tier_field.strip()

            group_case = raw_case_str
            variant_id = str(item.get("variant_id") or "").strip()
            diag_suffix: str | None = None
            kind = mapped_kind

            is_control_suite = (
                suite_str.lower().endswith(("-control", "_control", "-controls", "_controls"))
                or mpath.name == "controls_cases.json"
            )

            if mapped_kind == "non_comparable":
                kind = "non_comparable"
            elif is_control_suite:
                kind = "variant"
                variant_id = variant_id or "control"
            elif raw_case_str in SEPARATE_VARIANT_CASES:
                kind = "variant"
                group_case = "json_strict" if raw_case_str == "json-strict" else raw_case_str
                variant_id = variant_id or SEPARATE_VARIANT_CASES[raw_case_str]
                if raw_variant and raw_variant.endswith("_thin_lto"):
                    diag_suffix = "thin_lto"
                elif raw_variant and raw_variant in SAME_CASE_FLAG_VARIANTS:
                    diag_suffix = raw_variant
            elif mapped_kind == "diagnostic_variant" or (
                base_case_str and base_case_str != raw_case_str and "__" in raw_case_str
            ):
                kind = "unmodified"
                group_case = base_case_str or raw_case_str.split("__", 1)[0]
                diag_suffix = raw_case_str.split("__", 1)[1] if "__" in raw_case_str else (raw_variant or "diag")
                variant_id = ""
            elif raw_variant and raw_variant in SAME_CASE_FLAG_VARIANTS and is_primary_decl is not True:
                kind = "unmodified"
                diag_suffix = raw_variant
                variant_id = ""
            elif mapped_kind == "variant":
                kind = "variant"
                if not variant_id:
                    if raw_variant and raw_variant != "original":
                        variant_id = raw_variant
                    else:
                        msg = f"{ctx}: kind='variant' should set non-empty 'variant_id'"
                        (result.errors if strict else result.warnings).append(msg)
                        variant_id = "default-variant"
            else:
                kind = "unmodified"
                if variant_id:
                    result.errors.append(f"{ctx}: unmodified case must not set variant_id={variant_id!r}")

            reason = item.get("reason") or item.get("disqualified_reason")
            reason = str(reason).strip() or None if reason is not None else None
            if kind == "non_comparable" and not reason:
                msg = f"{ctx}: kind='non_comparable' must provide a 'reason'"
                (result.errors if strict else result.warnings).append(msg)
                reason = "marked non_comparable without detailed reason"

            role_override: str | None = None
            if item.get("role") is not None:
                rk = str(item["role"]).strip().lower()
                if rk not in ROLE_ALIASES:
                    result.errors.append(f"{ctx}: invalid role {item['role']!r}")
                else:
                    role_override = ROLE_ALIASES[rk]
            if is_control_suite and role_override is None:
                role_override = "diagnostic"

            explicit_wc = item.get("work_class")
            if explicit_wc is not None:
                explicit_wc = str(explicit_wc).strip().lower()
                if explicit_wc not in VALID_WORK_CLASSES:
                    result.errors.append(f"{ctx}: invalid work_class {explicit_wc!r}")
                    explicit_wc = None

            flags = str(item.get("flags") or "")
            notes = str(item["notes"]) if item.get("notes") is not None else None
            work_class = _infer_flag_work_class(explicit_wc, diag_suffix, flags)

            source_tag = (
                str(item.get("source_tag") or item.get("upstream_tag")).strip()
                if (item.get("source_tag") or item.get("upstream_tag")) is not None
                else None
            )
            compiler_version = (
                str(item.get("compiler_version") or item.get("compiler_identity")).strip()
                if (item.get("compiler_version") or item.get("compiler_identity")) is not None
                else None
            )
            reported_version = _parse_reported_version(
                compiler_version,
                str(item["reported_version"]) if item.get("reported_version") is not None else None,
            )
            version = str(item["version"]).strip() if item.get("version") is not None else (source_tag or reported_version)
            is_historical_hint = bool(
                notes and ("historical 3-way baseline" in notes.lower() or "historical three-way" in notes.lower())
            )

            participant = classify_participant(
                language=language or "unknown",
                backend=item.get("backend") if isinstance(item.get("backend"), str) else None,
                role_override=role_override,
                tier=host_tier,
                label=item.get("label") if isinstance(item.get("label"), str) else None,
                version=version,
                flags=flags,
                work_class=work_class,
                diag_suffix=diag_suffix,
                is_historical_hint=is_historical_hint,
            )
            if is_control_suite and participant.role == "primary":
                participant = ParticipantInfo(
                    canonical_language=participant.canonical_language, backend=participant.backend,
                    backend_description=participant.backend_description,
                    participant_id=participant.participant_id, display_name=participant.display_name,
                    role="diagnostic", is_gordon=participant.is_gordon,
                    is_gordon_native=participant.is_gordon_native, version_label=participant.version_label,
                )
            if participant.is_gordon and not participant.is_gordon_native and role_override == "primary":
                result.errors.append(f"{ctx}: Gordon non-native backend ({participant.backend}) cannot be promoted to role='primary'")
            if work_class == "same_actual_work" and role_override == "primary":
                result.errors.append(f"{ctx}: same_actual_work diagnostic cannot be mixed into role='primary'")

            # Exact-key curated disclosure (never substring-guessed from notes!).
            disc_profile = detect_disclosure_profile_for_item(item)
            disc = lookup_disclosure(suite_str, group_case, participant.participant_id, profile=disc_profile)
            work_tag = str(item["work_tag"]) if item.get("work_tag") is not None else None
            work_note = str(item["work_note"]) if item.get("work_note") is not None else None
            hw_tier = str(item["hw_tier"]) if item.get("hw_tier") is not None else None
            exclude_from_ranking = bool(item.get("exclude_from_ranking", False))
            unranked_reason = str(item["unranked_reason"]).strip() if item.get("unranked_reason") else None
            if disc is not None:
                overrode_explicit_wc = explicit_wc is not None and explicit_wc != disc.work_class
                work_class = disc.work_class
                work_tag = work_tag or disc.short_tag
                work_note = disc.summary if overrode_explicit_wc else (work_note or disc.summary)
                hw_tier = hw_tier or disc.hw_tier
                if disc.exclude_from_ranking:
                    exclude_from_ranking = True
                    unranked_reason = unranked_reason or disc.unranked_reason

            runnable_expected = (host_tier in ("A", "B")) and (kind != "non_comparable")
            argv = item.get("argv") if item.get("argv") is not None else []
            if not isinstance(argv, list) or not all(isinstance(a, str) for a in argv):
                result.errors.append(f"{ctx}: 'argv' must be an array of strings")
                argv = []
            elif runnable_expected:
                if not argv or not os.path.isabs(argv[0]):
                    result.errors.append(f"{ctx}: argv[0] must be a non-empty absolute path")
                elif check_files and (not Path(argv[0]).is_file() or not os.access(argv[0], os.X_OK)):
                    result.errors.append(f"{ctx}: executable missing or not +x: {argv[0]}")

            cwd = item.get("cwd") if isinstance(item.get("cwd"), str) else None
            if runnable_expected:
                if not cwd or not os.path.isabs(cwd):
                    result.errors.append(f"{ctx}: 'cwd' must be an absolute path")
                elif check_files and not Path(cwd).is_dir():
                    result.errors.append(f"{ctx}: cwd directory not found: {cwd}")

            env = item.get("env") or {}
            if not isinstance(env, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in env.items()):
                result.errors.append(f"{ctx}: 'env' must map string -> string")
                env = {}

            stdin = item.get("stdin")
            if stdin is not None:
                if not isinstance(stdin, str) or not os.path.isabs(stdin):
                    result.errors.append(f"{ctx}: 'stdin' must be null or an absolute path")
                elif check_files and runnable_expected and not Path(stdin).is_file():
                    result.errors.append(f"{ctx}: stdin file not found: {stdin}")

            source = item.get("source")
            if source is None and host_tier != "C":
                (result.errors if strict else result.warnings).append(f"{ctx}: missing 'source'")
            elif isinstance(source, str) and check_files and host_tier != "C" and source and not Path(source).exists():
                result.warnings.append(f"{ctx}: source path not found: {source}")

            revision = str(item.get("revision") or "").strip()
            if not revision:
                (result.errors if strict else result.warnings).append(f"{ctx}: missing pinned 'revision'")

            expected_stdout = item.get("expected_stdout")
            if expected_stdout is not None and not isinstance(expected_stdout, str):
                result.errors.append(f"{ctx}: 'expected_stdout' must be string or null")
                expected_stdout = None
            expected_stdout_file = item.get("expected_stdout_file")
            if expected_stdout_file is not None and check_files and not Path(expected_stdout_file).is_file():
                result.errors.append(f"{ctx}: expected_stdout_file not found: {expected_stdout_file}")
            expected_stdout_sha256 = item.get("expected_stdout_sha256")
            if expected_stdout_sha256 is not None and (not isinstance(expected_stdout_sha256, str) or len(expected_stdout_sha256) != 64):
                result.errors.append(f"{ctx}: invalid 'expected_stdout_sha256'")
                expected_stdout_sha256 = None
            expected_stdout_bytes = item.get("expected_stdout_bytes")
            if expected_stdout_bytes is not None and (not isinstance(expected_stdout_bytes, int) or expected_stdout_bytes < 0):
                result.errors.append(f"{ctx}: invalid 'expected_stdout_bytes'")
                expected_stdout_bytes = None

            declared_bin_sha = (
                str(item["binary_sha256"]).lower()
                if isinstance(item.get("binary_sha256"), str) and len(item["binary_sha256"]) == 64
                else None
            )
            declared_src_sha = (
                str(item["source_sha256"]).lower()
                if isinstance(item.get("source_sha256"), str) and len(item["source_sha256"]) == 64
                else None
            )
            ext_inputs = _extract_external_inputs(item)
            if check_files and runnable_expected:
                if declared_bin_sha and argv and Path(argv[0]).is_file():
                    act = sha256_file(Path(argv[0]))
                    if act != declared_bin_sha:
                        result.errors.append(f"{ctx}: binary_sha256 mismatch ({act[:12]} != {declared_bin_sha[:12]})")
                if declared_src_sha and isinstance(source, str) and Path(source).is_file():
                    act = sha256_file(Path(source))
                    if act != declared_src_sha:
                        result.errors.append(f"{ctx}: source_sha256 mismatch ({act[:12]} != {declared_src_sha[:12]})")
                for ext in ext_inputs:
                    ep = Path(ext.path)
                    if not ep.is_file():
                        result.errors.append(f"{ctx}: external input missing: {ext.path}")
                    else:
                        if ext.expected_bytes is not None and ep.stat().st_size != ext.expected_bytes:
                            result.errors.append(f"{ctx}: external input byte size mismatch: {ext.path}")
                        if ext.expected_sha256 is not None and sha256_file(ep) != ext.expected_sha256:
                            result.errors.append(f"{ctx}: external input sha256 mismatch: {ext.path}")

            entry = CaseEntry(
                suite=suite_str, case=group_case, raw_case=raw_case_str, language=language,
                argv=argv, cwd=cwd, env=env, stdin=stdin, source=source, revision=revision,
                flags=flags, expected_stdout=expected_stdout, participant=participant,
                tier=host_tier, semantic_tier=semantic_tier,
                track=normalize_track(item.get("track"), suite_str, group_case),
                kind=kind, variant_id=variant_id, raw_variant=raw_variant,
                is_primary_declared=is_primary_decl,
                semantic_signature=str(item["semantic_signature"]).strip() or None if item.get("semantic_signature") else None,
                work_class=work_class, hw_tier=hw_tier, work_tag=work_tag, work_note=work_note,
                exclude_from_ranking=exclude_from_ranking, unranked_reason=unranked_reason,
                is_reference=bool(item.get("is_reference", False)),
                expected_stdout_file=expected_stdout_file,
                expected_stdout_sha256=expected_stdout_sha256.lower() if expected_stdout_sha256 else None,
                expected_stdout_bytes=expected_stdout_bytes,
                declared_binary_sha256=declared_bin_sha, declared_source_sha256=declared_src_sha,
                external_inputs=ext_inputs,
                output_check=_parse_output_check(item.get("output_check"), ctx, result.errors),
                version=version, source_tag=source_tag, reported_version=reported_version,
                compiler_version=compiler_version,
                license=str(item["license"]) if item.get("license") is not None else None,
                origin_url=str(item.get("origin_url") or item.get("upstream_repo")).strip() if (item.get("origin_url") or item.get("upstream_repo")) else None,
                notes=notes, reason=reason,
                threads=int(item.get("threads", 1)),
                timeout_sec=float(item.get("timeout_sec", 120.0)),
                upstream_claimed_ms=float(item["upstream_claimed_ms"]) if item.get("upstream_claimed_ms") is not None else None,
                upstream_host_note=str(item["upstream_host_note"]) if item.get("upstream_host_note") is not None else None,
                manifest_file=str(mpath), manifest_index=idx,
            )
            result.entries.append(entry)

    _disambiguate_multi_version(result.entries)

    seen_keys: dict[str, str] = {}
    group_has_oracle: dict[tuple[str, str, str, str], bool] = {}
    for entry in result.entries:
        ctx = f"{entry.manifest_file}[{entry.manifest_index}]"
        if entry.entry_key in seen_keys:
            result.errors.append(f"{ctx}: duplicate entry key {entry.entry_key!r} (already in {seen_keys[entry.entry_key]})")
        else:
            seen_keys[entry.entry_key] = ctx
        if entry.semantic_signature:
            group_signatures.setdefault(entry.group_key, {})[entry.participant.participant_id] = entry.semantic_signature
        has_o = (entry.expected_stdout is not None) or bool(entry.expected_stdout_file) or bool(entry.expected_stdout_sha256)
        group_has_oracle[entry.group_key] = group_has_oracle.get(entry.group_key, False) or has_o

    for gkey, sig_map in group_signatures.items():
        if len(set(sig_map.values())) > 1:
            result.errors.append(f"group {gkey} mixes conflicting semantic_signature values: {sig_map}")

    if require_oracle:
        for entry in result.entries:
            if entry.tier in ("A", "B") and entry.kind != "non_comparable":
                if not group_has_oracle.get(entry.group_key, False):
                    result.errors.append(
                        f"{entry.entry_key}: formal mode requires expected_stdout / expected_stdout_sha256 on group {entry.group_key}"
                    )

    return result


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def sha256_path(path: Path) -> dict[str, Any]:
    if path.is_file():
        return {"type": "file", "sha256": sha256_file(path), "bytes": path.stat().st_size}
    if path.is_dir():
        h = hashlib.sha256()
        count = total_bytes = 0
        for child in sorted(path.rglob("*")):
            if child.is_file():
                digest = sha256_file(child)
                h.update(f"{child.relative_to(path).as_posix()}\0{digest}\n".encode("utf-8"))
                count += 1
                total_bytes += child.stat().st_size
        return {"type": "dir", "sha256": h.hexdigest(), "files": count, "bytes": total_bytes}
    return {"type": "missing", "sha256": None, "bytes": 0}
