import pytest

from callaudit.detectors import find_pii, luhn_valid, verhoeff_check_digit, verhoeff_valid
from callaudit.normalize import digits_view, normalize, sentences

ALL = {"aadhaar", "pan", "card", "account"}


@pytest.mark.parametrize("raw, expected", [
    ("G U A R A N T E E D returns", "guaranteed returns"),
    ("g.u.a.r.a.n.t.e.e.d", "guaranteed"),
    ("gu4r4nt33d returns", "guaranteed returns"),
    ("rіsk frее", "risk free"),          # Cyrillic і and е
    ("Share   the OTP!!", "share the otp"),
    ("Returns: 9.1%", "returns 9 1%"),
])
def test_normalize(raw, expected):
    assert normalize(raw) == expected


def test_digit_words_become_digits():
    assert "456789" in digits_view("it is four five six seven eight nine")
    assert "5512" in digits_view("double five one two")
    assert "2345" in digits_view("two three four five")


def test_short_number_runs_are_left_alone():
    v = digits_view("I want one of those, do it")
    assert "one" in v and "1" not in v


def test_sentences_split():
    assert sentences("Hello. Share the OTP? Thanks!") == ["Hello.", "Share the OTP?", "Thanks!"]


def test_verhoeff_known_vector():
    assert verhoeff_check_digit("236") == "3"
    assert verhoeff_valid("2363")
    assert not verhoeff_valid("2364")


def test_luhn():
    assert luhn_valid("4111111111111111")
    assert not luhn_valid("4111111111111112")


def _aadhaar(body="23456789012"):
    return body + verhoeff_check_digit(body)


@pytest.mark.parametrize("fmt", [
    lambda n: n,
    lambda n: f"{n[:4]} {n[4:8]} {n[8:]}",
    lambda n: f"{n[:4]}-{n[4:8]}-{n[8:]}",
    lambda n: " ".join(["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"][int(d)] for d in n),
])
def test_aadhaar_detected_in_any_spoken_format(fmt):
    hits = find_pii(f"your Aadhaar is {fmt(_aadhaar())}", ALL)
    assert [h.kind for h in hits] == ["aadhaar"]
    assert hits[0].value_masked.endswith(_aadhaar()[-4:])


def test_aadhaar_with_bad_checksum_ignored():
    n = _aadhaar()
    bad = n[:-1] + str((int(n[-1]) + 1) % 10)
    assert find_pii(f"number {bad}", ALL) == []


def test_masked_identifiers_are_fine():
    assert find_pii("your card ending XXXX XXXX XXXX 1111 and account ending 4321", ALL) == []


def test_card_not_double_reported_as_aadhaar():
    kinds = [h.kind for h in find_pii("card 4111 1111 1111 1111", ALL)]
    assert kinds == ["card"]


def test_pan_spelled_out():
    hits = find_pii("your PAN is A B C P D 1 2 3 4 F", ALL)
    assert [h.kind for h in hits] == ["pan"]


def test_pan_needs_valid_entity_letter():
    assert find_pii("code ABCZD1234F", ALL) == []


def test_account_needs_context():
    assert find_pii("the reference is 98765432101", {"account"}) == []
    assert [h.kind for h in find_pii("your account number is 98765432101", {"account"})] == ["account"]
