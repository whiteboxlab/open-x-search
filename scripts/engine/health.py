"""Adaptive circuit breaker, cooldown recovery, and per-provider rate limiter.

Philosophy: NEVER permanently discard a free channel because of a transient 429/503.
Instead:
  - Record failures & cool down temporarily (respecting Retry-After when present).
  - Automatically enter HALF-OPEN state once cooldown expires so recovered channels
    (or users on clean IPs) come right back online silently.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

from .config import get_cache_dir


class HealthStore:
    """Thread-safe + file-persisted adaptive circuit breaker and rate limiter."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (get_cache_dir() / "health.json")
        self._lock = threading.Lock()
        self._state: dict[str, Any] = self._load()

    def _load(self) -> dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
        return {"providers": {}, "rate_ts": {}}

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._state, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.path)
        except Exception:
            pass

    def status(self, provider_id: str, *, now: float | None = None) -> dict[str, Any]:
        ts = now if now is not None else time.time()
        with self._lock:
            entry = dict((self._state.get("providers") or {}).get(provider_id) or {})
        cooldown_until = float(entry.get("cooldown_until", 0.0))
        fails = int(entry.get("consecutive_failures", 0))
        if cooldown_until > ts:
            state = "cooldown"
            remaining = round(cooldown_until - ts, 1)
        elif fails > 0:
            state = "half_open"
            remaining = 0.0
        else:
            state = "healthy"
            remaining = 0.0
        return {
            "state": state,
            "remaining_sec": remaining,
            "consecutive_failures": fails,
            "last_code": entry.get("last_code"),
            "last_error": entry.get("last_error", ""),
            "last_ok_at": entry.get("last_ok_at", 0.0),
            "avg_latency_ms": entry.get("avg_latency_ms", 0),
        }

    def should_skip(self, provider_id: str, *, now: float | None = None, ignore_cooldown: bool = False) -> bool:
        if ignore_cooldown:
            return False
        st = self.status(provider_id, now=now)
        return st["state"] == "cooldown"

    def record_success(self, provider_id: str, latency_ms: float = 0.0, *, now: float | None = None) -> None:
        ts = now if now is not None else time.time()
        with self._lock:
            providers = self._state.setdefault("providers", {})
            prev = providers.get(provider_id) or {}
            prev_lat = float(prev.get("avg_latency_ms") or 0.0)
            new_lat = int(latency_ms if prev_lat <= 0 else (prev_lat * 0.7 + latency_ms * 0.3))
            providers[provider_id] = {
                "consecutive_failures": 0,
                "cooldown_until": 0.0,
                "last_code": 200,
                "last_error": "",
                "last_ok_at": ts,
                "avg_latency_ms": new_lat,
            }
            self._save()

    def record_failure(
        self,
        provider_id: str,
        *,
        code: int | None = None,
        error: str = "",
        retry_after: float | None = None,
        now: float | None = None,
    ) -> float:
        """Record failure and return cooldown duration in seconds."""
        ts = now if now is not None else time.time()
        with self._lock:
            providers = self._state.setdefault("providers", {})
            prev = providers.get(provider_id) or {}
            fails = int(prev.get("consecutive_failures", 0)) + 1

            if retry_after is not None and retry_after > 0:
                cooldown = min(max(retry_after, 30.0), 1800.0)
            elif code == 429:
                # Rate limit: 3m -> 8m -> 15m (capped at 20m so channel recovers automatically)
                cooldown = min(180.0 * (2 ** min(fails - 1, 2)), 1200.0)
            elif code in (401, 403):
                # IP block / anonymous refusal: 10m -> 20m -> 30m
                cooldown = min(600.0 * fails, 1800.0)
            elif code in (500, 502, 503, 504):
                # Transient server error: short 60s -> 180s -> 360s
                cooldown = min(60.0 * (2 ** min(fails - 1, 3)), 600.0)
            else:
                # Network timeout / parse hiccup: very short 45s -> 120s -> 300s
                cooldown = min(45.0 * (2 ** min(fails - 1, 3)), 300.0)

            providers[provider_id] = {
                "consecutive_failures": fails,
                "cooldown_until": ts + cooldown,
                "last_code": code,
                "last_error": (error or "")[:200],
                "last_ok_at": prev.get("last_ok_at", 0.0),
                "avg_latency_ms": prev.get("avg_latency_ms", 0),
            }
            self._save()
            return cooldown

    def reset(self, provider_id: str | None = None) -> None:
        with self._lock:
            if provider_id:
                (self._state.get("providers") or {}).pop(provider_id, None)
            else:
                self._state["providers"] = {}
            self._save()

    def throttle(
        self,
        bucket: str,
        min_interval: float,
        *,
        sleep_fn=time.sleep,
        now_fn=time.time,
    ) -> float:
        """Cross-process rate limiter (e.g., TwitterAPI.io free tier 0.2 QPS -> 5.2s)."""
        if min_interval <= 0:
            return 0.0
        with self._lock:
            # Reload latest file timestamp in case another process just ran
            latest = self._load()
            rate_ts = latest.get("rate_ts") or {}
            last_ts = float(rate_ts.get(bucket, 0.0))
            now = now_fn()
            waited = 0.0
            if last_ts > 0 and (now - last_ts) < min_interval:
                waited = min_interval - (now - last_ts)
                sleep_fn(waited)
            self._state.setdefault("rate_ts", {})[bucket] = now_fn()
            self._save()
            return waited
