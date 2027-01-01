import { render, screen, within } from '@testing-library/svelte';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, it, expect, vi } from 'vitest';
import LoopMap from '../components/LoopMap.svelte';

const LEVELS = { 'gate.sketch': 'warn', 'gate.scope': 'off', 'gate.proof': 'warn', 'merge.owner-words': 'block' };
const map = {
  steps: [
    { key: 'clarify', title: 'Clarify', says: 'The idea.', skip: '', checks: ['gate.sketch'], parts: ['judge'] },
    { key: 'plan', title: 'Plan review', says: 'The plan.', skip: 'plan', checks: ['gate.scope'], parts: [] },
    { key: 'build', title: 'Build', says: 'Code.', skip: '', checks: [], parts: [] },
    { key: 'proof', title: 'Proof', says: 'Shown.', skip: 'proof', checks: ['gate.proof'], parts: [] },
    { key: 'merge', title: 'Merge', says: 'Joins.', skip: '', checks: ['merge.owner-words'], parts: [] }],
  checks: { 'gate.sketch': { says: 'a sketch not seen', fixed: false }, 'gate.scope': { says: 'plan items beyond', fixed: false },
    'gate.proof': { says: 'a proof not shown', fixed: false }, 'merge.owner-words': { says: 'an entry in your name', fixed: true } },
  parts: { judge: { says: 'judges the records', options: [{ value: 'openrouter:big', recommended: true }, { value: 'openrouter:free', recommended: false }] } },
  recipes: [{ name: 'trial', label: 'Hints only', own: false, does: 'Hints.', levels: LEVELS, models: { judge: '' }, skip: [] }], problems: [], loops: [],
};
const loop = { id: 'abc123abc123', title: 'Add multiply', step: 'build', stopped: '', over: ['clarify'], skipped: ['plan'], recipe: 'careful', levels: LEVELS, models: { judge: '' }, skip: ['plan'],
  did: { 'gate.sketch': { times: 2, latest: [{ at: '2026-12-31T10:00:00Z', level: 'warn', why: 'the sketch was not shown' }] } }, changes: [] };

type Call = { path: string; body?: Record<string, unknown> };
function serve(answers: Record<string, (body?: Record<string, unknown>) => Response>): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal('fetch', vi.fn(async (path: string, init?: RequestInit) => {
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ path, body });
    return (answers[path] ?? (() => Response.json(path === '/api/loop' ? map : loop)))(body);
  }));
  return calls;
}
const at = (search: string) => history.replaceState(null, '', `/${search}`);
const pick = async (from: string) => userEvent.selectOptions(await screen.findByLabelText('Start from'), from);
const step = (title: string) => within(screen.getByRole('heading', { name: title, level: 2 }).closest('section')!);

describe('The loop map', () => {
  afterEach(() => at(''));

  it('SR-715 EX-1: every step shows its checks and models in order, set as the recipe says', async () => {
    serve({}); at('?page=loop'); render(LoopMap, { capability: 'k' });
    await pick('recipe:trial');
    expect(screen.getAllByRole('heading', { level: 2 }).map(h => h.textContent)).toEqual(['Clarify', 'Plan review', 'Build', 'Proof', 'Merge']);
    expect(step('Clarify').getByRole('radio', { name: 'Hint' })).toBeChecked();
    expect(step('Plan review').getByRole('radio', { name: 'Off' })).toBeChecked();
    expect(step('Clarify').getByRole('combobox', { name: 'The model that judges the records' })).toHaveValue('');
    expect(step('Merge').getByRole('group')).toBeDisabled();
  });

  it('SR-715 EX-2: a check, a model and a step changed are saved under the name; a taken name asks first', async () => {
    let first = true;
    const calls = serve({ '/api/recipes': () => { if (first) { first = false; return Response.json({ error: 'there is already a recipe mine' }, { status: 409 }); } return Response.json({ name: 'mine', does: '' }); } });
    at('?page=loop'); render(LoopMap, { capability: 'k' });
    await pick('recipe:trial');
    await userEvent.click(step('Clarify').getByRole('radio', { name: 'Stop' }));
    await userEvent.selectOptions(step('Clarify').getByRole('combobox'), 'openrouter:free');
    await userEvent.click(step('Proof').getByRole('checkbox', { name: 'Skip this step' }));
    expect(screen.getByText('3 changes not saved')).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText('Recipe name'), 'mine');
    await userEvent.click(screen.getByRole('button', { name: 'Save as a recipe' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('already a recipe mine');
    await userEvent.click(screen.getByRole('button', { name: 'Replace it' }));
    expect(await screen.findByText(/Saved as mine/)).toBeInTheDocument();
    const sent = calls.filter(c => c.path === '/api/recipes').map(c => c.body);
    expect(sent[0]).toEqual({ from: 'trial', name: 'mine', replace: false, levels: { 'gate.sketch': 'block' }, models: { judge: 'openrouter:free' }, skip: ['proof'] });
    expect(sent[1]?.replace).toBe(true);
  });

  it('putting a check back to where it was is no change', async () => {
    serve({}); at('?page=loop'); render(LoopMap, { capability: 'k' });
    await pick('recipe:trial');
    await userEvent.click(step('Clarify').getByRole('radio', { name: 'Off' }));
    await userEvent.click(step('Clarify').getByRole('radio', { name: 'Hint' }));
    expect(screen.getByText('No changes')).toBeInTheDocument();
  });

  it('SR-716 EX-1: on a running loop its step is marked and a check that happened shows what it found', async () => {
    serve({}); at('?page=loop&loop=abc123abc123'); render(LoopMap, { capability: 'k' });
    expect(await screen.findByRole('heading', { name: 'Add multiply', level: 1 })).toBeInTheDocument();
    expect(within(screen.getByRole('list', { name: 'Steps' })).getByText('Build').closest('li')).toHaveAttribute('aria-current', 'step');
    expect(step('Clarify').getByText(/gave a hint at .*2 times in all: the sketch was not shown/)).toBeInTheDocument();
    expect(step('Plan review').getByText('skipped')).toBeInTheDocument();
    expect(step('Plan review').getByRole('checkbox', { name: 'Skip this step' })).toBeDisabled();
  });

  it('SR-716 EX-2: a check still to come is changed on the running loop, by the press alone', async () => {
    const changed = { ...loop, levels: { ...LEVELS, 'gate.proof': 'off' }, changes: [{ at: '2026-12-31T10:05:00Z', step: 'build', changed: [{ what: 'gate.proof', from: 'warn', to: 'off' }] }] };
    const calls = serve({ '/api/loop/abc123abc123': body => Response.json(body ? changed : loop) });
    at('?page=loop&loop=abc123abc123'); render(LoopMap, { capability: 'k' });
    await screen.findByRole('heading', { name: 'Add multiply', level: 1 });
    await userEvent.click(step('Proof').getByRole('radio', { name: 'Off' }));
    expect(calls.some(c => c.body)).toBe(false);
    await userEvent.click(screen.getByRole('button', { name: 'Apply to this loop' }));
    expect(await screen.findByText(/a proof not shown: warn → off/)).toBeInTheDocument();
    expect(calls.find(c => c.body)?.body).toEqual({ levels: { 'gate.proof': 'off' }, models: {} });
  });

  it('SR-716: a level the main folder does not take is shown as it holds, with when theirs will', async () => {
    serve({ '/api/loop/abc123abc123': () => Response.json({ ...loop, later: { 'gate.sketch': 'off' } }) });
    at('?page=loop&loop=abc123abc123'); render(LoopMap, { capability: 'k' });
    expect(await screen.findByText(/Yours, Off, holds once the loop works in its own copy/)).toBeTruthy();
    expect((step('Clarify').getByRole('radio', { name: 'Hint' }) as HTMLInputElement).checked).toBe(true);
  });
});
