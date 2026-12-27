"""Both intake endpoints and the installed P1 precheck and bind. No field actions or credentials."""
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[i]) for i in (0, 2)]
import test_cli
import test_once_cli
from delivery import assurance
from delivery.common import Blocked, fingerprint as h, sha256
from delivery.flow import frame, raw_file, wire
from delivery.private_order import put
from intake import commission, entry, goal_link, issuer, keeper, peer, seed, site_custody, site_link, sources
from isolated import site_check


class Enrollment(test_once_cli.SyntheticChain, unittest.TestCase):
    def test_held_before_enrollment_without_a_plan_or_private_reply(self):
        test, _, device, paths, first, second = self.chain()
        host = test.hst
        site = test.case.custodian
        mon = host.clients["monitor"].commission
        args = [str(seed.ENTRY), "foreground", "--mode", "prepare", "--trust", str(test.case.trust)]
        self.assertIs(site_custody.implementation(site.expected["source"]), site_check)
        with patch.object(site_custody, "isolated_files", return_value=[]):
            code, response = test_cli.invoke(args)
            self.assertEqual((code, frame(response)["reason"]), (1, site_link.UNAVAILABLE))
        with patch.object(site_check, "precheck", side_effect=RuntimeError("synthetic-private-predicate")):
            code, response = test_cli.invoke(args)
            self.assertEqual((code, frame(response)["reason"]), (1, site_link.CHANGED))
            self.assertNotIn(b"synthetic-private", response)
        for field, value in (("key", h("other")), ("scope", h("other")), ("at", mon.proof["last"]-1),
                             ("archive", h("other")), ("custodian", mon.subjects["inspector"]),
                             ("at", time.time_ns()//1_000_000 + 60000)):
            with self.subTest(field=field), patch.dict(site.record, {field: value}), self.assertRaises(Blocked):
                site_custody.enroll(mon)
        for field in site.expected:
            with self.subTest(field=field), patch.dict(site.record["projection"], {field: h("other")}), \
                    self.assertRaises(Blocked):
                site_custody.enroll(mon)
        with patch.object(site_check, "precheck", return_value=dict(site.expected, checks={})), \
                self.assertRaisesRegex(Blocked, site_link.CHANGED):
            site_custody.enroll(mon)
        with patch.dict(mon.policy, owner_decision=h("other")), self.assertRaises(Blocked):
            site_custody.enroll(mon)
        # Even when the trusted record and packet hash agree, the independent
        # adapter must actually check all columns of each requirement.
        with patch.dict(site.packet["checks"]["example"]):
            del site.packet["checks"]["example"]["side_effects"]
            reduced = wire(site.packet)
            anchor = sha256(reduced)
            put(paths["monitor"] / ("site-packet-" + anchor[7:]), reduced, exclusive=True)
            with patch.dict(site.record["projection"], anchor=anchor), \
                    patch.object(site_check, "precheck", wraps=site_check.precheck) as check:
                with self.assertRaisesRegex(Blocked, site_link.CHANGED):
                    site_custody.enroll(mon)
                check.assert_called_once()
        policy = host.clients[sources.POLICY].commission
        registration = dict(site=h(site.record), at=int(time.time()))
        site_link.challenge(policy, registration)
        with self.assertRaisesRegex(Blocked, site_link.CHANGED):
            site_link.challenge(policy, dict(registration, site=h("swapped")))
        self.assertEqual(site_custody.enroll(mon), h(site.record))
        # The enrollment recheck also has to fence P1's second source command.
        started, git = [], assurance.git
        with patch.object(goal_link.goal, "now_ms", return_value=41) as clock:
            def read(repo, *args):
                sys.audit("subprocess.Popen", "git", [], None, None)
                started.append(args[0])
                answer = git(repo, *args)
                clock.return_value = 42
                return answer
            with patch.object(assurance, "git", side_effect=read), self.assertRaisesRegex(Blocked, goal_link.STALE):
                site_custody.enroll(mon, next_at=42)
        self.assertEqual(started, ["rev-parse"])
        for role in ("monitor", sources.POLICY):
            self.assertFalse((paths[role] / ("enroll-" + host.key[7:])).exists())
        self.assertFalse(host.order.exists() or device.calls or host.argv)
        first.assert_not_called()
        second.assert_not_called()


class SiteLink(unittest.TestCase):
    def setUp(self):
        test = test_cli.CommandTests()
        self.addCleanup(test.doCleanups)
        test.setUp()
        self.call, self.host, self.site = test.run_intake, test.hst, test.case.custodian
        self.client = self.host.clients["coordinator"]
        self.vault = self.host.archives["monitor"]
        self.path = self.vault / self.host.key[7:] / "site-binding"

    def saved(self):
        return keeper.registry(self.vault, self.host.key, contents=True)

    def sends(self):
        return [a for _, _, a in self.host.calls].count("site-bind")

    def test_managed_preflight_and_first_claim_need_the_private_original(self):
        host = self.host
        with patch.object(site_custody, "raw_file", side_effect=FileNotFoundError):
            for mode in ("preflight", "prepare", "accept"):
                self.assertEqual(self.call(mode)["reason"], site_link.CHANGED)
                self.assertFalse(host.order.exists() or (host.case.home / "custody").exists())
        for action in ("site-precheck", "site-bind"):
            for name in ("inspector", sources.POLICY, "origin"):
                with self.subTest(role=name, action=action), self.assertRaises(Blocked):
                    host.clients[name].ask(action, dict(key=host.key))
        self.assertFalse(host.signed or host.argv or self.path.exists())
        self.assertEqual(self.call("preflight")["result"], "preflight-only")
        self.assertFalse(host.order.exists())
        verify = self.client.current_site
        def drift(permit, site):
            with patch.dict(self.site.record, access=h("withdrawn")):
                verify(permit, site)
        with patch.object(self.client, "current_site", side_effect=drift):
            self.assertEqual(self.call("prepare")["reason"], site_link.CHANGED)
        self.assertFalse(host.order.exists() or (host.case.home / "custody/root").exists())

    def read_commissions(self):
        # The managed fixture runs every port in one interpreter. Freeze its launch
        # members before the first intent, including across a monitor restart.
        host = self.host
        members = {role: dict(port.client) for role, port in host.clients.items()}
        self.assertEqual(members["origin"]["session"], host.native.route["session"])
        readers = {}
        for role in ("monitor", "origin"):
            port = host.clients[role]
            comm = object.__new__(commission.Commission)
            comm.role, comm.scope, comm.members = role, port.scope, members
            comm.storage, comm.pin = port.storage, host.case.pin
            comm.policy = host.fact(host.case.original, "policy", "")
            self.assertEqual(comm.policy.pop("signer"), port.keys[sources.POLICY])
            comm.enroll(host.proof)
            readers[role] = comm
        return readers

    def read_link(self, readers, saved):
        rows = saved["rows"]
        permit = rows["open"]["anchor"]["permit"]
        monitor = self.host.peers["monitor"]
        self.assertEqual(monitor.permit, permit)
        intent = rows["intent-site"]
        held = frame(raw_file(self.path))
        self.assertEqual((held["head"], held["intent"]), (saved["site_intent"]["head"], h(intent)))
        self.assertEqual(intent["inputs"]["next_at"], permit["through"] * 1000)
        # Only the bounded read uses these commissions. Keep the original managed
        # admission, custody history and policy signer for the entire preparation.
        for role, comm in readers.items():
            endpoint = self.host.peers[role]
            self.assertEqual(comm.members[role], endpoint.identity)
            self.assertEqual(comm.proof, permit["origin"])
            self.assertEqual(endpoint.identity["through"], permit["through"])
            self.assertEqual(comm.policy["through"], permit["through"])
            endpoint.ports.commission = comm
        return dict(monitor=monitor.monitor, key=self.host.key, order=rows["inputs"]["flow.json"],
                    grant=rows["inputs"]["grant.json"])

    def current_binding(self, links, expires):
        port = links["monitor"].ports
        start = len(port.proofs)
        result = site_link.association(**links)
        pairs = port.proofs[start:]
        self.assertEqual(len(pairs), 4)
        members, proof = port.commission.members, port.commission.proof
        until = min(expires, port.commission.policy["through"]) * 1000
        for i in (0, 2):
            request, reply = frame(pairs[i]), frame(pairs[i + 1])
            self.assertEqual(request["action"], "current")
            self.assertEqual(request["query"], dict(key=links["key"], cursor=proof["cursor"], until=until))
            self.assertEqual(request["launch"], members["monitor"]["launch"])
            self.assertEqual(reply["launch"], members["origin"]["launch"])
            self.assertEqual(reply["result"], proof)
        return result

    def test_bounded_association_requires_the_original_monitor_in_both_domains(self):
        readers = self.read_commissions()
        self.assertEqual(self.call("accept")["reason"], "controller-stopped")
        saved = self.saved()
        links = self.read_link(readers, saved)
        host = self.host
        monitor, origin = host.clients["monitor"], host.clients["origin"]
        calls, reads = len(host.calls), len(host.native.calls)
        with patch.object(monitor, "commission", None), self.assertRaisesRegex(Blocked, "unverified-intake-peer"):
            site_link.association(**links)
        self.assertEqual(len(host.calls), calls)
        with patch.object(origin, "commission", None), self.assertRaisesRegex(Blocked, goal_link.WRONG):
            site_link.association(**links)
        with patch.object(monitor, "client", dict(monitor.client, launch=h("other-launch"))), \
                self.assertRaisesRegex(Blocked, goal_link.WRONG):
            site_link.association(**links)
        peer_origin = host.peers["origin"]
        with patch.object(peer_origin, "identity", dict(peer_origin.identity, session=test_cli.CALLER)), \
                self.assertRaisesRegex(Blocked, "origin-context-required"):
            site_link.association(**links)
        self.assertEqual(host.calls[calls:], [("monitor", "origin", "current")] * 3)
        self.assertEqual(len(host.native.calls), reads)
        self.assertEqual(self.saved(), saved)
        self.assertEqual((self.sends(), len(host.argv), host.signed), (1, 1, [host.key]))

    def test_lost_binding_reply_reopens_only_the_same_bytes_and_p0_can_read_the_link(self):
        readers = self.read_commissions()
        original = self.client.exchange
        host = self.host

        def lost(request, target):
            response = original(request, target)
            if request["action"] == "site-bind":
                self.assertEqual(request["query"], dict(key=host.key))
                self.assertTrue(self.path.exists())
                self.assertEqual(next(reversed(self.saved()["rows"])), "intent-site")
                raise Blocked("simulated-loss")
            return response

        with patch.object(self.client, "exchange", side_effect=lost):
            self.assertEqual(self.call("prepare")["reason"], "simulated-loss")
        saved = self.saved()
        initial = raw_file(self.path)
        self.assertTrue(self.call("status")["pending"])
        self.assertEqual(saved, self.saved())
        self.assertFalse(host.argv or host.signed)
        host.peers["monitor"] = peer.Peer("monitor", host.clients["monitor"], host.case.original,
                                            home=host.case.home, archive=self.vault)
        self.assertEqual(self.call("accept")["reason"], "controller-stopped")
        self.assertEqual((self.sends(), len(host.argv), host.signed), (1, 1, [host.key]))
        rows = self.saved()["rows"]
        self.assertEqual(rows["open"]["registration"]["site"], h(self.site.record))
        self.assertEqual(rows["receipt-site"]["record"], sha256(initial))
        self.assertEqual(raw_file(self.path), initial)
        stages = ["open", "field-freeze", "order", "intent-site", "receipt-site", "intent-inspect-0",
                  "prepared", "intent-grant", "inputs", "launch"]
        self.assertEqual([k for k in rows if k in stages], stages)
        # This managed fixture has no supervised driver descriptor. Its
        # separately admitted readers do not supply a driver receipt.
        self.assertNotIn("--intake-watch-fd", host.argv[0])
        journal = host.order / "native/driver/events"
        opened = raw_file(journal)
        self.assertEqual(frame(opened)["action"], "open")
        self.assertNotIn("site", frame(opened)["data"])
        links = self.read_link(readers, self.saved())
        result = self.current_binding(links, rows["receipt-grant"]["grant"]["expires_at"])
        self.assertEqual(raw_file(journal), opened)
        expected = dict(self.site.expected, order=links["order"], **{
            k: rows["inputs"][k + ".json"] for k in ("field", "requirement", "previous")})
        self.assertEqual(result, dict(expected, binding=sha256(wire(expected))))
        self.assertEqual(frame(initial)["frame"], expected)
        for field in ("order", "grant"):
            with self.subTest(field=field), self.assertRaises(Blocked):
                site_link.association(**dict(links, **{field: h("other")}))
        secrets = [self.site.packet["nonce"].encode(), wire(self.site.packet)[:-1]]
        for plan in self.site.packet["checks"]["example"].values():
            secrets.extend([plan["action"].encode(), h(plan).encode(), wire(plan["effects"])[:-1],
                            wire(plan["predicates"])[:-1]])
        for item in [wire(rows), wire(result), initial, wire(self.site.record)] + [
                raw_file(path) for path in (host.case.home / "custody" / host.key[7:] / "objects").iterdir()]:
            self.assertFalse(any(secret in item for secret in secrets))
        with patch.dict(self.site.record, original=h("new-holding")), self.assertRaises(Blocked):
            site_link.association(**links)
        bind = site_check.bind

        def withdraw(**kwargs):
            answer = bind(**kwargs)
            host.native.rows.append(dict(id="e53", at=1700000000053, kind="revoked",
                                         actor={"kind": "owner"}, data={}))
            return answer

        calls = len(host.calls)
        with patch.object(site_check, "bind", side_effect=withdraw), \
                self.assertRaisesRegex(Blocked, "revoked-or-changed-delegation"):
            site_link.association(**links)
        self.assertEqual(host.calls[calls:], [("monitor", "origin", "current")] * 2)
        self.assertEqual(raw_file(self.path), initial)
        self.assertEqual(self.sends(), 1)
        self.assertEqual(self.saved()["rows"], rows)

    def test_association_is_current_only_but_the_archive_can_still_be_checked(self):
        readers = self.read_commissions()
        host = self.host
        due = host.now + 180
        host.data["tariffs"]["through"] = due
        self.assertEqual(self.call("accept")["reason"], "controller-stopped")
        original = self.saved()
        rows = original["rows"]
        monitor = host.peers["monitor"].monitor
        grant = rows["receipt-grant"]["grant"]
        self.assertEqual(grant["expires_at"], due)
        self.assertLess(due, rows["open"]["anchor"]["permit"]["through"])
        links = self.read_link(readers, original)
        now = [due * 1000 - 1]
        with patch.object(time, "time", side_effect=lambda: now[0] / 1000), \
                patch.object(time, "time_ns", side_effect=lambda: now[0] * 1_000_000):
            self.assertEqual(self.current_binding(links, due)["binding"], rows["receipt-site"]["binding"])
            bind = site_check.bind

            def late(**kwargs):
                answer = bind(**kwargs)
                now[0] += 1
                return answer

            calls = len(host.calls)
            with patch.object(site_check, "bind", side_effect=late), \
                    self.assertRaisesRegex(Blocked, "expired-private-grant"):
                site_link.association(**links)
            self.assertEqual(host.calls[calls:], [("monitor", "origin", "current")])
            calls = len(host.calls)
            for delta in (0, 1):
                now[0] = due * 1000 + delta
                receipt = keeper.authorization(monitor.ports, self.vault, host.key)
                self.assertEqual(receipt["grant"], links["grant"])
                with self.assertRaisesRegex(Blocked, "expired-private-grant"):
                    site_link.association(**links)
                self.assertEqual(len(host.calls), calls)
        self.assertEqual(original, self.saved())
        self.assertEqual((self.sends(), host.signed, len(host.argv)), (1, [host.key], 1))

    def test_expiry_during_launch_setup_preserves_intent_and_never_starts(self):
        host = self.host
        # Keep the host's 60-second observation current while the grant alone expires.
        due = host.now + 30
        host.data["tariffs"]["through"] = due
        now = [host.now + 4]
        environment = entry.environment

        def delayed(tool):
            result = environment(tool)
            if tool == "orca" and host.signed and (host.order / "grant.json").exists():
                now[0] = due
            return result

        with patch.object(time, "time", side_effect=lambda: now[0]), \
                patch.object(time, "time_ns", side_effect=lambda: now[0] * 10**9), \
                patch.object(entry, "environment", side_effect=delayed):
            self.assertEqual(self.call("accept")["reason"], "expired-private-grant")
            original = self.saved()
            self.assertIn("launch", original["rows"])
            self.assertEqual(original["rows"]["stopped"]["reason"], "expired-private-grant")
            # A persisted launch intent has no independent controller original.
            # Recovery must not infer non-execution from the local stop or retry.
            self.assertEqual(self.call("resume")["reason"], "unconfirmed-controller-launch")
        self.assertEqual(self.saved(), original)
        self.assertEqual((self.sends(), host.signed, host.argv), (1, [host.key], []))

    def test_unknown_write_or_rejected_private_coverage_never_causes_another_bind(self):
        with patch.object(site_check, "bind", return_value=dict(self.site.expected, private="must-stay-private")):
            self.assertEqual(self.call("accept")["reason"], site_link.CHANGED)
        saved = self.saved()
        self.assertIn("intent-site", saved["rows"])
        self.assertEqual(saved["rows"]["refused-site"], {"reason": site_link.CHANGED})
        self.assertFalse(self.path.exists())
        for mode in ("status", "resume", "prepare", "accept"):
            self.assertEqual(self.call(mode)["reason"], site_link.PENDING)
        self.assertEqual(self.saved(), saved)
        self.assertEqual(self.sends(), 1)
        self.assertFalse(self.host.signed or self.host.argv)

    def test_cannot_swap_the_first_or_second_holding_or_heal_a_missing_seal(self):
        self.assertEqual(self.call("prepare")["result"], "prepared")
        saved = self.saved()
        base = frame(raw_file(self.path))
        read = site_custody.raw_file
        with patch.dict(self.site.record["projection"], anchor=h("new-packet")):
            self.assertEqual(self.call("accept")["reason"], site_link.CHANGED)
        for edit in (dict(at=1), dict(at=self.host.until * 1000), dict(head=h("prior")),
                     dict(binding=h("different")), dict(frame=dict(base["frame"], order=h("manual"))), None):
            def change(path):
                if path != self.path:
                    return read(path)
                if edit is None:
                    raise FileNotFoundError
                return wire(dict(base, **edit))
            with self.subTest(edit=edit is None), patch.object(site_custody, "raw_file", side_effect=change):
                self.assertEqual(self.call("status")["reason"], site_link.PENDING if edit is None else site_link.CHANGED)
        self.assertEqual(saved, self.saved())
        self.assertEqual(self.call("status")["result"], "prepared")
        self.assertEqual(self.sends(), 1)
        self.assertFalse(self.host.argv or self.host.signed)

    def test_lost_request_and_missing_original_do_not_reenter_the_provider(self):
        original = self.client.exchange
        def disconnect(request, target):
            if request["action"] == "site-bind":
                raise Blocked("simulated-unknown-write")
            return original(request, target)
        with patch.object(site_check, "bind", wraps=site_check.bind) as bind:
            with patch.object(self.client, "exchange", side_effect=disconnect):
                self.assertEqual(self.call("accept")["reason"], "simulated-unknown-write")
            saved = self.saved()
            self.assertEqual(next(reversed(saved["rows"])), "intent-site")
            self.assertEqual(self.call("resume")["reason"], site_link.PENDING)
            bind.assert_not_called()
        self.assertEqual((self.saved(), self.sends()), (saved, 0))
        self.assertFalse(self.path.exists() or self.host.signed or self.host.argv)

    def test_unsent_does_not_borrow_another_window_or_consume_a_second_slot(self):
        exchange = self.client.exchange
        def expire(request, target):
            if request["action"] == "site-bind":
                raise sources.Unsent(goal_link.STALE)
            return exchange(request, target)
        with patch.object(self.client, "exchange", side_effect=expire):
            self.assertEqual(self.call("prepare")["reason"], goal_link.STALE)
        saved = self.saved()
        self.assertEqual(saved["rows"]["unsent-site"], dict(reason=goal_link.STALE))
        self.assertEqual(self.call("accept")["reason"], site_link.PENDING)
        self.assertEqual((self.sends(), self.saved()), (0, saved))
        self.assertFalse(self.path.exists() or self.host.signed or self.host.argv)

    def test_changed_anchor_at_key_use_cannot_be_signed_or_reissued(self):
        def change(*args):
            self.site.record["original"] = h("different-custody")
            return self.host.case.original / "not-an-agent"
        with patch.dict(self.site.record), patch.object(issuer, "signing_socket", side_effect=change):
            self.assertEqual(self.call("accept")["reason"], site_link.CHANGED)
        self.assertIn("intent-grant", self.saved()["rows"])
        self.assertFalse(self.call("resume")["ok"])
        self.assertEqual([a for _, _, a in self.host.calls].count("issue"), 1)
        self.assertFalse(self.host.signed or self.host.argv)

    def expire_at_write(self, delta):
        # Advance at the last independent source read, then spend the remaining
        # millisecond in the durable write. Transport time cannot revive the window.
        due = self.host.until * 1000
        held, write = site_custody.held, site_custody.put
        clock = [self.host.now * 1000]
        armed = []
        active = []
        original = site_check.bind

        def bind(**kwargs):
            value = original(**kwargs)
            armed.append(True)
            return value

        def advance(*args):
            value = held(*args)
            if armed:
                clock[0] = due + delta
            return value

        def finish(*args, **kw):
            active.append(clock[0] - due)
            write(*args, **kw)
            clock[0] = due

        with patch.object(goal_link.goal, "now_ms", side_effect=lambda: clock[0]), \
                patch.object(site_custody, "held", side_effect=advance), \
                patch.object(site_check, "bind", side_effect=bind), patch.object(site_custody, "put", side_effect=finish):
            self.assertEqual(self.call("prepare")["reason"], goal_link.STALE)
        self.assertTrue(armed)
        self.assertEqual(active, [-1] if delta < 0 else [])
        self.assertEqual("receipt-site" in self.saved()["rows"], delta < 0)
        self.assertEqual(self.path.exists(), delta < 0)
        self.assertFalse(self.host.argv or self.host.signed)
        self.assertNotIn("inspect", [a for _, _, a in self.host.calls])
        self.assertEqual(self.sends(), 1)

    def test_last_millisecond_archives_late_reply_only(self):
        self.expire_at_write(-1)

    def test_cutoff_blocks_exclusive_write(self):
        self.expire_at_write(0)

    def test_after_cutoff_blocks_exclusive_write(self):
        self.expire_at_write(1)
