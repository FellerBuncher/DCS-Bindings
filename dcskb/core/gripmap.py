"""Interchangeable grips.

A grip is a set of physical switches; the *base plus grip* decides which DCS button each switch
sends. Names and callouts are therefore made once per grip (the "reference") and translated to
other bases through a number map ``{reference key: key on this base}``.
"""
from __future__ import annotations

from collections import Counter


def _numbers(pairs: dict) -> dict:
    return {f"JOY_BTN_POV1_{way}": f"JOY_BTN{number}" for way, number in pairs.items()}


# Only combinations seen in real bindings belong here. MOZA Cockpit can change how hats are
# reported, so the player can always override these.
BUILTIN_MAPS: dict[tuple[str, str], dict[str, str]] = {
    # AB9 + Warthog grip: buttons 1-19 unchanged, trim hat arrives as buttons 28-31.
    ("moza_ab9", "grip_tm_warthog"): _numbers({"U": 28, "R": 29, "D": 30, "L": 31}),
}


def translate(values: dict, mapping: dict) -> dict:
    """Re-key ``{reference key: value}`` to this base.

    A reference key without an entry keeps its number unless another switch was moved onto it.
    An empty entry means this base does not send that switch at all.
    """
    claimed = {target for target in mapping.values() if target}
    result = {}
    for key, value in values.items():
        if key in mapping:
            if mapping[key]:
                result[mapping[key]] = value
        elif key not in claimed:
            result[key] = value
    return result


def suggest(modules, reference_devices: list[str], device: str) -> dict[str, tuple[str, int, int]]:
    """Learn numbering from the player's own bindings.

    Wherever one function is on a button of the reference device and also on a button of
    ``device`` in the same aircraft, that is a vote. Returns
    ``{reference key: (key on device, votes for it, all votes)}`` where at least three quarters of the votes agree.
    """
    votes: dict[str, Counter] = {}
    for module in modules:
        target = _by_action(module.bindings.get(device, []))
        for other in reference_devices:
            for action, keys in _by_action(module.bindings.get(other, [])).items():
                if len(keys) != 1 or len(target.get(action, ())) != 1:
                    continue                    # ambiguous: several buttons do the same
                reference = next(iter(keys))
                votes.setdefault(reference, Counter())[next(iter(target[action]))] += 1
    result = {}
    for reference, counter in votes.items():
        key, count = counter.most_common(1)[0]
        total = sum(counter.values())
        # Aircraft flown with another grip add noise: demand a clear majority.
        if count * 4 >= total * 3:
            result[reference] = (key, count, total)
    return result


def _by_action(bindings) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for binding in bindings:
        if binding.source == "user" and not binding.is_axis and not binding.modifiers:
            found.setdefault(binding.action, set()).add(binding.key)
    return found
