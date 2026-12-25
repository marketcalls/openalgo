"""The Kotak symbol files are fetched together, and a bad one is named.

Six segment files are downloaded before the symtoken table is replaced. They
used to be fetched one after another with a fixed 30 second timeout each, so a
slow link paid six waits in a row, and a failure in the middle only surfaced
once the last file had been tried.

The transport is replaced here. The barrier is what makes the difference
visible: it releases only when all six requests are in flight at once, so the
test fails on the one-at-a-time code and passes on the pooled one. Nothing here
touches the network or the database.
"""

import threading

import pytest

import broker.kotak.database.master_contract_db as kotak


class FakeResponse:
    def __init__(self, status_code=200, content=b"pSymbol,pExch\n1,NSE\n"):
        self.status_code = status_code
        self.content = content


def install_transport(monkeypatch, get):
    """Point the download at a fake client and a full set of segment URLs."""

    class FakeClient:
        def get(self, url, timeout=None):
            return get(url, timeout)

    monkeypatch.setattr(kotak, "get_httpx_client", lambda: FakeClient())
    monkeypatch.setattr(
        kotak,
        "get_kotak_master_filepaths",
        lambda: {key: f"https://example.invalid/{key}.csv" for key in kotak.REQUIRED_SEGMENTS},
    )


def test_the_segment_files_are_fetched_together(monkeypatch, tmp_path):
    barrier = threading.Barrier(len(kotak.REQUIRED_SEGMENTS), timeout=10)

    def get(url, timeout=None):
        # Only returns when every segment has a request in flight.
        barrier.wait()
        return FakeResponse()

    install_transport(monkeypatch, get)

    kotak.download_csv_kotak_data(str(tmp_path))

    for key in kotak.REQUIRED_SEGMENTS:
        written = tmp_path / f"{key}.csv"
        assert written.exists(), f"{key} was not written"
        assert written.read_bytes() == FakeResponse().content


def test_a_failed_segment_is_named_and_the_others_are_still_written(monkeypatch, tmp_path):
    def get(url, timeout=None):
        if url.endswith("MCX_FO.csv"):
            return FakeResponse(status_code=500, content=b"")
        return FakeResponse()

    install_transport(monkeypatch, get)

    with pytest.raises(Exception) as refused:
        kotak.download_csv_kotak_data(str(tmp_path))

    assert "for MCX_FO." in str(refused.value)
    assert (tmp_path / "NSE_CM.csv").exists()
    assert not (tmp_path / "MCX_FO.csv").exists()


def test_each_request_gets_its_own_timeout(monkeypatch, tmp_path):
    seen = []
    lock = threading.Lock()

    def get(url, timeout=None):
        with lock:
            seen.append(timeout)
        return FakeResponse()

    install_transport(monkeypatch, get)

    kotak.download_csv_kotak_data(str(tmp_path))

    assert seen == [kotak.SEGMENT_DOWNLOAD_TIMEOUT_SECONDS] * len(kotak.REQUIRED_SEGMENTS)
    assert kotak.SEGMENT_DOWNLOAD_TIMEOUT_SECONDS >= 60
