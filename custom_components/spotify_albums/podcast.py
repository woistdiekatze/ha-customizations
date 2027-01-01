"""Work out which podcast episodes to play next."""

MAX_QUEUE = 50  # Spotify accepts at most 50 items in one play request
PAGE = 50
MAX_PAGES = 10


def _position(episode: dict) -> tuple[bool, int]:
    point = episode.get("resume_point") or {}
    return bool(point.get("fully_played")), point.get("resume_position_ms") or 0


def touched(episode: dict) -> bool:
    """Finished or started."""
    done, position = _position(episode)
    return done or position > 0


def playable(episode: dict, skip: list[str]) -> bool:
    if episode.get("is_playable") is False:
        return False
    if (episode.get("restrictions") or {}).get("reason"):
        return False
    title = episode.get("name", "").casefold()
    return not any(word in title for word in skip)


def plan(newest_first: list[dict], skip: list[str]) -> tuple[list[dict], int]:
    """Return the episodes to play, oldest first, and where to start in the first.

    The marker is the newest episode you have finished or started. A started one
    is included and resumed, a finished one is left out. With nothing touched,
    the list starts at the oldest episode looked at.
    """
    marker = next((i for i, e in enumerate(newest_first) if touched(e)), None)
    if marker is None:
        end = len(newest_first)
    else:
        done, _ = _position(newest_first[marker])
        end = marker if done else marker + 1
    queue = [e for e in reversed(newest_first[:end]) if playable(e, skip)][:MAX_QUEUE]
    position = 0
    if queue and marker is not None and queue[0] is newest_first[marker]:
        position = _position(queue[0])[1]
    return queue, position
