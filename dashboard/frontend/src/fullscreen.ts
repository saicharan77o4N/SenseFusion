export async function enterVisualization(request: (() => Promise<void>) | null, active: () => boolean, timeoutMs = 400) {
  if (request) {
    let timer: ReturnType<typeof setTimeout> | undefined;
    try {
      await Promise.race([
        request(),
        new Promise<void>((_, reject) => { timer = setTimeout(() => reject(new Error('timeout')), timeoutMs); }),
      ]);
      if (active()) return 'native' as const;
    } catch {
      // The existing panel remains available in the maximized fallback.
    } finally {
      if (timer !== undefined) clearTimeout(timer);
    }
  }
  return 'maximized' as const;
}

export function exitVisualization(native: boolean, exit: () => Promise<void>, restore: () => void) {
  if (native) void exit().catch(restore);
  else restore();
}
