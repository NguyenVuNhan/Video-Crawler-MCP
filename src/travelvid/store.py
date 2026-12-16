"""On-disk JSON and frame storage for extraction results."""

from __future__ import annotations

import os
import re
import shutil
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from travelvid.models import ExtractionResult

_FRAME_NAME_RE = re.compile(r"\d+_\d+\.jpg")


class ResultStore:
    """Stores `ExtractionResult` JSON files and frame JPEGs under `data_dir`."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self._results_dir = self.data_dir / "results"
        self._frames_root = self.data_dir / "frames"

    def _result_path(self, key: str) -> Path:
        return self._results_dir / f"{key}.json"

    def get(self, key: str) -> ExtractionResult | None:
        """Return the cached `ExtractionResult` for *key*, or `None` if missing."""
        path = self._result_path(key)
        if not path.is_file():
            return None
        return ExtractionResult.model_validate_json(path.read_text(encoding="utf-8"))

    def put(self, key: str, result: ExtractionResult) -> None:
        """Atomically persist *result* as UTF-8 JSON for *key*."""
        self._results_dir.mkdir(parents=True, exist_ok=True)
        target = self._result_path(key)
        payload = result.model_dump_json().encode("utf-8")

        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=self._results_dir,
                prefix=f".{key}.",
                suffix=".tmp",
                delete=False,
            ) as tmp_file:
                tmp_path = Path(tmp_file.name)
                tmp_file.write(payload)
                tmp_file.flush()
                os.fsync(tmp_file.fileno())
            os.replace(tmp_path, target)
        except BaseException:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)
            raise

    def frames_dir(self, key: str) -> Path:
        """Create and return the frames directory for *key*."""
        directory = self._frames_root / key
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    def frame_path(self, key: str, name: str) -> Path | None:
        """Return the path to frame *name* for *key* if valid and existing, else `None`."""
        if not key or "/" in key or "\\" in key or ".." in key:
            return None
        if not _FRAME_NAME_RE.fullmatch(name):
            return None
        candidate = self._frames_root / key / name
        return candidate if candidate.is_file() else None

    def purge_older_than(self, days: int) -> int:
        """Remove cached results and frame dirs older than *days*; return count removed."""
        if days <= 0 or not self._results_dir.is_dir():
            return 0

        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        removed = 0
        for result_file in list(self._results_dir.glob("*.json")):
            result = ExtractionResult.model_validate_json(
                result_file.read_text(encoding="utf-8")
            )
            created_at = result.created_at
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=timezone.utc)
            if created_at < cutoff:
                key = result_file.stem
                result_file.unlink(missing_ok=True)
                shutil.rmtree(self._frames_root / key, ignore_errors=True)
                removed += 1
        return removed
