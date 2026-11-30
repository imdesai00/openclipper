import { Component, OnDestroy, computed, inject, signal, viewChild } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, RouterLink } from '@angular/router';

import { errorMessage } from '../../core/api';
import { AuthService } from '../../core/auth.service';
import { LiveApi } from '../../core/live-api.service';
import { MediaApi } from '../../core/media-api.service';
import { LiveCut, LiveLine, LiveSession, Project } from '../../core/models';
import { ConfirmDialogComponent } from '../../shared/confirm-dialog.component';
import { STATUS_TEXT, clock } from './format';

const PRESETS = [
  { seconds: 30, label: 'Last 30 seconds' },
  { seconds: 60, label: 'Last minute' },
  { seconds: 120, label: 'Last 2 minutes' },
  { seconds: 300, label: 'Last 5 minutes' },
];

interface Made {
  sourceId: string;
  title: string;
  seconds: number;
  note: string;
}

@Component({
  selector: 'app-live-monitor-page',
  imports: [FormsModule, RouterLink, ConfirmDialogComponent],
  template: `
    @if (loadError()) {
      <p class="alert-error" role="alert">{{ loadError() }}</p>
    } @else if (session(); as s) {
      @if (project(); as p) {
        <a
          [routerLink]="['/projects', p.id, 'live']"
          class="text-sm text-zinc-600 underline dark:text-zinc-400"
          >{{ p.name }}: Live</a
        >
      }
      <div class="mt-1 flex flex-wrap items-center justify-between gap-3">
        <h1 class="text-2xl font-semibold tracking-tight">{{ s.title }}</h1>
        @if (canWrite() && active()) {
          <button type="button" class="btn btn-secondary" (click)="endDlg().open()">
            End session
          </button>
        }
      </div>

      <p
        class="mt-2 text-sm"
        [class.font-semibold]="s.status === 'live'"
        role="status"
        data-testid="live-status"
        [attr.data-status]="s.status"
      >
        {{ statusText() }}
        @if (s.timeline_ms > 0) {
          · {{ clock(s.timeline_ms) }} recorded · {{ s.buffer.segments }} pieces in the buffer
        }
      </p>
      @if (s.status === 'waiting' && s.kind === 'rtmp') {
        <p class="mt-1 text-sm text-zinc-700 dark:text-zinc-300">
          Start streaming in OBS to <code>{{ s.rtmp_server }}</code> with this session's stream key
          (shown once when the session was created).
        </p>
      }
      @if (s.error) {
        <p class="alert-error mt-2" role="alert">{{ s.error }}</p>
      }
      @if (s.kind === 'link') {
        <p class="mt-1 text-xs text-zinc-600 dark:text-zinc-400">
          Live link: not verified against YouTube.
        </p>
      }

      <div class="mt-6 grid gap-6 lg:grid-cols-2">
        <section class="card" aria-labelledby="cut-h">
          <h2 id="cut-h" class="text-base font-semibold">Cut a clip from the recording</h2>
          <p class="mt-1 text-sm text-zinc-700 dark:text-zinc-300">
            This makes a normal video in your project. The stream keeps recording. The buffer holds
            the last {{ s.window_minutes }} minutes.
          </p>
          @if (cutError()) {
            <p class="alert-error mt-2" role="alert">{{ cutError() }}</p>
          }
          @if (canWrite() && s.buffer.segments > 0) {
            <div class="mt-3 flex flex-wrap gap-2">
              @for (pr of presets; track pr.seconds) {
                <button
                  type="button"
                  class="btn btn-secondary"
                  [disabled]="busy()"
                  (click)="cut(pr.seconds)"
                >
                  {{ pr.label }}
                </button>
              }
            </div>
            <div class="mt-3 flex items-end gap-2">
              <div>
                <label class="label" for="c-sec">Or the last (seconds)</label>
                <input
                  id="c-sec"
                  class="input w-28"
                  type="number"
                  min="1"
                  max="1800"
                  [ngModel]="custom()"
                  (ngModelChange)="custom.set($event)"
                />
              </div>
              <button
                type="button"
                class="btn btn-primary"
                [disabled]="busy()"
                (click)="cut(custom())"
              >
                Cut
              </button>
            </div>
          } @else {
            <p class="mt-3 text-sm">Nothing is recorded yet.</p>
          }
          @if (made().length) {
            <h3 class="mt-4 text-sm font-semibold">Clips cut in this visit</h3>
            <ul class="mt-1 space-y-1 text-sm" data-testid="cuts">
              @for (m of made(); track m.sourceId) {
                <li>
                  <a [routerLink]="['/sources', m.sourceId]" class="underline">{{ m.title }}</a>
                  ({{ m.seconds }} s){{ m.note }}
                </li>
              }
            </ul>
          }
        </section>

        <section class="card" aria-labelledby="tr-h">
          <h2 id="tr-h" class="text-base font-semibold">Live transcript</h2>
          @if (s.transcript_note) {
            <p class="mt-1 text-sm text-zinc-700 dark:text-zinc-300" role="status">
              {{ s.transcript_note }}
            </p>
          }
          <div
            class="mt-2 max-h-96 overflow-y-auto text-sm"
            tabindex="0"
            aria-label="Live transcript"
            data-testid="live-transcript"
          >
            @for (l of lines(); track l.start_ms) {
              <p class="py-0.5">
                <span class="text-xs text-zinc-600 dark:text-zinc-400">{{
                  clock(l.start_ms)
                }}</span>
                {{ l.text }}
              </p>
            } @empty {
              <p class="text-zinc-700 dark:text-zinc-300">Nothing transcribed yet.</p>
            }
          </div>
          <p class="mt-2 text-xs text-zinc-600 dark:text-zinc-400">
            A small, fast speech model keeps up with real time, so expect mistakes. Cut a clip to
            get the full-quality transcript of just that part.
          </p>
        </section>
      </div>

      @if (canWrite()) {
        <app-confirm-dialog
          #endDialog
          heading="End this live session?"
          message="Recording stops. You can still cut clips from the buffer until it is deleted."
          actionLabel="End session"
          (confirmed)="endNow()"
        />
      }
    }
  `,
})
export class LiveMonitorPage implements OnDestroy {
  private readonly route = inject(ActivatedRoute);
  private readonly api = inject(LiveApi);
  private readonly media = inject(MediaApi);
  private readonly auth = inject(AuthService);

  readonly session = signal<LiveSession | null>(null);
  readonly project = signal<Project | null>(null);
  readonly lines = signal<LiveLine[]>([]);
  readonly made = signal<Made[]>([]);
  readonly loadError = signal('');
  readonly cutError = signal('');
  readonly busy = signal(false);
  readonly custom = signal(45);
  readonly presets = PRESETS;
  readonly clock = clock;
  readonly endDlg = viewChild.required<ConfirmDialogComponent>('endDialog');

  readonly active = computed(() => {
    const st = this.session()?.status;
    return st === 'waiting' || st === 'live' || st === 'reconnecting';
  });
  readonly canWrite = computed(() => {
    const p = this.project();
    return !!p && p.my_role !== 'viewer' && this.auth.user()?.role !== 'viewer';
  });
  readonly statusText = computed(() => {
    const st = this.session()?.status ?? '';
    return STATUS_TEXT[st] ?? st;
  });
  private timer: ReturnType<typeof setInterval> | null = null;

  constructor() {
    void this.load();
    this.timer = setInterval(() => void this.poll(), 2000);
  }

  ngOnDestroy(): void {
    if (this.timer) clearInterval(this.timer);
  }

  private get id(): string {
    return this.route.snapshot.paramMap.get('id') ?? '';
  }

  private async load(): Promise<void> {
    try {
      const s = await this.api.get(this.id);
      this.session.set(s);
      this.project.set(await this.media.getProject(s.project_id));
      await this.pullTranscript();
    } catch (e) {
      this.loadError.set(errorMessage(e));
    }
  }

  private async poll(): Promise<void> {
    if (!this.session()) return;
    try {
      this.session.set(await this.api.get(this.id));
      await this.pullTranscript();
    } catch {
      /* the next tick tries again */
    }
  }

  private async pullTranscript(): Promise<void> {
    const have = this.lines();
    const after = have.length ? have[have.length - 1].start_ms : 0;
    const more = (await this.api.transcript(this.id, after)).segments;
    if (more.length) this.lines.set([...have, ...more]);
  }

  async endNow(): Promise<void> {
    try {
      this.session.set(await this.api.end(this.id));
      this.endDlg().close();
    } catch (e) {
      this.cutError.set(errorMessage(e));
    }
  }

  async cut(seconds: number): Promise<void> {
    this.busy.set(true);
    this.cutError.set('');
    try {
      const s = this.session()!;
      const r: LiveCut = await this.api.cut(this.id, {
        last_seconds: Math.round(Number(seconds)),
        title: `${s.title}, ${clock(s.timeline_ms)}`,
      });
      const note =
        r.range.gaps_ms > 0
          ? ` (the stream dropped for ${Math.round(r.range.gaps_ms / 1000)} s inside this range)`
          : '';
      this.made.update((m) => [
        ...m,
        {
          sourceId: r.source_id,
          title: `${s.title}, ${clock(r.range.start_ms)}`,
          seconds: Math.round(r.range.duration_ms / 1000),
          note,
        },
      ]);
    } catch (e) {
      this.cutError.set(errorMessage(e));
    } finally {
      this.busy.set(false);
    }
  }
}
