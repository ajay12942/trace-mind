// Shared helper: launch `codemind start --no-open` on a project and return its URL.
import { spawn } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
export const REPO = path.resolve(here, '../../../..');
export const PYTHON =
  process.env.CODEMIND_PYTHON ??
  path.join(REPO, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');

export function startWorkspace(project, { timeoutMs = 120_000, env = undefined } = {}) {
  return new Promise((resolve, reject) => {
    const proc = spawn(PYTHON, ['-m', 'codemind.cli', 'start', project, '--no-open'], {
      cwd: REPO,
      stdio: ['pipe', 'pipe', 'pipe'],
      env: env ? { ...process.env, ...env } : process.env,
    });
    let stderr = '';
    const timer = setTimeout(() => {
      proc.kill();
      reject(new Error(`workspace did not start within ${timeoutMs}ms\n${stderr}`));
    }, timeoutMs);
    proc.stderr.on('data', (d) => (stderr += d));
    let out = '';
    proc.stdout.on('data', (d) => {
      out += d;
      const m = out.match(/Open (http:\/\/localhost:\d+)/);
      if (m) {
        clearTimeout(timer);
        resolve({
          url: m[1].replace('localhost', '127.0.0.1'),
          stderr: () => stderr,
          /** Phase 4: the one-time sign-in link (printed right after the address). */
          signin: async () => {
            for (let i = 0; i < 50; i++) {
              const s = out.match(/Sign in[^:]*: (http:\/\/localhost:\d+\/auth\?code=\S+)/);
              if (s) return s[1].replace('localhost', '127.0.0.1');
              await new Promise((r) => setTimeout(r, 100));
            }
            throw new Error('no sign-in link printed');
          },
          stop: () => new Promise((r) => { proc.once('exit', r); proc.kill(); }),
        });
      }
    });
    proc.on('exit', (code) => {
      clearTimeout(timer);
      reject(new Error(`codemind start exited with ${code}\n${stderr}`));
    });
  });
}

export async function waitForLayout(page, timeout = 60_000) {
  await page.waitForSelector('.cm-app[data-layout="ready"]', { timeout });
  await page.waitForTimeout(600); // let fitView animation settle
}
