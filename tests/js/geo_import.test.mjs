import test from 'node:test';
import assert from 'node:assert/strict';
import Geo from '../../photonmap/templates/geo_import.js';

test('xml: 元素、属性、文本', () => {
  const root = Geo.parseXml('<a x="1"><b>hello</b></a>');
  assert.equal(root.name, 'a');
  assert.equal(root.attrs.x, '1');
  const b = Geo.findFirst(root, 'b');
  assert.equal(b.text, 'hello');
});

test('xml: CDATA 与注释被正确处理', () => {
  const root = Geo.parseXml('<a><!-- 注释 --><b><![CDATA[<raw> & stuff]]></b></a>');
  assert.equal(Geo.findFirst(root, 'b').text, '<raw> & stuff');
});

test('xml: 自闭合标签与实体引用', () => {
  const root = Geo.parseXml('<a t="x &amp; y"><b/><c>&#65;&#x42;</c></a>');
  assert.equal(root.attrs.t, 'x & y');
  assert.equal(Geo.findFirst(root, 'c').text, 'AB');
});

test('xml: 命名空间前缀保留但按本地名匹配', () => {
  const root = Geo.parseXml('<kml xmlns:gx="x"><gx:Track><when>1</when></gx:Track></kml>');
  const t = Geo.findFirst(root, 'track');
  assert.ok(t);
  assert.equal(t.name, 'gx:Track');
});

test('xml: 畸形输入不抛异常', () => {
  assert.doesNotThrow(() => Geo.parseXml('<a><b></a>'));
  assert.doesNotThrow(() => Geo.parseXml('not xml at all'));
});

test('xml: findAll 递归收集所有同名后代', () => {
  const root = Geo.parseXml('<a><b>1</b><c><b>2</b></c></a>');
  const bs = Geo.findAll(root, 'b');
  assert.equal(bs.length, 2);
  assert.deepEqual(bs.map((n) => n.text), ['1', '2']);
});

test('xml: childText 拼接匹配子节点的文本', () => {
  const root = Geo.parseXml('<a><n>x</n><n>y</n><m>z</m></a>');
  assert.equal(Geo.childText(root, 'n'), 'xy');
  assert.equal(Geo.childText(root, 'missing'), '');
});

test('xml: localName 去前缀并转小写', () => {
  assert.equal(Geo.localName('gx:Track'), 'track');
  assert.equal(Geo.localName('PLACEMARK'), 'placemark');
  assert.equal(Geo.localName('plain'), 'plain');
});

test('xml: 顶层不是元素时返回空节点', () => {
  const root = Geo.parseXml('not xml at all');
  assert.equal(root.name, '');
  assert.equal(root.local, '');
  assert.deepEqual(root.attrs, {});
  assert.deepEqual(root.children, []);
  assert.equal(root.text, '');
});

test('xml: 未闭合的标签自动闭合，不抛异常', () => {
  const root = Geo.parseXml('<a><b>hi');
  assert.equal(root.name, 'a');
  assert.equal(Geo.findFirst(root, 'b').text, 'hi');
});

test('xml: XML 声明与 DOCTYPE 被忽略', () => {
  const root = Geo.parseXml('<?xml version="1.0"?><!DOCTYPE kml><kml><a>1</a></kml>');
  assert.equal(root.name, 'kml');
  assert.equal(Geo.findFirst(root, 'a').text, '1');
});

test('xml: 未知实体原样保留', () => {
  const root = Geo.parseXml('<a t="&nbsp; &amp;">&unknown;</a>');
  assert.equal(root.attrs.t, '&nbsp; &');
  assert.equal(root.text, '&unknown;');
});
