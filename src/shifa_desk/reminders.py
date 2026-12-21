from __future__ import annotations

from datetime import datetime

from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import SessionLocal
from .models import ACTIVE_STATUSES, Reminder
from .notify import ConsoleNotifier, Notifier
from .settings import settings


def send_due_reminders(s: Session, notifier: Notifier, at: datetime | None = None) -> int:
    at = at or datetime.now()
    due = s.scalars(select(Reminder).where(Reminder.sent_at.is_(None), Reminder.send_at <= at))
    sent = 0
    for r in list(due):
        appt = r.appointment
        if appt.status not in ACTIVE_STATUSES or appt.slot.start <= at:
            r.sent_at = at  # stale (cancelled / already past): mark done, don't send
            continue
        slot = appt.slot
        notifier.send(
            appt.patient.phone,
            f"Reminder: {slot.doctor.service} with {slot.doctor.name} on {slot.start:%a %d %b at %I:%M %p}, "
            f"{settings.clinic_name}. Reply CONFIRM, RESCHEDULE or CANCEL.",
        )
        r.sent_at = at
        sent += 1
    s.commit()
    return sent


def start_scheduler(notifier: Notifier | None = None) -> BackgroundScheduler:
    notifier = notifier or ConsoleNotifier()

    def job():
        with SessionLocal() as s:
            send_due_reminders(s, notifier)

    sched = BackgroundScheduler()
    sched.add_job(job, "interval", seconds=settings.reminder_poll_seconds, max_instances=1)
    sched.start()
    return sched
