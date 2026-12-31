"""Interactive web dashboard for Shifa, standard library only.

Run it with::

    python -m shifa_clinic_queue.web --db clinic.json --port 8000

then open http://127.0.0.1:8000 in a browser.  The dashboard is a
single Arabic (RTL) page served by ``http.server``; every action goes
through the same :class:`~shifa_clinic_queue.core.Clinic` rules the CLI
uses, so double-booking is rejected by the core, not by JavaScript.
State is persisted to the same JSON file the CLI reads and writes.
"""

from __future__ import annotations

import argparse
import json
import threading
from dataclasses import asdict
from datetime import date as _date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .core import BookingConflict, Clinic, ClinicError, Doctor, parse_date

DASHBOARD_HTML = Path(__file__).with_name("dashboard.html")


def seed_demo(clinic: Clinic, today: str | None = None) -> Clinic:
    """Fill an empty clinic with realistic demo data for ``today``."""
    if clinic.doctors:
        return clinic
    today = today or _date.today().isoformat()
    doctors = [
        Doctor(id="d1", name="سارة نبيل", specialty="قلب وأوعية دموية",
               start_time="09:00", end_time="13:00", slot_minutes=20,
               working_days=list(range(7))),
        Doctor(id="d2", name="عمر فتحي", specialty="طب أطفال",
               start_time="10:00", end_time="14:00", slot_minutes=30,
               working_days=list(range(7))),
        Doctor(id="d3", name="منى عادل", specialty="جلدية وتجميل",
               start_time="12:00", end_time="16:00", slot_minutes=20,
               working_days=list(range(7))),
        Doctor(id="d4", name="كريم سامي", specialty="عظام ومفاصل",
               start_time="09:00", end_time="12:00", slot_minutes=30,
               working_days=list(range(7))),
    ]
    for doctor in doctors:
        clinic.add_doctor(doctor)
    bookings = [
        ("d1", "أحمد سامي", "09:00", "متابعة ضغط"),
        ("d1", "هبة محمود", "09:20", "رسم قلب"),
        ("d1", "محمد رضا", "10:00", "ألم في الصدر"),
        ("d1", "نورهان علي", "11:00", "مراجعة تحاليل"),
        ("d2", "يوسف إبراهيم", "10:00", "تطعيم"),
        ("d2", "ليلى حسن", "10:30", "حرارة وكحة"),
        ("d2", "آدم وليد", "11:30", "متابعة نمو"),
        ("d3", "ريم خالد", "12:00", "حساسية جلد"),
        ("d3", "دينا أشرف", "12:40", "جلسة ليزر"),
        ("d4", "حسن الشاذلي", "09:00", "ألم ركبة"),
        ("d4", "طارق منصور", "09:30", "متابعة كسر"),
    ]
    for doctor_id, patient, time, reason in bookings:
        clinic.book(doctor_id, patient, today, time, reason)
    clinic.add_walkin("d1", "عم حسن عبد الرحيم", "elderly", "دوخة")
    clinic.add_walkin("d1", "شريف عادل", "emergency", "ضيق تنفس")
    clinic.add_walkin("d1", "إيمان فاروق", "regular", "استشارة")
    clinic.add_walkin("d2", "سلمى أيمن", "regular", "طفح جلدي")
    clinic.add_walkin("d4", "الحاج محمود السيد", "elderly", "ألم ظهر")
    return clinic


def build_state(clinic: Clinic, date: str) -> dict:
    """Everything the dashboard renders for one day, as plain JSON data."""
    day = parse_date(date)
    doctors = []
    total_booked = total_free = 0
    for doctor in clinic.doctors.values():
        booked = {
            a.time: a for a in clinic.appointments.values()
            if a.doctor_id == doctor.id and a.date == date and a.status == "booked"
        }
        slots = []
        if doctor.works_on(day):
            for start in doctor.slot_starts():
                appointment = booked.get(start)
                slots.append({
                    "time": start,
                    "status": "booked" if appointment else "free",
                    "patient_name": appointment.patient_name if appointment else "",
                    "reason": appointment.reason if appointment else "",
                    "appointment_id": appointment.id if appointment else "",
                })
        total_booked += len(booked)
        total_free += sum(1 for s in slots if s["status"] == "free")
        queue = [
            {**asdict(w), "position": i + 1,
             "estimated_wait_minutes": clinic.estimated_wait_minutes(w.id)}
            for i, w in enumerate(clinic.queue(doctor.id))
        ]
        doctors.append({
            **asdict(doctor),
            "working": doctor.works_on(day),
            "slots": slots,
            "queue": queue,
            "booked_count": len(booked),
            "free_count": sum(1 for s in slots if s["status"] == "free"),
        })
    waiting = [w for d in doctors for w in d["queue"]]
    return {
        "date": date,
        "doctors": doctors,
        "stats": {
            "bookings": total_booked,
            "waiting": len(waiting),
            "emergencies": sum(1 for w in waiting if w["priority"] == "emergency"),
            "free_slots": total_free,
        },
    }


class ClinicService:
    """Thread-safe wrapper: one clinic, one JSON file, save after writes."""

    def __init__(self, db_path: str, demo: bool = False) -> None:
        self.db_path = db_path
        self.clinic = Clinic.load_or_new(db_path)
        if demo and not self.clinic.doctors:
            seed_demo(self.clinic)
            self.clinic.save(db_path)
        self.lock = threading.Lock()

    def state(self, date: str) -> dict:
        with self.lock:
            return build_state(self.clinic, date)

    def _write(self, action, date: str) -> dict:
        with self.lock:
            result = action(self.clinic)
            self.clinic.save(self.db_path)
            return {"ok": True, "result": result,
                    "state": build_state(self.clinic, date)}

    def book(self, payload: dict) -> dict:
        date = payload.get("date") or _date.today().isoformat()
        try:
            return self._write(
                lambda c: asdict(c.book(
                    payload.get("doctor_id", ""), payload.get("patient_name", ""),
                    date, payload.get("time", ""), payload.get("reason", ""))),
                date)
        except BookingConflict:
            doctor = self.clinic.doctors.get(payload.get("doctor_id", ""))
            name = f"د. {doctor.name}" if doctor else "الدكتور"
            raise BookingConflict(
                f"الموعد {payload.get('time', '')} عند {name} محجوز بالفعل، "
                "اختار موعدًا تانيًا") from None

    def cancel(self, payload: dict) -> dict:
        date = payload.get("date") or _date.today().isoformat()
        return self._write(
            lambda c: asdict(c.cancel(payload.get("appointment_id", ""))), date)

    def add_walkin(self, payload: dict) -> dict:
        date = payload.get("date") or _date.today().isoformat()
        return self._write(
            lambda c: asdict(c.add_walkin(
                payload.get("doctor_id", ""), payload.get("patient_name", ""),
                payload.get("priority", "regular"), payload.get("reason", ""))),
            date)

    def call_next(self, payload: dict) -> dict:
        date = payload.get("date") or _date.today().isoformat()

        def action(clinic: Clinic):
            nxt = clinic.next_patient(payload.get("doctor_id", ""))
            return asdict(nxt) if nxt else None

        return self._write(action, date)


def make_handler(service: ClinicService):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep the terminal quiet
            pass

        def _send_json(self, payload: dict, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path in ("/", "/index.html"):
                body = DASHBOARD_HTML.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif parsed.path == "/api/state":
                date = parse_qs(parsed.query).get(
                    "date", [_date.today().isoformat()])[0]
                try:
                    self._send_json(service.state(date))
                except ClinicError as exc:
                    self._send_json({"ok": False, "error": str(exc)}, 400)
            else:
                self._send_json({"ok": False, "error": "not found"}, 404)

        def do_POST(self) -> None:
            routes = {
                "/api/book": service.book,
                "/api/cancel": service.cancel,
                "/api/walkin": service.add_walkin,
                "/api/next": service.call_next,
            }
            handler = routes.get(urlparse(self.path).path)
            if handler is None:
                self._send_json({"ok": False, "error": "not found"}, 404)
                return
            length = int(self.headers.get("Content-Length") or 0)
            try:
                payload = json.loads(self.rfile.read(length) or b"{}")
                self._send_json(handler(payload))
            except ClinicError as exc:
                self._send_json({"ok": False, "error": str(exc)}, 409)
            except (ValueError, TypeError) as exc:
                self._send_json({"ok": False, "error": str(exc)}, 400)

    return Handler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="shifa-dashboard",
        description="Shifa clinic interactive web dashboard")
    parser.add_argument("--db", default="clinic.json",
                        help="JSON database file (same file the CLI uses)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--demo", action="store_true",
                        help="seed realistic demo data if the database is empty")
    args = parser.parse_args(argv)
    service = ClinicService(args.db, demo=args.demo)
    server = ThreadingHTTPServer((args.host, args.port), make_handler(service))
    print(f"Shifa dashboard: http://{args.host}:{args.port}  (db: {args.db})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
