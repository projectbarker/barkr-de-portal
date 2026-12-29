"""Bounded reads of saved SOT evidence, including escaped/nested skipped values."""
import io
import json

import pytest

from sot_checker.streaming import iter_report_arrays


@pytest.mark.parametrize('chunk_size', [1, 2, 7, 65536])
def test_report_arrays_preserve_rows_and_skip_large_unrelated_values(chunk_size):
    rows = [{'recordId': 'one', 'checkedFields': ['title', 'asset_price[0].amount'],
             'text': 'Unicode \u2603 and escaped "quoted" braces {} [] \\'}, {'recordId': 'two'}]
    payload = {'status': 'PASS', 'original_issues': [{'affected_ids': ['ignored'] * 5000}],
               'review_records': rows, 'extra': {'nested': ['x' * 70000]}, 'issues': [], 'count': 2}

    class BoundedReader(io.StringIO):
        def read(self, size=-1):
            assert 0 < size <= chunk_size
            return super().read(size)

    seen = set()
    result = list(iter_report_arrays(BoundedReader(json.dumps(payload)), {'review_records', 'issues'},
                                     chunk_size=chunk_size, seen=seen))
    assert result == [('review_records', row) for row in rows]
    assert seen == {'review_records', 'issues'}


@pytest.mark.parametrize('payload', [
    '[]', '{"review_records": "wrong"}', '{"review_records": [}',
    '{"review_records": []', '{"review_records": [], "review_records": []}',
    '{"review_records": []} trailing', '{"review_records": [],}',
])
def test_invalid_saved_array_documents_are_rejected(payload):
    with pytest.raises(ValueError):
        list(iter_report_arrays(io.StringIO(payload), {'review_records'}, chunk_size=2))
