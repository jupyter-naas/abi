// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { RequestCard } from './request-card';
import { SkeletonGroup } from './skeleton';
import { StageLine, StageSegments, segmentsBackground } from './stage-progress';
import { SIGN_STATES, StateSign } from './state-sign';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

describe('StateSign', () => {
  it('says its state in words, or nothing when the text beside it does', async () => {
    const names = new Set<string>();
    for (const state of SIGN_STATES) {
      mounted = await mount(StateSign, { state });
      names.add(mounted.host.querySelector('[role="img"]')?.getAttribute('aria-label') ?? '');
      await mounted.unmount();
    }
    expect(names.size).toBe(SIGN_STATES.length);
    expect(names.has('')).toBe(false);
    mounted = await mount(StateSign, { state: 'need', hidden: true });
    expect(mounted.host.querySelector('[role="img"]')).toBeNull();
    expect(mounted.host.firstElementChild?.getAttribute('aria-hidden')).toBe('true');
  });
});

describe('the progress of a task', () => {
  it('has one name for a screen reader on a card, and marks the current stage in the line', async () => {
    mounted = await mount(StageSegments, { total: 4, at: 1, state: 'run', label: 'Stage 2 of 4: Build' });
    expect(mounted.host.querySelector('[role="img"]')?.getAttribute('aria-label')).toBe('Stage 2 of 4: Build');
    const background = segmentsBackground(4, 1, 'run');
    expect(background.match(/transparent/g)).toHaveLength(4);
    expect(background.match(/--state-run/g)).toHaveLength(1);
    await mounted.unmount();
    mounted = await mount(StageLine, {
      label: 'Stages',
      current: 'build',
      steps: [
        { id: 'plan', name: 'Plan', state: 'done' as const },
        { id: 'build', name: 'Build', state: 'run' as const },
      ],
    });
    const steps = [...mounted.host.querySelectorAll('li')];
    expect(steps.map((step) => step.getAttribute('aria-current'))).toEqual([null, 'step']);
    expect(steps[1].textContent).toContain('Build');
  });
});

describe('RequestCard', () => {
  it('is a region named by what is asked, and shows the exact command', async () => {
    mounted = await mount(RequestCard, { title: 'Build wants to run a command', command: 'git push\n  origin', reason: 'So that it lands.' });
    const card = mounted.host.querySelector('section');
    expect(document.getElementById(card?.getAttribute('aria-labelledby') ?? '')?.textContent).toBe('Build wants to run a command');
    expect(card?.querySelector('pre')?.textContent).toBe('git push\n  origin');
    expect(card?.querySelector('pre')?.getAttribute('dir')).toBe('ltr');
  });
});

describe('SkeletonGroup', () => {
  it('says once that it loads, and hides its shapes', async () => {
    mounted = await mount(SkeletonGroup, { label: 'Reading the task…', children: 'shapes' });
    expect(mounted.host.querySelector('[role="status"]')?.getAttribute('aria-busy')).toBe('true');
    expect(mounted.host.querySelector('.sr-only')?.textContent).toBe('Reading the task…');
    expect(mounted.host.querySelector('[aria-hidden="true"]')?.textContent).toBe('shapes');
  });
});
