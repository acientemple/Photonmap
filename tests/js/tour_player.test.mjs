/* 轨迹播放：按拍摄时间依次走过每一张照片。
 *
 * 回归点：播放顺序必须按拍摄时间排，不能按文件名或数组顺序 ——
 * 照片是按路径排的，跟拍摄时间没关系。
 * 另外：没时间的排不出先后，没坐标的走不过去，这两种都不该进播放列表。
 */

import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.join(HERE, '..', '..');
const PHOTO_MAP_JS = path.join(ROOT, 'photonmap', 'templates', 'photo_map.js');

function stubEl(tag) {
  return {
    tagName: String(tag || 'div').toUpperCase(),
    className: '',
    classList: { add() {}, remove() {}, contains() { return false; } },
    style: {},
    children: [],
    textContent: '',
    getAttribute() { return null; },
    setAttribute() {},
    removeAttribute() {},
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
    'window.clearTimeout = function () {};' +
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

function photo(name, takenAt, lat, lon) {
  return {
    key: name,
    name,
    title: name,
    taken_at: takenAt,
    lat,
    lon,
    thumb: '/files/thumbs/' + name,
  };
}

function makeAdapter() {
  const pans = [];
  return {
    pans,
    panTo(lat, lon, zoom) { pans.push({ lat, lon, zoom }); },
    container: { getBoundingClientRect() { return { left: 0, top: 0, width: 800, height: 600 }; } }
  };
}

test('播放顺序按拍摄时间排，不按数组顺序', () => {
  const PhotoMap = loadPhotoMap();
  const adapter = makeAdapter();
  const photos = [
    photo('c.jpg', '2024-05-03T10:00:00', 3, 3),
    photo('a.jpg', '2024-05-01T10:00:00', 1, 1),
    photo('b.jpg', '2024-05-02T10:00:00', 2, 2),
  ];
  const seen = [];
  const player = new PhotoMap.TourPlayer(photos, adapter, {
    onShow: (p) => seen.push(p.name),
  });

  assert.equal(player.count(), 3);
  player.goto(0);
  player.next();
  player.next();
  assert.deepEqual(seen, ['a.jpg', 'b.jpg', 'c.jpg'],
    '应当按时间顺序 a→b→c');
});

test('没拍摄时间的照片不进播放列表', () => {
  const PhotoMap = loadPhotoMap();
  const adapter = makeAdapter();
  const photos = [
    photo('a.jpg', '2024-05-01T10:00:00', 1, 1),
    { key: 'no-time.jpg', name: 'no-time.jpg', taken_at: '', lat: 2, lon: 2 },
  ];
  const player = new PhotoMap.TourPlayer(photos, adapter, {});
  assert.equal(player.count(), 1, '只有一张有拍摄时间');
});

test('没坐标的照片不进播放列表', () => {
  const PhotoMap = loadPhotoMap();
  const adapter = makeAdapter();
  const photos = [
    photo('a.jpg', '2024-05-01T10:00:00', 1, 1),
    { key: 'no-pos.jpg', name: 'no-pos.jpg', taken_at: '2024-05-02T10:00:00', lat: null, lon: null },
  ];
  const player = new PhotoMap.TourPlayer(photos, adapter, {});
  assert.equal(player.count(), 1);
});

test('goto 会把地图移到那张照片的位置', () => {
  const PhotoMap = loadPhotoMap();
  const adapter = makeAdapter();
  const photos = [
    photo('a.jpg', '2024-05-01T10:00:00', 30.1, 120.1),
    photo('b.jpg', '2024-05-02T10:00:00', 31.2, 121.2),
  ];
  const player = new PhotoMap.TourPlayer(photos, adapter, {});
  player.goto(1);
  assert.equal(adapter.pans.length, 1);
  assert.equal(adapter.pans[0].lat, 31.2);
  assert.equal(adapter.pans[0].lon, 121.2);
});

test('goto 带 zoom 时会传下去', () => {
  const PhotoMap = loadPhotoMap();
  const adapter = makeAdapter();
  const photos = [photo('a.jpg', '2024-05-01T10:00:00', 30.1, 120.1)];
  const player = new PhotoMap.TourPlayer(photos, adapter, { zoom: 16 });
  player.goto(0);
  assert.equal(adapter.pans[0].zoom, 16);
});

test('next 走到最后一张就停，并触发 onFinish', () => {
  const PhotoMap = loadPhotoMap();
  const adapter = makeAdapter();
  const photos = [
    photo('a.jpg', '2024-05-01T10:00:00', 1, 1),
    photo('b.jpg', '2024-05-02T10:00:00', 2, 2),
  ];
  let finished = 0;
  const player = new PhotoMap.TourPlayer(photos, adapter, {
    onFinish: () => { finished += 1; }
  });
  player.goto(0);
  player.next();
  assert.equal(player.index, 1);
  player.next();
  assert.equal(finished, 1, '走到最后应当触发 onFinish');
});

test('prev 回到上一张', () => {
  const PhotoMap = loadPhotoMap();
  const adapter = makeAdapter();
  const photos = [
    photo('a.jpg', '2024-05-01T10:00:00', 1, 1),
    photo('b.jpg', '2024-05-02T10:00:00', 2, 2),
  ];
  const player = new PhotoMap.TourPlayer(photos, adapter, {});
  player.goto(1);
  player.prev();
  assert.equal(player.index, 0);
  player.prev();
  assert.equal(player.index, 0, '已经在第一张就不该再退');
});

test('空列表时各个操作都不出错', () => {
  const PhotoMap = loadPhotoMap();
  const adapter = makeAdapter();
  const player = new PhotoMap.TourPlayer([], adapter, {});
  assert.equal(player.count(), 0);
  assert.equal(player.goto(0), null);
  assert.equal(player.next(), null);
  assert.equal(player.prev(), null);
  assert.equal(player.current(), null);
  player.play();
  player.pause();
});

test('setPhotos 会重置到开头', () => {
  const PhotoMap = loadPhotoMap();
  const adapter = makeAdapter();
  const photos = [
    photo('a.jpg', '2024-05-01T10:00:00', 1, 1),
    photo('b.jpg', '2024-05-02T10:00:00', 2, 2),
  ];
  const player = new PhotoMap.TourPlayer(photos, adapter, {});
  player.goto(1);
  player.setPhotos(photos);
  assert.equal(player.index, -1, '换了照片列表要从头开始');
});

test('createTour.seek 停在第 index 张且不自动播放', () => {
  const PhotoMap = loadPhotoMap();
  const adapter = makeAdapter();
  const tour = PhotoMap.createTour({ adapter: adapter });
  const photos = [
    photo('c.jpg', '2024-05-03T10:00:00', 3, 3),
    photo('a.jpg', '2024-05-01T10:00:00', 1, 1),
    photo('b.jpg', '2024-05-02T10:00:00', 2, 2),
  ];
  assert.equal(tour.seek(photos, 1), true);
  const p = tour.player();
  assert.equal(p.playing, false, '拖滑块不该自动播放');
  assert.equal(p.current().name, 'b.jpg', 'index 1 应是排序后的第二张（按时间 a/b/c）');
  assert.equal(adapter.pans.length, 1, '地图应移到那一张');
  assert.equal(adapter.pans[0].lat, 2);
});

test('createTour.seek 空列表返回 false', () => {
  const PhotoMap = loadPhotoMap();
  const adapter = makeAdapter();
  const tour = PhotoMap.createTour({ adapter: adapter });
  assert.equal(tour.seek([], 0), false);
  assert.equal(tour.player().count(), 0);
});
