// The camera button's shrink: only the arithmetic runs under Node; the canvas
// half is checked in the browser.

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { EDGE, fitWithin } from "../../web/m/photo.js";

describe("shrinking a meal photo", () => {
  it("brings the long edge down to 1024 and keeps the shape", () => {
    assert.equal(EDGE, 1024);
    assert.deepEqual(fitWithin(4032, 3024), { width: 1024, height: 768 });
    assert.deepEqual(fitWithin(3024, 4032), { width: 768, height: 1024 });
  });

  it("never enlarges a small one", () => {
    assert.deepEqual(fitWithin(640, 480), { width: 640, height: 480 });
  });
});
