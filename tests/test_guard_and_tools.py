from shifa_desk import guard


def test_emergency_detection():
    assert guard.is_emergency("I have chest pain")
    assert guard.is_emergency("mujhe seene mein dard hai")
    assert not guard.is_emergency("I want to book a dental checkup")
