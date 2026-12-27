"""One way to measure age, so that a clock that jumped never makes old facts look fresh."""
import datetime


def age(then, now):
    """Seconds between two ISO times. Unknown, unreadable or more than a minute in the future = infinite."""
    try:
        start, end = (datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00")) for value in (then, now))
        seconds = (end - start).total_seconds()
    except (TypeError, ValueError):
        return float("inf")
    return float("inf") if seconds < -60 else max(0.0, seconds)
