"""Run with: python3 -m unittest discover -s tests

No keys and no internet needed. Databar, HubSpot and Salesforce are replaced by
a small local server that answers in the shape their public docs describe.
"""

import contextlib
import csv
import io
import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import connect_rate
from optimizer import databar, phones, ranking, sources

GOOD = {"Is Valid": True, "Activity Score": 90, "Line Type": "Mobile", "Carrier": "Sample"}


class Fake(BaseHTTPRequestHandler):
    posts, headers_seen, statuses, tasks = [], [], [], {}
    credits, flaky = 100, 0
    answer, post_error, task_error, final = GOOD, None, None, {}

    @classmethod
    def reset(cls):
        cls.posts, cls.headers_seen, cls.statuses, cls.tasks = [], [], [], {}
        cls.credits, cls.flaky = 100, 0
        cls.answer, cls.post_error, cls.task_error, cls.final = GOOD, None, None, {}

    def reply(self, status, value):
        data = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Fake.posts.append((self.path, body))
        if Fake.post_error:
            return self.reply(Fake.post_error, {"error": "No"})
        task = f"task_{len(Fake.posts)}"
        Fake.tasks[task] = body["params"]
        self.reply(200, {"task_id": task, "status": "processing"})

    def do_GET(self):
        Fake.headers_seen.append(dict(self.headers))
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        if url.path == "/enrichments/":
            return self.reply(200, [{"id": 7, "name": "Verify phone number with Trestle", "data_source": "Trestle"},
                                    {"id": 8, "name": "Reverse phone with Trestle", "data_source": "Trestle"}])
        if url.path == "/user/me":
            return self.reply(200, {"balance": Fake.credits})
        if url.path == "/enrichments/7":
            return self.reply(200, {"id": 7, "name": "Verify phone number with Trestle", "price": 0.5,
                                    "params": [{"name": "phone_number", "is_required": True}]})
        if url.path.startswith("/tasks/"):
            if Fake.task_error:
                return self.reply(Fake.task_error, {"error": "Gone"})
            status = Fake.statuses.pop(0) if Fake.statuses else "completed"
            rows = Fake.tasks.get(url.path.split("/")[-1], [])
            return self.reply(200, {"status": status, "data": [Fake.answer for _ in rows], **Fake.final})
        if url.path == sources.HUBSPOT_PATH and Fake.flaky:
            Fake.flaky -= 1
            return self.reply(429, {})
        if url.path == sources.HUBSPOT_PATH:
            last = "after" in query
            person = {"id": "2" if last else "1", "properties": {"firstname": "Sam", "mobilephone": "2125550101"}}
            return self.reply(200, {"results": [person], **({} if last else {"paging": {"next": {"after": "1"}}})})
        if url.path.endswith("/query"):
            return self.reply(200, {"records": [{"attributes": {}, "Id": "1", "Account": {"attributes": {}, "Name": "A"},
                                                 "MobilePhone": "2125550101"}], "nextRecordsUrl": "/more"})
        if url.path == "/more":
            return self.reply(200, {"records": [{"attributes": {}, "Id": "2", "Account": None, "MobilePhone": None}]})
        self.reply(404, {})

    def log_message(self, *args):
        pass


class WithServer(unittest.TestCase):
    def setUp(self):
        Fake.reset()
        server = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}"
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        env = {"DATABAR_API_KEY": "k", "HUBSPOT_TOKEN": "h", "SALESFORCE_TOKEN": "s", "SALESFORCE_URL": self.url,
               "DATABAR_ENRICHMENT_ID": "", "no_proxy": "127.0.0.1"}
        for patch in (mock.patch.object(databar, "API", self.url), mock.patch.object(sources, "HUBSPOT", self.url),
                      mock.patch.object(connect_rate, "HERE", self.folder), mock.patch.dict(os.environ, env)):
            patch.start()
            self.addCleanup(patch.stop)

    def checker(self):
        return databar.Checker(self.folder / "data", wait=0)

    def cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            connect_rate.main(list(args))
        return out.getvalue()


class Phones(unittest.TestCase):
    def test_formats(self):
        for raw in ("2125550101.0", 2125550101.0, "(212) 555-0101", "212.555.0101", "+1 212 555 0101", "1-212-555-0101 ext. 9", "212 555 0101 x22"):
            self.assertEqual(phones.clean(raw), "+12125550101", raw)

    def test_rubbish(self):
        for raw in (None, "", "ask reception", "555-01", "012 555 0101", "+1 112 555 0101", "1" * 20):
            self.assertIsNone(phones.clean(raw), raw)

    def test_other_countries(self):
        self.assertEqual(phones.clean("07700 900123", "44"), "+447700900123")
        self.assertEqual(phones.clean("+44 7700 900123"), "+447700900123")
        self.assertEqual(phones.clean("0044 7700 900123"), "+447700900123")
        self.assertEqual(phones.clean("447700900123", "44"), "+447700900123")


class Ranking(unittest.TestCase):
    def put(self, score, line="Mobile", valid=True):
        return ranking.bucket("+1", {"is_valid": valid, "activity_score": score, "line_type": line})[0]

    def test_edges(self):
        self.assertEqual([self.put(s) for s in (100, 70, 69, 50, 31, 30, 0, None)],
                         [ranking.FIRST] * 2 + [ranking.LAST] * 3 + [ranking.SKIP] * 2 + [ranking.LAST])

    def test_line_types(self):
        want = {"Landline": ranking.NEXT, "FixedVOIP": ranking.NEXT, "Fixed VoIP": ranking.NEXT,
                "NonFixedVOIP": ranking.LAST, "TollFree": ranking.SKIP, "Toll-free": ranking.SKIP,
                "Premium": ranking.SKIP, "Voicemail": ranking.SKIP, "Other": ranking.LAST, "": ranking.LAST}
        for line, where in want.items():
            self.assertEqual(self.put(90, line), where, line)

    def test_invalid_beats_score(self):
        self.assertEqual(self.put(99, valid=False), ranking.SKIP)

    def test_shared_number_moves_down(self):
        result = {"+1": {"is_valid": True, "activity_score": 90, "line_type": "Mobile"}}
        self.assertEqual({r["bucket"] for r in ranking.rank([{}, {}], ["+1", "+1"], result)}, {ranking.NEXT})

    def test_forecast(self):
        one, two, three = ranking.forecast(0.05, 20, 40, 0.1, 5000)
        self.assertEqual([round(r["dials"]) for r in (one, two, three)], [2000, 1000, 667])
        self.assertAlmostEqual(one["cost"], 4000)
        self.assertAlmostEqual(three["meetings"], 15)
        self.assertAlmostEqual(two["pipeline"], 50000)

    def test_measure(self):
        dials = [("a", "Connected"), ("a", "no answer"), ("b", "voicemail"), ("z", "connected")]
        rows, unmatched = ranking.measure({"a": ranking.FIRST, "b": ranking.SKIP}, dials, {"connected"})
        self.assertEqual([(r["bucket"], r["dials"], r["connects"]) for r in rows],
                         [(ranking.FIRST, 2, 1), (ranking.SKIP, 1, 0), ("Whole list", 3, 1)])
        self.assertEqual(unmatched, 1)

    def test_interval(self):
        low, high = ranking.interval(5, 17)
        self.assertAlmostEqual(low, 0.133, 3)
        self.assertAlmostEqual(high, 0.531, 3)


class Databar(WithServer):
    def test_finds_the_right_check(self):
        self.assertEqual(databar.find_check(),
                         {"id": 7, "name": "Verify phone number with Trestle", "param": "phone_number", "credits": 0.5})
        self.assertEqual({k.lower(): v for k, v in Fake.headers_seen[0].items()}["x-apikey"], "k")

    def test_batches_and_never_pays_twice(self):
        numbers = [f"+1212555{n:04}" for n in range(250)]
        Fake.statuses = ["processing"]
        self.assertEqual(len(self.checker().run(numbers, databar.find_check())), 250)
        self.assertEqual([len(body["params"]) for _, body in Fake.posts], [100, 100, 50])
        self.assertEqual(self.checker().to_buy(numbers), [])

    def test_old_results_are_checked_again(self):
        checker = self.checker()
        checker.saved = {"+1": {"checked": "2020-01-01", "result": {}}}
        self.assertEqual(checker.to_buy(["+1"]), ["+1"])

    def test_picks_up_a_cut_off_run(self):
        checker = databar.Checker(self.folder / "data", wait=0, give_up_after=-1)
        Fake.statuses = ["processing"]
        with self.assertRaisesRegex(databar.DatabarError, "still working"):
            checker.run(["+12125550101"], databar.find_check())
        again = self.checker()
        self.assertEqual(again.to_buy(["+12125550101"]), [])
        self.assertEqual(len(again.run(["+12125550101"], None)), 1)
        self.assertEqual(len(Fake.posts), 1)
        self.assertEqual(self.checker().pending, [])

    def test_starting_a_run_is_never_retried(self):
        Fake.post_error = 500
        with self.assertRaises(databar.DatabarError):
            self.checker().run(["+12125550101"], {"id": 7, "param": "phone_number"})
        self.assertEqual(len(Fake.posts), 1)

    def test_expired_run_is_dropped(self):
        checker = self.checker()
        checker.pending = [{"id": "old", "phones": ["+1"]}]
        Fake.task_error = 410
        with self.assertRaisesRegex(databar.DatabarError, "24 hours"):
            checker.resume()
        self.assertEqual(self.checker().pending, [])

    def test_misses_are_kept_as_misses(self):
        Fake.final = {"status": "failed", "error_code": "no_data", "data": None}
        self.assertEqual(self.checker().run(["+12125550101"], {"id": 7, "param": "phone_number"}), {})

    def test_misaligned_results_are_refused(self):
        Fake.final = {"data": []}
        with self.assertRaisesRegex(databar.DatabarError, "line up"):
            self.checker().run(["+12125550101"], {"id": 7, "param": "phone_number"})

    def test_unknown_shape_stops_instead_of_guessing(self):
        with self.assertRaisesRegex(databar.DatabarError, "missing activity_score"):
            databar.read({"is_valid": True, "line_type": "Mobile", "score": 90})

    def test_one_odd_row_does_not_lose_the_rest(self):
        Fake.final = {"data": [GOOD, {"error": "timeout"}]}
        found = self.checker().run(["+12125550101", "+12125550102"], {"id": 7, "param": "phone_number"})
        self.assertEqual(list(found), ["+12125550101"])

    def test_reads_text_values(self):
        self.assertEqual(databar.read({"is_valid": "False", "activity_score": "30.0", "line_type": None}),
                         {"is_valid": False, "activity_score": 30, "line_type": "", "carrier": ""})


class Sources(WithServer):
    def test_hubspot_pages(self):
        self.assertEqual([c["id"] for c in sources.from_hubspot()], ["1", "2"])
        self.assertEqual(Fake.headers_seen[0]["Authorization"], "Bearer h")

    def test_waits_out_a_rate_limit(self):
        Fake.flaky = 1
        with mock.patch("time.sleep"):
            self.assertEqual(len(sources.from_hubspot()), 2)

    def test_csv_from_excel_and_uneven_rows(self):
        path = self.folder / "excel.csv"
        path.write_bytes("name,phone\nZo\xeb,2125550101,extra\nJo\n".encode("cp1252"))
        self.assertEqual(sources.from_csv(path), [{"name": "Zo\xeb", "phone": "2125550101"}, {"name": "Jo", "phone": ""}])

    @unittest.skipUnless(os.environ.get("TEST_DATABASE_URL"), "set TEST_DATABASE_URL to run this")
    def test_postgres_reads_and_cannot_write(self):
        with mock.patch.dict(os.environ, {"DATABASE_URL": os.environ["TEST_DATABASE_URL"]}):
            self.assertEqual(sources.from_postgres("SELECT 'Sam' AS name, 2125550101 AS mobile"),
                             [{"name": "Sam", "mobile": 2125550101}])
            with self.assertRaisesRegex(sources.SourceError, "read-only"):
                sources.from_postgres("WITH x AS (SELECT 1) SELECT nextval('connect_rate_test')")
            with self.assertRaisesRegex(sources.SourceError, "Postgres said"):
                sources.from_postgres("SELECT * FROM no_such_table")

    def test_salesforce_pages(self):
        people = sources.from_salesforce()
        self.assertEqual([p["Id"] for p in people], ["1", "2"])
        self.assertEqual(people[0]["Account.Name"], "A")

    def test_sqlite_reads_and_cannot_write(self):
        path = self.folder / "crm.db"
        with contextlib.closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE people (name, mobile)")
            db.execute("INSERT INTO people VALUES ('Sam', '2125550101')")
            db.commit()
        self.assertEqual(sources.from_sqlite(path, "SELECT * FROM people;"), [{"name": "Sam", "mobile": "2125550101"}])
        for sql in ("DELETE FROM people", "SELECT 1; DROP TABLE people", "WITH x AS (SELECT 1) DELETE FROM people"):
            with self.assertRaises(sources.SourceError):
                sources.from_sqlite(path, sql)


class Commands(WithServer):
    def contacts(self):
        path = self.folder / "contacts.csv"
        path.write_text("Name,Mobile Phone\nSam,(212) 555-0101\nAlex,212-555-0101\nJo,nope\n")
        return str(path)

    def test_price_first_then_run(self):
        out = str(self.folder / "list.csv")
        said = self.cli("score", "--csv", self.contacts(), "--out", out)
        self.assertIn("3 contacts, 1 different usable numbers, 1 to check", said)
        self.assertIn("0.5 Databar credits", said)
        self.assertIn("Nothing has been checked", said)
        self.assertEqual(Fake.posts, [])
        self.assertFalse(Path(out).exists())

        self.cli("score", "--csv", self.contacts(), "--out", out, "--run")
        with open(out, newline="") as file:
            rows = list(csv.DictReader(file))
        self.assertEqual([r["bucket"] for r in rows], [ranking.NEXT, ranking.NEXT, ranking.SKIP])
        self.assertEqual(rows[0]["Name"], "Sam")

    def test_salesforce_to_call_list(self):
        out = str(self.folder / "list.csv")
        self.cli("score", "--salesforce", "--out", out, "--run")
        rows = sources.from_csv(out)
        self.assertEqual([(r["Id"], r["Account.Name"], r["bucket"]) for r in rows],
                         [("1", "A", ranking.FIRST), ("2", "", ranking.SKIP)])

    def test_not_enough_credits_stops_before_paying(self):
        Fake.credits = 0.1
        with self.assertRaises(SystemExit) as stop:
            self.cli("score", "--csv", self.contacts(), "--run")
        self.assertIn("isn't enough", str(stop.exception))
        self.assertEqual(Fake.posts, [])

    def test_picks_mobile_then_direct_and_skips_the_switchboard(self):
        row = {"Company HQ Phone": "", "Direct Phone Number": "", "Mobile phone": "", "Phone": "", "Fax": ""}
        self.assertEqual(connect_rate.pick_columns([row], None), ["Mobile phone", "Direct Phone Number", "Phone"])

    def test_unclear_column_is_an_error(self):
        path = self.folder / "odd.csv"
        path.write_text("name,number\nSam,2125550101\n")
        with self.assertRaises(SystemExit) as stop:
            self.cli("score", "--csv", str(path))
        self.assertIn("--phone-column", str(stop.exception))


class Demo(unittest.TestCase):
    def test_demo_runs_offline(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch("urllib.request.urlopen", side_effect=AssertionError):
            connect_rate.main(["demo"])
        self.assertIn("sample list", out.getvalue())
        self.assertIn("Whole list", out.getvalue())


if __name__ == "__main__":
    unittest.main()
