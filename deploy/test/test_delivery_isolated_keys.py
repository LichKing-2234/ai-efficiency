"""Synthetic ordered input only. No business fixtures, predicates or HTTP."""
from copy import deepcopy

import test_delivery_isolated as unit
import test_delivery_isolated_execution as execution
from delivery.common import Blocked, decode, sha256
from delivery.flow import wire
from isolated import frozen, matrix


def sequence(values):
    return sha256("".join(x + "\n" for x in values).encode())[7:]


def sample(candidate):
    # Test-only custodian constructs independent input files, not acceptance evidence.
    steps, mapping, aux = [], [], []
    for row in candidate:
        params = row.get("parameters", {})
        if row["probe"] == "browser.focus":
            aux.append(dict(stable_id=params["supplement"], aux_ordinal=len(aux)+1,
                            writes=dict(business_write_cap=0, fixture_adjust_cap=0, writes_allowed=[])))
        elif params.get("abort") is None:
            key = params.get("group", "sample-" + str(len(mapping)))
            mapping.append(dict(case=row["case"], step=row["step"], stable_id=key))
            if row["probe"] == "browser.race":
                for i, release in enumerate([None, *params["order"]]):
                    steps.append(dict(stable_id=key, join_key=f"{key}#{i}", step=i, state_id=len(steps)+1,
                                      arrived_generation=None if release is None else release+1,
                                      arrived_department=None if not i else "synthetic",
                                      arrived_kind=None if not i else "example-kind"))
    keys = dict(schema="offline/v1", rule="one key per line", counts=dict(items=210, races=180, states=702, aux=6),
                logical_keys_210=sequence(["opaque"]), stable_ids_210=sequence(x["stable_id"] for x in mapping),
                race_ids_180=sequence(x["stable_id"] for x in steps if not x["step"]),
                race_join_keys_702=sequence(x["join_key"] for x in steps), aux_ids_6=sequence(x["stable_id"] for x in aux))
    originals = {"keys.json": wire(keys), "aux-6.json": wire(aux),
                 "race-steps-702.jsonl": b"".join(map(wire, steps))}
    return dict(originals={k: v.decode() for k, v in originals.items()},
                references={k: sha256(v) for k, v in originals.items()}, mapping=mapping)


class FrozenKeys(unit.Offline):
    def setUp(self):
        super().setUp()
        self.rows = execution.rows()
        self.data = sample(self.rows)
        self.raw = {k: v.encode() for k, v in self.data["originals"].items()}

    def test_partial_input_is_not_a_measurement_or_a_complete_mapping(self):
        partial = frozen.read_keys(originals=self.raw, references=self.data["references"])
        self.assertEqual(partial["observed"], None)
        self.assertIsNone(partial["items"])
        self.assertEqual((partial["races"], partial["states"], partial["aux"]), (180, 702, 6))
        self.assertNotIn("mapping", partial)
        for name in self.raw:
            for change in (b"", self.raw[name] + b" "):
                with self.subTest(name=name), self.assertRaises(Blocked):
                    frozen.read_keys(originals={**self.raw, name: change}, references=self.data["references"])
        with self.assertRaises(Blocked):
            frozen.read_keys(originals=dict(self.raw, extra=b"ignored"), references=self.data["references"])

    def test_equal_count_different_identity_arrival_or_step_is_rejected(self):
        projection = frozen.bind(self.data, self.rows)
        self.assertIsNone(frozen.verify(projection, self.rows))
        fault = dict(case="separate", step="read", probe="browser.race",
                     parameters=dict(self.rows[30]["parameters"], group="fault", abort=0))
        self.assertIsNone(frozen.verify(projection, [fault, *self.rows]))
        self.assertEqual(matrix.inventory([fault, *self.rows])["injections"], 1)
        for key, change in (
                ("rename", lambda r: r[30]["parameters"].update(group="other")),
                ("swap", lambda r: r.__setitem__(slice(2, 4), [r[3], r[2]])),
                ("move-aux", lambda r: r.__setitem__(slice(-2, None), [r[-1], r[-2]])),
                ("duplicate", lambda r: r.__setitem__(2, r[1])),
                ("missing", lambda r: r.pop()),
                ("fault", lambda r: r.__setitem__(30, fault)),
                ("move-generation", lambda r: r[30]["parameters"].update(order=[0, 1],
                                                                          states=["issued", "release-0", "release-1"])),
                ("move-step", lambda r: r[30]["parameters"]["states"].reverse())):
            rows = deepcopy(self.rows)
            change(rows)
            with self.subTest(change=key), self.assertRaises(Blocked):
                frozen.bind(self.data, rows)
            with self.subTest(reopen=key), self.assertRaises(Blocked):
                frozen.verify(projection, rows)

    def test_partial_sources_check_ordinals_joins_generation_and_auxiliary_write_policy(self):
        for name, changes in (
                ("race-steps-702.jsonl", [(0, dict(step=False)), (0, dict(arrived_generation=1)),
                   (1, dict(state_id=1)), (1, dict(join_key="foreign#1")), (1, dict(step=2)),
                   (1, dict(arrived_generation=True)), (1, dict(arrived_generation=1)),
                   (2, dict(arrived_generation=3)), (2, dict(stable_id="other")), (2, dict(arrived_kind=None))]),
                ("aux-6.json", [(1, dict(aux_ordinal=1)), (1, dict(stable_id="unknown")),
                                (2, dict(writes=dict(business_write_cap=1, fixture_adjust_cap=0, writes_allowed=[])))])):
            for index, change in changes:
                raw = self.raw[name]
                rows = list(map(decode, raw.splitlines())) if name.endswith("jsonl") else decode(raw)
                rows[index].update(change)
                altered = b"".join(map(wire, rows)) if name.endswith("jsonl") else wire(rows)
                with self.subTest(name=name, index=index, change=change), self.assertRaises(Blocked):
                    frozen.read_keys(originals={**self.raw, name: altered},
                                     references={**self.data["references"], name: sha256(altered)})

    def test_independent_id_digest_checks_even_a_consistently_renamed_pair(self):
        for change in ("rename", "duplicate", "short", "same-count-swap"):
            mapping = deepcopy(self.data["mapping"])
            if change == "short":
                mapping.pop()
            elif change == "duplicate":
                mapping[0]["stable_id"] = mapping[1]["stable_id"]
            elif change == "same-count-swap":
                a, b = mapping[:2]
                a["stable_id"], b["stable_id"] = b["stable_id"], a["stable_id"]
            else:
                mapping[0]["stable_id"] = "equal-count-substitute"
            with self.subTest(change=change), self.assertRaises(Blocked):
                frozen.bind(dict(self.data, mapping=mapping), self.rows)
