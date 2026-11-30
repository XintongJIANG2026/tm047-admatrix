"""Read-only descriptive review of the exact current dataset view.

This module consumes normalized rows already in memory. It does not fetch APIs,
read private state, train a model, make recommendations or persist observations.
Source display precision is retained; missing values never become zeros.
"""
from __future__ import annotations

import copy
from collections import defaultdict
from decimal import Decimal, InvalidOperation, localcontext

from core import DataError


BASE_FIELDS = [('spend', '消耗'), ('impressions', '曝光'), ('revenue', '报表成交金额'),
               ('orders', '订单数'), ('clicks', '点击数')]
WEEKLY_FIELDS = [('reportedCpm', '源表CPM'), ('productExposurePeople', '源表商品曝光人数'),
                 ('productExposureCost', '源表商品曝光成本'), ('productExposureRate', '源表商品曝光率'),
                 ('reportedSearchRoi', '源表带搜ROI')]
MAX_LINEAGE_ROWS = 1000
MAX_RATIO_CHECKS = 1000
ADDITIVE_FIELDS = {field for field, _ in BASE_FIELDS}


def _value(row, field):
    """Use source display values only; a bad/missing value stays unknown."""
    raw = row.get(field)
    if raw is None:
        return None
    if isinstance(raw, bool):
        raise DataError(f'{field}不是明确的非负数字。')
    try:
        number = Decimal(str(raw))
    except (InvalidOperation, TypeError, ValueError):
        raise DataError(f'{field}不是明确的非负数字。')
    if not number.is_finite() or number < 0:
        raise DataError(f'{field}不是明确的非负有限数字。')
    return number


def _sum(rows, field, *, complete=True):
    values = [_value(row, field) for row in rows]
    present = [value for value in values if value is not None]
    if not present or (complete and len(present) != len(values)):
        return None
    return sum(present, Decimal(0))


def _number(value):
    return float(value) if value is not None else None


def _divide(numerator, denominator, scale=1):
    if numerator is None or denominator is None or denominator == 0:
        return None
    with localcontext() as context:
        context.prec = 40
        return numerator / denominator * scale


def _source_rows(rows):
    ids = sorted({row['source_row'] for row in rows
                  if isinstance(row.get('source_row'), int) and not isinstance(row['source_row'], bool)})
    return dict(sourceRows=ids[:MAX_LINEAGE_ROWS], sourceRowCount=len(ids),
                sourceRowsComplete=len(ids) <= MAX_LINEAGE_ROWS,
                rowLineageAvailable=bool(ids))


def diagnostics(data, summary=None):
    """Return chart-ready arithmetic and observations for this filtered view.

    ``summary`` may be supplied by the HTTP handler to avoid computing it twice.
    It supplies metadata only; diagnostics re-computes every numeric result from
    ``data.rows``. The dataset identity and scope must match when supplied.
    """
    if summary is None:
        summary = data.summary()
    if (summary.get('datasetId') != data.dataset_id
            or summary.get('filters', {}) != data.scope):
        raise DataError('复盘摘要与当前数据版本或筛选范围不一致。')
    source = data.source
    weekly = source == 'feishu_snapshot'
    # Weekly adapters retain the parsed source display decimals in memory.
    # Prefer those to their float UI copies without reading any source file or
    # replacing a row. This preserves display arithmetic, not hidden precision.
    decimal_rows = getattr(data, '_numbers', {}) if weekly else {}
    rows = [{**row, **decimal_rows.get(row.get('source_row'), {})} for row in data.rows]
    scope = copy.deepcopy(data.scope)
    contract = copy.deepcopy(summary.get('contract', data.contract))
    provenance = copy.deepcopy(summary.get('provenance', {}))
    precision = summary.get('sourcePrecision', provenance.get('precision', 'source_reported'))
    currency_known = (contract.get('confirmed') is True and contract.get('currency') == 'CNY'
                      and contract.get('amountUnit') == 'yuan')
    money_unit = 'CNY元' if currency_known else '金额单位未确认'
    revenue_label = provenance.get('revenueLabel', '报表归因成交金额')
    specs = [(field, revenue_label if field == 'revenue' else '加热曝光' if weekly and field == 'impressions'
              else label) for field, label in BASE_FIELDS]
    if weekly:
        specs += WEEKLY_FIELDS
    def evidence(subset):
        return dict(datasetId=data.dataset_id, source=source, scope=copy.deepcopy(scope),
                    url=provenance.get('url'), title=provenance.get('title', data.filename),
                    capturedAt=provenance.get('capturedAt'), precision=precision,
                    granularity='weekly' if weekly else summary.get('granularity', 'daily'),
                    matchedRows=len(subset), **_source_rows(subset))

    def coverage(subset, field):
        present = [row for row in subset if _value(row, field) is not None]
        absent = [row for row in subset if _value(row, field) is None]
        spend = _sum(subset, 'spend')
        spend_with_value = _sum(present, 'spend') if present else Decimal(0)
        missing_spend = _sum(absent, 'spend') if absent else Decimal(0)
        weighted = _divide(spend_with_value, spend)
        missing_weighted = _divide(missing_spend, spend)
        known_subtotal = (_sum(subset, field, complete=False) if field in ADDITIVE_FIELDS
                          else _value(subset[0], field) if len(subset) == 1 else None)
        return dict(knownRows=len(present), totalRows=len(subset),
                    missingRows=len(absent),
                    rowRatio=len(present) / len(subset) if subset else None,
                    complete=bool(subset) and not absent,
                    knownSubtotal=_number(known_subtotal),
                    aggregation='sum' if field in ADDITIVE_FIELDS else 'single_source_observation_only',
                    spendWithValue=_number(spend_with_value) if subset else None,
                    totalSpend=_number(spend), spendWeightedRatio=_number(weighted),
                    missingSpend=_number(missing_spend) if subset else None,
                    missingSpendRatio=_number(missing_weighted),
                    weightingAvailable=weighted is not None,
                    weightingMeaning='有该字段记录对应消耗÷当前范围完整消耗；仅表示字段披露，不代表归因质量。',
                    missingSourceRows=_source_rows(absent)['sourceRows'],
                    missingSourceRowCount=_source_rows(absent)['sourceRowCount'],
                    missingSourceRowsComplete=_source_rows(absent)['sourceRowsComplete'])

    totals_decimal = {field: _sum(rows, field) for field in ('spend', 'impressions', 'revenue')}
    totals = {field: _number(value) for field, value in totals_decimal.items()}
    field_coverage = {field: coverage(rows, field) for field, _ in specs}
    groups, period_groups = defaultdict(list), defaultdict(list)
    for row in rows:
        groups[row.get('channel', '未标注')].append(row)
        bounds = (row.get('period_start') or row.get('date'), row.get('period_end') or row.get('date'))
        if bounds[0] and bounds[1]:
            period_groups[bounds].append(row)
    periods = [dict(start=start, end=end, label=start if start == end else f'{start} – {end}',
                    rows=len(subset), evidence=evidence(subset))
               for (start, end), subset in sorted(period_groups.items())]
    known_impressions = _sum(rows, 'impressions', complete=False)
    ratio_label = ('带搜成交展示值÷消耗展示值' if weekly else
                   '报表归因成交金额÷消耗' if contract.get('confirmed') is True else '成交数值÷消耗数值（口径未确认）')
    tools, ratio_checks, ratio_check_count = [], [], 0
    for channel, subset in sorted(groups.items()):
        spend = _sum(subset, 'spend')
        impressions = _sum(subset, 'impressions')
        revenue = _sum(subset, 'revenue')
        reported_cpm = _value(subset[0], 'reportedCpm') if len(subset) == 1 else None
        reported_roi = _value(subset[0], 'reportedSearchRoi') if len(subset) == 1 else None
        subset_known_impressions = _sum(subset, 'impressions', complete=False)
        group_coverage = {field: coverage(subset, field) for field in ('spend', 'impressions', 'revenue')}
        tools.append(dict(channel=channel, platform=subset[0].get('platform')
                          if len({r.get('platform') for r in subset}) == 1 else None,
                          rows=len(subset), sourceRows=_source_rows(subset)['sourceRows'],
                          evidence=evidence(subset), spend=_number(spend), impressions=_number(impressions),
                          revenue=_number(revenue), spendShare=_number(_divide(spend, totals_decimal['spend'])),
                          impressionShare=_number(_divide(impressions, totals_decimal['impressions'])),
                          knownImpressionShare=_number(_divide(subset_known_impressions, known_impressions)),
                          spendShareBasis='current_scope_complete_spend',
                          impressionShareBasis='current_scope_complete_impressions',
                          knownImpressionShareBasis='current_scope_known_impressions_only',
                          recomputedCpm=_number(_divide(spend, impressions, 1000)), cpmUnit=money_unit + '/千次',
                          reportedCpm=_number(reported_cpm), reportedSearchRoi=_number(reported_roi),
                          reportedRatioAggregation='single_source_row_only',
                          recomputedRevenueSpendRatio=_number(_divide(revenue, spend)), ratioLabel=ratio_label,
                          coverage=group_coverage))
        # Compare each observation separately. Never average source ratios or
        # pair a source observation with a multi-row aggregate.
        for row in subset:
            for metric, field, numerator, denominator, scale, formula in (
                    ('cpm', 'reportedCpm', 'spend', 'impressions', 1000, '消耗展示值÷曝光展示值×1000'),
                    ('revenueSpendRatio', 'reportedSearchRoi', 'revenue', 'spend', 1, ratio_label)):
                reported = _value(row, field)
                if reported is None:
                    continue
                ratio_check_count += 1
                if len(ratio_checks) >= MAX_RATIO_CHECKS:
                    continue
                recomputed = _divide(_value(row, numerator), _value(row, denominator), scale)
                difference = recomputed - reported if recomputed is not None else None
                relative_difference = _divide(difference, reported) if difference is not None else None
                ratio_checks.append(dict(channel=channel, metric=metric, sourceField=field,
                                         sourceRow=row.get('source_row'), periodStart=row.get('period_start') or row.get('date'),
                                         periodEnd=row.get('period_end') or row.get('date'),
                                         reported=_number(reported), recomputed=_number(recomputed),
                                         difference=_number(difference), relativeDifference=_number(relative_difference),
                                         reportedDecimal=str(reported), recomputedDecimal=str(recomputed) if recomputed is not None else None,
                                         status='unavailable' if recomputed is None else 'same_display_value' if difference == 0
                                         else 'definition_or_precision_review', formula=formula, precision=precision,
                                         interpretation='保留源比率与展示值重算结果；差异仅提示精度或定义待核，不判定源表错误。',
                                         evidence=evidence([row])))
    fields = [dict(field=field, label=label, presentRows=field_coverage[field]['knownRows'],
                   missingRows=len(rows) - field_coverage[field]['knownRows'],
                   rowCoverage=field_coverage[field]['rowRatio'],
                   missingSourceRows=field_coverage[field]['missingSourceRows'],
                   missingSourceRowCount=field_coverage[field]['missingSourceRowCount'],
                   missingSourceRowsComplete=field_coverage[field]['missingSourceRowsComplete'])
              for field, label in specs]
    findings = []

    def finding(identifier, kind, text, selected, fields=()):
        titles = dict(empty_scope='当前范围为空', scope='本次复盘范围',
                      revenue_disclosure='成交字段覆盖', exposure_disclosure='曝光字段覆盖',
                      single_period='趋势需要更多期间', ratio_precision='源比率与重算并列',
                      units_unconfirmed='金额单位待核')
        next_checks = dict(empty_scope='调整筛选并选择完整源期间。',
                           revenue_disclosure='核对缺失行及带搜归因窗口。' if weekly else '核对缺失行及归因口径。',
                           exposure_disclosure='回到来源补齐曝光字段；保留未知与真实零值的区别。',
                           single_period='采集并核验更多相同口径的完整期间。',
                           ratio_precision='核对源表底层精度与比率定义，不直接改写源值。',
                           units_unconfirmed='在数据中心核对币种、金额单位及归因口径。')
        findings.append(dict(id=identifier, type=kind, title=titles.get(identifier, '复盘观察'),
                             text=text, nextCheck=next_checks.get(identifier), fields=list(fields),
                             channels=sorted({row.get('channel', '未标注') for row in selected}),
                             sourceRows=_source_rows(selected)['sourceRows'], evidence=evidence(selected)))

    if not rows:
        finding('empty_scope', 'scope', '当前筛选没有匹配记录，不能用零值替代未知数据。', rows)
    else:
        unit_label = '周期间' if weekly else '源日期'
        finding('scope', 'scope', f'当前仅包含{len(periods)}个{unit_label}、{len(groups)}项投流维度、{len(rows)}行明细；下列份额与覆盖均以此范围为分母。', rows)
        rev = field_coverage['revenue']
        if not rev['complete']:
            absent = [row for row in rows if _value(row, 'revenue') is None]
            text = (f'{revenue_label}仅有{rev["knownRows"]}/{len(rows)}行披露，整体成交与整体成交消耗比率未知。')
            if rev['spendWeightedRatio'] is not None:
                text += f'已披露记录覆盖当前消耗的{rev["spendWeightedRatio"]:.1%}；这只说明字段覆盖，不代表归因质量。'
            finding('revenue_disclosure', 'data_gap', text, absent, ['revenue', 'spend'])
        else:
            finding('revenue_disclosure', 'observation', f'{revenue_label}已覆盖当前全部{len(rows)}行；字段完整仍不等于跨工具归因可比或去重销售额。', rows, ['revenue'])
        if not field_coverage['impressions']['complete']:
            absent = [row for row in rows if _value(row, 'impressions') is None]
            finding('exposure_disclosure', 'data_gap', '曝光存在缺失，完整曝光总计和曝光份额保持未知；已知曝光子集份额单独列示。', absent, ['impressions'])
        if len(periods) < 2:
            finding('single_period', 'scope', '只有一个完整源期间，无法判断增长、环比或趋势；没有生成每日观测。' if weekly
                    else '当前不足两个源日期，无法判断增长、环比或趋势。', rows)
        differences = [check for check in ratio_checks if check['status'] == 'definition_or_precision_review']
        if differences:
            source_ids = {check['sourceRow'] for check in differences if check['sourceRow'] is not None}
            finding('ratio_precision', 'observation', '部分源表比率与展示值重算结果不同；两者并列保留，需核对舍入精度或定义，不能据此判定原表错误。',
                    [row for row in rows if row.get('source_row') in source_ids], ['reportedCpm', 'reportedSearchRoi'])
        if not currency_known:
            finding('units_unconfirmed', 'data_gap', '金额币种或单位尚未确认，金额与千次曝光成本按源数值展示，不标成人民币，也不用于预算推荐。', rows, ['spend', 'revenue'])
    scope_label = ('当前筛选范围' if scope else '当前已载入数据范围')
    limitations = [
        '字段覆盖仅表示数据披露；缺失不补零，已知小计不替代完整总计。',
        '消耗及曝光份额描述分布；CPM是算术成本，不构成效果优劣、增量归因或加减预算建议。',
        '源表比率不跨行平均；展示值重算不能恢复隐藏精度。',
        '未推断业务原因、未训练强化学习、未执行任何投放操作。',
    ]
    if weekly:
        limitations += ['这是人工采集的飞书周报快照，正式实时API未接通。',
                        '当前带搜归因窗口未确认，不能把成交消耗比率当作利润ROI或标准订单ROAS。']
    elif source == 'demo':
        limitations += ['当前是程序合成演示数据，不代表公司真实业绩。']
    else:
        limitations += ['当前是用户导入的数据；未经独立来源核验，不能声称为已核验公司数据。']
    return dict(schemaVersion='1.0', datasetId=data.dataset_id, source=source, scope=scope,
                scopeLabel=scope_label, granularity='weekly' if weekly else summary.get('granularity', 'daily'),
                rowCount=len(rows), periodCount=len(periods), periods=periods, contract=contract,
                precision=precision, moneyUnit=money_unit, revenueLabel=revenue_label,
                evidence=evidence(rows), totals=totals, coverage=field_coverage, tools=tools,
                ratioChecks=ratio_checks, ratioCheckCount=ratio_check_count,
                ratioChecksComplete=ratio_check_count <= MAX_RATIO_CHECKS,
                fields=fields, findings=findings,
                capabilities=dict(trend=len(periods) >= 2, trendInterpretation=False,
                                  dailyObservations=not weekly, causalInference=False,
                                  efficacyRanking=False, budgetRecommendation=False, realtime=False),
                limitations=limitations)
