"""Core domain logic for the Shifa clinic appointment & queue manager.

The module is deliberately dependency-free (Python standard library only)
so it can run anywhere a small clinic has a computer: no database server,
no web framework, just a JSON file on disk.

Design notes
------------
* Times are stored as ``"HH:MM"`` strings and dates as ISO ``"YYYY-MM-DD"``
  strings.  That keeps the JSON file human-readable and diff-friendly,
  which matters when a receptionist has to open it by hand.
* A doctor's day is divided into fixed-length slots starting at the
  beginning of working hours.  A booking must land exactly on a slot
  boundary; this is what makes conflict detection a simple equality
  check instead of interval-overlap arithmetic.
* Walk-ins are ordered by priority class first (emergency, then elderly,
  then regular) and by arrival sequence inside each class, so the queue
  is stable and nobody is silently overtaken by a later arrival of the
  same priority.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from datetime import date as _date
from enum import Enum


class ClinicError(Exception):
    """Base class for every error raised by this package."""


class ValidationError(ClinicError):
    """Raised when caller-supplied data does not make sense."""


class BookingConflict(ClinicError):
    """Raised when a requested slot is already taken."""


class Priority(Enum):
    """Walk-in priority classes, most urgent first."""

    EMERGENCY = 0
    ELDERLY = 1
    REGULAR = 2

    @classmethod
    def parse(cls, value: str) -> "Priority":
        try:
            return cls[value.strip().upper()]
        except (KeyError, AttributeError):
            names = ", ".join(p.name.lower() for p in cls)
            raise ValidationError(
                f"unknown priority {value!r}; expected one of: {names}"
            ) from None


# --------------------------------------------------------------------------
# Small time helpers
# --------------------------------------------------------------------------

def parse_time(value: str) -> int:
    """Convert ``"HH:MM"`` to minutes since midnight, validating the range."""
    if not isinstance(value, str):
        raise ValidationError(f"time must be a 'HH:MM' string, got {value!r}")
    parts = value.strip().split(":")
    if len(parts) != 2:
        raise ValidationError(f"time must be in 'HH:MM' format, got {value!r}")
    try:
        hours, minutes = int(parts[0]), int(parts[1])
    except ValueError:
        raise ValidationError(f"time must be in 'HH:MM' format, got {value!r}") from None
    if not (0 <= hours <= 23 and 0 <= minutes <= 59):
        raise ValidationError(f"time out of range: {value!r}")
    return hours * 60 + minutes


def format_time(minutes: int) -> str:
    """Convert minutes since midnight back to ``"HH:MM"``."""
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def parse_date(value: str) -> _date:
    """Parse and validate an ISO ``"YYYY-MM-DD"`` date string."""
    try:
        return _date.fromisoformat(value)
    except (ValueError, TypeError):
        raise ValidationError(f"date must be in 'YYYY-MM-DD' format, got {value!r}") from None


# --------------------------------------------------------------------------
# Domain objects
# --------------------------------------------------------------------------

@dataclass
class Doctor:
    id: str
    name: str
    specialty: str
    start_time: str = "09:00"
    end_time: str = "17:00"
    slot_minutes: int = 30
    # Weekday numbers, Monday=0 .. Sunday=6 (datetime convention).
    working_days: list[int] = field(default_factory=lambda: [0, 1, 2, 3, 4, 5])

    def __post_init__(self) -> None:
        if not self.id or not self.id.strip():
            raise ValidationError("doctor id must not be empty")
        if not self.name or not self.name.strip():
            raise ValidationError("doctor name must not be empty")
        start, end = parse_time(self.start_time), parse_time(self.end_time)
        if end <= start:
            raise ValidationError("doctor end_time must be after start_time")
        if self.slot_minutes <= 0:
            raise ValidationError("slot_minutes must be a positive number")
        if (end - start) % self.slot_minutes != 0:
            raise ValidationError(
                "working hours must divide evenly into slots of "
                f"{self.slot_minutes} minutes"
            )
        for day in self.working_days:
            if day not in range(7):
                raise ValidationError(f"working day out of range (0-6): {day!r}")

    @property
    def slots_per_day(self) -> int:
        return (parse_time(self.end_time) - parse_time(self.start_time)) // self.slot_minutes

    def slot_starts(self) -> list[str]:
        """All bookable slot start times in a working day."""
        start = parse_time(self.start_time)
        return [format_time(start + i * self.slot_minutes) for i in range(self.slots_per_day)]

    def works_on(self, day: _date) -> bool:
        return day.weekday() in self.working_days

    def validate_slot(self, day: _date, time: str) -> None:
        """Raise ValidationError unless (day, time) is a real slot."""
        if not self.works_on(day):
            raise ValidationError(
                f"Dr. {self.name} does not work on {day.isoformat()} "
                f"({day.strftime('%A')})"
            )
        minutes = parse_time(time)
        start, end = parse_time(self.start_time), parse_time(self.end_time)
        if minutes < start or minutes + self.slot_minutes > end:
            raise ValidationError(
                f"{time} is outside Dr. {self.name}'s working hours "
                f"({self.start_time}-{self.end_time})"
            )
        if (minutes - start) % self.slot_minutes != 0:
            raise ValidationError(
                f"{time} is not on a {self.slot_minutes}-minute slot boundary; "
                f"slots start at {', '.join(self.slot_starts())}"
            )


@dataclass
class Appointment:
    id: str
    doctor_id: str
    patient_name: str
    date: str
    time: str
    reason: str = ""
    status: str = "booked"  # booked | cancelled | completed


@dataclass
class WalkIn:
    id: str
    doctor_id: str
    patient_name: str
    priority: str = "regular"  # emergency | elderly | regular
    reason: str = ""
    status: str = "waiting"  # waiting | called | done | left
    sequence: int = 0  # global arrival order; keeps the queue stable


# --------------------------------------------------------------------------
# The clinic itself
# --------------------------------------------------------------------------

class Clinic:
    """Holds doctors, appointments and the walk-in queue for one clinic."""

    def __init__(self) -> None:
        self.doctors: dict[str, Doctor] = {}
        self.appointments: dict[str, Appointment] = {}
        self.walkins: dict[str, WalkIn] = {}
        self._appointment_counter = 0
        self._walkin_counter = 0

    # -- doctors -----------------------------------------------------------

    def add_doctor(self, doctor: Doctor) -> Doctor:
        if doctor.id in self.doctors:
            raise ValidationError(f"a doctor with id {doctor.id!r} already exists")
        self.doctors[doctor.id] = doctor
        return doctor

    def get_doctor(self, doctor_id: str) -> Doctor:
        try:
            return self.doctors[doctor_id]
        except KeyError:
            raise ValidationError(f"no doctor with id {doctor_id!r}") from None

    # -- appointments ------------------------------------------------------

    def book(
        self,
        doctor_id: str,
        patient_name: str,
        date: str,
        time: str,
        reason: str = "",
    ) -> Appointment:
        """Book ``patient_name`` into a doctor's slot.

        Raises BookingConflict if the slot is already taken by a
        non-cancelled appointment, ValidationError for anything else
        that is wrong with the request.
        """
        doctor = self.get_doctor(doctor_id)
        if not patient_name or not patient_name.strip():
            raise ValidationError("patient name must not be empty")
        day = parse_date(date)
        doctor.validate_slot(day, time)
        for existing in self.appointments.values():
            if (
                existing.doctor_id == doctor_id
                and existing.date == date
                and existing.time == time
                and existing.status == "booked"
            ):
                raise BookingConflict(
                    f"{date} {time} with Dr. {doctor.name} is already booked "
                    f"for {existing.patient_name}"
                )
        self._appointment_counter += 1
        appointment = Appointment(
            id=f"A{self._appointment_counter:04d}",
            doctor_id=doctor_id,
            patient_name=patient_name.strip(),
            date=date,
            time=time,
            reason=reason,
        )
        self.appointments[appointment.id] = appointment
        return appointment

    def cancel(self, appointment_id: str) -> Appointment:
        """Cancel an appointment, freeing its slot for re-booking."""
        try:
            appointment = self.appointments[appointment_id]
        except KeyError:
            raise ValidationError(f"no appointment with id {appointment_id!r}") from None
        if appointment.status == "cancelled":
            raise ValidationError(f"appointment {appointment_id} is already cancelled")
        if appointment.status == "completed":
            raise ValidationError(f"appointment {appointment_id} is already completed")
        appointment.status = "cancelled"
        return appointment

    def complete(self, appointment_id: str) -> Appointment:
        try:
            appointment = self.appointments[appointment_id]
        except KeyError:
            raise ValidationError(f"no appointment with id {appointment_id!r}") from None
        if appointment.status != "booked":
            raise ValidationError(
                f"only a booked appointment can be completed (status is "
                f"{appointment.status!r})"
            )
        appointment.status = "completed"
        return appointment

    def free_slots(self, doctor_id: str, date: str) -> list[str]:
        """Slot start times still bookable for a doctor on a date."""
        doctor = self.get_doctor(doctor_id)
        day = parse_date(date)
        if not doctor.works_on(day):
            return []
        taken = {
            a.time
            for a in self.appointments.values()
            if a.doctor_id == doctor_id and a.date == date and a.status == "booked"
        }
        return [slot for slot in doctor.slot_starts() if slot not in taken]

    # -- walk-in queue -----------------------------------------------------

    def add_walkin(
        self,
        doctor_id: str,
        patient_name: str,
        priority: str = "regular",
        reason: str = "",
    ) -> WalkIn:
        self.get_doctor(doctor_id)
        if not patient_name or not patient_name.strip():
            raise ValidationError("patient name must not be empty")
        parsed = Priority.parse(priority)
        self._walkin_counter += 1
        walkin = WalkIn(
            id=f"W{self._walkin_counter:04d}",
            doctor_id=doctor_id,
            patient_name=patient_name.strip(),
            priority=parsed.name.lower(),
            reason=reason,
            sequence=self._walkin_counter,
        )
        self.walkins[walkin.id] = walkin
        return walkin

    def queue(self, doctor_id: str) -> list[WalkIn]:
        """Waiting walk-ins for a doctor, in the order they will be seen."""
        self.get_doctor(doctor_id)
        waiting = [
            w for w in self.walkins.values()
            if w.doctor_id == doctor_id and w.status == "waiting"
        ]
        waiting.sort(key=lambda w: (Priority.parse(w.priority).value, w.sequence))
        return waiting

    def estimated_wait_minutes(self, walkin_id: str) -> int:
        """Rough wait for a waiting walk-in.

        Everyone ahead of them in the queue is assumed to take one full
        slot.  It is an estimate for the waiting-room board, not a
        promise, and it is computed from the live queue so it shrinks
        as patients are called.
        """
        try:
            walkin = self.walkins[walkin_id]
        except KeyError:
            raise ValidationError(f"no walk-in with id {walkin_id!r}") from None
        if walkin.status != "waiting":
            return 0
        doctor = self.get_doctor(walkin.doctor_id)
        ahead = 0
        for other in self.queue(walkin.doctor_id):
            if other.id == walkin_id:
                break
            ahead += 1
        return ahead * doctor.slot_minutes

    def next_patient(self, doctor_id: str) -> WalkIn | None:
        """Call the next walk-in for a doctor, or None if the queue is empty."""
        queue = self.queue(doctor_id)
        if not queue:
            return None
        nxt = queue[0]
        nxt.status = "called"
        return nxt

    def finish_walkin(self, walkin_id: str) -> WalkIn:
        try:
            walkin = self.walkins[walkin_id]
        except KeyError:
            raise ValidationError(f"no walk-in with id {walkin_id!r}") from None
        if walkin.status != "called":
            raise ValidationError(
                f"only a called walk-in can be finished (status is {walkin.status!r})"
            )
        walkin.status = "done"
        return walkin

    # -- reporting ---------------------------------------------------------

    def daily_schedule(self, date: str, doctor_id: str | None = None) -> dict:
        """A structured report of one day: bookings and queue per doctor."""
        day = parse_date(date)
        doctors = (
            [self.get_doctor(doctor_id)] if doctor_id else list(self.doctors.values())
        )
        report: dict = {"date": date, "weekday": day.strftime("%A"), "doctors": []}
        for doctor in doctors:
            appointments = sorted(
                (
                    a for a in self.appointments.values()
                    if a.doctor_id == doctor.id and a.date == date
                    and a.status != "cancelled"
                ),
                key=lambda a: a.time,
            )
            queue = self.queue(doctor.id)
            report["doctors"].append(
                {
                    "doctor_id": doctor.id,
                    "doctor_name": doctor.name,
                    "specialty": doctor.specialty,
                    "working": doctor.works_on(day),
                    "working_hours": f"{doctor.start_time}-{doctor.end_time}",
                    "slot_minutes": doctor.slot_minutes,
                    "appointments": [asdict(a) for a in appointments],
                    "free_slots": self.free_slots(doctor.id, date),
                    "walkin_queue": [
                        {
                            **asdict(w),
                            "estimated_wait_minutes": self.estimated_wait_minutes(w.id),
                        }
                        for w in queue
                    ],
                }
            )
        return report

    def format_schedule(self, date: str, doctor_id: str | None = None) -> str:
        """The daily schedule as plain text, for the terminal or a printout."""
        report = self.daily_schedule(date, doctor_id)
        lines = [f"Schedule for {report['date']} ({report['weekday']})", ""]
        if not report["doctors"]:
            lines.append("No doctors registered yet.")
        for entry in report["doctors"]:
            lines.append(
                f"Dr. {entry['doctor_name']} ({entry['specialty']}) "
                f"{entry['working_hours']}, {entry['slot_minutes']} min slots"
            )
            if not entry["working"]:
                lines.append("  Not working this day.")
            if entry["appointments"]:
                for a in entry["appointments"]:
                    reason = f" — {a['reason']}" if a["reason"] else ""
                    lines.append(
                        f"  {a['time']}  [{a['id']}] {a['patient_name']}{reason} "
                        f"({a['status']})"
                    )
            else:
                lines.append("  No appointments booked.")
            if entry["free_slots"]:
                lines.append(f"  Free slots: {', '.join(entry['free_slots'])}")
            if entry["walkin_queue"]:
                lines.append("  Walk-in queue:")
                for position, w in enumerate(entry["walkin_queue"], start=1):
                    lines.append(
                        f"    {position}. [{w['id']}] {w['patient_name']} "
                        f"({w['priority']}, est. wait "
                        f"{w['estimated_wait_minutes']} min)"
                    )
            lines.append("")
        return "\n".join(lines).rstrip() + "\n"

    # -- persistence -------------------------------------------------------

    def to_dict(self) -> dict:
        return {
            "doctors": [asdict(d) for d in self.doctors.values()],
            "appointments": [asdict(a) for a in self.appointments.values()],
            "walkins": [asdict(w) for w in self.walkins.values()],
            "appointment_counter": self._appointment_counter,
            "walkin_counter": self._walkin_counter,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Clinic":
        clinic = cls()
        for raw in data.get("doctors", []):
            clinic.add_doctor(Doctor(**raw))
        for raw in data.get("appointments", []):
            appointment = Appointment(**raw)
            clinic.appointments[appointment.id] = appointment
        for raw in data.get("walkins", []):
            walkin = WalkIn(**raw)
            clinic.walkins[walkin.id] = walkin
        clinic._appointment_counter = int(data.get("appointment_counter", 0))
        clinic._walkin_counter = int(data.get("walkin_counter", 0))
        return clinic

    def save(self, path: str) -> None:
        """Write the whole clinic state to ``path`` as JSON, atomically.

        The data is written to a temporary file in the same directory and
        then renamed over the target, so a power cut mid-save cannot
        leave a half-written database behind.
        """
        directory = os.path.dirname(os.path.abspath(path))
        os.makedirs(directory, exist_ok=True)
        tmp_path = path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as handle:
            json.dump(self.to_dict(), handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(tmp_path, path)

    @classmethod
    def load(cls, path: str) -> "Clinic":
        with open(path, encoding="utf-8") as handle:
            return cls.from_dict(json.load(handle))

    @classmethod
    def load_or_new(cls, path: str) -> "Clinic":
        if os.path.exists(path):
            return cls.load(path)
        return cls()
