"""All business logic lives here (not in the LLM, not in the tools).

Tools are thin wrappers around these functions, so everything is unit-testable
and the model can never bypass a rule.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from .models import (
    ACTIVE_STATUSES, BOOKED, CANCELLED, COMPLETED, CONFIRMED, NO_SHOW,
    Appointment, Doctor, Handoff, Patient, Reminder, Slot, Waitlist,
)
from .notify import Notifier
from .settings import settings


class BookingError(Exception):
    """Business-rule failure. The message is safe to show to the patient."""


def now() -> datetime:
    return datetime.now()  # naive local clinic time; use one clinic timezone everywhere


# ---------- patients ----------
def find_patient(s: Session, phone: str, dob: date) -> Patient | None:
    p = s.scalar(select(Patient).where(Patient.phone == phone.strip()))
    return p if p and p.dob == dob else None  # phone + DOB = lightweight identity check


def register_patient(s: Session, name: str, phone: str, dob: date) -> Patient:
    if s.scalar(select(Patient).where(Patient.phone == phone.strip())):
        raise BookingError("A patient with this phone number already exists.")
    p = Patient(name=name.strip(), phone=phone.strip(), dob=dob)
    s.add(p)
    s.commit()
    return p


# ---------- availability ----------
def list_services(s: Session) -> list[str]:
    return list(s.scalars(select(Doctor.service).distinct().order_by(Doctor.service)))


def available_slots(
    s: Session, service: str, date_from: date | None = None,
    date_to: date | None = None, doctor_name: str | None = None, limit: int = 8,
) -> list[Slot]:
    start = max(datetime.combine(date_from, datetime.min.time()), now()) if date_from else now()
    q = (
        select(Slot).join(Doctor)
        .where(Slot.status == "open", Slot.start > start, func.lower(Doctor.service) == service.lower())
        .order_by(Slot.start).limit(limit)
    )
    if date_to:
        q = q.where(Slot.start < datetime.combine(date_to + timedelta(days=1), datetime.min.time()))
    if doctor_name:
        q = q.where(func.lower(Doctor.name).like(f"%{doctor_name.lower()}%"))
    return list(s.scalars(q))


# ---------- reminders ----------
def _schedule_reminders(s: Session, appt: Appointment, start: datetime) -> None:
    for h in settings.reminder_hours:
        send_at = start - timedelta(hours=h)
        if send_at > now():
            s.add(Reminder(appointment_id=appt.id, send_at=send_at))


def _drop_unsent_reminders(s: Session, appointment_id: int) -> None:
    for r in s.scalars(select(Reminder).where(Reminder.appointment_id == appointment_id, Reminder.sent_at.is_(None))):
        s.delete(r)


# ---------- booking ----------
def _claim_slot(s: Session, slot_id: int) -> Slot:
    slot = s.get(Slot, slot_id)
    if not slot:
        raise BookingError("That slot does not exist.")
    if slot.start <= now():
        raise BookingError("That slot is in the past.")
    # Atomic compare-and-set: only one concurrent caller can flip open -> booked.
    res = s.execute(update(Slot).where(Slot.id == slot_id, Slot.status == "open").values(status="booked"))
    if res.rowcount != 1:
        raise BookingError("Sorry, that slot was just taken. Please pick another one.")
    s.refresh(slot)
    return slot


def book_appointment(s: Session, patient_id: int, slot_id: int) -> Appointment:
    slot = _claim_slot(s, slot_id)
    appt = Appointment(patient_id=patient_id, slot_id=slot.id)
    s.add(appt)
    s.flush()
    _schedule_reminders(s, appt, slot.start)
    s.commit()
    return appt


def _own_active_appointment(s: Session, patient_id: int, appointment_id: int) -> Appointment:
    appt = s.get(Appointment, appointment_id)
    if not appt or appt.patient_id != patient_id:
        raise BookingError("I can't find that appointment under your account.")
    if appt.status not in ACTIVE_STATUSES:
        raise BookingError(f"That appointment is already {appt.status}.")
    return appt


def patient_appointments(s: Session, patient_id: int) -> list[Appointment]:
    q = (
        select(Appointment).join(Slot)
        .where(Appointment.patient_id == patient_id, Appointment.status.in_(ACTIVE_STATUSES), Slot.start > now())
        .order_by(Slot.start)
    )
    return list(s.scalars(q))


def confirm_appointment(s: Session, patient_id: int, appointment_id: int) -> Appointment:
    appt = _own_active_appointment(s, patient_id, appointment_id)
    appt.status = CONFIRMED
    s.commit()
    return appt


def cancel_appointment(
    s: Session, patient_id: int, appointment_id: int, reason: str = "",
    notifier: Notifier | None = None,
) -> Appointment:
    appt = _own_active_appointment(s, patient_id, appointment_id)
    appt.status = CANCELLED
    appt.cancel_reason = reason or None
    appt.slot.status = "open"
    _drop_unsent_reminders(s, appt.id)
    s.commit()
    if notifier:
        offer_slot_to_waitlist(s, appt.slot, notifier)
    return appt


def reschedule_appointment(s: Session, patient_id: int, appointment_id: int, new_slot_id: int,
                           notifier: Notifier | None = None) -> Appointment:
    appt = _own_active_appointment(s, patient_id, appointment_id)
    old_slot = appt.slot
    new_slot = s.get(Slot, new_slot_id)
    if new_slot and new_slot.doctor.service != old_slot.doctor.service:
        raise BookingError("The new slot must be for the same service.")
    new_slot = _claim_slot(s, new_slot_id)  # claim first so we never end up with no slot
    old_slot.status = "open"
    appt.slot_id = new_slot.id
    appt.status = BOOKED  # needs fresh confirmation
    _drop_unsent_reminders(s, appt.id)
    s.flush()
    _schedule_reminders(s, appt, new_slot.start)
    s.commit()
    s.refresh(appt)
    if notifier:
        offer_slot_to_waitlist(s, old_slot, notifier)
    return appt


# ---------- waitlist ----------
def join_waitlist(s: Session, patient_id: int, service: str) -> Waitlist:
    w = Waitlist(patient_id=patient_id, service=service)
    s.add(w)
    s.commit()
    return w


def offer_slot_to_waitlist(s: Session, slot: Slot, notifier: Notifier) -> bool:
    """A slot just freed up: tell the first person waiting for this service."""
    w = s.scalar(
        select(Waitlist).where(Waitlist.active.is_(True), func.lower(Waitlist.service) == slot.doctor.service.lower())
        .order_by(Waitlist.created_at).limit(1)
    )
    if not w or slot.start <= now():
        return False
    w.active = False
    s.commit()
    notifier.send(
        w.patient.phone,
        f"Good news {w.patient.name}! A {slot.doctor.service} slot opened with {slot.doctor.name} on "
        f"{slot.start:%a %d %b, %I:%M %p} at {settings.clinic_name}. Message us to book it before it's gone.",
    )
    return True


# ---------- handoff ----------
def create_handoff(s: Session, summary: str, urgency: str = "normal", patient_id: int | None = None) -> Handoff:
    h = Handoff(summary=summary, urgency="urgent" if urgency == "urgent" else "normal", patient_id=patient_id)
    s.add(h)
    s.commit()
    return h


# ---------- metrics ----------
def mark_attendance(s: Session, appointment_id: int, attended: bool) -> Appointment:
    """Staff calls this after the visit slot has passed."""
    appt = s.get(Appointment, appointment_id)
    if not appt or appt.status not in ACTIVE_STATUSES:
        raise BookingError("Appointment not found or not active.")
    appt.status = COMPLETED if attended else NO_SHOW
    s.commit()
    return appt


def no_show_rate(s: Session, since: datetime | None = None) -> dict:
    """no_show / (completed + no_show), over appointments whose outcome is known."""
    q = select(Appointment.status, func.count()).where(Appointment.status.in_((COMPLETED, NO_SHOW)))
    if since:
        q = q.join(Slot).where(Slot.start >= since)
    counts = dict(s.execute(q.group_by(Appointment.status)).all())
    done, missed = counts.get(COMPLETED, 0), counts.get(NO_SHOW, 0)
    total = done + missed
    return {"completed": done, "no_show": missed, "total": total,
            "no_show_rate": round(missed / total, 4) if total else None}


# ---------- staff views ----------
def appointments_on(s: Session, day: date) -> list[Appointment]:
    start = datetime.combine(day, datetime.min.time())
    q = (select(Appointment).join(Slot)
         .where(Slot.start >= start, Slot.start < start + timedelta(days=1))
         .order_by(Slot.start))
    return list(s.scalars(q))


def open_handoffs(s: Session) -> list[Handoff]:
    q = select(Handoff).where(Handoff.resolved.is_(False))
    return sorted(s.scalars(q), key=lambda h: (h.urgency != "urgent", h.created_at))


def resolve_handoff(s: Session, handoff_id: int) -> None:
    h = s.get(Handoff, handoff_id)
    if not h:
        raise BookingError("Handoff not found.")
    h.resolved = True
    s.commit()


def no_show_series(s: Session, weeks: int = 8) -> list[dict]:
    """Weekly no-show rate for the last N weeks (oldest first) so staff can see the trend."""
    monday = datetime.combine(date.today() - timedelta(days=date.today().weekday()), datetime.min.time())
    out = []
    for i in range(weeks - 1, -1, -1):
        a, b = monday - timedelta(weeks=i), monday - timedelta(weeks=i - 1)
        rows = dict(s.execute(
            select(Appointment.status, func.count()).join(Slot)
            .where(Appointment.status.in_((COMPLETED, NO_SHOW)), Slot.start >= a, Slot.start < b)
            .group_by(Appointment.status)).all())
        done, missed = rows.get(COMPLETED, 0), rows.get(NO_SHOW, 0)
        out.append({"week": a.strftime("%d %b"), "total": done + missed,
                    "rate": round(missed / (done + missed), 4) if done + missed else None})
    return out
