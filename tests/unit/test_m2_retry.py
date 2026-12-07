"""Offline regression tests for the M2 retry fixes (driving fallback caching, Nominatim spacing)."""

import threading
import time

import httpx

from backend.app.tools import Cache, Toolbox


def test_driving_haversine_fallback_is_cached_and_osrm_called_once():
    calls = []

    def failing(request):
        calls.append(request)
        return httpx.Response(503, text="busy")

    client = httpx.Client(transport=httpx.MockTransport(failing))
    box = Toolbox(None, http=client, cache=Cache(None))
    first = box.travel_time(48.8606, 2.3376, 48.8584, 2.2945)
    second = box.travel_time(48.8606, 2.3376, 48.8584, 2.2945)
    assert first == second
    assert first["source"] == "haversine"
    assert len(calls) == 1


def test_nominatim_requests_stay_one_second_apart_under_concurrency():
    """Thread 1 is admitted at t=100 but paused just before its request is sent. Thread 2 must not
    send its own request in that gap, so the two dispatch times stay at least one second apart."""
    state = {"now": 100.0}
    entries = []
    counter = {"n": 0}
    gate = threading.Event()
    lock = threading.Lock()

    def clock():
        return state["now"]

    def sleep(seconds):
        state["now"] += seconds

    def handler(request):
        with lock:
            counter["n"] += 1
            first = counter["n"] == 1
        if first:
            # Delay between rate-limit admission and dispatch of the first request.
            gate.wait(timeout=5)
        with lock:
            entries.append(state["now"])
        return httpx.Response(200, json=[{"lat": "1.0", "lon": "2.0", "display_name": request.url.params["q"]}])

    client = httpx.Client(transport=httpx.MockTransport(handler))
    box = Toolbox(None, http=client, cache=Cache(None), clock=clock, sleep=sleep)

    t1 = threading.Thread(target=box.geocode, args=("first place",))
    t2 = threading.Thread(target=box.geocode, args=("second place",))
    t1.start()
    # Wait until thread 1 is admitted and paused (it reaches the handler), then start thread 2.
    deadline = time.monotonic() + 5
    while counter["n"] < 1 and time.monotonic() < deadline:
        time.sleep(0.01)
    t2.start()
    time.sleep(0.3)  # give thread 2 time to dispatch if it is not blocked
    gate.set()
    t1.join(timeout=5)
    t2.join(timeout=5)

    assert len(entries) == 2
    assert entries[1] - entries[0] >= 1.0 - 1e-9
