"""P3 中文报告显示单位、百分比、精度与 manifest 严格校验回归测试。"""
import copy
import tempfile
import unittest
from pathlib import Path

from _support import ROOT
from vip.v3.store import Store
from vip.v3 import pipeline, report
from test_p3_02_report_review import populate, case


class ChineseReportFormattingTests(unittest.TestCase):
    def test_chinese_display_units_percent_precision_and_internal_value_preserved(self):
        from test_p3_02_report_review import populate, case, S
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'db.sqlite') as db:
                populate(db)
                result = pipeline.evaluate(db, case())
                base_ps = result['scenarios']['base']['valuation']['per_share']
                revenue = result['data']['actual']['revenue']
                g = report.generate(result, {
                    'business_quality': '基准内在价值为 {{field:valuation.base.per_share}}，营业收入为 {{field:historical.revenue}}。',
                    'counterarguments': ['关注 {{field:risk.stress.loss_vs_price}} 与 {{field:valuation.base.return_ceiling}}。'],
                }, workflow_id='w-zh', case=case())
                fields, md, manifest = g['data']['fields'], g['markdown'], g['manifest']
                # Internal frozen values and canonical units remain unchanged (no precision loss).
                self.assertEqual(fields['valuation.base.per_share']['value'], base_ps)
                self.assertEqual(fields['valuation.base.per_share']['unit'], 'CNY/share')
                self.assertEqual(manifest['fields']['valuation.base.per_share']['value'], base_ps)
                self.assertEqual(fields['historical.revenue']['value'], revenue)
                self.assertEqual(fields['historical.revenue']['unit'], 'CNY_bn')
                # Chinese display with 2-decimal rounding and explicit display_unit.
                self.assertEqual(fields['valuation.base.per_share']['display'], f'{base_ps:,.2f} 元/股')
                self.assertEqual(fields['valuation.base.per_share']['display_unit'], '元/股')
                self.assertEqual(fields['historical.revenue']['display'], f'{revenue * 10:,.2f} 亿元')
                self.assertEqual(fields['historical.revenue']['display_unit'], '亿元')
                self.assertEqual(fields['valuation.base.return_ceiling']['display'], f"{fields['valuation.base.return_ceiling']['value']:,.2f} 元/股")
                ratio = fields['valuation.base.terminal_share_ev']
                self.assertIn('ratio', (ratio['format'],))
                self.assertEqual(ratio['unit'], 'ratio')
                self.assertEqual(ratio['display_unit'], '%')
                self.assertTrue(ratio['display'].endswith('%'))
                self.assertEqual(ratio['display'], f"{ratio['value'] * 100:.2f}%")
                loss = fields['risk.stress.loss_vs_price']
                self.assertEqual(loss['display_unit'], '%')
                self.assertTrue(loss['display'].endswith('%'))
                # Markdown is Chinese, uses Chinese units, and keeps program/evidence references.
                for expected in ('# 价值投资研究报告：', '## 1. 结论与置信边界', '## 2. 历史财务事实',
                                 '## 3. 条件估值、价值区间与压力', '## 5. 决策门槛与行动审查状态',
                                 '## 10. 独立反方审查状态', '| 情景 | 状态 | 内在价值/股 |',
                                 '悲观（bear）', '基准（base）', '乐观（bull）', '亿元', '元/股', '%',
                                 '精度与单位说明', '显示四舍五入不改变估值、门槛或篡改校验标准'):
                    self.assertIn(expected, md)
                self.assertNotIn('| Metric |', md)
                self.assertNotIn('| Scenario |', md)
                self.assertIn(fields['valuation.base.per_share']['display'], md)
                self.assertIn(fields['historical.revenue']['display'], md)
                # Statuses and applicability labels are localized in Chinese Markdown.
                self.assertIn('可用（AVAILABLE）', md)
                self.assertIn('未知（UNKNOWN）', md)
                self.assertIn('适用（APPLICABLE）', md)
                self.assertEqual(fields['meta.model_applicability']['value'], 'APPLICABLE')
                self.assertEqual(report.REPORT_DATA_SCHEMA, 'vip-report-data-2')
                self.assertEqual(report.REPORT_MANIFEST_SCHEMA, 'vip-report-manifest-2')
                # Manifest contains display_unit and strict verification still passes/fails on tamper.
                self.assertIn('display_unit', manifest['fields']['valuation.base.per_share'])
                ver = report.verify_report(result, manifest, data=g['data'], markdown_bytes=g['markdown_bytes'])
                self.assertTrue(ver['ok'], ver['errors'])
                m_disp = copy.deepcopy(manifest)
                m_disp['fields']['historical.revenue']['display'] = '1.00 亿元'
                self.assertFalse(report.verify_report(result, m_disp, data=g['data'], markdown_bytes=g['markdown_bytes'])['ok'])
                m_unit = copy.deepcopy(manifest)
                m_unit['fields']['historical.revenue']['display_unit'] = '元'
                self.assertFalse(report.verify_report(result, m_unit, data=g['data'], markdown_bytes=g['markdown_bytes'])['ok'])
                m_old = copy.deepcopy(manifest)
                m_old['fields']['historical.revenue'].pop('display_unit')
                self.assertFalse(report.verify_report(result, m_old, data=g['data'], markdown_bytes=g['markdown_bytes'])['ok'])
                # Copied rounded Chinese display amount is rejected in narrative.
                with self.assertRaisesRegex(ValueError, 'placeholders'):
                    report.generate(result, {'summary': 'Base is ' + fields['valuation.base.per_share']['display']})
                with self.assertRaisesRegex(ValueError, 'placeholders'):
                    report.generate(result, {'summary': 'Revenue is ' + fields['historical.revenue']['display'].replace(' 亿元', '')})
                # Normal numeric variants of rounded display values are also rejected.
                for copied in ('Revenue is 4,237 亿元', 'Revenue is 4237 亿元',
                               'Base is 116.1 元/股', 'Base is 116.100 元/股'):
                    with self.assertRaisesRegex(ValueError, 'placeholders'):
                        report.generate(result, {'summary': copied})
                # Negative rounded displays reject both signed and absolute magnitude copies.
                r_neg = copy.deepcopy(result)
                r_neg['downside']['stress_loss_vs_price'] = -0.03996
                neg_fields = report.extract_fields(r_neg)
                self.assertEqual(neg_fields['risk.stress.loss_vs_price']['display'], '-4.00%')
                for copied in ('Loss is -4.00%', 'Magnitude is 4.00%', 'Magnitude is 4%'):
                    with self.assertRaisesRegex(ValueError, 'placeholders'):
                        report.generate(r_neg, {'summary': copied})
                # Old report manifest schema cannot pass strict verification.
                m_schema = copy.deepcopy(manifest)
                m_schema['schema'] = 'vip-report-manifest-1'
                self.assertFalse(report.verify_report(result, m_schema, data=g['data'], markdown_bytes=g['markdown_bytes'])['ok'])
                # Placeholders use localized Chinese display consistently.
                g_ph = report.generate(result, {'summary': '动作 {{field:decision.action}}，状态 {{field:valuation.base.status}}'}, case=case())
                self.assertIn('暂缓（信息/审查不足）（DEFER）', g_ph['markdown'])
                self.assertIn('可估值（VALUED）', g_ph['markdown'])

    def test_display_rounding_edge_cases_do_not_change_internal_precision(self):
        self.assertEqual(report._format_value(-0.00001, 'CNY/share', 'number'), '0.00 元/股')
        self.assertEqual(report._format_value(1.23456, 'CNY_bn', 'number'), '12.35 亿元')
        self.assertEqual(report._format_value(1.23456, 'shares_bn', 'number'), '12.35 亿股')
        self.assertEqual(report._format_value(0.123456, '', 'ratio'), '12.35%')
        self.assertEqual(report._format_value(0.123456, '', 'percent'), '12.35%')
        self.assertEqual(report._format_value(-0.00001, '', 'ratio'), '0.00%')
        self.assertEqual(report._format_value(-0.00001, '%', 'percent'), '0.00%')
        self.assertEqual(report._format_value(-0.00001, 'ratio', 'ratio'), '0.00%')
        self.assertEqual(report._format_value(None, 'CNY_bn', 'number'), 'UNKNOWN')
        self.assertEqual(report._format_value(3, '', 'number'), '3')


if __name__ == '__main__':
    unittest.main()
