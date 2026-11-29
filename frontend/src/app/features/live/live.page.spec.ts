import { TestBed } from '@angular/core/testing';
import { ActivatedRoute, provideRouter } from '@angular/router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { AuthService } from '../../core/auth.service';
import { LiveApi } from '../../core/live-api.service';
import { MediaApi } from '../../core/media-api.service';
import { LivePage } from './live.page';

describe('LivePage', () => {
  const api = { list: vi.fn(), create: vi.fn() };
  const media = { getProject: vi.fn(), features: vi.fn() };
  let role = 'editor';
  let ingest = false;

  beforeEach(() => {
    for (const f of [...Object.values(api), ...Object.values(media)]) f.mockReset();
    role = 'editor';
    ingest = false;
    api.list.mockResolvedValue({ items: [], service_running: true, max_sessions: 2 });
    media.getProject.mockImplementation(async () => ({ id: 'p1', name: 'Podcast', my_role: role }));
    media.features.mockImplementation(async () => ({ ingest_enabled: ingest }));
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: LiveApi, useValue: api },
        { provide: MediaApi, useValue: media },
        { provide: AuthService, useValue: { user: () => ({ role }) } },
        { provide: ActivatedRoute, useValue: { snapshot: { paramMap: new Map([['id', 'p1']]) } } },
      ],
    });
  });

  async function render() {
    const f = TestBed.createComponent(LivePage);
    f.detectChanges();
    await vi.waitFor(() => expect(api.list).toHaveBeenCalled());
    await f.whenStable();
    f.detectChanges();
    return f;
  }
  const root = (f: { nativeElement: unknown }): HTMLElement => f.nativeElement as HTMLElement;
  const text = (f: { nativeElement: unknown }) => root(f).textContent ?? '';

  it('says plainly when the live service is not running and blocks creating a session', async () => {
    api.list.mockResolvedValue({ items: [], service_running: false, max_sessions: 2 });
    const f = await render();
    expect(text(f)).toContain('The live service is not running');
    const create = Array.from(root(f).querySelectorAll('button')).find(
      (b) => b.textContent?.trim() === 'Create session',
    );
    expect(create?.disabled).toBe(true);
  });

  it('shows the stream key once, right after creating an OBS session', async () => {
    api.create.mockResolvedValue({
      id: 's1',
      status: 'waiting',
      title: 'Show',
      publish: { server: 'rtmp://localhost:1935/live', stream_key: 's1?key=abc' },
    });
    const f = await render();
    (root(f).querySelector('form') as HTMLFormElement).dispatchEvent(new Event('submit'));
    await vi.waitFor(() => expect(api.create).toHaveBeenCalled());
    await f.whenStable();
    f.detectChanges();
    expect(root(f).querySelector('[data-testid=obs-key]')?.textContent).toContain('s1?key=abc');
    expect(text(f)).toContain('shown once');
    expect(text(f)).toContain('keyframe interval to 2 seconds');
    expect(api.create.mock.calls[0][1].kind).toBe('rtmp');
  });

  it('only offers live links when an admin has turned link downloads on, and labels them unverified', async () => {
    let f = await render();
    const link = () => root(f).querySelector('input[value=link]') as HTMLInputElement;
    expect(link().disabled).toBe(true);
    ingest = true;
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: LiveApi, useValue: api },
        { provide: MediaApi, useValue: media },
        { provide: AuthService, useValue: { user: () => ({ role }) } },
        { provide: ActivatedRoute, useValue: { snapshot: { paramMap: new Map([['id', 'p1']]) } } },
      ],
    });
    f = await render();
    expect(link().disabled).toBe(false);
    link().click();
    f.detectChanges();
    expect(text(f)).toContain('Not verified against YouTube');
  });

  it('gives a viewer no form', async () => {
    role = 'viewer';
    const f = await render();
    expect(root(f).querySelector('form')).toBeNull();
  });
});
