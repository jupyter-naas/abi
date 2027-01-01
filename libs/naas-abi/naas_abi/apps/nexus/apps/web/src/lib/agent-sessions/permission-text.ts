/** What a permission asks for, in the words that the task and the session show. */
import type { PermissionRequest, ToolStep } from './reducer';

/**
 * What a permission is about: always the request's own title, which the agent's program writes. The
 * input of a step is what the model wrote, and any tool may have a `command` and a `description` there:
 * they count only for a shell, when the title is that same command. All else is no command that runs.
 */
export function permissionText(request: PermissionRequest, step: ToolStep | null): { asked: string | null; reason: string | null; runs: boolean } {
  const input = step && typeof step.input === 'object' && step.input !== null ? (step.input as Record<string, unknown>) : {};
  const text = (value: unknown) => (typeof value === 'string' && value.trim() ? value.trim() : null);
  const asked = text(request.title);
  const runs = asked !== null && step?.kind === 'execute' && text(input.command) === asked;
  return { asked: asked ?? text(step?.title), reason: runs ? text(input.description) : null, runs };
}
