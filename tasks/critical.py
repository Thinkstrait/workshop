"""Which tasks decide about the end of a project, and how far the others can slip.

The end is the last day of all its open tasks. It is asked for each open task: how many working
days later can it end, when all rules about followers stay, without moving that end? A follower
only moves when it has to, so a gap in the plan is room to slip. Closed tasks don't count: they
neither are the end nor pass on that something gets late."""

from collections import defaultdict
from datetime import timedelta


def slack_in(net, project):
    """{number of an open task with days: working days} for the project with this number, also
    for tasks with subtasks: those move as a whole, so the subtask with the least room counts."""
    end = end_of(net, project)
    followers = defaultdict(list)
    for second, firsts in net.follows.items():
        if net.nodes[second].is_open:
            for first, gap in firsts:
                followers[first].append((second, gap))

    slack = {}
    room = {}  # the same, but counted from where it would end if it had to be moved at all

    def room_of(pk):
        """None if it can move as far as it wants"""
        rooms = (room.get(part.pk) for part in net.below(pk))
        return min((one for one in rooms if one is not None), default=None)

    def latest_day(node):
        """The last day on which it can end, None if there is none."""
        days = [end] if node.project == project else []
        for task in [node, *net.above(node.pk)] if node.due else []:
            if not task.counts:
                break
            for second, gap in followers[task.pk]:
                steps, begin = room_of(second), net.begin(second)
                if steps is None or begin is None:
                    continue
                if steps >= 0:
                    begin = net.nodes[second].workdays.shift(begin, steps)
                days.append(begin - timedelta(days=gap + 1))
        return min(days, default=None)

    # Backwards, so that all that follows is known already.
    for node in reversed(net.in_order()):
        if node.closed or node.children or not node.first:
            continue
        if latest := latest_day(node):
            workdays = node.workdays
            until = workdays.number(latest)
            slack[node.pk] = max(until - workdays.number(node.last), 0)
            begin = workdays.number(workdays.on_or_after(node.first))
            room[node.pk] = until - (begin + node.days - 1)

    found = {}
    for node in net.nodes.values():
        if node.project == project and node.is_open and node.first:
            parts = [slack[part.pk] for part in net.below(node.pk) if part.pk in slack]
            if parts:
                found[node.pk] = min(parts)
    return found


def end_of(net, project):
    """The day on which the project ends as it is planned now, None if no open task has days."""
    return max(
        (
            node.last
            for node in net.nodes.values()
            if node.project == project and node.is_open and node.last and not node.children
        ),
        default=None,
    )
