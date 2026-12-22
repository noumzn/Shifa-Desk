"""Plain-dict views of slots and appointments, shared by the agent tools and the HTTP API."""


def slot_dict(x) -> dict:
    return {"slot_id": x.id, "label": f"{x.start:%a %d %b, %I:%M %p}", "doctor": x.doctor.name, "service": x.doctor.service}


def appt_dict(a) -> dict:
    return {"appointment_id": a.id, "label": f"{a.slot.start:%a %d %b, %I:%M %p}", "doctor": a.slot.doctor.name,
            "service": a.slot.doctor.service, "status": a.status}
