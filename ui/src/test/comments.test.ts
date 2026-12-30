// SR-633: the owner comments on a section or a diagram; the page says whether the agent read it.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import Studies from '../components/Studies.svelte';

const design = { slug: 'draft-l', title: 'Sketch: A loop', loop: 'l', step: 'clarify', stage: 'sketch', version: '1', why: '', status: 'opened', body: '## Which loop\n\nIt.\n\n## Status\n\nDrawn.', clips: {}, parts: ['Which loop', 'Status'], comments: [] };
const posted: { url: string; body: unknown }[] = [];

afterEach(() => { cleanup(); vi.unstubAllGlobals(); posted.length = 0; });

describe('comments on the design page (SR-633)', () => {
  it('EX-1: a section is picked beside its title, and the words go with that part', async () => {
    vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith('/comment')) { const body = JSON.parse(String(init?.body)); posted.push({ url, body }); return Response.json({ parts: design.parts, comments: [{ id: 'a', ...body, read: false }] }); }
      return Response.json(url.endsWith('/open') ? design : { studies: [design], understanding: { text: '', knows: [], needs: [] } });
    }));
    history.replaceState({}, '', '/?study=draft-l');
    render(Studies, { capability: 't' });
    await fireEvent.click(await screen.findByRole('button', { name: 'Comment on Status' }));
    expect((screen.getByLabelText('Part') as HTMLSelectElement).value).toBe('Status');
    expect(screen.getByRole('button', { name: 'Send' })).toHaveProperty('disabled', true);
    await fireEvent.input(screen.getByLabelText('Your comment'), { target: { value: 'Say what is next' } });
    await fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    await screen.findByText('waiting for the agent');
    expect(posted).toEqual([{ url: '/api/studies/draft-l/comment', body: { part: 'Status', text: 'Say what is next' } }]);
  });
});
