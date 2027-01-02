import { GIFEncoder, quantize, applyPalette } from "./gifenc.esm.js";

function waitForLottie(anim) {
  return new Promise(function (resolve, reject) {
    if (anim.isLoaded) {
      resolve();
      return;
    }
    var timer = setTimeout(function () {
      reject(new Error("Lottie 加载超时"));
    }, 15000);
    anim.addEventListener("DOMLoaded", function onLoaded() {
      clearTimeout(timer);
      anim.removeEventListener("DOMLoaded", onLoaded);
      resolve();
    });
    anim.addEventListener("data_failed", function onFailed() {
      clearTimeout(timer);
      reject(new Error("Lottie 数据加载失败"));
    });
  });
}

function serializeFrame(svg, nativeW, nativeH) {
  var clone = svg.cloneNode(true);
  clone.setAttribute("xmlns", "http://www.w3.org/2000/svg");
  clone.setAttribute("xmlns:xlink", "http://www.w3.org/1999/xlink");
  clone.setAttribute("width", String(nativeW));
  clone.setAttribute("height", String(nativeH));
  clone.setAttribute("viewBox", "0 0 " + nativeW + " " + nativeH);
  clone.setAttribute("preserveAspectRatio", "xMidYMid meet");
  clone.style.width = nativeW + "px";
  clone.style.height = nativeH + "px";
  clone.style.display = "block";
  return new XMLSerializer().serializeToString(clone);
}

function loadSvgImage(svgText) {
  return new Promise(function (resolve, reject) {
    var img = new Image();
    var url = URL.createObjectURL(new Blob([svgText], { type: "image/svg+xml;charset=utf-8" }));
    img.onload = function () {
      URL.revokeObjectURL(url);
      resolve(img);
    };
    img.onerror = function () {
      URL.revokeObjectURL(url);
      reject(new Error("SVG 帧转图片失败"));
    };
    img.src = url;
  });
}

function writeGifFrame(gif, ctx, width, height) {
  var rgba = ctx.getImageData(0, 0, width, height).data;
  // 透明背景单独占用 0 号色；其余最多 255 色。
  var rgbPalette = quantize(rgba, 255, { format: "rgb565" });
  if (!rgbPalette.length) {
    rgbPalette = [[0, 0, 0]];
  }
  var palette = [[0, 0, 0]].concat(rgbPalette);
  var index = applyPalette(rgba, rgbPalette, "rgb565");
  var pixels = width * height;
  for (var p = 0, q = 0; p < pixels; p++, q += 4) {
    if (rgba[q + 3] < 128) {
      index[p] = 0;
    } else {
      index[p] = index[p] + 1;
    }
  }
  gif.writeFrame(index, width, height, {
    palette: palette,
    transparent: true,
    transparentIndex: 0,
    dispose: 2,
    delay: 20,
    repeat: 0
  });
}

export async function exportGif(result, options) {
  options = options || {};
  var onProgress = options.onProgress || function () {};
  var frameCount = options.frameCount || 100;
  var data = JSON.parse(JSON.stringify(result.data));
  var nativeW = result.nativeW || data.w;
  var nativeH = result.nativeH || data.h;
  var outW = result.outW || nativeW;
  var outH = result.outH || nativeH;

  if (!window.lottie) throw new Error("Lottie 播放器尚未加载");

  var stage = document.createElement("div");
  stage.style.cssText =
    "position:fixed;left:-10000px;top:-10000px;width:" + nativeW + "px;height:" + nativeH + "px;pointer-events:none;";
  document.body.appendChild(stage);

  var anim = null;
  try {
    anim = window.lottie.loadAnimation({
      container: stage,
      renderer: "svg",
      loop: false,
      autoplay: false,
      animationData: data,
      rendererSettings: { preserveAspectRatio: "xMidYMid meet", progressiveLoad: false }
    });
    await waitForLottie(anim);
    var svg = stage.querySelector("svg");
    if (!svg) throw new Error("Lottie 未生成 SVG");

    var canvas = document.createElement("canvas");
    canvas.width = outW;
    canvas.height = outH;
    var ctx = canvas.getContext("2d", { alpha: true });
    if (!ctx) throw new Error("浏览器不支持 Canvas");

    var scale = Math.min(outW / nativeW, outH / nativeH);
    var drawW = nativeW * scale;
    var drawH = nativeH * scale;
    var drawX = (outW - drawW) / 2;
    var drawY = (outH - drawH) / 2;
    var totalFrames = anim.totalFrames || (data.op - data.ip) || 120;

    var gif = GIFEncoder();
    for (var i = 0; i < frameCount; i++) {
      anim.goToAndStop((i * totalFrames) / frameCount, true);
      var text = serializeFrame(svg, nativeW, nativeH);
      var img = await loadSvgImage(text);
      ctx.clearRect(0, 0, outW, outH);
      ctx.drawImage(img, drawX, drawY, drawW, drawH);
      writeGifFrame(gif, ctx, outW, outH);
      onProgress((i + 1) / frameCount, i + 1, frameCount);
      // 让出线程，避免导出时把页面卡死
      await new Promise(function (resolve) {
        setTimeout(resolve, 0);
      });
    }
    gif.finish();
    return new Blob([gif.bytes()], { type: "image/gif" });
  } finally {
    if (anim) anim.destroy();
    stage.remove();
  }
}
