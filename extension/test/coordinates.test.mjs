import test from "node:test";
import assert from "node:assert/strict";
import "../src/lib/coordinates.js";

const coordinates = globalThis.PrivVisionCoordinates;

test("page boxes account for scroll, DPR, and iframe offsets", () => {
  assert.deepEqual(
    coordinates.pageBoxToScreenshot(
      { x: 130, y: 220, w: 40, h: 12 },
      2,
      { x: 100, y: 200 },
      { x: 15, y: 8 },
    ),
    { x: 90, y: 56, w: 80, h: 24 },
  );
});

test("screenshot boxes map back to viewport CSS coordinates", () => {
  assert.deepEqual(
    coordinates.screenshotBoxToViewport(
      { x: 90, y: 56, w: 80, h: 24 },
      2,
      { x: 15, y: 8 },
    ),
    { x: 30, y: 20, w: 40, h: 12 },
  );
});

