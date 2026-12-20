// Step-3 screenshots and checks for the Source Explorer (system Chrome by default).
//   SEARCH=<function> [CLICK_LINE=<n>] node scripts/source-shots.mjs <project-dir> <out-dir> [prefix]
import fs from 'node:fs';
import path from 'node:path';
import { chromium } from '@playwright/test';

import { startWorkspace, waitForLayout } from './workspace.mjs';

const [project, outDir, prefix = 'source'] = process.argv.slice(2);
if (!project || !outDir || !process.env.SEARCH) {
  console.error('usage: SEARCH=<function> node scripts/source-shots.mjs <project-dir> <out-dir> [prefix]');
  process.exit(2);
}
fs.mkdirSync(outDir, { recursive: true });

const ws = await startWorkspace(path.resolve(project));
const browser = await chromium.launch({ channel: process.env.PW_CHANNEL ?? 'chrome' });
const errors = [];
const checks = {};
try {
  const page = await browser.newPage({ viewport: { width: 1600, height: 950 } });
  page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
  page.on('console', (m) => m.type() === 'error' && errors.push(`console: ${m.text()}`));
  await page.goto(ws.url);
  await waitForLayout(page);
  const shot = (name) => page.screenshot({ path: path.join(outDir, `${prefix}-${name}.png`) });
  const side = page.getByTestId('side-panel');
  const sourceReady = () => side.locator('[data-testid="source-view"][data-state="ready"]').waitFor();
  const rangeLines = async () => {
    const ls = await side.locator('.cm-row.is-range').evaluateAll((rs) => rs.map((r) => Number(r.dataset.line)));
    return ls.length ? [ls[0], ls[ls.length - 1], ls.length] : null;
  };

  // 1. search a function → its source with the range highlighted
  let t = Date.now();
  await page.getByLabel('Search files and functions').fill(process.env.SEARCH);
  await page.keyboard.press('Enter');
  await sourceReady();
  await side.locator('[data-testid="relations"]').waitFor();
  checks.searchToSourceMs = Date.now() - t;
  await waitForLayout(page);
  await page.waitForTimeout(500);
  checks.selected = await side.getByTestId('node-details').getAttribute('data-node-id');
  checks.rangeLabel = await side.getByTestId('node-range').innerText();
  checks.highlighted = await rangeLines();
  checks.signature = await side.getByTestId('signature').innerText().catch(() => null);
  checks.grammar = await side.getByTestId('source-view').getAttribute('data-grammar');
  await shot('function');

  // 2. click the first caller (or callee) → selection and source move to it, call site marked
  const related = side.locator('.cm-related-item button.cm-link').first();
  if (await related.count()) {
    const label = await related.innerText();
    t = Date.now();
    await related.click();
    await page.waitForFunction((prev) => document.querySelector('[data-testid="node-details"]')?.getAttribute('data-node-id') !== prev, checks.selected);
    await sourceReady();
    checks.relatedClick = { label, ms: Date.now() - t, now: await side.getByTestId('node-details').getAttribute('data-node-id') };
    checks.relatedClick.marked = await side.locator('.cm-row.is-marked').getAttribute('data-line').catch(() => null);
    await waitForLayout(page);
    await page.waitForTimeout(500);
    await shot('caller');
  }

  // 3. click a line → the innermost function containing it is selected
  const line = process.env.CLICK_LINE;
  if (line) {
    const before = await side.getByTestId('node-details').getAttribute('data-node-id');
    await side.locator(`.cm-row[data-line="${line}"]`).click();
    await page.waitForTimeout(400);
    checks.lineClick = { line: Number(line), before, after: await side.getByTestId('node-details').getAttribute('data-node-id'), highlighted: await rangeLines() };
    await waitForLayout(page);
    await page.waitForTimeout(400);
    await shot('line-click');
  }

  // 4. file tree: open a file that is not in the graph, if any
  const plainFile = page.locator('[data-testid="file-tree"] .cm-tree-file:not(.in-graph)').first();
  if (await plainFile.count()) {
    const p = await plainFile.getAttribute('data-path');
    await plainFile.click();
    await side.getByTestId('path-details').waitFor();
    await sourceReady().catch(() => {});
    checks.treePlainFile = { path: p, grammar: await side.getByTestId('source-view').getAttribute('data-grammar') };
    await shot('tree-file');
  }

  // 5. edge → underlying edge → jump to its call site
  await page.locator('[data-testid="map"] .react-flow__pane').click({ position: { x: 20, y: 20 } });
  const edgeLabel = page.locator('.cm-edge-label:visible').first();
  if (await edgeLabel.count()) {
    await edgeLabel.dispatchEvent('click');
    const site = side.locator('.cm-underlying-item .cm-site').first();
    await site.waitFor();
    const siteText = await site.innerText();
    await site.click();
    await sourceReady();
    await page.waitForTimeout(400);
    checks.callSite = { site: siteText, marked: await side.locator('.cm-row.is-marked').getAttribute('data-line').catch(() => null) };
    await shot('call-site');
  }
  await page.getByTestId('file-tree').screenshot({ path: path.join(outDir, `${prefix}-tree.png`) });
  console.log(JSON.stringify({ checks, errors }, null, 2));
} finally {
  await browser.close();
  await ws.stop();
}
if (errors.length) process.exitCode = 1;
