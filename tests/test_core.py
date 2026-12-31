import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from shifa_clinic_queue import (
    BookingConflict,
    Clinic,
    Doctor,
    Priority,
    ValidationError,
)

MONDAY = "2027-01-04"
SUNDAY = "2027-01-03"


def make_clinic() -> Clinic:
    clinic = Clinic()
    clinic.add_doctor(
        Doctor(
            id="d1",
            name="Sara Nabil",
            specialty="cardiology",
            start_time="09:00",
            end_time="13:00",
            slot_minutes=20,
            working_days=[0, 1, 2, 3, 4, 5],
        )
    )
    clinic.add_doctor(
        Doctor(
            id="d2",
            name="Omar Fathy",
            specialty="pediatrics",
            start_time="10:00",
            end_time="12:00",
            slot_minutes=30,
            working_days=[0, 2, 4],
        )
    )
    return clinic


class DoctorTests(unittest.TestCase):
    def test_slot_starts(self):
        doctor = make_clinic().get_doctor("d1")
        self.assertEqual(doctor.slots_per_day, 12)
        self.assertEqual(doctor.slot_starts()[:3], ["09:00", "09:20", "09:40"])
        self.assertEqual(doctor.slot_starts()[-1], "12:40")

    def test_invalid_working_hours_rejected(self):
        with self.assertRaises(ValidationError):
            Doctor(id="x", name="X", specialty="y", start_time="13:00", end_time="09:00")

    def test_uneven_slots_rejected(self):
        with self.assertRaises(ValidationError):
            Doctor(
                id="x", name="X", specialty="y",
                start_time="09:00", end_time="10:00", slot_minutes=25,
            )

    def test_duplicate_doctor_id_rejected(self):
        clinic = make_clinic()
        with self.assertRaises(ValidationError):
            clinic.add_doctor(Doctor(id="d1", name="Copy", specialty="x"))

    def test_unknown_doctor_rejected(self):
        with self.assertRaises(ValidationError):
            make_clinic().get_doctor("nope")


class BookingTests(unittest.TestCase):
    def test_book_success(self):
        clinic = make_clinic()
        appt = clinic.book("d1", "Ahmed Samy", MONDAY, "09:20", "checkup")
        self.assertEqual(appt.id, "A0001")
        self.assertEqual(appt.status, "booked")
        self.assertNotIn("09:20", clinic.free_slots("d1", MONDAY))

    def test_double_booking_conflicts(self):
        clinic = make_clinic()
        clinic.book("d1", "Ahmed Samy", MONDAY, "09:20")
        with self.assertRaises(BookingConflict):
            clinic.book("d1", "Mona Adel", MONDAY, "09:20")

    def test_same_time_different_doctor_is_fine(self):
        clinic = make_clinic()
        clinic.book("d1", "Ahmed Samy", MONDAY, "10:00")
        other = clinic.book("d2", "Mona Adel", MONDAY, "10:00")
        self.assertEqual(other.status, "booked")

    def test_off_boundary_time_rejected(self):
        clinic = make_clinic()
        with self.assertRaises(ValidationError):
            clinic.book("d1", "Ahmed Samy", MONDAY, "09:10")

    def test_outside_working_hours_rejected(self):
        clinic = make_clinic()
        with self.assertRaises(ValidationError):
            clinic.book("d1", "Ahmed Samy", MONDAY, "13:00")
        with self.assertRaises(ValidationError):
            clinic.book("d1", "Ahmed Samy", MONDAY, "08:40")

    def test_non_working_day_rejected(self):
        clinic = make_clinic()
        with self.assertRaises(ValidationError):
            clinic.book("d1", "Ahmed Samy", SUNDAY, "09:00")
        self.assertEqual(clinic.free_slots("d1", SUNDAY), [])

    def test_bad_date_and_empty_patient_rejected(self):
        clinic = make_clinic()
        with self.assertRaises(ValidationError):
            clinic.book("d1", "Ahmed Samy", "04/01/2027", "09:00")
        with self.assertRaises(ValidationError):
            clinic.book("d1", "  ", MONDAY, "09:00")

    def test_cancel_frees_the_slot(self):
        clinic = make_clinic()
        appt = clinic.book("d1", "Ahmed Samy", MONDAY, "09:20")
        clinic.cancel(appt.id)
        self.assertIn("09:20", clinic.free_slots("d1", MONDAY))
        rebooked = clinic.book("d1", "Mona Adel", MONDAY, "09:20")
        self.assertEqual(rebooked.patient_name, "Mona Adel")

    def test_double_cancel_rejected(self):
        clinic = make_clinic()
        appt = clinic.book("d1", "Ahmed Samy", MONDAY, "09:20")
        clinic.cancel(appt.id)
        with self.assertRaises(ValidationError):
            clinic.cancel(appt.id)
        with self.assertRaises(ValidationError):
            clinic.cancel("A9999")


class WalkInQueueTests(unittest.TestCase):
    def test_priority_ordering(self):
        clinic = make_clinic()
        clinic.add_walkin("d1", "Regular One", "regular")
        clinic.add_walkin("d1", "Elderly One", "elderly")
        clinic.add_walkin("d1", "Emergency One", "emergency")
        clinic.add_walkin("d1", "Regular Two", "regular")
        names = [w.patient_name for w in clinic.queue("d1")]
        self.assertEqual(
            names, ["Emergency One", "Elderly One", "Regular One", "Regular Two"]
        )

    def test_fifo_inside_same_priority(self):
        clinic = make_clinic()
        for name in ["First", "Second", "Third"]:
            clinic.add_walkin("d1", name, "elderly")
        self.assertEqual(
            [w.patient_name for w in clinic.queue("d1")],
            ["First", "Second", "Third"],
        )

    def test_estimated_wait(self):
        clinic = make_clinic()
        clinic.add_walkin("d1", "Emergency One", "emergency")
        second = clinic.add_walkin("d1", "Regular One", "regular")
        third = clinic.add_walkin("d1", "Regular Two", "regular")
        # d1 slots are 20 minutes; wait = people ahead * slot length.
        self.assertEqual(clinic.estimated_wait_minutes(second.id), 20)
        self.assertEqual(clinic.estimated_wait_minutes(third.id), 40)

    def test_next_patient_pops_in_priority_order(self):
        clinic = make_clinic()
        clinic.add_walkin("d1", "Regular One", "regular")
        clinic.add_walkin("d1", "Emergency One", "emergency")
        nxt = clinic.next_patient("d1")
        self.assertEqual(nxt.patient_name, "Emergency One")
        self.assertEqual(nxt.status, "called")
        self.assertEqual([w.patient_name for w in clinic.queue("d1")], ["Regular One"])
        clinic.finish_walkin(nxt.id)
        self.assertEqual(nxt.status, "done")

    def test_next_on_empty_queue_returns_none(self):
        self.assertIsNone(make_clinic().next_patient("d1"))

    def test_bad_priority_rejected(self):
        clinic = make_clinic()
        with self.assertRaises(ValidationError):
            clinic.add_walkin("d1", "Ahmed Samy", "vip")
        self.assertEqual(Priority.parse(" Elderly "), Priority.ELDERLY)

    def test_queues_are_per_doctor(self):
        clinic = make_clinic()
        clinic.add_walkin("d1", "For Sara", "regular")
        clinic.add_walkin("d2", "For Omar", "emergency")
        self.assertEqual([w.patient_name for w in clinic.queue("d1")], ["For Sara"])
        self.assertEqual([w.patient_name for w in clinic.queue("d2")], ["For Omar"])


class ScheduleAndPersistenceTests(unittest.TestCase):
    def test_daily_schedule_report(self):
        clinic = make_clinic()
        clinic.book("d1", "Ahmed Samy", MONDAY, "09:20")
        clinic.book("d1", "Mona Adel", MONDAY, "09:00")
        cancelled = clinic.book("d1", "Gone Patient", MONDAY, "09:40")
        clinic.cancel(cancelled.id)
        clinic.add_walkin("d1", "Walk In", "elderly")
        report = clinic.daily_schedule(MONDAY, doctor_id="d1")
        self.assertEqual(report["weekday"], "Monday")
        entry = report["doctors"][0]
        self.assertEqual(
            [a["patient_name"] for a in entry["appointments"]],
            ["Mona Adel", "Ahmed Samy"],
        )
        self.assertIn("09:40", entry["free_slots"])
        self.assertEqual(entry["walkin_queue"][0]["patient_name"], "Walk In")

    def test_format_schedule_is_readable(self):
        clinic = make_clinic()
        clinic.book("d1", "Ahmed Samy", MONDAY, "09:20")
        text = clinic.format_schedule(MONDAY)
        self.assertIn("Sara Nabil", text)
        self.assertIn("Ahmed Samy", text)
        self.assertIn("Free slots:", text)

    def test_json_round_trip(self):
        clinic = make_clinic()
        appt = clinic.book("d1", "Ahmed Samy", MONDAY, "09:20")
        clinic.add_walkin("d1", "Mona Adel", "elderly")
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "clinic.json")
            clinic.save(path)
            with open(path, encoding="utf-8") as handle:
                raw = json.load(handle)
            self.assertEqual(len(raw["doctors"]), 2)
            loaded = Clinic.load(path)
        self.assertEqual(loaded.get_doctor("d1").name, "Sara Nabil")
        self.assertEqual(loaded.appointments[appt.id].patient_name, "Ahmed Samy")
        self.assertEqual([w.patient_name for w in loaded.queue("d1")], ["Mona Adel"])
        # Counters survive the round trip, so ids never collide after reload.
        new_appt = loaded.book("d1", "New Patient", MONDAY, "09:40")
        self.assertNotEqual(new_appt.id, appt.id)

    def test_load_or_new(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "missing.json")
            clinic = Clinic.load_or_new(path)
            self.assertEqual(clinic.doctors, {})


if __name__ == "__main__":
    unittest.main()
