import { TestBed } from '@angular/core/testing';
import { ActivatedRoute, provideRouter } from '@angular/router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { AuthService } from '../../core/auth.service';
import { LiveApi } from '../../core/live-api.service';
import { MediaApi } from '../../core/media-api.service';
import { clock } from './format';
import { LiveMonitorPage } from './live-monitor.page';

const session = (over: Record<string, unknown> = {}) => ({
  id: 's1',
  project_id: 'p1',
  title: 'Friday show',
  kind: 'rtmp',
  status: 'live',
  error: null,
  timeline_ms: 125000,
  buffer: { segments: 20, from_ms: 0, to_ms: 125000 },
  window_minutes: 120,
  transcript_note: null,
  rtmp_server: 'rtmp://localhost:1935/live',
  ...over,
});

describe('clock', () => {
  it('formats minutes and hours', () => {
    expect(clock(83000)).toBe('1:23');
    expect(clock(3700000)).toBe('1:01:40');
    expect(clock(-5)).toBe('0:00');
  });
});

describe('LiveMonitorPage', () => {
  const api = { get: vi.fn(), transcript: vi.fn(), cut: vi.fn(), end: vi.fn() };
  const media = { getProject: vi.fn() };
  let role = 'editor';

  beforeEach(() => {
    for (const f of [...Object.values(api), ...Object.values(media)]) f.mockReset();
    role = 'editor';
    api.get.mockResolvedValue(session());
    api.transcript.mockResolvedValue({
      segments: [{ start_ms: 1000, end_ms: 3000, text: 'hello there' }],
    });
    media.getProject.mockImplementation(async () => ({ id: 'p1', name: 'Podcast', my_role: role }));
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: LiveApi, useValue: api },
        { provide: MediaApi, useValue: media },
        { provide: AuthService, useValue: { user: () => ({ role }) } },
        { provide: ActivatedRoute, useValue: { snapshot: { paramMap: new Map([['id', 's1']]) } } },
      ],
    });
  });

  async function render() {
    const f = TestBed.createComponent(LiveMonitorPage);
    f.detectChanges();
    await vi.waitFor(() => expect(api.transcript).toHaveBeenCalled());
    await f.whenStable();
    f.detectChanges();
    return f;
  }
  const root = (f: { nativeElement: unknown }): HTMLElement => f.nativeElement as HTMLElement;
  const text = (f: { nativeElement: unknown }) => root(f).textContent ?? '';

  it('shows status, what is recorded and the live transcript', async () => {
    const f = await render();
    expect(text(f)).toContain('Live: recording');
    expect(text(f)).toContain('2:05 recorded');
    expect(text(f)).toContain('hello there');
  });

  it('cuts the last minute and links to the new video', async () => {
    api.cut.mockResolvedValue({
      source_id: 'v9',
      range: { start_ms: 65000, end_ms: 125000, duration_ms: 60000, gaps_ms: 0, clamped: false },
    });
    const f = await render();
    const b = Array.from(root(f).querySelectorAll('button')).find(
      (x) => x.textContent?.trim() === 'Last minute',
    ) as HTMLElement;
    b.click();
    await vi.waitFor(() => expect(api.cut).toHaveBeenCalled());
    await f.whenStable();
    f.detectChanges();
    expect(api.cut.mock.calls[0][1].last_seconds).toBe(60);
    const a = root(f).querySelector('[data-testid=cuts] a') as HTMLAnchorElement;
    expect(a.getAttribute('href')).toBe('/sources/v9');
  });

  it('shows why the transcript is off instead of an empty box', async () => {
    api.get.mockResolvedValue(
      session({ transcript_note: 'Live transcript is off: the speech worker is not running.' }),
    );
    api.transcript.mockResolvedValue({ segments: [] });
    const f = await render();
    expect(text(f)).toContain('the speech worker is not running');
    expect(text(f)).toContain('Nothing transcribed yet');
  });

  it('gives a viewer no cut or end buttons', async () => {
    role = 'viewer';
    const f = await render();
    const labels = Array.from(root(f).querySelectorAll('button')).map((x) => x.textContent?.trim());
    expect(labels).not.toContain('Last minute');
    expect(labels).not.toContain('End session');
  });
});
