import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { firstValueFrom } from 'rxjs';

import { ApiTokenInfo, NewApiToken, TokenScope } from './models';

const API = '/api/v1';

@Injectable({ providedIn: 'root' })
export class TokensApi {
  private readonly http = inject(HttpClient);

  list(): Promise<ApiTokenInfo[]> {
    return firstValueFrom(this.http.get<ApiTokenInfo[]>(`${API}/tokens`));
  }

  create(name: string, scopes: TokenScope[], days: number): Promise<NewApiToken> {
    return firstValueFrom(this.http.post<NewApiToken>(`${API}/tokens`, { name, scopes, days }));
  }

  revoke(id: string): Promise<void> {
    return firstValueFrom(this.http.delete<void>(`${API}/tokens/${id}`));
  }
}
