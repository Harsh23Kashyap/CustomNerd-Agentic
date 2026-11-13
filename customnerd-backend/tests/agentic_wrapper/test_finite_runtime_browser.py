"""Optional Chromium check of the normal question UI with fixture providers."""
import json
import math
import tempfile
import os
import re
import shutil
from pathlib import Path

import pytest
from tests.agentic_wrapper.test_e2e_sse import app_server, env

playwright = pytest.importorskip('playwright.sync_api')


@pytest.mark.parametrize('duration', [float('inf'), float('-inf'), float('nan'),
                                      'bad', None, [], {}, 10 ** 1000, -1, '2.5'])
def test_question_ui_completes_with_supplied_stage_duration(env, monkeypatch, duration):
    from starlette.staticfiles import StaticFiles
    from benchmarking import telemetry

    chrome = os.environ.get('CHROME_PATH') or shutil.which('google-chrome') or shutil.which('chromium')
    if not chrome:
        pytest.skip('Set CHROME_PATH to a Chromium executable')
    frontend = Path(__file__).resolve().parents[3] / 'customnerd-website'
    if not any(getattr(route, 'path', '') == '/browser-ui' for route in env['main'].app.routes):
        env['main'].app.mount('/browser-ui', StaticFiles(directory=frontend, html=True))
    monkeypatch.setenv('AGENT_MODE', 'rule')
    monkeypatch.setattr(env['main'], 'determine_question_validity', lambda question: 'True')
    original = telemetry.add_stage_runtime

    def add_runtime(stage, runtime_seconds, *, request_id=None):
        original(stage, duration, request_id=request_id)
        original(stage, runtime_seconds, request_id=request_id)

    monkeypatch.setattr(telemetry, 'add_stage_runtime', add_runtime)
    with playwright.sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=chrome, args=['--no-sandbox'])
        page = browser.new_page(viewport={'width':1440,'height':1000}, reduced_motion='reduce')
        base = env['base']
        page.route('**/*', lambda route: route.continue_() if route.request.url.startswith(base) else route.abort())
        config = (frontend / 'user_env.js').read_text()
        config = re.sub(r'"API_URL":\s*"[^"]*"', '"API_URL": ' + json.dumps(base), config)
        page.route('**/user_env.js', lambda route: route.fulfill(content_type='application/javascript', body=config))
        # Enable the backend's diagnostic payload without editing production UI files.
        def benchmark_request(route):
            request = route.request
            boundary = re.search('boundary=(.*)', request.headers['content-type']).group(1)
            body = request.post_data_buffer
            marker = ('--' + boundary + '--').encode()
            part = ('--' + boundary + '\r\nContent-Disposition: form-data; name="benchmark_mode"\r\n\r\ntrue\r\n').encode()
            route.continue_(post_data=body.replace(marker, part + marker))
        page.route('**/process_detailed_combined_query', benchmark_request)
        page.on('console', lambda message: print('BROWSER', message.type, message.text))
        page.on('pageerror', lambda error: print('PAGEERROR', error))
        page.on('requestfailed', lambda request: print('FAILEDREQ', request.url, request.failure))
        page.goto(base + '/browser-ui/index.html')
        page.locator('#question').fill('Does folic acid improve memory? zq77')
        page.locator('#submit').click()
        page.locator('#confirm-submit').click()
        try:
            page.wait_for_function('localStorage.getItem("generatedAnswer") !== null', timeout=5000)
        except Exception:
            with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as evidence:
                page.screenshot(path=evidence.name)
                print('Failure screenshot:', evidence.name)
            print(page.locator('body').inner_text())
            raise
        final = json.loads(page.evaluate('localStorage.getItem("generatedAnswer")'))
        json.dumps(final, allow_nan=False)
        assert all(math.isfinite(stage['runtime_seconds']) for stage in final['lifecycle'].values())
        assert final['llm_calls_count'] > 0
        assert final['total_tokens'] > 0
        page.wait_for_function('document.querySelector("#output").innerText.includes("zq77")', timeout=5000)
        assert 'zq77' in page.locator('#output').inner_text()
        if os.environ.get('CUSTOM_BROWSER_SCREENSHOT'):
            page.screenshot(path=os.environ['CUSTOM_BROWSER_SCREENSHOT'], full_page=True)
        browser.close()
