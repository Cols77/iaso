<script lang="ts">
  // Studies and the Understanding page (SR-292..294; DEC-151): beside the questions, never an
  // answer to a session (DEC-152). A study about a conflict lays out both sides; no choice here.
  import { onMount, tick } from 'svelte';
  import { api, apiBlob } from '../lib/api';
  import { placeClips } from '../lib/clips';
  import { placeComments } from '../lib/comments';
  import { drawDiagrams, studyHtml } from '../lib/markdown';
  import type { Concept, ConceptRow, Study, StudyList, Understanding } from '../lib/types';
  let { capability }: { capability: string } = $props();
  let studies = $state<Study[]>([]); let understanding = $state<Understanding>({text:'',knows:[],needs:[]});
  let selected = $state(''); let open = $state<Study>(); let draft = $state(''); let error = $state(''); let saved = $state(''); let busy = $state(false);
  // SR-638: the notes read so far, so back leads to the previous one
  let trail = $state<Concept[]>([]); const note = $derived(trail.at(-1));
  let concepts = $state<ConceptRow[]>([]); let problems = $state<string[]>([]); let find = $state('');
  let editing = $state(false); let meaning = $state(''); let text = $state('');
  // SR-632: a newer stage of the open design; the page offers it and never moves by itself
  let newer = $state<Study>();
  const STAGE = {sketch: 'The sketch', plan: 'The planned design', delivery: 'The delivered design'};
  const UNDERSTANDING = '#understanding'; const CONCEPTS = '#concepts';
  const found = $derived(concepts.filter((c) => [c.title, c.slug.replaceAll('-', ' '), ...c.names].some((n) => n.toLowerCase().includes(find.trim().toLowerCase()))));
  let bodyEl = $state<HTMLElement>();
  // SR-633: the part of the design the owner is commenting on, and their words
  let part = $state(''); let remark = $state(''); let remarkEl = $state<HTMLTextAreaElement>();
  const partsKey = $derived(JSON.stringify(note ? [] : open?.parts ?? []));
  const html = $derived(studyHtml(note?.body ?? open?.body ?? ''));
  // SR-293: the diagrams are drawn once the study's HTML is in place
  $effect(() => { void html; const el = bodyEl; const parts: string[] = JSON.parse(partsKey);
    if (el) void tick().then(() => drawDiagrams(el)).then(() => placeComments(el, parts, (label) => { part = label; remarkEl?.focus(); })); });
  // SR-319, SR-365, SR-370: each clip plays at its place in the body; its object URLs are
  // revoked when the study or a clip's state changes
  const clipsKey = $derived(JSON.stringify(open?.clips ?? {}));
  $effect(() => {
    void html; const key = clipsKey; const el = bodyEl; const slug = open?.slug;
    if (!el || !slug) return;
    let gone = false; const made: string[] = [];
    const fetchUrl = async (clip: string, kind: string) => { const url = URL.createObjectURL(await apiBlob(`/api/studies/${encodeURIComponent(slug)}/media/${encodeURIComponent(clip)}/${kind}`, capability)); if (gone) URL.revokeObjectURL(url); else made.push(url); return url; };
    void tick().then(() => gone ? undefined : placeClips(el, JSON.parse(key), fetchUrl, () => gone));
    return () => { gone = true; made.forEach((url) => URL.revokeObjectURL(url)); };
  });
  async function load() {
    try { const data = await api<StudyList>('/api/studies', capability); studies = data.studies; understanding = data.understanding; if (selected === UNDERSTANDING && !busy) draft = understanding.text; error = '';
      // a clip that finished rendering shows without reopening the study (SR-316 EX-2)
      const fresh = studies.find((s) => s.slug === open?.slug) ?? (open?.stage ? studies.find((s) => s.stage && s.loop === open?.loop) : undefined);
      newer = open?.stage && fresh?.version !== open.version ? fresh : undefined;
      if (open && fresh && JSON.stringify(fresh.clips ?? {}) !== JSON.stringify(open.clips ?? {})) open = {...open, clips: fresh.clips};
      if (open && fresh?.slug === open.slug) open.comments = fresh.comments; }
    catch (cause) { error = cause instanceof Error ? cause.message : 'Unable to load the studies.'; }
  }
  async function choose(slug: string) {
    if (slug !== selected) { part = ''; remark = ''; }
    selected = slug; saved = ''; open = undefined; newer = undefined; trail = []; editing = false;
    // the URL names the open study, so a reload onto a newer build (SR-342) comes back to it
    const url = new URL(location.href); url.searchParams.set('study', slug); history.replaceState(history.state, '', url);
    if (slug === UNDERSTANDING) { draft = understanding.text; return; }
    if (slug === CONCEPTS) { await loadConcepts(); return; }
    try { open = await api<Study>(`/api/studies/${encodeURIComponent(slug)}/open`, capability, {}); await load(); }
    catch (cause) { error = cause instanceof Error ? cause.message : 'Unable to open the study.'; }
  }
  // SR-603: a concept link in the body opens that concept's note in the room
  async function followConcept(event: MouseEvent) {
    const link = (event.target as HTMLElement).closest<HTMLElement>('a.concept'); const slug = link?.dataset.concept;
    if (!slug) return; event.preventDefault(); await openConcept(slug);
  }
  async function openConcept(slug: string) {
    if (slug === note?.slug) return;
    try { trail = [...trail, await api<Concept>(`/api/concepts/${encodeURIComponent(slug)}`, capability)]; editing = false; saved = ''; error = ''; }
    catch (cause) { error = cause instanceof Error ? cause.message : 'Unable to open the concept note.'; }
  }
  async function loadConcepts() {
    try { const data = await api<{concepts: ConceptRow[]; problems: string[]}>('/api/concepts', capability); concepts = data.concepts; problems = data.problems; error = ''; }
    catch (cause) { error = cause instanceof Error ? cause.message : 'Unable to load the concepts.'; }
  }
  async function correct() {
    if (!note || busy) return; busy = true;
    try { trail = [...trail.slice(0, -1), await api<Concept>(`/api/concepts/${encodeURIComponent(note.slug)}`, capability, {summary: meaning, body: text})]; editing = false; saved = 'Your correction is saved.'; error = ''; if (selected === CONCEPTS) await loadConcepts(); }
    catch (cause) { error = cause instanceof Error ? cause.message : 'Unable to save.'; } finally { busy = false; }
  }
  async function comment() {
    if (!open || busy) return; busy = true;
    try { const data = await api<Pick<Study, 'parts' | 'comments'>>(`/api/studies/${encodeURIComponent(open.slug)}/comment`, capability, {part, text: remark}); open = {...open, comments: data.comments}; remark = ''; saved = 'Your comment is sent to the loop.'; error = ''; }
    catch (cause) { error = cause instanceof Error ? cause.message : 'Unable to send the comment.'; } finally { busy = false; }
  }
  async function mark(how: 'known' | 'deeper') {
    if (!open || busy) return; busy = true;
    try { const data = await api<{study: Study; understanding: Understanding}>(`/api/studies/${encodeURIComponent(open.slug)}/mark`, capability, {mark: how}); open = data.study; understanding = data.understanding; saved = how === 'known' ? 'Noted: you know this. No more studies on it at this depth.' : 'Noted: a deeper study on this can come next.'; await load(); }
    catch (cause) { error = cause instanceof Error ? cause.message : 'Unable to save.'; } finally { busy = false; }
  }
  async function save() {
    busy = true;
    try { understanding = await api<Understanding>('/api/understanding', capability, {text: draft}); draft = understanding.text; saved = 'Your understanding is saved.'; error = ''; }
    catch (cause) { error = cause instanceof Error ? cause.message : 'Unable to save.'; } finally { busy = false; }
  }
  onMount(() => { const asked = new URLSearchParams(location.search).get('study'); void (asked ? choose(asked) : load()); const timer = setInterval(() => { if (!document.hidden) void load(); }, 15000); return () => clearInterval(timer); });
</script>
<div class="studies">
  <nav class="study-list" aria-label="Studies">
    <div class="inbox-heading"><div><span class="eyebrow">Learn the system</span><h2>Studies <span class="count">{studies.length}</span></h2></div></div>
    <button class="issue-row" class:selected={selected === UNDERSTANDING} aria-current={selected === UNDERSTANDING ? 'true' : undefined} onclick={() => void choose(UNDERSTANDING)}><span class="issue-meta"><span>your picture</span></span><strong>Understanding</strong><span class="issue-preview">{understanding.knows.length} known · {understanding.needs.length} to learn</span></button>
    <button class="issue-row" class:selected={selected === CONCEPTS} aria-current={selected === CONCEPTS ? 'true' : undefined} onclick={() => void choose(CONCEPTS)}><span class="issue-meta"><span>the project's words</span></span><strong>Concepts</strong><span class="issue-preview">Each word with its one agreed meaning</span></button>
    {#each studies as item (item.slug)}<button class="issue-row" class:selected={item.slug === selected} aria-current={item.slug === selected ? 'true' : undefined} onclick={() => void choose(item.slug)}><span class="issue-meta"><span>{item.step}</span>{#if item.status === 'new'}<span class="study-new">new</span>{/if}{#if item.changed}<span class="study-new">out of date</span>{/if}</span><strong>{item.title}</strong><span class="issue-preview">{item.why}</span></button>
    {:else}<div class="inbox-empty">No study yet. During an intent loop the agent may write one per step.</div>{/each}
  </nav>
  <main class="issue-detail" aria-live="polite">
    {#if error}<div class="action-error" role="alert">{error}</div>{/if}
    {#if newer?.stage}{@const next = newer}<div class="receipt" role="status">{STAGE[newer.stage]} {newer.stage === open?.stage ? 'was redrawn' : 'is ready'}. <button onclick={() => void choose(next.slug)}>Show it</button></div>{/if}
    {#if selected === UNDERSTANDING}
      <span class="eyebrow">Your understanding</span><h1>What you know of the system</h1>
      <p class="muted">One line each: <span class="mono">- knows: …</span> or <span class="mono">- needs: …</span>. Studies follow it: none on what you know, deeper ones on what you need.</p>
      <label class="sr-only" for="understanding-text">Your understanding</label>
      <textarea id="understanding-text" rows="14" bind:value={draft} disabled={busy}></textarea>
      <div class="answer-buttons"><button class="primary" disabled={busy || draft === understanding.text} onclick={() => void save()}>Save</button></div>
    {:else if note}
      <button class="concept-back" onclick={() => { trail = trail.slice(0, -1); editing = false; }}>Back to {trail.at(-2)?.title ?? open?.title ?? 'all concepts'}</button>
      <span class="eyebrow">Concept</span><h1>{note.title}</h1>
      {#if editing}
        <label for="concept-meaning">Meaning, in one line</label><input class="concept-field" id="concept-meaning" bind:value={meaning} disabled={busy} />
        <label for="concept-text">Text</label><textarea class="concept-field" id="concept-text" rows="14" bind:value={text} disabled={busy}></textarea>
        <div class="answer-buttons"><button class="primary" disabled={busy || !meaning.trim() || !text.trim()} onclick={() => void correct()}>Save</button><button disabled={busy} onclick={() => (editing = false)}>Cancel</button></div>
      {:else}
        {#if note.summary}<p class="issue-lead">{note.summary}</p>{/if}
        {#if note.names?.length}<p class="muted">Also called: {note.names.join(', ')}</p>{/if}
        {#if note.relations?.length}<ul aria-label="Relations">{#each note.relations as r}<li>{r.how} <button class="concept-link" onclick={() => void openConcept(r.slug)}>{r.title}</button></li>{/each}</ul>{/if}
        <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions --><div class="study-body" bind:this={bodyEl} onclick={(e) => void followConcept(e)}>{@html html}</div>
        {#if note.linked_from?.length}<h2>What links here</h2><ul aria-label="What links here">{#each note.linked_from as l}<li><button class="concept-link" onclick={() => void (l.kind === 'study' ? choose(l.slug) : openConcept(l.slug))}>{l.title}</button>{l.kind === 'study' ? ' (design or study)' : ''}</li>{/each}</ul>{/if}
        <div class="answer-buttons"><button onclick={() => { meaning = note?.summary ?? ''; text = note?.body ?? ''; saved = ''; editing = true; }}>Correct this note</button></div>
      {/if}
    {:else if selected === CONCEPTS}
      <span class="eyebrow">The project's words</span><h1>Concepts</h1>
      <label for="concept-find">Find a concept by any of its names</label><input class="concept-field" id="concept-find" type="search" bind:value={find} />
      <ul class="concept-list" aria-label="Concepts">{#each found as c (c.slug)}<li><button class="concept-link" onclick={() => void openConcept(c.slug)}>{c.title}</button>{#if c.stale}<span class="study-new">out of date</span>{/if} {c.summary}</li>
      {:else}<li>{concepts.length ? 'No concept has that name.' : 'No concept yet. The agent adds one when a design uses a project word.'}</li>{/each}</ul>
      {#if problems.length}<h2>To put right</h2><ul aria-label="To put right">{#each problems as p}<li>{p}</li>{/each}</ul>{/if}
    {:else if open}
      <span class="eyebrow">Study · {open.step} step</span><h1>{open.title}</h1>
      <p class="issue-lead">{open.why}</p>
      <!-- SR-360 EX-2: a record it was written from changed; the band offers the rewrite -->
      {#if open.changed}<p class="receipt" role="status">out of date: {open.changed} changed</p>{/if}
      <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions --><div class="study-body" bind:this={bodyEl} onclick={(e) => void followConcept(e)}>{@html html}</div>
      {#if open.parts?.length}<section class="comments" aria-label="Comments on this design">
        <h2>Comment on this design</h2>
        {#if open.comments?.length}<ul aria-label="Your comments">{#each open.comments as c (c.id)}<li><strong>{c.part}</strong> {c.text} <span class="muted">{c.read ? 'read by the agent' : 'waiting for the agent'}</span></li>{/each}</ul>{/if}
        <label for="comment-part">Part</label><select class="concept-field" id="comment-part" bind:value={part} disabled={busy}><option value="" disabled>Choose a section or a diagram</option>{#each open.parts as p}<option value={p}>{p}</option>{/each}</select>
        <label for="comment-text">Your comment</label><textarea class="concept-field" id="comment-text" rows="4" bind:this={remarkEl} bind:value={remark} disabled={busy}></textarea>
        <div class="answer-buttons"><button class="primary" disabled={busy || !part || !remark.trim()} onclick={() => void comment()}>Send</button></div>
        <p class="muted">The agent working on this loop reads it before its next step. It asks you any choice in the session, not here.</p>
      </section>{/if}
      <div class="answer-buttons"><button class="primary" disabled={busy} onclick={() => void mark('known')}>I know this</button><button disabled={busy} onclick={() => void mark('deeper')}>Go deeper</button></div>
      <p class="muted">These correct your understanding only; they answer nothing in a session.</p>
    {:else if selected && !error}<p class="muted" role="status">Opening the study…</p>
    {:else}<div class="main-empty"><span class="iaso-mark" aria-hidden="true">◈</span><h1>Studies</h1><p>Open a study, or your understanding.</p></div>{/if}
    {#if saved}<div class="receipt" role="status"><strong>{saved}</strong></div>{/if}
  </main>
</div>
