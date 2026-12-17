import { useState, useEffect, useCallback, useRef } from 'react'

export function useApi(url, opts = {}) {
  const { interval = null, initial = null } = opts
  const [data, setData] = useState(initial)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const hasFetched = useRef(false)
  const request = useRef(null)

  const fetch_ = useCallback(async () => {
    if (!url) return
    request.current?.abort()
    const controller = new AbortController()
    request.current = controller
    if (!hasFetched.current) setLoading(true)
    try {
      const res = await fetch(url, { credentials: url.startsWith('/api') ? 'include' : 'same-origin', signal: controller.signal })
      if (!res.ok) throw new Error(`${res.status}`)
      const json = await res.json()
      if (controller.signal.aborted) return
      setData(json)
      setError(null)
      hasFetched.current = true
    } catch (e) {
      if (!controller.signal.aborted) setError(e.message)
    } finally {
      if (!controller.signal.aborted) setLoading(false)
    }
  }, [url])

  useEffect(() => {
    hasFetched.current = false
    if (!url) { setLoading(false); return }
    fetch_()
    const id = interval ? setInterval(fetch_, interval) : null
    return () => {
      clearInterval(id)
      request.current?.abort()
    }
  }, [fetch_, interval, url])

  return { data, loading, error, refetch: fetch_ }
}

export function useApiStats() {
  return useApi('/api/stats', { interval: 60000 })
}

export function useApiMining() {
  return useApi('/api/mining', { interval: 120000 })
}

export function useApiLeaderboards(tab, page) {
  return useApi(`/api/leaderboards?tab=${tab}&page=${page}`)
}

export function useApiPrices() {
  return useApi('/api/prices')
}

export function useApiCommands() {
  return useApi('/api/commands')
}

export function useApiStatus() {
  return useApi('/api/status', { interval: 60000 })
}
