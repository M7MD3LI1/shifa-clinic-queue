"""Shifa Clinic Queue — clinic appointment and walk-in queue manager."""

from .core import (
    Appointment,
    BookingConflict,
    Clinic,
    ClinicError,
    Doctor,
    Priority,
    ValidationError,
    WalkIn,
)

__all__ = [
    "Appointment",
    "BookingConflict",
    "Clinic",
    "ClinicError",
    "Doctor",
    "Priority",
    "ValidationError",
    "WalkIn",
]

__version__ = "1.0.0"
