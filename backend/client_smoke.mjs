// In-memory build of the frontend TypeScript HTTP client. No browser or frontend writes.
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { setTimeout as sleep } from 'node:timers/promises'

process.on('uncaughtException', error => {
  console.error(error.name, error.message.slice(0, 300), error.stack?.replace(/data:text\/javascript;base64,[a-zA-Z0-9+/=]+/g, 'client').slice(-600))
  process.exit(1)
})
const require = createRequire(new URL('../frontend/package.json', import.meta.url))
const { rolldown } = await import(pathToFileURL(require.resolve('rolldown')).href)
const root = fileURLToPath(new URL('../frontend/src/', import.meta.url))
const base = process.env.SMOKE_URL
const mode = process.env.SMOKE_MODE || 'mock'
assert.match(base, /^http:\/\/127\.0\.0\.1:\d+\/api\/v1$/)
const originalFetch = globalThis.fetch
globalThis.fetch = (url, init) => {
  assert.ok(url.startsWith(base + '/'))
  return originalFetch(url, { ...init, redirect: 'error' })
}
const bundle = await rolldown({
  input: 'pilot-client',
  resolve: { alias: { '@': root } },
  transform: {
    define: {
      'import.meta.env.PROD': 'true',
      'import.meta.env.VITE_USE_MOCK': 'false',
      'import.meta.env.VITE_API_BASE_URL': JSON.stringify(base),
      'import.meta.env.VITE_WS_URL': 'undefined',
      'process.env.NODE_ENV': '"production"',
    },
  },
  plugins: [
    {
      name: 'pilot-client',
      resolveId: id => (id === 'pilot-client' ? '\0pilot-client' : null),
      load: id =>
        id === '\0pilot-client'
          ? "export {api} from '@/api/endpoints'; export {useAuthStore} from '@/stores/authStore'"
          : null,
    },
  ],
})
const { output } = await bundle.generate({ format: 'es' })
await bundle.close()
const code = Buffer.from(output[0].code).toString('base64')
const { api, useAuthStore } = await import('data:text/javascript;base64,' + code)

await assert.rejects(api.getHealth(), e => e.status === 401 && !!e.requestId)
useAuthStore.getState().setOperatorToken(process.env.SMOKE_TOKEN)
assert.equal((await api.getHealth()).provider, mode)

if (mode === 'mock') {
  const account = (await api.getAccounts()).items[0]
  const schemas = await api.getPluginSchemas()
  assert.ok(schemas.total >= 4)
  const settings = await api.getSettings()
  await api.updateSettings({ ...settings, reserve_cu: 50 })
  assert.equal((await api.getTelegram()).configured, false)

  const body = { account_id: account.id }
  const preflight = await api.preflightScheduler(body)
  assert.equal(preflight.allowed, true)
  assert.equal(preflight.candidates.length, 3)

  const key = crypto.randomUUID()
  const task = await api.createTask(body, key)
  assert.equal((await api.createTask(body, key)).id, task.id)
  await assert.rejects(api.createTask(body), e => e.status === 409)

  let session
  for (let i = 0; i < 50 && !session; i++) {
    await sleep(100)
    session = (await api.getDashboard()).session
  }
  assert.ok(session)
  const attempts = await api.getTaskAttempts(task.id)
  assert.ok(attempts.total >= 1)
  assert.equal(attempts.items[0].allocated_gpu, 'G4')

  assert.equal((await api.claimSession(session.id)).status, 'active')
  assert.equal((await api.extendSession(session.id, { minutes: 10 })).status, 'active')
  assert.equal((await api.getSessionMetrics(session.id)).source, 'mock')

  const template = await api.createTemplate({ name: 'smoke', kind: 'comfyui', parameters: {} })
  const copy = await api.copyTemplate(template.id)
  assert.equal((await api.setDefaultTemplate(copy.id)).is_default, true)
  assert.equal((await api.exportTemplate(template.id)).kind, 'comfyui')
  assert.ok((await api.getTemplatePlan(template.id)).simulation_only)

  const run = await api.createDeployment({ template_id: template.id, session_id: session.id })
  assert.equal((await api.cancelDeployment(run.id)).status, 'cancelled')
  assert.equal((await api.stopSession(session.id)).status, 'released')
  assert.equal((await api.getAnalytics({ group_by: 'weekday_hour', limit: 168 })).items.length, 168)
  assert.equal((await api.getHistory({})).total, 1)
  await api.deleteTemplate(copy.id)
  await api.deleteTemplate(template.id)
  console.log('Frontend HTTP client mock round trip passed')
} else if (mode === 'colab') {
  const accounts = await api.getAccounts()
  assert.equal(accounts.total, 1)
  const account = accounts.items[0]
  assert.equal(account.rate.source, 'provider_reported')
  assert.equal((await api.getDashboard()).session, null)
  assert.equal((await api.getGpus(account.id)).total, 5)

  const sessions = await api.getSessions()
  assert.equal(sessions.total, 1)
  assert.equal(sessions.items[0].ownership, 'external')
  assert.equal((await api.getSessionMetrics(sessions.items[0].id)).source, 'unavailable')

  const preflight = await api.preflightScheduler({ account_id: account.id })
  assert.equal(preflight.allowed, false)
  assert.ok(preflight.blockers.includes('unsupported'))
  await assert.rejects(api.createTask({ account_id: account.id }), e => e.status === 501)
  await assert.rejects(api.stopSession(sessions.items[0].id), e => e.status === 501)

  const schemas = await api.getPluginSchemas()
  assert.ok(schemas.items.every(s => s.can_save && !s.deployable))
  const template = await api.createTemplate({ name: 'colab-draft', kind: 'comfyui', parameters: {} })
  assert.equal((await api.getTemplates()).total, 1)
  await assert.rejects(api.getTemplatePlan(template.id), e => e.status === 501)
  await api.deleteTemplate(template.id)

  assert.equal((await api.getTasks()).total, 0)
  assert.equal((await api.getDeployments()).total, 0)
  assert.equal(await api.getLastDeployment(), null)
  assert.equal((await api.getHistory({})).total, 0)
  assert.equal((await api.getAnalytics({ group_by: 'weekday_hour', limit: 168 })).items.length, 168)

  const settings = await api.getSettings()
  await api.updateSettings({ ...settings, reserve_cu: 60 })
  assert.equal((await api.getSettings()).reserve_cu, 60)
  console.log('Frontend HTTP client colab round trip passed')
}
