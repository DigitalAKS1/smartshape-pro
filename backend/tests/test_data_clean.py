"""School data clean-up rules (pure functions)."""
from services.data_clean import (build_ctx, canon_state, clean_pincode, clean_school,
                                 find_city, smart_title, state_from_pin, tidy)

BASE = [
    {"city": "Lucknow", "state": "Uttar Pradesh", "pincode": "226017"},
    {"city": "LUCKNOW", "state": "UP"},
    {"city": "Kolkata", "state": "wb", "pincode": "700 071"},
    {"city": "Rampur", "state": "Uttar Pradesh"}, {"city": "Rampur", "state": "Uttar Pradesh"},
    {"city": "Siwan", "state": "Bihar", "pincode": "841226"}, {"city": "Siwan", "state": "Bihar"},
]
CTX = build_ctx(BASE)


def c(**s):
    out = clean_school(s, CTX)
    out.pop("_why", None)
    return out


def test_small_helpers():
    assert tidy("  A.M.M.  School, ") == "A.M.M. School"
    assert clean_pincode("700 071") == "700071" and clean_pincode("713204,") == "713204"
    assert clean_pincode("24300") == "24300"                       # 5 digits: left for a human
    assert canon_state("(W.B).") == "West Bengal" and canon_state("U.P.") == "Uttar Pradesh"
    assert canon_state("Kolkata") == ""
    assert state_from_pin("226017") == "Uttar Pradesh" and state_from_pin("160017") == "Chandigarh"
    assert state_from_pin("244001") == ""                          # UP/Uttarakhand border band
    assert smart_title("DAV PUBLIC SCHOOL") == "DAV Public School"
    assert smart_title("ST. XAVIER'S SCHOOL OF EXCELLENCE") == "St. Xavier's School of Excellence"
    assert smart_title("K.R. MANGALAM WORLD SCHOOL") == "K.R. Mangalam World School"


def test_find_city_skips_road_names():
    assert find_city("Rampur Road, Bareilly", CTX) == "bareilly"
    assert find_city("Bareilly Road, Somewhere UP", CTX) == ""
    assert find_city("Sector 62, Greater Noida, UP", CTX) == "greaternoida"
    assert find_city("Ram Ganga Vihar Phase - 2", CTX) == ""


def test_pincode_city_state_filled_from_address():
    out = c(school_name="Lucknow Public School",
            address="Vikram Nagar, Kanausi, Lucknow, Uttar Pradesh 226017 ")
    assert out == {"address": "Vikram Nagar, Kanausi, Lucknow, Uttar Pradesh 226017",
                   "pincode": "226017", "city": "Lucknow", "state": "Uttar Pradesh"}


def test_normalises_existing_values_without_guessing():
    assert c(school_name="X School", city="LUCKNOW", state="up") == {"city": "Lucknow", "state": "Uttar Pradesh"}
    assert c(school_name="X School", city="Noida 122", pincode="201 301") == {
        "city": "Noida", "pincode": "201301", "state": "Uttar Pradesh"}
    # already clean → nothing to do; a filled state is never replaced by a guess
    assert c(school_name="X School", city="Lucknow", state="Uttar Pradesh", pincode="226017") == {}
    assert c(school_name="X School", city="Lucknow", state="Delhi") == {}


def test_state_and_city_typed_in_the_wrong_box():
    assert c(school_name="X School", city="West Bengal") == {"city": "", "state": "West Bengal"}
    assert c(school_name="X School", state="Kolkata –") == {"city": "Kolkata", "state": "West Bengal"}


def test_city_from_name_tail_and_from_shared_pincode():
    assert c(school_name="Delhi Public School Bareilly")["city"] == "Bareilly"
    assert "city" not in c(school_name="Delhi Public School")           # leading 'Delhi' is a brand
    assert c(school_name="Some School", pincode="841226") == {"city": "Siwan", "state": "Bihar"}


def test_all_caps_name_is_title_cased_but_mixed_case_is_left():
    assert c(school_name="BHAVANS BHAGWANDAS PUROHIT VIDYA MANDIR")["school_name"] == "Bhavans Bhagwandas Purohit Vidya Mandir"
    assert c(school_name="CHIREC International School") == {}


def test_acronyms_and_multiline_addresses_survive():
    assert smart_title("BHAVAN'S NTPC VIDYA MANDIR, MOUDA") == "Bhavan's NTPC Vidya Mandir, Mouda"
    assert smart_title("VNTS GROUP OF SCHOOLS") == "VNTS Group of Schools"
    out = c(school_name="X School", address="11, Lord Sinha Road, \n Kolkata - 700 071 ,\n")
    assert out["address"] == "11, Lord Sinha Road\nKolkata - 700 071"
    assert out["pincode"] == "700071" and out["city"] == "Kolkata" and out["state"] == "West Bengal"
