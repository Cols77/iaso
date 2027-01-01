export const meta = {
  name: 'intent-build',
  description: "Build an intent that passed its clarify gate: name the plan's acceptance tests and pass the plan gate, then write them (failing) and build each plan item, then prove it and close the intent",
  whenToUse: "Run after stage A of /iaso intent passed and the owner opted in to a workflow. args: {intent, plan: [{id, sr, summary}], worktree, session, notes, models}. notes (optional) is what every agent should know from the main session. models (optional) sets the model of a level: {haiku, sonnet, opus, fable}. It asks the owner nothing: a changed meaning comes back as a question.",
  phases: [
    { title: 'Plan', detail: 'the plan names an acceptance test per example, then the plan gate' },
    { title: 'Build', detail: 'failing acceptance tests, then each plan item, tested and reviewed' },
    { title: 'Prove', detail: 'covering tests, repin, proofs, intent done' },
  ],
}

const input = typeof args === 'string' ? JSON.parse(args) : (args || {})
// the four capability levels (owner, 2026-11-06); args.models sets the model of a level
const LEVEL = Object.assign({ haiku: 'haiku', sonnet: 'sonnet', opus: 'opus', fable: 'fable' }, input.models || {})
const intent = input.intent || ''
const plan = input.plan || []
const worktree = input.worktree || ''
const session = input.session || ''
const notes = input.notes || ''
if (!intent || !plan.length || !worktree) {
  return { built: [], failed: [], questions: [], done: false, error: 'args need intent, plan and worktree' }
}

const HEAVY = [
  'Heavy jobs go one at a time across every session, under the one-heavy-job lock (iaso-heavy.lock).',
  'iaso takes it itself for {iaso} tests run, {iaso} merge-check --run, {iaso} repin --after-tests, {iaso} align and {iaso} debug fix: run those plainly, never inside a lock of your own.',
  'Any other heavy command (a pytest run) goes through it as: {iaso} heavy -- <command>',
  'A command that waits says what it waits for: let it wait, in the background when it is long. Never create or remove the lock file yourself.',
  'Never run pytest with more than -n 2, and never the whole suite unless the item is about it.',
].join('\n')
const WORKTREE = [
  'Work ONLY in the worktree ' + worktree + ': begin every shell command with cd ' + worktree + ' &&',
  'and give edit tools absolute paths under it. Run iaso as PYTHONPATH=' + worktree + '/src {iaso} ...',
  'and tests with PYTHONPATH=' + worktree + '/src. Never edit the main checkout.',
  'End your step with the files you changed committed on this branch, even when it failed or is unfinished (git add only those files, git commit -F <file>, message with an SR: trailer; bypass no hook); leave no attempt as uncommitted changes.',
].join('\n')
const QUESTION = [
  'You ask the owner nothing. If the work would change what a confirmed requirement means,',
  'stop and return it as a question with options and what each option does.',
  'A failing test the merge check calls hidden (a judge read its test change as made just to pass) is work, never a question: restore the original check, or change the requirement first and then the test in a commit naming it. The judges decide it; the owner is not asked.',
].join('\n')
const STATE = [
  'You are one agent of the iaso workflow intent-build, building the intent: ' + intent + '.',
  'Stage A (clarifying the intent with the owner) is finished; the records are written. Session: ' + session + '.',
  notes ? 'From the main session: ' + notes : '',
].join('\n')
const SESSION = session ? ' --session ' + session : ''
const itemText = (it) => 'Plan item ' + it.id + (it.sr ? ' (requirement ' + it.sr + ')' : '') + ': ' + it.summary
const planText = plan.map(itemText).join('\n')

const STEP = {
  type: 'object',
  properties: {
    ok: { type: 'boolean' },
    finding: { type: 'string' },
    planArgs: { type: 'string' },
    candidate: { type: 'string' },
    question: {
      type: 'object',
      properties: { question: { type: 'string' }, options: { type: 'array', items: { type: 'string' } } },
      required: ['question', 'options'],
    },
  },
  required: ['ok', 'finding'],
}
const GATE = {
  type: 'object',
  properties: {
    exitCode: { type: 'number' }, finding: { type: 'string' }, revision: { type: 'string' },
  },
  required: ['exitCode', 'finding'],
}

// Plan: the tests named, then the gate (SR-589: tests and code are frozen until it passes)
phase('Plan')
const tests = await agent([
  STATE, '', WORKTREE, '', HEAVY, '', QUESTION, '',
  'The plan:', planText, '',
  'Until the plan gate passes, code and tests are frozen (the loop is at its plan stage): write no test and no code; a throwaway probe goes in a temporary folder outside the worktree.',
  'In the plan, name one acceptance test for each example of each requirement ({iaso} show <SR>): its id SR-###/EX-#, the test file and the test name it will have. The tests are written once the gate passes.',
  'Read the iaso-intent design presentation guide. Save the supplied plan and a Markdown design brief in temporary files in the worktree. Prepare the brief for a cold reader, citing current behaviour at the baseline and proposed effects when the branch lands.',
  'Use {iaso} intent status --json' + SESSION + ' to find the loop and its baseline. Run {iaso} intent review-plan --intent ' + intent + SESSION + ' with --plan-file <plan> --preview-file <markdown> and any --baseline-source flags. Settle everything its first and terms lists name, and run it again. Save the last output separately.',
  'Write no implementation. Return ok and a finding naming the planned test files, planArgs with the quoted plan, preview and evidence flags, and candidate with the review-plan output path.',
].join('\n'), { label: 'plan tests', phase: 'Plan', model: LEVEL.sonnet, schema: STEP })
if (!tests || !tests.ok) {
  return { built: [], failed: [], questions: tests && tests.question ? [tests.question] : [], done: false, stopped: 'plan tests: ' + (tests ? tests.finding : 'no result') }
}
const gate = await agent([
  STATE, '', WORKTREE, '',
  tests.candidate && tests.planArgs
    ? 'Read the iaso-intent design presentation guide. First read the brief by itself, then check the plan and evidence in the review snapshot at ' + tests.candidate + '; after your first pass, the second part of the file its review field names puts each example beside its test. Use the same review turn for both passes.'
    : 'The planning step did not return the review snapshot and its file arguments. Report a refused plan gate and identify the missing handoff. Do not run a plan gate without a reviewed revision.',
  'Write the revision from that snapshot and findings as {revision, findings: [{level, what}]}. Include any material cold-reader defects, open conflicts, unanswered questions and examples without a named acceptance test.',
  'The plan gets two reviews at most: after the second the gate passes with what is still open, for the builders. Add owner: "<their exact words>" to a finding only when the plan goes against the owner\'s own words.',
  'When the brief and plan are ready, {iaso} intent gate plan --intent ' + intent + ' --findings <file> ' + (tests.planArgs || '') + SESSION,
  'If motion would teach a difficult transition, offer {iaso} study propose --for-preview <slug> at recommended depth video using the owning session. A waiting question or previously offered study does not hold the build. Do not render media in this workflow.',
  'Then report it to the owner band: {iaso} intent progress --task "plan gate passed" (or "plan gate failed") --done 1 --total 3' + SESSION,
  'Return exitCode, finding (what the gate printed, plainly) and revision (the full reviewed revision).',
].join('\n'), { label: 'plan gate', phase: 'Plan', model: LEVEL.sonnet, schema: GATE })
if (!gate || gate.exitCode !== 0) {
  log('plan gate did not pass: stopping before Build')
  return { built: [], failed: [], questions: [], done: false, stopped: 'plan gate: ' + (gate ? gate.finding : 'no result') }
}

// Build: the acceptance tests first, now that the build stage allows them, then one pipeline per item
phase('Build')
const band = (said) => 'iaso intent progress --task "' + said + '" --done 1 --total 3' + SESSION
const accept = await agent([
  STATE, '', WORKTREE, '', HEAVY, '', QUESTION, '',
  'The plan gate passed: the loop is at build, where code and tests may change. The plan:', planText, '',
  'Write the acceptance tests the reviewed plan names, from the examples of each requirement ({iaso} show <SR>), each marked with its requirement. Run them under the lock: they must FAIL now for the right reason (the feature is missing), never for a typo. Write no implementation.',
  'First tell the owner band the build began: ' + band('building, 0 of ' + plan.length + ' items checked'),
  'If you cannot write them, tell it that instead: ' + band('build stopped at the acceptance tests'),
  'Return ok and a finding naming the test files.',
].join('\n'), { label: 'acceptance tests', phase: 'Build', model: LEVEL.sonnet, schema: STEP })
if (!accept || !accept.ok) {
  return { built: [], failed: [], questions: accept && accept.question ? [accept.question] : [], done: false, stopped: 'acceptance tests: ' + (accept ? accept.finding : 'no result') }
}
// SR-514: a failed stage never reruns on a larger model by itself, in a benchmark run too; the main session opens the model chooser
const FREE = !!input.free_only
const chooser = (finding) => ({
  question: 'The round on the smaller model failed (' + finding + '). Which larger model should the next round use? The model chooser lists the next size up among the usable providers' + (FREE ? ', free models only' : '') + '.',
  options: ['the next size up, recommended (the chooser names it)', 'stop and leave it open'],
})
const FIRST = { model: LEVEL.sonnet }

const buildPrompt = (it, earlier) => [
  STATE, '', WORKTREE, '', QUESTION, '',
  'The whole plan, for context:', planText, '',
  'Build ' + itemText(it) + '. Read its requirement ({iaso} show ' + (it.sr || '<SR>') + ') and make its acceptance tests pass with the smallest complete change; touch only what this item needs (other agents build other items at once).',
  '{iaso} intent status' + SESSION + ' lists what the plan review left open: settle what concerns this item.',
  'Do not run the tests: the next agent does, under the heavy lock.',
  earlier ? '\nThe first build failed. Its tests or review found: ' + earlier + '\nFix exactly that.' : '',
  'Return ok and a finding (what you changed, in plain words).',
].join('\n')
let checks = 0   // items build at once: counted as each check starts
const checkPrompt = (it, built) => [
  STATE, 'You test and review; you do not implement.', '', WORKTREE, '', HEAVY, '',
  itemText(it), 'The builder says: ' + built.finding, '',
  'Run the item tests under the lock, then review the diff (git diff HEAD) against the examples of the requirement ({iaso} show ' + (it.sr || '<SR>') + '). Other items are built in the same tree at the same time: judge only what this item changed. Say ok only if the tests pass and this item does what every example says and nothing else.',
  'Then report it to the owner band: ' + band('building, ' + (checks += 1) + ' of ' + plan.length + ' items checked'),
  'Return ok and a finding (what failed or what you checked).',
].join('\n')

const round = async (it, earlier, tier) => {
  const built = await agent(buildPrompt(it, earlier), { label: 'build ' + it.id, phase: 'Build', ...tier, schema: STEP })
  if (!built) return { ok: false, finding: 'the builder returned nothing' }
  if (built.question) return built
  const checked = await agent(checkPrompt(it, built), { label: 'check ' + it.id, phase: 'Build', model: LEVEL.sonnet, schema: STEP })
  return checked || { ok: false, finding: 'the checker returned nothing' }
}
const outcomes = await pipeline(plan, async (it) => {
  const first = await round(it, '', FIRST)
  if (first.ok || first.question) return first
  return { question: chooser(first.finding) }
})
const built = [], failed = [], questions = []
outcomes.forEach((o, i) => {
  const it = plan[i]
  if (!o) failed.push({ id: it.id, finding: 'the pipeline for this item failed' })
  else if (o.question) questions.push(Object.assign({ id: it.id }, o.question))
  else if (o.ok) built.push(it.id)
  else failed.push({ id: it.id, finding: o.finding })
})
if (failed.length || questions.length) {
  log('Build left ' + failed.length + ' failed items and ' + questions.length + ' questions: stopping before Prove')
  const open = [...failed, ...questions].map((f) => f.id).join(', ')
  await agent(WORKTREE + '\nRun only this, it tells the owner the build stopped: ' + band('build stopped at ' + open),
    { label: 'report the stop', phase: 'Build', model: LEVEL.sonnet })
  return { built, failed, questions, done: false }
}

// Prove
phase('Prove')
const proof = await agent([
  STATE, '', WORKTREE, '', HEAVY, '', QUESTION, '',
  'Every plan item is built:', planText, '',
  '1. Run the tests that cover these requirements under the lock.',
  '2. Repin the links the work moved, under the lock: {iaso} repin --after-tests',
  '3. Record the proof the owner stated for each requirement: {iaso} proof <SR> --evidence <file holding the output> --summary "<what it shows>" --passed (or --failed)',
  '4. Commit the work on this branch, never on main: the message through a file (git commit -F <file>) with one trailer line SR: <SR> per requirement; bypass no hook.',
  '5. Write a short delivery comparison using the opening example. After committing implementation, run {iaso} intent delivery --intent ' + intent + ' --revision ' + (gate.revision || '') + ' --file <comparison> --source <committed path>' + SESSION + '. Include the reviewed brief and delivery record in the branch, in a commit with the same requirement trailers if needed.',
  '6. Close the loop: {iaso} intent done --intent ' + intent + SESSION + '. Report the gate to the band: {iaso} intent progress --task "prove gate passed" (or failed) --done 3 --total 3' + SESSION,
  'Return exitCode (of intent done) and finding (the gate output, plainly, and which proofs are still open).',
].join('\n'), { label: 'prove', phase: 'Prove', model: LEVEL.sonnet, schema: GATE })
return { built, failed, questions, done: !!proof && proof.exitCode === 0, finding: proof ? proof.finding : 'no result' }
