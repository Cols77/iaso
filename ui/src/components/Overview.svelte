<script lang="ts">
  // SR-665: where the project stands, read again by itself while the page is open. It only
  // shows: nothing here starts, closes, ranks or answers anything.
  import { onMount } from 'svelte';
  import { api } from '../lib/api';
  import type { Overview } from '../lib/types';
  let { capability }: { capability: string } = $props();
  const AGAIN_MS = 10_000; const NO_ANSWER_MS = 30_000;
  let data = $state<Overview>(); let failed = $state(false);
  let timer: ReturnType<typeof setTimeout>; let busy = false; let gone = false;
  const readAt = $derived(data ? new Date(data.at).toLocaleTimeString() : '');

  async function read() {
    if (busy) return;
    busy = true; clearTimeout(timer);
    let limit: ReturnType<typeof setTimeout> | undefined;
    try {
      data = await Promise.race([api<Overview>('/api/overview', capability),
        new Promise<never>((_, fail) => { limit = setTimeout(() => fail(new Error('no answer')), NO_ANSWER_MS); })]);
      failed = false;
    } catch { failed = true; } finally {
      clearTimeout(limit); busy = false;
      if (!gone && !document.hidden) timer = setTimeout(() => void read(), AGAIN_MS);
    }
  }
  onMount(() => {
    // a tab nobody looks at asks nothing; it reads at once when they come back to it
    const seen = () => { if (!document.hidden) void read(); };
    document.addEventListener('visibilitychange', seen);
    void read();
    return () => { gone = true; clearTimeout(timer); document.removeEventListener('visibilitychange', seen); };
  });
</script>
<svelte:head><title>iaso overview</title></svelte:head>
<div class="overview">
  <div class="overview-head"><div><span class="eyebrow">Where the project stands</span><h1>Overview</h1></div>
    {#if data && !failed}<span class="muted">last read at {readAt}</span>{/if}</div>
  {#if failed}<div class="action-error" role="alert">{data ? `Out of date since ${readAt}: iaso cannot be reached.` : 'iaso cannot be reached, so nothing has been read yet.'} This page keeps trying.</div>{/if}
  {#if data}
    <div class="overview-parts">
      {#each data.parts as part (part.key)}
        <section class="overview-part" class:next={part.key === 'next'} aria-labelledby={`part-${part.key}`}>
          <h2 id={`part-${part.key}`}>{part.title}{#if part.rows.length} <span class="count">{part.rows.length + part.more}</span>{/if}</h2>
          {#if part.error}<p class="overview-unread">Not read: {part.error}</p>{/if}
          {#each part.rows as row, n (n)}
            <div class="overview-row">{#if row.state}<span class="issue-meta">{row.state}</span>{/if}<strong title={row.text}>{row.text}</strong>{#if row.note}<span class="issue-preview" title={row.note}>{row.note}</span>{/if}</div>
          {:else}{#if !part.error}<p class="muted">Nothing.</p>{/if}{/each}
          {#if part.more}<p class="muted">and {part.more} more</p>{/if}
        </section>
      {/each}
    </div>
  {:else if !failed}<p class="muted" role="status">Reading where the project stands…</p>{/if}
</div>
