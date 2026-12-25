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


def options(frame):
    return [(k[len(OPTION):], text) for k, shown, text in frame["options"] if shown and k.startswith(OPTION)]


def department(rank, source="A"):
    if source == "B":
        return [f"D{rank}", f"altN{rank}", f"altP{rank}" if rank > 1 else f"altN{rank}"]
    return [f"D{rank}", f"P{rank}" if rank < 3 else f"N{3 if rank == 4 else rank}", f"P{rank}"]


def option_set(data, ranks, source="A"):
    return (type(data) is list and len(data) == 6 and data[0] == 200
            and data[4] == [department(i, source) for i in ranks])


def offered(frame, ranks, source="A"):
    # A path and its own external id must be on the same visible option.
    shown = options(frame)
    return [d for d, _ in shown] == [f"D{i}" for i in ranks] and all(
        tokens == [department(i, source)[2], d] for i, (d, tokens) in zip(ranks, shown))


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
    values = [frame["selected"], *frame["choices"]]
    if include_hidden:
        values.extend([frame["diagnostic"], *frame["candidates"]])
    else:
        values.extend(text for name, _, shown, text in frame["notices"] if name == "diagnostic" and shown)
    return sorted({s for row in values if row for s in generation_tags(row)})


def messages(frame, *names):
    values = [t for _, _, shown, t in frame["notices"] if shown]
    error = control(frame, ui.PICKER+"error")
    if error and error[2]:
        values.append(frame["error"])
    return any(word in names for tokens in values if tokens for word in tokens)


def picker_error(frame):
    # The picker also exposes a named error panel. An unfamiliar message
    # inside that panel must not make an observed error disappear.
    key = ui.PICKER+"error"
    return (any(c[0] == key and c[2] for c in frame["controls"])
            or any(k == key and shown for _, k, shown, _ in frame["notices"])
            or messages(frame, "load-error", "controlled-error"))


def members_displayed(frame, roles):
    rows = frame["choices"]
    return member_ids(frame, roles, 3) and len(rows) == len(roles) and all(
        "person:"+role in text and "email:"+role in text and ("representative" in text) == (role != "peer")
        for role, text in zip(roles, rows))


def member_ids(frame, roles, position=None):
    nodes = [m[0] for m in frame["members"] if position is None or m[position]]
    return nodes == [ui.APPROVER+"option-"+role for role in roles]


def option_roles(frame):
    rows = [c for c in frame["controls"] if c[0].startswith(OPTION) and c[2]]
    return len(rows) == len(options(frame)) and all(
        c[6] == "option" and c[5] in ("true", "false") and
        c[8] and tokens and c[8] == tokens[0] for c, (_, tokens) in zip(rows, options(frame)))


def member_set(frame, position, roles, generation):
    """Classify one ordered set, never inferring an option from the response alone."""
    index = {"dom": None, "choices": 3, "available": 4}[position]
    rows = [(m[0], m[1]) for m in frame["members"] if index is None or m[index]]
    if not rows:
        return "empty"
    expected = [(ui.APPROVER+"option-"+role, [generation, "person:"+role, "email:"+role]
                 + ([] if role == "peer" else ["representative"])) for role in roles]
    if rows == expected:
        return "current"
    if len(rows) == 1 and rows[0] in expected:
        return roles[expected.index(rows[0])]
    return "other"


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

    def cold(self):
        self.add("cold.lookup", lambda: bool(self.browser("options")) and all(
            matches_query(r, echo="D999") for r in self.browser("options")))
        self.add("cold.response", lambda: bool(self.browser("options")) and all(
            selected(r, 999) for r in self.browser("options")))
        self.add("cold.once", lambda: len(self.browser("options")) == 1, recordable=True)
        self.add("cold.no-input", lambda: not self.v["inputs"])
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
            check("no-selection", lambda f: not f["selected"] or f["selected"] == ["select-member"], REQUIRED)
            check("error", lambda f: messages(f, "candidates-error", "controlled-error"))
            check("diagnostic", lambda f: bool(f["diagnostic"] and current in f["diagnostic"] and any(
                name == "diagnostic" and shown for name, _, shown, _ in f["notices"])))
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
                # A dormant row may outlive a previously delivered generation,
                # but cannot bear the mark of a still-held or failed response.
                owners = {f"G{i+1}": {ui.APPROVER+"option-"+r for r in member_roles(CANDIDATE_RANKS[i])}
                          for i in released if self.p["variants"][i] == "ok"}
                for name, text, *_ in f["members"]:
                    tags = generation_tags(text)
                    if len(tags) > 1 or any(name not in owners.get(g, ()) for g in tags):
                        return False
                # A covered or disabled displayed row is still a displayed row.
                return all(members(k) in subsets for k in ("choices", "available"))

            check("choices", attributable, REQUIRED)
            point = key.split("/")[1]
            self.add("dom/"+point+".choices", lambda: members("dom"),
                     ("current",) if roles else ("empty",), recordable=True)
            for subset in ("choices", "available"):
                self.add("presentation/"+point+"."+subset, lambda: members(subset), subsets, recordable=True)

            def marker(f):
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
            check("target", lambda f: offered(f, [999]))
            check("stale", lambda f: any(d in ("D101", "D21") for d, _ in options(f)))
            check("next-disabled", lambda f: f["next"] is True)
            check("next-present", lambda f: f["next"] is not None)
            check("query-present", lambda f: f["query"] is not None)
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
            facts = dict(loading=lambda f: f["loading"], query=lambda f: f["content"]["query"],
                         options=lambda f: f["content"]["options"], pager=lambda f: f["content"]["pager"],
                         disabled=lambda f: f["next"],
                         error=lambda f: messages(f, "load-error", "controlled-error"))

        def compare(point, before, after):
            for name, read in facts.items():
                self.add(f"change/{point}.same-{name}", lambda: read(self.v[before]) == read(self.v[after]),
                         BOOLEAN, recordable=True)
            if not series:
                self.add(f"change/{point}.loading", lambda: "-".join(
                    "on" if self.v[key]["loading"] else "off" for key in (before, after)),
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
            self.add("window/before-retry.error", lambda: any(facts["error"](self.v[k]) for k in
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
        for name in (("error",) if series else ("loading", "error")):
            self.add("all-frames/"+name, lambda: any(facts[name](self.v[k]) for k in all_frames),
                     BOOLEAN, recordable=True)
            self.add("window/"+name, lambda: any(facts[name](self.v[k]) for k in points),
                     BOOLEAN, recordable=True)
            for i in range(len(order)):
                def samples():
                    captured = [facts[name](self.v[k]) for k in points if i+1 in self.v[k]["held"]]
                    require(captured, "missing-directory-held-frame")
                    return captured

                self.add(f"window/held-{i}."+name, lambda: any(samples()), BOOLEAN, recordable=True)
                self.add(f"window/held-{i}.throughout-"+name, lambda: all(samples()), BOOLEAN, recordable=True)

    def browse_effects(self, order, facts, views):
        """Compare the two response lifetimes without prescribing a particular render tick."""
        if self.v is not None:
            pending = [self.v["state/pending-1"], self.v[views["issue-1"]], self.v["state/issued"]]
            arrivals = [self.v[f"state/release-{i}"] for i in order]
            tail = [self.v["state/settled"], self.v[views["deliver"]]]
            require(all(f["held"] == [1, 2] for f in pending) and not tail[-1]["held"],
                    "wrong-directory-held-window")
            samples = pending + arrivals + tail
            # A later current delivery can legitimately replace an older view.
            # If the obsolete response arrived last, include both final reads.
            stale = [pending[-1], arrivals[0]] if order[0] == 0 else arrivals + tail
            _, older, _ = browse_page(self.p, 0)
            _, current, _ = browse_page(self.p, 1)

        def contains(frame, ranks):
            # A lone stale id or label mixed into an otherwise fresh page
            # also matters. Do not look only for an exact, entire old page.
            tokens = {token for i in ranks for token in department(i)}
            return any(key in tokens or tokens.intersection(text) for key, text in options(frame))

        def unaffected():
            return (all(read(f) == read(stale[0]) for f in stale[1:] for read in facts.values())
                    and all(not picker_error(f) and not contains(f, older)
                            and not (2 in f["held"] and contains(f, current))
                            and (self.p["race"] != "search" or f["query"] != department(older[0])[1])
                            for f in samples))

        def applied():
            # No early, transient or withdrawn attribution to the current
            # delivery. Check every witnessed sample, not just the last view.
            seen = False
            for frame in samples:
                shown = offered(frame, current)
                if (shown and 2 in frame["held"]) or (not shown and (seen or contains(frame, current))):
                    return False
                seen = shown
            return seen and facts["options"](pending[-1]) != facts["options"](tail[-1])

        self.add("window/obsolete.unaffected", unaffected)
        self.add("window/latest.visible", lambda: offered(tail[-1], current))
        self.add("window/latest.applied", applied, recordable=True)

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

        for i, attr in ((1, "enabled"), (2, "visible"), (10, "inside-x"), (11, "inside-y"), (4, "hit")):
            self.add(key+"/"+name+"."+attr, lambda: bool(box() and box()[i]), BOOLEAN, recordable=True)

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
            elif step in ("first", "representative", "wait-400"):
                self.add(key+".selection", lambda: "person:rep" in (frame()["selected"] or []))
                self.add(key+".save-enabled", lambda: frame()["save"] is False)
            elif step == "absent":
                self.add(key+".other-page", lambda: all(d != "D999" for d, _ in options(frame())))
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
