import { active, api, currentAssessment, pollDelay, RejectedCommand } from './api.ts';
import type { Command, Mission, Snapshot } from './api.ts';

type Job = Command | { action: 'connect' } | { action: 'refresh_cameras' } | { action: 'inspect' };
type View = Snapshot & {
  missions: Mission[];
  connection: 'connecting' | 'online' | 'offline';
  pending: Job['action'] | null;
  queued: boolean;
  suspended: boolean;
  evidenceVideo: boolean;
  message: string | null;
  incidentReport: Snapshot['assessment'];
  inspection: Awaited<ReturnType<typeof api.inspect>>;
};

const browserTimers = {
  set: (callback: () => void, ms: number) => window.setTimeout(callback, ms),
  clear: (timer: number) => window.clearTimeout(timer),
};

function assessmentKey(snapshot: Snapshot) {
  const p = snapshot.playback;
  return JSON.stringify([p?.runtime.mission?.clock_id, p?.runtime.last_timestamp_ns, p?.assessment_revision]);
}

export class PlaybackSession {
  private view: View = { selected: null, playback: null, assessment: null, cameras: null, visualization: null, missions: [],
    connection: 'connecting', pending: null, queued: false, suspended: false, evidenceVideo: false, message: null,
    incidentReport: null, inspection: null };
  private readonly listeners = new Set<() => void>();
  private timer: number | undefined;
  private next: Job | null = null;
  private attemptedAssessment: string | null = null;
  private readonly transport: typeof api;
  private readonly timers: typeof browserTimers;

  constructor(transport = api, timers = browserTimers) {
    this.transport = transport;
    this.timers = timers;
  }

  readonly snapshot = () => this.view;

  readonly subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    if (this.view.connection === 'connecting' && !this.view.pending) this.send({ action: 'connect' });
    else this.schedule();
    return () => {
      this.listeners.delete(listener);
      if (this.listeners.size === 0) this.cancelTimer();
    };
  };

  send(job: Job) {
    if (this.view.pending) {
      if (!this.next && job.action !== 'connect' && ['poll', 'assess', 'refresh_cameras'].includes(this.view.pending)) {
        this.next = job;
        this.update({ queued: true });
      }
      return;
    }
    if (job.action !== 'connect' && this.view.connection !== 'online') return;
    this.cancelTimer();
    void this.run(job);
  }

  continuePolling() {
    if (this.view.connection === 'online' && !this.view.pending) {
      this.update({ suspended: false, message: null });
      this.schedule();
    }
  }

  setEvidenceVideo(enabled: boolean) {
    this.update({ evidenceVideo: enabled, cameras: null });
    if (enabled && this.view.selected === 'fire' && active(this.view.playback)) {
      this.send({ action: 'refresh_cameras' });
    }
  }

  private update(change: Partial<View>) {
    this.view = { ...this.view, ...change };
    this.listeners.forEach(listener => listener());
  }

  private accept(snapshot: Snapshot, replaceAssessment: boolean) {
    const previous = this.view.playback?.runtime.mission;
    const next = snapshot.playback?.runtime.mission;
    const changed = previous?.clock_id !== next?.clock_id || previous?.mission_id !== next?.mission_id;
    if (changed) this.attemptedAssessment = null;
    const candidate = snapshot.assessment ?? (changed || replaceAssessment ? null : this.view.assessment);
    const report = currentAssessment(candidate, snapshot.playback);
    const live = active(snapshot.playback) && snapshot.playback?.runtime.hasCurrent;
    const inspection = this.view.inspection;
    this.update({ ...snapshot, cameras: this.view.evidenceVideo ? snapshot.cameras : null,
      assessment: report,
      incidentReport: live ? (report?.incidents ? report : changed ? null : this.view.incidentReport) : null,
      inspection: live && !changed && inspection?.timestamp === snapshot.playback?.runtime.last_timestamp_ns
        ? inspection : null });
  }

  private async run(job: Job) {
    this.update({ pending: job.action, message: null });
    try {
      if (job.action === 'connect') {
        const missions = await this.transport.catalog();
        const snapshot = await this.transport.status(this.view.evidenceVideo);
        this.accept(snapshot, true);
        this.update({ missions, connection: 'online', suspended: snapshot.playback?.runtime.state === 'running' });
      } else if (job.action === 'refresh_cameras') {
        this.accept(await this.transport.status(this.view.evidenceVideo), false);
      } else if (job.action === 'inspect') {
        const runtime = this.view.playback?.runtime;
        if (runtime?.state !== 'paused' || !runtime.hasCurrent) return;
        const inspection = await this.transport.inspect();
        if (inspection && inspection.mission.clock_id === runtime.mission?.clock_id &&
            inspection.mission.mission_id === runtime.mission.mission_id && inspection.timestamp === runtime.last_timestamp_ns) {
          this.update({ inspection });
        } else {
          this.update({ inspection: null, message: 'Detailed evidence no longer matches the published decision.' });
        }
      } else {
        if (job.action === 'assess') this.attemptedAssessment = assessmentKey(this.view);
        this.accept(await this.transport.command(job, this.view.evidenceVideo), job.action === 'assess');
        if (['start', 'resume', 'restart'].includes(job.action)) this.update({ suspended: false });
      }
    } catch (error) {
      this.next = null;
      this.attemptedAssessment = null;
      const detail = error instanceof Error ? error.message : 'Request failed.';
      if (job.action === 'connect') {
        this.update({ connection: 'offline', selected: null, playback: null, assessment: null, cameras: null, visualization: null,
          incidentReport: null, inspection: null,
          suspended: true, message: detail });
      } else {
        const outcome = job.action === 'refresh_cameras' ? 'Camera refresh failed.' : job.action === 'inspect' ? 'Evidence read failed.'
          : error instanceof RejectedCommand ? 'Command rejected.' : 'Command outcome uncertain.';
        const message = `${outcome} ${detail}`;
        this.update({ connection: 'connecting', selected: null, playback: null, assessment: null, cameras: null, visualization: null,
          incidentReport: null, inspection: null,
          suspended: true, message });
        try {
          this.accept(await this.transport.status(this.view.evidenceVideo), true);
          this.update({ connection: 'online', message: `${message} Current status checked.` });
        } catch {
          this.update({ connection: 'offline', message: `${message} Reconnect to check mission state.` });
        }
      }
    } finally {
      const next = this.next;
      this.next = null;
      this.update({ pending: null, queued: false });
      if (next) this.send(next);
      else this.schedule();
    }
  }

  private cancelTimer() {
    if (this.timer !== undefined) this.timers.clear(this.timer);
    this.timer = undefined;
  }

  private schedule() {
    if (this.timer !== undefined || !this.listeners.size || this.view.pending ||
        this.view.suspended || this.view.connection !== 'online') return;
    const p = this.view.playback;
    if (!p || !active(p)) return;
    const assess = p.runtime.hasCurrent && !p.runtime.pending_return_control &&
      p.assessment_due && assessmentKey(this.view) !== this.attemptedAssessment;
    const refresh = p.runtime.state === 'paused' ? this.view.cameras?.refresh_after_ns : null;
    if (!assess && !refresh && p.runtime.state !== 'running') return;
    this.timer = this.timers.set(() => {
      this.timer = undefined;
      this.send({ action: assess ? 'assess' : refresh ? 'refresh_cameras' : 'poll' });
    }, assess || (!refresh && p.wait_ns === '0') ? 0 : pollDelay(refresh ?? p.wait_ns));
  }
}

export const playbackSession = new PlaybackSession();
