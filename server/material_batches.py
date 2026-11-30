"""In-memory, source-preserving material/batch attachment reconciliation.

This separate attachment never enriches or replaces the weekly dataset, never
infers identity from a name, and never supplies a budget or efficiency model.
The HTTP layer owns explicit preview/replace and process-local retention.
"""
from __future__ import annotations

import copy
import csv
import hashlib
import io
import json
import math
import re
import zipfile
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from core import DataError

SCHEMA_VERSION = 1
PARSER_SEMANTIC_VERSION = 'material_attachment_cny_v1'
MAX_BYTES = 15 * 1024 * 1024
MAX_ROWS = 10000
MAX_COLUMNS = 40
MAX_EXPANDED_BYTES = 100 * 1024 * 1024
MAX_SAFE_CENTS = 2**53 - 1
HEADER = [
    '平台', '账户或来源范围', '投放工具', '商品', '素材ID', '素材名称', '素材类型',
    '批次ID', '发布时间', '期间开始', '期间结束', '基础消耗', '追投消耗', '费用关系',
    '曝光次数', '看后搜成交金额', '归因成交金额', '覆盖状态', '缺口说明', '数据截止',
    '来源表', '来源行', '币种', '金额单位',
]
KEYS = [
    'platform', 'namespace', 'tool', 'product', 'creativeId', 'creativeName', 'creativeType',
    'batchId', 'publishedAt', 'periodStart', 'periodEnd', 'baseSpend', 'reheatSpend', 'costRelation',
    'impressions', 'searchRevenue', 'attributedRevenue', 'coverage', 'gapNote',
    'dataAsOf', 'sourceTitle', 'sourceRow', 'currency', 'amountUnit',
]
FIELD_MAP = dict(zip(HEADER, KEYS))
REQUIRED = {
    'platform', 'namespace', 'tool', 'periodStart', 'periodEnd', 'costRelation',
    'coverage', 'dataAsOf', 'sourceTitle', 'sourceRow', 'currency', 'amountUnit',
}
COST_RELATIONS = {'互斥可相加', '基础已含追投', '待核对'}
COVERAGE_STATUSES = {'已覆盖', '部分覆盖', '不可得', '待核对'}
MONEY_KEYS = {'baseSpend', 'reheatSpend', 'searchRevenue', 'attributedRevenue'}
NOTICES = [
    '本附件由用户导入，尚未与真实业务原表逐项验收；不代表已接通素材后台。',
    '附件中可核对费用小计仅包括身份完整、无冲突、已覆盖且费用关系明确的记录；不是完整素材费用，也不并入周报或预算。',
    '空值、不可得与未出现均不等于零；同名素材不会自动合并。',
    '素材、批次与成交的并列关系不构成因果归因；本附件不提供整体效率或预算建议。',
    '附表仅在当前服务进程内保留，浏览器刷新可继续查看；服务重启后需重新导入。',
]


def _text(value, label, *, required=False, limit=300):
    if value is None:
        value = ''
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal, date)):
        raise DataError(f'{label}须为普通文字或数字。')
    if isinstance(value, float) and not math.isfinite(value):
        raise DataError(f'{label}不能是非有限数字。')
    text = str(value).strip()
    if required and not text:
        raise DataError(f'{label}不能为空。')
    if len(text) > limit or any(ord(c) < 32 for c in text):
        raise DataError(f'{label}过长或含控制字符。')
    return text


def _date(value, label, *, optional=False):
    if value is None or (isinstance(value, str) and not value.strip()):
        if optional:
            return None
        raise DataError(f'{label}不能为空。')
    if isinstance(value, datetime):
        if value.time().isoformat() != '00:00:00':
            raise DataError(f'{label}须为日期，不能丢弃时分秒。')
        value = value.date()
    text = value.isoformat() if isinstance(value, date) else _text(value, label, limit=10)
    try:
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', text):
            raise ValueError()
        date.fromisoformat(text)
    except ValueError:
        raise DataError(f'{label}须为有效YYYY-MM-DD日期。') from None
    return text


def _as_of(value, label):
    if isinstance(value, datetime):
        # Excel has no timezone representation. Midnight may be a date cell;
        # other naive datetimes must not be silently assigned a timezone.
        if value.tzinfo is None and value.time().isoformat() == '00:00:00':
            return value.date().isoformat()
        value = value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = _text(value, label, required=True, limit=64)
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', text):
        return _date(text, label)
    try:
        stamp = datetime.fromisoformat(text.replace('Z', '+00:00'))
        if 'T' not in text or stamp.tzinfo is None or stamp.utcoffset() is None:
            raise ValueError()
    except ValueError:
        raise DataError(f'{label}须为有效日期或带时区的ISO时间。') from None
    return text


def _money(value, label):
    text = _text(value, label, limit=40)
    if not text:
        return None
    if not re.fullmatch(r'\d+(?:\.\d{1,2})?', text):
        raise DataError(f'{label}须为非负人民币元，最多两位小数；不能包含单位、千分位或科学计数法。')
    try:
        cents = int(Decimal(text) * 100)
    except (InvalidOperation, ValueError, OverflowError):
        raise DataError(f'{label}不是有效金额。') from None
    if cents > 10**17:
        raise DataError(f'{label}超出合理金额范围，请核对单位。')
    return cents


def _money_number(cents, label):
    if cents is None:
        return None
    if cents > MAX_SAFE_CENTS:
        raise DataError(f'{label}超出当前可准确核对的金额范围；请拆分附件或核对范围，不会舍入或截断。')
    number = cents / 100
    # A JSON number may lose cents for very large amounts even when Python's
    # integer arithmetic was exact. Reject that presentation, not the cents.
    if Decimal(str(number)) * 100 != cents:
        raise DataError(f'{label}过大，当前数值接口不能按分准确显示；请拆分核对范围。')
    return number


def _integer(value, label, *, required=False):
    text = _text(value, label, required=required, limit=30)
    if not text:
        return None
    # Excel numeric integer cells arrive as int; reject textual fractions.
    if not re.fullmatch(r'\d+', text) or int(text) > 10**15:
        raise DataError(f'{label}须为非负整数。')
    result = int(text)
    if required and result == 0:
        raise DataError(f'{label}须为正整数。')
    return result


def _headers(values):
    if len(values) > MAX_COLUMNS:
        raise DataError('素材附表不能超过40列。')
    headers = [_text(value, '表头', required=True, limit=80) for value in values]
    if len(set(headers)) != len(headers):
        raise DataError('素材附表表头去除首尾空格后必须唯一。')
    if set(headers) != set(HEADER):
        raise DataError('素材附表须完整使用24列中文模板；未知、多义或缺少的字段不能静默丢弃。')
    return headers


def _read_csv(payload):
    for encoding in ('utf-8-sig', 'gb18030'):
        try:
            decoded = payload.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise DataError('素材CSV须使用UTF-8或GB18030编码。')
    try:
        reader = csv.reader(io.StringIO(decoded, newline=''), strict=True)
        headers = _headers(next(reader))
        result = []
        for file_row, values in enumerate(reader, 2):
            if not any(str(value).strip() for value in values):
                continue
            if len(values) != len(headers):
                raise DataError(f'文件第{file_row}行列数与表头不一致。')
            result.append((file_row, dict(zip(headers, values))))
            if len(result) > MAX_ROWS:
                raise DataError('素材附表最多10,000条记录。')
        return result
    except (csv.Error, StopIteration):
        raise DataError('无法读取素材CSV，请检查引号和表头。') from None


def _read_xlsx(payload):
    import openpyxl
    book = None
    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            if sum(item.file_size for item in archive.infolist()) > MAX_EXPANDED_BYTES:
                raise DataError('Excel解压体积过大，请缩小素材附表。')
        book = openpyxl.load_workbook(io.BytesIO(payload), read_only=True, data_only=False)
        if not book.worksheets:
            raise DataError('素材Excel没有可读取的工作表。')
        sheet = book.worksheets[0]
        if ((sheet.max_column is not None and sheet.max_column > MAX_COLUMNS) or
                (sheet.max_row is not None and sheet.max_row > MAX_ROWS + 1)):
            raise DataError('素材Excel最多10,000条记录且不能超过40列。')
        # Read the actual XML rows instead of trusting a stale/underreported
        # worksheet dimension, which can otherwise silently omit records.
        sheet.reset_dimensions()
        lines = sheet.iter_rows()
        header_cells = next(lines)
        if any(cell.data_type == 'f' for cell in header_cells):
            raise DataError('素材Excel表头不能包含公式。')
        headers = _headers([cell.value for cell in header_cells])
        result = []
        for file_row, cells in enumerate(lines, 2):
            if file_row > MAX_ROWS + 1:
                raise DataError('素材Excel不能超过10,000个数据行位置，请清理多余空行。')
            if any(cell.data_type == 'f' for cell in cells):
                raise DataError(f'文件第{file_row}行包含公式，请先核对并粘贴为值。')
            values = [cell.value for cell in cells]
            if not any(value is not None and str(value).strip() for value in values):
                continue
            if len(values) > len(headers):
                raise DataError(f'文件第{file_row}行列数与表头不一致。')
            # XLSX omits empty trailing cells from XML; these are legitimate
            # blank fields, unlike a ragged delimited-text record.
            values.extend([None] * (len(headers) - len(values)))
            for name in ('素材ID', '批次ID', '账户或来源范围', '来源行'):
                value = values[headers.index(name)]
                if isinstance(value, (int, float)) and not isinstance(value, bool) and abs(value) >= 10**15:
                    raise DataError(f'文件第{file_row}行{name}是过长数字单元格；Excel精度可能已丢失，请回原始来源核对并以文本保存。')
            result.append((file_row, dict(zip(headers, values))))
            if len(result) > MAX_ROWS:
                raise DataError('素材附表最多10,000条记录。')
        return result
    except DataError:
        raise
    except Exception:
        raise DataError('无法读取素材Excel；仅支持无密码.xlsx，首个工作表使用完整模板。') from None
    finally:
        if book is not None:
            book.close()


def _parse_row(file_row, record):
    source = {FIELD_MAP[key]: value for key, value in record.items()}
    row = {}
    cents = {}
    for key, value in source.items():
        label = f'文件第{file_row}行{HEADER[KEYS.index(key)]}'
        if key in MONEY_KEYS:
            cents[key] = _money(value, label)
            row[key] = _money_number(cents[key], label)
        elif key in ('periodStart', 'periodEnd', 'publishedAt'):
            row[key] = _date(value, label, optional=key == 'publishedAt')
        elif key == 'dataAsOf':
            row[key] = _as_of(value, label)
        elif key in ('sourceRow', 'impressions'):
            row[key] = _integer(value, label, required=key == 'sourceRow')
        else:
            row[key] = _text(value, label, required=key in REQUIRED,
                             limit=1000 if key in ('sourceTitle', 'gapNote') else 300)
    if row['periodStart'] > row['periodEnd']:
        raise DataError(f'文件第{file_row}行期间开始不能晚于期间结束。')
    if row['costRelation'] not in COST_RELATIONS:
        raise DataError(f'文件第{file_row}行费用关系须选择：互斥可相加、基础已含追投、待核对。')
    if row['coverage'] not in COVERAGE_STATUSES:
        raise DataError(f'文件第{file_row}行覆盖状态须选择：已覆盖、部分覆盖、不可得、待核对。')
    if row['coverage'] != '已覆盖' and not row['gapNote']:
        raise DataError(f'文件第{file_row}行非完整覆盖须填写缺口说明。')
    # Compare the source's own date part only; no timezone is inferred for
    # the native reporting period and this check does not prove maturity.
    as_of_date = row['dataAsOf'][:10]
    if as_of_date < row['periodStart']:
        raise DataError(f'文件第{file_row}行数据截止早于期间开始；未来计划不属于已发生素材附件。')
    if row['coverage'] == '已覆盖' and as_of_date < row['periodEnd']:
        raise DataError(f'文件第{file_row}行数据截止早于期间结束，不能标为已覆盖；请改为部分覆盖并填写缺口说明。')
    if row['currency'].casefold() not in ('cny', '人民币'):
        raise DataError(f'文件第{file_row}行币种须明确为人民币或CNY。')
    if row['amountUnit'].casefold() not in ('yuan', '元'):
        raise DataError(f'文件第{file_row}行金额单位须明确为元或yuan。')
    row['currency'], row['amountUnit'] = 'CNY', 'yuan'
    if row['coverage'] == '不可得' and (
            any(value is not None for value in cents.values()) or row['impressions'] is not None):
        raise DataError(f'文件第{file_row}行标为不可得，不能同时填写数值（包括零）。')
    base, heat = cents['baseSpend'], cents['reheatSpend']
    if row['costRelation'] == '基础已含追投' and base is not None and heat is not None and heat > base:
        raise DataError(f'文件第{file_row}行追投消耗不能大于已包含追投的基础消耗。')
    cost = (base + heat if base is not None and heat is not None else None) if row['costRelation'] == '互斥可相加' else (
        base if row['costRelation'] == '基础已含追投' else None)
    row.update(fileRow=file_row, identityStatus='complete' if row['creativeId'] and row['batchId'] else 'incomplete',
               issues=[], conflictCandidate=False, eligible=False,
               publishedAfterPeriodStart=bool(row['publishedAt'] and row['publishedAt'] > row['periodStart']),
               totalCost=_money_number(cost, f'文件第{file_row}行费用合计'))
    if row['identityStatus'] == 'incomplete':
        row['issues'].append('素材ID或批次ID待补；不按名称匹配，不纳入费用小计。')
    if row['coverage'] != '已覆盖':
        row['issues'].append('覆盖不完整；不纳入费用小计，缺项不视为零。')
    if cost is None:
        row['issues'].append('费用关系待核对或组成金额缺失；费用合计保持未知。')
    if row['publishedAfterPeriodStart']:
        row['issues'].append('发布时间晚于统计期间开始，素材时间关系待核对；不纳入费用小计。')
    return row, cost


def _mark_conflicts(rows):
    identities, materials = defaultdict(list), defaultdict(list)
    for index, row in enumerate(rows):
        if row['identityStatus'] == 'complete':
            identity = tuple(row[k] for k in ('platform', 'namespace', 'creativeId', 'batchId', 'tool', 'periodStart', 'periodEnd'))
            identities[identity].append(index)
        if row['creativeId']:
            materials[tuple(row[k] for k in ('platform', 'namespace', 'creativeId', 'tool'))].append(index)
    duplicate, overlapping = set(), set()
    for group in identities.values():
        if len(group) > 1:
            duplicate.update(group)
    # Sorted-interval sweep is O(n log n), including the all-overlapping case;
    # marking all members does not require materializing every conflict pair.
    for group in materials.values():
        ordered = sorted(group, key=lambda index: rows[index]['periodStart'])
        representative, furthest_end = None, ''
        for index in ordered:
            row = rows[index]
            if representative is not None and row['periodStart'] <= furthest_end:
                overlapping.update((representative, index))
            if row['periodEnd'] > furthest_end:
                representative, furthest_end = index, row['periodEnd']
    for index in duplicate | overlapping:
        rows[index]['conflictCandidate'] = True
        if index in duplicate:
            rows[index]['issues'].append('稳定身份重复候选；保留各源行，不纳入费用小计。')
        if index in overlapping:
            rows[index]['issues'].append('同素材同工具的统计期间相交；需核对批次与重复计费，不纳入费用小计。')


def _filters(filters):
    if not isinstance(filters, dict) or set(filters) - {'start', 'end', 'channel', 'product'}:
        raise DataError('素材筛选须为start/end/channel/product组成的对象。')
    clean = {}
    for key, value in filters.items():
        if value is None or value == '':
            continue
        if not isinstance(value, str):
            raise DataError('素材筛选条件须使用文字值。')
        value = value.strip()
        if not value:
            continue
        clean[key] = _date(value, '筛选日期') if key in ('start', 'end') else _text(value, '筛选对象', limit=300)
    if clean.get('start', '0000') > clean.get('end', '9999'):
        raise DataError('筛选开始日期不能晚于结束日期。')
    return clean


class MaterialAttachment:
    """Parsed immutable-by-interface attachment; all views are fresh copies."""

    def __init__(self, rows, costs, *, attachment_id, dataset_id, filename):
        self.attachment_id = attachment_id
        self.dataset_id = dataset_id
        self.filename = filename
        self._rows = copy.deepcopy(rows)
        self._costs = tuple(costs)

    def view(self, filters):
        scope = _filters(filters)
        selected = [index for index, row in enumerate(self._rows) if
                    row['periodStart'] >= scope.get('start', '0000') and
                    row['periodEnd'] <= scope.get('end', '9999') and
                    (not scope.get('channel') or row['tool'] == scope['channel']) and
                    (not scope.get('product') or row['product'] == scope['product'])]
        rows = [self._rows[index] for index in selected]
        eligible = [index for index in selected if self._rows[index]['eligible']]
        cents = sum(self._costs[index] for index in eligible)
        counts = dict(totalRows=len(rows), attachmentRows=len(self._rows),
                      identityCompleteRows=sum(row['identityStatus'] == 'complete' for row in rows),
                      identityIncompleteRows=sum(row['identityStatus'] == 'incomplete' for row in rows),
                      conflictRows=sum(row['conflictCandidate'] for row in rows),
                      publicationConflictRows=sum(row['publishedAfterPeriodStart'] for row in rows),
                      coverageIncompleteRows=sum(row['coverage'] != '已覆盖' for row in rows),
                      costUnknownRows=sum(row['totalCost'] is None for row in rows), eligibleRows=len(eligible))
        notices = list(NOTICES)
        if scope.get('start') or scope.get('end'):
            notices.append('日期筛选只保留被完整包含的原期间，不拆分批次；相交但未完整包含的记录不进入当前视图。')
        return dict(schemaVersion=SCHEMA_VERSION, datasetId=self.dataset_id, attachmentId=self.attachment_id,
                    filename=self.filename, currency='CNY', amountUnit='yuan', scope=scope,
                    rows=copy.deepcopy(rows), counts=counts,
                    totals=dict(knownCostSubtotal=_money_number(cents, '附件可核对费用小计') if eligible else None,
                                eligibleRows=len(eligible), totalRows=len(rows)), notices=notices)

    def preview(self):
        return dict(self.view({}), canCommit=True)


def parse_attachment(payload: bytes, filename: str, dataset_id: str) -> MaterialAttachment:
    """Parse without network, filesystem writes, or modification of main data."""
    if not isinstance(payload, bytes) or not 0 < len(payload) <= MAX_BYTES:
        raise DataError('素材附表须为非空文件且不超过15MB。')
    if not isinstance(filename, str) or not isinstance(dataset_id, str):
        raise DataError('素材文件名与主数据版本须为文字。')
    filename = _text(filename, '文件名', required=True, limit=180)
    if filename in ('.', '..') or '/' in filename or '\\' in filename:
        raise DataError('素材文件名不能包含路径。')
    dataset_id = _text(dataset_id, '主数据版本', required=True, limit=128)
    if filename.lower().endswith('.csv'):
        records = _read_csv(payload)
    elif filename.lower().endswith('.xlsx'):
        records = _read_xlsx(payload)
    else:
        raise DataError('素材附表仅支持.csv或无密码.xlsx。')
    if not records:
        raise DataError('素材附表至少需要一条记录；空模板不能替换已导入附件。')
    rows, costs = [], []
    for file_row, record in records:
        row, cents = _parse_row(file_row, record)
        rows.append(row)
        costs.append(cents)
    _mark_conflicts(rows)
    attachment_id = hashlib.sha256(json.dumps(
        dict(parser=PARSER_SEMANTIC_VERSION, datasetId=dataset_id,
             format=filename.rsplit('.', 1)[-1].lower(), rawSha256=hashlib.sha256(payload).hexdigest()),
        sort_keys=True, separators=(',', ':')).encode()).hexdigest()[:24]
    for row, cents in zip(rows, costs):
        row['rowId'] = hashlib.sha256(f'{attachment_id}:{row["fileRow"]}'.encode()).hexdigest()[:24]
        row['eligible'] = (row['identityStatus'] == 'complete' and not row['conflictCandidate'] and
                           not row['publishedAfterPeriodStart'] and row['coverage'] == '已覆盖' and cents is not None)
    result = MaterialAttachment(rows, costs, attachment_id=attachment_id, dataset_id=dataset_id, filename=filename)
    result.view({})  # Validate the complete subtotal before any preview/commit.
    return result


def template_csv() -> bytes:
    """Header-only template; no fictional company records or financial values."""
    output = io.StringIO(newline='')
    csv.writer(output, lineterminator='\r\n').writerow(HEADER)
    return output.getvalue().encode('utf-8-sig')
