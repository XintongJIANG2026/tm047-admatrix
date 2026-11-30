"""Material preview/import on an owned synthetic service, never port 8765."""
from __future__ import annotations

import json
import unittest
import uuid
from urllib.request import Request, urlopen

import http_source_audit_smoke as runner
from test_material_batches import record, csv_payload


class MaterialHttpSmoke(unittest.TestCase):
    setUpClass = classmethod(runner.SourceAuditHttpSmoke.setUpClass.__func__)
    tearDownClass = classmethod(runner.SourceAuditHttpSmoke.tearDownClass.__func__)
    stop_server = classmethod(runner.SourceAuditHttpSmoke.stop_server.__func__)
    request = classmethod(runner.SourceAuditHttpSmoke.request.__func__)
    private_files = runner.SourceAuditHttpSmoke.private_files

    def setUp(self):
        main = '日期,渠道,商品,消耗,归因成交金额\n2026-10-01,合成工具,合成商品,12.03,3\n'.encode()
        code, self.summary, _ = self.request('/api/import', raw=main,
            headers={'X-Filename': f'synthetic-main-{uuid.uuid4().hex}.csv'})
        self.assertEqual(code, 200, self.summary)
        self.status = self.request('/api/material-batches')[1]
        self.assertFalse(self.status['available'])
        self.raw = csv_payload([record()])
        self.files = self.private_files()

    def upload(self, endpoint, raw=None, preview=None, **headers):
        metadata = {'X-Filename': 'synthetic-materials.csv',
                    'X-Dataset-Id': self.summary['datasetId'],
                    'X-Main-Context': self.status['contextId']}
        if preview:
            metadata.update({'X-Preview-Id': preview['attachmentId'],
                             'X-Preview-Token': preview['previewToken'],
                             'X-Replaces-Attachment': preview['replaceAttachmentId'] or ''})
        metadata.update(headers)
        return self.request('/api/material-batches/' + endpoint,
                            raw=self.raw if raw is None else raw, headers=metadata)

    def preview(self, raw=None):
        code, value, _ = self.upload('preview', raw=raw)
        self.assertEqual(code, 200, value)
        return value

    def commit(self, preview=None, raw=None):
        preview = self.preview(raw) if preview is None else preview
        code, value, _ = self.upload('import', raw=raw, preview=preview)
        self.assertEqual(code, 200, value)
        return value

    def unchanged_main(self):
        self.assertEqual(self.request('/api/summary')[1], self.summary)
        self.assertEqual(self.private_files(), self.files)

    def test_empty_and_header_only_template(self):
        self.assertEqual(self.status['rows'], [])
        self.assertIsNone(self.status['totals']['knownCostSubtotal'])
        with urlopen(self.base + '/api/material-batches/template.csv', timeout=5) as response:
            data = response.read().decode('utf-8-sig')
            self.assertEqual(len(data.splitlines()), 1)
            self.assertIn('素材ID', data)
            self.assertIn('币种', data)
        self.unchanged_main()

    def test_preview_does_not_activate_or_write(self):
        value = self.preview()
        self.assertTrue(value['canCommit'])
        self.assertTrue(value['previewToken'])
        self.assertEqual(value['rows'][0]['fileRow'], 2)
        self.assertFalse(self.request('/api/material-batches')[1]['available'])
        self.unchanged_main()

    def test_commit_and_browser_refresh_are_separate_from_main(self):
        value = self.commit()
        self.assertTrue(value['available'])
        self.assertEqual(value['totals']['knownCostSubtotal'], 12.03)
        self.assertEqual(self.request('/api/material-batches')[1], value)
        self.assertEqual(value['storage'], 'process_memory')
        self.unchanged_main()

    def test_retry_is_idempotent(self):
        preview = self.preview()
        first = self.commit(preview)
        second = self.commit(preview)
        self.assertEqual(first, second)
        self.assertEqual(second['counts']['totalRows'], 1)

    def test_computed_file_id_without_server_preview_ticket_is_rejected(self):
        import material_batches
        local_id = material_batches.parse_attachment(self.raw, 'synthetic-materials.csv',
                                                     self.summary['datasetId']).attachment_id
        code, _, _ = self.upload('import', **{'X-Preview-Id': local_id})
        self.assertEqual(code, 400)
        self.assertFalse(self.request('/api/material-batches')[1]['available'])
        self.unchanged_main()

    def test_changed_file_cannot_use_previous_preview(self):
        preview = self.preview()
        changed = csv_payload([record(**{'基础消耗': '18.00'})])
        self.assertEqual(self.upload('import', raw=changed, preview=preview)[0], 400)
        self.assertFalse(self.request('/api/material-batches')[1]['available'])

    def test_ticket_is_bound_to_file_not_only_root_context(self):
        first = self.preview()
        raw = csv_payload([record(**{'批次ID': 'b-2'})])
        second = self.preview(raw)
        self.assertEqual(self.upload('import', raw=raw, preview=second,
                         **{'X-Preview-Token': first['previewToken']})[0], 400)

    def test_competing_replacements_do_not_overwrite_each_other(self):
        initial = self.commit()
        one = csv_payload([record(**{'基础消耗': '20'})])
        two = csv_payload([record(**{'基础消耗': '30'})])
        a, b = self.preview(one), self.preview(two)
        self.assertEqual(a['replaceAttachmentId'], initial['attachmentId'])
        winner = self.commit(a, one)
        self.assertEqual(self.upload('import', raw=two, preview=b)[0], 400)
        self.assertEqual(self.request('/api/material-batches')[1]['attachmentId'], winner['attachmentId'])
        self.unchanged_main()

    def test_older_successful_retry_cannot_replace_newer_import(self):
        old_preview = self.preview()
        self.commit(old_preview)
        other = csv_payload([record(**{'基础消耗': '20'})])
        newer = self.commit(raw=other)
        self.assertEqual(self.upload('import', preview=old_preview)[0], 400)
        self.assertEqual(self.request('/api/material-batches')[1]['attachmentId'], newer['attachmentId'])

    def test_failed_preview_keeps_previous_attachment(self):
        current = self.commit()
        self.assertEqual(self.upload('preview', raw=b'invalid\nwrong\n')[0], 400)
        self.assertEqual(self.request('/api/material-batches')[1], current)
        self.unchanged_main()

    def test_unknown_cost_and_zero_are_not_conflated(self):
        rows = [record(**{'费用关系': '待核对'}),
                record(**{'素材ID': 'zero', '基础消耗': '0', '追投消耗': '0'})]
        result = self.commit(raw=csv_payload(rows))
        self.assertIsNone(result['rows'][0]['totalCost'])
        self.assertEqual(result['rows'][1]['totalCost'], 0)
        self.assertEqual(result['totals']['knownCostSubtotal'], 0)
        self.assertEqual(result['totals']['eligibleRows'], 1)

    def test_duplicate_candidates_survive_import_without_counting_costs(self):
        result = self.commit(raw=csv_payload([record(), record(**{'来源行': '54'})]))
        self.assertEqual(result['counts']['conflictRows'], 2)
        self.assertEqual(result['totals']['eligibleRows'], 0)
        self.assertIsNone(result['totals']['knownCostSubtotal'])

    def test_filtered_period_is_not_prorated(self):
        self.commit()
        code, result, _ = self.request('/api/material-batches?start=2026-10-03&end=2026-10-07')
        self.assertEqual(code, 200, result)
        self.assertEqual(result['rows'], [])
        self.assertIsNone(result['totals']['knownCostSubtotal'])

    def test_invalid_or_duplicate_filters_are_rejected(self):
        for query in ('unknown=x', 'channel=a&channel=b', 'start=bad', 'end=2026-01-01&start=2026-02-01'):
            with self.subTest(query=query):
                self.assertEqual(self.request('/api/material-batches?' + query)[0], 400)

    def test_root_source_change_is_detected_even_when_row_hash_stays_same(self):
        preview = self.preview()
        self.commit(preview)
        main = '日期,渠道,商品,消耗,归因成交金额\n2026-10-01,合成工具,合成商品,12.03,3\n'.encode()
        _, new, _ = self.request('/api/import', raw=main, headers={'X-Filename': 'other-source.csv'})
        self.assertEqual(new['datasetId'], self.summary['datasetId'])
        self.assertFalse(self.request('/api/material-batches')[1]['available'])
        self.assertEqual(self.upload('import', preview=preview)[0], 400)

    def test_wrong_root_id_or_context_cannot_preview(self):
        for header in ('X-Dataset-Id', 'X-Main-Context'):
            self.assertEqual(self.upload('preview', **{header: 'wrong'})[0], 400)

    def test_post_query_does_not_hide_unreviewed_rows(self):
        self.assertEqual(self.upload('preview?channel=synthetic')[0], 400)

    def test_header_only_import_cannot_clear_an_attachment(self):
        current = self.commit()
        from material_batches import template_csv
        self.assertEqual(self.upload('preview', raw=template_csv())[0], 400)
        self.assertEqual(self.request('/api/material-batches')[1], current)

    def test_snapshot_bytes_are_not_touched_by_attachment(self):
        from test_snapshot_review import capture
        from test_period_data import METADATA
        raw, _ = capture()
        code, self.summary, _ = self.request('/api/feishu-snapshot',
            dict(tsv=raw.decode('utf-8-sig'), filename=f'synthetic-{uuid.uuid4().hex}.tsv',
                 only_period='1.5-1.11', **METADATA))
        self.assertEqual(code, 200, self.summary)
        self.status = self.request('/api/material-batches')[1]
        self.files = self.private_files()
        self.commit()
        self.unchanged_main()


if __name__ == '__main__':
    unittest.main(verbosity=2)
