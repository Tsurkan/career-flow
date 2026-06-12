from __future__ import annotations

import random
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional
from urllib.parse import urlparse

import requests


RETRY_STATUS_CODES = {429, 500, 502, 503, 504}


@dataclass
class _HostState:
    failures: int = 0
    open_until_ts: float = 0.0


_LOCK = threading.Lock()
_STATES: dict[str, _HostState] = {}


def _get_host(url: str) -> str:
    try:
        return (urlparse(url).netloc or "").strip().lower() or "unknown-host"
    except Exception:
        return "unknown-host"


def _now_ts() -> float:
    return time.time()


def _should_block(host: str) -> Optional[int]:
    with _LOCK:
        state = _STATES.get(host)
        if not state:
            return None
        if state.open_until_ts > _now_ts():
            wait_sec = int(max(1, round(state.open_until_ts - _now_ts())))
            return wait_sec
    return None


def _mark_success(host: str) -> None:
    with _LOCK:
        _STATES[host] = _HostState()


def _mark_retryable_failure(host: str, *, threshold: int, open_seconds: int) -> None:
    with _LOCK:
        state = _STATES.get(host) or _HostState()
        state.failures += 1
        if state.failures >= max(1, threshold):
            state.open_until_ts = _now_ts() + max(1, open_seconds)
        _STATES[host] = state


def _retry_wait_seconds(resp: Optional[requests.Response], attempt: int) -> float:
    if resp is not None:
        try:
            retry_after = int(resp.headers.get("Retry-After") or 0)
        except Exception:
            retry_after = 0
        if retry_after > 0:
            return float(retry_after)

    base = min(2 ** max(0, attempt), 20)
    jitter = random.uniform(0.05, 0.35)
    return float(base + jitter)


def request_with_resilience(
    method: str,
    url: str,
    *,
    headers: Optional[dict] = None,
    params: Optional[dict] = None,
    json_body: Optional[dict] = None,
    timeout: int = 30,
    max_retries: int = 3,
    retry_statuses: Optional[set[int]] = None,
    circuit_failure_threshold: int = 4,
    circuit_open_seconds: int = 45,
    request_fn: Optional[Callable[..., requests.Response]] = None,
    allow_redirects: Optional[bool] = None,
) -> requests.Response:
    host = _get_host(url)
    wait_block = _should_block(host)
    if wait_block:
        raise RuntimeError(f"Circuit open for {host}. Retry in ~{wait_block}s.")

    statuses = retry_statuses or RETRY_STATUS_CODES
    last_exc: Optional[Exception] = None
    last_resp: Optional[requests.Response] = None

    for attempt in range(max(0, int(max_retries)) + 1):
        try:
            if request_fn is None:
                request_kwargs = {
                    "method": method,
                    "url": url,
                    "headers": headers,
                    "params": params,
                    "json": json_body,
                    "timeout": timeout,
                }
                if allow_redirects is not None:
                    request_kwargs["allow_redirects"] = allow_redirects
                resp = requests.request(**request_kwargs)
            else:
                request_kwargs = {
                    "headers": headers,
                    "params": params,
                    "timeout": timeout,
                }
                if json_body is not None:
                    request_kwargs["json"] = json_body
                if allow_redirects is not None:
                    request_kwargs["allow_redirects"] = allow_redirects
                resp = request_fn(url, **request_kwargs)
        except requests.RequestException as e:
            last_exc = e
            _mark_retryable_failure(
                host,
                threshold=circuit_failure_threshold,
                open_seconds=circuit_open_seconds,
            )
            if attempt >= max_retries:
                break
            time.sleep(_retry_wait_seconds(None, attempt))
            continue

        last_resp = resp
        if resp.status_code not in statuses:
            if 200 <= resp.status_code < 500:
                _mark_success(host)
            return resp

        _mark_retryable_failure(
            host,
            threshold=circuit_failure_threshold,
            open_seconds=circuit_open_seconds,
        )
        if attempt >= max_retries:
            return resp
        time.sleep(_retry_wait_seconds(resp, attempt))

    if last_resp is not None:
        return last_resp
    if last_exc is not None:
        raise RuntimeError(f"HTTP request failed for {host}: {last_exc}")
    raise RuntimeError(f"HTTP request failed for {host}: unknown error")
