import { DatePipe } from '@angular/common';
import { Component, OnDestroy, OnInit, inject, signal } from '@angular/core';
import { Router } from '@angular/router';
import { LucideBell } from '@lucide/angular';

import { errorMessage } from '../../core/api';
import { AutomationApi } from '../../core/automation-api.service';
import { AppNotification, AutomationStatus } from '../../core/models';

const POLL_MS = 30_000;

/** The bell in the header, and the banner shown to everyone while an admin has paused automation. */
@Component({
  selector: 'app-notifications',
  imports: [LucideBell, DatePipe],
  template: `
    <div class="relative">
      <button
        type="button"
        class="btn btn-secondary px-2.5"
        [attr.aria-expanded]="open()"
        aria-controls="notif-panel"
        (click)="toggle()"
      >
        <svg lucideBell class="size-4" aria-hidden="true"></svg>
        <span class="sr-only">Notifications</span>
        @if (unread() > 0) {
          <span class="badge" data-testid="unread"
            >{{ unread() }}<span class="sr-only"> unread</span></span
          >
        }
      </button>
      @if (open()) {
        <section
          id="notif-panel"
          aria-label="Notifications"
          class="absolute right-0 z-20 mt-2 w-96 max-w-[90vw] rounded-lg border border-zinc-300 bg-white p-3 shadow-lg dark:border-zinc-700 dark:bg-zinc-900"
        >
          <div class="flex items-center justify-between">
            <h2 class="text-sm font-semibold">Notifications</h2>
            @if (unread() > 0) {
              <button type="button" class="text-sm underline" (click)="readAll()">
                Mark all as read
              </button>
            }
          </div>
          @if (error()) {
            <p class="alert-error mt-2" role="alert">{{ error() }}</p>
          }
          @if (items().length) {
            <ul class="mt-2 max-h-96 divide-y divide-zinc-200 overflow-y-auto dark:divide-zinc-800">
              @for (n of items(); track n.id) {
                <li class="py-2 text-sm">
                  <button type="button" class="w-full text-left" (click)="go(n)">
                    <span [class.font-semibold]="!n.read">{{ n.title }}</span>
                    @if (!n.read) {
                      <span class="badge ml-1">new</span>
                    }
                    <span class="mt-0.5 block text-zinc-700 dark:text-zinc-300">{{ n.body }}</span>
                    <span class="mt-0.5 block text-xs text-zinc-600 dark:text-zinc-400">
                      {{ n.created_at | date: 'medium' }}
                    </span>
                  </button>
                  @if (n.webhook_status === 'failed') {
                    <p class="mt-1 text-xs text-red-800 dark:text-red-300">
                      The webhook did not get this: {{ n.webhook_error }}
                    </p>
                  }
                </li>
              }
            </ul>
          } @else {
            <p class="mt-2 text-sm text-zinc-700 dark:text-zinc-300">Nothing yet.</p>
          }
        </section>
      }
    </div>
  `,
})
export class NotificationsBell implements OnInit, OnDestroy {
  private readonly api = inject(AutomationApi);
  private readonly router = inject(Router);

  readonly items = signal<AppNotification[]>([]);
  readonly unread = signal(0);
  readonly open = signal(false);
  readonly error = signal('');
  readonly status = signal<AutomationStatus>({
    paused: false,
    pause_reason: null,
    paused_at: null,
  });
  private timer: ReturnType<typeof setInterval> | undefined;

  ngOnInit(): void {
    void this.refresh();
    this.timer = setInterval(() => void this.refresh(), POLL_MS);
  }

  ngOnDestroy(): void {
    clearInterval(this.timer);
  }

  async refresh(): Promise<void> {
    try {
      const [n, s] = await Promise.all([this.api.notifications(), this.api.status()]);
      this.items.set(n.items);
      this.unread.set(n.unread);
      this.status.set(s);
      this.error.set('');
    } catch (e) {
      this.error.set(errorMessage(e)); // a failed poll is shown only when the panel is open
    }
  }

  async toggle(): Promise<void> {
    this.open.update((v) => !v);
    if (this.open()) await this.refresh();
  }

  async readAll(): Promise<void> {
    try {
      await this.api.markRead(null);
      await this.refresh();
    } catch (e) {
      this.error.set(errorMessage(e));
    }
  }

  async go(n: AppNotification): Promise<void> {
    try {
      if (!n.read) await this.api.markRead(n.id);
    } catch {
      // opening the link matters more than the read mark
    }
    this.open.set(false);
    if (n.link) await this.router.navigateByUrl(n.link);
    void this.refresh();
  }
}
