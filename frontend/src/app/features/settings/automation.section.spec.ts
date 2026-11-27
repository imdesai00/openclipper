import { TestBed } from '@angular/core/testing';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { AutomationApi } from '../../core/automation-api.service';
import { AutomationSettings } from '../../core/models';
import { AutomationSettingsSection } from './automation.section';

const settings = (over: Partial<AutomationSettings> = {}): AutomationSettings => ({
  paused: false,
  pause_reason: null,
  paused_at: null,
  max_spend_day: null,
  max_spend_month: '50',
  max_active_runs: 2,
  webhook_configured: false,
  webhook_mask: null,
  spent_day: '0.5000',
  spent_month: '3.2000',
  unpriced_calls_this_month: 0,
  ...over,
});

describe('AutomationSettingsSection', () => {
  const api = {
    settings: vi.fn(),
    saveCaps: vi.fn(),
    pauseAll: vi.fn(),
    resume: vi.fn(),
    saveWebhook: vi.fn(),
    testWebhook: vi.fn(),
  };

  beforeEach(() => {
    for (const f of Object.values(api)) f.mockReset();
    api.settings.mockResolvedValue(settings());
    TestBed.configureTestingModule({ providers: [{ provide: AutomationApi, useValue: api }] });
  });

  async function render() {
    const f = TestBed.createComponent(AutomationSettingsSection);
    f.detectChanges();
    await vi.waitFor(() => expect(f.componentInstance.s()).not.toBeNull());
    await f.whenStable();
    f.detectChanges();
    return f;
  }
  const el = (f: { nativeElement: HTMLElement }) => f.nativeElement;

  it('shows real spend figures and the saved caps', async () => {
    const f = await render();
    const t = el(f).textContent ?? '';
    expect(t).toContain('Spent today: $0.5000');
    expect(t).toContain('Spent this month: $3.2000');
    expect((el(f).querySelector('#cap-month') as HTMLInputElement).value).toBe('50');
    expect((el(f).querySelector('#cap-day') as HTMLInputElement).value).toBe('');
  });

  it('is honest about the cap: it is checked between steps and unknown prices stop runs', async () => {
    const t = el(await render()).textContent ?? '';
    expect(t).toContain('A single step can go past the cap');
    expect(t).toContain('no known price cannot be counted');
  });

  it('warns when calls with no known price exist', async () => {
    api.settings.mockResolvedValue(settings({ unpriced_calls_this_month: 2 }));
    const f = await render();
    expect(el(f).querySelector('[role=note]')?.textContent).toContain('2 calls');
  });

  it('pauses with a reason and reports how many runs it stopped', async () => {
    api.pauseAll.mockResolvedValue({ paused: true, halted_runs: 2 });
    const f = await render();
    f.componentInstance.reason = ' too costly ';
    api.settings.mockResolvedValue(settings({ paused: true, pause_reason: 'too costly' }));
    await f.componentInstance.pause();
    f.detectChanges();
    expect(api.pauseAll).toHaveBeenCalledWith('too costly');
    expect(el(f).textContent).toContain('2 runs were stopped');
    expect(el(f).textContent).toContain('Resume automation');
  });

  it('saves caps as text, blank meaning no cap', async () => {
    api.saveCaps.mockResolvedValue(settings());
    const f = await render();
    f.componentInstance.day = '  ';
    f.componentInstance.month = '40';
    f.componentInstance.active = 3;
    await f.componentInstance.saveCaps();
    expect(api.saveCaps).toHaveBeenCalledWith({
      max_spend_day: null,
      max_spend_month: '40',
      max_active_runs: 3,
    });
  });

  it('never shows the webhook address back, only its mask', async () => {
    api.settings.mockResolvedValue(settings({ webhook_configured: true, webhook_mask: 'htt…123' }));
    const f = await render();
    expect(el(f).textContent).toContain('htt…123');
    expect((el(f).querySelector('#hook-url') as HTMLInputElement).value).toBe('');
  });
});
