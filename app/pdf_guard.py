"""Shared bounded async/sync PDF extraction guard and streaming download limiter.

Reused by all six crawler engines (OJS, Publisher, Custom Archive, Medical Repository,
API-First Literature Index, and JavaScript-Rendered) to guarantee:

  1. Strictly bounded daemon worker threads (no unbounded thread spawning after timeouts).
  2. Bounded pending queue (rejects with TimeoutError instead of accumulating jobs in RAM).
  3. Pre-start cancellation (queued tasks skip immediately if caller already timed out).
  4. Re-entrant safety (nested guarded calls inside a guard worker run inline, zero deadlock).
  5. Streaming PDF download size enforcement (aborts on Content-Length or chunk sum > max_bytes).
"""
from __future__ import annotations

import asyncio
import queue
import threading
import time
from typing import Any, Callable, TypeVar

import httpx

from app.config import settings

T = TypeVar("T")

_THREAD_LOCAL = threading.local()


class PdfTooLargeError(ValueError):
    """Raised when a PDF response exceeds ``max_pdf_bytes``."""


class _GuardJob:
    __slots__ = ("fn", "args", "kwargs", "done", "cancelled", "result", "error")

    def __init__(self, fn: Callable[..., Any], args: tuple[Any, ...], kwargs: dict[str, Any]):
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.done = threading.Event()
        self.cancelled = threading.Event()
        self.result: Any = None
        self.error: BaseException | None = None


class BoundedPdfExecutor:
    """Fixed-size daemon worker pool with bounded queue and timeout-safe admission."""

    def __init__(self, max_workers: int = 2, max_pending: int | None = None):
        self.max_workers = max(1, int(max_workers))
        self.max_pending = max(self.max_workers, int(max_pending if max_pending is not None else self.max_workers * 2))
        self._queue: queue.Queue[_GuardJob] = queue.Queue(maxsize=self.max_pending)
        self._workers: list[threading.Thread] = []
        self._lock = threading.Lock()
        self._active_workers = 0
        self._completed = 0
        self._failed = 0
        self._timed_out = 0
        self._cancelled_before_start = 0
        self._rejected_saturated = 0

    def _ensure_workers_started(self) -> None:
        if self._workers:
            return
        with self._lock:
            if self._workers:
                return
            for i in range(self.max_workers):
                t = threading.Thread(
                    target=self._worker_loop,
                    name=f"pdf-guard-{i + 1}",
                    daemon=True,
                )
                t.start()
                self._workers.append(t)

    def _worker_loop(self) -> None:
        while True:
            job = self._queue.get()
            try:
                if job.cancelled.is_set():
                    with self._lock:
                        self._cancelled_before_start += 1
                    job.error = TimeoutError("PDF_PROCESSING_TIMEOUT: cancelled before execution started")
                    continue

                with self._lock:
                    self._active_workers += 1
                _THREAD_LOCAL.in_guard_worker = True
                try:
                    job.result = job.fn(*job.args, **job.kwargs)
                    with self._lock:
                        self._completed += 1
                except BaseException as exc:
                    job.error = exc
                    with self._lock:
                        self._failed += 1
                finally:
                    _THREAD_LOCAL.in_guard_worker = False
                    with self._lock:
                        self._active_workers -= 1
            finally:
                job.done.set()
                self._queue.task_done()

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "max_workers": self.max_workers,
                "max_pending": self.max_pending,
                "threads_created": len(self._workers),
                "active_workers": self._active_workers,
                "pending_jobs": self._queue.qsize(),
                "completed": self._completed,
                "failed": self._failed,
                "timed_out": self._timed_out,
                "cancelled_before_start": self._cancelled_before_start,
                "rejected_saturated": self._rejected_saturated,
            }

    def run_sync(
        self,
        fn: Callable[..., T],
        *args: Any,
        timeout: float | None = None,
        **kwargs: Any,
    ) -> T:
        """Execute ``fn`` on the bounded daemon pool with a hard caller deadline."""
        if getattr(_THREAD_LOCAL, "in_guard_worker", False):
            # Re-entrant call inside a guard worker: run inline to avoid pool deadlock.
            return fn(*args, **kwargs)

        eff_timeout = float(timeout if timeout is not None else settings.pdf_processing_timeout_seconds)
        if eff_timeout <= 0:
            raise TimeoutError("PDF_PROCESSING_TIMEOUT: non-positive timeout budget")

        self._ensure_workers_started()
        job = _GuardJob(fn, args, kwargs)
        try:
            self._queue.put_nowait(job)
        except queue.Full:
            with self._lock:
                self._rejected_saturated += 1
            raise TimeoutError(
                f"PDF_WORKER_POOL_SATURATED: max_workers={self.max_workers}, max_pending={self.max_pending}"
            ) from None

        finished = job.done.wait(timeout=eff_timeout)
        if not finished:
            job.cancelled.set()
            with self._lock:
                self._timed_out += 1
            raise TimeoutError(f"PDF_PROCESSING_TIMEOUT: exceeded {eff_timeout:.1f}s budget")

        if job.error is not None:
            raise job.error
        return job.result

    async def run_async(
        self,
        fn: Callable[..., T],
        *args: Any,
        timeout: float | None = None,
        **kwargs: Any,
    ) -> T:
        """Non-blocking async wait over the bounded daemon pool (no event-loop stall)."""
        if getattr(_THREAD_LOCAL, "in_guard_worker", False):
            return fn(*args, **kwargs)

        eff_timeout = float(timeout if timeout is not None else settings.pdf_processing_timeout_seconds)
        if eff_timeout <= 0:
            raise TimeoutError("PDF_PROCESSING_TIMEOUT: non-positive timeout budget")

        self._ensure_workers_started()
        job = _GuardJob(fn, args, kwargs)
        try:
            self._queue.put_nowait(job)
        except queue.Full:
            with self._lock:
                self._rejected_saturated += 1
            raise TimeoutError(
                f"PDF_WORKER_POOL_SATURATED: max_workers={self.max_workers}, max_pending={self.max_pending}"
            ) from None

        deadline = time.monotonic() + eff_timeout
        poll_interval = 0.01
        while not job.done.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                job.cancelled.set()
                with self._lock:
                    self._timed_out += 1
                raise TimeoutError(f"PDF_PROCESSING_TIMEOUT: exceeded {eff_timeout:.1f}s budget")
            await asyncio.sleep(min(poll_interval, remaining))
            poll_interval = min(0.05, poll_interval * 1.5)

        if job.error is not None:
            raise job.error
        return job.result


_DEFAULT_EXECUTOR_LOCK = threading.Lock()
_DEFAULT_EXECUTOR: BoundedPdfExecutor | None = None


def get_pdf_executor() -> BoundedPdfExecutor:
    global _DEFAULT_EXECUTOR
    if _DEFAULT_EXECUTOR is None:
        with _DEFAULT_EXECUTOR_LOCK:
            if _DEFAULT_EXECUTOR is None:
                _DEFAULT_EXECUTOR = BoundedPdfExecutor(
                    max_workers=int(getattr(settings, "pdf_max_concurrent_extractions", 2))
                )
    return _DEFAULT_EXECUTOR


def get_pdf_guard_stats() -> dict[str, int]:
    return get_pdf_executor().stats()


def run_pdf_task_sync(
    fn: Callable[..., T],
    *args: Any,
    timeout: float | None = None,
    **kwargs: Any,
) -> T:
    return get_pdf_executor().run_sync(fn, *args, timeout=timeout, **kwargs)


async def run_pdf_task_async(
    fn: Callable[..., T],
    *args: Any,
    timeout: float | None = None,
    **kwargs: Any,
) -> T:
    return await get_pdf_executor().run_async(fn, *args, timeout=timeout, **kwargs)


async def stream_download_pdf_bytes(
    client: httpx.AsyncClient,
    url: str,
    *,
    max_bytes: int | None = None,
    timeout: Any = None,
    retries: int = 0,
    retry_statuses: tuple[int, ...] = (429, 500, 502, 503, 504),
    retry_after_fn: Callable[[Any, float], float] | None = None,
    follow_redirects: bool = True,
) -> tuple[bytes, int, str, dict[str, str]]:
    """Stream-download a URL while enforcing ``max_bytes`` without buffering giant files.

    Returns ``(content, status_code, final_url, lower_headers)``.
    Raises ``PdfTooLargeError`` if Content-Length or streamed bytes exceed ``max_bytes``.
    """
    limit = int(max_bytes if max_bytes is not None else settings.max_pdf_bytes)
    last_exc: Exception | None = None

    for attempt in range(max(0, int(retries)) + 1):
        try:
            stream_kwargs: dict[str, Any] = {"follow_redirects": follow_redirects}
            if timeout is not None:
                stream_kwargs["timeout"] = timeout

            # Support real httpx.AsyncClient streaming; fall back cleanly for minimal test mocks.
            if hasattr(client, "stream") and callable(getattr(client, "stream")):
                async with client.stream("GET", url, **stream_kwargs) as resp:
                    status = int(resp.status_code)
                    final_url = str(resp.url)
                    headers = {k.lower(): v for k, v in resp.headers.items()}
                    if status in retry_statuses and attempt < retries:
                        wait_s = (
                            retry_after_fn(resp, float(2 ** attempt))
                            if retry_after_fn and status in (429, 503)
                            else float(2 ** attempt)
                        )
                        await asyncio.sleep(min(float(wait_s), 8.0))
                        continue
                    if status != 200:
                        return b"", status, final_url, headers

                    raw_cl = headers.get("content-length")
                    if raw_cl and raw_cl.isdigit() and int(raw_cl) > limit:
                        raise PdfTooLargeError(
                            f"PDF_TOO_LARGE: Content-Length {int(raw_cl)} exceeds limit {limit}"
                        )

                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in resp.aiter_bytes():
                        total += len(chunk)
                        if total > limit:
                            raise PdfTooLargeError(
                                f"PDF_TOO_LARGE: stream exceeded limit {limit}"
                            )
                        chunks.append(chunk)
                    return b"".join(chunks), status, final_url, headers

            resp = await client.get(url, **stream_kwargs)
            status = int(resp.status_code)
            final_url = str(resp.url)
            headers = {k.lower(): v for k, v in resp.headers.items()}
            if status in retry_statuses and attempt < retries:
                wait_s = (
                    retry_after_fn(resp, float(2 ** attempt))
                    if retry_after_fn and status in (429, 503)
                    else float(2 ** attempt)
                )
                await asyncio.sleep(min(float(wait_s), 8.0))
                continue
            content = resp.content or b""
            if status == 200 and len(content) > limit:
                raise PdfTooLargeError(
                    f"PDF_TOO_LARGE: response size {len(content)} exceeds limit {limit}"
                )
            return content, status, final_url, headers

        except PdfTooLargeError:
            raise
        except (httpx.TransportError, httpx.TimeoutException) as exc:
            last_exc = exc
            if attempt >= retries:
                raise
            await asyncio.sleep(min(float(2 ** attempt), 5.0))

    if last_exc is not None:
        raise last_exc
    raise RuntimeError(f"Unexpected retry termination for {url}")
