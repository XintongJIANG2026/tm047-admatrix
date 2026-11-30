"""Closed metric definitions for local weekly questions; no generated code."""
from __future__ import annotations

from copy import deepcopy
from typing import Literal, TypedDict


MetricId = Literal['spend', 'revenue', 'impressions', 'cpm', 'searchRoi']
GroupBy = Literal['channel', 'product', 'period']
QueryIntent = Literal['aggregate', 'missing']


class MetricDefinition(TypedDict):
    id: MetricId
    label: str
    unit: str
    aggregation: Literal['sum', 'ratio_of_sums']
    formula: str
    inputFields: list[str]
    missingPolicy: str
    attributionWindow: str | None


class QuerySort(TypedDict):
    field: str
    direction: Literal['asc', 'desc']


class QueryPlan(TypedDict):
    schemaVersion: str
    status: Literal['ready', 'refused']
    intent: QueryIntent | None
    groupBy: GroupBy | None
    metric: MetricId | None
    metrics: list[MetricId]
    metricDefinitions: list[MetricDefinition]
    sort: QuerySort | None
    filters: dict
    scope: dict
    sourcePrecision: str
    evidence: dict
    reason: str | None


_DEFINITIONS: dict[MetricId, MetricDefinition] = {
    'spend': dict(id='spend', label='广告消耗（源表展示值）', unit='元', aggregation='sum',
                  formula='消耗展示值合计', inputFields=['spend'],
                  missingPolicy='任一原字段缺失则完整合计未知；不补零。', attributionWindow=None),
    'revenue': dict(id='revenue', label='带搜成交金额（源报表口径）', unit='元', aggregation='sum',
                    formula='带搜成交金额展示值合计', inputFields=['revenue'],
                    missingPolicy='任一成交缺失则完整成交未知；已知小计不替代完整合计。', attributionWindow='未确认'),
    'impressions': dict(id='impressions', label='加热曝光（源表展示值）', unit='次', aggregation='sum',
                        formula='加热曝光展示值合计', inputFields=['impressions'],
                        missingPolicy='任一曝光缺失则完整曝光未知；不补零。', attributionWindow=None),
    'cpm': dict(id='cpm', label='展示值重算 CPM', unit='元/千次', aggregation='ratio_of_sums',
                formula='消耗展示值合计÷加热曝光展示值合计×1000', inputFields=['spend', 'impressions'],
                missingPolicy='任一输入缺失或曝光合计为零时未知；不平均源表 CPM。', attributionWindow=None),
    'searchRoi': dict(id='searchRoi', label='展示值重算带搜比率', unit='倍', aggregation='ratio_of_sums',
                      formula='带搜成交金额展示值合计÷消耗展示值合计', inputFields=['revenue', 'spend'],
                      missingPolicy='任一输入缺失或消耗合计为零时未知；不是利润 ROI 或标准订单 ROAS。',
                      attributionWindow='未确认'),
}


def metric_definitions(metrics: list[MetricId]) -> list[MetricDefinition]:
    """Return fresh definitions so answer consumers cannot mutate the registry."""
    return [deepcopy(_DEFINITIONS[metric]) for metric in metrics]


def query_plan(*, evidence: dict, source_precision: str,
               intent: QueryIntent | None = None, group: GroupBy | None = None,
               metric: MetricId | None = None, metrics: list[MetricId] | None = None,
               filters: dict | None = None, sort: QuerySort | None = None,
               reason: str | None = None) -> QueryPlan:
    """Describe an admitted, deterministic operation or an explicit refusal."""
    selected = list(metrics or [])
    if reason is None:
        if intent not in ('aggregate', 'missing') or group not in ('channel', 'product', 'period'):
            raise ValueError('Unsupported weekly query operation.')
        if metric not in _DEFINITIONS or metric not in selected or any(m not in _DEFINITIONS for m in selected):
            raise ValueError('Unsupported weekly query metric.')
        if len(selected) != len(set(selected)):
            raise ValueError('Duplicate weekly query metrics.')
    else:
        intent, group, metric, selected, sort = None, None, None, [], None
    return dict(schemaVersion='weekly_query_plan_v1', status='refused' if reason is not None else 'ready',
                intent=intent, groupBy=group, metric=metric, metrics=selected,
                metricDefinitions=metric_definitions(selected), sort=deepcopy(sort),
                filters=deepcopy(filters or {}), scope=deepcopy(evidence.get('scope', {})),
                sourcePrecision=source_precision, evidence=deepcopy(evidence), reason=reason)
