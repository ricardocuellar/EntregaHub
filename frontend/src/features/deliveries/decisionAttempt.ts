import type { Decision, DecisionAction } from './types';

export type DecisionAttempt = {
  request_id: string;
  action: DecisionAction;
  state: 'sending' | 'uncertain';
};
const prefix = (user: string) => `entregahub:decision:${user}:`;
export const decisionAttemptKey = (user: string, version: string) => `${prefix(user)}${version}`;
const uuid4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

export function readDecisionAttempt(user: string, version: string): DecisionAttempt | null {
  const raw = sessionStorage.getItem(decisionAttemptKey(user, version));
  if (!raw) return null;
  const value = JSON.parse(raw);
  if (!value || typeof value.request_id !== 'string' || !uuid4.test(value.request_id)
      || !['aprobar', 'solicitar_cambios'].includes(value.action)
      || !['sending', 'uncertain'].includes(value.state)) throw new Error('Intento pendiente no legible.');
  return { request_id: value.request_id, action: value.action, state: value.state };
}

export function writeDecisionAttempt(user: string, version: string, attempt: DecisionAttempt) {
  sessionStorage.setItem(decisionAttemptKey(user, version), JSON.stringify({
    request_id: attempt.request_id, action: attempt.action, state: attempt.state,
  }));
}

export function removeDecisionAttempt(user: string, version: string) {
  sessionStorage.removeItem(decisionAttemptKey(user, version));
}

export function clearDecisionAttempts(user: string) {
  for (let i = sessionStorage.length - 1; i >= 0; i--) {
    const key = sessionStorage.key(i);
    if (key?.startsWith(prefix(user))) sessionStorage.removeItem(key);
  }
}

export function matchesDecision(decision: Decision | null, user: string, version: string, attempt: DecisionAttempt) {
  return Boolean(decision && decision.actor === user && decision.version === version
    && decision.request_id === attempt.request_id && decision.action === attempt.action);
}
