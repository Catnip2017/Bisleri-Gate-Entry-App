"""Raw materials: placeholder document numbers skip the Gate-In/Gate-Out pairing check."""
import pytest

from app.routers.raw_materials import is_placeholder_doc_no


@pytest.mark.parametrize("value", ["NA", "na", " N/A ", "0", "-", "--", "nil", "", None])
def test_placeholders_are_recognised(value):
    assert is_placeholder_doc_no(value) is True


@pytest.mark.parametrize("value", ["4500012345", "INV-001", "NA123", "EMPTY-RM-0001"])
def test_real_documents_are_not_placeholders(value):
    assert is_placeholder_doc_no(value) is False
