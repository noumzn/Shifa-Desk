"""Runs the real agent graph with a scripted fake model (no LLM needed)."""
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from sqlalchemy import select

from shifa_desk import agent as agent_mod
from shifa_desk.context import PatientContext
from shifa_desk.models import Appointment, Handoff


class FakeModel(BaseChatModel):
    script: list
    i: int = 0

    @property
    def _llm_type(self):
        return "fake"

    def bind_tools(self, tools, **kw):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kw):
        m = self.script[self.i]
        self.i += 1
        return ChatResult(generations=[ChatGeneration(message=m)])


def call(name, args, id="1"):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": id}])


def run(script, ctx, msg="hi"):
    ag = agent_mod.make_agent(FakeModel(script=script))
    return list(agent_mod.chat_stream(msg, "t1", ctx, agent=ag))


def test_slots_become_ui_event(Session, patient):
    evs = run([call("check_availability", {"service": "General"}), AIMessage(content="Here are some times")],
              PatientContext(patient.id, "Ali"))
    ui = [e for e in evs if e["type"] == "ui"]
    assert ui and ui[0]["kind"] == "slots" and len(ui[0]["items"]) == 3
    assert "".join(e["text"] for e in evs if e["type"] == "token") == "Here are some times"


def test_booking_uses_server_side_patient_not_model(Session, patient):
    with Session() as s:
        from shifa_desk import services
        slot = services.available_slots(s, "General")[0]
    run([call("book_appointment", {"slot_id": slot.id}), AIMessage(content="Booked!")], PatientContext(patient.id, "Ali"))
    with Session() as s:
        appt = s.scalar(select(Appointment))
        assert appt.patient_id == patient.id and appt.slot_id == slot.id


def test_handoff_tool_records_patient(Session, patient):
    run([call("handoff_to_staff", {"summary": "asks about dosage"}), AIMessage(content="Staff will contact you")],
        PatientContext(patient.id, "Ali"))
    with Session() as s:
        h = s.scalar(select(Handoff))
        assert h.patient_id == patient.id and h.urgency == "normal"


def test_emergency_skips_llm(Session, patient):
    evs = list(agent_mod.chat_stream("I have chest pain", "t2", PatientContext(patient.id, "Ali"), agent=object()))
    assert "emergency" in evs[0]["text"].lower()
    with Session() as s:
        assert s.scalar(select(Handoff)).urgency == "urgent"
