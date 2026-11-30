import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';

import { errorMessage } from '../../core/api';
import { AutomationApi } from '../../core/automation-api.service';
import { AutomationSettings } from '../../core/models';

/** Admin controls for automation: the emergency pause, spend caps (a hard stop) and the failure webhook. */
@Component({
  selector: 'app-automation-settings',
  imports: [FormsModule],
  template: `
    <section class="card mt-6 max-w-2xl" aria-labelledby="auto-h">
      <h2 id="auto-h" class="text-base font-semibold">Automation</h2>
      @if (error()) {
        <p class="alert-error mt-3" role="alert">{{ error() }}</p>
      }
      @if (s(); as st) {
        <div class="mt-3 rounded-md border border-zinc-200 p-3 dark:border-zinc-800">
          <h3 class="text-sm font-semibold">Emergency pause</h3>
          @if (st.paused) {
            <p class="mt-1 text-sm" role="status">
              Automation is <strong>paused</strong
              >{{ st.pause_reason ? ': ' + st.pause_reason : '' }}. Nothing new starts, and runs
              that were going were stopped.
            </p>
            <button
              type="button"
              class="btn btn-primary mt-2"
              [disabled]="busy()"
              (click)="resume()"
            >
              Resume automation
            </button>
          } @else {
            <p class="mt-1 text-sm text-zinc-700 dark:text-zinc-300">
              Stops every automatic run at once and cancels the work in progress. Stopped runs stay
              stopped until someone presses Retry.
            </p>
            <label class="label mt-2" for="pause-why">Reason (shown to everyone)</label>
            <input
              id="pause-why"
              class="input"
              [(ngModel)]="reason"
              name="reason"
              maxlength="300"
            />
            <button type="button" class="btn btn-danger mt-2" [disabled]="busy()" (click)="pause()">
              Pause all automation
            </button>
          }
        </div>

        <form class="mt-4" (ngSubmit)="saveCaps()" aria-labelledby="caps-h">
          <h3 id="caps-h" class="text-sm font-semibold">Limits</h3>
          <p class="mt-1 text-sm text-zinc-700 dark:text-zinc-300">
            Spend caps count all AI spend, in US dollars, and stop automatic runs before the next
            step that uses a model. A single step can go past the cap, because it is checked between
            steps. A hosted model with no known price cannot be counted, so with a cap set it stops
            the run; local models are free. Leave blank for no cap.
          </p>
          <div class="mt-2 grid gap-3 sm:grid-cols-3">
            <div>
              <label class="label" for="cap-day">Most per day ($)</label>
              <input id="cap-day" class="input" name="day" [(ngModel)]="day" inputmode="decimal" />
              <p class="mt-1 text-xs text-zinc-600 dark:text-zinc-400">
                Spent today: \${{ st.spent_day }}
              </p>
            </div>
            <div>
              <label class="label" for="cap-month">Most per month ($)</label>
              <input
                id="cap-month"
                class="input"
                name="month"
                [(ngModel)]="month"
                inputmode="decimal"
              />
              <p class="mt-1 text-xs text-zinc-600 dark:text-zinc-400">
                Spent this month: \${{ st.spent_month }}
              </p>
            </div>
            <div>
              <label class="label" for="cap-active">Runs at once</label>
              <input
                id="cap-active"
                class="input"
                type="number"
                min="1"
                max="10"
                name="active"
                [(ngModel)]="active"
              />
            </div>
          </div>
          @if (st.unpriced_calls_this_month > 0) {
            <p class="mt-2 text-sm text-amber-800 dark:text-amber-300" role="note">
              {{ st.unpriced_calls_this_month }} call{{
                st.unpriced_calls_this_month === 1 ? '' : 's'
              }}
              this month used a model with no known price. While a cap is set, automatic runs that
              use a model will stop until you add the price under AI.
            </p>
          }
          <button type="submit" class="btn btn-primary mt-3" [disabled]="busy()">
            Save limits
          </button>
        </form>

        <form class="mt-4" (ngSubmit)="saveWebhook()" aria-labelledby="hook-h">
          <h3 id="hook-h" class="text-sm font-semibold">Webhook for problems</h3>
          <p class="mt-1 text-sm text-zinc-700 dark:text-zinc-300">
            Failures, stopped runs and pauses are always shown in the app. A webhook also sends them
            to a chat or phone service (it receives a JSON message with text, title and body). The
            address is a secret: it is stored encrypted and never shown again. Addresses on private
            networks are refused.
          </p>
          @if (st.webhook_configured) {
            <p class="mt-2 text-sm">
              Saved: <code>{{ st.webhook_mask }}</code>
            </p>
          }
          <label class="label mt-2" for="hook-url">{{
            st.webhook_configured ? 'Replace the address' : 'Address'
          }}</label>
          <input
            id="hook-url"
            class="input"
            name="hook"
            [(ngModel)]="hook"
            placeholder="https://"
            autocomplete="off"
          />
          <div class="mt-2 flex flex-wrap gap-2">
            <button type="submit" class="btn btn-primary" [disabled]="busy() || !hook.trim()">
              Save webhook
            </button>
            @if (st.webhook_configured) {
              <button
                type="button"
                class="btn btn-secondary"
                [disabled]="busy()"
                (click)="testHook()"
              >
                Send a test
              </button>
              <button
                type="button"
                class="btn btn-secondary"
                [disabled]="busy()"
                (click)="removeHook()"
              >
                Remove webhook
              </button>
            }
          </div>
          @if (note()) {
            <p class="mt-2 text-sm" role="status">{{ note() }}</p>
          }
        </form>
      } @else if (!error()) {
        <p class="mt-2 text-sm text-zinc-600 dark:text-zinc-400">Loading…</p>
      }
    </section>
  `,
})
export class AutomationSettingsSection {
  private readonly api = inject(AutomationApi);

  readonly s = signal<AutomationSettings | null>(null);
  readonly error = signal('');
  readonly note = signal('');
  readonly busy = signal(false);
  reason = '';
  day = '';
  month = '';
  active = 2;
  hook = '';

  constructor() {
    void this.load();
  }

  private apply(st: AutomationSettings): void {
    this.s.set(st);
    this.day = st.max_spend_day ?? '';
    this.month = st.max_spend_month ?? '';
    this.active = st.max_active_runs;
  }

  private async load(): Promise<void> {
    try {
      this.apply(await this.api.settings());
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

  pause(): Promise<void> {
    return this.act(async () => {
      const r = await this.api.pauseAll(this.reason.trim());
      this.note.set(
        `Paused. ${r.halted_runs} run${r.halted_runs === 1 ? ' was' : 's were'} stopped.`,
      );
      this.apply(await this.api.settings());
    });
  }

  resume(): Promise<void> {
    return this.act(async () => {
      await this.api.resume();
      this.apply(await this.api.settings());
    });
  }

  saveCaps(): Promise<void> {
    return this.act(async () => {
      this.apply(
        await this.api.saveCaps({
          max_spend_day: String(this.day ?? '').trim() || null,
          max_spend_month: String(this.month ?? '').trim() || null,
          max_active_runs: Number(this.active),
        }),
      );
      this.note.set('Limits saved.');
    });
  }

  saveWebhook(): Promise<void> {
    return this.act(async () => {
      await this.api.saveWebhook(this.hook.trim());
      this.hook = '';
      this.apply(await this.api.settings());
      this.note.set('Webhook saved.');
    });
  }

  removeHook(): Promise<void> {
    return this.act(async () => {
      await this.api.saveWebhook(null);
      this.apply(await this.api.settings());
      this.note.set('Webhook removed.');
    });
  }

  testHook(): Promise<void> {
    return this.act(async () => {
      await this.api.testWebhook();
      this.note.set(
        'A test message was sent. If it does not arrive, the reason shows in your notifications.',
      );
    });
  }
}
