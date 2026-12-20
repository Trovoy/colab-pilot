import asyncio
import json
from contextlib import suppress
from secrets import compare_digest

from fastapi import WebSocket, WebSocketDisconnect

from models import Event
from storage import now


def batch(db, cursor):
    with db.transaction() as store:
        low, high = store.sql("SELECT min(sequence),max(sequence) FROM events").one()
        high = high or 0
        if cursor is None:
            return high, []
        if cursor > high or (low and cursor < low - 1):
            return high, None
        rows = store.sql(
            "SELECT sequence,payload FROM events WHERE sequence>:n ORDER BY sequence LIMIT 100",
            n=cursor,
        )
        return high, [Event(sequence=n, **json.loads(raw)) for n, raw in rows]


def mount(app, db, secret, origin, auth_svc=None):
    @app.websocket("/api/v1/ws")
    async def stream(ws: WebSocket):
        await ws.accept()
        if not origin or ws.headers.get("origin") != origin:
            await ws.close(code=4403)
            return
        try:
            auth = await asyncio.wait_for(ws.receive_json(), 5)
            if not isinstance(auth, dict) or auth.get("type") != "authenticate":
                return await ws.close(4401)
            token_ok = isinstance(auth.get("token"), str) and compare_digest(
                auth["token"].encode(), secret.encode()
            )
            cookie_ok = (
                auth.get("use_cookie") is True
                and auth_svc is not None
                and auth_svc.verify_cookie(ws.cookies.get("pilot_session"))
            )
            if not (token_ok or cookie_ok):
                return await ws.close(4401)
            cursor = auth.get("after")
            if cursor is not None and (
                type(cursor) is not int or not 0 <= cursor < 2**63
            ):
                return await ws.close(4400)
        except (TimeoutError, ValueError, KeyError):
            return await ws.close(4400)
        except WebSocketDisconnect:
            return
        latest, _ = await asyncio.to_thread(batch, db, None)
        await ws.send_json({"type": "ready", "latest": latest})
        if cursor is None:
            cursor = latest
        incoming = asyncio.create_task(ws.receive())
        try:
            while not incoming.done():
                latest, events = await asyncio.to_thread(batch, db, cursor)
                if events is None:
                    if not latest:
                        return await ws.close(4400)
                    events = [
                        Event(
                            sequence=latest,
                            type="resync_required",
                            resource_id=None,
                            request_id=None,
                            at=now(),
                        )
                    ]
                for event in events:
                    await ws.send_text(event.model_dump_json())
                    cursor = event.sequence
                if len(events) < 100:
                    await asyncio.wait([incoming], timeout=0.5)
            if incoming.result()["type"] != "websocket.disconnect":
                await ws.close(4400)
        except WebSocketDisconnect:
            return
        finally:
            incoming.cancel()
            with suppress(asyncio.CancelledError):
                await incoming
