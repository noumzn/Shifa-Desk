from datetime import date

import pytest

from shifa_desk import services
from shifa_desk.models import Reminder, Slot
from shifa_desk.notify import Notifier
from shifa_desk.reminders import send_due_reminders
from sqlalchemy import select


class Capture:
    def __init__(self): self.sent = []
    def send(self, phone, text): self.sent.append((phone, text))


def test_verify_requires_matching_dob(Session, patient):
    with Session() as s:
        assert services.find_patient(s, "0300111", date(1990, 1, 1))
        assert services.find_patient(s, "0300111", date(1991, 1, 1)) is None


def test_booking_blocks_double_booking(Session, patient):
    with Session() as s:
        other = services.register_patient(s, "Sara", "0300222", date(1992, 2, 2))
        slot = services.available_slots(s, "General")[0]
        services.book_appointment(s, patient.id, slot.id)
        with pytest.raises(services.BookingError):
            services.book_appointment(s, other.id, slot.id)


def test_booking_creates_reminders(Session, patient):
    with Session() as s:
        slot = services.available_slots(s, "General")[0]
        services.book_appointment(s, patient.id, slot.id)
        assert len(list(s.scalars(select(Reminder)))) == 2  # 48h and 3h


def test_cancel_frees_slot_and_notifies_waitlist(Session, patient):
    with Session() as s:
        other = services.register_patient(s, "Sara", "0300222", date(1992, 2, 2))
        slot = services.available_slots(s, "General")[0]
        appt = services.book_appointment(s, patient.id, slot.id)
        services.join_waitlist(s, other.id, "General")
        n = Capture()
        services.cancel_appointment(s, patient.id, appt.id, "busy", n)
        assert s.get(Slot, slot.id).status == "open"
        assert n.sent and n.sent[0][0] == "0300222"
        assert not list(s.scalars(select(Reminder).where(Reminder.sent_at.is_(None))))


def test_cannot_touch_someone_elses_appointment(Session, patient):
    with Session() as s:
        other = services.register_patient(s, "Sara", "0300222", date(1992, 2, 2))
        slot = services.available_slots(s, "General")[0]
        appt = services.book_appointment(s, patient.id, slot.id)
        with pytest.raises(services.BookingError):
            services.cancel_appointment(s, other.id, appt.id)


def test_reschedule_moves_slot(Session, patient):
    with Session() as s:
        a, b = services.available_slots(s, "General")[:2]
        appt = services.book_appointment(s, patient.id, a.id)
        services.reschedule_appointment(s, patient.id, appt.id, b.id)
        assert s.get(Slot, a.id).status == "open"
        assert s.get(Slot, b.id).status == "booked"


def test_due_reminders_are_sent_once(Session, patient):
    from datetime import datetime, timedelta
    with Session() as s:
        slot = services.available_slots(s, "General")[0]
        services.book_appointment(s, patient.id, slot.id)
        n = Capture()
        far = datetime.now() + timedelta(days=10)
        assert send_due_reminders(s, n, at=slot.start - timedelta(hours=2)) == 2  # both 48h and 3h are due
        assert send_due_reminders(s, n, at=slot.start - timedelta(hours=2)) == 0


def test_no_show_rate(Session, patient):
    with Session() as s:
        slots = services.available_slots(s, "General")[:2]
        a1 = services.book_appointment(s, patient.id, slots[0].id)
        a2 = services.book_appointment(s, patient.id, slots[1].id)
        services.mark_attendance(s, a1.id, True)
        services.mark_attendance(s, a2.id, False)
        assert services.no_show_rate(s)["no_show_rate"] == 0.5
