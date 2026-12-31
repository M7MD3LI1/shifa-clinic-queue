"""Command-line interface for Shifa Clinic Queue.

Usage examples::

    python -m shifa_clinic_queue --db clinic.json add-doctor \
        --id d1 --name "Sara Nabil" --specialty cardiology \
        --start 09:00 --end 13:00 --slot 20
    python -m shifa_clinic_queue --db clinic.json book \
        --doctor d1 --patient "Ahmed Samy" --date 2027-01-04 --time 09:20
    python -m shifa_clinic_queue --db clinic.json walkin \
        --doctor d1 --patient "Mona Adel" --priority elderly
    python -m shifa_clinic_queue --db clinic.json next --doctor d1
    python -m shifa_clinic_queue --db clinic.json cancel --appointment A0001
    python -m shifa_clinic_queue --db clinic.json schedule --date 2027-01-04
"""

from __future__ import annotations

import argparse
import sys

from .core import Clinic, ClinicError, Doctor

DAY_NAMES = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


def parse_days(value: str) -> list[int]:
    """Parse ``"mon,tue,wed"`` into weekday numbers."""
    days: list[int] = []
    for token in value.split(","):
        key = token.strip().lower()[:3]
        if key not in DAY_NAMES:
            raise argparse.ArgumentTypeError(
                f"unknown day {token!r}; use mon,tue,wed,thu,fri,sat,sun"
            )
        days.append(DAY_NAMES[key])
    return days


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="shifa-clinic-queue",
        description="Clinic appointment and walk-in queue manager.",
    )
    parser.add_argument(
        "--db",
        default="clinic.json",
        help="JSON database file (default: clinic.json)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("add-doctor", help="register a doctor")
    p.add_argument("--id", required=True, help="short unique id, e.g. d1")
    p.add_argument("--name", required=True)
    p.add_argument("--specialty", required=True)
    p.add_argument("--start", default="09:00", help="working hours start HH:MM")
    p.add_argument("--end", default="17:00", help="working hours end HH:MM")
    p.add_argument("--slot", type=int, default=30, help="slot length in minutes")
    p.add_argument(
        "--days",
        type=parse_days,
        default=None,
        help="working days, e.g. sat,sun,mon,tue,wed,thu (default Mon-Sat)",
    )

    p = sub.add_parser("book", help="book an appointment")
    p.add_argument("--doctor", required=True, help="doctor id")
    p.add_argument("--patient", required=True)
    p.add_argument("--date", required=True, help="YYYY-MM-DD")
    p.add_argument("--time", required=True, help="HH:MM, on a slot boundary")
    p.add_argument("--reason", default="")

    p = sub.add_parser("walkin", help="add a walk-in patient to the queue")
    p.add_argument("--doctor", required=True, help="doctor id")
    p.add_argument("--patient", required=True)
    p.add_argument(
        "--priority",
        default="regular",
        choices=["emergency", "elderly", "regular"],
    )
    p.add_argument("--reason", default="")

    p = sub.add_parser("next", help="call the next walk-in patient")
    p.add_argument("--doctor", required=True, help="doctor id")

    p = sub.add_parser("cancel", help="cancel an appointment, freeing its slot")
    p.add_argument("--appointment", required=True, help="appointment id, e.g. A0001")

    p = sub.add_parser("schedule", help="show the daily schedule report")
    p.add_argument("--date", required=True, help="YYYY-MM-DD")
    p.add_argument("--doctor", default=None, help="limit the report to one doctor id")

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    clinic = Clinic.load_or_new(args.db)
    try:
        if args.command == "add-doctor":
            doctor = clinic.add_doctor(
                Doctor(
                    id=args.id,
                    name=args.name,
                    specialty=args.specialty,
                    start_time=args.start,
                    end_time=args.end,
                    slot_minutes=args.slot,
                    working_days=args.days if args.days is not None else [0, 1, 2, 3, 4, 5],
                )
            )
            clinic.save(args.db)
            print(
                f"Added Dr. {doctor.name} ({doctor.specialty}), "
                f"{doctor.start_time}-{doctor.end_time}, "
                f"{doctor.slot_minutes} min slots, id={doctor.id}"
            )
        elif args.command == "book":
            appointment = clinic.book(
                args.doctor, args.patient, args.date, args.time, args.reason
            )
            clinic.save(args.db)
            doctor = clinic.get_doctor(args.doctor)
            print(
                f"Booked [{appointment.id}] {appointment.patient_name} with "
                f"Dr. {doctor.name} on {appointment.date} at {appointment.time}"
            )
        elif args.command == "walkin":
            walkin = clinic.add_walkin(
                args.doctor, args.patient, args.priority, args.reason
            )
            clinic.save(args.db)
            position = [w.id for w in clinic.queue(args.doctor)].index(walkin.id) + 1
            wait = clinic.estimated_wait_minutes(walkin.id)
            print(
                f"Queued [{walkin.id}] {walkin.patient_name} ({walkin.priority}) "
                f"at position {position}, estimated wait {wait} min"
            )
        elif args.command == "next":
            nxt = clinic.next_patient(args.doctor)
            clinic.save(args.db)
            if nxt is None:
                print("The walk-in queue is empty.")
            else:
                print(f"Next patient: [{nxt.id}] {nxt.patient_name} ({nxt.priority})")
        elif args.command == "cancel":
            appointment = clinic.cancel(args.appointment)
            clinic.save(args.db)
            print(
                f"Cancelled [{appointment.id}] {appointment.patient_name} on "
                f"{appointment.date} at {appointment.time}; the slot is free again."
            )
        elif args.command == "schedule":
            print(clinic.format_schedule(args.date, args.doctor), end="")
    except ClinicError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
