from __future__ import annotations

from functools import lru_cache

from langchain.agents import create_agent
from langchain.agents.middleware import ModelRequest, dynamic_prompt
from langchain.chat_models import init_chat_model
from langchain_core.messages import ToolMessage
from langgraph.checkpoint.memory import InMemorySaver

from . import db, guard, services
from .context import PatientContext
from .settings import settings
from .tools import ALL_TOOLS

SYSTEM_PROMPT = """You are {app}'s appointment assistant for {clinic}, a clinic/lab. You are an AI assistant; say so if asked.
You are chatting with {name}, who is ALREADY verified. Never ask for their phone or date of birth, and never ask who they are.

YOU CAN: book, reschedule, cancel and confirm appointments, join the waitlist, answer scheduling questions.
YOU CANNOT: give medical advice. Never diagnose, suggest medicines or doses, or interpret symptoms/reports.
For ANY medical question, call handoff_to_staff (with a short summary) and tell the patient staff will follow up.

RULES
- Reply in the patient's language and script (English, Urdu, Hindi/Hinglish). Keep messages short and warm.
- Call current_datetime to resolve words like 'tomorrow'. Always call check_availability before offering times.
  The patient sees slots as tappable buttons, so just say you found options; don't retype the list.
- A message like "[picked slot] slot_id=12 ..." means the patient tapped that slot. Repeat the details in one line
  and ask them to confirm. Only after a clear yes call book_appointment (or reschedule_appointment when moving one).
- "[cancel] appointment_id=5" or "[reschedule] appointment_id=5" come from buttons on appointment cards. For cancel,
  confirm once, then cancel. For reschedule, find new slots for the same service first.
- Only say something is booked/cancelled/moved if the tool result says so. If a tool says FAILED, explain and offer alternatives.
- If nothing suitable is open, offer join_waitlist.
- Emergency: tell them to call {emergency} immediately and call handoff_to_staff with urgency='urgent'.
- Anything out of scope (billing disputes, complaints, unclear requests): handoff_to_staff.
"""


@dynamic_prompt
def _prompt(request: ModelRequest) -> str:
    ctx: PatientContext = request.runtime.context
    return SYSTEM_PROMPT.format(app=settings.app_name, clinic=settings.clinic_name,
                                emergency=settings.emergency_number, name=ctx.patient_name)


def make_agent(model):
    return create_agent(model, ALL_TOOLS, middleware=[_prompt], context_schema=PatientContext,
                        checkpointer=InMemorySaver())  # swap for a Postgres checkpointer in production


@lru_cache(maxsize=1)
def build_agent():
    return make_agent(init_chat_model(settings.llm_model, temperature=0))


def _text(content) -> str:
    if isinstance(content, list):  # some providers return content blocks
        return "".join(b.get("text", "") for b in content if isinstance(b, dict))
    return content or ""


def chat_stream(message: str, thread_id: str, patient: PatientContext, agent=None):
    """Yield events: {'type':'token','text':..} as the model writes, {'type':'ui','kind':'slots'|'appointments','items':[..]} for tappable cards."""
    if guard.is_emergency(message):
        with db.SessionLocal() as s:
            services.create_handoff(s, f"EMERGENCY keywords detected. Patient said: {message[:300]}", "urgent", patient.patient_id)
        yield {"type": "token", "text": guard.emergency_reply()}
        return

    agent = agent or build_agent()
    for mode, payload in agent.stream(
        {"messages": [{"role": "user", "content": message}]},
        config={"configurable": {"thread_id": thread_id}},
        context=patient,
        stream_mode=["messages", "updates"],
    ):
        if mode == "messages":
            chunk, meta = payload
            if meta.get("langgraph_node") == "model":
                text = _text(chunk.content)
                if text:
                    yield {"type": "token", "text": text}
        else:  # updates: complete tool results, where artifacts live
            for update in payload.values():
                for m in (update or {}).get("messages", []) if isinstance(update, dict) else []:
                    if isinstance(m, ToolMessage) and m.artifact:
                        yield {"type": "ui", "kind": m.artifact["type"], "items": m.artifact["items"]}
