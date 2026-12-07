import sys
import types

from talkies import context


def test_window_traversal_never_reads_a_password_field(monkeypatch) -> None:
    # A password field is often an AXTextField whose subrole says it is secure.
    fake = types.SimpleNamespace(
        kAXRoleAttribute="role",
        kAXSubroleAttribute="subrole",
        kAXValueAttribute="value",
        kAXVisibleChildrenAttribute="children",
        kAXChildrenAttribute="all children",
    )
    monkeypatch.setitem(sys.modules, "ApplicationServices", fake)
    elements = {
        "window": {"role": "AXWindow", "children": ["password", "name"]},
        "password": {"role": "AXTextField", "subrole": "AXSecureTextField", "value": "hunter2"},
        "name": {"role": "AXTextField", "value": "Priya Raman"},
    }
    monkeypatch.setattr(
        context, "_get", lambda element, attribute: elements[element].get(attribute)
    )
    assert context._labels("window", until=float("inf")) == ["Priya Raman"]


def test_the_cursor_is_read_from_a_range_in_either_shape(monkeypatch) -> None:
    # PyObjC on macOS 26 gives the range as a plain (location, length) tuple, not a CFRange:
    # reading .location raised, and the whole context was lost.
    shapes = {
        "tuple": (5, 0),
        "struct": types.SimpleNamespace(location=5, length=0),
    }
    fake = types.SimpleNamespace(
        kAXSelectedTextRangeAttribute="range",
        kAXValueAttribute="value",
        kAXValueCFRangeType="cfrange",
        AXValueGetValue=lambda value, _kind, _none: (True, shapes[value]),
    )
    monkeypatch.setitem(sys.modules, "ApplicationServices", fake)
    for shape in shapes:
        element = {"range": shape, "value": "Hello world"}
        monkeypatch.setattr(context, "_get", lambda element, attribute: element.get(attribute))
        assert context.selected_range(element) == (5, 0)
        assert context._around_cursor(element) == "Hello world"


def test_the_cursor_in_a_long_field_counts_emoji_as_accessibility_does(monkeypatch) -> None:
    # 600 emoji are 1,200 UTF-16 units: the word at the cursor must still be in the window.
    value = "🙂" * 600 + " Priya" + "x" * 2000
    fake = types.SimpleNamespace(
        kAXSelectedTextRangeAttribute="range",
        kAXValueAttribute="value",
        kAXValueCFRangeType="cfrange",
        AXValueGetValue=lambda _value, _kind, _none: (True, (1206, 0)),
    )
    monkeypatch.setitem(sys.modules, "ApplicationServices", fake)
    element = {"range": "r", "value": value}
    monkeypatch.setattr(context, "_get", lambda element, attribute: element.get(attribute))
    around = context._around_cursor(element)
    assert "Priya" in around and around.startswith("🙂") and len(around) == 2 * 512
