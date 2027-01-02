"""Work out which podcast episodes to play next."""

MAX_QUEUE = 50  # Spotify accepts at most 50 items in one play request
PAGE = 50
MAX_PAGES = 40  # to bound the quota one request of a card can use
# what is stored of an episode
EPISODE_KEYS = ("uri", "name", "release_date", "resume_point", "is_playable", "restrictions")


def _position(episode: dict) -> tuple[bool, int]:
    point = episode.get("resume_point") or {}
    return bool(point.get("fully_played")), point.get("resume_position_ms") or 0


def playable(episode: dict, skip: list[str]) -> bool:
    if episode.get("is_playable") is False:
        return False
    if (episode.get("restrictions") or {}).get("reason"):
        return False
    title = episode.get("name", "").casefold()
    return not any(word in title for word in skip)


def listed_oldest_first(episodes: list[dict]) -> bool:
    """Tell the direction of a show's list; Spotify does not say it.

    Counts neighbouring pairs, so that a pinned trailer does not decide it.
    """
    dates = [e.get("release_date") or "" for e in episodes]
    pairs = [(a, b) for a, b in zip(dates, dates[1:]) if a and b]
    return sum(a < b for a, b in pairs) > sum(a > b for a, b in pairs)


def done_block(oldest_first: list[dict], skip: list[str]) -> int:
    """Count the leading episodes that can never be the start: finished or left out."""
    for i, episode in enumerate(oldest_first):
        if playable(episode, skip) and not _position(episode)[0]:
            return i
    return len(oldest_first)


def plan(
    newest_first: list[dict], skip: list[str], skip_finished: bool
) -> tuple[list[dict], int]:
    """Return the episodes to play, oldest first, and where to start in the first.

    The list starts at the oldest unfinished episode, so that an accidental
    start of a newer one does not move it.
    """
    episodes = [e for e in reversed(newest_first) if playable(e, skip)]
    start = next((i for i, e in enumerate(episodes) if not _position(e)[0]), None)
    if start is None:
        return [], 0
    queue = episodes[start:]
    if skip_finished:
        queue = [e for e in queue if not _position(e)[0]]
    return queue[:MAX_QUEUE], _position(queue[0])[1]
