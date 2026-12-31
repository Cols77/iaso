// The band above the prompt (SP7 5.2 as re-aligned: iaso's status with the count of questions
// waiting, SP8's progress; SR-085 EX-2, DEC-034). The chips, Hide and the build and judge faults
// are SR-409 and SR-413, in categories.test.tsx. Each case runs on the terminal and the desktop.
import { describe, expect } from 'claude-code/testing'

import { PRESENT, ROOT, SESSION } from './fixtures'
import { BAND, install, START, SURFACES, test, world } from './harness'

const STATUS = `${ROOT}/.iaso/session/status.json`
const NOTICE = 'HeyGen has no more credits: Perplexity Decider V1.3 is judging'

for (const surface of SURFACES) {
  describe(`band on the ${surface}`, () => {
    test('with nothing awaiting, one line: the state, the intent summary and Hide', async ($, on) => {
      const w = world()
      w.files[STATUS] = JSON.stringify({ state: 'aligned', intent_summary: 'invoices · late fees' })
      install(on, w)
      await $.session.start(START)
      const ui = await $.ui.mount({ plugin: 'iaso', surface, ...BAND })
      expect((await ui.find({ type: 'Text', text: /^iaso / }))?.text).toBe('iaso ✓ aligned')
      expect(await ui.find({ type: 'Text', text: 'invoices · late fees' })).toBeDefined()
      expect(await ui.find({ key: 'hide' })).toBeDefined()
      expect(await ui.find({ key: 'chip:settings' })).toBeDefined() // SR-543: the way into the settings pane
      expect(await ui.find({ key: 'chip:overview' })).toBeDefined() // SR-665: the overview page, always one press away
      expect(await ui.find({ key: 'chip:loopmap' })).toBeDefined() // SR-715: the loop map, one press away
      expect(await ui.findAll({ type: 'Button' })).toHaveLength(4)
      await ui.unmount()
    })

    test('SR-460 EX-2: the judge labels the status row; out of credits adds one line', async ($, on) => {
      const w = world()
      w.files[STATUS] = JSON.stringify({ state: 'aligned' })
      w.files[`${ROOT}/.iaso/session/${SESSION}/present.json`] = JSON.stringify({ ...PRESENT,
        judge_model: 'Perplexity Decider V1.3', judge_notice: NOTICE })
      install(on, w)
      await $.session.start(START)
      await $.turn.complete({ answer: 'Done.', durationMs: 1000, isAborted: false, turnId: 't-1', reason: 'answer' })
      const ui = await $.ui.mount({ plugin: 'iaso', surface, ...BAND })
      expect((await ui.find({ type: 'Text', text: /^iaso / }))?.text)
        .toBe('iaso ✓ aligned')
      expect(await ui.find({ type: 'Text', text: 'Perplexity Decider V1.3' })).toBeDefined()
      expect(await ui.find({ type: 'Text', text: NOTICE })).toBeDefined()
      await ui.press({ key: 'hide' })
      expect(await ui.find({ type: 'Text', text: /Perplexity Decider|HeyGen has no more credits/ })).toBeUndefined()
      await ui.unmount()
    })

    test('SR-460 EX-1: with credits the judge is only a label: no notice line', async ($, on) => {
      const w = world()
      w.files[STATUS] = JSON.stringify({ state: 'aligned' })
      w.files[`${ROOT}/.iaso/session/${SESSION}/present.json`] = JSON.stringify({ ...PRESENT,
        judge_model: 'HeyGen Decision Turbo', judge_notice: '' })
      install(on, w)
      await $.session.start(START)
      await $.turn.complete({ answer: 'Done.', durationMs: 1000, isAborted: false, turnId: 't-1', reason: 'answer' })
      const ui = await $.ui.mount({ plugin: 'iaso', surface, ...BAND })
      expect(await ui.find({ type: 'Text', text: 'HeyGen Decision Turbo' })).toBeDefined()
      expect(await ui.find({ type: 'Text', text: /credits|Perplexity/ })).toBeUndefined()
      await ui.unmount()
    })

    test("SP8's progress joins the status line while a long step runs", async ($, on) => {
      const w = world()
      w.files[`${ROOT}/.iaso/session/${SESSION}/progress`] = JSON.stringify({ state: 'running', step: 'judging the backlog', done: 10, total: 160 })
      install(on, w)
      await $.session.start(START)
      const ui = await $.ui.mount({ plugin: 'iaso', surface, ...BAND })
      expect(await ui.find({ type: 'Text', text: 'iaso ● 2 await you · judging the backlog · 10/160' })).toBeDefined()
      expect(w.statuses).toEqual([]) // the band alone shows the status: nothing pinned under the prompt
      await ui.unmount()
    })

    test('SR-358 EX-6: the running version ends the line, aligned or unchecked', async ($, on) => {
      const w = world()
      w.files[STATUS] = JSON.stringify({ state: 'aligned' })
      w.files[`${ROOT}/.iaso/session/${SESSION}/build.json`] = JSON.stringify({ lines: [], unchecked: true, version: '0.1.1717' })
      install(on, w)
      await $.session.start(START)
      const ui = await $.ui.mount({ plugin: 'iaso', surface, ...BAND })
      expect(await ui.find({ type: 'Text', text: 'iaso ✓ aligned · 0.1.1717' })).toBeDefined()
      await ui.unmount()
    })

    test('SR-665 EX-6: the overview button opens the page, starting the workspace', async ($, on) => {
      const w = world({ answer: (action, argv) => action === 'hello'
        ? { exitCode: 0, data: { active: true, since: '2026-10-11T12:00:00Z', session: SESSION } }
        : { exitCode: argv.includes('--overview') ? 0 : 2, data: { origin: 'http://127.0.0.1:1', page: 'overview' } } })
      install(on, w)
      await $.session.start(START)
      const ui = await $.ui.mount({ plugin: 'iaso', surface, ...BAND })
      expect(await ui.find({ type: 'Text', text: 'overview' })).toBeDefined()
      expect(w.runs.filter(r => r.argv.includes('--overview'))).toHaveLength(0) // never without the press
      await ui.press({ key: 'chip:overview' })
      const [ran, ...more] = w.runs.filter(r => r.argv.includes('--overview'))
      expect(more).toHaveLength(0)
      expect(ran!.argv[4]).toBe('room')
      const key = JSON.parse(ran!.stdin).key
      expect(key).toMatch(/^[0-9a-f]{64}$/)
      expect(ran!.argv.join(' ')).not.toContain(key)
      expect(w.toasts).toEqual([])
      await ui.unmount()
    })

    test('SR-665: a press that opens nothing says so', async ($, on) => {
      const w = world({ answer: action => action === 'hello'
        ? { exitCode: 0, data: { active: true, since: '2026-10-11T12:00:00Z', session: SESSION } } : { exitCode: 1, data: null } })
      install(on, w)
      await $.session.start(START)
      const ui = await $.ui.mount({ plugin: 'iaso', surface, ...BAND })
      await ui.press({ key: 'chip:overview' })
      expect(w.toasts).toEqual(['iaso could not open the overview in the browser. Try again.'])
      await ui.unmount()
    })

    test('SR-715: the loop map button opens the page with the key on stdin, and says so when it cannot', async ($, on) => {
      let opens = true
      const w = world({ answer: action => action === 'hello'
        ? { exitCode: 0, data: { active: true, since: '2026-10-11T12:00:00Z', session: SESSION } }
        : { exitCode: opens ? 0 : 1, data: opens ? { origin: 'http://127.0.0.1:1', page: 'loop' } : null } })
      install(on, w)
      await $.session.start(START)
      const ui = await $.ui.mount({ plugin: 'iaso', surface, ...BAND })
      expect(w.runs.filter(r => r.argv.includes('--loop-map'))).toHaveLength(0) // never without the press
      await ui.press({ key: 'chip:loopmap' })
      const [ran, ...more] = w.runs.filter(r => r.argv.includes('--loop-map'))
      expect(more).toHaveLength(0)
      const key = JSON.parse(ran!.stdin).key
      expect(key).toMatch(/^[0-9a-f]{64}$/)
      expect(ran!.argv.join(' ')).not.toContain(key)
      expect(w.toasts).toEqual([])
      opens = false
      await ui.press({ key: 'chip:loopmap' })
      expect(w.toasts).toEqual(['iaso could not open the loop map in the browser. Try again.'])
      await ui.unmount()
    })

    test('idle in a repository iaso has not adopted: no process, no band', async ($, on) => {
      const w = world({ files: {} })
      install(on, w)
      await $.session.start(START)
      expect(w.runs).toHaveLength(0)
      const ui = await $.ui.mount({ plugin: 'iaso', surface, ...BAND })
      expect(await ui.find({ type: 'Text', text: /iaso/ })).toBeUndefined()
      await ui.unmount()
    })
  })
}
