// SR-603 EX-3 and EX-4: a [words](concept:<slug>) link in a presentation is a visible, highlighted
// link in the room (not dead text), and clicking it opens that concept's note in the room.
import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/svelte';
import Studies from '../components/Studies.svelte';
import { studyHtml } from '../lib/markdown';

const BODY = 'The [plan gate](concept:plan-gate) checks the plan.\n';

describe('inline concept links in the room (SR-603)', () => {
  it('EX-3: the words are a highlighted link carrying the concept, not a dead anchor', () => {
    const el = document.createElement('div');
    el.innerHTML = studyHtml(BODY);
    const link = el.querySelector('a.concept');
    expect(link?.textContent).toBe('plan gate');
    expect(link?.getAttribute('data-concept')).toBe('plan-gate');
    expect(el.textContent).not.toMatch(/concepts used/i);
  });

  it('EX-4: clicking the link opens the note in the room', async () => {
    vi.stubGlobal('fetch', vi.fn(async (input: string) => {
      if (input.includes('/api/concepts/plan-gate')) return Response.json({ slug: 'plan-gate', title: 'The plan gate', body: 'It checks the plan.' });
      const s = { slug: 'x', title: 'A design', step: 'plan', why: '', status: 'opened', body: BODY, clips: {} };
      if (input.endsWith('/open')) return Response.json(s);
      return Response.json({ studies: [s], understanding: { text: '', knows: [], needs: [] } });
    }));
    history.replaceState({}, '', '/?study=x');
    render(Studies, { capability: 'test-token' });
    await fireEvent.click(await screen.findByText('plan gate'));
    await waitFor(() => expect(screen.getByText('The plan gate')).toBeTruthy());
  });
});
