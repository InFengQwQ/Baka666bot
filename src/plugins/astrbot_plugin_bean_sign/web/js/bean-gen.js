/* 黄豆举牌：按 1 / 0 / x / y 序列拼 Lottie 动画（纯代码生成，不依赖生图接口） */
(function (root, factory) {
  if (typeof module === "object" && module.exports) {
    module.exports = factory();
  } else {
    root.BeanGen = factory();
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  var MAX_LEVELS = 8;
  var SIGN_GROUP_NAME = "Complete sign and pole";

  // 1：笑脸 + 绿勾（对的对的）
  // 0：哭脸 + 红叉（不对不对）
  // x：笑脸 + 红叉（笑脸举不对）
  // y：哭脸 + 绿勾（哭脸举对）
  var SYMBOLS = {
    "1": { face: "478", sign: "check" },
    "0": { face: "479", sign: "cross" },
    "x": { face: "478", sign: "cross" },
    "y": { face: "479", sign: "check" }
  };

  // 与现有 8 张成品 GIF 完全对应的序列，直接取原始 Lottie 文件
  var ORIGINAL_SOURCES = {
    "x": "swapSmile",
    "y": "swapCry",
    "11111111": "sameSmile",
    "00000000": "sameCry",
    "10101010": "altSmile",
    "01010101": "altCry"
  };

  var DISPLAY_NAMES = {
    "1": "对的对的",
    "0": "不对不对",
    "x": "笑脸举不对",
    "y": "哭脸举对",
    "11111111": "同款递归 · 笑脸",
    "00000000": "同款递归 · 哭脸",
    "10101010": "交错递归 · 笑脸",
    "01010101": "交错递归 · 哭脸"
  };

  var FILE_NAMES = {
    "1": "对的对的",
    "0": "不对不对",
    "x": "笑脸举不对",
    "y": "哭脸举对",
    "11111111": "同款递归_笑脸",
    "00000000": "同款递归_哭脸",
    "10101010": "交错递归_笑脸",
    "01010101": "交错递归_哭脸"
  };

  function clone(value) {
    return JSON.parse(JSON.stringify(value));
  }

  function parseSequence(text) {
    var s = String(text == null ? "" : text)
      .toLowerCase()
      .replace(/[\s,，、·\-_]+/g, "");
    if (!s) {
      throw new Error("请输入制图参数");
    }
    if (!/^[01xy]+$/.test(s)) {
      throw new Error("只能输入 0、1、x、y");
    }
    if (s.length > MAX_LEVELS) {
      throw new Error("最多 " + MAX_LEVELS + " 位（从外层到内层）");
    }
    return s;
  }

  function getScene(data) {
    var rootRef = data.layers && data.layers[0] && data.layers[0].refId;
    var scene = null;
    if (rootRef) {
      scene = data.assets.filter(function (a) {
        return a.id === rootRef;
      })[0];
    }
    return scene || data.assets[data.assets.length - 1];
  }

  function getSignGroup(layer) {
    if (!layer || !Array.isArray(layer.shapes)) return null;
    for (var i = 0; i < layer.shapes.length; i++) {
      var shape = layer.shapes[i];
      if (shape && shape.nm === SIGN_GROUP_NAME) return shape;
    }
    return null;
  }

  function findBeanLayer(layers) {
    if (!Array.isArray(layers)) return null;
    for (var i = 0; i < layers.length; i++) {
      if (getSignGroup(layers[i])) return layers[i];
    }
    return null;
  }

  function setSign(beanLayer, signGroup) {
    if (!beanLayer) throw new Error("找不到黄豆图层");
    var shapes = beanLayer.shapes || [];
    for (var i = 0; i < shapes.length; i++) {
      if (shapes[i] && shapes[i].nm === SIGN_GROUP_NAME) {
        shapes[i] = clone(signGroup);
        return;
      }
    }
    throw new Error("找不到牌子图层");
  }

  function findChildLayer(layers) {
    if (!Array.isArray(layers)) return null;
    for (var i = 0; i < layers.length; i++) {
      if (layers[i] && layers[i].ty === 0) return layers[i];
    }
    return null;
  }

  function findDepthAsset(data, face, needChild) {
    var assets = data.assets || [];
    for (var i = 0; i < assets.length; i++) {
      var asset = assets[i];
      if (String(asset.id).indexOf("bean_" + face + "_depth_") !== 0) continue;
      var hasChild = asset.layers.some(function (l) {
        return l && l.ty === 0;
      });
      if (needChild === undefined || hasChild === needChild) return asset;
    }
    return null;
  }

  function getSceneChild(data) {
    var scene = getScene(data);
    if (!scene) return null;
    for (var i = 0; i < scene.layers.length; i++) {
      if (scene.layers[i] && scene.layers[i].ty === 0) return scene.layers[i];
    }
    return null;
  }

  function collectTemplates(sources) {
    var sameSmile = sources.sameSmile;
    var sameCry = sources.sameCry;
    var altSmile = sources.altSmile;
    var altCry = sources.altCry;
    if (!sameSmile || !sameCry || !altSmile || !altCry) {
      throw new Error("缺少递归模板");
    }
    var sceneSmile = getScene(sameSmile);
    var sceneCry = getScene(sameCry);
    var depth478 = findDepthAsset(sameSmile, "478", true);
    var depth479 = findDepthAsset(sameCry, "479", true);
    var leaf478 = findDepthAsset(sameSmile, "478", false);
    var leaf479 = findDepthAsset(sameCry, "479", false);
    var bean478 = findBeanLayer(depth478.layers);
    var bean479 = findBeanLayer(depth479.layers);
    if (!sceneSmile || !sceneCry || !depth478 || !depth479 ||
        !leaf478 || !leaf479 || !bean478 || !bean479) {
      throw new Error("Lottie 模板结构不符合预期");
    }

    // 子层负责把下一层黄豆“装进牌子里”，不同脸型的衔接缩放略有差别：
    // 478→478、478→479、479→478、479→479 四种都要分别取对应的关键帧。
    var trans = {};
    trans["478>478"] = getSceneChild(sameSmile).ks;
    trans["478>479"] = getSceneChild(altSmile).ks;
    trans["479>478"] = getSceneChild(altCry).ks;
    trans["479>479"] = getSceneChild(sameCry).ks;
    if (!trans["478>478"] || !trans["478>479"] || !trans["479>478"] || !trans["479>479"]) {
      throw new Error("Lottie 模板缺少递归子层");
    }

    return {
      scenes: { "478": sceneSmile, "479": sceneCry },
      depths: { "478": depth478, "479": depth479 },
      leafs: { "478": leaf478, "479": leaf479 },
      signs: {
        check: getSignGroup(bean478),
        cross: getSignGroup(bean479)
      },
      transitions: trans
    };
  }

  function signFor(symbol, signs) {
    return SYMBOLS[symbol].sign === "check" ? signs.check : signs.cross;
  }

  function buildSingle(symbol, sources, templates) {
    var info = SYMBOLS[symbol];
    var base = clone(info.face === "478" ? sources.swapSmile : sources.swapCry);
    if (!base) throw new Error("缺少单层模板");
    var scene = getScene(base);
    var bean = findBeanLayer(scene.layers);
    if (!bean) throw new Error("单层模板缺少黄豆图层");
    // 单层模板里 x 带的是红叉、y 带的是绿勾，所以这里必须无条件的符号牌子，
    // 不能沿用递归模板里“默认脸型配默认牌子”的判断。
    setSign(bean, signFor(symbol, templates.signs));
    // x / y 的成品是 108% 缩放；原版“对的对的 / 不对不对”是 100% 缩放。
    if (symbol === "1" || symbol === "0") {
      base.layers[0].ks.s.k = [100, 100, 100];
    }
    base.nm = "黄豆举牌 " + symbol;
    return {
      data: base,
      nativeW: base.w,
      nativeH: base.h,
      outW: 512,
      outH: 512,
      generated: true
    };
  }

  function buildRecursion(seq, sources, templates) {
    var faces = [];
    for (var f = 0; f < seq.length; f++) faces.push(SYMBOLS[seq.charAt(f)].face);
    var outerFace = faces[0];
    var base = clone(outerFace === "478" ? sources.sameSmile : sources.sameCry);
    if (!base) throw new Error("缺少递归模板");
    var scene = getScene(base);
    var outerBean = findBeanLayer(scene.layers);
    var sceneChild = findChildLayer(scene.layers);
    if (!scene || !outerBean || !sceneChild) throw new Error("递归模板缺少场景");
    setSign(outerBean, signFor(seq.charAt(0), templates.signs));

    var firstKey = faces[0] + ">" + faces[1];
    if (!templates.transitions[firstKey]) throw new Error("缺少衔接模板：" + firstKey);
    sceneChild.ks = clone(templates.transitions[firstKey]);
    sceneChild.refId = "bean_gen_1";
    sceneChild.nm = "Bean fitted to sign, level 1";
    scene.id = "scene_generated";
    scene.w = 740;
    scene.h = 512;

    var depthAssets = [];
    for (var i = 1; i < seq.length; i++) {
      var symbol = seq.charAt(i);
      var face = faces[i];
      var isLeaf = i === seq.length - 1;
      var asset = clone(isLeaf ? templates.leafs[face] : templates.depths[face]);
      var bean = findBeanLayer(asset.layers);
      if (!bean) throw new Error("递归模板缺少黄豆图层");
      setSign(bean, signFor(symbol, templates.signs));

      var child = findChildLayer(asset.layers);
      if (isLeaf) {
        if (child) {
          asset.layers = asset.layers.filter(function (l) {
            return l !== child;
          });
        }
      } else {
        if (!child) throw new Error("递归模板缺少子层");
        var key = face + ">" + faces[i + 1];
        if (!templates.transitions[key]) throw new Error("缺少衔接模板：" + key);
        child.ks = clone(templates.transitions[key]);
        child.refId = "bean_gen_" + (i + 1);
        child.nm = "Bean fitted to sign, level " + (i + 1);
      }
      asset.id = "bean_gen_" + i;
      asset.w = 740;
      asset.h = 512;
      depthAssets.push(asset);
    }

    base.assets = depthAssets.concat([scene]);
    base.layers = [base.layers[0]];
    var root = base.layers[0];
    root.refId = "scene_generated";
    root.w = 740;
    root.h = 512;
    base.w = 740;
    base.h = 512;
    base.nm = "黄豆举牌 " + seq;

    return {
      data: base,
      nativeW: 740,
      nativeH: 512,
      outW: 512,
      outH: 426,
      generated: true
    };
  }

  function displayName(seq) {
    return DISPLAY_NAMES[seq] || "黄豆举牌 " + seq;
  }

  function fileName(seq) {
    var base = FILE_NAMES[seq] || "黄豆举牌_" + seq;
    return base + "_50fps.gif";
  }

  function build(text, sources, options) {
    var seq = parseSequence(text);
    var forceGenerate = !!(options && options.forceGenerate);
    var templates = null;
    function getTemplates() {
      if (!templates) templates = collectTemplates(sources);
      return templates;
    }

    var originalKey = forceGenerate ? null : ORIGINAL_SOURCES[seq];
    if (originalKey) {
      var original = sources[originalKey];
      if (!original) throw new Error("缺少原始动画：" + originalKey);
      var data = clone(original);
      return {
        seq: seq,
        label: displayName(seq),
        fileName: fileName(seq),
        data: data,
        nativeW: data.w,
        nativeH: data.h,
        outW: 512,
        outH: seq.length === 1 ? 512 : 426,
        generated: false,
        originalKey: originalKey
      };
    }

    var result;
    if (seq.length === 1) {
      result = buildSingle(seq, sources, getTemplates());
    } else {
      result = buildRecursion(seq, sources, getTemplates());
    }
    result.seq = seq;
    result.label = displayName(seq);
    result.fileName = fileName(seq);
    return result;
  }

  return {
    MAX_LEVELS: MAX_LEVELS,
    SYMBOLS: SYMBOLS,
    ORIGINAL_SOURCES: ORIGINAL_SOURCES,
    parseSequence: parseSequence,
    displayName: displayName,
    fileName: fileName,
    build: build
  };
});
