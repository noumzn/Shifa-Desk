from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from shifa_desk import db
from shifa_desk.models import Doctor, Slot


@pytest.fixture()
def Session(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    db.init_db(engine)
    maker = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(db, "SessionLocal", maker)
    with maker() as s:
        doc = Doctor(name="Dr. Test", service="General")
        s.add(doc)
        s.flush()
        base = datetime.now().replace(minute=0, second=0, microsecond=0) + timedelta(days=5)
        for i in range(3):
            s.add(Slot(doctor_id=doc.id, start=base + timedelta(minutes=30 * i), end=base + timedelta(minutes=30 * (i + 1))))
        s.commit()
    return maker


@pytest.fixture()
def patient(Session):
    from shifa_desk import services
    with Session() as s:
        return services.register_patient(s, "Ali", "0300111", date(1990, 1, 1))
