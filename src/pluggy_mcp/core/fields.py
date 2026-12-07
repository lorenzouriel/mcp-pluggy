"""Coercion of the raw scalars Pluggy puts in its JSON.

Both of these were copy-pasted into the tool modules -- six identical copies of
`number`, five of `day` -- and are shared from here instead.

Nothing richer belongs here. `_money` looks just as shared and is not: it has
three genuinely different implementations across the tools, so it stays with
each of them rather than becoming one function that is wrong in two places.
"""


def number(value: object) -> float | None:
    """A JSON number as a float; None for anything that is not one.

    `bool` is rejected on purpose. It is an `int` in Python, so a stray `true`
    where an amount belongs would otherwise read as 1.0 rather than as absent.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def day(value: object) -> str:
    """The date half of an ISO timestamp, or "" when there is nothing to cut."""
    return value[:10] if isinstance(value, str) and value else ""
