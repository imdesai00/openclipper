import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { firstValueFrom } from 'rxjs';

import { CleanupPlan, OrphanReport, RetentionKind, StorageReport, TrashItem } from './models';

const API = '/api/v1';

export interface PolicyBody {
  enabled?: boolean;
  grace_days?: number;
  ttl_days?: Partial<Record<RetentionKind, number | null>>;
  quota_bytes?: number | null;
}

@Injectable({ providedIn: 'root' })
export class StorageApi {
  private readonly http = inject(HttpClient);

  report(): Promise<StorageReport> {
    return firstValueFrom(this.http.get<StorageReport>(`${API}/storage/report`));
  }

  savePolicy(body: PolicyBody): Promise<StorageReport> {
    return firstValueFrom(this.http.put<StorageReport>(`${API}/storage/policy`, body));
  }

  cleanup(dryRun: boolean): Promise<CleanupPlan> {
    return firstValueFrom(
      this.http.post<CleanupPlan>(`${API}/storage/cleanup`, { dry_run: dryRun }),
    );
  }

  trash(): Promise<TrashItem[]> {
    return firstValueFrom(this.http.get<TrashItem[]>(`${API}/storage/trash`));
  }

  restore(ids: string[]): Promise<{ restored: string[]; gone: string[] }> {
    return firstValueFrom(
      this.http.post<{ restored: string[]; gone: string[] }>(`${API}/storage/trash/restore`, {
        asset_ids: ids,
      }),
    );
  }

  orphans(dryRun: boolean): Promise<OrphanReport> {
    return firstValueFrom(
      this.http.post<OrphanReport>(`${API}/storage/orphans`, { dry_run: dryRun }),
    );
  }
}
