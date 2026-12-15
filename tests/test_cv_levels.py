from pno.hiring import cvparse


def _cv(title: str, extra: str = "") -> dict:
    return cvparse.parse(f"Test Person\nLahore\n\nEXPERIENCE\n2021 - present  {title}, Hyperstar Lahore\n{extra}\n", "cv.txt")


def test_assistant_department_manager_is_below_a_department_head():
    assert _cv("Department Head, Fresh Food")["top_level"] == 4
    assert _cv("Assistant Department Manager, Fresh Food")["top_level"] == 3


def test_a_role_only_mentioned_in_passing_does_not_raise_the_level():
    cv = _cv("Supervisor, Bakery", "Reported to the store manager every week.")
    assert cv["top_level"] == 2
