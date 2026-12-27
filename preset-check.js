// preset-check.js - before a firmware goes on the unit: does the preset it starts on use blocks that firmware lacks?
//
// The HX Effects starts on the last preset it played. A preset stores each block by its firmware model number (pid);
// a build adds models (the HX Stomp's amps, preamps and legacy cabs) and takes over stock ones (Ratchet plays Drum
// Chapel, and so on), so a preset made on one firmware can name a model another doesn't have. A unit starting on such
// a preset may not finish starting. This reads the unit's current preset (web/flasher.js) and checks its blocks
// against the target build's models, from the preset builder's catalogue (tools/preset-builder/fw-catalog.js,
// expanded as the builder does) and its preset reader (preset-core.js). Both load only when a check runs.
//
// PRESETCHECK.check(blob, target) -> {blocks, missing: [name], changed: [{name, stock}]}
//   target: "stock" | "nam" | "amps" | "full". missing: blocks the target lacks (the danger); changed: blocks the
//   target plays as one of this repo's effects (told, not stopped: a preset made on Line 6's firmware starts them
//   with the stock block's settings).
(function (root) {
  "use strict";
  var BASE = /\/web\//.test(location.pathname) ? "../tools/preset-builder/" : "preset-builder/";
  var ORDER = ["stock", "nam", "amps", "full"];
  var LABEL = { stock: "Line 6's own firmware", nam: "NAM only", amps: "NAM + Amps", full: "NAM + Amps + Effects" };
  var ready = null, T = null;       // T[build][pid] = {fw, display}

  function load(src) {
    return new Promise(function (ok, fail) {
      var s = document.createElement("script");
      s.src = src; s.onload = ok; s.onerror = function () { fail(new Error("could not load " + src)); };
      document.head.appendChild(s);
    });
  }
  // the builder's expandCatalog: each build is its differences from the one before
  function expand(c) {
    var cat = { stock: c.stock };
    for (var i = 1; i < ORDER.length; i++) {
      var d = c[ORDER[i]], m = Object.assign({}, cat[ORDER[i - 1]], d.changed);
      (d.removed || []).forEach(function (n) { delete m[n]; });
      cat[ORDER[i]] = m;
    }
    return cat;
  }
  function prepare() {
    if (!ready) ready = Promise.all([
      root.PRESET ? null : load(BASE + "preset-core.js"),
      root.FW_CATALOG ? null : load(BASE + "fw-catalog.js"),
      root.REAL_NAMES ? null : load(BASE + "real-names.js").catch(function () {})
    ]).then(function () {
      var cat = expand(root.FW_CATALOG);
      T = {};
      ORDER.forEach(function (b) {
        T[b] = {};
        Object.keys(cat[b]).forEach(function (n) { T[b][cat[b][n].pid] = { fw: n, display: cat[b][n].display }; });
      });
    }, function (e) { ready = null; throw e; });
    return ready;
  }
  // the name the unit shows (every build shows the real gear's name; a cab its Cabs menu name)
  function shown(m) {
    var cab = (root.CAB_MENU_NAMES || {})[m.fw];
    return cab || (root.REAL_NAMES || {})[m.display] || m.display;
  }
  function nameOf(pid) {
    for (var i = ORDER.length - 1; i >= 0; i--) if (T[ORDER[i]][pid]) return shown(T[ORDER[i]][pid]);
    return "an unknown block (model " + pid + ")";
  }
  // the blocks of a preset blob: [{pos, pid}] (the preset builder's loadFromBlob: kind 6 a block, kind 7 a looper's
  // short form)
  function blocksOf(blob) {
    var body = root.PRESET.parse(blob).body, out = [];
    ((body[0] || {})[22] || []).forEach(function (blk, pos) {
      if (!blk || (blk[19] !== 6 && blk[19] !== 7)) return;
      var d = blk[20], pid = blk[19] === 7 ? d[8] : d[24] && d[24][25];
      if (pid != null) out.push({ pos: pos, pid: pid });
    });
    return out;
  }
  function check(blob, target) {
    var t = T[target], blocks = blocksOf(blob), missing = [], changed = [];
    blocks.forEach(function (b) {
      var m = t[b.pid], s = T.stock[b.pid];
      if (!m) missing.push(nameOf(b.pid));
      else if (target !== "stock" && s && m.display !== s.display) changed.push({ name: shown(m), stock: s.display });
    });
    return { blocks: blocks, missing: missing, changed: changed };
  }
  // "3B" for preset index 10
  function slot(i) { return Math.floor(i / 4) + 1 + "ABCD"[i % 4]; }

  root.PRESETCHECK = { prepare: prepare, check: check, slot: slot, LABEL: LABEL, blocksOf: blocksOf };
})(typeof self !== "undefined" ? self : this);
