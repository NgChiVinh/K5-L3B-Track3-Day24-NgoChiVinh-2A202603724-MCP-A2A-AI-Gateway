import pytest

from student_agent.claims import parse_claim

OID = "82b564e3b8efa4e060e5c950cb6fa9ad"


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        (f"My order {OID} was canceled but I was still charged R$ 56.47. Please refund me.",
         {"cancel"}),
        (f"Order {OID} got canceled and the money is still gone from my card.", {"cancel"}),
        (f"My order {OID} was canceled and I still haven't received my refund.",
         {"cancel", "refund"}),
        (f"Where is the refund for canceled order {OID}?", {"cancel", "refund"}),
        (f"Order {OID}: item out of stock and I was charged anyway.", {"unavailable"}),
        (f"I was told the product in order {OID} is unavailable, but I paid R$ 61.19.",
         {"unavailable"}),
        (f"I was charged twice for order {OID}! There are several payments on my statement.",
         {"multiple_charges"}),
        (f"I see the same charge twice for order {OID}.", {"multiple_charges"}),
        (f"Why do I see more than one charge for order {OID}? Refund the extra.",
         {"multiple_charges"}),
        (f"Double charge on my card for order {OID}, please fix it.", {"multiple_charges"}),
        (f"I was charged more than the price of order {OID}.", {"overcharge"}),
        (f"The amount taken for order {OID} does not match what I bought.", {"overcharge"}),
        (f"Something is wrong with the payment of my order {OID}. Please check it.",
         {"payment"}),
        (f"My package for order {OID} came way after the promised date. Not acceptable.",
         {"late"}),
        (f"Order {OID} arrived 22 days late. I want compensation.", {"late"}),
        (f"Order {OID} arrived more than a week late, I want a refund of the shipping.",
         {"late"}),
        (f"I never received order {OID}. Refund me now.", {"not_received"}),
        (f"I paid for order {OID} and never heard back. What happened?", {"no_update"}),
        ("Hello, I have a question.", set()),
    ],
)
def test_families(message: str, expected: set[str]) -> None:
    assert parse_claim(message).families == frozenset(expected)


def test_claimed_amount() -> None:
    hint = parse_claim(f"My order {OID} was canceled but I was still charged R$ 56.47.")
    assert hint.claimed_amount == 56.47


def test_no_amount() -> None:
    assert parse_claim(f"I see the same charge twice for order {OID}.").claimed_amount is None
