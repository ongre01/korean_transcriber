"""Shared skeleton of the one-shot multi-microphone Qt analysis commands.

``multimic_alignment.py`` and ``multimic_quality.py`` each answer one request
for a normalized multi-input manifest with exactly one strict JSON object on
stdout.  Diagnostic output and tracebacks go to stderr.  This module holds the
parts of that contract the two commands share: the request parser, manifest
loading, the checked ``to_dict()`` serialization of engine results, the error
payloads and the ``main()`` control flow.  What each command analyzes and how
it shapes the result stays in its own module.
"""

from __future__ import annotations

import argparse
from contextlib import redirect_stdout
from dataclasses import dataclass
import importlib
import json
from pathlib import Path
import sys
import traceback
from typing import Callable, Dict, TextIO, Tuple, Union


RESPONSE_VERSION = 1

ManifestLoader = Callable[[Union[str, Path]], Dict[str, object]]
Analyzer = Callable[[Dict[str, object], object], Tuple[Dict[str, object], int]]


class ContractError(ValueError):
    """A caller-controlled request or API-contract error."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class CommandSpec:
    """What differs between the analysis commands' responses."""

    error_type: type[ContractError]
    description: str
    diagnostic_prefix: str
    fallback_contract_code: str
    cancelled_message: str
    failure_code: str
    failure_message: str


class ContractArgumentParser(argparse.ArgumentParser):
    """Return parser failures through the JSON response contract."""

    def __init__(self, *args, error_type: type[ContractError], **kwargs) -> None:
        self._error_type = error_type
        super().__init__(*args, **kwargs)

    def error(self, message: str) -> None:
        raise self._error_type("invalid_arguments", message)

    def exit(self, status: int = 0, message: str | None = None) -> None:
        detail = message.strip() if message else "help requested"
        raise self._error_type("invalid_arguments", detail)


def build_manifest_parser(spec: CommandSpec) -> argparse.ArgumentParser:
    parser = ContractArgumentParser(
        description=spec.description,
        add_help=False,
        error_type=spec.error_type,
    )
    parser.add_argument("--multi-input-manifest", required=True, metavar="JSON_PATH")
    return parser


def load_manifest_with_bridge(
    manifest_path: str | Path,
    error_type: type[ContractError],
) -> dict[str, object]:
    bridge = importlib.import_module("backend_bridge")
    try:
        return bridge.load_multi_input_manifest(manifest_path)
    except bridge.BridgeArgumentError as exc:
        raise error_type("invalid_manifest", str(exc)) from exc


def default_multimic_module():
    return importlib.import_module("multimic")


def strict_payload_text(payload: dict[str, object]) -> str:
    return json.dumps(
        payload,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    )


def write_diagnostic(stream: TextIO, exc: BaseException) -> None:
    traceback.print_exception(type(exc), exc, exc.__traceback__, file=stream)
    stream.flush()


def manifest_sources(
    manifest_inputs: list[object],
    error_type: type[ContractError],
) -> tuple[list[str], list[dict[str, object]]]:
    """Paths and labeled source rows of the normalized manifest inputs."""

    paths: list[str] = []
    sources: list[dict[str, object]] = []
    for input_index, item in enumerate(manifest_inputs):
        if not isinstance(item, dict):
            raise error_type(
                "invalid_manifest",
                f"The normalized manifest input {input_index} must be an object.",
            )
        path = item.get("path")
        label = item.get("label")
        if not isinstance(path, str) or not path:
            raise error_type(
                "invalid_manifest",
                f"The normalized manifest input {input_index} has no path.",
            )
        if not isinstance(label, str) or not label:
            raise error_type(
                "invalid_manifest",
                f"The normalized manifest input {input_index} has no label.",
            )
        paths.append(path)
        sources.append(
            {
                "input_index": input_index,
                "path": path,
                "label": label,
            }
        )
    return paths, sources


def serialized_item(
    value: object,
    description: str,
    error_type: type[ContractError],
    code: str,
) -> dict[str, object]:
    """``value.to_dict()``, or a contract error when that is not an object."""

    to_dict = getattr(value, "to_dict", None)
    if not callable(to_dict):
        raise error_type(code, f"{description} did not provide to_dict().")
    payload = to_dict()
    if not isinstance(payload, dict):
        raise error_type(code, f"{description} did not serialize to an object.")
    return payload


def serialized_items(
    values: object,
    description: str,
    error_type: type[ContractError],
    code: str,
) -> list[dict[str, object]]:
    """:func:`serialized_item` of every item of an iterable engine result."""

    try:
        items = tuple(values)  # type: ignore[arg-type]
    except TypeError as exc:
        raise error_type(code, f"{description} must be iterable.") from exc
    return [serialized_item(item, description, error_type, code) for item in items]


def is_preparation_error(exc: BaseException, multimic_module) -> bool:
    """Whether ``exc`` is the engine's expected input-preparation failure."""

    preparation_error_type = getattr(
        multimic_module,
        "MultiAudioPreparationError",
        None,
    )
    return isinstance(preparation_error_type, type) and isinstance(
        exc,
        preparation_error_type,
    )


def preparation_error_payload(
    exc: BaseException,
    error_type: type[ContractError],
    code: str,
) -> dict[str, object]:
    """Response for inputs that could not be prepared, with their failures.

    ``code`` is the contract error code used when the engine's failures or
    warnings cannot be serialized.
    """

    detail = str(exc).strip()
    return {
        "version": RESPONSE_VERSION,
        "ok": False,
        "kind": "preparation",
        "code": "preparation_failed",
        "message": detail or "Multi-audio input preparation failed.",
        "errors": serialized_items(
            getattr(exc, "failures", ()),
            "A preparation failure",
            error_type,
            code,
        ),
        "warnings": serialized_items(
            getattr(exc, "warnings", ()),
            "A preparation warning",
            error_type,
            code,
        ),
    }


def error_payload(kind: str, code: str, message: str) -> dict[str, object]:
    return {
        "version": RESPONSE_VERSION,
        "ok": False,
        "kind": kind,
        "code": code,
        "message": message,
        "errors": [],
        "warnings": [],
    }


def contract_error_payload(exc: ContractError) -> dict[str, object]:
    return error_payload("contract", exc.code, str(exc))


def dependency_error_payload(exc: ModuleNotFoundError) -> dict[str, object]:
    module_name = exc.name or "unknown"
    return error_payload(
        "dependency",
        "dependency_missing",
        f"Required Python module is not installed: {module_name}.",
    )


def unexpected_error_payload(spec: CommandSpec) -> dict[str, object]:
    return error_payload("unexpected", spec.failure_code, spec.failure_message)


def run_manifest_command(
    spec: CommandSpec,
    analyze: Analyzer,
    argv: list[str] | None = None,
    *,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    multimic_module=None,
    manifest_loader: ManifestLoader | None = None,
) -> int:
    """Run one manifest request and emit exactly one JSON response object."""

    output = stdout if stdout is not None else sys.stdout
    diagnostic = stderr if stderr is not None else sys.stderr
    exit_code = 1

    try:
        args = build_manifest_parser(spec).parse_args(argv)
        with redirect_stdout(diagnostic):
            if manifest_loader is not None:
                manifest = manifest_loader(args.multi_input_manifest)
            else:
                manifest = load_manifest_with_bridge(
                    args.multi_input_manifest,
                    spec.error_type,
                )
            if not isinstance(manifest, dict):
                raise spec.error_type(
                    "invalid_manifest",
                    "The normalized manifest must be an object.",
                )
            engine = multimic_module or default_multimic_module()
            payload, exit_code = analyze(manifest, engine)
    except spec.error_type as exc:
        diagnostic.write(f"{spec.diagnostic_prefix}: {exc}\n")
        diagnostic.flush()
        payload = contract_error_payload(exc)
        exit_code = 2
    except ModuleNotFoundError as exc:
        write_diagnostic(diagnostic, exc)
        payload = dependency_error_payload(exc)
        exit_code = 1
    except (TypeError, ValueError) as exc:
        write_diagnostic(diagnostic, exc)
        payload = contract_error_payload(
            spec.error_type(spec.fallback_contract_code, str(exc))
        )
        exit_code = 2
    except KeyboardInterrupt:
        payload = error_payload("cancelled", "cancelled", spec.cancelled_message)
        exit_code = 130
    except Exception as exc:
        write_diagnostic(diagnostic, exc)
        payload = unexpected_error_payload(spec)
        exit_code = 1

    try:
        serialized = strict_payload_text(payload)
    except Exception as exc:
        write_diagnostic(diagnostic, exc)
        payload = unexpected_error_payload(spec)
        serialized = strict_payload_text(payload)
        exit_code = 1

    output.write(serialized + "\n")
    output.flush()
    return exit_code


def configure_standard_streams() -> None:
    """Make stdout and stderr strict UTF-8 with LF newlines and no buffering."""

    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(
                encoding="utf-8",
                errors="strict",
                newline="\n",
                write_through=True,
            )
