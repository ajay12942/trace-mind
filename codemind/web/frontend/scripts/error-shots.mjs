// Phase 3 end-to-end browser test + screenshots of the Error panel (system Chrome by default).
//   TRACE=<traceback file> MESSAGE="<plain error message>" node scripts/error-shots.mjs <project-dir> <out-dir> [prefix]
// Exits non-zero if any check fails.
import fs from 'node:fs';
import path from 'node:path';
import { chromium } from '@playwright/test';

import { startWorkspace, waitForLayout } from './workspace.mjs';

const [project, outDir, prefix = 'error'] = process.argv.slice(2);
if (!project || !outDir || !process.env.TRACE || !process.env.MESSAGE) {
  console.error('usage: TRACE=<file> MESSAGE="<text>" node scripts/error-shots.mjs <project-dir> <out-dir> [prefix]');
  process.exit(2);
}
fs.mkdirSync(outDir, { recursive: true });
const traceText = fs.readFileSync(process.env.TRACE, 'utf-8');

const ws = await startWorkspace(path.resolve(project));
const browser = await chromium.launch({ channel: process.env.PW_CHANNEL ?? 'chrome' });
const errors = [];
const checks = {};
const fail = (msg) => { throw new Error(`CHECK FAILED: ${msg}`); };
try {
  const page = await browser.newPage({ viewport: { width: 1680, height: 980 } });
  page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
  page.on('console', (m) => m.type() === 'error' && errors.push(`console: ${m.text()}`));
  await page.goto(ws.url);
  await waitForLayout(page);
  const shot = (name) => page.screenshot({ path: path.join(outDir, `${prefix}-${name}.png`) });
  const panel = page.getByTestId('error-panel');
  const settle = async () => { await waitForLayout(page); };
  const fit = async () => { await page.locator('.react-flow__controls-fitview').click(); await page.waitForTimeout(500); };

  // 1. paste a traceback -> frames with certainty badges, mapped nodes and the call path on the map
  await page.getByTestId('tab-error').click();
  await page.getByTestId('error-input').fill(traceText);
  await page.getByTestId('map-error').click();
  await panel.locator('[data-testid="mapping"][data-mode="traceback"]').waitFor();
  await panel.getByTestId('slice').waitFor();
  await settle();
  const frameStatus = await panel.locator('[data-testid="frames"] li').evaluateAll((ls) => ls.map((l) => l.dataset.status));
  const frameCert = await panel.locator('[data-testid="frames"] li .cm-cert').evaluateAll((b) => b.map((x) => x.textContent));
  checks.frames = frameStatus;
  checks.frameBadges = frameCert;
  if (!frameStatus.includes('mapped')) fail('no mapped frames');
  if (!frameCert.some((t) => t.startsWith('direct'))) fail('no direct badge in the frame list');
  if (frameStatus.includes('external') && !frameCert.some((t) => t.startsWith('external'))) fail('external frames not labelled');
  checks.mapDirectNodes = await page.locator('.react-flow__node.ctx-direct').count();
  checks.mapDirectBadges = await page.locator('.react-flow__node [data-certainty="direct"]').count();
  checks.callPathEdges = await page.locator('.react-flow__edge.is-callpath').count();
  checks.callPathSteps = await panel.locator('[data-testid="call-path"] li:not(.cm-err-gap)').count();
  if (checks.mapDirectNodes < 1 || checks.mapDirectBadges < 1) fail('mapped nodes not highlighted on the map');
  if (checks.callPathSteps > 0 && checks.callPathEdges < 1) fail('call path not highlighted on the map');
  checks.sliceNodesBeforeToggle = await page.locator('.react-flow__node.ctx-slice').count();
  if (checks.sliceNodesBeforeToggle !== 0) fail('slice overlay visible before it was switched on');
  await shot('direct');

  // 2. toggle the slice overlay on: a separate layer; off again leaves the mapping in place
  await page.getByTestId('slice-toggle').check();
  await settle();
  checks.sliceNodes = await page.locator('.react-flow__node.ctx-slice').count();
  checks.sliceItems = await panel.locator('[data-testid="slice-items"] li').count();
  if (checks.sliceNodes < 1) fail('slice overlay shows nothing on the map');
  await fit();
  await shot('slice-overlay');
  await page.getByTestId('slice-toggle').uncheck();
  await settle();
  checks.sliceNodesAfterOff = await page.locator('.react-flow__node.ctx-slice').count();
  checks.directNodesAfterOff = await page.locator('.react-flow__node.ctx-direct').count();
  if (checks.sliceNodesAfterOff !== 0 || checks.directNodesAfterOff < 1) fail('slice and mapping layers are not independent');
  await page.getByTestId('slice-toggle').check();
  await settle();

  // 3. click a slice item -> its source opens in the side panel
  const item = panel.locator('[data-testid="slice-items"] li.kind-error_location').first();
  const expectLine = Number((await item.locator('.cm-err-loc').textContent()).split(':').pop().split('–')[0]) + 3; // excerpt start + 3 = error line
  await item.locator('button').click();
  const details = page.getByTestId('node-details');
  await details.waitFor();
  await page.locator('[data-testid="source-view"][data-state="ready"]').waitFor();
  checks.clickedNode = await details.getAttribute('data-node-id');
  checks.markedLine = await page.locator('[data-testid="side-panel"] .cm-row.is-marked').evaluateAll((r) => r.map((x) => Number(x.dataset.line)));
  if (!checks.clickedNode) fail('clicking a slice item did not open its source');
  if (!checks.markedLine.includes(expectLine)) fail(`source did not mark the error line ${expectLine}: ${checks.markedLine}`);
  await page.waitForTimeout(400);
  await shot('slice-click');

  // 4. plain message -> candidates, styled as candidates, never direct
  await page.getByTestId('error-input').fill(process.env.MESSAGE);
  await page.getByTestId('map-error').click();
  await panel.locator('[data-testid="mapping"][data-mode="message"]').waitFor();
  await settle();
  const certs = await panel.locator('[data-testid="matches"] li').evaluateAll((ls) => ls.map((l) => l.dataset.certainty));
  checks.candidateMatches = certs.length;
  if (!certs.length || certs.some((c) => c !== 'candidate')) fail(`message results not all candidates: ${certs}`);
  checks.mapCandidateNodes = await page.locator('.react-flow__node.ctx-candidate').count();
  checks.mapDirectAfterMessage = await page.locator('.react-flow__node.ctx-direct').count();
  if (checks.mapCandidateNodes < 1 || checks.mapDirectAfterMessage !== 0) fail('candidates not styled as candidates on the map');
  await fit();
  await shot('candidate');

  if (errors.length) fail(`browser errors: ${errors.join(' | ')}`);
  console.log(JSON.stringify({ ok: true, checks }, null, 2));
} catch (e) {
  console.log(JSON.stringify({ ok: false, error: String(e.message ?? e), checks, errors }, null, 2));
  process.exitCode = 1;
} finally {
  await browser.close();
  await ws.stop();
}
