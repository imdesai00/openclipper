import { DatePipe } from '@angular/common';
import { Component, computed, inject, signal, viewChild } from '@angular/core';
import { FormsModule } from '@angular/forms';

import { errorMessage } from '../../core/api';
import { formatBytes } from '../../core/format';
import {
  CleanupPlan,
  OrphanReport,
  RetentionKind,
  StorageReport,
  TrashItem,
} from '../../core/models';
import { StorageApi } from '../../core/storage-api.service';
import { ConfirmDialogComponent } from '../../shared/confirm-dialog.component';

const KINDS: RetentionKind[] = ['temp', 'failed_job', 'source', 'clip', 'thumbnail'];

@Component({
  selector: 'app-storage-page',
  imports: [FormsModule, DatePipe, ConfirmDialogComponent],
  template: `
    <h1 class="text-2xl font-semibold tracking-tight">Storage</h1>
    <p class="mt-2 max-w-3xl text-sm text-zinc-700 dark:text-zinc-300">
      What OpenClipper stores, and when it may remove it.
      <strong>Nothing is removed automatically unless you switch cleanup on below.</strong> Removed
      files stay in the trash for a while and can be restored. Files a running job needs are never
      touched.
    </p>
    @if (error()) {
      <p class="alert-error mt-3" role="alert">{{ error() }}</p>
    }
    @if (note()) {
      <p class="mt-3 text-sm" role="status">{{ note() }}</p>
    }

    @if (report(); as r) {
      <section class="card mt-6 max-w-4xl" aria-labelledby="use-h">
        <h2 id="use-h" class="text-base font-semibold">Usage</h2>
        <p class="mt-2 text-lg">
          {{ bytes(r.used_bytes) }}
          @if (r.quota_bytes) {
            <span class="text-sm text-zinc-600 dark:text-zinc-400"
              >of {{ bytes(r.quota_bytes) }}</span
            >
          }
        </p>
        @if (r.quota_bytes) {
          <progress
            class="mt-1 h-3 w-full"
            [max]="r.quota_bytes"
            [value]="r.used_bytes"
            aria-label="Storage used"
          ></progress>
        }
        @if (r.quota_level === 95) {
          <p class="alert-error mt-2" role="status">
            Storage is over 95% of your limit. Clean up or raise the limit.
          </p>
        } @else if (r.quota_level === 80) {
          <p class="mt-2 text-sm text-amber-800 dark:text-amber-300" role="status">
            Storage is over 80% of your limit.
          </p>
        }
        <p class="mt-2 text-sm text-zinc-700 dark:text-zinc-300">
          {{ bytes(r.live_bytes) }} in use, {{ bytes(r.trash.bytes) }} in the trash ({{
            r.trash.files
          }}
          file{{ r.trash.files === 1 ? '' : 's' }}).
          @if (r.last_run; as l) {
            Last cleanup {{ l.at | date: 'medium' }}: hid {{ l.expired }}, removed
            {{ l.purged }} ({{ bytes(l.freed_bytes) }} freed).
          } @else {
            No cleanup has run yet.
          }
        </p>
        <div class="mt-3 grid gap-4 md:grid-cols-2">
          <table class="w-full text-sm">
            <caption class="mb-1 text-left font-semibold">
              By kind of file
            </caption>
            <thead class="sr-only">
              <tr>
                <th>Kind</th>
                <th>Files</th>
                <th>Size</th>
              </tr>
            </thead>
            <tbody>
              @for (k of kinds(r); track k) {
                <tr>
                  <td>{{ k }}</td>
                  <td class="text-right">{{ r.by_kind[k].files }}</td>
                  <td class="text-right">{{ bytes(r.by_kind[k].bytes) }}</td>
                </tr>
              }
            </tbody>
          </table>
          <table class="w-full text-sm">
            <caption class="mb-1 text-left font-semibold">
              By project (largest first)
            </caption>
            <thead class="sr-only">
              <tr>
                <th>Project</th>
                <th>Files</th>
                <th>Size</th>
              </tr>
            </thead>
            <tbody>
              @for (p of r.by_project; track p.project_id) {
                <tr>
                  <td>{{ p.name }}</td>
                  <td class="text-right">{{ p.files }}</td>
                  <td class="text-right">{{ bytes(p.bytes) }}</td>
                </tr>
              }
            </tbody>
          </table>
        </div>
      </section>

      <form class="card mt-6 max-w-4xl space-y-4" (ngSubmit)="save()" aria-labelledby="rules-h">
        <h2 id="rules-h" class="text-base font-semibold">Cleanup rules</h2>
        <label class="flex items-start gap-2 text-sm">
          <input type="checkbox" class="mt-0.5" name="enabled" [(ngModel)]="enabled" />
          <span>
            <strong>Clean up automatically</strong> (checked every hour). While this is off, nothing
            is deleted unless you press <em>Remove now</em> below.
          </span>
        </label>
        <fieldset>
          <legend class="label">
            How long to keep each kind of file (days; empty = keep for ever)
          </legend>
          <div class="mt-1 grid gap-3 sm:grid-cols-2">
            @for (k of allKinds; track k) {
              <div>
                <label class="label" [for]="'ttl-' + k">{{ r.labels[k] }}</label>
                <input
                  [id]="'ttl-' + k"
                  class="input w-32"
                  type="number"
                  min="1"
                  [name]="'ttl-' + k"
                  [(ngModel)]="ttl[k]"
                />
                <span class="ml-2 text-xs text-zinc-600 dark:text-zinc-400"
                  >suggested {{ r.suggested_days[k] }}</span
                >
              </div>
            }
          </div>
          <p class="mt-1 text-xs text-zinc-600 dark:text-zinc-400">
            Files are removed from videos, not the videos themselves: a video keeps its transcript,
            highlights and clip history. Transcript and title retention is not available.
          </p>
        </fieldset>
        <div class="grid gap-3 sm:grid-cols-2">
          <div>
            <label class="label" for="grace"
              >Days in the trash before removal for good (0 = at once)</label
            >
            <input
              id="grace"
              class="input w-32"
              type="number"
              min="0"
              name="grace"
              [(ngModel)]="grace"
            />
          </div>
          <div>
            <label class="label" for="quota"
              >Storage limit in GB (empty = no limit; warns at 80% and 95%)</label
            >
            <input
              id="quota"
              class="input w-32"
              name="quota"
              [(ngModel)]="quotaGb"
              inputmode="decimal"
            />
          </div>
        </div>
        <button type="submit" class="btn btn-primary" [disabled]="busy()">Save rules</button>
      </form>

      <section class="card mt-6 max-w-4xl" aria-labelledby="clean-h">
        <h2 id="clean-h" class="text-base font-semibold">Preview and clean up</h2>
        <p class="mt-1 text-sm text-zinc-700 dark:text-zinc-300">
          The preview changes nothing. It shows what the rules above would hide now and what is due
          to be removed for good.
        </p>
        <button
          type="button"
          class="btn btn-secondary mt-3"
          [disabled]="busy()"
          (click)="preview()"
        >
          Preview what would be removed
        </button>
        @if (plan(); as p) {
          <div class="mt-3 text-sm" aria-live="polite">
            <p>
              <strong>{{ p.expire.files }}</strong> file{{ p.expire.files === 1 ? '' : 's' }} ({{
                bytes(p.expire.bytes)
              }}) would go to the trash; <strong>{{ p.purge.files }}</strong> ({{
                bytes(p.purge.bytes)
              }}) would be removed for good; <strong>{{ p.protected.files }}</strong> would be
              skipped because they are in use.
            </p>
            @if (p.expire_items.length || p.purge_items.length || p.protected_items.length) {
              <table class="mt-2 w-full text-left">
                <caption class="sr-only">
                  Files in the preview
                </caption>
                <thead>
                  <tr>
                    <th scope="col">Action</th>
                    <th scope="col">Kind</th>
                    <th scope="col">Size</th>
                    <th scope="col">Why</th>
                  </tr>
                </thead>
                <tbody>
                  @for (i of p.expire_items; track i.asset_id) {
                    <tr>
                      <td>Hide</td>
                      <td>{{ i.kind }}</td>
                      <td>{{ bytes(i.size_bytes) }}</td>
                      <td>{{ i.why }}</td>
                    </tr>
                  }
                  @for (i of p.purge_items; track i.asset_id) {
                    <tr>
                      <td>Remove for good</td>
                      <td>{{ i.kind }}</td>
                      <td>{{ bytes(i.size_bytes) }}</td>
                      <td>{{ i.why }}</td>
                    </tr>
                  }
                  @for (i of p.protected_items; track i.asset_id) {
                    <tr>
                      <td>Skip</td>
                      <td>{{ i.kind }}</td>
                      <td>{{ bytes(i.size_bytes) }}</td>
                      <td>{{ i.why }}</td>
                    </tr>
                  }
                </tbody>
              </table>
            }
            @if (p.truncated) {
              <p class="mt-1 text-xs">Only the first 500 are listed; the totals are complete.</p>
            }
            @if (p.expire.files || p.purge.files) {
              <button
                type="button"
                class="btn btn-danger mt-3"
                [disabled]="busy()"
                (click)="cleanDialog().open()"
              >
                Remove now…
              </button>
            }
          </div>
        }
      </section>

      <section class="card mt-6 max-w-4xl" aria-labelledby="trash-h">
        <h2 id="trash-h" class="text-base font-semibold">Trash</h2>
        @if (trash().length) {
          <table class="mt-2 w-full text-left text-sm">
            <caption class="sr-only">
              Files in the trash
            </caption>
            <thead>
              <tr>
                <th scope="col"><span class="sr-only">Select</span></th>
                <th scope="col">Project</th>
                <th scope="col">Kind</th>
                <th scope="col">Size</th>
                <th scope="col">Removed for good</th>
              </tr>
            </thead>
            <tbody>
              @for (t of trash(); track t.asset_id) {
                <tr>
                  <td>
                    <input
                      type="checkbox"
                      [attr.aria-label]="'Restore ' + t.kind + ' from ' + t.project"
                      [checked]="picked().has(t.asset_id)"
                      (change)="pick(t.asset_id, $any($event.target).checked)"
                    />
                  </td>
                  <td>{{ t.project }}</td>
                  <td>{{ t.kind }}</td>
                  <td>{{ bytes(t.size_bytes) }}</td>
                  <td>{{ t.removed_for_good_at | date: 'mediumDate' }}</td>
                </tr>
              }
            </tbody>
          </table>
          <button
            type="button"
            class="btn btn-secondary mt-3"
            [disabled]="busy() || !picked().size"
            (click)="restore()"
          >
            Restore selected
          </button>
        } @else {
          <p class="mt-2 text-sm text-zinc-700 dark:text-zinc-300">The trash is empty.</p>
        }
      </section>

      <section class="card mt-6 max-w-4xl" aria-labelledby="orph-h">
        <h2 id="orph-h" class="text-base font-semibold">Stray files</h2>
        <p class="mt-1 text-sm text-zinc-700 dark:text-zinc-300">
          Files on disk that nothing refers to (only ones older than a day are ever counted), and
          records whose file has gone missing.
        </p>
        <button
          type="button"
          class="btn btn-secondary mt-3"
          [disabled]="busy()"
          (click)="checkOrphans()"
        >
          Check for stray files
        </button>
        @if (orphans(); as o) {
          <p class="mt-2 text-sm" aria-live="polite">
            {{ o.counts.files_without_row }} stray file{{
              o.counts.files_without_row === 1 ? '' : 's'
            }}, {{ o.counts.rows_without_file }} record{{
              o.counts.rows_without_file === 1 ? '' : 's'
            }}
            with no file.
          </p>
          @if (o.dry_run && (o.counts.files_without_row || o.counts.rows_without_file)) {
            <button
              type="button"
              class="btn btn-danger mt-2"
              [disabled]="busy()"
              (click)="orphanDialog().open()"
            >
              Clean up stray files…
            </button>
          }
        }
      </section>

      <app-confirm-dialog
        #cleanDlg
        heading="Remove these files now?"
        [message]="cleanMessage()"
        actionLabel="Remove now"
        [busy]="busy()"
        (confirmed)="runCleanup()"
      />
      <app-confirm-dialog
        #orphanDlg
        heading="Clean up stray files?"
        message="Stray files are deleted from disk, and records whose file is missing go to the trash. This cannot be undone for the files."
        actionLabel="Clean up"
        [busy]="busy()"
        (confirmed)="sweep()"
      />
    } @else if (!error()) {
      <p class="mt-4 text-sm text-zinc-600 dark:text-zinc-400">Loading…</p>
    }
  `,
})
export class StoragePage {
  private readonly api = inject(StorageApi);
  readonly cleanDialog = viewChild.required<ConfirmDialogComponent>('cleanDlg');
  readonly orphanDialog = viewChild.required<ConfirmDialogComponent>('orphanDlg');

  readonly report = signal<StorageReport | null>(null);
  readonly plan = signal<CleanupPlan | null>(null);
  readonly trash = signal<TrashItem[]>([]);
  readonly orphans = signal<OrphanReport | null>(null);
  readonly picked = signal<Set<string>>(new Set());
  readonly busy = signal(false);
  readonly error = signal('');
  readonly note = signal('');
  readonly allKinds = KINDS;
  readonly bytes = formatBytes;
  readonly cleanMessage = computed(() => {
    const p = this.plan();
    return p
      ? `${p.expire.files} file(s) (${formatBytes(p.expire.bytes)}) go to the trash, and ${p.purge.files} file(s) (${formatBytes(p.purge.bytes)}) are removed for good. Files in the trash can be restored until they are removed for good.`
      : '';
  });

  enabled = false;
  grace = 7;
  quotaGb = '';
  ttl: Record<RetentionKind, number | null> = {
    temp: null,
    failed_job: null,
    source: null,
    clip: null,
    thumbnail: null,
  };

  constructor() {
    void this.load();
  }

  kinds(r: StorageReport): string[] {
    return Object.keys(r.by_kind).sort();
  }

  private apply(r: StorageReport): void {
    this.report.set(r);
    this.enabled = r.policy.enabled;
    this.grace = r.policy.grace_days;
    this.quotaGb = r.policy.quota_bytes ? String(r.policy.quota_bytes / 1e9) : '';
    this.ttl = { ...r.policy.ttl_days };
  }

  private async load(): Promise<void> {
    try {
      const [r, t] = await Promise.all([this.api.report(), this.api.trash()]);
      this.apply(r);
      this.trash.set(t);
    } catch (e) {
      this.error.set(errorMessage(e));
    }
  }

  private async act(fn: () => Promise<void>): Promise<void> {
    this.busy.set(true);
    this.error.set('');
    this.note.set('');
    try {
      await fn();
    } catch (e) {
      this.error.set(errorMessage(e));
    } finally {
      this.busy.set(false);
    }
  }

  save(): Promise<void> {
    return this.act(async () => {
      const gb = String(this.quotaGb ?? '').trim();
      const ttl: Record<string, number | null> = {};
      for (const k of KINDS) {
        const v = this.ttl[k];
        ttl[k] = v === null || (v as unknown) === '' ? null : Number(v);
      }
      this.apply(
        await this.api.savePolicy({
          enabled: this.enabled,
          grace_days: Number(this.grace),
          ttl_days: ttl,
          quota_bytes: gb ? Math.round(Number(gb) * 1e9) : null,
        }),
      );
      this.plan.set(null);
      this.note.set('Rules saved.');
    });
  }

  preview(): Promise<void> {
    return this.act(async () => this.plan.set(await this.api.cleanup(true)));
  }

  runCleanup(): Promise<void> {
    return this.act(async () => {
      const done = await this.api.cleanup(false);
      this.cleanDialog().close();
      this.plan.set(null);
      this.note.set(
        `Hid ${done.expired_now ?? 0} file(s) and removed ${done.purged_now ?? 0} for good (${formatBytes(done.freed_bytes ?? 0)} freed).`,
      );
      await this.refresh();
    });
  }

  pick(id: string, on: boolean): void {
    this.picked.update((s) => {
      const n = new Set(s);
      if (on) n.add(id);
      else n.delete(id);
      return n;
    });
  }

  restore(): Promise<void> {
    return this.act(async () => {
      const r = await this.api.restore([...this.picked()]);
      this.picked.set(new Set());
      this.note.set(
        `Restored ${r.restored.length} file(s).` +
          (r.gone.length ? ` ${r.gone.length} could not come back: already removed.` : ''),
      );
      await this.refresh();
    });
  }

  checkOrphans(): Promise<void> {
    return this.act(async () => this.orphans.set(await this.api.orphans(true)));
  }

  sweep(): Promise<void> {
    return this.act(async () => {
      const r = await this.api.orphans(false);
      this.orphanDialog().close();
      this.orphans.set(null);
      this.note.set(
        `Removed ${r.counts.files_without_row} stray file(s); ${r.counts.rows_without_file} record(s) went to the trash.`,
      );
      await this.refresh();
    });
  }

  private async refresh(): Promise<void> {
    const [r, t] = await Promise.all([this.api.report(), this.api.trash()]);
    this.apply(r);
    this.trash.set(t);
  }
}
