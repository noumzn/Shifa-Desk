import pytest

from shifa_desk import auth


class Cap:
    def __init__(self): self.sent = []
    def send(self, phone, text): self.sent.append((phone, text))


def test_normalize_phone():
    assert auth.normalize_phone("0300 1234567") == "+923001234567"
    assert auth.normalize_phone("+92-300-1234567") == "+923001234567"
    assert auth.normalize_phone("00923001234567") == "+923001234567"
    with pytest.raises(auth.AuthError):
        auth.normalize_phone("12ab")


def test_otp_happy_path_and_single_use(Session):
    n = Cap()
    with Session() as s:
        code = auth.request_otp(s, "+923001234567", n)
        assert code in n.sent[0][1]
        auth.check_otp(s, "+923001234567", code)
        with pytest.raises(auth.AuthError):
            auth.check_otp(s, "+923001234567", code)  # already used


def test_otp_wrong_code_locks_after_attempts(Session):
    with Session() as s:
        code = auth.request_otp(s, "+923001234567", Cap())
        wrong = "000000" if code != "000000" else "111111"
        for _ in range(5):
            with pytest.raises(auth.AuthError):
                auth.check_otp(s, "+923001234567", wrong)
        with pytest.raises(auth.AuthError, match="Too many"):
            auth.check_otp(s, "+923001234567", code)  # even the right code is refused now


def test_otp_send_rate_limit(Session):
    with Session() as s:
        for _ in range(3):
            auth.request_otp(s, "+923001234567", Cap())
        with pytest.raises(auth.AuthError):
            auth.request_otp(s, "+923001234567", Cap())


def test_tokens_signed_typed_and_tamper_proof():
    t = auth.sign({"t": "patient", "pid": 1}, 60)
    assert auth.verify(t, "patient")["pid"] == 1
    assert auth.verify(t, "staff") is None
    assert auth.verify(t[:-2] + "xx", "patient") is None
    assert auth.verify(auth.sign({"t": "patient"}, -1), "patient") is None
