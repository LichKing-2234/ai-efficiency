"""Consume the host's confined launch, access, native-operation and controller observations.

The custodian never impersonates a session to issue an Orca request. Its independent records
cannot originate at the executing client. A path or a set of Unix mode bits proves no separation.
"""
import time
from pathlib import Path
from types import SimpleNamespace

from delivery import orca
from delivery.assurance import git
from delivery.common import MAX_AGE, canonical, digest, fields, fingerprint, require, sha256
from delivery.flow import directory, frame, raw_file, wire
from delivery.native_process import program
from delivery.private_order import natural, put
from . import continuity, custody, goal_link, keeper, policy, product, site_custody, site_link
from .sources import POLICY, fact


def inspection_window(rows, key, subject):
    """Project only the current, independently retained intent for this exact survey."""
    last = next(reversed(rows), "")
    if not last.startswith("intent-inspect-"):
        return None  # Re-reading an existing original needs no fresh action.
    action = custody.inspection_attempt(rows, key, subject)
    require(last == "intent-" + action, "unknown-intake-effect")
    return natural(rows[last]["inputs"]["next_at"])


def _custody_window(until, expires, through, caller, receiver):
    # The exact wire limit also governs the encoded success reply. The
    # coordinator knows the grant and both launches, so a later claim conflicts.
    require(natural(until) <= min(natural(expires), natural(through) * 1000,
                                  natural(caller) * 1000, natural(receiver) * 1000), site_link.CHANGED)
    return until


class Monitor:
    def __init__(self, ports, facts, home, vault):
        self.ports, self.facts, self.home, self.vault = ports, facts, home, vault
        self.first_opening = None
        self.read_attempted = False

    def enrolled(self, key):
        saved = keeper.registry(self.vault, key, contents=True)
        anchor = saved["rows"]["open"]["anchor"]
        require(anchor["origin"]["key"] == key and anchor["keys"] == self.ports.keys
                and anchor["permit"]["location"] == directory(self.home), "changed-registration")
        return saved, anchor["permit"]

    def history(self, permit):
        self.first_opening = None
        self.history_evidence = None
        self.ports.current(permit["origin"])
        comm = getattr(self.ports, "commission", None)
        cert = continuity.window(self.facts, self.ports.scope, self.ports.subjects["monitor"],
                                 self.home, self.vault, permit=permit)
        summary = continuity.inspect(self.home, self.vault, cert,
                                     exchange=comm.paths["exchange"] if comm else None)
        if comm:
            require(summary["enrollment"] and "enrollment" not in summary["pending"],
                    "unconfirmed-policy-enrollment")
        self.history_evidence = summary["evidence"]
        return summary

    def check_window(self, permit):
        cert = continuity.window(self.facts, self.ports.scope, self.ports.subjects["monitor"],
                                 self.home, self.vault, permit=permit)
        require(fingerprint(cert) == getattr(self, "history_evidence", None), continuity.UNKNOWN)

    def native(self, permit, *, current=False):
        row = fields(fact(self.facts, "native", "missing-native-binding" if current else "unknown-intake-effect"),
                     "scope coordinator at binding", "workers operations")
        require(row["scope"] == self.ports.scope and row["coordinator"] == permit["coordinator"]
                and permit["issued_at"] <= natural(row["at"]) <= int(time.time()) < permit["through"],
                "wrong-orca-run")
        if current:
            require(int(time.time()) <= row["at"] + MAX_AGE, "stale-host-evidence")
        return row

    def read_workspaces(self, permit, workers):
        """Read back only the five archived native placements. Never list or switch sessions."""
        key = permit["origin"]["key"]
        saved, original = self.enrolled(key)
        require(permit == original, "changed-registration")
        rows = saved["rows"]
        store = self.home / ("checkout-" + key[7:]) / "store"
        require(rows["receipt-register"] == dict(store=str(store)), "wrong-orca-repository")
        directory(store)
        config = dict(binaries=permit["binaries"], workers=workers)
        ctx = SimpleNamespace(config=config, root=self.home)
        program(ctx, "git")
        repo = orca.call(ctx, "show", "--repo", "path:" + str(store), group="repo", full=False)["repo"]
        require(repo["path"] == str(store), "wrong-orca-repository")
        for role, spec in fields(workers, " ".join(policy.ROLES)).items():
            receipt = rows["receipt-slot-" + role]
            require(receipt == dict(worktree=spec["worktree"], instance=spec["instance"])
                    and spec["worktree"].startswith(repo["id"] + "::/"), "wrong-orca-placement")
        common = git(store, "rev-parse", "--path-format=absolute", "--git-common-dir")
        actual = {}
        for role in policy.ROLES:
            identity = workers[role]["worktree"]
            row = orca.call(ctx, "show", "--worktree", "id:" + identity, group="worktree", full=False)["worktree"]
            path = Path(identity.split("::", 1)[1])
            require(row["id"] == identity and row["environment"]["id"] == row["hostId"] == "local"
                    and row["isMainWorktree"] is row["isArchived"] is False
                    and row["path"] == str(path) and path.resolve(strict=True) == path and path != store
                    and git(path, "rev-parse", "--path-format=absolute", "--git-common-dir") == common,
                    "wrong-orca-placement")
            actual[role] = {k: row[k] for k in ("id", "instanceId", "hostId", "isMainWorktree", "isArchived")}
        return actual

    def placements(self, permit, workers):
        """Only actual placement identities are corroborated here. Model admission occurs later."""
        commission = getattr(self.ports, "commission", None)
        if commission is not None:
            commission.recheck()
            captured = dict(binding=commission.binding)
        else:
            captured = self.native(permit, current=True)
        bound = policy.binding(captured["binding"])
        source = captured["workers"] if "workers" in captured else self.read_workspaces(permit, workers)
        actual = fields(source, " ".join(policy.ROLES))
        instances, paths = set(), set()
        for role, spec in fields(workers, " ".join(policy.ROLES)).items():
            row = fields(actual[role], "id instanceId hostId isMainWorktree isArchived")
            require(row["id"] == spec["worktree"] and row["instanceId"] == spec["instance"]
                    and row["hostId"] == "local" and row["isMainWorktree"] is row["isArchived"] is False
                    and row["id"] not in paths and row["instanceId"] not in instances, "wrong-orca-placement")
            instances.add(row["instanceId"])
            paths.add(row["id"])
        return bound

    def guard(self, query, permit, caller):
        fields(query, "key permit pid workers")
        require(query["key"] == permit["origin"]["key"] and query["permit"] == fingerprint(permit)
                and natural(query["pid"]) == caller["pid"] and caller["role"] == "coordinator"
                and caller["session"] == permit["coordinator"] and caller["dispatch"] is None,
                "not-exclusive-coordinator")
        if query["workers"] is not None:
            self.placements(permit, query["workers"])
        commission = getattr(self.ports, "commission", None)
        if commission is not None:
            return commission.guard(query)
        record = fields(fact(self.facts, "access", "host-confinement-unproven"),
                        "scope launch at through mechanism observed checks")
        require(record["scope"] == self.ports.scope and record["launch"] == caller["launch"]
                and record["mechanism"] == "host-enforced-capabilities", "host-confinement-unproven")
        observed = {}
        for observation in record["observed"]:
            fields(observation, "control result event")
            name = observation["control"]
            require(observation["result"] == "enforced" and name not in observed, "host-confinement-unproven")
            observed[name] = digest(observation["event"])
        scope, profiles = fingerprint(query), {}
        for probe in record["checks"]:
            fields(probe, "role principal domain capability outcome kernel_event")
            role, cap = probe["role"], probe["capability"]
            principal, domain = digest(probe["principal"]), digest(probe["domain"])
            profile = profiles.setdefault(role, dict(principal=principal, domain=domain, checks={}))
            require(profile["principal"] == principal and profile["domain"] == domain
                    and cap not in profile["checks"], "unsafe-effective-capability")
            profile["checks"][cap] = dict(scope=fingerprint([scope, role, principal, domain, cap]),
                                          outcome=probe["outcome"], kernel_event=digest(probe["kernel_event"]))
        require(profiles.keys() == policy.RIGHTS.keys()
                and profiles["coordinator"]["principal"] == caller["subject"]
                and profiles["custodian"]["principal"] == self.ports.subjects["monitor"],
                "host-confinement-unproven")
        executors = {profiles[k]["principal"] for k in (*policy.ROLES, "coordinator", "controller", "executor")}
        require(executors.isdisjoint(self.ports.subjects[k] for k in ("origin", POLICY, "inspector", "monitor")),
                "shared-host-domain")
        proof = dict(scope=scope, at=record["at"], through=record["through"], mechanism=record["mechanism"],
                     coordinator=caller["session"], dispatch=caller["dispatch"], exclusive="binding-lock" in observed,
                     observed=observed, profiles=profiles)
        return policy.verify_guard(permit, query, proof)

    def order(self, key, saved):
        root = custody.order_root(self.home)
        rows = saved["rows"]
        require(directory(root) == rows["open"]["anchor"]["order"], "changed-registration")
        raw = raw_file(root / "flow.json")
        require(sha256(raw) == rows["order"]["inputs"]["flow.json"], "changed-intake-input")
        return root, frame(raw)

    def opening(self, query):
        """Read back a completed bootstrap before the driver lock. Never reacquire the order lock."""
        self.first_opening = None
        fields(query, "key link")
        key = digest(query["key"])
        saved, permit = self.enrolled(key)
        rows = saved["rows"]
        require(permit.get("goal") == digest(query["link"]) and "launch" in rows and "closed" not in rows
                and "stopped" not in rows and int(time.time()) < permit["through"], "unconfirmed-controller-launch")
        auth = keeper.authorization(self.ports, self.vault, key)
        root, _ = self.order(key, saved)
        launch = rows["launch"]
        binding = dict(order=auth["order"], grant=auth["grant"], repo=launch["repo"], location=directory(root))
        require(launch["anchor"] == auth["order"] and launch["grant"] == auth["grant"]
                and frame(raw_file(root / "initializing.json")) == binding
                and raw_file(root / "opened") == auth["order"].encode(), "unconfirmed-controller-launch")
        snapshot = self.controller(key, saved, "checkpoint")
        chains = {}
        current = custody.read_snapshot(SimpleNamespace(root=root, get=rows.__getitem__), retain=False, chains=chains)
        check_prefixes(rows, current, chains)
        ready = root / "ready.json"
        raw = raw_file(ready)
        locations = dict(native=directory(root / "native"), jobs=directory(root / "native/jobs"),
                         state=directory(root / "state"))
        for path in ("native/driver", "native/authority", "native/executor", "state/flow", "state/stops"):
            locations[Path(path).name] = current["journals"][path]["first"]
        require(snapshot["snapshot"] == fingerprint(current) and frame(raw) == locations
                and current["originals"]["ready.json"] == sha256(raw), "unanchored-controller-history")
        if not self.read_attempted and next(reversed(rows)) == "launch":
            # Remember the authenticated grant's end now. Learning it by
            # reopening the registry after the first-read cutoff is too late.
            signed = rows["receipt-grant"]["grant"]
            require(sha256(wire(signed)) == auth["grant"], site_link.CHANGED)
            self.first_opening = (key, saved["head"], auth["order"], auth["grant"], sha256(raw),
                                  natural(signed["expires_at"]) * 1000)
        return dict(order=auth["order"], ready=sha256(raw), opened_at=ready.lstat().st_mtime_ns // 1_000_000)

    def read_association(self, query, permit, caller):
        """Use the original history check. Never retake the intake or controller locks."""
        opening, self.first_opening = self.first_opening, None
        self.read_attempted = True
        fields(query, "key kind until")
        comm = getattr(self.ports, "commission", None)
        require(opening and comm and comm.action == "accept" and query["kind"] == "association"
                and caller == comm.members["coordinator"] and permit and canonical(permit["origin"]) == canonical(comm.proof)
                and permit.get("goal") == digest(comm.policy["goal"])
                and caller["session"] == permit["coordinator"], site_link.PENDING)
        key, head, order, grant, ready, expires = opening
        require(key == comm.key == query["key"], site_link.CHANGED)
        until = _custody_window(query["until"], expires, permit["through"], caller["through"],
                                comm.members["monitor"]["through"])
        with goal_link.association_reads(until):
            comm.recheck()
            goal_link.check_read()
            self.check_window(permit)
            goal_link.check_read()
            saved, original = self.enrolled(key)
            require(canonical(permit) == canonical(original) and saved["head"] == head
                    and saved["requester"] == dict(pid=caller["pid"], launch=caller["launch"])
                    and sha256(wire(saved["rows"]["receipt-grant"]["grant"])) == grant, site_link.CHANGED)
            goal_link.check_read()
            result = site_link.association(monitor=self, key=key, order=order, grant=grant)
            goal_link.check_read()
            require(sha256(raw_file(custody.order_root(self.home) / "ready.json")) == ready
                    and keeper.registry(self.vault, key)["head"] == head, site_link.CHANGED)
            comm.recheck()
            self.check_window(permit)
            return dict(grant=grant, association=result)

    def field(self, key, saved, permit):
        """Independently derive the complete ten-input anchor set, never echo caller bytes."""
        rows = saved["rows"]
        opening = rows["open"]
        layout = fields(rows["layout"], "app binding workers budget")
        bound, workers = layout["binding"], layout["workers"]
        require(bound == self.placements(permit, workers) == (permit["binding"] or rows["receipt-run"])
                and layout["app"] == workers["implementation"]["worktree"].split("::", 1)[1]
                and rows["receipt-detach"] == dict(seed=rows["seed"]["oid"], slot=rows["receipt-slot-implementation"])
                and directory(custody.order_root(self.home)) == opening["anchor"]["order"],
                "unconfirmed-policy-reservation")
        self.ports.current(permit["origin"])
        site = product.recipe(self.ports.root, permit["pin"]["source"])
        plan = product.plan(site, permit, opening["registration"], rows["seed"]["oid"], bound, workers,
                            layout["budget"], self.ports.keys[POLICY])
        return dict(references={**site.references, "plan.json": sha256(plan)})

    def preparation(self, key, saved, permit):
        self.check_window(permit)
        rows = saved["rows"]
        require(list(rows)[-1] == "intent-grant" and "accept" in rows and "prepared" in rows,
                "unconfirmed-policy-reservation")
        base, cabinet = self.home / ("checkout-" + key[7:]), self.home / "custody" / key[7:]
        root, order = self.order(key, saved)
        require(directory(cabinet) == rows["open"]["anchor"]["custody"]
                and directory(base) == rows["open"]["anchor"]["store"], "changed-registration")
        c = order["control"]
        workers = c["workers"]
        bound = self.placements(permit, workers)
        require(bound == dict(id=c["run"], consumer_generation=c["generation"])
                and bound == (permit["binding"] or rows["receipt-run"]), "wrong-orca-run")
        claim = raw_file(self.vault / key[7:] / "claim")
        require(raw_file(cabinet / "claim") == claim, "changed-registration")
        # The last archived coordinator request came over the authenticated socket.
        source = fields(saved["requester"], "pid launch")
        requester = self.ports.identity(source["pid"], "coordinator")
        require(requester["launch"] == source["launch"], "unconfirmed-policy-reservation")
        query = dict(key=key, permit=fingerprint(permit), pid=requester["pid"], workers=workers)
        return dict(claim=sha256(claim), order=directory(root), checkout=directory(base), binding=bound,
                    workers=workers, pid=requester["pid"], guard=self.guard(query, permit, requester),
                    phase="reserved-for-issue", head=saved["head"],
                    site=site_custody.evidence(self.ports, self.vault, saved))

    def original(self, query, saved, permit):
        """No retry. Look up a single independently retained original for this exact pending intent."""
        operation = digest(query["operation"])
        rows = saved["rows"]
        matches = [v for k, v in rows.items() if k.startswith("intent-") and fingerprint(v) == operation]
        require(len(matches) == 1 and "receipt-" + matches[0]["action"] not in rows, "unknown-intake-effect")
        intent = matches[0]
        if intent["action"] == "grant":
            return self.ports.ask("original-grant", query)
        observed = [r for r in self.native(permit).get("operations", [])
                    if fingerprint(dict(key=query["key"], action=r["action"], inputs=r["inputs"])) == operation]
        require(len(observed) == 1, "unknown-intake-effect")
        row = fields(observed[0], "action inputs event at response", "operation request")
        require(row.get("operation", operation) == operation and row["action"] == intent["action"]
                and canonical(row["inputs"]) == canonical(intent["inputs"])
                and digest(row["event"]) and permit["issued_at"] <= natural(row["at"]) <= int(time.time()),
                "unknown-intake-effect")
        if "request" in row:
            # Only the owning coordinator may consult the official request receipt.
            require(intent["action"] == "run", "unknown-intake-effect")
            return dict(operation=operation, outcome="read-original", original=dict(request=row["request"]))
        body = row["response"]
        require(body["ok"] is True, "unknown-intake-effect")
        result = body["result"]
        if intent["action"] == "run":
            original = policy.binding({k: result["run"][k] for k in ("id", "consumer_generation")})
        elif intent["action"] == "register":
            require(result["repo"]["path"] == intent["inputs"]["store"], "wrong-orca-repository")
            original = dict(store=result["repo"]["path"])
        else:
            require(intent["action"] in {"slot-" + r for r in policy.ROLES}, "unknown-intake-effect")
            place = result["worktree"]
            original = dict(worktree=place["id"], instance=place["instanceId"])
        return dict(operation=operation, outcome="done", original=original)

    def controller(self, key, saved, kind):
        """Compare independently observed launch, bootstrap and log tips to the actual originals."""
        rows = saved["rows"]
        root, _ = self.order(key, saved)
        attempts = [v for k, v in rows.items() if k == "launch" or k.startswith("resume-")]
        require(attempts, "unconfirmed-controller-launch")
        launch = fingerprint(attempts[-1])
        commission = getattr(self.ports, "commission", None)
        if commission is not None:
            # A protected, append-only observation of the actual original files avoids a separate
            # service publishing JSON heads. A local tree the executor can rewind is never eligible.
            commission.recheck()
            slot = self.vault / key[7:] / "originals"
            directory(slot)

            def retain(raw):
                anchor = sha256(raw)
                put(slot / anchor[7:], raw)
                return anchor

            book = SimpleNamespace(root=root, get=rows.__getitem__, retain=retain)
            chains = {}
            current = custody.read_snapshot(book, retain=commission.action != "status", chains=chains)
            check_prefixes(rows, current, chains)
            result = dict(snapshot=fingerprint(current))
            if kind == "interruption":
                # Only an independently observed interrupted process tree, never absence of a lock.
                exit_event = fields(fact(self.facts, "interruption", "unconfirmed-interruption"),
                                    "authority launch snapshot state at event")
                require(exit_event["authority"] == commission.authority and exit_event["launch"] == launch
                        and exit_event["state"] == "interrupted" and digest(exit_event["event"])
                        and exit_event["snapshot"] == result["snapshot"]
                        and "checkpoint-" + result["snapshot"][7:] in rows
                        and commission.policy["issued_at"] <= natural(exit_event["at"]) <= int(time.time()),
                        "unconfirmed-interruption")
                result.update(launch=launch, state="interrupted")
            return result
        barrier = fields(fact(self.facts, "controller", "unanchored-controller-history"),
                         "scope launch bootstrap journals state event")
        require(barrier["scope"] == self.ports.scope and barrier["launch"] == launch and digest(barrier["event"]),
                "unanchored-controller-history")
        book = SimpleNamespace(root=root, get=rows.__getitem__)
        snapshot = custody.read_snapshot(book, retain=False)
        bootstrap = {name: item for name, item in snapshot["originals"].items() if "/" not in name}
        require(barrier["bootstrap"] == bootstrap and barrier["journals"] == snapshot["journals"],
                "unanchored-controller-history")
        result = dict(snapshot=fingerprint(snapshot))
        if kind == "interruption":
            require(barrier["state"] == "interrupted" and "checkpoint-" + result["snapshot"][7:] in rows,
                    "unconfirmed-interruption")
            result.update(launch=launch, state="interrupted")
        return result

    def lookup(self, query, caller):
        kind = query["kind"]
        fields(query, "key kind operation" if kind == "original" else "key kind")
        key = digest(query["key"])
        if kind == "registry":
            return keeper.registry(self.vault, key)
        if kind == "authorization":
            return keeper.authorization(self.ports, self.vault, key)
        saved, permit = self.enrolled(key)
        if kind == "preparation":
            require(caller["role"] == POLICY, "wrong-custody-subject")
            return self.preparation(key, saved, permit)
        if kind == "subject":
            require(caller["role"] == "inspector", "wrong-custody-subject")
            site_custody.evidence(self.ports, self.vault, saved)
            _, order = self.order(key, saved)
            result = dict(permit=permit, subject=policy.scope(order))
            if "goal" in permit:
                result["inspection_until"] = inspection_window(saved["rows"], key, result["subject"])
            return result
        require(caller["role"] == "coordinator" and caller["session"] == permit["coordinator"],
                "not-exclusive-coordinator")
        if kind == "field":
            return self.field(key, saved, permit)
        if kind == "site":
            self.check_window(permit)
            return site_custody.evidence(self.ports, self.vault, saved)
        if kind == "original":
            return self.original(query, saved, permit)
        require(kind in ("checkpoint", "interruption"), "unknown-intake-effect")
        return self.controller(key, saved, kind)


def check_prefixes(rows, current, chains):
    """Verify every saved seal and original, including when a later live journal is longer."""
    positions = {}
    for name, old in rows.items():
        if not name.startswith("checkpoint-"):
            continue
        require(name == "checkpoint-" + fingerprint(old)[7:] and current["order"] == old["order"]
                and all(current["originals"].get(k) == v for k, v in old["originals"].items())
                and current["seals"][:len(old["seals"])] == old["seals"], "unanchored-controller-history")
        for key, tips in old["journals"].items():
            chain = chains.get(key, [])
            require(chain and chain[0] == tips["first"] and tips["head"] in chain
                    and chain.index(tips["head"]) >= positions.get(key, 0), "unanchored-controller-history")
            positions[key] = chain.index(tips["head"])
