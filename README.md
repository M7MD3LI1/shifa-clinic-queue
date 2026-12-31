# Shifa Clinic Queue

A small clinic appointment and walk-in queue manager with an
interactive Arabic web dashboard (and a CLI for those who like it),
written in pure Python (standard library only — nothing to install).

## Dashboard

```bash
python -m shifa_clinic_queue.web --db clinic.json --port 8000 --demo
# then open http://127.0.0.1:8000
```

`--demo` seeds a realistic Egyptian clinic (four doctors, today's
bookings and a walk-in queue) when the database is empty. The
dashboard is a single Arabic RTL page: daily stats cards (bookings,
waiting, emergencies, free slots), each doctor's schedule with
booked/free slots, click a free slot to book it, cancel a booking to
free it instantly, a priority walk-in queue with wait estimates, and
live search across doctors and patients. Every action goes through
the same core rules as the CLI, so a double-booking is rejected by
the domain logic itself and shown as a clear message in the page.
State persists to the same JSON file the CLI uses.

I built this because small clinics around me still run their day from a
paper notebook: appointments in one column, walk-ins squeezed in the
margins, and no easy answer to "how long will I wait?". Shifa keeps the
same simple model — doctors, slots, a queue — but makes the rules
impossible to break by accident: a slot cannot be double-booked, an
emergency walk-in always jumps ahead of a regular one, and cancelling
an appointment immediately frees the slot for someone else.

## Features

- **Doctors** with their own working hours, slot length (15, 20, 30
  minutes — whatever the clinic uses) and working days.
- **Booking with conflict detection.** A booking must land on a real
  slot boundary inside the doctor's working hours on a day they work;
  anything else is rejected with a clear message.
- **Walk-in queue with priority.** Emergency first, then elderly, then
  regular; first-come-first-served inside each priority class. Every
  walk-in gets a queue position and an estimated wait based on how many
  people are ahead and the doctor's slot length.
- **Cancellation** that frees the slot for re-booking.
- **Daily schedule report** per doctor: booked appointments, free slots
  and the current walk-in queue with wait estimates.
- **JSON persistence.** All state lives in one human-readable JSON file,
  written atomically (write to a temp file, then rename) so a power cut
  mid-save cannot corrupt the clinic's data.

## Quick start

Requires Python 3.10 or newer. There are no dependencies.

```bash
git clone <this-repo>
cd shifa-clinic-queue

# Register a doctor (Mon-Sat, 09:00-13:00, 20-minute slots)
python -m shifa_clinic_queue --db clinic.json add-doctor \
    --id d1 --name "Sara Nabil" --specialty cardiology \
    --start 09:00 --end 13:00 --slot 20

# Book an appointment
python -m shifa_clinic_queue --db clinic.json book \
    --doctor d1 --patient "Ahmed Samy" --date 2027-01-04 --time 09:20

# Add a walk-in patient
python -m shifa_clinic_queue --db clinic.json walkin \
    --doctor d1 --patient "Mona Adel" --priority elderly

# Call the next walk-in
python -m shifa_clinic_queue --db clinic.json next --doctor d1

# Cancel an appointment (the slot becomes bookable again)
python -m shifa_clinic_queue --db clinic.json cancel --appointment A0001

# Print the day's schedule
python -m shifa_clinic_queue --db clinic.json schedule --date 2027-01-04
```

Working days default to Monday-Saturday; pass `--days sat,sun,mon,tue,wed,thu`
to `add-doctor` for a Sunday-Thursday clinic. An example database is in
[`examples/clinic.json`](examples/clinic.json) — copy it and run
`schedule --date 2027-01-04` against it to see the report format.

## How it works

The code is split in two:

- `shifa_clinic_queue/core.py` — the domain logic. `Doctor`,
  `Appointment` and `WalkIn` are dataclasses; `Clinic` holds them all
  and enforces the rules. Times are `"HH:MM"` strings and dates are ISO
  `"YYYY-MM-DD"` strings, which keeps the JSON file readable and easy to
  fix by hand if something ever goes wrong.
- `shifa_clinic_queue/cli.py` — a thin `argparse` layer over the core.
  Every command loads the JSON file, does one thing, and saves.

Two design decisions worth knowing:

1. **Fixed slot boundaries.** A doctor's day is divided into equal slots
   from the start of working hours, and bookings must start exactly on a
   boundary. That turns conflict detection into a simple equality check
   instead of interval-overlap arithmetic, and it matches how clinics
   actually schedule.
2. **Stable priority queue.** Walk-ins sort by (priority, arrival
   sequence), so an emergency always goes first but nobody is overtaken
   by a later arrival of the same priority. The wait estimate is
   `people ahead × slot length`, recomputed from the live queue.

The core is also usable as a library:

```python
from shifa_clinic_queue import Clinic, Doctor

clinic = Clinic()
clinic.add_doctor(Doctor(id="d1", name="Sara Nabil", specialty="cardiology",
                         start_time="09:00", end_time="13:00", slot_minutes=20))
clinic.book("d1", "Ahmed Samy", "2027-01-04", "09:20")
clinic.add_walkin("d1", "Mona Adel", priority="elderly")
print(clinic.format_schedule("2027-01-04"))
clinic.save("clinic.json")
```

## Tests

```bash
python -m unittest discover -s tests -v
```

34 tests cover slot generation, double-booking conflicts, off-boundary
and outside-hours rejection, cancellation freeing slots, priority
ordering, wait estimates, the schedule report, JSON round-tripping,
the full CLI flow, and the dashboard state/service layer (demo seed,
slot rendering data, conflict rejection and persistence).

## Project layout

```
shifa_clinic_queue/
    __init__.py    public API
    __main__.py    python -m entry point
    core.py        doctors, booking, queue, schedule, persistence
    cli.py         argparse commands
    web.py         dashboard server (http.server) + JSON API
    dashboard.html Arabic RTL dashboard page
tests/
    test_core.py
    test_cli.py
    test_web.py
examples/
    clinic.json    sample database
```

## License

MIT — see [LICENSE](LICENSE).

— Muhammad Ali
