import { HttpClient, HttpParams } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { firstValueFrom } from 'rxjs';

import { LiveCut, LiveLine, LiveList, LiveSession } from './models';

const API = '/api/v1';

@Injectable({ providedIn: 'root' })
export class LiveApi {
  private readonly http = inject(HttpClient);

  list(projectId: string): Promise<LiveList> {
    return firstValueFrom(this.http.get<LiveList>(`${API}/projects/${projectId}/live`));
  }

  create(
    projectId: string,
    body: { kind: 'rtmp' | 'link'; title?: string; url?: string; attested?: boolean },
  ): Promise<LiveSession> {
    return firstValueFrom(this.http.post<LiveSession>(`${API}/projects/${projectId}/live`, body));
  }

  get(id: string): Promise<LiveSession> {
    return firstValueFrom(this.http.get<LiveSession>(`${API}/live/${id}`));
  }

  end(id: string): Promise<LiveSession> {
    return firstValueFrom(this.http.post<LiveSession>(`${API}/live/${id}/end`, null));
  }

  remove(id: string): Promise<void> {
    return firstValueFrom(this.http.delete<void>(`${API}/live/${id}`));
  }

  transcript(id: string, afterMs: number): Promise<{ segments: LiveLine[] }> {
    const params = new HttpParams().set('after_ms', String(afterMs));
    return firstValueFrom(
      this.http.get<{ segments: LiveLine[] }>(`${API}/live/${id}/transcript`, { params }),
    );
  }

  cut(
    id: string,
    body: { last_seconds?: number; start_ms?: number; end_ms?: number; title?: string },
  ): Promise<LiveCut> {
    return firstValueFrom(this.http.post<LiveCut>(`${API}/live/${id}/cut`, body));
  }
}
