import pytest

from querion.mind.private import by_name, by_values, redact


@pytest.mark.parametrize(("column", "table", "kind"), [
    ("email", "", "email"), ("customerEmail", "", "email"), ("Contact No", "", "phone"), ("mobile", "", "phone"), ("whatsapp_number", "", "phone"),
    ("aadhaar", "", "identity"), ("pan", "", "identity"), ("dob", "", "birth"), ("shipping_address", "", "address"), ("ip", "", "network"),
    ("password_hash", "", "secret"), ("api_key", "", "secret"), ("salary", "staff", "pay"), ("first_name", "", "name"), ("customer_name", "orders", "name"),
    ("name", "customers", "name"), ("name", "shop.users", "name"), ("card_last4", "", "bank"), ("latitude", "", "address"),
])
def test_names_that_are_personal(column, table, kind):
    assert by_name(column, table) == kind


@pytest.mark.parametrize(("column", "table"), [
    ("name", "products"), ("name", "cities"), ("name", "customer_segments"), ("product_name", "items"), ("campaign_name", "ads"), ("status", "users"),
    ("company", "accounts"), ("city", "customers"), ("placed_at", "orders"), ("panel", ""), ("package", ""), ("stage", ""), ("shipping", "orders"),
    ("average_price", ""), ("usage", ""), ("units", "stock"),
])
def test_names_that_are_not(column, table):
    assert by_name(column, table) == ""


def test_values_give_away_what_the_name_hides():
    assert by_values(["ok", "ok", "write to asha@example.com please", "ok"]) == "email"
    assert by_values(["+91 98765 43210", "98765-43211", "080 4123 4567"]) == "phone"
    assert by_values(["ABCDE1234F", "x"]) == "identity"
    assert by_values(["4111 1111 1111 1111"]) == "bank"
    assert by_values(["Asha Rao", "Vikram S. Mehta", "Meera Nair", "John O'Neil", "Anita Desai"]) == "name"
    assert by_values(["10.0.0.1", "192.168.1.20"]) == "network"


def test_ordinary_values_pass():
    assert by_values(["delivered", "cancelled", "Out For Delivery", "returned"] * 5) == ""
    assert by_values(["New Delhi", "Navi Mumbai", "New Delhi", "Navi Mumbai", "New Delhi"]) == ""
    assert by_values(["2026-12-01", "2026-12-02"]) == "" and by_values(["ORD-1001", "ORD-1002"]) == ""
    assert by_values([]) == "" and by_values([None, 5]) == ""


@pytest.mark.parametrize("secret", [
    "sk-ant-api03-abcdefghijklmnop1234", "xoxb-123456789012-abcdefABCDEF", "ghp_abcdefghijklmnopqrstuvwxyz0123456789", "AKIAIOSFODNN7EXAMPLE",
    "123456789:AAabcdefghijklmnopqrstuvwxyz0123456789",
])
def test_keys_are_covered(secret):
    out = redact(f"use {secret} for it")
    assert secret not in out and out.startswith("use [hidden]")


def test_passwords_are_covered_and_the_rest_stays():
    out = redact("connect to postgres://reader:p4ss!word@db.example.com/shop")
    assert "p4ss" not in out and "reader" in out and "db.example.com/shop" in out
    assert redact("the password is hunter22, ok") == "the password is [hidden], ok"
    plain = "How many token refunds were there? Password resets by week"
    assert redact(plain) == plain
