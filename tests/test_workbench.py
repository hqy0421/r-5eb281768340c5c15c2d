from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from graintrace.archive import Store
from graintrace.http import server

FIXTURE = Path(__file__).resolve().parents[1] / "data" / "studio.json"
QUERY = {"target": [64, 12, 8], "tolerance": 2, "layer": "veil>field", "zone": ""}


class WorkbenchTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "study.sqlite3"
        store = Store(self.path)
        store.seed(FIXTURE)
        self.http = server(store, port=0)
        self.addCleanup(self.http.server_close)
        thread = Thread(target=self.http.serve_forever)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(self.http.shutdown)

    def request(self, path, body=None, expected=200):
        address = f"http://127.0.0.1:{self.http.server_port}{path}"
        if body is None:
            request = Request(address)
        else:
            request = Request(address, json.dumps(body).encode(), {"Content-Type": "application/json"})
        try:
            response = urlopen(request, timeout=5)
        except HTTPError as error:
            response = error
        with response:
            self.assertEqual(response.code, expected)
            if response.headers.get_content_type() == "application/json":
                return json.load(response)
            return response.read().decode()

    def comparison(self, **updates):
        return self.request("/api/compare", dict(QUERY, **updates))

    def plan(self, budget=6):
        return self.request("/api/preview", {"query": QUERY, "candidate": "b2-3-5", "budget": budget})

    def issue_body(self, plan, code="first-ticket"):
        return {key: plan[key] for key in ("query", "candidate", "budget", "fingerprint")} | {"code": code}

    def create_batch(self, code, name="Hand entry"):
        self.request("/api/batches", {"code": code, "label": name}, 201)

    def add(self, batch, slot, kind, color, expected=201, **settings):
        return self.request(
            f"/api/batches/{batch}/readings", {"slot": slot, "kind": kind, "color": color, **settings}, expected
        )

    def returned_body(self, issued, batch="return-01"):
        readings = {
            entry["slot"]: [60, 0, 0] if entry["kind"] == "control" else [64, 12, 8]
            for entry in issued["entries"]
        }
        return {"batch": batch, "label": "First tray return", "readings": readings}

    def test_web_entry_serves_document_and_assets(self):
        self.assertIn('id="compare-form"', self.request("/"))
        self.assertIn("/api/compare", self.request("/app.js"))
        self.assertIn(".tray", self.request("/style.css"))
        self.request("/data/studio.json", expected=404)

    def test_studio_readback_links_issue_and_archived_return(self):
        plan = self.plan()
        issued = self.request("/api/tickets", self.issue_body(plan), 201)
        packet = self.request("/api/tickets/first-ticket/brief")
        self.assertEqual(packet["issued"], len(issued["entries"]))
        self.assertFalse(packet["closed"])
        print_view = self.request("/exports/tickets/first-ticket.html")
        self.assertIn("Bench measurements", print_view)
        self.request("/api/tickets/first-ticket/results", self.returned_body(issued), 201)
        packet = self.request("/api/tickets/first-ticket/brief")
        self.assertTrue(packet["closed"])
        self.assertEqual(packet["returned"], packet["issued"])
        self.assertIn("return-01", self.request("/exports/tickets/first-ticket.csv"))
        self.assertEqual(self.request("/api/ticket-overview")["returned"], 1)

    def test_whole_tray_csv_is_validated_before_any_archive_write(self):
        prefix = "slot,kind,step,band,layer,lightness,axis_a,axis_b\n"
        good = prefix + "A1,control,,,,60,0,0\nA2,tile,4,2,veil>field,64,12,8\n"
        broken = good + "A2,tile,4,2,veil>field,70,12,8\n"
        inspected = self.request("/api/read-tray", {"csv": broken})
        self.assertIn("Repeated reading", inspected["issues"][0]["detail"])
        self.request("/api/import-tray", {"code": "new-tray", "label": "Entry", "csv": broken}, 400)
        self.request("/api/batches/new-tray/audit", expected=404)
        self.request("/api/import-tray", {"code": "new-tray", "label": "Entry", "csv": good}, 201)
        audit = self.request("/api/batches/new-tray/audit")
        self.assertEqual(audit["zones"][0]["reference_reports"][0]["tile_ids"], ["new-tray:A2"])
        raw = self.request("/exports/batches/new-tray.csv")
        restarted = self.request("/api/read-tray", {"csv": raw})
        self.assertEqual(restarted["filled"], ["A1", "A2"])

    def test_study_version_and_workshop_note_do_not_change_observations(self):
        work = self.request("/api/workbench")
        reading = work["history"][0]
        notes = {"batch": reading["batch"], "slot": reading["slot"], "author": "K. Lee",
                 "category": "surface", "message": "Check the appearance again.", "revision": None}
        saved = self.request("/api/notebook", notes)
        self.assertEqual(saved["revision"], 1)
        self.request("/api/notebook", notes, 409)
        self.assertEqual(self.request("/api/notebook")["notes"][0]["message"], notes["message"])
        setup = {"code": "main-study", "title": "Linen <sample>", "editor": "K. Lee",
                 "query": QUERY, "purpose": "Review contrast", "revision": None}
        self.assertEqual(self.request("/api/studies", setup)["revision"], 1)
        self.request("/api/studies", setup, 409)
        next_query = dict(QUERY, tolerance=1.2)
        self.request("/api/studies", dict(setup, query=next_query, revision=1))
        self.assertEqual([row["revision"] for row in self.request("/api/studies/main-study/history")], [2, 1])
        self.assertIn("Linen &lt;sample&gt;", self.request("/exports/studies/main-study.html"))
        self.assertIn("Corrected L*", self.request("/exports/studies/main-study.csv"))
        self.assertEqual(self.request("/api/workbench")["history"], work["history"])

    def test_evidence_views_preserve_missing_and_share_a_single_tolerance_input(self):
        report = self.request("/api/report", QUERY)
        self.assertEqual(sum(report["coverage"]["counts"].values()), 91)
        active = self.request("/api/sensitivity", {"query": QUERY, "thresholds": [2, 1, 4]})
        self.assertEqual([entry["tolerance"] for entry in active["checks"]], [1, 2, 4])
        self.assertEqual(active["checks"][1]["qualifying"], report["counts"]["qualified"])
        usage = [row["qualifying"] for row in active["checks"]]
        self.assertEqual(usage, sorted(usage))
        self.assertEqual(active["checks"][1]["missing"], report["counts"]["without_reference"])
        self.assertTrue(report["swatches"]["target"]["hex"].startswith("#"))

    def test_comparison_keeps_zone_and_layer_identity_and_splits_on_gaps(self):
        evaluated = self.comparison()
        candidates = evaluated["candidates"]
        self.assertEqual([item["key"] for item in candidates], ["b2-3-5", "b3-4-5", "b2-7-8"])
        first = {tile["id"]: tile for tile in evaluated["comparisons"]}
        self.assertEqual(first["linen-01:A2"]["corrected"], [63, 12, 9])
        self.assertEqual(first["linen-01:A2"]["controls"], ["linen-01:A1"])
        self.assertIsNone(first["linen-02:C2"]["distance"])
        self.assertFalse(first["linen-02:A3"]["qualifies"])
        self.assertTrue(all(tile["zone"] == "B" for tile in self.comparison(zone="B")["comparisons"]))
        reverse = self.comparison(layer="field>veil")
        self.assertEqual([item["key"] for item in reverse["candidates"]], ["b2-4-5"])

    def test_entered_control_enables_same_zone_history(self):
        self.create_batch("new-study")
        setting = {"step": 6, "band": 2, "layer": "veil>field"}
        self.add("new-study", "C2", "tile", [61, 13, 6], **setting)
        self.add("new-study", "A1", "control", [57, 1, -2])
        before = self.comparison()
        row = next(tile for tile in before["comparisons"] if tile["id"] == "new-study:C2")
        self.assertIsNone(row["corrected"])
        self.add("new-study", "C1", "control", [57, 1, -2])
        after = self.comparison()
        self.assertIn("b2-3-8", [item["key"] for item in after["candidates"]])

    def test_issued_layout_covers_its_zones_and_returns_atomically(self):
        plan = self.plan()
        self.assertEqual([entry["slot"] for entry in plan["entries"]], ["A1", "A2", "B1", "B2", "C1", "C2"])
        self.assertEqual([entry["step"] for entry in plan["entries"] if entry["kind"] == "tile"], [3, 4, 5])
        ticket = self.request("/api/tickets", self.issue_body(plan), 201)
        incomplete = self.returned_body(ticket)
        del incomplete["readings"]["C2"]
        self.request("/api/tickets/first-ticket/results", incomplete, 400)
        self.assertNotIn("return-01", [row["code"] for row in self.request("/api/workbench")["batches"]])
        full = self.returned_body(ticket)
        self.request("/api/tickets/first-ticket/results", full, 201)
        self.request("/api/tickets/first-ticket/results", full, 409)
        self.add("return-01", "C3", "control", [60, 0, 0], expected=409)
        snapshot = Store(self.path)
        with snapshot.transaction() as db:
            self.assertEqual(snapshot.ticket(db, "first-ticket")["result_batch"], "return-01")
        rows = self.comparison()["comparisons"]
        returned = next(tile for tile in rows if tile["id"] == "return-01:C2")
        self.assertEqual((returned["step"], returned["controls"], returned["distance"]), (5, ["return-01:C1"], 0))

    def test_stale_previews_and_duplicate_slots_cannot_change_archive(self):
        plan = self.plan(2)
        self.create_batch("fresh-set")
        self.add("fresh-set", "A1", "control", [60, 0, 0])
        self.add("fresh-set", "A1", "control", [60, 0, 0], expected=409)
        self.add("fresh-set", "A2", "tile", [64, 12, 8], step=3, band=2, layer="veil>field")
        self.request("/api/tickets", self.issue_body(plan), 409)
        self.assertEqual(self.request("/api/workbench")["tickets"], [])
        self.request("/api/tickets", self.issue_body(self.plan(2)), 201)

    def test_simultaneous_returns_create_one_batch(self):
        plan = self.plan(3)
        ticket = self.request("/api/tickets", self.issue_body(plan), 201)

        def send(batch):
            address = f"http://127.0.0.1:{self.http.server_port}/api/tickets/first-ticket/results"
            body = json.dumps(self.returned_body(ticket, batch)).encode()
            try:
                with urlopen(Request(address, body, {"Content-Type": "application/json"}), timeout=5) as response:
                    return response.code
            except HTTPError as error:
                with error:
                    return error.code

        with ThreadPoolExecutor(2) as pool:
            statuses = sorted(pool.map(send, ["east-return", "west-return"]))
        self.assertEqual(statuses, [201, 409])
        archive = self.request("/api/workbench")
        returned = archive["tickets"][0]["result_batch"]
        self.assertEqual([row["code"] for row in archive["batches"] if row["code"].endswith("-return")], [returned])

    def test_witness_group_registers_early_and_tracks_which_side_is_missing(self):
        self.request("/api/witness-groups",
                     {"code": "linen-run", "label": "Linen group 7", "held_step": 3}, 201)
        # A group may be registered again only with a new code.
        self.request("/api/witness-groups",
                     {"code": "linen-run", "label": "Duplicate", "held_step": 3}, 409)
        index = self.request("/api/witness-groups")
        self.assertEqual(index["total"], 1)
        self.assertEqual(index["awaiting"], 1)
        group = index["groups"][0]
        self.assertEqual(group["missing"], ["witness", "final"])
        self.assertFalse(group["complete"])

        self.create_batch("run-07")
        self.add("run-07", "A2", "witness", [58, 10, 6],
                 step=3, band=2, layer="veil>field")
        linked = self.request("/api/witness-groups/witness",
                              {"group": "linen-run", "batch": "run-07", "slot": "A2"}, 201)
        self.assertEqual(linked["kind"], "witness")
        group = self.request("/api/witness-groups")["groups"][0]
        self.assertEqual(group["missing"], ["final"])
        self.assertEqual(group["witness"]["id"], "run-07:A2")
        # Linking a second witness to the same group is rejected.
        self.request("/api/witness-groups/witness",
                     {"group": "linen-run", "batch": "run-07", "slot": "A2"}, 409)
        # An unknown reading cannot be linked.
        self.request("/api/witness-groups/final",
                     {"group": "linen-run", "batch": "run-07", "slot": "B3"}, 404)

        self.add("run-07", "B3", "tile", [64, 12, 8],
                 step=5, band=2, layer="veil>field")
        self.request("/api/witness-groups/final",
                     {"group": "linen-run", "batch": "run-07", "slot": "B3"}, 201)
        index = self.request("/api/witness-groups")
        group = index["groups"][0]
        self.assertTrue(group["complete"])
        self.assertEqual(group["missing"], [])
        self.assertEqual(index["complete"], 1)
        self.assertEqual(group["final"]["id"], "run-07:B3")
        self.assertEqual(group["held_step"], 3)

    def test_witness_readings_never_count_as_finished_tiles(self):
        self.create_batch("held-set")
        witness_color = [90, 40, 40]
        self.add("held-set", "A1", "control", [60, 0, 0])
        self.add("held-set", "A2", "witness", witness_color,
                 step=4, band=2, layer="veil>field")
        # The witness is visible in the raw archive history with its own kind.
        history = self.request("/api/workbench")["history"]
        stored = next(row for row in history if row["id"] == "held-set:A2")
        self.assertEqual(stored["kind"], "witness")
        self.assertEqual(stored["color"], witness_color)
        # But comparison evidence, candidates and distances ignore it entirely.
        evaluated = self.comparison()
        self.assertNotIn("held-set:A2", {tile["id"] for tile in evaluated["comparisons"]})
        self.assertTrue(all(tile["kind"] == "tile" for tile in evaluated["comparisons"]))
        # A finished tile in the same slot coordinates does participate.
        self.add("held-set", "A3", "tile", [64, 12, 8],
                 step=4, band=2, layer="veil>field")
        evaluated = self.comparison()
        ids = {tile["id"]: tile for tile in evaluated["comparisons"]}
        self.assertIn("held-set:A3", ids)
        self.assertNotIn("held-set:A2", ids)
        self.assertTrue(ids["held-set:A3"]["qualifies"])

    def test_witness_group_validation_rejects_bad_codes_and_steps(self):
        self.request("/api/witness-groups",
                     {"code": "Bad Code", "label": "x", "held_step": 3}, 400)
        self.request("/api/witness-groups",
                     {"code": "ok-group", "label": "x", "held_step": 99}, 400)
        self.request("/api/witness-groups",
                     {"code": "ok-group", "label": "  ", "held_step": 3}, 400)
        self.assertEqual(self.request("/api/witness-groups")["total"], 0)
        self.request("/api/witness-groups/witness",
                     {"group": "missing", "batch": "x", "slot": "A2"}, 404)
