import axios from 'axios'
import i18n from '../i18n'

export class ApiError extends Error {
  constructor(payload = {}, status = payload.status || 0) {
    const internal = status >= 500
    super(internal ? 'Internal server error' : (payload.message || payload.error || 'Request failed'))
    this.name = 'ApiError'
    this.code = internal ? 'INTERNAL_ERROR' : (payload.code || 'INTERNAL_ERROR')
    this.request_id = payload.request_id
    this.retryable = payload.retryable === true
    this.retry_mode = internal ? 'INCIDENT' : (payload.retry_mode || 'NONE')
    this.status = status
    this.data = payload.data
    this.command_id = payload.command_id || payload.data?.command_id
    this.environment_state = payload.environment_state || payload.data?.environment_state
  }
}

export const getApiErrorMessage = (error) =>
  error?.code ? `${error.code}: ${error.message || 'Request failed'}` : (error?.message || 'Request failed')

// 创建axios实例
const service = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL || 'http://localhost:5001',
  timeout: 300000, // 5分钟超时（本体生成可能需要较长时间）
  headers: {
    'Content-Type': 'application/json'
  }
})

// 请求拦截器
service.interceptors.request.use(
  config => {
    config.headers['Accept-Language'] = i18n.global.locale.value
    return config
  },
  error => {
    console.error('Request error:', error)
    return Promise.reject(error)
  }
)

// 响应拦截器（容错重试机制）
service.interceptors.response.use(
  response => {
    const res = response.data
    
    // 如果返回的状态码不是success，则抛出错误
    if (!res.success && res.success !== undefined) {
      console.error('API Error:', res.code || res.error || res.message || 'Unknown error')
      return Promise.reject(new ApiError(res, response.status))
    }
    
    return res
  },
  error => {
    const status = error.response?.status || 0
    console.error('Response error:', status >= 500 ? 'Internal server error' : error.message)
    const apiError = error.response?.data?.error || error.response?.data?.message
    
    // 处理超时
    if (error.code === 'ECONNABORTED' && error.message.includes('timeout')) {
      console.error('Request timeout')
    }
    
    // 处理网络错误
    if (error.message === 'Network Error') {
      console.error('Network error - please check your connection')
    }

    if (error.response?.data && typeof error.response.data === 'object') {
      const normalizedError = new ApiError(error.response.data, status)
      normalizedError.config = error.config
      if (status < 500) normalizedError.response = error.response
      return Promise.reject(normalizedError)
    }
    if (status >= 500) {
      error.message = 'Internal server error'
      delete error.response
    } else if (typeof apiError === 'string' && apiError) {
      error.message = apiError
    }

    return Promise.reject(error)
  }
)

export default service
