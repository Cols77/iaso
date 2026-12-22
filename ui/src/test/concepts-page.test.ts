// SR-638: the concepts page opens without a design, finds a concept by any name, and goes back
// one note at a time.
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import Studies from '../components/Studies.svelte';

const NOTES: Record<string, object> = {
  sketch: { slug: 'sketch', title: 'The sketch', summary: 'The first picture.', names: ['ontology draft'], body: 'Part of the [loop](concept:loop).', relations: [], linked_from: [{ kind: 'study', slug: 'x', title: 'A design' }] },
  loop: { slug: 'loop', title: 'The loop', summary: 'One idea to proof.', names: [], body: 'Ends at the [gate](concept:gate).', relations: [], linked_from: [] },
  gate: { slug: 'gate', title: 'The gate', summary: 'Stops a stage.', names: [], body: 'A check.', relations: [{ how: 'is part of', slug: 'loop', title: 'The loop' }], linked_from: [] },
};
const sent: { url: string; body: string }[] = [];

async function openPage() {
  render(Studies, { capability: 'test-token' });
  await fireEvent.click(await screen.findByRole('button', { name: /Concepts/ }));
}
const heading = (name: string) => waitFor(() => expect(screen.getByRole('heading', { level: 1, name })).toBeTruthy());

beforeEach(() => {
  sent.length = 0; history.replaceState({}, '', '/');
  vi.stubGlobal('fetch', vi.fn(async (input: string, init?: RequestInit) => {
    if (init?.method === 'POST') sent.push({ url: input, body: String(init.body) });
    const slug = input.match(/\/api\/concepts\/(.+)$/)?.[1];
    if (slug) return Response.json(init?.method === 'POST' ? { ...NOTES[slug], ...JSON.parse(String(init.body)) } : NOTES[slug]);
    if (input.endsWith('/api/concepts')) return Response.json({ concepts: Object.values(NOTES).map((n) => ({ ...n, stale: false })), problems: [] });
    return Response.json({ studies: [], understanding: { text: '', knows: [], needs: [] } });
  }));
});

describe('the concepts page (SR-638)', () => {
  it('EX-1: lists every concept, and another name finds it', async () => {
    await openPage();
    expect(await screen.findByText(/One idea to proof/)).toBeTruthy();
    await fireEvent.input(screen.getByLabelText(/Find a concept/), { target: { value: 'Ontology' } });
    await waitFor(() => expect(screen.queryByText(/One idea to proof/)).toBeNull());
    expect(screen.getByRole('button', { name: 'The sketch' })).toBeTruthy();
  });

  it('EX-2: each link opens its note, and back returns to the previous one', async () => {
    await openPage();
    await fireEvent.click(await screen.findByRole('button', { name: 'The sketch' }));
    await heading('The sketch');
    await fireEvent.click(screen.getByText('loop')); await heading('The loop');
    await fireEvent.click(screen.getByText('gate')); await heading('The gate');
    await fireEvent.click(screen.getByRole('button', { name: 'Back to The loop' })); await heading('The loop');
    await fireEvent.click(screen.getByRole('button', { name: 'Back to The sketch' })); await heading('The sketch');
    await fireEvent.click(screen.getByRole('button', { name: 'Back to all concepts' })); await heading('Concepts');
  });

  it('EX-3: what links here is a list of links', async () => {
    await openPage();
    await fireEvent.click(await screen.findByRole('button', { name: 'The sketch' }));
    expect(await screen.findByRole('button', { name: 'A design' })).toBeTruthy();
  });

  it('the owner corrects a note on the page', async () => {
    await openPage();
    await fireEvent.click(await screen.findByRole('button', { name: 'The gate' }));
    await fireEvent.click(await screen.findByRole('button', { name: 'Correct this note' }));
    await fireEvent.input(screen.getByLabelText(/Meaning/), { target: { value: 'Holds a stage.' } });
    await fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Holds a stage.')).toBeTruthy();
    expect(sent.filter((s) => s.url.includes('/concepts/'))).toEqual([{ url: '/api/concepts/gate', body: JSON.stringify({ summary: 'Holds a stage.', body: 'A check.' }) }]);
  });
});
