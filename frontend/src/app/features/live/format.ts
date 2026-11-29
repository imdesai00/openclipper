/** 83_000 -> "1:23"; 3_700_000 -> "1:01:40". */
export function clock(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const ss = String(s).padStart(2, '0');
  return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`;
}

export const STATUS_TEXT: Record<string, string> = {
  waiting: 'Waiting for the stream to start',
  live: 'Live: recording',
  reconnecting: 'Stream dropped: waiting for it to come back',
  ended: 'Ended',
  failed: 'Failed',
};
