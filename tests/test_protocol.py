import pytest

from phone_agent.protocol import Command, CommandError, Element, Screen, compress, parse_commands, parse_line, resolve_target


def test_parse_lines():
    assert parse_line("tap #12") == Command("tap", target=12)
    assert parse_line('type 4 "invoice for May"') == Command("type", target=4, text="invoice for May")
    assert parse_line("swipe UP") == Command("swipe", direction="up")
    assert parse_line("open com.ubercab.UberClient") == Command("open", app="com.ubercab.UberClient")
    assert parse_line("wait 99999").ms == 5000
    assert len(parse_commands("home\n\n// note\nback")) == 2
    for bad in ("tap", "fly #2", 'type 3 "x', "swipe sideways"):
        with pytest.raises(CommandError):
            parse_line(bad)


def test_screen_json_round_trip_and_compress():
    s = Screen("android", "com.x", 1080, 2400, [Element(1, "Button", "OK", rect=(0, 0, 10, 10))])
    s2 = Screen.from_json(s.to_json())
    assert s2 == s and s2.snapshot_id == s.snapshot_id
    assert '#1 Button "OK" [tap]' in compress(s)


def test_stale_target():
    a = Screen("ios", "x", 1, 1, [Element(1, "Button", "Pay", rect=(0, 0, 9, 9))])
    moved = Screen("ios", "x", 1, 1, [Element(1, "Button", "Ad", rect=(0, 0, 9, 9)),
                                       Element(2, "Button", "Pay", rect=(0, 0, 9, 9))])
    gone = Screen("ios", "x", 1, 1, [Element(1, "Button", "Ad", rect=(0, 0, 9, 9))])
    assert resolve_target(Command("tap", target=1), a, moved).label == "Pay"  # same element, new id
    assert resolve_target(Command("tap", target=1), a, gone).error == "stale_target"


def test_needs_picture_when_items_have_no_name():
    from phone_agent.protocol import Element, Screen, needs_picture
    named = [Element(i, "Button", f"Row {i}") for i in range(1, 11)]
    assert not needs_picture(Screen("ios", "app", 390, 844, named))
    blank = [Element(10 + i, "Button") for i in range(1, 5)]
    assert needs_picture(Screen("ios", "app", 390, 844, named + blank))
    assert needs_picture(Screen("ios", "app", 390, 844, named[:1]))  # almost nothing readable


def test_parse_swipe_on_element_and_open_with_space():
    from phone_agent.protocol import parse_line
    c = parse_line("swipe left #10")
    assert (c.op, c.direction, c.target) == ("swipe", "left", 10)
    assert parse_line("open App Store").app == "App Store"


def test_loading_screen_gets_a_note():
    from phone_agent.protocol import Element, Screen, compress
    s = Screen("ios", "Settings", 402, 874, [Element(1, "StaticText", "Available", value="70.2 GB"),
                                             Element(2, "StaticText", "Sizing")])
    assert "still loading" in compress(s)
    assert "still loading" not in compress(Screen("ios", "Settings", 402, 874, s.elements[:1]))
