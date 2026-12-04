/** Thermal source time plus offset maps to the RGB mission timeline. */
export function sourceTimes(missionTime: number, thermalOffset: number) {
  const rgb = Math.max(0, thermalOffset, missionTime);
  return { rgb, thermal: rgb - thermalOffset };
}

export function videoCorrection(rgb: number, thermal: number, offset: number, speed: number, sinceSeek: number) {
  const error = thermal + offset - rgb;
  const magnitude = Math.abs(error);
  if (magnitude > 0.3 && sinceSeek >= 1.5) {
    return { error, seek: rgb - offset, rate: speed };
  }
  return { error, seek: null, rate: magnitude <= 0.06 ? speed : speed * (error > 0 ? 0.95 : 1.05) };
}
