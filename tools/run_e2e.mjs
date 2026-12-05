/* 端到端测试 runner：起服务 + 逐个跑 tools/e2e_*.mjs，汇总退出码。
 *
 * 为什么每个脚本要开一个全新的 headless Chrome：
 *   这些脚本共享 origin（同一个服务地址），浏览器 localStorage 也就共享。
 *   实测把 9 个脚本连着在同一个 Chrome 里跑，e2e_sidebar_groups 会因为
 *   前面的脚本把「文件夹折叠块」展开写进 localStorage 而失败（断言默认收起）。
 *   每个脚本一个临时 profile，隔离最彻底，脚本本身不用改。
 *
 * 用法：
 *   node tools/run_e2e.mjs [--chrome <路径>]
 *   --chrome 省略时按 CHROME_PATH 环境变量、常见安装位置依次探测。
 * CI 里 ubuntu-latest 预装 google-chrome，直接探测得到。
 */
import { spawn, execFileSync } from 'node:child_process';
import { mkdtempSync, readdirSync, rmSync, existsSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = dirname(dirname(fileURLToPath(import.meta.url)));
const TOOLS = join(ROOT, 'tools');

function arg(name, fallback) {
  const i = process.argv.indexOf(name);
  return i >= 0 && process.argv[i + 1] ? process.argv[i + 1] : fallback;
}

function findPython() {
  const given = arg('--python', process.env.PYTHON || '');
  if (given) return given;
  // Windows 本地开发用项目虚拟环境；CI/其它平台用系统 python（setup-python 已装好）
  const venv = join(ROOT, '.venv', 'Scripts', 'python.exe');
  if (process.platform === 'win32' && existsSync(venv)) return venv;
  for (const name of ['python3', 'python']) {
    try {
      execFileSync(name, ['--version'], { stdio: 'ignore' });
      return name;
    } catch { /* 试下一个 */ }
  }
  return 'python';
}

const PY = findPython();

function findChrome() {
  const given = arg('--chrome', process.env.CHROME_PATH || '');
  const candidates = given ? [given] : [
    '/usr/bin/google-chrome',
    '/usr/bin/google-chrome-stable',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
    'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
    'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
  ];
  for (const c of candidates) {
    if (c && existsSync(c)) return c;
  }
  // 最后试 PATH
  try {
    const which = process.platform === 'win32' ? 'where' : 'which';
    const name = process.platform === 'win32' ? 'chrome.exe' : 'google-chrome';
    return execFileSync(which, [name], { encoding: 'utf8' }).split(/\r?\n/)[0].trim();
  } catch {
    return '';
  }
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function waitFor(url, timeoutMs, label) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(url);
      if (res.ok) return;
    } catch {
      /* 还没起来，继续等 */
    }
    await sleep(200);
  }
  throw new Error(label + ' 在 ' + timeoutMs + 'ms 内没就绪：' + url);
}

function stop(child) {
  if (!child || child.exitCode !== null) return;
  try {
    child.kill('SIGTERM');
  } catch {
    /* 已经退出了 */
  }
}

const chrome = findChrome();
if (!chrome) {
  console.error('找不到 Chrome/Chromium，请用 --chrome 或 CHROME_PATH 指定');
  process.exit(2);
}

const port = Number(arg('--port', '8799'));
const cdpBase = Number(arg('--cdp-base', '9340'));
const base = `http://127.0.0.1:${port}/`;
const workdirs = [];
let server;
try {
  // 1) 起固定端口服务
  server = spawn(PY, [join(TOOLS, 'serve_fixed.py'), String(port)], {
    cwd: ROOT,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  server.stdout.on('data', (d) => process.stdout.write('[serve] ' + d));
  server.stderr.on('data', (d) => process.stderr.write('[serve] ' + d));
  await waitFor(base, 20000, '测试服务');

  // 2) 找脚本
  const scripts = readdirSync(TOOLS)
    .filter((f) => /^e2e_.*\.mjs$/.test(f))
    .sort();
  if (!scripts.length) throw new Error('没有找到 e2e_*.mjs');

  const failed = [];
  let index = 0;
  for (const script of scripts) {
    const profile = mkdtempSync(join(tmpdir(), 'pm_e2e_'));
    workdirs.push(profile);
    // 端口逐脚本递增，避免 TIME_WAIT 撞车
    // 注意 CDP 地址不带尾斜杠：脚本内部是 `CDP + '/json/version'`，
    // 带尾斜杠会拼成 `//json/version`，fetch 拿到空响应 → JSON.parse 报错。
    const cdp = `http://127.0.0.1:${cdpBase + index}`;
    index += 1;
    console.log('\n=== ' + script + ' ===');

    let browser;
    try {
      const chromeArgs = [
        '--headless=new',
        '--disable-gpu',
        '--no-first-run',
        '--no-default-browser-check',
        '--remote-debugging-port=' + (cdpBase + index - 1),
        '--user-data-dir=' + profile,
        'about:blank',
      ];
      // CI/容器里以受限用户跑 Chrome 时常要关沙箱；Windows 本地不需要
      if (process.platform !== 'win32') chromeArgs.unshift('--no-sandbox');
      browser = spawn(chrome, chromeArgs, { stdio: 'ignore' });
      await waitFor(cdp + '/json/version', 20000, 'Chrome CDP');

      const code = await new Promise((resolve) => {
        const p = spawn(process.execPath, [join(TOOLS, script), base, cdp], {
          cwd: ROOT,
          stdio: 'inherit',
        });
        p.on('exit', (c) => resolve(c ?? 1));
        p.on('error', () => resolve(1));
      });
      if (code !== 0) failed.push({ script, code });
    } catch (err) {
      console.error('  runner 错误：' + err.message);
      failed.push({ script, code: -1 });
    } finally {
      stop(browser);
      // 给 Chrome 一点时间释放 profile，免得 rm 撞上
      await sleep(300);
      try { rmSync(profile, { recursive: true, force: true }); } catch { /* 忽略 */ }
    }
  }

  console.log('\n========== 端到端汇总 ==========');
  console.log('共 ' + scripts.length + ' 个脚本，失败 ' + failed.length + ' 个');
  failed.forEach((f) => console.log('  FAIL ' + f.script + '（exit=' + f.code + '）'));
  process.exitCode = failed.length ? 1 : 0;
} catch (err) {
  console.error('runner 启动失败：' + err.message);
  process.exitCode = 2;
} finally {
  stop(server);
  workdirs.forEach((d) => {
    try { rmSync(d, { recursive: true, force: true }); } catch { /* 忽略 */ }
  });
}
