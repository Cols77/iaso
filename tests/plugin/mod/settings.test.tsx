// SR-543..SR-548: the settings pane, apart from the class pane: a tab strip, one tab shown; a model
// part or a coding agent is one line that opens its choices; a press on a choice runs
// `iaso mod settings` with the panel's key and the pane draws the saved answer.
import { describe, expect } from 'claude-code/testing'

import { ROOT, SESSION } from './fixtures'
import { BAND, install, START, SURFACES, test, world } from './harness'

const STAMP = `${ROOT}/.git/iaso-loops.stamp`

const offer = (provider: string, model: string, over: object = {}) =>
  ({ provider, model, size: 'm', free: false, recommended: false, reason: '', ...over })

const SETTINGS = {
  tabs: ['models', 'self-fix', 'default agent', 'evaluator mode', 'checks'],
  evaluator_mode: 'ask', self_fix: 'wait', default_agent: { codex: 'codex' },
  agents: ['claude-code', 'codex', 'hermes'], providers: ['claude-code', 'codex', 'hermes', 'openrouter'],
  checks: { now: 'full', own: 1, problem: '', choices: [{ value: 'trial', label: 'Hints only', note: 'for strong models' },
    { value: 'landing', label: 'Stop only at the merge', note: 'in between' }, { value: 'full', label: 'Every check stops', note: 'for local models' }] },
  models: [{ part: 'judge', current: { provider: 'claude-code', model: 'sonnet' },
    offered: [offer('claude-code', 'sonnet', { recommended: true, reason: 'best value' }), offer('openrouter', 'meta/llama:free', { free: true })],
    not_offered: [{ provider: 'codex', reason: 'not installed' }] }],
}

const pane = (surface: 'terminal' | 'desktop') => ({
  plugin: 'iaso', surface, component: 'Pane' as const, requestId: 'iaso-settings',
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
      if (sent.tab === 'checks') now = { ...now, checks: { ...now.checks, now: sent.value } }
      return { exitCode: 0, data: now }
    }
    return base(action, argv)
  }
  w.files[STAMP] = 'one'
  return w
}

const saves = (w: { runs: { argv: string[]; stdin: string }[] }) =>
  w.runs.filter(r => r.argv[5] === 'settings' && JSON.parse(r.stdin || '{}').tab).map(r => JSON.parse(r.stdin))

async function open($: any, on: any, surface: 'terminal' | 'desktop', row: string, w = settingsWorld()) {
  install(on, w)
  await $.session.start(START)
  const band = await $.ui.mount({ plugin: 'iaso', surface, ...BAND })
  await band.press({ key: 'chip:settings' })
  const view = await $.ui.mount(pane(surface))
  // the row names the tab and, for a model part or a coding agent, the line to open
  const [tab, open] = row === 'models:judge' ? ['models', 'sel:model:judge'] : row === 'agent:codex' ? ['default agent', 'sel:agent:codex'] : [row, '']
  await view.press({ key: `stab:${tab}` })
  if (open) await view.press({ key: `open:${open}` })
  return { w, view }
}

// a setting's list: one Button per variant keyed `<element>|<value>`, the current one bold and marked
const VALUES: Record<string, string[]> = {
  'sel:model:judge': ['claude-code:sonnet', 'openrouter:meta/llama:free'], 'sel:selffix': ['wait', 'stay', 'up'],
  'sel:agent:codex': ['claude-code', 'codex', 'hermes', 'openrouter'], 'sel:evaluator': ['always', 'ask'],
  'sel:checks': ['trial', 'landing', 'full'],
}
const shown = async (view: any, key: string) => {
  for (const v of VALUES[key]!) if (JSON.stringify(await view.find({ key: `${key}|${v}` }) ?? '').includes('●')) return v
  return undefined
}
const offered = async (view: any, key: string, values: string[]) =>
  (await Promise.all(values.map(async v => (await view.find({ key: `${key}|${v}` })) !== undefined))).every(Boolean)

for (const surface of SURFACES) {
  describe(`the settings class on the ${surface}`, () => {
    test('SR-544: a model pick saves it for its part, the key on stdin, never argv', async ($, on) => {
      const { w, view } = await open($, on, surface, 'models:judge')
      expect(await shown(view, 'sel:model:judge')).toBe('claude-code:sonnet')
      expect(await view.find({ type: 'Text', text: '   ● claude-code:sonnet   recommended: best value' })).toBeDefined()
      expect(await view.find({ type: 'Text', text: '   ○ openrouter:meta/llama:free   free' })).toBeDefined()
      expect(await view.find({ type: 'Text', text: '  codex not offered: not installed' })).toBeDefined()
      await view.press({ key: 'sel:model:judge|openrouter:meta/llama:free' })
      const sent = saves(w)
      expect(sent.length).toBe(1)
      expect(sent[0]).toMatchObject({ tab: 'models', part: 'judge', choice: 'openrouter:meta/llama:free' })
      expect(typeof sent[0].key).toBe('string')
      expect(w.runs.every(r => !r.argv.includes(sent[0].key))).toBe(true)
      await view.press({ key: 'open:sel:model:judge' }) // a pick closes the line: open it again to see the mark
      expect(await shown(view, 'sel:model:judge')).toBe('openrouter:meta/llama:free')
    })

    test('SR-545: the self-fix list offers wait, stay and up and saves the pick', async ($, on) => {
      const { w, view } = await open($, on, surface, 'self-fix')
      expect(await offered(view, 'sel:selffix', ['wait', 'stay', 'up'])).toBe(true)
      expect(await shown(view, 'sel:selffix')).toBe('wait')
      await view.press({ key: 'sel:selffix|up' })
      expect(saves(w)[0]).toMatchObject({ tab: 'self-fix', value: 'up' })
      expect(await shown(view, 'sel:selffix')).toBe('up')
    })

    test('SR-548: a coding agent row shows its default and a list of the four providers', async ($, on) => {
      const { w, view } = await open($, on, surface, 'agent:codex')
      expect(await offered(view, 'sel:agent:codex', ['claude-code', 'codex', 'hermes', 'openrouter'])).toBe(true)
      expect(await shown(view, 'sel:agent:codex')).toBe('codex')
      await view.press({ key: 'sel:agent:codex|hermes' })
      expect(saves(w)[0]).toMatchObject({ tab: 'default agent', agent: 'codex', value: 'hermes' })
      await view.press({ key: 'open:sel:agent:codex' }) // a pick closes the line: open it again to see the mark
      expect(await shown(view, 'sel:agent:codex')).toBe('hermes')
    })

    test('SR-543: the evaluator pick carries the key and the pane draws the saved answer', async ($, on) => {
      const { w, view } = await open($, on, surface, 'evaluator mode')
      await view.press({ key: 'sel:evaluator|always' })
      expect(saves(w)[0]).toMatchObject({ tab: 'evaluator mode', value: 'always' })
      expect(typeof saves(w)[0].key).toBe('string')
      expect(await shown(view, 'sel:evaluator')).toBe('always')
    })

    test('SR-711: the checks tab shows the three profiles and saves the pick with the key', async ($, on) => {
      const { w, view } = await open($, on, surface, 'checks')
      expect(await shown(view, 'sel:checks')).toBe('full')
      expect(await view.find({ type: 'Text', text: '   ○ Hints only   for strong models' })).toBeDefined()
      expect(await view.find({ type: 'Text', text: '1 check or family keeps its own level' })).toBeDefined()
      expect(await view.find({ key: 'checks:problem' })).toBeUndefined()
      await view.press({ key: 'sel:checks|trial' })
      expect(saves(w)[0]).toMatchObject({ tab: 'checks', value: 'trial' })
      expect(typeof saves(w)[0].key).toBe('string')
      expect(await shown(view, 'sel:checks')).toBe('trial')
    })

    test('SR-711: a line iaso cannot read is said in the tab', async ($, on) => {
      const w = settingsWorld()
      const ok = w.answer
      w.answer = (action, argv) => action === 'settings'
        ? { exitCode: 0, data: { ...SETTINGS, checks: { ...SETTINGS.checks, now: '', problem: 'mend this line' } } } : ok(action, argv)
      const { view } = await open($, on, surface, 'checks', w)
      expect(await shown(view, 'sel:checks')).toBeUndefined()
      expect(await view.find({ type: 'Text', text: 'mend this line' })).toBeDefined()
    })

    test('SR-543: a refusal toasts iaso\'s own words and the pane stays as it was', async ($, on) => {
      const w = settingsWorld()
      const ok = w.answer
      w.answer = (action, argv) => action === 'settings' && JSON.parse(w.runs[w.runs.length - 1]!.stdin || '{}').tab
        ? { exitCode: 3, data: null, stderr: 'iaso mod settings: the model is not offered here' } : ok(action, argv)
      const { view } = await open($, on, surface, 'self-fix', w)
      await view.press({ key: 'sel:selffix|up' })
      expect(w.toasts).toContain('the model is not offered here')
      expect(await shown(view, 'sel:selffix')).toBe('wait')
    })
  })
}

for (const surface of SURFACES) {
  describe(`the settings pane's tabs on the ${surface}`, () => {
    test('SR-543: the chip opens the tab strip on models; a tab shows only its own settings', async ($, on) => {
      install(on, settingsWorld())
      await $.session.start(START)
      const band = await $.ui.mount({ plugin: 'iaso', surface, ...BAND })
      await band.press({ key: 'chip:settings' })
      const view = await $.ui.mount(pane(surface))
      for (const t of ['models', 'self-fix', 'default agent', 'evaluator mode', 'checks']) expect(await view.find({ key: `stab:${t}` })).toBeDefined()
      expect(await view.find({ key: 'open:sel:model:judge' })).toBeDefined()
      expect(await view.find({ key: 'sel:selffix|wait' })).toBeUndefined()
      expect(await view.find({ key: 'sel:model:judge|claude-code:sonnet' })).toBeUndefined() // closed until pressed
      await view.press({ key: 'stab:self-fix' })
      expect(await view.find({ key: 'sel:selffix|wait' })).toBeDefined()
      expect(await view.find({ key: 'open:sel:model:judge' })).toBeUndefined()
    })

    test('SR-544: a pick closes the model line again, its new value shown', async ($, on) => {
      const { view } = await open($, on, surface, 'models:judge')
      await view.press({ key: 'sel:model:judge|openrouter:meta/llama:free' })
      expect(await view.find({ key: 'sel:model:judge|claude-code:sonnet' })).toBeUndefined()
      expect(JSON.stringify(await view.find({ key: 'open:sel:model:judge' }))).toContain('openrouter:meta/llama:free')
    })
  })
}
