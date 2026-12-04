/* 侧栏分隔条的拖动与吸边逻辑。
 *
 * shell.js 里的分隔条用的是 Pointer Events + setPointerCapture，
 * 这套东西用普通的 DOM 桩件测不了（要模拟捕获、坐标、指针序列）。
 * 这里把 shell.html 里那一段逻辑抠出来，配一个够用的桩件，
 * 按真实的指针序列驱动一遍：
 *
 *   pointerdown → pointermove×N → pointerup
 *
 * 覆盖：拉伸宽度、拖到左沿自动吸边、单击吸边/展开、
 * 拖动期间 iframe 让开指针事件、拖动后宽度被记住。
 */

import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
// 壳页面的脚本 2026-12-04 从 shell.html 搬到了独立的 shell.js
const SHELL = path.join(HERE, '..', '..', 'photonmap', 'templates', 'shell.js');

/* ---------------------- 够用的 DOM 桩件 ---------------------- */

class StubClassList {
  constructor() { this.set = new Set(); }
  add(...names) { names.forEach((n) => this.set.add(n)); }
  remove(...names) { names.forEach((n) => this.set.delete(n)); }
  contains(name) { return this.set.has(name); }
  toggle(name, force) {
    const on = force === undefined ? !this.set.has(name) : !!force;
    if (on) this.set.add(name); else this.set.delete(name);
    return on;
  }
  get value() { return [...this.set].join(' '); }
}

class StubElement {
  constructor(id, doc) {
    this.id = id;
    this.doc = doc;
    this.classList = new StubClassList();
    this.listeners = new Map();
    this.style = {
      props: {},
      setProperty(key, value) { this.props[key] = value; },
      getPropertyValue(key) { return this.props[key]; },
    };
    this.dataset = {};
    this.children = [];
    this.textContent = '';
    this.title = '';
    this.hidden = false;
    this.width = 0;
    this.captured = null;
  }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  removeEventListener(type, fn) {
    const list = this.listeners.get(type);
    if (!list) return;
    const index = list.indexOf(fn);
    if (index >= 0) list.splice(index, 1);
  }
  dispatch(type, event) {
    const list = this.listeners.get(type) || [];
    list.slice().forEach((fn) => fn.call(this, event));
  }
  setPointerCapture(id) { this.captured = id; }
  releasePointerCapture(id) { if (this.captured === id) this.captured = null; }
  appendChild(child) { this.children.push(child); return child; }
  removeChild(child) {
    const index = this.children.indexOf(child);
    if (index >= 0) this.children.splice(index, 1);
    return child;
  }
  getBoundingClientRect() {
    /* 宽度以 <html> 上的 CSS 变量为准（跟真实浏览器一样）：
       代码若改成从 DOM 反读宽度，这里返回的就是生效值。 */
    const raw = this.doc && this.doc.documentElement
      ? this.doc.documentElement.style.props['--side-w']
      : undefined;
    const fromVar = Number.parseInt(raw, 10);
    const width = Number.isFinite(fromVar) ? fromVar : this.width;
    return { width, height: 600, left: 0, top: 0 };
  }
  querySelector() { return null; }
  querySelectorAll() { return []; }
  focus() {}
  click() { this.dispatch('click', { target: this }); }
  scrollIntoView() {}
}

class StubDocument {
  constructor() {
    this.elements = new Map();
    this.documentElement = new StubElement('html', this);
    this.documentElement.style = {
      props: {},
      setProperty: (k, v) => { this.documentElement.style.props[k] = v; },
    };
    this.body = new StubElement('body', this);
    this.listeners = new Map();
  }
  getElementById(id) {
    if (!this.elements.has(id)) {
      const el = new StubElement(id, this);
      this.elements.set(id, el);
    }
    return this.elements.get(id);
  }
  createElement(tag) { return new StubElement(tag, this); }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  removeEventListener(type, fn) {
    const list = this.listeners.get(type);
    if (!list) return;
    const index = list.indexOf(fn);
    if (index >= 0) list.splice(index, 1);
  }
  dispatch(type, event) {
    (this.listeners.get(type) || []).slice().forEach((fn) => fn(event));
  }
}

/* ---------------------- 抠出分隔条那段逻辑 ---------------------- */

function loadSidebar() {
  const html = fs.readFileSync(SHELL, 'utf8');
  const start = html.indexOf('/* ---------------------------------------------------------------- 分隔条 */');
  const end = html.indexOf('/* ---------------------------------------------------------------- 轮询 */');
  assert.ok(start > 0 && end > start, 'shell.js 里找不到分隔条那一段');

  let source = html.slice(start, end);
  /* 桩件里这些外部依赖用不到，替掉，免得找不到符号 */
  source = source.replace(/document\.getElementById\('side'\)/g, "doc.getElementById('side')");
  source = source.replace(/document\.body/g, 'doc.body');

  const document = new StubDocument();
  const storage = new Map();
  const localStorage = {
    getItem: (k) => (storage.has(k) ? storage.get(k) : null),
    setItem: (k, v) => storage.set(k, String(v)),
  };
  const window = { innerWidth: 1440, addEventListener() {} };

  const context = vm.createContext({
    document,
    localStorage,
    window,
    setTimeout,
    clearTimeout,
    console,
  });
  context.doc = document;
  vm.runInContext(source, context);

  const api = vm.runInContext(
    '({ collapseSide, expandSide, toggleSidebar, setSideWidth, sideMaxWidth,' +
    '   startResize, splitterTap, sideCollapsed: () => sideCollapsed,' +
    '   lastSideWidth: () => lastSideWidth, SIDE_MIN, SIDE_DEFAULT, SNAP_COLLAPSE })',
    context
  );
  return { api, document, storage, context };
}

/* 造一个指针事件 */
function pointer(type, x, y, extra) {
  return Object.assign({
    type,
    clientX: x,
    clientY: y,
    button: 0,
    pointerId: 1,
    target: null,
    preventDefault() {},
  }, extra || {});
}

/* 按真实序列拖一次：down → move×N → up */
function drag(document, target, fromX, toX, y) {
  const down = pointer('pointerdown', fromX, y, { target });
  target.dispatch('pointerdown', down);
  const steps = 6;
  for (let i = 1; i <= steps; i += 1) {
    const x = fromX + ((toX - fromX) * i) / steps;
    document.dispatch('pointermove', pointer('pointermove', x, y, { target }));
  }
  document.dispatch('pointerup', pointer('pointerup', toX, y, { target }));
}

/* ---------------------- 用例 ---------------------- */

test('分隔条：往右拖，侧栏变宽', () => {
  const { api, document } = loadSidebar();
  const splitter = document.getElementById('splitter');
  api.setSideWidth(300, false);

  drag(document, splitter, 300, 420, 300);

  const width = Number.parseInt(
    document.documentElement.style.props['--side-w'], 10
  );
  assert.ok(width > 380, `侧栏应变宽，实际 ${width}px`);
});

test('分隔条：往左拖，侧栏变窄', () => {
  const { api, document } = loadSidebar();
  const splitter = document.getElementById('splitter');
  api.setSideWidth(400, false);

  drag(document, splitter, 400, 250, 300);

  const width = Number.parseInt(
    document.documentElement.style.props['--side-w'], 10
  );
  assert.ok(width < 280, `侧栏应变窄，实际 ${width}px`);
});

test('分隔条：宽度有下限，拉不到比下限更窄', () => {
  const { api, document } = loadSidebar();
  const splitter = document.getElementById('splitter');
  api.setSideWidth(200, false);

  drag(document, splitter, 200, 0, 300);

  /* 拖到 0 会被吸边接住（--side-w 归 0），但单独调 setSideWidth 有下限 */
  api.setSideWidth(-500, false);
  const width = Number.parseInt(
    document.documentElement.style.props['--side-w'], 10
  );
  assert.equal(width, api.SIDE_MIN);
});

test('分隔条：拖到左沿自动吸边收起', () => {
  const { api, document } = loadSidebar();
  const splitter = document.getElementById('splitter');
  api.setSideWidth(300, false);

  drag(document, splitter, 300, 20, 300);

  assert.ok(document.body.classList.contains('side-collapsed'),
    '拖到左沿应自动吸边收起');
  assert.equal(api.sideCollapsed(), true);
});

test('分隔条：拖动期间 iframe 让开指针事件', () => {
  const { document } = loadSidebar();
  const side = document.getElementById('side');
  const splitter = document.getElementById('splitter');
  side.width = 300;

  const down = pointer('pointerdown', 300, 300, { target: splitter });
  splitter.dispatch('pointerdown', down);
  assert.ok(document.body.classList.contains('side-dragging'),
    '拖动期间应加 side-dragging（iframe 让开指针事件）');

  document.dispatch('pointerup', pointer('pointerup', 300, 300, { target: splitter }));
  assert.equal(document.body.classList.contains('side-dragging'), false,
    '松手后应撤掉 side-dragging');
});

test('分隔条：单击是吸边，再单击展开', () => {
  const { api } = loadSidebar();

  api.splitterTap();
  /* 单击是延后判定的（要区分双击），等它落地 */
  return new Promise((resolve) => {
    setTimeout(() => {
      assert.equal(api.sideCollapsed(), true, '单击应吸边收起');
      api.splitterTap();
      setTimeout(() => {
        assert.equal(api.sideCollapsed(), false, '再单击应展开');
        resolve();
      }, 400);
    }, 400);
  });
});

test('分隔条：双击回到默认宽度', () => {
  const { api, document } = loadSidebar();
  const side = document.getElementById('side');
  side.width = 500;
  api.setSideWidth(500, true);

  api.splitterTap();
  api.splitterTap();

  return new Promise((resolve) => {
    setTimeout(() => {
      const width = Number.parseInt(
        document.documentElement.style.props['--side-w'], 10
      );
      assert.equal(width, api.SIDE_DEFAULT, '双击应回到默认宽度');
      resolve();
    }, 400);
  });
});

test('靠边按钮：单击收起侧栏', () => {
  const { api, document } = loadSidebar();
  const side = document.getElementById('side');
  const dock = document.getElementById('side-dock');
  side.width = 300;

  dock.dispatch('click', { target: dock });

  assert.equal(api.sideCollapsed(), true, '靠边按钮应收起侧栏');
  assert.ok(document.body.classList.contains('side-collapsed'));
});

test('靠边按钮：收起后记住原宽度，展开时还原', () => {
  const { api, document } = loadSidebar();
  const side = document.getElementById('side');
  const dock = document.getElementById('side-dock');
  side.width = 360;
  api.setSideWidth(360, true);

  dock.dispatch('click', { target: dock });
  api.expandSide();

  const width = Number.parseInt(
    document.documentElement.style.props['--side-w'], 10
  );
  assert.equal(width, 360, '展开应还原到收起前的宽度');
});

test('左沿把手：单击把侧栏拉回来', () => {
  const { api, document } = loadSidebar();
  const side = document.getElementById('side');
  const restore = document.getElementById('side-restore');
  side.width = 300;

  api.collapseSide();
  assert.equal(api.sideCollapsed(), true);

  const down = pointer('pointerdown', 10, 300, { target: restore });
  restore.dispatch('pointerdown', down);
  document.dispatch('pointerup', pointer('pointerup', 10, 300, { target: restore }));

  assert.equal(api.sideCollapsed(), false, '把手单击应把侧栏拉回来');
});

test('左沿把手：往右拖直接定宽度', () => {
  const { api, document } = loadSidebar();
  const side = document.getElementById('side');
  const restore = document.getElementById('side-restore');
  side.width = 300;

  api.collapseSide();
  drag(document, restore, 10, 260, 300);

  const width = Number.parseInt(
    document.documentElement.style.props['--side-w'], 10
  );
  assert.ok(width > 200, `拖把手应定出宽度，实际 ${width}px`);
  assert.equal(api.sideCollapsed(), false);
});

test('宽度上限给地图留出位置', () => {
  const { api } = loadSidebar();
  assert.equal(api.sideMaxWidth(), 1440 - 32);
});

test('拖到极窄会吸边，但宽度本身不低于下限', () => {
  const { api } = loadSidebar();
  assert.ok(api.SIDE_MIN < 220, '下限应比以前的 220px 更宽松');
  assert.ok(api.SNAP_COLLAPSE < api.SIDE_MIN,
    '吸边阈值要低于宽度下限，两者不是一个量级');
});
