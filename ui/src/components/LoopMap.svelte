<script lang="ts">
  // SR-715, SR-716: the loop as a map. The owner sets each check, model and step from any recipe
  // and saves the result; on a running loop the checks light up as they happen, and what is still
  // to come can be changed.
  import { onMount } from 'svelte';
  import { api, ApiError } from '../lib/api';
  import type { LoopMap, LoopSetup, RunningLoop } from '../lib/types';
  let { capability }: { capability: string } = $props();
  const AGAIN_MS = 2_000;
  const LEVELS = [['block', 'Stop'], ['warn', 'Hint'], ['silent', 'Count'], ['off', 'Off']] as const;
  const SAID: Record<string, string> = { block: 'stopped it', warn: 'gave a hint', silent: 'only counted it' };
  const wanted = new URLSearchParams(location.search).get('loop') ?? '';

  let map = $state<LoopMap>(); let running = $state<RunningLoop>();
  let from = $state(wanted ? `loop:${wanted}` : 'recipe:');
  let levels = $state<Record<string, string>>({}); let models = $state<Record<string, string>>({});
  let skip = $state<string[] | null>(null);
  let name = $state(''); let failed = $state(''); let said = $state(''); let replace = $state(false); let busy = $state(false);
  let timer: ReturnType<typeof setTimeout>; let gone = false; let opened = $state('');

  const loopId = $derived(from.startsWith('loop:') ? from.slice(5) : '');
  const recipe = $derived(map?.recipes.find(r => `recipe:${r.name}` === from));
  const base = $derived<LoopSetup | undefined>(loopId ? (running?.id === loopId ? running : undefined) : recipe);
  const live = $derived(loopId && running?.id === loopId ? running : undefined);
  const skipped = $derived(skip ?? base?.skip ?? []);
  const count = $derived(Object.keys(levels).length + Object.keys(models).length
    + (skip ? ['plan', 'proof'].filter(s => skip!.includes(s) !== base?.skip.includes(s)).length : 0));
  const at = $derived(live && map ? map.steps.findIndex(s => s.key === live.step) : -1);

  const text = (e: unknown) => e instanceof Error ? e.message : String(e);
  const level = (check: string) => levels[check] ?? base?.levels[check] ?? 'block';
  const model = (part: string) => models[part] ?? base?.models[part] ?? '';
  const time = (when: string) => new Date(when).toLocaleTimeString();

  function set(kind: Record<string, string>, held: Record<string, string>, key: string, value: string) {
    if (held[key] === value) delete kind[key]; else kind[key] = value;
    said = '';
  }
  function toggle(step: string) {
    skip = skipped.includes(step) ? skipped.filter(s => s !== step) : [...skipped, step]; said = '';
  }
  function clear() { levels = {}; models = {}; skip = null; replace = false; }
  const asked = () => ({ levels, models, ...(skip ? { skip } : {}) });

  async function readMap() { map = await api<LoopMap>('/api/loop', capability); }
  async function readLoop() {
    clearTimeout(timer);
    const id = loopId;
    if (!id) return;
    try {
      const got = await api<RunningLoop>(`/api/loop/${id}`, capability);
      if (id !== loopId) return;
      if (running?.id !== id) opened = new Date().toISOString();
      running = got; failed = '';
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) { failed = `${text(e)}. What it showed last stays here.`; return; }
      failed = 'iaso cannot be reached. This page keeps trying.';
    } finally {
      if (!gone && !document.hidden && loopId && !failed.includes('is over')) { clearTimeout(timer); timer = setTimeout(() => void readLoop(), AGAIN_MS); }
    }
  }
  function choose() { clear(); said = ''; failed = ''; void readLoop(); }

  async function save() {
    busy = true; failed = '';
    try {
      const got = await api<{ name: string }>('/api/recipes', capability, { ...asked(), name, replace,
        ...(loopId ? { loop: loopId } : { from: recipe?.name ?? '' }) });
      await readMap();
      if (!loopId) { clear(); if (map?.recipes.some(r => r.name === got.name)) from = `recipe:${got.name}`; }
      replace = false; name = '';
      said = `Saved as ${got.name}. The question that opens your next loop offers it.`;
    } catch (e) {
      replace = e instanceof ApiError && e.status === 409; failed = text(e);
    } finally { busy = false; }
  }
  async function apply() {
    busy = true; failed = '';
    try {
      running = await api<RunningLoop>(`/api/loop/${loopId}`, capability, asked());
      clear(); said = 'Changed. It holds from the next time each one is due.';
    } catch (e) { failed = text(e); } finally { busy = false; }
  }

  onMount(() => {
    const seen = () => { if (!document.hidden) void readLoop(); };
    document.addEventListener('visibilitychange', seen);
    void readMap().catch(e => { failed = text(e); });
    void readLoop();
    return () => { gone = true; clearTimeout(timer); document.removeEventListener('visibilitychange', seen); };
  });
</script>
<svelte:head><title>iaso loop map</title></svelte:head>
<div class="loopmap">
  <div class="overview-head"><div><span class="eyebrow">{live ? 'Running now' : 'How a loop runs'}</span><h1>{live ? live.title : 'Loop map'}</h1></div>
    {#if map}<label class="loopmap-from">{loopId ? "Showing" : "Start from"}
      <select bind:value={from} onchange={choose}>
        {#if map.loops.length || wanted}<optgroup label="Running loops">
          {#each map.loops as l (l.id)}<option value={`loop:${l.id}`}>{l.title}</option>{/each}
          {#if wanted && !map.loops.some(l => l.id === wanted)}<option value={`loop:${wanted}`}>This session's loop</option>{/if}
        </optgroup>{/if}
        <optgroup label="Recipes">{#each map.recipes as r (r.name)}<option value={`recipe:${r.name}`}>{r.label}{r.own ? ' (yours)' : ''}</option>{/each}</optgroup>
      </select></label>{/if}</div>
  {#if recipe}<p class="muted">{recipe.does}</p>{/if}
  {#if live}<p class="muted">Set to {live.recipe || "this machine's default"}. What already happened stays as it was; a change holds from the next time it is due.</p>{/if}
  {#each map?.problems ?? [] as problem (problem)}<p class="overview-unread">{problem}</p>{/each}
  {#if map && base}
    <ol class="loopmap-strip" aria-label="Steps">
      {#each map.steps as step, i (step.key)}
        {@const off = !!step.skip && skipped.includes(step.skip)}
        <li class:done={at > i && step.key !== 'any' && !off} class:current={at === i} class:off aria-current={at === i ? 'step' : undefined}><a href={`#step-${step.key}`}>{step.title}</a></li>
      {/each}
    </ol>
    {#each map.steps as step, i (step.key)}
      {@const off = !!step.skip && skipped.includes(step.skip)}
      {@const over = !!live && step.key === 'plan' && at > i}
      <section class="loopmap-step" class:current={at === i} class:off id={`step-${step.key}`} aria-labelledby={`title-${step.key}`}>
        <div class="loopmap-title"><h2 id={`title-${step.key}`}>{step.title}</h2>
          {#if at === i}<span class="loopmap-tag now">{live?.stopped ? `stopped at ${live.stopped}` : 'now'}</span>
          {:else if off}<span class="loopmap-tag">skipped</span>
          {:else if live?.over.includes(step.key)}<span class="loopmap-tag ok">passed</span>{/if}
          {#if step.skip}<label class="loopmap-skip"><input type="checkbox" checked={off} disabled={over} onchange={() => toggle(step.skip)}/> Skip this step</label>{/if}
        </div>
        <p class="muted">{step.says}</p>
        {#each step.parts as part (part)}
          {@const options = map.parts[part].options}
          <label class="loopmap-model"><span>The model that {map.parts[part].says}</span>
            <select value={model(part)} onchange={e => set(models, base.models, part, e.currentTarget.value)}>
              <option value="">Automatic</option>
              {#if model(part) && !options.some(o => o.value === model(part))}<option value={model(part)}>{model(part)} (not usable here)</option>{/if}
              {#each options as o (o.value)}<option value={o.value}>{o.value.replace(':', ' · ')}{o.recommended ? ' (recommended)' : ''}</option>{/each}
            </select></label>
        {/each}
        {#each step.checks as check (check)}
          {@const did = live?.did[check]}
          {@const fixed = map.checks[check].fixed}
          <div class="loopmap-check" class:lit={!!did} class:fresh={!!did && did.latest[0].at > opened} class:edited={check in levels} data-level={level(check)}>
            <div class="loopmap-says"><strong>{map.checks[check].says}</strong><code>{check}</code>
              {#if did}<span class="loopmap-did">{SAID[did.latest[0].level] ?? did.latest[0].level} at {time(did.latest[0].at)}{did.times > 1 ? `, ${did.times} times in all` : ''}: {did.latest[0].why}</span>{/if}
              {#if live?.later?.[check]}<span class="loopmap-did">The main folder keeps this machine's level. Yours, {LEVELS.find(([v]) => v === live.later?.[check])?.[1]}, holds once the loop works in its own copy.</span>{/if}</div>
            <fieldset class="loopmap-levels" disabled={fixed} title={fixed ? 'Only this machine\'s own settings change this one' : undefined}>
              <legend class="sr-only">{map.checks[check].says}</legend>
              {#each LEVELS as [value, label] (value)}
                <label class={value} class:on={level(check) === value}><input type="radio" name={`${step.key}-${check}`} {value} checked={level(check) === value} onchange={() => set(levels, base.levels, check, value)}/>{label}</label>
              {/each}
            </fieldset>
          </div>
        {/each}
      </section>
    {/each}
    {#if live?.changes.length}<section class="loopmap-step"><h2>Changed while it ran</h2>
      {#each live.changes as change, n (n)}<p class="muted">{time(change.at)}, at {change.step}: {change.changed.map(c => `${map!.checks[c.what]?.says ?? c.what}: ${c.from || 'automatic'} → ${c.to || 'automatic'}`).join('; ')}</p>{/each}</section>{/if}
    <div class="loopmap-bar" role="group" aria-label="Your changes">
      <span>{count ? `${count} change${count > 1 ? 's' : ''} not saved` : 'No changes'}</span>
      {#if live}<button class="primary" disabled={!count || busy} onclick={apply}>Apply to this loop</button>{/if}
      <input aria-label="Recipe name" placeholder="Recipe name" maxlength="40" bind:value={name} oninput={() => { replace = false; }}/>
      <button class:primary={!live} disabled={!name.trim() || busy} onclick={save}>{replace ? 'Replace it' : 'Save as a recipe'}</button>
      {#if count}<button disabled={busy} onclick={clear}>Undo</button>{/if}
      {#if failed}<span class="loopmap-failed" role="alert">{failed}</span>{:else if said}<span role="status">{said}</span>{/if}
    </div>
  {:else if failed}<div class="action-error" role="alert">{failed}</div>
  {:else}<p class="muted" role="status">Reading the loop…</p>{/if}
</div>
