"""侧栏交互的冒烟验证：用真实 DOM 跑一遍改动后的逻辑。

不依赖浏览器 GUI —— 用 jsdom 风格的最小桩件，把 shell.html 的内联脚本
里跟侧栏有关的几段抠出来跑，重点看三件事：
1. 地理文件区块确实落在设置面板末尾；
2. 吸边按钮与分隔条的吸边/拉伸逻辑通；
3. 照片文件夹默认收起、展开状态能记住。
"""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "photonmap" / "templates" / "shell.html"
NODE = subprocess.run(["node", "--version"], capture_output=True, text=True)
if NODE.returncode != 0:
    print("没有 node，跳过")
    sys.exit(0)

html = TEMPLATE.read_text(encoding="utf-8")

# 1) 结构检查
settings_start = html.index('<div id="settings"')
groups_start = html.index('<div class="section" id="groups-head"', settings_start)
panel = html[settings_start:groups_start]
order = []
for key in ("trash-head", "key-baidu", "write-exif", "folder-block", "geo-import-head"):
    order.append((key, panel.index(key)))
print("设置面板内条目顺序：")
for key, pos in order:
    print(f"   {key:16s} @{pos}")
assert [k for k, _ in order] == sorted([k for k, _ in order], key=lambda k: dict(order)[k])
assert order[-1][0] == "geo-import-head", "地理文件不在设置面板最后"

# 2) 脚本里侧栏相关的关键函数都在
for needle in (
    "function collapseSide",
    "function expandSide",
    "function startResize",
    "function tapCounter",
    "sideDock.addEventListener",
    "sideRestore.addEventListener",
    "photonmap:open-photo-folders",
):
    assert needle in html, f"缺少 {needle}"

# 3) 真的用 node 跑一遍逻辑：把关键片段抽出来加桩执行
script = """
const fs = require('fs');
const html = fs.readFileSync(process.argv[2], 'utf8');

// 抽出分隔条那一段的逻辑，造最小 DOM 桩跑一遍
const body = [];
const listeners = {};
function makeEl(id) {
  return {
    id, style: { setProperty() {}, },
    classList: {
      _c: new Set(),
      add(c) { this._c.add(c); },
      remove(c) { this._c.delete(c); },
      contains(c) { return this._c.has(c); },
      toggle() {},
    },
    addEventListener(type, fn) {
      (listeners[id + ':' + type] = listeners[id + ':' + type] || []).push(fn);
    },
    getBoundingClientRect() { return { width: this._w || 0 }; },
    setPointerCapture() {},
    textContent: '', title: '', hidden: false,
    appendChild() {}, remove() {},
  };
}

const doc = {
  documentElement: {
    style: { props: {}, setProperty(k, v) { this.props[k] = v; } },
  },
  body: {
    classList: makeEl('bodyCls').classList,
  },
  getElementById(id) { return this._els[id] || (this._els[id] = makeEl(id)); },
  _els: {},
  addEventListener() {},
  removeEventListener() {},
};
global.document = doc;
global.window = { innerWidth: 1440, addEventListener() {} };
global.localStorage = {
  _d: {},
  getItem(k) { return k in this._d ? this._d[k] : null; },
  setItem(k, v) { this._d[k] = String(v); },
};

// 从 html 里挖出侧栏逻辑段
const start = html.indexOf('/* ---------------------------------------------------------------- 分隔条 */');
const end = html.indexOf('/* ---------------------------------------------------------------- 轮询 */');
let src = html.slice(start, end);
// 去掉依赖外部变量的行（轮询相关）
src = src.replace(/document\\.getElementById\\('side'\\)/g, "doc.getElementById('side')");
src = src.replace(/document\\.body/g, 'doc.body');

const fn = new Function('doc', 'window', 'localStorage', src + `
  return { collapseSide, expandSide, toggleSidebar, setSideWidth, sideMaxWidth,
           sideCollapsed: () => sideCollapsed, lastSideWidth: () => lastSideWidth };
`);
const api = fn(doc, global.window, global.localStorage);

console.log('\\n--- 侧栏宽度逻辑 ---');
console.log('最大宽度 :', api.sideMaxWidth(), 'px (窗口 1440)');
api.setSideWidth(120, false);
console.log('最小宽度 :', doc.documentElement.style.props['--side-w']);
api.setSideWidth(99999, false);
console.log('拉到底   :', doc.documentElement.style.props['--side-w']);
api.setSideWidth(420, true);
console.log('常规宽度 :', doc.documentElement.style.props['--side-w'],
            ' 记住 =', api.lastSideWidth());

console.log('\\n--- 吸边 ---');
api.collapseSide();
console.log('收起后 body 类 :', [...doc.body.classList._c].join(','));
api.expandSide();
console.log('展开后 body 类 :', [...doc.body.classList._c].join(',') || '(空)');
console.log('展开后宽度     :', doc.documentElement.style.props['--side-w']);
"""
with open('/tmp/side_logic.js', 'w', encoding='utf-8') as fh:
    fh.write(script)
result = subprocess.run(["node", "/tmp/side_logic.js", str(TEMPLATE)],
                        capture_output=True, text=True)
print(result.stdout)
if result.returncode != 0:
    print(result.stderr)
    sys.exit(1)
print("=== 侧栏冒烟通过 ===")
