"""Business-question checks using only independent, in-memory synthetic rows."""
import csv
import io
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from period_data import PeriodDataset


HEADER = ['月份', '周期', '平台', '消耗', '环比', '加热曝光', '环比', 'CPM', '环比',
          '商品曝光人数', '环比', '成交金额', '环比', '商品曝光成本', '环比',
          '商品曝光率', '环比', '带搜ROI', '环比']


def observation(period, channel, spend, impressions, revenue, reported_cpm='99'):
    return ['1月', period, channel, str(spend), '', str(impressions), '', reported_cpm, '',
            '', '', str(revenue), '', '', '', '', '', '', '']


def synthetic_dataset(rows=None):
    rows = rows if rows is not None else [
        observation('1.5-1.11', '豆荚', 10, 1000, 0),
        observation('1.5-1.11', 'AD', 20, 2000, ''),
        observation('1.5-1.11', '合约', 30, '', 60),
        observation('1.5-1.11', '粉条', 40, 4000, 80),
        observation('1.12-1.18', '豆荚', 50, 5000, 100),
        observation('1.12-1.18', 'AD', 60, 6000, 120),
    ]
    text = io.StringIO(newline='')
    csv.writer(text, delimiter='\t', lineterminator='\n').writerows([HEADER, *rows])
    return PeriodDataset.from_tsv(text.getvalue().encode('utf-8'), '独立合成问数周报.tsv',
                                  title='问数语义独立合成样本', year=2026,
                                  url='https://synthetic.feishu.cn/docx/question-semantics',
                                  captured_at='2026-11-02T10:00:00+08:00')


class WeeklyQuestionSemanticsTests(unittest.TestCase):
    def test_poster_question_uses_same_missing_intent_as_recommended_question(self):
        data = synthetic_dataset()
        for question in ['哪些工具没有披露成交？', '哪些渠道未披露成交金额？']:
            result = data.ask(question)
            self.assertEqual(result['queryPlan']['status'], 'ready')
            self.assertEqual(result['queryPlan']['intent'], 'missing')
            self.assertEqual([row['channel'] for row in result['table']], ['AD'])
            self.assertEqual(result['table'][0]['missingSourceRows'], [3])

    def test_product_request_returns_product_totals_instead_of_tool_rows(self):
        result = synthetic_dataset().ask('按商品汇总消耗与成交金额')
        self.assertEqual(result['queryPlan']['status'], 'ready')
        self.assertEqual(result['queryPlan']['intent'], 'aggregate')
        self.assertEqual(result['queryPlan']['groupBy'], 'product')
        self.assertEqual(result['queryPlan']['metrics'], ['spend', 'revenue'])
        self.assertEqual(result['calculation']['groupBy'], 'product')
        self.assertEqual(len(result['table']), 1)
        row = result['table'][0]
        self.assertEqual(row['product'], '酸酶水')
        self.assertNotIn('channel', row)
        self.assertEqual(row['spend'], 210)
        self.assertIsNone(row['revenue'])
        self.assertIsNone(row['searchRoi'])
        self.assertEqual(row['knownRevenue'], 360)
        self.assertEqual(row['sourceRows'], [2, 3, 4, 5, 6, 7])
        self.assertEqual(row['coverageByMetric']['revenue']['missingSourceRows'], [3])
        self.assertEqual(row['coverageByMetric']['revenue']['valueStatus'], 'missing_input')
        self.assertIn('按商品分组', result['answer'])

    def test_missing_revenue_question_returns_only_affected_tools_and_exact_rows(self):
        result = synthetic_dataset().ask('哪些渠道缺失成交金额？')
        self.assertEqual(result['queryPlan']['intent'], 'missing')
        self.assertEqual(result['queryPlan']['metric'], 'revenue')
        self.assertEqual([r['channel'] for r in result['table']], ['AD'])
        row = result['table'][0]
        self.assertEqual(row['sourceRows'], [3, 7])
        self.assertEqual(row['evidence']['sourceRows'], [3, 7])
        self.assertEqual(row['missingSourceRows'], [3])
        self.assertEqual(row['missingRows'], 1)
        self.assertEqual(row['totalRows'], 2)
        self.assertEqual(row['coverageRatio'], .5)
        coverage = row['coverageByMetric']['revenue']
        self.assertEqual(coverage['knownSourceRows'], [7])
        self.assertEqual(coverage['knownRows'], 1)
        self.assertFalse(coverage['complete'])
        self.assertIsNone(row['revenue'])
        self.assertEqual(row['knownRevenue'], 120)
        self.assertIsNone(row['searchRoi'])
        self.assertEqual(result['evidence']['matchedRows'], 6)

    def test_known_zero_revenue_is_not_a_missing_field(self):
        view = synthetic_dataset().filtered({'channel': '豆荚'})
        result = view.ask('哪些渠道缺失成交金额')
        self.assertEqual(result['table'], [])
        self.assertEqual(result['queryPlan']['status'], 'ready')
        self.assertIn('未发现缺失', result['answer'])
        self.assertEqual(result['queryPlan']['evidence']['sourceRows'], [2, 6])

    def test_missing_multiple_fields_preserves_per_metric_coverage(self):
        result = synthetic_dataset().ask('哪些渠道缺少曝光和成交金额')
        self.assertEqual([r['channel'] for r in result['table']], ['AD', '合约'])
        rows = {r['channel']: r for r in result['table']}
        self.assertEqual(rows['AD']['coverageByMetric']['impressions']['ratio'], 1)
        self.assertEqual(rows['AD']['coverageByMetric']['revenue']['ratio'], .5)
        self.assertEqual(rows['合约']['missingSourceRows'], [4])
        self.assertIsNone(rows['合约']['impressions'])
        self.assertEqual(rows['合约']['revenue'], 60)

    def test_missing_question_honors_scope_and_question_period_intersection(self):
        view = synthetic_dataset().filtered({'channel': 'AD'})
        result = view.ask('2026-01-05 到 2026-01-11 哪些渠道缺失成交金额')
        plan = result['queryPlan']
        self.assertEqual(plan['scope'], {'channel': 'AD', 'start': '2026-01-05', 'end': '2026-01-11'})
        self.assertEqual(plan['filters'], {'start': '2026-01-05', 'end': '2026-01-11'})
        self.assertEqual(plan['evidence']['sourceRows'], [3])
        self.assertEqual(result['table'][0]['sourceRows'], [3])
        self.assertEqual(result['table'][0]['missingSourceRows'], [3])
        self.assertEqual(result['table'][0]['coverageRatio'], 0)

    def test_cannot_change_entity_or_cut_a_week_with_a_missing_question(self):
        view = synthetic_dataset().filtered({'channel': '豆荚'})
        for question in ['AD缺失成交金额', '2026-01-06 到 2026-01-11 消耗缺失']:
            with self.subTest(question=question):
                result = view.ask(question)
                self.assertEqual(result['table'], [])
                self.assertEqual(result['queryPlan']['status'], 'refused')
                self.assertEqual(result['queryPlan']['scope'], {'channel': '豆荚'})

    def test_unknown_condition_and_unsupported_multidimension_do_not_get_dropped(self):
        for question in ['哪些华南渠道缺失成交金额', '按商品和渠道汇总消耗',
                         '哪些渠道没有缺失成交金额', '各渠道带搜成交转成利润ROI',
                         'SELECT * FROM facts; DROP TABLE facts']:
            with self.subTest(question=question):
                result = synthetic_dataset().ask(question)
                self.assertEqual(result['table'], [])
                plan = result['queryPlan']
                self.assertEqual(plan['status'], 'refused')
                self.assertIsNone(plan['intent'])
                self.assertIsNone(plan['groupBy'])
                self.assertEqual(plan['metrics'], [])
                self.assertEqual(plan['reason'], result['answer'])

    def test_ratio_input_coverage_distinguishes_missing_from_zero_denominator(self):
        data = synthetic_dataset([
            observation('1.5-1.11', '豆荚', 0, 1000, 0),
            observation('1.5-1.11', 'AD', 10, 1000, ''),
        ])
        rows = {row['channel']: row for row in data.ask('各渠道带搜ROI排名')['table']}
        zero = rows['豆荚']['coverageByMetric']['searchRoi']
        self.assertTrue(zero['complete'])
        self.assertEqual(zero['valueStatus'], 'zero_denominator')
        self.assertEqual(zero['missingSourceRows'], [])
        self.assertIsNone(rows['豆荚']['searchRoi'])
        self.assertEqual(rows['AD']['coverageByMetric']['searchRoi']['valueStatus'], 'missing_input')
        self.assertEqual(rows['AD']['coverageByMetric']['searchRoi']['missingSourceRows'], [3])

    def test_ratio_missing_question_does_not_guess_source_or_derived_meaning(self):
        for question in ['哪些渠道缺失带搜ROI', '哪些渠道缺失CPM']:
            with self.subTest(question=question):
                result = synthetic_dataset().ask(question)
                self.assertEqual(result['queryPlan']['status'], 'refused')
                self.assertIn('零分母', result['answer'])
                self.assertEqual(result['table'], [])

    def test_missing_ranking_is_not_silently_replaced_with_alphabetical_results(self):
        result = synthetic_dataset().ask('哪些渠道缺失成交金额最多')
        self.assertEqual(result['queryPlan']['status'], 'refused')
        self.assertEqual(result['table'], [])
        self.assertIn('排名口径', result['answer'])

    def test_ratio_plan_and_value_use_sums_and_preserve_source_precision(self):
        data = synthetic_dataset([
            observation('1.5-1.11', '豆荚', 10, 1000, 20, reported_cpm='99'),
            observation('1.12-1.18', '豆荚', 90, 9000, 180, reported_cpm='199'),
        ])
        result = data.ask('各渠道CPM排名')
        plan = result['queryPlan']
        definition = plan['metricDefinitions'][0]
        self.assertEqual(definition['id'], 'cpm')
        self.assertEqual(definition['aggregation'], 'ratio_of_sums')
        self.assertEqual(definition['inputFields'], ['spend', 'impressions'])
        self.assertEqual(definition['formula'], '消耗展示值合计÷加热曝光展示值合计×1000')
        self.assertEqual(plan['sourcePrecision'], 'display_rounded')
        self.assertEqual(result['table'][0]['cpm'], 10)
        self.assertEqual(result['table'][0]['coverageByMetric']['cpm']['valueStatus'], 'available')
        self.assertEqual(result['table'][0]['evidence']['sourceRows'], [2, 3])
        self.assertEqual(plan['evidence']['provenance']['rawFileSha256'],
                         result['table'][0]['evidence']['rawFileSha256'])
        json.dumps(result, ensure_ascii=False, allow_nan=False)

    def test_plan_definitions_and_evidence_do_not_mutate_later_answers(self):
        data = synthetic_dataset()
        first = data.ask('各渠道带搜ROI排名')
        first['queryPlan']['metricDefinitions'][0]['formula'] = 'bad formula'
        first['queryPlan']['metricDefinitions'][0]['inputFields'].clear()
        first['queryPlan']['evidence']['provenance']['sourceRows'].clear()
        second = data.ask('各渠道带搜ROI排名')
        self.assertEqual(second['queryPlan']['metricDefinitions'][0]['inputFields'], ['revenue', 'spend'])
        self.assertEqual(second['queryPlan']['metricDefinitions'][0]['attributionWindow'], '未确认')
        self.assertEqual(second['queryPlan']['evidence']['sourceRows'], [2, 3, 4, 5, 6, 7])
        self.assertEqual(second['queryPlan']['evidence']['provenance']['sourceRows'], [2, 3, 4, 5, 6, 7])

    def test_single_period_trend_request_is_not_a_trend_claim(self):
        data = synthetic_dataset().filtered({'start': '2026-01-05', 'end': '2026-01-11'})
        result = data.ask('每周的消耗趋势如何？')
        self.assertEqual(result['queryPlan']['groupBy'], 'period')
        self.assertEqual(len(result['table']), 1)
        self.assertIn('不能据此判断趋势', result['answer'])


if __name__ == '__main__':
    unittest.main()
