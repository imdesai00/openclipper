import { DatePipe } from '@angular/common';
import { Component, computed, inject, signal, viewChild } from '@angular/core';
import { FormsModule } from '@angular/forms';

import { errorMessage } from '../../core/api';
import { ApiTokenInfo, NewApiToken, TokenScope } from '../../core/models';
import { TokensApi } from '../../core/tokens-api.service';
import { ConfirmDialogComponent } from '../../shared/confirm-dialog.component';

const SCOPES: { key: TokenScope; label: string; help: string }[] = [
  { key: 'read', label: 'Read', help: 'Look at projects, videos, transcripts, clips and reports.' },
  {
    key: 'write',
    label: 'Write',
    help: 'Create projects and clips, start transcription, highlights and renders.',
  },
  {
    key: 'delete',
    label: 'Delete',
    help: 'Delete things. Deleting a project always needs a second confirmation.',
  },
];

@Component({
  selector: 'app-tokens-page',
  imports: [FormsModule, DatePipe, ConfirmDialogComponent],
  template: `
    <h1 class="text-2xl font-semibold tracking-tight">API tokens</h1>
    <p class="mt-2 max-w-3xl text-sm text-zinc-700 dark:text-zinc-300">
      A token lets Claude (or another program) work in OpenClipper as <strong>you</strong>, with
      only the permissions you tick, and never more than your own account has. Everything it does is
      recorded. A token cannot sign in, change accounts, reach AI keys or settings, or make other
      tokens. Treat it like a password: it is shown once.
    </p>

    @if (error()) {
      <p class="alert-error mt-3" role="alert">{{ error() }}</p>
    }

    @if (fresh(); as t) {
      <section class="card mt-6 max-w-3xl border-amber-400" aria-labelledby="new-h" role="status">
        <h2 id="new-h" class="text-base font-semibold">Copy your token now: {{ t.name }}</h2>
        <p class="mt-1 text-sm text-zinc-700 dark:text-zinc-300">
          It will not be shown again. If you lose it, revoke it and make another.
        </p>
        <label class="label mt-3" for="tok">Token</label>
        <input
          id="tok"
          class="input font-mono"
          readonly
          [value]="t.token"
          (focus)="select($event)"
        />
        <div class="mt-2 flex flex-wrap gap-2">
          <button type="button" class="btn btn-secondary" (click)="copy(t.token, 'token')">
            Copy token
          </button>
          <button type="button" class="btn btn-secondary" (click)="dismiss()">
            I have saved it
          </button>
          @if (copied()) {
            <span class="self-center text-sm" role="status">Copied {{ copied() }}.</span>
          }
        </div>
        <h3 class="mt-4 text-sm font-semibold">For Claude Desktop</h3>
        <p class="mt-1 text-sm text-zinc-700 dark:text-zinc-300">
          Add this to <code>claude_desktop_config.json</code> and change the folder to where you
          keep OpenClipper. It needs
          <a class="underline" href="https://docs.astral.sh/uv/">uv</a> installed.
        </p>
        <label class="label mt-2" for="cfg">Configuration</label>
        <textarea
          id="cfg"
          class="input font-mono text-xs"
          rows="14"
          readonly
          [value]="config(t)"
        ></textarea>
        <button
          type="button"
          class="btn btn-secondary mt-2"
          (click)="copy(config(t), 'configuration')"
        >
          Copy configuration
        </button>
      </section>
    }

    <form class="card mt-6 max-w-3xl space-y-4" (ngSubmit)="create()" aria-labelledby="make-h">
      <h2 id="make-h" class="text-base font-semibold">Make a token</h2>
      <div>
        <label class="label" for="t-name">Name (so you know what it is for)</label>
        <input id="t-name" class="input" name="name" [(ngModel)]="name" maxlength="100" required />
      </div>
      <fieldset>
        <legend class="label">What it may do</legend>
        @for (s of scopes; track s.key) {
          <label class="mt-1 flex items-start gap-2 text-sm">
            <input
              type="checkbox"
              class="mt-0.5"
              [name]="'scope-' + s.key"
              [checked]="picked().includes(s.key)"
              (change)="toggle(s.key, $any($event.target).checked)"
            />
            <span
              ><strong>{{ s.label }}</strong
              >: {{ s.help }}</span
            >
          </label>
        }
      </fieldset>
      <div>
        <label class="label" for="t-days">Lasts</label>
        <select id="t-days" class="input w-48" name="days" [(ngModel)]="days">
          <option [ngValue]="7">7 days</option>
          <option [ngValue]="30">30 days</option>
          <option [ngValue]="90">90 days</option>
          <option [ngValue]="365">1 year</option>
        </select>
        <p class="mt-1 text-xs text-zinc-600 dark:text-zinc-400">A token cannot be permanent.</p>
      </div>
      <button type="submit" class="btn btn-primary" [disabled]="busy() || !picked().length">
        Make token
      </button>
    </form>

    <section class="mt-6 max-w-4xl" aria-labelledby="list-h">
      <h2 id="list-h" class="text-base font-semibold">Your tokens</h2>
      @if (tokens().length) {
        <ul
          class="mt-2 divide-y divide-zinc-200 text-sm dark:divide-zinc-800"
          aria-label="Your tokens"
        >
          @for (t of tokens(); track t.id) {
            <li class="flex flex-wrap items-center justify-between gap-2 py-3">
              <div>
                <strong>{{ t.name }}</strong>
                <code class="ml-2">{{ t.prefix }}…</code>
                <span class="badge ml-2">{{ state(t) }}</span>
                <p class="text-xs text-zinc-600 dark:text-zinc-400">
                  {{ t.scopes.join(', ') }} · expires {{ t.expires_at | date: 'mediumDate' }} ·
                  {{
                    t.last_used_at ? 'last used ' + (t.last_used_at | date: 'medium') : 'never used'
                  }}
                </p>
              </div>
              @if (state(t) === 'Active') {
                <button type="button" class="btn btn-secondary" (click)="ask(t)">Revoke</button>
              }
            </li>
          }
        </ul>
      } @else if (loaded()) {
        <p class="mt-2 text-sm text-zinc-700 dark:text-zinc-300">No tokens yet.</p>
      }
    </section>

    <app-confirm-dialog
      #dlg
      heading="Revoke this token?"
      message="Anything using it stops working straight away. This cannot be undone."
      actionLabel="Revoke token"
      [busy]="busy()"
      (confirmed)="revoke()"
    />
  `,
})
export class TokensPage {
  private readonly api = inject(TokensApi);
  readonly dlg = viewChild.required<ConfirmDialogComponent>('dlg');

  readonly scopes = SCOPES;
  readonly tokens = signal<ApiTokenInfo[]>([]);
  readonly fresh = signal<NewApiToken | null>(null);
  readonly picked = signal<TokenScope[]>(['read']);
  readonly loaded = signal(false);
  readonly busy = signal(false);
  readonly error = signal('');
  readonly copied = signal('');
  readonly hasPicked = computed(() => this.picked().length > 0);
  name = '';
  days = 90;
  private pending: ApiTokenInfo | null = null;

  constructor() {
    void this.load();
  }

  private async load(): Promise<void> {
    try {
      this.tokens.set(await this.api.list());
    } catch (e) {
      this.error.set(errorMessage(e));
    } finally {
      this.loaded.set(true);
    }
  }

  state(t: ApiTokenInfo): 'Active' | 'Revoked' | 'Expired' {
    return t.revoked ? 'Revoked' : t.expired ? 'Expired' : 'Active';
  }

  toggle(s: TokenScope, on: boolean): void {
    this.picked.update((p) => (on ? [...p, s] : p.filter((x) => x !== s)));
  }

  select(e: Event): void {
    (e.target as HTMLInputElement).select();
  }

  config(t: NewApiToken): string {
    return JSON.stringify(
      {
        mcpServers: {
          openclipper: {
            command: 'uv',
            args: ['run', '--project', '/path/to/openclipper/mcp', 'openclipper-mcp', 'stdio'],
            env: { OPENCLIPPER_URL: window.location.origin, OPENCLIPPER_TOKEN: t.token },
          },
        },
      },
      null,
      2,
    );
  }

  async copy(text: string, what: string): Promise<void> {
    try {
      await navigator.clipboard.writeText(text);
      this.copied.set(what);
    } catch {
      this.error.set('Your browser did not allow copying. Select the text and copy it yourself.');
    }
  }

  dismiss(): void {
    this.fresh.set(null);
    this.copied.set('');
  }

  async create(): Promise<void> {
    this.busy.set(true);
    this.error.set('');
    try {
      const t = await this.api.create(this.name.trim(), this.picked(), this.days);
      this.fresh.set(t);
      this.name = '';
      this.tokens.set(await this.api.list());
    } catch (e) {
      this.error.set(errorMessage(e));
    } finally {
      this.busy.set(false);
    }
  }

  ask(t: ApiTokenInfo): void {
    this.pending = t;
    this.dlg().open();
  }

  async revoke(): Promise<void> {
    if (!this.pending) return;
    this.busy.set(true);
    try {
      await this.api.revoke(this.pending.id);
      this.tokens.set(await this.api.list());
      this.dlg().close();
    } catch (e) {
      this.error.set(errorMessage(e));
    } finally {
      this.busy.set(false);
    }
  }
}
