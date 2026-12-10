"""Serialize routing changes and token refresh across local processes."""
from contextlib import contextmanager
import json
import os
import time


class ProviderBusy(RuntimeError):
    pass


@contextmanager
def provider_lock(context, timeout=0):
    lock = context.parent / 'provider.lock'
    deadline = time.monotonic() + timeout
    while True:
        try:
            descriptor = os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            if time.monotonic() >= deadline:
                raise ProviderBusy('Saved-login provider locked; check the other process or stale lock') from None
            time.sleep(min(.2, max(0, deadline - time.monotonic())))
        else:
            break
    try:
        with os.fdopen(descriptor, 'w') as handle:
            json.dump({'pid': os.getpid(), 'started_at': time.time()}, handle)
        yield
    finally:
        lock.unlink(missing_ok=True)
