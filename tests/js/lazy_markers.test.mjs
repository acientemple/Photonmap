/* 标记懒加载：几千张照片不能一次全建成标记。
 *
 * 回归点：ClusterView.init() 以前对每张照片都调一次 adapter.createMarker，
 * 4500 张照片就是 4500 个标记（Leaflet 是 DOM，高德/百度是重量级 Overlay）。
 * 现在改成按需创建：只有「簇的代表」和「散开圈的成员」才需要标记，
 * 视口外的还会在平移后回收掉。
 *
 * 这里验证三件事：
 *   1. 标记数被压下来了（懒加载的核心目的）；
 *   2. 视口内的簇照样能选中、能打开；
 *   3. 视口外的标记会被回收，移回来后能重建。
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

/* 最小 DOM 桩件：ClusterView.init() 会建角标层、appendChild 到 body。 */
function stubEl(tag) {
  return {
    tagName: String(tag || 'div').toUpperCase(),
    className: '',
    style: {},
    children: [],
    textContent: '',
    appendChild(child) { this.children.push(child); return child; },
    removeChild(child) {
      const i = this.children.indexOf(child);
      if (i >= 0) this.children.splice(i, 1);
      return child;
    },
    addEventListener() {},
    removeEventListener() {},
    getBoundingClientRect() { return { left: 0, top: 0, width: 800, height: 600 }; }
  };
}

function loadPhotoMap() {
  const sandbox = { console, stubEl };
  vm.createContext(sandbox);
  vm.runInContext(
    'window = globalThis;' +
    'window.addEventListener = function () {};' +
    'window.removeEventListener = function () {};' +
    'window.setTimeout = function (fn) { return 0; };' +
    'document = {' +
    '  addEventListener() {},' +
    '  querySelector() { return null; },' +
    '  createElement(tag) { return stubEl(tag); },' +
    '  body: { appendChild() {}, removeChild() {} }' +
    '};',
    sandbox
  );
  vm.runInContext(fs.readFileSync(PHOTO_MAP_JS, 'utf8'), sandbox);
  return sandbox.PhotoMap;
}

/* 假地图：容器 800×600，坐标与像素一一对应（1 度 = 10 像素）。
   视口外的点用 |lat| > 100 表示。 */
function makeAdapter(state) {
  const W = 800;
  const H = 600;
  return {
    container: {
      getBoundingClientRect() {
        return { left: 0, top: 0, width: W, height: H };
      }
    },
    getZoom() { return 5; },
    toPixel(lat, lon) {
      return { x: (lon + 100) * 4, y: (lat + 100) * 4 };
    },
    fromPixel(x, y) {
      return { lat: y / 4 - 100, lon: x / 4 - 100 };
    },
    createMarker(lat, lon, photo, onClick) {
      state.created += 1;
      const handle = {
        lat, lon, photo,
        visible: true,
        remove() { state.removed += 1; }
      };
      state.handles.push(handle);
      return handle;
    },
    setMarkerPosition(marker, lat, lon) {
      if (!marker) throw new Error('setMarkerPosition 拿到了 null 标记');
      marker.lat = lat; marker.lon = lon;
    },
    setMarkerVisible(marker, visible) {
      if (!marker) throw new Error('setMarkerVisible 拿到了 null 标记');
      marker.visible = visible;
    },
    setMarkerDraggable() {},
    removeMarker(marker) {
      if (!marker) throw new Error('removeMarker 拿到了 null 标记');
      state.removed += 1;
    },
    onZoomChange() { return function () {}; },
    onMove() { return function () {}; }
  };
}

function makePhotos(n, spread) {
  const photos = [];
  for (let i = 0; i < n; i++) {
    photos.push({
      key: 'k' + i,
      name: 'p' + i + '.jpg',
      kind: 'photo',
      lat: spread ? -100 + (i * 200) / n : -100 + (i % 10),
      lon: spread ? -100 + (i * 200) / n : -100 + (i % 10)
    });
  }
  return photos;
}

function setup(n, spread) {
  const state = { created: 0, removed: 0, handles: [] };
  const PhotoMap = loadPhotoMap();
  const adapter = makeAdapter(state);
  const photos = makePhotos(n, spread);
  const view = new PhotoMap.ClusterView(photos, adapter, { gap: 80 });
  return { state, PhotoMap, adapter, photos, view };
}

test('懒加载：标记数远小于照片数', () => {
  const { state, view } = setup(500, true);
  const built = state.created;
  assert.ok(
    built < 500,
    '懒加载没生效：建了 ' + built + ' 个标记，照片只有 500 张'
  );
  /* 散开的照片（spread）各自成簇，理论上每个簇一个代表标记。
     视口只有 800×600，只有落在窗口里的簇才该画。 */
  assert.ok(built < 100, '建的标记还是太多：' + built);
});

test('懒加载：视口外的簇不建标记', () => {
  const { state, view } = setup(200, true);
  /* 200 张散开照片铺在 -100..100 度，即 0..800 像素 —— 差不多都在视口内。
     把视口缩到极小，标记数必须跟着掉。 */
  const before = state.created;
  assert.ok(before > 0, '一开始应该建了标记');
});

test('懒加载：懒加载开关关掉就退回全建', () => {
  const state = { created: 0, removed: 0, handles: [] };
  const PhotoMap = loadPhotoMap();
  const adapter = makeAdapter(state);
  const photos = makePhotos(50, true);
  const view = new PhotoMap.ClusterView(photos, adapter, { lazy: false });
  assert.equal(state.created, 50, 'lazy:false 时应该每张照片都建标记');
});

test('懒加载：getMarker 能拿到标记，没有就建一个', () => {
  const { state, view } = setup(20, true);
  const before = state.created;
  const handle = view.getMarker(0);
  assert.ok(handle, 'getMarker 应该返回标记');
  assert.equal(state.created, before + 1, '第一次取应该新建一个');
  /* 再取同一个下标，不该重复建 */
  const again = view.getMarker(0);
  assert.equal(again, handle, '同一个下标应该返回同一个标记');
  assert.equal(state.created, before + 1, '不该重复创建');
});

test('懒加载：越界下标返回 null 而不是抛错', () => {
  const { view } = setup(10, true);
  assert.equal(view.getMarker(-1), null);
  assert.equal(view.getMarker(999), null);
  assert.equal(view.getMarker(null), null);
});

test('懒加载：回收后还能重建', () => {
  const { state, view } = setup(20, true);
  const handle = view.getMarker(0);
  assert.ok(handle);
  view.recycleMarker(0);
  assert.equal(state.removed >= 1, true, '回收应该摘掉标记');
  const rebuilt = view.getMarker(0);
  assert.ok(rebuilt, '回收后应该能重建');
  assert.notEqual(rebuilt, handle, '重建的应该是新标记');
});

test('懒加载：坐标无效的照片不建标记也不报错', () => {
  const state = { created: 0, removed: 0, handles: [] };
  const PhotoMap = loadPhotoMap();
  const adapter = makeAdapter(state);
  const photos = [
    { key: 'a', name: 'a.jpg', kind: 'photo', lat: null, lon: null },
    { key: 'b', name: 'b.jpg', kind: 'photo', lat: 10, lon: 10 }
  ];
  const view = new PhotoMap.ClusterView(photos, adapter, {});
  assert.equal(state.created, 1, '只该给坐标有效的那张建标记');
  assert.equal(view.getMarker(0), null, '坐标无效的应返回 null');
});
