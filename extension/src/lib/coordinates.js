(function (root) {
  function pageBoxToScreenshot(box, dpr, scroll = { x: 0, y: 0 }, frameOffset = { x: 0, y: 0 }) {
    return {
      x: (box.x - scroll.x + frameOffset.x) * dpr,
      y: (box.y - scroll.y + frameOffset.y) * dpr,
      w: box.w * dpr,
      h: box.h * dpr,
    };
  }

  function screenshotBoxToViewport(box, dpr, frameOffset = { x: 0, y: 0 }) {
    return {
      x: box.x / dpr - frameOffset.x,
      y: box.y / dpr - frameOffset.y,
      w: box.w / dpr,
      h: box.h / dpr,
    };
  }

  const api = { pageBoxToScreenshot, screenshotBoxToViewport };
  root.PrivVisionCoordinates = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(globalThis);
