/* 验证侧栏这两处改动在真实页面上的表现：
 *   1. 头部「靠边」按钮只留一个箭头；
 *   2. 照片列表收成一个一级折叠块，展开才看到各个文件夹。
 *
 * 用 headless Chrome + CDP 直连：Node 自带的 WebSocket 就能连，
 * 不用装 puppeteer。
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

/* 1) 靠边按钮 */
const dock = await evaluate(`(() => {
  const b = document.getElementById('side-dock');
  if (!b) return null;
  const r = b.getBoundingClientRect();
  return {
    text: b.textContent.trim(),
    title: b.title,
    width: Math.round(r.width),
    height: Math.round(r.height),
    hasArrow: b.textContent.includes('⇤')
  };
})()`);
check('靠边按钮存在', !!dock);
if (dock) {
  check('靠边按钮只剩箭头（没有「靠边」二字）',
    dock.hasArrow && !dock.text.includes('靠边'),
    'text=' + JSON.stringify(dock.text));
  check('靠边按钮保留了 title 说明',
    (dock.title || '').length > 0,
    'title=' + JSON.stringify(dock.title));
  check('靠边按钮是个小方块，不是长条',
    dock.width <= 40 && dock.height <= 32,
    dock.width + 'x' + dock.height);
}

/* 2) 照片列表的一级折叠块 */
const list = await evaluate(`(() => {
  const box = document.getElementById('list');
  if (!box) return null;
  const kids = Array.from(box.children);
  const group = kids.find((c) => c.className === 'photo-groups');
  return {
    topLevelCount: kids.length,
    hasGroup: !!group,
    groupOpen: group ? group.open : null,
    summary: group ? group.children[0].textContent.trim() : null,
    innerFolders: group ? group.children[1].childElementCount : 0,
    folderLabels: group
      ? Array.from(group.children[1].children).slice(0, 5)
          .map((d) => d.children[0].textContent.trim())
      : []
  };
})()`);
check('照片列表存在', !!list);
if (list) {
  check('照片列表只有一个一级折叠块',
    list.topLevelCount === 1 && list.hasGroup,
    '顶层 ' + list.topLevelCount + ' 个');
  check('一级折叠块默认收起',
    list.groupOpen === false,
    'open=' + list.groupOpen);
  check('一级折叠块收起时里面没建文件夹节点',
    list.innerFolders === 0,
    '文件夹节点 ' + list.innerFolders + ' 个');
  check('一级折叠块标题带文件夹数量',
    /文件夹（\d+ 个）/.test(list.summary || ''),
    JSON.stringify(list.summary));
}

/* 3) 展开一级块 -> 列出各个文件夹 */
await evaluate(`(() => {
  const group = document.querySelector('#list .photo-groups');
  group.open = true;
  group.dispatchEvent(new Event('toggle'));
  return true;
})()`);
await new Promise((r) => setTimeout(r, 400));

const expanded = await evaluate(`(() => {
  const group = document.querySelector('#list .photo-groups');
  const body = group.children[1];
  const folders = Array.from(body.children);
  return {
    open: group.open,
    count: folders.length,
    labels: folders.slice(0, 5).map((d) => d.children[0].textContent.trim()),
    allCollapsed: folders.every((d) => !d.open),
    photoRows: folders.reduce(
      (n, d) => n + d.children[1].childElementCount, 0)
  };
})()`);
check('展开一级块后列出各个文件夹',
  expanded.count > 0,
  expanded.count + ' 个：' + expanded.labels.join(' | '));
check('各文件夹仍默认收起（照片行未建）',
  expanded.allCollapsed && expanded.photoRows === 0,
  '照片行 ' + expanded.photoRows + ' 行');

/* 4) 展开某个文件夹 -> 出照片行 */
const folderOpened = await evaluate(`(() => {
  const group = document.querySelector('#list .photo-groups');
  const first = group.children[1].children[0];
  first.open = true;
  first.dispatchEvent(new Event('toggle'));
  return first.children[1].childElementCount;
})()`);
check('展开某个文件夹后出现照片行', folderOpened > 0,
  folderOpened + ' 行');

/* 5) 刷新后状态仍在 */
await send('Page.reload', {}, session);
await new Promise((r) => setTimeout(r, 4000));

const afterReload = await evaluate(`(() => {
  const group = document.querySelector('#list .photo-groups');
  if (!group) return null;
  const folders = Array.from(group.children[1].children);
  const open = folders.filter((d) => d.open);
  return {
    groupOpen: group.open,
    folderCount: folders.length,
    openFolders: open.map((d) => d.children[0].textContent.trim()),
    photoRows: open.reduce((n, d) => n + d.children[1].childElementCount, 0)
  };
})()`);
check('刷新后一级块仍展开',
  afterReload && afterReload.groupOpen === true,
  afterReload ? 'open=' + afterReload.groupOpen : 'null');
check('刷新后文件夹列表仍在',
  afterReload && afterReload.folderCount > 0,
  afterReload ? afterReload.folderCount + ' 个' : 'null');
check('刷新后展开的文件夹仍展开、照片行仍在',
  afterReload && afterReload.photoRows > 0,
  afterReload ? afterReload.openFolders.join(',') + ' → '
    + afterReload.photoRows + ' 行' : 'null');

/* 收尾 */
await send('Target.closeTarget', { targetId: target.targetId });
ws.close();

const failed = results.filter((r) => !r.ok);
console.log('\n' + (failed.length ? failed.length + ' 项未通过' : '全部通过')
  + '（共 ' + results.length + ' 项）');
process.exitCode = failed.length ? 1 : 0;
