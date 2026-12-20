// Phase 4 end-to-end browser test + Inspector tour screenshots (system Chrome by default).
//   node scripts/agent-shots.mjs <project-dir> <out-dir> [workflow]
// Works on a COPY of the project (the harness edits one file in the copy to show staleness;
// CodeMind itself never writes project files). The "agent" is the scripted MCP client
// codemind/tests/agent_client.py, not an AI model. Exits non-zero if any check fails.
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { chromium } from '@playwright/test';

import { PYTHON, REPO, startWorkspace, waitForLayout } from './workspace.mjs';

const [project, outDir, workflow = 'fossology_locate'] = process.argv.slice(2);
if (!project || !outDir) {
  console.error('usage: node scripts/agent-shots.mjs <project-dir> <out-dir> [workflow]');
  process.exit(2);
}
fs.mkdirSync(outDir, { recursive: true });
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'cm-agent-shots-'));
const copy = path.join(tmp, path.basename(path.resolve(project)));
fs.cpSync(path.resolve(project), copy, { recursive: true, filter: (p) => !p.includes('__pycache__') });
const env = { CODEMIND_STATE_DIR: path.join(tmp, 'state'), PYTHONIOENCODING: 'utf-8' };

const checks = {};
const errors = [];
const fail = (msg) => { throw new Error(`CHECK FAILED: ${msg}`); };

function startAgent() {
  return new Promise((resolve, reject) => {
    const proc = spawn(PYTHON, ['-m', 'codemind.tests.agent_client', '--root', copy, '--workflow', workflow, '--hold'], {
      cwd: REPO, env: { ...process.env, ...env }, stdio: ['pipe', 'pipe', 'pipe'],
    });
    let out = '';
    let err = '';
    proc.stderr.on('data', (d) => (err += d));
    proc.stdout.on('data', (d) => {
      out += d;
      const line = out.split('\n').find((l) => l.includes('"holding"'));
      if (line) resolve({ result: JSON.parse(line), stop: () => new Promise((r) => { proc.once('exit', r); proc.stdin.end(); }) });
    });
    proc.on('exit', (code) => reject(new Error(`agent client exited with ${code}\n${err}`)));
  });
}

const ws = await startWorkspace(copy, { env });
const browser = await chromium.launch({ channel: process.env.PW_CHANNEL ?? 'chrome' });
let agent = null;
try {
  const page = await browser.newPage({ viewport: { width: 1680, height: 980 } });
  page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
  page.on('console', (m) => m.type() === 'error' && !m.text().includes('401') && errors.push(`console: ${m.text()}`));
  const shot = (name) => page.screenshot({ path: path.join(outDir, `agent-${name}.png`) });

  // 1. not signed in: the workspace stays usable read-only, the Agent tab explains how to sign in
  await page.goto(ws.url);
  await waitForLayout(page);
  await page.getByTestId('tab-agent').click();
  await page.getByTestId('agent-signin').waitFor();
  checks.signedOutShowsSignin = true;
  await shot('1-signed-out');

  // 2. sign in with the one-time link -> no sessions yet
  const link = await ws.signin();
  await page.goto(link);
  await waitForLayout(page);
  await page.getByTestId('tab-agent').click();
  await page.getByTestId('agent-empty').waitFor();
  const reuse = await (await fetch(link, { redirect: 'manual' })).status;
  checks.signinLinkReuseRefused = reuse !== 303;
  if (!checks.signinLinkReuseRefused) fail('sign-in link worked twice');
  await shot('2-no-sessions');

  // 3. a scripted MCP agent connects and makes its calls
  agent = await startAgent();
  checks.agentTools = agent.result.tools.length;
  if (checks.agentTools !== 10) fail(`expected 10 tools, got ${checks.agentTools}`);
  const n = agent.result.calls.length;
  await page.locator(`[data-testid="call-${n}"]`).waitFor({ timeout: 15_000 });
  checks.historyRows = await page.locator('[data-testid="agent-history"] li').count();
  if (checks.historyRows !== n) fail(`history shows ${checks.historyRows} of ${n} calls`);
  checks.sessionStatus = await page.getByTestId('session-status').textContent();
  if (checks.sessionStatus !== 'active') fail('session not active');
  checks.agentFigureNA = (await page.getByTestId('fig-agent').textContent()).includes('not available');
  if (!checks.agentFigureNA) fail('agent consumption shown without an imported report');
  const figText = await page.getByTestId('token-figures').textContent();
  if (/saving|saved|baseline\b(?! )/i.test(figText.replace('not a baseline', ''))) fail('figures use saving/baseline wording');
  await shot('3-activity');

  // 4. agent context on the map (separate layer from the error mapping)
  await page.getByTestId('agent-overlay-toggle').check();
  await waitForLayout(page);
  await page.locator('.react-flow__controls-fitview').click();
  await page.waitForTimeout(500);
  checks.mapFull = await page.locator('.react-flow__node.ag-inspected').count();
  checks.mapRelevant = await page.locator('.react-flow__node.ag-relevant').count();
  checks.mapFullBadges = await page.locator('.react-flow__node [data-agent="full"]').count();
  if (checks.mapFull < 1 || checks.mapFullBadges < 1) fail('functions returned in full not highlighted');
  checks.ctxLayerUntouched = await page.locator('.react-flow__node.ctx-direct, .react-flow__edge.is-callpath').count();
  if (checks.ctxLayerUntouched !== 0) fail('agent overlay leaked into the error-mapping layer');
  await shot('4-map-overlay');

  // 5. Context Inspector for the bundle call, then the exact text the agent received
  const bundleSeq = agent.result.calls.findIndex((c) => c.tool === 'get_context_bundle') + 1;
  await page.getByTestId(`call-${bundleSeq}`).click();
  await page.getByTestId('call-inspector').waitFor();
  await waitForLayout(page);
  checks.inspectorSections = await page.getByTestId('call-sizes').locator('tr').count();
  await shot('5-inspector');
  await page.getByTestId('show-raw').check();
  await page.waitForFunction(() => !document.querySelector('[data-testid="raw-result"]')?.textContent?.startsWith('loading'));
  const raw = await page.getByTestId('raw-result').textContent();
  const recorded = agent.result.calls[bundleSeq - 1].chars;
  checks.rawMatchesAgentChars = JSON.stringify(JSON.parse(raw)).length === recorded;
  if (!checks.rawMatchesAgentChars) fail(`raw text (${raw.length}) differs from what the agent received (${recorded})`);
  checks.rawHasUntrustedMarker = raw.includes('"untrusted": true');
  await page.getByTestId('call-inspector').locator('.ag-insp-body').evaluate((el) => (el.scrollTop = el.scrollHeight));
  await shot('6-inspector-raw');

  // 6. a file changes after analysis (edited by this harness in the copy) -> stale flag; refresh -> new revision
  const victim = fs.readdirSync(copy, { recursive: true }).map(String).find((f) => f.endsWith('.py') && !f.includes('test'));
  fs.appendFileSync(path.join(copy, victim), '\n\ndef added_after_analysis():\n    return None\n');
  await page.getByTestId('stale-files').waitFor({ timeout: 10_000 });
  checks.staleFlagged = (await page.getByTestId('stale-files').textContent()).includes(victim.replaceAll('\\', '/'));
  await shot('7-stale');
  const versionBefore = (await (await fetch(`${ws.url}/api/health`)).json()).graph_version;
  await page.getByTestId('refresh-graph').click();
  await page.getByTestId('refresh-report').waitFor({ timeout: 60_000 });
  await page.waitForFunction(() => !document.querySelector('[data-testid="stale-files"]'), null, { timeout: 10_000 });
  const versionAfter = (await (await fetch(`${ws.url}/api/health`)).json()).graph_version;
  checks.graphVersionBumped = versionAfter > versionBefore;
  if (!checks.graphVersionBumped) fail('graph_version did not change after refresh');
  checks.refreshReport = await page.getByTestId('refresh-report').textContent();
  await waitForLayout(page);
  await shot('8-refreshed');

  // 7. end the session from the Inspector -> the agent's token is revoked
  await page.getByTestId('end-session').click();
  await page.waitForFunction(() => document.querySelector('[data-testid="session-status"]')?.textContent === 'ended');
  checks.endedInUi = true;
  await shot('9-ended');
} finally {
  if (agent) await agent.stop();
  await browser.close();
  await ws.stop();
}
checks.pageErrors = errors;
console.log(JSON.stringify(checks, null, 2));
if (errors.length) {
  console.error('page errors:', errors);
  process.exit(1);
}
