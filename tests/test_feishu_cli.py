"""No company credentials/network: exercise the CLI's isolation boundaries."""
from __future__ import annotations

import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from urllib.parse import parse_qs, unquote, urlparse
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'server'))
spec = importlib.util.spec_from_file_location('admatrix_feishu_cli', ROOT / 'scripts' / 'feishu_readonly.py')
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)


class NoEnvironmentAccess(dict):
    def get(self, *args, **kwargs):
        raise AssertionError('Planning must not read environment variables')


class FakeClient:
    instances = []
    failure = None
    after_read = None

    def __init__(self, token, *, limits):
        self.token = token
        self.calls = []
        self.stats = {'requests': 2, 'responseBytes': 123, 'retries': 0}
        type(self).instances.append(self)

    def _result(self):
        if type(self).failure:
            raise type(self).failure
        if type(self).after_read:
            type(self).after_read()
        return {'status': 'staged',
                'source': {'kind': 'spreadsheet', 'spreadsheetToken': 'synthetic_private_resource'},
                'read': {'complete': True, 'consistencyVerified': True,
                         'rawCalculatedValues': [[197.37, None, 0]],
                         'formattedValues': [['197.4', '', '0']],
                         'physicalRows': [7], 'physicalColumns': [3, 4, 5],
                         'warningCodes': [], 'renderSemanticsVerified': False,
                         'dateSemanticsVerified': False}, 'activation': False}

    def stage_read(self, token, sheet_id, a1_range, **kwargs):
        self.calls.append(('stage', token, sheet_id, a1_range, kwargs))
        return self._result()

    def discover_document(self, document_id):
        self.calls.append(('discover', document_id))
        result = self._result()
        result['kind'] = 'document_discovery'
        result['blocks'] = {'complete': True, 'items': [], 'pages': 1}
        result['consistencyVerified'] = True
        result['candidates'] = [{'blockId': 'synthetic_private_block'},
                                {'blockId': 'another_private_block'}]
        return result


class FeishuCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='admatrix-feishu-cli-test-')
        self.directory = Path(self.tmp.name).resolve()
        self.state = self.directory / 'private'
        self.state.mkdir(mode=0o700)
        self.active = self.state / 'active_snapshot.json'
        self.previous = self.state / 'previous_snapshot.json'
        self.original = b'{"synthetic":"already active"}'
        self.active.write_bytes(self.original)
        self.previous.write_bytes(b'synthetic previous bytes')
        FakeClient.instances = []
        FakeClient.failure = None
        FakeClient.after_read = None

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, args, *, environ=None, **kwargs):
        output = io.StringIO()
        result = cli.main(args, environ=environ if environ is not None else {
            cli.TOKEN_ENV: 'synthetic_token_for_tests_only'}, client_factory=FakeClient,
            state_dir=self.state, output=output, **kwargs)
        return result, json.loads(output.getvalue()), output.getvalue()

    def stage_args(self, *extra):
        return ['stage', '--token-kind', 'tenant', '--spreadsheet-token', 'synthetic_sheet_token',
                '--sheet-id', 'synthetic_tab', '--range', 'C7:E7', *extra]

    def assert_untouched(self):
        self.assertEqual(self.active.read_bytes(), self.original)
        self.assertEqual(self.previous.read_bytes(), b'synthetic previous bytes')

    def test_no_arguments_are_offline_and_do_not_read_files_or_environment(self):
        with patch.object(cli, '_snapshot_fingerprint', side_effect=AssertionError('No file access')):
            code, receipt, _ = self.run_cli([], environ=NoEnvironmentAccess())
        self.assertEqual(code, 0)
        self.assertFalse(receipt['networkRequested'])
        self.assertFalse(receipt['credentialsRead'])
        self.assertFalse(receipt['privateFilesRead'])
        self.assertFalse(receipt['privateFilesWritten'])
        self.assertFalse(receipt['configurationComplete'])
        self.assertEqual(FakeClient.instances, [])
        self.assertFalse((self.state / 'feishu_staging').exists())
        self.assert_untouched()

    def test_plan_validates_without_revealing_resource_ids(self):
        args = ['plan', '--spreadsheet-token', 'private_synthetic_token', '--sheet-id', 'private_tab',
                '--range', 'C7:E7']
        code, receipt, text = self.run_cli(args, environ=NoEnvironmentAccess())
        self.assertEqual(code, 0)
        self.assertTrue(receipt['configurationComplete'])
        self.assertNotIn('private_synthetic_token', text)
        self.assertNotIn('private_tab', text)
        self.assertEqual(FakeClient.instances, [])

    def test_missing_token_fails_before_snapshot_access_or_client_creation(self):
        with patch.object(cli, '_snapshot_fingerprint', side_effect=AssertionError('No file access')):
            code, receipt, _ = self.run_cli(self.stage_args(), environ={})
        self.assertEqual(code, 2)
        self.assertEqual(receipt['category'], 'missing_or_invalid_token')
        self.assertEqual(FakeClient.instances, [])
        self.assertFalse((self.state / 'feishu_staging').exists())

    def test_unrecognized_cli_token_argument_never_echoes_its_value(self):
        code, receipt, text = self.run_cli(['stage', '--token', 'synthetic_secret_not_to_echo'])
        self.assertEqual(code, 2)
        self.assertEqual(receipt['category'], 'invalid_arguments')
        self.assertNotIn('synthetic_secret_not_to_echo', text)
        self.assertEqual(FakeClient.instances, [])

    def test_invalid_range_and_half_parent_association_fail_offline(self):
        for extra in (['--range', 'A:A'], ['--document-id', 'synthetic_doc']):
            with self.subTest(extra=extra):
                code, receipt, _ = self.run_cli(self.stage_args(*extra), environ=NoEnvironmentAccess())
                self.assertEqual(code, 2)
                self.assertFalse(receipt['activation'])
                self.assertEqual(FakeClient.instances, [])

    def test_token_env_name_cannot_be_a_path_or_shell_expression(self):
        code, receipt, text = self.run_cli(self.stage_args('--token-env', '../private.env'),
                                          environ=NoEnvironmentAccess())
        self.assertEqual(code, 2)
        self.assertEqual(receipt['category'], 'invalid_token_env_name')
        self.assertNotIn('../private.env', text)

    def test_explicit_read_stages_values_privately_without_switching_active(self):
        code, receipt, text = self.run_cli(self.stage_args())
        self.assertEqual(code, 0)
        self.assertEqual(receipt['status'], 'staged_for_review')
        self.assertTrue(receipt['activeSnapshotUnchanged'])
        self.assertFalse(receipt['activation'])
        self.assertFalse(receipt['businessDataReconciled'])
        for private in ('197.37', '197.4', 'synthetic_private_resource', 'synthetic_token_for_tests_only'):
            self.assertNotIn(private, text)
        store = cli.FeishuStagingStore(self.state / 'feishu_staging', forbidden_roots=(ROOT,))
        payload = store.load(receipt['runId'])
        self.assertEqual(payload['result']['read']['rawCalculatedValues'], [[197.37, None, 0]])
        self.assertEqual(payload['result']['read']['formattedValues'], [['197.4', '', '0']])
        self.assertEqual(payload['declaredTokenKind'], 'tenant')
        self.assert_untouched()

    def test_discovery_preserves_all_candidates_in_private_storage(self):
        code, receipt, text = self.run_cli(['discover', '--token-kind', 'user',
                                          '--document-id', 'synthetic_doc'])
        self.assertEqual(code, 0)
        self.assertEqual(receipt['read']['candidateCount'], 2)
        self.assertTrue(receipt['read']['selectionRequired'])
        self.assertNotIn('synthetic_private_block', text)
        self.assert_untouched()

    def test_denied_read_has_controlled_error_and_no_staging(self):
        FakeClient.failure = cli.FeishuReadError('denied', 403)
        code, receipt, text = self.run_cli(self.stage_args())
        self.assertEqual(code, 2)
        self.assertEqual(receipt['category'], 'denied')
        self.assertEqual(receipt['httpStatus'], 403)
        self.assertTrue(receipt['activeSnapshotUnchanged'])
        self.assertFalse((self.state / 'feishu_staging').exists())
        self.assertNotIn('synthetic_token_for_tests_only', text)
        self.assert_untouched()

    def test_unknown_dependency_error_never_prints_raw_exception(self):
        FakeClient.failure = RuntimeError('synthetic_token_for_tests_only private_business_value')
        code, receipt, text = self.run_cli(self.stage_args())
        self.assertEqual(code, 2)
        self.assertEqual(receipt['category'], 'operation_failed')
        self.assertNotIn('private_business_value', text)
        self.assertNotIn('synthetic_token_for_tests_only', text)
        self.assertTrue(receipt['activeSnapshotUnchanged'])
        self.assert_untouched()

    def test_changed_active_snapshot_does_not_get_overwritten_or_staged(self):
        FakeClient.after_read = lambda: self.active.write_bytes(b'changed by synthetic other process')
        code, receipt, _ = self.run_cli(self.stage_args())
        self.assertEqual(code, 2)
        self.assertEqual(receipt['category'], 'active_snapshot_changed')
        self.assertFalse(receipt['activeSnapshotUnchanged'])
        self.assertFalse((self.state / 'feishu_staging').exists())
        self.assertEqual(self.active.read_bytes(), b'changed by synthetic other process')

    def test_reflected_credential_is_not_saved_or_printed(self):
        original = FakeClient._result
        def reflecting(instance):
            result = original(instance)
            result['privateResponses'] = {'unexpected': instance.token}
            return result
        with patch.object(FakeClient, '_result', reflecting):
            code, receipt, text = self.run_cli(self.stage_args())
        self.assertEqual(code, 2)
        self.assertEqual(receipt['category'], 'staging_failed')
        self.assertEqual(receipt['stagingCategory'], 'credential_reflection')
        self.assertNotIn('synthetic_token_for_tests_only', text)
        self.assertFalse((self.state / 'feishu_staging').exists())
        self.assert_untouched()

    def test_private_staging_cannot_be_in_distributable_project(self):
        code, receipt, _ = self.run_cli(self.stage_args('--staging-dir', str(ROOT / 'forbidden_stage_test')))
        self.assertEqual(code, 2)
        self.assertEqual(receipt['category'], 'staging_failed')
        self.assertEqual(receipt['stagingCategory'], 'forbidden_directory')
        self.assertFalse((ROOT / 'forbidden_stage_test').exists())
        self.assertEqual(FakeClient.instances[0].calls, [])
        self.assert_untouched()

    def test_symlink_active_file_is_rejected_before_network_read(self):
        self.active.unlink()
        self.active.symlink_to(self.previous)
        code, receipt, _ = self.run_cli(self.stage_args())
        self.assertEqual(code, 2)
        self.assertEqual(receipt['category'], 'snapshot_check_failed')
        self.assertEqual(FakeClient.instances[0].calls, [])
        self.assertFalse((self.state / 'feishu_staging').exists())

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'FIFO is a Unix file type')
    def test_fifo_active_file_is_rejected_without_waiting_for_writer(self):
        self.active.unlink()
        os.mkfifo(self.active, mode=0o600)
        code, receipt, _ = self.run_cli(self.stage_args())
        self.assertEqual(code, 2)
        self.assertEqual(receipt['category'], 'snapshot_check_failed')
        self.assertEqual(FakeClient.instances[0].calls, [])

    def test_real_client_to_private_store_with_synthetic_transport(self):
        from feishu_readonly import HttpResponse
        requests = []
        def transport(request, timeout, max_bytes):
            requests.append(request)
            parsed = urlparse(request.full_url)
            self.assertEqual(request.get_method(), 'GET')
            self.assertEqual(parsed.scheme, 'https')
            self.assertEqual(parsed.netloc, 'open.feishu.cn')
            if parsed.path.endswith('/sheets/query'):
                data = {'sheets': [{'sheet_id': 'synthetic_tab', 'title': 'private synthetic title',
                                    'grid_properties': {'row_count': 20, 'column_count': 10}}]}
            else:
                self.assertTrue(unquote(parsed.path).endswith('/values/synthetic_tab!C7:E7'))
                option = parse_qs(parsed.query)['valueRenderOption'][0]
                values = [[197.37, None, 0]] if option == 'UnformattedValue' else [['197.4', '', '0']]
                data = {'valueRange': {'range': 'synthetic_tab!C7:E7', 'revision': 0, 'values': values}}
            return HttpResponse(200, json.dumps({'code': 0, 'data': data}).encode(), {})
        def factory(token, *, limits):
            return cli.FeishuReadonlyClient(token, limits=limits, transport=transport)
        output = io.StringIO()
        code = cli.main(self.stage_args(), environ={cli.TOKEN_ENV: 'synthetic_token_for_tests_only'},
                        client_factory=factory, state_dir=self.state, output=output)
        receipt = json.loads(output.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual(len(requests), 4)
        self.assertEqual(receipt['stats']['requests'], 4)
        self.assertEqual(receipt['read']['requestedRows'], 1)
        self.assertEqual(receipt['read']['requestedColumns'], 3)
        self.assertTrue(receipt['read']['consistencyVerified'])
        self.assertFalse(receipt['read']['renderSemanticsVerified'])
        self.assertFalse(receipt['formalConnectionVerified'])
        self.assertNotIn('197.37', output.getvalue())
        store = cli.FeishuStagingStore(self.state / 'feishu_staging', forbidden_roots=(ROOT,))
        payload = store.load(receipt['runId'])
        self.assertEqual(payload['result']['read']['rawCells'][0]['address'], 'C7')
        self.assertEqual(payload['result']['read']['rawCells'][1]['value'], None)
        self.assertEqual(payload['result']['read']['rawCells'][2]['value'], 0)
        self.assert_untouched()

    def test_inconsistent_read_warns_and_stages_for_review_without_activation(self):
        from feishu_readonly import HttpResponse
        def transport(request, timeout, max_bytes):
            parsed = urlparse(request.full_url)
            if parsed.path.endswith('/sheets/query'):
                data = {'sheets': [{'sheet_id': 'synthetic_tab'}]}
            else:
                option = parse_qs(parsed.query)['valueRenderOption'][0]
                data = {'valueRange': {'range': 'synthetic_tab!C7:E7',
                                       'revision': 1 if option == 'UnformattedValue' else 2,
                                       'values': [[0]]}}
            return HttpResponse(200, json.dumps({'code': 0, 'data': data}).encode(), {})
        output = io.StringIO()
        code = cli.main(self.stage_args(), environ={cli.TOKEN_ENV: 'synthetic_token_for_tests_only'},
                        client_factory=lambda token, **kw: cli.FeishuReadonlyClient(token, transport=transport, **kw),
                        state_dir=self.state, output=output)
        receipt = json.loads(output.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual(receipt['read']['status'], 'changed_during_read')
        self.assertFalse(receipt['read']['consistencyVerified'])
        self.assertIn('sheet_revision_changed', {item['code'] for item in receipt['read']['warnings']})
        self.assertFalse(receipt['activation'])
        self.assert_untouched()


if __name__ == '__main__':
    unittest.main()
