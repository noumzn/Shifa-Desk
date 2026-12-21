"""Demo data: a few doctors and 14 days of slots."""
from datetime import date, datetime, time, timedelta

from sqlalchemy import select

from .db import SessionLocal, init_db
from .models import Doctor, Slot

DOCTORS = [("Dr. Ayesha Khan", "General"), ("Dr. Bilal Ahmed", "General"),
           ("Dr. Sana Malik", "Dermatology"), ("Lab Desk", "Blood Test")]


def seed(days: int = 14, slot_minutes: int = 30) -> None:
    init_db()
    with SessionLocal() as s:
        if s.scalar(select(Doctor)):
            return
        docs = [Doctor(name=n, service=svc) for n, svc in DOCTORS]
        s.add_all(docs)
        s.flush()
        for d in range(1, days + 1):
            day = date.today() + timedelta(days=d)
            if day.weekday() == 6:  # closed Sunday
                continue
            for doc in docs:
                t = datetime.combine(day, time(9, 0))
                while t.time() < time(17, 0):
                    s.add(Slot(doctor_id=doc.id, start=t, end=t + timedelta(minutes=slot_minutes)))
                    t += timedelta(minutes=slot_minutes)
        s.commit()


if __name__ == "__main__":
    seed()
    print("Seeded.")
