/** Dictation and read aloud. The API takes both from a signed-in user only, so both send the session. */
import { authFetch } from '@/stores/auth';

export function requestTranscription(form: FormData): Promise<Response> {
  return authFetch('/api/transcribe', { method: 'POST', body: form });
}

export function requestSpeech(text: string): Promise<Response> {
  return authFetch('/api/speech', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text }),
  });
}
