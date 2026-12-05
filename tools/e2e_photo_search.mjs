/* 验证「按文件名筛选照片」在真实页面上的表现。
 *
 * 单元测试用的是 DOM 桩件，真机上的行为还得实测一遍 ——
 *  Especially 输入框的实时筛选、计数文案、展开命中的文件夹。
 *
 * 用 headless Chrome + CDP 直连：Node 自带的 WebSocket 就能连，不用装 puppeteer。
 */

const BASE = process.argv[2];
const CDP = process.argv[3] || 'http://127.0.0.1:9336';

function connect(url) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(url);
    ws.addEventListener('open', () => resolve(ws));
    ws.addEventListener('error', () => reject(new Error('ws 连接失败')));
  });
}

let seq = 0;
const pending = new Map();

const version = await fetch(CDP + '/json/version').then((r) => r.json());
const ws = await connect(version.webSocketDebuggerUrl);
ws.addEventListener('message', (ev) => {
  const msg = JSON.parse(ev.data);
  if (msg.id && pending.has(msg.id)) {
    const p = pending.get(msg.id);
    pending.delete(msg.id);
    if (msg.error) p.reject(new Error(JSON.stringify(msg.error)));
    else p.resolve(msg.result);
  }
});

function send(method, params, sessionId) {
  seq += 1;
  const id = seq;
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject });
    const payload = { id, method, params: params || {} };
    if (sessionId) payload.sessionId = sessionId;
    ws.send(JSON.stringify(payload));
  });
}

const results = [];
function check(name, ok, detail) {
  results.push({ name, ok, detail });
  console.log((ok ? '  OK   ' : '  FAIL ') + name + (detail ? '  ' + detail : ''));
}

const target = await send('Target.createTarget', { url: 'about:blank' });
const attached = await send('Target.attachToTarget', { targetId: target.targetId, flatten: true });
const session = attached.sessionId;

await send('Page.enable', {}, session);
await send('Runtime.enable', {}, session);
await send('Page.navigate', { url: BASE + '/' }, session);
await new Promise((r) => setTimeout(r, 4000));

async function evaluate(expression) {
  const out = await send('Runtime.evaluate', {
    expression, returnByValue: true, awaitPromise: true
  }, session);
  if (out.exceptionDetails) {
    throw new Error(JSON.stringify(out.exceptionDetails).slice(0, 400));
  }
  return out.result.value;
}

/* 1) 搜索框在页面上 */
const box = await evaluate(`(() => {
  const input = document.getElementById('photo-search');
  const clear = document.getElementById('photo-search-clear');
  if (!input) return null;
  const r = input.getBoundingClientRect();
  return {
    exists: true,
    type: input.type,
    placeholder: input.placeholder,
    visible: r.width > 0 && r.height > 0,
    clearExists: !!clear,
    clearHidden: clear ? clear.hidden : null
  };
})()`);
check('搜索框存在', !!box);
if (box) {
  check('搜索框是可见的', box.visible);
  check('搜索框是 type=search', box.type === 'search', 'type=' + box.type);
  check('搜索框有提示文字', (box.placeholder || '').length > 0,
    JSON.stringify(box.placeholder));
  check('清空按钮存在', box.clearExists);
  check('没有筛选词时清空按钮是隐藏的', box.clearHidden === true);
}

/* 2) 底数：先看看一共有多少照片、叫什么名字 */
const baseline = await evaluate(`(() => {
  const photos = window.__photonmap ? window.__photonmap.photos : [];
  return {
    total: photos.length,
    names: photos.slice(0, 6).map((p) => p.name),
    count: (document.getElementById('count') || {}).textContent || ''
  };
})()`);
check('页面拿到了照片', baseline && baseline.total > 0,
  baseline ? baseline.total + ' 张' : 'null');

if (!baseline || !baseline.total) {
  console.log('\n没有照片，后续检查跳过');
  await send('Target.closeTarget', { targetId: target.targetId });
  ws.close();
  process.exitCode = 1;
  process.exit(0);
}

/* 3) 输入筛选词 → 列表只剩命中的 */
const firstName = baseline.names[0];
const stem = firstName.replace(/\.[^.]+$/, '');
const keyword = stem.slice(0, Math.max(1, Math.min(4, stem.length)));

const filtered = await evaluate(`(() => {
  const input = document.getElementById('photo-search');
  input.value = ${JSON.stringify(keyword)};
  input.dispatchEvent(new Event('input', { bubbles: true }));
  return new Promise((resolve) => setTimeout(() => {
    const group = document.querySelector('#list .photo-groups');
    const folders = group && group.open
      ? Array.from(group.children[1].children)
      : [];
    const names = [];
    folders.forEach((d) => {
      Array.from(d.children[1].children).forEach((row) => {
        const nm = row.querySelector('.nm');
        if (nm) names.push(nm.textContent.trim());
      });
    });
    resolve({
      count: (document.getElementById('count') || {}).textContent || '',
      locatedCount: (document.getElementById('located-count') || {}).textContent || '',
      groupOpen: group ? group.open : null,
      folderCount: folders.length,
      names: names,
      clearHidden: document.getElementById('photo-search-clear').hidden
    });
  }, 500));
})()`);

check('筛选后一级折叠块自动展开（不然看不到结果）',
  filtered.groupOpen === true, 'open=' + filtered.groupOpen);
check('筛选后计数文案变成「筛选出…」',
  filtered.count.includes('筛选出'), JSON.stringify(filtered.count));
check('筛选后计数显示命中数与总数',
  /\d+\s*\/\s*\d+/.test(filtered.count), JSON.stringify(filtered.count));
check('筛选后有清空按钮可用',
  filtered.clearHidden === false);
check('筛选后列表里的照片都命中关键词',
  filtered.names.length > 0
    && filtered.names.every((n) => n.toLowerCase().includes(keyword.toLowerCase())),
  'keyword=' + keyword + ' names=' + JSON.stringify(filtered.names.slice(0, 5)));

/* 3b) 用真实的文件夹名（地名）筛 —— 用户想的是「去年在青岛那批」 */
const byFolder = await evaluate(`(() => {
  const photos = window.__photonmap ? window.__photonmap.photos : [];
  const folders = Array.from(new Set(photos.map((p) => p.folder || '')));
  const target = folders.find((f) => f.indexOf('青岛') >= 0) || folders[0];
  if (!target) return { error: '没有文件夹' };
  const input = document.getElementById('photo-search');
  input.value = target;
  input.dispatchEvent(new Event('input', { bubbles: true }));
  return new Promise((resolve) => setTimeout(() => {
    const group = document.querySelector('#list .photo-groups');
    const folders2 = group && group.open ? Array.from(group.children[1].children) : [];
    const labels = folders2.map((d) => d.children[0].textContent.trim());
    resolve({
      target: target,
      labels: labels,
      count: (document.getElementById('count') || {}).textContent || ''
    });
  }, 500));
})()`);
check('按文件夹名（地名）能筛出对应的组',
  byFolder && byFolder.labels.length > 0
    && byFolder.labels.some((l) => l.indexOf(byFolder.target) >= 0),
  byFolder ? 'target=' + byFolder.target + ' labels=' + JSON.stringify(byFolder.labels) : 'null');

/* 4) 点清空按钮 → 恢复 */
const cleared = await evaluate(`(() => {
  document.getElementById('photo-search-clear').click();
  return new Promise((resolve) => setTimeout(() => {
    resolve({
      value: document.getElementById('photo-search').value,
      count: (document.getElementById('count') || {}).textContent || '',
      clearHidden: document.getElementById('photo-search-clear').hidden
    });
  }, 400));
})()`);
check('点清空后输入框空了', cleared.value === '', JSON.stringify(cleared.value));
check('点清空后计数回到原来的文案',
  cleared.count.includes('已定位'), JSON.stringify(cleared.count));
check('点清空后清空按钮又隐藏了', cleared.clearHidden === true);

/* 5) 搜一个不存在的词 → 什么都不该显示 */
const none = await evaluate(`(() => {
  const input = document.getElementById('photo-search');
  input.value = 'zzz-绝对不存在的名字-9999';
  input.dispatchEvent(new Event('input', { bubbles: true }));
  return new Promise((resolve) => setTimeout(() => {
    const group = document.querySelector('#list .photo-groups');
    const folders = group && group.open ? Array.from(group.children[1].children) : [];
    let rows = 0;
    folders.forEach((d) => { rows += d.children[1].childElementCount; });
    resolve({
      rows: rows,
      count: (document.getElementById('count') || {}).textContent || '',
      locatedHeadHidden: document.getElementById('located-head').hidden
    });
  }, 500));
})()`);
check('搜不到时不显示任何照片行', none.rows === 0, 'rows=' + none.rows);
check('搜不到时计数显示 0 命中',
  /筛选出\s*0/.test(none.count), JSON.stringify(none.count));
check('搜不到时「照片」这一栏隐藏起来',
  none.locatedHeadHidden === true);

/* 收尾 */
await send('Target.closeTarget', { targetId: target.targetId });
ws.close();

const failed = results.filter((r) => !r.ok);
console.log('\n' + (failed.length ? failed.length + ' 项未通过' : '全部通过')
  + '（共 ' + results.length + ' 项）');
process.exitCode = failed.length ? 1 : 0;
