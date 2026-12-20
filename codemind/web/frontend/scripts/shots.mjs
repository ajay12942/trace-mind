// Capture workspace screenshots with the system Edge (no browser download).
//   node scripts/shots.mjs <project-dir> <out-dir> [prefix]
import fs from 'node:fs';
import path from 'node:path';
import { chromium } from '@playwright/test';

import { startWorkspace, waitForLayout } from './workspace.mjs';

const [project, outDir, prefix = 'map'] = process.argv.slice(2);
if (!project || !outDir) {
  console.error('usage: node scripts/shots.mjs <project-dir> <out-dir> [prefix]');
  process.exit(2);
}
fs.mkdirSync(outDir, { recursive: true });

const ws = await startWorkspace(path.resolve(project));
const browser = await chromium.launch({ channel: process.env.PW_CHANNEL ?? 'msedge' });
const errors = [];
try {
  const page = await browser.newPage({ viewport: { width: 1600, height: 950 } });
  page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
  page.on('console', (m) => m.type() === 'error' && errors.push(`console: ${m.text()}`));
  const t0 = Date.now();
  await page.goto(ws.url);
  await waitForLayout(page);
  const firstLayoutMs = Date.now() - t0;
  const shot = (name) => page.screenshot({ path: path.join(outDir, `${prefix}-${name}.png`) });
  await shot('collapsed');

  // record main-thread blocks (>50 ms "long tasks") during the interactions
  await page.evaluate(() => {
    window.__longTasks = [];
    new PerformanceObserver((list) => {
      for (const e of list.getEntries()) window.__longTasks.push(Math.round(e.duration));
    }).observe({ type: 'longtask', buffered: false });
  });

  // expand every file that has functions, one by one, timing each layout
  const timings = [];
  const expandable = '.cm-file .cm-btn:not([disabled])';
  const n = Math.min(await page.locator(expandable).count(), Number(process.env.EXPAND ?? 3));
  for (let i = 0; i < n; i++) {
    const t = Date.now();
    await page.locator(expandable).first().dispatchEvent('click');
    await waitForLayout(page);
    timings.push(Date.now() - t);
  }
  await shot('expanded');

  // optionally search for a symbol and let the map centre on it
  let searchMs = null;
  if (process.env.SEARCH) {
    const t = Date.now();
    await page.getByLabel('Search files and functions').fill(process.env.SEARCH);
    await page.keyboard.press('Enter');
    await waitForLayout(page);
    await page.waitForTimeout(700);
    searchMs = Date.now() - t;
    await shot('search');
  }

  // select a visible aggregated edge label if there is one
  const label = page.locator('.cm-edge-label:visible').first();
  if (await label.count()) {
    await label.dispatchEvent('click');
    await page.waitForTimeout(300);
    await shot('edge-details');
  }
  await page.locator('[data-testid="legend"]').screenshot({ path: path.join(outDir, `${prefix}-legend.png`) });

  const longTasks = await page.evaluate(() => window.__longTasks);
  const stats = await page.locator('[data-testid="statusbar"]').innerText();
  console.log(JSON.stringify({ firstLayoutMs, expandMs: timings, searchMs, longestMainThreadBlockMs: Math.max(0, ...longTasks), longTasks: longTasks.length, stats: stats.replace(/\s+/g, ' '), errors }, null, 2));
} finally {
  await browser.close();
  await ws.stop();
}
if (errors.length) process.exitCode = 1;
