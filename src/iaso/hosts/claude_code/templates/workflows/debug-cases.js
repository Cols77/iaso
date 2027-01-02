export const meta = {
  name: 'debug-cases',
  description: "Fix iaso's open debug cases, one pipeline per case: collect the facts, then up to three rounds of fix and verify, then, if the case is not resolved, the model chooser asks the owner for a larger model",
  whenToUse: "Run when a 'iaso:' line lists open debug cases. args: {cases: [{id, kind, target, detail}], worktree, models}. models (optional) sets the model of a level: {haiku, sonnet, opus, fable}. Not for a case that needs an owner choice: those come back as questions.",
  phases: [
    { title: 'Facts', detail: 'the smallest model collects what each case is about' },
    { title: 'Fix', detail: 'one agent per case repins, relinks or reruns' },
    { title: 'Verify', detail: 'a second agent reruns the case check' },
  ],
}

const input = typeof args === 'string' ? JSON.parse(args) : (args || {})
// the four capability levels (owner, 2026-11-06); args.models sets the model of a level
const LEVEL = Object.assign({ haiku: 'haiku', sonnet: 'sonnet', opus: 'opus', fable: 'fable' }, input.models || {})
const cases = input.cases || []
const worktree = input.worktree || ''
if (!cases.length || !worktree) {
  return { resolved: [], open: [], questions: [], error: 'args need cases and worktree' }
}

const HEAVY = [
  'Heavy jobs go one at a time across every session, under the one-heavy-job lock (iaso-heavy.lock).',
  'iaso takes it itself for {iaso} tests run, {iaso} merge-check --run, {iaso} repin --after-tests, {iaso} align and {iaso} debug fix: run those plainly, never inside a lock of your own.',
  'Any other heavy command (a pytest run) goes through it as: {iaso} heavy -- <command>',
  'A command that waits says what it waits for: let it wait, in the background when it is long. Never create or remove the lock file yourself.',
  'Never run pytest with more than -n 2, and never the whole suite unless the case is about it.',
].join('\n')
const WORKTREE = [
  'Work ONLY in the worktree ' + worktree + ': begin every shell command with cd ' + worktree + ' &&',
  'and give edit tools absolute paths under it. Run iaso as PYTHONPATH=' + worktree + '/src {iaso} ...',
  'and tests with PYTHONPATH=' + worktree + '/src. Never edit the main checkout.',
].join('\n')
const QUESTION = [
  'You ask the owner nothing. If a fix would change what a requirement means (a link whose meaning changed),',
  'stop on that case and return it as a question with options and what each option does.',
].join('\n')
const STATE = 'You are one agent of the iaso workflow debug-cases, fixing one open debug case of iaso itself. Other agents work on other cases at the same time; touch only what your case needs.'

const RESULT = {
  type: 'object',
  properties: {
    resolved: { type: 'boolean' },
    finding: { type: 'string' },
    question: {
      type: 'object',
      properties: { question: { type: 'string' }, options: { type: 'array', items: { type: 'string' } } },
      required: ['question', 'options'],
    },
  },
  required: ['resolved', 'finding'],
}

const caseText = (c) => 'Case ' + c.id + ' (' + c.kind + ') on ' + c.target + ': ' + c.detail

const FACTS = { type: 'object', properties: { facts: { type: 'string' } }, required: ['facts'] }
const factsPrompt = (c) => [
  STATE, 'You collect facts; you change nothing and name no cause.', '', WORKTREE, '',
  caseText(c), '',
  'Read the case with {iaso} debug --json, the record it names with {iaso} show <ID>, and the code path and tests it points at.',
  'Return facts: what failed with its exact words, when, the record\'s examples it touches, and the files, lines and test ids to read.',
  'Say what you looked for and did not find. Add no guess.',
].join('\n')

const fixPrompt = (c, facts, earlier) => [
  STATE, '', WORKTREE, '', HEAVY, '', QUESTION, '',
  caseText(c), '',
  facts ? 'The facts another agent collected (check what your fix rests on): ' + facts + '\n' : '',
  'Fix it: repin after its tests pass ({iaso} repin --after-tests), relink when the code moved,',
  'rerun a test that failed (or fix the test or code it exposes), rerun a failed judge job.',
  'Write the failing test first (it must fail without your source change), then the fix.',
  'When the case is resolved run {iaso} understand debug done ' + c.id + '.',
  earlier ? '\nThe earlier round did not resolve it. Its finding: ' + earlier + '\nSay first why it failed, then fix that. Do not repeat what it tried.' : '',
  'Return resolved (true only if you ran done) and finding (what you did and what is left, plainly).',
].join('\n')

const verifyPrompt = (c, fix) => [
  STATE, 'You verify; you do not fix.', '', WORKTREE, '', HEAVY, '',
  caseText(c), '',
  'The fixing agent says: ' + fix.finding, '',
  'Verify with one command, never by hand: PYTHONPATH=' + worktree + '/src {iaso} debug verify ' + c.id + ' --worktree ' + worktree + ' --test <the fix\'s test id>.',
  'Exit 0 means resolved. Exit 1: not resolved, the finding is its output. If the judge asked an owner question, return it as the question.',
  'Return resolved and finding.',
].join('\n')

// SR-514: a failed stage never reruns on a larger model by itself, in a benchmark run too; the main session opens the model chooser
const FREE = !!input.free_only
const ROUNDS = 3        // SR-326: the next rounds on the same model start by themselves
const chooser = (finding) => ({
  question: ROUNDS + ' rounds on the smaller model failed (the last one: ' + finding + '). Which larger model should the next round use? The model chooser lists the next size up among the usable providers' + (FREE ? ', free models only' : '') + '.',
  options: ['the next size up, recommended (the chooser names it)', 'stop and leave it open'],
})
const FIRST = { model: LEVEL.sonnet }

const round = async (c, facts, earlier, tier) => {
  const fix = await agent(fixPrompt(c, facts, earlier), { label: 'fix ' + c.id, phase: 'Fix', ...tier, schema: RESULT })
  if (!fix) return { resolved: false, finding: 'the fix agent returned nothing' }
  if (fix.question) return fix
  const check = await agent(verifyPrompt(c, fix), { label: 'verify ' + c.id, phase: 'Verify', model: LEVEL.sonnet, schema: RESULT })
  return check || { resolved: false, finding: 'the verify agent returned nothing' }
}

const results = await pipeline(cases, async (c) => {
  const got = await agent(factsPrompt(c), { label: 'facts ' + c.id, phase: 'Facts', model: LEVEL.haiku, schema: FACTS })
  let last = { finding: '' }
  for (let n = 0; n < ROUNDS; n += 1) {
    last = await round(c, got ? got.facts : '', last.finding, FIRST)
    if (last.resolved || last.question) return { c, out: last }
  }
  // the case is not resolved: the owner picks the model of the next round, whatever the run
  return { c, out: { question: chooser(last.finding) } }
})

const resolved = [], open = [], questions = []
results.forEach((r, i) => {
  const c = cases[i]
  if (!r) open.push({ id: c.id, finding: 'the pipeline for this case failed' })
  else if (r.out.question) questions.push({ id: c.id, question: r.out.question.question, options: r.out.question.options })
  else if (r.out.resolved) resolved.push(c.id)
  else open.push({ id: c.id, finding: r.out.finding })
})
return { resolved, open, questions }
