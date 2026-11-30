// NativeImage does not decode SVG data URLs. Draw a template alpha mask at
// both menu-bar resolutions; transparent cutouts remain legible in light/dark.
function trayIcon(nativeImage) {
  const icon = nativeImage.createEmpty();
  for (const scale of [1, 2]) {
    const size = 18 * scale;
    const pixels = Buffer.alloc(size * size * 4);
    for (let y = 0; y < size; y++) {
      for (let x = 0; x < size; x++) {
        const px = (x + 0.5) / scale;
        const py = (y + 0.5) / scale;
        const frame = px >= 2 && px < 16 && py >= 3 && py < 15 &&
          (px < 3.5 || px >= 14.5 || py < 4.5 || py >= 13.5);
        const play = px >= 7 && px < 12 && Math.abs(py - 9) < (12 - px) * 0.65;
        if (frame || play) pixels[(y * size + x) * 4 + 3] = 255;
      }
    }
    const bitmap = nativeImage.createFromBitmap(pixels, { width: size, height: size });
    icon.addRepresentation({ scaleFactor: scale, buffer: bitmap.toPNG() });
  }
  if (icon.isEmpty()) throw new Error('Unable to create menu-bar icon');
  icon.setTemplateImage(true);
  return icon;
}

module.exports = { trayIcon };
