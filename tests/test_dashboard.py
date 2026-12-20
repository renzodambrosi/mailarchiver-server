from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from mailarchive.dashboard import Dashboard


def test_slow_dashboard_does_not_queue_more_scans():
    cache = Dashboard()
    entered, finish = Event(), Event()

    def scan():
        entered.set()
        assert finish.wait(5)
        return 12

    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(cache.read, scan, 10)
        try:
            assert entered.wait(3)
            for _ in range(20):
                with pytest.raises(HTTPException) as err:
                    cache.read(scan, 10)
                assert err.value.status_code == 503
            assert cache.read(lambda: 42, 3) == 42
        finally:
            finish.set()
        assert future.result() == 12
    entered.clear()
    assert cache.read(scan, 10) == 12
    assert not entered.is_set()


def test_timeout_does_not_repeat_ocr(monkeypatch):
    from mailarchive import worker
    row = dict(id=1, email_id=2, path="1", content_type="image/png", filename="a.png", charset=None)
    read = Mock(side_effect=[worker.db.PoolTimeout(), (None, b"data")])
    write = Mock(side_effect=[worker.db.PoolTimeout(), None])
    extract = Mock(return_value={"status": "done"})
    from unittest.mock import MagicMock
    monkeypatch.setattr(worker.db, "conn", MagicMock())
    monkeypatch.setattr(worker, "part_content", read)
    monkeypatch.setattr(worker, "extract", extract)
    monkeypatch.setattr(worker, "_write_part", write)
    monkeypatch.setattr(worker.time, "sleep", lambda _: None)
    worker.process_part(row)
    extract.assert_called_once()
    assert write.call_count == 2
    write.assert_called_with(row, {"status": "done"})
