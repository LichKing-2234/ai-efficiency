"""The finite operations exposed by the public directory adapter. No oracle or arbitrary actions."""
from itertools import permutations, product

from delivery.common import canonical, digest, require

FOCUS = ("touch-390", "touch-360", "tab-desktop", "focus-control", "tab-mobile", "focus-click")
BROWSE = range(13, 21)
SERIES = range(30, 210)
AUXILIARY = range(211, 217)
SEQUENCE = (*range(1, 210), *AUXILIARY, 210)
KINDS = ("ok", "diagnostic", "error")
PERMUTATIONS = tuple((order, kinds) for length in (2, 3) for order in permutations(range(length))
                     for kinds in product(KINDS, repeat=length))
NAMES = {
    1: "api.matrix", 2: "browser.entry", 3: "browser.debounce", 4: "browser.debounce",
    5: "browser.page", **{n: "browser.search" for n in range(6, 10)}, 10: "browser.restore",
    11: "browser.cold", 12: "browser.source", **{n: "browser.browse" for n in BROWSE},
    21: "browser.target", 22: "browser.twins", 23: "browser.retry", 24: "browser.deny",
    25: "browser.pick", 26: "browser.pick", 27: "browser.mobile", 28: "browser.keyboard",
    29: "browser.preload", **{n: "browser.race" for n in SERIES}, 210: "browser.save",
    **{n: "browser.focus" for n in AUXILIARY},
}


def recipe(n, group=None):
    require(type(n) is int and n in NAMES, "unknown-directory-action")
    profile = dict(number=n)
    if n in SERIES:
        order, kinds = PERMUTATIONS[n - SERIES.start]
        profile.update(group=digest(group), race="candidate", order=list(order), abort=None,
                       variants=list(kinds), states=["issued", *(f"release-{i}" for i in order)])
    elif n in BROWSE:
        bits = n - BROWSE.start
        profile.update(race="page" if bits & 4 else "search", order=[0, 1] if bits & 1 else [1, 0],
                       variants=["error" if bits & 2 else "real", "real"], abort=None)
    elif n == 23:
        profile.update(race="page", order=[0], variants=["error"], abort=None)
    if n in AUXILIARY:
        pos = n - AUXILIARY.start
        profile.update(supplement=FOCUS[pos], control=("tap-next", "tap-next", "tab-enter",
                       "focus-next", "tab-enter", "focus-click")[pos])
    if n != 1:
        mobile = n in (27, 211, 212, 215)
        profile.update(surface="users" if n == 11 else "approval", device="touch" if mobile else "desktop",
                       width=360 if n == 212 else 390 if mobile else 1440, height=844 if mobile else 900)
    return NAMES[n], profile


def parameters(probe, value):
    name, expected = recipe(value["number"], value.get("group"))
    require(probe == name and canonical(value) == canonical(expected), "wrong-directory-action")
    return value
