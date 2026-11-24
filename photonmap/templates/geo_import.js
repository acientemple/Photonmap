/* 地理信息文件导入：解析 KML/KMZ/GPX/GeoJSON 并画到地图上。
   纯逻辑部分不碰 document，方便在 node 里单测。 */
(function (root, factory) {
  'use strict';
  var api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  } else {
    root.PhotoMap = root.PhotoMap || {};
    root.PhotoMap.Geo = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  /* TODO(Task 3-6): parseXml / parseKml / parseGpx / parseGeoJson / readKmz
     / createLayer / mount */

  return {
    version: 1
  };
});
