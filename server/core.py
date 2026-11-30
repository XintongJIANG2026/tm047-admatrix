"""Auditable local analytics. No external model calls or ad-account mutations."""
from __future__ import annotations

import csv
import hashlib
import io
import math
import random
import re
import sqlite3
from datetime import date, datetime, timedelta

FIELDS = ['date', 'channel', 'product', 'spend', 'revenue', 'orders', 'clicks', 'impressions']
NUMERIC = FIELDS[3:]
ALIASES = {
    'date': ['日期', '时间', '统计日期', 'date', 'day'],
    'channel': ['渠道', '投放渠道', '平台', 'channel', 'platform'],
    'product': ['商品', '商品名称', '产品', '品类', 'product', 'sku'],
    'spend': ['消耗', '广告消耗', '总消耗', '花费', '投放费用', 'spend', 'cost'],
    'revenue': ['归因成交金额', '成交金额', '支付金额', '销售额', 'gmv', 'revenue'],
    'orders': ['订单数', '成交订单数', '订单', 'orders', 'conversions'],
    'clicks': ['点击数', '点击', 'clicks'],
    'impressions': ['曝光数', '曝光', '展现数', 'impressions'],
}


class DataError(ValueError):
    pass


def normalize(records):
    if not records or len(records) > 100000:
        raise DataError('请上传含 1–100,000 行数据的报表。')
    normalized_headers = [str(k).strip().lower() if k is not None else '' for k in records[0]]
    if not all(normalized_headers) or len(set(normalized_headers)) != len(normalized_headers):
        raise DataError('表头不能空白，去除空格和大小写后也必须唯一。')
    headers = dict(zip(normalized_headers, records[0]))
    # Avoid dropping mixed currency/unit/attribution metadata into one numeric total.
    for names, accepted, label in [
        (['currency', '币种', '货币'], {'cny', 'rmb', '人民币', '¥', '￥'}, '币种'),
        (['amount_unit', '金额单位', '单位'], {'yuan', '元', '人民币元', 'cny'}, '金额单位'),
        (['attribution_window', 'attribution_window_days', '归因窗口', '归因窗口天数'], None, '归因窗口'),
    ]:
        keys = [headers[n] for n in names if n in headers]
        values = {str(r.get(k, '')).strip().lower() for r in records for k in keys if str(r.get(k, '')).strip()}
        if len(values) > 1:
            raise DataError(f'报表包含多个{label}，请按一致口径拆分后导入，不能直接合计。')
        if values and accepted is not None and not values <= accepted:
            raise DataError(f'当前仅支持人民币元；报表{label}需先完成显式换算并保留核对依据。')
    mapping = {}
    for key, aliases in ALIASES.items():
        found = [headers[a] for a in aliases if a in headers]
        if len(found) > 1:
            raise DataError(f'{key} 对应多个字段 {found}，请按模板明确保留一个指标口径。')
        if found:
            mapping[key] = found[0]
    required = ['date', 'channel', 'spend', 'revenue']
    missing = [k for k in required if k not in mapping]
    if missing:
        raise DataError('缺少必需字段：' + '、'.join(missing) + '。请下载导入模板。')
    rows, seen = [], set()
    for line, record in enumerate(records, 2):
        row = {}
        for key in FIELDS:
            raw = record.get(mapping.get(key), None)
            absent = raw is None or str(raw).strip() in ['', 'nan', 'NaT', 'None']
            if key in required and absent:
                raise DataError(f'第 {line} 行 {key} 为空；缺失值不会自动补 0。')
            if key == 'date':
                text = raw.date().isoformat() if isinstance(raw, datetime) else str(raw).strip().replace('/', '-')
                try:
                    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', text):
                        raise ValueError()
                    row[key] = date.fromisoformat(text).isoformat()
                except ValueError:
                    raise DataError(f'第 {line} 行日期无效，请使用 YYYY-MM-DD。')
            elif key in ['channel', 'product']:
                row[key] = '未标注' if absent else str(raw).strip()[:120]
            elif absent:
                row[key] = None
            else:
                try:
                    number = float(str(raw).replace(',', '').replace('¥', '').replace('￥', '').strip())
                except ValueError:
                    raise DataError(f'第 {line} 行 {key} 不是有效数字。')
                if not math.isfinite(number) or number < 0:
                    raise DataError(f'第 {line} 行 {key} 必须是非负有限数字。退款调整请先统一净额口径。')
                if number > 1e15 or (0 < number < 1e-8):
                    raise DataError(f'第 {line} 行 {key} 数值范围异常，请检查金额单位或科学计数法。')
                if key in ['orders', 'clicks', 'impressions'] and number != int(number):
                    raise DataError(f'第 {line} 行 {key} 必须为整数。')
                row[key] = number
        signature = tuple(row.values())
        if signature in seen:
            raise DataError(f'第 {line} 行与之前记录完全重复，请核对报表粒度，避免重复计费。')
        seen.add(signature)
        rows.append(row)
    return rows


def parse_upload(payload, filename):
    if len(payload) > 15 * 1024 * 1024:
        raise DataError('文件超过 15 MB，请按日期拆分后上传。')
    if filename.lower().endswith('.xlsx'):
        import openpyxl
        import zipfile
        try:
            with zipfile.ZipFile(io.BytesIO(payload)) as archive:
                if sum(i.file_size for i in archive.infolist()) > 100 * 1024 * 1024:
                    raise DataError('Excel 解压体积过大，请缩小报表。')
            book = openpyxl.load_workbook(io.BytesIO(payload), read_only=True, data_only=True)
            sheet = book.worksheets[0]
            values = sheet.iter_rows(values_only=True)
            header = next(values)
            if len(header) > 100 or any(x is None for x in header) or len(set(header)) != len(header):
                raise DataError('首行表头需非空、唯一，且不超过 100 列。')
            records = []
            for line in values:
                if not any(v is not None for v in line):
                    continue
                records.append(dict(zip(header, line)))
                if len(records) > 100000:
                    raise DataError('Excel 超过 100,000 行。')
            book.close()
        except DataError:
            raise
        except Exception:
            raise DataError('无法读取 Excel。仅支持无密码 .xlsx；首个工作表首行为表头，公式需先保存计算结果。')
    elif filename.lower().endswith('.csv'):
        for encoding in ['utf-8-sig', 'gb18030']:
            try:
                text = payload.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        else:
            raise DataError('无法识别 CSV 编码，请导出为 UTF-8。')
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames or any(not h.strip() for h in reader.fieldnames) or len(set(reader.fieldnames)) != len(reader.fieldnames):
            raise DataError('CSV 表头不能为空或重复。')
        records = list(reader)
    else:
        raise DataError('支持 .xlsx 和 .csv，请将旧版 .xls 另存为 .xlsx。')
    return normalize(records)


def demo_rows():
    rng = random.Random(47)
    rows = []
    channels = [('巨量千川', 2300, 3.4), ('小红书聚光', 1100, 2.1), ('腾讯广告', 950, 2.8), ('阿里妈妈', 1500, 3.1)]
    for d in range(28):
        for channel, budget, roas in channels:
            for product, factor in [('酸酶水', 1.0), ('白棉片', .75), ('修护精华', .65)]:
                spend = round(budget * factor * rng.uniform(.8, 1.2), 2)
                revenue = round(spend * roas * rng.uniform(.72, 1.28), 2)
                clicks = int(spend / rng.uniform(1.2, 2.8))
                rows.append(dict(date=(date(2026, 9, 11) + timedelta(days=d)).isoformat(), channel=channel,
                                 product=product, spend=spend, revenue=revenue,
                                 orders=int(revenue / 190), clicks=clicks, impressions=clicks * rng.randint(30, 60)))
    return rows


def total(rows, field):
    # A partially missing metric is unknown, not a smaller total.
    if not rows or any(r[field] is None for r in rows): return None
    value = sum(r[field] for r in rows)
    if not math.isfinite(value): raise DataError(f'{field} 汇总溢出，请检查金额单位。')
    return round(value, 2)


def aggregate(rows, key):
    groups = {}
    for row in rows:
        groups.setdefault(row[key], []).append(row)
    result = []
    for label, subset in groups.items():
        item = {key: label, **{f: total(subset, f) for f in NUMERIC}}
        item['roas'] = round(item['revenue'] / item['spend'], 4) if item['spend'] else None
        result.append(item)
    return sorted(result, key=lambda x: x.get('spend', 0), reverse=True)


class Dataset:
    def __init__(self, rows=None, source='demo', filename='演示报表（合成数据）'):
        self.rows = rows if rows is not None else demo_rows()
        self.source = source
        self.filename = filename
        self.dataset_id = hashlib.sha256(repr(self.rows).encode()).hexdigest()[:16]
        self.scope = {}
        self.known_entities = {field: sorted({r[field] for r in self.rows}) for field in ['channel', 'product']}
        self.contract = dict(currency='CNY' if source == 'demo' else 'UNKNOWN',
                             amountUnit='yuan' if source == 'demo' else 'UNKNOWN',
                             attributionWindow='合成同口径' if source == 'demo' else '',
                             revenueBasis='platform_attributed', confirmed=source == 'demo', comparable=source == 'demo')

    def with_contract(self, payload):
        if not isinstance(payload, dict) or set(payload) - {'currency', 'amountUnit', 'attributionWindow', 'revenueBasis', 'confirmed', 'comparable'}:
            raise DataError('口径确认字段无效。')
        if payload.get('currency') != 'CNY' or payload.get('amountUnit') != 'yuan' or payload.get('revenueBasis') != 'platform_attributed':
            raise DataError('当前模板要求统一人民币元和平台归因成交口径；其他口径请先转换。')
        window = payload.get('attributionWindow')
        if not isinstance(window, str) or not 1 <= len(window.strip()) <= 100:
            raise DataError('请填写实际核对的归因窗口/平台口径说明（1–100字）。')
        if payload.get('confirmed') is not True or not isinstance(payload.get('comparable'), bool):
            raise DataError('请明确确认口径，并填写跨渠道是否可比较。')
        updated = Dataset(self.rows, self.source, self.filename)
        updated.dataset_id = self.dataset_id
        updated.scope = dict(self.scope)
        updated.known_entities = self.known_entities
        updated.contract = dict(payload, attributionWindow=window.strip(), confirmedAt=datetime.now().astimezone().isoformat())
        return updated

    def filtered(self, filters=None):
        if filters is None:
            return self
        if not isinstance(filters, dict) or set(filters) - {'start', 'end', 'channel', 'product'}:
            raise DataError('筛选条件必须是 start/end/channel/product 组成的对象。')
        clean = {}
        for key, value in filters.items():
            if value is None or value == '':
                continue
            if not isinstance(value, str):
                raise DataError('筛选条件必须使用文字值。')
            value = value.strip()
            if not value:
                continue
            if key in ['start', 'end']:
                try:
                    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
                        raise ValueError()
                    date.fromisoformat(value)
                except ValueError:
                    raise DataError('筛选日期须为有效 YYYY-MM-DD。')
            elif value not in self.known_entities[key]:
                raise DataError(f'未知{dict(channel="渠道", product="商品")[key]}：{value}。请从当前数据选项选择。')
            clean[key] = value
        if clean.get('start', '0000') > clean.get('end', '9999'):
            raise DataError('开始日期不能晚于结束日期。')
        if not clean:
            return self
        combined = {**self.scope, **clean}
        if 'start' in self.scope:
            combined['start'] = max(self.scope['start'], clean.get('start', self.scope['start']))
        if 'end' in self.scope:
            combined['end'] = min(self.scope['end'], clean.get('end', self.scope['end']))
        for field in ['channel', 'product']:
            if field in self.scope and field in clean and self.scope[field] != clean[field]:
                raise DataError('不能在已限定对象的子集切换到其他对象，请从原始数据集重新筛选。')
        rows = [r for r in self.rows if
                r['date'] >= clean.get('start', '0000') and r['date'] <= clean.get('end', '9999') and
                all(r[k] == v for k, v in clean.items() if k in ['channel', 'product'])]
        subset = Dataset(rows, self.source, self.filename)
        subset.dataset_id = self.dataset_id
        subset.scope = combined
        subset.known_entities = self.known_entities
        subset.contract = self.contract
        return subset

    def evidence(self):
        return dict(datasetId=self.dataset_id, rows=len(self.rows), source=self.source, filename=self.filename, scope=self.scope, contract=self.contract)

    def summary(self):
        kpis = {f: total(self.rows, f) for f in NUMERIC}
        if not self.rows:
            kpis.update(spend=0, revenue=0)
        kpis['roas'] = round(kpis['revenue'] / kpis['spend'], 4) if kpis['spend'] else None
        missing = {f: sum(r[f] is None for r in self.rows) for f in NUMERIC}
        warnings = [f'{f} 缺失 {n} 行，汇总显示为空，未补零。' for f, n in missing.items() if n]
        warnings.append('跨渠道成交金额按原报表累加，可能重复归因；不能视作去重销售额或因果增量。')
        if self.source == 'demo':
            warnings.insert(0, '演示数据为程序合成，不代表公司真实业绩。')
        elif not self.contract['confirmed']:
            warnings.insert(0, '金额单位、归因口径尚未确认；请在数据中心核对，不可直接执行跨渠道预算情景。')
        dates = sorted({r['date'] for r in self.rows})
        daily = sorted(aggregate(self.rows, 'date'), key=lambda x: x['date'])
        return dict(source=self.source, filename=self.filename, rows=len(self.rows), dateRange=[dates[0], dates[-1]] if dates else [], filters=self.scope,
                    datasetId=self.dataset_id, contract=self.contract, kpis=kpis, channels=aggregate(self.rows, 'channel'),
                    products=aggregate(self.rows, 'product'), daily=daily,
                    quality=dict(warnings=warnings, missing=missing, dates=len(dates), duplicates=0))

    def ask(self, question):
        q = str(question).strip()
        if not q or len(q) > 500:
            raise DataError('请输入 1–500 字的问题。')
        base = dict(evidence=self.evidence(), mode='规则解析 · 本地计算 · 0 模型 Token', limitations=[
            '仅支持指标汇总、按渠道/商品/日期比较及明确日期筛选；未接入大模型。',
            '报表只能说明关联和表现，不能证明广告带来因果增量。'])
        if not self.rows:
            return {**base, 'answer': '当前筛选范围没有匹配记录，请调整日期、渠道或商品。', 'sql': '', 'table': []}
        if re.search(r'删除|更新|drop|insert|update|delete|--|;|\bselect\b|\bunion\b', q, re.I):
            return {**base, 'answer': '仅支持只读业务问数，请用中文描述需要比较的指标。', 'sql': '', 'table': []}
        if re.search(r'上周|本周|昨天|昨日|今天|今日|上月|本月|去年|今年|同比|环比|退款|毛利|利润|库存|新客', q):
            return {**base, 'answer': '当前数据或日期语义不足以回答。请使用明确 YYYY-MM-DD 日期或“最近N天”，并查询当前已提供的指标；相对天数以报表最新日期为准。', 'sql': '', 'table': []}
        if re.search(r'(?<![A-Za-z0-9])ROI(?![A-Za-z0-9])', q, re.I):
            return {**base, 'answer': '请先确认 ROI 的业务定义。当前可计算 ROAS（归因成交金额÷广告消耗），没有毛利/退款/成本数据，无法计算利润 ROI。可以改问“各渠道 ROAS 排名”。', 'sql': '', 'table': []}
        if not re.search(r'消耗|花费|预算|销售|成交|收入|GMV|ROAS|订单|点击|曝光|渠道|平台|商品|产品|趋势|表现|概览|效率', q, re.I):
            return {**base, 'answer': '这个问题超出当前问数范围。可以问“各渠道 ROAS 排名”“酸酶水的成交金额”或“最近7天每日消耗趋势”。', 'sql': '', 'table': []}
        group = 'date' if re.search(r'每日|每天|趋势|按日', q) else 'product' if re.search(r'各商品|各产品|商品排名|产品排名|按商品|哪款商品|哪个商品|商品表现', q) else 'channel'
        filters, params, conditions = {}, [], []
        for field in ['channel', 'product']:
            def mentioned(value):
                if value.casefold() not in q.casefold():
                    return False
                if re.fullmatch(r'[A-Za-z0-9 _.-]+', value):
                    return bool(re.search(r'(?<![A-Za-z0-9])'+re.escape(value)+r'(?![A-Za-z0-9])', q, re.I))
                return value in q
            candidates = [v for v in sorted(self.known_entities[field], key=lambda x: (-len(x), x)) if mentioned(v)]
            found = [v for i,v in enumerate(candidates) if not any(v in longer for longer in candidates[:i])]
            if found:
                conditions.append(f'{field} IN ({",".join("?" for _ in found)})')
                params.extend(found)
                filters[field] = found
        # Unparsed entities or unsupported requests must not become full-data queries.
        residue = q
        for values in filters.values():
            for value in values:
                residue = re.sub(re.escape(value), '', residue, flags=re.I)
        residue = re.sub(r'\d{4}-\d{2}-\d{2}|(?:最近|近)\d{1,3}天', '', residue)
        vocabulary = ['广告消耗','成交金额','归因成交','投入产出','订单数','点击数','曝光数','每日','每天','按日','各渠道','各平台','各商品','各产品',
                      '渠道','平台','商品','产品','消耗','花费','预算','销售','成交','收入','订单','点击','曝光','趋势','表现','概览','效率','回报',
                      'ROAS','GMV','CTR','CVR','CPC','CPM','排名','从低到高','从高到低','升序','降序','最高','最低','最多','最少','最大','最小',
                      '帮我看看','帮我','看一下','值得进一步关注','进一步关注','哪些','哪款','哪个','如何','怎么样','怎么','为什么','原因',
                      '对比','比较','分解','统计','查询','查看','合计','总计','整体','所有','全部','当前','情况','下降','上升','是多少','有多少','多少',
                      '请','各','按','的','和','与','在','到','至','从','是','了','总']
        residue = re.sub('|'.join(re.escape(v) for v in sorted(vocabulary, key=len, reverse=True)), '', residue, flags=re.I)
        residue = re.sub(r'[\s，。？！、,:：?！!（）()\-—/0-9]+', '', residue)
        if residue:
            return {**base, 'answer': f'未识别到“{residue[:60]}”对应的数据对象或查询语义；未执行全量替代查询。请选择已知渠道/商品和支持的指标。', 'sql': '', 'table': []}
        if '的' in q and not filters:
            subject = q.split('的', 1)[0].strip()
            generic = re.search(r'渠道|平台|商品|产品|每天|每日|消耗|花费|预算|销售|成交|收入|订单|点击|曝光|趋势|最近|\d{4}-\d{2}-\d{2}|ROAS|GMV', subject, re.I)
            if subject and not generic:
                return {**base, 'answer': f'未识别到“{subject}”对应的数据对象，请核对当前渠道或商品名称；未执行全量替代查询。', 'sql': '', 'table': []}
        dates = re.findall(r'\d{4}-\d{2}-\d{2}', q)
        if dates:
            for value in dates:
                try: date.fromisoformat(value)
                except ValueError: raise DataError('问题中的日期无效。')
            start, end = dates[0], dates[-1]
            if start > end:
                raise DataError('问题中的开始日期不能晚于结束日期。')
            conditions += ['date >= ?', 'date <= ?']
            params += [start, end]
            filters['dateRange'] = [start, end]
        else:
            match = re.search(r'(?:最近|近)(\d{1,3})天', q)
            if match:
                end = max(r['date'] for r in self.rows)
                start = (date.fromisoformat(end) - timedelta(days=max(1, int(match[1])) - 1)).isoformat()
                conditions.append('date >= ?')
                params.append(start)
                filters['dateRange'] = [start, end]
        sums = ', '.join(f'CASE WHEN COUNT({f})=COUNT(*) THEN ROUND(SUM({f}),2) END AS {f}' for f in NUMERIC)
        where = ' WHERE ' + ' AND '.join(conditions) if conditions else ''
        ratio_metric = next((name for name in ['ctr', 'cvr', 'cpc', 'cpm'] if re.search(r'(?<![A-Za-z])'+name+r'(?![A-Za-z])', q, re.I)), None)
        metric = ratio_metric or ('roas' if re.search(r'效率|ROAS|回报|投入产出', q, re.I) else 'clicks' if '点击' in q else 'impressions' if '曝光' in q else 'orders' if '订单' in q else 'spend' if re.search(r'消耗|花费|预算', q) and not re.search(r'成交|收入|销售|GMV', q, re.I) else 'revenue')
        sort = metric + ' IS NULL, ' + metric + (' ASC' if re.search(r'最低|最少|最小|从低到高|升序', q) else ' DESC')
        if group == 'date': sort = 'date ASC'
        ratios = []
        for name, numerator, denominator, scale in [('ctr','clicks','impressions',1),('cvr','orders','clicks',1),('cpc','spend','clicks',1),('cpm','spend','impressions',1000)]:
            ratios.append(f'CASE WHEN COUNT({numerator})=COUNT(*) AND COUNT({denominator})=COUNT(*) THEN ROUND({scale}.0*SUM({numerator})/NULLIF(SUM({denominator}),0),6) END AS {name}')
        sql = f'SELECT {group}, {sums}, ROUND(SUM(revenue)/NULLIF(SUM(spend),0),4) AS roas, {", ".join(ratios)} FROM facts{where} GROUP BY {group} ORDER BY {sort} LIMIT 100'
        db = sqlite3.connect(':memory:')
        db.row_factory = sqlite3.Row
        db.execute('CREATE TABLE facts (date TEXT, channel TEXT, product TEXT, spend REAL, revenue REAL, orders REAL, clicks REAL, impressions REAL)')
        db.executemany('INSERT INTO facts VALUES (?,?,?,?,?,?,?,?)', [tuple(r[f] for f in FIELDS) for r in self.rows])
        table = [dict(r) for r in db.execute(sql, params)]
        matched = db.execute('SELECT COUNT(*) FROM facts' + where, params).fetchone()[0]
        db.close()
        if not table:
            answer = ('当前全局筛选范围内没有匹配记录，请检查日期、渠道或商品名称。' if self.scope
                      else '当前数据集中没有匹配记录，请检查日期、渠道或商品名称。')
        else:
            sum_spend = sum(r['spend'] for r in table)
            sum_revenue = sum(r['revenue'] for r in table)
            yuan_confirmed = (self.contract.get('confirmed') is True and self.contract.get('currency') == 'CNY'
                              and self.contract.get('amountUnit') == 'yuan')
            currency_symbol = '¥' if yuan_confirmed else ''
            answer = f'匹配 {matched} 行报表：消耗 {currency_symbol}{sum_spend:,.2f}，报表归因成交 {currency_symbol}{sum_revenue:,.2f}。'
            if not yuan_confirmed:
                answer += ' 金额按原报表数值汇总，币种和金额单位尚未确认。'
            if sum_spend: answer += f' 汇总 ROAS 为 {sum_revenue / sum_spend:.2f}（成交金额÷消耗）。'
            if metric in ['orders', 'clicks', 'impressions']:
                label = dict(orders='订单数', clicks='点击数', impressions='曝光数')[metric]
                if any(r[metric] is None for r in table):
                    answer += f' {label}存在缺失，完整汇总未知；未自动补 0。'
                else: answer += f' {label}合计 {sum(r[metric] for r in table):,.0f}。'
            if ratio_metric:
                if any(r[ratio_metric] is None for r in table):
                    answer += f' {ratio_metric.upper()}的分子/分母有缺失或分母为0，相关结果显示为空。'
                formula = dict(ctr='点击数÷曝光数', cvr='订单数÷点击数', cpc='消耗÷点击数', cpm='消耗÷曝光数×1000')[ratio_metric]
                answer += f' {ratio_metric.upper()}按{formula}计算，见明细列。'
            answer += f' 按 {dict(channel="渠道", product="商品", date="日期")[group]} 展示计算结果。'
            if self.scope:
                answer += (' 在当前全局筛选范围内，进一步按问题中的筛选条件查询。' if filters
                           else ' 在当前全局筛选范围内汇总全部匹配记录。')
            elif filters:
                answer += ' 查询范围由问题中的筛选条件限定。'
            else:
                answer += ' 查询范围为当前数据集全部记录。'
            if re.search(r'最近|近\d+天', q): answer += f' 最近N天以数据最新日期 {max(r["date"] for r in self.rows)} 为基准。'
            if re.search(r'为什么|归因|原因', q): answer += ' 当前结果是描述性分解，无法由这些字段认定原因。'
            if len(table) == 100: answer += ' 结果最多展示 100 组，汇总仅涵盖显示组。'
        base['evidence'].update(filters=filters, matchedRows=matched, parameters=params)
        return {**base, 'answer': answer, 'sql': sql, 'table': table}

    def optimize(self, budget, objective='balanced', max_change=.2):
        if not self.contract['confirmed'] or not self.contract['comparable']:
            raise DataError('请先在数据中心确认人民币元、归因窗口和跨渠道可比口径；未确认的报表不生成预算情景。')
        try: budget, max_change = float(budget), float(max_change)
        except (ValueError, TypeError): raise DataError('预算和调整范围必须是数字。')
        if not math.isfinite(budget) or not 1 <= budget <= 1e9:
            raise DataError('预算需在 1 元至 10 亿元之间。')
        budget = round(budget, 2)
        if not math.isfinite(max_change) or not 0 <= max_change <= .5:
            raise DataError('调整范围需为 0–50%。')
        if objective not in ['balanced', 'revenue', 'efficiency']:
            raise DataError('未知优化目标。')
        # An explicitly confirmed contract does not make absent or invalid
        # observations usable. Adapters can construct Dataset directly, so
        # enforce the same financial eligibility as normalize before grouping,
        # dividing or estimating a response. Check the current filtered rows.
        for row in self.rows:
            for field in ('spend', 'revenue'):
                value = row.get(field)
                if value is None:
                    raise DataError('当前范围的历史消耗或成交存在缺失，不能生成预算情景；缺失不会补零。')
                if (isinstance(value, bool) or not isinstance(value, (int, float))
                        or value < 0 or value > 1e15 or 0 < value < 1e-8
                        or not math.isfinite(value)):
                    raise DataError('历史消耗和成交须为范围合理的非负有限数字，请先核对源数据与单位。')
        channels = [r for r in aggregate(self.rows, 'channel') if r['spend'] > 0]
        if not channels: raise DataError('消耗全部为零，无法建立预算情景。')
        historical = sum(c['spend'] for c in channels)
        current = [budget * c['spend'] / historical for c in channels]
        weights, cvs, penalty_cvs, daily_counts = [], [], [], []
        for c in channels:
            daily = aggregate([r for r in self.rows if r['channel'] == c['channel']], 'date')
            roi = [r['revenue']/r['spend'] for r in daily if r['spend']]
            daily_counts.append(len(roi))
            mean = sum(roi)/len(roi)
            # Sparse history is uncertainty, not evidence of zero volatility.
            observed_cv = math.sqrt(sum((v-mean)**2 for v in roi)/len(roi)) / mean if mean else 0
            cv = observed_cv if len(roi) >= 7 else max(observed_cv, .5)
            cvs.append(observed_cv)
            penalty_cvs.append(cv)
            weights.append(1 if objective == 'revenue' else 1/(1+cv*(2 if objective == 'efficiency' else 1)))
        # Log response is an explicit scenario assumption, not a fitted causal model.
        def response(i, x):
            c = channels[i]
            return c['revenue'] * math.log1p(3 * x / c['spend']) / math.log(4)
        def marginal(i, x):
            c = channels[i]
            penalty = 0 if objective == 'revenue' else (.15 if objective == 'balanced' else .35)
            return weights[i] * c['revenue'] * 3 / (c['spend'] + 3*x) / math.log(4) - penalty * (x/current[i] - 1)
        lower = [x * (1-max_change) for x in current]
        upper = [x * (1+max_change) for x in current]
        def at_lambda(lam):
            result = []
            for i in range(len(channels)):
                lo, hi = lower[i], upper[i]
                for _ in range(48):
                    mid = (lo+hi)/2
                    if marginal(i, mid) > lam: lo = mid
                    else: hi = mid
                result.append((lo+hi)/2)
            return result
        lo = min(marginal(i, upper[i]) for i in range(len(channels))) - 1
        hi = max(marginal(i, lower[i]) for i in range(len(channels))) + 1
        for _ in range(60):
            mid = (lo+hi)/2
            if sum(at_lambda(mid)) > budget: lo = mid
            else: hi = mid
        proposed = at_lambda((lo+hi)/2)
        # Exact cents conservation with at most sub-cent deviation from bounds.
        cents = [int(x * 100) for x in proposed]
        residual = round(budget*100) - sum(cents)
        order = sorted(range(len(cents)), key=lambda i: proposed[i]*100-cents[i], reverse=True)
        for k in range(residual): cents[order[k % len(order)]] += 1
        proposed = [x/100 for x in cents]
        baseline = sum(response(i, b) for i, b in enumerate(current))
        estimate = sum(response(i, b) for i, b in enumerate(proposed))
        allocations = [dict(channel=c['channel'], current=round(current[i], 2), proposed=proposed[i],
                            lowerBound=round(lower[i], 2), upperBound=round(upper[i], 2), dailyRoasCV=round(cvs[i], 4), stabilityPenaltyCV=round(penalty_cvs[i], 4),
                            referenceShare=round(current[i]/budget, 6),
                            observedDays=daily_counts[i], historyChange=round(proposed[i]/c['spend']-1, 6),
                            delta=round(proposed[i]-current[i], 2), estimatedRevenue=round(response(i, proposed[i]), 2)) for i,c in enumerate(channels)]
        dates = sorted({r['date'] for r in self.rows})
        return dict(allocations=allocations, currentBudget=round(historical, 2), budget=budget,
                    estimatedRevenue=round(estimate, 2), baselineRevenue=round(baseline, 2),
                    estimatedLift=round(estimate/baseline-1, 6) if baseline else None,
                    period=[dates[0], dates[-1]],
                    totalBudgetChange=round(budget/historical-1, 6),
                    warnings=[f'{c["channel"]}仅有{daily_counts[i]}个有效消耗日；稳定偏好使用保守缺省惩罚，不能据此认定稳定。' for i,c in enumerate(channels) if daily_counts[i] < 7],
                    method='约束凹优化 · 对数响应情景 · 非强化学习模型', evidence=self.evidence(),
                    assumptions=['当前方案按历史渠道份额等比例缩放至目标预算；调整范围约束的是该参考方案。',
                                 '对数饱和曲线参数为预设假设，未训练、未做因果识别，成交估算不能当作承诺收益。',
                                 '均衡/稳定偏好采用历史日 ROAS 波动惩罚；这不等于真实风险概率，也不是直接最大化 ROAS。',
                                 '预算对应所选报表同等时长；只有一个渠道时无法形成跨渠道预算调整。',
                                 '零消耗渠道不参与优化；退款、毛利、库存、跨平台重复归因尚未纳入。',
                                 '此方案仅供人工复核，不连接广告账户、不自动执行投放。'])


def to_csv(records):
    buffer = io.StringIO()
    if records:
        writer = csv.DictWriter(buffer, fieldnames=list(records[0]))
        writer.writeheader()
        for record in records:
            # Prevent spreadsheet formula interpretation in exported text fields.
            writer.writerow({k: "'"+v if isinstance(v, str) and v.startswith(('=', '+', '-', '@', '\t', '\r')) else v for k,v in record.items()})
    return ('\ufeff' + buffer.getvalue()).encode('utf-8')
