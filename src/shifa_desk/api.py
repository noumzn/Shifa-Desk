"""Run:  uv run uvicorn shifa_desk.api:app --reload   then open http://127.0.0.1:8000"""
from __future__ import annotations

import hmac
import json
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import select

from . import auth, db, services
from .context import PatientContext
from .models import Patient
from .notify import ConsoleNotifier
from .reminders import start_scheduler
from .seed import seed
from .settings import settings
from .present import appt_dict, slot_dict
from .models import Appointment

WEB = Path(__file__).parent / "web"
notifier = ConsoleNotifier()  # replace with SMS/WhatsApp notifier in production


@asynccontextmanager
async def lifespan(_: FastAPI):
    seed()
    sched = start_scheduler(notifier)
    yield
    sched.shutdown()


app = FastAPI(title=settings.app_name, lifespan=lifespan)


def _bearer(authorization: str | None) -> str | None:
    return authorization[7:] if authorization and authorization.startswith("Bearer ") else None


def current_patient(authorization: str | None = Header(None)) -> PatientContext:
    data = auth.verify(_bearer(authorization), "patient")
    if not data:
        raise HTTPException(401, "Please log in again.")
    return PatientContext(patient_id=data["pid"], patient_name=data["name"])


def staff_only(authorization: str | None = Header(None)) -> None:
    if not settings.staff_password:
        raise HTTPException(503, "Staff dashboard is disabled. Set STAFF_PASSWORD in .env.")
    if not auth.verify(_bearer(authorization), "staff"):
        raise HTTPException(401, "Staff login required.")


def _valid_name(name: str) -> bool:
    """A real name has letters. Rejects things like '03001234567' typed into the name box."""
    return sum(c.isalpha() for c in name) >= 2


def _patient_token(p: Patient) -> dict:
    return {"token": auth.sign({"t": "patient", "pid": p.id, "name": p.name}, settings.session_hours * 3600),
            "patient": {"id": p.id, "name": p.name}}


# ---------------- patient auth ----------------
class PhoneIn(BaseModel):
    phone: str


class OtpIn(BaseModel):
    phone: str
    code: str


class RegisterIn(BaseModel):
    registration_token: str
    name: str
    dob: date


@app.post("/api/auth/request-otp")
def request_otp(body: PhoneIn):
    try:
        phone = auth.normalize_phone(body.phone)
        with db.SessionLocal() as s:
            code = auth.request_otp(s, phone, notifier)
    except auth.AuthError as e:
        raise HTTPException(400, str(e))
    out = {"phone": phone, "expires_in": settings.otp_ttl_seconds}
    if settings.dev_show_otp:
        out["dev_otp"] = code
    return out


@app.post("/api/auth/verify-otp")
def verify_otp(body: OtpIn):
    try:
        phone = auth.normalize_phone(body.phone)
        with db.SessionLocal() as s:
            auth.check_otp(s, phone, body.code)
            p = s.scalar(select(Patient).where(Patient.phone == phone))
    except auth.AuthError as e:
        raise HTTPException(400, str(e))
    if p and not _valid_name(p.name):  # old record saved with a number as the name: ask once, then remember
        return {"status": "needs_name", "registration_token": auth.sign({"t": "reg", "phone": phone, "pid": p.id}, 900)}
    if p:
        return {"status": "ok", **_patient_token(p)}
    return {"status": "needs_registration", "registration_token": auth.sign({"t": "reg", "phone": phone}, 900)}


@app.post("/api/auth/register")
def register(body: RegisterIn):
    data = auth.verify(body.registration_token, "reg")
    if not data:
        raise HTTPException(401, "Verification expired. Please start again.")
    name = body.name.strip()
    if not _valid_name(name):
        raise HTTPException(400, "Please enter your name, not a number.")
    if body.dob >= date.today():
        raise HTTPException(400, "Please enter a valid date of birth.")
    with db.SessionLocal() as s:
        try:
            p = services.register_patient(s, name, data["phone"], body.dob)
        except services.BookingError as e:
            raise HTTPException(400, str(e))
    return {"status": "ok", **_patient_token(p)}


class NameIn(BaseModel):
    registration_token: str
    name: str


@app.post("/api/auth/set-name")
def set_name(body: NameIn):
    data = auth.verify(body.registration_token, "reg")
    if not data or "pid" not in data:
        raise HTTPException(401, "Verification expired. Please start again.")
    name = body.name.strip()
    if not _valid_name(name):
        raise HTTPException(400, "Please enter your name, not a number.")
    with db.SessionLocal() as s:
        p = s.get(Patient, data["pid"])
        p.name = name
        s.commit()
    return {"status": "ok", **_patient_token(p)}


# ---------------- patient chat ----------------
class ChatIn(BaseModel):
    message: str
    conversation_id: str = "default"


@app.post("/api/chat/stream")
def chat_stream_endpoint(body: ChatIn, patient: PatientContext = Depends(current_patient)):
    from .agent import chat_stream
    msg = body.message.strip()[:1000]
    if not msg:
        raise HTTPException(400, "Empty message.")
    thread = f"p{patient.patient_id}-{body.conversation_id[:40]}"

    def events():
        try:
            for ev in chat_stream(msg, thread, patient):
                yield f"data: {json.dumps(ev)}\n\n"
        except Exception as e:  # keep the UI alive, log the real error server-side
            print(f"[chat error] {type(e).__name__}: {e}")
            yield f"data: {json.dumps({'type': 'error', 'text': 'Sorry, something went wrong. Please try again.'})}\n\n"
        yield f"data: {json.dumps({'type': 'done'})}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


# ---------------- appointment actions (buttons call these directly; no LLM involved) ----------------
class SlotIn(BaseModel):
    slot_id: int


class ReasonIn(BaseModel):
    reason: str = ""


def _own(s, patient: PatientContext, appointment_id: int) -> Appointment:
    a = s.get(Appointment, appointment_id)
    if not a or a.patient_id != patient.patient_id:
        raise HTTPException(404, "Appointment not found.")
    return a


def _act(fn):
    try:
        return fn()
    except services.BookingError as e:
        raise HTTPException(400, str(e))


@app.post("/api/appointments/book")
def book(body: SlotIn, patient: PatientContext = Depends(current_patient)):
    with db.SessionLocal() as s:
        a = _act(lambda: services.book_appointment(s, patient.patient_id, body.slot_id))
        return {"appointment": appt_dict(a)}


@app.get("/api/appointments/{appointment_id}/slots")
def other_slots(appointment_id: int, patient: PatientContext = Depends(current_patient)):
    with db.SessionLocal() as s:
        a = _own(s, patient, appointment_id)
        return {"items": [slot_dict(x) for x in services.available_slots(s, a.slot.doctor.service)]}


@app.post("/api/appointments/{appointment_id}/reschedule")
def reschedule(appointment_id: int, body: SlotIn, patient: PatientContext = Depends(current_patient)):
    with db.SessionLocal() as s:
        _own(s, patient, appointment_id)
        a = _act(lambda: services.reschedule_appointment(s, patient.patient_id, appointment_id, body.slot_id, notifier))
        return {"appointment": appt_dict(a)}


@app.post("/api/appointments/{appointment_id}/cancel")
def cancel(appointment_id: int, body: ReasonIn | None = None, patient: PatientContext = Depends(current_patient)):
    with db.SessionLocal() as s:
        _own(s, patient, appointment_id)
        a = _act(lambda: services.cancel_appointment(s, patient.patient_id, appointment_id, (body.reason if body else ""), notifier))
        return {"appointment": appt_dict(a)}


@app.post("/api/appointments/{appointment_id}/confirm")
def confirm(appointment_id: int, patient: PatientContext = Depends(current_patient)):
    with db.SessionLocal() as s:
        _own(s, patient, appointment_id)
        a = _act(lambda: services.confirm_appointment(s, patient.patient_id, appointment_id))
        return {"appointment": appt_dict(a)}


# ---------------- staff ----------------
class StaffLoginIn(BaseModel):
    password: str


@app.post("/api/staff/login")
def staff_login(body: StaffLoginIn):
    if not settings.staff_password:
        raise HTTPException(503, "Staff dashboard is disabled. Set STAFF_PASSWORD in .env.")
    if not hmac.compare_digest(body.password.encode(), settings.staff_password.encode()):
        raise HTTPException(401, "Wrong password.")
    return {"token": auth.sign({"t": "staff"}, settings.session_hours * 3600)}


@app.get("/api/staff/overview", dependencies=[Depends(staff_only)])
def staff_overview():
    with db.SessionLocal() as s:
        today = services.appointments_on(s, date.today())
        return {
            "clinic": settings.clinic_name,
            "today": [{
                "id": a.id, "time": f"{a.slot.start:%I:%M %p}", "patient": a.patient.name, "phone": a.patient.phone,
                "doctor": a.slot.doctor.name, "service": a.slot.doctor.service, "status": a.status,
            } for a in today],
            "handoffs": [{
                "id": h.id, "urgency": h.urgency, "summary": h.summary, "created": f"{h.created_at:%d %b %I:%M %p}",
                "patient": (s.get(Patient, h.patient_id).name, s.get(Patient, h.patient_id).phone) if h.patient_id else None,
            } for h in services.open_handoffs(s)],
            "no_show": services.no_show_rate(s),
            "trend": services.no_show_series(s),
        }


class AttendanceIn(BaseModel):
    attended: bool


@app.post("/api/staff/appointments/{appointment_id}/attendance", dependencies=[Depends(staff_only)])
def attendance(appointment_id: int, body: AttendanceIn):
    with db.SessionLocal() as s:
        try:
            a = services.mark_attendance(s, appointment_id, body.attended)
        except services.BookingError as e:
            raise HTTPException(400, str(e))
        return {"id": a.id, "status": a.status}


@app.post("/api/staff/handoffs/{handoff_id}/resolve", dependencies=[Depends(staff_only)])
def resolve(handoff_id: int):
    with db.SessionLocal() as s:
        try:
            services.resolve_handoff(s, handoff_id)
        except services.BookingError as e:
            raise HTTPException(404, str(e))
    return {"ok": True}


# ---------------- pages ----------------
@app.get("/staff", include_in_schema=False)
def staff_page():
    return FileResponse(WEB / "staff.html")


app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
