import datetime as dt
from decimal import Decimal

import pytest

from renderbench.pricing import PricingError, bundled_table_ids, load_bundled, parse_table


def test_bundled_modal_table_loads_with_date_and_source():
    table = load_bundled(provider="modal")
    assert table.id in bundled_table_ids()
    assert table.source.startswith("https://modal.com/")
    assert table.retrieved == dt.date(2027, 1, 1)
    assert table.currency == "USD"


def test_l40s_rate_matches_hourly_price():
    table = load_bundled("modal-2027-01-01")
    assert table.gpu_rate("L40S") == Decimal("0.000553")
    assert (table.gpu_rate("L40S") * 3600).quantize(Decimal("0.01")) == Decimal("1.99")


def test_per_second_applies_minimums_exactly():
    table = load_bundled("modal-2027-01-01")
    rate = table.per_second("L4", cpu_cores=Decimal("0"), memory_gib=Decimal("0"))
    expected = (
        Decimal("0.000206")
        + Decimal("0.125") * Decimal("0.0000131")
        + (Decimal(128) / Decimal(1024)) * Decimal("0.00000222")
    )
    assert rate == expected


def test_unknown_gpu_is_an_error():
    with pytest.raises(PricingError):
        load_bundled().gpu_rate("GTX-1080")


def test_staleness():
    table = load_bundled("modal-2027-01-01")
    assert not table.is_stale(dt.date(2027, 2, 1))
    assert table.is_stale(dt.date(2027, 3, 15))


def _minimal(**over):
    data = {
        "id": "x-2027-01-01",
        "provider": "x",
        "currency": "USD",
        "retrieved": dt.date(2027, 1, 1),
        "source": "https://example.org/pricing",
        "gpu": {"L4": "0.0002"},
        "cpu": {"per_core_second": "0.00001"},
        "memory": {"per_gib_second": "0.000002"},
    }
    data.update(over)
    return data


@pytest.mark.parametrize("missing", ["retrieved", "source", "gpu", "currency"])
def test_table_requires_provenance(missing):
    data = _minimal()
    del data[missing]
    with pytest.raises(PricingError):
        parse_table(data)


@pytest.mark.parametrize(
    "over",
    [
        {"source": "http://example.org"},
        {"retrieved": "2027-01-01"},
        {"gpu": {"L4": 0.0002}},
        {"gpu": {"L4": "-1"}},
        {"gpu": {}},
        {"gpu": {"L4": "NaN"}},
    ],
)
def test_table_rejects_bad_values(over):
    with pytest.raises(PricingError):
        parse_table(_minimal(**over))
