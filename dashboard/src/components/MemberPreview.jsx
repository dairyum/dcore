import { useEffect, useRef, useState } from 'react'

export default function MemberPreview({ guildId, action, payload, options = [] }) {
  const [memberId, setMemberId] = useState('')
  const [role, setRole] = useState('')
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [job, setJob] = useState(null)
  const submit = useRef(null)
  useEffect(() => () => submit.current?.abort(), [])
  useEffect(() => {
    if (!job) return
    const controller = new AbortController()
    let timer
    async function read() {
      try {
        const response = await fetch(
          '/api/server-config/actions/' + encodeURIComponent(job) + '?guild_id=' + guildId,
          { credentials: 'include', signal: controller.signal })
        const body = await response.json()
        if (controller.signal.aborted) return
        if (!response.ok) throw new Error(body.error || 'Could not check eligibility.')
        if (body.job.status === 'done') {
          setMessage(body.job.results?.map(row => row.content).join('\n') || 'Preview complete.')
          setBusy(false)
        } else if (['failed', 'needs_review'].includes(body.job.status)) {
          throw new Error(body.job.error || 'Could not check eligibility.')
        } else {
          timer = setTimeout(read, 1500)
        }
      } catch (err) {
        if (controller.signal.aborted) return
        setError(err.message)
        setBusy(false)
      }
    }
    read()
    return () => { controller.abort(); clearTimeout(timer) }
  }, [job, guildId])

  async function check() {
    if (busy || !/^[0-9]{15,22}$/.test(memberId.trim())) return
    const controller = new AbortController()
    submit.current = controller
    setError('')
    setMessage('')
    setBusy(true)
    setJob(null)
    try {
      const response = await fetch('/api/server-config/actions', {
        method: 'POST', credentials: 'include', signal: controller.signal,
        headers: { 'Content-Type': 'application/json', 'X-DCORE-Action': '1' },
        body: JSON.stringify({ guild_id: guildId, action, request_id: crypto.randomUUID(),
          payload: { ...payload, member_id: memberId.trim(), ...(role ? { option_id: role } : {}) } }),
      })
      const body = await response.json()
      if (controller.signal.aborted) return
      if (!response.ok) throw new Error(body.error || 'Could not start preview.')
      setJob(body.job.id)
    } catch (err) {
      if (controller.signal.aborted) return
      setError(err.message)
      setBusy(false)
    }
  }

  return <div className="server-action-review">
    <strong>Check a member’s eligibility</strong>
    <div className="server-fields">
      <label className="server-field">Discord member ID
        <input value={memberId} onChange={event => { setMemberId(event.target.value); setMessage(''); setError('') }}
          inputMode="numeric" maxLength={22} disabled={busy} />
      </label>
      {options.length > 0 && <label className="server-field">Role option
        <select value={role} onChange={event => { setRole(event.target.value); setMessage(''); setError('') }} disabled={busy}>
          <option value="">All saved options</option>
          {options.map(option => <option key={option.role_id} value={option.role_id}>{option.label || option.role_id}</option>)}
        </select>
      </label>}
    </div>
    <button type="button" className="btn-secondary" onClick={check} disabled={busy || !/^[0-9]{15,22}$/.test(memberId.trim())}>
      {busy ? 'Checking…' : 'Check eligibility'}
    </button>
    {error && <p role="alert">{error}</p>}
    {message && <p role="status" style={{ whiteSpace: 'pre-line' }}>{message}</p>}
  </div>
}
