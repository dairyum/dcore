import { useState, useEffect, useRef, useCallback } from 'react'
import { Link } from 'react-router-dom'
import './ServerControlCenter.css'
import ServerOversight from './ServerOversight'
import MemberPreview from './MemberPreview'
import { DiscordMessagePreview } from './DiscordPreview'

const LABELS = { both: 'DCORE inventory + verified WAX wallet', wallet: 'Verified WAX wallet', vault: 'DCORE inventory',
  role: 'Discord role', event: 'Event access role', nft: 'NFT from your inventory' }
const FINISHED = new Set(['done', 'failed', 'needs_review'])
const STATUS = { done: 'Processed', failed: 'Not applied', needs_review: 'Needs review', queued: 'Waiting for DCORE', processing: 'DCORE is applying this action' }

function optionsFor(field, data, action) {
  const r = data.resources
  if (field.type === 'role') return data.roles.map(row => ({ value: row.id, label: '@' + row.name }))
  if (field.type === 'channel') return data.channels.map(row => ({ value: row.id, label: '#' + row.name }))
  if (field.type === 'category') return data.categories.map(row => ({ value: row.id, label: row.name }))
  if (field.type === 'token') return data.tokens.map(token => ({ value: token, label: token }))
  if (field.type === 'choice') return field.choices.map(value => ({ value, label: LABELS[value] || value }))
  if (field.type === 'schedule') return r.rains.filter(row => row.active && (action !== 'rain.resume' || row.paused))
    .map(row => ({ value: row.id, label: row.token_symbol + ' · ' + row.amount_per_event + ' · ' + row.id,
      disabled: action === 'rain.edit' && Boolean(row.current_window_end) }))
  if (field.type === 'product') return r.products.filter(row => row.active).map(row => ({ value: row.id, label: row.name }))
  if (field.type === 'launch') return r.launches.filter(row => !row.cancelled).map(row => ({ value: row.id, label: row.name }))
  return null
}

function PublicationPreview({ action, values, data, guildId }) {
  const giveaway = action === 'giveaway.publish'
  const required = data.roles.find(role => role.id === values.required_role)
  const requirements = [
    required && `Role: @${required.name}`,
    values.min_days > 0 && `Server membership: at least ${values.min_days} day(s)`,
    values.holder_collection && `Verified WAX wallet: ${values.min_nfts} NFT(s) from **${values.holder_collection}**`,
  ].filter(Boolean)
  const embed = giveaway ? {
    title: '🎁 Airdrop', color: 0x5865F2,
    fields: [
      { name: 'Prize', value: `**${values.amount} ${values.token}**`, inline: true },
      { name: 'Winners', value: String(values.winners), inline: true },
      { name: 'Entries', value: '0', inline: true },
      { name: 'Participation requirements', value: requirements.join('\n') || 'Open to members with a DCORE wallet.' },
      { name: 'Time left', value: `${values.duration} minutes` },
    ],
    footer: { text: 'Click 🎁 to enter' },
  } : {
    title: `${data.guild_name || 'Community'} · Rewards`, color: 0x263C50,
    description: `### ${values.name}\n**${values.price} ${values.token}** · ${values.stock} left\n${values.rules || ''}`,
    fields: required ? [{ name: 'Required role', value: `@${required.name}` }] : [],
  }
  return <>
    <DiscordMessagePreview embed={embed}>
      <button className="btn-secondary" type="button" disabled>{giveaway ? '🎁 Enter' : 'Redeem'}</button>
    </DiscordMessagePreview>
    <MemberPreview guildId={guildId} action={giveaway ? 'preview.giveaway' : 'preview.shop'} payload={values} />
  </>
}

function ActionForm({ action, initial, data, busy, onApply, guild }) {
  const [values, setValues] = useState(() => Object.fromEntries(action.fields.map(field => [
    field.name, initial?.[field.name] ?? field.default ?? (field.type === 'boolean' ? false : ''),
  ])))
  const [review, setReview] = useState(null)
  const requestId = useRef(null)
  const allowed = action.permissions.every(permission => data.permissions[permission])
  function change(name, value) {
    setReview(null); requestId.current = null
    setValues(current => ({ ...current, [name]: value }))
  }
  function prepare(event) {
    event.preventDefault()
    const payload = {}
    for (const field of action.fields) {
      const value = values[field.name]
      if ((value === '' || value == null) && !field.required) continue
      payload[field.name] = ['number', 'integer'].includes(field.type) ? Number(value) : value
    }
    setReview(payload)
  }
  return <form className="server-action-form" aria-label={action.label} onSubmit={prepare}>
    <h3>{action.label}</h3>
    {action.description && <p className="server-control-muted">{action.description}</p>}
    {!allowed && <p role="status" className="server-control-notice">This action requires {action.permissions.map(p => p.replaceAll('_', ' ')).join(' and ')} permission.</p>}
    <fieldset disabled={busy || !allowed}>
      <div className="server-fields">{action.fields.map(field => {
        const id = 'server-field-' + field.name
        const options = optionsFor(field, data, action.id)
        return <div key={field.name} className={field.type === 'textarea' ? 'server-field wide' : 'server-field'}>
          {field.type === 'boolean' ? <label className="server-checkbox" htmlFor={id}>
            <input id={id} type="checkbox" checked={Boolean(values[field.name])} onChange={e => change(field.name, e.target.checked)} />{field.label}
          </label> : <>
            <label htmlFor={id}>{field.label}{!field.required && <span> · Optional</span>}</label>
            {options ? <select id={id} required={field.required} value={values[field.name]} onChange={e => change(field.name, e.target.value)}>
              <option value="">Choose…</option>
              {options.map(option => <option key={option.value} value={option.value} disabled={option.disabled}>{option.label}</option>)}
            </select> : field.type === 'textarea'
              ? <textarea id={id} required={field.required} rows={3} maxLength={field.max_length} value={values[field.name]} onChange={e => change(field.name, e.target.value)} />
              : <input id={id} required={field.required} type={['integer', 'number'].includes(field.type) ? 'number' : 'text'}
                  step={field.type === 'integer' ? '1' : 'any'} min={field.min} max={field.max} maxLength={field.max_length}
                  placeholder={field.placeholder} pattern={field.pattern} value={values[field.name]} onChange={e => change(field.name, e.target.value)} />}
          </>}
        </div>
      })}</div>
      {review ? <div className="server-action-review">
        <strong>Review before applying</strong>
        <dl>{action.fields.filter(field => review[field.name] !== undefined).map(field => {
          const options = optionsFor(field, data, action.id)
          const value = options?.find(option => option.value === String(review[field.name]))?.label ?? String(review[field.name])
          return <div key={field.name}><dt>{field.label}</dt><dd>{value}</dd></div>
        })}</dl>
        {!action.fields.length && <p>{action.description || action.label}</p>}
        {['giveaway.publish', 'shop.add'].includes(action.id) &&
          <PublicationPreview action={action.id} values={review} data={{ ...data, guild_name: guild.name }} guildId={guild.id} />}
        <div className="server-control-buttons">
          <button type="button" className="btn-primary" onClick={() => {
            requestId.current ||= crypto.randomUUID()
            onApply(action.id, review, requestId.current)
          }}>{busy ? 'Applying…' : ['giveaway.publish', 'shop.add'].includes(action.id) ? 'Publish' : 'Apply to server'}</button>
          <button type="button" className="btn-secondary" onClick={() => setReview(null)}>Back to editing</button>
        </div>
      </div> : <button type="submit" className="btn-primary">Review action</button>}
    </fieldset>
  </form>
}

function BotText({ text, data }) {
  const readable = String(text || '')
    .replace(/<@&(\d+)>/g, (_, id) => '@' + (data.roles.find(role => role.id === id)?.name || id))
    .replace(/<#(\d+)>/g, (_, id) => '#' + (data.channels.find(channel => channel.id === id)?.name || id))
    .replace(/\[([^\]]+)\]\((https:\/\/[^)]+)\)/g, '$1 $2')
    .replace(/\*\*([^*]+)\*\*/g, '$1').replace(/`/g, '')
  return <p>{readable.split(/(https?:\/\/[^\s<>)]+)/g).map((part, i) => /^https?:\/\//.test(part)
    ? <a key={i} href={part} target="_blank" rel="noopener noreferrer">{part}</a> : part)}</p>
}

function BotResponse({ job, data }) {
  if (!job) return null
  return <section className="server-job-response" role="status" aria-live="polite">
    <h3>{STATUS[job.status] || job.status}</h3>
    {job.error && <p>{job.error}</p>}
    {(job.results || []).map((result, index) => <div key={index} className="server-bot-response">
      {result.content && <BotText text={result.content} data={data} />}
      {result.embed && <>
        <strong>{result.embed.title}</strong><BotText text={result.embed.description} data={data} />
        {result.embed.image?.url?.startsWith('https://') && <img src={result.embed.image.url} alt="Bot preview" referrerPolicy="no-referrer" />}
        {result.embed.fields?.map((field, i) => <div key={i}><strong>{field.name}</strong><BotText text={field.value} data={data} /></div>)}
      </>}
    </div>)}
    {job.status === 'queued' && <p>DCORE will check your current Discord permissions before applying this action.</p>}
  </section>
}

function CurrentSettings({ section, data, choose }) {
  const r = data.resources
  const role = id => data.roles.find(item => item.id === String(id))?.name || 'Role unavailable'
  if (section === 'Holder roles') return <>
    <h3>Current eligibility rules</h3>
    {!r.nft_roles.length && !r.lp_roles.length && <p>No holder roles configured yet.</p>}
    {r.nft_roles.map(row => <article className="server-setting-row" key={row.id}>
      <strong>{row.collection}</strong><p>@{role(row.role_id)} · Minimum {row.min_count || 1} · {row.source || 'vault'}</p>
      <button type="button" onClick={() => choose('nft.set', { collection_name: row.collection, role: row.role_id, min_count: row.min_count || 1, template_id: row.template_id || '', source: row.source || 'vault' })}>Edit NFT rule</button>
    </article>)}
    {r.lp_roles.map(row => <article className="server-setting-row" key={row.id}>
      <strong>Alcor pool {row.pool_id}</strong><p>{row.pair}</p><p>@{role(row.role_id)} · USD {row.min_usd || 0} minimum principal</p>
      <button type="button" onClick={() => choose('lp.set', { pool_id: row.pool_id, role: row.role_id, min_usd: row.min_usd || 0, in_range_only: row.in_range_only || false })}>Edit liquidity rule</button>
    </article>)}
  </>
  if (section === 'Activity rain') return <>
    <h3>Rain calendar</h3><p className="server-control-muted">Uses the shared bot vault. Pausing lets an open round finish.</p>
    {r.rains.map(row => <article className="server-setting-row" key={row.id}>
      <strong>{row.token_symbol} · {row.amount_per_event} per round</strong><p>{!row.active ? 'Cancelled' : row.paused ? 'Paused' : 'Active'} · {row.winners_count} winners</p>
      {row.next_run && row.active && !row.paused && <p>Next round <time dateTime={row.next_run}>{new Date(row.next_run).toLocaleString()}</time></p>}
      {row.active && <div className="server-control-buttons">
        <button type="button" onClick={() => choose(row.paused ? 'rain.resume' : 'rain.pause', { schedule_id: row.id })}>{row.paused ? 'Resume' : 'Pause'}</button>
        <button type="button" disabled={Boolean(row.current_window_end)} onClick={() => choose('rain.edit', { schedule_id: row.id, amount: row.amount_per_event, winners: row.winners_count, window_minutes: row.window_minutes, interval_minutes: row.interval_minutes })}>Edit</button>
      </div>}
    </article>)}
    {!r.rains.length && <p>No schedules yet.</p>}
  </>
  if (section === 'Protection') return <>
    <h3>Anti-raid status</h3><p>{r.security.enabled ? 'Enabled' : 'Disabled'}</p>
    <p>{r.security.threshold || 8} joins / {r.security.window_seconds || 15} seconds</p>
    <button type="button" onClick={() => choose('security.save', { enabled: r.security.enabled || false, threshold: r.security.threshold || 8,
      window: r.security.window_seconds || 15, duration: r.security.lockdown_seconds || 600,
      alerts: r.security.alert_channel_id ? String(r.security.alert_channel_id) : '',
      quarantine: r.security.quarantine_role_id ? String(r.security.quarantine_role_id) : '' })}>Edit protection</button>
  </>
  if (section === 'Economy') return <>
    <h3>Mining rewards</h3><p>{r.mining.token_symbol || 'Global random rewards'}</p>
    {r.mining.token_symbol && <><p>{r.mining.min_reward}–{r.mining.max_reward} per block</p>
      <button type="button" onClick={() => choose('mining.set', { token: r.mining.token_symbol, min_reward: r.mining.min_reward, max_reward: r.mining.max_reward })}>Edit rewards</button></>}
  </>
  if (section === 'Support') return <>
    <h3>Ticket configuration</h3><p>{r.tickets.enabled ? 'Enabled' : 'Not configured'}</p>
    <p>Unanswered-ticket alert: {r.tickets.sla_minutes || 60} minutes</p>
    <button type="button" onClick={() => choose('tickets.setup', { category: r.tickets.category_id || '', support_role: r.tickets.support_role_id || '', log_channel: r.tickets.log_channel_id || '' })}>Edit ticket setup</button>
  </>
  if (section === 'NFT stores') return <>
    <h3>{r.store.name || 'Server NFT store'}</h3><p>{r.store.name ? 'Configured' : 'Not configured yet'}</p>
    <button type="button" onClick={() => choose('store.setup', { name: r.store.name || '', channel: r.store.channel || '', banner: r.store.banner || '', featured: (r.store.collections || []).join(',') })}>Edit and publish</button>
  </>
  if (section === 'Rewards shop') return <>
    <h3>Community products</h3>
    {r.products.map(row => <article className="server-setting-row" key={row.id}>
      <strong>{row.name}</strong><p>{row.price} {row.token} · Stock {row.stock} · {row.active ? 'Active' : 'Closed'}</p>
      {row.active && <div className="server-control-buttons">
        <button type="button" onClick={() => choose('shop.restock', { product_id: row.id })}>Restock</button>
        <button type="button" onClick={() => choose('shop.remove', { product_id: row.id })}>Close listing</button>
      </div>}
    </article>)}
    {!r.products.length && <p>No rewards published yet.</p>}
  </>
  if (section === 'Launches') return <>
    <h3>Project launches</h3>
    {r.launches.map(row => <article className="server-setting-row" key={row.id}>
      <strong>{row.name}</strong><p>{row.cancelled ? 'Cancelled' : new Date(row.starts).toLocaleString()}</p>
      {!row.cancelled && <button type="button" onClick={() => choose('launch.cancel', { launch_id: row.id })}>Cancel launch</button>}
    </article>)}
    {!r.launches.length && <p>No launches yet.</p>}
  </>
  if (section === 'Giveaways') return <>
    <h3>Giveaway preview</h3>
    <p>Review the Discord card and check a member before reserving any prizes.</p>
  </>
  return <>
    <h3>Server basics</h3><p>Current prefix: <code>{r.prefix.prefix || '.'}</code></p>
    <p>Welcome messages and role menus can be edited below this control center.</p>
    <Link to="/embed-builder">Open announcement composer</Link>
  </>
}

export default function ServerControlCenter({ guild }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [section, setSection] = useState('Holder roles')
  const [selection, setSelection] = useState(null)
  const [job, setJob] = useState(null)
  const [posting, setPosting] = useState(false)
  const inFlight = useRef(false)
  const request = useRef(null)
  const load = useCallback(async () => {
    request.current?.abort()
    const controller = new AbortController()
    request.current = controller
    setLoading(true)
    try {
      const response = await fetch('/api/server-config/control?guild_id=' + guild.id, { credentials: 'include', signal: controller.signal })
      const body = await response.json()
      if (!response.ok) throw new Error(body.error || 'Could not load server controls.')
      if (!controller.signal.aborted) { setData(body); setError('') }
    } catch (err) { if (err.name !== 'AbortError') setError(err.message) }
    finally { if (!controller.signal.aborted) setLoading(false) }
  }, [guild.id])
  useEffect(() => { load(); return () => request.current?.abort() }, [load])
  useEffect(() => {
    if (!job || FINISHED.has(job.status)) return
    let active = true
    const controller = new AbortController()
    const timer = setInterval(async () => {
      try {
        const response = await fetch('/api/server-config/actions/' + encodeURIComponent(job.id) + '?guild_id=' + guild.id,
          { credentials: 'include', signal: controller.signal })
        const body = await response.json()
        if (!response.ok) throw new Error(body.error || 'Could not check this action.')
        if (active) {
          setJob(body.job)
          if (FINISHED.has(body.job.status)) load()
        }
      } catch (err) { if (active && err.name !== 'AbortError') setError(err.message) }
    }, 4000)
    return () => { active = false; controller.abort(); clearInterval(timer) }
  }, [job?.id, job?.status, guild.id, load])

  const busy = posting || Boolean(job && !FINISHED.has(job.status))
  const oversight = ['Verifications', 'Bot permissions', 'Configuration history'].includes(section)
  const sectionNames = [...new Set(data?.actions.map(item => item.section) || [])]
  const sections = ['Holder roles', 'Verifications', 'Bot permissions', 'Configuration history',
    ...sectionNames.filter(label => !['Holder roles', 'Verifications', 'Bot permissions', 'Configuration history'].includes(label))]
    .filter(label => sectionNames.includes(label))
  function choose(actionId, initial) {
    const action = data.actions.find(item => item.id === actionId)
    if (!action) return
    setSection(action.section)
    setSelection({ actionId, initial, key: crypto.randomUUID() })
  }
  async function apply(action, payload, requestId) {
    if (inFlight.current || busy) return
    inFlight.current = true
    setPosting(true); setError('')
    try {
      const response = await fetch('/api/server-config/actions', { method: 'POST', credentials: 'include',
        headers: { 'Content-Type': 'application/json', 'X-DCORE-Action': '1' },
        body: JSON.stringify({ guild_id: guild.id, action, payload, request_id: requestId }) })
      const body = await response.json()
      if (!response.ok) throw new Error(body.error || 'Could not submit this action.')
      setJob(body.job)
    } catch (err) { setError(err.message) }
    finally { inFlight.current = false; setPosting(false) }
  }
  return <section className="server-control-center" aria-labelledby="server-control-title">
    <header className="server-control-head"><div><p className="server-control-muted">{guild.name}</p>
      <h2 id="server-control-title">Server control center</h2></div>
      <button type="button" className="btn-secondary" onClick={load} disabled={loading}>Refresh settings</button>
    </header>
    {error && <p className="server-control-notice" role="alert">{error}</p>}
    {!data && loading && <p role="status">Loading server controls…</p>}
    {data && <>
      <p className="server-control-muted" role="status">{data.worker_online ? 'DCORE is connected and ready to receive actions.' : 'DCORE has not checked in recently. Submitted actions wait up to 10 minutes.'}</p>
      <div className="server-control-workspace">
        <nav aria-label="Server control sections" className="server-control-nav">
          {sections.map(label => <button type="button" key={label}
            aria-current={section === label ? 'page' : undefined}
            onClick={() => { setSection(label); setSelection(null) }}>{label}</button>)}
        </nav>
        <div className={'server-control-main' + (oversight ? ' server-control-wide' : '')}>
          <h3>{section}</h3>
          {oversight ? <ServerOversight key={section} section={section} guild={guild} data={data} busy={busy} onApply={apply} job={job} /> : <>
          <div className="server-action-choices">{data.actions.filter(item => item.section === section).map(item => <button type="button" key={item.id}
            className={selection?.actionId === item.id ? 'selected' : ''} onClick={() => choose(item.id)}>{item.label}</button>)}</div>
          {selection && <ActionForm key={selection.key} action={data.actions.find(item => item.id === selection.actionId)}
            initial={selection.initial} data={data} busy={busy} onApply={apply} guild={guild} />}
          </>}
          <BotResponse job={job} data={data} />
        </div>
        {!oversight && <aside className="server-control-current"><CurrentSettings section={section} data={data} choose={choose} /></aside>}
      </div>
      <details className="server-action-history"><summary>Recent server actions</summary>
        {data.jobs.length ? <ul>{data.jobs.map(row => <li key={row.id}>
          <button type="button" disabled={busy} onClick={() => setJob(row)}>
            {data.actions.find(action => action.id === row.action)?.label || row.action} · {STATUS[row.status] || row.status}
          </button><time dateTime={row.created}>{new Date(row.created).toLocaleString()}</time>
        </li>)}</ul> : <p>No actions from this dashboard yet.</p>}
      </details>
    </>}
  </section>
}
