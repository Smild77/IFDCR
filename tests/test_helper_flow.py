"""Replays of bench sessions (21 Dec 2026) through the helper book-keeping."""
from ifdcr import delta, diagnosis
from ifdcr.session import Session
from test_diagnosis import ifd, net_ok


def check(s, baud, fmt, ok, pending):
    s.ifd = ifd(baud=baud, fmt=fmt)
    s.ifd_read_tried = True
    s.plc = delta.PlcProbe(delta.PLC_OK if ok else delta.PLC_NO_ANSWER, 1, 0x1000, None)
    s.record_check(ok, pending)
    if s.knob_mismatch or s.setting_worked_before() or s.guesses_exhausted():
        return None
    return delta.next_suggestion(baud, fmt, "ASCII", s.tried_settings)


def test_pulled_wire_then_fixed_finds_right_setting_first():
    # D+ pulled on a fresh session: 9600 7E1 fails, 3 guesses fail, wire goes back.
    s = Session()
    net_ok(s)
    sug = check(s, 9600, "7E1", False, None)
    for _ in range(3):
        sug = check(s, *sug, False, sug)
    assert sug is None and s.guesses_exhausted()
    assert diagnosis.root_cause(diagnosis.diagnose(s)).key == "check_wiring_after_guesses"
    s.wiring_fixed()                         # D+ back in, user presses the button
    # box is still on the last guess (38400 7E1): the first new suggestion is 9600 7E1,
    # which v0.4.1 had crossed off while the wire was out
    assert s.current_setting()[:2] == (38400, "7E1")
    assert delta.next_suggestion(38400, "7E1", "ASCII", s.tried_settings) == (9600, "7E1")


def test_after_wiring_fixed_three_more_then_final_stop():
    s = Session()
    net_ok(s)
    sug = check(s, 9600, "7E1", False, None)
    for _ in range(3):
        sug = check(s, *sug, False, sug)
    s.wiring_fixed()
    sug = delta.next_suggestion(38400, "7E1", "ASCII", s.tried_settings)
    for _ in range(3):
        sug = check(s, *sug, False, sug)
    assert s.lan_search_over()
    assert diagnosis.root_cause(diagnosis.diagnose(s)).key == "lan_search_over"


def test_switches_not_turned_is_not_a_guess():
    s = Session()
    net_ok(s)
    sug = check(s, 2400, "8N1", False, None)          # first check
    assert check(s, 2400, "8N1", False, sug) is None  # forgot to turn the switches
    assert s.knob_mismatch == ((2400, "8N1"), sug)
    assert s.guesses_used() == 0


def test_success_resets_counters():
    s = Session()
    net_ok(s)
    sug = check(s, 9600, "8O1", False, None)
    assert sug == (9600, "7E1")
    check(s, 9600, "7E1", True, sug)
    assert s.failed_checks == 0 and not s.tried_settings
    check(s, 9600, "8N2", False, None)
    assert s.guesses_used() == 0                      # bench showed "guess 2 of 3" here
