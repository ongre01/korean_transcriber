#!/usr/bin/env python
"""One-shot Qt bridge for offline multi-microphone time alignment.

The full transcription bridge intentionally does not process multi-input jobs
yet.  This small command exposes only the already implemented preparation and
alignment stages so the MM-DEV-006 dialog can run them in a cancellable
``QProcess``.

stdout is reserved for exactly one strict JSON object.  Diagnostic output and
tracebacks are written to stderr.  A completed analysis exits with status zero
even when one or more input recordings could not be aligned; those expected
algorithm results are represented by ``alignment.success == false`` and the
per-input failure fields.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Callable, TextIO

from manifest_command import (
    RESPONSE_VERSION,
    CommandSpec,
    ContractError,
    build_manifest_parser,
    configure_standard_streams,
    is_preparation_error,
    manifest_sources,
    preparation_error_payload,
    run_manifest_command,
    serialized_item,
    serialized_items,
)


class AlignmentContractError(ContractError):
    """A caller-controlled request or API-contract error."""


COMMAND = CommandSpec(
    error_type=AlignmentContractError,
    description="Analyze multi-microphone time alignment for the Qt frontend",
    diagnostic_prefix="Alignment contract error",
    fallback_contract_code="alignment_contract_error",
    cancelled_message="Multi-audio alignment was cancelled.",
    failure_code="alignment_failed",
    failure_message="Multi-audio alignment failed.",
)


def build_parser() -> argparse.ArgumentParser:
    return build_manifest_parser(COMMAND)


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    return build_parser().parse_args(argv)


def _analyze_manifest(
    manifest: dict[str, object],
    multimic_module,
) -> tuple[dict[str, object], int]:
    try:
        manifest_inputs = manifest["inputs"]
        reference_index = manifest["reference_index"]
    except (KeyError, TypeError) as exc:
        raise AlignmentContractError(
            "invalid_manifest",
            "The normalized manifest is missing inputs or reference_index.",
        ) from exc

    if not isinstance(manifest_inputs, list):
        raise AlignmentContractError(
            "invalid_manifest",
            "The normalized manifest inputs must be an array.",
        )

    paths, sources = manifest_sources(manifest_inputs, AlignmentContractError)

    try:
        prepared = multimic_module.prepare_multi_audio_inputs(paths)
    except Exception as exc:
        if is_preparation_error(exc, multimic_module):
            return (
                preparation_error_payload(
                    exc,
                    AlignmentContractError,
                    "invalid_preparation_result",
                ),
                1,
            )
        raise

    report = multimic_module.align_prepared_inputs(
        prepared,
        reference_index=reference_index,
    )
    alignment_payload = serialized_item(
        report,
        "The multi-audio alignment result",
        AlignmentContractError,
        "invalid_alignment_result",
    )

    return (
        {
            "version": RESPONSE_VERSION,
            "ok": True,
            "warnings": serialized_items(
                getattr(prepared, "warnings", ()),
                "A preparation warning",
                AlignmentContractError,
                "invalid_preparation_result",
            ),
            "sources": sources,
            "alignment": alignment_payload,
        },
        0,
    )


def main(
    argv: list[str] | None = None,
    *,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    multimic_module=None,
    manifest_loader: Callable[[str | Path], dict[str, object]] | None = None,
) -> int:
    """Run one alignment request and emit exactly one JSON response object."""

    return run_manifest_command(
        COMMAND,
        _analyze_manifest,
        argv,
        stdout=stdout,
        stderr=stderr,
        multimic_module=multimic_module,
        manifest_loader=manifest_loader,
    )


if __name__ == "__main__":
    configure_standard_streams()
    raise SystemExit(main())
