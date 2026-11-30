"""Runtime evidence maps and arithmetic-only human budget drafts.

No model calls, ad mutations, private-file reads or persistence are performed.
"""
from __future__ import annotations

import hashlib
import math
import re
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from core import DataError


MANUAL_INDEX = [
    ('rules', '比赛规则核验', 'docs/01_比赛规则与内部资源核验.md'),
    ('business', '集团业务与接口调研', 'docs/02_集团业务与数据接口.md'),
    ('methods', '论文与开源调研', 'docs/03_论文与开源技术调研.md'),
    ('validation', '真实报表验证方案', 'docs/07_真实报表业务验证方案.md'),
    ('meeting', '周会需求核验', 'docs/08_周会需求核验与产品差距.md'),
    ('snapshot', '真实源表接入说明', 'docs/10_真实源表接入说明.md'),
    ('calibration', '需求与算法校准', 'docs/11_需求与算法校准.md'),
]


def _id(kind, value):
    return kind + ':' + hashlib.sha256(str(value).encode()).hexdigest()[:16]


def knowledge_graph(data):
    """Build typed non-causal structure edges from this exact Dataset view."""
    summary = data.summary()
    rows = data.rows
    provenance = summary.get('provenance', {})
    root_evidence = data.evidence()
    nodes, edges, by_id = [], [], {}
    truncated = False

    def evidence(subset, *, origin='runtime_dataset'):
        ids = sorted({r['source_row'] for r in subset if isinstance(r.get('source_row'), int)})
        result = dict(datasetId=data.dataset_id, source=data.source, scope=dict(data.scope),
                    url=provenance.get('url'), title=provenance.get('title', data.filename),
                    sourceRows=ids[:1000], sourceRowCount=len(ids),
                    sourceRowsComplete=len(ids) <= 1000,
                    rowLineageAvailable=bool(ids), matchedRows=len(subset), origin=origin,
                    precision=provenance.get('precision', 'source_reported'),
                    granularity=summary.get('granularity', provenance.get('granularity', 'daily')))
        if origin.startswith('manual'):
            result.update(datasetId=None, source=None, scope={}, url=None,
                          title='人工主题索引', precision=None, granularity=None)
        return result

    def node(identifier, kind, label, subset, text, **attributes):
        nonlocal truncated
        if identifier in by_id:
            return identifier
        if len(nodes) >= 300:
            truncated = True
            return None
        item = dict(id=identifier, type=kind, label=str(label), summary=text, evidence=evidence(subset), **attributes)
        nodes.append(item)
        by_id[identifier] = item
        return identifier

    def edge(source, target, kind, label, subset, *, status='runtime_structure'):
        nonlocal truncated
        if source not in by_id or target not in by_id:
            return
        identifier = _id('edge', (source, target, kind))
        if any(e['id'] == identifier for e in edges):
            return
        if len(edges) >= 900:
            truncated = True
            return
        edges.append(dict(id=identifier, source=source, target=target, type=kind, label=label,
                          causal=False, status=status, evidence=evidence(subset, origin=status)))

    source_id = node(_id('source', provenance.get('url') or data.filename),
                     'source_document' if provenance.get('url') else 'data_source',
                     provenance.get('title') or data.filename, rows,
                     '当前快照的来源文档；不代表正文已自动解析或API已同步。' if provenance.get('url')
                     else '当前数据文件或合成演示来源；没有可验证的文档正文血缘。',
                     status='captured_snapshot_source' if provenance.get('url') else data.source)
    table_id = node('dataset:' + data.dataset_id, 'report_table',
                    '已采集周报明细' if data.source == 'feishu_snapshot' else '当前事实表', rows,
                    '仅表示当前筛选范围的报告结构，不表示业务因果或自动完成全库理解。',
                    metrics=summary.get('kpis', {}), status='runtime_structure')
    edge(source_id, table_id, 'contains_report', '提供当前报表快照', rows)

    periods, products, platforms, tools = (defaultdict(list) for _ in range(4))
    for row in rows:
        bounds = (row.get('period_start') or row.get('date'), row.get('period_end') or row.get('date'))
        if bounds[0] and bounds[1]:
            periods[bounds].append(row)
        products[row.get('product', '未标注')].append(row)
        tools[row.get('channel', '未标注')].append(row)
        if row.get('platform'):
            platforms[row['platform']].append(row)
    for bounds, subset in sorted(periods.items()):
        pid = node(_id('period', bounds), 'period', ' – '.join(bounds), subset,
                   '源记录的完整统计期间，未将周汇总拆为每日事实。', start=bounds[0], end=bounds[1])
        edge(table_id, pid, 'contains_period', '覆盖统计期间', subset)
    for name, subset in sorted(products.items()):
        pid = node(_id('product', name), 'product', name, subset,
                   '当前已采集记录中的商品维度，不代表集团全部产品。')
        edge(table_id, pid, 'reports_product', '记录商品', subset)
    for name, subset in sorted(platforms.items()):
        pid = node(_id('platform', name), 'platform', name, subset,
                   '当前源表适配器保留的平台映射，关系不代表增量归因。', status='source_adapter_mapping')
        for tool, tool_rows in sorted(tools.items()):
            associated = [r for r in tool_rows if r.get('platform') == name]
            if associated:
                tid = node(_id('tool', tool), 'tool', tool, tool_rows,
                           '当前已采集记录中的投流工具，未判定其预算优先级。')
                edge(pid, tid, 'mapped_platform_tool', '映射投流工具', associated, status='source_adapter_mapping')
    for name, subset in sorted(tools.items()):
        tid = node(_id('tool', name), 'tool' if data.source == 'feishu_snapshot' else 'channel', name, subset,
                   '当前记录中的投流维度；此结构边不表示带来成交或应增加预算。')
        edge(table_id, tid, 'reports_tool', '记录投流工具' if data.source == 'feishu_snapshot' else '记录渠道', subset)

    revenue_label = provenance.get('revenueLabel', '报表归因成交金额')
    contract = summary.get('contract', {})
    money_unit = 'CNY元' if contract.get('currency') == 'CNY' and contract.get('amountUnit') == 'yuan' else '金额单位未确认'
    metric_specs = [
        ('spend', '消耗', money_unit), ('impressions', '加热曝光' if data.source == 'feishu_snapshot' else '曝光', '次'),
        ('revenue', revenue_label, money_unit), ('orders', '订单数', '笔'), ('clicks', '点击数', '次'),
    ]
    if data.source == 'feishu_snapshot':
        metric_specs += [('reportedCpm', '源表CPM', 'CNY元/千次'),
                         ('productExposurePeople', '源表商品曝光人数', '源表人数口径'),
                         ('productExposureCost', '源表商品曝光成本', 'CNY元'),
                         ('productExposureRate', '源表商品曝光率', '比例'),
                         ('reportedSearchRoi', '源表带搜ROI', '源表比率')]
    available_rows, missing_metrics = {}, []
    for field, label, unit in metric_specs:
        present = [r for r in rows if r.get(field) is not None]
        missing = [r for r in rows if r.get(field) is None]
        available_rows[field] = len(present)
        if present:
            mid = node('metric:' + field, 'metric', label, present,
                       '由当前源记录提供；人数、成本和源比率无合法多行汇总规则时保持未知。',
                       metrics=dict(field=field, unit=unit, availableRows=len(present), totalRows=len(rows),
                                    aggregateValue=summary.get('kpis', {}).get(field)), status='source_field')
            edge(table_id, mid, 'records_metric', '提供指标', present)
            for name, subset in sorted(tools.items()):
                metric_rows = [r for r in subset if r.get(field) is not None]
                if metric_rows:
                    edge(_id('tool', name), mid, 'records_metric', '记录该指标', metric_rows)
        if missing or not rows:
            missing_metrics.append(field)
            mid = node('missing:' + field, 'missing_metric', label + '缺失', missing,
                       '缺失不是零；已知小计不能替代完整总计。',
                       metrics=dict(field=field, missingRows=len(missing), totalRows=len(rows)), status='observed_missing')
            edge(table_id, mid, 'missing_value', '缺少部分或全部指标', missing)

    if data.source == 'feishu_snapshot':
        for field, label in [('creative_id', '素材身份与类型'), ('followup_spend', '基础／追投及批次'),
                             ('natural_flow', '自然流量与带搜窗口')]:
            if not rows or not any(r.get(field) is not None for r in rows):
                mid = node('gap:' + field, 'missing_dimension', label, rows,
                           '当前行结构未提供该复盘维度；这是字段覆盖检查，不是已识别业务原因。', status='schema_gap')
                edge(table_id, mid, 'missing_dimension', '当前结构未覆盖', rows)
        computed = node('metric:searchRoi', 'metric', '展示金额重算带搜比率', rows,
                        '仅在带搜成交完整且消耗非零时用展示值相除；不等于原表隐藏精度比率、利润或因果增量。',
                        metrics=dict(field='searchRoi', aggregateValue=summary.get('kpis', {}).get('searchRoi'),
                                     formula='完整带搜成交展示值合计÷消耗展示值合计'), status='derived_arithmetic')
        for field in ('spend', 'revenue'):
            if 'metric:' + field in by_id:
                edge('metric:' + field, computed, 'formula_input', '作为重算分子或分母', rows)

    for identifier, label, path in MANUAL_INDEX:
        nid = node('index:' + identifier, 'document_index', label, [],
                   '人工维护的项目文档索引；未自动读取该文档正文，不能声称全库理解。',
                   status='manual_index', path=path)
        if nid:
            by_id[nid]['evidence'].update(origin='manual_local_index', localPath=path, url=None,
                                          title=label, datasetId=None, source=None, scope={})
    for identifier, label in [('creative_review', '优先验证素材与追投复盘'),
                              ('search_coverage', '优先验证带搜口径和覆盖')]:
        nid = node('need:' + identifier, 'business_need', label, [],
                   '依据人工周会核验提出的产品优先级，尚无业务验收或收益结论。', status='manual_index')
        if nid:
            by_id[nid]['evidence'].update(origin='manual_need_index', localPath='docs/08_周会需求核验与产品差距.md', url=None,
                                          title='周会需求核验的人工索引', datasetId=None, source=None, scope={})
            edge('index:meeting', nid, 'manually_indexes_topic', '人工标注待验证需求', [], status='manual_index')
    return dict(datasetId=data.dataset_id, rootDatasetId=data.dataset_id, source=data.source,
                scope=dict(data.scope), provenance=provenance, evidence=root_evidence,
                nodes=nodes, edges=edges,
                coverage=dict(rows=len(rows), periods=len(periods), products=len(products), platforms=len(platforms),
                              tools=len(tools), sourceRows=evidence(rows)['sourceRows'], missingMetrics=missing_metrics,
                              availableMetricRows=available_rows,
                              manualIndexCount=sum(n['type'] == 'document_index' for n in nodes),
                              manualIndexExpectedCount=len(MANUAL_INDEX),
                              graphTruncated=truncated, fullDocumentUnderstanding=False,
                              causalInference=False, sourcePrecision=provenance.get('precision', 'source_reported')),
                limitations=['所有边为来源、结构、字段或人工索引关系，均非因果关系。',
                             '图谱仅运行时生成，不写企业数值到项目；人工索引不代表全文自动解析。'])


def _cents(value, label, *, positive=False):
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise DataError(label + '须为明确金额。')
    text = str(value).strip()
    if len(text) > 20 or not re.fullmatch(r'\d+(?:\.\d{1,2})?', text):
        raise DataError(label + '须为非负、最多两位小数的人民币元金额。')
    try:
        number = Decimal(text)
    except InvalidOperation:
        raise DataError(label + '格式无效。')
    if not number.is_finite() or number > Decimal('1000000000') or (positive and number <= 0):
        raise DataError(label + '须在允许金额范围内，总预算须大于零。')
    return int(number * 100)


def _planning_text(value, label, limit, *, multiline=False):
    if not isinstance(value, str) or len(value) > limit:
        raise DataError(f'{label}须为不超过{limit}字的文字，可留空。')
    if any((ord(char) < 32 and not (multiline and char == '\n')) or ord(char) == 127 for char in value):
        raise DataError(label + '不能包含控制字符。')
    return value.strip()


def _planning(payload):
    """Validate human planning context; an empty target is never source time."""
    if not isinstance(payload, dict) or set(payload) - {'targetPeriod', 'objective', 'basisNote', 'reviewOwner'}:
        raise DataError('planning须为仅含targetPeriod/objective/basisNote/reviewOwner的对象。')
    result = dict(targetPeriod=None,
                  objective=_planning_text(payload.get('objective', ''), '草案目标', 180),
                  basisNote=_planning_text(payload.get('basisNote', ''), '起草依据', 1000, multiline=True),
                  reviewOwner=_planning_text(payload.get('reviewOwner', ''), '复核人', 120))
    target = payload.get('targetPeriod')
    if target is None:
        return result
    if not isinstance(target, dict) or set(target) - {'start', 'end'}:
        raise DataError('目标期间须为仅含start/end的对象，未填写可留空。')
    bounds = {}
    for key in ('start', 'end'):
        value = target.get(key, '')
        if not isinstance(value, str):
            raise DataError('目标日期须为YYYY-MM-DD文字或空白。')
        value = value.strip()
        if value:
            try:
                if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
                    raise ValueError()
                date.fromisoformat(value)
            except ValueError:
                raise DataError('目标日期须为有效YYYY-MM-DD。')
        bounds[key] = value
    if bounds['start'] and bounds['end'] and bounds['start'] > bounds['end']:
        raise DataError('目标期间开始日期不能晚于结束日期。')
    result['targetPeriod'] = bounds if any(bounds.values()) else None
    return result


def _constrained_historical_share(channels, total, historical, minimums, caps, fixed):
    """Reserve fixed/minimum cents; distribute only the remainder by weights.

    Iterative cap saturation followed by integer largest remainders gives exact
    cents and deterministic ties. It is a human-selected drafting reference,
    not an efficiency objective, response model or ad execution strategy.
    """
    specified = {channel: fixed.get(channel, minimums.get(channel, 0)) for channel in channels}
    reserved = sum(specified.values())
    if reserved > total:
        raise DataError('固定金额与最低保留额合计超过总预算，无法按历史份额起草。')
    feasible_max = sum(fixed[channel] if channel in fixed else caps.get(channel, total) for channel in channels)
    if feasible_max < total:
        raise DataError('固定金额与可调工具上限合计不足总预算，无法在约束内分配。')
    remaining = total - reserved
    while remaining:
        active = [channel for channel in channels if channel not in fixed
                  and specified[channel] < caps.get(channel, total) and historical[channel] > 0]
        if not active:
            raise DataError('剩余可调工具的历史消耗均为零，无法生成历史份额；请使用人工自定义。')
        weight_total = sum(historical[channel] for channel in active)
        saturated = [channel for channel in active
                     if remaining * historical[channel] >= (caps.get(channel, total) - specified[channel]) * weight_total]
        if saturated:
            for channel in saturated:
                room = caps.get(channel, total) - specified[channel]
                specified[channel] += room
                remaining -= room
            continue
        # No weighted ideal reaches a cap; its rounded-up cent cannot exceed
        # that cap either. Allocate exact floors and then deterministic residue.
        residual = remaining
        for channel in active:
            extra = remaining * historical[channel] // weight_total
            specified[channel] += extra
            residual -= extra
        order = sorted(active, key=lambda channel: (-(remaining * historical[channel] % weight_total), channel))
        for channel in order[:residual]:
            specified[channel] += 1
        remaining = 0
    return specified


def budget_draft(data, payload):
    """Arithmetic checker; never a revenue optimizer or ad execution action."""
    allowed = {'datasetId', 'filters', 'totalBudget', 'mode', 'allocations', 'maxChange', 'limits', 'period', 'planning'}
    if not isinstance(payload, dict) or set(payload) - allowed:
        raise DataError('人工草案请求包含未知字段。')
    if payload.get('datasetId') != data.dataset_id:
        raise DataError('数据版本已变化，请刷新后重新核对预算草案。')
    if data.source != 'feishu_snapshot':
        raise DataError('此人工周报草案只用于已采集飞书周报；不会解锁通用优化。')
    view = data.filtered(payload.get('filters'))
    summary = view.summary()
    if not view.rows:
        raise DataError('当前范围没有周报明细，无法核对人工草案。')
    periods = {(r.get('period_start'), r.get('period_end')) for r in view.rows}
    if len(periods) != 1 or None in next(iter(periods)):
        raise DataError('一次仅核对一个完整源周期间的预算草案。')
    start, end = next(iter(periods))
    period = payload.get('period')
    if period is not None and (not isinstance(period, dict) or set(period) != {'start', 'end'}
                               or period.get('start') != start or period.get('end') != end):
        raise DataError('草案期间须与当前完整源周期相同；不能把周金额当日预算。')
    planning = _planning(payload.get('planning', {}))
    target_period = planning['targetPeriod']
    source_days = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
    target_days = ((date.fromisoformat(target_period['end']) - date.fromisoformat(target_period['start'])).days + 1
                   if target_period and target_period['start'] and target_period['end'] else None)
    comparison_status = ('source_reference' if target_days is None else 'same_duration'
                         if target_days == source_days else 'different_duration')
    contract = summary.get('contract', {})
    if contract.get('currency') != 'CNY' or contract.get('amountUnit') != 'yuan':
        raise DataError('人工草案须先有明确人民币元口径。')
    total = _cents(payload.get('totalBudget'), '总预算', positive=True)
    mode = payload.get('mode')
    if mode not in ('custom', 'historical_share'):
        raise DataError('请明确选择人工自定义或按历史消耗份额起草。')
    channels = sorted({r['channel'] for r in view.rows})
    historical = {}
    for channel in channels:
        values = [r.get('spend') for r in view.rows if r['channel'] == channel]
        if any(v is None or isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0 for v in values):
            raise DataError('源消耗存在缺失或异常，不能自动补零作为预算参考。')
        amount = sum((Decimal(str(v)) for v in values), Decimal(0))
        cents = int((amount * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
        if cents > 9007199254740991:
            raise DataError('源金额超出浏览器安全分币范围。')
        historical[channel] = cents
    historical_total = sum(historical.values())
    if historical_total > 9007199254740991:
        raise DataError('源消耗合计超出浏览器安全分币范围。')
    maximum_change = payload.get('maxChange')
    if maximum_change is not None:
        if isinstance(maximum_change, bool):
            raise DataError('变动提示比例须为0至1之间的数值。')
        try:
            maximum_change = Decimal(str(maximum_change))
        except (InvalidOperation, ValueError):
            raise DataError('变动提示比例无效。')
        if not maximum_change.is_finite() or not 0 <= maximum_change <= 1:
            raise DataError('变动提示比例须为0至1；它是人工提示阈值，不是安全保证。')
    limits = payload.get('limits', [])
    if not isinstance(limits, list) or len(limits) > len(channels):
        raise DataError('工具金额约束须为不重复的已知工具列表。')
    caps, minimums, fixed, declared_channels = {}, {}, {}, set()
    for limit in limits:
        if (not isinstance(limit, dict) or 'channel' not in limit
                or set(limit) - {'channel', 'minAmount', 'maxAmount', 'fixedAmount'}
                or not set(limit) & {'minAmount', 'maxAmount', 'fixedAmount'}):
            raise DataError('工具金额约束须含channel及minAmount/maxAmount/fixedAmount至少一项。')
        channel = limit.get('channel')
        if not isinstance(channel, str) or channel not in channels or channel in declared_channels:
            raise DataError('工具金额约束包含未知或重复工具。')
        declared_channels.add(channel)
        for field, values, label in [('minAmount', minimums, '工具最低保留额'), ('maxAmount', caps, '工具上限'),
                                      ('fixedAmount', fixed, '工具固定金额')]:
            if field in limit:
                values[channel] = _cents(limit[field], label)
        if channel in minimums and channel in caps and minimums[channel] > caps[channel]:
            raise DataError('工具最低保留额不能超过上限。')
        if channel in fixed and (fixed[channel] < minimums.get(channel, 0)
                                 or (channel in caps and fixed[channel] > caps[channel])):
            raise DataError('工具固定金额须处于声明的最低保留额与上限范围内。')
    specified, reasons = {}, {}
    if mode == 'custom':
        allocations = payload.get('allocations')
        if not isinstance(allocations, list) or len(allocations) > len(channels):
            raise DataError('人工自定义须提供allocations列表，空列表表示尚未分配。')
        for allocation in allocations:
            if (not isinstance(allocation, dict) or not {'channel', 'amount'} <= set(allocation)
                    or set(allocation) - {'channel', 'amount', 'reason'}):
                raise DataError('每项人工分配须明确channel与amount，可附reason；不能忽略未知条件。')
            channel = allocation.get('channel')
            if not isinstance(channel, str) or channel not in channels or channel in specified:
                raise DataError('人工分配包含未知或重复工具。')
            specified[channel] = _cents(allocation['amount'], '工具草案金额')
            reasons[channel] = _planning_text(allocation.get('reason', ''), '工具分配理由', 500, multiline=True)
    else:
        if 'allocations' in payload:
            raise DataError('历史份额起草不能混入未声明的自定义分配，请改用custom。')
        specified = _constrained_historical_share(channels, total, historical, minimums, caps, fixed)
    records, violations, review_flags, unassigned, unverified_constraints = [], [], [], [], []
    for channel in channels:
        current = historical[channel]
        assigned = channel in specified
        amount = specified.get(channel)
        change = amount - current if assigned else None
        over_limit = assigned and channel in caps and amount > caps[channel]
        below_minimum = ((amount < minimums[channel]) if assigned else None) if channel in minimums else False
        fixed_mismatch = ((amount != fixed[channel]) if assigned else None) if channel in fixed else False
        change_exceeded = bool(assigned and comparison_status != 'different_duration' and maximum_change is not None and
                               (abs(Decimal(change)) > Decimal(current) * maximum_change))
        reason = reasons.get(channel, '')
        requires_reason = (assigned and amount != current) or channel in declared_channels
        if not assigned:
            unassigned.append(channel)
            if channel in declared_channels:
                unverified_constraints.append(channel)
        if over_limit:
            violations.append(dict(channel=channel, type='absolute_limit_exceeded', amountCents=amount,
                                   limitCents=caps[channel], message='草案金额超过声明的工具上限。'))
        if below_minimum:
            violations.append(dict(channel=channel, type='minimum_limit_not_met', amountCents=amount,
                                   limitCents=minimums[channel], message='草案金额低于声明的最低保留额。'))
        if fixed_mismatch:
            violations.append(dict(channel=channel, type='fixed_amount_mismatch', amountCents=amount,
                                   limitCents=fixed[channel], message='草案金额与声明的固定金额不一致。'))
        if change_exceeded:
            review_flags.append(dict(channel=channel, type='historical_change_threshold_exceeded'))
        records.append(dict(channel=channel, currentSpend=current / 100, currentSpendCents=current,
                            currentShare=current / historical_total if historical_total else None,
                            amount=amount / 100 if assigned else None, amountCents=amount, assigned=assigned,
                            share=amount / total if assigned else None,
                            change=change / 100 if assigned else None, changeCents=change,
                            changeRate=change / current if assigned and current and comparison_status != 'different_duration' else None,
                            changeComparisonStatus=comparison_status,
                            upperLimit=caps[channel] / 100 if channel in caps else None,
                            upperLimitCents=caps.get(channel), overLimit=bool(over_limit),
                            lowerLimit=minimums[channel] / 100 if channel in minimums else None,
                            lowerLimitCents=minimums.get(channel), belowMinimum=below_minimum,
                            fixedAmount=fixed[channel] / 100 if channel in fixed else None,
                            fixedAmountCents=fixed.get(channel), fixedMismatch=fixed_mismatch,
                            reason=reason, requiresReason=requires_reason,
                            reasonMissing=requires_reason and not reason,
                            maxChangeExceeded=change_exceeded))
    allocated = sum(specified.values())
    balance = total - allocated
    warnings = ['人工草案只核对金额，不预测收入、利润或增量，也不执行真实投放。',
                '源消耗为展示约数；草案金额按分计算，不代表源后台金额精度。',
                '历史变动相对源周期消耗，不是相对等比例缩放后的参考预算。',
                '不能凭带搜ROI跨种草／收割泳道自动挪预算；需业务复核目标、固定费用与追投约束。',
                '未声明金额约束不等于实际没有约束；库存、投放授权、合同与审批状态均未验证。']
    if not summary.get('kpis', {}).get('revenueCoverage', {}).get('complete', False):
        warnings.append('源成交覆盖不完整，已知成交小计不能作为整体ROI或预算收益依据。')
    if contract.get('attributionWindow') in ('', '未确认', None) or contract.get('comparable') is not True:
        warnings.append('带搜归因窗口或可比性尚未确认；人工草案不会将其改成可比。')
    if mode == 'historical_share':
        warnings.append('历史消耗份额只是用户显式选择的起草参照，不是算法建议或投放效果最优方案。')
        if declared_channels:
            warnings.append('先保留声明的固定金额与最低保留额，剩余预算按历史消耗权重在上限内分配；不以效果指标排序。')
    if target_days is not None and target_days != source_days:
        warnings.append('目标期与源参考期天数不同，金额及变化百分比不能直接作为强弱或日效率比较；未自动日均化或预测效果。')
    if target_days is None:
        warnings.append('目标期间尚未完整填写；当前变动与比例阈值仅为源周期参考金额演练，不代表已确定目标期。')
    if balance > 0:
        warnings.append('尚有未分配金额，未自动填给任何工具。')
    if balance < 0:
        warnings.append('分配金额超过总预算，须修改后再交业务复核。')
    if unassigned:
        warnings.append('部分工具尚未填写金额；未知分配与明确零预算分开保留。')
    if violations:
        warnings.append('部分金额未满足用户声明的上下限或固定金额。')
    if review_flags:
        warnings.append('部分金额超过历史变动提示阈值，需人工复核；这是软提示，不作为金额约束不通过。')
    if unverified_constraints:
        warnings.append('部分工具声明了金额约束但尚未填写分配，约束是否满足仍未知。')
    balanced = balance == 0 and not unassigned
    arithmetic_ready = balanced and not violations and not unverified_constraints
    planning_missing = []
    for key in ('start', 'end'):
        if not target_period or not target_period[key]:
            planning_missing.append('targetPeriod.' + key)
    for key in ('objective', 'basisNote', 'reviewOwner'):
        if not planning[key]:
            planning_missing.append(key)
    if not arithmetic_ready:
        planning_missing.append('amountConstraints')
    planning_missing.extend('allocations.' + record['channel'] + '.reason' for record in records if record['reasonMissing'])
    warnings.append('复核资料齐备仅表示信息与金额约束可供人工复核；复核人文字不是审批，不代表已批准或允许执行投放。')
    comparison_explanation = (
        '目标期间未完整填写；只演练源期间参考金额与提示阈值。' if comparison_status == 'source_reference' else
        '两期间时长一致；变化比率仅比较名义金额，不证明效率或效果。' if comparison_status == 'same_duration' else
        '两期间时长不同；不计算金额变化比率或历史比例阈值，不自动日均化。')
    return dict(datasetId=data.dataset_id, source=data.source, scope=dict(view.scope), mode=mode,
                status='draft', method='人工预算草案 · 精确分币核对 · 非优化／非强化学习',
                period=[start, end], sourcePeriod=dict(start=start, end=end), targetPeriod=target_period,
                planning=planning, planningReadiness=dict(readyForReview=not planning_missing, missing=planning_missing),
                periodComparison=dict(sourceDays=source_days, targetDays=target_days,
                                      sameDuration=target_days == source_days if target_days is not None else None,
                                      status=comparison_status, explanation=comparison_explanation),
                totalBudget=total / 100, totalBudgetCents=total,
                currentBudget=historical_total / 100, currentBudgetCents=historical_total,
                allocated=allocated / 100, allocatedCents=allocated,
                unallocated=max(balance, 0) / 100, unallocatedCents=max(balance, 0),
                overAllocated=max(-balance, 0) / 100, overAllocatedCents=max(-balance, 0),
                balance=balance / 100, balanceCents=balance, allocations=records,
                maxChange=float(maximum_change) if maximum_change is not None else None,
                checks=dict(budgetWithinTotal=balance >= 0, fullyAllocated=balanced,
                            declaredLimitsSatisfied=not violations and not unverified_constraints,
                            unassignedChannels=unassigned, unverifiedConstraintChannels=unverified_constraints,
                            violations=violations, reviewFlags=review_flags, arithmeticReady=arithmetic_ready),
                evidence=view.evidence(), sourcePrecision='display_rounded', warnings=warnings,
                requiresHumanReview=True, executed=False, predictsRevenue=False, optimizeUnlocked=False)
