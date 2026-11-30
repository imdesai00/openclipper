import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { firstValueFrom } from 'rxjs';

import {
  AppNotification,
  AutomationRule,
  AutomationRun,
  AutomationSettings,
  AutomationStatus,
  RuleBody,
} from './models';

const API = '/api/v1';

@Injectable({ providedIn: 'root' })
export class AutomationApi {
  private readonly http = inject(HttpClient);

  rules(projectId: string): Promise<AutomationRule[]> {
    return firstValueFrom(
      this.http.get<AutomationRule[]>(`${API}/projects/${projectId}/automation/rules`),
    );
  }

  createRule(projectId: string, body: RuleBody): Promise<AutomationRule> {
    return firstValueFrom(
      this.http.post<AutomationRule>(`${API}/projects/${projectId}/automation/rules`, body),
    );
  }

  updateRule(id: string, body: RuleBody): Promise<AutomationRule> {
    return firstValueFrom(this.http.put<AutomationRule>(`${API}/automation/rules/${id}`, body));
  }

  deleteRule(id: string): Promise<void> {
    return firstValueFrom(this.http.delete<void>(`${API}/automation/rules/${id}`));
  }

  runs(ruleId: string): Promise<AutomationRun[]> {
    return firstValueFrom(this.http.get<AutomationRun[]>(`${API}/automation/rules/${ruleId}/runs`));
  }

  startRun(ruleId: string, sourceId: string): Promise<AutomationRun> {
    return firstValueFrom(
      this.http.post<AutomationRun>(`${API}/automation/rules/${ruleId}/runs`, {
        source_id: sourceId,
      }),
    );
  }

  cancel(runId: string): Promise<void> {
    return firstValueFrom(this.http.post<void>(`${API}/automation/runs/${runId}/cancel`, null));
  }

  retry(runId: string): Promise<AutomationRun> {
    return firstValueFrom(
      this.http.post<AutomationRun>(`${API}/automation/runs/${runId}/retry`, null),
    );
  }

  decide(runId: string, approve: boolean, note: string): Promise<AutomationRun> {
    const verb = approve ? 'approve' : 'reject';
    return firstValueFrom(
      this.http.post<AutomationRun>(`${API}/automation/runs/${runId}/${verb}`, { note }),
    );
  }

  status(): Promise<AutomationStatus> {
    return firstValueFrom(this.http.get<AutomationStatus>(`${API}/automation/status`));
  }

  settings(): Promise<AutomationSettings> {
    return firstValueFrom(this.http.get<AutomationSettings>(`${API}/automation/settings`));
  }

  saveCaps(body: {
    max_spend_day: string | null;
    max_spend_month: string | null;
    max_active_runs: number;
  }): Promise<AutomationSettings> {
    return firstValueFrom(this.http.put<AutomationSettings>(`${API}/automation/settings`, body));
  }

  pauseAll(reason: string): Promise<{ paused: boolean; halted_runs: number }> {
    return firstValueFrom(
      this.http.post<{ paused: boolean; halted_runs: number }>(`${API}/automation/pause-all`, {
        reason,
      }),
    );
  }

  resume(): Promise<void> {
    return firstValueFrom(this.http.post<void>(`${API}/automation/resume`, null));
  }

  saveWebhook(
    url: string | null,
  ): Promise<{ webhook_configured: boolean; webhook_mask: string | null }> {
    return firstValueFrom(
      this.http.put<{ webhook_configured: boolean; webhook_mask: string | null }>(
        `${API}/automation/webhook`,
        { url },
      ),
    );
  }

  testWebhook(): Promise<{ notification_id: string }> {
    return firstValueFrom(
      this.http.post<{ notification_id: string }>(`${API}/automation/webhook/test`, null),
    );
  }

  notifications(): Promise<{ items: AppNotification[]; unread: number }> {
    return firstValueFrom(
      this.http.get<{ items: AppNotification[]; unread: number }>(`${API}/notifications`),
    );
  }

  markRead(id: string | null): Promise<void> {
    const url = id ? `${API}/notifications/${id}/read` : `${API}/notifications/read-all`;
    return firstValueFrom(this.http.post<void>(url, null));
  }
}
