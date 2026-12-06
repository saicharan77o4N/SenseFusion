import { active, api, currentAssessment, initializationApi, pollDelay, RejectedCommand } from './api.ts';
import type { Command, Mission, Playback, SensorAction, SensorCommand, Snapshot } from './api.ts';
import { appendPose, collectScans, mayKeepScan, sameFrame } from './spatial.ts';
import type { ScanHistory, SpatialHistory } from './spatial.ts';
import { addPoint } from './chartHistory.ts';
import type { History } from './chartHistory.ts';
import { beginStartup, observeStartup } from './startup.ts';
import type { Initialization } from './startup.ts';

type Job = Command | { action: 'connect' } | { action: 'refresh_cameras' } | { action: 'inspect' };
type PlaybackTransport = Pick<typeof api, 'catalog' | 'status' | 'command' | 'inspect' | 'sensorHistory'>;
export type View = Snapshot & {
  missions: Mission[];
  connection: 'connecting' | 'online' | 'offline';
  pending: Job['action'] | null;
  queued: boolean;
  suspended: boolean;
  evidenceVideo: boolean;
  message: string | null;
  incidentReport: Snapshot['assessment'];
  inspection: Awaited<ReturnType<typeof api.inspect>>;
  mapReport: Snapshot['assessment'];
  mapHistory: SpatialHistory | null;
  scanHistory: ScanHistory | null;
  chartHistory: History | null;
  startup: Initialization;
  pollTimings: number[];
  assessmentFeedback: { state: 'pending' | 'error' | 'success'; message: string } | null;
  sensorFeedback: { state: 'pending' | 'error' | 'success'; message: string } | null;
};

const browserTimers = {
  set: (callback: () => void, ms: number) => window.setTimeout(callback, ms),
  clear: (timer: number) => window.clearTimeout(timer),
};

function assessmentKey(snapshot: Snapshot) {
  const p = snapshot.playback;
  return JSON.stringify([p?.runtime.mission?.mission_id, p?.runtime.mission?.clock_id,
    p?.runtime.last_timestamp_ns, p?.assessment_revision]);
}

function matchingSensorAction(job: SensorCommand, identity: Playback['runtime']['mission'], receipt?: SensorAction | null) {
  return identity?.mission_id === job.mission_id && identity.clock_id === job.clock_id &&
    receipt?.command_id === job.command_id && receipt.revision === job.expected_revision + 1 &&
    receipt.operation === job.operation ? receipt : null;
}

function sensorFeedback(receipt: SensorAction): NonNullable<View['sensorFeedback']> {
  const messages = { pending: 'Sensor command accepted. Check the sensor state or action history for application.',
    applied: 'The command applied to a published decision.', no_change: 'Accepted. The requested override state already matches.',
    superseded: 'A newer command superseded this request.', not_applied: 'The mission ended before this command applied.' };
  return { state: 'success', message: messages[receipt.status] };
}

export class PlaybackSession {
  private view: View = { selected: null, playback: null, assessment: null, assessmentError: null,
    cameras: null, visualization: null, missions: [],
    connection: 'connecting', pending: null, queued: false, suspended: false, evidenceVideo: false, message: null,
    incidentReport: null, inspection: null, mapReport: null, mapHistory: null, scanHistory: null,
    chartHistory: null, startup: null, pollTimings: [], assessmentFeedback: null, sensorFeedback: null };
  private readonly listeners = new Set<() => void>();
  private timer: number | undefined;
  private next: Job | null = null;
  private attemptedAssessment: string | null = null;
  private readonly transport: PlaybackTransport;
  private readonly timers: typeof browserTimers;
  private mediaVisible = true;
  private readonly startupTransport?: typeof initializationApi;

  constructor(transport: PlaybackTransport = api, timers = browserTimers, startup = transport === api ? initializationApi : undefined) {
    this.transport = transport;
    this.timers = timers;
    this.startupTransport = startup;
  }

  readonly snapshot = () => this.view;

  async refreshCatalog() { this.update({ missions: await this.transport.catalog() }); }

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
        this.update({ queued: true, ...(job.action === 'assess' && job.force
          ? { assessmentFeedback: { state: 'pending', message: 'Assessment queued…' } } : {}),
          ...(job.action === 'sensor_override'
            ? { sensorFeedback: { state: 'pending', message: 'Sensor command queued…' } } : {}) });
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
    if (enabled && this.mediaVisible && (this.view.selected === 'fire' || this.view.selected === 'ignite') && active(this.view.playback)) {
      this.send({ action: 'refresh_cameras' });
    }
  }

  setMediaVisible(visible: boolean) {
    if (this.mediaVisible === visible) return;
    this.mediaVisible = visible;
    if (!visible && this.view.cameras) this.update({ cameras: null });
    if (visible && this.cameraRequests() &&
        (active(this.view.playback) || (this.view.selected === 'ignite' && this.view.playback?.runtime.state === 'completed'))) {
      this.send({ action: 'refresh_cameras' });
    }
  }

  private cameraRequests(selected = this.view.selected) {
    return this.mediaVisible && (this.view.evidenceVideo || selected === 'ignite' || !!selected?.startsWith('import_'));
  }

  private update(change: Partial<View>) {
    this.view = { ...this.view, ...change };
    this.listeners.forEach(listener => listener());
  }

  private accept(snapshot: Snapshot, replaceAssessment: boolean, pollTiming?: number, jumped = false) {
    const previous = this.view.playback?.runtime.mission;
    const next = snapshot.playback?.runtime.mission;
    const changed = jumped || previous?.clock_id !== next?.clock_id || previous?.mission_id !== next?.mission_id;
    if (changed) this.attemptedAssessment = null;
    const candidate = snapshot.assessment ?? (changed || replaceAssessment ? null : this.view.assessment);
    const report = currentAssessment(candidate, snapshot.playback);
    const live = active(snapshot.playback) && snapshot.playback?.runtime.hasCurrent;
    const inspection = this.view.inspection;
    const visual = snapshot.visualization;
    const nav = visual?.navigation;
    const sample = visual?.decision_timestamp_ns;
    const lastMap = this.view.mapReport;
    const oldMap = lastMap?.spatial;
    const newTick = this.view.visualization?.decision_timestamp_ns !== sample;
    const mapHistory = live && visual ? appendPose(changed ? null : this.view.mapHistory,
      JSON.stringify([visual.mission_id, visual.clock_id]), visual.decision_timestamp_ns, nav ?? null)
      : !changed && snapshot.playback?.runtime.state === 'completed' && visual ? this.view.mapHistory : null;
    const scanHistory = live && visual && nav ? collectScans(changed ? null : this.view.scanHistory, visual.clock_id,
      visual.decision_timestamp_ns, nav, report?.spatial?.cloud ?? null) : null;
    const elapsed = snapshot.playback?.runtime.elapsed_ns;
    const previousChart = changed ? null : this.view.chartHistory;
    const chartHistory = visual && elapsed != null ? addPoint(previousChart, visual, elapsed) : previousChart;
    const keepMap = !changed && live && oldMap && nav && sample && lastMap &&
      (!newTick || nav.continuity || oldMap.cloud?.local) &&
      ((oldMap.cloud && mayKeepScan(lastMap.timestamp_ns, sample, nav, oldMap.cloud.reference, oldMap.cloud.local)) ||
        (sameFrame(oldMap.reference, nav.reference) && BigInt(sample) - BigInt(lastMap.timestamp_ns) <= 1_200_000_000n));
    const scenarioOnly = !changed && live && lastMap && oldMap?.scenario ? { ...lastMap, spatial: {
      ...oldMap, reference: null, cloud: null, coverage: null, routes: [], trajectory: [], zones: [], alternative: null } } : null;
    this.update({ ...snapshot, cameras: this.cameraRequests(snapshot.selected) ? snapshot.cameras : null,
      assessment: report,
      sensorFeedback: changed ? null : this.view.sensorFeedback,
      assessmentFeedback: changed || !live || (newTick && this.view.assessmentFeedback?.state !== 'pending')
        ? null : this.view.assessmentFeedback,
      incidentReport: live ? (report?.incidents ? report : changed ? null : this.view.incidentReport) : null,
      mapReport: live ? report?.spatial ? report : keepMap ? lastMap : scenarioOnly : null,
      mapHistory, scanHistory, chartHistory,
      pollTimings: changed ? [] : pollTiming === undefined ? this.view.pollTimings : [...this.view.pollTimings.slice(-119), pollTiming],
      inspection: live && !changed && inspection?.timestamp === snapshot.playback?.runtime.last_timestamp_ns
        ? inspection : null });
  }

  private async followStartup(initial: Initialization) {
    const transport = this.startupTransport!;
    return observeStartup(transport.status, initial, startup => this.update({ startup }),
      () => new Promise<void>(resolve => this.timers.set(resolve, 350)));
  }

  private async run(job: Job) {
    const manualAssessment = job.action === 'assess' && job.force === true;
    this.update({ pending: job.action, message: null, ...(manualAssessment
      ? { assessmentFeedback: { state: 'pending', message: 'Assessing the published decision…' } } : {}),
      ...(job.action === 'sensor_override'
        ? { sensorFeedback: { state: 'pending', message: 'Sending sensor command…' } } : {}) });
    try {
      if (job.action === 'connect') {
        const missions = await this.transport.catalog();
        if (this.startupTransport) {
          const ticket = await this.startupTransport.status();
          if (ticket?.state === 'loading') await this.followStartup(ticket);
        }
        const snapshot = await this.transport.status(this.cameraRequests());
        this.accept(snapshot, true);
        this.update({ missions, connection: 'online', suspended: snapshot.playback?.runtime.state === 'running' });
      } else if ((job.action === 'start' || job.action === 'restart' || job.action === 'seek') && this.startupTransport) {
        this.update({ startup: null });
        const clock = this.view.playback?.runtime.mission?.clock_id ?? null;
        const started = await beginStartup(this.startupTransport, job, crypto.randomUUID(), clock);
        if (!started) throw new Error('The server returned no initialization receipt.');
        const result = await this.followStartup(started);
        this.accept(await this.transport.status(this.cameraRequests()), true, undefined, job.action === 'seek');
        this.update({ suspended: result?.state !== 'ready', message: result?.error ?? null });
      } else if (job.action === 'refresh_cameras') {
        this.accept(await this.transport.status(this.cameraRequests()), false);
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
        const requestedKey = assessmentKey(this.view);
        const began = performance.now();
        const snapshot = await this.transport.command(job, this.cameraRequests());
        const pollTiming = job.action === 'poll' ? performance.now() - began : undefined;
        const matching = currentAssessment(snapshot.assessment, snapshot.playback);
        const report = manualAssessment && requestedKey !== assessmentKey(snapshot) ? null : matching;
        this.accept(job.action === 'assess' ? { ...snapshot, assessment: report } : snapshot, job.action === 'seek', pollTiming, job.action === 'seek');
        if (job.action === 'sensor_override') {
          const receipt = matchingSensorAction(job, snapshot.playback?.runtime.mission ?? null, snapshot.playback?.sensor_action);
          if (!receipt) throw new Error('The command response has no matching receipt.');
          this.update({ sensorFeedback: sensorFeedback(receipt) });
        }
        if (manualAssessment) this.update({ assessmentFeedback: report
          ? { state: 'success', message: 'Assessment updated for this decision.' }
          : { state: 'error', message: snapshot.assessmentError ?? 'The assessment did not match the requested mission decision.' } });
        if (['start', 'resume', 'restart'].includes(job.action)) this.update({ suspended: false });
      }
    } catch (error) {
      this.next = null;
      this.attemptedAssessment = null;
      const detail = error instanceof Error ? error.message : 'Request failed.';
      if (job.action === 'sensor_override') {
        await this.reconcileSensorCommand(job, error, detail);
        return;
      }
      if (job.action === 'connect') {
        this.update({ connection: 'offline', selected: null, playback: null, assessment: null, cameras: null, visualization: null,
          incidentReport: null, inspection: null, mapReport: null, mapHistory: null, assessmentFeedback: null,
          suspended: true, message: detail });
      } else {
        const outcome = job.action === 'refresh_cameras' ? 'Camera refresh failed.' : job.action === 'inspect' ? 'Evidence read failed.'
          : error instanceof RejectedCommand ? 'Command rejected.' : 'Command outcome uncertain.';
        const message = `${outcome} ${detail}`;
        this.update({ connection: 'connecting', selected: null, playback: null, assessment: null, cameras: null, visualization: null,
          incidentReport: null, inspection: null, mapReport: null, mapHistory: null,
          suspended: true, message });
        try {
          if (this.startupTransport) {
            const status = await this.startupTransport.status();
            if (status?.state === 'loading') await this.followStartup(status);
          }
          this.accept(await this.transport.status(this.cameraRequests()), true);
          this.update({ connection: 'online', message: `${message} Current status checked.` });
        } catch {
          this.update({ connection: 'offline', message: `${message} Reconnect to check mission state.` });
        }
        if (manualAssessment) this.update({ assessmentFeedback: { state: 'error', message: detail } });
      }
    } finally {
      const next = this.next;
      this.next = null;
      this.update({ pending: null, queued: false });
      if (next) this.send(next);
      else this.schedule();
    }
  }

  private async reconcileSensorCommand(job: SensorCommand, error: unknown, detail: string) {
    const rejected = error instanceof RejectedCommand;
    const message = rejected ? detail : `Command outcome uncertain. ${detail}`;
    try {
      this.accept(await this.transport.status(this.cameraRequests()), false);
    } catch {
      this.update({ connection: 'offline', suspended: true, assessment: null, incidentReport: null,
        mapReport: null, mapHistory: null, cameras: null, visualization: null, inspection: null,
        sensorFeedback: { state: 'error', message: `${message} Reconnect to check the mission state.` } });
      return;
    }
    if (!rejected) {
      try {
        const history = await this.transport.sensorHistory();
        const receipt = matchingSensorAction(job, history.mission, history.actions.find(a => a.command_id === job.command_id));
        if (receipt && history.history_version > (this.view.playback?.sensor_controls?.history_version ?? 0)) {
          this.accept(await this.transport.status(this.cameraRequests()), false);
        }
        const live = this.view.playback?.runtime.mission;
        if (receipt && live?.clock_id === history.mission?.clock_id) {
          this.update({ sensorFeedback: sensorFeedback(receipt) });
          return;
        }
      } catch {
        // Status still depicts the latest confirmed published decision.
      }
    }
    this.update({ sensorFeedback: { state: 'error', message } });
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
