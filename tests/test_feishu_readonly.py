"""Synthetic-only Feishu client behavior; no files, credentials or real network."""
from __future__ import annotations

import copy
from datetime import datetime, timezone
from email.utils import format_datetime
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, unquote, urlparse
from urllib.request import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from feishu_readonly import (FeishuReadonlyClient, FeishuReadError, HttpResponse,
                             ReadLimits, UrllibTransport, _RejectRedirects,
                             embedded_candidates, parse_a1_range, public_summary,
                             resolve_candidate, validate_identifier)

TOKEN = 'SYNTHETIC_CREDENTIAL_DO_NOT_ECHO'
DOCUMENT = 'DocSynthetic'
SPREADSHEET = 'SpreadsheetSynthetic'
SHEET = 'Sheet1'
BLOCK = 'BlockChosen'
SECRET = 'SYNTHETIC_PRIVATE_CELL_DO_NOT_ECHO'


def reply(data, *, status=200, headers=None, code=0):
    return HttpResponse(status, json.dumps(dict(code=code, data=data, msg=SECRET)).encode(), headers or {})


def document(revision=3):
    value = dict(document_id=DOCUMENT, title=SECRET)
    if revision is not None:
        value['revision_id'] = revision
    return reply(dict(document=value))


def blocks(items=None, *, more=False, page_token=None):
    if items is None:
        items = [dict(block_id=BLOCK, sheet=dict(token=SPREADSHEET + '_' + SHEET))]
    data = dict(items=items, has_more=more)
    if page_token is not None:
        data['page_token'] = page_token
    return reply(data)


def sheets(items=None):
    if items is None:
        items = [dict(sheet_id=SHEET, title=SECRET, index=0, hidden=False,
                      resource_type='sheet', grid_properties=dict(row_count=10, column_count=10), merges=[])]
    return reply(dict(sheets=items))


def values(data=None, *, revision=7, returned_range='Sheet1!B2:C3', top_revision=None):
    value_range = dict(values=[[None, ''], [0]] if data is None else data)
    if revision is not None:
        value_range['revision'] = revision
    if returned_range is not None:
        value_range['range'] = returned_range
    result = dict(spreadsheetToken=SPREADSHEET, valueRange=value_range)
    if top_revision is not None:
        result['revision'] = top_revision
    return reply(result)


def stage_responses(*, doc=False, raw=None, formatted=None, metadata_after=None,
                    blocks_before=None, blocks_after=None, before_revision=3, after_revision=3):
    result = [sheets(), raw or values(), formatted or values([['空', ''], ['0']]), metadata_after or sheets()]
    if doc:
        return [document(before_revision), blocks_before or blocks(), *result,
                blocks_after or blocks(), document(after_revision)]
    return result


class SyntheticTransport:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []

    def __call__(self, request, timeout, max_bytes):
        self.calls.append(dict(method=request.get_method(), url=request.full_url,
                               authorization=request.get_header('Authorization'),
                               timeout=timeout, maxBytes=max_bytes))
        if not self.responses:
            raise AssertionError('Synthetic transport exhausted; no real network fallback.')
        result = self.responses.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


class ClientTestHelpers:
    def client(self, responses, **limits):
        transport, delays = SyntheticTransport(responses), []
        client = FeishuReadonlyClient(TOKEN, transport=transport,
                                     limits=ReadLimits(**limits), sleep=delays.append, now=lambda: 0)
        return client, transport, delays

    def assert_error(self, category, function, *args, **kwargs):
        with self.assertRaises(FeishuReadError) as caught:
            function(*args, **kwargs)
        error = caught.exception
        self.assertEqual(error.category, category)
        for rendered in [str(error), repr(error), json.dumps(error.public_dict())]:
            self.assertNotIn(SECRET, rendered)
            self.assertNotIn(TOKEN, rendered)
        return error


class ClientTests(ClientTestHelpers, unittest.TestCase):
    def test_identifiers_and_credentials_are_explicit_and_not_repr(self):
        client, _, _ = self.client([])
        self.assertNotIn(TOKEN, repr(client))
        self.assertNotIn(SECRET, repr(HttpResponse(200, SECRET.encode(), {'Private': SECRET})))
        self.assertEqual(validate_identifier('Known-Id_1'), 'Known-Id_1')
        for invalid in ['', '../secret', 'https://external.invalid', 'x/y', True, None, 'x' * 201]:
            self.assert_error('invalid_input', validate_identifier, invalid)
        for token in ['', 'contains whitespace', '\n' + TOKEN, None, True, 'x' * 8193]:
            self.assert_error('invalid_input', FeishuReadonlyClient, token)

    def test_limit_types_and_hard_upper_bounds(self):
        for changes in [dict(timeout_seconds=True), dict(timeout_seconds=0), dict(timeout_seconds=61),
                        dict(max_retry_after_seconds=-.1), dict(max_retries=6), dict(max_pages=True),
                        dict(max_response_bytes=0), dict(max_cells=1000001), dict(max_requests=0),
                        dict(max_total_response_bytes=64 * 1024 * 1024 + 1)]:
            with self.subTest(changes=changes):
                self.assert_error('invalid_input', ReadLimits, **changes)

    def test_all_exposed_reads_are_fixed_origin_get_routes(self):
        client, transport, _ = self.client([document(), blocks(), sheets(), values()])
        client.get_document(DOCUMENT)
        client.list_blocks(DOCUMENT)
        client.query_sheets(SPREADSHEET)
        client.read_range(SPREADSHEET, SHEET, 'B2:C3', value_render_option='UnformattedValue')
        self.assertEqual(len(transport.calls), 4)
        for call in transport.calls:
            parsed = urlparse(call['url'])
            self.assertEqual(parsed.scheme, 'https')
            self.assertEqual(parsed.netloc, 'open.feishu.cn')
            self.assertEqual(call['method'], 'GET')
            self.assertEqual(call['authorization'], 'Bearer ' + TOKEN)
            self.assertNotIn(TOKEN, call['url'])
        self.assertEqual(parse_qs(urlparse(transport.calls[1]['url']).query),
                         {'document_revision_id': ['-1'], 'page_size': ['500']})
        self.assertIn('/sheets/v2/spreadsheets/', transport.calls[3]['url'])

    def test_internal_get_and_real_transport_are_not_generic_url_proxies(self):
        client, transport, _ = self.client([])
        for path in ['/open-apis/im/v1/messages', '//external.invalid/path', '/open-apis/auth/v3/tenant_access_token/internal']:
            self.assert_error('invalid_input', client._get, path)
        opener = type('NoNetwork', (), {'open': lambda *args, **kwargs: self.fail('Unexpected network call')})()
        real = UrllibTransport(opener=opener)
        for req in [Request('https://external.invalid/open-apis/docx/v1/documents/x'),
                    Request('http://open.feishu.cn/open-apis/docx/v1/documents/x'),
                    Request('https://open.feishu.cn/open-apis/docx/v1/documents/x', data=b'{}'),
                    Request('https://open.feishu.cn/open-apis/im/v1/messages')]:
            self.assert_error('invalid_input', real, req, 1, 100)
        self.assertEqual(transport.calls, [])

    def test_redirects_never_follow_and_errors_are_redacted(self):
        for status in [301, 302, 307, 308]:
            client, transport, delays = self.client([HttpResponse(status, SECRET.encode(), {'Location': 'https://external.invalid/' + TOKEN})])
            error = self.assert_error('redirect', client.get_document, DOCUMENT)
            self.assertEqual(error.status, status)
            self.assertEqual(len(transport.calls), 1)
            self.assertEqual(delays, [])
        self.assert_error('redirect', _RejectRedirects().redirect_request,
                          Request('https://open.feishu.cn/'), None, 302, SECRET, {}, 'https://external.invalid/' + TOKEN)

    def test_401_and_403_are_not_retried_or_echoed(self):
        for status, category in [(401, 'unauthorized'), (403, 'denied')]:
            client, transport, delays = self.client([HttpResponse(status, SECRET.encode(), {'Private': TOKEN})])
            error = self.assert_error(category, client.get_document, DOCUMENT)
            self.assertEqual(error.status, status)
            self.assertFalse(error.retryable)
            self.assertEqual(len(transport.calls), 1)
            self.assertEqual(delays, [])

    def test_retry_only_429_5xx_and_timeouts_with_bounded_delays(self):
        client, transport, delays = self.client([
            HttpResponse(429, b'', {'Retry-After': '99999'}),
            TimeoutError(SECRET + TOKEN), document()], max_retry_after_seconds=2)
        client.get_document(DOCUMENT)
        self.assertEqual(delays, [2, .5])
        self.assertEqual(client.stats['requests'], 3)
        self.assertEqual(client.stats['retries'], 2)
        client, transport, delays = self.client([HttpResponse(503, b'', {}), document()])
        client.get_document(DOCUMENT)
        self.assertEqual(delays, [.25])
        self.assertEqual(client.stats['retries'], 1)

    def test_retry_after_http_date_is_capped_and_invalid_value_uses_backoff(self):
        future = format_datetime(datetime.fromtimestamp(120, timezone.utc), usegmt=True)
        client, _, delays = self.client([HttpResponse(429, b'', {'retry-after': future}), document()], max_retry_after_seconds=1)
        client.get_document(DOCUMENT)
        self.assertEqual(delays, [1])
        client, _, delays = self.client([HttpResponse(429, b'', {'Retry-After': SECRET}), document()])
        client.get_document(DOCUMENT)
        self.assertEqual(delays, [.25])

    def test_retry_exhaustion_and_other_failures_are_controlled(self):
        for responses, category, calls in [([HttpResponse(429, SECRET.encode(), {})] * 3, 'rate_limited', 3),
                                           ([HttpResponse(500, SECRET.encode(), {})] * 3, 'server_error', 3),
                                           ([TimeoutError(SECRET)] * 3, 'timeout', 3),
                                           ([HttpResponse(404, SECRET.encode(), {})], 'http_error', 1),
                                           ([RuntimeError(SECRET + TOKEN)], 'transport', 1)]:
            client, transport, _ = self.client(responses)
            self.assert_error(category, client.get_document, DOCUMENT)
            self.assertEqual(len(transport.calls), calls)

    def test_invalid_json_api_codes_and_schema_are_not_retried_or_echoed(self):
        for response, category in [(HttpResponse(200, SECRET.encode(), {}), 'invalid_json'),
                                   (HttpResponse(200, b'{"code":0,"data":{"value":NaN}}', {}), 'invalid_json'),
                                   (reply({}, code=1234), 'api_error'),
                                   (HttpResponse(200, b'{"code":false,"data":{}}', {}), 'invalid_response'),
                                   (HttpResponse(200, b'{"code":0,"data":[]}', {}), 'invalid_response'),
                                   (reply(dict(document=[])), 'invalid_response')]:
            client, transport, delays = self.client([response])
            self.assert_error(category, client.get_document, DOCUMENT)
            self.assertEqual(len(transport.calls), 1)
            self.assertEqual(delays, [])

    def test_credential_reflection_raw_escaped_keys_and_error_bodies_are_rejected(self):
        escaped = json.dumps(dict(code=0, data=dict(document=dict(document_id=DOCUMENT, title=TOKEN)))).replace('SYNTHETIC', '\\u0053YNTHETIC').encode()
        responses = [reply(dict(document=dict(document_id=DOCUMENT, title=TOKEN))),
                     HttpResponse(200, escaped, {}),
                     reply({TOKEN: 'reflected key'}),
                     HttpResponse(401, TOKEN.encode(), {}),
                     HttpResponse(200, ('["' + TOKEN + '"]').encode(), {})]
        for response in responses:
            client, transport, delays = self.client([response])
            self.assert_error('credential_reflection', client.get_document, DOCUMENT)
            self.assertEqual(len(transport.calls), 1)
            self.assertEqual(delays, [])

    def test_numeric_overflow_in_any_json_branch_is_rejected_before_staging(self):
        for invalid in ['1e309', '-1e309']:
            raw = ('{"code":0,"data":{"spreadsheetToken":"' + SPREADSHEET + '",'
                   '"valueRange":{"range":"Sheet1!B2:C3","revision":7,"values":[[' + invalid + ']]}}}').encode()
            client, transport, delays = self.client([sheets(), HttpResponse(200, raw, {})])
            self.assert_error('invalid_json', client.stage_read, SPREADSHEET, SHEET, 'B2:C3')
            self.assertEqual(len(transport.calls), 2)
            self.assertEqual(delays, [])
        for raw in [b'{"code":0,"data":{"document":{"nested":[{"value":1e309}]}}}',
                    b'{"code":0,"data":{"document":{"revision_id":1e309}}}',
                    b'{"code":0,"data":{"document":{}},"unused":{"value":-1e309}}']:
            client, _, _ = self.client([HttpResponse(200, raw, {})])
            self.assert_error('invalid_json', client.get_document, DOCUMENT)

    def test_duplicate_json_keys_at_root_version_and_value_branches_are_rejected(self):
        for raw in [b'{"code":0,"code":0,"data":{"document":{}}}',
                    b'{"code":0,"data":{"document":{"revision_id":7,"revision_id":8}}}',
                    b'{"code":0,"data":{"document":{},"unused":{"value":1,"value":2}}}']:
            client, transport, delays = self.client([HttpResponse(200, raw, {})])
            self.assert_error('invalid_json', client.get_document, DOCUMENT)
            self.assertEqual(len(transport.calls), 1)
            self.assertEqual(delays, [])
        for fragment in ['"revision":7,"revision":8,"values":[[1]]',
                         '"revision":7,"values":[[1]],"values":[[2]]']:
            raw = ('{"code":0,"data":{"valueRange":{"range":"Sheet1!B2:C3",' + fragment + '}}}').encode()
            client, transport, _ = self.client([sheets(), HttpResponse(200, raw, {})])
            self.assert_error('invalid_json', client.stage_read, SPREADSHEET, SHEET, 'B2:C3')
            self.assertEqual(len(transport.calls), 2)

    def test_large_but_finite_json_number_is_preserved(self):
        client, _, _ = self.client([values([[1e308]])])
        result = client.read_range(SPREADSHEET, SHEET, 'B2:C3', value_render_option='UnformattedValue')
        self.assertEqual(result['values'], [[1e308]])
        json.dumps(result['rawResponse'], allow_nan=False)

    def test_per_response_and_global_byte_budgets_are_enforced(self):
        client, _, _ = self.client([document()], max_response_bytes=8)
        self.assert_error('response_limit', client.get_document, DOCUMENT)
        one = document()
        client, transport, _ = self.client([one, one], max_total_response_bytes=len(one.body) + 1)
        client.get_document(DOCUMENT)
        self.assert_error('response_limit', client.get_document, DOCUMENT)
        self.assertEqual(transport.calls[1]['maxBytes'], 1)
        self.assertEqual(client.stats['responseBytes'], len(one.body) * 2)

    def test_global_request_budget_includes_pagination_and_retries(self):
        client, transport, _ = self.client([HttpResponse(429, b'', {}), blocks(more=True, page_token='p2'), blocks()], max_requests=2)
        self.assert_error('resource_limit', client.list_blocks, DOCUMENT)
        self.assertEqual(len(transport.calls), 2)
        self.assertEqual(client.stats['requests'], 2)
        self.assertEqual(client.stats['retries'], 1)
        stats = client.stats
        stats['requests'] = 0
        self.assertEqual(client.stats['requests'], 2)

    def test_pagination_completes_and_keeps_duplicate_candidate_locations(self):
        block = dict(block_id=BLOCK, sheet=dict(token=SPREADSHEET + '_' + SHEET))
        client, transport, _ = self.client([blocks([block], more=True, page_token='p2'), blocks([dict(block, block_id='SecondBlock')])])
        result = client.list_blocks(DOCUMENT)
        self.assertEqual(result['pages'], 2)
        self.assertTrue(result['complete'])
        self.assertEqual(result['positions'], [{'page': 1, 'index': 0}, {'page': 2, 'index': 0}])
        candidates = embedded_candidates(result['items'])
        self.assertEqual(len(candidates), 1)
        self.assertTrue(candidates[0]['duplicate'])
        self.assertEqual([item['blockId'] for item in candidates[0]['occurrences']], [BLOCK, 'SecondBlock'])
        self.assertEqual(parse_qs(urlparse(transport.calls[1]['url']).query)['page_token'], ['p2'])

    def test_pagination_loop_missing_token_and_page_limit_fail_closed(self):
        for responses, limits in [([blocks(more=True)], {}),
                                  ([blocks(more=True, page_token='same')] * 2, {}),
                                  ([blocks(more=True, page_token='p2')], dict(max_pages=1)),
                                  ([blocks(more=True, page_token='')], {})]:
            client, _, _ = self.client(responses, **limits)
            self.assert_error('pagination', client.list_blocks, DOCUMENT)

    def test_block_and_metadata_count_limits_and_duplicates_are_not_silently_clipped(self):
        client, _, _ = self.client([blocks([{}, {}])], max_blocks=1)
        self.assert_error('resource_limit', client.list_blocks, DOCUMENT)
        client, _, _ = self.client([blocks([{}] * 501)])
        self.assert_error('resource_limit', client.list_blocks, DOCUMENT)
        client, _, _ = self.client([sheets([dict(sheet_id='a'), dict(sheet_id='b')])], max_sheets=1)
        self.assert_error('resource_limit', client.query_sheets, SPREADSHEET)
        client, _, _ = self.client([sheets([dict(sheet_id='same'), dict(sheet_id='same')])])
        self.assert_error('invalid_response', client.query_sheets, SPREADSHEET)

    def test_discovery_reports_all_candidates_without_selecting_a_sheet(self):
        items = [dict(block_id='a', sheet=dict(token='Book_First')),
                 dict(block_id='b', sheet=dict(token='Book_Second'))]
        client, _, _ = self.client([document(), blocks(items), document()])
        result = client.discover_document(DOCUMENT)
        self.assertEqual(len(result['candidates']), 2)
        self.assertTrue(result['consistencyVerified'])
        self.assertFalse(result['activation'])
        self.assertNotIn('selectedSheet', result)

    def test_discovery_public_summary_redacts_private_candidates_and_missing_versions(self):
        for first, last, status in [(None, 3, 'incomplete'), (3, 4, 'changed_during_read')]:
            client, _, _ = self.client([document(first), blocks(), document(last)])
            result = client.discover_document(DOCUMENT)
            summary = public_summary(result)
            self.assertEqual(result['status'], status)
            self.assertFalse(summary['consistencyVerified'])
            self.assertEqual(summary['blockCount'], 1)
            self.assertEqual(summary['candidateCount'], 1)
            self.assertEqual(summary['embeddedOccurrenceCount'], 1)
            rendered = json.dumps(summary, ensure_ascii=False)
            for private in [TOKEN, SECRET, DOCUMENT, BLOCK, SPREADSHEET, SHEET]:
                self.assertNotIn(private, rendered)

    def test_composite_resolution_requires_unique_metadata_or_explicit_exact_ids(self):
        self.assertEqual(resolve_candidate('Book_Sheet', sheets=[dict(sheet_id='Sheet')]),
                         dict(spreadsheetToken='Book', sheetId='Sheet'))
        self.assertEqual(resolve_candidate('Book_With_Underscores_Sheet', spreadsheet_token='Book_With_Underscores', sheet_id='Sheet'),
                         dict(spreadsheetToken='Book_With_Underscores', sheetId='Sheet'))
        for kwargs in [{}, dict(sheets=[dict(sheet_id='Other')]),
                       dict(sheets=[dict(sheet_id='Sheet'), dict(sheet_id='With_Sheet')]),
                       dict(spreadsheet_token='Book'), dict(spreadsheet_token='Other', sheet_id='Sheet')]:
            self.assert_error('unresolved_resource', resolve_candidate, 'Book_With_Sheet', **kwargs)


class RangeAndStagingTests(ClientTestHelpers, unittest.TestCase):
    def test_a1_bounds_use_absolute_row_column_and_total_cell_limits(self):
        result = parse_a1_range('b2:c3')
        self.assertEqual((result.a1, result.start_row, result.start_column, result.rows, result.columns),
                         ('B2:C3', 2, 2, 2, 2))
        self.assertEqual(parse_a1_range('C4').a1, 'C4:C4')
        for invalid in ['A:A', '1:4', '*', 'A1:', 'A0:B2', 'B2:A1', 'Sheet1!A1:B2', 'A1:B2,C1:D2', '$A$1:$B$2']:
            self.assert_error('invalid_input', parse_a1_range, invalid)
        for value, limits in [('A1:A11', ReadLimits(max_rows=10)),
                              ('AA1:AA1', ReadLimits(max_columns=26)),
                              ('A1:B2', ReadLimits(max_cells=3))]:
            self.assert_error('resource_limit', parse_a1_range, value, limits)

    def test_raw_null_empty_zero_and_omitted_positions_are_distinct(self):
        client, _, _ = self.client([values()])
        result = client.read_range(SPREADSHEET, SHEET, 'B2:C3', value_render_option='UnformattedValue')
        self.assertEqual(result['values'], [[None, ''], [0]])
        self.assertEqual([cell['address'] for cell in result['cells']], ['B2', 'C2', 'B3', 'C3'])
        self.assertIsNone(result['cells'][0]['value'])
        self.assertEqual(result['cells'][1]['value'], '')
        self.assertEqual(result['cells'][2]['value'], 0)
        self.assertTrue(all(cell['returned'] for cell in result['cells'][:3]))
        self.assertFalse(result['cells'][3]['returned'])
        self.assertNotIn('value', result['cells'][3])

    def test_empty_values_preserve_requested_rectangle_without_fabricating_blanks(self):
        client, _, _ = self.client([values([])])
        result = client.read_range(SPREADSHEET, SHEET, 'B2:C3', value_render_option='UnformattedValue')
        self.assertEqual(result['values'], [])
        self.assertTrue(result['complete'])
        self.assertEqual(len(result['cells']), 4)
        self.assertTrue(all(not cell['returned'] and 'value' not in cell for cell in result['cells']))

    def test_truncated_or_missing_returned_range_is_incomplete_not_padded_known(self):
        for response in [values([[None]], returned_range='Sheet1!B2:B2'), values([[None]], returned_range=None)]:
            client, _, _ = self.client([response])
            result = client.read_range(SPREADSHEET, SHEET, 'B2:C3', value_render_option='UnformattedValue')
            self.assertFalse(result['complete'])
            self.assertEqual(sum(cell['returned'] for cell in result['cells']), 1)

    def test_major_dimension_unknown_or_column_oriented_is_never_row_mapped(self):
        for dimension in ['COLUMNS', 'columns', 'unknown', None]:
            response = values()
            payload = json.loads(response.body)
            payload['data']['valueRange']['majorDimension'] = dimension
            client, _, _ = self.client([HttpResponse(200, json.dumps(payload).encode(), {})])
            self.assert_error('invalid_response', client.read_range, SPREADSHEET, SHEET, 'B2:C3',
                              value_render_option='UnformattedValue')
        client, _, _ = self.client(stage_responses())
        result = client.stage_read(SPREADSHEET, SHEET, 'B2:C3')
        self.assertFalse(result['read']['rowDimensionDeclared'])
        self.assertFalse(result['read']['coordinateSemanticsVerified'])
        self.assertIn('major_dimension_missing', result['read']['warningCodes'])

    def test_range_mismatch_unsolicited_sheet_and_oversized_values_are_rejected(self):
        for response in [values(returned_range='Other!B2:C3'), values(returned_range='Sheet1!A1:C3'),
                         values(returned_range='Sheet1!B2:D3'), values([[1, 2, 3]]),
                         values([[1], [2], [3]])]:
            client, _, _ = self.client([response])
            self.assert_error('range_mismatch', client.read_range, SPREADSHEET, SHEET, 'B2:C3',
                              value_render_option='UnformattedValue')

    def test_rich_cells_formula_errors_and_date_serials_are_preserved_without_interpretation(self):
        raw = [[dict(type='rich_text', value=[dict(text=SECRET)]), dict(error='#DIV/0!')],
               [46200, '=SUM(B2:C2)']]
        client, _, _ = self.client([values(raw)])
        result = client.read_range(SPREADSHEET, SHEET, 'B2:C3', value_render_option='UnformattedValue',
                                   date_time_render_option='SerialNumber')
        self.assertEqual(result['values'], raw)
        self.assertEqual(result['cells'][2]['value'], 46200)

    def test_invalid_render_date_or_association_inputs_make_no_requests(self):
        client, transport, _ = self.client([])
        for changes in [dict(value_render_option='UNFORMATTED_VALUE'), dict(value_render_option=[]),
                        dict(value_render_option='UnformattedValue', date_time_render_option='guess')]:
            self.assert_error('invalid_input', client.read_range, SPREADSHEET, SHEET, 'B2:C3', **changes)
        for changes in [dict(document_id=DOCUMENT), dict(block_id=BLOCK), dict(date_time_render_option=False)]:
            self.assert_error('invalid_input', client.stage_read, SPREADSHEET, SHEET, 'B2:C3', **changes)
        self.assertEqual(transport.calls, [])

    def test_staging_keeps_two_value_passes_and_zero_revision_is_valid(self):
        client, transport, _ = self.client(stage_responses(raw=values([[SECRET, 0]], revision=0),
                                                        formatted=values([['display', '0']], revision=0)))
        result = client.stage_read(SPREADSHEET, SHEET, 'B2:C3')
        self.assertEqual(result['status'], 'staged')
        self.assertTrue(result['read']['complete'])
        self.assertTrue(result['read']['consistencyVerified'])
        self.assertEqual(result['read']['rawRevision'], '0')
        self.assertNotEqual(result['read']['rawCalculatedValues'], result['read']['formattedValues'])
        self.assertFalse(result['read']['renderSemanticsVerified'])
        self.assertFalse(result['read']['dateSemanticsVerified'])
        self.assertFalse(result['activation'])
        json.dumps(result, allow_nan=False)
        render_queries = [parse_qs(urlparse(call['url']).query)['valueRenderOption'][0]
                          for call in transport.calls if '/values/' in call['url']]
        self.assertEqual(render_queries, ['UnformattedValue', 'FormattedValue'])

    def test_cell_credential_reflection_cannot_enter_staged_payload(self):
        client, transport, _ = self.client(stage_responses(raw=values([[TOKEN]])))
        self.assert_error('credential_reflection', client.stage_read, SPREADSHEET, SHEET, 'B2:C3')
        self.assertEqual(len(transport.calls), 2)

    def test_incomplete_staging_keeps_raw_shape_without_activation(self):
        client, _, _ = self.client(stage_responses(raw=values([[None]], returned_range='Sheet1!B2:B2')))
        result = client.stage_read(SPREADSHEET, SHEET, 'B2:C3')
        self.assertFalse(result['read']['complete'])
        self.assertFalse(result['read']['consistencyVerified'])
        self.assertEqual(result['read']['rawCalculatedValues'], [[None]])
        self.assertFalse(result['activation'])
        self.assertEqual(result['status'], 'incomplete')

    def test_missing_or_changed_sheet_revision_never_verifies_consistency(self):
        for raw, formatted, warning, status in [(values(revision=None), values(), 'sheet_revision_missing', 'incomplete'),
                                                (values(), values(revision=8), 'sheet_revision_changed', 'changed_during_read')]:
            client, _, _ = self.client(stage_responses(raw=raw, formatted=formatted))
            result = client.stage_read(SPREADSHEET, SHEET, 'B2:C3')
            self.assertFalse(result['read']['consistencyVerified'])
            self.assertIn(warning, result['read']['warningCodes'])
            self.assertEqual(result['status'], status)

    def test_top_level_revision_cannot_substitute_for_missing_value_range_revision(self):
        client, _, _ = self.client(stage_responses(raw=values(revision=None, top_revision=7)))
        result = client.stage_read(SPREADSHEET, SHEET, 'B2:C3')
        self.assertIsNone(result['read']['rawRevision'])
        self.assertFalse(result['read']['consistencyVerified'])
        self.assertIn('sheet_revision_conflict', result['read']['warningCodes'])
        client, _, _ = self.client(stage_responses(raw=values(revision=7, top_revision=8)))
        result = client.stage_read(SPREADSHEET, SHEET, 'B2:C3')
        self.assertFalse(result['read']['consistencyVerified'])
        self.assertIn('sheet_revision_conflict', result['read']['warningCodes'])

    def test_string_boolean_and_negative_sheet_revisions_are_not_accepted(self):
        for revision in ['7', True, -1]:
            client, _, _ = self.client(stage_responses(raw=values(revision=revision)))
            result = client.stage_read(SPREADSHEET, SHEET, 'B2:C3')
            self.assertIsNone(result['read']['rawRevision'])
            self.assertFalse(result['read']['consistencyVerified'])

    def test_document_and_specific_block_are_checked_before_and_after_values(self):
        duplicate = [dict(block_id=BLOCK, sheet=dict(token=SPREADSHEET + '_' + SHEET)),
                     dict(block_id='OtherBlock', sheet=dict(token=SPREADSHEET + '_' + SHEET))]
        client, transport, _ = self.client(stage_responses(doc=True, blocks_before=blocks(duplicate), blocks_after=blocks(duplicate)))
        result = client.stage_read(SPREADSHEET, SHEET, 'B2:C3', document_id=DOCUMENT, block_id=BLOCK)
        self.assertTrue(result['read']['consistencyVerified'])
        self.assertTrue(result['read']['associationVerified'])
        self.assertTrue(result['read']['metadataVerified'])
        self.assertIn('duplicate_candidates', result['read']['warningCodes'])
        self.assertIn('cross_resource_transaction_unverified', result['read']['warningCodes'])
        paths = [unquote(urlparse(call['url']).path) for call in transport.calls]
        self.assertEqual(paths.count('/open-apis/docx/v1/documents/' + DOCUMENT + '/blocks'), 2)
        self.assertEqual(paths.count('/open-apis/docx/v1/documents/' + DOCUMENT), 2)
        self.assertEqual(paths.count('/open-apis/sheets/v3/spreadsheets/' + SPREADSHEET + '/sheets/query'), 2)

    def test_document_revision_absent_changed_and_block_reassociation_are_unverified(self):
        changed_blocks = blocks([dict(block_id=BLOCK, sheet=dict(token='AnotherBook_Sheet1'))])
        for changes, warning in [(dict(before_revision=None), 'document_revision_missing'),
                                 (dict(after_revision=4), 'document_revision_changed'),
                                 (dict(blocks_after=changed_blocks), 'document_association_changed')]:
            client, _, _ = self.client(stage_responses(doc=True, **changes))
            result = client.stage_read(SPREADSHEET, SHEET, 'B2:C3', document_id=DOCUMENT, block_id=BLOCK)
            self.assertFalse(result['read']['consistencyVerified'])
            self.assertIn(warning, result['read']['warningCodes'])

    def test_missing_and_noninteger_document_revisions_are_not_guessed(self):
        for revision in ['3', True, -1]:
            client, _, _ = self.client(stage_responses(doc=True, before_revision=revision))
            result = client.stage_read(SPREADSHEET, SHEET, 'B2:C3', document_id=DOCUMENT, block_id=BLOCK)
            self.assertFalse(result['read']['consistencyVerified'])
            self.assertIn('document_revision_missing', result['read']['warningCodes'])

    def test_specific_missing_block_and_sheet_are_not_replaced_by_first_candidate(self):
        client, transport, _ = self.client([document(), blocks(), sheets()])
        self.assert_error('unresolved_resource', client.stage_read, SPREADSHEET, SHEET, 'B2:C3',
                          document_id=DOCUMENT, block_id='NotChosen')
        self.assertEqual(len(transport.calls), 3)
        client, transport, _ = self.client([sheets([dict(sheet_id='OtherSheet')])])
        self.assert_error('unresolved_resource', client.stage_read, SPREADSHEET, SHEET, 'B2:C3')
        self.assertEqual(len(transport.calls), 1)

    def test_metadata_change_or_missing_target_after_read_is_unverified(self):
        for after in [sheets([]), sheets([dict(sheet_id=SHEET, title='changed')])]:
            client, _, _ = self.client(stage_responses(metadata_after=after))
            result = client.stage_read(SPREADSHEET, SHEET, 'B2:C3')
            self.assertFalse(result['read']['metadataVerified'])
            self.assertFalse(result['read']['consistencyVerified'])
            self.assertEqual(result['status'], 'changed_during_read')

    def test_declared_grid_and_local_bounds_stop_before_any_cell_read(self):
        client, transport, _ = self.client([sheets()])
        self.assert_error('resource_limit', client.stage_read, SPREADSHEET, SHEET, 'B2:C11')
        self.assertEqual(len(transport.calls), 1)
        client, transport, _ = self.client([])
        self.assert_error('resource_limit', client.stage_read, SPREADSHEET, SHEET, 'A1:A5001')
        self.assertEqual(transport.calls, [])

    def test_public_summary_has_counts_and_controlled_warnings_only(self):
        client, _, _ = self.client(stage_responses(doc=True, raw=values([[SECRET, 'ordinary']], revision=None)))
        result = client.stage_read(SPREADSHEET, SHEET, 'B2:C3', document_id=DOCUMENT, block_id=BLOCK)
        before = copy.deepcopy(result)
        summary = public_summary(result)
        self.assertEqual(result, before)
        self.assertEqual(summary['requestedRows'], 2)
        self.assertEqual(summary['requestedColumns'], 2)
        self.assertEqual(summary['rawReturnedCells'], 2)
        self.assertFalse(summary['consistencyVerified'])
        rendered = json.dumps(summary, ensure_ascii=False)
        for private in [TOKEN, SECRET, DOCUMENT, BLOCK, SPREADSHEET, SHEET]:
            self.assertNotIn(private, rendered)
        self.assertNotIn('privateResponses', summary)
        self.assertFalse(summary['activation'])


class UrllibTransportTests(ClientTestHelpers, unittest.TestCase):
    def test_transport_limits_are_checked_before_opening(self):
        opener = type('NoNetwork', (), {'open': lambda *args, **kwargs: self.fail('Unexpected network call')})()
        transport = UrllibTransport(opener=opener)
        request = Request('https://open.feishu.cn/open-apis/docx/v1/documents/' + DOCUMENT)
        for timeout, max_bytes in [(True, 1), (0, 1), (61, 1), (1, True), (1, 0), (1, 16 * 1024 * 1024)]:
            self.assert_error('invalid_input', transport, request, timeout, max_bytes)

    def test_real_transport_disables_proxy_discovery_and_installs_redirect_rejection(self):
        with patch('feishu_readonly.build_opener') as builder:
            UrllibTransport()
        handlers = builder.call_args.args
        self.assertEqual(handlers[0].proxies, {})
        self.assertIsInstance(handlers[1], _RejectRedirects)

    def test_real_transport_reads_only_bounded_body_and_closes_response(self):
        class FakeResponse:
            status = 200
            def __init__(self):
                self.closed, self.requested = False, None
            def __enter__(self): return self
            def __exit__(self, *args): self.closed = True
            def read(self, limit):
                self.requested = limit
                return b'x' * limit
        response = FakeResponse()
        opener = type('FakeOpener', (), {'open': lambda *args, **kwargs: response})()
        transport = UrllibTransport(opener=opener)
        req = Request('https://open.feishu.cn/open-apis/docx/v1/documents/' + DOCUMENT)
        self.assert_error('response_limit', transport, req, 1, 10)
        self.assertEqual(response.requested, 11)
        self.assertTrue(response.closed)

    def test_real_transport_redacts_http_error_and_preserves_only_retry_after(self):
        error = HTTPError('https://open.feishu.cn/' + SECRET, 429, SECRET,
                          {'Retry-After': '1', 'Private': TOKEN}, io.BytesIO(SECRET.encode()))
        opener = type('FakeOpener', (), {'open': lambda *args, **kwargs: (_ for _ in ()).throw(error)})()
        result = UrllibTransport(opener=opener)(Request('https://open.feishu.cn/open-apis/docx/v1/documents/' + DOCUMENT), 1, 100)
        self.assertEqual(result.status, 429)
        self.assertEqual(result.headers, {'Retry-After': '1'})
        self.assertEqual(result.body, b'')
        self.assertNotIn(SECRET, repr(result))
        self.assertTrue(error.fp.closed)

    def test_real_transport_network_and_timeout_errors_do_not_expose_reason(self):
        for error, category in [(URLError(SECRET + TOKEN), 'network'), (URLError(TimeoutError(SECRET)), 'timeout')]:
            opener = type('FakeOpener', (), {'open': lambda *args, **kwargs: (_ for _ in ()).throw(error)})()
            transport = UrllibTransport(opener=opener)
            self.assert_error(category, transport,
                              Request('https://open.feishu.cn/open-apis/docx/v1/documents/' + DOCUMENT), 1, 100)


if __name__ == '__main__':
    unittest.main(verbosity=2)
