import { useCallback, useEffect, useRef, useState } from 'react'

const PANELS = { Verifications: 'verifications', 'Bot permissions': 'permissions', 'Configuration history': 'history' }
const REASONS = {
  insufficient_nfts: 'NFT requirement no longer met', wallet_not_verified: 'WAX wallet is not linked and verified',
  nft_requirement_met: 'NFT requirement met', liquidity_requirement_met: 'Liquidity requirement met',
  no_open_liquidity: 'No open liquidity in the configured pool', insufficient_capital: 'Principal below the required minimum',
  out_of_range: 'Liquidity position is outside the required range', api_unavailable: 'API unavailable; current role kept',
  role_permissions: 'Role hierarchy or Manage Roles permission needs attention', discord_rejected: 'Discord rejected the role update',
  wallet_changed: 'Wallet changed during verification; another check is needed', configuration_changed: 'Settings changed during verification',
  requirement_met: 'Requirement met', requirement_not_met: 'Requirement not met',
}
const KINDS = { nft: 'NFT holder rule', lp: 'Liquidity rule', prefix: 'Command prefix', security: 'Anti-raid',
  mining: 'Mining rewards', tickets: 'Tickets', welcome: 'Welcome messages', store: 'NFT store', rolemenu: 'Role menu', rain: 'Activity rain' }
const date = value => value ? new Date(value).toLocaleString() : 'Not available yet'
const name = value => value.replaceAll('_', ' ')

function Value({ value, data, field }) {
  if (value == null) return <span className="server-control-muted">Not configured</span>
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  if (String(field).includes('role')) {
    const role = data.roles.find(row => row.id === String(value))
    if (role) return '@' + role.name
  }
  if (String(field).includes('channel')) {
    const channel = [...data.channels, ...data.categories].find(row => row.id === String(value))
    if (channel) return '#' + channel.name
  }
  return typeof value === 'object' ? <pre>{JSON.stringify(value, null, 2)}</pre> : String(value)
}

function Changes({ before, after, data }) {
  const fields = [...new Set([...Object.keys(before || {}), ...Object.keys(after || {})])]
    .filter(key => JSON.stringify(before?.[key]) !== JSON.stringify(after?.[key]))
  return <div className="server-changes" role="table" aria-label="Setting changes">
    <div className="server-change-heading" role="row"><span role="columnheader">Setting</span><span role="columnheader">Before</span><span role="columnheader">After</span></div>
    {fields.map(field => <div role="row" key={field}>
      <strong role="rowheader">{name(field)}</strong><span role="cell"><Value value={before?.[field]} field={field} data={data} /></span>
      <span role="cell"><Value value={after?.[field]} field={field} data={data} /></span>
    </div>)}
  </div>
}

export default function ServerOversight({ section, guild, data, busy, onApply, job }) {
  const [content, setContent] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [preview, setPreview] = useState(null)
  const [draftFilter, setDraftFilter] = useState('')
  const [filter, setFilter] = useState('')
  const request = useRef(null)
  const previewRequest = useRef(null)
  const restoreId = useRef(null)
  const panel = PANELS[section]
  const load = useCallback(async (cursor = '') => {
    request.current?.abort()
    const controller = new AbortController()
    request.current = controller
    setLoading(true)
    try {
      const response = await fetch('/api/server-config/monitor?guild_id=' + guild.id + '&panel=' + panel + (filter ? '&q=' + encodeURIComponent(filter) : '') + (cursor ? '&before=' + encodeURIComponent(cursor) : ''),
        { credentials: 'include', signal: controller.signal })
      const body = await response.json()
      if (!response.ok) throw new Error(body.error || 'Could not load this server panel.')
      if (!controller.signal.aborted) { setContent(body); setError('') }
    } catch (err) { if (err.name !== 'AbortError') setError(err.message) }
    finally { if (!controller.signal.aborted) setLoading(false) }
  }, [guild.id, panel, filter])
  useEffect(() => {
    load()
    if (job?.action === 'config.restore' && job.status === 'done') setPreview(null)
    return () => { request.current?.abort(); previewRequest.current?.abort() }
  }, [load, job?.id, job?.status])
  useEffect(() => {
    if (panel !== 'verifications' || !['queued', 'running'].includes(content?.run?.status)) return
    const timer = setInterval(() => load(), 10000)
    return () => clearInterval(timer)
  }, [panel, content?.run?.status, load])

  async function reviewRestore(id) {
    previewRequest.current?.abort()
    const controller = new AbortController()
    previewRequest.current = controller
    setPreview(null); setError('')
    try {
      const response = await fetch('/api/server-config/restore-preview/' + encodeURIComponent(id) + '?guild_id=' + guild.id,
        { credentials: 'include', signal: controller.signal })
      const body = await response.json()
      if (!response.ok) throw new Error(body.error || 'Could not review this restoration.')
      if (!controller.signal.aborted) { restoreId.current = crypto.randomUUID(); setPreview(body) }
    } catch (err) { if (err.name !== 'AbortError') setError(err.message) }
  }
  const canCheck = data.permissions.manage_roles && data.permissions.manage_guild
  const roleName = id => data.roles.find(row => row.id === id)?.name || id
  return <section className="server-oversight" aria-label={section}>
    <div className="server-control-buttons">
      <button className="btn-secondary" disabled={loading} onClick={() => load()}>Refresh panel</button>
      {panel === 'verifications' && <button className="btn-primary" disabled={busy || !canCheck}
        onClick={() => onApply('verification.run', {}, crypto.randomUUID())}>Check holders now</button>}
      {panel === 'permissions' && <button className="btn-primary" disabled={busy}
        onClick={() => onApply('permissions.scan', {}, crypto.randomUUID())}>Check bot permissions</button>}
    </div>
    {error && <p className="server-control-notice" role="alert">{error}</p>}
    {loading && <p role="status">Loading panel…</p>}
    {content && panel === 'verifications' && <>
      <dl className="server-run-summary">
        <div><dt>Last pass started</dt><dd>{date(content.run?.started_at)}</dd></div>
        <div><dt>Next automatic pass (estimated)</dt><dd>{date(content.run?.next_at)}</dd></div>
        <div><dt>Progress</dt><dd>{content.run ? content.run.processed + ' / ' + content.run.total + ' · ' + content.run.status : 'Waiting for the first pass'}</dd></div>
      </dl>
      <p className="server-control-muted">Automatic checks run hourly in batches. Unknown ownership preserves the current role. Roles shared by several rules stay active when any rule is met.</p>
      <form className="server-member-filter" onSubmit={event => { event.preventDefault(); if (draftFilter.trim() === filter) load(); else setFilter(draftFilter.trim()) }}>
        <label htmlFor="verification-member-filter">Find a member</label>
        <input id="verification-member-filter" value={draftFilter} onChange={event => setDraftFilter(event.target.value)} placeholder="Member name or Discord ID" maxLength={80} />
        <button className="btn-secondary" disabled={loading}>Find member</button>
      </form>
      {(content.rows || []).map(row => <article className="server-verification-row" key={row.user_id + ':' + row.role_id}>
        <div><strong>{row.member_name || 'Member ' + row.user_id}</strong><span className="server-verification-state">{row.state}</span></div>
        <p>@{roleName(row.role_id)} · {REASONS[row.reason] || row.reason}</p>
        <time dateTime={row.checked_at}>Checked {date(row.checked_at)}</time>
        {(row.policies || []).map((policy, index) => <p key={index} className="server-control-muted">
          {policy.kind === 'nft' ? policy.collection : 'Alcor pool ' + policy.pool_id}: {REASONS[policy.reason] || policy.reason}
          {policy.count != null && ' · ' + policy.count + ' / ' + policy.required + ' NFTs'}
          {policy.principal_usd != null && ' · USD ' + policy.principal_usd + ' / ' + policy.minimum_usd}
        </p>)}
      </article>)}
      {!content.rows?.length && <p>{filter ? 'No verification results match this member.' : 'No member verification results yet. Configure a holder rule and run a check.'}</p>}
      {content.more && <button className="btn-secondary" disabled={loading} onClick={() => load(content.next_cursor)}>Older verification results</button>}
      <details className="server-action-history"><summary>Recent verification changes</summary>
        {(content.events || []).map((row, index) => <p key={index}>{date(row.checked_at)} · Member {row.user_id} · @{roleName(row.role_id)} · {row.state}: {REASONS[row.reason] || row.reason}</p>)}
        {!content.events?.length && <p>No changes recorded yet.</p>}
      </details>
    </>}
    {content && panel === 'permissions' && <>
      <p>Last check: {date(content.report?.checked_at)}</p>
      {content.report && <p className="server-control-muted">{content.report.scope} Highest bot role: {content.report.bot_top_role}.</p>}
      {!content.report && <p>Run a check to inspect the roles and channels configured for this server.</p>}
      {content.report?.issues?.length === 0 && <p role="status">No permission issues detected in the configured features.</p>}
      {(content.report?.issues || []).map((issue, index) => <article className="server-permission-issue" key={index}>
        <h4>{issue.feature} · {issue.target}</h4><p>{issue.detail}</p><p><strong>How to fix:</strong> {issue.fix}</p>
      </article>)}
    </>}
    {content && panel === 'history' && <>
      <p className="server-control-muted">Changes are recorded from this update onward, including Discord and dashboard settings. Restore settings after reviewing the values. Published messages and completed operations are not replayed.</p>
      {preview && <section className="server-restore-preview" aria-label="Review restoration">
        <h3>Review restoration · {KINDS[preview.kind] || preview.kind}</h3>
        <Changes before={preview.current} after={preview.target} data={data} />
        {!preview.target && <p>This removes the saved configuration and returns this feature to its default behavior.</p>}
        <div className="server-control-buttons"><button className="btn-primary" disabled={busy} onClick={() => onApply('config.restore', { history_id: preview.history_id }, restoreId.current)}>Restore these settings</button>
          <button className="btn-secondary" disabled={busy} onClick={() => setPreview(null)}>Cancel restoration</button></div>
      </section>}
      {(content.rows || []).map(row => <article className="server-history-entry" key={row.id}>
        <h4>{KINDS[row.kind] || row.kind}</h4><p>{row.actor_name || row.actor_id} · {row.source} · {date(row.created)}</p>
        <Changes before={row.before} after={row.after} data={data} />
        {row.restorable ? <button className="btn-secondary" disabled={busy} onClick={() => reviewRestore(row.id)}>Review previous settings</button>
          : <p className="server-control-muted">This change cannot be restored automatically. Edit its current configuration instead.</p>}
      </article>)}
      {!content.rows?.length && <p>No configuration changes recorded yet.</p>}
      {content.next_cursor && <button className="btn-secondary" disabled={loading} onClick={() => load(content.next_cursor)}>Older changes</button>}
    </>}
  </section>
}
