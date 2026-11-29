import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import test from 'node:test'

const dryrun = fileURLToPath(new URL('../plugins/dark-factory/workflows/dryrun.mjs', import.meta.url))
function run(script, args, answers = {}) {
  const processResult = spawnSync(process.execPath, [dryrun, script, JSON.stringify(args), JSON.stringify(answers)], {
    encoding: 'utf8', env: { ...process.env, DRYRUN_TRACE: '1' },
  })
  assert.equal(processResult.status, 0, processResult.stdout + processResult.stderr)
  const trace = processResult.stdout.split('\n').find(line => line.startsWith('TRACE: '))
  assert.ok(trace, 'dryrun records the dispatched prompts and complete workflow result')
  return JSON.parse(trace.slice(7))
}
const task = { request: 'delivery', stamp: 's1', bdId: 'proj-x', root: '/home/dev/app', appDir: '/home/dev/app/tree',
  changeDir: 'openspec/changes/delivery', phase: 2 }
const pipeline = { ...task, path: 'full', buildMode: 'pipeline', allowMigrations: true }
const coverage = [{ scenario: 'Retry', evidence: 'test_retry checks the user-visible result' }]
const critical = ['retry', 'restore'].map(name => ({ file: name, severity: 'critical', summary: name }))
const verified = { reviewedRevision: 'b'.repeat(40), checks: [{ id: 1, resolved: true, evidence: 'retry:5 guards the duplicate' },
  { id: 2, resolved: false, evidence: 'restore:8 still overwrites the state' }] }

test('missing critic retries once before Bridge; no response never approves', () => {
  const { calls, result } = run('feature-auto.js', pipeline, { critic: null, 'critic:retry': null })
  assert.match(result.error, /critic did not return/)
  assert.deepEqual(calls.filter(c => c.label.startsWith('critic')).map(c => c.label), ['critic', 'critic:retry'])
  assert.ok(!calls.some(c => c.label === 'bridge'))
})

test('skipped small-plan critic is distinct from an approved review', () => {
  const plan = { title: 'one', assumptions: [], migrationNeeded: false, requirementMap: [],
    tasks: [{ key: 'a', title: 'a', files: ['a'], acceptance: 'retry', testPlan: 'unit', blockedBy: [] }] }
  const { result } = run('feature-auto.js', pipeline, { plan })
  assert.equal(result.criticStatus, 'skipped')
  assert.equal(result.criticApproved, false)
})

for (const [name, script, args] of [
  ['direct', 'feature-lite.js', task], ['routed', 'feature-auto.js', { ...pipeline, path: 'lite' }],
]) test(name + ' lite uses the complete source for both builder and reviewer', () => {
  const { calls, result } = run(script, args)
  assert.equal(result.error, null)
  for (const label of ['lite-build', 'lite-review']) {
    const prompt = calls.find(c => c.label === label).prompt
    for (const word of ['openspec/changes/delivery', 'proposal.md', 'design.md', 'tasks.md', 'phase 2']) assert.ok(prompt.includes(word), word)
  }
})

for (const [script, args, label, verify] of [
  ['feature-lite.js', task, 'lite-review', 'lite-verify'],
  ['feature-auto.js', task, 'review', 'verify'],
  ['feature-core.js', { ...task, parentId: 'proj-x', reviewOnly: true }, 'review:invariants', 'verify'],
]) {
  test(script + ' verifies each critical finding independently', () => {
    const { result, calls } = run(script, args, { [label]: { findings: critical, coverage, reviewedRevision: 'a'.repeat(40) }, [verify]: verified })
    assert.match(result.error, /1 critical review blocker/)
    assert.deepEqual((result.blockers || result.blockersRemaining).map(f => f.summary), ['restore'])
    assert.match(calls.find(c => c.label === verify).agentType, /reviewer$/)
  })
  test(script + ' missing, duplicate or empty verification evidence leaves findings open', () => {
    const checks = [{ id: 1, resolved: true, evidence: 'retry:5' }, { id: 1, resolved: true, evidence: 'retry:6' },
      { id: 2, resolved: true, evidence: ' ' }]
    const { result } = run(script, args, { [label]: { findings: critical, coverage, reviewedRevision: 'a'.repeat(40) }, [verify]: { checks, reviewedRevision: 'b'.repeat(40) } })
    assert.match(result.error, /2 critical review blocker/)
  })
}

test('full fan-out reports which expected lens did not return', () => {
  const { result } = run('feature-core.js', { ...task, parentId: 'proj-x', reviewOnly: true }, { 'review:invariants': null })
  assert.match(result.error, /review did not run: invariants/)
})

test('failed wave integration does not report that wave as implemented', () => {
  const { result } = run('feature-core.js', { ...pipeline, parentId: 'proj-x' }, { 'integrate#1': { ok: false } })
  assert.match(result.error, /integration of round 1 not green/)
  assert.deepEqual(result.implemented.map(row => row.bdId), ['proj-x.1'])
})

test('integration that changes the reviewed tree marks its scenario evidence stale', () => {
  const { result, calls } = run('feature-auto.js', { ...pipeline, stopBeforePR: false }, {
    integrate: { ok: true, prBody: '## Done\n\n## Decisions\n\n## Open questions', reviewInputsUnchanged: false },
  })
  assert.match(result.error, /integration changed the reviewed tree/)
  assert.ok(!calls.some(c => c.label === 'pr'))
})

test('a successful critical check requires evidence for every scenario in the handoff', () => {
  const { result } = run('feature-auto.js', task, { review: { findings: [], coverage, reviewedRevision: 'a'.repeat(40) } })
  assert.match(result.prBody, /Retry: test_retry/)
})

test('missing scenario evidence is a failed review', () => {
  const { result } = run('feature-lite.js', task, { 'lite-review': { findings: [], coverage: [{ scenario: 'Retry', evidence: ' ' }] } })
  assert.match(result.error, /scenario evidence/)
})

test('routed chunk builds exactly its requested subset within the original phase', () => {
  const tasks = Array.from({length: 11}, (_, n) => ({ key: String(n), title: 'slice', files: ['f'+n], testPlan: 'test', acceptance: 'done', blockedBy: [] }))
  const { calls, result } = run('feature-auto.js', pipeline, {
    plan: { title: 'split', assumptions: [], migrationNeeded: false, requirementMap: [], tasks },
    split: { chunks: ['one', 'two'].map(key => ({ key, title: key, request: key, files: [key], dependsOn: [] })) },
  })
  assert.equal(result.error, null)
  const builds = calls.filter(c => c.label === 'lite-build')
  assert.equal(builds.length, 2)
  for (const { prompt } of builds) assert.match(prompt, /proposal.md.*phase 2.*only the requested chunk/)
})

for (const [script, label] of [['feature-lite.js', 'lite-review'], ['feature-auto.js', 'review']]) {
  test(script + ' with missing review never opens a PR', () => {
    const { result, calls } = run(script, { ...task, stopBeforePR: false }, { [label]: null })
    assert.match(result.error, /review did not run/)
    assert.ok(!calls.some(c => c.label === 'pr' || c.label === 'lite-pr'))
  })
}

test('handoff ties scenario evidence to the commit the reviewer examined', () => {
  const { result } = run('feature-lite.js', task)
  assert.match(result.reviewedRevision, /^[0-9a-f]{40}$/)
  assert.ok(result.prBody.includes(result.reviewedRevision))
})

test('missing verifier revision keeps critical findings open even when it claims a fix', () => {
  const answer = { ...verified, reviewedRevision: '' }
  const { result } = run('feature-lite.js', task, {
    'lite-review': { findings: critical, coverage, reviewedRevision: 'a'.repeat(40) },
    'lite-verify': answer,
  })
  assert.match(result.error, /2 critical review blocker/)
})
test('review without a valid commit cannot publish', () => {
  const { result, calls } = run('feature-auto.js', { ...task, stopBeforePR: false }, {
    review: { findings: [], coverage, reviewedRevision: 'HEAD' },
  })
  assert.match(result.error, /scenario evidence/)
  assert.ok(!calls.some(c => c.label === 'pr'))
})
