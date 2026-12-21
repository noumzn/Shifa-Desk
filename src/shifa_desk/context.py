from dataclasses import dataclass


@dataclass
class PatientContext:
    """Who is chatting. Set by the server after OTP login, never by the model."""
    patient_id: int
    patient_name: str
