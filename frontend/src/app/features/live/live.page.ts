import { Component, OnDestroy, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, RouterLink } from '@angular/router';

import { errorMessage } from '../../core/api';
import { AuthService } from '../../core/auth.service';
import { LiveApi } from '../../core/live-api.service';
import { MediaApi } from '../../core/media-api.service';
import { Features, LiveList, LiveSession, Project } from '../../core/models';
import { STATUS_TEXT, clock } from './format';

@Component({
  selector: 'app-live-page',
  imports: [FormsModule, RouterLink],
  template: `
    @if (loadError()) {
      <p class="alert-error" role="alert">{{ loadError() }}</p>
    } @else if (project(); as p) {
      <a
        [routerLink]="['/projects', p.id]"
        class="text-sm text-zinc-600 underline dark:text-zinc-400"
        >{{ p.name }}</a
      >
      <h1 class="mt-1 text-2xl font-semibold tracking-tight">Live</h1>
      <p class="mt-2 max-w-3xl text-sm text-zinc-700 dark:text-zinc-300">
        Record a live stream while it runs, read the live transcript, and cut a clip out of the last
        few minutes without stopping it. Only the clips you cut are kept as videos. The recording
        itself is a rolling buffer ({{ list().max_sessions }} stream{{
          list().max_sessions === 1 ? '' : 's'
        }}
        at a time) that is deleted a few hours after the stream ends.
      </p>

      @if (!list().service_running) {
        <p class="alert-error mt-4" role="status" data-testid="live-off">
          The live service is not running, so new streams cannot start. Start it with:
          <code>docker compose --profile live up -d</code>
        </p>
      }
      @if (error()) {
        <p class="alert-error mt-3" role="alert">{{ error() }}</p>
      }

      @if (created(); as c) {
        <section class="card mt-6 max-w-3xl" aria-labelledby="key-h" data-testid="stream-key">
          <h2 id="key-h" class="text-base font-semibold">Connect OBS</h2>
          <p class="mt-1 text-sm">
            In OBS: Settings, Stream, Service <strong>Custom…</strong>. Paste these two values. The
            key is shown <strong>once</strong>: copy it now. Set the keyframe interval to 2 seconds.
          </p>
          <dl class="mt-3 grid gap-2 text-sm">
            <dt class="font-medium">Server</dt>
            <dd>
              <code class="break-all" data-testid="obs-server">{{ c.publish!.server }}</code>
            </dd>
            <dt class="font-medium">Stream key</dt>
            <dd>
              <code class="break-all" data-testid="obs-key">{{ c.publish!.stream_key }}</code>
            </dd>
          </dl>
          <p class="mt-2 text-xs text-zinc-600 dark:text-zinc-400">
            This connection is not encrypted. Use it on your own network or through a VPN.
          </p>
          <div class="mt-3 flex gap-2">
            <a [routerLink]="['/live', c.id]" class="btn btn-primary">Open the monitor</a>
            <button type="button" class="btn btn-secondary" (click)="created.set(null)">
              I have copied the key
            </button>
          </div>
        </section>
      }

      @if (canWrite()) {
        <form class="card mt-6 max-w-3xl space-y-3" (ngSubmit)="create()" aria-labelledby="new-h">
          <h2 id="new-h" class="text-base font-semibold">New live session</h2>
          <div>
            <label class="label" for="l-title">Title</label>
            <input
              id="l-title"
              class="input"
              name="title"
              [(ngModel)]="title"
              maxlength="200"
              placeholder="Friday show"
            />
          </div>
          <fieldset>
            <legend class="label">Where the stream comes from</legend>
            <label class="mt-1 flex items-center gap-2 text-sm">
              <input type="radio" name="kind" value="rtmp" [(ngModel)]="kind" />
              My own stream, pushed from OBS or similar
            </label>
            <label class="mt-1 flex items-center gap-2 text-sm">
              <input
                type="radio"
                name="kind"
                value="link"
                [(ngModel)]="kind"
                [disabled]="!ingestOn()"
              />
              A live link
              @if (!ingestOn()) {
                <span class="text-xs text-zinc-600 dark:text-zinc-400"
                  >(an admin must turn on link downloads first)</span
                >
              }
            </label>
          </fieldset>
          @if (kind() === 'link') {
            <div>
              <label class="label" for="l-url">Address of the live stream</label>
              <input id="l-url" class="input" name="url" [(ngModel)]="url" type="url" />
            </div>
            <label class="flex items-start gap-2 text-sm">
              <input type="checkbox" name="att" [(ngModel)]="attested" class="mt-1" />
              I own this stream or have permission to record it.
            </label>
            <p class="text-xs text-zinc-600 dark:text-zinc-400" data-testid="unverified">
              Not verified against YouTube: this has been tested with a local live stream only.
              YouTube changes often, so it may fail. OBS is the reliable way.
            </p>
          }
          <button
            type="submit"
            class="btn btn-primary"
            [disabled]="busy() || !list().service_running"
          >
            Create session
          </button>
        </form>
      }

      <section class="mt-8" aria-labelledby="sess-h">
        <h2 id="sess-h" class="text-base font-semibold">Sessions</h2>
        @if (list().items.length === 0) {
          <p class="mt-2 text-sm text-zinc-700 dark:text-zinc-300">No live sessions yet.</p>
        } @else {
          <ul class="mt-2 divide-y divide-zinc-200 dark:divide-zinc-800">
            @for (s of list().items; track s.id) {
              <li class="flex flex-wrap items-center justify-between gap-2 py-3">
                <div>
                  <a [routerLink]="['/live', s.id]" class="font-medium underline">{{ s.title }}</a>
                  <p class="text-sm text-zinc-700 dark:text-zinc-300">
                    {{ statusText(s) }}
                    @if (s.timeline_ms > 0) {
                      · {{ clock(s.timeline_ms) }} recorded
                    }
                  </p>
                </div>
              </li>
            }
          </ul>
        }
      </section>
    }
  `,
})
export class LivePage implements OnDestroy {
  private readonly route = inject(ActivatedRoute);
  private readonly api = inject(LiveApi);
  private readonly media = inject(MediaApi);
  private readonly auth = inject(AuthService);

  readonly project = signal<Project | null>(null);
  readonly features = signal<Features | null>(null);
  readonly list = signal<LiveList>({ items: [], service_running: false, max_sessions: 0 });
  readonly loadError = signal('');
  readonly error = signal('');
  readonly busy = signal(false);
  readonly created = signal<LiveSession | null>(null);
  readonly title = signal('');
  readonly kind = signal<'rtmp' | 'link'>('rtmp');
  readonly url = signal('');
  readonly attested = signal(false);
  readonly clock = clock;

  readonly canWrite = computed(() => {
    const p = this.project();
    return !!p && p.my_role !== 'viewer' && this.auth.user()?.role !== 'viewer';
  });
  readonly ingestOn = computed(() => !!this.features()?.ingest_enabled);
  private timer: ReturnType<typeof setInterval> | null = null;

  constructor() {
    void this.load();
    this.timer = setInterval(() => void this.refresh(), 4000);
  }

  ngOnDestroy(): void {
    if (this.timer) clearInterval(this.timer);
  }

  statusText(s: LiveSession): string {
    return STATUS_TEXT[s.status] ?? s.status;
  }

  private async load(): Promise<void> {
    const id = this.route.snapshot.paramMap.get('id') ?? '';
    try {
      const [project, features, list] = await Promise.all([
        this.media.getProject(id),
        this.media.features(),
        this.api.list(id),
      ]);
      this.project.set(project);
      this.features.set(features);
      this.list.set(list);
    } catch (e) {
      this.loadError.set(errorMessage(e));
    }
  }

  private async refresh(): Promise<void> {
    const p = this.project();
    if (!p) return;
    try {
      this.list.set(await this.api.list(p.id));
    } catch {
      /* the next tick tries again */
    }
  }

  async create(): Promise<void> {
    const p = this.project();
    if (!p) return;
    this.busy.set(true);
    this.error.set('');
    try {
      const s = await this.api.create(p.id, {
        kind: this.kind(),
        title: this.title().trim() || undefined,
        url: this.kind() === 'link' ? this.url().trim() : undefined,
        attested: this.kind() === 'link' ? this.attested() : undefined,
      });
      this.created.set(s.publish ? s : null);
      this.title.set('');
      this.list.set(await this.api.list(p.id));
    } catch (e) {
      this.error.set(errorMessage(e));
    } finally {
      this.busy.set(false);
    }
  }
}
