import { DatePipe } from '@angular/common';
import {
  Component,
  OnDestroy,
  OnInit,
  computed,
  inject,
  input,
  output,
  signal,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';

import { errorMessage } from '../../core/api';
import { AutomationApi } from '../../core/automation-api.service';
import { AutomationRule, AutomationRun, RunStatus } from '../../core/models';

const POLL_MS = 4000;

const STATUS_TEXT: Record<RunStatus, string> = {
  running: 'Running',
  awaiting_approval: 'Waiting for your approval',
  approved: 'Approved',
  rejected: 'Rejected',
  completed: 'Finished',
  failed: 'Failed',
  halted: 'Stopped',
  cancelled: 'Cancelled',
};

/** The runs of one rule: what each one is doing now, why it stopped, and the buttons that apply. */
@Component({
  selector: 'app-rule-runs',
  imports: [DatePipe, FormsModule, RouterLink],
  template: `
    @if (error()) {
      <p class="alert-error mt-2" role="alert">{{ error() }}</p>
    }
    @if (runs().length) {
      <ul
        class="mt-3 divide-y divide-zinc-200 text-sm dark:divide-zinc-800"
        [attr.aria-label]="'Runs of ' + rule().name"
      >
        @for (r of runs(); track r.id) {
          <li class="py-3" [attr.data-status]="r.status">
            <div class="flex flex-wrap items-center gap-2">
              <a [routerLink]="['/sources', r.source_id]" class="font-semibold underline">{{
                r.source_title ?? 'Video'
              }}</a>
              <span class="badge">{{ text(r.status) }}</span>
              @if (r.status === 'running' && r.step_label) {
                <span class="text-zinc-700 dark:text-zinc-300">{{ r.step_label }}…</span>
              }
              <span class="text-xs text-zinc-600 dark:text-zinc-400">
                {{ r.started_at | date: 'medium' }} · {{ r.trigger.replace('_', ' ') }}
              </span>
            </div>
            @if (r.reason) {
              <p
                class="mt-1"
                [class.text-red-800]="r.status === 'failed'"
                [class.dark:text-red-300]="r.status === 'failed'"
              >
                {{ r.reason }}
              </p>
            }
            @for (n of r.notes; track n) {
              <p class="mt-1 text-zinc-700 dark:text-zinc-300">{{ n }}</p>
            }
            @if (r.clip_ids.length) {
              <p class="mt-1">
                {{ r.clip_ids.length }} clip{{ r.clip_ids.length === 1 ? '' : 's' }}:
                @for (id of r.clip_ids; track id; let i = $index) {
                  <a [routerLink]="['/clips', id]" class="underline">Clip {{ i + 1 }}</a
                  >{{ ' ' }}
                }
              </p>
            }
            @if (r.decision_note) {
              <p class="mt-1 text-zinc-700 dark:text-zinc-300">Note: {{ r.decision_note }}</p>
            }
            @if (canWrite()) {
              <div class="mt-2 flex flex-wrap items-center gap-2">
                @if (r.status === 'awaiting_approval') {
                  <label class="sr-only" [for]="'note-' + r.id"
                    >Note for your decision (optional)</label
                  >
                  <input
                    [id]="'note-' + r.id"
                    class="input w-56"
                    placeholder="Note (optional)"
                    [ngModel]="notes()[r.id] ?? ''"
                    (ngModelChange)="setNote(r.id, $event)"
                  />
                  <button
                    type="button"
                    class="btn btn-primary"
                    [disabled]="busy()"
                    (click)="decide(r, true)"
                  >
                    Approve
                  </button>
                  <button
                    type="button"
                    class="btn btn-secondary"
                    [disabled]="busy()"
                    (click)="decide(r, false)"
                  >
                    Reject
                  </button>
                }
                @if (r.status === 'running') {
                  <button
                    type="button"
                    class="btn btn-secondary"
                    [disabled]="busy()"
                    (click)="cancel(r)"
                  >
                    Cancel this run
                  </button>
                }
                @if (retryable(r)) {
                  <button
                    type="button"
                    class="btn btn-secondary"
                    [disabled]="busy()"
                    (click)="retry(r)"
                  >
                    Retry
                  </button>
                }
              </div>
            }
          </li>
        }
      </ul>
    } @else if (loaded()) {
      <p class="mt-3 text-sm text-zinc-700 dark:text-zinc-300">No runs yet.</p>
    }
  `,
})
export class RuleRuns implements OnInit, OnDestroy {
  readonly rule = input.required<AutomationRule>();
  readonly canWrite = input(false);
  readonly changed = output<void>();

  private readonly api = inject(AutomationApi);

  readonly runs = signal<AutomationRun[]>([]);
  readonly loaded = signal(false);
  readonly busy = signal(false);
  readonly error = signal('');
  readonly notes = signal<Record<string, string>>({});
  readonly anyRunning = computed(() => this.runs().some((r) => r.status === 'running'));
  private timer: ReturnType<typeof setInterval> | undefined;

  ngOnInit(): void {
    void this.refresh();
    this.timer = setInterval(() => void this.refresh(), POLL_MS);
  }

  ngOnDestroy(): void {
    clearInterval(this.timer);
  }

  text(s: RunStatus): string {
    return STATUS_TEXT[s];
  }

  retryable(r: AutomationRun): boolean {
    return r.status === 'failed' || r.status === 'halted' || r.status === 'cancelled';
  }

  setNote(id: string, v: string): void {
    this.notes.update((n) => ({ ...n, [id]: v }));
  }

  async refresh(): Promise<void> {
    try {
      this.runs.set(await this.api.runs(this.rule().id));
      this.error.set('');
    } catch (e) {
      this.error.set(errorMessage(e));
    } finally {
      this.loaded.set(true);
    }
  }

  private async act(fn: () => Promise<unknown>): Promise<void> {
    this.busy.set(true);
    this.error.set('');
    try {
      await fn();
      await this.refresh();
      this.changed.emit();
    } catch (e) {
      this.error.set(errorMessage(e));
    } finally {
      this.busy.set(false);
    }
  }

  decide(r: AutomationRun, approve: boolean): Promise<void> {
    return this.act(() => this.api.decide(r.id, approve, this.notes()[r.id] ?? ''));
  }

  cancel(r: AutomationRun): Promise<void> {
    return this.act(() => this.api.cancel(r.id));
  }

  retry(r: AutomationRun): Promise<void> {
    return this.act(() => this.api.retry(r.id));
  }
}
