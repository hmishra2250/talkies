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
