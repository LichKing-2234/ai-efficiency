"""Anonymous held inputs for the installed P1. Never generate a real key, approval or observation."""
from copy import deepcopy
import time

from delivery.common import fingerprint as h, sha256
from delivery.flow import directory, frame, wire
from delivery.private_order import put
from intake import issuer
from isolated import business, directory as actions, scenarios, site_effects


class SyntheticSite:
    def __init__(self, case):
        self.case = case

    @staticmethod
    def coverage(oracle):
        """Build all three private columns independently, using only pre-registration inputs."""
        rows = oracle["bindings"]
        keys = actions.bind(oracle["directory"], rows["candidate"])
        retained = business.freeze_selection(oracle, keys)
        checks = {}
        for row in rows["promoted"]:
            params = row["parameters"]
            definition = business.definition_for(dict(freeze=dict(directory=keys)), row["probe"], params)
            scope = retained[scenarios.SEQUENCE.index(params["number"])]
            if params["number"] == 2:
                scope = scope["candidate"]
            schema = business.predicates_for(definition=definition)
            omitted = business.retained(schema, scope)
            predicates = dict(schema=schema["schema"], binding=schema["binding"], record_only=scope,
                              checks={k: values[-1] for k, values in schema["checks"].items() if k not in omitted})
            effects = {k: values[0] for k, values in site_effects.effects_for(definition=definition).items()}
            checks.setdefault(row["case"], {})[row["step"]] = dict(action=h(row), predicates=predicates,
                                                                   effects=effects)
        return checks

    def hold(self, ports, proof):
        recipe = self.case.recipe
        oracle = recipe["references"]["oracle.json"]
        raw = self.case.blobs["field-" + oracle[7:]]
        value = frame(raw)
        rows = value["bindings"]["promoted"]
        self.expected = dict(version=1, source=recipe["source"], commission=issuer.mandate(proof),
                             inspector=value["inspector"], oracle=oracle)
        self.packet = dict(deepcopy(self.expected), nonce=h(["example-only", proof["key"], oracle])[7:],
                           checks=self.coverage(value))
        self.expected.update(anchor=sha256(wire(self.packet)), promoted=h(rows))
        self.record = dict(key=proof["key"], scope=ports.scope, custodian=ports.subjects["monitor"],
                           archive=directory(self.case.port.vault), at=time.time_ns() // 1_000_000,
                           original=h("synthetic-first-anchor"), access=h("synthetic-vault-membership"),
                           projection=deepcopy(self.expected))
        self.path = self.case.port.vault / ("site-packet-" + self.expected["anchor"][7:])
        put(self.path, wire(self.packet), exclusive=True)
