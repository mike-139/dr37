"""DR-37 - Zeitstempel tragen immer eine Zeitzone."""
from datetime import datetime

import pytest

import hilfe  # noqa: F401  (setzt Pfade und Umgebung)


def test_zeitzonenlos_wird_abgewiesen():
    from utctime import UTCDateTime
    with pytest.raises(ValueError):
        UTCDateTime().process_bind_param(datetime(2026, 12, 7, 12, 0), None)


def test_mit_zeitzone_wird_utc():
    from utctime import UTCDateTime, utcnow
    wert = UTCDateTime().process_bind_param(utcnow(), None)
    assert wert.tzinfo is None


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
