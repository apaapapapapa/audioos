"""P1 trial order. Only the queue identity or one Host option changes at a time."""

ORDER = ("AB", "BA", "AB")
PAIRS = ("reuse", "prefetch", "pure", "baseline", "lock", "affinity")
CONFIG = {"pure": "AUDIOOS_PURE_PLAYBACK", "prefetch": "AUDIOOS_PREFETCH", "lock": "AUDIOOS_LOCK_PCM"}


def trials(case, smoke, reverse):
    if case == "io":
        return ["track", "album", "no-status", "ram-log"]
    if case == "probe":
        return ["album"]
    if case == "smoke":
        return ["album", "pure", "long", "short", "prefetch"]
    first, second = ("long", "short") if case == "reuse" else ("album", case)
    order: tuple[str, ...] = ("AA",) * 5 if case == "baseline" else ORDER
    if smoke:
        order = order[:1]
    return [first if c == "A" else second for pair in order for c in (pair[::-1] if reverse else pair)]


def playlist(arm, smoke, io_seconds=None):
    """Return the files behind each logical ID, queue of IDs, seconds and PMU window indices."""
    sec = io_seconds or (1 if smoke else 15)
    if arm in ("long", "short"):
        # Keys 1 and 5 are two different counter signals at 44.1 kHz/16 bit.
        files = [1, 5] * 12
        ids = list(range(1, 25))
        tail = ids * 4 if arm == "long" else [k for i in ids[::2] for k in [i, i + 1] * 4]
        queue = ids + tail
        windows = [i for i in range(25, 121) if (i - 25) % 8 >= 2]
        if smoke:
            files = [1, 5] * 2
            prefix = [1, 2, 3, 4]
            queue = prefix + (prefix * 2 if arm == "long" else [1, 2] * 2 + [3, 4] * 2)
    else:
        files = [1, 2, 3, 4]
        queue = files * (1 if smoke or io_seconds else 30)
        windows = list(range(1, 121))
    return files, queue, sec, [] if smoke or io_seconds else windows
