"""Timestamp format shared by persisted Run events, deadlines and receipts."""

from datetime import datetime, timedelta, timezone
import unittest

from devflow.application.common.time import utc_timestamp


class RunTimestampTests(unittest.TestCase):
    def test_normalizes_offset_across_date_boundary_and_preserves_precision(self):
        value = datetime(2026, 1, 1, 1, 2, 3, 45, tzinfo=timezone(timedelta(hours=8)))
        self.assertEqual(utc_timestamp(value), "2025-12-31T17:02:03.000045Z")
        self.assertEqual(utc_timestamp(value.replace(microsecond=0)), "2025-12-31T17:02:03.000000Z")

    def test_naive_clock_is_rejected(self):
        with self.assertRaises(ValueError):
            utc_timestamp(datetime(2026, 1, 1))
