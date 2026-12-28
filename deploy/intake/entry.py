"""One local intake. No workflow, retry scheduler or delivery implementation lives here."""
import argparse
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

from delivery import github, orca, public_order as public
from delivery.common import Blocked, ROOT, UNAVAILABLE, canonical, fingerprint, require, response_bytes, sha256
from delivery.flow import CLI, directory, frame, raw_file
from delivery.native_process import environment
from delivery.private_order import PrivateOrder
from . import custody, goal_link, investigation, native, origin, policy, product, seed, site_link
from .sources import Sources, outside

CLOSED = "public-rehearsal-restored-and-closed"
STOP_REASONS = {"controller-stopped", "github-auth", "github-quota", "wrong-orca-run",
                "expired-private-grant", "github-protection-drift", "github-default-drift",
                "missing-red-build", "private-field-unavailable", "unverified-external-effects"}


class Arguments(argparse.ArgumentParser):
    def error(self, message):
        raise Blocked("usage")


def parse(args):
    flags = [v.partition("=")[0] for v in args if v.startswith("--")]
    require(len(flags) == len(set(flags)), "usage")
    parser = Arguments(description=__doc__, allow_abbrev=False)
    verbs = parser.add_subparsers(dest="action", required=True, parser_class=Arguments)
    batch = verbs.add_parser("first-batch", allow_abbrev=False,
                             help="verify the original holder's evidence without opening or notifying")
    batch.add_argument("--trust", required=True, type=Path)
    receive = verbs.add_parser("import-batch", allow_abbrev=False,
                               help="observer only: import the externally committed first batch without ticking")
    receive.add_argument("--trust", required=True, type=Path)
    watch = verbs.add_parser("watch", allow_abbrev=False,
                             help="check the original foreground mandate without opening an order")
    watch.add_argument("--trust", required=True, type=Path)
    watch.add_argument("--event", required=True, choices=goal_link.EVENTS)
    watch.add_argument("--wait-ms", type=int, default=0)
    diagnostic = verbs.add_parser("inspect", allow_abbrev=False, help="offline source diagnostics only")
    diagnostic.add_argument("--red-source", type=Path, help="designated complete read-only local RED repository")
    diagnostic.add_argument("--field-input", type=Path, metavar="TRUST",
                            help="check the protected P1 originals and settings without issuing a plan")
    front = verbs.add_parser("foreground", allow_abbrev=False,
                             help="one bounded handoff in the two independently enrolled native contexts")
    front.add_argument("--trust", required=True, type=Path)
    front.add_argument("--red-source", type=Path)
    front.add_argument("--require-goal", action="store_true", help="refuse an unlinked policy")
    front.add_argument("--mode", required=True, choices=("prepare", "accept", "status", "resume"))
    methods = {
        "import": "verify the signed export in its originating bot, without registering",
        "preflight": "check prerequisites read-only, without creating a run or workspace",
        "prepare": "register once and prepare local resources only",
        "accept": "prepare and start the authorized public controller, including its GitHub writes",
        "status": "check the original registration and controller read-only",
        "resume": "continue an interrupted original only within its existing authorization",
    }
    for verb, help_text in methods.items():
        command = verbs.add_parser(verb, allow_abbrev=False, help=help_text, description=help_text)
        command.add_argument("--trust", required=True, type=Path, help="independent public anchors directory")
        if verb == "import":
            command.add_argument("--source", required=True, type=Path, help="optional legacy export directory")
        else:
            command.add_argument("--home", required=True, type=Path, help="original private intake directory")
            command.add_argument("--red-source", type=Path, help="designated complete read-only local RED repository")
            if verb != "preflight":
                command.add_argument("--once", action="store_true", help="join the authorized foreground origin")
                command.add_argument("--require-goal", action="store_true", help="refuse an unlinked policy")
    return parser.parse_args(args)


def identities(files):
    return {name: sha256(raw) for name, raw in files.items()}


def context(ports, permit, root):
    pin = permit["pin"]
    config = {k: permit[k] for k in ("owner_id", "github_actor", "coordinator", "binaries", "protection")}
    if "proxy" in permit:
        config["proxy"] = permit["proxy"]
    config.update(repository_id=public.REPOSITORY_ID, default=dict(ref="main", commit=pin["source"]["commit"]),
                  workers={})
    return SimpleNamespace(ports=ports, pin=pin, config=config, root=root,
                           order=dict(lane=public.LANE, scm=public.REPOSITORY))


def inspect(red_source=None):
    pin = seed.inspect_source(diagnostic=True, red_source=red_source)
    field = (ROOT / "private_field.py").is_file()
    blockers = []
    if not pin["current_contract"]:
        blockers.append("unsupported-public-contract")
    if (pin["missing_source"] and not pin["independent_red"]) or pin["missing_red"]:
        blockers.append("missing-source-objects")
    if not field:
        blockers.append("private-field-unavailable")
    return dict(result="offline-diagnostics", **pin, field_module=field, admitted=False, blockers=blockers,
                site_module=(ROOT.parent / "isolated" / "site_check.py").is_file(),
                unchecked=["clean-checkout", "approved-main", "native-owner", "independent-coordinator",
                           "field-intake", "site-custody", "host-confinement", "exclusive-refs", "recipients",
                           "cost", "signers"])


def ready(ctx, permit, site, book):
    """Prepare the local checkout, Run and placements without publishing a remote reference."""
    until = book.check_deadline()
    if until is None:
        until = permit["through"] * 1000
    ctx.config.update(branch=book.reg["prefix"] + "/candidate", integration=book.reg["prefix"] + "/integration")
    ctx.baseline = dict(index=site.red["index"])
    with goal_link.commands(until):
        budget = investigation.budget(goal_link.NativeReads(ctx, until))
        investigation.live(ctx, next_at=goal_link.earliest(until, book.check_deadline()))
    book.check_deadline()
    policy.guard(ctx.ports, permit)
    store = book.base / "store"
    if "seed" in book.rows:
        require(os.path.lexists(store) and directory(store) == book.get("seed")["store"],
                "lost-or-replaced-seed")
        with goal_link.commands(book.check_deadline()):
            oid = seed.verify_seed(store, book.base / "hooks", ctx.pin, book.reg["at"])
    else:
        oid = seed.prepare(book.base, ctx.pin, book.reg["at"], red_source=ctx.ports.red_source,
                           next_at=book.confirm_goal())
    book.save("seed", dict(oid=oid, store=directory(store)))
    limit = book.check_deadline()
    with goal_link.commands(limit):
        seed.check_imports(store, oid, ctx.pin, next_at=limit)
    with goal_link.commands(book.check_deadline()):
        bound = native.bind(ctx, permit, book)
    workers = native.workspaces(ctx, permit, book, store, oid, bound)
    native.detach(ctx, permit, book, store, oid, workers)
    layout = dict(app=str(ctx.repo), binding=bound, workers=workers, budget=budget)
    book.save("layout", layout)
    book.check_deadline()
    refs = product.freeze(ctx, site, permit, book, layout)
    with goal_link.commands(book.check_deadline()):
        files, recovery = product.assemble(ctx, permit, site, book.reg, oid, bound, workers, budget, refs)
    if "compilation" not in book.rows:
        book.retain(recovery)
    book.save("compilation", ctx.compilation)
    book.confirm_goal()
    book.install(files)
    book.save("order", dict(inputs=identities(files), app=str(ctx.repo)))
    book.check()
    site_link.bind(book, permit, files)
    preflight = SimpleNamespace(**vars(ctx), check_app=lambda head: check_base(ctx, head))
    until = goal_link.earliest(until, book.check_deadline())
    with goal_link.commands(until):
        orca.Orca.preflight(goal_link.NativeReads(preflight, until))
    book.check_deadline()
    subject = investigation.scope(ctx.order)
    if "investigation" in book.rows:
        inspection = book.get("investigation")
    else:
        inspection = book.inspect(subject)
    isolation, records, index = investigation.reconstruct(permit, ctx.order, ctx.ports.keys["inspector"], inspection)
    ctx.investigations = records
    until = investigation.inventory(ctx, book.check_deadline(), index["expires_at"])
    if book.preparation is not None:
        book.preparation.restrict(until)
    else:
        require(int(time.time()) < index["expires_at"], "expired-investigation")
    files.update(isolation)
    book.confirm_goal()
    book.install(files)
    book.save("investigation", inspection)
    site_link.original(book, permit, read_only=True)
    book.save("prepared", identities(files))
    book.check()
    book.check_deadline()
    return files, index


def check_base(ctx, oid):
    require(seed.git(ctx.repo, "rev-parse", "HEAD").decode().strip() == oid, "wrong-seed")
    seed.verify_checkout(ctx.repo, seed.files(ctx.repo, oid))


def seal(ctx, permit, files, index, book):
    require("accept" in book.rows, "missing-accept-intent")
    policy.guard(ctx.ports, permit, placements=ctx.config["workers"])
    site_link.original(book, permit, read_only=True)
    require(index["checked_at"] <= int(time.time()) < index["expires_at"], "expired-investigation")
    request = dict(order=sha256(files["flow.json"]), isolation=sha256(files["isolation.json"]))

    def issue():
        until = book.confirm_goal()
        window = {} if until is None else dict(next_at=until)
        return ctx.ports.ask("issue", dict(key=book.key), **window)

    result = book.once("grant", request, issue)
    files.update(policy.approved(ctx.ports, permit, ctx.order, index, result, live=True))
    book.confirm_goal()
    book.install(files)
    book.save("inputs", identities(files))
    book.check()
    book.check_deadline()


def check_inputs(book, frozen):
    for name, anchor in frozen.items():
        require(Path(name).name == name and sha256(raw_file(book.root / name)) == anchor
                and sha256(raw_file(book.path / "objects" / anchor[7:])) == anchor, "changed-intake-input")


def reserved(ctx, permit, book):
    """After issue was requested, read the original compilation only. R may already contain a grant."""
    require("accept" in book.rows and "prepared" in book.rows, "unconfirmed-policy-reservation")
    frozen = book.get("prepared")
    check_inputs(book, book.get("inputs") if "inputs" in book.rows else frozen)
    files = {name: raw_file(ctx.root / name) for name in frozen}
    ctx.order = frame(files["flow.json"])
    ctx.config = ctx.order["control"]
    ctx.requirement = frame(files["requirement.json"])
    ctx.repo = Path(book.get("order")["app"])
    layout = book.get("layout")
    require(ctx.order["source"] == ctx.pin["source"] and ctx.order["main"] == book.get("seed")["oid"]
            and ctx.repo == Path(layout["app"]) and ctx.config["workers"] == layout["workers"]
            and book.get("field-freeze")["recipe"] == permit["recipe"]
            and frame(files["previous.json"])["configuration"] == book.get("compilation")["recovery"]
            and frame(files["field.json"])["prepare"]["freeze"]["references"] == book.get("field-freeze")["references"],
            "changed-intake-input")
    native.check_run(ctx, permit)
    require(seed.git(ctx.repo, "rev-parse", "--symbolic-full-name", "HEAD") == b"HEAD\n",
            "wrong-orca-placement")
    check_base(ctx, ctx.order["main"])
    # A lost response can only enter Book.once's original-grant lookup path.
    return files, frame(files["isolation.json"])


def reopen(ctx, book):
    frozen = book.get("inputs")
    ctx.repo = Path(book.get("order")["app"])
    check_inputs(book, frozen)
    args = SimpleNamespace(order=ctx.root / "flow.json", anchor=frozen["flow.json"], grant=frozen["grant.json"],
                           repo=ctx.repo, state=ctx.root / "state", public_rehearsal=ctx.ports.signers)
    original = PrivateOrder(args)
    require(original.inputs == frozen and original.order["source"] == ctx.pin["source"],
            "changed-intake-input")
    ctx.order, ctx.config = original.order, original.config
    return original


def controller(ctx, book, mode):
    """The sole delivery entry. Only the optional anonymous observer can cross this boundary."""
    anchors = book.get("inputs")
    argv = [sys.executable, "-IBS", str(CLI), "flow", "--controller", "--public-rehearsal",
            str(ctx.ports.signers), "--order", str(ctx.root / "flow.json"), "--anchor", anchors["flow.json"],
            "--grant", anchors["grant.json"], "--state", str(ctx.root / "state"), "--repo", str(ctx.repo)]
    if mode != "start":
        require(mode in ("resume", "status"), "invalid-controller-mode")
        argv.append("--" + mode)
    if getattr(ctx.ports, "commission", None) is not None:
        from .oneshot import cage
        argv = cage(ctx.ports.commission, "coordinator", argv)
    env = environment("orca")
    if "proxy" in ctx.config:
        from delivery.native_process import transport_environment
        env["AE_DELIVERY_HTTPS_PROXY"] = transport_environment(ctx)["HTTPS_PROXY"]
    options = dict(cwd=seed.CONTROL, env=env, close_fds=True, stdin=subprocess.DEVNULL)
    if mode != "status":
        require(int(time.time()) < ctx.grant_expires, "expired-private-grant")
    if hasattr(ctx, "supervised") and mode != "status":
        from .relay import run
        result, ctx.watch_failure = run(ctx, argv, options, anchors["flow.json"])
    else:
        with goal_link.commands(None if mode == "status" else ctx.launch_until):
            result = subprocess.run(argv, capture_output=True, **options)
    require(result.returncode >= 0, "controller-interrupted")
    out = frame(result.stdout)
    if result.returncode and out.get("reason") == "flow-busy":
        raise Blocked("intake-or-controller-busy")
    if result.returncode and mode != "status":
        # Keep the original redacted controller refusal even when its reason is not public here.
        book.retain(result.stdout)
        if out.get("reason") == goal_link.UNAVAILABLE:
            raise Blocked(getattr(ctx, "watch_failure", None) or goal_link.UNAVAILABLE)
    if result.returncode and out.get("reason") in STOP_REASONS:
        raise Blocked(out["reason"])
    require(not result.returncode and out.get("ok") is True and out.get("deployment_authorized") is False
            and out.get("issuer_authenticated") is False and out.get("lane") == public.LANE,
            "controller-stopped")
    if mode != "status":
        require(out.get("result") == CLOSED, "incomplete-controller-result")
    return out


def delivery(ctx, permit, book, mode):
    require(mode in ("start", "resume", "status"), "invalid-controller-mode")
    original = reopen(ctx, book)
    approved = custody.lookup(book.ports, book.key, "authorization")
    require(approved == dict(order=original.anchor, grant=original.grant, signer=original.policy["issuer"]),
            "unanchored-policy-grant")
    if mode != "status":
        native.check_run(ctx, permit)
    seed.check_store(book.base / "store", book.base / "hooks")
    require(seed.inspect_source(red_source=ctx.ports.red_source) == ctx.pin, "changed-intake-version")
    if mode == "start":
        require("launch" not in book.rows and set(os.listdir(ctx.root)) == set(original.inputs),
                "existing-controller-state")
        name, value = "launch", dict(anchor=original.anchor, grant=original.grant, repo=original.checkout)
    else:
        launch = book.get("launch")
        require(launch == dict(anchor=original.anchor, grant=original.grant, repo=original.checkout),
                "wrong-controller-binding")
        if "stopped" in book.rows:
            raise Blocked(book.get("stopped")["reason"])
        previous = custody.checkpoint(book, retain=mode == "resume")
        if mode == "resume":
            require("closed" not in book.rows, "controller-already-settled")
            # A local lock alone cannot prove that the old process stopped.
            attempt = next(row for row in reversed(book.rows) if row == "launch" or row.startswith("resume-"))
            proof = custody.lookup(book.ports, book.key, "interruption")
            require(proof == dict(launch=fingerprint(book.get(attempt)), snapshot=fingerprint(previous),
                                  state="interrupted"), "unconfirmed-interruption")
            name, value = "resume-" + fingerprint(proof)[7:], proof
        elif not previous["journals"]:
            return dict(result="controller-initializing")
    if mode != "status":
        # Finish the expensive local and interruption reads before requesting
        # the original head. Never refresh a spent reply by retrying.
        site_link.original(book, permit, read_only=True)
        ctx.grant_expires = original.policy["expires_at"]
        until = ctx.grant_expires * 1000
        if "goal" in permit:
            state = goal_link.check(ctx.ports, permit, "resume" if mode == "resume" else "entrusted",
                                    starting=mode == "start")
            require(state["order"] in (None, original.anchor), goal_link.WRONG)
            ctx.supervised = permit
            preparation = getattr(book, "preparation", None)
            cap = preparation.deadline() if preparation is not None else None
            until = goal_link.earliest(until, cap, state["next_at"])
        # The signed grant can end before the monitor window. Keep it through
        # both journal validation and the actual launch, including an unobserved run.
        ctx.launch_until = book.launch_until = until
        original.active(int(time.time()))
        goal_link.check_deadline(getattr(ctx, "launch_until", None))
        book.save(name, value)
    book.check()
    if mode == "status":
        result = controller(ctx, book, "status")
        if result.get("result") == CLOSED:
            custody.closed(previous)
            return dict(result=CLOSED)
        return dict(result="controller-open")
    policy.guard(ctx.ports, permit, placements=ctx.config["workers"])
    site_link.original(book, permit, read_only=True)
    original.active(int(time.time()))
    goal_link.check_deadline(getattr(ctx, "launch_until", None))
    try:
        outcome = controller(ctx, book, mode)
    except BaseException as failure:
        if isinstance(failure, Blocked) and failure.reason in STOP_REASONS:
            # A known nonzero exit is not an invitation to start a new order.
            book.save("stopped", dict(mode=mode, reason=failure.reason))
        if os.path.lexists(ctx.root / "initializing.json"):
            custody.checkpoint(book, retain=True)
        raise
    after = custody.checkpoint(book, retain=True)
    custody.closed(after)
    book.save("closed", dict(result=CLOSED, reply=fingerprint(outcome)))
    if getattr(ctx, "watch_failure", None):
        raise Blocked(ctx.watch_failure)
    return dict(result=CLOSED)


def run(args):
    if args.action == "import-batch":
        from .supervised import import_bound
        receipt = import_bound(args.trust)
        return dict(result="observer-imported", imported=True, admitted=False, can_return=False,
                    **({"limited_history": True} if "segment" in receipt else {}))
    if args.action == "first-batch":
        from .batch import prepare
        from .transfer import historical
        view = historical(args.trust)
        if view is not None:
            return view
        batch = prepare(args.trust)
        unknown = any(frame(a)["status"] == "unknown" for a in batch.attempts)
        return dict(result="read-original" if unknown else "verified-inputs", imported=False, admitted=False,
                    can_return=False, deliveries=len(batch.deliveries), originals=len(batch.originals),
                    observations=len(batch.observations), attempts=len(batch.attempts), missed=len(batch.missed),
                    **({"limited_history": True} if batch.boundary is not None else {}))
    if args.action == "watch":
        require(0 <= args.wait_ms <= 1_800_000, "usage")
        result = goal_link.early(args)
        return result if result["can_return"] else dict(result, reason="goal-uncovered")
    if args.action == "inspect":
        result = inspect(args.red_source)
        if args.field_input:
            if result["blockers"]:
                raise Blocked(result["blockers"][0])
            pin = seed.inspect_source(red_source=args.red_source)
            require(fingerprint(pin) == result["version"], "changed-intake-version")
            outside(seed.CONTROL, args.field_input)
            result.update(recipe=product.recipe(args.field_input, pin["source"]).digest)
            result["unchecked"].remove("clean-checkout")
        return result
    require(args.trust.is_dir(), "missing-independent-trust")
    if args.action == "foreground":
        from .oneshot import foreground
        return foreground(args)
    if args.action == "import":
        require(args.source.is_dir(), "missing-native-delegation")
    else:
        require(args.home.is_dir(), "missing-intake-home")
    red = getattr(args, "red_source", None)
    outside(seed.CONTROL, args.trust, args.source if args.action == "import" else args.home,
            *([red] if red else []))
    if args.action in ("prepare", "accept", "resume"):
        require(seed.contract(), "unsupported-public-contract")
    if getattr(args, "once", False):
        from .oneshot import connect
        with connect(args) as ports:
            return operate(args, ports)
    ports = Sources(args.trust, origin_only=args.action == "import")
    ports.red_source = red
    if args.action == "import":
        record = ports.read(args.source)
        # The independent origin context can verify a private export against native pages, without
        # the controller or access to any other session, checkout, account or deployment.
        projection = origin.acquire(ports.source, args.source, cursor=record["cursor"])
        require(canonical(record) == canonical(projection["original"])
                and record["decisions"] == projection["current"]["decisions"], "changed-native-decision")
        return dict(result="verified-native-import", admitted=False, current_authority_checked=False)
    return operate(args, ports)


def operate(args, ports):
    ports.authorize_local("coordinator", home=args.home)
    record = ports.read(None)
    permit = policy.admission(ports, record, directory(args.home))
    require(not getattr(args, "require_goal", False) or "goal" in permit, goal_link.WRONG)
    if "goal" in permit and args.action not in ("preflight", "status"):
        with goal_link.returning(lambda event: goal_link.check(ports, permit, event, gate=False)):
            event = "resume" if args.action == "resume" else "entrusted"
            preparation = goal_link.Preparation(ports, permit, event)
            result = authorized(args, ports, record, permit, preparation=preparation)
        # A read-only return observation must not extend preparation. A
        # completed controller has its own checkpoints and closing evidence.
        if result["result"] == "prepared":
            preparation.deadline()
        return result
    return authorized(args, ports, record, permit)


def authorized(args, ports, record, permit, *, preparation=None):
    policy.guard(ports, permit)
    if args.action == "preflight":
        history = custody.check_history(ports, record["key"], permit)
        ctx = context(ports, permit, args.home)
        actual = native.coordinator(ctx, permit)
        if actual is not None and permit["binding"] is None:
            # A repeat preflight may see the run created by the original preparation.
            with custody.registry(args.home, ports, record, permit, read_only=True) as book:
                require("receipt-run" in book.rows and actual == book.get("receipt-run"),
                        "existing-coordinator-binding")
        else:
            require(actual == permit["binding"], "existing-coordinator-binding")
        site = product.recipe(ports.root, permit["pin"]["source"])
        require(site.digest == permit["recipe"], "field-recipe-drift")
        stamp = site_link.screen(ports, permit)
        if history["head"] is not None:
            with custody.registry(args.home, ports, record, permit, read_only=True) as book:
                require(book.reg.get("site") == stamp, site_link.CHANGED)
                site_link.original(book, permit, read_only=True)
        ctx.baseline = dict(index=site.red["index"])
        github.identity(ctx)
        github.verify_red_build(ctx)
        investigation.budget(ctx)
        return dict(result="preflight-only", admitted=False)
    create = args.action in ("prepare", "accept")
    site = None
    if create and not os.path.lexists(args.home / "custody" / record["key"][7:]):
        # A missing field module or occupied coordinator must not consume a new delegation.
        ctx = context(ports, permit, args.home)
        with goal_link.commands(preparation.deadline() if preparation is not None else None):
            require(native.coordinator(ctx, permit) == permit["binding"], "existing-coordinator-binding")
            site = product.recipe(ports.root, permit["pin"]["source"])
        require(site.digest == permit["recipe"], "field-recipe-drift")
    with custody.registry(args.home, ports, record, permit, create=create,
                          read_only=args.action == "status", preparation=preparation) as book:
        ctx = context(ports, permit, book.root)
        site_link.original(book, permit, read_only=args.action == "status" or "launch" in book.rows)
        if "launch" in book.rows:
            if args.action == "resume":
                return delivery(ctx, permit, book, "resume")
            return delivery(ctx, permit, book, "status")
        if args.action == "status":
            if "prepared" in book.rows:
                check_inputs(book, book.get("inputs" if "inputs" in book.rows else "prepared"))
            return dict(result="preparing" if "prepared" not in book.rows else "prepared",
                        pending=any(k.startswith("intent-") and "receipt-" + k[7:] not in book.rows
                                    for k in book.rows))
        book.confirm_goal("resume")
        if args.action == "accept":
            book.save("accept", dict(key=book.key, permit=fingerprint(permit)))
        if book.issued("grant"):
            files, index = reserved(ctx, permit, book)
        else:
            with goal_link.commands(book.check_deadline()):
                site = site or product.recipe(ports.root, permit["pin"]["source"])
            require(site.digest == permit["recipe"], "field-recipe-drift")
            files, index = ready(ctx, permit, site, book)
        if args.action == "prepare" or "accept" not in book.rows:
            site_link.original(book, permit, read_only=True)
            book.check_deadline()
            return dict(result="prepared", admitted=False)
        book.confirm_goal("entrusted")
        seal(ctx, permit, files, index, book)
        return delivery(ctx, permit, book, "start")


def main():
    os.umask(0o077)
    os.environ.update(GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1", GIT_TERMINAL_PROMPT="0")
    try:
        result = run(parse(sys.argv[1:]))
        code = 1 if result.get("reason") == "goal-uncovered" else 0
    except Blocked as error:
        result, code = dict(reason=error.reason), 2 if error.reason == "usage" else 1
        if hasattr(error, "intake_goal"):
            result["goal"] = error.intake_goal
    except BlockingIOError:
        result, code = dict(reason="intake-or-controller-busy"), 1
    except (OSError, KeyError, ValueError, TypeError, IndexError, RecursionError, subprocess.SubprocessError):
        result, code = dict(reason=UNAVAILABLE), 1
    sys.stdout.buffer.write(response_bytes(result, code == 0))
    return code
