"""Fixed directory actions appended to the isolated probe. No input strings are evaluated."""
import asyncio
import datetime
import json
import time
from collections import Counter
from decimal import Decimal
from functools import cache
from graphlib import CycleError, TopologicalSorter
from itertools import combinations
from math import floor
from urllib.parse import parse_qs, urlencode, urlsplit

if __name__ != "__main__":
    from . import browser as ui

SETTINGS = "/settings?section=organization-login"
TRIGGER = "admin-department-picker-trigger"
PICKER = "admin-department-picker-"
ENTRY = "quota-reset-department-select"
SECTION = "quota-reset-approval-settings"
COUNTED = {ENTRY: "entry", SECTION: "section"}
APPROVER = "quota-reset-approver-"
WRAPPER = APPROVER+"select"
MEMBER = APPROVER+"option-"
PAGER = PICKER+"pagination"
SAVE = "quota-reset-save-approvers"
DIAGNOSTIC = "quota-reset-unmatched-representatives"
HIT_ERROR = "conflicting-directory-hit"
TREE_ERROR = "conflicting-directory-tree"
FOCUS_ERROR = "conflicting-directory-focus"
LIST_ERROR = "conflicting-directory-list"
NODE_ERROR = "conflicting-directory-node"
PARENT_ERROR = "conflicting-directory-parent"
SCROLL_Y = ("auto", "scroll", "overlay")


def navigation(cat, n):
    return "/admin/users?" + urlencode(dict(department_id=cat.target)) if n == 11 else SETTINGS


def steps(p):
    # An action receipt is required for each element. A window also has per-delivery observations.
    n = p["number"]
    open_target = ["open", "find-name", "choose-999"]
    visit = ["open", "find-id", "choose-999"]
    if "variants" in p:
        if p["race"] == "candidate":
            return ["hold", *[f"issue-{i}" for i in range(len(p["order"]))], "deliver"]
        return ["open", *(["next-2"] if n == 23 else []), "hold", "issue-0",
                *(["issue-1"] if n != 23 else []), "deliver", *(["retry"] if n == 23 else [])]
    if n in (3, 4):
        return ["open", "prefix", "advance-120", "term",
                *(["advance-80", "pointer", "advance-219"] if n == 4 else ["advance-299"]),
                "inspect", "advance-1", "inspect", "advance-450", "inspect", "received"]
    if n in (211, 212):
        return ["tap", "tap-next", "tap-option", "tap-again"]
    if n in (213, 215):
        return ["focus", "key-Enter", "key-Tab", "key-Tab", "key-Enter", "key-Escape"]
    if n in (25, 26):
        return ["open", *(["next-2"] if n == 26 else []), "find-name", "choose-999", "approver", "first", "wait-400"]
    return {
        2: ["wait-700", "trigger"], 5: ["open", *[f"next-{i}" for i in range(2, 7)], "choose-101"],
        6: ["open", "find-name", "offered"], 7: ["open", "find-id", "offered"],
        8: ["open", "find-path"], 9: ["open", "find-raw"], 10: [*open_target, "open", "next-2", "absent", "key-Escape"],
        11: ["cold"], 12: [*visit, "leave", "switch", "enter", *visit, "lookup",
                             "leave", "restore", "enter", *visit, "lookup", "restored"],
        21: ["open", "choose-5", "open", "choose-3", "approver"],
        22: ["open", "find-twin", "choose-3", "open", "find-twin", "choose-4"],
        24: ["permissions"], 27: ["open", "geometry", "next-2", "find-name", "choose-999"],
        28: ["focus", "key-Enter", "key-Escape", "key-Enter", "find-twin",
             "key-ArrowDown", "key-Home", "key-ArrowDown", "key-Enter"],
        29: ["wait-700", *open_target, "wait-800"],
        210: [*open_target, "approver", "representative", "save", "reload", "notifications"],
        214: ["focus", "key-Enter", "term", "received"],
        216: ["focus", "key-Enter", "term", "pointer", "received"],
    }[n]


def terms(cat):
    return dict(name=cat.name, id=cat.target, path=cat.path(999), raw=cat.raw(999), twin=cat.label(3))


def issue(p, i, cat):
    if p["race"] == "candidate":
        return "choose", (3, 4, 3)[i]
    if p["race"] == "page" and not i:
        return "next", 3 if p["number"] == 23 else 2
    return "find", cat.label(101) if not i else cat.name


def recheck_limit(params):
    # The application may revalidate its source once on failure of the last issued candidate GET.
    return int("number" in params and params.get("race") == "candidate"
               and params["variants"][-1] == "error")


def recheck_origin(events, params, cat, source):
    # Derive the only eligible cursor from original facts preceding the app's request.
    if not recheck_limit(params):
        return None
    order = params["order"]
    latest = len(order)-1
    rank = issue(params, latest, cat)[1]
    department = cat.dept(rank)
    documents = [e for e in events if e["event"] == "service" and "document" in e]
    releases = [e for e in events if e["event"] == "release"]
    issued = [e for e in events if e["event"] == "state" and e["point"] == "issued"]
    position = order.index(latest)+1
    if (len(documents) != 1 or documents[0]["path"]+"?"+documents[0]["document"] != SETTINGS
            or len(issued) != 1 or issued[0]["state"]["label"] != cat.path(rank)
            or [r["index"] for r in releases] != order[:position]):
        return None
    release = releases[-1]
    parent = release["request"]
    request = events[parent-1]
    held = [e for e in events if e["event"] == "upstream"]
    changes = [e for e in events if e["event"] == "alter" and e["request"] == parent]
    responses = [r for r in events[release["seq"]:] if r["event"] == "response" and r["request"] == parent]
    if ([h["index"] for h in held] != list(range(len(order))) or held[-1]["request"] != parent
            or not documents[0]["seq"] < parent < held[-1]["seq"] < issued[0]["seq"] < release["seq"]
            or len(changes) != 1 or changes[0]["kind_name"] != "error" or changes[0]["index"] != latest
            or changes[0]["status"] != 503 or changes[0]["sha"] != release["sha"]
            or request["event"] != "service" or request["channel"] != "browser" or request["method"] != "GET"
            or request["path"] != steps_module().CANDIDATES
            or parse_qs(request["query"], keep_blank_values=True) !=
               dict(source_id=[str(source)], department_external_id=[department])
            or len(responses) != 1 or responses[0]["channel"] != "controlled" or responses[0]["status"] != 503
            or responses[0]["path"] != request["path"]
            or any(r["event"] in ("view", "panel", "service") or
                   r["event"] == "dom" and r["input_type"] not in ("focusin", "focusout")
                   for r in events[issued[0]["seq"]:])
            or any(r["event"] == "state" for r in events[release["seq"]:])):
        return None
    return dict(document=documents[0]["seq"], parent=parent, release=release["seq"], index=latest,
                position=position, source=source, department=department)


def steps_module():
    if __name__ == "__main__":
        import sys
        return sys.modules[__name__]
    return ui


def department_control(name):
    return name in (ENTRY, "admin-department-picker") or (name or "").startswith(PICKER)


def department_option(name):
    return name.startswith(PICKER+"option-") or name == PICKER+"all"


def named_box(key):
    return key and (key.startswith(("admin-department-picker", "quota-reset-approver"))
                    or key in (SAVE, DIAGNOSTIC, ENTRY))


def samples(state):
    # Independent synchronous reads already recorded in one event.
    yield state
    watch = state["signals"]["watch"]
    if watch is not None:
        for change in watch["changes"]:
            yield change["state"]


def target_matches(name, tag, next_button=False):
    # The target, nearest named ancestor and next button come from one DOM lookup.
    if tag in (None, "BODY", "HTML"):
        return name is None and not next_button
    if type(tag) is not str or not tag.strip() or name is not None and type(name) is not str:
        return False
    if not next_button or not name:
        return True
    if department_control(name):
        return name == PAGER
    return (name not in (SAVE, WRAPPER, DIAGNOSTIC)
            and not name.startswith(MEMBER))


def document_reference(state, name):
    # A resolved test id must exist in every complete lookup for that id in this read.
    if not name:
        return True
    d = state["signals"]
    # Both queries cover the document, including nodes without layout boxes.
    # Neither the first 25 texts nor the owned/visible rows are that set.
    if name.startswith(MEMBER):
        return any(row[0] == name for row in d["members"])
    if department_option(name):
        return any(row[0] == name for row in d["options"])
    if name in COUNTED:
        return state[COUNTED[name]] > 0
    if name == WRAPPER:
        return d["panel"] is not None
    # Empty text and false are readings. A missing attribute (e.g. the
    # trigger's aria-expanded) alone cannot prove that its node is absent.
    key = {PAGER: "pager", TRIGGER+"-label": "label", PICKER+"error": "errorText",
           DIAGNOSTIC: "diagnostics", SAVE: "save"}.get(name)
    return key is None or state[key] is not None


def focus_matches(state):
    # Local checks supplement the object bindings in ListRead.
    name, tag, next_button = state["focused"], state["focused_tag"], state["focused_next"]
    d = state["signals"]
    listing, panel = d["list_focus"], d["panel"]
    focus = panel["focus"] if panel else None
    owner = d["list_owner"]
    if ((owner is None) != (d["list"] is None) or (panel is None) != (d["approver"] is None)
            or panel is not None and len(panel["rows"]) != len(d["members"])):
        return False
    if (not target_matches(name, tag, next_button) or not document_reference(state, name)
            or not document_reference(state, d["active"])):
        return False
    if next_button and name == PAGER and state["disabled"] is None:
        return False
    # The list is looked up inside the department menu even when inactive.
    # Its nearest named ancestor need not be the active element's ancestor.
    if owner is not None:
        ancestor, kind = owner
        # The first menu still has to contain the list. An inactive
        # list's closest name can be an intervening, named element.
        if not d.get("list_refs"):
            return False
        refs = d["list_refs"][0]
        if (not ancestor or kind in (None, "BODY", "HTML") or not document_reference(state, ancestor)
                or refs[2] == refs[0] and ancestor != PICKER+"menu"):
            return False
    if listing:
        # ListRead has bound this exact node and its containment in the
        # wrapper. The list cannot also be the role=combobox input.
        return not next_button and owner == [name, tag] and focus in (None, "other", "inside")
    if tag in (None, "BODY", "HTML"):
        return panel is None or focus == ("body" if tag == "BODY" else "other")

    # closest(testid) starts at the active element. The input can
    # have its own id or a nearer named ancestor than the wrapper.
    # tree_hits checks the identities established by this read.
    if panel is None:
        return True
    if focus in ("inside", "input"):
        # An inner menu, entry or row can be nearer than the selector.
        if name in (None, PAGER, SAVE) or next_button:
            return False
        return focus == "inside" or tag == "INPUT" and panel["filter"] is not None
    return focus == "other"


def sampled_points(state, detail):
    # Repeat SNAPSHOT's JS Number operations in their original order.
    _, chain, fragments, edges = detail[9]
    l, t, r, b = map(float, edges)
    yield ((l+r)/2, (t+b)/2)
    if not fragments:
        return
    l, t = max(0, l), max(0, t)
    r, b = min(state["width"], r), min(state["height"], b)
    for _, x, y, w, h, ox, oy, _ in chain:
        if ox != "visible":
            l, r = max(l, float(x)), min(r, float(x)+w)
        if oy != "visible":
            t, b = max(t, float(y)), min(b, float(y)+h)
    if l < r and t < b:
        for i in (1, 3):
            for j in (1, 3):
                yield (l+(r-l)*i/4, t+(b-t)*j/4)


def centre(state, node):
    # SNAPSHOT floors the actual border-box centre, not the centre
    # of the client area or of the outward-rounded integer box.
    if type(node) is int and state["surfaces"][node][1] == "visible":
        l, t, r, b = map(float, state["signals"]["details"][node][9][3])
        if l < r and t < b:
            return (floor((l+r)/2), floor((t+b)/2))


def wheel_inside(panel):
    # Compare integer wheel coordinates against the original client
    # edges without rounding either the inset or the sum.
    port = panel["port"]
    return panel["wheel"] and all(v-port[i+3] < Decimal(port[i+1]) <= v for i, v in enumerate(panel["wheel"]))


def text_ranges(whole, nodes, text, precedes, descendants, possible, hits):
    # Fit trimmed descendant strings into one textContent, without crossing intervals.
    # The input is a topological order, not proof of order between different
    # queries. Two descendants can share characters only by nesting. An
    # earlier DOM node can enclose a later one, never the other way round.
    # Propagate necessary lower bounds before trying alternatives. In
    # particular, a repeated prefix must not cause a search through all
    # its occurrences just to reject two incompatible words at the end.
    first = {}
    for node in nodes:
        start = max((at if possible(other, node) else at+len(text[other])
                     for other, at in first.items() if precedes(other, node)), default=0)
        first[node] = whole.find(text[node], start)
        if first[node] < 0:
            return False
    # Resolve scarce fragments first so ambiguity in an unrelated
    # repeated run cannot multiply work on a conflicting pair. Search
    # order never supplies document order, including for aliases.
    nodes = sorted(nodes, key=lambda n: whole.count(text[n]))
    placed = {}

    def positions(node):
        word = text[node]
        start, limit = first[node], len(whole)
        for other, (left, right) in placed.items():
            if precedes(other, node):
                start = max(start, left)
                if node in descendants.get(other, ()):
                    limit = min(limit, right)
                elif not possible(other, node):
                    start = max(start, right)
            elif precedes(node, other):
                limit = min(limit, left+len(word))
                if other in descendants.get(node, ()):
                    start = max(start, right-len(word))
                elif not possible(node, other):
                    limit = min(limit, left)
            elif not hits.get(node, set()).isdisjoint(hits.get(other, ())):
                # If neither direction of the chain is known, both
                # directions were possible, so the two strings are equal.
                start, limit = max(start, left), min(limit, right)
        while (start := whole.find(word, start, limit)) >= 0:
            end = start + len(word)
            for other, (left, right) in placed.items():
                if end <= left or right <= start:
                    continue
                if left <= start and end <= right and possible(other, node):
                    continue
                if start <= left and right <= end and possible(node, other):
                    continue
                break
            else:
                yield start, end
            start += 1

    # A repeat elsewhere can be legitimate. Do not commit to the first
    # match or collapse identical nodes. Empty strings consume no text.
    choices = []
    while len(placed) < len(nodes):
        node = nodes[len(placed)]
        if len(choices) == len(placed):
            choices.append(positions(node))
        place = next(choices[-1], None)
        if place is not None:
            placed[node] = place
        elif not placed:
            return False
        else:
            choices.pop()
            placed.popitem()
    return True


class IncompatibleRead(Exception):
    """A tentative identity failed. Do not stop the collector until all alternatives fail."""


def trial(valid, reason):
    if not valid:
        raise IncompatibleRead(reason)


def tree_hits(state, wrapper, peer, children, direct, chains, ports, sequences, readings, earlier,
              excluded, covered, buttons, require, tree, *, nearest=None):
    # Reconcile the entire ancestor chain at each exact point.
    d = state["signals"]
    panel = d["panel"]
    owned = {n for n, flag in zip(sequences["members"], panel["rows"] if panel else ()) if flag}
    text = {node: row[2] for node, row in readings.items()}
    # Known proper descendants of each node in this frame.
    under = {}
    leaf = wheel = None
    outer, anchors = set(), set()
    positive, missed = {}, {}
    wrappers = sequences["wrappers"]
    exterior = {n for n, row in zip(wrappers[1:], panel["copies"] if panel else ()) if not row[0]}
    for i, detail in enumerate(d["details"]):
        # Only replay JS Number operations for sampling. Strict layout
        # and boundary checks continue to use the original decimal strings.
        positive[i], missed[i] = set(), set()
        samples = list(sampled_points(state, detail))
        require(len(samples) == 1+len(detail[9][2]), HIT_ERROR)
        for point, hit in zip(samples, [state["surfaces"][i][2], *detail[9][2]]):
            (positive if hit else missed)[i].add(point)
    if panel:
        port = panel["port"]
        scope = ports[port[0]] if port else set()
        if port or panel["fallback"]:
            # A cached clip identifies every strictly interior box.
            # Include the popup itself or, without local references,
            # all its members. A fallback can have no interior box.
            outer = chains.keys() - scope
            anchors = scope | ({tree.popup} if tree else owned)
        text[wrapper] = state["selected"]
        under[wrapper] = children.copy()
        if nearest is not None:
            under.setdefault(nearest, set())
        if panel["selection"]:
            # The selection element may also be a row. No order relative
            # to the popup is recorded for this query.
            text["selection"] = panel["selection"]
            under[wrapper].add("selection")
            earlier["selection"] = {wrapper}
            if peer is not None:
                earlier[peer].add("selection")
        if panel["point"] is not None:
            require(centre(state, wrapper) == tuple(panel["point"]), HIT_ERROR)
            positive.setdefault(wrapper, set()).add(tuple(panel["point"]))
        # Only opening has extra exclusions. For the actual scroller a
        # null wheel on a shown positive box is a miss at the floored
        # point, including when a child or a fragment also sampled it.
        target = tree.scroller if tree else None
        node = tree.popup if tree else next((i for i in sequences["members"] if i in owned), None)
        if not tree and port:
            # The source contains the owned popup, possibly as itself.
            # Only that first member can lack the port on its own chain.
            bare = (owned & chains.keys()) - scope
            if bare:
                require(panel["fallback"] != "popup" and bare == {node}
                        and d["details"][node][1] == "listbox", "unbound-member-list")
                target = node
                under[node] = (owned - {node}) | scope
                for child in under[node]:
                    earlier.setdefault(child, set()).add(node)
        if panel["fallback"] == "popup":
            # contains() includes the popup itself. Even without a menu
            # a leaf's sole owned member can only be that same element.
            leaf = node
            if node in chains:
                detail = d["details"][node]
                # A title inherited from a descendant proves a child.
                require(detail[1] == "listbox" and detail[2] == detail[3], TREE_ERROR)
            if not tree and not port:
                target = node
        if target in chains and port:
            # clips starts at the parent. Once the source itself has a
            # box, the suffix outside its port is exactly that box's
            # entire chain, including an empty one. Inner clips are free.
            require(client_matches(d["details"][target], port)
                    and all(chains[i][chains[i].index(port)+1:] == chains[target] for i in scope),
                    LIST_ERROR if tree else PARENT_ERROR)
        if panel["wheel"] is not None:
            wheel = tuple(panel["wheel"])
            require(len(wheel) == 2 and all(type(x) is int and 0 <= x < state[k]
                    for x, k in zip(wheel, ("width", "height"))), "wrong-directory-panel-point")
            positive.setdefault(wrapper, set()).add(wheel)
            # centre() samples the border box. Without that box the
            # client rectangle cannot disprove a border hit. Only
            # inspection_step may authorize travel inside the client.
            if target is not None:
                require(centre(state, target) == wheel, HIT_ERROR)
                positive[target].add(wheel)
            for i in outer:
                if wheel in positive[i]:
                    under.setdefault(i, set())
        elif (point := centre(state, target)) is not None:
            missed[target].add(point)
    if tree:
        for node, (parent, _) in tree.branches.items():
            if parent is not None:
                under.setdefault(parent, set()).add(node)
    # ECMAScript trim() removes exactly these characters from the ends.
    # No separator, folding, normalization or truncation inside a string.
    trim = "\t\n\v\f\r \xa0\u1680\u2028\u2029\u202f\u205f\u3000\ufeff" + "".join(map(chr, range(8192, 8203)))
    require(all(s == s.strip(trim) for s in (*text.values(), state["label"], state["errorText"],
                state["pager"], *state["rows"]) if s is not None), "conflicting-directory-text")
    outside = set(sequences["members"]) - owned
    siblings = {n for n in (wrapper, peer) if n is not None}
    if direct & siblings:
        direct |= siblings
    tags = {node: tag for node, (tag, _) in zip(sequences["messages"], d["message_nodes"])}
    # Only the menu query gives a tag, only its box gives a role. A
    # non-null value proves a unique input under the wrapper. Apply the
    # same constraint to forced and hypothetical subtree placements.
    combos = {i for i, tag in tags.items() if tag == "INPUT" and i in chains and d["details"][i][1] == "combobox"}
    focused = state["focused"]
    input_focus = panel and panel["focus"] == "input"
    named = (chains.keys() - readings.keys() - buttons) | {n for n, row in readings.items() if row[0] is not None}
    named.update(wrappers)
    if tree:
        named.update(n for n in tree.branches if tree.flags[n] & 1)
    wrong_focus = set()
    if input_focus:
        if not state["focused_next"]:
            wrong_focus.update(buttons & combos)
        for node in combos:
            # read() contains dataset.testid, unlike the generated box
            # label for an unnamed hint. Only a recorded direct parent
            # can supply a known closest id when the input has none.
            name = tree.closest(node) if tree else readings[node][0]
            if name is not None and name != focused:
                wrong_focus.add(node)

    def subtree(nodes):
        inside = span(nodes)
        while True:
            more = set(inside)
            for node in inside:
                more.update(under.get(node, ()))
            if siblings & inside:
                more.update(siblings)
            if more == inside:
                return inside
            inside = span(more)

    def encloses(nodes, below):
        # A subtree reaching the scroller's hit or one of its nodes
        # cannot lie strictly inside it if a box lacks the port. This
        # works both for a single box and the entire menu query.
        boxes = outer.intersection(nodes)
        return bool(boxes) and (not region.isdisjoint(below) or any(wheel in positive[i] for i in boxes))

    def menu_scope(nodes):
        # The menu itself has a test id. A closer named ancestor of the input
        # read by this query must be strictly below that named root.
        if nearest is not None and input_focus and under[wrapper] & combos:
            nodes = nodes | {nearest}
        inside = subtree(nodes)
        # This query excludes the menu itself. If its strict descendants
        # cross the port boundary, it must contain the popup. A leaf's
        # sole owned member is the popup, even if it has no box.
        if not tree and (leaf in inside or encloses(inside, inside)):
            return None
        # Two subtrees sharing a descendant are nested. A member
        # outside the owned popup rules out the menu being inside it.
        # The whole popup (including its listbox) must then be covered.
        if inside & outside and inside & popup:
            if d["list"] is None:
                return None
            inside = subtree(inside | popup)
        return inside

    def titles(a, b):
        # The first title includes the element itself. A null result
        # rules out every title in this subtree, including title="".
        # A present result may come from an earlier, unmeasured node.
        return a not in chains or b not in chains or d["details"][a][3] is not None or d["details"][b][3] is None

    def precedes(a, b):
        # Independent selectors do not acquire an order from the sort.
        if a not in order or b not in order or order[a] >= order[b]:
            return False
        if b not in previous:
            previous[b] = before(b)
        return a in previous[b]

    def possible(a, b):
        # Necessary conditions for a to contain b. No converse from
        # equal style, equal rectangles, shared captions or a missed hit.
        if (a == b or a == leaf and (b in chains or b in readings or b in wrappers)
                or a == wrapper and b in exterior
                or panel and a == target and b in chains and b not in scope
                or precedes(b, a) or a in under.get(b, ())
                or tree and a in tree.rank and b in tree.rank and not tree.contains(a, b)):
            return False
        if (a in text and b in text and text[b] not in text[a]
                or not missed.get(a, set()).isdisjoint(positive.get(b, ()))):
            return False
        inner = under.get(wrapper, set())
        if (input_focus and not state["focused_next"] and a in buttons and b in combos
                and (a in inner or b in inner)):
            return False
        if a == wrapper and b in combos and panel["filter"] is not None and (
                b in wrong_focus or d["details"][b][4] != panel["expanded"] or (inner & combos) - {b}):
            return False
        if (a in owned and b in outside or b in direct and a in listing or a in menu and b in excluded
                or not titles(a, b)
                or a in inner and b in siblings or a == wrapper and b == peer
                or a == peer and (b in inner or b == wrapper)):
            return False
        if a in sequences["following"] and (b in sequences["alerts"] or tags.get(b) in ("INPUT", "TEXTAREA", "BUTTON")):
            return False
        suffix = chains.get(a)
        return not suffix or b not in chains or chains[b][-len(suffix):] == suffix

    def extend(node, below):
        more = span({node} | below) - {node}
        for child in below:
            more.update(under.get(child, ()))
        if nearest is not None:
            # In one trial the *same* occurrence must be under the
            # wrapper, above the input, and below every other named
            # ancestor of that input. Also constrain placements tried
            # for text overlap, not just edges forced by hit testing.
            active = under[wrapper] & combos if input_focus else set()
            if node == nearest:
                more.update(active - {node})
            elif node == wrapper or node in named and active & below:
                more.add(nearest)
        if node not in siblings and more & siblings:
            more.update(siblings)
        # An ancestor outside a known subtree that reaches into
        # it contains the whole subtree (possibly as its root).
        if node in outside and more & owned:
            more.update(owned)
        if node not in menu and more & menu and (node in excluded or more & excluded.keys()):
            more.update(menu)
        if node in chains:
            for scope in ports.values():
                if node not in scope and more & scope:
                    more.update(scope)
        if encloses((node,), more):
            more.update(region - {node})
        return more - below

    def placement(node, extra):
        # A hit or shared characters can force ancestry. Apply the very
        # same interval, query and title constraints to each placement,
        # including empty intervening nodes. Do not commit a tentative
        # placement as evidence against another occurrence.
        below = set(under.get(node, ()))
        more = extra - below
        while more:
            if not all(possible(node, n) for n in more):
                return None
            below.update(more)
            more = extend(node, below)
        if node == wrapper and panel["filter"] is not None and len(below & combos) > 1:
            return None
        if node in listing and not below <= listing:
            inside = subtree(listing | below)
            if inside & chains.keys() != ports["list"] or below & direct:
                return None
        if node in menu and not below <= menu:
            inside = menu_scope(menu | below)
            if inside is None or inside & excluded.keys() or not covered(inside):
                return None
        return below

    def fits(node, child):
        # A box can have a title reading but no text reading. Conversely
        # an intervening unboxed element can have text but no title
        # reading. The new subtree still lies under every proven ancestor.
        if child in under.get(node, ()):
            return True
        branch = placement(node, {child})
        return branch is not None and all(placement(a, branch) is not None
                for a, known in under.items() if node in known and not branch <= known)

    while True:
        span, before, _, order = document_order([], earlier, require)
        previous = {}
        listing = subtree(ports["list"] | direct | (tree.listing if tree else set()))
        region = subtree(anchors)
        require(all(not (under.get(n, set()) & direct) for n in listing), PARENT_ERROR)
        require(listing & chains.keys() == ports["list"] and outer.isdisjoint(region - anchors),
                "conflicting-directory-scrollport")
        popup = subtree(owned)
        menu = menu_scope(listing | set(sequences["messages"]) | (tree.menu if tree else set()))
        require(menu is not None, "missing-directory-list")
        for node, reason in excluded.items():
            require(node not in menu, reason)
        require(covered(menu), "missing-directory-message")
        changed = False
        for node, below in under.items():
            more = extend(node, below)
            if more:
                for child in more:
                    earlier.setdefault(child, set()).add(node)
                below.update(more)
                changed = True
            if node == wrapper:
                require(below.isdisjoint(wrong_focus), FOCUS_ERROR)
            points = positive.setdefault(node, set())
            if wheel and encloses((node,), below):
                points.add(wheel)
            for child in below:
                points.update(positive.get(child, ()))
                require(titles(node, child), "conflicting-directory-title")
                require(possible(node, child), HIT_ERROR)
        by_point = {}
        for node, points in positive.items():
            require(points.isdisjoint(missed.get(node, ())), HIT_ERROR)
            for point in points:
                by_point.setdefault(point, set()).add(node)
        if panel and panel["point"]:
            # Only the opening point excludes options and buttons. A
            # wheel sample is taken on a different element, the scroller.
            for node in by_point[tuple(panel["point"])]:
                require(tags.get(node) != "BUTTON" and (node not in chains or d["details"][node][1] != "option"),
                        HIT_ERROR)
        groups = list(by_point.values())
        if nearest is not None and input_focus:
            # Ancestors of the same input form a single chain even if
            # the input itself has no positive hit.
            for item in under[wrapper] & combos:
                groups.append({a for a, below in under.items() if item in below})
        for group in groups:
            for a, b in combinations(group, 2):
                if b in under.get(a, ()) or a in under.get(b, ()):
                    continue
                ab, ba = fits(a, b), fits(b, a)
                require(ab or ba, HIT_ERROR)
                if ab != ba:
                    parent, child = (a, b) if ab else (b, a)
                    under.setdefault(parent, set()).add(child)
                    earlier.setdefault(child, set()).add(parent)
                    changed = True
        if not changed:
            break

    # The graph is now stable. Cache only for this synchronous read.
    can_nest = cache(fits)

    def fits_text(node, below):
        parts = sorted((n for n in below if text.get(n)), key=lambda n: order.get(n, -1))
        return text_ranges(text[node], parts, text, precedes, under, can_nest, positive)

    for node, below in under.items():
        if node in text:
            require(fits_text(node, below), "conflicting-directory-text")

    # Only complete queries can rule out another namesake. A focused
    # row or ancestor must fit in the same subtree as the active node,
    # including containment forced by a shared hit or an ordered span.
    if nearest is not None or not panel:
        return
    within = under[wrapper]
    inside = panel["focus"] in ("input", "inside")
    if focused == WRAPPER:
        match = next((n for n, row in zip(wrappers[1:], panel["copies"]) if row[1]), wrapper)
        if tree and d["list_focus"]:
            require(match == tree.owner, FOCUS_ERROR)
        refs = {match}
    elif focused in COUNTED:
        # A spare occurrence is unlocated. Only an exhausted count
        # restricts the focus to the same observed positions.
        total = state[COUNTED[focused]]
        if tree:
            refs = {n for n, k in tree.names.items() if k == focused}
            if len(refs) < total:
                return
        else:
            def count(nodes):
                return census(state, sequences, readings, nodes)[0][focused]

            if not inside:
                require(count(within) < total, FOCUS_ERROR)
                return
            refs = {n for n in readings.keys() | chains.keys()
                    if (readings[n] if n in readings else state["boxes"][n])[0] == focused}
            if count(refs) < total:
                return
            # A notice can alias an unboxed alert. Do not spend that
            # occurrence twice when the alerts already exhaust the count.
            require(count({n for n in refs if not can_nest(wrapper, n)}) < total, FOCUS_ERROR)
    else:
        refs = {n for n in (*sequences["members"], *sequences["departments"]) if readings[n][0] == focused}
    if not refs:
        return
    if not inside:
        require(not refs <= within | {wrapper}, FOCUS_ERROR)
        return
    # closest() includes the active element. A leaf listbox can be
    # that element, never a proper ancestor of it or the combobox.
    # Test the same occurrence against both tag and list identity.
    # Another occurrence of the name may still contain the focus.
    tag = state["focused_tag"]
    if input_focus or tags.get(leaf, tag) != tag or tree and (leaf == tree.first) != d["list_focus"]:
        refs.discard(leaf)
    inputs = within & combos if input_focus else set()
    if inputs & named:
        require(inputs <= refs, FOCUS_ERROR)
        return
    if refs & (inputs or (within | {wrapper})):
        # The input itself, or an inside reference without a known active node.
        return

    # A failed placement must not stop the probe or constrain a later
    # namesake. Reuse the same closure, once per eligible occurrence.
    for node in refs:
        if (node == wrapper or can_nest(wrapper, node)) and all(can_nest(node, i) for i in inputs):
            try:
                tree_hits(state, wrapper, peer, within, direct, chains, ports, sequences, readings,
                          {k: v.copy() for k, v in earlier.items()}, excluded, covered, buttons, trial, tree, nearest=node)
            except IncompatibleRead:
                continue
            return
    require(False, FOCUS_ERROR)


def selected_members(members, surfaces, selected):
    # Can the document-order aria-selected filter produce this exact list?
    if len(selected) > len(members):
        return False
    # Each occurrence consumes at most one name. A node without a box
    # has no independent aria reading. Keep both possibilities until the
    # next mandatory occurrence, even if the two nodes share a test id.
    positions = {}
    for i, key in enumerate(selected):
        positions.setdefault(key, []).append(i)
    ends = {0}
    for name, _, _, slot in members:
        if slot is not None and surfaces[slot][3] != "true":
            continue
        take = {i+1 for i in positions.get(name, ()) if i in ends}
        if slot is None:
            ends.update(take)
        elif not take:
            return False
        else:
            ends = take
    return len(selected) in ends


def directory_rows(state, controls, require):
    # Both document queries include rows without boxes.
    value = state["signals"]
    options = value["options"]
    slots = [None] * len(options)
    last = -1
    for i, (box, surface, detail) in enumerate(controls):
        slot = detail[9][0]
        if not department_option(box[0]):
            require(slot is None, "wrong-directory-option-index")
            continue
        require(type(slot) is int and last < slot < len(options)
                and options[slot][:2] == [box[0], surface[1] == "visible"], "wrong-directory-options")
        slots[slot], last = i, slot
    departments = []
    for (name, shown, text), index in zip(options, slots):
        require(name and department_option(name),
                "unknown-directory-option")
        require(index is not None or not shown, "unboxed-directory-option")
        departments.append([name, shown, text, index])
    require([text for name, _, text, i in departments if i is not None and name != PICKER+"all"][:25]
            == state["options"], "wrong-directory-options")

    members = value["members"]
    indices = [i for i, (box, _, _) in enumerate(controls) if box[0].startswith(MEMBER)]
    require([m[3] for m in members if m[3] is not None] == indices
            and [m[2] for m in members if m[3] is not None][:25] == state["choices"]
            and [m[2] for m in members] == state["fullChoices"], "wrong-directory-member-order")
    panel = value["panel"]
    require((panel is None) == (value["approver"] is None) == (state["selected"] is None),
            "missing-directory-panel")
    if panel is not None:
        require(type(panel.get("copies")) is list, NODE_ERROR)
        # The wrapper, its selection descendant and the unique nested
        # combobox are different objects. Only the latter provides all
        # three of value, aria-expanded and aria-controls.
        chooser = panel["filter"] is not None
        require(panel["id"] != "" and (not panel["owned"] or panel["id"])
                and (type(panel["filter"]) is str if chooser else
                     panel["id"] is panel["expanded"] is None and panel["focus"] != "input")
                and (panel["selection"] is None or panel["selection"] in state["selected"])
                and len(panel["rows"]) == len(members)
                and all(type(owned) is bool and (not owned or panel["owned"]) for owned in panel["rows"]),
                "conflicting-directory-panel")
        # A single popup is one subtree of the document query, even
        # when some of its descendants have no box or share a test id.
        subtree = [n for n, owned in enumerate(panel["rows"]) if owned]
        if subtree:
            require(subtree[-1]-subtree[0]+1 == len(subtree), "conflicting-directory-panel")
        port = panel["port"]
        # Only the original fallback starting at the popup can skip
        # the selected scroller. Null alone never proves a miss.
        require("fallback" in panel and (panel["fallback"] is None or
                panel["owned"] and panel["fallback"] in ("child", "popup"))
                and (port is None or panel["owned"] and port[6] in SCROLL_Y
                 and (port[0] == "panel" or port[0] == "list" and list_dimensions(port, value["list"])))
                and (port is not None or panel["fallback"] != "child"
                     and (panel["wheel"] is None or panel["fallback"] == "popup"))
                and (panel["fallback"] != "popup" or len(subtree) <= 1),
                "wrong-directory-panel")
    for n, (name, shown, _, index) in enumerate(members):
        require(name.startswith(MEMBER), "wrong-directory-members")
        require(not shown or panel and panel["rows"][n], "unowned-directory-member")
        if index is None:
            require(not shown, "unboxed-directory-member")
        else:
            require(type(index) is int and controls[index][0][0] == name
                    and (controls[index][1][1] == "visible") is shown, "conflicting-directory-member")
    if panel is not None:
        require(type(panel["selected"]) is list and selected_members(members, state["surfaces"], panel["selected"]),
                "conflicting-directory-panel")
    return departments, members


def document_order(queries, earlier, require):
    # Each original query has an order. Their concatenation does not.
    for seq in queries:
        for left, right in zip(seq, seq[1:]):
            earlier.setdefault(right, set()).add(left)
    try:
        order = {n: i for i, n in enumerate(TopologicalSorter(earlier).static_order())}
    except CycleError:
        require(False, "conflicting-directory-order")
    later = {}
    for node, previous in earlier.items():
        for prior in previous:
            later.setdefault(prior, set()).add(node)

    def reach(seeds, edges):
        found, stack = set(seeds), list(seeds)
        while stack:
            for node in edges.get(stack.pop(), ()):
                if node not in found:
                    found.add(node)
                    stack.append(node)
        return found

    def span(nodes):
        # The proper descendants of one node form a contiguous interval.
        return reach(nodes, earlier) & reach(nodes, later) if len(nodes) > 1 else set(nodes)

    return span, lambda node: reach({node}, earlier), lambda node: reach({node}, later), order


def client_matches(detail, clip):
    # clientLeft and clientTop are pixel insets. Neither the border width
    # nor a scrollbar's location can be reconstructed from the integer box.
    for start, edge in zip(detail[9][3], clip[1:3]):
        a, b = float(start), float(edge)
        if b < a or a+round(b-a) != b:
            return False
    return (clip[3:5] == detail[5:9:2] and (clip[7] is None or clip[7][2:] == detail[6:9:2]))


class ListRead:
    # The projected preorder of the elements participating in a list read.

    def __init__(self, state, controls, require, tails):
        d = state["signals"]
        panel = d["panel"]
        self.tails = tails

        def check(ok):
            require(ok, LIST_ERROR)

        raw = d["list_refs"]
        check(type(raw) is list and len(raw) == 3 and all(type(a) is list for a in raw))
        refs, rows, matches = raw
        count = len(controls)
        check(len(refs) == 5 + count + len(d["options"]) + len(d["members"]) + len(d["hints"])
              + (len(panel["copies"]) if panel else 0)
              and all(type(r) is int and 0 <= r <= len(rows) for r in refs)
              and [i for i, r in enumerate(refs) if not r] ==
              ([] if panel and panel["owned"] else [4] if panel else [3, 4]))
        boxes = {r: i for i, r in enumerate(refs[5:5+count])}
        check(len(boxes) == count and type(d["list_owner"]) is list and len(d["list_owner"]) == 2)
        # A positive parent means an immediate edge, a negative one
        # skips unobserved elements. Zero starts a new projected root.
        stack = [None]
        nodes = [None]
        self.parent, self.rank, self.end, self.flags = {}, {}, {}, {}
        for i, row in enumerate(rows, 1):
            check(type(row) is list and len(row) == 2 and all(type(v) is int for v in row)
                  and abs(row[0]) < i and 0 <= row[1] <= 15)
            parent = nodes[abs(row[0])]
            while stack and stack[-1] != parent:
                self.end[stack.pop()] = i
            check(stack)
            node = boxes.get(i, ("ref", i))
            self.rank[node], self.flags[node] = i, row[1]
            self.parent[node] = (parent, row[0] > 0)
            nodes.append(node)
            stack.append(node)
        for node in stack[1:]:
            self.end[node] = len(nodes)
        menu, first, owner, wrapper, popup = (nodes[r] for r in refs[:5])
        self.wrapper, self.popup, self.root = wrapper, popup, menu
        self.refs = iter(nodes[r] for r in refs[5+count:])
        self.menu = set(nodes[self.rank[menu]+1:self.end[menu]])
        self.listing = set(nodes[self.rank[first]+1:self.end[first]])
        check(matches and all(type(i) is int for i in matches) and matches[0] == self.rank[first]
              and matches == [self.rank[n] for n in nodes[1:] if n in self.menu and self.flags[n] & 2])
        # Keep only occurrences with other readings in the constraint
        # graph. An otherwise anonymous later list can't justify a
        # name, but every named list is necessarily a menu notice.
        seen = set(refs)
        check(all(i in seen or not (rows[i-1][1] & 1) for i in matches))
        self.branches = {}
        for n, edge in self.parent.items():
            p, direct = edge
            if p is not None and self.rank[p] not in seen:
                edge = (self.branches[p][0], False)
            self.branches[n] = edge
        self.branches = {n: edge for n, edge in self.branches.items() if self.rank[n] in seen}
        self.menu.intersection_update(self.branches)
        self.listing.intersection_update(self.branches)
        seen.update(matches)
        # closest() includes the list. Unlike arbitrary gaps, this
        # particular path is complete, up to and including the owner.
        node = first
        while not self.flags[node] & 1:
            seen.add(self.rank[node])
            node, direct = self.parent[node]
            check(direct)
        check(node == owner and len(seen - {0}) == len(rows))
        self.names = {menu: PICKER+"menu"}
        if wrapper is not None:
            check(wrapper != menu and (type(wrapper) is int or not d["approver"][0]))
            self.names[wrapper] = WRAPPER
        name, tag = d["list_owner"]
        check(self.names.setdefault(owner, name) == name)
        self.first, self.tag, self.owner = first, tag, owner
        hints = set(d["hints"])
        for i, (box, _, detail) in enumerate(controls):
            check((detail[1] == "listbox") == bool(self.flags[i] & 2))
            # An anonymous notice uses a generated label. Its
            # dataset value comes from read(), checked below.
            if box[0] != "next" and i not in hints:
                check(self.names.setdefault(i, box[0]) == box[0])
            if i == first:
                check(detail[5:9] == d["list"][2:6])
        if popup is not None:
            check(self.flags[popup] & 2 and self.contains(wrapper, popup))
        if panel and d["list_focus"]:
            check(self.contains(wrapper, first) == (panel["focus"] == "inside"))

    def contains(self, parent, child):
        return self.rank[parent] <= self.rank[child] < self.end[parent]

    def closest(self, node):
        while not self.flags[node] & 1:
            node, direct = self.parent[node]
            if not direct:
                return None
        return self.names.get(node)

    def reconcile(self, state, sequences, readings, peer, chains, ports, require):
        d = state["signals"]

        def check(ok):
            require(ok, LIST_ERROR)

        # Every known name, including closest() on an unboxed ancestor,
        # participates in the document queries by occurrence, not value.
        names = [(n, self.names.get(n) or "") for n in self.rank]
        check([n for n, k in names if department_option(k)] == sequences["departments"])
        check([n for n, k in names if k.startswith(MEMBER)] == sequences["members"])
        check([n for n, k in names if k == WRAPPER] == sequences["wrappers"])
        diagnostic = sequences["diagnostic"]
        first = {PICKER+"menu": self.root, WRAPPER: self.wrapper,
                 DIAGNOSTIC: diagnostic[0] if diagnostic else None}
        for node, name in self.names.items():
            check(bool(self.flags[node] & 1) == (name is not None))
            if name in first:
                check(first[name] is not None and self.rank[node] >= self.rank[first[name]])
        messages = sequences["messages"]
        for n, (tag, direct) in zip(messages, d["message_nodes"]):
            check(n in self.menu and (n != self.first or tag == self.tag)
                  and direct == (self.parent[n] == (self.first, True)))
        # Keep the actual query membership, even for indistinguishable
        # unboxed namesakes. Both complete rosters follow document order.
        for bit, group in ((4, messages), (8, sequences["alerts"])):
            check([n for n, mask in self.flags.items() if mask & bit] == group)
        check({n for n in self.menu if self.flags[n] & 3 == 3} <= set(messages))
        check(not any(self.flags[n] & 2 for n in sequences["alerts"]))
        check(self.listing & chains.keys() == ports["list"])
        # Direct children and the list's own port give exact paths for
        # the scroll lookup, even when the parent has no measured box.
        shared = {}
        for node, chain in chains.items():
            parent, direct = self.parent[node]
            if direct:
                check(shared.setdefault(parent, chain) == chain)
        if "list" in self.tails:
            path = self.tails["list"]
            check(shared.setdefault(self.first, path) == path)
        if self.popup is not None:
            check([self.contains(self.popup, n) for n in sequences["members"]] == d["panel"]["rows"])
        sources = self.scroll_targets(d, chains, ports, shared, check)
        # A nonempty wheel requires shown(). A named or queried
        # occurrence without a box cannot supply it. Do not confuse
        # these with elements outside the box queries.
        for source in sources:
            if (source is not None and d["panel"]["wheel"] and source not in chains
                    and (source in readings or named_box(self.names.get(source)))):
                continue
            try:
                self.clip_paths(d, chains, source, lambda ok: trial(ok, "path"))
            except IncompatibleRead:
                continue
            # Sources are inner first. They have identical proper
            # boxed descendants. A boxed possibility is necessarily
            # last: any source above it would have to cover it too.
            # Only bind its centre when no unmeasured path survived.
            self.scroller = source if source in chains else None
            break
        else:
            check(False)
        if peer is not None:
            check(self.parent[peer] == self.parent[self.wrapper] and self.rank[peer] == self.end[self.wrapper])

    def clip_paths(self, d, chains, source, check):
        # Work from leaves to roots. For each parent, all children must
        # admit the same outward path starting at that parent. Store one
        # observed chain and the interval of possible suffix lengths.
        pending = {}
        port = d["panel"] and d["panel"]["port"]
        tail = port and self.tails.get(port[0])

        def removable(node, path, size):
            # Between popup and wrapper a vertical layer cannot be
            # skipped in favour of a farther scroller. With no port it
            # must survive at least as far as the wrapper itself.
            if node in self.search and path[-size][6] in SCROLL_Y:
                check(not tail or size <= len(tail))
                return bool(port)
            return True

        for node, (parent, direct) in reversed(self.parent.items()):
            box = chains.get(node)
            if node in pending:
                path, lo, hi = pending.pop(node)
                if node == self.first or node == source:
                    # This exact layer is mandatory, even across gaps.
                    layer = self.tails.get("list" if node == self.first else "panel")
                    check(layer and lo <= len(layer) <= hi and path[-len(layer):] == layer)
                    check(box is None or client_matches(d["details"][node], layer[0]))
                    lo = hi = len(layer)-1
                elif lo and removable(node, path, lo) and (box is None or client_matches(d["details"][node], path[-lo])):
                    # An ordinary element contributes zero or one clip.
                    # Dropping any longer suffix's head already gives
                    # another admissible length. Only lo can extend it.
                    lo -= 1
                if box is not None:
                    check(lo <= len(box) <= hi and (not box or path[-len(box):] == box))
            elif box is None:
                continue
            if box is not None:
                path = box
                lo = hi = len(path)
            if parent is None:
                continue
            if not direct:
                # Unlisted elements can supply more than one layer.
                while lo and removable(node, path, lo):
                    lo -= 1
                if tail and isinstance(source, frozenset) and node in source:
                    # The skipped source is inside this edge. Its
                    # layer must survive to the gap and be consumed
                    # before we reach the common projected parent.
                    check(hi >= len(tail) and path[-len(tail):] == tail)
                    hi = len(tail)-1
            if parent in pending:
                other, a, b = pending[parent]
                lo, hi = max(lo, a), min(hi, b)
                for i in range(1, hi+1):
                    if path[-i] != other[-i]:
                        hi = i-1
                        break
                check(lo <= hi)
            pending[parent] = path, lo, hi

    def scroll_targets(self, d, chains, ports, shared, check):
        # Start at the owned popup. The wrapper itself is outside the
        # search. A direct child's clips include its parent's layer, if
        # any. Unlisted intervening elements can contribute other clips.
        node, wrapper = self.popup, self.wrapper
        self.search = set()
        if node is None:
            return [None]
        port = d["panel"]["port"]
        leaf = d["panel"]["fallback"] == "popup"
        if leaf:
            check(node != wrapper and self.end[node] == self.rank[node]+1)
            if not port:
                # It skipped exactly the popup, not any outer scroller.
                # tree_hits checks even a null wheel on this same box.
                return [node]
        if port:
            same = port[0] == "list"
            scope = ports[port[0]]
            tail = self.tails.get(port[0])
        possible = []
        while node != wrapper:
            self.search.add(node)
            parent, direct = self.parent[node]
            children = shared.get(node)
            outer = chains.get(node, shared.get(parent) if direct else None)
            path = children if children is not None else outer
            if port and path and port in path:
                check(all(c[6] not in SCROLL_Y for c in path[:path.index(port)]))
            layer = None
            if node == self.first and children:
                layer = children[0]
            elif children is not None and outer is not None and children != outer:
                check(children and children[1:] == outer)
                layer = children[0]
            if port:
                # The scroller's own box lacks its port. All and only
                # its proper boxed descendants see the same layer.
                if (not (leaf and node == self.popup) and same == (node == self.first)
                        and (not tail or outer is None or outer == tail[1:])
                        and scope == {i for i in chains if i != node and self.contains(node, i)}
                        and (children is None or children[:1] == [port])
                        and (layer is None or layer == port)):
                    possible.append(node)
            if layer and layer[6] in SCROLL_Y:
                check(port)
                break
            if port and not same and not direct:
                # One skipped ancestor covers a contiguous run of
                # projected subtrees, never a direct child of parent.
                ranks = [self.rank[i] for i in scope | {node}]
                lo, hi = min(ranks), max(ranks)
                run = [n for n, (p, _) in self.parent.items()
                       if p == parent and self.rank[n] <= hi and self.end[n] > lo]
                if (not any(self.parent[n][1] for n in run)
                        and scope == {i for i in chains if self.rank[run[0]] <= self.rank[i] < self.end[run[-1]]}):
                    possible.append(frozenset(run))
            node = parent
        return possible if port else [None]


def census(state, sequences, readings, nodes):
    # Counted names have no occurrence table in reads without list_refs.
    # A notice and an alert may share an unboxed reading. An alert
    # and a non-alert sibling cannot. Use the same lower bound for
    # the entire document and the known interior of the wrapper.
    def hidden(group):
        return Counter(tuple(readings[n]) for n in sequences[group] if n in nodes and type(n) is not int)

    needed = hidden("messages") | (hidden("alerts") + hidden("following"))
    counts = Counter(state["boxes"][i][0] for i in nodes if type(i) is int)
    for row, count in needed.items():
        counts[row[0]] += count
    return counts, needed


def box_slot(node):
    return node if type(node) is int else None


def selector_nodes(state, controls, tree, require):
    d = state["signals"]
    panel = d["panel"]
    wrappers = []
    aliases = {}
    boxes = [i for i, (b, _, _) in enumerate(controls) if b[0] == WRAPPER]
    require(len(boxes) <= 1, "ambiguous-directory-approver")
    require(panel or not boxes, "conflicting-directory-approver")
    if not panel:
        return wrappers, aliases
    # id() reads the first occurrence. The remaining named elements
    # are in preorder, including the ones without a layout box.
    active = False
    inner = True
    for i, row in enumerate(panel["copies"]):
        require(type(row) is list and len(row) >= 3 and type(row[0]) is type(row[1]) is bool
                and (inner or not row[0]), NODE_ERROR)
        inner, nearest, box, *indices = row
        if nearest:
            require(not active and state["focused"] == WRAPPER and inner == (panel["focus"] != "other"),
                    FOCUS_ERROR)
            active = True
        node = next(tree.refs) if tree else box if box is not None else ("copy", i)
        if box is not None:
            require(type(box) is int and box in boxes, NODE_ERROR)
            boxes.remove(box)
        if tree:
            require(box_slot(node) == box and tree.contains(tree.wrapper, node) == inner
                    and tree.names.setdefault(node, WRAPPER) == WRAPPER, LIST_ERROR)
        wrappers.append(node)
        last = -1
        for j in indices:
            require(type(j) is int and j > last and j not in aliases, NODE_ERROR)
            last = j
            aliases[j] = node
    if boxes:
        b, s, _ = controls[boxes[0]]
        require(d["approver"] == [s[1] == "visible", not b[1]], "conflicting-directory-approver")
    else:
        require(not d["approver"][0], "unboxed-directory-approver")
    first = boxes[0] if boxes else ("wrapper",)
    if tree:
        require(box_slot(tree.wrapper) == box_slot(first), LIST_ERROR)
        first = tree.wrapper
    return [first, *wrappers], aliases


def query_nodes(state, controls, departments, members, groups, require, tree):
    # Only infer aliases in frames without local references.
    eligible, sequences, bounds, readings = {}, {}, {}, {}
    d = state["signals"]
    panel = d["panel"]
    wrappers, aliases = selector_nodes(state, controls, tree, require)
    sequences["wrappers"] = wrappers
    for source, rows in (("departments", departments), ("members", members)):
        seq = sequences[source] = []
        for j, row in enumerate(rows):
            node = next(tree.refs) if tree else row[3] if row[3] is not None else (source, j)
            require(not tree or box_slot(node) == row[3], NODE_ERROR)
            seq.append(node)
            eligible.setdefault(tuple(row), set()).add(node)
            require(readings.setdefault(node, row[:3]) == row[:3], NODE_ERROR)
    counts = {k: state[v] for k, v in COUNTED.items()}
    slots = enumerate(d["hints"])
    projections = {}
    for group, rows in groups.items():
        seq = sequences[group] = []
        for j, row in enumerate(rows):
            index, node = next(slots)
            matches = eligible.get((*row, node))
            if tree:
                ref = next(tree.refs)
                require(box_slot(ref) == node and (not matches or ref in matches),
                        NODE_ERROR)
                node = ref
            elif matches:
                source = "members" if row[0].startswith(APPROVER) else "departments"
                projections.setdefault((group, source), []).append((j, matches))
            if row[0] == WRAPPER:
                ref = aliases.pop(index, wrappers[0])
                require((ref if tree else box_slot(ref)) == node, NODE_ERROR)
                node = ref
            if node is None:
                node = (group, j)
                if counts.get(row[0]) == 1:
                    node = ("single", row[0])
            require(readings.setdefault(node, row) == row, NODE_ERROR)
            seq.append(node)
    require(not aliases, NODE_ERROR)

    def complete(known):
        require(all(known[k] <= total for k, total in counts.items()), "wrong-directory-control-count")
        return sequences, readings, bounds

    if tree:
        for node, row in readings.items():
            require(tree.names.setdefault(node, row[0]) == row[0], LIST_ERROR)
        return complete(Counter(tree.names.values()))

    # All projections share the eligible sets, including interior
    # alternatives. A leaf's only owned member is the listbox itself.
    # It cannot be an alert, a sibling or (without a list) a menu
    # descendant. Keep that occurrence in the full document sequence.
    flags = panel["rows"] if panel else ()
    start = max((i for i, owned in enumerate(flags, 1) if owned), default=0)
    if start and panel["fallback"] == "popup":
        eligible[tuple(members[start-1])].remove(sequences["members"][start-1])

    # A member at or after nextElementSibling must follow the popup.
    # Resolve the non-alert sibling (last hint group) first so an alert
    # cannot reuse its one possible occurrence. Both scans keep the same
    # eligibility constraints. Only unresolved occurrences need trials.
    tail = set(sequences["members"][start:])
    for (group, source), subset in reversed(projections.items()):
        seq, full = sequences[group], sequences[source]
        after = None
        if group == "following":
            after = 0
        elif group == "alerts":
            after = d["candidate_alert"]
            full = [n for n in full if n not in sequences["following"]]

        def take(nodes, index, matches):
            suffix = source == "members" and after is not None and index >= after
            return next((n for n in nodes if n in matches and (not suffix or n in tail)), None)

        front, back = iter(full), reversed(full)
        left = [take(front, j, choices) for j, choices in subset]
        require(None not in left, TREE_ERROR)
        for (j, choices), lo in zip(reversed(subset), reversed(left)):
            hi = take(back, j, choices)
            if lo == hi:
                if seq[j] != lo:
                    del readings[seq[j]]
                seq[j] = lo
            else:
                bounds[seq[j]] = (lo, hi, choices)

    # A non-alert sibling cannot consume an occurrence already needed
    # by the alerts query. A menu notice, on the other hand, may be either.
    known, needed = census(state, sequences, readings, readings.keys() | set(range(len(controls))))
    for row, count in needed.items():
        if (*row, None) in eligible:
            require(count <= len(eligible[(*row, None)]), TREE_ERROR)
    return complete(known)


def bind_queries(sequences, bounds, compatible):
    # Join the ordered projections to actual occurrences, not just matching endpoints.
    # Only unboxed members and department options can have alternatives.
    # The scans bounded each choice by its fixed neighbours. Within one
    # query choose strictly increasing positions. Different queries can
    # share a node, but then all its readings and relations must agree.
    jobs, previous = [], {}
    for token in sorted(bounds, key=lambda n: (n[0] != "messages", n)):
        first, _, _ = bounds[token]
        key = (token[0], first[0])
        jobs.append((token, previous.get(key)))
        previous[key] = token
    chosen = {}

    def choices(token, prior):
        (source, lo), (_, hi), matches = bounds[token]
        if prior is not None:
            lo = max(lo, chosen[prior][1]+1)
        for j in range(lo, hi+1):
            node = sequences[source][j]
            if node in matches:
                yield node

    # Keep just the current path. Prune a contradictory prefix before
    # expanding a run of identical rows. Only a complete binding can pass.
    stack = []
    while True:
        depth = len(chosen)
        if depth == len(stack):
            if depth and not compatible(chosen):
                chosen.popitem()
                continue
            if depth == len(jobs):
                return True
            stack.append(choices(*jobs[depth]))
        node = next(stack[-1], None)
        if node is not None:
            chosen[jobs[depth][0]] = node
            continue
        stack.pop()
        if not chosen:
            return False
        chosen.popitem()


def picker_bounds(state, controls, ordered, panel_nodes, sequences, readings, require, tree):
    # nextElementSibling bounds the whole wrapper subtree.
    d = state["signals"]
    panel = d["panel"]
    alerts = sequences["alerts"]
    diagnostic = sequences["diagnostic"]
    following = sequences["following"]
    adjacent = d["candidate_alert"]
    peer = alerts[adjacent] if adjacent is not None else following[0] if following else None
    wrapper, children = None, set(panel_nodes)
    if panel:
        wrapper, *copies = sequences["wrappers"]
        children.update(n for n, row in zip(copies, panel["copies"]) if row[0])
        owned = [node for node, present in zip(sequences["members"], panel["rows"]) if present]
        children.update(owned)
    if following:
        require(peer not in alerts, TREE_ERROR)
    if diagnostic:
        require(peer != diagnostic[0], TREE_ERROR)

    earlier = {}
    if panel:
        for child in children:
            earlier[child] = {wrapper}
        if peer is not None:
            # nextElementSibling follows the wrapper's *entire* subtree.
            earlier.setdefault(peer, set()).update(children | {wrapper})
    if diagnostic:
        first = diagnostic[0]
        key = d["diagnostic"][0]
        for i in ordered:
            if controls[i][0][0] == key and i != first:
                earlier.setdefault(i, set()).add(first)
        for node, row in readings.items():
            if (row[0] == key and node != first
                    and (type(first) is int or node == peer or row != readings[first])):
                earlier.setdefault(node, set()).add(first)
    span, before, after, _ = document_order([ordered, *sequences.values(), list(tree.branches) if tree else []],
                                            earlier, require)
    siblings = {node for node in (wrapper, peer) if node is not None}
    if peer is not None:
        children.update((after(wrapper) & before(peer)) - siblings)
    if panel:
        children.update(span(children | {wrapper}) - {wrapper})
        if wrapper in readings:
            require(readings[wrapper][2] == state["selected"], TREE_ERROR)
        for child in children:
            require(child not in readings or readings[child][2] in state["selected"], TREE_ERROR)
    return wrapper, peer, siblings, children, earlier


def directory_tree(state, controls, departments, members, groups, assigned, require):
    # One projected order and one set of scroll chains per frame.
    ordered = [i for i, (box, _, _) in enumerate(controls)
               if named_box(box[0]) or box[0] == "next" and i not in assigned]
    # The original controls form a prefix. Only there does "next"
    # prove .btn-next. An appended hint can have that literal test id.
    if ordered:
        ordered = list(range(ordered[-1]+1))
    d = state["signals"]
    require("list_refs" in d and (d["list"] is None) == (d["list_refs"] is None), "missing-directory-list-refs")
    tails = {}
    for i, (box, _, detail) in enumerate(controls):
        scroll_owners(d, box[0], detail[9][1], tails, require, index=i)
    tree = ListRead(state, controls, require, tails) if d["list"] is not None else None
    sequences, readings, bounds = query_nodes(state, controls, departments, members, groups, require, tree)
    if not bounds:
        return check_tree(state, controls, assigned, ordered, sequences, readings, require, tree)
    fixed = {n: row for n, row in readings.items() if n not in bounds}

    def compatible(chosen):
        pending = bounds.keys() - chosen.keys()
        binding = {k: [chosen.get(n, n) for n in seq if n not in pending] for k, seq in sequences.items()}
        view = state
        if pending:
            # A prefix can only rule out a placement. Keep every box and
            # both full queries. Delay alert coverage until no unassigned
            # notice can supply a missing occurrence, and don't reindex
            # the adjacent alert into a shortened query.
            signals = state["signals"]
            tags = [pair for n, pair in zip(sequences["messages"], signals["message_nodes"]) if n not in pending]
            if len(tags) < len(signals["message_nodes"]):
                binding["alerts"] = []
            view = dict(state, signals=dict(signals, message_nodes=tags, candidate_alert=None))
        try:
            check_tree(view, controls, assigned, ordered, binding, fixed, trial)
        except IncompatibleRead:
            return False
        return True

    require(bind_queries(sequences, bounds, compatible), TREE_ERROR)


def check_tree(state, controls, assigned, ordered, sequences, readings, require, tree=None):
    # Reuse the occurrence map for ownership, order, coverage and focus.
    d = state["signals"]
    buttons = {i for i in ordered if controls[i][0][0] == "next"}
    chains = {i: detail[9][1] for i, (_, _, detail) in enumerate(controls)}
    boxes = chains.keys()
    ports = {kind: {i for i in boxes if any(c[0] == kind for c in chains[i])} for kind in ("list", "panel")}
    panel = d["panel"]
    if panel and panel["port"]:
        # Visiting any boxed descendant already cached the source.
        require(bool(ports[panel["port"][0]]) == (panel["fallback"] is None), "wrong-directory-panel")
    messages, alerts = sequences["messages"], sequences["alerts"]
    wrapper, peer, siblings, children, earlier = picker_bounds(
        state, controls, ordered, ports["panel"], sequences, readings, require, tree)
    if tree:
        tree.reconcile(state, sequences, readings, peer, chains, ports, require)

    # All clips of siblings are identical. Nested boxes may have extra
    # inner clips, but the suffix from their common parent must be intact.
    parent = [chains[i] for i in siblings & boxes]
    if parent:
        suffix = parent[0]
        require(all(chain == suffix for chain in parent)
                and (not suffix or all(chains[i][-len(suffix):] == suffix for i in children & boxes)),
                PARENT_ERROR)
    direct = {node for node, pair in zip(messages, d["message_nodes"]) if pair[1]}
    notices = set(messages)
    sibling_direct = bool(direct & siblings)
    if sibling_direct:
        require(not ((siblings & notices) - direct)
                and all(chains[i] and chains[i][0][0] == "list" for i in siblings & boxes),
                PARENT_ERROR)

    # Negative evidence from complete queries. These nodes cannot be
    # proper descendants of this menu, even if they are styled hidden.
    excluded = {}
    for i in boxes:
        role = controls[i][2][1]
        has_id = (bool(tree.flags[i] & 1) if tree else
                  assigned[i][1][0] is not None if i in assigned else controls[i][0][0] != "next")
        if i not in notices and role != "option" and (has_id or role in ("status", "alert")):
            excluded[i] = "missing-directory-message"
        if role == "listbox" and d["list"] is None:
            excluded[i] = "conflicting-directory-message"
    if d["panel"] and d["panel"]["owned"] and d["list"] is None:
        excluded[wrapper] = "missing-directory-list"

    def alias(a, b):
        if a == b:
            return True
        if tree or a in boxes or b in boxes or readings[a] != readings[b] or readings[a][0] == WRAPPER:
            return False
        return a[0] not in ("members", "departments")

    def covered(menu):
        # Unboxed occurrences can alias. Match the entire ordered subset
        # without assigning an unmeasured role to every unboxed member.
        # All intervening alerts in the same subtree must also appear.
        forced = [i for i, n in enumerate(alerts) if n in menu]
        if not forced:
            return True
        candidates = iter(messages)
        return all(any(alias(n, node)
                       and (node not in siblings or not (notices & siblings) or (n in direct) == sibling_direct)
                       for n in candidates) for node in alerts[forced[0]:forced[-1]+1])

    tree_hits(state, wrapper, peer, children, direct, chains, ports, sequences, readings, earlier,
              excluded, covered, buttons, require, tree)


def directory_hints(state, controls, departments, members, require):
    # A node may occur in several selectors, but only once per query.
    value = state["signals"]
    alerts, notices = value["alerts"], value["messages"]
    diagnostic, following = value["diagnostic"], value["following"]
    groups = {"messages": notices, "alerts": alerts, "diagnostic": [diagnostic] if diagnostic else [],
              "following": [following] if following else []}
    slots = value["hints"]
    require(len(slots) == sum(map(len, groups.values())), "missing-directory-hint")
    nodes = value["message_nodes"]
    require(len(nodes) == len(notices) and all(not node[1] or value["list"] is not None for node in nodes)
            and all(type(i) is int for i in value["loading"]) and value["loading"] ==
            [i for i, node in enumerate(nodes) if node == ["P", True] and notices[i][0] is None],
            "wrong-directory-loading")
    empty = value["empty"]
    require(all(type(i) is int for i in empty) and empty == [i for i, row in enumerate(notices) if row[0] == PICKER+"empty"]
            and len(empty) <= 1 and all(nodes[i] == ["P", True] for i in empty), "wrong-directory-empty")
    require((diagnostic is None or diagnostic[0] == DIAGNOSTIC)
            and (diagnostic[2] if diagnostic else None) == state["diagnostics"],
            "conflicting-directory-diagnostic")
    require(not following or value["panel"] is not None, "conflicting-directory-hint")

    # Named nodes are boxed in document order. Other hints are appended
    # in first-reference order, not interleaved in that document order.
    assigned = {}
    offset = 0
    for group, rows in groups.items():
        positions = slots[offset:offset+len(rows)]
        seen = set()
        previous = -1
        # A named hint in a full-document option query must also be
        # present in that query with the very same read(), even unboxed.
        options, candidates = iter(departments), iter(members)
        for j, (row, index) in enumerate(zip(rows, positions)):
            key, styled, text = row
            if key and department_option(key):
                require(row+[index] in options, "conflicting-directory-option")
            elif key and key.startswith(MEMBER):
                require(row+[index] in candidates, "conflicting-directory-member")
            else:
                require(document_reference(state, key), "missing-directory-control")
            if index is None:
                require(not styled, "unboxed-directory-hint")
                continue
            require(type(index) is int and 0 <= index < len(controls) and index not in seen,
                    "wrong-directory-hint")
            seen.add(index)
            box, surface, detail = controls[index]
            first, reading = assigned.setdefault(index, (offset+j, row))
            require(box[0] == (key if key is not None else "notice-"+str(first))
                    and (surface[1] == "visible") is styled and reading == row, "conflicting-directory-hint")
            if named_box(key):
                require(index > previous, "wrong-directory-hint-order")
                previous = index
            if group == "messages":
                chain = detail[9][1]
                require(detail[1] != "option" and (not nodes[j][1]
                        or chain and chain[0][0] == "list"), "conflicting-directory-message")
            if group == "following":
                require(detail[1] != "alert" and (not diagnostic or index != slots[-2]),
                        "conflicting-directory-hint")
        offset += len(rows)

    # A hint with the literal name "next" can also be a named paging
    # button. Do not use that ambiguous label to decide its source order.
    extra = {i for i, (b, _, _) in enumerate(controls) if not named_box(b[0]) and b[0] != "next"}
    if extra:
        require(sorted(extra) == [i for i in assigned if i in extra]
                and all(i in extra or controls[i][0][0] == "next" and i in assigned
                        for i in range(min(extra), len(controls))), "orphan-directory-hint")
    empty_boxes = [i for i, (b, _, _) in enumerate(controls) if b[0] == PICKER+"empty"]
    require(empty_boxes == [slots[i] for i in empty if slots[i] is not None], "conflicting-directory-empty")
    start = len(notices)
    positions = slots[start:start+len(alerts)]
    adjacent = value["candidate_alert"]
    alert_boxes = {i for i, (_, _, d) in enumerate(controls) if d[1] == "alert"}
    common = alert_boxes.intersection(slots[:start])
    require({i for i in positions if i is not None} == alert_boxes
            and [i for i in slots[:start] if i in common] == [i for i in positions if i in common]
            and [row[2] for row, i in zip(alerts, positions) if i is not None][:25] == state["errors"]
            and (adjacent is None or type(adjacent) is int and 0 <= adjacent < len(alerts)
                 and value["approver"] is not None and following is None),
            "conflicting-directory-alert")
    directory_tree(state, controls, departments, members, groups, assigned, require)


def list_dimensions(clip, listing):
    return listing and clip[3:5] == listing[2:5:2] and clip[7] == listing[:2]+listing[3:6:2]


def scroll_owners(value, key, raw, ports, require, *, index=None):
    # The source and the entire outer suffix must match on every reference.
    listing, panel = value["list"], value["panel"]
    owners = [c[0] for c in raw if c[0] != "clip"]
    require(len(owners) == len(set(owners)), "ambiguous-directory-scrollport")
    for i, clip in enumerate(raw):
        if clip[0] == "clip":
            continue
        require(ports.setdefault(clip[0], raw[i:]) == raw[i:], "conflicting-directory-scrollport")
        if clip[0] == "list":
            # ListRead binds the exact first list and its clips under
            # the menu. Its own or a nearer test id can shadow the menu.
            require(value["list_refs"] is not None and list_dimensions(clip, listing)
                    and (not panel or not panel["port"] or panel["port"][0] != "list" or panel["port"] == clip),
                    "wrong-directory-scrollport")
        else:
            require(panel and panel["port"] == clip, "wrong-member-scrollport")
    if department_option(key):
        require(("list" in owners) == (listing is not None), "unbound-directory-list")
        return [k for k in owners if k == "list"]
    if key.startswith(MEMBER):
        # A list can contain the selector, or just its popup. Both
        # memberships are checked against the same local references.
        # Never credit department travel to a member.
        # tree_hits checks the unlisted source against the owned rows.
        # The source itself gets no travel on its own axis.
        return [k for k in owners if k == "panel"]
    return owners


def check_readings(state, require):
    # Never borrow identities or positions from another frame.
    value = state["signals"]
    controls = list(zip(state["boxes"], state["surfaces"], value["details"]))
    require(len(controls) == len(state["boxes"]) == len(state["surfaces"]) == len(value["details"])
            and all(b[0] == s[0] == d[0] and (d[2] is None or d[2] == d[3]) for b, s, d in controls),
            "wrong-directory-layout")
    require(state["scroll"] >= 0 and (value["list"] is None or
            all(type(n) is int and n >= 0 for n in value["list"][2:6])), "wrong-directory-scroll")
    departments, members = directory_rows(state, controls, require)
    directory_hints(state, controls, departments, members, require)
    for box, surface, detail in controls:
        key = box[0]
        if key == TRIGGER:
            require(detail[4] == state["open"], "conflicting-directory-expansion")
        elif key == SAVE or key == "next":
            require(box[1] is state["save" if key == SAVE else "disabled"], "conflicting-directory-disabled")
        elif key == DIAGNOSTIC:
            # The first match is checked against its hint slot. A
            # distinct later element need not have the same style.
            require(value["diagnostic"] is not None, "conflicting-directory-diagnostic")
        elif key in (PAGER, TRIGGER+"-label", PICKER+"error"):
            require(document_reference(state, key), "missing-directory-control")
    require(state["disabled"] is None or state["pager"] is not None, "missing-directory-pagination")
    require(focus_matches(state), FOCUS_ERROR)


def panel_input(events, operation, amount, before):
    # Only the native, witnessed action associated with this child capture.
    panel = before["signals"]["panel"]
    picker = APPROVER+"select"
    if not all(e["event"] == "dom" and e["trusted"] and
                e["input_type"] in ("focusin", "focusout", "pointerdown", "click", "keydown", "wheel")
                and not e["next"] for e in events):
        return False
    inputs = [e for e in events if not e["input_type"].startswith("focus")]
    if not (all(e["target"] == picker for e in events if e["input_type"].startswith("focus"))
            and all(a["at_us"] <= b["at_us"] for a, b in zip(events, events[1:]))):
        return False
    if operation == "open":
        return ([e["input_type"] for e in inputs] == ["pointerdown", "click"]
                and all(e["target"] == picker and e["key"] is None for e in inputs)
                and inputs[0]["pointer"] == "mouse" and inputs[1]["pointer"] in (None, "mouse")
                and [inputs[0]["x"], inputs[0]["y"]] == panel["point"] and inputs[1]["detail"] == 1
                and (panel["focus"] == "input" or any(e["input_type"] == "focusin" and e["tag"] == "INPUT"
                     and inputs[0]["seq"] < e["seq"] for e in events)))
    elif operation == "close":
        return (len(inputs) == 1 and inputs[0]["target"] == picker and inputs[0]["tag"] == "INPUT"
                and inputs[0]["input_type"] == "keydown" and inputs[0]["key"] == "Escape"
                and inputs[0]["pointer"] is None)
    else:
        return (len(inputs) == 1 and inputs[0]["input_type"] == "wheel"
                and inputs[0]["target"] in [picker, *[row[0] for row in before["signals"]["members"]]]
                and inputs[0]["key"] is None and inputs[0]["mode"] == 0
                and type(inputs[0]["delta"]) is int and inputs[0]["delta"] == amount
                and [inputs[0]["x"], inputs[0]["y"]] == panel["wheel"])


def inspection_step(params, index, cat, anchor, segments):
    # One deterministic read-only decision, shared by the driver and original reader.
    order = params["order"]
    latest = len(order)-1
    done, unknown, stop = ("done", 0), ("unknown", 0), ("stop", 0)
    if (params["race"] != "candidate" or latest not in order[:order.index(index)+1]
            or params["variants"][latest] != "ok" or anchor["signals"]["approver"] != [True, True]):
        return "inactive", 0
    start = anchor["signals"]["panel"]
    if not start or start["expanded"] not in ("true", "false"):
        return unknown
    closed = start["expanded"] == "false"
    if not closed and not segments and (not start["port"] or start["port"][7][3] == start["port"][4]):
        # Reading an already open, complete list needs no input. Judge the
        # selected department and the other product facts independently.
        return done if start["owned"] and all(start["rows"]) else unknown
    if (not start["id"] or start["filter"] != "" or start["prefix"] or start["selected"]
            or start["selection"] is None or start["focus"] not in ("body", "input")
            or anchor["label"] != cat.path(issue(params, latest, cat)[1]) or anchor["open"] == "true"):
        return unknown
    if closed and not segments:
        nodes = [r for r in anchor["surfaces"] if r[0] == APPROVER+"select"]
        return ("open", 0) if len(nodes) == 1 and nodes[0][2] and start["point"] else unknown

    # A revealed list can contain a different set of *rendered* children
    # than a dormant popup. All open samples must belong to the same list.
    opened = segments[0]["state"] if closed else anchor
    current = segments[-1]["state"] if segments else anchor
    panel = current["signals"]["panel"]
    if not panel:
        return stop
    if segments:
        action = segments[-1]["operation"]
        def identities(state):
            return [(name, text) for name, _, text, _ in state["signals"]["members"]]

        if (any(current[k] != anchor[k] for k in
                ("address", "width", "height", "label", "query", "open", "save", "rows", "diagnostics"))
                or any(current["signals"][k] != anchor["signals"][k] for k in ("x", "y", "approver"))
                or any(panel[k] != start[k] for k in ("id", "filter", "selection", "selected", "prefix"))
                or action == "close" and identities(current) and identities(current) != identities(opened)
                or panel["focus"] != "input" or panel["expanded"] != ("false" if action == "close" else "true")):
            return stop
        if action == "close":
            return done
        if action in ("advance", "back"):
            prior = segments[-2]["state"] if len(segments) > 1 else anchor
            before = prior["signals"]["panel"]["port"]
            after = panel["port"]
            if (not before or not after or before[:7] != after[:7] or before[7][0] != after[7][0]
                    or before[7][2:] != after[7][2:] or after[7][1] != before[7][1]+segments[-1]["amount"]
                    or current["signals"]["members"] != opened["signals"]["members"]):
                return stop
    if not panel["owned"] or not all(panel["rows"]):
        return stop if segments else unknown
    port = panel["port"]
    if port:
        top, height = port[7][1], port[4]
        bottom = port[7][3]-height
        initial = opened["signals"]["panel"]["port"][7][1]
        # Retain a shared list's raw scrollport and a border hit. Neither
        # authorizes a wheel gesture for the candidate inspection.
        if bottom and (port[0] != "panel" or height <= 0 or not wheel_inside(panel) or not 0 <= top <= bottom or initial):
            return stop if segments else unknown
        returning = bool(segments and segments[-1]["operation"] == "back")
        if not returning and top < bottom:
            return "advance", min(height, bottom-top)
        if top:
            return "back", -min(height, top)
    return ("close", 0) if closed else done


PANEL_EFFECT = """([id,op,top]) => {
  const root=document.querySelector('[data-testid=quota-reset-approver-select]')
  const input=root?.querySelector('input[role=combobox]')
  if (input?.getAttribute('aria-controls') !== id) return true
  const list=document.getElementById(id)
  if (op==='close') return input.getAttribute('aria-expanded')==='false'
  if (op==='open') return input.getAttribute('aria-expanded')==='true' &&
    list?.getClientRects().length && list.checkVisibility({checkOpacity:true,checkVisibilityCSS:true})
  for (let p=list; p && p!==root; p=p.parentElement) {
    if (['auto','scroll','overlay'].includes(getComputedStyle(p).overflowY))
      return p.scrollTop !== top
  }
  return true
}"""


class Session:
    def __init__(self, page, traffic, token, db):
        self.page, self.t, self.api, self.token = page, traffic, traffic.api, token
        self.p, self.cat, self.db = traffic.params, traffic.api.CATALOG, db
        self.n = self.p["number"]
        self.ui = steps_module()
        self.area = page.get_by_test_id(SECTION)
        self.trigger = self.area.get_by_test_id(TRIGGER)
        self.search = self.area.locator('input[data-testid="admin-department-picker-search"], '
                                        '[data-testid="admin-department-picker-search"] input').first
        self.next = self.area.get_by_test_id(PICKER + "pagination").locator(".btn-next")
        self.switched = False
        self.term_start = None
        self.history = None
        if traffic.window:
            traffic.window.source, traffic.window.token = db["source"], token
            if self.p["race"] == "candidate":
                traffic.approval_frame = page.main_frame

    def check_frame(self, state):
        # Check after logging, before the next input. A passive observation
        # has its own focus and bounds, independent of the enclosing view.
        def check(valid, reason):
            self.api.check(valid)

        for frame in samples(state):
            check_readings(frame, check)

    async def view(self, point):
        state = await self.ui.snapshot(self.page, self.api, point, history=self.history)
        self.check_frame(state)
        return state

    async def navigate(self, destination, reload=False):
        page = self.page
        if self.t.controls is not None:
            await self.t.record_controls()
            self.t.controls = None
        op = page.reload(wait_until="domcontentloaded") if reload else page.goto(
            self.api.ORIGIN + destination, wait_until="domcontentloaded")
        await self.ui.wait_for(self.api, "navigate" if destination == navigation(self.cat, self.n)
                               and not self.t.ids else "revisit", op)
        self.t.controls = await self.ui.interactions(page, detailed=True)
        self.t.input_nodes.clear()

    async def enter(self, reload=False):
        async with self.page.expect_response(lambda r: urlsplit(r.url).path == self.api.CONFIGS
                                             and r.request.method == "GET") as loaded:
            await self.navigate(SETTINGS, reload)
        reply = await loaded.value
        await reply.finished()
        await self.area.wait_for(state="attached")
        await self.t.finish_bodies()
        self.api.check(reply.status == 200)
        self.api.event("attached", request=self.t.ids[reply.request], path=urlsplit(self.page.url).path)

    async def browse(self, operation):
        async with self.page.expect_response(lambda r: urlsplit(r.url).path == self.api.OPTIONS) as sent:
            await operation()
        await (await sent.value).finished()
        await self.t.finish_bodies()
        # Wait for the page's independent source read and DOM update, including empty results.
        await self.page.wait_for_function("""() => {
          const e=document.querySelector('[data-testid="admin-department-picker-menu"]')
          return e && !e.querySelector('button[role=option]:disabled') &&
            !!e.querySelector('[role=option],[data-testid="admin-department-picker-empty"],[data-testid="admin-department-picker-error"]')
        }""", polling=20)
        await self.t.finish_bodies()

    async def choose(self, rank, held=False, tap=False):
        node = self.area.get_by_test_id(PICKER + "option-" + self.cat.dept(rank))
        if held:
            await node.click()
            return
        async with self.page.expect_response(lambda r: urlsplit(r.url).path == self.api.CANDIDATES) as loaded:
            await (node.tap() if tap else node.click())
        await (await loaded.value).finished()
        await self.t.finish_bodies()

    async def inspect(self, index, anchor):
        # Keep the held replies locked through the entire same-generation observation.
        self.check_frame(anchor)
        segments = []
        origin = self.api.ACTIVE.seq
        guarded = self.t.inspecting
        self.t.inspecting = True
        try:
            while True:
                op, amount = inspection_step(self.p, index, self.cat, anchor, segments)
                self.api.check(op != "stop" and not self.t.blocked)
                if op in ("inactive", "unknown", "done"):
                    return
                before = segments[-1]["state"] if segments else anchor
                panel = before["signals"]["panel"]
                first = self.api.ACTIVE.seq
                try:
                    if op == "open":
                        await self.page.mouse.click(*panel["point"])
                    elif op == "close":
                        await self.page.keyboard.press("Escape")
                    else:
                        await self.page.mouse.move(*panel["wheel"])
                        await self.page.mouse.wheel(0, amount)
                    # Wait only for this input to take effect, within the existing
                    # action deadline. Never retry, force focus, or write scrollTop.
                    await self.page.wait_for_function(
                        PANEL_EFFECT, arg=[panel["id"], op, panel["port"][7][1] if panel["port"] else None])
                finally:
                    await self.t.record_controls()
                    state = await self.ui.snapshot(self.page, self.api, op, emit=False)
                    segment = dict(origin=origin, index=index, operation=op, amount=amount, state=state)
                    self.api.event("panel", **segment)
                    segments.append(segment)
                self.check_frame(state)
                self.api.check(panel_input(self.api.ACTIVE.entries[first:-1], op, amount, before))
        finally:
            self.t.inspecting = guarded

    async def control(self, step):
        window = self.t.window
        if step == "hold":
            await self.view("open")
            window.active = True
        elif step.startswith("issue-"):
            i = int(step[6:])
            kind, arg = issue(self.p, i, self.cat)
            if kind == "choose":
                await self.browse(self.trigger.click)
                self.t.candidate_query = dict(source_id=[str(self.db["source"])],
                                              department_external_id=[self.cat.dept(arg)])
                await self.choose(arg, held=True)
            elif kind == "next":
                await self.next.click()
            else:
                await self.search.fill(arg)
            await window.wait("ready", i)
            if i == 1 and self.p["race"] != "candidate":
                self.history = await self.ui.watch_directory(self.page)
            await self.view("pending-" + str(i))
        else:
            # All candidate GETs are already held. Only the application's
            # current failure handler can have an outstanding source read.
            if self.p["race"] == "candidate":
                self.t.inspecting = True
            await self.view("issued")
            for i in self.p["order"]:
                if self.history is not None:
                    await self.history.evaluate("(mark,index) => mark(index)", i)
                self.api.check(not self.t.blocked)
                self.t.release_index = i
                window.send[i].set()
                await window.wait("done", i)
                await self.ui.wait_for(self.api, "render", asyncio.wait_for(self.page.evaluate(
                    "() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r())))"), 6))
                if self.p["race"] == "candidate":
                    await self.t.record_controls()
                anchor = await self.view("release-" + str(i))
                self.t.release_index = None
                if self.p["race"] == "candidate":
                    await self.inspect(i, anchor)
            window.active = False
            await self.ui.wait_for(self.api, "settle", self.page.wait_for_load_state("networkidle"))
            await self.view("settled")

    async def commit(self):
        save = self.area.get_by_test_id(SAVE)
        traffic, api = self.t, self.api
        label = await self.area.get_by_test_id(TRIGGER + "-label").inner_text()
        traffic.choice = [self.cat.target, label, self.db["people"][0], True]
        api.check(traffic.choice == self.cat.row(999, self.db["people"][0]))
        traffic.clicks = await save.evaluate_handle("""button => {
            let trusted = 0
            button.addEventListener('click', e => { if (e.isTrusted) trusted++ }, true)
            return () => trusted
        }""")
        async with self.page.expect_response(lambda r: r.request.method == "PUT"
                                            and urlsplit(r.url).path == api.CONFIGS) as write:
            traffic.saving = True
            api.event("intent", target=SAVE, choice=traffic.choice)
            await save.click()
        traffic.saving = False
        reply = await write.value
        api.event("put-response", request=traffic.ids[reply.request], status=reply.status,
                  **api.body_fact(api.CONFIGS, await reply.body()))
        api.configs(api.authenticated("admin"))
        api.database()
        await traffic.finish_bodies()
        await self.view("after-save")

    async def tab_to_trigger(self):
        # The enclosing action has the same six-second deadline as other page actions.
        # Do not force focus, click a substitute or activate any intervening element.
        while True:
            await self.page.keyboard.press("Tab")
            if await self.trigger.evaluate("e => e === document.activeElement"):
                return

    async def type_search(self, text):
        if self.n not in (28, 214, 216):
            await self.search.fill(text)
            return
        await self.page.wait_for_function("""() => document.activeElement?.closest('[data-testid]')
            ?.dataset.testid === 'admin-department-picker-search'""")
        await self.page.keyboard.type(text)

    async def perform(self, step):
        page, api, cat = self.page, self.api, self.cat
        if step in ("hold", "deliver") or step.startswith("issue-"):
            await self.control(step)
        elif step == "trigger":
            node = self.trigger if await self.trigger.count() else self.area.locator(
                'input[data-testid="quota-reset-department-select"]:enabled, '
                '[data-testid="quota-reset-department-select"] input:enabled').first
            await node.click()
            await page.wait_for_load_state("networkidle")
        elif step in ("open", "tap", "tap-again"):
            await self.browse(self.trigger.click if step == "open" else self.trigger.tap)
        elif step == "tap-option":
            await self.choose(21, tap=True)
        elif step.startswith("next-") or step in ("tap-next", "retry"):
            await self.browse(self.next.tap if step == "tap-next" else self.next.click)
        elif step.startswith("find-"):
            await self.browse(lambda: self.type_search(terms(cat)[step[5:]]))
        elif step.startswith("choose-"):
            await self.choose(int(step[7:]))
        elif step == "offered":
            if await self.area.get_by_test_id(PICKER + "option-" + cat.target).count():
                await self.choose(999)
        elif step == "absent":
            await self.area.get_by_test_id(PICKER + "option-" + cat.target).wait_for(state="detached", timeout=1200)
        elif step == "approver":
            await self.area.get_by_test_id(APPROVER + "select").click()
            await self.area.locator('[data-testid^="quota-reset-approver-option-"]').first.wait_for()
        elif step in ("first", "representative"):
            choice = self.area.locator('[data-testid^="quota-reset-approver-option-"]').first if step == "first" else (
                self.area.get_by_test_id(APPROVER + "option-" + str(self.db["people"][0])))
            await choice.click()
        elif step == "focus":
            await self.tab_to_trigger()
        elif step.startswith("key-"):
            pressed = step[4:]
            if pressed == "Enter" and await self.trigger.evaluate("e => e === document.activeElement"):
                await self.browse(lambda: page.keyboard.press(pressed))
            elif self.n == 28 and pressed == "Enter":
                async with page.expect_response(lambda r: urlsplit(r.url).path == api.CANDIDATES) as selected:
                    await page.keyboard.press(pressed)
                await (await selected.value).finished()
                await self.t.finish_bodies()
            else:
                await page.keyboard.press(pressed)
        elif step.startswith("wait-"):
            await asyncio.sleep(int(step[5:])/1000)
        elif step in ("prefix", "term"):
            self.term_start = len(self.t.responses)
            await self.type_search(cat.deb[int(step == "term")])
        elif step == "pointer":
            box = await self.next.bounding_box()
            api.check(box and box["width"] and box["height"])
            x, y = (box[pos] + box[size]/2 for pos, size in (("x", "width"), ("y", "height")))
            api.event("pointer", x=x, y=y, box=box)
            await page.mouse.click(x, y)
        elif step.startswith("advance-"):
            await page.clock.run_for(int(step[8:]))
        elif step == "received":
            def matching(r):
                u = urlsplit(r.url)
                return u.path == api.OPTIONS and parse_qs(u.query).get("q") == [cat.deb[1]]
            reply = next((r for r in self.t.responses[self.term_start:] if matching(r)), None)
            if reply is None:
                reply = await page.wait_for_event("response", predicate=matching,
                                                  timeout=2500 if self.n in (3, 4) else 6000)
            await reply.finished()
            await self.t.finish_bodies()
        elif step == "permissions":
            await page.wait_for_load_state("networkidle")
            for path in api.denied_calls(cat, self.db["source"]):
                api.call(path, self.token)
        elif step == "cold":
            await page.get_by_test_id("admin-users-filter-grid").wait_for(state="attached")
            await self.view("cold-entry")
            await self.ui.wait_for(api, "cold-readback", page.wait_for_load_state("networkidle"))
            await self.t.finish_bodies()
            await self.view("cold-resolved")
        elif step == "leave":
            await self.leave()
        elif step == "switch":
            api.database("switch")
            self.switched = True
        elif step == "restore":
            self.switched = False
            api.database("restore")
        elif step == "restored":
            api.check(not self.switched and api.database() == self.db)
        elif step == "enter":
            await self.enter()
        elif step == "lookup":
            api.call(api.lookup(cat.label(3), selected=cat.target), self.token)
        elif step == "save":
            await self.commit()
        elif step == "reload":
            api.event("refresh", path=SETTINGS)
            await self.enter(reload=True)
            await self.view("after-refresh")
        elif step == "notifications":
            api.call(api.NOTIFY, self.token)
        else:
            api.check(step in ("inspect", "geometry"))

    async def leave(self):
        await self.t.record_controls()
        self.t.controls = None
        await self.t.finish_bodies()
        # Leave the real section without loading another service surface.
        await self.page.goto("about:blank", wait_until="domcontentloaded")

    async def run(self):
        api, page = self.api, self.page
        if self.n in (3, 4):
            now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
            await page.clock.install(time=now - datetime.timedelta(seconds=10))
            await page.clock.pause_at(now)
            api.event("clock", start=await page.evaluate("Date.now()"))
        path = navigation(self.cat, self.n)
        api.event("navigate", path=path)
        if self.n in (11, 24):
            await self.navigate(path)
        else:
            await self.enter()
        try:
            for i, step in enumerate(steps(self.p)):
                api.event("action", index=i, name=step, page_ms=await page.evaluate("Date.now()"))
                await asyncio.wait_for(self.perform(step), 2.5 if step == "received" and self.n in (3, 4) else 6)
                await self.t.record_controls()
                state = await self.ui.snapshot(page, api, step, emit=False, history=self.history)
                api.event("view", index=i, name=step, state=state,
                          tick=await page.evaluate("Date.now()") if self.n in (3, 4) else None)
                self.check_frame(state)
        finally:
            if self.switched:
                self.switched = False
                api.database("restore")
        api.event("location", path=urlsplit(page.url).path)
