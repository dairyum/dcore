import { useEffect, useState } from 'react'
import './guild-rules.css'

const lists = [['whitelisted', 'Allowed'], ['blacklisted', 'Blocked']]

export default function GuildRules({ api }) {
  const [saved, setSaved] = useState(null)
  const [draft, setDraft] = useState(null)
  const [id, setId] = useState('')
  const [target, setTarget] = useState('whitelisted')
  const [filter, setFilter] = useState('')
  const [busy, setBusy] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const dirty = JSON.stringify(saved) !== JSON.stringify(draft)

  function accept(config) {
    setSaved(config)
    setDraft(config)
    setError('')
    setNotice('')
    setId('')
    setFilter('')
  }

  async function load() {
    setBusy(true)
    try { accept(await api('guild_config')) }
    catch (e) { setError(e.message) }
    finally { setBusy(false) }
  }

  useEffect(() => { load() }, [api])

  function change(fields) {
    setDraft({ ...draft, ...fields })
    setError('')
    setNotice('')
  }

  function add(event) {
    event.preventDefault()
    const value = id.trim()
    if (!/^[1-9][0-9]{16,18}$/.test(value) || BigInt(value) >= 2n ** 63n)
      return setError('Paste a valid Discord server ID with 17 to 19 digits.')
    if (lists.some(([key]) => draft[key].includes(value)))
      return setError('This server is already listed. Remove its current rule first.')
    change({ [target]: [value, ...draft[target]] })
    setFilter('')
    setId('')
  }

  async function save(event) {
    event.preventDefault()
    if (!dirty || busy) return
    setBusy(true)
    try {
      const result = await api('guild_config', 'POST', { ...draft, minimum_members: Number(draft.minimum_members) })
      accept(result.config)
      setNotice('Saved. New joins use these rules immediately.')
    } catch (e) { setError(e.message) }
    finally { setBusy(false) }
  }

  return <section className="guild-rules panel" aria-busy={busy}>
    <header>
      <div><h2>Server access</h2><p>Allowed servers bypass the member minimum. DCORE leaves blocked servers on join or startup.</p></div>
      <button disabled={busy} onClick={() => { if (!dirty || window.confirm('Discard your edits and reload?')) load() }}>Reload</button>
    </header>
    {error && <p role="alert">{error}</p>}
    {!draft && busy && <p role="status">Loading server rules…</p>}
    {draft && <fieldset disabled={busy}>
      <form onSubmit={add} className="rule-add">
        <label>Discord server ID<input inputMode="numeric" placeholder="Paste server ID" value={id} onChange={e => setId(e.target.value)} required /></label>
        <label>Access<select value={target} onChange={e => setTarget(e.target.value)}>
          {lists.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select></label>
        <button>Add rule</button>
      </form>
      <input type="search" aria-label="Filter server IDs" placeholder="Find a server in either list" value={filter} onChange={e => setFilter(e.target.value.trim())} />
      <div className="rule-columns">{lists.map(([key, label]) => {
        const ids = draft[key].filter(item => item.includes(filter))
        return <section key={key} className={key}>
          <h3>{label} <span>{ids.length}</span></h3>
          <ul>{ids.map(item => <li key={item}><code>{item}</code>
            <button type="button" aria-label={'Remove ' + item} onClick={() => change({ [key]: draft[key].filter(i => i !== item) })}>Remove</button>
          </li>)}</ul>
          {!ids.length && <p>{filter ? 'No matching IDs' : 'No servers listed'}</p>}
        </section>
      })}</div>
      <form onSubmit={save}>
        <div className="rule-details">
          <label>Minimum members<input type="number" required min="1" max="100000000" value={draft.minimum_members}
            onChange={e => change({ minimum_members: e.target.value })} /></label>
          <label>Departure message<textarea rows="2" maxLength="2000" value={draft.bye_message}
            onChange={e => change({ bye_message: e.target.value })} /></label>
        </div>
        <footer><p role="status">{busy ? 'Working…' : dirty ? 'Unsaved changes' : notice || 'All changes saved'}</p>
          <button type="button" disabled={!dirty} onClick={() => accept(saved)}>Discard</button>
          <button className="rule-save" disabled={!dirty}>Save changes</button>
        </footer>
      </form>
    </fieldset>}
  </section>
}
