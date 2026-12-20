"""One refresh at a time per tenant process, before acquiring any DB connection."""
from threading import Lock
from time import monotonic

from fastapi import HTTPException


class Dashboard:
    def __init__(self):
        self.locks = {}
        self.snapshots = {}

    def read(self, loader, ttl):
        previous = self.snapshots.get(loader)
        if previous and monotonic() - previous[0] < ttl:
            return previous[1]
        # Never queue a second full scan behind a slow one, even across tabs.
        lock = self.locks.setdefault(loader, Lock())
        if not lock.acquire(blocking=False):
            if previous and monotonic() - previous[0] < 60:
                return previous[1]
            raise HTTPException(503, "Refreshing statistics", headers={"Retry-After": "4"})
        try:
            previous = self.snapshots.get(loader)
            if previous and monotonic() - previous[0] < ttl:
                return previous[1]
            data = loader()
            self.snapshots[loader] = (monotonic(), data)
            return data
        finally:
            lock.release()
