// Run with Electron, not Node: tests the real platform image decoder.
const { app, nativeImage } = require('electron');
if (process.platform === 'darwin') app.setActivationPolicy('prohibited');
const assert = require('node:assert/strict');
const { trayIcon } = require('../electron/tray-icon.cjs');
app.whenReady().then(() => {
  const image = trayIcon(nativeImage);
  assert.equal(image.isEmpty(), false);
  assert.deepEqual(image.getSize(), { width: 18, height: 18 });
  assert.deepEqual(image.getScaleFactors(), [1, 2]);
  assert.equal(image.isTemplateImage(), true);
  for (const scaleFactor of [1, 2]) {
    const bitmap = image.toBitmap({ scaleFactor });
    assert.ok(bitmap.some((value, index) => index % 4 === 3 && value > 0));
    assert.ok(bitmap.some((value, index) => index % 4 === 3 && value === 0));
  }
  console.log('Native menu-bar icon passed: 18pt, 1x/2x, non-empty alpha mask');
  app.quit();
}).catch(error => { console.error(error); app.exit(1); });
