"""Structural review of a captured TSV, without activating its history.

Only periods, known tool labels, source-row identifiers and counts leave this
module. Numeric cells are inspected in memory for presence/format/display-zero;
their values and any unrecognized source strings are never returned. No I/O,
metric aggregation, model calls, persistence or data mutations occur here.
"""
from __future__ import annotations

import copy
import csv
import hashlib
import io
from collections import Counter, defaultdict

from core import DataError
from period_data import HEADER, MAPPING, PRECISION, TOOLS, TOTAL_LABELS, _display_decimal, _period


MAX_BYTES = 15 * 1024 * 1024
MAX_ROWS = 100001  # Includes the header; same bound as the weekly adapter.
METRIC_FIELDS = {field: column for field, column in MAPPING.items() if field not in ('period', 'channel')}


def _source_ids(rows):
    if not isinstance(rows, (list, tuple)):
        raise DataError('核验范围须为来源行列表。')
    ids = []
    for row in rows:
        identifier = row.get('source_row') if isinstance(row, dict) else row
        if isinstance(identifier, bool) or not isinstance(identifier, int) or identifier < 2:
            raise DataError('核验范围须包含有效来源行号，不能创建新的来源行。')
        ids.append(identifier)
    if len(ids) != len(set(ids)):
        raise DataError('核验范围不能重复来源行。')
    return set(ids)


def review_snapshot(raw, data, *, scope_rows=None, scope=None):
    """Review all captured structure against the unchanged active root data.

    ``data`` is the complete loaded weekly dataset. ``scope_rows`` can contain
    its filtered row dictionaries or their source-row integers; an empty list
    means an empty current filter. ``None`` means the root range. If a nonempty
    ``scope`` is supplied, its row IDs must match that validated dataset filter.
    """
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_BYTES:
        raise DataError('核验快照须为非空且不超过15MB的TSV。')
    if getattr(data, 'source', None) != 'feishu_snapshot':
        raise DataError('原始快照核验仅支持当前已加载的飞书周报快照。')
    provenance = getattr(data, 'provenance', None)
    raw_hash = hashlib.sha256(raw).hexdigest()
    if not isinstance(provenance, dict) or raw_hash != provenance.get('rawFileSha256'):
        raise DataError('原始快照版本与当前已加载数据不一致，未执行历史核验。')
    active_ids = _source_ids(data.rows)
    if getattr(data, 'scope', {}) or active_ids != _source_ids(provenance.get('sourceRows', [])):
        raise DataError('核验须使用完整已加载根数据，当前筛选应通过独立范围参数提供。')
    current_ids = active_ids if scope_rows is None else _source_ids(scope_rows)
    if not current_ids <= active_ids:
        raise DataError('当前核验筛选不能包含未纳入计算的历史来源行。')
    scope = {} if scope is None else scope
    if not isinstance(scope, dict) or set(scope) - {'start', 'end', 'channel', 'product'}:
        raise DataError('原始快照核验筛选字段无效。')
    if scope:
        expected = _source_ids(data.filtered(scope).rows)
        if expected != current_ids:
            raise DataError('核验筛选范围与对应来源行不一致。')
    year = getattr(data, '_year', None)
    if not isinstance(year, int) or isinstance(year, bool) or not 1900 <= year <= 2100:
        raise DataError('快照核验需要已明确的源统计年份，不能推测历史年份。')
    try:
        source_rows = list(csv.reader(io.StringIO(raw.decode('utf-8-sig')), delimiter='\t', strict=True))
    except (UnicodeDecodeError, csv.Error):
        raise DataError('核验快照须为有效UTF-8 TSV。')
    if not source_rows or [cell.strip() for cell in source_rows[0]] != HEADER:
        raise DataError('核验快照表头与已核验19列结构不一致。')
    if len(source_rows) > MAX_ROWS:
        raise DataError('核验快照超过100,000行明细。')
    if any(identifier >= len(source_rows) + 1 for identifier in active_ids):
        raise DataError('已加载数据的来源行超出原始快照，未执行历史核验。')

    rows, issues, issues_by_id, period_groups, detail_groups = [], [], {}, defaultdict(list), defaultdict(list)

    def add_issue(kind, identifiers, message, *, field=None):
        identifier = ':'.join([kind, field or 'row', ','.join(str(i) for i in identifiers)])
        if identifier not in issues_by_id:
            item = dict(id=identifier, type=kind, sourceRows=sorted(identifiers), message=message)
            if field:
                item['field'] = field
            issues.append(item)
            issues_by_id[identifier] = item
        return identifier

    for source_row, cells in enumerate(source_rows[1:], 2):
        included = source_row in active_ids
        in_scope = source_row in current_ids
        blank = not any(cell.strip() for cell in cells)
        record = dict(sourceRow=source_row, rowKind='blank', tool=None, summaryLabel=None,
                      period=None, includedInCalculation=included, inCurrentScope=in_scope,
                      verificationStatus='blank', duplicateCandidate=False, formatValid=True,
                      metricCells={}, issueIds=[])
        if blank:
            if included:
                raise DataError('已纳入计算的来源行为空，原始版本与根数据结构不一致。')
            rows.append(record)
            continue
        if len(cells) != len(HEADER):
            record['issueIds'].append(add_issue('column_count', [source_row], '来源行列数不等于已核验的19列。'))
        period_text = cells[1].strip() if len(cells) > 1 else ''
        tool_text = cells[2].strip() if len(cells) > 2 else ''
        if tool_text in TOOLS:
            record.update(rowKind='tool_detail', tool=tool_text,
                          verificationStatus='included' if included else 'captured_not_verified')
        elif tool_text in TOTAL_LABELS:
            record.update(rowKind='summary', summaryLabel=tool_text, verificationStatus='excluded_summary')
        else:
            record.update(rowKind='unrecognized', verificationStatus='unrecognized')
            record['issueIds'].append(add_issue('unrecognized_tool', [source_row],
                                               '工具或汇总标签未识别；原文不回显，不猜测所属工具。'))
        try:
            start, end = _period(period_text, year)
            record['period'] = dict(start=start, end=end, label=f'{start} – {end}')
            period_groups[(start, end)].append(record)
            if record['rowKind'] == 'tool_detail':
                detail_groups[(start, end, record['tool'])].append(record)
        except DataError:
            record['issueIds'].append(add_issue('invalid_period', [source_row],
                                               '周期缺失或不符合原生连续7天格式；不沿用邻行，也不回显无效原文。', field='period'))
        for field, column in METRIC_FIELDS.items():
            if len(cells) != len(HEADER):
                state = 'invalid_format'
            else:
                try:
                    value, _ = _display_decimal(cells[column], percent=field == 'productExposureRate')
                    state = 'missing' if value is None else 'zero_displayed' if value == 0 else 'present'
                except DataError:
                    state = 'invalid_format'
                    record['issueIds'].append(add_issue('invalid_metric_format', [source_row],
                                                       '指标展示格式无法按已核验列定义解析；未猜测单位或补零。', field=field))
            record['metricCells'][field] = state
        record['formatValid'] = not record['issueIds']
        if included and (record['rowKind'] != 'tool_detail' or not record['formatValid']):
            raise DataError('已纳入计算的来源行与根数据结构不一致，未执行历史核验。')
        rows.append(record)

    by_source_row = {record['sourceRow']: record for record in rows}
    for root_row in data.rows:
        observed = by_source_row[root_row['source_row']]
        if (observed['tool'] != root_row.get('channel') or observed['period'] is None
                or observed['period']['start'] != root_row.get('period_start')
                or observed['period']['end'] != root_row.get('period_end')):
            raise DataError('已加载数据的期间或工具与原始来源行不一致。')

    duplicates = []
    for (start, end, tool), group in sorted(detail_groups.items()):
        if len(group) <= 1:
            continue
        identifiers = [record['sourceRow'] for record in group]
        issue_id = add_issue('duplicate_period_tool_candidate', identifiers,
                             '规范期间与工具重复，整组保留待核对；不判断哪行属于其他期间，不自动去重。')
        for record in group:
            record['duplicateCandidate'] = True
            record['issueIds'].append(issue_id)
        duplicates.append(dict(period=dict(start=start, end=end, label=f'{start} – {end}'), tool=tool,
                               sourceRows=identifiers, includedRows=sorted(active_ids & set(identifiers)),
                               scopeRows=sorted(current_ids & set(identifiers))))

    matrix = []
    for (start, end), period_rows in sorted(period_groups.items()):
        tools = []
        for tool in TOOLS:
            group = detail_groups.get((start, end, tool), [])
            metric_coverage = {}
            for field in METRIC_FIELDS:
                states = Counter(record['metricCells'].get(field, 'invalid_format') for record in group)
                metric_coverage[field] = dict(present=states['present'], zeroDisplayed=states['zero_displayed'],
                                              knownRows=states['present'] + states['zero_displayed'],
                                              missing=states['missing'], invalidFormat=states['invalid_format'], totalRows=len(group))
            tools.append(dict(tool=tool, status='present' if group else 'not_present',
                              sourceRows=[record['sourceRow'] for record in group],
                              includedRows=[record['sourceRow'] for record in group if record['includedInCalculation']],
                              scopeRows=[record['sourceRow'] for record in group if record['inCurrentScope']],
                              duplicateCandidate=any(record['duplicateCandidate'] for record in group),
                              formatIssueRows=[record['sourceRow'] for record in group if not record['formatValid']],
                              metricCoverage=metric_coverage))
        matrix.append(dict(period=dict(start=start, end=end, label=f'{start} – {end}'),
                           sourceRows=[record['sourceRow'] for record in period_rows],
                           summaryRows=[record['sourceRow'] for record in period_rows if record['rowKind'] == 'summary'],
                           unrecognizedRows=[record['sourceRow'] for record in period_rows if record['rowKind'] == 'unrecognized'],
                           tools=tools))
    counts = dict(capturedRows=len(source_rows), dataRows=len(rows),
                  blankRows=sum(record['rowKind'] == 'blank' for record in rows),
                  toolDetailRows=sum(record['rowKind'] == 'tool_detail' for record in rows),
                  summaryRows=sum(record['rowKind'] == 'summary' for record in rows),
                  unrecognizedRows=sum(record['rowKind'] == 'unrecognized' for record in rows),
                  validPeriods=len(matrix), includedRows=len(active_ids), scopeRows=len(current_ids),
                  notVerifiedDetailRows=sum(record['rowKind'] == 'tool_detail' and not record['includedInCalculation'] for record in rows),
                  formatIssueRows=sum(not record['formatValid'] for record in rows), duplicateGroups=len(duplicates))
    return dict(schemaVersion='1.0', kind='snapshot_structure_review', datasetId=data.dataset_id,
                rawSha256=raw_hash, activeSourceRows=sorted(active_ids), scopeSourceRows=sorted(current_ids),
                scope=copy.deepcopy(scope), source=dict(title=provenance.get('title'), url=provenance.get('url'),
                                                      capturedAt=provenance.get('capturedAt'), precision=PRECISION),
                inspectedMetricFields=list(METRIC_FIELDS), counts=counts, matrix=matrix, rows=rows,
                duplicateCandidates=duplicates, issues=issues,
                capturedPeriodBounds=dict(start=matrix[0]['period']['start'], end=max(item['period']['end'] for item in matrix))
                if matrix else None,
                currentCalculationUnchanged=True,
                capabilities=dict(activateHistory=False, trend=False, creativeBreakdown=False),
                limitations=[
                    '只核验原始采集结构；可解析历史不等于已核验或已进入经营计算。',
                    '源中未出现某工具仅标not_present，不能推断漏报、未投或零消耗。',
                    'zero_displayed仅表示源表展示零；底层精确值未知，缺失不补零。',
                    '重复期间与工具整组保留待核对，不自动修正周期或去重。',
                    '仅检查八项已映射指标的展示格式；环比列未纳入核验或趋势计算。',
                    '未输出金额、曝光、成交或比率值，也未新增素材、批次或因果归因数据。',
                ])
