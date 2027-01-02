// What iaso's panel says to the owner (SP7 6.3: titles and plain words, never IDs, paths of
// iaso's own files, hashes or commands).

export const GLYPHS: Record<string, string> = {
  aligned: '✓',
  'awaits you': '●',
  'something changed': '△',
  'a check fails': '✗',
  'two versions': '⇄',
}

/** iaso's own colours wherever the mod draws (SR-159, SR-290; the room's `--iaso` and
 * `--brass` in ui/src/app.css hold the same values): plum for its text, the darker shade on a
 * light theme, and brass for fills and highlights. Never Claude Code's orange, lavender, cyan or green. */
export const PLUM = { dark: '#B05FB0', light: '#8E3B8E' }
export const BRASS = '#C9A227'
// SR-358, SR-359: what is broken and needs the owner (an old build, a judge that cannot settle)
export const RED = '#D9443A'
// brass on a light theme: about 4.9:1 on white, where #C9A227 is 2.4:1 (SR-290 EX-3)
export const BRASS_LIGHT = '#8A6D0B'

const isLight = (theme: unknown) => typeof theme === 'string' && theme.startsWith('light')

/** The plum for the host's theme (`theme` in /config, as `light`, `light-daltonized`, ...);
 * the dark shade when the surface does not say. */
export const iasoColor = (theme: unknown): string => (isLight(theme) ? PLUM.light : PLUM.dark)

/** The brass for the host's theme, by the same check as the plum. */
export const brassColor = (theme: unknown): string => (isLight(theme) ? BRASS_LIGHT : BRASS)

export const T = {
  name: 'iaso',
  awaiting: (n: number) => (n === 1 ? '1 awaits you' : `${n} await you`),
  nothingAwaits: 'nothing awaits you',
  stopped: (what: string) => `stopped, waits for ${what}`,
  newStudy: (title: string) => `new study: ${title}`,
  newStudies: (n: number) => (n === 1 ? 'new study' : `${n} new studies`),
  writing: (title: string, step?: string) => `writing study: ${title} · ${step || 'starting'}`,
  studyIdea: (title: string) => `study idea: ${title}`,
  moreIdeas: (n: number) => `+${n} more (Tab)`,
  studyIdeaFolded: 'study idea',
  // DEC-207: the depths the owner chooses from; video since INT-093 (SR-316)
  depths: { md: 'Markdown only', diagrams: 'with diagrams', video: 'video' } as Record<string, string>,
  notNow: 'not now',
  studySection: { ideas: 'ideas', new: 'new', writing: 'writing', outdated: 'out of date', read: 'read' } as Record<string, string>,
  studyIdeaState: 'idea',
  studyNewState: 'new',
  studyReadState: 'read',
  studyOutdatedState: (changed: string) => `out of date (${changed})`,
  openInRoom: 'Open in the room',
  // SR-360 EX-2: a study whose records changed, and the offer to rewrite it at the same depth
  outOfDate: (title: string, changed: string) => `study out of date: ${title} (${changed} changed)`,
  rewrite: 'Rewrite it',
  refreshFailed: 'iaso could not record that; the study stays as it is. Try again.',
  chooseFailed: 'iaso could not record that choice; nothing changed. Try again.',
  judged: (n: number) => `${n} judge-approved`,
  unchecked: "iaso could not check its repository for a newer version",
  setAside: (question: string, why: string) => `the judge's question was set aside: "${question}" (${why})`,
  roomFailed: 'iaso could not open the study in the browser room; nothing changed. Try again.',
  loopTitle: 'iaso: the intent loop',
  // SR-367: the known problems, one band line and a pane
  knownOpen: (n: number) => (n === 1 ? '1 known problem open' : `${n} known problems open`),
  studiesChip: (n: number) => `studies ${n}`,
  studiesWriting: 'studies · writing',
  settingsChip: 'settings',
  overviewChip: 'overview',
  loopMapChip: 'loop map',
  loopMapFailed: 'iaso could not open the loop map in the browser. Try again.',
  overviewFailed: 'iaso could not open the overview in the browser. Try again.',
  settingsMode: (m: string) => `  evaluator checks every proof: ${m === 'always' ? 'always' : 'ask me each time'}`,
  settingsAlways: 'always',
  settingsAsk: 'ask me',
  settingsFailed: 'the setting was not saved',
  settingsCurrent: (v: string) => `  now: ${v}`,
  settingsRecommended: 'recommended',
  settingsFree: 'free',
  settingsNotOffered: (p: string, why: string) => `  ${p} not offered: ${why}`,
  settingsSelfFix: { wait: 'wait: a failed fix round waits for your pick', stay: 'stay: try again on the same model', up: 'up: try again on the next larger model' } as Record<string, string>,
  settingsAgent: (a: string) => `default · ${a}`,
  settingsUnset: 'not set: the settings order',
  settingsTitle: 'iaso settings',
  settingsAgentWhy: 'The provider each coding agent\'s sessions use, over the settings order.',
  settingsSelfFixWhy: 'What a failed fix round does when nobody is there to pick:',
  settingsEvaluatorWhy: 'Whether an independent evaluator checks every proof:',
  settingsChecksWhy: 'How strictly iaso checks work on this machine, whichever agent does it:',
  settingsChecksOwn: (n: number) => (n === 1 ? '1 check or family keeps its own level' : `${n} checks or families keep their own level`),
  settingsPart: { judge: 'confirms records', reader: 'reads your messages', verdict: 'decides each turn',
    repin: 're-ties code links', diagnose: 'finds a fault\'s cause', fixer: 'fixes iaso itself',
    evaluator: 'checks proofs', workflow: 'runs workflow agents' } as Record<string, string>,
  problemsChip: (n: number) => `problems ${n}`,
  judgeChip: (n: number) => `judge ${n}`,
  buildChip: (n: number) => `build ${n}`,
  knownTitle: 'iaso: known problems',
  knownState: (state: string, fixed: string) => (state === 'open' ? 'open' : `fixed${fixed ? ` ${fixed}` : ''}`),
  knownSymptom: (s: string) => `  symptom: ${s}`,
  knownCause: (s: string) => `  cause: ${s}`,
  knownFix: (s: string) => `  fix: ${s || 'none yet'}`,
  knownHistory: (h: string) => `  history: ${h}`,
  // SR-393: the project's loops, one band count and a pane with a switch between the types
  loopsLive: (n: number, idle: number) => (n ? `loops ${n}${idle ? ` · ${idle} idle` : ''}` : `${idle} idle loop${idle === 1 ? '' : 's'}`),
  loopsTitle: 'iaso: loops',
  paneTitle: 'iaso',
  loopsType: (shown: boolean, type: string, live: number, idle: number) =>
    `${shown ? '●' : '○'} ${type} ${live}${idle ? ` +${idle} idle` : ''}`,
  loopsIdle: 'idle',
  loopsReopen: 'reopen in a new session',
  loopsOpening: 'opening a new session…',
  loopsUpdating: 'updating…',
  reopenStarted: 'iaso is opening a new session on that loop; its window can take a few seconds',
  loopsShow: 'show its window',
  reopenFailed: 'iaso could not open a new session for that loop',
  // SR-395: a message to a working loop's session, typed on its row or told to the agent
  loopSay: 'a message to the session working on this loop',
  loopSend: 'send',
  loopTell: 'tell the agent of this session what to send',
  sendFailed: 'iaso could not send that message',
  loopsIdleSince: (date: string) => `idle since ${date}`,
  loopsNone: { intent: 'no intent loop is open', debug: 'no problem is being fixed', evaluate: 'no evaluate run is going' } as Record<string, string>,
  loopGoal: (s: string) => `  goal: ${s}`,
  loopDone: (s: string[]) => `  done: ${s.join(', ') || 'nothing yet'}`,
  loopLeft: (s: string[]) => `  left: ${s.join(', ') || 'nothing'}`,
  loopWaits: (s: string) => `  waits for: ${s || 'nothing'}`,
  loopBranch: (s: string) => `  branch: ${s || 'none'}`,
  loopMessage: (state: string) => `  last message: ${state === 'delivered' ? 'delivered' : 'sent, not read yet'}`,
  lowLeft: (n: number) => (n === 1 ? '1 low finding left' : `${n} low findings left`),
  tasksLeft: (left: string[]) => `left: ${left.join(', ')}`,
  records: 'Records written or changed',
  proofs: 'Proof',
  shown: 'shown',
  notShown: 'not shown yet',
  hide: 'Hide',
  show: 'Show',
  recommended: ' (recommended)',
  degraded: "iaso's panel is off for this session; iaso keeps working in the background.",
  // SR-126: why the panel could not reach iaso, said once per session
  noPython: (looked: string[]) =>
    "iaso's panel is off: iaso is not set up on this machine: no Python for iaso was found " +
    `(looked in ${looked.join(', ')}). It tries again at your next message; if it stays off, start ` +
    'a new session or reinstall the iaso plugin.',
  helloFailed: (error: string) =>
    `iaso's panel is off: iaso could not start it (${error}); iaso keeps working in the background.`,
  helloRefused: (reason: string) =>
    `iaso's panel is off: iaso refused it (${reason}); iaso keeps working in the background.`,
}
