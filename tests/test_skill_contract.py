"""Behavioral/contract checks for the skill package itself (docs, registry, documented commands)."""
import json, re, subprocess, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from vip3.tools import TOOLS

EXPECTED_TOOLS = {
    'get_company_profile', 'get_financial_statements', 'get_stock_price', 'get_announcements',
    'download_filing', 'read_filing_page', 'get_snapshot', 'calculate_financial_metrics',
    'verify_primary_claim', 'prepare_evidence', 'run_financial_model', 'run_research', 'get_research_run',
    'compare_opportunities', 'screen_stocks', 'run_backtest', 'run_reverse_dcf', 'run_multibagger_test',
    'run_portfolio_stress', 'run_wealth_scenario', 'collect_company', 'collect_optional_tushare',
    'get_valuation_history', 'find_primary_rows', 'download_recent_reports', 'suggest_primary_claims',
    'calculate_roic', 'get_market_universe', 'backtest_from_archive',
}


class SkillContractTests(unittest.TestCase):
    def test_frontmatter(self):
        text = (ROOT / 'SKILL.md').read_text(encoding='utf-8')
        m = re.match(r'^---\n(.*?)\n---\n', text, re.S)
        self.assertIsNotNone(m, 'SKILL.md frontmatter missing')
        fields = dict(re.findall(r'^([a-z_]+):\s*(.*)$', m.group(1), re.M))
        self.assertEqual(fields.get('name'), ROOT.name)
        self.assertRegex(fields.get('name', ''), r'^[a-z0-9]+(?:-[a-z0-9]+)*$')
        desc = fields.get('description', '')
        self.assertTrue(20 < len(desc) <= 1024, 'description must be within the 1024-character skill limit')

    def test_markdown_links_resolve(self):
        files = [ROOT / 'SKILL.md', ROOT / 'README.md', ROOT / 'QUICKSTART_CN.md', *sorted((ROOT / 'references').glob('*.md'))]
        checked = 0
        for f in files:
            for target in re.findall(r'\]\(([^)]+)\)', f.read_text(encoding='utf-8')):
                if target.startswith(('http://', 'https://', '#')):
                    continue
                checked += 1
                self.assertTrue((f.parent / target).exists(), f'{f.name}: broken link {target}')
        self.assertGreater(checked, 5)

    def test_documented_commands_exist(self):
        text = (ROOT / 'SKILL.md').read_text(encoding='utf-8')
        blocks = re.findall(r'```bash\n(.*?)```', text, re.S)
        self.assertTrue(blocks)
        for line in '\n'.join(blocks).splitlines():
            m = re.search(r'python\s+(scripts/\S+\.py)', line)
            if m:
                self.assertTrue((ROOT / m.group(1)).exists(), 'missing script ' + m.group(1))
            for ref in re.findall(r'(examples/\S+\.(?:json|csv))', line):
                self.assertTrue((ROOT / ref).exists(), 'missing example ' + ref)

    def test_tool_registry_matches_documented_surface(self):
        self.assertEqual(set(TOOLS), EXPECTED_TOOLS)
        for name, (schema, fn) in TOOLS.items():
            self.assertEqual(schema['name'], name)
            self.assertIsInstance(schema['description'], str)
            self.assertEqual(schema['inputSchema']['type'], 'object')
            required = set(schema['inputSchema'].get('required', []))
            self.assertTrue(required <= set(schema['inputSchema']['properties']), name)

    def test_examples_are_valid_and_safe_defaults(self):
        for f in sorted((ROOT / 'examples').glob('*.json')):
            json.loads(f.read_text(encoding='utf-8'))
        review = json.loads((ROOT / 'examples/review_template.json').read_text(encoding='utf-8'))
        self.assertEqual(review['source_status'], 'UNKNOWN')
        self.assertEqual(review['economic_status'], 'UNKNOWN')
        self.assertFalse(review['risk_policy']['user_confirmed'])
        mcp = json.loads((ROOT / 'examples/mcp_config.template.json').read_text(encoding='utf-8'))
        self.assertIn('value-investing-pro', mcp['mcpServers'])

    def test_documented_workflow_smoke(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / 'smoke.sqlite')
            demo = subprocess.run([sys.executable, str(ROOT / 'scripts/demo_v3.py')], cwd=str(ROOT), text=True, capture_output=True)
            self.assertEqual(demo.returncode, 0, demo.stderr)
            out = json.loads(demo.stdout)
            self.assertEqual(out['dataset'], 'SYNTHETIC ONLY')
            self.assertEqual(out['decision']['action'], 'DEFER')
            run = subprocess.run([sys.executable, str(ROOT / 'scripts/run.py'), str(ROOT / 'examples/v3_case.json'), '--db', db], cwd=str(ROOT), text=True, capture_output=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            result = json.loads(run.stdout)
            self.assertEqual(result['version'], '3.0.0')
            self.assertEqual(result['decision']['action'], 'DEFER')
            self.assertTrue(all(v['status'] == 'PASS' for v in result['independent_audit'].values()))
            tools = subprocess.run([sys.executable, str(ROOT / 'scripts/vip.py'), '--db', db, 'tools'], cwd=str(ROOT), text=True, capture_output=True)
            self.assertEqual(tools.returncode, 0, tools.stderr)
            self.assertEqual(len(json.loads(tools.stdout)), len(TOOLS))


if __name__ == '__main__':
    unittest.main()
