"""Browser display invariants, runnable in Node or macOS JavaScriptCore.

No network or page automation. DOM doubles check how quotes, taxonomy, provider
valuation and article evidence are selected; visual browser QA remains separate.
"""
from pathlib import Path
import json
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


class FrontendContracts(unittest.TestCase):
    def test_display_invariants(self):
        app = '\n;\n'.join((ROOT / 'web' / name).read_text() for name in ('industry.js','section-pages.js','overview-panels.js','app.js'))
        harness = (ROOT / 'tests/frontend_logic.js').read_text()
        expression = f'runFrontendChecks({json.dumps(app, ensure_ascii=False)})'
        node = shutil.which('node')
        jsc = shutil.which('osascript')
        if node:
            command = [node]
            script = harness + '\nconsole.log(JSON.stringify(' + expression + '));\n'
        elif jsc:
            command = [jsc, '-l', 'JavaScript']
            script = harness + '\nJSON.stringify(' + expression + ');\n'
        else:
            self.skipTest('Node or macOS JavaScriptCore is required for frontend contract checks')
        result = subprocess.run(command, input=script, text=True, capture_output=True, timeout=45)
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout.strip())
        self.assertGreaterEqual(payload['passed'], 40)
        self.assertEqual(payload['failures'], [], json.dumps(payload['failures'], ensure_ascii=False))

    @unittest.skipUnless(shutil.which('node'), 'Node required for trading session checks')
    def test_industry_movement(self):
        subprocess.run([shutil.which('node'), 'tests/frontend_industry_moves.js'], cwd=ROOT, check=True, timeout=15)

    @unittest.skipUnless(shutil.which('node'), 'Node required for day and timestamp checks')
    def test_market_glance_and_disclosure_routes(self):
        for script in ('frontend_market_pulse.js', 'frontend_cycles.js', 'frontend_market_glance.js', 'frontend_market_evidence.js',
                       'frontend_order_flows.js','frontend_index_orders.js','frontend_valuation_history.js','frontend_assistant_views.js',
                       'frontend_assistant_motion.js','frontend_button_motion.js','frontend_announcement_mount.js','frontend_parallel_dates.js','frontend_step_timing.js'):
            with self.subTest(script=script):
                subprocess.run([shutil.which('node'), 'tests/'+script], cwd=ROOT, check=True, timeout=15)

    @unittest.skipUnless(shutil.which('node'), 'Node required for fund page checks')
    def test_fund_search_and_directory_delivery(self):
        for script in ('frontend_market_directory.js', 'frontend_fund_search.js', 'frontend_fund_cards.js',
                       'frontend_otc_directory.js', 'frontend_listed_preload.js'):
            with self.subTest(script=script):
                subprocess.run([shutil.which('node'), 'tests/'+script], cwd=ROOT, check=True, timeout=40)

    @unittest.skipUnless(shutil.which('node'), 'Node required for pointer timing checks')
    def test_list_scroll_dwell_and_input_changes(self):
        subprocess.run([shutil.which('node'), 'tests/frontend_list_scroll.js'], cwd=ROOT, check=True, timeout=15)

    @unittest.skipUnless(shutil.which('node'), 'Node required for liquidity rendering checks')
    def test_liquidity_labels_survive_list_rebuilds(self):
        subprocess.run([shutil.which('node'), 'tests/frontend_liquidity_refresh.js'], cwd=ROOT, check=True, timeout=15)

    @unittest.skipUnless(shutil.which('node'), 'Node required for asynchronous polling checks')
    def test_refresh_recovery(self):
        script = (ROOT / 'tests/frontend_logic.js').read_text() + """
const fs = require('node:fs');
runRefreshChecks(['section-pages.js','overview-panels.js','app.js'].map(name=>fs.readFileSync('web/'+name,'utf8')).join('\\n;\\n'))
    .catch(error => {console.error(error);process.exitCode=1;});
"""
        result = subprocess.run([shutil.which('node')], cwd=ROOT, input=script, text=True,
                                capture_output=True, timeout=45)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
