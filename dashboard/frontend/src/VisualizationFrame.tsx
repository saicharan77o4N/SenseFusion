import { createContext, useContext, useEffect, useId, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { Maximize, Minimize } from 'lucide-react';
import { MissionToolbar } from './MissionToolbar';
import { enterVisualization, exitVisualization } from './fullscreen.ts';

const Expanded = createContext(false);
export const FullscreenTracker = createContext<((delta: number) => void) | null>(null);
const focusable = 'button:not(:disabled), select:not(:disabled), input:not(:disabled), a[href], summary, [tabindex="0"]';

export function VisualizationFrame({ title, children, className = '', tools, expandedTools }: {
  title: string; children: ReactNode; className?: string; tools?: ReactNode; expandedTools?: ReactNode;
}) {
  const id = useId();
  const insideFullscreen = useContext(Expanded);
  const trackFullscreen = useContext(FullscreenTracker);
  const frame = useRef<HTMLElement>(null);
  const toggle = useRef<HTMLButtonElement>(null);
  const previous = useRef<HTMLElement | null>(null);
  const [mode, setMode] = useState<'inline' | 'native' | 'maximized'>('inline');
  const modeRef = useRef(mode);
  modeRef.current = mode;
  const expanded = mode !== 'inline';
  const close = () => exitVisualization(document.fullscreenElement === frame.current,
    () => document.exitFullscreen(), () => setMode('inline'));
  async function open() {
    const element = frame.current;
    if (!element) return;
    previous.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const mode = await enterVisualization(typeof element.requestFullscreen === 'function' && document.fullscreenEnabled
      ? () => element.requestFullscreen() : null, () => document.fullscreenElement === element);
    if (frame.current === element) setMode(mode);
  }
  useEffect(() => {
    const changed = () => {
      if (document.fullscreenElement === frame.current) setMode('native');
      else setMode(value => value === 'native' ? 'inline' : value);
    };
    document.addEventListener('fullscreenchange', changed);
    return () => document.removeEventListener('fullscreenchange', changed);
  }, []);
  useEffect(() => {
    if (!expanded || !trackFullscreen) return;
    trackFullscreen(1);
    return () => trackFullscreen(-1);
  }, [expanded, trackFullscreen]);
  useEffect(() => {
    if (!expanded) return;
    const element = frame.current!;
    toggle.current?.focus();
    const overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const keys = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && modeRef.current === 'maximized') {
        event.preventDefault();
        setMode('inline');
      }
      if (event.key !== 'Tab') return;
      const nodes = [...element.querySelectorAll<HTMLElement>(focusable)].filter(node => node.getClientRects().length > 0);
      if (nodes.length === 0) return;
      const first = nodes[0], last = nodes[nodes.length - 1];
      if (!element.contains(document.activeElement) || (event.shiftKey ? document.activeElement === first : document.activeElement === last)) {
        event.preventDefault();
        (event.shiftKey ? last : first).focus();
      }
    };
    document.addEventListener('keydown', keys);
    return () => {
      document.removeEventListener('keydown', keys);
      document.body.style.overflow = overflow;
      if (document.fullscreenElement === element) void document.exitFullscreen();
      previous.current?.focus({ preventScroll: true });
    };
  }, [expanded]);
  return <section ref={frame} className={`visualization-frame ${className} ${expanded ? 'expanded-visual' : ''} ${mode}`}
    aria-labelledby={id} role={expanded ? 'dialog' : undefined} aria-modal={expanded || undefined}>
    <div className="visualization-heading">
      <h3 id={id}>{title}</h3>
      <div className="visualization-tools">{tools}{expanded && expandedTools}
        {!insideFullscreen && <button type="button" ref={toggle} aria-label={expanded ? 'Exit fullscreen' : 'Fullscreen ' + title}
          onClick={() => expanded ? close() : void open()}>
          {expanded ? <Minimize /> : <Maximize />}{expanded ? 'Exit fullscreen' : 'Fullscreen'}
        </button>}
      </div>
    </div>
    {expanded && <MissionToolbar variant="fullscreen" keyboard />}
    <Expanded.Provider value={expanded || insideFullscreen}>{children}</Expanded.Provider>
  </section>;
}
