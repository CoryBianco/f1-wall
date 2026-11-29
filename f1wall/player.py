"""What the wall is showing, live timing or a replay, and switching between them while it runs."""
import queue

from f1wall.race import RaceModel
from f1wall.state import FeedState

SPEEDS = (1, 2, 4, 8)


class Player:
    """Owned by the main loop. Other threads (the remote) ask for changes with request(); tick() applies them."""

    def __init__(self, settings, library, focus=None, delay=0.0, record=None):
        self.settings = settings
        self.library = library
        self.focus = focus
        self.delay = delay
        self.record = record
        self.commands = queue.Queue()
        self.feed = None
        self.mode = "live"
        self.replay_key = None
        self.replay_file = None
        self.marked = None  # the replay already marked watched, so un-ticking it on the remote sticks
        self.speed = 1
        self.state = FeedState()
        self.race = RaceModel(self.state, focus)
        if library:
            library.on_downloaded = lambda key, play: play and self.request("play", key=key)

    @property
    def label(self):
        return "LIVE" if self.mode == "live" else "REPLAY"

    # ---- called from other threads ---------------------------------------------------------

    def request(self, command, **args):
        self.commands.put((command, args))

    def set_focus(self, tla):
        self.focus = tla
        self.race.focus = tla
        self.settings.save(focus=tla)

    def watched(self):
        return set(self.settings.get("watched") or [])

    def set_watched(self, key, watched):
        keys = self.watched()
        (keys.add if watched else keys.discard)(key)
        self.settings.save(watched=sorted(keys))

    # ---- called from the main loop ---------------------------------------------------------

    def start_live(self):
        from f1wall.feed.live import LiveFeed

        self._switch(LiveFeed(self.delay, self.record), "live", None)

    def start_replay(self, path, speed=1, key=None, from_lap=None, loop=False):
        from f1wall.feed.replay import Replay

        self._switch(Replay(path, speed, from_lap, loop), "replay", key)
        self.speed = speed

    def _switch(self, feed, mode, key):
        if self.feed:
            self.feed.close()
        self.feed, self.mode, self.replay_key = feed, mode, key
        self.replay_file = None  # set by play_file for your own recordings
        self.state = FeedState()
        self.race = RaceModel(self.state, self.focus)

    def _handle(self, command, args):
        if command == "live":
            self.start_live()
        elif command == "play":
            key = args["key"]
            if self.library and self.library.has(key):
                self.start_replay(self.library.path(key), args.get("speed") or self.speed or 1, key)
            elif self.library:
                self.library.queue_download(key, play=True)
        elif command == "play_file":
            self.start_replay(args["path"], args.get("speed") or self.speed or 1)
            self.replay_file = args["path"].name
        elif command == "speed" and self.mode == "replay":
            self.speed = args["speed"]
            self.feed.set_speed(self.speed)

    def tick(self):
        """Apply any requests, then everything due from the feed. Returns the race to draw."""
        while True:
            try:
                command, args = self.commands.get_nowait()
            except queue.Empty:
                break
            try:
                self._handle(command, args)
            except Exception as e:  # e.g. a damaged download; keep showing what we were showing
                print(f"couldn't {command}: {e}", flush=True)
        now = self.feed.clock()
        for t, msg in self.feed.pending(now):
            self.state.apply(msg)
            self.race.on_message(t, msg)
        self.race.update(now)
        if self.mode == "replay" and self.replay_key and self.race.finished and self.marked != self.replay_key:
            self.marked = self.replay_key
            self.set_watched(self.replay_key, True)  # watched it to the chequered flag
        return self.race
