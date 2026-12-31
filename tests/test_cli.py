import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from shifa_clinic_queue.cli import main


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "clinic.json")

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["--db", self.db, *args])
        return code, out.getvalue(), err.getvalue()

    def add_doctor(self):
        code, out, _ = self.run_cli(
            "add-doctor", "--id", "d1", "--name", "Sara Nabil",
            "--specialty", "cardiology", "--start", "09:00",
            "--end", "13:00", "--slot", "20",
        )
        self.assertEqual(code, 0, out)

    def test_full_flow(self):
        self.add_doctor()
        code, out, _ = self.run_cli(
            "book", "--doctor", "d1", "--patient", "Ahmed Samy",
            "--date", "2027-01-04", "--time", "09:20",
        )
        self.assertEqual(code, 0)
        self.assertIn("A0001", out)

        code, out, _ = self.run_cli(
            "walkin", "--doctor", "d1", "--patient", "Mona Adel",
            "--priority", "elderly",
        )
        self.assertEqual(code, 0)
        self.assertIn("position 1", out)

        code, out, _ = self.run_cli("next", "--doctor", "d1")
        self.assertEqual(code, 0)
        self.assertIn("Mona Adel", out)

        code, out, _ = self.run_cli("schedule", "--date", "2027-01-04")
        self.assertEqual(code, 0)
        self.assertIn("Ahmed Samy", out)

        code, out, _ = self.run_cli("cancel", "--appointment", "A0001")
        self.assertEqual(code, 0)
        self.assertIn("free again", out)

    def test_conflict_returns_error_code(self):
        self.add_doctor()
        self.run_cli(
            "book", "--doctor", "d1", "--patient", "Ahmed Samy",
            "--date", "2027-01-04", "--time", "09:20",
        )
        code, _, err = self.run_cli(
            "book", "--doctor", "d1", "--patient", "Mona Adel",
            "--date", "2027-01-04", "--time", "09:20",
        )
        self.assertEqual(code, 1)
        self.assertIn("already booked", err)

    def test_next_on_empty_queue(self):
        self.add_doctor()
        code, out, _ = self.run_cli("next", "--doctor", "d1")
        self.assertEqual(code, 0)
        self.assertIn("empty", out)


if __name__ == "__main__":
    unittest.main()
