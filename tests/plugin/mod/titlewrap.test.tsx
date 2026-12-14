// SR-605 EX-2: a long title in the docked pane wraps and is shown whole, never cut with an ellipsis.
import { describe, expect } from 'claude-code/testing'

import { ROOT } from './fixtures'
import { BAND, install, START, SURFACES, test, world } from './harness'

const STAMP = `${ROOT}/.git/iaso-loops.stamp`
const PANE = 'iaso-pane'
const LONG = 'a very long loop goal that runs far beyond the eighty columns of the docked pane and then some more'

const row = { kind: 'intent', id: 'aaaaaaaaaaaa', goal: LONG, goal_full: LONG, progress: 'plan · 3/7', done: ['clarify'], left: ['build'],
  waits: '', live: true, state: 'working', last: '2026-10-11T11:59:00Z', idle_since: '', branch: 'intent/x', root: ROOT, session: 'other',
  message: null, reopen: false, send: true }

for (const surface of SURFACES) {
  describe(`the pane title on the ${surface}`, () => {
    test('SR-605 EX-2: a title longer than the pane wraps and is shown whole', async ($, on) => {
      const w = world()
      const base = w.answer
      w.answer = (action, argv) => action === 'loops'
        ? { exitCode: 0, data: { rows: [row], live: 1, idle: 0, stamp: STAMP,
          counts: { intent: { live: 1, idle: 0 }, debug: { live: 0, idle: 0 }, evaluate: { live: 0, idle: 0 } } } }
        : base(action, argv)
      w.files[STAMP] = 'one'
      install(on, w)
      await $.session.start(START)
      const band = await $.ui.mount({ plugin: 'iaso', surface, ...BAND })
      await band.press({ key: 'chip:loops' })
      const view = await $.ui.mount({ plugin: 'iaso', surface, component: 'Pane' as const, requestId: PANE,
        props: { title: 'iaso', bodyColumns: 80, placement: 'dock', scroll: { offset: 0, bodyRows: 40 } } } as any)
      expect(await view.find({ type: 'Text', text: /…$/ })).toBeUndefined()
      const shown = (await view.findAll({ type: 'Text' })).map(t => t.text).join(' ')
      expect(shown).toContain(LONG)
      await view.unmount()
      await band.unmount()
    })
  })
}
