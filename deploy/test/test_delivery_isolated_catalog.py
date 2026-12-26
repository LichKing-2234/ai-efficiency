"""Fixture and observation contracts. Pure data only, no SQL connection or UI process."""
import unittest
import json

import test_delivery_isolated as unit
from delivery.common import Blocked
from isolated import actions, browser, formal, probe, relay


SITE = "ae-private-fixture-one"


def fixture():
    return probe.Directory(SITE)


def model(switch=False, saved=False):
    return fixture().expected([10, 11], [1, 2, 3, 4, 5], switch, saved)


class Layout(unittest.TestCase):
    def test_only_real_candidates_marked_and_error_is_http(self):
        cat = fixture()
        source = dict(code=200, data=dict(items=[dict(display_name="Sample", user_id=1),
                                               dict(display_name="Another", user_id=2)]))
        raw = probe.encode(source)
        out = probe.transform(cat, 30, 0, "ok", raw)
        self.assertEqual(out[0], 200)
        self.assertEqual([r["display_name"] for r in json.loads(out[1])["data"]["items"]],
                         [cat.marker(30, 1)+" "+r["display_name"] for r in source["data"]["items"]])
        self.assertNotEqual(cat.marker(30, 1), cat.marker(30, 3))
        diagnostic = dict(code=200, data=dict(items=[], unmatched_representatives=[
            dict(display_name="Unknown", directory_member_external_id="member-"+cat.key+"missing")]))
        altered = probe.transform(cat, 31, 1, "diagnostic", probe.encode(diagnostic))
        self.assertEqual(json.loads(altered[1])["data"]["unmatched_representatives"][0]["display_name"],
                         cat.marker(31, 2))
        self.assertEqual(probe.transform(cat, 34, 0, "error", raw)[0], 503)
        self.assertEqual(probe.transform(cat, 14, 1, "real", raw), (200, raw))
        for kind, body in [("ok", diagnostic), ("diagnostic", source), ("abort", source),
                           ("ok", dict(code=503, data=source["data"]))]:
            with self.assertRaises(RuntimeError):
                probe.transform(cat, 30, 0, kind, probe.encode(body))

    def test_prepared_site_differs_from_old_and_matches_source_and_role_manifest(self):
        cat = fixture()
        ids = [cat.dept(i) for i in range(1, 1001)]
        labels = [cat.label(i) for i in range(1, 1001)]
        order = list(zip(labels, ids))
        self.assertEqual(order, sorted(order))
        self.assertEqual(len(set(ids)), 1000)
        self.assertEqual([labels.count(cat.label(n)) for n in (3, 4, 101, 999)], [2, 2, 1, 1])
        self.assertEqual(cat.path(3).split(" / ")[0], cat.label(1))
        self.assertEqual(cat.path(4).split(" / ")[0], cat.label(2))
        self.assertTrue(cat.deb[1].startswith(cat.deb[0]) and cat.deb[1] != cat.deb[0])
        self.assertIn(cat.deb[1], cat.label(999))
        self.assertNotEqual(cat.path(999), cat.raw(999))
        self.assertNotEqual(cat.label(999), cat.alternate(999))
        self.assertEqual(relay.account("user", SITE), cat.account("a"))
        self.assertEqual(relay.account("admin", SITE), cat.account("admin"))
        self.assertNotEqual(probe.Directory("ae-private-fixture-two").dept(999), cat.target)
        script = actions.fixture_sql(SITE, prepared=True)
        self.assertNotIn(b"__KEY__", script)
        self.assertIn(b"ORDER BY n DESC", script)
        self.assertIn(b"CREATE TRIGGER ae_isolated_record", script)
        self.assertNotEqual(actions.fixture_sql(SITE), script)

    def test_readback_ties_both_sources_to_same_generated_roles_and_order(self):
        doc = dict(site=SITE, script=actions.fixture(SITE, prepared=True), count=1000, roles=["admin", "user"],
                   database=model())
        self.assertEqual(formal.seed(dict(seed=doc)), doc)
        for changed in (model(True), model(saved=True), dict(model(), inventory="wrong"),
                        dict(model(), people=[2, 2, 3, 4, 5]), dict(model(), sources=[10, 10])):
            with self.subTest(changed=changed["source"]), self.assertRaises(Blocked):
                formal.seed(dict(seed=dict(doc, database=changed)))
        self.assertIn("UPDATE directory_sync_runs", probe.adjustment("switch"))
        self.assertIn("UPDATE directory_sync_runs", probe.adjustment("restore"))
        with self.assertRaises((KeyError, RuntimeError)):
            probe.adjustment("other")

    def test_only_one_additive_replace_all_on_active_source(self):
        cat = fixture()
        fields = "department_external_id department_display_path approver_user_id enabled".split()
        rows = model()["rows"]
        choice = cat.row(999, 1)
        items = [dict(zip(fields, x)) for x in [*rows, choice]]
        payload = dict(mode="replace_all", items=items)
        self.assertTrue(browser.permit_put(payload, rows, choice, cat))
        for data in (dict(payload, mode="replace_departments"), dict(payload, items=items[1:]),
                     dict(payload, items=items + [items[-1]]),
                     dict(payload, items=[dict(items[0], enabled=False), *items[1:]])):
            self.assertFalse(browser.permit_put(data, rows, choice, cat))
        self.assertFalse(browser.permit_put(payload, rows, cat.row(999, 2), cat))
        self.assertFalse(browser.permit_put(payload, model(True)["rows"], choice, cat))
