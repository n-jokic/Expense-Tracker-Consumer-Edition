// Spawns tools/e2e_server.py with the repo's venv interpreter for Playwright.
// A tiny Node launcher keeps the webServer command shell- and platform-neutral
// (no inline env vars or ../python paths through cmd.exe); Playwright polls
// webServer.url (/health) for readiness and tears this process down at the end.
import { spawn } from 'node:child_process';
import path from 'node:path';
import process from 'node:process';
import { fileURLToPath } from 'node:url';

const e2eDir = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(e2eDir, '..', '..');
const python = process.env.E2E_PYTHON
  || path.join(projectRoot, '.venv', process.platform === 'win32' ? 'Scripts' : 'bin',
    process.platform === 'win32' ? 'python.exe' : 'python');
const port = process.env.E2E_PORT || '8931';

const child = spawn(python, [path.join(projectRoot, 'tools', 'e2e_server.py'), '--port', port], {
  cwd: projectRoot,
  stdio: 'inherit',
});

child.on('error', (error) => {
  console.error(`e2e web-server: could not start ${python}: ${error.message}`);
  process.exit(1);
});

for (const signal of ['SIGINT', 'SIGTERM']) {
  process.on(signal, () => { child.kill(signal); });
}

child.on('exit', (code, signal) => {
  if (signal) { process.kill(process.pid, signal); } else { process.exit(code ?? 1); }
});
