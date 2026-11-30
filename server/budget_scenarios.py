"""Pure, exact-cent comparisons of human budget drafts and bounded references.

Only runtime ``decision_tools.budget_draft`` results are consumed. This module
does not read files, store figures, estimate outcomes, or execute advertising.
Reference policies reserve fixed/minimum cents, then distribute the remainder
by historical or equal weights. Neither policy estimates business efficiency.
"""
from __future__ import annotations

import copy
import hashlib
import json

from core import DataError
from decision_tools import _constrained_historical_share


MAX_SAFE_CENTS = 9007199254740991
_SCENARIOS = (
    ('current', '当前人工草案'),
    ('historical_share', '保留约束后的历史权重参考'),
    ('equal_share', '保留约束后的余额等额参考'),
)


def _is_cents(value):
    return type(value) is int and 0 <= value <= MAX_SAFE_CENTS


def _cents(value, *, optional=False):
    if optional and value is None:
        return None
    if not _is_cents(value):
        raise DataError('预算方案比较只接受浏览器安全范围内的非负整数分金额。')
    return value


def _unavailable(identifier, label, code, message):
    return dict(id=identifier, label=label, status='unavailable', reasonCodes=[code],
                message=message, allocations=None, certificate=None, hhi=None,
                hhiFraction=None, comparisonWithCurrent=None)


def compare_budget_scenarios(draft: dict) -> dict:
    """Compare a validated human draft with two same-constraint references.

    Malformed input raises ``DataError``. An arithmetic-unready or independently
    inconsistent draft returns ``status='unavailable'`` without repairing it.
    Missing, zero or unallocatable history disables only the historical
    reference. All cent values are exact integers; shares/HHI are descriptive
    ratios, with exact fractions also returned for independent verification.
    """
    if (not isinstance(draft, dict) or draft.get('source') != 'feishu_snapshot'
            or draft.get('status') != 'draft' or not isinstance(draft.get('checks'), dict)):
        raise DataError('预算方案比较需要人工预算草案的运行时核对结果。')
    total = _cents(draft.get('totalBudgetCents'))
    if total == 0:
        raise DataError('预算方案比较的总预算须大于零。')
    records = draft.get('allocations')
    if not isinstance(records, list) or not records or len(records) > 1000:
        raise DataError('预算方案比较须包含已核对的工具分配记录。')

    by_channel, minimums, caps, fixed, constraints = {}, {}, {}, {}, []
    for record in records:
        if not isinstance(record, dict):
            raise DataError('预算方案的工具记录格式无效。')
        channel = record.get('channel')
        if not isinstance(channel, str) or not channel or channel in by_channel:
            raise DataError('预算方案包含无效或重复工具。')
        by_channel[channel] = record
        lower = _cents(record.get('lowerLimitCents'), optional=True)
        upper = _cents(record.get('upperLimitCents'), optional=True)
        locked = _cents(record.get('fixedAmountCents'), optional=True)
        if ((lower is not None and upper is not None and lower > upper)
                or (locked is not None and (locked < (lower or 0)
                    or (upper is not None and locked > upper)))):
            raise DataError('预算方案的固定金额与上下限不一致。')
        if lower is not None:
            minimums[channel] = lower
        if upper is not None:
            caps[channel] = upper
        if locked is not None:
            fixed[channel] = locked
        constraints.append(dict(channel=channel, lowerLimitCents=lower,
                                upperLimitCents=upper, fixedAmountCents=locked))
    channels = sorted(by_channel)
    constraints.sort(key=lambda item: item['channel'])
    normalized = dict(totalBudgetCents=total, constraints=constraints)
    constraint_id = hashlib.sha256(json.dumps(normalized, ensure_ascii=False,
                                            sort_keys=True, separators=(',', ':')).encode()).hexdigest()

    result = dict(schemaVersion=1, datasetId=draft.get('datasetId'), source=draft['source'],
                  scope=copy.deepcopy(draft.get('scope', {})),
                  sourcePeriod=copy.deepcopy(draft.get('sourcePeriod')),
                  targetPeriod=copy.deepcopy(draft.get('targetPeriod')),
                  evidence=copy.deepcopy(draft.get('evidence')),
                  sourcePrecision=draft.get('sourcePrecision'),
                  status='available', message='仅比较相同预算与声明约束下的金额结构，参考方案不代表效果优先级。',
                  totalBudgetCents=total, constraintSetId=constraint_id,
                  constraints=constraints, scenarios=[],
                  referencePolicy='reserve_fixed_and_minimum_then_capped_weighted_remainder',
                  requiresHumanReview=True, executed=False, predictsRevenue=False,
                  optimizeUnlocked=False,
                  limitations=['先保留固定金额和最低额，再按历史权重或等权分配可调余额；不作整体份额投影。',
                               '未声明的业务约束仍未知；方案证书只核对当前声明的金额条件。',
                               '集中度与调仓额只描述预算结构，不说明收益、风险或因果增量。'])

    def reject(code, message):
        result.update(status='unavailable', message=message,
                      scenarios=[_unavailable(identifier, label, code, message)
                                 for identifier, label in _SCENARIOS])
        return result

    if draft['checks'].get('arithmeticReady') is not True:
        return reject('draft_not_arithmetic_ready', '当前草案尚未通过完整分配及金额约束核对，不能生成方案比较。')
    current = {channel: by_channel[channel].get('amountCents') for channel in channels}
    if any(not _is_cents(amount) or by_channel[channel].get('assigned') is not True
           for channel, amount in current.items()):
        return reject('draft_certificate_failed', '当前草案存在未知分配或无效整数分金额，无法确认比较基准。')

    def within_bounds(amounts):
        return all(amounts[channel] >= minimums.get(channel, 0)
                   and amounts[channel] <= caps.get(channel, total)
                   and (channel not in fixed or amounts[channel] == fixed[channel])
                   for channel in channels)

    if sum(current.values()) != total or not within_bounds(current):
        return reject('draft_certificate_failed', '当前草案未通过独立总额与金额边界核对，不能生成比较。')

    def available(identifier, label, amounts):
        allocations, deltas = [], []
        for channel in channels:
            amount = amounts[channel]
            lower = fixed.get(channel, minimums.get(channel, 0))
            upper = fixed.get(channel, caps.get(channel, total))
            active = []
            for kind, values in [('fixed', fixed), ('lower', minimums), ('upper', caps)]:
                if channel in values and amount == values[channel]:
                    active.append(kind)
            allocations.append(dict(channel=channel, amountCents=amount, share=amount / total,
                                    lowerHeadroomCents=amount - lower,
                                    upperHeadroomCents=upper - amount, activeConstraints=active))
            delta = amount - current[channel]
            deltas.append(dict(channel=channel, deltaCents=delta, shareDelta=delta / total,
                               shareDeltaNumeratorCents=delta, shareDeltaDenominatorCents=total))
        allocated = sum(amounts.values())
        turnover = sum(abs(amounts[channel] - current[channel]) for channel in channels) // 2
        hhi_numerator, hhi_denominator = sum(value * value for value in amounts.values()), total * total
        return dict(id=identifier, label=label, status='available', reasonCodes=[], message='',
                    allocations=allocations,
                    certificate=dict(sumCents=allocated, totalBudgetCents=total,
                                     balanceCents=total - allocated, sameTotal=allocated == total,
                                     sameConstraints=True, boundsSatisfied=within_bounds(amounts),
                                     constraintSetId=constraint_id),
                    hhi=hhi_numerator / hhi_denominator,
                    hhiFraction=dict(numerator=str(hhi_numerator), denominator=str(hhi_denominator)),
                    comparisonWithCurrent=dict(turnoverCents=turnover, turnoverShare=turnover / total,
                                               deltas=deltas))

    result['scenarios'].append(available(*_SCENARIOS[0], current))
    history = {channel: by_channel[channel].get('currentSpendCents') for channel in channels}
    if any(not _is_cents(value) for value in history.values()) or sum(history.values()) > MAX_SAFE_CENTS:
        historical = _unavailable(*_SCENARIOS[1], 'historical_weights_unavailable',
                                  '历史消耗权重缺失或超出安全金额范围，不能补零生成历史参考。')
    elif sum(history.values()) == 0:
        historical = _unavailable(*_SCENARIOS[1], 'zero_historical_weights',
                                  '历史消耗合计为零，没有可验证的历史份额参考。')
    else:
        try:
            amounts = _constrained_historical_share(channels, total, history, minimums, caps, fixed)
            historical = available(*_SCENARIOS[1], amounts)
        except DataError:
            historical = _unavailable(*_SCENARIOS[1], 'historical_reference_unallocatable',
                                      '剩余预算无法按非零历史权重在当前约束内分配；未补造其他工具权重。')
    result['scenarios'].append(historical)
    try:
        equal = _constrained_historical_share(channels, total, dict.fromkeys(channels, 1),
                                            minimums, caps, fixed)
        result['scenarios'].append(available(*_SCENARIOS[2], equal))
    except DataError:
        result['scenarios'].append(_unavailable(*_SCENARIOS[2], 'equal_reference_unallocatable',
                                               '当前声明约束下无法完整分配等权余额参考。'))
    return result
