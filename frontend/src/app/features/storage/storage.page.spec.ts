import { TestBed } from '@angular/core/testing';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { CleanupPlan, StorageReport } from '../../core/models';
import { StorageApi } from '../../core/storage-api.service';
import { StoragePage } from './storage.page';

const report = (over: Partial<StorageReport> = {}): StorageReport => ({
  policy: {
    enabled: false,
    grace_days: 7,
    ttl_days: { temp: 1, failed_job: 7, source: 7, clip: 30, thumbnail: 30 },
    quota_bytes: null,
  },
  used_bytes: 5_000_000,
  live_bytes: 4_000_000,
  trash: { files: 2, bytes: 1_000_000 },
  quota_bytes: null,
  quota_level: 0,
  by_kind: { original: { files: 1, bytes: 3_000_000 }, proxy: { files: 1, bytes: 1_000_000 } },
  by_project: [{ project_id: 'p1', name: 'Podcast', files: 2, bytes: 4_000_000 }],
  labels: {
    temp: 'Temporary working files',
    failed_job: 'Files left by failed or cancelled jobs',
    source: 'Source videos and what is made from them',
    clip: 'Rendered clips and previews',
    thumbnail: 'Thumbnails',
  },
  suggested_days: { temp: 1, failed_job: 7, source: 7, clip: 30, thumbnail: 30 },
  last_run: null,
  ...over,
});

const plan = (over: Partial<CleanupPlan> = {}): CleanupPlan => ({
  dry_run: true,
  enabled: false,
  expire: { files: 2, bytes: 4_000_000 },
  purge: { files: 1, bytes: 500_000 },
  protected: { files: 1, bytes: 100 },
  expire_items: [
    {
      asset_id: 'a1',
      project_id: 'p1',
      kind: 'original',
      size_bytes: 3_000_000,
      created_at: '',
      why: 'older than 7 day(s)',
    },
  ],
  purge_items: [],
  protected_items: [
    {
      asset_id: 'a2',
      project_id: 'p1',
      kind: 'proxy',
      size_bytes: 100,
      created_at: '',
      why: 'in use by a running job',
    },
  ],
  truncated: false,
  ...over,
});

describe('StoragePage', () => {
  const api = {
    report: vi.fn(),
    savePolicy: vi.fn(),
    cleanup: vi.fn(),
    trash: vi.fn(),
    restore: vi.fn(),
    orphans: vi.fn(),
  };

  beforeEach(() => {
    HTMLDialogElement.prototype.showModal = vi.fn();
    HTMLDialogElement.prototype.close = vi.fn();
    for (const f of Object.values(api)) f.mockReset();
    api.report.mockResolvedValue(report());
    api.trash.mockResolvedValue([]);
    TestBed.configureTestingModule({ providers: [{ provide: StorageApi, useValue: api }] });
  });

  async function render() {
    const f = TestBed.createComponent(StoragePage);
    f.detectChanges();
    await vi.waitFor(() => expect(f.componentInstance.report()).not.toBeNull());
    await f.whenStable();
    f.detectChanges();
    return f;
  }
  const el = (f: { nativeElement: HTMLElement }) => f.nativeElement;
  const button = (f: { nativeElement: HTMLElement }, label: string) =>
    Array.from(el(f).querySelectorAll('button')).find((b) =>
      b.textContent?.trim().startsWith(label),
    ) as HTMLButtonElement | undefined;

  it('says plainly that nothing is removed unless switched on, and shows the real numbers', async () => {
    const f = await render();
    const t = el(f).textContent ?? '';
    expect(t).toContain('Nothing is removed automatically unless you switch cleanup on');
    expect((el(f).querySelector('input[name=enabled]') as HTMLInputElement).checked).toBe(false);
    expect(t).toContain('5.0 MB');
    expect(t).toContain('Podcast');
    expect(t).toContain('No cleanup has run yet.');
    expect(f.componentInstance.ttl.source).toBe(7);
  });

  it('shows the 80% and 95% warnings in words', async () => {
    api.report.mockResolvedValue(report({ quota_bytes: 6_000_000, quota_level: 80 }));
    expect(el(await render()).textContent).toContain('over 80% of your limit');
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({ providers: [{ provide: StorageApi, useValue: api }] });
    api.report.mockResolvedValue(report({ quota_bytes: 5_100_000, quota_level: 95 }));
    expect(el(await render()).querySelector('[role=status].alert-error')?.textContent).toContain(
      'over 95%',
    );
  });

  it('saves what the form says: empty means never, gigabytes become bytes, empty limit means none', async () => {
    api.savePolicy.mockResolvedValue(report({ policy: { ...report().policy, enabled: true } }));
    const f = await render();
    f.componentInstance.enabled = true;
    f.componentInstance.ttl = { temp: 1, failed_job: 7, source: null, clip: 45, thumbnail: 30 };
    f.componentInstance.grace = 0;
    f.componentInstance.quotaGb = '2.5';
    await f.componentInstance.save();
    expect(api.savePolicy).toHaveBeenCalledWith({
      enabled: true,
      grace_days: 0,
      ttl_days: { temp: 1, failed_job: 7, source: null, clip: 45, thumbnail: 30 },
      quota_bytes: 2_500_000_000,
    });
    f.componentInstance.quotaGb = '  ';
    await f.componentInstance.save();
    expect(api.savePolicy.mock.calls[1][0].quota_bytes).toBeNull();
  });

  it('a preview deletes nothing and lists what would happen and what is skipped', async () => {
    api.cleanup.mockResolvedValue(plan());
    const f = await render();
    button(f, 'Preview')!.click();
    await vi.waitFor(() => expect(api.cleanup).toHaveBeenCalledWith(true)); // dry run: true
    await f.whenStable();
    f.detectChanges();
    const t = el(f).textContent ?? '';
    expect(t).toContain('2 files (4.0 MB) would go to the trash');
    expect(t).toContain('1 (500 KB) would be removed for good');
    expect(t).toContain('skipped because they are in use');
    expect(t).toContain('in use by a running job');
    expect(api.cleanup).not.toHaveBeenCalledWith(false);
  });

  it('removing for real needs the confirmation, and reports what was done', async () => {
    api.cleanup.mockImplementation(async (dry: boolean) =>
      dry ? plan() : plan({ dry_run: false, expired_now: 2, purged_now: 1, freed_bytes: 500_000 }),
    );
    const f = await render();
    button(f, 'Preview')!.click();
    await vi.waitFor(() => expect(f.componentInstance.plan()).not.toBeNull());
    f.detectChanges();
    button(f, 'Remove now…')!.click(); // opens the dialog; nothing is deleted yet
    expect(api.cleanup).toHaveBeenCalledTimes(1);
    await f.componentInstance.runCleanup();
    expect(api.cleanup).toHaveBeenLastCalledWith(false);
    f.detectChanges();
    expect(el(f).textContent).toContain('Hid 2 file(s) and removed 1 for good (500 KB freed).');
  });

  it('restores only the files that were ticked', async () => {
    api.trash.mockResolvedValue([
      {
        asset_id: 't1',
        project_id: 'p1',
        project: 'Podcast',
        kind: 'proxy',
        size_bytes: 10,
        deleted_at: '',
        removed_for_good_at: '2026-12-05T00:00:00Z',
      },
      {
        asset_id: 't2',
        project_id: 'p1',
        project: 'Podcast',
        kind: 'original',
        size_bytes: 20,
        deleted_at: '',
        removed_for_good_at: '2026-12-05T00:00:00Z',
      },
    ]);
    api.restore.mockResolvedValue({ restored: ['t2'], gone: [] });
    const f = await render();
    expect(button(f, 'Restore selected')!.disabled).toBe(true); // nothing ticked
    f.componentInstance.pick('t2', true);
    f.detectChanges();
    await f.componentInstance.restore();
    expect(api.restore).toHaveBeenCalledWith(['t2']);
    f.detectChanges();
    expect(el(f).textContent).toContain('Restored 1 file(s).');
  });

  it('shows the server reason when saving fails', async () => {
    const { HttpErrorResponse } = await import('@angular/common/http');
    api.savePolicy.mockRejectedValue(
      new HttpErrorResponse({
        status: 400,
        error: {
          code: 'invalid_policy',
          message: 'Thumbnails must be 1 to 3650 days.',
          details: null,
          request_id: null,
        },
      }),
    );
    const f = await render();
    await f.componentInstance.save();
    f.detectChanges();
    expect(el(f).querySelector('[role=alert]')?.textContent).toContain(
      'Thumbnails must be 1 to 3650 days.',
    );
  });
});
