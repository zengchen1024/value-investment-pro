"""Contract checks for the published Skill directory and package surface."""
import json, re, subprocess, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _support import ROOT, subprocess_env
from vip.cli import COMMANDS
from vip.v3.tools import TOOLS

SKILL_DIR = ROOT / 'skills' / 'value-investing-pro'
EXPECTED_TOOLS = {
    'get_company_profile', 'get_financial_statements', 'get_stock_price', 'get_announcements',
    'download_filing', 'read_filing_page', 'get_snapshot', 'calculate_financial_metrics',
    'verify_primary_claim', 'prepare_evidence', 'run_financial_model', 'run_research', 'get_research_run',
    'compare_opportunities', 'screen_stocks', 'run_backtest', 'run_reverse_dcf', 'run_multibagger_test',
    'run_portfolio_stress', 'run_wealth_scenario', 'collect_company', 'collect_optional_tushare',
    'get_valuation_history', 'find_primary_rows', 'download_recent_reports', 'suggest_primary_claims',
    'calculate_roic', 'get_market_universe', 'backtest_from_archive',
    'workflow_start', 'workflow_status', 'workflow_resume', 'workflow_list',
    'workflow_submit_assumptions', 'workflow_verify', 'workflow_get_artifact',
    'get_adversarial_bindings', 'submit_adversarial_review', 'submit_review_response',
    'list_adversarial_reviews', 'get_workflow_report', 'verify_workflow_report',
}


class SkillContractTests(unittest.TestCase):
    def test_published_skill_directory(self):
        self.assertTrue((SKILL_DIR / 'SKILL.md').is_file())
        self.assertTrue((SKILL_DIR / 'references').is_dir())
        self.assertEqual(SKILL_DIR.name, 'value-investing-pro')
        self.assertEqual(SKILL_DIR.parent.name, 'skills')

    def test_frontmatter(self):
        """Check the published skill directory, independent of the repository root name."""
        text = (SKILL_DIR / 'SKILL.md').read_text(encoding='utf-8')
        m = re.match(r'^---\n(.*?)\n---\n', text, re.S)
        self.assertIsNotNone(m, 'SKILL.md frontmatter missing')
        fields = dict(re.findall(r'^([a-z_]+):\s*(.*)$', m.group(1), re.M))
        self.assertEqual(fields.get('name'), SKILL_DIR.name)
        self.assertRegex(fields.get('name', ''), r'^[a-z0-9]+(?:-[a-z0-9]+)*$')
        desc = fields.get('description', '')
        self.assertTrue(20 < len(desc) <= 1024, 'description must be within the 1024-character skill limit')

    def test_markdown_links_resolve(self):
        files = [SKILL_DIR / 'SKILL.md', *sorted((SKILL_DIR / 'references').glob('*.md')),
                 ROOT / 'README.md', ROOT / 'QUICKSTART_CN.md']
        checked = 0
        for f in files:
            for target in re.findall(r'\]\(([^)]+)\)', f.read_text(encoding='utf-8')):
                if target.startswith(('http://', 'https://', '#')):
                    continue
                checked += 1
                self.assertTrue((f.parent / target).exists(), f'{f.name}: broken link {target}')
        self.assertGreater(checked, 5)

    def test_documented_commands_exist(self):
        text = (SKILL_DIR / 'SKILL.md').read_text(encoding='utf-8')
        blocks = re.findall(r'```bash\n(.*?)```', text, re.S)
        self.assertTrue(blocks)
        seen_vip = 0
        for line in '\n'.join(blocks).splitlines():
            line = line.strip()
            if line.startswith('vip '):
                seen_vip += 1
                self.assertIn(line.split()[1], COMMANDS, 'documented unknown vip command: ' + line)
            m = re.search(r'python\s+(scripts/\S+\.py)', line)
            if m:
                self.assertTrue((ROOT / m.group(1)).exists(), 'missing script ' + m.group(1))
            for ref in re.findall(r'(examples/\S+\.(?:json|csv))', line):
                self.assertTrue((ROOT / ref).exists(), 'missing example ' + ref)
        self.assertGreater(seen_vip, 3)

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
        self.assertEqual(json.loads((ROOT / 'examples/v3_case.json').read_text(encoding='utf-8')),
                         json.loads((ROOT / 'src' / 'vip' / 'data' / 'v3_case.json').read_text(encoding='utf-8')))
        mcp = json.loads((ROOT / 'examples/mcp_config.template.json').read_text(encoding='utf-8'))
        self.assertIn('value-investing-pro', mcp['mcpServers'])
        self.assertNotIn('/absolute/path', json.dumps(mcp['mcpServers']['value-investing-pro']['command']))

    def test_package_has_no_sys_path_mutation(self):
        offenders = []
        for f in sorted((ROOT / 'src' / 'vip').rglob('*.py')):
            if 'sys.path' in f.read_text(encoding='utf-8'):
                offenders.append(str(f.relative_to(ROOT)))
        self.assertEqual(offenders, [])

    def test_documented_workflow_smoke(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / 'smoke.sqlite')
            env = subprocess_env()
            demo = subprocess.run([sys.executable, str(ROOT / 'scripts/demo_v3.py')], cwd=str(ROOT), text=True, capture_output=True, env=env)
            self.assertEqual(demo.returncode, 0, demo.stderr)
            out = json.loads(demo.stdout)
            self.assertEqual(out['dataset'], 'SYNTHETIC ONLY')
            self.assertEqual(out['decision']['action'], 'DEFER')
            run = subprocess.run([sys.executable, str(ROOT / 'scripts/run.py'), str(ROOT / 'examples/v3_case.json'), '--db', db], cwd=str(ROOT), text=True, capture_output=True, env=env)
            self.assertEqual(run.returncode, 0, run.stderr)
            result = json.loads(run.stdout)
            self.assertEqual(result['version'], '3.0.0')
            self.assertEqual(result['decision']['action'], 'DEFER')
            self.assertTrue(all(v['status'] == 'PASS' for v in result['independent_audit'].values()))
            tools = subprocess.run([sys.executable, str(ROOT / 'scripts/vip.py'), '--db', db, 'tools'], cwd=str(ROOT), text=True, capture_output=True, env=env)
            self.assertEqual(tools.returncode, 0, tools.stderr)
            self.assertEqual(len(json.loads(tools.stdout)), len(TOOLS))


if __name__ == '__main__':
    unittest.main()
