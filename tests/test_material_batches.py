"""Synthetic attachment behavior; no business data, network or private store.

Run: python3 -B -m unittest discover -s tests -p test_material_batches.py -v
"""
import copy
import csv
from datetime import datetime
import io
from pathlib import Path
import sys
import unittest
import zipfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from core import DataError
import material_batches as materials


def record(**changes):
    result = dict(zip(materials.HEADER, [''] * len(materials.HEADER)))
    result.update({'平台': '合成平台甲', '账户或来源范围': '合成账户', '投放工具': '合成工具',
                   '商品': '合成商品', '素材ID': 'c-1', '素材名称': '合成标题', '素材类型': '合成类型',
                   '批次ID': 'b-1', '发布时间': '2026-09-20',
                   '期间开始': '2026-10-01', '期间结束': '2026-10-07',
                   '基础消耗': '10.01', '追投消耗': '2.02', '费用关系': '互斥可相加',
                   '曝光次数': '100', '看后搜成交金额': '3.00', '归因成交金额': '',
                   '覆盖状态': '已覆盖', '数据截止': '2026-10-20T09:00:00+08:00',
                   '来源表': '合成素材留存表／页签一', '来源行': '53', '币种': 'CNY', '金额单位': '元'})
    result.update(changes)
    return result


def csv_payload(records, *, headers=None, encoding='utf-8-sig', blank_before=False):
    headers = materials.HEADER if headers is None else headers
    stream = io.StringIO(newline='')
    writer = csv.writer(stream, lineterminator='\n')
    writer.writerow(headers)
    if blank_before:
        writer.writerow([''] * len(headers))
    for row in records:
        writer.writerow([row.get(header.strip(), '') for header in headers])
    return stream.getvalue().encode(encoding)


def attachment(records=None, **options):
    raw = csv_payload([record()] if records is None else records)
    return materials.parse_attachment(raw, options.get('filename', '合成附表.csv'), options.get('dataset_id', 'dataset-a'))


def xlsx_payload(records, *, headers=None, second_sheet=False):
    import openpyxl
    book = openpyxl.Workbook()
    sheet = book.active
    headers = materials.HEADER if headers is None else headers
    sheet.append(headers)
    for row in records:
        sheet.append([row.get(header, '') for header in headers])
    if second_sheet:
        book.create_sheet('不读取的第二页').append(['忽略这张页签'])
    stream = io.BytesIO()
    book.save(stream)
    book.close()
    return stream.getvalue()


class MaterialAttachmentTests(unittest.TestCase):
    def test_template_contains_exact_fields_and_no_synthetic_data(self):
        raw = materials.template_csv()
        self.assertTrue(raw.startswith(b'\xef\xbb\xbf'))
        self.assertEqual(list(csv.reader(io.StringIO(raw.decode('utf-8-sig')))), [materials.HEADER])
        self.assertEqual(len(materials.HEADER), 24)
        with self.assertRaises(DataError):
            materials.parse_attachment(raw, 'empty.csv', 'data-a')

    def test_source_and_file_rows_stay_distinct_and_no_main_data_is_created(self):
        raw = csv_payload([record(**{'来源行': '53'})], blank_before=True)
        view = materials.parse_attachment(raw, 'example.csv', 'data-a').view({})
        row = view['rows'][0]
        self.assertEqual(row['fileRow'], 3)
        self.assertEqual(row['sourceRow'], 53)
        self.assertEqual(row['sourceTitle'], '合成素材留存表／页签一')
        self.assertEqual(view['datasetId'], 'data-a')
        self.assertEqual(view['currency'], 'CNY')
        self.assertEqual(row['amountUnit'], 'yuan')
        self.assertNotIn('roas', view)
        self.assertNotIn('budget', view)
        self.assertNotIn('efficiency', row)

    def test_exclusive_costs_add_with_integer_cents(self):
        records = [record(**{'基础消耗': '0.10', '追投消耗': '0.20'}),
                   record(**{'素材ID': 'c-2', '基础消耗': '0.01', '追投消耗': '0.02'})]
        view = attachment(records).view({})
        self.assertEqual([r['totalCost'] for r in view['rows']], [0.3, 0.03])
        self.assertEqual(view['totals'], dict(knownCostSubtotal=0.33, eligibleRows=2, totalRows=2))

    def test_base_includes_reheat_never_adds_it_twice(self):
        view = attachment([record(**{'费用关系': '基础已含追投', '基础消耗': '10', '追投消耗': '4'})]).view({})
        self.assertEqual(view['rows'][0]['totalCost'], 10)
        self.assertEqual(view['totals']['knownCostSubtotal'], 10)
        without_reheat = attachment([record(**{'费用关系': '基础已含追投', '追投消耗': ''})]).view({})
        self.assertEqual(without_reheat['totals']['knownCostSubtotal'], 10.01)
        with self.assertRaises(DataError):
            attachment([record(**{'费用关系': '基础已含追投', '基础消耗': '2', '追投消耗': '3'})])

    def test_unknown_relation_and_missing_components_do_not_become_zero(self):
        cases = [{'费用关系': '待核对'}, {'基础消耗': ''}, {'追投消耗': ''},
                 {'费用关系': '基础已含追投', '基础消耗': ''}]
        for change in cases:
            with self.subTest(change=change):
                view = attachment([record(**change)]).view({})
                self.assertIsNone(view['rows'][0]['totalCost'])
                self.assertIsNone(view['totals']['knownCostSubtotal'])
                self.assertEqual(view['totals']['eligibleRows'], 0)

    def test_explicit_zero_remains_a_known_zero(self):
        view = attachment([record(**{'基础消耗': '0', '追投消耗': '0.00',
                                     '曝光次数': '0', '看后搜成交金额': '0'})]).view({})
        row = view['rows'][0]
        self.assertEqual(row['totalCost'], 0)
        self.assertEqual(row['searchRevenue'], 0)
        self.assertEqual(row['impressions'], 0)
        self.assertIsNone(row['attributedRevenue'])
        self.assertTrue(row['eligible'])
        self.assertEqual(view['totals']['knownCostSubtotal'], 0)

    def test_unavailable_cannot_contain_any_measure_even_zero(self):
        unavailable = record(**{'覆盖状态': '不可得', '缺口说明': '源平台未展示',
                                '基础消耗': '', '追投消耗': '', '曝光次数': '', '看后搜成交金额': ''})
        view = attachment([unavailable]).view({})
        self.assertEqual(view['rows'][0]['coverage'], '不可得')
        self.assertIsNone(view['totals']['knownCostSubtotal'])
        for name in ['基础消耗', '追投消耗', '曝光次数', '看后搜成交金额', '归因成交金额']:
            with self.subTest(name=name), self.assertRaises(DataError):
                attachment([dict(unavailable, **{name: '0'})])

    def test_partial_coverage_requires_explanation_and_is_excluded(self):
        for status in ['部分覆盖', '不可得', '待核对']:
            with self.subTest(status=status), self.assertRaises(DataError):
                attachment([record(**{'覆盖状态': status})])
        view = attachment([record(**{'覆盖状态': '部分覆盖', '缺口说明': '追投窗口尚不完整'})]).view({})
        self.assertEqual(view['rows'][0]['totalCost'], 12.03)
        self.assertFalse(view['rows'][0]['eligible'])
        self.assertEqual(view['counts']['coverageIncompleteRows'], 1)
        self.assertIsNone(view['totals']['knownCostSubtotal'])

    def test_missing_identity_keeps_unmatched_rows_and_never_groups_by_name(self):
        view = attachment([record(**{'素材ID': ''}), record(**{'批次ID': ''})]).view({})
        self.assertEqual(len(view['rows']), 2)
        self.assertTrue(all(row['identityStatus'] == 'incomplete' for row in view['rows']))
        self.assertEqual(view['counts']['conflictRows'], 0)
        self.assertEqual(view['counts']['identityIncompleteRows'], 2)
        self.assertIsNone(view['totals']['knownCostSubtotal'])

    def test_same_title_different_ids_and_cross_platform_id_never_merge(self):
        records = [record(), record(**{'素材ID': 'c-2'}),
                   record(**{'平台': '合成平台乙'}), record(**{'账户或来源范围': '另一个合成账户'})]
        view = attachment(records).view({})
        self.assertEqual(len(view['rows']), 4)
        self.assertEqual(view['counts']['conflictRows'], 0)
        self.assertEqual(view['totals']['eligibleRows'], 4)
        self.assertEqual(view['totals']['knownCostSubtotal'], 48.12)

    def test_duplicate_identity_keeps_both_source_rows_and_excludes_both(self):
        view = attachment([record(), record(**{'来源行': '54', '基础消耗': '15'})]).view({})
        self.assertEqual([row['sourceRow'] for row in view['rows']], [53, 54])
        self.assertEqual(view['counts']['conflictRows'], 2)
        self.assertTrue(all(row['conflictCandidate'] and not row['eligible'] for row in view['rows']))
        self.assertIsNone(view['totals']['knownCostSubtotal'])

    def test_overlap_across_batches_excludes_all_members_even_after_filter(self):
        records = [record(), record(**{'批次ID': 'b-2', '商品': '另一个商品',
                                      '期间开始': '2026-10-07', '期间结束': '2026-10-09'}),
                   record(**{'素材ID': 'c-2'})]
        data = attachment(records)
        self.assertEqual(data.view({})['counts']['conflictRows'], 2)
        view = data.view({'product': '合成商品'})
        self.assertEqual(view['counts']['conflictRows'], 1)
        self.assertEqual(view['totals']['eligibleRows'], 1)
        self.assertEqual(view['totals']['knownCostSubtotal'], 12.03)

    def test_nonoverlapping_reheating_batches_preserve_two_records(self):
        view = attachment([record(), record(**{'批次ID': 'b-2', '期间开始': '2026-10-08',
                                               '期间结束': '2026-10-14'})]).view({})
        self.assertEqual(view['counts']['conflictRows'], 0)
        self.assertEqual(view['counts']['eligibleRows'], 2)
        self.assertEqual({row['batchId'] for row in view['rows']}, {'b-1', 'b-2'})

    def test_date_filter_never_splits_native_period_or_clears_conflict(self):
        records = [record(), record(**{'批次ID': 'b-2', '期间开始': '2026-10-05',
                                      '期间结束': '2026-10-11'})]
        data = attachment(records)
        self.assertEqual(data.view({'start': '2026-10-02', 'end': '2026-10-06'})['rows'], [])
        visible = data.view({'start': '2026-10-01', 'end': '2026-10-07'})
        self.assertEqual(len(visible['rows']), 1)
        self.assertTrue(visible['rows'][0]['conflictCandidate'])
        self.assertIsNone(visible['totals']['knownCostSubtotal'])
        self.assertIn('不拆分批次', ' '.join(visible['notices']))

    def test_exact_tool_product_filter_does_not_use_substrings(self):
        data = attachment([record(), record(**{'素材ID': 'c-2', '投放工具': '合成工具二'})])
        self.assertEqual(len(data.view({'channel': '合成工具'})['rows']), 1)
        self.assertEqual(data.view({'channel': '合成'})['rows'], [])
        self.assertEqual(data.view({'product': '商品'})['rows'], [])

    def test_invalid_filter_fails_without_changing_attachment(self):
        data = attachment()
        before = data.view({})
        for filters in [None, [], {'unknown': 'x'}, {'start': '2026-02-30'},
                        {'start': '2026-10-08', 'end': '2026-10-01'}, {'channel': 7}]:
            with self.subTest(filters=filters), self.assertRaises(DataError):
                data.view(filters)
        self.assertEqual(data.view({}), before)

    def test_copy_isolation_prevents_client_mutation(self):
        data = attachment()
        first = data.preview()
        first['rows'][0]['issues'].append('external mutation')
        first['rows'][0]['baseSpend'] = 999
        first['notices'].clear()
        second = data.preview()
        self.assertEqual(second['rows'][0]['baseSpend'], 10.01)
        self.assertNotIn('external mutation', second['rows'][0]['issues'])
        self.assertTrue(second['notices'])
        self.assertTrue(second['canCommit'])

    def test_attachment_id_is_idempotent_and_bound_to_main_dataset_and_raw_bytes(self):
        raw = csv_payload([record()])
        first = materials.parse_attachment(raw, 'one.csv', 'data-a')
        same = materials.parse_attachment(raw, 'renamed.csv', 'data-a')
        other_dataset = materials.parse_attachment(raw, 'one.csv', 'data-b')
        other_bytes = materials.parse_attachment(raw + b'\n', 'one.csv', 'data-a')
        self.assertEqual(first.attachment_id, same.attachment_id)
        self.assertNotEqual(first.attachment_id, other_dataset.attachment_id)
        self.assertNotEqual(first.attachment_id, other_bytes.attachment_id)
        self.assertEqual(first.view({})['rows'][0]['rowId'], same.view({})['rows'][0]['rowId'])

    def test_explicit_currency_and_unit_required_on_every_row(self):
        for field, value in [('币种', ''), ('金额单位', ''), ('币种', 'USD'), ('金额单位', '万元')]:
            with self.subTest(field=field, value=value), self.assertRaises(DataError):
                attachment([record(**{field: value})])
        row = attachment([record(**{'币种': '人民币', '金额单位': 'yuan'})]).view({})['rows'][0]
        self.assertEqual((row['currency'], row['amountUnit']), ('CNY', 'yuan'))

    def test_numeric_validation_rejects_ambiguous_units_fractional_counts_and_nonfinite(self):
        for value in ['-1', '1.001', 'NaN', 'Infinity', '1e2', '1,000', '¥10', '1万', '一百']:
            with self.subTest(value=value), self.assertRaises(DataError):
                attachment([record(**{'基础消耗': value})])
        for value in ['-1', '1.5', '1e2', 'NaN']:
            with self.subTest(value=value), self.assertRaises(DataError):
                attachment([record(**{'曝光次数': value})])
        for value in ['0', '-1', '53-56', '2.0']:
            with self.subTest(value=value), self.assertRaises(DataError):
                attachment([record(**{'来源行': value})])

    def test_large_numeric_presentation_cannot_silently_lose_cents(self):
        with self.assertRaisesRegex(DataError, '准确核对的金额范围'):
            attachment([record(**{'基础消耗': '999999999999999.99'})])
        # Each row can be represented to its original cents; their subtotal
        # cannot. Reject before a valid-looking preview can be committed.
        records = [record(**{'素材ID': 'large-1', '基础消耗': '40000000000000.01', '追投消耗': '0'}),
                   record(**{'素材ID': 'large-2', '基础消耗': '40000000000000', '追投消耗': '0'}),
                   record(**{'素材ID': 'large-3', '基础消耗': '40000000000000', '追投消耗': '0'})]
        with self.assertRaisesRegex(DataError, '准确核对的金额范围'):
            attachment(records)

    def test_each_currency_field_exceeding_js_safe_integer_cents_is_rejected(self):
        for field in ['基础消耗', '追投消耗', '看后搜成交金额', '归因成交金额']:
            with self.subTest(field=field), self.assertRaisesRegex(DataError, '准确核对的金额范围'):
                attachment([record(**{field: '90071992547409.92'})])

    def test_derived_cost_exceeding_js_safe_integer_cents_is_rejected(self):
        with self.assertRaisesRegex(DataError, '行费用合计.*准确核对的金额范围'):
            attachment([record(**{'基础消耗': '50000000000000', '追投消耗': '50000000000000'})])

    def test_complete_eligible_subtotal_protects_all_search_subsets(self):
        records = [record(**{'素材ID': 'select-1', '素材名称': 'choose',
                            '基础消耗': '40000000000000.01', '追投消耗': '0'}),
                   record(**{'素材ID': 'select-2', '素材名称': 'choose',
                            '基础消耗': '40000000000000', '追投消耗': '0'}),
                   record(**{'素材ID': 'select-3', '素材名称': 'choose',
                            '基础消耗': '40000000000000', '追投消耗': '0'}),
                   record(**{'素材ID': 'other', '素材名称': 'other',
                            '基础消耗': '0.01', '追投消耗': '0'})]
        with self.assertRaisesRegex(DataError, '附件可核对费用小计.*准确核对的金额范围'):
            attachment(records)

    def test_safe_integer_cap_does_not_remove_float_roundtrip_validation(self):
        # Within integer-cent range, the displayed float can still lose a cent.
        with self.assertRaisesRegex(DataError, '按分准确显示'):
            attachment([record(**{'基础消耗': '90071992547409.91', '追投消耗': '0'})])
        view = attachment([record(**{'基础消耗': '90071992547409.90', '追投消耗': '0'})]).view({})
        self.assertEqual(str(view['totals']['knownCostSubtotal']), '90071992547409.9')

    def test_unknown_enum_required_text_and_overlong_field_fail(self):
        for change in [{'平台': ''}, {'账户或来源范围': ''}, {'投放工具': ''}, {'来源表': ''},
                       {'费用关系': '可能已含'}, {'覆盖状态': '看起来完整'},
                       {'素材名称': 'x' * 301}, {'缺口说明': 'x' * 1001}, {'素材ID': 'bad\x00id'}]:
            with self.subTest(change=change), self.assertRaises(DataError):
                attachment([record(**change)])

    def test_dates_are_valid_and_naive_time_is_not_assigned_timezone(self):
        for change in [{'期间开始': '2026-02-30'}, {'期间结束': '2026/10/07'},
                       {'期间结束': '2026-09-30'}, {'发布时间': '2026-13-01'},
                       {'数据截止': ''}, {'数据截止': '2026-10-08T09:00:00'}]:
            with self.subTest(change=change), self.assertRaises(DataError):
                attachment([record(**change)])
        row = attachment([record(**{'发布时间': '', '数据截止': '2026-10-08'})]).view({})['rows'][0]
        self.assertIsNone(row['publishedAt'])
        self.assertEqual(row['dataAsOf'], '2026-10-08')

    def test_cutoff_date_cannot_claim_full_coverage_before_period_end(self):
        for cutoff in ['2026-10-04', '2026-10-06T23:30:00-12:00']:
            with self.subTest(cutoff=cutoff), self.assertRaisesRegex(DataError, '改为部分覆盖'):
                attachment([record(**{'数据截止': cutoff})])
        row = attachment([record(**{'覆盖状态': '部分覆盖', '缺口说明': '截止仍在期间内',
                                     '数据截止': '2026-10-04'})]).view({})['rows'][0]
        self.assertFalse(row['eligible'])
        # Retain the source date instead of converting this to the previous
        # UTC day; reporting periods have no inferred timezone.
        row = attachment([record(**{'数据截止': '2026-10-07T00:30:00+14:00'})]).view({})['rows'][0]
        self.assertTrue(row['eligible'])
        self.assertEqual(row['dataAsOf'], '2026-10-07T00:30:00+14:00')

    def test_cutoff_before_period_start_rejected_even_for_partial_coverage(self):
        for coverage in ['已覆盖', '部分覆盖', '待核对']:
            with self.subTest(coverage=coverage), self.assertRaisesRegex(DataError, '早于期间开始'):
                attachment([record(**{'覆盖状态': coverage, '缺口说明': '合成说明', '数据截止': '2026-09-30'})])

    def test_publication_after_period_start_preserves_row_but_excludes_cost(self):
        view = attachment([record(**{'发布时间': '2026-10-02'})]).view({})
        row = view['rows'][0]
        self.assertTrue(row['publishedAfterPeriodStart'])
        self.assertEqual(row['identityStatus'], 'complete')
        self.assertEqual(row['totalCost'], 12.03)
        self.assertFalse(row['eligible'])
        self.assertIn('发布时间晚于', ' '.join(row['issues']))
        self.assertEqual(view['counts']['publicationConflictRows'], 1)
        self.assertIsNone(view['totals']['knownCostSubtotal'])

    def test_reordered_trimmed_headers_and_gb18030_are_supported(self):
        headers = [' ' + header + ' ' for header in reversed(materials.HEADER)]
        raw = csv_payload([record()], headers=headers, encoding='gb18030')
        row = materials.parse_attachment(raw, 'example.csv', 'data-a').view({})['rows'][0]
        self.assertEqual(row['creativeId'], 'c-1')
        self.assertEqual(row['totalCost'], 12.03)

    def test_missing_unknown_duplicate_and_ragged_columns_fail_closed(self):
        for headers in [materials.HEADER[:-1], materials.HEADER + ['额外隐藏费用'],
                        [*materials.HEADER[:-1], ' 币种 '], ['x'] * 41]:
            with self.subTest(headers=headers), self.assertRaises(DataError):
                materials.parse_attachment(csv_payload([record()], headers=headers), 'bad.csv', 'data-a')
        raw = csv_payload([record()])
        first, second = raw.decode('utf-8-sig').splitlines()
        for malformed in [first + '\n' + second + ',extra\n', first + '\n' + ','.join(second.split(',')[:-1]) + '\n']:
            with self.subTest(malformed=malformed[-60:]), self.assertRaises(DataError):
                materials.parse_attachment(malformed.encode(), 'bad.csv', 'data-a')

    def test_xlsx_first_sheet_and_native_dates_are_supported(self):
        raw = xlsx_payload([record(**{'期间开始': datetime(2026, 10, 1),
                                     '期间结束': datetime(2026, 10, 7), '发布时间': datetime(2026, 9, 20),
                                     '数据截止': datetime(2026, 10, 8), '基础消耗': 10.01,
                                     '追投消耗': 2, '曝光次数': 100, '来源行': 53})], second_sheet=True)
        view = materials.parse_attachment(raw, 'example.xlsx', 'data-a').view({})
        self.assertEqual(len(view['rows']), 1)
        self.assertEqual(view['rows'][0]['periodStart'], '2026-10-01')
        self.assertEqual(view['rows'][0]['dataAsOf'], '2026-10-08')
        self.assertEqual(view['totals']['knownCostSubtotal'], 12.01)

    def test_xlsx_formula_not_used_as_cached_data_or_source_title(self):
        for field in ['基础消耗', '素材名称', '来源表']:
            with self.subTest(field=field), self.assertRaises(DataError):
                materials.parse_attachment(xlsx_payload([record(**{field: '=1+1'})]), 'formula.xlsx', 'data-a')
        with self.assertRaises(DataError):
            materials.parse_attachment(b'not a workbook', 'broken.xlsx', 'data-a')

    def test_xlsx_underreported_dimension_does_not_hide_records(self):
        original = xlsx_payload([record(), record(**{'素材ID': 'c-2'})])
        modified = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(original)) as source, zipfile.ZipFile(modified, 'w') as target:
            for item in source.infolist():
                raw = source.read(item.filename)
                if item.filename == 'xl/worksheets/sheet1.xml':
                    raw = raw.replace(b'<dimension ref="A1:X3"/>', b'<dimension ref="A1:A1"/>')
                target.writestr(item, raw)
        parsed = materials.parse_attachment(modified.getvalue(), 'dimension.xlsx', 'data-a').view({})
        self.assertEqual(len(parsed['rows']), 2)
        self.assertEqual(parsed['totals']['knownCostSubtotal'], 24.06)

    def test_xlsx_reordered_optional_trailing_empty_cells_are_kept(self):
        headers = [name for name in materials.HEADER if name not in ['发布时间', '归因成交金额']]
        headers.extend(['发布时间', '归因成交金额'])
        raw = xlsx_payload([record(**{'发布时间': '', '归因成交金额': ''})], headers=headers)
        row = materials.parse_attachment(raw, 'optional.xlsx', 'data-a').view({})['rows'][0]
        self.assertIsNone(row['publishedAt'])
        self.assertIsNone(row['attributedRevenue'])

    def test_xlsx_long_numeric_identity_requires_verified_text_source(self):
        for field in ['素材ID', '批次ID', '账户或来源范围', '来源行']:
            for value in [10**15, float(10**16)]:
                with self.subTest(field=field, value=value), self.assertRaisesRegex(DataError, '以文本保存'):
                    materials.parse_attachment(xlsx_payload([record(**{field: value})]), 'identity.xlsx', 'data-a')
        text_record = record(**{'素材ID': '12345678901234567890', '批次ID': '12345678901234567890',
                                '账户或来源范围': '12345678901234567890', '来源行': str(10**15)})
        for raw, filename in [(csv_payload([text_record]), 'identity.csv'),
                              (xlsx_payload([text_record]), 'identity.xlsx')]:
            row = materials.parse_attachment(raw, filename, 'data-a').view({})['rows'][0]
            self.assertEqual(row['creativeId'], '12345678901234567890')
            self.assertEqual(row['namespace'], '12345678901234567890')
            self.assertEqual(row['sourceRow'], 10**15)

    def test_overlap_sweep_marks_nested_and_chain_intervals_but_not_other_tools(self):
        records = [record(**{'期间开始': '2026-10-01', '期间结束': '2026-10-10'}),
                   record(**{'批次ID': 'b-2', '期间开始': '2026-10-02', '期间结束': '2026-10-03'}),
                   record(**{'批次ID': 'b-3', '期间开始': '2026-10-09', '期间结束': '2026-10-12'}),
                   record(**{'批次ID': 'b-4', '期间开始': '2026-10-12', '期间结束': '2026-10-15'}),
                   record(**{'投放工具': '另一个工具'})]
        view = attachment(records).view({})
        self.assertEqual([r['conflictCandidate'] for r in view['rows']], [True, True, True, True, False])
        self.assertEqual(view['totals']['eligibleRows'], 1)

    def test_file_limits_empty_data_and_unsafe_filename_rejected(self):
        for raw, name, dataset_id in [(b'', 'empty.csv', 'data-a'),
                                       (b'x' * (materials.MAX_BYTES + 1), 'big.csv', 'data-a'),
                                       (csv_payload([record()]), '../file.csv', 'data-a'),
                                       (csv_payload([record()]), 'file.xls', 'data-a'),
                                       (csv_payload([record()]), 'file.csv', '')]:
            with self.subTest(name=name, length=len(raw)), self.assertRaises(DataError):
                materials.parse_attachment(raw, name, dataset_id)
        with self.assertRaises(DataError):
            materials.parse_attachment(csv_payload([record()] * (materials.MAX_ROWS + 1)), 'many.csv', 'data-a')

    def test_failure_and_success_perform_no_external_writes_or_network_calls(self):
        raw = csv_payload([record()])
        previous = attachment()
        before = copy.deepcopy(previous.preview())
        with patch('builtins.open', side_effect=AssertionError('unexpected filesystem access')), \
             patch('socket.socket', side_effect=AssertionError('unexpected network access')):
            parsed = materials.parse_attachment(raw, 'memory.csv', 'data-a')
            self.assertEqual(parsed.view({})['totals']['knownCostSubtotal'], 12.03)
            with self.assertRaises(DataError):
                materials.parse_attachment(csv_payload([record(**{'基础消耗': '-3'})]), 'invalid.csv', 'data-a')
        self.assertEqual(previous.preview(), before)


if __name__ == '__main__':
    unittest.main()
