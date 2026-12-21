from typing import Protocol


class Notifier(Protocol):
    def send(self, phone: str, text: str) -> None: ...


class ConsoleNotifier:
    """Prints messages. Swap for a WhatsApp/SMS/voice-call notifier in production."""

    def send(self, phone: str, text: str) -> None:
        print(f"[notify -> {phone}] {text}")
