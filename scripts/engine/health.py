"""Adaptive circuit breaker, cooldown recovery, dynamic quality ranking, and per-provider rate limiter.

Philosophy: NEVER permanently discard a free channel because of a transient 429/503.
Instead:
  - Record failures & cool down temporarily (respecting Retry-After when present).
  - Distinguish hard failures (404/410/5xx/parse), rate limits (429), and empty 200 responses.
  - Permanently discontinued endpoints (HTTP 410) enter long cooldown (24h) automatically.
  - Dynamically adjust effective provider weights and cascade order based on real reliability
    and latency so rock-solid proxy-friendly channels naturally float to the top while flaky
    channels sink gracefully to fallback positions.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Iterable

from .config import get_cache_dir


class HealthStore:
    """Thread-safe + file-persisted adaptive circuit breaker, quality tracker, and rate limiter."""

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
        empties = int(entry.get("consecutive_empty", 0))
        last_code = entry.get("last_code")
        discontinued = bool(entry.get("discontinued") or last_code == 410)
        if discontinued and cooldown_until > ts:
            state = "discontinued"
            remaining = round(cooldown_until - ts, 1)
        elif cooldown_until > ts:
            state = "cooldown"
            remaining = round(cooldown_until - ts, 1)
        elif fails > 0:
            state = "half_open"
            remaining = 0.0
        else:
            state = "healthy"
            remaining = 0.0

        ok_cnt = int(entry.get("ok_count", 0))
        empty_cnt = int(entry.get("empty_count", 0))
        rl_cnt = int(entry.get("rate_limit_count", 0))
        hard_cnt = int(entry.get("hard_fail_count", 0))
        total_obs = ok_cnt + empty_cnt + rl_cnt + hard_cnt
        success_rate = round(ok_cnt / total_obs, 3) if total_obs > 0 else None

        return {
            "state": state,
            "remaining_sec": remaining,
            "consecutive_failures": fails,
            "consecutive_empty": empties,
            "last_code": last_code,
            "last_error": entry.get("last_error", ""),
            "last_ok_at": entry.get("last_ok_at", 0.0),
            "avg_latency_ms": int(entry.get("avg_latency_ms", 0) or 0),
            "ok_count": ok_cnt,
            "empty_count": empty_cnt,
            "rate_limit_count": rl_cnt,
            "hard_fail_count": hard_cnt,
            "success_rate": success_rate,
            "discontinued": discontinued,
        }

    def should_skip(self, provider_id: str, *, now: float | None = None, ignore_cooldown: bool = False) -> bool:
        if ignore_cooldown:
            return False
        st = self.status(provider_id, now=now)
        return st["state"] in ("cooldown", "discontinued")

    def effective_weight(
        self,
        provider_id: str,
        base_weight: float = 1.0,
        *,
        now: float | None = None,
    ) -> float:
        """Compute dynamic effective weight combining static base weight + observed reliability/latency.

        - Never zeroes out a clean channel; keeps bounds in [0.15x, 1.15x] of base_weight (0.05x if 410).
        - Rate limits (429) penalize mildly (shared IP noise); hard failures & chronic empties penalize harder.
        """
        st = self.status(provider_id, now=now)
        if st["discontinued"]:
            return round(max(0.05, base_weight * 0.1), 4)

        ok_cnt = st["ok_count"]
        empty_cnt = st["empty_count"]
        rl_cnt = st["rate_limit_count"]
        hard_cnt = st["hard_fail_count"]
        total = ok_cnt + empty_cnt + rl_cnt + hard_cnt

        mult = 1.0
        if total >= 2:
            # Weighted reliability: hard failures count 1.2x, empties 0.5x, rate limits 0.35x
            denom = ok_cnt + 0.5 * empty_cnt + 0.35 * rl_cnt + 1.2 * hard_cnt
            rel = (ok_cnt / denom) if denom > 0 else 1.0
            # Smoothly scale between 0.35 and 1.12
            if rel >= 0.85 and ok_cnt >= 2:
                mult = 1.08
            elif rel >= 0.65:
                mult = 1.0
            elif rel >= 0.40:
                mult = 0.78
            else:
                mult = 0.45

        if st["consecutive_failures"] >= 2:
            mult *= 0.65
        elif st["consecutive_empty"] >= 3:
            mult *= 0.72

        lat = st["avg_latency_ms"]
        if lat > 0:
            if lat <= 1400 and ok_cnt >= 1:
                mult *= 1.06
            elif lat >= 8000:
                mult *= 0.75
            elif lat >= 4500:
                mult *= 0.88

        mult = max(0.20, min(1.15, mult))
        return round(base_weight * mult, 4)

    def rank_providers(
        self,
        provider_ids: Iterable[str],
        base_weights: dict[str, float] | None = None,
        *,
        now: float | None = None,
    ) -> list[str]:
        """Order provider IDs from healthiest/highest effective weight to weakest."""
        w_map = base_weights or {}
        ids = list(provider_ids)
        index_order = {pid: idx for idx, pid in enumerate(ids)}

        def _sort_key(pid: str) -> tuple[int, float, int]:
            st = self.status(pid, now=now)
            # Healthy/half_open come ahead of cooling/discontinued
            state_rank = 0 if st["state"] == "healthy" else (1 if st["state"] == "half_open" else (2 if st["state"] == "cooldown" else 3))
            eff = self.effective_weight(pid, float(w_map.get(pid, 1.0)), now=now)
            return (state_rank, -eff, index_order[pid])

        return sorted(ids, key=_sort_key)

    def _cap_counters(self, ok_cnt: int, empty_cnt: int, rl_cnt: int, hard_cnt: int) -> tuple[int, int, int, int]:
        """Keep rolling counters bounded (exponential decay window ~40 samples) so recovered sources rebound fast."""
        total = ok_cnt + empty_cnt + rl_cnt + hard_cnt
        if total > 40:
            return (
                int(ok_cnt * 0.7),
                int(empty_cnt * 0.7),
                int(rl_cnt * 0.7),
                int(hard_cnt * 0.7),
            )
        return ok_cnt, empty_cnt, rl_cnt, hard_cnt

    def record_success(self, provider_id: str, latency_ms: float = 0.0, *, now: float | None = None) -> None:
        ts = now if now is not None else time.time()
        with self._lock:
            providers = self._state.setdefault("providers", {})
            prev = providers.get(provider_id) or {}
            prev_lat = float(prev.get("avg_latency_ms") or 0.0)
            new_lat = int(latency_ms if prev_lat <= 0 else (prev_lat * 0.7 + latency_ms * 0.3))
            ok_cnt, empty_cnt, rl_cnt, hard_cnt = self._cap_counters(
                int(prev.get("ok_count", 0)) + 1,
                int(prev.get("empty_count", 0)),
                int(prev.get("rate_limit_count", 0)),
                int(prev.get("hard_fail_count", 0)),
            )
            providers[provider_id] = {
                "consecutive_failures": 0,
                "consecutive_empty": 0,
                "cooldown_until": 0.0,
                "last_code": 200,
                "last_error": "",
                "last_ok_at": ts,
                "avg_latency_ms": new_lat,
                "ok_count": ok_cnt,
                "empty_count": empty_cnt,
                "rate_limit_count": rl_cnt,
                "hard_fail_count": hard_cnt,
                "discontinued": False,
            }
            self._save()

    def record_empty(self, provider_id: str, latency_ms: float = 0.0, *, now: float | None = None) -> None:
        """Record an HTTP 200 response that yielded 0 items (does not falsely boost ok_count)."""
        ts = now if now is not None else time.time()
        with self._lock:
            providers = self._state.setdefault("providers", {})
            prev = providers.get(provider_id) or {}
            prev_lat = float(prev.get("avg_latency_ms") or 0.0)
            new_lat = int(latency_ms if prev_lat <= 0 else (prev_lat * 0.7 + latency_ms * 0.3))
            ok_cnt, empty_cnt, rl_cnt, hard_cnt = self._cap_counters(
                int(prev.get("ok_count", 0)),
                int(prev.get("empty_count", 0)) + 1,
                int(prev.get("rate_limit_count", 0)),
                int(prev.get("hard_fail_count", 0)),
            )
            providers[provider_id] = {
                "consecutive_failures": 0,
                "consecutive_empty": int(prev.get("consecutive_empty", 0)) + 1,
                "cooldown_until": 0.0,
                "last_code": 200,
                "last_error": "empty_results",
                "last_ok_at": prev.get("last_ok_at", 0.0),
                "avg_latency_ms": new_lat,
                "ok_count": ok_cnt,
                "empty_count": empty_cnt,
                "rate_limit_count": rl_cnt,
                "hard_fail_count": hard_cnt,
                "discontinued": bool(prev.get("discontinued", False)),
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

            low_err = (error or "").lower()
            is_discontinued = code == 410 or "discontinued" in low_err
            is_non_resetting_cap = "do not reset" in low_err or "does not reset" in low_err
            is_rate_limit = code == 429 or "rate limit" in low_err or "bot challenge" in low_err or is_non_resetting_cap

            if is_discontinued:
                # Permanently discontinued service (HTTP 410): 24h cooldown so it never wastes latency
                cooldown = 86400.0
            elif is_non_resetting_cap:
                # Non-resetting lifetime IP cap (e.g. 5 free calls/IP total): 24h cooldown without deleting channel
                cooldown = 86400.0
            elif retry_after is not None and retry_after > 0:
                cooldown = min(max(retry_after, 30.0), 1800.0)
            elif is_rate_limit:
                # Rate limit: 3m -> 8m -> 15m (capped at 20m so channel recovers automatically)
                cooldown = min(180.0 * (2 ** min(fails - 1, 2)), 1200.0)
            elif code in (401, 403, 451):
                # IP block / anonymous refusal / legal block: 10m -> 20m -> 30m
                cooldown = min(600.0 * fails, 1800.0)
            elif code in (500, 502, 503, 504):
                # Transient server error: short 60s -> 180s -> 360s
                cooldown = min(60.0 * (2 ** min(fails - 1, 3)), 600.0)
            else:
                # Network timeout / parse hiccup: very short 45s -> 120s -> 300s
                cooldown = min(45.0 * (2 ** min(fails - 1, 3)), 300.0)

            ok_cnt = int(prev.get("ok_count", 0))
            empty_cnt = int(prev.get("empty_count", 0))
            rl_cnt = int(prev.get("rate_limit_count", 0)) + (1 if is_rate_limit and not is_discontinued else 0)
            hard_cnt = int(prev.get("hard_fail_count", 0)) + (0 if is_rate_limit and not is_discontinued else 1)
            ok_cnt, empty_cnt, rl_cnt, hard_cnt = self._cap_counters(ok_cnt, empty_cnt, rl_cnt, hard_cnt)

            providers[provider_id] = {
                "consecutive_failures": fails,
                "consecutive_empty": int(prev.get("consecutive_empty", 0)),
                "cooldown_until": ts + cooldown,
                "last_code": code,
                "last_error": (error or "")[:200],
                "last_ok_at": prev.get("last_ok_at", 0.0),
                "avg_latency_ms": prev.get("avg_latency_ms", 0),
                "ok_count": ok_cnt,
                "empty_count": empty_cnt,
                "rate_limit_count": rl_cnt,
                "hard_fail_count": hard_cnt,
                "discontinued": is_discontinued,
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
        """Cross-process rate limiter (e.g., strict QPS endpoints)."""
        if min_interval <= 0:
            return 0.0
        with self._lock:
            latest = self._load()
            rate_ts = latest.get("rate_ts") or {}
            last_ts = float(rate_ts.get(bucket, 0.0))
            now = now_fn()
            wait = (last_ts + min_interval) - now
            if wait > 0:
                sleep_fn(wait)
                now = now_fn()
            rate_ts[bucket] = now
            self._state["rate_ts"] = rate_ts
            self._save()
            return max(0.0, wait)
