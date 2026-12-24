"""Local Colima evidence. No Kubernetes projection, dry run, merge challenge or gate."""
import re
import time

from .acceptance import Progress
from .common import (MAX_AGE, digest, envelope, fields, fingerprint, identifier, read, require)
from .journal import locked, nonce
from .provenance import check_continuity, compare


def capacity(required, available):
    keys = "cpu_millis memory_bytes disk_bytes"
    fields(required, keys)
    fields(available, keys)
    require(all(type(n) is type(available[k]) is int and 0 < n <= available[k]
                for k, n in required.items()), "insufficient-local-capacity")


def local_target(local):
    fields(local, "runtime name volume network data")
    name = identifier(local["name"])
    require(re.fullmatch("ae-private-[a-z0-9][a-z0-9-]{7,39}", name)
            and local == dict(runtime="colima", name=name, volume=name + "-data",
                              network=name + "-net", data="synthetic"), "unapproved-local-target")
    return name


def validate_site(order):
    site = fields(order["colima"], "local field capacity")
    require(order["target"]["context"] == local_target(site["local"]), "unapproved-local-target")
    digest(site["field"])
    capacity(site["capacity"], site["capacity"])


def assessment(order, export):
    site = order["colima"]
    require(export["source"] == "colima-capacity" and export["local"] == site["local"]
            and export["environment"] == order["environment"], "wrong-local-environment")
    capacity(site["capacity"], export["available"])
    return dict(snapshot=fingerprint(export), required=site["capacity"], available=export["available"])


class LocalProgress(Progress):
    """Reuse v1's frozen start, claims, evidence ledger and read-only recovery."""
    def apply(self, event):
        action = event["action"]
        require(action in ("consume", "plan", "colima-ready", "claim", "finish", "resume", "conflict"),
                "unsupported-local-action")
        if action in ("claim", "finish", "resume"):
            require(self.admission is not None, "local-verification-required")
        if action != "colima-ready":
            return super().apply(event)
        require(self.plan and self.admission is None and not self.conflict, "wrong-local-plan")
        row = fields(event["data"], "source plan order local environment fixture image platform "
                                   "running isolated observed_at evidence")
        order = self.order
        require(row["source"] == "colima-inspect" and row["plan"] == fingerprint(self.plan)
                and row["order"] == self.binding and row["local"] == order["colima"]["local"]
                and all(row[k] == order[k] for k in ("image", "environment", "fixture"))
                and row["platform"] == order["target"]["platform"]
                and row["running"] is True and row["isolated"] is True, "wrong-local-runtime")
        at = row["observed_at"]
        require(type(at) is int and self.admission_after < at <= event["at"] <= at + MAX_AGE,
                "stale-or-future-evidence")
        self.record(row["evidence"])
        self.admission = dict(review="private-colima-only", evidence=row["evidence"], observed_at=at)


def local_plan(args, order):
    require(args.repo and args.snapshot and args.live and not args.offline and not args.collect
            and not any((args.context, args.namespace, args.kubeconfig)), "usage")
    live, export = read(args.live), read(args.snapshot)
    with locked(args.state) as journal:
        progress = LocalProgress(order, journal, planning=True)
        challenge = order["start"]
        since = journal.events[0]["at"]
        progress.change("consume", dict(challenge=challenge, order=progress.binding, live=live["evidence"],
                                        export=export["evidence"], facts=[], sources=[]))
        comparison = compare(order, args.repo, live, challenge, since, frozen=progress.start)
        check_continuity(progress.start, comparison)
        envelope(export, order, "source local environment available", challenge, since)
        resources = assessment(order, export)
        progress.check_attempt(resources["snapshot"])
        now = int(time.time())
        require(0 <= now - min(live["observed_at"], export["observed_at"]) <= MAX_AGE,
                "stale-or-future-evidence")
        baseline = dict(comparison=comparison, resources=resources, live=live["evidence"],
                        export=export["evidence"], observed_at=max(live["observed_at"], export["observed_at"]))
        progress.change("plan", dict(order=progress.binding, baseline=baseline, run=nonce()))
        return dict(order=progress.binding, head=journal.head, baseline=baseline, rejected_plans=0,
                    admission_after=progress.admission_after, site=fingerprint(order["colima"]),
                    planned=len(order["cases"]), offline=False)
