import { Component, computed, inject, signal, viewChild } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, RouterLink } from '@angular/router';

import { errorMessage } from '../../core/api';
import { AuthService } from '../../core/auth.service';
import { AutomationApi } from '../../core/automation-api.service';
import { MediaApi } from '../../core/media-api.service';
import {
  AUTOMATION_STEPS,
  AutomationRule,
  AutomationStatus,
  AutomationStep,
  Platform,
  Project,
  RuleBody,
  RuleMode,
  Source,
} from '../../core/models';
import { ConfirmDialogComponent } from '../../shared/confirm-dialog.component';
import { RuleRuns } from './rule-runs.component';

const PLATFORMS: { key: Platform; label: string }[] = [
  { key: 'generic', label: 'Generic' },
  { key: 'youtube', label: 'YouTube' },
  { key: 'instagram', label: 'Instagram' },
];

interface Draft {
  name: string;
  mode: RuleMode;
  trigger: 'source_ready' | 'schedule';
  everyMinutes: number;
  steps: AutomationStep[];
  maxClips: number;
  minScore: number;
  platforms: Platform[];
  dailyLimit: string; // blank = no limit
  includeExisting: boolean;
  enabled: boolean;
}

const blank = (): Draft => ({
  name: '',
  mode: 'semi',
  trigger: 'source_ready',
  everyMinutes: 60,
  steps: AUTOMATION_STEPS.map((s) => s.key),
  maxClips: 3,
  minScore: 0,
  platforms: PLATFORMS.map((p) => p.key),
  dailyLimit: '',
  includeExisting: false,
  enabled: false,
});

@Component({
  selector: 'app-automation-page',
  imports: [FormsModule, RouterLink, RuleRuns, ConfirmDialogComponent],
  template: `
    @if (loadError()) {
      <p class="alert-error" role="alert">{{ loadError() }}</p>
    } @else if (project(); as p) {
      <a
        [routerLink]="['/projects', p.id]"
        class="text-sm text-zinc-600 underline dark:text-zinc-400"
        >{{ p.name }}</a
      >
      <div class="mt-1 flex flex-wrap items-center justify-between gap-3">
        <h1 class="text-2xl font-semibold tracking-tight">Automation</h1>
        @if (canWrite() && !editing()) {
          <button type="button" class="btn btn-primary" (click)="startNew()">New rule</button>
        }
      </div>
      <p class="mt-2 max-w-3xl text-sm text-zinc-700 dark:text-zinc-300">
        A rule does the routine work for you: when a video is ready it can transcribe it, find
        highlights, make clips, write titles and render them. It then
        <strong>stops and waits for your approval</strong>. Nothing is published anywhere. An admin
        can pause all automation at any time and set spending limits.
      </p>
      @if (status().paused) {
        <p class="alert-error mt-3" role="status">
          Automation is paused{{ status().pause_reason ? ': ' + status().pause_reason : '.' }}
        </p>
      }
      @if (error()) {
        <p class="alert-error mt-3" role="alert">{{ error() }}</p>
      }

      @if (editing()) {
        <form class="card mt-6 max-w-3xl space-y-4" (ngSubmit)="save()" aria-labelledby="form-h">
          <h2 id="form-h" class="text-base font-semibold">
            {{ editingId() ? 'Edit rule' : 'New rule' }}
          </h2>
          <div>
            <label class="label" for="r-name">Name</label>
            <input
              id="r-name"
              class="input"
              name="name"
              [(ngModel)]="draft().name"
              required
              maxlength="120"
            />
          </div>

          <fieldset>
            <legend class="label">How it starts</legend>
            <label class="mt-1 flex items-center gap-2 text-sm">
              <input type="radio" name="mode" value="semi" [(ngModel)]="draft().mode" />
              Automatically: it starts by itself and stops for your approval
            </label>
            <label class="mt-1 flex items-center gap-2 text-sm">
              <input type="radio" name="mode" value="manual" [(ngModel)]="draft().mode" />
              Manually: it only runs when you press Run on a video
            </label>
          </fieldset>

          @if (draft().mode === 'semi') {
            <div class="grid gap-3 sm:grid-cols-2">
              <div>
                <label class="label" for="r-trig">When</label>
                <select id="r-trig" class="input" name="trigger" [(ngModel)]="draft().trigger">
                  <option value="source_ready">A video finishes processing</option>
                  <option value="schedule">On a schedule</option>
                </select>
              </div>
              @if (draft().trigger === 'schedule') {
                <div>
                  <label class="label" for="r-every">Check every (minutes, 15 or more)</label>
                  <input
                    id="r-every"
                    class="input"
                    type="number"
                    name="every"
                    min="15"
                    max="10080"
                    [(ngModel)]="draft().everyMinutes"
                  />
                </div>
              }
            </div>
            <label class="flex items-center gap-2 text-sm">
              <input type="checkbox" name="existing" [(ngModel)]="draft().includeExisting" />
              Also process the videos already in this project
            </label>
          }

          <fieldset>
            <legend class="label">What it does</legend>
            @for (s of stepList; track s.key) {
              <label class="mt-1 flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  [name]="'step-' + s.key"
                  [checked]="has(s.key)"
                  [disabled]="!!s.needs && !has(s.needs)"
                  (change)="toggleStep(s.key, $any($event.target).checked)"
                />
                {{ s.label }}
                @if (s.needs && !has(s.needs)) {
                  <span class="text-xs text-zinc-600 dark:text-zinc-400"
                    >(needs the step before it)</span
                  >
                }
              </label>
            }
            <p class="mt-1 text-xs text-zinc-600 dark:text-zinc-400">
              A video that already has a transcript keeps it; automation never replaces your edits.
            </p>
          </fieldset>

          <div class="grid gap-3 sm:grid-cols-3">
            <div>
              <label class="label" for="r-max">Clips per video (at most)</label>
              <input
                id="r-max"
                class="input"
                type="number"
                name="max"
                min="1"
                max="20"
                [(ngModel)]="draft().maxClips"
              />
            </div>
            <div>
              <label class="label" for="r-min">Lowest highlight score (0 to 100)</label>
              <input
                id="r-min"
                class="input"
                type="number"
                name="min"
                min="0"
                max="100"
                [(ngModel)]="draft().minScore"
              />
            </div>
            <div>
              <label class="label" for="r-day">Clips per day (blank = no limit)</label>
              <input
                id="r-day"
                class="input"
                type="number"
                name="day"
                min="1"
                [(ngModel)]="draft().dailyLimit"
              />
            </div>
          </div>

          @if (has('metadata')) {
            <fieldset>
              <legend class="label">Write titles and descriptions for</legend>
              <div class="flex flex-wrap gap-4">
                @for (p of platformList; track p.key) {
                  <label class="flex items-center gap-2 text-sm">
                    <input
                      type="checkbox"
                      [name]="'pl-' + p.key"
                      [checked]="draft().platforms.includes(p.key)"
                      (change)="togglePlatform(p.key, $any($event.target).checked)"
                    />
                    {{ p.label }}
                  </label>
                }
              </div>
            </fieldset>
          }

          <label class="flex items-center gap-2 text-sm">
            <input type="checkbox" name="enabled" [(ngModel)]="draft().enabled" />
            Switch this rule on. It will act as you: your role in this project decides what it may
            do.
          </label>

          @if (formError()) {
            <p class="field-error" role="alert">{{ formError() }}</p>
          }
          <div class="flex gap-2">
            <button type="submit" class="btn btn-primary" [disabled]="busy()">Save rule</button>
            <button type="button" class="btn btn-secondary" (click)="cancelEdit()">Cancel</button>
          </div>
        </form>
      }

      <section class="mt-6 space-y-4" aria-label="Rules">
        @for (r of rules(); track r.id) {
          <article class="card" [attr.aria-label]="'Rule ' + r.name">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <h2 class="text-base font-semibold">{{ r.name }}</h2>
              <div class="flex items-center gap-2">
                <span class="badge">{{ r.enabled ? 'On' : 'Off' }}</span>
                <span class="badge">{{
                  r.mode === 'semi' ? 'Automatic, then approval' : 'Manual'
                }}</span>
              </div>
            </div>
            <p class="mt-1 text-sm text-zinc-700 dark:text-zinc-300">{{ summary(r) }}</p>
            @if (canWrite()) {
              <div class="mt-3 flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  class="btn btn-secondary"
                  [disabled]="busy()"
                  (click)="toggle(r)"
                >
                  {{ r.enabled ? 'Switch off' : 'Switch on' }}
                </button>
                <button type="button" class="btn btn-secondary" (click)="edit(r)">Edit</button>
                <button type="button" class="btn btn-secondary" (click)="askDelete(r)">
                  Delete
                </button>
                @if (readySources().length) {
                  <label class="sr-only" [for]="'src-' + r.id">Video to run {{ r.name }} on</label>
                  <select
                    [id]="'src-' + r.id"
                    class="input w-56"
                    [ngModel]="pick()[r.id] ?? ''"
                    (ngModelChange)="setPick(r.id, $event)"
                  >
                    <option value="">Pick a video…</option>
                    @for (s of readySources(); track s.id) {
                      <option [value]="s.id">{{ s.title }}</option>
                    }
                  </select>
                  <button
                    type="button"
                    class="btn btn-secondary"
                    [disabled]="busy() || !pick()[r.id]"
                    (click)="runOn(r)"
                  >
                    Run on this video
                  </button>
                }
              </div>
            }
            <app-rule-runs [rule]="r" [canWrite]="canWrite()" [attr.data-rule]="r.id" />
          </article>
        } @empty {
          @if (loaded()) {
            <p class="text-sm text-zinc-700 dark:text-zinc-300">No rules yet.</p>
          }
        }
      </section>

      <app-confirm-dialog
        #delDialog
        heading="Delete this rule?"
        [message]="'Its past runs are deleted with it. Clips it already made are kept.'"
        actionLabel="Delete rule"
        [busy]="busy()"
        (confirmed)="doDelete()"
      />
    } @else {
      <p class="text-sm text-zinc-600 dark:text-zinc-400">Loading…</p>
    }
  `,
})
export class AutomationPage {
  private readonly route = inject(ActivatedRoute);
  private readonly api = inject(AutomationApi);
  private readonly media = inject(MediaApi);
  private readonly auth = inject(AuthService);

  readonly delDlg = viewChild<ConfirmDialogComponent>('delDialog');
  readonly stepList = AUTOMATION_STEPS;
  readonly platformList = PLATFORMS;

  readonly project = signal<Project | null>(null);
  readonly rules = signal<AutomationRule[]>([]);
  readonly sources = signal<Source[]>([]);
  readonly status = signal<AutomationStatus>({
    paused: false,
    pause_reason: null,
    paused_at: null,
  });
  readonly loadError = signal('');
  readonly error = signal('');
  readonly formError = signal('');
  readonly loaded = signal(false);
  readonly busy = signal(false);
  readonly editing = signal(false);
  readonly editingId = signal<string | null>(null);
  readonly draft = signal<Draft>(blank());
  readonly pick = signal<Record<string, string>>({});
  private pendingDelete: AutomationRule | null = null;

  readonly canWrite = computed(() => {
    const p = this.project();
    return !!p && p.my_role !== 'viewer' && this.auth.user()?.role !== 'viewer';
  });
  readonly readySources = computed(() => this.sources().filter((s) => s.status === 'ready'));

  constructor() {
    void this.load();
  }

  private async load(): Promise<void> {
    const id = this.route.snapshot.paramMap.get('id') ?? '';
    try {
      const [project, rules, sources, status] = await Promise.all([
        this.media.getProject(id),
        this.api.rules(id),
        this.media.listSources(id),
        this.api.status(),
      ]);
      this.project.set(project);
      this.rules.set(rules);
      this.sources.set(sources);
      this.status.set(status);
    } catch (e) {
      this.loadError.set(errorMessage(e));
    } finally {
      this.loaded.set(true);
    }
  }

  summary(r: AutomationRule): string {
    const when =
      r.mode === 'manual'
        ? 'Runs when you press Run on a video'
        : r.trigger.type === 'schedule'
          ? `Checks every ${r.trigger.every_minutes} minutes for new videos`
          : 'Starts when a video finishes processing';
    const steps = r.steps
      .map((k) => AUTOMATION_STEPS.find((s) => s.key === k)?.label.toLowerCase() ?? k)
      .join(', ');
    const lim = r.limits.max_clips_per_day
      ? `, at most ${r.limits.max_clips_per_day} clips a day`
      : '';
    return `${when}: ${steps}. Up to ${r.config.max_clips} clips a video, highlight score at least ${r.config.min_score}${lim}.`;
  }

  has(step: AutomationStep): boolean {
    return this.draft().steps.includes(step);
  }

  toggleStep(step: AutomationStep, on: boolean): void {
    this.draft.update((d) => {
      let steps = on ? [...d.steps, step] : d.steps.filter((s) => s !== step);
      // Whatever needs a removed step goes with it, so the rule is never saved in a state the server refuses.
      const needsMissing = (s: AutomationStep): boolean => {
        const need = AUTOMATION_STEPS.find((x) => x.key === s)?.needs;
        return !!need && !steps.includes(need);
      };
      while (steps.some(needsMissing)) steps = steps.filter((s) => !needsMissing(s));
      return { ...d, steps: AUTOMATION_STEPS.map((s) => s.key).filter((k) => steps.includes(k)) };
    });
  }

  togglePlatform(p: Platform, on: boolean): void {
    this.draft.update((d) => ({
      ...d,
      platforms: on ? [...d.platforms, p] : d.platforms.filter((x) => x !== p),
    }));
  }

  setPick(ruleId: string, sourceId: string): void {
    this.pick.update((p) => ({ ...p, [ruleId]: sourceId }));
  }

  startNew(): void {
    this.draft.set(blank());
    this.editingId.set(null);
    this.formError.set('');
    this.editing.set(true);
  }

  edit(r: AutomationRule): void {
    this.draft.set({
      name: r.name,
      mode: r.mode,
      trigger: r.trigger.type,
      everyMinutes: r.trigger.type === 'schedule' ? r.trigger.every_minutes : 60,
      steps: [...r.steps],
      maxClips: r.config.max_clips,
      minScore: r.config.min_score,
      platforms: [...r.config.platforms],
      dailyLimit: r.limits.max_clips_per_day ? String(r.limits.max_clips_per_day) : '',
      includeExisting: r.include_existing,
      enabled: r.enabled,
    });
    this.editingId.set(r.id);
    this.formError.set('');
    this.editing.set(true);
  }

  cancelEdit(): void {
    this.editing.set(false);
  }

  private body(): RuleBody {
    const d = this.draft();
    const day = String(d.dailyLimit ?? '').trim();
    return {
      name: d.name.trim(),
      mode: d.mode,
      trigger:
        d.trigger === 'schedule'
          ? { type: 'schedule', every_minutes: Number(d.everyMinutes) }
          : { type: 'source_ready' },
      steps: d.steps,
      config: {
        max_clips: Number(d.maxClips),
        min_score: Number(d.minScore),
        platforms: d.platforms,
      },
      limits: { max_clips_per_day: day ? Number(day) : null },
      include_existing: d.includeExisting,
      enabled: d.enabled,
    };
  }

  async save(): Promise<void> {
    this.busy.set(true);
    this.formError.set('');
    try {
      const id = this.editingId();
      if (id) await this.api.updateRule(id, this.body());
      else await this.api.createRule(this.project()!.id, this.body());
      this.rules.set(await this.api.rules(this.project()!.id));
      this.editing.set(false);
    } catch (e) {
      this.formError.set(errorMessage(e));
    } finally {
      this.busy.set(false);
    }
  }

  async toggle(r: AutomationRule): Promise<void> {
    await this.act(async () => {
      await this.api.updateRule(r.id, { enabled: !r.enabled });
    });
  }

  async runOn(r: AutomationRule): Promise<void> {
    const sourceId = this.pick()[r.id];
    if (!sourceId) return;
    await this.act(async () => {
      await this.api.startRun(r.id, sourceId);
    });
  }

  askDelete(r: AutomationRule): void {
    this.pendingDelete = r;
    this.delDlg()?.open();
  }

  async doDelete(): Promise<void> {
    const r = this.pendingDelete;
    if (!r) return;
    await this.act(async () => {
      await this.api.deleteRule(r.id);
    });
    this.delDlg()?.close();
  }

  private async act(fn: () => Promise<void>): Promise<void> {
    this.busy.set(true);
    this.error.set('');
    try {
      await fn();
      this.rules.set(await this.api.rules(this.project()!.id));
    } catch (e) {
      this.error.set(errorMessage(e));
    } finally {
      this.busy.set(false);
    }
  }
}
