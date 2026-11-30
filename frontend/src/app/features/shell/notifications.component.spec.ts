import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { AutomationApi } from '../../core/automation-api.service';
import { AppNotification } from '../../core/models';
import { NotificationsBell } from './notifications.component';

const note = (over: Partial<AppNotification> = {}): AppNotification => ({
  id: 'n1',
  kind: 'automation_failed',
  title: 'Automation failed: Weekly',
  body: 'Finding highlights failed',
  link: '/projects/p1/automation',
  created_at: '2026-11-27T10:00:00Z',
  read: false,
  webhook_status: null,
  webhook_error: null,
  ...over,
});

describe('NotificationsBell', () => {
  const api = {
    notifications: vi.fn(),
    status: vi.fn(),
    markRead: vi.fn(),
  };

  beforeEach(() => {
    for (const f of Object.values(api)) f.mockReset();
    api.notifications.mockResolvedValue({
      items: [note(), note({ id: 'n2', read: true, title: 'Old' })],
      unread: 1,
    });
    api.status.mockResolvedValue({ paused: false, pause_reason: null, paused_at: null });
    api.markRead.mockResolvedValue(undefined);
    TestBed.configureTestingModule({
      providers: [provideRouter([]), { provide: AutomationApi, useValue: api }],
    });
  });

  async function render() {
    const f = TestBed.createComponent(NotificationsBell);
    f.detectChanges();
    await vi.waitFor(() => expect(api.notifications).toHaveBeenCalled());
    await f.whenStable();
    f.detectChanges();
    return f;
  }
  const el = (f: { nativeElement: HTMLElement }) => f.nativeElement;

  it('shows the unread count in text, and the list only when opened', async () => {
    const f = await render();
    expect(el(f).querySelector('[data-testid=unread]')?.textContent).toContain('1');
    expect(el(f).textContent).toContain('1 unread'.replace(' unread', '')); // visible number
    expect(el(f).querySelector('#notif-panel')).toBeNull();
    (el(f).querySelector('button') as HTMLElement).click();
    await f.whenStable();
    f.detectChanges();
    expect(el(f).querySelector('#notif-panel')?.textContent).toContain('Automation failed: Weekly');
    expect(el(f).querySelector('button')?.getAttribute('aria-expanded')).toBe('true');
  });

  it('marks one as read and goes to its page when clicked', async () => {
    const f = await render();
    const router = TestBed.inject(Router);
    const nav = vi.spyOn(router, 'navigateByUrl').mockResolvedValue(true);
    (el(f).querySelector('button') as HTMLElement).click();
    await f.whenStable();
    f.detectChanges();
    (el(f).querySelector('#notif-panel li button') as HTMLElement).click();
    await vi.waitFor(() => expect(api.markRead).toHaveBeenCalledWith('n1'));
    await vi.waitFor(() => expect(nav).toHaveBeenCalledWith('/projects/p1/automation'));
  });

  it('marks everything read', async () => {
    const f = await render();
    (el(f).querySelector('button') as HTMLElement).click();
    await f.whenStable();
    f.detectChanges();
    const all = Array.from(el(f).querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Mark all'),
    );
    (all as HTMLElement).click();
    await vi.waitFor(() => expect(api.markRead).toHaveBeenCalledWith(null));
  });

  it('says so when the webhook could not deliver a message', async () => {
    api.notifications.mockResolvedValue({
      items: [note({ webhook_status: 'failed', webhook_error: 'The webhook answered HTTP 500.' })],
      unread: 1,
    });
    const f = await render();
    (el(f).querySelector('button') as HTMLElement).click();
    await f.whenStable();
    f.detectChanges();
    expect(el(f).textContent).toContain(
      'The webhook did not get this: The webhook answered HTTP 500.',
    );
  });

  it('exposes the paused state for the banner', async () => {
    api.status.mockResolvedValue({ paused: true, pause_reason: 'too costly', paused_at: 'x' });
    const f = await render();
    expect(f.componentInstance.status().paused).toBe(true);
    expect(f.componentInstance.status().pause_reason).toBe('too costly');
  });
});
