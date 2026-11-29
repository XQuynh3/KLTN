import json
import os
import re
import uuid
from pathlib import Path

import pandas as pd
from fastapi import HTTPException


def base_dir() -> Path:
    return Path(os.getenv("DATA_DIR", str(Path(__file__).resolve().parents[1] / "runtime_data"))).resolve()


def validate_storage_access() -> Path:
    """Fail early when persistence is unavailable for an operation that needs it."""
    root = base_dir()
    root.mkdir(parents=True, exist_ok=True)
    probe = root / f".storage-check-{uuid.uuid4().hex}.tmp"
    try:
        descriptor = os.open(probe, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(descriptor)
        probe.unlink()
    except OSError as exc:
        try:
            probe.unlink(missing_ok=True)
        except OSError:
            pass
        raise HTTPException(status_code=503, detail={"code": "STORAGE_UNAVAILABLE", "path": str(root)}) from exc
    return root


VALID = re.compile(r"^[a-z]+_[0-9a-f]{16}$")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def _path(category: str, ident: str, suffix: str = ".json") -> Path:
    if not VALID.fullmatch(ident):
        raise HTTPException(status_code=404, detail=f"Invalid {category} id")
    return base_dir() / category / f"{ident}{suffix}"


def put_json(category: str, ident: str, value: dict):
    path = _path(category, ident)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(
        json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2, default=str),
        encoding="utf-8",
    )
    temp.replace(path)


def get_json(category: str, ident: str) -> dict:
    path = _path(category, ident)
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"{ident} not found")
    return json.loads(path.read_text(encoding="utf-8"))


def list_json(category: str) -> list[dict]:
    directory = base_dir() / category
    if not directory.exists():
        return []
    output = []
    for path in sorted(directory.glob("*.json")):
        try:
            output.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            continue
    return output


def list_json_with_ids(category: str) -> list[tuple[str, dict]]:
    """Read persisted JSON records together with their storage IDs for audit export."""
    directory = base_dir() / category
    if not directory.exists():
        return []
    output = []
    for path in sorted(directory.glob("*.json")):
        try:
            output.append((path.stem, json.loads(path.read_text(encoding="utf-8"))))
        except (OSError, json.JSONDecodeError):
            continue
    return output


def save_dataset(ident: str, frame: pd.DataFrame):
    path = _path("datasets", ident, ".csv")
    path.parent.mkdir(parents=True, exist_ok=True)
    # Frozen reference input uses CRLF. Do not let the host OS change the
    # processed-source hash when exactly the same raw CSV is uploaded again.
    frame.to_csv(path, index=False, date_format="%Y-%m-%d %H:%M:%S", lineterminator="\r\n")


def get_dataset(ident: str) -> pd.DataFrame:
    path = _path("datasets", ident, ".csv")
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"{ident} not found")
    return pd.read_csv(
        path,
        dtype={
            "invoice_no": "string",
            "stock_code": "string",
            "customer_id": "string",
            "country": "string",
            "description": "string",
        },
        parse_dates=["invoice_date"],
    )
