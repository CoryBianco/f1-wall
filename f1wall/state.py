import base64
import json
import zlib

from f1wall.util import merge


def _inflate(data):
    """Topics ending in .z (Position.z, CarData.z) are base64 + raw-deflate compressed JSON."""
    return json.loads(zlib.decompress(base64.b64decode(data), -zlib.MAX_WBITS))


class FeedState:
    """The current value of every live-timing topic, built from a snapshot plus deltas."""

    def __init__(self):
        self.topics = {}

    def apply(self, msg):
        kind = msg.get("kind")
        if kind == "snapshot":
            for topic, data in (msg.get("data") or {}).items():
                if data is None:
                    continue
                if topic.endswith(".z") and isinstance(data, str):
                    data = _inflate(data)
                self.topics[topic] = data
        elif kind == "feed":
            topic, data = msg.get("topic"), msg.get("data")
            if not topic:
                return
            if topic.endswith(".z") and isinstance(data, str):
                data = _inflate(data)
            self.topics[topic] = merge(self.topics.get(topic), data)

    def get(self, topic, default=None):
        value = self.topics.get(topic)
        return default if value is None else value
