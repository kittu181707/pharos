import hashlib

import anyio
import pytest

from pharos import server
from pharos.store import Store


@pytest.mark.parametrize(("chunks", "declared", "expected", "forwarded"), [
    ([b"abc", b"de"], None, 200, b"abcde"),
    ([b"abc", b"def"], None, 413, None),
    ([b"abc"], b"6", 413, None),
    ([b"abc"], b"4", 400, None),
])
def test_post_is_bounded_before_dispatch(monkeypatch, chunks, declared, expected, forwarded):
    token = b"x" * 43
    monkeypatch.setattr(server, "_MAX_MCP_REQUEST_BYTES", 5)

    async def run():
        observed = []
        sent = []
        events = iter([
            {"type": "http.request", "body": part, "more_body": i < len(chunks) - 1}
            for i, part in enumerate(chunks)
        ])

        async def receive():
            return next(events, {"type": "http.disconnect"})

        async def send(event):
            sent.append(event)

        async def app(scope, receive, send):
            assert server._principal_store.get() is not None
            observed.append((await receive())["body"])
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        wrapped = server._BearerIsolation(app, [(hashlib.sha256(token).digest(), Store(":memory:"))])
        headers = [(b"authorization", b"Bearer " + token)]
        if declared is not None:
            headers.append((b"content-length", declared))
        await wrapped({"type": "http", "method": "POST", "headers": headers}, receive, send)
        assert sent[0]["status"] == expected
        assert (b"cache-control", b"no-store") in sent[0]["headers"]
        assert observed == ([] if forwarded is None else [forwarded])

    anyio.run(run)


def test_incomplete_timed_out_body_does_not_begin_case_work(monkeypatch):
    token = b"x" * 43
    monkeypatch.setattr(server, "_MAX_MCP_BODY_SECONDS", 0.01)

    async def run():
        sent = []

        async def receive():
            await anyio.sleep_forever()

        async def send(event):
            sent.append(event)

        async def app(*args):
            pytest.fail("An incomplete request must not be dispatched.")

        wrapped = server._BearerIsolation(app, [(hashlib.sha256(token).digest(), Store(":memory:"))])
        await wrapped({"type": "http", "method": "POST",
                       "headers": [(b"authorization", b"Bearer " + token)]}, receive, send)
        assert sent[0]["status"] == 408

    anyio.run(run)


def test_body_admission_is_bounded_and_slot_is_released(monkeypatch):
    token = b"x" * 43
    monkeypatch.setattr(server, "_MAX_MCP_PENDING_BODIES", 1)

    async def run():
        arrived, remaining = anyio.Event(), anyio.Event()
        first, second, after = [], [], []
        scope = {"type": "http", "method": "POST",
                 "headers": [(b"authorization", b"Bearer " + token)]}

        async def slow():
            arrived.set()
            await remaining.wait()
            return {"type": "http.request", "body": b"{}", "more_body": False}

        async def ready():
            return {"type": "http.request", "body": b"{}", "more_body": False}

        async def send_first(event):
            first.append(event)

        async def send_second(event):
            second.append(event)

        async def send_after(event):
            after.append(event)

        async def app(scope, receive, send):
            assert (await receive())["body"] == b"{}"
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        wrapped = server._BearerIsolation(app, [(hashlib.sha256(token).digest(), Store(":memory:"))])
        with anyio.fail_after(2):
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(wrapped, scope, slow, send_first)
                await arrived.wait()
                await wrapped(scope, ready, send_second)
                remaining.set()
            await wrapped(scope, ready, send_after)
        assert first[0]["status"] == 200
        assert second[0]["status"] == 503
        assert (b"retry-after", b"1") in second[0]["headers"]
        assert after[0]["status"] == 200

    anyio.run(run)
