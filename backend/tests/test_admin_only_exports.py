"""Bulk CRM exports are admin-only; working documents are not touched."""
import os

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "smartshape_test")

from main import export_needs_admin


def test_bulk_exports_are_locked():
    for p in ("/api/export/contacts", "/api/export/schools", "/api/export/quotations", "/api/export/users",
              "/api/export/field-visits", "/api/forms/form_1/export.csv", "/api/forms/form_1/export.xlsx",
              "/api/master-import/export", "/api/master-import/export.xlsx"):
        assert export_needs_admin(p), p


def test_working_documents_stay_open():
    for p in ("/api/orders/ord_1/export", "/api/mail-runs/r1/export.csv", "/api/export/inventory",
              "/api/export/attendance", "/api/export/expenses", "/api/quotations/q1/pdf", "/api/schools"):
        assert not export_needs_admin(p), p
