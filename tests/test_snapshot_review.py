"""Synthetic structure/privacy checks; no private snapshots or services opened."""
from __future__ import annotations

import copy
import hashlib
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from core import DataError, Dataset
from period_data import PeriodDataset
from snapshot_review import review_snapshot
from test_period_data import METADATA, line, payload


def capture(lines=None):
    if lines is None:
        lines = [line('1.5-1.11', '豆荚', spend='10', revenue='0'),
                 line('1.5-1.11', 'AD', spend='20', revenue=''),
                 line('1.5-1.11', '抖快', spend='30', revenue=''),
                 line('1.12-1.18', '豆荚', spend='40', revenue='80'),
                 line('01/12—01/18', '豆荚', spend='50', revenue='100'),
                 line('1.12-1.18', 'AD', spend='60', revenue=''),
                 line('1.12-1.18', '汇总', spend='999', revenue='999'),
                 line('1.19-1.25', '未知敏感工具777.77', spend='70', revenue='140')]
    raw = payload(lines)
    data = PeriodDataset.from_tsv(raw, '独立合成核验.tsv', **METADATA, only_period='1.5-1.11')
    return raw, data


def cell(result, start, tool):
    period = next(item for item in result['matrix'] if item['period']['start'] == start)
    return next(item for item in period['tools'] if item['tool'] == tool)


class SnapshotStructureReviewTests(unittest.TestCase):
    def test_all_capture_periods_reviewed_but_active_period_unchanged(self):
        raw, data = capture()
        before = copy.deepcopy(data.summary())
        result = review_snapshot(raw, data)
        self.assertEqual(result['counts']['capturedRows'], 9)
        self.assertEqual(result['counts']['dataRows'], 8)
        self.assertEqual(result['counts']['validPeriods'], 3)
        self.assertEqual(result['counts']['toolDetailRows'], 5)
        self.assertEqual(result['counts']['summaryRows'], 2)
        self.assertEqual(result['counts']['unrecognizedRows'], 1)
        self.assertEqual(result['counts']['includedRows'], 2)
        self.assertEqual(result['counts']['notVerifiedDetailRows'], 3)
        self.assertEqual(result['activeSourceRows'], [2, 3])
        self.assertEqual(result['scopeSourceRows'], [2, 3])
        self.assertTrue(result['currentCalculationUnchanged'])
        self.assertFalse(result['capabilities']['activateHistory'])
        self.assertFalse(result['capabilities']['trend'])
        self.assertFalse(result['capabilities']['creativeBreakdown'])
        self.assertEqual(data.summary(), before)
        self.assertEqual(len(data.summary()['periodSeries']), 1)

    def test_filtered_scope_does_not_reclassify_active_rows_as_unverified(self):
        raw, data = capture()
        view = data.filtered({'channel': 'AD'})
        result = review_snapshot(raw, data, scope_rows=view.rows, scope=view.scope)
        self.assertEqual(result['activeSourceRows'], [2, 3])
        self.assertEqual(result['scopeSourceRows'], [3])
        self.assertEqual(result['counts']['includedRows'], 2)
        self.assertEqual(result['counts']['scopeRows'], 1)
        unchanged = cell(result, '2026-01-05', '豆荚')
        self.assertEqual(unchanged['includedRows'], [2])
        self.assertEqual(unchanged['scopeRows'], [])
        row = next(row for row in result['rows'] if row['sourceRow'] == 2)
        self.assertTrue(row['includedInCalculation'])
        self.assertFalse(row['inCurrentScope'])
        self.assertEqual(row['verificationStatus'], 'included')
        self.assertEqual(cell(result, '2026-01-12', 'AD')['includedRows'], [])

    def test_empty_scope_is_distinct_from_default_root_scope(self):
        raw, data = capture()
        view = data.filtered({'start': '2030-01-01'})
        result = review_snapshot(raw, data, scope_rows=[], scope=view.scope)
        self.assertEqual(result['scopeSourceRows'], [])
        self.assertEqual(result['counts']['scopeRows'], 0)
        self.assertEqual(result['activeSourceRows'], [2, 3])
        self.assertTrue(all(not row['inCurrentScope'] for row in result['rows']))
        self.assertEqual(review_snapshot(raw, data)['scopeSourceRows'], [2, 3])

    def test_source_row_integer_scope_is_supported_and_must_match_filter(self):
        raw, data = capture()
        result = review_snapshot(raw, data, scope_rows=[3], scope={'channel': 'AD'})
        self.assertEqual(result['scopeSourceRows'], [3])
        for rows, scope in [([2], {'channel': 'AD'}), ([3], {'channel': '豆荚'}), (None, {'channel': 'AD'})]:
            with self.subTest(rows=rows, scope=scope), self.assertRaises(DataError):
                review_snapshot(raw, data, scope_rows=rows, scope=scope)

    def test_scope_cannot_promote_history_or_create_duplicate_or_fake_ids(self):
        raw, data = capture()
        for rows in [[5], [2, 2], [True], ['2'], [1], [dict(source_row=None)], 'invalid']:
            with self.subTest(rows=rows), self.assertRaises(DataError):
                review_snapshot(raw, data, scope_rows=rows)
        with self.assertRaises(DataError):
            review_snapshot(raw, data, scope_rows=[3], scope={'activateHistory': True})

    def test_duplicate_candidates_use_canonical_period_and_flag_whole_group(self):
        raw, data = capture()
        result = review_snapshot(raw, data)
        self.assertEqual(result['counts']['duplicateGroups'], 1)
        group = result['duplicateCandidates'][0]
        self.assertEqual(group['period']['start'], '2026-01-12')
        self.assertEqual(group['tool'], '豆荚')
        self.assertEqual(group['sourceRows'], [5, 6])
        self.assertEqual(group['includedRows'], [])
        self.assertEqual(group['scopeRows'], [])
        duplicate_rows = [row for row in result['rows'] if row['sourceRow'] in [5, 6]]
        self.assertTrue(all(row['duplicateCandidate'] for row in duplicate_rows))
        self.assertTrue(all(row['period']['start'] == '2026-01-12' for row in duplicate_rows))
        self.assertTrue(cell(result, '2026-01-12', '豆荚')['duplicateCandidate'])
        issue = next(issue for issue in result['issues'] if issue['type'] == 'duplicate_period_tool_candidate')
        self.assertEqual(issue['sourceRows'], [5, 6])
        self.assertIn('不自动去重', issue['message'])

    def test_source_absence_is_not_declared_missing_zero_or_not_spent(self):
        raw, data = capture()
        result = review_snapshot(raw, data)
        absent = cell(result, '2026-01-12', '粉条')
        self.assertEqual(absent['status'], 'not_present')
        self.assertEqual(absent['sourceRows'], [])
        self.assertEqual(absent['includedRows'], [])
        self.assertEqual(absent['metricCoverage']['spend']['totalRows'], 0)
        self.assertEqual(absent['metricCoverage']['spend']['missing'], 0)
        self.assertEqual(absent['metricCoverage']['spend']['zeroDisplayed'], 0)
        self.assertTrue(any('不能推断漏报' in text for text in result['limitations']))

    def test_summary_rows_are_separate_from_tool_detail_without_totals(self):
        raw, data = capture()
        result = review_snapshot(raw, data)
        summaries = [row for row in result['rows'] if row['rowKind'] == 'summary']
        self.assertEqual({row['sourceRow'] for row in summaries}, {4, 8})
        self.assertEqual({row['summaryLabel'] for row in summaries}, {'抖快', '汇总'})
        self.assertTrue(all(row['verificationStatus'] == 'excluded_summary' for row in summaries))
        self.assertTrue(all(row['tool'] is None and not row['includedInCalculation'] for row in summaries))
        self.assertEqual(result['matrix'][0]['summaryRows'], [4])
        self.assertNotIn('totals', result)

    def test_display_zero_missing_and_known_nonzero_are_separate(self):
        raw, data = capture()
        result = review_snapshot(raw, data)
        self.assertEqual(next(row for row in result['rows'] if row['sourceRow'] == 2)['metricCells']['revenue'], 'zero_displayed')
        self.assertEqual(next(row for row in result['rows'] if row['sourceRow'] == 3)['metricCells']['revenue'], 'missing')
        self.assertEqual(next(row for row in result['rows'] if row['sourceRow'] == 5)['metricCells']['revenue'], 'present')
        coverage = cell(result, '2026-01-05', '豆荚')['metricCoverage']['revenue']
        self.assertEqual(coverage, {'present': 0, 'zeroDisplayed': 1, 'knownRows': 1, 'missing': 0,
                                    'invalidFormat': 0, 'totalRows': 1})
        for period in result['matrix']:
            for tool in period['tools']:
                for counts in tool['metricCoverage'].values():
                    self.assertEqual(counts['present'] + counts['zeroDisplayed'] + counts['missing'] + counts['invalidFormat'], counts['totalRows'])

    def test_invalid_period_tool_and_metric_are_reported_without_raw_echo(self):
        sensitive = 'DO_NOT_ECHO_SECRET_777.77'
        invalid_metric = line('1.12-1.18', 'AD', spend=sensitive)
        invalid_metric[15] = '10'  # A source percentage without its unit is ambiguous.
        raw, data = capture([line(), invalid_metric,
                             line('BAD_PERIOD_' + sensitive, '豆荚'),
                             line('1.19-1.25', 'UNKNOWN_' + sensitive)])
        result = review_snapshot(raw, data)
        encoded = json.dumps(result, ensure_ascii=False, allow_nan=False)
        self.assertNotIn(sensitive, encoded)
        self.assertNotIn('BAD_PERIOD_', encoded)
        self.assertNotIn('UNKNOWN_', encoded)
        issue_types = {issue['type'] for issue in result['issues']}
        self.assertTrue({'invalid_metric_format', 'invalid_period', 'unrecognized_tool'} <= issue_types)
        self.assertEqual(cell(result, '2026-01-12', 'AD')['metricCoverage']['spend']['invalidFormat'], 1)
        invalid_period = next(row for row in result['rows'] if row['sourceRow'] == 4)
        self.assertIsNone(invalid_period['period'])
        self.assertFalse(invalid_period['formatValid'])
        unknown = next(row for row in result['rows'] if row['sourceRow'] == 5)
        self.assertIsNone(unknown['tool'])
        self.assertEqual(unknown['rowKind'], 'unrecognized')

    def test_malformed_row_columns_preserve_row_identity_without_partial_value_parsing(self):
        # The current importer rejects malformed rows anywhere in the capture.
        # Supply a synthetic root context pointing to the changed raw version
        # to exercise review's defensive parser, not a claimed successful import.
        _, data = capture([line(), line('1.12-1.18', 'AD')])
        raw = payload([line(), line('1.12-1.18', 'AD')[:-1]])
        data.provenance['rawFileSha256'] = hashlib.sha256(raw).hexdigest()
        result = review_snapshot(raw, data)
        malformed = next(row for row in result['rows'] if row['sourceRow'] == 3)
        self.assertFalse(malformed['formatValid'])
        self.assertEqual(set(malformed['metricCells'].values()), {'invalid_format'})
        self.assertEqual(cell(result, '2026-01-12', 'AD')['formatIssueRows'], [3])
        self.assertEqual(result['counts']['formatIssueRows'], 1)
        self.assertTrue(any(issue['type'] == 'column_count' for issue in result['issues']))

    def test_blank_rows_are_counted_without_fill_down_or_fabricated_metrics(self):
        raw, data = capture([line(), [' '], line('1.12-1.18', 'AD')])
        result = review_snapshot(raw, data)
        self.assertEqual(result['counts']['capturedRows'], 4)
        self.assertEqual(result['counts']['dataRows'], 3)
        self.assertEqual(result['counts']['blankRows'], 1)
        blank = next(row for row in result['rows'] if row['sourceRow'] == 3)
        self.assertEqual(blank['rowKind'], 'blank')
        self.assertEqual(blank['metricCells'], {})
        self.assertIsNone(blank['period'])
        self.assertEqual([row['sourceRow'] for row in result['rows']], [2, 3, 4])

    def test_capture_bounds_are_structure_only_and_never_create_trends(self):
        raw, data = capture()
        result = review_snapshot(raw, data)
        self.assertEqual(result['capturedPeriodBounds'], {'start': '2026-01-05', 'end': '2026-01-25'})
        self.assertNotIn('daily', result)
        self.assertNotIn('periodSeries', result)
        self.assertFalse(result['capabilities']['trend'])
        self.assertEqual(data.summary()['dateRange'], ['2026-01-05', '2026-01-11'])

    def test_cross_year_period_retains_explicit_year_and_native_week(self):
        raw, data = capture([line(), line('12.28-1.3', 'AD')])
        result = review_snapshot(raw, data)
        self.assertEqual(result['matrix'][1]['period'],
                         {'start': '2026-12-28', 'end': '2027-01-03', 'label': '2026-12-28 – 2027-01-03'})
        self.assertFalse(result['capabilities']['activateHistory'])


class SnapshotContextAndPrivacyTests(unittest.TestCase):
    def test_in_memory_numeric_values_are_not_in_review_response(self):
        raw, data = capture([line(spend='128.37', impressions='654321', revenue='256.74', cpm='1.234', search_roi='2.123'),
                             line('1.12-1.18', 'AD', spend='739.21', impressions='123456', revenue='1478.42')])
        result = review_snapshot(raw, data)
        encoded = json.dumps(result, ensure_ascii=False, allow_nan=False)
        for value in ['128.37', '654321', '256.74', '1.234', '2.123', '739.21', '123456', '1478.42']:
            self.assertNotIn(value, encoded)
        self.assertNotIn('raw', result)
        self.assertNotIn('value', encoded)
        self.assertEqual(result['rawSha256'], hashlib.sha256(raw).hexdigest())

    def test_hash_mismatch_and_wrong_source_are_rejected(self):
        raw, data = capture()
        with self.assertRaisesRegex(DataError, '版本'):
            review_snapshot(raw + b'\n', data)
        with self.assertRaisesRegex(DataError, '飞书'):
            review_snapshot(raw, Dataset())

    def test_filtered_data_cannot_replace_root_context(self):
        raw, data = capture()
        with self.assertRaisesRegex(DataError, '完整已加载根数据'):
            review_snapshot(raw, data.filtered({'channel': 'AD'}))

    def test_active_row_tool_or_period_mismatch_is_rejected(self):
        raw, data = capture()
        for change in [dict(channel='合约'), dict(period_start='2026-01-06'), dict(source_row=100)]:
            changed = copy.deepcopy(data)
            changed.rows[0].update(change)
            if 'source_row' in change:
                changed.provenance['sourceRows'][0] = change['source_row']
            with self.subTest(change=change), self.assertRaises(DataError):
                review_snapshot(raw, changed)

    def test_invalid_year_context_is_not_inferred_from_dates(self):
        raw, data = capture()
        for year in [None, True, '2026', 1899, 2101]:
            changed = copy.deepcopy(data)
            changed._year = year
            with self.subTest(year=year), self.assertRaisesRegex(DataError, '年份'):
                review_snapshot(raw, changed)

    def test_invalid_bytes_empty_or_oversize_are_controlled_errors(self):
        raw, data = capture()
        for invalid in [None, '', b'', b'x' * (15 * 1024 * 1024 + 1)]:
            with self.subTest(kind=type(invalid)), self.assertRaises(DataError):
                review_snapshot(invalid, data)

    def test_invalid_encoding_or_header_are_rejected_even_with_matching_hash(self):
        raw, data = capture()
        for invalid in [b'\xff\xfe', raw.replace('月份'.encode(), '不明'.encode(), 1), b'"unfinished\trow']:
            changed = copy.deepcopy(data)
            changed.provenance['rawFileSha256'] = hashlib.sha256(invalid).hexdigest()
            with self.subTest(raw_kind=len(invalid)), self.assertRaises(DataError):
                review_snapshot(invalid, changed)

    def test_function_is_read_only_deterministic_and_json_serializable(self):
        raw, data = capture()
        source_before = copy.deepcopy(data.__dict__)
        scope = {'channel': 'AD'}
        filtered_rows = data.filtered(scope).rows
        scope_before, rows_before = copy.deepcopy(scope), copy.deepcopy(filtered_rows)
        first = review_snapshot(raw, data, scope_rows=filtered_rows, scope=scope)
        second = review_snapshot(raw, data, scope_rows=filtered_rows, scope=scope)
        self.assertEqual(first, second)
        json.dumps(first, ensure_ascii=False, allow_nan=False)
        self.assertEqual(data.__dict__, source_before)
        self.assertEqual(scope, scope_before)
        self.assertEqual(filtered_rows, rows_before)


if __name__ == '__main__':
    unittest.main()
