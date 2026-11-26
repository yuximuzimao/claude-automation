"""Find a small, capacity-confirmed parcel plan without losing child-order ownership."""

from collections import Counter
from collections.abc import Collection, Sequence


MAX_PACKAGES = 5
MAX_SOURCES = 12
MAX_SEARCH_STATES = 40_000


def plan_quality(packages: Sequence[Collection[str | int]]) -> tuple[int, int, int, int]:
    appearances = Counter(ref for package in packages for ref in package)
    split = {ref for ref, count in appearances.items() if count > 1}
    return (
        len(packages), len(split), sum(appearances.values()) - len(appearances),
        sum(len(package) > 1 and bool(split.intersection(package)) for package in packages),
    )


class _SearchLimit(Exception):
    pass


def plan_sources(
    groups: dict[str, Counter[str]], capacity: int,
    *, prefer_fewer_sources: bool = False, balance_loads: bool = False,
) -> list[dict[str, dict[str, int]]] | None:
    """Search fixed-capacity packages, minimizing cuts and mixed split orders in order."""
    rows = sorted(groups, key=lambda ref: -groups[ref].total())
    quantities = [groups[ref].total() for ref in rows]
    count = (sum(quantities) + capacity - 1) // capacity
    if not count or count > MAX_PACKAGES or len(rows) > MAX_SOURCES:
        return None

    states = 0
    seen = set()
    # Each box records remaining capacity, the number of distinct sources,
    # and whether any of those sources was split across boxes.
    initial = ((capacity, 0, False),) * count
    best_score = None
    best_rows = ()

    def spend() -> None:
        nonlocal states
        states += 1
        if states > MAX_SEARCH_STATES:
            raise _SearchLimit

    def allocations(boxes, remaining, max_parts, amounts=(), previous=None):
        spend()
        if not remaining:
            yield amounts + (0,) * len(boxes)
            return
        if not max_parts or not boxes or remaining > sum(box[0] for box in boxes):
            return
        box, *later = boxes
        previous = previous or {}
        high = min(remaining, box[0], previous.get(box, capacity))
        low = max(0, remaining - sum(item[0] for item in later))
        for quantity in range(high, low - 1, -1):
            yield from allocations(
                later, remaining - quantity, max_parts - bool(quantity),
                amounts + (quantity,), {**previous, box: quantity},
            )

    def search(boxes, chosen, splits, cuts):
        nonlocal best_score, best_rows
        spend()
        mixed = sum(sources > 1 and split for _, sources, split in boxes)
        partial_score = splits, cuts, mixed
        if best_score is not None and partial_score > best_score[:3]:
            return
        index = len(chosen)
        state = index, tuple(sorted(boxes)), splits, cuts
        if state in seen:
            return
        seen.add(state)
        if index == len(rows):
            loads = sorted((capacity - room for room, _, _ in boxes), reverse=True)
            most_sources = max(owners for _, owners, _ in boxes) if prefer_fewer_sources else 0
            size_order = tuple(loads) if balance_loads else tuple(-size for size in loads)
            score = (*partial_score, most_sources, size_order)
            if best_score is None or score < best_score:
                best_score, best_rows = score, chosen
            return

        quantity = quantities[index]
        # Keep a source whole whenever there is room, before considering cuts.
        used = set()
        for slot, box in enumerate(boxes):
            if box[0] >= quantity and box not in used:
                used.add(box)
                amounts = tuple(quantity if j == slot else 0 for j in range(count))
                updated = tuple(
                    (room - amount, owners + bool(amount), split)
                    for (room, owners, split), amount in zip(boxes, amounts)
                )
                search(updated, (*chosen, amounts), splits, cuts)

        if best_score is not None and splits >= best_score[0]:
            return
        max_parts = count
        if best_score is not None and splits + 1 == best_score[0]:
            max_parts = min(count, best_score[1] - cuts + 1)
        if max_parts < 2:
            return
        for amounts in allocations(boxes, quantity, max_parts):
            parts = sum(bool(amount) for amount in amounts)
            if parts < 2:
                continue
            updated = tuple(
                (room - amount, owners + bool(amount), split or bool(amount))
                for (room, owners, split), amount in zip(boxes, amounts)
            )
            search(updated, (*chosen, amounts), splits + 1, cuts + parts - 1)

    try:
        search(initial, (), 0, 0)
    except _SearchLimit:
        return None
    if best_score is None:
        return None

    packages: list[dict[str, dict[str, int]]] = [{} for _ in range(count)]
    for ref, amounts in zip(rows, best_rows):
        goods = groups[ref].copy()
        for package, quantity in zip(packages, amounts):
            if not quantity:
                continue
            allocation = {}
            for code in goods:
                used = min(goods[code], quantity)
                if used:
                    allocation[code] = used
                    goods[code] -= used
                    quantity -= used
                if not quantity:
                    break
            package[ref] = allocation
    return sorted(packages, key=lambda package: -sum(sum(items.values()) for items in package.values()))
