"""Single local effects shared by the fixed field port and the isolated readback."""
import ast
import secrets
import time
import tokenize
from functools import lru_cache
from io import StringIO

from delivery.common import Blocked, canonical, digest, fields, fingerprint, identifier, require, sha256

from . import store
from .artifact import binary, inspect_archive, local_original, package, sources
from .capacity import MIB, resources as available_resources
from .colima import Colima, ID
from .evidence import check_capture
from .matrix import READS, program
from .policy import SLOTS, build_spec, container_name, executor, permit, project, volume_name
from .probe import Catalog
from .resources import PREFIX, ROLES, VOLUMES, check_resource, resource, script, stamp


def select_probe(s, task, bindings):
    """Only a frozen ID to operation mapping reaches the probe. No oracle or script input."""
    fields(task, "case step mode instance token executor assignment")
    digest(task["assignment"])
    digest(task["token"])
    expected = executor(s["adapter"], s["slot"], bindings)
    require(task["executor"] == expected == s["executors"][s["slot"]] and task["instance"] == project(s),
            "wrong-isolated-claim")
    match = program(bindings).get((identifier(task["case"]), identifier(task["step"])))
    require(match and task["mode"] == ("read" if match[0] in READS else "write"), "wrong-isolated-mode")
    return match


def validate_health(data, spec):
    fields(data, "live ready")
    for key in ("live", "ready"):
        report = data[key]
        require(report["http"] == 200 and report["status"] == key
                and report["version"]["version"] == spec["version"]
                and report["version"]["commit"] == spec["commit"], "wrong-isolated-runtime")
    checks = data["ready"]["checks"]
    require(len(checks) == 3 and {x["name"] for x in checks if x["status"] == "up"}
            == {"database", "redis", "relay"}, "degraded-isolated-runtime")


def validate_network(result):
    require(result == {"interfaces": ["lo"], "socket": False, "outbound": "no-route", "relay": 200}
            and result["socket"] is False, "unverified-isolated-network")
    return result


def fixture_sql(site, prepared=False):
    token = Catalog(site).key
    require(token, "missing-isolated-site")
    sql = script("fixture.sql")
    if prepared:
        sql = (sql[:sql.index("INSERT INTO directory_sources")] + script("directory.sql") + "\n"
               + sql[sql.index("-- Synthetic database only."):].rstrip().removesuffix(";")
               + " AND s.name = 'Primary __KEY__';\n")
    return sql.replace("__KEY__", token).encode()


def fixture(site, prepared=False):
    return sha256(fixture_sql(site, prepared))


@lru_cache(maxsize=3)
def _compact_driver(source, omit=()):
    """Fit the numbered driver into one argument without changing literals or source lines."""
    tree = ast.parse(source)
    if omit:
        lines = source.splitlines(keepends=True)
        skip = set(omit)
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in omit:
                require(not node.decorator_list and node.name in skip, "unexpected-legacy-driver")
                skip.remove(node.name)
                lines[node.lineno-1:node.end_lineno] = ["\n"] * (node.end_lineno-node.lineno+1)
        require(not skip, "missing-legacy-driver")
        source = "".join(lines)
        tree = ast.parse(source)
    literal = {i for n in ast.walk(tree) if isinstance(n, (ast.Constant, ast.JoinedStr))
               for i in range(n.lineno+1, n.end_lineno+1)}
    # Only implicit continuations can lose their entire indentation.
    # Blank lines and line comments also emit NL outside a statement.
    continued, trim, comments = set(), {}, {}
    formatted = {n.lineno for n in ast.walk(tree) if isinstance(n, ast.JoinedStr)}
    for t in tokenize.generate_tokens(StringIO(source).readline):
        if t.type == tokenize.NL and t.line.strip() and not t.line.lstrip().startswith("#"):
            continued.add(t.end[0]+1)
        if t.type == tokenize.COMMENT and t.start[0] not in formatted:
            comments[t.start[0]] = t.start[1]
        # Only token boundaries. A dot following a number may need its
        # space. Leave literal lines and f-string debug expressions intact.
        if t.type == tokenize.OP and t.string not in (".", "...") and t.end[0] not in formatted:
            trim.setdefault(t.end[0], []).append((t.start[1], t.end[1]))
    lines = source.splitlines(keepends=True)
    for i, line in enumerate(lines, 1):
        if i not in literal:
            if i in comments:
                line = line[:comments[i]].rstrip(" ") + "\n"
            for start, end in reversed(trim.get(i, ())):
                prefix = line[:start]
                line = (prefix.rstrip(" ") if prefix.strip() else prefix)+line[start:end]+line[end:].lstrip(" ")
            code = line.lstrip(" ")
            indent = 0 if i in continued else (len(line)-len(code))//4
            lines[i-1] = " "*indent+code
    compact = "".join(lines)
    require(ast.dump(ast.parse(compact)) == ast.dump(tree), "changed-numbered-driver")
    return compact


def probe_source(probe, params):
    parts = [script("probe.py")]
    if probe.startswith("browser."):
        browser = script("browser.py")
        if "number" in params:
            # browser.* always passes its driver to execute(). Standalone
            # setup, API, witness and readback commands still get the
            # original probe. Keep every numbered check in this argument.
            parts[0] = _compact_driver(parts[0], ("health", "wait_service", "login", "audit", "witness",
                                                   "option_data", "matrix_calls", "api", "run", "original"))
            browser = _compact_driver(browser, ("race", "focus", "exercise"))
            parts.append(_compact_driver(script("interaction.py")))
        parts.append(browser)
    source = "\n".join(parts)
    require(len(source.encode()) < 128*1024, "isolated-probe-too-large")
    return source


def driver_exit(facts, holder, probe, params, key, prefix=""):
    if probe == "browser.entry":
        value = facts.get(prefix + "driver-exit")
        require(type(value["status"]) is int and value == dict(key=key, holder=holder, status=0,
                code=sha256(probe_source(probe, params).encode())), "wrong-entry-driver")


def unaffected(machine, baseline, instances, *, builder=None):
    """A new container joining the loopback namespace is drift, even with an unrelated project name."""
    ids = [builder] if builder else []
    for instance in instances:
        for role in instance["resources"].values():
            ids.append(role["id"])
            if role["volume"] is not None:
                ids.append(role["volume"])
    require(len(ids) == len(set(ids)), "shared-site-resources")
    inventory = machine.inventory(exclude=ids)
    require(inventory == baseline, "changed-local-inventory")
    return inventory


class Station:
    """Local data plane. No scheduling, acceptance verdict, remote branch or release operations."""

    def __init__(self, context, facts, slot):
        self.ctx, self.facts, self.id = context, facts, facts.key
        self.s = context.subject(slot)
        self.machine = Colima(self.s, context.job.root, backing=context.paths)

    def active(self, *, first=False):
        now = int(time.time())
        if first:
            permit(self.ctx.job, self.ctx.flow, self.ctx.policy, now)
        require(self.ctx.policy["issued_at"] <= now < self.ctx.policy["expires_at"], "expired-private-grant")

    def capacity(self):
        report = self.machine.preflight()
        available_resources(self.s["limits"], report, self.ctx.site["capacity"])
        return report

    def preflight(self):
        profile = {}
        if self.machine.client_dir is not None:
            creating = self.ctx.action == "preflight" and self.facts.seal is None
            if creating:
                self.active(first=True)
                self.facts.reserve(["docker-client"])
            _, identity = self.machine.client(create=creating)
            profile["configuration"] = identity
        report = self.capacity()
        if profile:
            profile["plugins"] = self.machine.plugins
        self.machine.vacant_projects(SLOTS)
        images = {}
        for slot, proof in self.ctx.originals.items():
            if proof.get("reproduce", {}).get("storage") == "local-oci":
                images[slot], _ = local_original(getattr(self.ctx, "intake", self.ctx.job.root), proof,
                                                 self.s["limits"]["images"][slot])
            else:
                images[slot] = self.machine.read_image(proof)
        result = dict(capacity=report, images=images, inventory=self.machine.inventory())
        if profile:
            result["client"] = profile
        return result

    def create(self, item):
        self.active()
        role = item.role
        if role in VOLUMES:
            name = volume_name(self.s, role)
            labels = stamp(self.s, role, self.id)
            flags = [word for k, v in labels.items() for word in ("--label", k + "=" + v)]
            self.facts.save("volume-" + role, dict(name=name, labels=labels))
            actual = self.machine.docker("volume", "create", "--driver", "local", *flags, name)
            require(actual.strip() == name.encode(), "wrong-isolated-volume")
            self.machine.volume(name, labels)
        options = item.create_args(self.s, self.id, machine=self.machine)
        self.facts.save("create-intent-" + role,
                        dict(request=self.id, role=role, name=container_name(self.s, role), options=fingerprint(options)))
        self.active()
        # Synthetic, single-instance keys only. No values in argv or receipts.
        extra = {k: secrets.token_hex(32) for k in ("AE_AUTH_JWT_SECRET", "AE_ENCRYPTION_KEY")
                 if k in item.environment}
        cid = self.machine.docker(*options, extra=extra).decode().strip()
        require(ID.fullmatch(cid), "invalid-colima-resource")
        self.facts.save("created-" + role, dict(id=cid, request=self.id, role=role))
        check_resource(self.machine, item, self.id, cid, "created")
        return cid

    def start(self, item, cid):
        self.active()
        check_resource(self.machine, item, self.id, cid, "created")
        self.facts.save("start-intent-" + item.role, dict(request=self.id, id=cid))
        self.machine.docker("container", "start", cid)
        observed = check_resource(self.machine, item, self.id, cid, "running")
        self.facts.save("started-" + item.role, observed)
        return observed

    def build(self):
        require(self.s["slot"] == "candidate", "no-rebuild-for-promotion")
        spec = build_spec(self.s)
        source = sources(self.ctx.job.repo, self.s)
        self.machine.vacant(container_name(self.s, "builder"))
        self.active(first=True)
        item = resource(self.s, "builder")
        cid = self.create(item)
        self.facts.save("inputs", dict(source=sha256(source), implementation=self.ctx.args["implementation"],
                                       spec=spec, builder=cid))
        self.active()
        self.machine.docker("container", "cp", "-", cid + ":/src", data=source, timeout=90)
        check_resource(self.machine, item, self.id, cid, "created")
        self.active()
        self.facts.save("start-intent-builder", dict(request=self.id, id=cid))
        self.machine.docker("container", "start", cid)
        code = self.machine.docker("container", "wait", cid, timeout=600).strip()
        self.facts.save("build-exit", dict(id=cid, code=int(code)))
        require(code == b"0", "isolated-build-failed")
        executable = self.completed_binary(self.id, cid)
        archive = package(spec, executable)
        verified = inspect_archive(spec, archive, executable)
        self.facts.save("archive-intent", verified)
        self.active()
        require(store.publish_once(self.facts.root, archive) == verified["archive"], "wrong-isolated-archive")

    def completed_binary(self, origin, cid):
        item = resource(self.s, "builder")
        state = check_resource(self.machine, item, origin, cid, "exited")
        require(state["exit"] == 0, "isolated-build-failed")
        raw = self.machine.docker("container", "cp", cid + ":/work/ae", "-", timeout=90)
        return binary(raw, build_spec(self.s))

    def archive(self, proof):
        return store.fetch(self.facts.root, proof["archive"], build_spec(self.s)["maximum"] + MIB)

    def inspect_build(self, built):
        """Re-read source, stopped builder ELF and the original OCI objects independently."""
        original = built.get("inputs")
        proof = built.get("archive-intent")
        cid = original["builder"]
        require(original["spec"] == build_spec(self.s)
                and original["source"] == sha256(sources(self.ctx.job.repo, self.s))
                and built.get("created-builder") == dict(id=cid, request=built.key, role="builder")
                and built.get("start-intent-builder") == dict(id=cid, request=built.key)
                and built.get("build-exit") == dict(id=cid, code=0), "wrong-isolated-source")
        executable = self.completed_binary(built.key, cid)
        checked = inspect_archive(build_spec(self.s), self.archive(proof), executable)
        require(checked == proof, "wrong-isolated-artifact")
        return checked

    def network(self, holder):
        return validate_network(self.machine.run_probe(holder, script("probe.py"), "network"))

    def health(self, holder, proof):
        data = self.machine.run_probe(holder, script("probe.py"), "health")
        validate_health(data, dict(commit=self.s["commit"], version=proof["version"]))
        return data

    def executable(self, cid, proof):
        name = resource(self.s, "app", holder="0"*64, verified=proof).command[0]
        raw = self.machine.docker("container", "cp", cid + ":" + name, "-", timeout=90)
        slot = self.s["slot"]
        maximum = self.s["limits"]["images"]["candidate" if slot == "promoted" else slot]["unpacked"]
        spec = dict(platform=self.s["platform"], maximum=maximum)
        observed = sha256(binary(raw, spec, name.rsplit("/", 1)[1]))
        require(observed == proof["binary"], "wrong-deployed-executable")
        return observed

    def launch(self, proof):
        """Provision the previous release, install the candidate or promote the exact verified image."""
        slot = self.s["slot"]
        require((self.ctx.action, slot) in {("provision", "previous"), ("verify-local", "candidate"),
                                              ("promote", "promoted")}, "unapproved-launch")
        builder = self.facts.prior(["build"]).get("inputs")["builder"] if slot == "candidate" else None
        self.machine.vacant_projects([slot], builder=builder)
        # The short approval window covers first effect. Provision already started the owned VM.
        self.active(first=not (slot == "previous" and "managed" in self.s))
        self.facts.reserve(["create", slot])
        self.facts.save("image-intent", proof)
        if slot == "candidate":
            self.facts.reserve(["import", slot])
            self.machine.docker("image", "load", "--quiet", data=self.archive(proof), timeout=90)
        elif slot == "promoted":
            self.archive(proof)  # same local CAS, no rebuild or re-import
        else:
            require(proof == self.ctx.originals[slot], "wrong-original-image")
            if proof.get("reproduce", {}).get("storage") == "local-oci":
                source, archive = local_original(getattr(self.ctx, "intake", self.ctx.job.root), proof,
                                                 self.s["limits"]["images"][slot],
                                                 pack_for_load=True)
                require(source == self.facts.get("preflight")["images"][slot], "changed-original-image")
                self.active()
                self.facts.reserve(["import", slot])
                self.facts.save("import", dict(source=source, transport=sha256(archive), size=len(archive)))
                self.machine.docker("image", "load", "--quiet", data=archive, timeout=90)
                del archive
        self.facts.save("local-image", self.machine.read_image(proof))
        resources, holder = {}, None
        for role in ROLES:
            item = resource(self.s, role, holder=holder, verified=proof)
            cid = self.create(item)
            if role == "app":
                self.facts.save("executable", dict(id=cid, binary=self.executable(cid, proof)))
            resources[role] = self.start(item, cid)
            if role == "probe":
                holder = cid
                self.facts.save("network", self.network(holder))
            if role == "postgres":
                require(self.machine.run_probe(holder, script("probe.py"), "database") == 5432,
                        "unready-isolated-database")
        self.health(holder, proof)
        self.active()
        site = self.s["local"]["name"]
        seed = fixture_sql(site, "managed" in self.s)
        db = resources["postgres"]["id"]
        self.facts.save("fixture-intent", dict(site=site, script=sha256(seed), postgres=db))
        count = self.machine.docker("exec", "-i", db, "psql", "-XqAt", "-v", "ON_ERROR_STOP=1",
                                    "-U", "ae", "-d", "ae", data=seed).strip()
        require(count == b"1000", "wrong-isolated-fixture")
        self.active()
        key = fingerprint([self.id, "setup-login", holder])[7:]
        self.facts.save("login-intent", dict(key=key, probe=holder, app=resources["app"]["id"]))
        self.collect(holder, "setup-login", {}, key, "login-")
        response = self.facts.get("login-response")
        roles = response["vector"].get("roles")
        require("failure" not in response and roles == ["admin", "user"], "wrong-synthetic-roles")
        database = self.machine.run_probe(holder, script("probe.py"), "read-fixture")
        self.facts.save("seed", dict(site=site, script=sha256(seed), count=int(count), roles=roles, database=database))
        return dict(id=project(self.s), origin=self.id, resources=resources)

    def checked_resources(self, instance, proof, *, stopped=None):
        fields(instance, "id origin resources")
        expected = fields(instance["resources"], " ".join(ROLES))
        origin = digest(instance["origin"])
        require(instance["id"] == project(self.s) and self.facts.owner(self.s["anchor"], [
                "create", self.s["slot"]]) == origin, "wrong-isolated-instance")
        holder = expected["probe"]["id"]
        for role in ROLES:
            item = resource(self.s, role, holder=None if role == "probe" else holder, verified=proof)
            wanted = expected[role]
            if role == "app" and stopped is not None:
                require(stopped["exit"] in (0, 143) and stopped == dict(wanted, status="exited", exit=stopped["exit"]),
                        "invalid-parked-app")
                wanted = stopped
            else:
                require(wanted["status"] == "running", "changed-isolated-instance")
            state = check_resource(self.machine, item, origin, wanted["id"], wanted["status"])
            require(state == wanted, "changed-isolated-instance")
        active = self.machine.docker("container", "ls", "-aq", "--no-trunc", "--filter",
                                     "label=" + PREFIX + "project=" + project(self.s),
                                     "--filter", "label=" + PREFIX + "role=app")
        require(active.decode().split() == [expected["app"]["id"]]
                and expected["postgres"]["volume"] != expected["redis"]["volume"], "wrong-isolated-inventory")
        return expected

    def runtime(self, instance, proof):
        expected = self.checked_resources(instance, proof)
        holder = expected["probe"]["id"]
        return dict(instance=fingerprint(instance), network=self.network(holder), health=self.health(holder, proof),
                    platform=self.s["platform"], source="colima-isolated", image=expected["app"]["image"],
                    config=expected["app"]["config"], binary=proof["binary"], commit=self.s["commit"],
                    version=proof["version"])

    def verify_executable(self, creation, proof):
        """Compare the actual read-only application file to both the launch observation and the input."""
        instance = creation.get("instance")
        cid = instance["resources"]["app"]["id"]
        require(self.facts.owner(self.s["anchor"], ["create", self.s["slot"]]) == creation.key
                and instance["origin"] == creation.key and instance["id"] == project(self.s)
                and creation.get("executable") == dict(id=cid, binary=proof["binary"])
                and self.executable(cid, proof) == proof["binary"], "wrong-deployed-executable")
        site = self.s["local"]["name"]
        holder = instance["resources"]["probe"]["id"]
        key = fingerprint([creation.key, "setup-login", holder])[7:]
        raw = creation.raw("login-events")
        require(creation.get("fixture-intent") == dict(site=site, script=fixture(site, "managed" in self.s),
                postgres=instance["resources"]["postgres"]["id"])
                and creation.get("login-intent") == dict(key=key, probe=holder, app=cid)
                and self.capture(holder, key) == raw and creation.get("login-counts") == check_capture(
                    raw, key, "setup-login", {}, creation.get("login-response"), site=site), "changed-site-bootstrap")

    def inventory(self):
        """Reconciliation only. Never adopt a partial group, start it or dispatch a second job."""
        observations = {}
        for role in (("builder",) if self.ctx.action == "build" else ROLES):
            info = self.machine.owned(role, stamp(self.s, role, self.id))
            if info is None:
                observations[role] = None
                continue
            observations[role] = dict(id=info["Id"], status=info["State.Status"], exit=info["State.ExitCode"])
        return observations

    def capture(self, holder, key=None):
        document = self.machine.run_probe(holder, script("probe.py"), "original", key or self.id[7:])
        raw = document["raw"].encode()
        require(document["sha"] == sha256(raw), "wrong-isolated-events")
        return raw

    def measure(self, instance, proof, task):
        from .readback import audit_counts, witness, write_audit
        probe, params = select_probe(self.s, task, self.ctx.bindings[self.s["slot"]])
        observed = self.runtime(instance, proof)
        holder = instance["resources"]["probe"]["id"]
        self.facts.save("before", observed)
        self.facts.save("measurement", dict(request=self.id, claim=task, instance=fingerprint(instance),
                                             probe=probe, parameters=params,
                                             classification="fault" if params.get("abort") is not None else "live"))
        self.active(first=True)
        if task["mode"] == "write":
            self.facts.reserve(["write", probe])
        audited = task["mode"] == "write" or self.ctx.baseline is not None
        if audited:
            audit = witness(self, holder, "before", collect=True, verify=False)
            counts = audit_counts(audit["data"], self.s["local"]["name"], "candidate")
            if probe == "browser.save":
                require(counts["attempts"] == counts["committed"] == 0, "duplicate-business-save")
        self.collect(holder, probe, params, self.id[7:])
        if audited:
            write_audit(self, holder, probe, collect=True)
        require(self.runtime(instance, proof) == observed, "changed-isolated-instance")

    def collect(self, holder, probe, params, key, prefix=""):
        code = probe_source(probe, params)
        try:
            result = self.machine.run_probe(holder, code, probe, key, canonical(params).decode())
        except Blocked as error:
            # Read what the original process wrote. Never send the command again.
            self.facts.save(prefix + "probe-error", dict(reason=error.reason))
            if probe == "browser.entry":
                self.facts.save(prefix + "driver-error", dict(key=key, status=error.details.get("exit_code")))
            try:
                partial = self.capture(holder, key)
                if partial:
                    self.facts.save(prefix + "partial-events", partial)
            except (Blocked, OSError, ValueError, KeyError, TypeError) as problem:
                reason = problem.reason if isinstance(problem, Blocked) else type(problem).__name__
                self.facts.save(prefix + "capture-error", dict(reason=reason))
            raise
        if probe == "browser.entry":
            # run_probe returns only after the pinned docker exec subprocess exited with zero.
            self.facts.save(prefix + "driver-exit", dict(key=key, holder=holder, status=0, code=sha256(code.encode())))
        self.facts.save(prefix + "response", fields(result, "vector trace", "failure"))
        raw = self.capture(holder, key)
        self.facts.save(prefix + "events", raw)
        counts = check_capture(raw, key, probe, params, result, site=self.s["local"]["name"],
                               promoted=self.s.get("slot") == "promoted")
        self.facts.save(prefix + "counts", counts)

    def app(self, instance, proof):
        return resource(self.s, "app", holder=instance["resources"]["probe"]["id"], verified=proof)

    def stop_one(self, item, origin, state):
        cid = state["id"]
        require(state["status"] == "running"
                and check_resource(self.machine, item, origin, cid, "running") == state, "changed-isolated-instance")
        self.active()
        self.facts.reserve(["stop", cid, state["started"]])
        self.machine.docker("container", "stop", "--timeout", "15", cid)
        after = check_resource(self.machine, item, origin, cid, "exited")
        self.facts.save("stopped-" + cid, after)
        require(after["exit"] in (0, 143) and after == dict(state, status="exited", exit=after["exit"]),
                "isolated-stop-unknown")
        return after

    def park(self, instance, proof):
        require((self.ctx.action, self.s["slot"]) in (("promote", "previous"), ("restore", "promoted")),
                "unapproved-stop")
        self.checked_resources(instance, proof)
        return self.stop_one(self.app(instance, proof), instance["origin"], instance["resources"]["app"])

    def restore(self, instance, proof, stopped):
        """Only restart the application that this order parked. Keep its original data and IDs."""
        require(self.ctx.action == "restore" and self.s["slot"] == "previous", "unapproved-restoration")
        previous = self.checked_resources(instance, proof, stopped=stopped)
        item, cid = self.app(instance, proof), stopped["id"]
        self.active()
        self.facts.reserve(["restore-app", cid])
        self.machine.docker("container", "start", cid)
        state = check_resource(self.machine, item, instance["origin"], cid, "running")
        require(state == dict(previous["app"], started=state["started"])
                and state["started"] != stopped["started"], "wrong-restored-app")
        return dict(instance, resources=dict(previous, app=state))

    def retire(self, item, origin, state):
        """Remove one verified, stopped ID. No force, pruning, automatic volume removal or name lookup."""
        require(self.ctx.action == "close", "unapproved-removal")
        cid, role = state["id"], item.role
        if state["status"] == "running":
            state = self.stop_one(item, origin, state)
        require(state["status"] == "exited" and state["exit"] in (0, 143)
                and state == check_resource(self.machine, item, origin, cid, "exited"), "wrong-close-target")
        self.active()
        self.facts.reserve(["remove", cid])
        self.facts.save("remove-" + cid, dict(origin=origin, role=role, state=state))
        out = self.machine.docker("container", "rm", cid)
        require(out.decode().split() == [cid], "unconfirmed-removal")
        volume = state["volume"]
        if role in VOLUMES:
            require(volume == volume_name(self.s, role), "invalid-isolated-volume")
            self.machine.volume(volume, stamp(self.s, role, origin))
            self.active()
            self.facts.reserve(["remove-volume", volume])
            out = self.machine.docker("volume", "rm", volume)
            require(out.decode().split() == [volume], "unconfirmed-removal")
        self.facts.save("removed-" + cid, dict(id=cid, volume=volume))

    def retire_group(self, instance, proof, stopped=None):
        require(self.ctx.action == "close" and self.s["slot"] in ("previous", "candidate", "promoted"),
                "unapproved-removal")
        resources = self.checked_resources(instance, proof, stopped=stopped)
        for role in reversed(ROLES):
            holder = None if role == "probe" else resources["probe"]["id"]
            item = resource(self.s, role, holder=holder, verified=proof)
            state = stopped if role == "app" and stopped is not None else resources[role]
            self.retire(item, instance["origin"], state)
