"""Pages under pages."""

from collections import defaultdict


def _children(pages):
    children = defaultdict(list)
    for page in sorted(pages, key=lambda page: (page.key, page.pk)):
        children[page.parent_id].append(page)
    return children


def _walk(children, tops):
    waiting = [(page, 0) for page in reversed(tops)]
    while waiting:
        page, depth = waiting.pop()
        yield page, depth
        waiting += [(child, depth + 1) for child in reversed(children[page.pk])]


def in_order(pages, top=None):
    """[(page, depth)] in the order of the tree; with top only that page and all under it."""
    children = _children(pages)
    if top is None:
        return list(_walk(children, children[None]))
    return list(_walk(children, [page for page in pages if page.pk == top.pk]))


def as_lists(rows):
    """For lists in lists on a page: [(page, whether a list begins with it, how many end after
    it)]"""
    result = []
    for i, (page, depth) in enumerate(rows):
        before = rows[i - 1][1] if i else -1
        after = rows[i + 1][1] if i + 1 < len(rows) else -1
        result.append((page, depth > before, range(max(depth - after, 0))))
    return result
