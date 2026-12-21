from datetime import date

import pytest
from fastapi.testclient import TestClient

from shifa_desk import api, services
from shifa_desk.settings import settings


@pytest.fixture()
def client(Session, monkeypatch):
    monkeypatch.setattr(settings, "dev_show_otp", True)
    return TestClient(api.app)  # no `with`: skip lifespan (seed/scheduler)


def login_new(client, phone="0300 1234567", name="Sara"):
    code = client.post("/api/auth/request-otp", json={"phone": phone}).json()["dev_otp"]
    j = client.post("/api/auth/verify-otp", json={"phone": phone, "code": code}).json()
    assert j["status"] == "needs_registration"
    r = client.post("/api/auth/register", json={"registration_token": j["registration_token"], "name": name, "dob": "1995-05-05"})
    return r.json()


def test_new_patient_registers_after_otp_then_returning_patient_logs_in(client):
    first = login_new(client)
    assert first["patient"]["name"] == "Sara"
    code = client.post("/api/auth/request-otp", json={"phone": "+923001234567"}).json()["dev_otp"]
    j = client.post("/api/auth/verify-otp", json={"phone": "03001234567", "code": code}).json()
    assert j["status"] == "ok" and j["patient"]["id"] == first["patient"]["id"]


def test_wrong_otp_and_bad_phone_rejected(client):
    client.post("/api/auth/request-otp", json={"phone": "0300 1234567"})
    assert client.post("/api/auth/verify-otp", json={"phone": "0300 1234567", "code": "abcdef"}).status_code == 400
    assert client.post("/api/auth/request-otp", json={"phone": "hello"}).status_code == 400


def test_otp_not_exposed_unless_dev_mode(client, monkeypatch):
    monkeypatch.setattr(settings, "dev_show_otp", False)
    assert "dev_otp" not in client.post("/api/auth/request-otp", json={"phone": "0300 7654321"}).json()


def test_chat_requires_login_and_streams(client, monkeypatch):
    assert client.post("/api/chat/stream", json={"message": "hi"}).status_code == 401
    seen = {}

    def fake_stream(msg, thread, patient, agent=None):
        seen["patient"] = patient
        yield {"type": "token", "text": "Hello "}
        yield {"type": "token", "text": "Sara"}

    monkeypatch.setattr("shifa_desk.agent.chat_stream", fake_stream)
    j = login_new(client)
    r = client.post("/api/chat/stream", json={"message": "hi"}, headers={"Authorization": "Bearer " + j["token"]})
    assert r.status_code == 200 and '"Hello "' in r.text and '"done"' in r.text
    assert seen["patient"].patient_id == j["patient"]["id"]  # identity comes from the token, not the request body


def test_staff_disabled_without_password_then_works(client, Session, monkeypatch):
    monkeypatch.setattr(settings, "staff_password", "")
    assert client.post("/api/staff/login", json={"password": "x"}).status_code == 503
    monkeypatch.setattr(settings, "staff_password", "s3cret")
    assert client.get("/api/staff/overview").status_code == 401
    assert client.post("/api/staff/login", json={"password": "nope"}).status_code == 401
    tok = client.post("/api/staff/login", json={"password": "s3cret"}).json()["token"]
    h = {"Authorization": "Bearer " + tok}
    assert client.get("/api/staff/overview", headers=h).json()["no_show"]["total"] == 0
    # a patient token must never open staff routes
    ptok = login_new(client)["token"]
    assert client.get("/api/staff/overview", headers={"Authorization": "Bearer " + ptok}).status_code == 401


def test_staff_attendance_updates_metric(client, Session, monkeypatch):
    monkeypatch.setattr(settings, "staff_password", "s3cret")
    tok = client.post("/api/staff/login", json={"password": "s3cret"}).json()["token"]
    h = {"Authorization": "Bearer " + tok}
    with Session() as s:
        p = services.register_patient(s, "Ali", "+923009999999", date(1990, 1, 1))
        appt = services.book_appointment(s, p.id, services.available_slots(s, "General")[0].id)
    assert client.post(f"/api/staff/appointments/{appt.id}/attendance", json={"attended": False}, headers=h).json()["status"] == "no_show"
    assert client.get("/api/staff/overview", headers=h).json()["no_show"]["no_show_rate"] == 1.0
