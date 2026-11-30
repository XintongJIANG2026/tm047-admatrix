"""Read-only, source-traceable weekly report snapshots.

This adapter consumes a local TSV supplied by the user. It neither fetches
Feishu nor stores credentials or private business values in source code.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, localcontext
from urllib.parse import urlsplit, urlunsplit

from core import DataError
from metric_semantics import query_plan


HEADER = ['月份', '周期', '平台', '消耗', '环比', '加热曝光', '环比', 'CPM', '环比',
          '商品曝光人数', '环比', '成交金额', '环比', '商品曝光成本', '环比',
          '商品曝光率', '环比', '带搜ROI', '环比']
TOOLS = ('豆荚', 'AD', '合约', '粉条')
TOTAL_LABELS = {'汇总', '抖音', '抖快'}
PLATFORMS = {'豆荚': '抖音', 'AD': '抖音', '合约': '抖音', '粉条': '快手'}
MAPPING = {'period': 1, 'channel': 2, 'spend': 3, 'impressions': 5,
           'reportedCpm': 7, 'productExposurePeople': 9, 'revenue': 11,
           'productExposureCost': 13, 'productExposureRate': 15, 'reportedSearchRoi': 17}
MISSING = {'', '-', '—', '--', '/', 'n/a', 'na', 'null', 'none', '暂无', '未提供'}
PRECISION = 'display_rounded'
REVENUE_LABEL = '带搜成交金额（源报表口径）'
SNAPSHOT_SCHEMA_VERSION = 'feishu_weekly_19_columns_v1'
PARSER_SEMANTIC_VERSION = 'weekly_display_parser_v1'
DATASET_IDENTITY_VERSION = 'weekly_semantic_identity_v1'


def _source_identity(url):
    """Retain the resource locator; normalize only known HTTPS equivalences."""
    parsed = urlsplit(url)
    # Validation has already rejected credentials and non-default TLS ports.
    # Queries/fragments may select a resource; do not guess which are incidental.
    return urlunsplit(('https', parsed.hostname.lower(), parsed.path, parsed.query, parsed.fragment))


def _period(text, year):
    value = str(text).strip()
    match = re.fullmatch(r'(\d{1,2})[./](\d{1,2})\s*[-–—至]\s*(\d{1,2})[./](\d{1,2})', value)
    if not match:
        raise DataError('周报周期须为月.日-月.日，不能用周起始日冒充每日数据。')
    sm, sd, em, ed = map(int, match.groups())
    try:
        start = date(year, sm, sd)
        end = date(year + ((em, ed) < (sm, sd)), em, ed)
    except ValueError:
        raise DataError('周报周期包含无效日期。')
    if (end - start).days != 6:
        raise DataError('该适配器只接受连续7天的原生周报周期，请核对起止日期和年份。')
    return start.isoformat(), end.isoformat()


def _display_decimal(raw, *, percent=False):
    """Return a display value and its displayed rounding step, not hidden truth."""
    text = str(raw).strip()
    if text.casefold() in MISSING:
        return None, None
    text = text.replace(',', '').replace('，', '').replace('¥', '').replace('￥', '').strip()
    multiplier = Decimal(1)
    if text.endswith('万'):
        multiplier = Decimal(10000)
        text = text[:-1].strip()
    if percent:
        if not text.endswith('%'):
            raise DataError('比例列须保留源表百分号，不能猜测比例单位。')
        text = text[:-1].strip()
        multiplier /= Decimal(100)
    elif text.endswith('%'):
        raise DataError('金额、曝光或ROI列不能使用百分比单位。')
    if not re.fullmatch(r'\d+(?:\.\d+)?', text):
        raise DataError('源表数字格式不明确，不能把约数或文字转换为精确金额。')
    try:
        with localcontext() as context:
            context.prec = 40
            displayed = Decimal(text)
            number = displayed * multiplier
            step = Decimal(1).scaleb(displayed.as_tuple().exponent) * multiplier
    except InvalidOperation:
        raise DataError('源表数字格式无效。')
    if not number.is_finite() or number < 0 or number > Decimal('1e15'):
        raise DataError('源表数字必须为合理范围的非负有限值。')
    return number, step


def _number(value):
    return float(value) if value is not None else None


class PeriodDataset:
    """Dataset-compatible view of source weekly totals; never a daily RL input."""

    @classmethod
    def from_tsv(cls, payload: bytes, filename: str, *, title: str, url: str,
                 captured_at: str, year: int = 2026, only_period: str | None = None, api_source: dict | None = None):
        for field, value, limit in [('文件名', filename, 180), ('标题', title, 300),
                                    ('来源链接', url, 2000), ('采集时间', captured_at, 64)]:
            if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit or any(ord(c) < 32 for c in value):
                raise DataError(f'{field}须为非空、长度合理且无控制字符的文字。')
        filename, title, url, captured_at = (v.strip() for v in (filename, title, url, captured_at))
        if '/' in filename or '\\' in filename or filename in ('.', '..'):
            raise DataError('文件名仅用于来源说明，不能包含路径。')
        try:
            parsed_url = urlsplit(url)
            hostname = parsed_url.hostname or ''
            if (parsed_url.scheme != 'https' or not (hostname == 'feishu.cn' or hostname.endswith('.feishu.cn'))
                    or parsed_url.username is not None or parsed_url.password is not None
                    or parsed_url.port not in (None, 443) or not parsed_url.path.strip('/')):
                raise ValueError()
        except ValueError:
            raise DataError('来源须为不含登录凭据的HTTPS飞书资源链接。')
        try:
            stamp = datetime.fromisoformat(captured_at.replace('Z', '+00:00'))
            if 'T' not in captured_at or stamp.tzinfo is None or stamp.utcoffset() is None:
                raise ValueError()
        except ValueError:
            raise DataError('采集时间须为带时区的ISO时间。')
        if not isinstance(payload, bytes) or not payload or len(payload) > 15 * 1024 * 1024:
            raise DataError('周报快照须为非空且不超过15MB的TSV。')
        if not isinstance(year, int) or isinstance(year, bool) or not 1900 <= year <= 2100:
            raise DataError('请从已核验文档章节明确统计年份。')
        try:
            raw_rows = list(csv.reader(io.StringIO(payload.decode('utf-8-sig')), delimiter='\t'))
        except (UnicodeDecodeError, csv.Error):
            raise DataError('周报快照须使用UTF-8 TSV。')
        if not raw_rows or [s.strip() for s in raw_rows[0]] != HEADER:
            raise DataError('周报快照表头与已核验的19列结构不一致，请重新核对选区。')
        if len(raw_rows) > 100001:
            raise DataError('周报快照超过100,000行。')
        wanted = _period(only_period, year) if only_period is not None else None
        rows, numbers, steps, source_totals = [], {}, {}, []
        other_rows, excluded_rows = [], []
        raw_keys = defaultdict(list)
        for source_row, cells in enumerate(raw_rows[1:], 2):
            if not any(s.strip() for s in cells):
                continue
            if len(cells) != len(HEADER):
                raise DataError(f'源表第{source_row}行列数不符，请保留原始选区。')
            period_text, tool = cells[1].strip(), cells[2].strip()
            if tool in TOOLS:
                raw_keys[(period_text, tool)].append(source_row)
            # Filter unverified history before interpreting its numeric values.
            if wanted is not None:
                try:
                    bounds = _period(period_text, year)
                except DataError:
                    other_rows.append(source_row)
                    continue
                if bounds != wanted:
                    other_rows.append(source_row)
                    continue
            else:
                bounds = _period(period_text, year)
            if tool not in TOOLS and tool not in TOTAL_LABELS:
                raise DataError(f'源表第{source_row}行投流工具未识别，不能静默丢弃。')
            parsed, precision = {}, {}
            for field, column in MAPPING.items():
                if field in ('period', 'channel'):
                    continue
                try:
                    parsed[field], precision[field] = _display_decimal(cells[column], percent=field == 'productExposureRate')
                except DataError as exc:
                    raise DataError(f'源表第{source_row}行{HEADER[column]}：{exc}')
            if tool in TOTAL_LABELS:
                excluded_rows.append(source_row)
                source_totals.append((source_row, tool, bounds, parsed, precision))
                continue
            if parsed['spend'] is None:
                raise DataError(f'源表第{source_row}行消耗缺失，不能自动补零。')
            start, end = bounds
            row = dict(date=None, period_start=start, period_end=end,
                       dateLabel=f'{start} – {end}', channel=tool, platform=PLATFORMS[tool],
                       product='酸酶水', spend=_number(parsed['spend']), revenue=_number(parsed['revenue']),
                       orders=None, clicks=None, impressions=_number(parsed['impressions']),
                       source_row=source_row, source_period=period_text, granularity='weekly',
                       sourcePrecision=PRECISION)
            for field in ('reportedCpm', 'productExposurePeople', 'productExposureCost',
                          'productExposureRate', 'reportedSearchRoi'):
                row[field] = _number(parsed[field])
            rows.append(row)
            numbers[source_row], steps[source_row] = parsed, precision
        if not rows:
            raise DataError('指定期间没有可核验的工具明细，汇总行不能代替明细。')
        keys = [(r['period_start'], r['period_end'], r['channel']) for r in rows]
        if len(set(keys)) != len(keys):
            raise DataError('选定范围内同周期同工具出现多行，请先核对原生粒度或源周期异常。')
        anomalies = [dict(type='duplicate_period_tool', period=p, channel=t, sourceRows=ids,
                          outsideSelectedScope=all(i in other_rows for i in ids))
                     for (p, t), ids in raw_keys.items() if len(ids) > 1]
        provenance = dict(kind='manual_feishu_snapshot', title=title, url=url, capturedAt=captured_at,
                          granularity='weekly', rawFileSha256=hashlib.sha256(payload).hexdigest(),
                          rawRowCount=len(raw_rows), rawDataRows=len(raw_rows) - 1,
                          selectedRows=len(rows), excludedSummaryRows=len(excluded_rows),
                          excludedSummarySourceRows=excluded_rows, excludedOtherPeriodRows=len(other_rows),
                          sourceRows=[r['source_row'] for r in rows],
                          precision=PRECISION, sourcePrecision=PRECISION, revenueLabel=REVENUE_LABEL,
                          mapping={field: dict(sourceColumn=column + 1, sourceHeader=HEADER[column])
                                   for field, column in MAPPING.items()},
                          selectedPeriod=only_period, anomalies=anomalies,
                          coverageNote=('仅纳入已核对的指定周报；其他历史周期未核验，未纳入计算。'
                                        + ('源表历史周期存在同工具重复，保留原文待核对。' if anomalies else '')
                                        if only_period is not None else
                                        '仅按源表周期间保留工具明细；汇总行排除，未拆成每日记录。'))
        if api_source is not None:
            from feishu_readonly import parse_a1_range, validate_identifier
            if (not isinstance(api_source, dict) or set(api_source) != {'spreadsheetToken', 'sheetId', 'range', 'startRow', 'revision', 'runId'}):
                raise DataError('API 来源记录无效。')
            validate_identifier(api_source['spreadsheetToken']); validate_identifier(api_source['sheetId'])
            bounds = parse_a1_range(api_source['range'])
            if (type(api_source['startRow']) is not int or api_source['startRow'] != bounds.start_row or
                    not isinstance(api_source['runId'], str) or not re.fullmatch(r'[a-f0-9-]{36}', api_source['runId']) or
                    not isinstance(api_source['revision'], str) or not re.fullmatch(r'\d+', api_source['revision'])):
                raise DataError('API 版本与读取坐标记录无效。')
            provenance.update(kind='official_feishu_api_snapshot', apiSource=dict(api_source),
                              sourceRowCoordinates={str(row['source_row']): row['source_row'] + bounds.start_row - 1 for row in rows})
            provenance['coverageNote'] += f' 本次由飞书官方只读 API 读取 {bounds.a1}；源行按读取选区编号，原表起始行为 {bounds.start_row}。'
        result = cls(rows, filename, provenance, numbers, steps, year)
        result._reconciliation = result._reconcile(source_totals)
        result.provenance['missingMetrics'] = [f for f in ('revenue', 'impressions', 'orders', 'clicks')
                                              if any(r[f] is None for r in rows)]
        result.provenance['reconciliation'] = result._reconciliation
        return result

    def __init__(self, rows, filename, provenance, numbers, steps, year):
        self.rows = rows
        self.source = 'feishu_snapshot'
        self.filename = filename
        self.provenance = provenance
        self._numbers, self._steps, self._year = numbers, steps, year
        self._reconciliation = []
        selected_periods = [dict(start=start, end=end) for start, end in
                            sorted({(row['period_start'], row['period_end']) for row in rows})]
        self.provenance.update(schemaVersion=SNAPSHOT_SCHEMA_VERSION,
                               parserSemanticVersion=PARSER_SEMANTIC_VERSION,
                               datasetIdentityVersion=DATASET_IDENTITY_VERSION,
                               parsingYear=year, parsedPeriods=selected_periods)
        identity = dict(identityVersion=DATASET_IDENTITY_VERSION,
                        schemaVersion=SNAPSHOT_SCHEMA_VERSION, parserSemanticVersion=PARSER_SEMANTIC_VERSION,
                        rawFileSha256=provenance['rawFileSha256'], sourceRows=sorted(provenance['sourceRows']),
                        parsingYear=year, selectedPeriods=selected_periods,
                        sourceIdentity=dict(kind=provenance['kind'], url=_source_identity(provenance['url'])))
        if provenance.get('apiSource'):
            identity['apiRange'] = {key: provenance['apiSource'][key] for key in ('spreadsheetToken', 'sheetId', 'range')}
        encoded_identity = json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
        self.dataset_id = hashlib.sha256(encoded_identity).hexdigest()[:16]
        self.scope = {}
        self.known_entities = {f: sorted({r[f] for r in rows}) for f in ('channel', 'product')}
        # confirmed denotes the source currency conversion, never attribution comparability.
        self.contract = dict(currency='CNY', amountUnit='yuan', confirmed=True,
                             revenueBasis='source_reported_search', attributionWindow='未确认', comparable=False)

    def _sum(self, rows, field, *, complete=True):
        values = [self._numbers[r['source_row']].get(field) for r in rows]
        if not values or (complete and any(v is None for v in values)):
            return None
        present = [v for v in values if v is not None]
        return sum(present, Decimal(0)) if present else None

    def _metrics(self, rows):
        spend, revenue = self._sum(rows, 'spend'), self._sum(rows, 'revenue')
        impressions = self._sum(rows, 'impressions')
        known = sum(r['revenue'] is not None for r in rows)
        coverage = dict(knownRows=known, totalRows=len(rows), complete=bool(rows) and known == len(rows),
                        ratio=known / len(rows) if rows else None)
        metrics = dict(spend=_number(spend) if rows else 0, revenue=_number(revenue),
                    knownRevenue=_number(self._sum(rows, 'revenue', complete=False)),
                    revenueCoverage=coverage, coverage=dict(coverage),
                    roas=None, searchRoi=_number(revenue / spend) if revenue is not None and spend else None,
                    cpm=_number(spend / impressions * 1000) if spend is not None and impressions else None,
                    impressions=_number(impressions), orders=None, clicks=None,
                    searchRoiBasis='recomputed_from_display_totals',
                    searchRoiFormula='带搜成交金额展示值合计÷消耗展示值合计；收入须完整，归因窗口未确认。')
        # Source costs, rates and people counts have no approved cross-row
        # aggregation rule. Preserve a single source observation only.
        single = rows[0] if len(rows) == 1 else {}
        for field in ('reportedCpm', 'productExposurePeople', 'productExposureCost',
                      'productExposureRate', 'reportedSearchRoi'):
            metrics[field] = single.get(field)
        for alias, original in (('exposurePeople', 'productExposurePeople'),
                                ('exposureCost', 'productExposureCost'),
                                ('exposureRate', 'productExposureRate')):
            metrics[alias] = metrics[original]
        return metrics

    def _aggregate(self, rows, field):
        grouped = defaultdict(list)
        for row in rows:
            key = (row['period_start'], row['period_end']) if field == 'period' else row[field]
            grouped[key].append(row)
        records = []
        for key, subset in grouped.items():
            item = self._metrics(subset)
            if field == 'period':
                item.update(period_start=key[0], period_end=key[1], dateLabel=f'{key[0]} – {key[1]}')
            else:
                item[field] = key
            records.append(item)
        return sorted(records, key=(lambda r: r['period_start']) if field == 'period'
                      else (lambda r: -(r['spend'] or 0)))

    def _reconcile(self, source_totals):
        results = []
        for source_row, label, bounds, parsed, steps in source_totals:
            detail = [r for r in self.rows if (r['period_start'], r['period_end']) == bounds
                      and (label != '抖音' or r['platform'] == '抖音')]
            if not detail:
                continue
            metrics = {}
            for field in ('spend', 'impressions', 'revenue'):
                source_total, detail_total = parsed[field], self._sum(detail, field)
                difference = detail_total - source_total if detail_total is not None and source_total is not None else None
                tolerance = ((steps[field] or Decimal(0)) + sum(
                    (self._steps[r['source_row']][field] or Decimal(0) for r in detail), Decimal(0))) / 2
                status = ('incomplete' if difference is None else 'exact_display_value' if difference == 0
                          else 'within_display_rounding' if abs(difference) <= tolerance else 'mismatch')
                metrics[field] = dict(source_total=_number(source_total), detail_total=_number(detail_total),
                                      known_detail_total=_number(self._sum(detail, field, complete=False)),
                                      difference=_number(difference), roundingTolerance=_number(tolerance), status=status)
            results.append(dict(sourceRow=source_row, label=label, period_start=bounds[0], period_end=bounds[1],
                                sourceRows=[r['source_row'] for r in detail], tools=[r['channel'] for r in detail],
                                precision=PRECISION, metrics=metrics))
        return results

    def _provenance(self):
        selected = {r['source_row'] for r in self.rows}
        provenance = dict(self.provenance)
        provenance.update(snapshotSelectedRows=self.provenance['selectedRows'], selectedRows=len(self.rows),
                          sourceRows=sorted(selected), missingMetrics=[f for f in ('revenue', 'impressions', 'orders', 'clicks')
                                                                    if not self.rows or any(r[f] is None for r in self.rows)],
                          reconciliation=[dict(record, appliesToCurrentScope=set(record['sourceRows']) <= selected)
                                          for record in self._reconciliation])
        return provenance

    def evidence(self):
        return dict(datasetId=self.dataset_id, rows=len(self.rows), source=self.source, filename=self.filename,
                    scope=dict(self.scope), contract=dict(self.contract), provenance=self._provenance())

    def summary(self):
        bounds = ([min(r['period_start'] for r in self.rows), max(r['period_end'] for r in self.rows)] if self.rows else [])
        metrics = self._metrics(self.rows)
        provenance = self._provenance()
        warnings = ['人工提供的飞书周报快照，尚未通过正式API独立校验。',
                    '源表为周汇总；未伪造每日记录，不支持当前日粒度预算模型。',
                    '源数字含万单位与展示舍入；Decimal转换只保证展示值计算，不恢复底层精确金额。',
                    '成交列按正文解释为带搜成交金额，归因窗口未确认，不能当利润或标准订单ROAS。']
        if not metrics['revenueCoverage']['complete']:
            warnings.append('带搜成交存在缺失；已知成交小计与覆盖另列，不作为整体成交或整体ROI。')
        if self.provenance.get('excludedOtherPeriodRows'):
            warnings.append(self.provenance['coverageNote'])
        if any(m['status'] == 'mismatch' for record in provenance['reconciliation']
               if record['appliesToCurrentScope'] for m in record['metrics'].values()):
            warnings.append('部分源汇总与明细超出展示舍入范围，请核对来源，不将差异自动抹平。')
        return dict(source=self.source, filename=self.filename, rows=len(self.rows), datasetId=self.dataset_id,
                    sourceRows=[r['source_row'] for r in self.rows],
                    dateRange=bounds, filters=dict(self.scope), granularity='weekly', sourcePrecision=PRECISION,
                    contract=dict(self.contract), provenance=provenance, kpis=metrics,
                    channels=self._aggregate(self.rows, 'channel'), products=self._aggregate(self.rows, 'product'),
                    daily=[], periodSeries=self._aggregate(self.rows, 'period'),
                    capabilities=dict(optimize=False, daily=False, period=True, ask=True,
                                      revenueComplete=metrics['revenueCoverage']['complete']),
                    quality=dict(warnings=warnings, missing={f: sum(r[f] is None for r in self.rows)
                                                            for f in ('spend', 'revenue', 'impressions', 'orders', 'clicks')},
                                 dates=0, periods=len({(r['period_start'], r['period_end']) for r in self.rows}), duplicates=0))

    def with_contract(self, payload):
        raise DataError('源周报口径只读：币种转换已知，带搜归因窗口未确认，不能改写为可比订单成交。')

    def optimize(self, budget, objective='balanced', max_change=.2):
        raise DataError('该数据是周报带搜快照，收入覆盖与归因不可比，不能生成当前日粒度预算情景。')

    def filtered(self, filters=None):
        if filters is None:
            return self
        if not isinstance(filters, dict) or set(filters) - {'start', 'end', 'channel', 'product'}:
            raise DataError('筛选条件必须是start/end/channel/product组成的对象。')
        clean = {}
        for key, value in filters.items():
            if value is None or value == '':
                continue
            if not isinstance(value, str):
                raise DataError('筛选条件必须使用文字值。')
            value = value.strip()
            if not value:
                continue
            if key in ('start', 'end'):
                try:
                    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
                        raise ValueError()
                    date.fromisoformat(value)
                except ValueError:
                    raise DataError('筛选日期须为有效YYYY-MM-DD。')
            elif value not in self.known_entities[key]:
                raise DataError('筛选对象不在该周报已知工具／商品中。')
            clean[key] = value
        if clean.get('start', '0000') > clean.get('end', '9999'):
            raise DataError('开始日期不能晚于结束日期。')
        if not clean:
            return self
        combined = {**self.scope, **clean}
        for field in ('channel', 'product'):
            if field in self.scope and field in clean and self.scope[field] != clean[field]:
                raise DataError('不能在已限定对象的子集切换到其他对象。')
        combined['start'] = max(self.scope.get('start', '0000'), clean.get('start', '0000'))
        combined['end'] = min(self.scope.get('end', '9999'), clean.get('end', '9999'))
        combined = {k: v for k, v in combined.items() if v not in ('0000', '9999')}
        candidates = [r for r in self.rows if all(r[k] == v for k, v in clean.items() if k in ('channel', 'product'))]
        start, end = combined.get('start', '0000'), combined.get('end', '9999')
        selected = []
        if start <= end:
            for row in candidates:
                overlaps = row['period_start'] <= end and row['period_end'] >= start
                contained = row['period_start'] >= start and row['period_end'] <= end
                if overlaps and not contained:
                    raise DataError('筛选范围只覆盖部分周期间；周汇总不能按日截断或均摊，请选择完整周期。')
                if contained:
                    selected.append(row)
        result = object.__new__(type(self))
        result.__dict__ = dict(self.__dict__)
        result.rows, result.scope = selected, combined
        return result

    def ask(self, question):
        q = str(question).strip()
        if not q or len(q) > 500:
            raise DataError('请输入1–500字的问题。')
        base = dict(evidence=self.evidence(), mode='规则解析 · 本地周报计算 · 0 模型 Token',
                    limitations=['仅支持已采集周报的渠道、商品和原周期汇总及原字段缺失检查，不支持每日或因果解释。',
                                 '带搜成交归因窗口未确认，展示值存在舍入，缺失不补零。'])
        base['evidence']['sourceRows'] = sorted(r['source_row'] for r in self.rows)
        def refuse(message):
            return dict(base, answer=message, sql='', table=[],
                        queryPlan=query_plan(evidence=base['evidence'], source_precision=PRECISION, reason=message))
        if not self.rows:
            return refuse('当前筛选没有匹配的周报明细。')
        if re.search(r'删除|更新|drop|insert|update|delete|--|;|\bselect\b|\bunion\b', q, re.I):
            return refuse('仅支持只读周报问数。')
        if re.search(r'每日|每天|按日|最近\s*\d+\s*天|近\s*\d+\s*天|昨天|今天|本周|上周|本月|上月|同比|环比', q):
            return refuse('源数据为周期间汇总，不能生成每日数据或推算相对日期；请使用完整明确周期。')
        if re.search(r'利润|毛利|退款|库存|新客|看后搜人数|商品曝光人数|商品曝光成本|自然流量|支付排名|搜索排名', q):
            return refuse('当前周报问数未提供该指标的可加总定义；不能用消耗、曝光或成交替代。')
        if re.search(r'ROAS', q, re.I):
            return refuse('源成交列为带搜口径，归因窗口未确认；不能冒充标准订单ROAS。可查询带搜成交或带搜ROI。')
        filters, residue = {}, q
        for field in ('channel', 'product'):
            found = []
            for value in self.known_entities[field]:
                pattern = ((r'(?<![A-Za-z0-9])' + re.escape(value) + r'(?![A-Za-z0-9])')
                           if re.fullmatch(r'[A-Za-z0-9 _.-]+', value) else re.escape(value))
                if re.search(pattern, residue, re.I):
                    found.append(value)
                    residue = re.sub(pattern, '', residue, flags=re.I)
            if len(found) > 1:
                return refuse('请一次选择一个工具或查询各渠道，避免不明确的对象组合。')
            if found:
                filters[field] = found[0]
        dates = re.findall(r'\d{4}-\d{2}-\d{2}', q)
        if dates:
            if len(dates) > 2:
                return refuse('请只提供一个完整起止周期。')
            filters.update(start=dates[0], end=dates[-1])
            residue = re.sub(r'\d{4}-\d{2}-\d{2}', '', residue)
        else:
            native = re.search(r'\d{1,2}[./]\d{1,2}\s*[-–—至]\s*\d{1,2}[./]\d{1,2}', q)
            if native:
                filters['start'], filters['end'] = _period(native.group(), self._year)
                residue = residue.replace(native.group(), '')
        # Parse grouping before removing the recognized vocabulary. Multiple
        # requested dimensions must not silently collapse to a single group.
        groups = []
        if re.search(r'每周|按周|各周|周期|趋势', residue):
            groups.append('period')
        if re.search(r'(?:各|按|哪些|哪个|哪款)(?:商品|产品)|(?:商品|产品)(?:排名|汇总|表现)', residue):
            groups.append('product')
        if re.search(r'(?:各|按|哪些|哪个)(?:渠道|工具|平台)|(?:渠道|工具|平台)(?:排名|汇总|表现)', residue):
            groups.append('channel')
        if len(groups) > 1:
            return refuse('当前一次只支持按渠道、商品或原周期中的一个维度分组，请明确选择；未执行替代分组。')
        group = groups[0] if groups else 'channel'
        intent = 'missing' if re.search(r'缺失|缺少|未提供|未披露|没有披露|数据缺口', residue) else 'aggregate'
        requested = []
        for field, pattern in [('spend', r'消耗|花费'), ('revenue', r'成交|收入'),
                               ('impressions', r'曝光'), ('cpm', r'(?<![A-Za-z])CPM(?![A-Za-z])'),
                               ('searchRoi', r'(?<![A-Za-z])ROI(?![A-Za-z])')]:
            if re.search(pattern, residue, re.I):
                requested.append(field)
        vocabulary = ['归因成交金额', '成交金额', '加热曝光', '带搜成交', '带搜ROI', '带搜', '成交', '收入', '消耗', '花费',
                      '曝光', 'CPM', 'ROI', '工具', '平台', '渠道', '商品', '产品', '各渠道', '各平台', '各工具',
                      '周报', '周期', '期间', '每周', '按周', '各周', '趋势', '排名', '最低', '最高', '最少', '最多',
                      '升序', '降序', '从低到高', '从高到低', '合计', '总计', '汇总', '整体', '所有', '全部',
                      '比较', '对比', '统计', '查询', '查看', '请', '帮我看看', '帮我', '看一下', '是多少', '有多少',
                      '哪些', '哪个', '哪款', '缺失', '缺少', '未提供', '未披露', '没有披露', '数据缺口',
                      '多少', '如何', '怎么样', '情况', '的', '和', '与', '在', '到', '至', '从', '各', '按', '是', '总']
        residue = re.sub('|'.join(re.escape(v) for v in sorted(vocabulary, key=len, reverse=True)), '', residue, flags=re.I)
        residue = re.sub(r'[\s，。？！、,:：?！!（）()\-—/]+', '', residue)
        if residue:
            return refuse(f'未识别到“{residue[:60]}”对应的周报对象或语义；未执行全量替代查询。')
        if not requested:
            return refuse('可查询各渠道消耗、曝光、带搜成交、CPM或带搜ROI排序。')
        if intent == 'missing' and any(metric in ('cpm', 'searchRoi') for metric in requested):
            return refuse('缺失检查只支持原始消耗、加热曝光或带搜成交字段。源表比率缺失、公式输入缺失和零分母不可混为一谈，请明确查询原字段。')
        if intent == 'missing' and re.search(r'排名|最低|最高|最少|最多|升序|降序|从低到高|从高到低', q):
            return refuse('当前未定义缺失程度的排名口径；请直接查询哪些渠道、商品或原周期缺失某个原字段。')
        try:
            view = self.filtered(filters)
        except DataError as exc:
            return refuse(str(exc))
        if not view.rows:
            return refuse('当前明确周期与工具范围没有匹配周报明细。')
        table = view._aggregate(view.rows, group)
        # Keep legacy ranking precedence while declaring every requested metric.
        metric = next(field for field in ('cpm', 'searchRoi', 'impressions', 'revenue', 'spend') if field in requested)
        descending = not bool(re.search(r'最低|最少|升序|从低到高', q))
        evidence = view.evidence()
        evidence.update(filters=filters, matchedRows=len(view.rows),
                        sourceRows=sorted(r['source_row'] for r in view.rows))
        sort = dict(field='period_start' if group == 'period' else group if intent == 'missing' else metric,
                    direction='asc' if group == 'period' or intent == 'missing' or not descending else 'desc')
        plan = query_plan(evidence=evidence, source_precision=PRECISION, intent=intent,
                          group=group, metric=metric, metrics=requested, filters=filters, sort=sort)
        grouped = defaultdict(list)
        for row in view.rows:
            key = (row['period_start'], row['period_end']) if group == 'period' else row[group]
            grouped[key].append(row)
        for item in table:
            key = (item['period_start'], item['period_end']) if group == 'period' else item[group]
            subset = grouped[key]
            source_rows = sorted(r['source_row'] for r in subset)
            item['sourceRows'] = source_rows
            item['evidence'] = dict(datasetId=view.dataset_id, source=view.source, scope=dict(view.scope),
                                    sourceRows=source_rows, rows=len(subset), sourcePrecision=PRECISION,
                                    url=view.provenance['url'], capturedAt=view.provenance['capturedAt'],
                                    rawFileSha256=view.provenance['rawFileSha256'])
            item['coverageByMetric'] = {}
            for definition in plan['metricDefinitions']:
                field, inputs = definition['id'], definition['inputFields']
                known_rows = sorted(r['source_row'] for r in subset if all(r.get(f) is not None for f in inputs))
                missing_rows = sorted(set(source_rows) - set(known_rows))
                item['coverageByMetric'][field] = dict(
                    knownRows=len(known_rows), totalRows=len(subset), missingRows=len(missing_rows),
                    complete=not missing_rows, ratio=len(known_rows) / len(subset),
                    knownSourceRows=known_rows, missingSourceRows=missing_rows,
                    valueStatus='missing_input' if missing_rows else 'zero_denominator'
                    if definition['aggregation'] == 'ratio_of_sums' and item[field] is None else 'available')
            if intent == 'missing':
                missing_rows = sorted({source_row for coverage in item['coverageByMetric'].values()
                                       for source_row in coverage['missingSourceRows']})
                item.update(missingRows=len(missing_rows), totalRows=len(subset),
                            coverageRatio=(len(subset) - len(missing_rows)) / len(subset),
                            missingSourceRows=missing_rows)
        if intent == 'missing':
            table = [item for item in table if item['missingRows']]
            table.sort(key=(lambda row: row['period_start']) if group == 'period' else (lambda row: row[group]))
        elif group != 'period':
            table.sort(key=lambda r: (r[metric] is None, -(r[metric] or 0) if descending else (r[metric] or 0)))
        if intent == 'missing':
            missing_rows = sorted({source_row for item in table for source_row in item['missingSourceRows']})
            group_label = dict(channel='渠道', product='商品', period='原周期')[group]
            answer = (f'匹配{len(view.rows)}行周报明细；{len(table)}个{group_label}存在请求原字段缺失，'
                      f'缺失源行{len(missing_rows)}/{len(view.rows)}。' if table else
                      f'匹配{len(view.rows)}行周报明细；请求的原字段均已披露，未发现缺失。')
            answer += ' 仅列至少有一个请求原字段缺失的分组；覆盖率表示字段披露，不表示归因可比性。'
            answer += ' 数值0是已披露值，不算缺失；缺失不补零，已知成交小计不能替代完整成交或ROI。'
            answer += ' 范围限定为当前筛选与问题条件的交集；金额及指标来自源表展示约数，未恢复底层精确值。'
            return dict(base, answer=answer, sql='', table=table, evidence=evidence, queryPlan=plan,
                        calculation=dict(groupBy=group, metric=metric, sourcePrecision=PRECISION))
        metrics = view._metrics(view.rows)
        money = lambda v: f'≈¥{v:,.2f}' if v is not None else '未知'
        answer = f'匹配{len(view.rows)}行周报明细；消耗{money(metrics["spend"])}。'
        coverage = metrics['revenueCoverage']
        if coverage['complete']:
            answer += f' {REVENUE_LABEL}合计{money(metrics["revenue"])}。'
        else:
            answer += (f' {REVENUE_LABEL}存在缺失，整体成交与整体ROI未知；已知成交小计'
                       f'{money(metrics["knownRevenue"])}，覆盖{coverage["knownRows"]}/{coverage["totalRows"]}行，不能替代整体。')
        if metric == 'cpm':
            answer += ' CPM按汇总消耗÷加热曝光×1000计算，不平均源表CPM，展示舍入可能造成差异。'
        if metric == 'searchRoi':
            answer += ' 带搜ROI仅在该组收入完整且消耗非零时计算；归因窗口未确认，不是利润ROI或标准订单ROAS。'
        answer += ' 仅按原生周期间统计，未拆每日；范围限定为当前筛选与问题条件的交集。'
        answer += f' 按{dict(channel="渠道", product="商品", period="原周期")[group]}分组。'
        if '趋势' in q and len(grouped) < 2:
            answer += ' 当前只有一个分组观测，不能据此判断趋势。'
        if any(r[metric] is None for r in table):
            answer += ' 缺失结果显示未知，排在已知值之后，不参与完整效率比较。'
        answer += ' 金额及指标来自源表展示约数，未恢复底层精确值。'
        result = dict(base, answer=answer, sql='', table=table,
                      calculation=dict(groupBy=group, metric=metric, sourcePrecision=PRECISION),
                      queryPlan=plan, evidence=evidence)
        return result
