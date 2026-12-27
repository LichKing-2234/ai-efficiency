"""Native preparation. This module never dispatches work, reads another run, or publishes an object."""
import re
from contextlib import ExitStack
from pathlib import Path

from delivery import orca, public_order as public
from delivery.assurance import checkout_gitdir, git
from delivery.common import canonical, decode, fields, fingerprint, require
from delivery.native_process import invoke, program
from . import goal_link, policy, seed


def coordinator(ctx, permit):
    policy.guard(ctx.ports, permit)
    for name in ("git", "gh", "orca"):
        program(ctx, name)
    caller = policy.own_session()
    require(caller == permit["coordinator"], "coordinator-only")
    commission = getattr(ctx.ports, "commission", None)
    if commission is not None:
        from .oneshot import coordinator as foreground_coordinator
        require(commission.binding == permit["binding"], "wrong-orca-run")
        foreground_coordinator(commission)
        return commission.binding
    # The managed path can also observe an unbound caller. The current Run comes
    # from the native context, never from a caller-supplied --from handle.
    row = orca.call(ctx, "run-current", full=True)["run"]
    if row is None:
        return None
    require(row.get("coordinator_handle") in (None, caller)
            and not any(row.get(k) for k in ("dispatch_id", "dispatchId", "task_id", "taskId", "isWorker")),
            "wrong-orca-run")
    return policy.binding({k: row[k] for k in ("id", "consumer_generation")})


def bind(ctx, permit, book):
    bound = coordinator(ctx, permit)
    if permit["binding"] is not None:
        require(canonical(bound) == canonical(permit["binding"]), "wrong-orca-run")
        return bound
    objective = "AE public rehearsal " + book.reg["id"]

    def create():
        require(bound is None and coordinator(ctx, permit) is None, "existing-coordinator-binding")
        book.confirm_goal()
        result = orca.call(ctx, "run-create", "--from", policy.own_session(), "--objective", objective)
        row = result["run"]
        return {k: row[k] for k in ("id", "consumer_generation")}

    def original(receipt):
        request = fields(receipt, "request")["request"]
        require(type(request) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,255}", request),
                "unknown-intake-effect")
        policy.guard(ctx.ports, permit)
        row = orca.call(ctx, "request-show", "--request", request)
        require(row["status"] == "completed" and row.get("requestId", row.get("request_id", request)) == request,
                "unknown-intake-effect")
        run = row["result"]["run"]
        require(run.get("objective", objective) == objective, "wrong-orca-run")
        return {k: run[k] for k in ("id", "consumer_generation")}

    if bound is not None:
        require(book.issued("run"), "existing-coordinator-binding")
    own = policy.binding(book.once("run", dict(objective=objective, coordinator=policy.own_session()),
                                   create, read_original=original))
    require(canonical(own) == canonical(coordinator(ctx, permit)), "wrong-orca-run")
    return own


def select(options):
    """Use a matching, not a greedy choice that could strand a role with one available model."""
    require(options.keys() == set(policy.ROLES) and all(options.values()), "unavailable-native-model")
    by_model, assigned = {}, {}

    def choose(role, seen):
        for spec in options[role]:
            model = spec["model"]
            if model in seen:
                continue
            seen.add(model)
            if model not in by_model or choose(by_model[model], seen):
                by_model[model] = role
                assigned[role] = spec
                return True
        return False

    for role in policy.ROLES[:-1]:
        require(choose(role, set()), "no-distinct-models")
    assigned["judge"] = options["judge"][0]
    return assigned


def available(ctx, route, allowed):
    selected = []
    for agent in sorted({row["agent"] for row in allowed}):
        result = orca.call(ctx, "models", "--agent", agent, "--worktree", route, group="agent", full=False)
        for spec in allowed:
            if spec["agent"] == agent:
                hits = [row for row in result["models"] if row["id"] == spec["model"]]
                if len(hits) == 1 and spec["effort"] in {v["value"] for v in hits[0].get("efforts", [])}:
                    selected.append(spec)
    return selected


def register(ctx, book, group, verb, *args):
    """Only the two local registrations. Recheck after hashing the native program."""
    require((group, verb) in (("repo", "add"), ("worktree", "create")), "unknown-intake-effect")
    if book.preparation is None:
        return orca.call(ctx, verb, *args, group=group, full=False)
    book.check_deadline()
    with ExitStack() as launch:
        def issue():
            # The last original check, after hashing, may have shortened the limit.
            launch.enter_context(goal_link.commands(book.confirm_goal()))

        result = invoke(ctx, "orca", [group, verb, "--environment", "local", *args, "--json"],
                        timeout=30, issue=issue)
    require(result.stdout and not result.returncode, "native-read-unavailable")
    body = decode(result.stdout)
    require(body["ok"] is True, "native-read-unavailable")
    return body["result"]


def workspaces(ctx, permit, book, store, oid, bound):
    """A dedicated local Orca registration and five new non-main workspaces. No automatic setup."""
    def check():
        with goal_link.commands(book.check_deadline()):
            require(canonical(coordinator(ctx, permit)) == canonical(bound), "wrong-orca-run")
            seed.check_store(store, store.parent / "hooks")

    def add():
        check()
        # Only a new isolated checkout; never add a remote, change the project or alter global settings.
        register(ctx, book, "repo", "add", "--path", str(store), "--kind", "git")
        return dict(store=str(store))

    location = dict(store=str(store))
    require(book.once("register", location, add) == location, "wrong-orca-repository")
    check()
    with goal_link.commands(book.check_deadline()):
        repository = orca.call(ctx, "show", "--repo", "path:" + str(store), group="repo", full=False)["repo"]
        require(repository["path"] == str(store), "wrong-orca-repository")
        rows = seed.files(store, oid)
    places, roots, options = {}, set(), {}
    for role in policy.ROLES:
        name = "ae-" + book.reg["id"] + "-" + role
        branch = "ae-local/" + role
        selection = dict(repo=str(store), name=name, branch=branch, base=oid)

        def create():
            check()
            row = register(ctx, book, "worktree", "create", "--repo", "path:" + str(store), "--name", name,
                           "--branch", branch, "--base-branch", seed.LOCAL_REF.removeprefix("refs/heads/"),
                           "--no-parent", "--setup", "skip")["worktree"]
            return dict(worktree=row["id"], instance=row["instanceId"])

        spec = fields(book.once("slot-" + role, selection, create), "worktree instance")
        require(spec["worktree"].startswith(repository["id"] + "::/"), "wrong-orca-repository")
        path = Path(spec["worktree"].split("::", 1)[1])
        require(path.is_absolute() and path.resolve(strict=True) == path and path != store
                and not any(path.is_relative_to(root) or root.is_relative_to(path)
                            for root in [book.base.parent, seed.CONTROL, ctx.ports.root, *roots,
                                         *([ctx.ports.red_source] if ctx.ports.red_source else [])]),
                "wrong-orca-placement")
        if role == "implementation":
            ctx.repo = path
        ctx.config["workers"][role] = spec
        with goal_link.commands(book.check_deadline()):
            actual, route = orca.placement(ctx, role)
            expected = "HEAD" if role == "implementation" and book.issued("detach") else "refs/heads/" + branch
            require(actual == path and git(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
                    == git(store, "rev-parse", "--path-format=absolute", "--git-common-dir")
                    and git(path, "rev-parse", "HEAD").decode().strip() == oid
                    and git(path, "rev-parse", "--symbolic-full-name", "HEAD").decode().strip() == expected,
                    "wrong-orca-placement")
            seed.verify_checkout(path, rows)
            options[role] = available(ctx, route, permit["models"])
        places[role] = spec
        roots.add(path)
    check()
    require(len(roots) == len(policy.ROLES), "non-independent-worker")
    selected = select(options)
    workers = {role: dict(place, **selected[role]) for role, place in places.items()}
    policy.guard(ctx.ports, permit, placements=workers)
    return workers


def detach(ctx, permit, book, store, oid, workers):
    """One local transition on the already enrolled implementation worktree, never on the store."""
    repo = ctx.repo
    role = "implementation"
    branch = "refs/heads/ae-local/" + role
    slot = book.get("receipt-slot-" + role)
    require(slot == {k: workers[role][k] for k in ("worktree", "instance")}
            and repo == Path(slot["worktree"].split("::", 1)[1]) and repo != store, "wrong-orca-placement")
    issued = book.issued("detach")
    with goal_link.commands(None if issued else book.check_deadline()):
        admin = checkout_gitdir(repo)
    intent = dict(key=book.key, action="detach", inputs=dict(slot=slot, seed=oid, admin=str(admin)))
    hooks = store.parent / "hooks"

    def verify(symbol):
        seed.check_store(store, hooks)
        require(admin.parent == store / ".git/worktrees" and admin == checkout_gitdir(repo)
                and git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
                == git(store, "rev-parse", "--path-format=absolute", "--git-common-dir")
                and git(repo, "rev-parse", "HEAD", branch) == ((oid + "\n") * 2).encode()
                and git(repo, "rev-parse", "--symbolic-full-name", "HEAD") == (symbol + "\n").encode(),
                "wrong-orca-placement")
        seed.verify_checkout(repo, seed.files(store, oid))

    if not issued:
        with goal_link.commands(book.check_deadline()):
            verify(branch)
        book.check_deadline()
    book.save("intent-detach", intent)
    book.check()
    if not issued:
        policy.guard(ctx.ports, permit, placements=workers)
        with goal_link.commands(book.check_deadline()):
            verify(branch)
        until = book.confirm_goal()
        window = {} if until is None else {"next_at": until}
        with goal_link.commands(until):
            seed.run_git(repo, hooks, "checkout", "-q", "--detach", oid, **window)
    # An unknown response is recovered only by a detached HEAD at the original
    # object, with the original local branch and admin directory still intact.
    verify("HEAD")
    book.save("receipt-detach", dict(seed=oid, slot=slot))
    book.check_deadline()


def check_run(ctx, permit):
    bound = coordinator(ctx, permit)
    require(bound == dict(id=ctx.config["run"], consumer_generation=ctx.config["generation"]), "wrong-orca-run")
    policy.guard(ctx.ports, permit, placements=ctx.config["workers"])
    for role in policy.ROLES:
        orca.placement(ctx, role)
    require(ctx.order["lane"] == public.LANE and fingerprint(ctx.order["source"]) == fingerprint(permit["pin"]["source"]),
            "unapproved-intake-or-version")
