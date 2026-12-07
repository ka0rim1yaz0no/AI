import { existsSync } from 'node:fs'
import { spawn } from 'node:child_process'
import { homedir } from 'node:os'
import { join } from 'node:path'

const isWindows = process.platform === 'win32'
const bundled = join(homedir(), '.cache', 'codex-runtimes', 'codex-primary-runtime', 'dependencies', 'python', 'python.exe')
const python = process.env.AISSISTLY_PYTHON || (isWindows && existsSync(bundled) ? bundled : isWindows ? 'py' : 'python3')
if (!existsSync('dist/index.html')) {
  console.error('Build the app first with npm run build.')
  process.exit(1)
}
const args = [...(python === 'py' ? ['-3'] : []), 'server/app.py', ...process.argv.slice(2)]
const child = spawn(python, args, { stdio: 'inherit' })
child.on('error', e => { console.error(e.message); process.exitCode = 1 })
child.on('exit', code => { process.exitCode = code ?? 0 })
for (const signal of ['SIGINT', 'SIGTERM']) process.on(signal, () => child.kill(signal))
