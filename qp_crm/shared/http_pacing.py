"""Small outbound-HTTP pacing helpers for Website Sync / price push.

The shop is a small WooCommerce site: pulling a product snapshot and pushing
prices should never turn into a burst of parallel requests. Both directions
use these helpers for a short pause and for retrying transient failures with
exponential backoff + jitter (honouring a numeric or HTTP-date Retry-After).
"""

import random
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime


# 408/425 are transient; 429 is rate limiting; 5xx are server-side failures.
TRANSIENT_STATUS_CODES = frozenset({408, 425, 429, 500, 502, 503, 504})


def retry_after_seconds(response):
    """Seconds requested by a Retry-After header, or None when absent/invalid."""
    headers = getattr(response, "headers", None) or {}
    try:
        value = headers.get("Retry-After")
    except Exception:
        value = None
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        pass
    try:
        when = parsedate_to_datetime(str(value))
    except (TypeError, ValueError, OverflowError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())


def backoff_delay(attempt, *, base_seconds, max_seconds,
                  response=None, jitter_seconds=0.1):
    """Delay before retry number `attempt` (0-based)."""
    delay = min(max_seconds, base_seconds * (2 ** attempt))
    retry_after = retry_after_seconds(response)
    if retry_after is not None:
        delay = max(delay, retry_after)
    if jitter_seconds:
        delay += random.uniform(0, jitter_seconds)
    return delay


def sleep_backoff(attempt, *, base_seconds, max_seconds,
                  response=None, jitter_seconds=0.1):
    delay = backoff_delay(
        attempt,
        base_seconds=base_seconds,
        max_seconds=max_seconds,
        response=response,
        jitter_seconds=jitter_seconds,
    )
    if delay > 0:
        time.sleep(delay)


def pace(min_seconds=0.0, jitter_seconds=0.0):
    """Pause between normal (non-error) outbound requests."""
    delay = min_seconds
    if jitter_seconds:
        delay += random.uniform(0, jitter_seconds)
    if delay > 0:
        time.sleep(delay)
