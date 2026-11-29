"""Record F1's live timing feed to a JSON-lines file.

Usage: python -m f1wall.feed.record recordings/<name>.jsonl

Each line is one message:
  {"recv": <utc iso>, "kind": "snapshot", "data": {topic: state, ...}}   (sent once per connection)
  {"recv": <utc iso>, "kind": "feed", "topic": ..., "data": ..., "ts": ...}  (incremental updates)
"""
import asyncio
import datetime
import json
import sys
import urllib.request

import websockets

from f1wall.feed.topics import TOPICS

HUB = "livetiming.formula1.com/signalrcore"
RS = "\x1e"  # SignalR record separator
UA = "f1-wall"


def negotiate():
    req = urllib.request.Request(
        f"https://{HUB}/negotiate?negotiateVersion=1",
        method="POST",
        headers={"User-Agent": UA},
    )
    with urllib.request.urlopen(req, timeout=15) as r:
        body = json.load(r)
        cookies = [c.split(";", 1)[0] for c in (r.headers.get_all("Set-Cookie") or [])]
    return body["connectionToken"], "; ".join(cookies)


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


async def connect_and_stream(on_message):
    """Connect once, subscribe, and call on_message(dict) for every message. Returns when the socket closes."""
    token, cookie = negotiate()
    headers = {"User-Agent": UA}
    if cookie:
        headers["Cookie"] = cookie
    async with websockets.connect(
        f"wss://{HUB}?id={token}", additional_headers=headers, max_size=None
    ) as ws:
        await ws.send(json.dumps({"protocol": "json", "version": 1}) + RS)
        await ws.send(
            json.dumps(
                {"type": 1, "invocationId": "0", "target": "Subscribe", "arguments": [TOPICS]}
            )
            + RS
        )

        async def ping():
            while True:
                await asyncio.sleep(15)
                await ws.send(json.dumps({"type": 6}) + RS)

        pinger = asyncio.create_task(ping())
        try:
            async for raw in ws:
                if isinstance(raw, bytes):
                    raw = raw.decode("utf-8")
                for part in raw.split(RS):
                    if not part:
                        continue
                    msg = json.loads(part)
                    kind = msg.get("type")
                    if kind == 3:  # completion of Subscribe: the current state of every topic
                        on_message({"recv": now(), "kind": "snapshot", "data": msg.get("result"), "error": msg.get("error")})
                    elif kind == 1 and msg.get("target") == "feed":
                        topic, data, ts = (msg.get("arguments") or [None, None, None])[:3]
                        on_message({"recv": now(), "kind": "feed", "topic": topic, "data": data, "ts": ts})
                    elif kind == 7:  # server closed the connection
                        raise ConnectionError(f"server closed: {msg}")
        finally:
            pinger.cancel()


async def record(path):
    with open(path, "a", encoding="utf-8") as f:
        def write(msg):
            f.write(json.dumps(msg, separators=(",", ":")) + "\n")
            f.flush()

        while True:
            try:
                await connect_and_stream(write)
                print("connection closed, reconnecting", file=sys.stderr, flush=True)
            except Exception as e:  # keep recording through network blips
                print(f"reconnecting after {e!r}", file=sys.stderr, flush=True)
            await asyncio.sleep(3)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    asyncio.run(record(sys.argv[1]))
