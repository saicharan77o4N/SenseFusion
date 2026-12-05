import { createContext, useContext, useEffect, useState } from 'react';

export const Presentation = createContext<Map<string, unknown> | null>(null);

export function usePresentation<T>(key: string, initial: T) {
  const preferences = useContext(Presentation);
  const [value, setValue] = useState<T>(() => preferences?.has(key) ? preferences.get(key) as T : initial);
  useEffect(() => { preferences?.set(key, value); }, [key, preferences, value]);
  return [value, setValue] as const;
}
