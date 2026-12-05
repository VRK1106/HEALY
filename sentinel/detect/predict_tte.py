"""Time to memory exhaustion from a Theil-Sen slope, which ignores single-sample jumps."""
from collections import deque

from scipy.stats import theilslopes

WINDOW_S = 60
MIN_POINTS = 6
MIN_SLOPE = 0.15       # percent of limit per second
MIN_GROWTH = 8.0       # percent gained inside the window, so noise never forecasts
ALERT_TTE_S = 300


class MemoryForecast:
    def __init__(self):
        self.points: dict[str, deque] = {}

    def push(self, service: str, ts: float, mem_pct: float) -> float | None:
        """Seconds until 100% of the limit, or None when memory is not steadily growing."""
        points = self.points.setdefault(service, deque())
        if points and mem_pct < points[-1][1] - 20:
            points.clear()                      # restart: old trend is gone
        points.append((ts, mem_pct))
        while ts - points[0][0] > WINDOW_S:
            points.popleft()
        if len(points) < MIN_POINTS:
            return None
        xs, ys = zip(*points)
        slope = theilslopes(ys, xs)[0]
        if slope < MIN_SLOPE or ys[-1] - ys[0] < MIN_GROWTH:
            return None
        return max(0.0, (100.0 - ys[-1]) / slope)
