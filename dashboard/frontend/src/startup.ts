import type { initializationApi, StartCommand } from './api.ts';

export type Initialization = Awaited<ReturnType<typeof initializationApi.status>>;

export async function observeStartup(read: () => Promise<Initialization>, initial: Initialization,
  publish: (status: Initialization) => void, wait: () => Promise<void>) {
  let status = initial;
  const id = status?.id;
  while (status?.id === id && status?.state === 'loading') {
    publish(status);
    await wait();
    status = await read();
  }
  if (id && status?.id !== id) throw new Error('The initialization request changed. Refresh mission status.');
  publish(status);
  return status;
}

export async function beginStartup(transport: typeof initializationApi, job: StartCommand, id: string, clock: string | null) {
  try {
    return await transport.begin(job, id, clock);
  } catch (error) {
    const existing = await transport.status();
    if (existing?.id === id) return existing;
    if (existing?.state === 'loading') throw new Error('Another initialization is in progress.');
    throw error;
  }
}
