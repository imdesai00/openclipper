import { TestBed } from '@angular/core/testing';
import { ActivatedRoute, provideRouter } from '@angular/router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { AuthService } from '../../core/auth.service';
import { AutomationApi } from '../../core/automation-api.service';
import { MediaApi } from '../../core/media-api.service';
import { AutomationRule } from '../../core/models';
import { AutomationPage } from './automation.page';

const rule = (over: Partial<AutomationRule> = {}): AutomationRule => ({
  id: 'r1',
  project_id: 'p1',
  name: 'Weekly podcast',
  enabled: true,
  mode: 'semi',
  trigger: { type: 'source_ready' },
  steps: ['transcribe', 'highlights', 'clips'],
  config: { max_clips: 3, min_score: 60, platforms: ['youtube'] },
  limits: { max_clips_per_day: 5 },
  include_existing: false,
  last_fired_at: null,
  created_at: '',
  ...over,
});

describe('AutomationPage', () => {
  const api = {
    rules: vi.fn(),
    createRule: vi.fn(),
    updateRule: vi.fn(),
    deleteRule: vi.fn(),
    runs: vi.fn(),
    startRun: vi.fn(),
    status: vi.fn(),
  };
  const media = { getProject: vi.fn(), listSources: vi.fn() };
  let role = 'editor';

  beforeEach(() => {
    for (const f of [...Object.values(api), ...Object.values(media)]) f.mockReset();
    role = 'editor';
    api.rules.mockResolvedValue([rule()]);
    api.runs.mockResolvedValue([]);
    api.status.mockResolvedValue({ paused: false, pause_reason: null, paused_at: null });
    media.getProject.mockImplementation(async () => ({ id: 'p1', name: 'Podcast', my_role: role }));
    media.listSources.mockResolvedValue([
      { id: 's1', title: 'Episode 12', status: 'ready' },
      { id: 's2', title: 'Still working', status: 'processing' },
    ]);
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: AutomationApi, useValue: api },
        { provide: MediaApi, useValue: media },
        { provide: AuthService, useValue: { user: () => ({ role }) } },
        { provide: ActivatedRoute, useValue: { snapshot: { paramMap: new Map([['id', 'p1']]) } } },
      ],
    });
  });

  async function render() {
    const f = TestBed.createComponent(AutomationPage);
    f.detectChanges();
    await vi.waitFor(() => expect(api.rules).toHaveBeenCalled());
    await f.whenStable();
    f.detectChanges();
    return f;
  }
  const el = (f: { nativeElement: HTMLElement }) => f.nativeElement;
  const click = (f: { nativeElement: HTMLElement; detectChanges(): void }, label: string) => {
    const b = Array.from(el(f).querySelectorAll('button')).find(
      (x) => x.textContent?.trim() === label,
    );
    expect(b, `button "${label}"`).toBeTruthy();
    (b as HTMLElement).click();
    f.detectChanges();
  };

  it('describes each rule in plain words and says nothing is published', async () => {
    const f = await render();
    const t = el(f).textContent ?? '';
    expect(t).toContain('Weekly podcast');
    expect(t).toContain(
      'Starts when a video finishes processing: transcribe, find highlights, make clips.',
    );
    expect(t).toContain(
      'Up to 3 clips a video, highlight score at least 60, at most 5 clips a day',
    );
    expect(t).toContain('Nothing is published anywhere');
  });

  it('only lets ready videos be picked for a manual run', async () => {
    const f = await render();
    const options = Array.from(el(f).querySelectorAll('select option')).map((o) =>
      o.textContent?.trim(),
    );
    expect(options).toContain('Episode 12');
    expect(options).not.toContain('Still working');
  });

  it('gives a viewer no way to change anything', async () => {
    role = 'viewer';
    const f = await render();
    expect(el(f).querySelector('form')).toBeNull();
    const labels = Array.from(el(f).querySelectorAll('button')).map((b) => b.textContent?.trim());
    expect(labels).not.toContain('New rule');
    expect(labels).not.toContain('Switch off');
    expect(labels).not.toContain('Delete');
  });

  it('removing a step removes the steps that need it, so the form cannot be saved invalid', async () => {
    const f = await render();
    click(f, 'New rule');
    const page = f.componentInstance;
    expect(page.draft().steps).toEqual(['transcribe', 'highlights', 'clips', 'metadata', 'render']);
    page.toggleStep('clips', false);
    expect(page.draft().steps).toEqual(['transcribe', 'highlights']); // metadata and render needed clips
    page.toggleStep('highlights', false);
    expect(page.draft().steps).toEqual(['transcribe']);
    page.toggleStep('clips', true); // clips without highlights is not possible
    expect(page.draft().steps).toEqual(['transcribe']);
  });

  it('saves exactly what the form says, with no limit when the box is empty', async () => {
    api.createRule.mockResolvedValue(rule());
    const f = await render();
    click(f, 'New rule');
    const page = f.componentInstance;
    page.draft.update((d) => ({
      ...d,
      name: ' Nightly ',
      trigger: 'schedule',
      everyMinutes: 120,
      maxClips: 2,
      minScore: 70,
      dailyLimit: '',
      enabled: true,
      includeExisting: true,
    }));
    await page.save();
    expect(api.createRule).toHaveBeenCalledWith('p1', {
      name: 'Nightly',
      mode: 'semi',
      trigger: { type: 'schedule', every_minutes: 120 },
      steps: ['transcribe', 'highlights', 'clips', 'metadata', 'render'],
      config: { max_clips: 2, min_score: 70, platforms: ['generic', 'youtube', 'instagram'] },
      limits: { max_clips_per_day: null },
      include_existing: true,
      enabled: true,
    });
  });

  it('shows the server reason when a rule is refused', async () => {
    const { HttpErrorResponse } = await import('@angular/common/http');
    api.createRule.mockRejectedValue(
      new HttpErrorResponse({
        status: 400,
        error: {
          code: 'invalid_rule',
          message: 'max_clips must be 1 to 20.',
          details: null,
          request_id: null,
        },
      }),
    );
    const f = await render();
    click(f, 'New rule');
    f.componentInstance.draft.update((d) => ({ ...d, name: 'x' }));
    await f.componentInstance.save();
    f.detectChanges();
    expect(el(f).querySelector('[role=alert]')?.textContent).toContain(
      'max_clips must be 1 to 20.',
    );
    expect(el(f).querySelector('form')).toBeTruthy(); // stays open so nothing typed is lost
  });

  it('switches a rule off with a partial update', async () => {
    api.updateRule.mockResolvedValue(rule({ enabled: false }));
    const f = await render();
    click(f, 'Switch off');
    await vi.waitFor(() => expect(api.updateRule).toHaveBeenCalledWith('r1', { enabled: false }));
  });

  it('tells everyone when an admin has paused automation', async () => {
    api.status.mockResolvedValue({ paused: true, pause_reason: 'too costly', paused_at: 'x' });
    const f = await render();
    expect(el(f).textContent).toContain('Automation is paused: too costly');
  });
});
