import { useState } from 'react';
import { api, duration } from './api';
import { playbackSession } from './playback';

const title = 'New Mission';

export function ImportMission({ disabled, onCreated }: { disabled: boolean; onCreated(id: string): void }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [failed, setFailed] = useState(false);
  return <div className="import-mission">
    <button type="button" disabled={disabled || busy} aria-expanded={open} onClick={() => setOpen(!open)}>{title}</button>
    {open && <form aria-labelledby="new-mission-heading" onSubmit={async event => {
      event.preventDefault();
      const values = new FormData(event.currentTarget);
      const file = values.get('recording');
      if (!(file instanceof File) || !file.size) return;
      setBusy(true);
      setMessage('Validating recording…');
      setFailed(false);
      try {
        const mission = await api.importMission(String(values.get('name')), file);
        await playbackSession.refreshCatalog();
        onCreated(mission.id);
        setMessage(`Ready · ${duration(mission.duration)} · recorded RGB`);
        setOpen(false);
      } catch (error) {
        setFailed(true);
        setMessage(error instanceof Error ? error.message : 'Import failed');
      } finally { setBusy(false); }
    }}>
      <h2 id="new-mission-heading">{title}</h2>
      <label>Mission name <input name="name" maxLength={64} required disabled={busy} /></label>
      <label>RGB recording <input name="recording" type="file" accept="video/mp4,.mp4" required disabled={busy} /></label>
      <small>Local MP4 RGB only. Thermal, navigation and other inputs are unconfigured.</small>
      <div><button className="primary" type="submit" disabled={disabled || busy}>Validate &amp; Create Mission</button>{' '}
        <button type="button" disabled={busy} onClick={() => { setOpen(false); setMessage(''); }}>Cancel</button></div>
    </form>}
    {message && <small role={failed ? 'alert' : 'status'}>{message}</small>}
  </div>;
}
