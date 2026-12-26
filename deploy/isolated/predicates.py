"""Closed business predicates over already verified directory evidence.

The catalog depends only on the public action definition. Each reader runs
immediately on a verified projection or, during freeze, not at all. There is no
expression language, field path, optional reader, or acceptance flag on the wire.
"""
from delivery.common import canonical, require
from . import interaction as ui, scenarios


OPTION = ui.PICKER + "option-"
FIRST_OPTION = "first-option"
SEARCH = ui.PICKER + "search"
CHOICE = ui.APPROVER + "select"
CANDIDATE_RANKS = (3, 4, 3)
BOOLEAN = (True, False)
REQUIRED = (True,)


def one(items):
    return items[0] if len(items) == 1 else None


def same_reads(items):
    """Count separately, but never let a good reply hide a different query, channel or result."""
    if items and all(canonical(row) == canonical(items[0]) for row in items[1:]):
        return items[0]
    return None


def control(frame, name):
    if name == FIRST_OPTION:
        # Bind the first department in DOM order. Do not skip a disabled,
        # clipped or hidden row in favour of a later, better-looking one.
        name = next((k for k, _, _ in frame["options"] if k.startswith(OPTION)), None)
        if sum(k == name for k, _, _ in frame["options"]) != 1:
            return None
    return one([row for row in frame["controls"] if row[0] == name])


def enabled(frame, name):
    if name == CHOICE:
        # Visibility and enablement must come from the selected object.
        return frame["approver"] == [True, True]
    row = control(frame, name)
    return bool(row and row[1] and row[2])


def title(frame):
    node = control(frame, ui.TRIGGER)
    if not node:
        return "absent"
    titles = [value for value in node[7:9] if value]
    if not titles:
        return "untitled"
    if all(t == "matches-label" for t in titles):
        return "label"
    return "different:" + titles[0]


def focus(frame):
    if frame["focus"][3]:
        return "listbox"
    if frame["focus"][1]:
        return "next"
    name = frame["focus"][0]
    if name == SEARCH:
        return "search"
    if name == ui.TRIGGER:
        return "trigger"
    if (name or "").startswith(OPTION):
        return "option"
    if name == ui.PICKER+"pagination":
        return "pager"
    return "outside"


def options(frame, layer="visible"):
    result = []
    for (k, shown, text), (_, styled, visible, scroll, usable) in zip(frame["options"], frame["option_layout"]):
        require(shown is visible, "conflicting-department-visibility")
        if k.startswith(OPTION) and {"dom": True, "styled": styled, "visible": visible,
                                    "reachable": visible or scroll, "usable": usable}[layer]:
            result.append((k[len(OPTION):], text))
    return result


def department(rank, source="A"):
    if source == "B":
        return [f"D{rank}", f"altN{rank}", f"altP{rank}" if rank > 1 else f"altN{rank}"]
    return [f"D{rank}", f"P{rank}" if rank < 3 else f"N{3 if rank == 4 else rank}", f"P{rank}"]


def option_set(data, ranks, source="A"):
    return (type(data) is list and len(data) == 6 and data[0] == 200
            and data[4] == [department(i, source) for i in ranks])


def offered(frame, ranks, source="A"):
    # A single target has to be in view. A page is not a demand to fit
    # twenty buttons simultaneously inside the list's scrollport.
    shown = options(frame)
    items = options(frame, "reachable") if len(ranks) > 1 else shown
    expected = [(f"D{i}", [department(i, source)[2], f"D{i}"]) for i in ranks]
    return bool(shown or not ranks) and items == expected == options(frame, "styled")


def uncertain_options(frame):
    return any(slot is not None and frame["exposure"][slot] == "unproven"
               for slot, *_ in frame["option_layout"])


def member_roles(rank, source="A"):
    if source == "B":
        return ("other",)
    return {3: ("rep", "peer"), 4: ("second",), 101: ("rep",), 999: ("rep",)}.get(rank, ())


def membership(data, rank, source="A", generation=None):
    if type(data) is not list or len(data) != 3 or data[0] != 200:
        return False
    if rank == 5:
        return (not data[1] and len(data[2]) == 1 and data[2][0][0] == "member:missing"
                and (not generation or data[2][0][3] == [generation]))
    roles = member_roles(rank, source)
    if data[2] or len(data[1]) != len(roles):
        return False
    for (member, uid, representative, display, email), role in zip(data[1], roles):
        if (member != "member:"+role or uid != role or representative is not (role != "peer")
                or email != "email:"+role or display != ([generation] if generation else [])+["person:"+role]):
            return False
    return True


def page_ranks(page):
    return range(20*(page-1)+1, 20*page+1)


def browse_page(profile, index):
    page = 3 if profile["number"] == 23 else 2 if not index and profile["race"] == "page" else 1
    if page > 1:
        return page, page_ranks(page), 1000
    return page, [999 if index else 101], 1


def selected(reply, rank, source="A"):
    return bool(reply and reply[-2] == 200 and type(reply[-1]) is list and len(reply[-1]) == 6
                and reply[-1][5] == department(rank, source))


def page_reply(reply, page, ranks, total, source="A"):
    return bool(reply and reply[-2] == 200 and option_set(reply[-1], ranks, source)
                and canonical(reply[-1][1:4]) == canonical([page, 20, total]))


def matches_query(reply, page=1, term=None, echo=None):
    args = {"page": [str(page)], "page_size": ["20"]}
    if term:
        args["q"] = [term]
    if echo:
        args["selected_id"] = [echo]
    return bool(reply and reply[3] == args)


def candidates(reply, rank, source="A"):
    return bool(reply and reply[3] == {"source_id": [source], "department_external_id": [f"D{rank}"]})


def generation_tags(text):
    return {s for s in text if s.startswith("G") and s[1:].isdecimal()}


def markers(frame, *, include_hidden=False):
    # A dormant option is neither the selection nor a displayed generation.
    values = [frame["selected"], *frame["choices"], *[m[1] for m in frame["presented"] if m[3]]]
    if include_hidden:
        values.extend([frame["diagnostic"], *frame["candidates"]])
    else:
        values.extend(text for name, _, shown, text in frame["notices"] if name == "diagnostic" and shown)
    return sorted({s for row in values if row for s in generation_tags(row)})


def observed_any(values):
    """An inconclusive exposure cannot establish absence."""
    samples = list(values)
    return True if any(samples) else None if None in samples else False


def observed_all(samples):
    return False if False in samples else None if None in samples else True


def messages(frame, *names):
    found = [shown for _, _, shown, text in frame["notices"] if text and any(word in names for word in text)]
    error = control(frame, ui.PICKER+"error")
    if error and frame["error"] and any(word in names for word in frame["error"]):
        found.append(error[2])
    return observed_any(found)


def empty_hint(frame):
    hint = frame["empty"]
    if hint and hint[0] and hint[2] == ["no-departments"]:
        return hint[1]
    return False


def picker_error(frame):
    # A named error panel also counts when its message is unfamiliar.
    key = ui.PICKER+"error"
    found = [None if exposure == "unproven" else c[2]
             for c, exposure in zip(frame["controls"], frame["exposure"]) if c[0] == key]
    found.extend(shown for _, k, shown, _ in frame["notices"] if k == key)
    found.append(messages(frame, "load-error", "controlled-error"))
    return observed_any(found)


def members_displayed(frame, roles):
    rows = frame["choices"]
    return member_ids(frame, roles, 3) and len(rows) == len(roles) and all(
        "person:"+role in text and "email:"+role in text and ("representative" in text) == (role != "peer")
        for role, text in zip(roles, rows))


def member_ids(frame, roles, position=None):
    nodes = [m[0] for m in frame["members"] if position is None or m[position]]
    return nodes == [ui.APPROVER+"option-"+role for role in roles]


def option_roles(frame):
    rows = [frame["controls"][i] for i, styled, *_ in frame["option_layout"]
            if styled and frame["controls"][i][0].startswith(OPTION)]
    return all(
        c[6] == "option" and c[5] in ("true", "false") and
        c[8] and tokens and c[8] == tokens[0] for c, (_, tokens) in zip(rows, options(frame, "styled")))


def member_set(frame, position, roles, generation):
    """Classify one ordered set, never inferring an option from the response alone."""
    index = {"dom": None, "choices": 3, "available": 4, "enabled": 5, "hit": 6}[position]
    if index is not None and frame["inspection"] == "unknown":
        return "unproven"
    source = frame["members"] if index is None else frame["presented"]
    rows = [(m[0], m[1]) for m in source if index is None or (m[3] and m[index])]
    if not rows:
        return "empty"
    expected = [(ui.APPROVER+"option-"+role, [generation, "person:"+role, "email:"+role]
                 + ([] if role == "peer" else ["representative"])) for role in roles]
    if rows == expected:
        return "current"
    if len(rows) == 1 and rows[0] in expected:
        return roles[expected.index(rows[0])]
    return "other"


def candidate_errors(p, values, views):
    """Separate an observed transition from the possible owners of the same error text."""
    last = len(p["order"])
    rank = CANDIDATE_RANKS[last-1]
    sequence = [("pending", f"state/pending-{last-1}"), ("issue", views[f"issue-{last-1}"]),
                *((point, "state/"+point) for point in p["states"]),
                ("settled", "state/settled"), ("deliver", views["deliver"])]
    result = {}
    prior = None
    seen = conflict = unknown = False
    for point, key in sequence:
        frame = values[key]
        received = [r[1] for r in frame["received"]]
        failures = [g for g in received if p["variants"][g-1] == "error"]
        proved = all(values[f"generation/{g}"][3] == 503 and
                     membership(values[f"generation/{g}"][2], CANDIDATE_RANKS[g-1]) for g in failures)
        adjacent = frame["candidate_alert"]
        notices = frame["notices"]
        signals = [i for i, (_, _, shown, text) in enumerate(notices)
                   if shown is not False and text in (["candidates-error"], ["controlled-error"])]
        visible = messages(frame, "candidates-error", "controlled-error")
        if visible is False and (adjacent is None or notices[adjacent][2] is False):
            transition = "withdrawn" if seen else "absent"
            origin = "absent"
            # A disappearance across a stale release is observable. Do not
            # impose a separate lifetime on a notice with no stale delivery.
            conflict |= seen and received[-1] != last
            prior = None
        elif (visible is not True or not proved or signals != [adjacent]
              or frame["label"] != f"P{rank}"):
            # A page-wide string without a matching anchor, or a different
            # alert beside the field, does not identify a candidate failure.
            transition = origin = "unproven"
            unknown = True
        elif last not in failures:
            # The target has not failed. A failure here cannot belong to it,
            # even when the older request was for the very same department.
            transition, origin = "appeared", "conflict"
            conflict = True
        elif frame["approver"] != [True, False]:
            transition = origin = "unproven"
            unknown = True
        else:
            text = frame["content"]["candidate_alert"]
            transition = "appeared" if prior is None else "retained" if prior == text else "changed"
            # Multiple indistinguishable failures do not identify the writer.
            # A retained appearance is observable independently of that fact.
            origin = "current" if failures == [last] else "unproven"
            if transition != "retained" and received[-1] != last and origin == "unproven":
                unknown = True
            seen, prior = True, text
        result[point] = (transition, origin)
    return result, False if conflict else None if unknown else True


def browse_history(p, values, views, facts):
    """Evidence about observable effects, never an inference about an invisible JS write."""
    order = p["order"]
    pending = [values["state/pending-1"], values[views["issue-1"]], values["state/issued"]]
    arrivals = [values[f"state/release-{i}"] for i in order]
    tail = [values["state/settled"], values[views["deliver"]]]
    samples = pending + arrivals + tail
    require(all(f["held"] == [1, 2] and not f["received"] for f in pending)
            and all([r[1]-1 for r in f["received"]] == order[:pos+1] for pos, f in enumerate(arrivals))
            and all(not f["held"] and f["received"] == arrivals[-1]["received"] for f in tail),
            "wrong-directory-held-window")
    # Both bodies, their delivery order and the actual input are required.
    # No equality of two rendered views can establish the source of either.
    source = True
    for i in (0, 1):
        g = values[f"generation/{i+1}"]
        variant = p["variants"][i]
        source &= (g[:2] == [order.index(i)+1, variant]
                   and page_reply([200, g[2]], *browse_page(p, i))
                   and (g[2] == g[3] if variant == "real" else g[3] == 503))
    _, older, _ = browse_page(p, 0)
    _, current, _ = browse_page(p, 1)
    old = {token for i in older for token in department(i)}
    fresh = {token for i in current for token in department(i)}

    def contains(f, tokens):
        return any(key in tokens or tokens.intersection(text) for key, text in options(f, "styled"))

    def delayed(previous, frame, differences):
        # Only independently attributable completion of the current request
        # can explain a change after an older delivery. A change to the input,
        # an unexplained page number, or a new spinner is not that completion.
        return (source and offered(frame, current) and not offered(previous, current)
                and not frame["loading"] and not frame["empty"]
                and differences <= {"options", "pager", "disabled", "loading", "empty"}
                and ("pager" not in differences or frame["pager"] is None)
                and ("disabled" not in differences or frame["next"] is None))

    before = [entry[4] for entry in arrivals[order.index(0)]["trail"] if entry[5]]
    prior = before[-1] if before else (pending[-1] if order[0] == 0 else arrivals[0])
    condition = ("unproven" if not source or uncertain_options(prior) else "held" if order[0] == 0
                 else "presented" if offered(prior, current) else "awaiting-paint")
    # Only the old-first order contains an interval in which an obsolete
    # response has been sent but the current request is still withheld.
    waiting = prior["loading"] is True
    waiting_uncertain = prior["loading"] is None
    late = withdrawn = False
    seen = problem = lost = deferred = premature = False
    unknown = not source
    previous = None
    for pos, anchor in enumerate(samples):
        interval = [entry[3:] for entry in anchor["trail"]] + [([], anchor, False)]
        for removed, frame, before_cut in interval:
            # A batch drained before this release still belongs to the
            # preceding interval, even if the next sample has both replies.
            at = pos - int(before_cut)
            obsolete = at == 3 if order[0] == 0 else at >= 4
            delivered = any(row[1] == 2 for row in samples[at]["received"])
            shown = offered(frame, current)
            changed = bool(previous and facts["options"](frame) != facts["options"](previous))
            error = picker_error(frame)
            if (error or contains(frame, old)
                    or not delivered and contains(frame, fresh)
                    or p["race"] == "search" and frame["query"] == department(older[0])[1]):
                problem = True
            if error is None or empty_hint(frame) is None or frame["loading"] is None:
                unknown = True
            if uncertain_options(frame):
                unknown = True
            elif seen and not shown:
                lost = True
            if seen and any(k.startswith(OPTION) and k[len(OPTION):] in fresh for k in removed):
                # A removal and reinsertion within one callback is not a
                # measured repaint, but does preclude proving preservation.
                unknown = True
            if contains(frame, fresh) and (not delivered or
                    options(frame, "styled") != [(f"D{i}", [department(i)[2], f"D{i}"]) for i in current]):
                premature = True
            if obsolete:
                if not delivered:
                    waiting_uncertain |= frame["loading"] is None
                    if frame["loading"] is True:
                        late |= not waiting
                        waiting = True
                    elif frame["loading"] is False and waiting:
                        # The current response could not yet have ended this
                        # wait. A later restoration cannot erase this sample.
                        withdrawn = True
                differences = {name for name, read in facts.items() if read(frame) != read(previous)}
                if differences:
                    if delivered and not seen and changed and delayed(previous, frame, differences):
                        deferred = True
                    else:
                        unknown = True
            seen |= shown
            previous = frame
    wait_effect = ("unproven" if not source else "released" if order[0] == 1 else
                   "withdrawn" if withdrawn else "unproven" if waiting_uncertain or not waiting else
                   "late" if late else "retained")
    if wait_effect == "unproven" or not seen or facts["options"](pending[-1]) == facts["options"](tail[-1]):
        unknown = True
    effect = ("regressed" if lost or wait_effect == "withdrawn" else "conflict" if problem or premature
              else "unproven" if unknown else "deferred" if deferred else "preserved")
    unaffected = None if effect == "unproven" else effect in ("preserved", "deferred")
    return dict(condition=condition, effect=effect, waiting=wait_effect, unaffected=unaffected,
                visible=offered(tail[-1], current),
                applied=bool(source and seen and not lost and not premature
                             and facts["options"](pending[-1]) != facts["options"](tail[-1])))


class Catalog:
    def __init__(self, p, values):
        self.p, self.n = p, p["number"]
        self.v = values
        self.out = {}
        self.recordable = []

    def add(self, name, read, allowed=REQUIRED, *, recordable=False):
        require(name not in self.out, "duplicate-business-relation")
        if recordable:
            self.recordable.append(name)
        self.out[name] = list(allowed) if self.v is None else read()

    def browser(self, endpoint, phase=None, method="GET"):
        return [r for r in self.v["browser"] if r[2] == endpoint and r[1] == method
                and (phase is None or r[0] == phase)]

    def api(self, endpoint):
        return [r for r in self.v["api"] if r[0] == endpoint]

    def matrix(self):
        for i, page in enumerate((1, 6, 50)):
            self.add(f"page/{page}.ordered-paths",
                     lambda: page_reply(self.api("options")[i], page, page_ranks(page), 1000))
        for i, term in enumerate(("twin", "name", "external", "raw", "path"), 3):
            def reply():
                return self.api("options")[i]

            self.add(term+".selected", lambda: selected(reply(), 101))
            if term in ("raw", "path"):
                self.add(term+".results", lambda: self.filtered(reply()), ("empty", "target"))
            else:
                ranks = [3, 4] if term == "twin" else [999]
                self.add(term+".results", lambda: page_reply(reply(), 1, ranks, len(ranks)))

    @staticmethod
    def filtered(reply):
        if page_reply(reply, 1, [], 0):
            return "empty"
        if page_reply(reply, 1, [999], 1):
            return "target"
        return "other"

    def entry(self):
        def click():
            targets = [x[2] for x in self.v["inputs"] if x[1] == "click" and x[4]]
            if len(targets) != 1:
                return "ambiguous"
            return "legacy" if targets[0] == "quota-reset-department-select" else "picker"

        def request(*phases):
            page = [r for r in self.browser("options") if r[0] in phases]
            old = [r for r in self.browser("legacy") if r[0] in phases]
            if not page and not old:
                return "none"
            if same_reads(page) and not old and matches_query(page[0]) and page[0][5] == 200:
                return "paged"
            if same_reads(old) and not page and old[0][5] == 200 and old[0][3] in (
                    {"source_id": ["A"]}, {"source_id": ["A"], "q": [""]}):
                return "legacy"
            return "other"

        self.add("entry.attached", lambda: all(self.v[k]["section"] == 1 for k in
                                             ("view/0:wait-700", "view/1:trigger")))
        self.add("entry.clicked", click, ("picker", "legacy"))
        self.add("entry.before", lambda: request("initial", "0:wait-700"), ("none", "legacy", "paged"))
        self.add("entry.after", lambda: request("1:trigger"), ("none", "legacy", "paged"))
        self.add("entry.single", lambda: all(
            sum(r[0] in phases for r in self.browser(endpoint)) <= 1
            for endpoint in ("options", "legacy") for phases in (("initial", "0:wait-700"), ("1:trigger",))),
            recordable=True)
        self.add("entry.expanded", lambda: self.v["view/1:trigger"]["expanded"] == "true", BOOLEAN, recordable=True)
        self.add("entry.no-members", lambda: not self.browser("candidates"))
        self.add("entry.source", self.same_source)

    def same_source(self):
        # Both direct reads have already been matched to the two snapshots.
        # A repeated GET is not a directory preload. Compare every observed
        # reply with the actual source without inferring what the UI adopted.
        source = self.api("configs")[0][3][1]
        return observed_all([r[6][1] == source if r[5] == 200 and type(r[6]) is list and r[6][0] == 200
                             else None for r in self.browser("configs")])

    def cold(self):
        self.add("cold.lookup", lambda: bool(self.browser("options")) and all(
            matches_query(r, echo="D999") for r in self.browser("options")))
        self.add("cold.response", lambda: bool(self.browser("options")) and all(
            selected(r, 999) for r in self.browser("options")))
        self.add("cold.once", lambda: len(self.browser("options")) == 1, recordable=True)
        self.add("cold.no-input", lambda: not self.v["inputs"])
        self.add("cold.no-members", lambda: not self.browser("candidates"))
        self.add("no-legacy", lambda: not self.browser("legacy"))
        self.add("cold.resolved", lambda: self.v["state/cold-resolved"]["label"] == "P999")
        self.add("cold.stable", lambda: self.v["view/0:cold"]["label"] == "P999")

    def permission(self):
        for endpoint in ("options", "legacy", "candidates", "configs", "notifications"):
            self.add("deny/"+endpoint, lambda: self.api(endpoint)[0][2], (403,))
        self.add("deny.no-section", lambda: self.v["view/0:permissions"]["section"] == 0)
        self.add("deny.no-browser-data", lambda: not any(r[5] < 400 for r in self.v["browser"]))

    def debounce(self):
        def observed():
            return [r for r in self.browser("options") if r[0] != "0:open"]

        for index, step in enumerate(ui.steps(self.p)):
            if step != "inspect":
                continue
            # Times are relative to typing the second term, not to navigation.
            ms = sum(int(s[8:]) for s in ui.steps(self.p)[4:index] if s.startswith("advance-"))

            def sent():
                return [r for r in observed() if r[0] == "initial" or int(r[0].split(":")[0]) <= index]

            self.add(f"debounce/{ms}.clock", lambda: self.v["clock"][index][2]-self.v["clock"][3][1] == ms)
            self.add(f"debounce/{ms}.requests", lambda: len(sent()), (0, 1))
        self.add("debounce.term-only", lambda: matches_query(one(observed()), term="term"))
        self.add("debounce.received", lambda: page_reply(one(observed()), 1, range(990, 1000), 10))
        self.add("debounce.display", lambda: offered(self.v["view/"+str(len(ui.steps(self.p))-1)+":received"],
                                                   range(990, 1000)))

    def traffic(self):
        # Count only business reads induced by this program. Independent source
        # checks, static assets and unrelated page events are retained separately.
        steps = ui.steps(self.p)
        queries = sum(step.startswith(("next-", "find-")) or step in
                      ("open", "tap", "tap-again", "tap-next", "retry", "term") for step in steps)
        members = sum(step.startswith("choose-") or step in ("offered", "tap-option") for step in steps)
        if "variants" in self.p:
            queries += len(self.p["order"])
            if self.p["race"] == "candidate":
                members += len(self.p["order"])
        if self.n == 28:
            queries += 2
            members += 1
        regular = self.n not in (3, 4, 12, 210) and "variants" not in self.p
        if regular:
            # The count alone need not be a criterion. A request still has
            # to belong to this action and all its peers must agree.
            lookups = {f"{i}:{s}" for i, s in enumerate(steps) if s.startswith(("next-", "find-"))
                       or s in ("open", "tap", "tap-again", "tap-next", "retry")}
            choices = {f"{i}:{s}" for i, s in enumerate(steps)
                       if s.startswith("choose-") or s in ("offered", "tap-option")}
            if self.n == 28:
                lookups.update(("1:key-Enter", "3:key-Enter"))
                choices.add("8:key-Enter")
            if self.n in (213, 214, 215, 216):
                lookups.add("1:key-Enter")
            if self.n in (213, 215):
                lookups.add("4:key-Enter")
            if self.n in (214, 216):
                lookups.update(f"{i}:{s}" for i, s in enumerate(steps) if s in ("term", "received", "pointer"))

            def owned(endpoint, phases):
                calls = self.browser(endpoint)
                return all(r[0] in phases and r[4] == "browser" for r in calls) and all(
                    same_reads(self.browser(endpoint, phase)) for phase in {r[0] for r in calls})

            self.add("read-actions", lambda: owned("options", lookups) and owned("candidates", choices))
        if self.n in (213, 215):
            # Tab, Tab, Enter can advance the pager. The second Enter is a
            # distinct action from opening the picker.
            self.add("keyboard.pager", lambda: len(self.browser("options", "4:key-Enter")), (0, 1), recordable=True)
            self.add("keyboard.only", lambda: all(r[0] in ("1:key-Enter", "4:key-Enter")
                                                  for r in self.browser("options")))
        else:
            if self.n in (214, 216):
                queries += 1
            self.add("option-count", lambda: len(self.browser("options")) == queries, recordable=regular)
        if self.n in scenarios.SERIES:
            # Only the frozen holds own generations. An additional attempt cannot
            # stand in for one or establish a product failure by its count.
            self.add("candidate-count", lambda: sum(r[4] == "controlled" for r in self.browser("candidates")) == members)
            self.add("generation/%s.source-reads" % members,
                     lambda: len(self.browser("configs", f"{steps.index('deliver')}:deliver")),
                     range(ui.recheck_limit(self.p)+1), recordable=True)
        else:
            self.add("candidate-count", lambda: len(self.browser("candidates")) == members,
                     recordable=members > 0 and regular)

    def save(self):
        def correct(reply):
            return bool(reply and reply[-2:] == [200, [200, "A", self.v["replace_all"]]])

        self.add("save.target", lambda: self.v["replace_all"] == [["D3", "P3", "rep", True],
                                                                  ["D4", "P4", "second", False],
                                                                  ["D999", "P999", "rep", True]])
        self.add("save.put", lambda: correct(one(self.browser("configs", method="PUT"))))
        self.add("save.direct", lambda: correct(self.api("configs")[1]))
        self.add("save.stored", lambda: self.v["stored"] == self.v["replace_all"])
        self.add("save.refresh", lambda: correct(one(self.browser("configs", "6:reload"))))
        self.add("save.final", lambda: correct(self.api("configs")[-1]))
        for point in ("after-save", "after-refresh"):
            self.add(point+".target-row", lambda: any(
                "P999" in row and "D999" in row for row in self.v["state/"+point]["rows"]))

    def generation(self, i):
        p, g = self.p, i+1
        key = f"generation/{g}"
        variant = p["variants"][i]

        def item():
            return self.v[key]

        self.add(key+".arrival", lambda: item()[:2] == [p["order"].index(i)+1, variant])
        if p["race"] == "candidate":
            rank = CANDIDATE_RANKS[i]
            self.add(key+".upstream", lambda: membership(item()[2], rank))
            if variant != "error":
                self.add(key+".delivered", lambda: membership(item()[3], 5 if variant == "diagnostic" else rank,
                                                             generation=f"G{g}"))
        else:
            page, ranks, total = browse_page(p, i)
            self.add(key+".upstream", lambda: page_reply([200, item()[2]], page, ranks, total))
            if variant == "real":
                self.add(key+".delivered", lambda: item()[2] == item()[3])
        if variant == "error":
            self.add(key+".controlled-error", lambda: item()[3] == 503)

    def state(self, key, latest, released):
        def frame():
            return self.v[key]

        # The fixed state denominator belongs only to the candidate series.
        # Browse/retry still need every frame and delivery in the original.
        intermediate = self.n not in scenarios.SERIES or key.split("/")[1] not in self.p["states"]

        def check(name, reader, allowed=BOOLEAN):
            self.add(key+"."+name, lambda: reader(frame()), allowed, recordable=intermediate)

        if latest is None:
            check("quiet", lambda f: not markers(f, include_hidden=True)
                  and not f["diagnostic"] and not f["error"], REQUIRED)
            return
        if self.p["race"] == "candidate":
            rank = CANDIDATE_RANKS[latest]
            current = f"G{latest+1}"
            kind = self.p["variants"][latest] if latest in released else "pending"
            check("target", lambda f: f["label"] == f"P{rank}", REQUIRED)
            check("approver", lambda f: f["approver"] == [True, kind == "ok"], REQUIRED)
            check("no-selection", lambda f: not f["selected_member"]
                  and (not f["selected"] or f["selected"] == ["select-member"]), REQUIRED)
            check("error", lambda f: messages(f, "candidates-error", "controlled-error"))
            check("diagnostic", lambda f: observed_any(shown for name, _, shown, text in f["notices"]
                                                      if name == "diagnostic" and text and current in text))
            roles = ()
            subsets = ("empty",)
            if kind == "ok":
                roles = member_roles(rank)
                subsets += ("current",)
                if len(roles) > 1:
                    subsets += roles

            def members(position):
                return member_set(frame(), position, roles, current)

            def attributable(f):
                if f["inspection"] == "unknown":
                    return None
                # A dormant row may outlive a previously delivered generation,
                # but cannot bear the mark of a still-held or failed response.
                owners = {f"G{i+1}": {ui.APPROVER+"option-"+r for r in member_roles(CANDIDATE_RANKS[i])}
                          for i in released if self.p["variants"][i] == "ok"}
                for name, text, *_ in f["members"] + f["presented"]:
                    tags = generation_tags(text)
                    if len(tags) > 1 or any(name not in owners.get(g, ()) for g in tags):
                        return False
                # A covered or disabled displayed row is still a displayed row.
                return all(members(k) in subsets for k in ("choices", "available"))

            check("choices", attributable, REQUIRED)
            point = key.split("/")[1]
            self.add("dom/"+point+".choices", lambda: members("dom"),
                     ("current",) if roles else ("empty",), recordable=True)
            for subset in ("choices", "available", "enabled", "hit"):
                self.add("presentation/"+point+"."+subset, lambda: members(subset), subsets, recordable=True)
            self.add("presentation/"+point+".inspection", lambda: frame()["inspection"],
                     ("inactive", "done", "sampled"), recordable=True)
            self.add("presentation/"+point+".empty-hint", lambda: observed_any(
                shown for name, _, shown, text in frame()["notices"]
                if name == "following" and text == ["no-candidates"]),
                     BOOLEAN, recordable=True)

            def marker(f):
                if f["inspection"] == "unknown":
                    return "unproven"
                seen = markers(f)
                if not seen:
                    return "none"
                return "current" if seen == [current] else "stale:" + ",".join(seen)

            marker_domain = {"ok": ("current", "none"), "diagnostic": ("current",)}
            check("marker", marker, marker_domain.get(kind, ("none",)))
        else:
            check("error", lambda f: messages(f, "load-error", "controlled-error"))
            check("query", lambda f: f["query"] == ("N999" if latest else
                  "N101" if self.p["race"] == "search" else ""))
            check("target", lambda f: None if uncertain_options(f) else offered(f, [999]))
            check("stale", lambda f: any(d in ("D101", "D21") for d, _ in options(f, "styled")))
            check("next-disabled", lambda f: f["next"] is True)
            check("next-present", lambda f: f["next"] is not None)
            check("query-present", lambda f: f["query"] is not None)
            check("empty-hint", empty_hint)
            check("loading", lambda f: f["loading"])

    def race(self):
        order = self.p["order"]
        self.state("state/open", None, [])
        for i in range(len(order)):
            self.generation(i)
            self.state(f"state/pending-{i}", i, [])
        self.state("state/issued", len(order)-1, [])
        for pos, i in enumerate(order):
            self.state(f"state/release-{i}", len(order)-1, order[:pos+1])
        self.state("state/settled", len(order)-1, order)
        self.transitions(order)

    def transitions(self, order):
        """Use the witnessed arrival order, including a late response to an older request."""
        series = self.n in scenarios.SERIES
        if series:
            facts = dict(approver=lambda f: f["approver"], members=lambda f: f["content"]["members"],
                         visible=lambda f: f["content"]["visible"], available=lambda f: f["content"]["available"],
                         selection=lambda f: f["content"]["selected"], target=lambda f: f["content"]["label"],
                         diagnostic=lambda f: f["content"]["diagnostics"],
                         error=lambda f: messages(f, "candidates-error", "controlled-error"))
        else:
            facts = dict(loading=lambda f: f["loading"], empty=empty_hint, query=lambda f: f["content"]["query"],
                         options=lambda f: f["content"]["options"], pager=lambda f: f["content"]["pager"],
                         disabled=lambda f: f["next"],
                         error=lambda f: messages(f, "load-error", "controlled-error"))

        def compare(point, before, after):
            def same(name, read):
                pair = [read(self.v[k]) for k in (before, after)]
                if name in ("loading", "empty", "error") and None in pair:
                    return None
                return pair[0] == pair[1]

            def transition():
                pair = [self.v[k]["loading"] for k in (before, after)]
                return None if None in pair else "-".join("on" if v else "off" for v in pair)

            for name, read in facts.items():
                self.add(f"change/{point}.same-{name}", lambda: same(name, read),
                         BOOLEAN, recordable=True)
            if not series:
                self.add(f"change/{point}.loading", transition,
                    ("off-off", "off-on", "on-on", "on-off"), recordable=True)

        # Each issue owns its pending snapshot. Issued is the last snapshot
        # before the first release, then each release follows the previous one.
        points = ["state/open"]
        for i in range(len(order)):
            current = f"state/pending-{i}"
            compare(f"issue-{i}", points[-1], current)
            points.append(current)
        points.append("state/issued")
        for i in order:
            current = f"state/release-{i}"
            compare(f"release-{i}", points[-1], current)
            points.append(current)
        compare("settled", points[-1], "state/settled")
        points.append("state/settled")
        if self.n == 23:
            self.add("window/before-retry.error", lambda: observed_any(facts["error"](self.v[k]) for k in
                     ("state/release-0", "state/settled", "view/4:deliver")), BOOLEAN, recordable=True)
            compare("retry", "view/4:deliver", "view/5:retry")
            self.add("view/5:retry.loading", lambda: self.v["view/5:retry"]["loading"], BOOLEAN, recordable=True)
            self.add("view/5:retry.error", lambda: facts["error"](self.v["view/5:retry"]), BOOLEAN, recordable=True)
        # Include the action receipts between named states. This quantifies
        # only captured frames and never infers a continuous-time observation.
        actions = ui.steps(self.p)
        views = [f"view/{i}:{s}" for i, s in enumerate(actions)]
        all_frames = points + views
        points.extend(views[actions.index("hold"):])
        if self.v is not None:
            require(all(self.v[f"state/pending-{i}"]["held"] == list(range(1, i+2)) for i in range(len(order)))
                    and self.v["state/issued"]["held"] == list(range(1, len(order)+1))
                    and all(self.v[f"state/release-{i}"]["held"] == sorted(j+1 for j in order[pos+1:])
                            for pos, i in enumerate(order)) and not self.v["state/settled"]["held"],
                    "wrong-directory-held-window")
        if self.n in scenarios.BROWSE:
            self.browse_effects(order, facts, dict(zip(actions, views)))
        if series:
            self.error_effects(dict(zip(actions, views)))
        for name in (("error",) if series else ("loading", "error", "empty")):
            self.add("all-frames/"+name, lambda: observed_any(facts[name](self.v[k]) for k in all_frames),
                     BOOLEAN, recordable=True)
            self.add("window/"+name, lambda: observed_any(facts[name](self.v[k]) for k in points),
                     BOOLEAN, recordable=True)
            for i in range(len(order)):
                def samples():
                    captured = [facts[name](self.v[k]) for k in points if i+1 in self.v[k]["held"]]
                    require(captured, "missing-directory-held-frame")
                    return captured

                self.add(f"window/held-{i}."+name, lambda: observed_any(samples()), BOOLEAN, recordable=True)
                self.add(f"window/held-{i}.throughout-"+name, lambda: observed_all(samples()), BOOLEAN, recordable=True)

    def error_effects(self, views):
        if self.v is not None:
            effects, consistent = candidate_errors(self.p, self.v, views)
        self.add("window/candidate-error.consistent", lambda: consistent)
        for point in (*self.p["states"], "settled", "deliver"):
            self.add(f"error/{point}.effect", lambda: effects[point][0],
                     ("absent", "appeared", "retained", "changed"), recordable=True)
            self.add(f"error/{point}.origin", lambda: effects[point][1], ("absent", "current"), recordable=True)

    def browse_effects(self, order, facts, views):
        result = None if self.v is None else browse_history(self.p, self.v, views, facts)
        self.add("window/obsolete.condition", lambda: result["condition"],
                 ("held", "presented", "awaiting-paint"), recordable=True)
        self.add("window/obsolete.waiting", lambda: result["waiting"],
                 ("retained", "late", "released"), recordable=True)
        self.add("window/obsolete.effect", lambda: result["effect"], ("preserved", "deferred"), recordable=True)
        self.add("window/obsolete.unaffected", lambda: result["unaffected"])
        self.add("window/latest.visible", lambda: result["visible"])
        self.add("window/latest.applied", lambda: result["applied"], recordable=True)

    def browse(self, phase, step, index, source):
        n = self.n
        view = "view/"+phase
        page = int(step[5:]) if step.startswith("next-") else {"retry": 3, "tap-next": 2}.get(step, 1)
        term = {"find-name": "N999", "find-id": "D999", "find-twin": "N3", "find-raw": "raw999",
                "find-path": "P999"}.get(step)
        # Reopening a picker with a cached selection need not issue a separate lookup.
        echo = {(10, 3): 999, (10, 4): 999, (21, 2): 5, (22, 3): 3, (22, 4): 3}.get((n, index))
        if step == "tap-again":
            echo = 21
        ranks, total = (page_ranks(page), 1000) if source == "A" else ([1, 999], 2)
        if term:
            ranks = [3, 4] if term == "N3" else [999]
            total = len(ranks)

        def reply():
            return same_reads(self.browser("options", phase))

        self.add(view+".lookup", lambda: matches_query(reply(), page, term) or
                 (echo is not None and matches_query(reply(), page, term, f"D{echo}") and selected(reply(), echo)))
        self.add(view+".open", lambda: self.v[view]["expanded"] == "true", recordable=True)
        self.add(view+".empty-hint", lambda: empty_hint(self.v[view]), BOOLEAN, recordable=True)
        if term:
            self.add(view+".term", lambda: self.v[view]["query"] == term)
        if term in ("P999", "raw999"):
            self.add(view+".results", lambda: self.filtered(reply()), ("target", "empty"))
            self.add(view+".shown", lambda: offered(self.v[view], [] if self.filtered(reply()) == "empty" else [999]))
        else:
            self.add(view+".results", lambda: page_reply(reply(), page, ranks, total, source))
            self.add(view+".shown", lambda: offered(self.v[view], ranks, source))
        if echo:
            self.add(view+".retained", lambda: self.v[view]["label"] == f"P{echo}")
        if n in (5, 10, 23) or step in ("tap-next", "tap"):
            self.add(view+".pager", lambda: str(page) in (self.v[view]["pager"] or []), recordable=True)
        if step == "retry":
            self.add(view+".unheld", lambda: bool(reply() and reply()[4] == "browser"))
            self.add(view+".cleared", lambda: not self.v[view]["error"])

    def choose(self, phase, rank, source):
        view = "view/"+phase

        def reply():
            return same_reads(self.browser("candidates", phase))

        self.add(view+".department", lambda: candidates(reply(), rank, source))
        self.add(view+".members", lambda: bool(reply() and reply()[5] == 200 and membership(reply()[6], rank, source)))
        self.add(view+".label", lambda: self.v[view]["label"] == department(rank, source)[2])
        self.add(view+".closed", lambda: self.v[view]["expanded"] == "false", recordable=True)
        if rank == 5:
            self.add(view+".missing", lambda: bool(self.v[view]["diagnostic"]) and not enabled(self.v[view], CHOICE))
        elif rank in (3, 4, 101, 999):
            self.add(view+".enabled", lambda: self.v[view]["approver"] == [True, True])

    def layout(self, key, name):
        def box():
            return control(self.v[key], name)

        def measure(i):
            item = box()
            if item and i == 2 and self.v[key]["exposure"][self.v[key]["controls"].index(item)] == "unproven":
                return None
            return bool(item and item[i])

        for i, attr in ((1, "enabled"), (2, "visible"), (10, "inside-x"), (11, "inside-y"), (4, "hit")):
            self.add(key+"/"+name+"."+attr, lambda: measure(i), BOOLEAN, recordable=True)

    def auxiliary(self, key, step):
        def frame():
            return self.v[key]

        self.add(key+".title", lambda: title(frame()), ("label", "untitled", "absent"), recordable=True)
        self.add(key+".expanded", lambda: frame()["expanded"] == "true", BOOLEAN, recordable=True)
        if self.n not in (211, 212):
            self.add(key+".focus", lambda: focus(frame()),
                     ("next", "trigger", "search", "listbox", "option", "pager", "outside"), recordable=True)
        if step in ("tap", "tap-again", "tap-next", "key-Enter", "received"):
            self.add(key+".listbox", lambda: frame()["listbox"] == "listbox", BOOLEAN, recordable=True)
            self.add(key+".option-roles", lambda: option_roles(frame()), recordable=True)
            if self.n in (211, 212, 215):
                self.layout(key, FIRST_OPTION)
        if self.n in (211, 212, 215):
            self.add(key+".overflow", lambda: frame()["overflow"], BOOLEAN, recordable=True)
        if step in ("term", "pointer", "received"):
            self.add(key+".typed", lambda: frame()["query"] == "term", BOOLEAN, recordable=step != "received")
            self.add(key+".disabled", lambda: frame()["next"] is True, BOOLEAN, recordable=True)
        if step in ("tap", "key-Enter", "pointer", "term"):
            self.layout(key, "next")
        if step == "focus":
            self.add(key+".tab-target", lambda: focus(frame()) == "trigger")

    def steps(self):
        n = self.n
        source = "A"
        for index, step in enumerate(ui.steps(self.p)):
            phase = f"{index}:{step}"
            key = "view/"+phase

            def frame():
                return self.v[key]

            if step in ("switch", "restore"):
                source = "B" if step == "switch" else "A"
            if step in ("leave", "switch", "restore"):
                self.add(key+".left", lambda: not frame()["section"])
                continue
            self.add(key+".attached", lambda: frame()["section"] == 1, recordable=True)
            if n in scenarios.AUXILIARY or n == 28:
                self.auxiliary(key, step)
            if n == 27 and step == "geometry":
                self.add(key+".fits", lambda: not frame()["overflow"])
                for name in (ui.TRIGGER, ui.PICKER+"menu", SEARCH, FIRST_OPTION, ui.PICKER+"pagination", "next",
                             ui.SAVE):
                    self.layout(key, name)
            if step in ("open", "tap", "tap-again", "tap-next", "retry") or step.startswith(("next-", "find-")):
                self.browse(phase, step, index, source)
            elif step.startswith("choose-") or step in ("offered", "tap-option"):
                rank = int(step[7:]) if step.startswith("choose-") else 21 if step == "tap-option" else 999
                self.choose(phase, rank, source)
            elif step in ("term", "prefix"):
                self.add(key+".query", lambda: frame()["query"] == step)
            elif step == "lookup":
                self.add(key+".switched-echo", lambda: selected(self.api("options")[0 if source == "B" else 1],
                                                                999, source))
            elif step == "approver":
                roles = ["rep", "peer"] if n == 21 else ["rep"]
                self.add(key+".choices", lambda: members_displayed(frame(), roles))
                self.add(key+".available", lambda: member_ids(frame(), roles, 4), BOOLEAN, recordable=True)
                for attr, idx in (("row-enabled", 5), ("row-hit", 6)):
                    self.add(key+"."+attr, lambda: [m[0] for m in frame()["members"] if m[3] and m[idx]]
                             == [ui.APPROVER+"option-"+role for role in roles], BOOLEAN, recordable=True)
            elif step in ("first", "representative", "wait-400"):
                self.add(key+".selection", lambda: "person:rep" in (frame()["selected"] or []))
                self.add(key+".save-enabled", lambda: frame()["save"] is False)
            elif step == "absent":
                self.add(key+".other-page", lambda: all(d != "D999" for d, _ in options(frame(), "dom")))
            elif step == "key-Escape" and n == 10:
                self.add(key+".retained", lambda: frame()["label"] == "P999")
            elif step == "key-Enter" and index == 8 and n == 28:
                self.choose(phase, 4, source)
            elif step == "key-Enter" and (index == 1 or n == 28):
                self.browse(phase, step, index, source)
            elif step.startswith("key-") and n == 28 and index in (5, 6, 7):
                self.add(key+".active", lambda: frame()["active"] == OPTION+("D3" if index == 6 else "D4"))
            elif step == "pointer" and n == 4:
                self.add(key+".pending", lambda: frame()["next"] is True)
            elif step.startswith("wait-") and n == 29:
                self.add(key+".idle", lambda: not self.browser("options", phase) and
                         not self.browser("candidates", phase))

    def run(self):
        n = self.n
        self.add("principal", lambda: self.v["role"], ("user" if n == 24 else "admin",))
        self.add("database", lambda: [r[1] for r in self.v["database"]] ==
                 {12: ["A", "B", "A", "A", "A"], 210: ["A"]*3}.get(n, ["A", "A"])
                 and all(r[3] for r in self.v["database"] if n != 210))
        if n == 1:
            self.matrix()
            return self.out
        self.add("location", lambda: self.v["location"] == ("/admin/users" if n == 11 else "/settings"),
                 BOOLEAN if n == 24 else REQUIRED)
        if n == 2:
            self.entry()
        elif n == 11:
            self.cold()
        elif n == 24:
            self.permission()
        else:
            self.add("no-legacy", lambda: not self.browser("legacy"))
            self.traffic()
            self.steps()
            if "variants" in self.p:
                self.race()
            if n in (3, 4):
                self.debounce()
            if n == 210:
                self.save()
        return self.out


def relations(params, values=None):
    return Catalog(params, values).run()


def domains(params):
    catalog = Catalog(params, None)
    checks = catalog.run()
    # At least one containment relation for geometry and one actual focus
    # observation after navigating to the trigger must still be judged.
    groups = []
    if params["number"] in scenarios.SERIES:
        # Geometry alone cannot stand in for the offered set. When the raw
        # DOM is evidence only, still require a comparison of displayed rows.
        # Picker enablement and identity remain mandatory at every sample.
        for point in params["states"]:
            groups.append(["dom/"+point+".choices", "presentation/"+point+".choices"])
    if params["number"] in scenarios.BROWSE:
        # The two observation points follow completion order, not generation number.
        first, last = params["order"]
        for index in (first, last):
            prefixes = (f"state/release-{index}.", f"change/release-{index}.")
            if index == last:
                prefixes += ("state/settled.",)
            groups.append(sorted(k for k in checks if k.startswith(prefixes) or k == "window/latest.applied"))
    if params["number"] == 23:
        groups.append(["state/release-0.error", "state/settled.error", "window/before-retry.error"])
    if params["number"] == 27:
        groups.append(sorted(k for k in checks if k.endswith((".inside-x", ".inside-y"))))
    if params["number"] in (28, 213, 214, 215, 216):
        groups.append(sorted(k for k in checks if k.endswith(".focus") and not k.startswith("view/0:")))
    return dict(checks=checks, recordable=sorted(catalog.recordable), coverage=groups)
