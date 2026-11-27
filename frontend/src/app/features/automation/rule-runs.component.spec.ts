import { HttpErrorResponse } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { AutomationApi } from '../../core/automation-api.service';
import { AutomationRule, AutomationRun, RunStatus } from '../../core/models';
import { RuleRuns } from './rule-runs.component';

const rule = { id: 'r1', name: 'Weekly podcast' } as AutomationRule;
const run = (status: RunStatus, over: Partial<AutomationRun> = {}): AutomationRun =>
  ({
    id: `run-${status}`,
    rule_id: 'r1',
    source_id: 's1',
    source_title: 'Episode 12',
    trigger: 'source_ready',
    status,
    step: null,
    step_label: null,
    done: [],
    clip_ids: [],
    notes: [],
    reason: null,
    started_at: '2026-11-27T10:00:00Z',
    finished_at: null,
    decided_at: null,
    decision_note: null,
    ...over,
  }) as AutomationRun;

describe('RuleRuns', () => {
  const api = { runs: vi.fn(), decide: vi.fn(), cancel: vi.fn(), retry: vi.fn() };

  beforeEach(() => {
    for (const f of Object.values(api)) f.mockReset();
    api.runs.mockResolvedValue([]);
    TestBed.configureTestingModule({
      providers: [provideRouter([]), { provide: AutomationApi, useValue: api }],
    });
  });

  async function render(runs: AutomationRun[], canWrite = true) {
    api.runs.mockResolvedValue(runs);
    const f = TestBed.createComponent(RuleRuns);
    f.componentRef.setInput('rule', rule);
    f.componentRef.setInput('canWrite', canWrite);
    f.detectChanges();
    await vi.waitFor(() => expect(api.runs).toHaveBeenCalled());
    await f.whenStable();
    f.detectChanges();
    return f;
  }
  const el = (f: { nativeElement: HTMLElement }) => f.nativeElement;
  const buttons = (f: { nativeElement: HTMLElement }) =>
    Array.from(el(f).querySelectorAll('button')).map((b) => b.textContent?.trim());

  it('says honestly what each run is doing and why it stopped', async () => {
    const f = await render([
      run('running', { step: 'highlights', step_label: 'Finding highlights' }),
      run('failed', { id: 'f', reason: 'Finding highlights failed: no model answered' }),
      run('halted', { id: 'h', reason: 'The daily AI spend cap is reached ($3.0000 of $1.00).' }),
    ]);
    const t = el(f).textContent ?? '';
    expect(t).toContain('Running');
    expect(t).toContain('Finding highlights…');
    expect(t).toContain('no model answered');
    expect(t).toContain('spend cap is reached');
    expect(t).toContain('Stopped'); // a halted run is "Stopped", not "Failed"
  });

  it('offers only the buttons that fit each status', async () => {
    expect(buttons(await render([run('awaiting_approval')]))).toEqual(['Approve', 'Reject']);
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      providers: [provideRouter([]), { provide: AutomationApi, useValue: api }],
    });
    expect(buttons(await render([run('running')]))).toEqual(['Cancel this run']);
    for (const s of ['failed', 'halted', 'cancelled'] as const) {
      TestBed.resetTestingModule();
      TestBed.configureTestingModule({
        providers: [provideRouter([]), { provide: AutomationApi, useValue: api }],
      });
      expect(buttons(await render([run(s)]))).toEqual(['Retry']);
    }
    for (const s of ['approved', 'rejected', 'completed'] as const) {
      TestBed.resetTestingModule();
      TestBed.configureTestingModule({
        providers: [provideRouter([]), { provide: AutomationApi, useValue: api }],
      });
      expect(buttons(await render([run(s)]))).toEqual([]);
    }
  });

  it('shows no buttons to a viewer', async () => {
    expect(
      buttons(await render([run('awaiting_approval'), run('failed', { id: 'x' })], false)),
    ).toEqual([]);
  });

  it('sends the note with an approval and refreshes', async () => {
    const f = await render([run('awaiting_approval')]);
    const input = el(f).querySelector('input') as HTMLInputElement;
    input.value = 'looks good';
    input.dispatchEvent(new Event('input'));
    f.detectChanges();
    api.decide.mockResolvedValue(run('approved'));
    api.runs.mockResolvedValue([run('approved')]);
    (
      Array.from(el(f).querySelectorAll('button')).find(
        (b) => b.textContent?.trim() === 'Approve',
      ) as HTMLElement
    ).click();
    await vi.waitFor(() =>
      expect(api.decide).toHaveBeenCalledWith('run-awaiting_approval', true, 'looks good'),
    );
    await f.whenStable();
    f.detectChanges();
    expect(buttons(f)).toEqual([]);
  });

  it('shows the reason when a button fails', async () => {
    const f = await render([run('failed')]);
    api.retry.mockRejectedValue(
      new HttpErrorResponse({
        status: 409,
        error: {
          code: 'automation_paused',
          message: 'Automation is paused by an admin.',
          details: null,
          request_id: null,
        },
      }),
    );
    (el(f).querySelector('button') as HTMLElement).click();
    await vi.waitFor(() => expect(api.retry).toHaveBeenCalled());
    await f.whenStable();
    f.detectChanges();
    expect(el(f).querySelector('[role=alert]')?.textContent).toContain('paused by an admin');
  });
});
