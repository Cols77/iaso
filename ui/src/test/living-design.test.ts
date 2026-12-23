// SR-632: when the open design gets a new stage, the page offers it and stays where the owner is.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import Studies from '../components/Studies.svelte';

const sketch = { slug: 'draft-l', title: 'Sketch: A loop', loop: 'l', step: 'clarify', stage: 'sketch', version: '1', why: '', status: 'opened', body: 'The first picture.', clips: {} };
let now: typeof sketch;
let tick: () => void;

beforeEach(() => {
  now = sketch;
  const real = globalThis.setInterval;   // only the page's own 15 s refresh is held
  vi.stubGlobal('setInterval', (run: () => void, ms?: number) => { if (ms !== 15000) return real(run, ms); tick = run; return 1; });
  vi.stubGlobal('fetch', vi.fn(async (input: string) => input.endsWith('/open') ? Response.json(now)
    : Response.json({ studies: [{ ...now, body: undefined }], understanding: { text: '', knows: [], needs: [] } })));
  history.replaceState({}, '', '/?study=draft-l');
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe('a new stage of the open design (SR-632)', () => {
  it('EX-2 to EX-4: it is offered, the page does not move, and pressing shows it', async () => {
    render(Studies, { capability: 't' });
    await screen.findByText('The first picture.');
    expect(screen.queryByText(/is ready/)).toBeNull();
    now = { ...sketch, title: 'Planned design: A loop', stage: 'plan', version: '2', body: 'What changed: the order.' };
    tick();
    await screen.findByText(/The planned design is ready/);
    expect(screen.getByText('The first picture.')).toBeTruthy();
    await fireEvent.click(screen.getByRole('button', { name: 'Show it' }));
    await screen.findByText('What changed: the order.');
    await waitFor(() => expect(screen.queryByText(/is ready/)).toBeNull());
  });

  it('a redraw is offered too, and the final design under its new name', async () => {
    render(Studies, { capability: 't' });
    await screen.findByText('The first picture.');
    now = { ...sketch, version: '2' }; tick();
    await screen.findByText(/The sketch was redrawn/);
    now = { ...sketch, slug: 'design-l', stage: 'delivery', version: '3' }; tick();
    await screen.findByText(/The delivered design is ready/);
  });
});
