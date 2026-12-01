"""Streaming, causal acquisition of timestamped CSV measurements."""

import csv
from dataclasses import dataclass
import math
from pathlib import Path
from typing import Dict, Optional, Sequence, TextIO, Union


@dataclass(frozen=True)
class SensorReading:
    """A reading at its original timestamp, with its source metadata."""

    sensor_id: str
    timestamp_seconds: float
    measurements: Dict[str, float]
    provenance: Dict[str, str]


@dataclass(frozen=True)
class ReadingSelection:
    """Selected reading and its age; stale does not imply sensor failure."""

    reading: Optional[SensorReading]
    age_seconds: Optional[float]
    state: str  # unavailable, current, or stale


class NumericSensor:
    """Stream a CSV with one-row lookahead and monotonic sample-and-hold.

    Validation is incremental: malformed later rows are reported when reached,
    not necessarily at construction. After EOF the last reading is held and may
    become stale. Queries must be finite and nondecreasing.
    """

    def __init__(self, path: Union[str, Path], sensor_id: str, measurement_columns: Sequence[str],
                 *, timestamp_column: str = "timestamp_seconds",
                 provenance_columns: Sequence[str] = ("data_source", "scenario", "random_seed"),
                 max_age: Optional[float] = None) -> None:
        if not sensor_id or not measurement_columns:
            raise ValueError("Sensor ID and measurement columns are required")
        columns = [timestamp_column, *measurement_columns, *provenance_columns]
        if any(not isinstance(c, str) or not c for c in columns) or len(set(columns)) != len(columns):
            raise ValueError("Column names must be nonempty and unique")
        if max_age is not None and (not math.isfinite(max_age) or max_age < 0):
            raise ValueError("Maximum age must be finite and non-negative")
        self.sensor_id = sensor_id
        self.measurement_columns = tuple(measurement_columns)
        self.provenance_columns = tuple(provenance_columns)
        self.timestamp_column = timestamp_column
        self.max_age = max_age
        self._file: TextIO = Path(path).open(newline="", encoding="utf-8-sig")
        self._last_query = None
        self._last_timestamp = None
        self._current = None
        self._closed = False
        try:
            self._reader = csv.DictReader(self._file, strict=True)
            headers = self._reader.fieldnames
            if not headers or len(set(headers)) != len(headers) or not set(columns).issubset(headers):
                raise ValueError("CSV has missing or duplicate required columns")
            self._next = self._read_row()
            if self._next is None:
                raise ValueError("CSV contains no readings")
        except BaseException:
            self.close()
            raise

    def _read_row(self) -> Optional[SensorReading]:
        try:
            row = next(self._reader, None)
            if row is None:
                return None
            if None in row or any(value is None for value in row.values()):
                raise ValueError("Incorrect CSV field count")
            timestamp = float(row[self.timestamp_column])
            measurements = {name: float(row[name]) for name in self.measurement_columns}
            provenance = {name: row[name].strip() for name in self.provenance_columns}
            if not math.isfinite(timestamp) or not all(math.isfinite(value) for value in measurements.values()):
                raise ValueError("Timestamp and measurements must be finite")
            if any(not value for value in provenance.values()):
                raise ValueError("Provenance fields must not be empty")
            if self._last_timestamp is not None and timestamp <= self._last_timestamp:
                raise ValueError("Timestamps must be strictly increasing")
            self._last_timestamp = timestamp
            return SensorReading(self.sensor_id, timestamp, measurements, provenance)
        except (ValueError, TypeError, csv.Error) as exc:
            raise ValueError(f"Invalid CSV reading near line {self._reader.line_num}: {exc}") from exc

    def read_at(self, timestamp_seconds: float) -> ReadingSelection:
        """Select the newest reading no later than the requested timestamp."""
        if self._closed:
            raise ValueError("Sensor is closed")
        if not math.isfinite(timestamp_seconds):
            raise ValueError("Query timestamp must be finite")
        if self._last_query is not None and timestamp_seconds < self._last_query:
            raise ValueError("Query timestamps must be nondecreasing")
        self._last_query = timestamp_seconds
        try:
            while self._next is not None and self._next.timestamp_seconds <= timestamp_seconds:
                self._current = self._next
                self._next = self._read_row()
        except Exception:
            self.close()
            raise
        if self._current is None:
            return ReadingSelection(None, None, "unavailable")
        age = timestamp_seconds - self._current.timestamp_seconds
        state = "stale" if self.max_age is not None and age > self.max_age else "current"
        return ReadingSelection(self._current, age, state)

    def close(self) -> None:
        """Close the CSV stream."""
        if not self._closed:
            self._closed = True
            self._file.close()

    def __enter__(self) -> "NumericSensor":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()
