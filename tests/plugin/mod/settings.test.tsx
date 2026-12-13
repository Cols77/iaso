// SR-543..SR-548: the settings class of the pane: every variant is a button, the current one bold,
// a press runs `iaso mod settings` with the panel's key and the pane draws the saved answer.
import { describe, expect } from 'claude-code/testing'

import { ROOT, SESSION } from './fixtures'
import { BAND, install, START, SURFACES, test, world } from './harness'

const STAMP = `${ROOT}/.git/iaso-loops.stamp`

const offer = (provider: string, model: string, over: object = {}) =>
  ({ provider, model, size: 'm', free: false, recommended: false, reason: '', ...over })

const SETTINGS = {
  tabs: ['models', 'self-fix', 'default agent', 'evaluator mode'],
  evaluator_mode: 'ask', self_fix: 'wait', default_agent: { codex: 'codex' },
  agents: ['claude-code', 'codex', 'hermes'], providers: ['claude-code', 'codex', 'hermes', 'openrouter'],
  models: [{ part: 'judge', current: { provider: 'claude-code', model: 'sonnet' },
    offered: [offer('claude-code', 'sonnet', { recommended: true, reason: 'best value' }), offer('openrouter', 'meta/llama:free', { free: true })],
    not_offered: [{ provider: 'codex', reason: 'not installed' }] }],
}

const pane = (surface: 'terminal' | 'desktop') => ({
  plugin: 'iaso', surface, component: 'Pane' as const, requestId: 'iaso-pane',
  props: { title: 'iaso', bodyColumns: 80, placement: 'dock', scroll: { offset: 0, bodyRows: 40 } },
}) as any

function settingsWorld() {
  const w = world()
  let now: any = SETTINGS
  const base = w.answer
  w.answer = (action, argv) => {
    if (action === 'loops') return { exitCode: 0, data: { rows: [], live: 0, idle: 0, stamp: STAMP, counts: {} } }
    if (action === 'known') return { exitCode: 0, data: { open: 0, issues: [] } }
    if (action === 'settings') {
      const sent = JSON.parse(w.runs[w.runs.length - 1]!.stdin || '{}')
      if (sent.tab === 'models') now = { ...now, models: [{ ...now.models[0], current: { provider: sent.choice.split(':')[0], model: sent.choice.slice(sent.choice.indexOf(':') + 1) } }] }
      if (sent.tab === 'self-fix') now = { ...now, self_fix: sent.value }
      if (sent.tab === 'default agent') now = { ...now, default_agent: { ...now.default_agent, [sent.agent]: sent.value } }
      if (sent.tab === 'evaluator mode') now = { ...now, evaluator_mode: sent.value }
      return { exitCode: 0, data: now }
    }
    return base(action, argv)
  }
  w.files[STAMP] = 'one'
  return w
}

const saves = (w: { runs: { argv: string[]; stdin: string }[] }) =>
  w.runs.filter(r => r.argv[4] === 'settings' && JSON.parse(r.stdin || '{}').tab).map(r => JSON.parse(r.stdin))

async function open($: any, on: any, surface: 'terminal' | 'desktop', row: string, w = settingsWorld()) {
  install(on, w)
  await $.session.start(START)
  const band = await $.ui.mount({ plugin: 'iaso', surface, ...BAND })
  await band.press({ key: 'chip:settings' })
  const view = await $.ui.mount(pane(surface))
  await view.press({ key: `row:settings:${row}` })
  return { w, view }
}

const shown = async (view: any, key: string) => (await view.find({ key }))?.props.value

for (const surface of SURFACES) {
  describe(`the settings class on the ${surface}`, () => {
    test('SR-544: a model pick saves it for its part, the key on stdin, never argv', async ($, on) => {
      const { w, view } = await open($, on, surface, 'models:judge')
      const sel = await view.find({ key: 'sel:model:judge' })
      expect(sel?.props.value).toBe('claude-code:sonnet')
      expect(sel?.props.options).toEqual([
        { value: 'claude-code:sonnet', label: 'claude-code:sonnet (recommended)' },
        { value: 'openrouter:meta/llama:free', label: 'openrouter:meta/llama:free (free)' }])
      expect(await view.find({ type: 'Text', text: '  codex not offered: not installed' })).toBeDefined()
      expect(await view.find({ type: 'Text', text: 'sonnet: best value' })).toBeDefined()
      await view.select({ key: 'sel:model:judge', value: 'openrouter:meta/llama:free' })
      const sent = saves(w)
      expect(sent.length).toBe(1)
      expect(sent[0]).toMatchObject({ tab: 'models', part: 'judge', choice: 'openrouter:meta/llama:free' })
      expect(typeof sent[0].key).toBe('string')
      expect(w.runs.every(r => !r.argv.includes(sent[0].key))).toBe(true)
      expect(await shown(view, 'sel:model:judge')).toBe('openrouter:meta/llama:free')
    })

    test('SR-545: the self-fix Select offers wait, stay and up and saves the pick', async ($, on) => {
      const { w, view } = await open($, on, surface, 'self-fix')
      expect((await view.find({ key: 'sel:selffix' }))?.props.options.map((o: any) => o.value)).toEqual(['wait', 'stay', 'up'])
      expect(await shown(view, 'sel:selffix')).toBe('wait')
      await view.select({ key: 'sel:selffix', value: 'up' })
      expect(saves(w)[0]).toMatchObject({ tab: 'self-fix', value: 'up' })
      expect(await shown(view, 'sel:selffix')).toBe('up')
    })

    test('SR-548: a coding agent row shows its default and a Select of the four providers', async ($, on) => {
      const { w, view } = await open($, on, surface, 'agent:codex')
      expect((await view.find({ key: 'sel:agent:codex' }))?.props.options.map((o: any) => o.value)).toEqual(['claude-code', 'codex', 'hermes', 'openrouter'])
      expect(await shown(view, 'sel:agent:codex')).toBe('codex')
      await view.select({ key: 'sel:agent:codex', value: 'hermes' })
      expect(saves(w)[0]).toMatchObject({ tab: 'default agent', agent: 'codex', value: 'hermes' })
      expect(await shown(view, 'sel:agent:codex')).toBe('hermes')
    })

    test('SR-543: the evaluator pick carries the key and the pane draws the saved answer', async ($, on) => {
      const { w, view } = await open($, on, surface, 'evaluator mode')
      await view.select({ key: 'sel:evaluator', value: 'always' })
      expect(saves(w)[0]).toMatchObject({ tab: 'evaluator mode', value: 'always' })
      expect(typeof saves(w)[0].key).toBe('string')
      expect(await shown(view, 'sel:evaluator')).toBe('always')
    })

    test('SR-543: a refusal toasts iaso\'s own words and the pane stays as it was', async ($, on) => {
      const w = settingsWorld()
      const ok = w.answer
      w.answer = (action, argv) => action === 'settings' && JSON.parse(w.runs[w.runs.length - 1]!.stdin || '{}').tab
        ? { exitCode: 3, data: null, stderr: 'iaso mod settings: the model is not offered here' } : ok(action, argv)
      const { view } = await open($, on, surface, 'self-fix', w)
      await view.select({ key: 'sel:selffix', value: 'up' })
      expect(w.toasts).toContain('the model is not offered here')
      expect(await shown(view, 'sel:selffix')).toBe('wait')
    })
  })
}
