"""Only bundled fictional transfers can enter the hosted demo."""

import pytest

from api.app.hosted import DEMOS, parse_demo
from api.shared.errors import IngestionError


@pytest.mark.parametrize("filename,count", [
    ("merchant.csv", 7), ("transfers.csv", 8), ("merchant-payout.csv", 8),
])
def test_demo_fixtures(filename, count):
    data = DEMOS[filename].replace(b"\n", b"\r\n")
    result = parse_demo(data, filename=filename, max_bytes=4096)
    assert result.counts.valid_rows == count


def test_reject_custom_file_or_content():
    for filename, data in [
        ("private.csv", DEMOS["transfers.csv"]),
        ("transfers.csv", DEMOS["transfers.csv"].replace(b"600000", b"600001")),
        ("transfers.csv", b""),
    ]:
        with pytest.raises(IngestionError, match="synthetic"):
            parse_demo(data, filename=filename, max_bytes=4096)
