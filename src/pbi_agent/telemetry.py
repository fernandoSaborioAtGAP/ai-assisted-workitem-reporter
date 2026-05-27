"""Per-invocation JSONL telemetry recorder.

Stub for Phase 0. Implemented in Phase 1. See DESIGN §11.2 and IMPLEMENTATION §8.5.
"""

from __future__ import annotations


class TelemetryRecorder:
    """Records structured telemetry for one invocation.

    One JSON object per stage per attempt is appended to the configured JSONL file.
    Privacy invariant: never accepts extracted text, draft contents, or PBI field values.
    """

    def record(self, stage: str, **kwargs: object) -> None:
        """Append one telemetry record for the given stage."""
        raise NotImplementedError
