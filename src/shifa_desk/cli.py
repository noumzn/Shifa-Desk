"""Terminal chat for quick tests (no OTP here):  uv run python -m shifa_desk.cli"""
import uuid
from datetime import date

from sqlalchemy import select

from . import db
from .context import PatientContext
from .models import Patient
from .reminders import start_scheduler
from .seed import seed


def main() -> None:
    from .agent import chat_stream

    seed()
    start_scheduler()
    phone = input("Your phone (demo login, no OTP in CLI): ").strip()
    with db.SessionLocal() as s:
        p = s.scalar(select(Patient).where(Patient.phone == phone))
        if not p:
            from .services import register_patient
            p = register_patient(s, input("Name: ").strip(), phone, date.fromisoformat(input("DOB (YYYY-MM-DD): ").strip()))
    ctx, thread = PatientContext(p.id, p.name), str(uuid.uuid4())
    print(f"Hi {p.name}! Ctrl+C to quit.\n")
    while True:
        try:
            msg = input("You: ").strip()
        except (KeyboardInterrupt, EOFError):
            break
        if not msg:
            continue
        print("Agent: ", end="", flush=True)
        for ev in chat_stream(msg, thread, ctx):
            if ev["type"] == "token":
                print(ev["text"], end="", flush=True)
            else:
                print(f"\n  [ui:{ev['kind']}] " + ", ".join(i["label"] for i in ev["items"]), end="")
        print("\n")


if __name__ == "__main__":
    main()
