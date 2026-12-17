"""Pages say how old the Azure figures are, and say so when Azure refused."""
from datetime import datetime, timezone

from services import coverage, response_cache


def test_coverage_reports_the_oldest_saved_answer_and_stale():
    coverage.track_served()
    assert coverage.build_coverage(['s1'], [])['stale'] is False
    coverage.note_served(1_800_000_000.0)
    coverage.note_served(1_799_999_000.0, stale=True)
    out = coverage.build_coverage(['s1'], [])
    assert out['fetched_at'] == datetime.fromtimestamp(1_799_999_000.0, timezone.utc).isoformat()
    assert out['stale'] is True
    assert not response_cache.cacheable({'coverage': out})


def test_without_tracking_nothing_breaks():
    coverage.SERVED.set(None)
    coverage.note_served(1.0, stale=True)
    assert coverage.build_coverage([], [])['stale'] is False
