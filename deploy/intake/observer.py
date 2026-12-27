"""Read only the mounted, independently administered evidence for this delegation.

Native coverage may already cover a protected pair of patterns. Never request a new reservation,
list collaborators, infer inactivity from vacant refs or generate a replacement observation.
"""
import os
import time

from delivery import public_order as public
from delivery.common import digest, fields, fingerprint, require
from delivery.private_order import natural
from . import investigation
from .sources import fact


class Observer:
    def __init__(self, root, scope):
        self.root, self.scope = root, scope

    def read(self, name, reason):
        value = fact(self.root, name, reason)
        fields(value, "scope repository_id at through data")
        require(value["scope"] == self.scope and natural(value["repository_id"]) == public.REPOSITORY_ID
                and natural(value["at"]) <= int(time.time()) < natural(value["through"]), reason)
        return value

    @staticmethod
    def capture(name, original, facts):
        anchor = fingerprint(original)
        return dict(reference=name + "-" + anchor[7:], capture=anchor, at=original["at"],
                    through=original["through"], facts=facts)

    def branches(self, subject):
        reason = "unverified-branch-exclusivity"
        if os.path.lexists(self.root / "ref-controls"):
            # A single authoritative writer boundary plus its pre-existing drain record.
            # Never fall back to another source when the selected record is stale or conflicting.
            require(not os.path.lexists(self.root / "ref-leases"), reason)
            original = self.read("ref-controls", reason)
            raw = dict(repository_id=original["repository_id"], order=subject["order"],
                       actor=subject["github_actor"], controls=original["data"])
            investigation.controlled_refs(raw, subject, original["through"], original["at"])
            return self.capture("ref-controls", original, raw)
        original = self.read("ref-leases", reason)
        row = fields(original["data"], "actor leases")
        require(natural(row["actor"]) == subject["github_actor"] and type(row["leases"]) is list
                and len(row["leases"]) == 2, reason)
        branches = {}
        for suffix in ("candidate", "integration"):
            name = subject["branch" if suffix == "candidate" else "integration"]
            ref = "refs/heads/" + name
            pattern = "refs/heads/ae-rehearsal/*/" + suffix
            matches = [lease for lease in row["leases"] if lease["ref"] in (ref, pattern)]
            require(len(matches) == 1 and ref.startswith("refs/heads/ae-rehearsal/")
                    and ref.endswith("/" + suffix) and ref.count("/") == 4, reason)
            lease = fields(matches[0], "ref since through reservation checks")
            checks = {}
            for kind, check in fields(lease["checks"], " ".join(investigation.RACES)).items():
                fields(check, "source conflicts evidence")
                # Project the managed coverage of this exact ref, including writes already in flight.
                scope = fingerprint([subject["repository_id"], subject["order"], row["actor"], ref,
                                     lease["since"], lease["through"], digest(lease["reservation"]), kind])
                checks[kind] = dict(check, scope=scope)
            branches[name] = dict(lease, ref=ref, checks=checks)
        raw = dict(repository_id=original["repository_id"], order=subject["order"],
                   actor=row["actor"], branches=branches)
        investigation.exclusive(raw, subject, original["through"], original["at"])
        return self.capture("lease", original, raw)

    def receivers(self, subject, workflows, hooks):
        original = self.read("recipients", "incomplete-recipient-inventory")
        row = fields(original["data"], "applications organization_hooks inventory_evidence receivers")
        proof = fields(row["inventory_evidence"], "applications organization_hooks")
        # The two public inventories come straight from github.api, which strips URLs and configs.
        inventory = dict(proof, workflows=fingerprint(["workflows", workflows]), hooks=fingerprint(["hooks", hooks]))
        raw = dict(row, inventory_evidence=inventory, workflows=workflows, hooks=hooks)
        return self.capture("recipients", original, raw)

    def billing(self, subject):
        original = self.read("tariffs", "unknown-or-paid-usage")
        row = fields(original["data"], "owner_id visibility runner units")
        raw = dict(row, repository_id=original["repository_id"])
        investigation.cost(raw, subject, original["through"])
        return self.capture("tariffs", original, raw)

    def recheck(self, subject, report):
        """Read the same independently retained originals again without renewing the time window."""
        rows = report["records"]
        applications = rows["applications"]["facts"]
        for kind, current in (("idle", self.branches(subject)), ("billing", self.billing(subject)),
                              ("applications", self.receivers(subject, applications["workflows"],
                                                              applications["hooks"]))):
            require(current.pop("through") >= report["through"] and fingerprint(current) == fingerprint(rows[kind]),
                    "expired-or-changed-investigation")
