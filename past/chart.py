"""Where the lines of the graph “over time” are. The page draws them as SVG."""

from dataclasses import dataclass

from workshop.says import say, shown

WIDTH, HEIGHT = 960, 320
LEFT, RIGHT, TOP, BOTTOM = 48, 110, 12, 28  # around the lines; on the right are their names
MOST_DAYS_NAMED = 8
NEAR = 16  # names that are closer to each other than this can't be read


@dataclass
class Line:
    name: str
    kind: str  # its class in app.css
    points: str
    end_x: float
    end_y: float
    value: int
    named: bool = True  # whether there is room for its name at the end


def _step(most):
    """The distance between the lines of the grid: 1, 2, 5, 10, 20 ..., with at most five of them"""
    step = 1
    while True:
        for factor in (1, 2, 5):
            if most <= step * factor * 5:
                return step * factor
        step *= 10


class Chart:
    def __init__(self, days):
        self.width, self.height, self.count = WIDTH, HEIGHT, len(days)
        self.left, self.right = LEFT, WIDTH - RIGHT
        self.top, self.bottom = TOP, HEIGHT - BOTTOM
        most = max((max(day.open, day.closed) for day in days), default=0)
        step = _step(most)
        self.most = max(-(-most // step) * step, step)
        self.grid = [
            (value, self._y(value), self._y(value) + 4) for value in range(0, self.most + 1, step)
        ]
        self.lines = [
            self._line(say(name), name.replace(" ", "-"), [getattr(day, field) for day in days])
            for name, field in (
                ("open", "open"),
                ("in progress", "in_progress"),
                ("closed", "closed"),
            )
        ]
        taken = []
        for line in self.lines:
            line.named = all(abs(line.end_y - y) >= NEAR for y in taken)
            if line.named:
                taken.append(line.end_y)
        every = max(-(-self.count // MOST_DAYS_NAMED), 1)
        self.days = [
            (self._x(i), shown(day.day))
            for i, day in enumerate(days)
            # the last one could run into the names of the lines
            if i % every == 0
        ]
        self.days_y = HEIGHT - 8

    def _x(self, i):
        if self.count < 2:
            return (self.left + self.right) / 2
        return round(self.left + i * (self.right - self.left) / (self.count - 1), 1)

    def _y(self, value):
        return round(self.bottom - value * (self.bottom - self.top) / self.most, 1)

    def _line(self, name, kind, values):
        places = [(self._x(i), self._y(value)) for i, value in enumerate(values)]
        x, y = places[-1]
        return Line(name, kind, " ".join(f"{a},{b}" for a, b in places), x, y, values[-1])
