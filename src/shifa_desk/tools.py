"""LangChain tools. Thin wrappers over services.py.

The patient is identified by the server (OTP login) and arrives via runtime context, so the model
never chooses or sees a patient_id and cannot act on someone else's account.
"""
from __future__ import annotations

from datetime import date, datetime

from langchain.tools import ToolRuntime, tool

from . import db, services
from .context import PatientContext
from .notify import ConsoleNotifier, Notifier

Rt = ToolRuntime[PatientContext]
_notifier: Notifier = ConsoleNotifier()


def set_notifier(n: Notifier) -> None:
    global _notifier
    _notifier = n


def _d(value: str) -> date:
    return date.fromisoformat(value.strip())


def _slot_dict(x) -> dict:
    return {"slot_id": x.id, "label": f"{x.start:%a %d %b, %I:%M %p}", "doctor": x.doctor.name, "service": x.doctor.service}


def _appt_dict(a) -> dict:
    return {"appointment_id": a.id, "label": f"{a.slot.start:%a %d %b, %I:%M %p}", "doctor": a.slot.doctor.name,
            "service": a.slot.doctor.service, "status": a.status}


def _line(d: dict) -> str:
    return " | ".join(f"{k}={v}" for k, v in d.items())


@tool
def current_datetime() -> str:
    """Get the clinic's current date and time. Use it to resolve 'tomorrow', 'next Monday', etc."""
    return datetime.now().strftime("%A %Y-%m-%d %H:%M")


@tool
def list_services() -> str:
    """List the services the clinic offers (e.g. General, Dermatology, Blood Test)."""
    with db.SessionLocal() as s:
        return ", ".join(services.list_services(s)) or "No services configured."


@tool(response_format="content_and_artifact")
def check_availability(service: str, date_from: str = "", date_to: str = "", doctor_name: str = "") -> tuple[str, dict]:
    """Find open slots for a service. Dates are YYYY-MM-DD (optional). doctor_name is optional.
    The patient sees these as tappable buttons, so do not retype the whole list."""
    with db.SessionLocal() as s:
        slots = [_slot_dict(x) for x in services.available_slots(
            s, service, _d(date_from) if date_from else None, _d(date_to) if date_to else None, doctor_name or None)]
    if not slots:
        return "No open slots match. Offer the waitlist or a different date.", {}
    return "Open slots (shown to the patient as buttons):\n" + "\n".join(_line(x) for x in slots), {"type": "slots", "items": slots}


@tool
def book_appointment(slot_id: int, runtime: Rt) -> str:
    """Book a slot for the current patient. Only claim success if this returns 'Booked'."""
    with db.SessionLocal() as s:
        try:
            a = services.book_appointment(s, runtime.context.patient_id, slot_id)
        except services.BookingError as e:
            return f"FAILED: {e}"
        return f"Booked. {_line(_appt_dict(a))}"


@tool(response_format="content_and_artifact")
def my_appointments(runtime: Rt) -> tuple[str, dict]:
    """List the current patient's upcoming appointments (shown as cards with Cancel/Reschedule buttons)."""
    with db.SessionLocal() as s:
        items = [_appt_dict(a) for a in services.patient_appointments(s, runtime.context.patient_id)]
    if not items:
        return "No upcoming appointments.", {}
    return "Upcoming appointments (shown to the patient as cards):\n" + "\n".join(_line(x) for x in items), {"type": "appointments", "items": items}


@tool
def reschedule_appointment(appointment_id: int, new_slot_id: int, runtime: Rt) -> str:
    """Move an appointment to a new open slot (same service). Check availability first."""
    with db.SessionLocal() as s:
        try:
            a = services.reschedule_appointment(s, runtime.context.patient_id, appointment_id, new_slot_id, _notifier)
        except services.BookingError as e:
            return f"FAILED: {e}"
        return f"Rescheduled. {_line(_appt_dict(a))}"


@tool
def cancel_appointment(appointment_id: int, runtime: Rt, reason: str = "") -> str:
    """Cancel an appointment. Ask for a short reason if the patient hasn't given one."""
    with db.SessionLocal() as s:
        try:
            a = services.cancel_appointment(s, runtime.context.patient_id, appointment_id, reason, _notifier)
        except services.BookingError as e:
            return f"FAILED: {e}"
        return f"Cancelled. {_line(_appt_dict(a))}"


@tool
def confirm_appointment(appointment_id: int, runtime: Rt) -> str:
    """Mark an appointment as confirmed when the patient says they will come."""
    with db.SessionLocal() as s:
        try:
            a = services.confirm_appointment(s, runtime.context.patient_id, appointment_id)
        except services.BookingError as e:
            return f"FAILED: {e}"
        return f"Confirmed. {_line(_appt_dict(a))}"


@tool
def join_waitlist(service: str, runtime: Rt) -> str:
    """Put the current patient on the waitlist for a service when no suitable slot is open."""
    with db.SessionLocal() as s:
        services.join_waitlist(s, runtime.context.patient_id, service)
    return f"Added to the {service} waitlist. They will be messaged if a slot opens up."


@tool
def handoff_to_staff(summary: str, runtime: Rt, urgency: str = "normal") -> str:
    """Pass the conversation to human staff. USE for ANY medical question (symptoms, medicines, test results,
    diagnosis), complaints, billing disputes, or anything you can't do. urgency: 'normal' or 'urgent'.
    summary: 1-3 sentences so the patient never has to repeat themselves."""
    with db.SessionLocal() as s:
        services.create_handoff(s, summary, urgency, runtime.context.patient_id)
    return "Handed over. Tell the patient a staff member will contact them, and that you can't answer medical questions."


ALL_TOOLS = [
    current_datetime, list_services, check_availability, book_appointment, my_appointments,
    reschedule_appointment, cancel_appointment, confirm_appointment, join_waitlist, handoff_to_staff,
]
