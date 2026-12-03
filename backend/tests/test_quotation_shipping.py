"""Quotation billing / shipping address helpers."""
import os

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "smartshape_test")

from routes.quotation_routes import SHIP_KEYS, shipping_fields, shipping_lines


def test_default_is_same_as_billing():
    assert shipping_fields({}) == {"shipping_same_as_billing": True}
    assert shipping_fields({"shipping_same_as_billing": True, "shipping_address": "x"}) == {"shipping_same_as_billing": True}
    # unticked but no street typed → still billing, never a blank ship-to on the PDF
    assert shipping_fields({"shipping_same_as_billing": False, "shipping_city": "Pune"}) == {"shipping_same_as_billing": True}
    assert shipping_lines({"address": "A"}) is None                      # old quotations


def test_different_shipping_is_kept_and_printed():
    body = {"shipping_same_as_billing": False, "shipping_name": " Branch 2 ", "shipping_address": "Plot 9, MIDC",
            "shipping_city": "Pune", "shipping_state": "Maharashtra", "shipping_pincode": "411019",
            "shipping_phone": "9000000000", "junk": 1}
    out = shipping_fields(body)
    assert set(out) == set(SHIP_KEYS) and out["shipping_name"] == "Branch 2"
    assert shipping_lines({**out, "school_name": "DPS"}) == [
        "Branch 2", "Plot 9, MIDC", "Pune, Maharashtra, 411019", "\u260e  9000000000"]
    # no ship-to name → the school's name heads the block
    assert shipping_lines({**out, "shipping_name": "", "school_name": "DPS"})[0] == "DPS"
