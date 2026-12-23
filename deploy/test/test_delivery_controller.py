"""Synthetic providers only. No live services, secrets, sockets outside the order or remote Git."""
import copy
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, quote

from delivery_support import sha, step
import test_delivery_flow as existing
from delivery import controller, github, native_process, operations, orca, private_order
from delivery.common import Blocked, decode, fingerprint, sha256
from delivery.field_port import FIELD_ACTIONS, field_result
from delivery.flow import wire
from delivery.journal import locked
from delivery.private_order import ACTIONS, JOBS, WORKFLOW, PrivateOrder, folder, put


def uid(n):
    return "00000000-0000-4000-8000-%012d" % n


def iso(at):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at))


def config():
    workers = {role: dict(worktree="sample::/example/" + role, instance=uid(i), agent="codex",
                          model="model-" + role, effort="high")
               for i, role in enumerate(("implementation", "first", "second", "validator", "judge"), 1)}
    return dict(version=1, repository_id=100, github_actor=101, owner_id=102,
                branch="ae-private/sample-request/candidate",
                integration="ae-private/sample-request/integration", protection="server",
                default=dict(ref="trunk", commit="f" * 40),
                paths=["docs/sample"], repairs=1, run="run_sample", generation=2,
                coordinator="orca_session_id:" + uid(100), workers=workers,
                binaries={k: sha("program " + k) for k in ("gh", "git", "orca")},
                requirement=sha("requirement"), field=sha("field"),
                field_actors={k: sha("field role " + k) for k in FIELD_ACTIONS},
                local=dict(runtime="colima", name="ae-private-example1", volume="ae-private-example1-data",
                           network="ae-private-example1-net", data="synthetic"))


def grant(order, anchor):
    c = order["control"]
    return dict(version=1, mode="private-rehearsal", method="policy", issuer=order["authority"],
                decision="authorize", order=anchor, scm=order["scm"], repository_id=c["repository_id"],
                owner_id=c["owner_id"], github_actor=c["github_actor"],
                branch=c["branch"], default=c["default"], integration=c["integration"], isolation=sha("isolation"),
                protection=c["protection"], main=order["main"], target=order["intent"]["target"],
                source=order["source"], local=c["local"], issued_at=int(time.time()) - 60,
                expires_at=int(time.time()) + 3600, actions=sorted(ACTIONS),
                rounds=[sha("round-0"), sha("round-1")])


def isolation(policy):
    scope = {k: policy[k] for k in private_order.ISOLATION_SCOPE}
    return dict(scope, version=1, inspector=sha("inspector"), checked_at=policy["issued_at"] - 1,
                expires_at=policy["expires_at"], originals={k: sha(k) for k in private_order.INVESTIGATIONS})


def investigations(index):
    scope = {k: index[k] for k in private_order.ISOLATION_SCOPE}
    samples = dict(idle=dict(default=index["default"], active_writers=[], active_runs=[],
                             exclusive_actor=101, through=index["expires_at"]),
                   applications=dict(complete=True, events="all",
                                     effective_apps=[], repository_hooks=[], organization_hooks=[], other_workflows=[]),
                   billing=dict(owner_id=102, period_start=index["checked_at"] - 3600, period_end=index["expires_at"],
                                runner="ubuntu-latest", included=600, used=100, reserved=50,
                                by_job=dict(private_order.CI_MINUTES), paid_overage=False, extra_cost=0))
    return {k: dict(version=1, kind=k, source="github.com", scope=fingerprint(scope), inspector=index["inspector"],
                    at=index["checked_at"], reference="sample-" + k, original=sha("private " + k), data=v)
            for k, v in samples.items()}


def request(ctx, action="pr-ci"):
    scope = {k: ctx.order[k] for k in ("id", "version", "scm", "source", "main", "authority", "node", "release")}
    scope.update(attempt=0, anchor=ctx.anchor, grant=ctx.grant, control=fingerprint(ctx.config),
                 start=sha("start"), base=ctx.order["intent"]["base"], repo=ctx.checkout,
                 lane="private", target=ctx.policy["target"], candidate="c" * 40, tree="d" * 40)
    return dict(scope=scope, previous=sha("previous"), nonce=sha(action), manual=False, v1=sha("v1"),
                until=None, action=action, arguments={})


def permit(ctx, req):
    now = int(time.time())
    return dict(request=fingerprint(req), actor=ctx.actor(req["action"]), issuer=ctx.policy["issuer"],
                decision="authorize", method="policy", issued_at=now, expires_at=now + 180,
                evidence=sha("permission"))


def simple_order():
    return dict(version=1, id="sample", scm="example/project", main="a" * 40,
                authority=sha("issuer"), source=dict(commit="a" * 40, tree="b" * 40,
                                                       tool=sha("tool"), criteria=sha("criteria")),
                release="v1.0.0-preview.2", node="sample", intent=dict(target=dict(context="test"),
                                                                    base="a" * 40), control=config())


class Controls(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.ctx = ctx = object.__new__(PrivateOrder)
        ctx.location, ctx.home, ctx.root = sha("root"), folder(root / "native"), root
        folder(ctx.home / "jobs")
        ctx.order = simple_order()
        ctx.config = ctx.order["control"]
        ctx.anchor, ctx.grant, ctx.checkout = sha("anchor"), sha("grant"), sha("checkout")
        ctx.policy = grant(ctx.order, ctx.anchor)
        ctx.isolation = isolation(ctx.policy)
        ctx.guard = lambda: None
        ctx.runner = lambda: None
        self.req = request(ctx)
        self.auth = permit(ctx, self.req)

    def test_exact_private_grant_and_local_scope(self):
        c, ctx = self.ctx.config, self.ctx
        private_order.validate_control(c, ctx.order["scm"])
        private_order.verify_grant(ctx.policy, ctx.order, ctx.anchor)
        for key, bad in (("mode", "production"), ("method", "human"), ("decision", "reject"),
                         ("repository_id", 999), ("branch", "main"), ("issuer", sha("someone")),
                         ("integration", "trunk"), ("protection", "ignore"), ("default", {}),
                         ("source", {}), ("main", "b" * 40), ("order", sha("other")),
                         ("local", {}), ("target", {}), ("actions", ["publish"]), ("actions", ["exec"]),
                         ("actions", sorted(ACTIONS - {"main-ci"})),
                         ("expires_at", int(time.time()) + 86400)):
            with self.subTest(key=key), self.assertRaises(Blocked):
                private_order.verify_grant(dict(ctx.policy, **{key: bad}), ctx.order, ctx.anchor)
        for change in (dict(run="--other"), dict(repairs=3), dict(paths=[".github/workflows/ci.yml"]),
                       dict(paths=["docs/../deploy/ae-delivery"]), dict(branch="main"), dict(command="id"),
                       dict(integration=c["branch"]), dict(integration="trunk"), dict(protection="bypass"),
                       dict(default=dict(ref=c["integration"], commit="f" * 40)),
                       dict(integration="ae-private/other-order/integration"),
                       dict(local=dict(c["local"], runtime="remote")),
                       dict(local=dict(c["local"], volume="old-volume")),
                       dict(local=dict(c["local"], data="copy"))):
            with self.subTest(change=change), self.assertRaises(Blocked):
                private_order.validate_control(dict(c, **change), ctx.order["scm"])
        for key in ("instance", "model", "worktree"):
            damaged = copy.deepcopy(c)
            damaged["workers"]["first"][key] = damaged["workers"]["second"][key]
            with self.assertRaises(Blocked):
                private_order.validate_control(damaged, ctx.order["scm"])
        for role in ("first", "second"):
            damaged = copy.deepcopy(c)
            damaged["workers"]["validator"]["model"] = damaged["workers"][role]["model"]
            with self.assertRaises(Blocked):
                private_order.validate_control(damaged, ctx.order["scm"])

    def test_isolation_has_independent_scope_and_no_charge(self):
        grant = self.ctx.policy
        row = isolation(grant)
        private_order.verify_isolation(row, grant)
        for changes in (dict(inspector=grant["issuer"]), dict(checked_at=grant["issued_at"] + 1),
                        dict(expires_at=grant["expires_at"] - 1), dict(originals={}), dict(owner_id=999),
                        dict(default={}), dict(source={}), dict(order=sha("other")),
                        dict(scm="other/project"),
                        dict(integration="ae-private/other-order/integration"), dict(branch="trunk")):
            with self.subTest(changes=changes), self.assertRaises(Blocked):
                private_order.verify_isolation(dict(row, **changes), grant)

    def test_admission_refuses_unverifiable_apps_and_missing_free_quota(self):
        index = self.ctx.isolation
        samples = investigations(index)
        for k, receipt in samples.items():
            private_order.verify_investigation(receipt, k, index)
            for bad in (dict(scope=sha("other")), dict(inspector=sha("other")), dict(source="fixture"),
                        dict(at=index["checked_at"] + 1), dict(reference=""), dict(original="missing")):
                with self.subTest(k=k, bad=bad), self.assertRaises(Blocked):
                    private_order.verify_investigation(dict(receipt, **bad), k, index)
        for k, changes in (
                ("idle", dict(active_writers=[101])), ("idle", dict(active_runs=[1])),
                ("idle", dict(exclusive_actor=102)), ("idle", dict(through=index["expires_at"]-1)),
                ("applications", dict(complete=False)), ("applications", dict(effective_apps=[1])),
                ("applications", dict(organization_hooks=["pending"])), ("applications", dict(events=["push"])),
                ("applications", dict(other_workflows=["external"])), ("billing", dict(included=0)),
                ("billing", dict(used=None)), ("billing", dict(extra_cost=1)), ("billing", dict(owner_id=99)),
                ("billing", dict(reserved=101)), ("billing", dict(paid_overage=True)), ("billing", dict(by_job={})),
                ("billing", dict(by_job=dict.fromkeys(JOBS, 1))),
                ("billing", dict(period_end=index["expires_at"]-1))):
            with self.subTest(k=k, changes=changes), self.assertRaises(Blocked):
                receipt = samples[k]
                private_order.verify_investigation(dict(receipt, data=dict(receipt["data"], **changes)), k, index)

    def test_fence_survives_crash_duplicate_and_out_of_order(self):
        ctx, req, approval = self.ctx, self.req, self.auth
        with operations.ledger(ctx, "executor", create=True) as log:
            queue = operations.Queue(ctx, log)
            ack = queue.enqueue(req, approval)
            self.assertEqual(ack, queue.enqueue(req, approval))
            with self.assertRaises(Blocked):
                queue.enqueue(req, dict(approval, evidence=sha("new")))
            other = request(ctx, "open-pr")
            with self.assertRaises(Blocked):
                queue.enqueue(other, permit(ctx, other))
            with self.assertRaises(BlockingIOError), operations.ledger(ctx, "executor"):
                pass
            with patch.object(operations, "check_source"):
                with self.assertRaises(Blocked):
                    queue.last.issue("push")
                self.assertTrue(queue.last.issue("observe"))
                prefix = SimpleNamespace(events=log.events[:-1])
                rolled_back = operations.Queue(ctx, prefix)
                with self.assertRaisesRegex(Blocked, "unconfirmed-effect"):
                    rolled_back.last.issue("observe")
            queue.last.event("github-actions", "one", {"run": 1})
            queue.last.event("github-actions", "one", {"run": 1})
            with self.assertRaisesRegex(Blocked, "native-event-conflict"):
                queue.last.event("github-actions", "one", {"run": 2})
        with operations.ledger(ctx, "executor") as log:
            restored = operations.Queue(ctx, log)
            self.assertFalse(restored.last.issue("observe"))
            self.assertEqual(restored.lookup(ack["request"], ack["approval"]), ack)
            self.assertEqual(restored.lookup(sha("unknown"), ack["approval"]), {"waiting": sha("unknown")})
            with self.assertRaises(Blocked):
                restored.lookup(ack["request"], sha("other"))
            outcome = dict(request=ack["request"], approval=ack["approval"], actor=ack["actor"],
                           data={}, started_at=ack["at"], at=ack["at"], outcome="unknown", evidence=sha("missing"))
            restored.last.write("terminal", outcome)
            with self.assertRaises(Blocked):
                restored.last.write("terminal", dict(outcome, outcome="done"))
        with operations.ledger(ctx, "executor") as log:
            restored = operations.Queue(ctx, log)
            self.assertEqual(restored.lookup(ack["request"], ack["approval"]), outcome)
            with self.assertRaises(Blocked):
                restored.enqueue(other, permit(ctx, other))

    def test_wrong_order_approval_and_expired_effect(self):
        ctx = self.ctx
        for key, value in (("anchor", sha("other")), ("lane", "test"), ("target", {}), ("source", {}),
                           ("control", sha("fake")), ("grant", sha("other")), ("attempt", 2)):
            with self.subTest(key=key), self.assertRaises(Blocked):
                ctx.check(dict(self.req, scope=dict(self.req["scope"], **{key: value})))
        for name in ("request", "actor", "issuer", "method", "decision"):
            with self.assertRaises(Blocked):
                operations.validate_permit(ctx, self.req, dict(self.auth, **{name: sha("x")}), int(time.time()))
        with self.assertRaises(Blocked):
            operations.validate_permit(ctx, self.req, self.auth, self.auth["expires_at"])

    def test_terminal_after_900_seconds_keeps_actual_start(self):
        at = self.auth["issued_at"]
        job = SimpleNamespace(request=dict(action="build"), accepted=dict(at=at), approval=self.auth)
        original = dict(outcome="done", started_at=at, at=at + 2000, evidence=sha("field"), data={})
        self.assertEqual(field_result(job, original), original)
        self.assertIsNone(field_result(job, None))
        for changes in (dict(started_at=at + 300), dict(outcome="accepted"), dict(command="id")):
            with self.assertRaises(Blocked):
                field_result(job, dict(original, **changes))

    def test_controller_cannot_mix_external_channels_files_or_fixtures(self):
        args = dict(grant=sha("independent"), head=None, status=False, resume=False,
                    authority_fd=None, adapter_fd=None, record=None, seal=None,
                    max_steps=64, timeout=180)
        for option in (dict(authority_fd=4), dict(adapter_fd=5), dict(record="file"), dict(grant=None),
                       dict(seal=sha("test")), dict(timeout=901)):
            with self.subTest(option=option), self.assertRaisesRegex(Blocked, "usage"):
                controller.control(SimpleNamespace(**dict(args, **option)))
        with self.assertRaisesRegex(Blocked, "unapproved-native-request"):
            self.ctx.check(dict(self.req, manual=True))
        with self.assertRaisesRegex(Blocked, "unapproved-native-request"):
            self.ctx.check(dict(self.req, action="publish"))
        self.ctx.policy["actions"].remove("pr-ci")
        with self.assertRaisesRegex(Blocked, "unapproved-native-request"):
            self.ctx.check(self.req)

    def test_gate_issues_no_permission_or_write_from_untrusted_notification(self):
        with operations.ledger(self.ctx, "executor", create=True) as log:
            queue = operations.Queue(self.ctx, log)
            queue.enqueue(self.req, self.auth)
            job = queue.last
            job.event("github-actions", "unrelated", dict(order=sha("foreign"), outcome="success"))
            self.assertFalse(job.issued)
            self.assertIsNone(job.terminal)
            with self.assertRaises(Blocked):
                job.retain("../escape", b"bytes")
            job.retain("event", b"original")
            with self.assertRaises(Blocked):
                job.retain("event", b"substitute")
            (job.path / "event").write_bytes(b"changed")
        with operations.ledger(self.ctx, "executor") as log, self.assertRaisesRegex(Blocked, "native-original-conflict"):
            operations.Queue(self.ctx, log, read_only=True)

    def test_untouched_message_bytes_and_ambiguous_mail(self):
        msg = b'{ "type": "worker_done", "body": "quoted } ] ,", "id": "msg_sample" }'
        raw = b'{"ok":true,"result":{"messages":[\n' + msg + b',\n' + msg + b']}}'
        self.assertEqual([m for _, m in orca.raw_messages(raw)], [msg, msg])
        with self.assertRaises(Blocked):
            list(orca.raw_messages(raw.replace(b'"id":', b'"id":0,"id":')))
        row = dict(from_handle="structworker_" + uid(1), run_id="run_one", to_handle="run:run_two",
                   payload={}, id="msg_sample")
        with self.assertRaises(Blocked):
            orca.worker_message(row)

    def test_validator_needs_its_own_admitted_runtime_and_process(self):
        ctx, now = self.ctx, int(time.time())
        settings = ctx.config["workers"]["validator"]
        native = dict(source="admitted", model=settings["model"], effort=settings["effort"])
        runtime = dict(native)
        options = dict(agent=settings["agent"], runtime=runtime)
        sender, inc = "structworker_" + uid(87), "structured:" + uid(78)
        task = dict(id="task_new", dispatch_id="ctx_new", assignee_handle=sender)
        show = dict(coordinatedFrom=None,
                    dispatch=dict(id="ctx_new", taskId="task_new", runId=ctx.config["run"],
                                  assigneeHandle=sender, processIncarnation=inc,
                                  hostScope=dict(kind="local", hostId="local"), dispatchedAt=iso(now)[:-1].replace("T", " ")),
                    worker=dict(startOptions=options, dispatchId="ctx_new", agentTerminalHandle=sender,
                                worktreeId=settings["worktree"]),
                    terminalResource=dict(terminalHandle=sender, endpointIncarnation=inc, worktreeId=settings["worktree"]))
        previous = dict(taskId="task_old", dispatchId="ctx_old", session=uid(56))
        old_runtime = dict(native, model="model-first")
        old = SimpleNamespace(action="review-first", scope=dict(round=sha("round")), items={"source.json"},
                              read=lambda key: wire(previous if key == "source.json" else dict(runtime=old_runtime)))
        op = SimpleNamespace(ctx=ctx, action="independent-check", scope=old.scope, args={}, issued=dict(dispatch=now),
                             queue=SimpleNamespace(jobs={"first": old}), proof=lambda *args: None)
        provider = orca.Orca(op)
        with patch.object(orca, "call", return_value=show):
            self.assertEqual(provider.identify(task, settings)[1], uid(78))
            for bad in (None, {}, dict(native, source="configured"), dict(native, model="model-first"),
                        dict(native, effort="other")):
                options["runtime"] = bad
                with self.assertRaises(Blocked):
                    provider.identify(task, settings)
            options["runtime"] = runtime
            old_runtime.update(native)
            with self.assertRaisesRegex(Blocked, "same-review-model"):
                provider.identify(task, settings)
            previous["session"] = uid(78)
            with self.assertRaisesRegex(Blocked, "non-independent-worker"):
                provider.identify(task, settings)

    def test_transport_is_direct_or_an_exact_credential_free_loopback(self):
        route = "http://127.0.0.1:12345"
        with patch.dict(os.environ, {"AE_DELIVERY_HTTPS_PROXY": route}):
            self.assertEqual(native_process.transport_environment(self.ctx), {})
            self.ctx.config["proxy"] = sha256(route.encode())
            self.assertEqual(native_process.transport_environment(self.ctx)["HTTPS_PROXY"], route)
            for other in ("", "http://127.0.0.1:12346", "http://example.org", "http://127.0.0.1:65536"):
                os.environ["AE_DELIVERY_HTTPS_PROXY"] = other
                with self.assertRaises(Blocked):
                    native_process.transport_environment(self.ctx)

    def test_transport_preflight_never_writes_and_requires_the_default_alone(self):
        ctx = self.ctx
        ctx.repo = ctx.root
        line = ("f"*40 + "\trefs/heads/trunk\n").encode()
        for reply in (line, b"", line + line, line.replace(b"trunk", b"other")):
            with patch.object(github, "git", return_value=os.fsencode(ctx.root)), \
                 patch.object(github, "program", return_value="/bin/example"), \
                 patch.object(github, "invoke", return_value=SimpleNamespace(returncode=0, stdout=reply)) as mock:
                if reply == line:
                    github.transfer(ctx, "f"*40, inspect=True)
                else:
                    with self.assertRaisesRegex(Blocked, "native-transport-unavailable"):
                        github.transfer(ctx, "f"*40, inspect=True)
                self.assertEqual(mock.call_count, 2)
                args = mock.call_args.args[2]
                self.assertIn("ls-remote", args)
                self.assertNotIn("push", args)
                self.assertEqual(args[-3:], ["refs/heads/trunk", "refs/heads/" + ctx.config["branch"],
                                            "refs/heads/" + ctx.config["integration"]])


class CI(unittest.TestCase):
    def setUp(self):
        self.ctx = SimpleNamespace(config=config(), order=simple_order())
        self.now = int(time.time())
        self.event = dict(event="pull_request", number=12, repository="example/project", base="a" * 40,
                          head="c" * 40, tree="d" * 40, base_ref=self.ctx.config["integration"],
                          head_ref=self.ctx.config["branch"])
        self.row = dict(id=44, head_branch=self.ctx.config["branch"], head_sha=self.event["head"],
                        repository=dict(id=100), head_repository=dict(id=100), event="pull_request",
                        actor=dict(id=101), triggering_actor=dict(id=101), run_attempt=1, path=WORKFLOW,
                        workflow_id=77, status="completed", conclusion="success",
                        created_at=iso(self.now - 1800), run_started_at=iso(self.now - 1799),
                        updated_at=iso(self.now), pull_requests=[])
        self.jobs = [dict(id=i, name=job, head_sha=self.row["head_sha"], run_id=44,
                          head_branch=self.row["head_branch"], run_attempt=1, status="completed",
                          conclusion="success", started_at=iso(self.now - 1700), completed_at=iso(self.now - 1),
                          steps=[dict(status="completed", conclusion="success",
                                      name="AE checkout " + "e"*40 + " pull_request 12 " + "a"*40 + " " + "c"*40)])
                     for i, job in enumerate(sorted(JOBS), 1)]

    def test_authoritative_ci_requires_event_checkout_and_four_distinct_jobs(self):
        validate = lambda row: github.validate_run(self.ctx, self.event, row, 77, self.now - 1900)
        self.assertEqual(validate(self.row), 44)
        for changes in (dict(head_branch="main"), dict(head_repository=dict(id=123)), dict(run_attempt=2),
                        dict(head_sha="f"*40), dict(event="push"), dict(workflow_id=78),
                        dict(actor=dict(id=100)), dict(triggering_actor=dict(id=100)),
                        dict(path="other.yml"), dict(created_at=iso(self.now - 1901)),
                        dict(pull_requests=[dict(number=44)])):
            with self.subTest(changes=changes), self.assertRaises(Blocked):
                validate(dict(self.row, **changes))
        op = SimpleNamespace(ctx=self.ctx, proof=lambda name, obj: fingerprint(obj))
        with patch.object(github, "check_revision") as check:
            answer = github.ci_data(op, self.row, self.jobs, self.event)
            self.assertEqual(set(answer["jobs"]), JOBS)
            check.assert_called_once_with(self.ctx, "e" * 40, "d" * 40, ["a" * 40, "c" * 40])
            for changes in (dict(id=2), dict(conclusion="skipped"), dict(status="in_progress"),
                            dict(run_attempt=2), dict(run_id=99), dict(head_sha="e" * 40),
                            dict(steps=[]), dict(name="other")):
                with self.assertRaises(Blocked):
                    github.ci_data(op, self.row, [dict(self.jobs[0], **changes), *self.jobs[1:]], self.event)
            with self.assertRaises(Blocked):
                github.ci_data(op, self.row, self.jobs[:-1], self.event)
            with self.assertRaises(Blocked):
                github.ci_data(op, dict(self.row, conclusion="failure"), self.jobs, self.event)
            with self.assertRaises(Blocked):
                github.ci_data(op, self.row, self.jobs, dict(self.event, number=11))

    def test_private_ci_caps_and_checkout_receipts_match_the_approved_workflow(self):
        text = (Path(__file__).resolve().parents[2] / WORKFLOW).read_text()
        self.assertIn("      - 'ae-private/*/integration'\n", text)
        for name, minutes in private_order.CI_MINUTES.items():
            job = text.split("\n  " + name + ":\n", 1)[1].split("\n\n", 1)[0]
            self.assertIn("github.event.repository.private && startsWith(github.base_ref || github.ref_name, "
                          "'ae-private/') && " + str(minutes) + " || 360", job)
            self.assertIn("!github.event.created && !github.event.deleted && !github.event.forced", job)
            self.assertIn("AE checkout ${{ github.sha }} ${{ github.event_name }}", job)
            self.assertIn('test "$(git rev-parse --verify HEAD)" = "$GITHUB_SHA"', job)

    def test_public_repo_and_weak_protection_do_not_admit_a_write(self):
        with patch.object(github, "repo_api", return_value=dict(id=100, full_name="example/project", private=False)):
            with self.assertRaisesRegex(Blocked, "wrong-private-repository"):
                github.identity(self.ctx)
        rules = dict(enforce_admins=dict(enabled=True),
                     required_status_checks=dict(strict=True, checks=[dict(context=k, app_id=15368) for k in JOBS]))
        branch = dict(name=self.ctx.config["integration"], protected=True, commit=dict(sha="a" * 40))
        with patch.object(github, "repo_api", side_effect=[branch, rules]):
            github.protection(self.ctx, "a" * 40)
        rules["required_status_checks"]["strict"] = False
        with patch.object(github, "repo_api", side_effect=[branch, rules]), self.assertRaises(Blocked):
            github.protection(self.ctx, "a" * 40)
        with patch.object(github, "repo_api", return_value=branch), self.assertRaises(Blocked):
            github.protection(self.ctx, "f" * 40)
        with patch.object(github, "repo_api", return_value=dict(branch, protected=False)), self.assertRaises(Blocked):
            github.protection(self.ctx, "a" * 40)
        self.ctx.config["protection"] = "private-policy"
        with patch.object(github, "repo_api", return_value=branch), self.assertRaises(Blocked):
            github.protection(self.ctx, "a" * 40)
        with patch.object(github, "repo_api", return_value=dict(branch, protected=False)):
            github.protection(self.ctx, "a" * 40)

    def test_matching_ref_alone_cannot_resolve_a_lost_push(self):
        gh = object.__new__(github.Github)
        gh.config = self.ctx.config
        ref, zero, head = "refs/heads/" + self.ctx.config["branch"], "0" * 40, "c" * 40
        row = dict(ref=ref, before=zero, after=head, actor=dict(id=101), activity_type="branch_creation",
                   timestamp=iso(self.now), id=32)
        for rows in ([], [row, row], [dict(row, actor=dict(id=404))], [dict(row, ref="refs/heads/main")],
                     [dict(row, before="f" * 40)], [dict(row, timestamp=iso(self.now-1))]):
            with patch.object(gh, "get", return_value=rows), self.assertRaises(Blocked):
                gh.activity("branch_creation", ref, zero, head, self.now)
        with patch.object(gh, "get", return_value=[row]):
            self.assertEqual(gh.activity("branch_creation", ref, zero, head, self.now)["id"], 32)
        with patch.object(gh, "get", return_value=[row, dict(row, activity_type="push")]):
            with self.assertRaisesRegex(Blocked, "wrong-github-activity"):
                gh.activity("branch_creation", ref, zero, head, self.now)

    def test_default_old_pr_and_old_branch_cannot_be_write_targets(self):
        repo = dict(id=100, owner=dict(id=102), full_name="example/project", private=True, visibility="private",
                    archived=False, disabled=False, default_branch="trunk", allow_squash_merge=True)
        default = dict(name="trunk", commit=dict(sha="f" * 40))
        for changes in (dict(id=80), dict(owner=dict(id=103)), dict(private=False),
                        dict(default_branch=self.ctx.config["integration"])):
            with patch.object(github, "repo_api", return_value=dict(repo, **changes)), self.assertRaises(Blocked):
                github.identity(self.ctx)
        with patch.object(github, "repo_api", side_effect=[repo, dict(default, commit=dict(sha="b"*40))]):
            with self.assertRaisesRegex(Blocked, "github-default-drift"):
                github.identity(self.ctx)
        # Empty refs alone do not establish that this prefix is new.
        for i in range(7):
            with patch.object(github, "repo_api", side_effect=[[]]*i + [[dict(number=88)]]), self.assertRaises(Blocked):
                github.vacant(self.ctx)
        with patch.object(github, "repo_api", return_value=[]):
            github.vacant(self.ctx)

    def test_push_guard_accepts_one_creation_and_nothing_else(self):
        branch, head = self.ctx.config["integration"], "c" * 40
        with tempfile.TemporaryDirectory() as tmp:
            hooks = Path(tmp)
            with self.assertRaises(Blocked):
                github.creation_guard(hooks, head, "trunk")
            github.creation_guard(hooks, head, branch)
            row = "HEAD " + head + " refs/heads/" + branch + " " + "0"*40 + "\n"
            env = dict(HOME=tmp, PATH="/usr/bin:/bin", GIT_CONFIG_GLOBAL=os.devnull,
                       GIT_CONFIG_NOSYSTEM="1", GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0")
            for raw in (row, "", row + row, row.replace(branch, "trunk"),
                        row.replace(head, "a"*40), row.replace("0"*40, "a"*40)):
                result = subprocess.run([hooks / "pre-push"], input=raw.encode(), cwd=tmp,
                                        env=env, capture_output=True, timeout=5)
                self.assertEqual(result.returncode == 0, raw == row)

    def test_push_must_be_the_actual_integration_event(self):
        ref = self.ctx.config["integration"]
        trigger = dict(event="push", ref="refs/heads/" + ref, before=self.event["base"],
                       repository="example/project", after="e"*40, tree=self.event["tree"])
        row = dict(self.row, event="push", head_sha=trigger["after"], head_branch=ref)
        self.assertEqual(github.validate_run(self.ctx, trigger, row, 77, self.now-1800), row["id"])
        for change in (dict(ref="refs/heads/main"), dict(ref="refs/heads/trunk"),
                       dict(before="b"*40), dict(after=self.event["head"])):
            with self.assertRaises(Blocked):
                github.validate_run(self.ctx, dict(trigger, **change), row, 77, self.now-1800)
        with self.assertRaises(Blocked):
            github.validate_run(self.ctx, trigger, self.row, 77, self.now-1800)


class SyntheticProviders:
    """Only imported by a disposable test checkout. All native entry points are intercepted."""
    def __init__(self, root, repo):
        self.root, self.repo = root, repo
        self.manifest = decode((root / "flow.json").read_bytes())
        self.c = self.manifest["control"]
        self.mail, self.tasks, self.shows, self.field = [], [], {}, {}
        self.actions, self.writes, self.dropped = [], [], False
        self.main = self.manifest["main"]
        self.branch = self.pr = self.merge = self.seeded = None
        self.events = []
        self.started = {}
        self.implementations = 0

    def git(self, *args):
        return subprocess.run(["git", "--no-lazy-fetch", "--no-replace-objects", *args], cwd=self.repo,
                              capture_output=True, text=True, check=True).stdout.strip()

    def perform(self, job):
        key = job.accepted["request"]
        assert key not in self.field
        action, scope, args = (job.request[k] for k in ("action", "scope", "arguments"))
        self.actions.append(action)
        at = int(time.time())
        target = self.manifest["intent"]["target"]
        if action == "preflight":
            data = dict(local=args["local"], target=target, capacity=True, isolated=True, vacant=True,
                        observed_at=at)
        elif action == "provision":
            previous = self.manifest["intent"]["previous_release"]
            managed = {k: previous[k] for k in ("commit", "image")}
            self.before = dict(managed=managed, replicas=1, running=[dict(managed, id="local")],
                               target=target, evidence=sha("prior-live"), observed_at=at, challenge="initial")
            data = dict(local=args["local"], target=target, before=self.before, observed_at=at)
        elif action == "build":
            self.artifact = data = dict(repository=target["repository"], commit=scope["candidate"],
                                        tree=scope["tree"], build=sha("build"), index=sha("index"),
                                        images={target["platform"]: sha("image")})
        elif action == "inspect-artifact":
            from delivery_support import order
            self.order = o = order(scope["source"]["tool"], scope["candidate"])
            suite = decode((self.root / ("reviews-" + scope["round"][7:]) / "suite.json").read_bytes())
            o.update(start=scope["start"], suite=scope["suite"], image=sha("image"), cases=suite["cases"],
                     previous_release=self.manifest["intent"]["previous_release"])
            o["probe"]["spec"]["containers"][0]["image"] = target["repository"] + "@" + o["image"]
            data = dict(artifact=self.artifact, order=o)
        elif action == "observe":
            from delivery_support import snapshot
            data = dict(live=dict(self.before, observed_at=at, evidence=sha("observation"),
                                  challenge=args["challenge"], build=dict(commit=scope["candidate"],
                                                                          image=scope["image"])),
                        export=dict(snapshot(target), observed_at=at, challenge=args["challenge"]))
        elif action == "dry-run":
            orca.after(args["after"])
            data = dict(source="approved-server-dry-run", order=scope["order"], target=fingerprint(target),
                        plan=args["plan"], probe=args["probe"], image=scope["image"], dryRun="All",
                        status=201, observed_at=int(time.time()), evidence=sha("dry-run"),
                        checks={k: dict(verified=True, actual=v) for k, v in self.order["admission"].items()})
        elif action == "assign":
            assert args["mode"] == "read"
            data = dict(instance=dict(id="sample-instance", order=scope["order"], image=scope["image"],
                                      suite=scope["suite"], fixture=self.order["fixture"],
                                      environment=self.order["environment"], evidence=sha("instance")))
        else:
            assert action == "measure" and "expect" not in args
            data = {k: args[k] for k in ("case", "step", "token", "instance")}
            actual = decode(self.git("show", scope["candidate"] + ":docs/sample").encode())[args["step"]]
            data.update(outcome="observed", actual=actual, evidence=sha("measurement-" + args["step"]))
        self.field[key] = dict(outcome="done", data=data, evidence=sha("result-" + key),
                               started_at=at, at=int(time.time()))
        return self.field[key]

    def verify(self, job):
        return self.field[job.accepted["request"]]

    def report(self, spec, role, index):
        if role == "implementation":
            self.implementations += 1
            assert self.git("rev-parse", "HEAD") == spec["parent"]
            assert bool(spec["findings"]) == (self.implementations == 2)
            (self.repo / "docs").mkdir(exist_ok=True)
            (self.repo / "docs/sample").write_bytes(wire(dict(owner=200, guest=403 if spec["findings"] else 200)))
            self.git("add", "docs/sample")
            self.git("commit", "-qm", "test(docs): change sample")
            self.head, self.tree = self.git("rev-parse", "HEAD"), self.git("rev-parse", "HEAD^{tree}")
            suite = dict(spec["oracle"], version=1, start=spec["start"], commit=self.head, tree=self.tree)
            return dict(subject=dict(commit=self.head, tree=self.tree, version=1, scope="application",
                                     tool=spec["tool"], criteria=sha256(wire(suite))),
                        request=spec["request"], verification="checked fixture")
        if role in ("first", "second"):
            assert "originals" not in spec and "findings" not in spec
            findings = []
            if role == "first" and self.implementations == 1:
                findings = [dict(id="F1", ac="visibility", detail="guest status",
                                 evidence=dict(check="guest visibility", observed="guest was accepted"))]
            checks = dict(visibility=dict(check="review " + role, observed="read " + str(index),
                                          result="finding" if findings else "clear"))
            return dict(subject=spec["subject"], phase="independent", round=spec["round"],
                        checks=checks, findings=findings)
        if role == "validator":
            assert [r["data"]["actual"] for r in spec["receipts"]] == [200, 403]
            return dict(request=spec["request"], subject=spec["subject"], round=spec["round"],
                        verdict="accept", acceptance=spec["acceptance"], measurements=spec["measurements"],
                        checks=dict(visibility=dict(positive=["owner"], negative=["guest"],
                                                    check="read statuses", observed="200 then 403",
                                                    side_effects="unchanged")))
        assert role == "judge" and spec["validation"]["verdict"] == "accept"
        return dict(request=spec["request"], subject=spec["subject"], decision=dict(
            subject=spec["subject"], round=spec["round"], reports=spec["reports"], at=int(time.time()),
            acceptance=spec["acceptance"], verdict="accept", evidence=dict(check="both reports",
                                                                           observed="two clear checks"),
            resolutions=[]))

    def call(self, ctx, verb, *args, data=None, **kwargs):
        if verb == "task-list":
            return dict(runId=self.c["run"], tasks=self.tasks)
        if verb == "worker-show":
            return self.shows[args[-1]]
        if verb == "check":
            self.shows[self.tasks[-1]["dispatch_id"]]["dispatch"]["status"] = "completed"
            self.tasks[-1]["status"] = "completed"
            return dict(messages=[self.mail[-1]])
        assert verb == "worker-start"
        task_spec = decode(data.splitlines()[-1])
        role = Path(task_spec["reportPath"]).name.split(".")[0]
        self.actions.append(role)
        record = self.c["workers"][role]
        assert args[args.index("--model") + 1] == record["model"]
        i = len(self.tasks) + 1
        at, run = int(time.time()), self.c["run"]
        dispatch, task = "ctx_sample" + str(i), "task_sample" + str(i)
        worker, inc = "structworker_" + uid(200 + i), "structured:" + uid(i)
        runtime = dict(source="admitted", model=record["model"], effort=record["effort"])
        report = self.report(task_spec, role, i)
        report.update(session=uid(i), taskId=task, dispatchId=dispatch,
                      at=report.get("decision", {}).get("at", int(time.time())))
        put(Path(task_spec["reportPath"]), wire(report))
        when = iso(int(time.time()))
        start = iso(at).replace("T", " ")[:-1]
        self.tasks.append(dict(id=task, run_id=run, dispatch_id=dispatch, status="dispatched",
                               assignee_handle=worker, created_by_run_generation=2,
                               task_title=args[args.index("--task-title")+1], spec=data.decode(),
                               created_at=start, completed_at=when))
        self.shows[dispatch] = dict(coordinatedFrom=None,
                                    dispatch=dict(id=dispatch, taskId=task, runId=run, status="dispatched",
                                     hostScope=dict(kind="local", hostId="local"),
                                     assigneeHandle=worker, processIncarnation=inc, dispatchedAt=start,
                                     completedAt=when),
                                    worker=dict(agentTerminalHandle=worker, dispatchId=dispatch,
                                                worktreeId=record["worktree"],
                                                startOptions=dict(agent=record["agent"], runtime=runtime)),
                                    terminalResource=dict(terminalHandle=worker, endpointIncarnation=inc,
                                                          worktreeId=record["worktree"]))
        self.mail.append(dict(type="worker_done", id="msg_" + str(i), from_handle=worker, run_id=run,
                              to_handle="run:" + run, created_at=when, payload=dict(taskId=task,
                              dispatchId=dispatch, outcome="succeeded", workerSettings=dict(runtime=runtime),
                              reportPath=task_spec["reportPath"])))
        if not self.dropped:
            self.dropped = True
            raise OSError("simulated lost launch response")
        return 0, {"ok": True}

    def inbox(self, ctx, program, argv):
        assert program == "orca" and argv[1] == "inbox"
        return SimpleNamespace(stdout=wire(dict(ok=True, result=dict(messages=self.mail))), returncode=0)

    def transfer(self, ctx, oid, *, branch=None):
        if branch == self.c["integration"]:
            assert oid == self.main and not self.seeded and not self.branch
            self.seeded = iso(int(time.time()))
            self.writes.append("seed")
            raise Blocked("native-read-unavailable")
        assert branch == self.c["branch"] and oid == self.head and not self.branch and self.seeded
        self.writes.append("push")
        self.branch = branch
        self.created = iso(int(time.time()))
        raise Blocked("native-read-unavailable")

    def run(self, number):
        pr = number == 10
        event = "pull_request" if pr else "push"
        when = self.started[number]
        row = dict(id=number, workflow_id=77, event=event, head_sha=self.head if pr else self.main,
                   head_branch=self.branch if pr else self.c["integration"], actor=dict(id=101),
                   triggering_actor=dict(id=101), repository=dict(id=100), head_repository=dict(id=100),
                   run_attempt=1, check_suite_id=number * 2, status="queued", path=WORKFLOW, pull_requests=[],
                   created_at=when, run_started_at=when)
        if number in self.events:
            row.update(status="completed", conclusion="success", updated_at=when)
        return row

    def wake(self, ctx, program, argv, timeout):
        assert program == "gh" and argv[:2] == ["run", "watch"]
        self.events.append(int(argv[2]))
        return SimpleNamespace(returncode=0)

    def api(self, ctx, endpoint, *, method="GET", data=None):
        base = "repos/example/project"
        if endpoint == "user":
            return dict(id=101)
        assert endpoint.startswith(base)
        path = endpoint[len(base):]
        if not path:
            return dict(id=100, owner=dict(id=102), full_name="example/project", private=True, visibility="private",
                        archived=False, disabled=False, default_branch="trunk", allow_squash_merge=True)
        if path == "/branches/trunk":
            assert method == "GET"
            return dict(name="trunk", protected=False, commit=dict(sha="f" * 40))
        target = "/branches/" + quote(self.c["integration"], safe="")
        if path == target:
            return dict(name=self.c["integration"], protected=True, commit=dict(sha=self.main))
        if path == target + "/protection":
            return dict(enforce_admins=dict(enabled=True),
                        required_status_checks=dict(strict=True, checks=[dict(context=k, app_id=15368) for k in JOBS]))
        if path.startswith("/git/matching-refs/heads/"):
            if path.endswith("/integration") and self.seeded:
                return [dict(ref="refs/heads/" + self.c["integration"], object=dict(type="commit", sha=self.main,
                             url="https://api.github.com/repos/example/project/git/commits/" + self.main))]
            return ([dict(ref="refs/heads/" + self.branch, object=dict(type="commit", sha=self.head,
                     url="https://api.github.com/repos/example/project/git/commits/" + self.head))]
                    if self.branch else [])
        if path.startswith("/activity?"):
            ref = parse_qs(path.split("?")[1])["ref"][0]
            if ref == "refs/heads/" + self.c["branch"]:
                if not self.branch:
                    return []
                return [dict(ref="refs/heads/" + self.branch, activity_type="branch_creation", id=50,
                             timestamp=self.created, actor=dict(id=101), before="0"*40, after=self.head)]
            assert ref == "refs/heads/" + self.c["integration"]
            if not self.seeded:
                return []
            created = dict(ref=ref, activity_type="branch_creation", id=49, timestamp=self.seeded,
                           actor=dict(id=101), before="0"*40, after=self.manifest["main"])
            if self.main == self.manifest["main"]:
                return [created]
            return [dict(ref=ref, activity_type="pr_merge", id=51, timestamp=self.started[11],
                         actor=dict(id=101), before=self.manifest["main"], after=self.main), created]
        if path.startswith("/git/commits/"):
            oid = path.rsplit("/", 1)[1]
            tree, parents = github.revision(self.repo, oid)
            return dict(sha=oid, tree=dict(sha=tree), parents=[dict(sha=p) for p in parents],
                        message=self.git("show", "-s", "--format=%B", oid))
        if path.startswith("/pulls?"):
            return [self.pr] if self.pr else []
        if path == "/pulls":
            assert method == "POST" and self.branch == data["head"] and data["base"] == self.c["integration"]
            self.writes.append("pr")
            self.merge = self.git("commit-tree", self.tree, "-p", self.main, "-p", self.head, "-m", "PR")
            self.started[10] = iso(int(time.time()))
            self.pr = dict(id=909, number=5, state="open", draft=False, merged=False, body=data["body"],
                           user=dict(id=101), head=dict(sha=self.head, repo=dict(id=100), ref=self.branch),
                           base=dict(sha=self.main, ref=self.c["integration"], repo=dict(id=100)),
                           created_at=self.started[10],
                           mergeable=True, mergeable_state="clean")
            raise Blocked("native-read-unavailable")
        if path == "/pulls/5":
            return self.pr
        if path == "/pulls/5/merge":
            assert method == "PUT" and data["sha"] == self.head and self.events == [10]
            self.writes.append("merge")
            self.main = self.git("commit-tree", self.tree, "-p", self.main, "-m", data["commit_message"])
            self.started[11] = iso(int(time.time()))
            self.pr.update(state="closed", merged=True, merge_commit_sha=self.main,
                           merged_by=dict(id=101), merged_at=self.started[11])
            raise Blocked("native-read-unavailable")
        if path.startswith("/actions/runs?"):
            return dict(total_count=1, workflow_runs=[self.run(10 if "pull_request" in path else 11)])
        assert path.startswith("/actions/runs/")
        n = int(path.split("/")[3])
        row = self.run(n)
        if "/jobs?" not in path:
            return row
        prefix = self.merge + " pull_request 5 " if n == 10 else self.main + " push 0 "
        label = "AE checkout " + prefix + self.manifest["main"] + " " + row["head_sha"]
        return dict(total_count=4, jobs=[dict(name=k, id=i, run_id=n, run_attempt=1, status="completed",
                    conclusion="success", head_branch=row["head_branch"], head_sha=row["head_sha"],
                    started_at=row["created_at"], completed_at=row["updated_at"],
                    steps=[dict(name=label, status="completed", conclusion="success")])
                    for i, k in enumerate(sorted(JOBS), n*10)])


def exercise(root, repo, anchor, approval):
    """In-process doubles exist only in this test's unnetworked subprocess."""
    os.umask(0o077)
    assert os.environ["GIT_ALLOW_PROTOCOL"] == ""
    root, repo = Path(root), Path(repo)
    s = SyntheticProviders(root, repo)
    adapter, authority = controller.adapter, controller.authority

    def lose_ack(ctx, message):
        answer = adapter(ctx, message)
        if message["op"] == "perform" and message["request"]["action"] == "preflight":
            os._exit(0)  # after durable acceptance, before the first response byte
        return answer

    def lose_seal(ctx, message):
        answer = authority(ctx, message)
        if message["op"] == "seal" and not (root / "lost-seal").exists():
            put(root / "lost-seal", wire(answer))
            os._exit(0)
        return answer
    args = SimpleNamespace(order=root / "flow.json", state=root / "state", repo=repo, anchor=anchor,
                           grant=approval, resume=False, status=False, timeout=180, max_steps=64,
                           head=None, authority_fd=None, adapter_fd=None, record=None, seal=None)
    with ExitStack() as stack:
        for module, name, value in (
                (controller, "adapter", lose_ack), (controller, "authority", lose_seal),
                (github.Github, "preflight", staticmethod(github.vacant)),
                (orca.Orca, "preflight", staticmethod(lambda ctx: None)),
                (orca, "binding", lambda ctx: None), (orca, "placement", lambda ctx, role: (repo, "id:sample")),
                (orca, "call", s.call), (orca, "invoke", s.inbox), (github, "api", s.api),
                (github, "transfer", s.transfer), (github, "invoke", s.wake),
                (controller, "field_adapter", lambda: s), (operations, "field_adapter", lambda: s)):
            stack.enter_context(patch.object(module, name, value))
        try:
            controller.control(args)
            raise AssertionError("executor interruption did not stop")
        except Blocked as error:
            print("stop", error.reason, error.details.get("stage"), flush=True)
            assert error.reason == "invalid-input-or-unavailable" and error.details["stage"] == "implement"
        args.resume = True
        args.status = True
        status = controller.control(args)
        assert status["pending"] == "original" and "request" not in status
        args.status = False
        try:
            result = controller.control(args)
        except Blocked as error:
            print("unexpected stop", error.reason, error.details.get("stage"), flush=True)
            raise
        assert result["result"] == "private-integration-verified" and result["integrated"] == s.main
        assert result["integration_ref"] == fingerprint(s.c["integration"]) and result["protection"] == "server"
        assert result["candidate"] == s.head and s.head != s.main
        assert s.events == [10, 11] and s.writes == ["seed", "push", "pr", "merge"]
        assert s.actions == ["preflight", "provision", "implementation", "first", "second",
                             "implementation", "first", "second", "build", "inspect-artifact",
                             "observe", "dry-run", "assign", "measure", "assign", "measure", "validator", "judge"]
        replay = controller.control(args)
        assert replay["head"] == result["head"] and replay["controller"] == result["controller"]
        assert len(s.tasks) == 8 and s.writes == ["seed", "push", "pr", "merge"]
        with locked(args.state / "flow") as log:
            expected = ["preflight", "provision", "implement", "freeze", "review-first", "review-second",
                        "repair", "freeze", "review-first", "review-second", "build", "inspect-artifact",
                        "observe", "dry-run", "assign", "measure", "assign", "measure",
                        "independent-check", "adjudicate", "seed-integration", "push-branch", "open-pr", "pr-ci",
                        "integrate", "read-main", "main-ci"]
            requests = [e["data"] for e in log.events if e["action"] == "request"]
            assert [r["action"] for r in requests] == expected
            for name in ("sent", "accepted", "received"):
                keys = [e["data"]["request"] for e in log.events if e["action"] == name]
                assert keys == [fingerprint(r) for r in requests]
            assert all(e["data"]["method"] == "policy" for e in log.events if e["action"] == "sent")
        with locked(args.state / "v1") as log:
            assert [e["action"] for e in log.events] == ["start", "consume", "plan", "admission-submitted",
                                                        "admission", "claim", "finish", "claim", "finish"]
        print("synthetic-chain-complete", flush=True)


class ControllerChain(unittest.TestCase):
    def test_private_chain_repair_launch_loss_merge_loss_and_terminal_replay(self):
        sample = existing.LocalChain()
        self.addCleanup(sample.doCleanups)
        sample.setUp()
        root, c = sample.root, config()
        c["binaries"]["git"] = sha256((sample.app.bin / "git").read_bytes())
        requirement = dict(description="Verify visibility of a synthetic fixture",
                           oracle=dict(executor=sha("example-executor"),
                           requirements=dict(visibility=dict(expect="guest denied", positive=["owner"],
                                                             negative=["guest"])),
                           cases=[dict(id=k, steps=[step(k, n)]) for k, n in (("owner", 200), ("guest", 403))]))
        c["requirement"] = existing.put(root / "requirement.json", requirement)
        c["field"] = existing.put(root / "field.json", dict(sample="fixture"))
        order = dict(sample.manifest, lane="private", control=c, before=None)
        anchor = existing.put(root / "flow.json", order)
        policy = grant(order, anchor)
        index = isolation(policy)
        for k, record in investigations(index).items():
            index["originals"][k] = existing.put(root / ("isolation-" + k + ".json"), record)
        policy["isolation"] = existing.put(root / "isolation.json", index)
        approved = existing.put(root / "grant.json", policy)
        script = ("import sys; sys.path.insert(0,sys.argv[1]);"
                  "from test_delivery_controller import exercise;exercise(*sys.argv[2:])")
        command = [sys.executable, "-IBS", "-c", script, sample.tools.repo / "deploy/test",
                   root, sample.app.repo, anchor, approved]
        run = subprocess.run(command, cwd=root, env=sample.app.env, stdin=subprocess.DEVNULL,
                             capture_output=True, timeout=360)
        self.assertEqual(run.returncode, 0, (run.stdout, run.stderr))
        self.assertIn(b"synthetic-chain-complete", run.stdout)
