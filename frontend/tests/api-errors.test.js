import assert from 'node:assert/strict'
import { registerHooks } from 'node:module'
import { test } from 'node:test'

const axiosStub = `
export default {
  create() {
    const responseHandlers = []
    const service = async (config) => {
      try {
        const response = await service.defaults.adapter(config)
        return await responseHandlers[0].fulfilled(response)
      } catch (error) {
        return responseHandlers[0].rejected(error)
      }
    }
    service.post = (url, data, config) => service({ ...config, method: 'post', url, data })
    service.get = (url, config) => service({ ...config, method: 'get', url })
    service.defaults = {
      adapter: async (config) => ({
        data: { success: true, data: {} }, status: 200, statusText: 'OK', headers: {}, config,
      }),
    }
    service.interceptors = {
      request: { use() {} },
      response: { use(fulfilled, rejected) { responseHandlers.push({ fulfilled, rejected }) } },
    }
    return service
  },
}
`

const hooks = registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier === 'axios') {
      return { url: 'stub:axios', shortCircuit: true }
    }
    if (specifier === '../i18n' && context.parentURL?.endsWith('/src/api/index.js')) {
      return { url: 'stub:i18n', shortCircuit: true }
    }
    return nextResolve(specifier, context)
  },
  load(url, context, nextLoad) {
    if (url === 'stub:axios') {
      return { format: 'module', source: axiosStub, shortCircuit: true }
    }
    if (url === 'stub:i18n') {
      return {
        format: 'module',
        source: "export default { global: { locale: { value: 'en' } } }",
        shortCircuit: true,
      }
    }
    const loaded = nextLoad(url, context)
    if (url.endsWith('/src/api/index.js')) {
      return {
        ...loaded,
        source: loaded.source.toString().replace(
          'import.meta.env.VITE_API_BASE_URL',
          'undefined',
        ),
      }
    }
    return loaded
  },
})

const { default: service, ApiError } = await import('../src/api/index.js')
hooks.deregister()

function respondWith(payload, status = 200) {
  service.defaults.adapter = async (config) => ({
    data: payload, status, statusText: 'test', headers: {}, config,
  })
}

function rejectWith(payload, status) {
  service.defaults.adapter = async (config) => {
    const error = new Error('Request failed')
    error.isAxiosError = true
    error.config = config
    if (payload !== undefined) {
      error.response = { data: payload, status, statusText: 'test', headers: {}, config }
    }
    throw error
  }
}

test('HTTP 200 business failure preserves the D4 envelope', async () => {
  const body = {
    success: false,
    code: 'CLOSE_TIMEOUT',
    message: 'close outcome unknown',
    error: 'legacy error',
    request_id: '123e4567-e89b-42d3-a456-426614174000',
    retryable: false,
    retry_mode: 'QUERY_ONLY',
    status: 200,
    command_id: '123e4567-e89b-42d3-a456-426614174001',
    environment_state: 'UNKNOWN',
    data: { environment_state: 'UNKNOWN' },
  }
  respondWith(body)

  await assert.rejects(service.post('/api/simulation/close-env', {}), (error) => {
    assert.ok(error instanceof ApiError)
    assert.equal(error.name, 'ApiError')
    assert.equal(error.code, 'CLOSE_TIMEOUT')
    assert.equal(error.message, 'close outcome unknown')
    assert.equal(error.request_id, body.request_id)
    assert.equal(error.command_id, body.command_id)
    assert.equal(error.environment_state, 'UNKNOWN')
    assert.equal(error.retry_mode, 'QUERY_ONLY')
    assert.equal(error.retryable, false)
    assert.equal(error.status, 200)
    assert.deepEqual(error.data, body.data)
    return true
  })
})

for (const [code, retryMode] of [
  ['CLOSE_TIMEOUT', 'QUERY_ONLY'],
  ['CLOSE_UNCONFIRMED', 'RECONCILE'],
  ['STOP_PENDING', 'QUERY_ONLY'],
  ['STOP_UNCONFIRMED', 'RECONCILE'],
]) {
  test(`HTTP 200 ${code} preserves the D4 envelope`, async () => {
    const body = {
      success: false,
      code,
      message: `${code} outcome requires reconciliation`,
      request_id: '123e4567-e89b-42d3-a456-426614174000',
      retryable: false,
      retry_mode: retryMode,
      status: 200,
      data: { environment_state: 'UNKNOWN' },
    }
    respondWith(body)

    await assert.rejects(service.post('/api/simulation/close-env', {}), (error) => {
      assert.ok(error instanceof ApiError)
      assert.equal(error.name, 'ApiError')
      assert.equal(error.code, code)
      assert.equal(error.message, body.message)
      assert.equal(error.request_id, body.request_id)
      assert.equal(error.retry_mode, retryMode)
      assert.equal(error.retryable, false)
      assert.equal(error.status, 200)
      assert.deepEqual(error.data, body.data)
      return true
    })
  })
}

test('non-2xx business payload preserves status and typed fields', async () => {
  respondWith({}, 200)
  rejectWith({
    success: false,
    code: 'INVALID_REQUEST',
    message: 'invalid max_rounds',
    request_id: '123e4567-e89b-42d3-a456-426614174000',
    retryable: false,
    retry_mode: 'FIX_REQUEST',
  }, 400)

  await assert.rejects(service.post('/api/simulation/start', {}), (error) => {
    assert.ok(error instanceof ApiError)
    assert.equal(error.code, 'INVALID_REQUEST')
    assert.equal(error.status, 400)
    assert.equal(error.message, 'invalid max_rounds')
    assert.equal(error.retry_mode, 'FIX_REQUEST')
    return true
  })
})

test('unexpected internal errors are sanitized', async () => {
  rejectWith({ error: 'D:/private/source.py secret-token' }, 500)

  await assert.rejects(service.post('/api/simulation/stop', {}), (error) => {
    assert.ok(error instanceof ApiError)
    assert.equal(error.code, 'INTERNAL_ERROR')
    assert.equal(error.message, 'Internal server error')
    assert.equal(error.status, 500)
    assert.ok(!JSON.stringify(error).includes('secret-token'))
    assert.ok(!JSON.stringify(error).includes('private'))
    return true
  })
})

test('success responses still resolve unchanged', async () => {
  const body = { success: true, request_id: '123e4567-e89b-42d3-a456-426614174000', data: { ok: true } }
  respondWith(body)
  assert.deepEqual(await service.get('/api/simulation/sim-1'), body)
})

test('API error messages expose business codes without hiding actionable details', async () => {
  const { getApiErrorMessage } = await import('../src/api/index.js')
  assert.equal(
    getApiErrorMessage({ code: 'CLOSE_TIMEOUT', message: 'query the close status' }),
    'CLOSE_TIMEOUT: query the close status',
  )
  assert.equal(getApiErrorMessage(new Error('network failed')), 'network failed')
})
