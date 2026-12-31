import os
import tempfile
import unittest

from shifa_clinic_queue.core import BookingConflict
from shifa_clinic_queue.web import ClinicService, build_state, seed_demo
from shifa_clinic_queue import Clinic

TODAY = "2027-01-04"  # a Monday


class DashboardStateTests(unittest.TestCase):
    def setUp(self):
        self.clinic = seed_demo(Clinic(), today=TODAY)

    def test_seed_demo_populates_doctors_bookings_and_queue(self):
        state = build_state(self.clinic, TODAY)
        self.assertEqual(len(state["doctors"]), 4)
        self.assertEqual(state["stats"]["bookings"], 11)
        self.assertEqual(state["stats"]["waiting"], 5)
        self.assertEqual(state["stats"]["emergencies"], 1)
        self.assertGreater(state["stats"]["free_slots"], 0)

    def test_slots_mark_booked_and_free_with_patient(self):
        state = build_state(self.clinic, TODAY)
        sara = state["doctors"][0]
        first = sara["slots"][0]
        self.assertEqual(first["time"], "09:00")
        self.assertEqual(first["status"], "booked")
        self.assertEqual(first["patient_name"], "أحمد سامي")
        self.assertTrue(first["appointment_id"])
        self.assertIn("free", [s["status"] for s in sara["slots"]])

    def test_queue_is_priority_ordered_with_wait_estimates(self):
        state = build_state(self.clinic, TODAY)
        queue = state["doctors"][0]["queue"]
        self.assertEqual([w["priority"] for w in queue],
                         ["emergency", "elderly", "regular"])
        self.assertEqual([w["position"] for w in queue], [1, 2, 3])
        self.assertEqual(queue[0]["estimated_wait_minutes"], 0)
        self.assertEqual(queue[1]["estimated_wait_minutes"], 20)


class ClinicServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "clinic.json")
        self.service = ClinicService(self.db, demo=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_booking_conflict_is_rejected_by_core(self):
        state = self.service.state(self.service.clinic.appointments[
            next(iter(self.service.clinic.appointments))].date)
        booked = next(s for d in state["doctors"] for s in d["slots"]
                      if s["status"] == "booked")
        doctor_id = next(d["id"] for d in state["doctors"]
                         if booked in d["slots"])
        with self.assertRaises(BookingConflict):
            self.service.book({"doctor_id": doctor_id,
                               "patient_name": "مريض آخر",
                               "date": state["date"], "time": booked["time"]})

    def test_cancel_frees_slot_and_persists(self):
        date = next(iter(self.service.clinic.appointments.values())).date
        before = self.service.state(date)
        doctor = before["doctors"][0]
        appointment_id = next(s["appointment_id"] for s in doctor["slots"]
                              if s["status"] == "booked")
        result = self.service.cancel(
            {"appointment_id": appointment_id, "date": date})
        self.assertEqual(result["state"]["stats"]["bookings"],
                         before["stats"]["bookings"] - 1)
        self.assertEqual(result["state"]["stats"]["free_slots"],
                         before["stats"]["free_slots"] + 1)
        reloaded = ClinicService(self.db)
        self.assertEqual(reloaded.state(date)["stats"]["bookings"],
                         before["stats"]["bookings"] - 1)

    def test_add_walkin_appears_in_queue(self):
        date = next(iter(self.service.clinic.appointments.values())).date
        result = self.service.add_walkin(
            {"doctor_id": "d2", "patient_name": "حالة جديدة",
             "priority": "emergency", "date": date})
        queue = result["state"]["doctors"][1]["queue"]
        self.assertEqual(queue[0]["patient_name"], "حالة جديدة")
        self.assertEqual(queue[0]["priority"], "emergency")


if __name__ == "__main__":
    unittest.main()
