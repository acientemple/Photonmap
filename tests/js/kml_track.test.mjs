/* 带时间的轨迹导出：导出的 KML 要能被自己读回来。
 *
 * KML 的 gx:Track 是 Google 扩展：<when> 时间戳与 <gx:coord> 坐标一一对应。
 * Google Earth / 高德 / 百度都认这个扩展，不认的软件会忽略它 ——
 * 所以同时保留一条普通 LineString 兜底。
 *
 * 这里验证：
 *   1. 导入器能读回 gx:Track 的坐标；
 *   2. 坐标顺序是 [lon, lat]（KML 的约定，存进 features 时转成 [lat, lon]）；
 *   3. 只有 gx:Track 时也能读出线；
 *   4. 普通 LineString 也在（给不认 gx 的软件兜底）。
 *
 * **回归点**：gx:coord 是**逗号**分隔的，跟普通 LineString 的
 * coordinates（空格分隔）不一样。早先按空白切，seg[1] 是 undefined，
 * 整条 gx:Track 被当成空的 —— 导入带时间的轨迹得到的线是空的。
 */

import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.join(HERE, '..', '..');
const GEO_JS = path.join(ROOT, 'photonmap', 'templates', 'geo_import.js');

function loadGeo() {
  const sandbox = { console };
  vm.createContext(sandbox);
  vm.runInContext(
    'window = globalThis;' +
    'document = { addEventListener() {}, querySelector() { return null; } };',
    sandbox
  );
  vm.runInContext(fs.readFileSync(GEO_JS, 'utf8'), sandbox);
  return sandbox.PhotoMap.Geo;
}

/* 造一份带 gx:Track 的 KML（结构照 Python 导出器生成的来） */
function makeKml(points, withPlainLine) {
  const whens = points.map((p) => '        <when>' + p.taken + '</when>').join('\n');
  const coords = points
    .map((p) => '        <gx:coord>' + p.lon + ',' + p.lat + ',0.0</gx:coord>')
    .join('\n');
  const plain = withPlainLine
    ? `
    <Placemark>
      <name>拍摄轨迹</name>
      <LineString>
        <tessellate>1</tessellate>
        <coordinates>${points.map((p) => p.lon + ',' + p.lat + ',0').join(' ')}</coordinates>
      </LineString>
    </Placemark>`
    : '';
  return `<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2" xmlns:gx="http://www.google.com/kml/ext/2.2">
  <Document>
    <name>照片位置</name>
    <Placemark>
      <name>拍摄轨迹（带时间）</name>
      <gx:Track>
        <altitudeMode>clampToGround</altitudeMode>
${whens}
${coords}
      </gx:Track>
    </Placemark>${plain}
  </Document>
</kml>`;
}

const POINTS = [
  { taken: '2024-05-01T10:00:00', lat: 30.0, lon: 120.0 },
  { taken: '2024-05-02T10:00:00', lat: 30.5, lon: 120.5 },
  { taken: '2024-05-03T10:00:00', lat: 31.0, lon: 121.0 },
];

function linesOf(features) {
  return features.filter((f) => f.type === 'line');
}

test('导入器能读回 gx:Track 的坐标', () => {
  const Geo = loadGeo();
  const features = Geo.parseKml(makeKml(POINTS, true));
  const lines = linesOf(features);
  assert.ok(lines.length >= 1, '应当读出轨迹线');
  const all = lines.flatMap((f) => f.coords);
  assert.equal(all.length, 6, 'gx:Track 3 个点 + 普通 LineString 3 个点');
});

test('gx:Track 的坐标顺序是 [lon, lat]（KML 约定）', () => {
  const Geo = loadGeo();
  const features = Geo.parseKml(makeKml(POINTS, false));
  const lines = linesOf(features);
  assert.ok(lines.length >= 1, '应当读出轨迹线');
  /* features 里存的是 [lat, lon]（内部统一用这个顺序） */
  const first = lines[0].coords[0];
  assert.equal(first[0], 30.0, '纬度在前');
  assert.equal(first[1], 120.0, '经度在后');
});

test('只有 gx:Track 时也能读出线', () => {
  const Geo = loadGeo();
  const features = Geo.parseKml(makeKml(POINTS, false));
  const lines = linesOf(features);
  assert.equal(lines.length, 1, '只有 gx:Track 也应当读出一���线');
  assert.equal(lines[0].coords.length, 3, '三个点都在');
});

test('普通 LineString 也在（给不认 gx 扩展的软件兜底）', () => {
  const Geo = loadGeo();
  const features = Geo.parseKml(makeKml(POINTS, true));
  const lines = linesOf(features);
  /* gx:Track 一条 + 普通 LineString 一条 */
  assert.equal(lines.length, 2, '应当既有 gx:Track 又有普通 LineString');
});

test('gx:coord 用逗号分隔也能读（早先按空白切会读成空）', () => {
  const Geo = loadGeo();
  /* 不带海拔的两段式：lon,lat */
  const kml = `<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2" xmlns:gx="http://www.google.com/kml/ext/2.2">
  <Document><Placemark><gx:Track>
    <gx:coord>120.0,30.0</gx:coord>
    <gx:coord>120.5,30.5</gx:coord>
  </gx:Track></Placemark></Document>
</kml>`;
  const lines = linesOf(Geo.parseKml(kml));
  assert.equal(lines.length, 1);
  assert.equal(lines[0].coords.length, 2);
});

/* ------------------------------------------------------------------
 * 前端生成的 KML（浏览器里点「导出」按钮）也要带轨迹
 * ------------------------------------------------------------------ */

test('前端 buildViewportKml 生成的 KML 带 gx:Track', () => {
  const Geo = loadGeo();
  const rows = [
    { name: 'c.jpg', title: 'c.jpg', taken_at: '2024-05-03T10:00:00', lat: 3, lon: 4, wgs_lat: 3, wgs_lon: 4, kind: 'photo' },
    { name: 'a.jpg', title: 'a.jpg', taken_at: '2024-05-01T10:00:00', lat: 1, lon: 2, wgs_lat: 1, wgs_lon: 2, kind: 'photo' },
    { name: 'b.jpg', title: 'b.jpg', taken_at: '2024-05-02T10:00:00', lat: 5, lon: 6, wgs_lat: 5, wgs_lon: 6, kind: 'photo' },
  ];
  const kml = Geo.buildViewportKml(rows, { name: '测试' });

  assert.ok(kml.includes('xmlns:gx="http://www.google.com/kml/ext/2.2"'),
    '应当声明 gx 命名空间');
  assert.ok(kml.includes('<gx:Track>'), '应当有 gx:Track');
  assert.ok(kml.includes('<gx:coord>'), '应当有 gx:coord');
  assert.ok(kml.includes('<LineString>'), '应当还有普通 LineString 兜底');

  /* 时间戳按拍摄时间排 */
  const whens = kml.match(/<when>([^<]+)<\/when>/g) || [];
  assert.deepEqual(
    whens.map((w) => w.replace(/<\/?when>/g, '')),
    ['2024-05-01T10:00:00', '2024-05-02T10:00:00', '2024-05-03T10:00:00'],
    '时间戳应当按拍摄时间排'
  );
});

test('前端生成的 KML 能被自己的解析器读回来（闭环）', () => {
  const Geo = loadGeo();
  const rows = [
    { name: 'a.jpg', title: 'a.jpg', taken_at: '2024-05-01T10:00:00', lat: 30, lon: 120, wgs_lat: 30, wgs_lon: 120, kind: 'photo' },
    { name: 'b.jpg', title: 'b.jpg', taken_at: '2024-05-02T10:00:00', lat: 31, lon: 121, wgs_lat: 31, wgs_lon: 121, kind: 'photo' },
  ];
  const kml = Geo.buildViewportKml(rows, { name: '闭环' });
  const features = Geo.parseKml(kml);
  const lines = features.filter((f) => f.type === 'line');
  assert.ok(lines.length >= 1, '应当读回轨迹线');
  /* 点位 + gx:Track + 普通 LineString */
  const points = features.filter((f) => f.type === 'point');
  assert.equal(points.length, 2, '两个点位');
});

test('没有拍摄时间的照片不进 Track，但仍在普通线上', () => {
  const Geo = loadGeo();
  const rows = [
    { name: 'a.jpg', title: 'a.jpg', taken_at: '2024-05-01T10:00:00', lat: 1, lon: 2, wgs_lat: 1, wgs_lon: 2, kind: 'photo' },
    { name: 'b.jpg', title: 'b.jpg', taken_at: '', lat: 3, lon: 4, wgs_lat: 3, wgs_lon: 4, kind: 'photo' },
    { name: 'c.jpg', title: 'c.jpg', taken_at: '2024-05-03T10:00:00', lat: 5, lon: 6, wgs_lat: 5, wgs_lon: 6, kind: 'photo' },
  ];
  const kml = Geo.buildViewportKml(rows, { name: '混合' });
  /* 有时间的只有两张 → Track 里两个 when；没时间的那张不在 */
  const whens = kml.match(/<when>/g) || [];
  assert.equal(whens.length, 2, 'Track 里只有两张有时间的');
  /* 普通线仍然包含全部三个点（KML 的坐标是 lon,lat）。
     点位也有 <coordinates>，要挑出那个含多个点的。 */
  const plain = kml.match(/<coordinates>([^<]+)<\/coordinates>/g) || [];
  const line = plain.find((t) => {
    const inner = t.replace(/<\/?coordinates>/g, '');
    return inner.trim().split(/\s+/).length === 3;
  });
  assert.ok(line, '普通轨迹线应当存在（三个点）');
  const points = line.replace(/<\/?coordinates>/g, '').trim().split(/\s+/);
  assert.equal(points.length, 3, '普通线上三个点');
});

test('有时间的照片不足两张时不生成 gx:Track', () => {
  const Geo = loadGeo();
  const rows = [
    { name: 'a.jpg', title: 'a.jpg', taken_at: '2024-05-01T10:00:00', lat: 1, lon: 2, wgs_lat: 1, wgs_lon: 2, kind: 'photo' },
    { name: 'b.jpg', title: 'b.jpg', taken_at: '', lat: 3, lon: 4, wgs_lat: 3, wgs_lon: 4, kind: 'photo' },
  ];
  const kml = Geo.buildViewportKml(rows, { name: '不够' });
  assert.ok(!kml.includes('<gx:Track>'), '只有一张有时间的照片时不画 Track');
  assert.ok(kml.includes('<LineString>'), '普通轨迹线照旧');
});
