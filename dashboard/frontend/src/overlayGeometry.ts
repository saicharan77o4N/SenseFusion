export function displayBounds(bounds: [number, number, number, number], originalWidth: number,
  originalHeight: number, displayWidth: number, displayHeight: number) {
  const clamp = (value: number, size: number) => Math.max(0, Math.min(size, value));
  const left = clamp(bounds[0], originalWidth) / originalWidth * displayWidth;
  const right = clamp(bounds[2], originalWidth) / originalWidth * displayWidth;
  const top = clamp(bounds[1], originalHeight) / originalHeight * displayHeight;
  const bottom = clamp(bounds[3], originalHeight) / originalHeight * displayHeight;
  return right > left && bottom > top ? { x: left, y: top, width: right - left, height: bottom - top } : null;
}
