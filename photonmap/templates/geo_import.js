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

  /* TODO(Task 4-6): parseKml / parseGpx / parseGeoJson / readKmz / createLayer / mount */

  var ENTITIES = { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'" };

  /* 去掉命名空间前缀并转小写：gx:Track -> track */
  function localName(tag) {
    var s = tag === undefined || tag === null ? '' : String(tag);
    var i = s.indexOf(':');
    if (i >= 0) s = s.slice(i + 1);
    return s.toLowerCase();
  }

  /* 实体反转义：只认 XML 预定义实体与数字字符引用，未知实体原样保留 */
  function decodeEntities(text) {
    return String(text).replace(
      /&(#[0-9]+|#[xX][0-9a-fA-F]+|[a-zA-Z][a-zA-Z0-9]*);/g,
      function (match, body) {
        if (body.charAt(0) === '#') {
          var hex = body.charAt(1) === 'x' || body.charAt(1) === 'X';
          var code = hex ? parseInt(body.slice(2), 16) : parseInt(body.slice(1), 10);
          if (isNaN(code) || code < 0 || code > 0x10ffff) return match;
          return String.fromCodePoint(code);
        }
        var key = body.toLowerCase();
        return Object.prototype.hasOwnProperty.call(ENTITIES, key) ? ENTITIES[key] : match;
      }
    );
  }

  function makeNode(name) {
    return { name: name, local: localName(name), attrs: {}, children: [], text: '' };
  }

  /* 找到开始标签的 '>'（跳过引号里的 '>'） */
  function tagEnd(src, start) {
    var quote = '';
    for (var i = start + 1; i < src.length; i++) {
      var c = src.charAt(i);
      if (quote) {
        if (c === quote) quote = '';
        continue;
      }
      if (c === '"' || c === "'") { quote = c; continue; }
      if (c === '>') return i;
    }
    return -1;
  }

  /* 跳过 <!DOCTYPE ...>（含内部子集 [...]） */
  function skipDecl(src, start) {
    var depth = 0;
    for (var i = start + 2; i < src.length; i++) {
      var c = src.charAt(i);
      if (c === '[') depth++;
      else if (c === ']') depth--;
      else if (c === '>' && depth <= 0) return i + 1;
    }
    return src.length;
  }

  /* 解析标签上的属性：名字保留 ':' 前缀，值反转义 */
  function parseAttrs(text) {
    var attrs = {};
    var i = 0;
    while (i < text.length) {
      while (i < text.length && /\s/.test(text.charAt(i))) i++;
      if (i >= text.length) break;
      var nameStart = i;
      while (i < text.length && !/[\s=/]/.test(text.charAt(i))) i++;
      if (i === nameStart) { i++; continue; }
      var name = text.slice(nameStart, i);
      while (i < text.length && /\s/.test(text.charAt(i))) i++;
      var value = '';
      if (text.charAt(i) === '=') {
        i++;
        while (i < text.length && /\s/.test(text.charAt(i))) i++;
        var quote = text.charAt(i);
        if (quote === '"' || quote === "'") {
          i++;
          var quotedStart = i;
          while (i < text.length && text.charAt(i) !== quote) i++;
          value = text.slice(quotedStart, i);
          i++;
        } else {
          var bareStart = i;
          while (i < text.length && !/[\s>]/.test(text.charAt(i))) i++;
          value = text.slice(bareStart, i);
        }
      }
      attrs[name] = decodeEntities(value);
    }
    return attrs;
  }

  /* 最小 XML 解析器：容忍畸形输入，任何情况下都不抛异常。
     节点结构 { name, local, attrs, children, text }。 */
  function parseXml(text) {
    var src = text === undefined || text === null ? '' : String(text);
    var root = null;
    var stack = [];

    function current() {
      return stack.length ? stack[stack.length - 1] : null;
    }

    /* raw=true 表示 CDATA 片段，实体不解析 */
    function addText(chunk, raw) {
      var node = current();
      if (!node) return;
      node.text += raw ? chunk : decodeEntities(chunk);
    }

    /* 结束标签：匹配到栈上的元素就顺带把它上面的未闭合标签一起关掉；
       找不到匹配就忽略（不抛异常）。 */
    function closeTag(name) {
      var want = localName(name);
      for (var i = stack.length - 1; i >= 0; i--) {
        if (stack[i].local === want) {
          stack.length = i;
          return;
        }
      }
    }

    var i = 0;
    while (i < src.length) {
      var lt = src.indexOf('<', i);
      if (lt < 0) {
        addText(src.slice(i), false);
        break;
      }
      if (lt > i) addText(src.slice(i, lt), false);

      if (src.slice(lt, lt + 4) === '<!--') {
        var commentEnd = src.indexOf('-->', lt + 4);
        if (commentEnd < 0) break;
        i = commentEnd + 3;
        continue;
      }
      if (src.slice(lt, lt + 9) === '<![CDATA[') {
        var cdataEnd = src.indexOf(']]>', lt + 9);
        if (cdataEnd < 0) {
          addText(src.slice(lt + 9), true);
          break;
        }
        addText(src.slice(lt + 9, cdataEnd), true);
        i = cdataEnd + 3;
        continue;
      }
      if (src.slice(lt, lt + 2) === '<?') {
        var piEnd = src.indexOf('?>', lt + 2);
        if (piEnd < 0) break;
        i = piEnd + 2;
        continue;
      }
      if (src.slice(lt, lt + 2) === '<!') {
        i = skipDecl(src, lt);
        continue;
      }
      if (src.slice(lt, lt + 2) === '</') {
        var closeEnd = src.indexOf('>', lt);
        if (closeEnd < 0) break;
        closeTag(src.slice(lt + 2, closeEnd).trim());
        i = closeEnd + 1;
        continue;
      }

      var end = tagEnd(src, lt);
      if (end < 0) break;
      var body = src.slice(lt + 1, end);
      var selfClosing = /\/\s*$/.test(body);
      if (selfClosing) body = body.replace(/\/\s*$/, '');
      var nameMatch = /^([^\s\/]+)/.exec(body);
      if (!nameMatch) {
        i = end + 1;
        continue;
      }
      var node = makeNode(nameMatch[1]);
      node.attrs = parseAttrs(body.slice(nameMatch[1].length));
      var parent = current();
      if (parent) {
        parent.children.push(node);
      } else if (!root) {
        root = node;
      }
      if (!selfClosing) stack.push(node);
      i = end + 1;
    }

    return root || makeNode('');
  }

  /* 只在后代里找，不含 node 自身 */
  function findAll(node, name) {
    var want = localName(name);
    var out = [];
    (function walk(cur) {
      if (!cur || !cur.children) return;
      for (var i = 0; i < cur.children.length; i++) {
        var child = cur.children[i];
        if (child.local === want) out.push(child);
        walk(child);
      }
    })(node);
    return out;
  }

  function findFirst(node, name) {
    var want = localName(name);
    var found = null;
    (function walk(cur) {
      if (found || !cur || !cur.children) return;
      for (var i = 0; i < cur.children.length; i++) {
        var child = cur.children[i];
        if (child.local === want) {
          found = child;
          return;
        }
        walk(child);
        if (found) return;
      }
    })(node);
    return found;
  }

  /* 拼接匹配子节点的直接文本 */
  function childText(node, name) {
    if (!node || !node.children) return '';
    var want = localName(name);
    var out = '';
    for (var i = 0; i < node.children.length; i++) {
      if (node.children[i].local === want) out += node.children[i].text;
    }
    return out;
  }

  return {
    version: 1,
    localName: localName,
    parseXml: parseXml,
    findAll: findAll,
    findFirst: findFirst,
    childText: childText
  };
});
