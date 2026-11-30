"""Live-traffic liveness memory keyed by upstream model row id.

Pair marks on ``CredentialModelAccess`` remember which *key* failed a model;
this small in-memory registry remembers that the *model itself* is dying.
That distinction is what lets the router demote a dead upstream below
lower-priority live upstreams instead of paying one failed attempt per
credential on every request.

Deliberately soft, in-memory, and self-healing — mirroring the conventions
of ``model_latency.ModelLatencyTracker``:

* demotion is an ordering penalty, never an exclusion: when every upstream
  is demoted the demoted ones still serve as last resort;
* hard model-gone verdicts (``model_not_found``) demote on first sight;
* softer repeated model-scoped failures accumulate toward a threshold;
* a TTL gives the model a natural half-open retry, and any positive live
  outcome clears the mark — probes remain the resurrection authority, and
  durable pair marks in the database are untouched either way.
"""

from __future__ import annotations

import time
from collections import OrderedDict, deque

# How long a demotion holds before the model gets a natural half-open retry.
# Sized to the probe cadence (~5 min) so a revived model is re-evidenced
# around the time its demotion expires anyway.
_DEMOTE_TTL_SECONDS = 300.0

# Window over which repeated soft failures accumulate toward demotion.
_DEMOTE_WINDOW_SECONDS = 300.0

# Soft failures inside the window required to demote.  One flaky response is
# noise; two close together is a pattern.
_DEMOTE_FAILURE_THRESHOLD = 2

_MAX_TRACKED_MODELS = 4096


class ModelLivenessTracker:
    """Bounded demotion registry keyed by ``UpstreamModel.id``."""

    def __init__(
        self,
        *,
        demote_ttl_seconds: float = _DEMOTE_TTL_SECONDS,
        window_seconds: float = _DEMOTE_WINDOW_SECONDS,
        failure_threshold: int = _DEMOTE_FAILURE_THRESHOLD,
        max_models: int = _MAX_TRACKED_MODELS,
    ) -> None:
        self._demote_ttl_seconds = demote_ttl_seconds
        self._window_seconds = window_seconds
        self._failure_threshold = failure_threshold
        self._max_models = max_models
        self._failures: OrderedDict[str, deque[float]] = OrderedDict()
        self._demoted_until: dict[str, float] = {}

    def _touch(self, upstream_model_id: str) -> deque[float]:
        bucket = self._failures.get(upstream_model_id)
        if bucket is None:
            bucket = deque()
            self._failures[upstream_model_id] = bucket
            if len(self._failures) > self._max_models:
                evicted, _ = self._failures.popitem(last=False)
                self._demoted_until.pop(evicted, None)
        else:
            self._failures.move_to_end(upstream_model_id)
        return bucket

    def note_failure(self, upstream_model_id: str, *, now: float | None = None) -> None:
        """Accumulate one soft model-scoped failure; demote at threshold."""
        if not upstream_model_id:
            return
        ts = time.monotonic() if now is None else now
        bucket = self._touch(upstream_model_id)
        bucket.append(ts)
        cutoff = ts - self._window_seconds
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= self._failure_threshold:
            self._demoted_until[upstream_model_id] = ts + self._demote_ttl_seconds

    def note_dead(self, upstream_model_id: str, *, now: float | None = None) -> None:
        """Demote immediately on a hard model-gone verdict."""
        if not upstream_model_id:
            return
        ts = time.monotonic() if now is None else now
        self._touch(upstream_model_id)
        self._demoted_until[upstream_model_id] = ts + self._demote_ttl_seconds

    def note_success(self, upstream_model_id: str, *, now: float | None = None) -> None:
        """Positive live evidence on the model clears failure memory."""
        if not upstream_model_id:
            return
        self._failures.pop(upstream_model_id, None)
        self._demoted_until.pop(upstream_model_id, None)

    def is_demoted(self, upstream_model_id: str, *, now: float | None = None) -> bool:
        """True while the model is inside a demotion window.

        An expired demotion is lazily dropped so the next request acts as the
        natural half-open probe instead of the mark leaking forever.
        """
        deadline = self._demoted_until.get(upstream_model_id)
        if deadline is None:
            return False
        ts = time.monotonic() if now is None else now
        if ts < deadline:
            return True
        self._demoted_until.pop(upstream_model_id, None)
        self._failures.pop(upstream_model_id, None)
        return False

    def demoted_set(self, upstream_model_ids, *, now: float | None = None) -> set[str]:
        """Subset of *upstream_model_ids* currently demoted (ordering helper)."""
        ts = time.monotonic() if now is None else now
        return {
            uid
            for uid in upstream_model_ids
            if self.is_demoted(uid, now=ts)
        }

    def reset(self) -> None:
        self._failures.clear()
        self._demoted_until.clear()


model_liveness_tracker = ModelLivenessTracker()
