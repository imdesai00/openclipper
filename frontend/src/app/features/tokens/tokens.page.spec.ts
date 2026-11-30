import { HttpErrorResponse } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiTokenInfo, NewApiToken } from '../../core/models';
import { TokensApi } from '../../core/tokens-api.service';
import { TokensPage } from './tokens.page';

const info = (over: Partial<ApiTokenInfo> = {}): ApiTokenInfo => ({
  id: 't1',
  name: 'Claude Desktop',
  prefix: 'ocp_AbCdEf',
  scopes: ['read', 'write'],
  created_at: '2026-11-28T10:00:00Z',
  expires_at: '2027-02-26T10:00:00Z',
  last_used_at: null,
  revoked: false,
  expired: false,
  ...over,
});

describe('TokensPage', () => {
  const api = { list: vi.fn(), create: vi.fn(), revoke: vi.fn() };

  beforeEach(() => {
    // jsdom has no modal dialogs: give it the two methods the confirmation dialog calls.
    HTMLDialogElement.prototype.showModal = vi.fn();
    HTMLDialogElement.prototype.close = vi.fn();
    for (const f of Object.values(api)) f.mockReset();
    api.list.mockResolvedValue([]);
    TestBed.configureTestingModule({ providers: [{ provide: TokensApi, useValue: api }] });
  });

  async function render() {
    const f = TestBed.createComponent(TokensPage);
    f.detectChanges();
    await vi.waitFor(() => expect(api.list).toHaveBeenCalled());
    await f.whenStable();
    f.detectChanges();
    return f;
  }
  const el = (f: { nativeElement: HTMLElement }) => f.nativeElement;

  it('explains what a token can and cannot do, and starts with read only ticked', async () => {
    const f = await render();
    const t = el(f).textContent ?? '';
    expect(t).toContain('as you');
    expect(t).toContain('never more than your own account has');
    expect(t).toContain('Deleting a project always needs a second confirmation');
    expect(f.componentInstance.picked()).toEqual(['read']);
  });

  it('cannot be made without a permission ticked', async () => {
    const f = await render();
    f.componentInstance.toggle('read', false);
    f.detectChanges();
    const submit = el(f).querySelector('button[type=submit]') as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
  });

  it('makes a token, shows it once with a ready configuration, and forgets it when dismissed', async () => {
    const made: NewApiToken = { ...info(), token: 'ocp_THESECRETTOKEN' };
    api.create.mockResolvedValue(made);
    api.list.mockResolvedValue([info()]);
    const f = await render();
    f.componentInstance.name = ' Claude Desktop ';
    f.componentInstance.days = 30;
    f.componentInstance.toggle('write', true);
    await f.componentInstance.create();
    f.detectChanges();
    expect(api.create).toHaveBeenCalledWith('Claude Desktop', ['read', 'write'], 30);
    expect((el(f).querySelector('#tok') as HTMLInputElement).value).toBe('ocp_THESECRETTOKEN');
    const cfg = JSON.parse((el(f).querySelector('#cfg') as HTMLTextAreaElement).value);
    expect(cfg.mcpServers.openclipper.env.OPENCLIPPER_TOKEN).toBe('ocp_THESECRETTOKEN');
    expect(cfg.mcpServers.openclipper.args).toContain('stdio');
    expect(el(f).textContent).toContain('It will not be shown again');

    f.componentInstance.dismiss();
    f.detectChanges();
    expect(el(f).textContent).not.toContain('ocp_THESECRETTOKEN'); // gone from the page; the list only has the prefix
    expect(el(f).textContent).toContain('ocp_AbCdEf…');
  });

  it('shows each token as active, revoked or expired and offers revoke only for active ones', async () => {
    api.list.mockResolvedValue([
      info(),
      info({ id: 't2', name: 'old', revoked: true }),
      info({ id: 't3', name: 'late', expired: true }),
    ]);
    const f = await render();
    const rows = Array.from(el(f).querySelectorAll('ul[aria-label="Your tokens"] li'));
    expect(
      rows.map(
        (r) =>
          r.textContent?.includes('Active') ||
          r.textContent?.includes('Revoked') ||
          r.textContent?.includes('Expired'),
      ),
    ).toEqual([true, true, true]);
    expect(
      rows.map(
        (r) =>
          !!Array.from(r.querySelectorAll('button')).find(
            (b) => b.textContent?.trim() === 'Revoke',
          ),
      ),
    ).toEqual([true, false, false]);
    expect(el(f).textContent).toContain('never used');
  });

  it('revokes after confirmation and refreshes the list', async () => {
    api.list.mockResolvedValue([info()]);
    api.revoke.mockResolvedValue(undefined);
    const f = await render();
    f.componentInstance.ask(info());
    api.list.mockResolvedValue([info({ revoked: true })]);
    await f.componentInstance.revoke();
    f.detectChanges();
    expect(api.revoke).toHaveBeenCalledWith('t1');
    expect(el(f).textContent).toContain('Revoked');
  });

  it('shows the server reason when making a token fails', async () => {
    api.create.mockRejectedValue(
      new HttpErrorResponse({
        status: 400,
        error: {
          code: 'invalid_token',
          message: 'A token lasts 1 to 365 days; it cannot be permanent.',
          details: null,
          request_id: null,
        },
      }),
    );
    const f = await render();
    f.componentInstance.name = 'x';
    await f.componentInstance.create();
    f.detectChanges();
    expect(el(f).querySelector('[role=alert]')?.textContent).toContain('cannot be permanent');
  });
});
