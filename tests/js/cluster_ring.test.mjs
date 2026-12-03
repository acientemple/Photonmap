/* 放大后共点照片散成「一圈」时的灯箱导航。
 *
 * 回归点：圈里点一张照片，上一张/下一张只在这一圈内循环，不能跳到圈外。
 *
 * 原先 ClusterView.select() 对 spidered 簇只传 [photoIndex]，模板一看
 * indices.length < 2 就走 lightbox.open() 打开完整图集，于是 › 会跳到
 * 圈外任意一张。现在传整簇 indices + scoped=true，模板据此用
 * lightbox.setPhotos(整簇子集) 打开灯箱 —— show()/step() 按 this.photos
 * 取模，自然只在圈内循环。
 *
 * 这里分两层验证：
 *   1. photo_map.js 的 select() 传给 onSelect 的参数；
 *   2. 四个地图模板的 onSelect 行为（从 HTML 抠出函数体，配桩件执行）。
 */

import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.join(HERE, '..', '..');
const TEMPLATES = path.join(ROOT, 'photonmap', 'templates');
const PHOTO_MAP_JS = path.join(TEMPLATES, 'photo_map.js');

/* vm 域里的数组和宿主域的 Array.prototype 不同，deepStrictEqual 会因
   原型不同判定「结构相同但引用不同」；统一序列化后再比。 */
function json(value) { return JSON.stringify(value); }

/* ------------------------------------------------------------------ */
/* 加载 photo_map.js：顶层只碰 document.addEventListener，配最小桩件      */
/* ------------------------------------------------------------------ */

function loadPhotoMap() {
  const sandbox = { console };
  vm.createContext(sandbox);
  vm.runInContext(
    'window = globalThis; document = { addEventListener() {}, querySelector() { return null; } };',
    sandbox
  );
  vm.runInContext(fs.readFileSync(PHOTO_MAP_JS, 'utf8'), sandbox);
  return sandbox.PhotoMap;
}

function fakeCluster(indices, spidered) {
  return { indices, size: indices.length, spidered: !!spidered };
}

test('select: 散开的圈传整簇下标且 scoped=true', () => {
  const PhotoMap = loadPhotoMap();
  const view = Object.create(PhotoMap.ClusterView.prototype);
  view.clusters = [fakeCluster([3, 7, 11], true), fakeCluster([20], false)];
  const calls = [];
  view.onSelect = function () { calls.push(Array.prototype.slice.call(arguments)); };

  view.select(7);

  assert.equal(calls.length, 1);
  assert.equal(json(calls[0]), json([7, [3, 7, 11], true]));
});

test('select: 未散开的簇仍传整簇下标，scoped 缺省', () => {
  const PhotoMap = loadPhotoMap();
  const view = Object.create(PhotoMap.ClusterView.prototype);
  view.clusters = [fakeCluster([3, 7], false)];
  const calls = [];
  view.onSelect = function () { calls.push(Array.prototype.slice.call(arguments)); };

  view.select(3);

  assert.equal(json(calls[0]), json([3, [3, 7]]));
});

test('select: 不在任何簇里的照片仍只传自己', () => {
  const PhotoMap = loadPhotoMap();
  const view = Object.create(PhotoMap.ClusterView.prototype);
  view.clusters = [fakeCluster([3, 7], false)];
  const calls = [];
  view.onSelect = function () { calls.push(Array.prototype.slice.call(arguments)); };

  view.select(99);

  assert.equal(json(calls[0]), json([99, [99]]));
});

/* ------------------------------------------------------------------ */
/* 抠出模板里的 onSelect 函数体                                          */
/* ------------------------------------------------------------------ */

function extractOnSelect(name) {
  const html = fs.readFileSync(path.join(TEMPLATES, name), 'utf8');
  const marker = 'onSelect: function (photoIndex';
  const at = html.indexOf(marker);
  assert.ok(at >= 0, name + ' 找不到 ClusterView 的 onSelect');
  const open = html.indexOf('{', at);
  let depth = 0;
  let close = -1;
  for (let i = open; i < html.length; i++) {
    const ch = html[i];
    if (ch === '{') depth++;
    else if (ch === '}') {
      depth--;
      if (depth === 0) { close = i; break; }
    }
  }
  assert.ok(close > open, name + ' 的 onSelect 大括号不配平');
  const parenOpen = html.indexOf('(', at);
  const parenClose = html.indexOf(')', parenOpen);
  assert.ok(parenClose > parenOpen, name + ' 的参数列表不配平');
  const params = html.slice(parenOpen + 1, parenClose);
  return { body: html.slice(open + 1, close), params };
}

function makeCtx(useActive) {
  const PhotoMap = loadPhotoMap();
  const calls = [];
  const PHOTOS = [];
  for (let i = 0; i < 12; i++) PHOTOS.push({ name: 'p' + i, kind: 'photo' });
  /* leaflet / 百度会先按开关过滤出 activePhotos，再按下标聚类 */
  const activePhotos = useActive ? [PHOTOS[2], PHOTOS[5], PHOTOS[7], PHOTOS[9]] : PHOTOS;
  const ctx = {
    PHOTOS,
    activePhotos,
    list: null,
    PhotoMap: { highlight() { calls.push(['highlight']); } },
    lightbox: {
      setPhotos(subset, at) {
        calls.push(['setPhotos', subset.map(function (p) { return p.name; }), at]);
      },
      open(index) { calls.push(['open', index]); }
    },
    strip: { open(indices) { calls.push(['strip.open', Array.from(indices)]); } },
    map: { getZoom() { return 17; } },
    currentCluster: null,
    stripViewBefore: null,
    stripZoomBefore: null,
    calls
  };
  vm.createContext(ctx);
  return ctx;
}

const CASES = [
  { name: 'leaflet.html', useActive: true, clicked: 2, indices: [0, 2, 3] },
  { name: 'baidu_maps.html', useActive: true, clicked: 2, indices: [0, 2, 3] },
  { name: 'google_maps.html', useActive: false, clicked: 7, indices: [2, 7, 9] },
  { name: 'amap_maps.html', useActive: false, clicked: 7, indices: [2, 7, 9] }
];

function makeFn(name, ctx) {
  const info = extractOnSelect(name);
  return vm.runInContext('(function (' + info.params + ') {' + info.body + '})', ctx);
}

for (const item of CASES) {
  test(item.name + ': 圈内点击以整簇子集打开灯箱，点中的那张排第一', () => {
    const ctx = makeCtx(item.useActive);
    const fn = makeFn(item.name, ctx);
    /* 圈内三张是 PHOTOS[2]、PHOTOS[7]、PHOTOS[9]，点中的是 PHOTOS[7] */
    fn(item.clicked, item.indices, true);

    assert.equal(json(ctx.calls), json([['setPhotos', ['p2', 'p7', 'p9'], 1]]));
  });

  test(item.name + ': 未散开的单张仍走 open()', () => {
    const ctx = makeCtx(item.useActive);
    const fn = makeFn(item.name, ctx);
    const clicked = item.useActive ? 1 : 5;
    const globalIndex = item.useActive ? 5 : 5;
    fn(clicked, [clicked], false);

    assert.equal(json(ctx.calls), json([['open', globalIndex]]));
  });

  test(item.name + ': 未散开的多张仍弹胶卷', () => {
    const ctx = makeCtx(item.useActive);
    const fn = makeFn(item.name, ctx);
    const group = item.useActive ? [1, 3] : [5, 8];
    const globalGroup = item.useActive ? [5, 9] : [5, 8];
    fn(group[0], group, false);

    assert.equal(json(ctx.calls), json([['strip.open', globalGroup]]));
  });
}

/* ------------------------------------------------------------------ */
/* 灯箱本身：step() 的取模基准必须是当前子集，不是完整图集                 */
/* ------------------------------------------------------------------ */

function stubEl() {
  return {
    hidden: false,
    style: {},
    classList: { toggle() {}, add() {}, remove() {} },
    removeAttribute() {},
    addEventListener() {},
    pause() {},
    load() {},
    innerHTML: '',
    textContent: '',
    src: ''
  };
}

test('setPhotos 之后 step() 只在子集内循环', () => {
  const PhotoMap = loadPhotoMap();
  const box = Object.create(PhotoMap.Lightbox.prototype);
  box.allPhotos = [
    { name: 'a', kind: 'photo' }, { name: 'b', kind: 'photo' },
    { name: 'c', kind: 'photo' }, { name: 'd', kind: 'photo' },
    { name: 'e', kind: 'photo' }
  ];
  box.img = stubEl();
  box.video = stubEl();
  box.videoError = stubEl();
  box.liveBtn = stubEl();
  box.info = stubEl();
  box.actions = stubEl();
  box.counter = stubEl();
  box.el = stubEl();

  const ring = [box.allPhotos[1], box.allPhotos[3]];
  box.setPhotos(ring, 0);
  assert.equal(box.photos.length, 2);
  assert.equal(box.index, 0);

  box.step(-1);
  assert.equal(box.index, 1, '子集中从第一张往前应回到子集最后一张');
  box.step(1);
  assert.equal(box.index, 0, '子集中从最后一张往后应回到子集第一张');

  /* 再开一次完整图集，step() 要恢复按完整图集取模 */
  box.open(4);
  assert.equal(box.photos, box.allPhotos);
  box.step(1);
  assert.equal(box.index, 0);
});
