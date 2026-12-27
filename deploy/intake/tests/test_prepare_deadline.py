"""A single synthetic clock across the two native contexts and the intake ledger."""
import os
import subprocess
import sys
import time
import unittest
from contextlib import ExitStack, contextmanager, nullcontext
from itertools import product
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

sys.path[:0] = [str(Path(__file__).resolve().parents[i]) for i in (0, 2)]
import test_foreground
import test_goal_deadline
import test_goal_link
import test_native
import test_once
from delivery import native_process, orca
from delivery.common import Blocked, fingerprint as h, sha256
from delivery.flow import frame, wire
from intake import continuity, custody, entry, goal_link, issuer, keeper, native, oneshot, seed, transient


class Preparation(unittest.TestCase):
    @contextmanager
    def trial(self, action, *, other=None, waiting=False):
        # An independent observer publishes the actual journal head for each
        # event. No caller-supplied answer or timer bypasses Peer.respond.
        with ExitStack() as stack:
            case = test_goal_deadline.Deadline()
            stack.callback(case.doCleanups)
            case.setUp()
            case.enroll(other=other, waiting=waiting)
            self.origin, self.t, self.ports, self.due = case.origin, case.t, case.ports, case.due
            self.home = self.t.root / "e"
            self.home.mkdir(mode=0o700)
            self.args = SimpleNamespace(home=self.home, action=action, require_goal=True)
            self.permit = case.permit
            self.permit.update(owner_id=1, github_actor=2, protection="server", through=self.ports.client["through"],
                               pin={"source": {"commit": "1"*40}}, recipe=h("recipe"))
            self.key = self.permit["origin"]["key"]
            self.head = self.first = None
            self.rows, self.writes, self.reads = {}, [], []
            self.next_originals, self.events = [], []
            if other:
                self.other = case.other
            self.change = lambda where: None
            self.ports.registration = dict(id="test", at=self.t.now//1000, prefix="synthetic", site=h("site"))
            site = SimpleNamespace(digest=h("recipe"), red={"index": h("index")})

            def replace(obj, name, value):
                stack.enter_context(patch.object(obj, name, value))

            self.ask = self.ports.ask
            replace(self.ports, "ask", self.route)
            replace(self.ports, "authorize_local", Mock())
            replace(self.ports, "current_site", Mock())
            replace(self.ports, "read", Mock(return_value=self.permit["origin"]))
            replace(entry.policy, "admission", Mock(return_value=self.permit))
            replace(entry.policy, "guard", Mock())
            replace(entry.site_link, "screen", Mock(return_value=h("site")))
            replace(entry.product, "recipe", Mock(return_value=site))
            replace(native, "coordinator", Mock(return_value=self.permit["binding"]))
            replace(entry.investigation, "budget", lambda ctx: self.change("budget") or {})
            replace(entry.investigation, "live", Mock())
            replace(seed, "prepare", self.store)
            replace(seed, "verify_seed", Mock(return_value="2"*40))
            replace(seed, "check_imports", Mock())
            replace(seed, "check_store", lambda *a: self.change("store"))
            self.call = orca.call
            replace(orca, "call", self.native_call)
            replace(native, "invoke", test_goal_link.registration)
            yield

    def release_first(self):
        self.next_originals.append(test_goal_deadline.release_first(self.origin))

    def route(self, action, query):
        if action == "goal-check":
            originals, self.next_originals = self.next_originals, []
            state = self.origin.tick(query["event"], originals)
            self.events.append((query["event"], state))
            if originals:
                self.assertFalse(state["indeterminate"])
                self.assertEqual(state["active"], [self.other])
            self.change("after-tick")
            result = self.ask(action, query)
            self.assertEqual(result["head"], state["head"])
            return result
        self.events.append((action, None))
        if action == "lookup":
            kind = query["kind"]
            self.reads.append(kind)
            self.change(kind)
            if kind == "history":
                return dict(key=self.key, holder=continuity.holder(self.permit), evidence=h("evidence"),
                            enrollment=None, first=self.first, head=self.head, pending=[], checkpoint=None,
                            seal=None, state="registered" if self.head else "unused")
            if kind == "registry":
                return dict(head=self.head)
            if kind == "original":
                raise Blocked("unknown-intake-effect")
        if action == "retain":
            log = keeper.staged_log(self.home / "custody" / self.key[7:])
            self.assertEqual((self.head, log.head), (query["previous"], query["head"]))
            last = log.events[-1]
            self.head = log.head
            self.first = self.first or self.head
            self.rows[last["action"]] = last["data"]["value"]
            self.change(last["action"])
            return dict(head=self.head)
        self.fail(action)

    def store(self, base, *args, **kwargs):
        self.change("seed")
        (base / "store").mkdir(mode=0o700)
        return "2"*40

    def native_call(self, ctx, verb, *args, **kwargs):
        if getattr(ctx, "ports", None) is not self.ports:
            return self.call(ctx, verb, *args, **kwargs)
        self.assertEqual((verb, kwargs["group"]), ("add", "repo"))
        self.writes.append((verb, self.t.now - self.due))
        raise Blocked("unknown-reply")

    def move_at(self, where, delta):
        def change(step):
            if step == where:
                self.t.now = self.due + delta
                self.change = lambda _: None
        self.change = change

    def attempt(self):
        with self.assertRaises(Blocked) as result:
            entry.operate(self.args, self.ports)
        return result.exception.reason

    def test_seed_commit_read_does_not_authorize_a_later_import(self):
        imports = seed.check_imports
        oid, tree, tool = "2"*40, "3"*40, h("tool")
        for mode in ("prepare", "accept"):
            for delta in (-1, 0, 1):
                with self.subTest(mode=mode, delta=delta), self.trial(mode, other="intake"):
                    self.permit["pin"]["source"]["tool"] = tool
                    started = []

                    def run(argv, **kw):
                        self.assertIn("seed", self.rows)
                        if argv[0] == "git":
                            self.assertEqual(argv[-3:], ["--format=%H %T %P", oid, "--"])
                            if not started:
                                self.t.now = self.due + delta
                            started.append("read")
                            return subprocess.CompletedProcess(argv, 0, f"{oid} {tree} {seed.public.RED}\n".encode())
                        self.assertEqual(argv, [sys.executable, "-IBS", "-c", seed._IMPORTS, tool, oid, tree])
                        self.assertLess(self.t.now, int(kw["env"]["AE_INTAKE_IMPORT_UNTIL"]))
                        started.append("import")
                        return subprocess.CompletedProcess(argv, 0)

                    with patch.object(seed, "check_imports", imports), patch.object(subprocess, "run", run), \
                            patch.object(native, "bind", side_effect=Blocked("before-bind")), \
                            patch.dict(os.environ, PATH="/no-programs"):
                        self.assertEqual(self.attempt(), "before-bind" if delta < 0 else goal_link.STALE)
                        self.assertEqual(started, ["read", "import"] if delta < 0 else ["read"])
                        if delta >= 0:
                            saved = self.first, self.rows["seed"]
                            self.args.action = "resume"
                            self.release_first()
                            self.assertEqual(self.attempt(), "before-bind")
                            self.assertEqual((self.first, self.rows["seed"]), saved)
                            self.assertEqual(started, ["read", "read", "import"])
                    self.assertFalse(self.writes)

    def test_import_reply_cannot_hide_an_error_or_start_another_command_at_expiry(self):
        imports = seed.check_imports
        for code, expected in ((0, goal_link.STALE), (75, goal_link.STALE), (1, "unverified-seed-imports")):
            with self.subTest(code=code), self.trial("prepare"):
                self.permit["pin"]["source"]["tool"] = h("tool")

                def finish(argv, **kw):
                    self.assertEqual(int(kw["env"]["AE_INTAKE_IMPORT_UNTIL"]), self.due)
                    self.t.now = self.due
                    return subprocess.CompletedProcess(argv, code)

                with patch.object(seed, "check_imports", imports), patch.object(seed, "revision", return_value=("3"*40, [])), \
                        patch.object(subprocess, "run", finish), patch.dict(os.environ, PATH="/no-programs"), \
                        patch.object(native, "bind", side_effect=AssertionError("expired binding")):
                    self.assertEqual(self.attempt(), expected)
                    self.assertEqual(list(self.rows)[-1], "seed")

    def test_prepare_and_accept_stop_before_expired_registration_and_native_writes(self):
        for mode in ("prepare", "accept"):
            for where in ("history", "budget", "store"):
                for delta in (-1, 0, 1):
                    with self.subTest(mode=mode, where=where, delta=delta), self.trial(mode):
                        self.move_at(where, delta)
                        reason = self.attempt()
                        self.assertEqual(self.t.now, self.due+delta)
                        prior = dict(self.rows)
                        opened = delta < 0 or where != "history"
                        self.assertEqual((self.home / "custody" / "root").exists(), opened)
                        self.assertEqual("open" in prior, opened)
                        self.assertEqual("accept" in prior, opened and mode == "accept")
                        if where == "budget" and delta >= 0:
                            self.assertNotIn("seed", prior)
                        if delta < 0:
                            self.assertEqual(reason, "unknown-reply")
                            self.assertEqual(self.attempt(), "unknown-intake-effect")
                            self.assertEqual(self.reads.count("original"), 1)
                        else:
                            self.assertEqual(reason, goal_link.STALE)
                            self.assertEqual(self.attempt(), "independent-goal-check-unavailable")
                        self.assertEqual(self.rows, prior)
                        self.assertEqual(self.writes, [("add", -1)] if delta < 0 else [])

    def test_preparation_cannot_continue_after_an_intent_or_opening_expires(self):
        for where in ("open", "accept", "seed", "intent-register"):
            with self.subTest(where=where), self.trial("accept"):
                self.move_at(where, 0)
                self.attempt()
                self.assertIn(where, self.rows)
                self.assertEqual(self.writes, [])
                self.assertEqual(list(self.rows)[-1], where)

    def test_retain_may_finish_the_claim_but_cannot_publish_an_expired_accept(self):
        with self.trial("accept"):
            retain = custody.Book.retain

            def slow(book, raw):
                ref = retain(book, raw)
                if "open" in self.rows:
                    self.t.now = self.due
                return ref

            with patch.object(custody.Book, "retain", slow):
                self.assertEqual(self.attempt(), goal_link.STALE)
            self.assertEqual(list(self.rows), ["open"])
            self.assertFalse(self.writes)

    def test_origin_stops_delivering_the_head_or_loses_the_step_during_store_check(self):
        for update in ("withdraw", "pending", "lost"):
            with self.subTest(update=update), self.trial("prepare"):
                def change(step):
                    if step == "store":
                        if update == "withdraw":
                            self.t.fragments.pop("goal-checkpoint", None)
                        elif update == "pending":
                            self.t.fragments["goal-batch"] = wire(dict(self.origin.batch, pending=[h("pending")]))
                        else:
                            self.origin.workers["ctx_1"][1]["observation"]["addressable"] = False
                    if step == "after-tick" and update == "withdraw" and "intent-register" in self.rows:
                        self.t.fragments.pop("goal-checkpoint", None)
                self.change = change
                self.attempt()
                self.assertIn("intent-register", self.rows)
                self.assertEqual(self.writes, [])

    def assert_pending_reopen(self):
        start = len(self.events)
        prior = self.first, self.head, wire(self.rows), self.reads[:], self.writes[:]
        self.assertEqual(self.attempt(), "independent-goal-check-unavailable")
        checks = self.events[start:]
        self.assertEqual([event for event, _ in checks], ["entrusted", "blocked", "before-return"])
        for _, state in checks:
            self.assertEqual(state["pending_coverage"], [self.origin.ref])
            self.assertEqual(state["active"], [self.other])
            self.assertTrue(state["covered"] and state["indeterminate"])
            self.assertFalse(state["can_return"])
        self.assertEqual((self.first, self.head, wire(self.rows), self.reads, self.writes), prior)

    def test_expired_view_only_reopens_with_an_eligible_current_assignment(self):
        for stage, released in product(("intake", "other"), (False, True)):
            with self.subTest(stage=stage, released=released), self.trial("prepare", other=stage):
                self.move_at("budget", 0)
                self.assertEqual(self.attempt(), goal_link.STALE)
                original = self.first
                self.assertTrue(original)
                self.assertEqual(self.t.now, self.due)
                self.assertEqual(list(self.rows), ["open"])
                self.assertEqual(self.writes, [])
                if not released:
                    self.assert_pending_reopen()
                    continue
                self.release_first()
                if stage == "intake":
                    self.assertEqual(self.attempt(), "unknown-reply")
                    self.assertEqual(self.attempt(), "unknown-intake-effect")
                    self.assertEqual(self.writes, [("add", 0)])
                    self.assertEqual(self.reads.count("original"), 1)
                else:
                    self.assertEqual(self.attempt(), "goal-not-available")
                    self.assertEqual(self.writes, [])
                self.assertEqual(self.first, original)

    def test_late_release_must_come_from_the_owner(self):
        with self.trial("prepare", other="intake"):
            self.move_at("budget", 0)
            self.assertEqual(self.attempt(), goal_link.STALE)
            original = self.first
            self.assertTrue(original)
            self.assertEqual(self.t.now, self.due)
            proof = test_goal_deadline.release_first(self.origin)
            wrong = self.t.record("released", ref=self.origin.ref, reason="resolved",
                                  by=self.origin.seat["session"])
            with self.assertRaisesRegex(Blocked, "wrong-goal-release"):
                self.origin.tick("entrusted", [wrong])
            self.t.now += 1
            self.assert_pending_reopen()
            self.next_originals.append(proof)  # Recorded at D, first delivered at D+1.
            self.assertEqual(self.attempt(), "unknown-reply")
            self.assertEqual(self.attempt(), "unknown-intake-effect")
            self.assertEqual(self.writes, [("add", 1)])
            self.assertEqual(self.reads.count("original"), 1)
            self.assertEqual(self.first, original)

    def test_late_success_is_recorded_before_refusing_further_work(self):
        for released in (False, True):
            with self.subTest(released=released), self.trial("accept", other="intake"):
                self.check_late_success(released)

    def check_late_success(self, released):
        reads = []

        def call(ctx, verb, *args, **kwargs):
            if getattr(ctx, "ports", None) is not self.ports:
                return self.call(ctx, verb, *args, **kwargs)
            if verb == "show":
                reads.append(verb)
                raise Blocked("reading-prior-registration")
            self.assertEqual(verb, "add")
            self.writes.append(verb)
            self.t.now = self.due
            return {}

        with patch.object(orca, "call", call):
            self.assertEqual(self.attempt(), goal_link.STALE)
            self.assertIn("receipt-register", self.rows)
            self.assertTrue(self.first)
            self.assertEqual((self.t.now, self.writes, reads), (self.due, ["add"], []))
            saved = self.first, self.head, wire(self.rows["receipt-register"])
            if released:
                self.release_first()
                self.assertEqual(self.attempt(), "reading-prior-registration")
            else:
                self.assert_pending_reopen()
        self.assertEqual(reads, ["show"] if released else [])
        self.assertEqual((self.first, self.head, wire(self.rows["receipt-register"])), saved)
        self.assertEqual(self.writes, ["add"])
        self.assertNotIn("intent-slot-implementation", self.rows)

    def test_deadline_or_role_cannot_be_relabelled_on_the_same_head(self):
        with self.trial("accept"):
            check = goal_link.Preparation(self.ports, self.permit, "entrusted")
            state = check.state.copy()
            for delta in (dict(next_at=self.due+1), dict(next_at=None, can_return=False),
                          dict(session=h("different")), dict(head=h("new"), run=h("different"))):
                with patch.object(self.ports, "ask", return_value=dict(state, **delta)), self.assertRaises(Blocked):
                    check.confirm()
            with patch.object(self.ports, "ask", return_value=state):
                self.assertEqual(check.confirm(), self.due)
                with self.assertRaises(Blocked):
                    check.confirm("resume")
            with patch.dict(self.permit, goal=h("other")), self.assertRaises(Blocked):
                check.deadline()
            self.t.now = self.due
            with patch.object(self.ports, "ask", side_effect=AssertionError("no refresh")), self.assertRaises(Blocked):
                check.confirm()

    def test_an_admitted_order_cannot_become_a_fresh_registration(self):
        with self.trial("accept"):
            answer = self.route

            def changed(action, query):
                result = answer(action, query)
                if action == "goal-check" and not self.reads:
                    return dict(result, order=h("existing"))
                return result

            with patch.object(self.ports, "ask", changed):
                self.assertEqual(self.attempt(), "goal-already-admitted")
            self.assertFalse((self.home / "custody").exists())
            self.assertEqual(self.writes, [])

    def test_holder_wait_does_not_authorize_preparation_before_or_after_expiry(self):
        with self.trial("prepare", waiting=True):
            with patch.object(goal_link.goal.native, "probe", return_value=True):
                self.assertEqual(self.attempt(), "goal-not-available")
                self.t.now = self.due
                self.assertEqual(self.attempt(), "independent-goal-check-unavailable")
            self.assertFalse(self.rows or self.writes)

    def test_original_found_at_expiry_is_retained_without_a_second_registration(self):
        with self.trial("accept", other="intake"):
            self.assertEqual(self.attempt(), "unknown-reply")
            self.assertIn("intent-register", self.rows)

            def find(action, query):
                if action == "lookup" and query["kind"] == "original":
                    self.t.now = self.due
                    intent = self.rows["intent-register"]
                    return dict(operation=h(intent), outcome="done", original=intent["inputs"])
                return self.route(action, query)

            with patch.object(self.ports, "ask", find):
                self.assertEqual(self.attempt(), goal_link.STALE)
            self.assertEqual(self.rows["receipt-register"], self.rows["intent-register"]["inputs"])
            self.assertNotIn("intent-slot-implementation", self.rows)
            self.assertEqual(self.writes, [("add", -25)])

    def test_all_five_workspaces_and_detachment_check_after_local_verification(self):
        roles = list(native.policy.ROLES)
        for stop in [*roles, "detach"]:
            with self.subTest(stop=stop), self.trial("prepare"):
                api = test_native.NativeTests()
                api.home, api.oid, api.main, api.lose = self.home, "2"*40, None, None
                api.created, api.work = [], {}
                self.permit["models"] = [{k: w[k] for k in ("agent", "model", "effort")}
                                         for w in test_native.workers().values()]
                action = "intent-detach" if stop == "detach" else "intent-slot-" + stop

                def call(ctx, *args, **kwargs):
                    if getattr(ctx, "ports", None) is self.ports:
                        return api.call(ctx, *args, **kwargs)
                    return self.call(ctx, *args, **kwargs)

                def check(*args):
                    if action in self.rows:
                        self.t.now = self.due

                def read(path, cmd, *args):
                    if len(args) == 2 and args[0] == "HEAD":
                        return ((api.oid + "\n") * 2).encode()
                    return api.git(path, cmd, *args)

                admin = self.home / ("checkout-" + self.key[7:]) / "store/.git/worktrees/implementation"
                with patch.object(orca, "call", call), patch.object(orca, "git", read), \
                        patch.object(native, "git", read), patch.object(native, "checkout_gitdir", return_value=admin), \
                        patch.object(seed, "check_store", check), patch.object(seed, "files", return_value={}), \
                        patch.object(seed, "verify_checkout"), patch.object(seed, "run_git",
                            side_effect=AssertionError("no checkout")):
                    self.assertEqual(self.attempt(), goal_link.STALE)
                self.assertEqual(api.created, ["register", *roles[:roles.index(stop) if stop in roles else len(roles)]])
                self.assertEqual(list(self.rows)[-1], action)

    def test_seed_staging_cannot_publish_after_a_long_copy(self):
        build_store = seed.prepare
        with self.trial("prepare"):
            def late(*args, **kwargs):
                self.t.now = self.due
            with patch.object(seed, "build", late), patch.object(seed, "prepare", build_store):
                self.assertEqual(self.attempt(), goal_link.STALE)
            self.assertFalse((self.home / ("checkout-" + self.key[7:]) / "store").exists())
            self.assertNotIn("seed", self.rows)

    def test_program_hashing_may_spend_the_last_millisecond_or_lose_authority_before_spawn(self):
        for change in ("expire", "pending"):
            with self.subTest(change=change), self.trial("accept"):
                def program(*args):
                    if change == "expire":
                        self.t.now = self.due
                    else:
                        self.t.fragments["goal-batch"] = wire(dict(self.origin.batch, pending=[h("pending")]))
                    return "/synthetic/orca"

                with patch.object(native, "invoke", native_process.invoke), \
                        patch.object(native_process, "program", program), \
                        patch.object(native_process.subprocess, "run", side_effect=AssertionError("no spawn")):
                    reason = self.attempt()
                    self.assertEqual(reason, goal_link.STALE if change == "expire" else "independent-goal-check-unavailable")
                self.assertIn("intent-register", self.rows)
                self.assertNotIn("receipt-register", self.rows)

    def test_last_registration_reply_can_shorten_the_spawn_window(self):
        book = SimpleNamespace(preparation=object(), check_deadline=lambda: 99, confirm_goal=lambda: 42)

        def delayed(ctx, name, argv, *, timeout, issue):
            issue()
            clock.return_value = 42
            sys.audit("subprocess.Popen", "synthetic", argv, None, None)
            self.fail("expired registration")

        with patch.object(goal_link.goal, "now_ms", return_value=41) as clock, \
                patch.object(native, "invoke", delayed), self.assertRaisesRegex(Blocked, goal_link.STALE):
            native.register(None, book, "repo", "add")
        sys.audit("subprocess.Popen", "synthetic", [], None, None)  # reconciliation remains available

    def test_policy_reservation_is_not_a_timeless_authorization_to_sign(self):
        with self.trial("accept"):
            holder = SimpleNamespace(sign_reserved=Mock(side_effect=AssertionError("no signer")))
            archive = self.t.root / "archive"
            archive.mkdir(mode=0o700)
            raw = wire(dict(issued_at=self.t.now//1000, expires_at=self.t.now//1000+20))
            options = dict(archive=archive, ports=self.ports, home=self.home, permit=self.permit, holder=holder)
            with patch.object(issuer, "_signable", return_value=({}, raw)), \
                    patch.object(self.ports, "current", side_effect=lambda *_: setattr(self.t, "now", self.due)):
                with self.assertRaisesRegex(Blocked, goal_link.STALE):
                    issuer.issue(dict(key=self.key), **options)
                with self.assertRaisesRegex(Blocked, "unconfirmed-policy-reservation"):
                    issuer.issue(dict(key=self.key), **options)
            holder.sign_reserved.assert_not_called()
            self.assertTrue((archive / self.key[7:] / "intent").exists())

    def test_policy_grant_expiry_cannot_be_extended_by_the_goal_reply(self):
        with self.trial("accept"):
            archive = self.t.root / "archive"
            archive.mkdir(mode=0o700)
            holder = issuer.Holder(self.ports, None, self.home, archive, self.permit)
            grant = dict(issued_at=int(time.time()), expires_at=int(time.time())+1, order=h("order"))
            approved = dict(self.permit, version=h(self.permit["pin"]))

            def delayed(*args, **kwargs):
                self.t.now = grant["expires_at"] * 1000
                return dict(next_at=self.t.now+100)

            with patch.object(self.ports, "current"), patch.object(issuer, "rules", return_value=approved), \
                    patch.object(entry.site_link, "reserved"), patch.object(goal_link, "check", delayed):
                with patch.object(self.t, "now", self.t.now), self.assertRaisesRegex(Blocked, "expired-preparation"):
                    holder.before_use(grant)
                with patch.object(issuer, "_signable", return_value=({}, wire(grant))), \
                        self.assertRaisesRegex(Blocked, "expired-investigation"):
                    issuer.issue(dict(key=self.key), archive=archive, ports=self.ports, home=self.home,
                                 permit=self.permit, holder=holder)
            self.assertEqual(list(archive.iterdir()), [])


class Enrollment(unittest.TestCase):
    """Use the existing dummy device. It rejects all external program calls."""
    def setUp(self):
        self.case = test_once.EnrollmentTests()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.tick = self.case.activate(patch.object(goal_link.goal, "now_ms", return_value=99))
        self.due = 100

    def expire(self, *_):
        self.tick.return_value = self.due

    def test_history_can_exhaust_the_authentic_parent_window_before_reservation(self):
        case = self.case
        history = continuity.foreground

        def slow(comm):
            receipt = history(comm)
            self.expire()
            return receipt

        with patch.object(continuity, "foreground", slow), self.assertRaisesRegex(Blocked, goal_link.STALE):
            transient.provision(case.mon, "prepare", case.invoke, next_at=self.due)
        self.assertEqual(list(case.paths["monitor"].iterdir()), [])
        self.assertFalse(case.device.calls)

    def test_expiry_in_the_policy_child_does_not_repeat_a_reserved_request(self):
        case = self.case
        invoke = Mock(side_effect=lambda request, *, original:
                      transient.enrollment(case.signer, request, original=original, next_at=self.due))
        sync = transient.sync

        def slow(path):
            sync(path)
            if path == case.device.location:
                self.expire()

        with patch.object(transient, "sync", slow), self.assertRaisesRegex(Blocked, goal_link.STALE):
            transient.provision(case.mon, "accept", invoke, next_at=self.due)
        self.assertFalse(case.device.calls)
        with self.assertRaises((Blocked, FileNotFoundError)):
            transient.provision(case.mon, "resume", invoke, next_at=self.due+1)
        self.assertEqual([call.kwargs["original"] for call in invoke.call_args_list], [False, True])
        self.assertFalse(case.device.calls)

    def test_late_enrollment_proof_is_archived_but_does_not_start_the_next_step(self):
        case = self.case

        def slow(request, *, original):
            result = case.invoke(request, original=original)
            self.expire()
            return result

        with self.assertRaisesRegex(Blocked, goal_link.STALE):
            transient.provision(case.mon, "prepare", slow, next_at=self.due)
        ticket = transient.provision(case.mon, "resume", Mock(side_effect=AssertionError("no replay")),
                                     next_at=self.due+1)
        self.assertEqual(transient.validate(case.mon, ticket["request"])["key"], case.mon.key)
        self.assertEqual([name for name, _ in case.device.calls], [None, transient.POSSESSION])

    def test_final_policy_recheck_before_using_the_bound_material(self):
        case = self.case
        ticket = transient.provision(case.mon, "accept", case.invoke, next_at=self.due)
        key = case.mon.key
        slot = case.paths[transient.POLICY] / key[7:]
        slot.mkdir(mode=0o700)
        signer = sha256(test_once.FAKE)
        ports = SimpleNamespace(commission=case.signer, registration=ticket["request"]["registration"],
                                public_anchor=Mock(return_value=(None, test_once.FAKE)), keys={transient.POLICY: signer})
        now = int(time.time())
        raw = wire(dict(issuer=signer, issued_at=now, expires_at=now+60))
        (slot / "grant.json").write_bytes(raw)
        with patch.object(case.signer, "recheck", side_effect=self.expire), self.assertRaisesRegex(Blocked, goal_link.STALE):
            transient.sign_grant(ports, key, slot, raw, next_at=self.due)
        self.assertTrue((slot / "signing").exists())
        self.assertEqual([name for name, _ in case.device.calls], [None, transient.POSSESSION])

    def test_only_the_authenticated_parent_supplies_the_enrollment_limit(self):
        for role in (oneshot.MONITOR, oneshot.POLICY):
            for limit, accepted in (({}, False), (dict(next_at=None), False), (dict(next_at=False), False),
                                    (dict(next_at=10**18), False), (dict(next_at=100), False), (dict(next_at=101), True)):
                with self.subTest(role=role, limit=limit), ExitStack() as stack:
                    comm = test_foreground.window(role)
                    comm.policy.update(goal=h("link"))
                    comm.attach = Mock()
                    hello = dict(members=dict(origin=dict(pid=os.getppid())), proof=comm.proof, action="prepare", **limit)
                    self.tick.return_value = 99
                    stack.enter_context(patch.object(oneshot.os, "set_inheritable"))
                    stack.enter_context(patch.object(oneshot.socket, "socket", return_value=MagicMock()))
                    stack.enter_context(patch.multiple(oneshot, Commission=Mock(return_value=comm),
                        peer_pid=Mock(return_value=os.getppid()), send=Mock(), receive=Mock(return_value=hello),
                        channels_for=Mock(side_effect=self.expire)))
                    enroll = stack.enter_context(patch.object(oneshot, "enroll_child", side_effect=Blocked("sentinel")))
                    with self.assertRaises(Blocked):
                        oneshot.child([role, "99", "/synthetic"])
                    self.assertEqual(enroll.called, accepted)
                    if accepted:
                        self.assertEqual(enroll.call_args.kwargs["next_at"], 101)

    def test_parent_carries_its_own_deadline_only_to_the_two_enrollment_roles(self):
        comm = test_foreground.window("origin")
        comm.policy.update(goal=h("link"))
        comm.watch = Mock()
        selection = dict(action="accept", authority=comm.authority, binding=comm.binding, challenge=h("challenge"))
        sent = {}

        def receive(peer):
            if peer == oneshot.MONITOR:
                raise Blocked("before-ticket")
            if "members" not in sent[peer]:
                return selection
            return oneshot.confirm(comm, sent[peer])

        def spawn(_, role):
            return nullcontext((os.getpid()+oneshot.CHILDREN.index(role)+2, role))

        with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=test_foreground.SESSION, clear=True), \
                patch.object(oneshot, "peer_pid", return_value=os.getpid()+1), \
                patch.object(oneshot, "spawn", spawn), patch.object(oneshot, "receive", receive), \
                patch.object(oneshot, "send", sent.__setitem__), patch.object(oneshot, "transmit"), \
                patch.object(oneshot.socket, "socketpair", side_effect=lambda: (MagicMock(), MagicMock())), \
                patch.object(oneshot.origin, "resolve", return_value=comm.proof):
            cap = comm.policy["through"] * 1000
            for due, limit in ((self.due, self.due), (cap+1, cap), (None, cap)):
                comm.watch.gate = Mock(return_value=due)
                sent.clear()
                with self.subTest(due=due), self.assertRaisesRegex(Blocked, "before-ticket"):
                    oneshot.supervise(comm, "coordinator", dict(session=test_foreground.SESSION))
                self.assertEqual({role: row["next_at"] for role, row in sent.items() if "next_at" in row},
                                 {oneshot.POLICY: limit, oneshot.MONITOR: limit})
                comm.watch.gate.assert_called_once_with("resume")
