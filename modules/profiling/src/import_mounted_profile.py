"""Import one operator-published Profile batch from a locally mounted directory."""
import argparse
import json
import sqlite3
from pathlib import Path

from modules.profiling.src.import_training_profile import prepare_profile, publish_profile
from modules.common.training_identity import MAX_BYTES, profile_identity


def read_batch(batch, registry, namespace=None):
    batch = batch.resolve(strict=True)
    manifest = batch / "profile-batch.json"
    if manifest.is_symlink() or not manifest.is_file():
        raise ValueError("batch requires a regular profile-batch.json")
    with manifest.open("rb") as handle:
        data = handle.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("batch manifest exceeds size limit")
    metadata = json.loads(data)
    if not isinstance(metadata, dict) or not isinstance(metadata.get("identity"), dict):
        raise ValueError("batch manifest must specify identity")
    identity = profile_identity(metadata["identity"])
    if namespace is not None and identity["namespace"] != namespace:
        raise PermissionError("batch namespace is outside tool scope")
    directory = metadata.get("capture_dir")
    if not isinstance(directory, str) or not directory.strip():
        raise ValueError("batch manifest must specify capture_dir")
    relative = Path(directory)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("capture_dir must be a relative subdirectory or dot")
    capture = (batch / relative).resolve(strict=True)
    if capture != batch / relative or not capture.is_dir():
        raise ValueError("capture_dir must resolve to a directory inside the batch")
    registry = registry.resolve()
    if registry.is_relative_to(batch):
        raise ValueError("registry must be outside the read-only batch directory")
    trace_ref = metadata.get("trace_ref")
    if trace_ref is None:
        trace_ref = capture.as_posix()
    if not isinstance(trace_ref, str) or not trace_ref.strip():
        raise ValueError("trace_ref must be a nonempty string")
    expected = metadata.get("expected_ranks")
    if expected is not None and (
        not isinstance(expected, list) or not expected
        or any(type(rank) is not int or rank < 0 for rank in expected)
    ):
        raise ValueError("expected_ranks must be a nonempty list of nonnegative integers")
    encoded = prepare_profile(capture, identity, trace_ref, expected, mounted_batch=True)
    return identity, encoded


def import_batch(batch, registry):
    identity, encoded = read_batch(batch, registry)
    try:
        path, _ = publish_profile(registry, identity, encoded, mounted_batch=True)
    except FileExistsError as error:
        raise ValueError(str(error)) from error
    summary = json.loads(encoded)
    return {"status": "available", "registry_path": str(path), "identity": identity,
            "trace_ref": summary["trace_ref"], "coverage": summary["coverage"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", required=True, type=Path, help="Mounted batch directory")
    parser.add_argument("--registry", required=True, type=Path, help="Local writable Profile registry")
    args = parser.parse_args()
    try:
        result = import_batch(args.batch, args.registry)
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
        parser.exit(2, f"Profile import failed: {error}\n")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
