import { useState, useEffect, useCallback, useRef } from 'react'
import { useAuth } from '../hooks/AuthContext'
import ServerControlCenter from '../components/ServerControlCenter'
import { RoleMenuPreview } from '../components/DiscordPreview'
import MemberPreview from '../components/MemberPreview'

const DEFAULT_MESSAGE = "Welcome to **{server}**, {mention}! You're member #{membercount}."

function fillPreview(message, guildName) {
  return (message || DEFAULT_MESSAGE)
    .replace(/\{server\}/g, guildName || 'Your Server')
    .replace(/\{mention\}/g, '@NewMember')
    .replace(/\{user\}/g, 'NewMember')
    .replace(/\{membercount\}/g, '128')
}

export default function ServerSettings() {
  const { authenticated, loading: authLoading, login } = useAuth()

  const [guilds, setGuilds] = useState([])
  const [guildsLoading, setGuildsLoading] = useState(true)
  const [selectedGuild, setSelectedGuild] = useState(null)
  const activeGuild = useRef(null)

  const [channels, setChannels] = useState([])
  const [config, setConfig] = useState(null)
  const [configLoading, setConfigLoading] = useState(false)

  const [saving, setSaving] = useState(false)
  const [result, setResult] = useState(null)

  // ---- Role menus ----
  const [roleMenus, setRoleMenus] = useState([])
  const [rmChannels, setRmChannels] = useState([])
  const [rmRoles, setRmRoles] = useState([])
  const [rmLoading, setRmLoading] = useState(false)
  const [rmResult, setRmResult] = useState(null)
  const [rmBusy, setRmBusy] = useState(false)
  const [newMenu, setNewMenu] = useState({ title: '', style: 'buttons', description: '' })
  const [roleDraft, setRoleDraft] = useState({}) // menuId -> {roleId, label, emoji}
  const [postDraft, setPostDraft] = useState({}) // menuId -> channelId
  const [menuDraft, setMenuDraft] = useState({})

  const saveMenuDraft = (menuId) => {
    rmCall(`/api/server-config/rolemenus/${menuId}`, {
      method: 'PUT', body: JSON.stringify({ guild_id: selectedGuild.id, ...menuDraft[menuId] }),
    }).then(data => {
      if (data.ok) {
        setRoleMenus(menus => menus.map(menu => menu.id === menuId ? data.menu : menu))
        setMenuDraft(drafts => { const next = { ...drafts }; delete next[menuId]; return next })
      }
    })
  }

  useEffect(() => {
    if (!authenticated) { setGuildsLoading(false); return }
    fetch('/api/server-config/guilds', { credentials: 'include' })
      .then(r => r.ok ? r.json() : { guilds: [] })
      .then(d => setGuilds(d.guilds || []))
      .catch(() => setGuilds([]))
      .finally(() => setGuildsLoading(false))
  }, [authenticated])

  const loadConfig = useCallback((guild) => {
    activeGuild.current = guild.id
    setSelectedGuild(guild)
    setConfig(null)
    setResult(null)
    setSaving(false)
    setRmBusy(false)
    setNewMenu({ title: '', style: 'buttons', description: '' })
    setRoleDraft({})
    setPostDraft({})
    setMenuDraft({})
    setConfigLoading(true)
    fetch(`/api/server-config/welcome?guild_id=${guild.id}`, { credentials: 'include' })
      .then(r => r.ok ? r.json() : null)
      .then(d => {
        if (!d || activeGuild.current !== guild.id) return
        setConfig(d.config)
        setChannels(d.channels || [])
      })
      .catch(() => { if (activeGuild.current === guild.id) setResult({ type: 'error', text: 'Could not load welcome settings.' }) })
      .finally(() => { if (activeGuild.current === guild.id) setConfigLoading(false) })
    loadRoleMenus(guild)
  }, [])

  const loadRoleMenus = useCallback((guild) => {
    if (activeGuild.current !== guild.id) return
    setRoleMenus([])
    setRmResult(null)
    setRmLoading(true)
    fetch(`/api/server-config/rolemenus?guild_id=${guild.id}`, { credentials: 'include' })
      .then(r => r.ok ? r.json() : null)
      .then(d => {
        if (!d || activeGuild.current !== guild.id) return
        setRoleMenus(d.menus || [])
        setRmChannels(d.channels || [])
        setRmRoles(d.roles || [])
      })
      .catch(() => { if (activeGuild.current === guild.id) setRmResult({ type: 'error', text: 'Could not load role menus.' }) })
      .finally(() => { if (activeGuild.current === guild.id) setRmLoading(false) })
  }, [])

  const rmCall = (url, opts) => {
    const guildId = activeGuild.current
    setRmBusy(true)
    setRmResult(null)
    return fetch(url, {
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      ...opts,
    })
      .then(r => r.json().then(d => ({ ok: r.ok, ...d })))
      .then(d => {
        if (activeGuild.current !== guildId) return { ok: false }
        if (!d.ok) setRmResult({ type: 'error', text: d.error || 'Something went wrong' })
        return d
      })
      .catch(() => {
        if (activeGuild.current === guildId) setRmResult({ type: 'error', text: 'Network error' })
        return { ok: false }
      })
      .finally(() => { if (activeGuild.current === guildId) setRmBusy(false) })
  }

  const createRoleMenu = () => {
    if (!selectedGuild || !newMenu.title.trim()) return
    rmCall('/api/server-config/rolemenus', {
      method: 'POST',
      body: JSON.stringify({ guild_id: selectedGuild.id, ...newMenu }),
    }).then(d => {
      if (d.ok) {
        setNewMenu({ title: '', style: 'buttons', description: '' })
        loadRoleMenus(selectedGuild)
      }
    })
  }

  const addRoleToMenu = (menuId) => {
    const draft = roleDraft[menuId] || {}
    if (!selectedGuild || !draft.roleId) return
    rmCall(`/api/server-config/rolemenus/${menuId}/roles`, {
      method: 'POST',
      body: JSON.stringify({ guild_id: selectedGuild.id, role_id: draft.roleId, label: draft.label || '', emoji: draft.emoji || '' }),
    }).then(d => {
      if (d.ok) {
        setRoleDraft({ ...roleDraft, [menuId]: { roleId: '', label: '', emoji: '' } })
        loadRoleMenus(selectedGuild)
      }
    })
  }

  const removeRoleFromMenu = (menuId, roleId) => {
    if (!selectedGuild) return
    rmCall(`/api/server-config/rolemenus/${menuId}/roles/${roleId}?guild_id=${selectedGuild.id}`, { method: 'DELETE' })
      .then(d => { if (d.ok) loadRoleMenus(selectedGuild) })
  }

  const postRoleMenu = (menuId) => {
    // The select shows the menu's existing channel_id as its default value
    // even before the user touches it, but postDraft only gets populated on
    // an actual onChange — fall back to the menu's own channel_id so
    // "Re-post" without changing the channel isn't a silent no-op.
    const menu = roleMenus.find(m => m.id === menuId)
    const channelId = postDraft[menuId] || menu?.channel_id
    if (!selectedGuild || !channelId) return
    rmCall(`/api/server-config/rolemenus/${menuId}/post`, {
      method: 'POST',
      body: JSON.stringify({ guild_id: selectedGuild.id, channel_id: channelId }),
    }).then(d => {
      if (d.ok) {
        setRmResult({ type: 'success', text: 'Posted! May take up to 30s for buttons/dropdown to start responding.' })
        loadRoleMenus(selectedGuild)
      }
    })
  }

  const deleteRoleMenu = (menuId) => {
    if (!selectedGuild) return
    rmCall(`/api/server-config/rolemenus/${menuId}?guild_id=${selectedGuild.id}`, { method: 'DELETE' })
      .then(d => { if (d.ok) loadRoleMenus(selectedGuild) })
  }

  const save = () => {
    if (!selectedGuild || !config) return
    const guildId = selectedGuild.id
    setSaving(true)
    setResult(null)
    fetch('/api/server-config/welcome', {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ guild_id: selectedGuild.id, ...config }),
    })
      .then(r => r.json().then(d => ({ ok: r.ok, ...d })))
      .then(d => { if (activeGuild.current === guildId) setResult(d.ok ? { type: 'success', text: 'Saved!' } : { type: 'error', text: d.error || 'Failed to save' }) })
      .catch(() => { if (activeGuild.current === guildId) setResult({ type: 'error', text: 'Network error' }) })
      .finally(() => { if (activeGuild.current === guildId) setSaving(false) })
  }

  const inputStyle = {
    width: '100%', padding: '10px 12px', borderRadius: 8,
    background: 'var(--bg-input)', border: '1px solid var(--border-dim)',
    color: 'var(--text-primary)', fontFamily: 'var(--font-body)', fontSize: 14,
  }
  const labelStyle = { display: 'block', fontSize: 12, fontWeight: 700, letterSpacing: 0.5, color: 'var(--text-secondary)', marginBottom: 6, textTransform: 'uppercase' }

  if (authLoading) return null

  if (!authenticated) {
    return (
      <div className="page-hero">
        <h1 className="page-title">SERVER SETTINGS</h1>
        <p className="page-subtitle">Log in with Discord to configure servers where you're an admin.</p>
        <button onClick={login} className="btn-login-discord" style={{ marginTop: 16 }}>
          <i className="fab fa-discord"></i> Login
        </button>
      </div>
    )
  }

  return (
    <>
      <div className="page-hero">
        <h1 className="page-title">SERVER SETTINGS</h1>
        <p className="page-subtitle">Manage DCORE for your community. Choose a server to configure features, review changes and publish bot panels.</p>
      </div>

      <div className="panel" style={{ marginBottom: 20 }}>
        <label style={labelStyle}>Select a server</label>
        {guildsLoading ? (
          <div style={{ color: 'var(--text-secondary)', fontSize: 14 }}><i className="fas fa-circle-notch fa-spin"></i> Loading your servers...</div>
        ) : guilds.length === 0 ? (
          <div style={{ color: 'var(--text-secondary)', fontSize: 14 }}>
            No eligible servers found. You need <strong>Manage Server</strong> permission (or be the owner) on a server where DCORE is present.
          </div>
        ) : (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 10 }}>
            {guilds.map(g => (
              <button
                key={g.id}
                onClick={() => loadConfig(g)}
                className={selectedGuild?.id === g.id ? 'btn-primary' : 'btn-secondary'}
                style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, padding: '8px 16px' }}
              >
                {g.icon
                  ? <img src={`https://cdn.discordapp.com/icons/${g.id}/${g.icon}.png`} alt="" style={{ width: 20, height: 20, borderRadius: '50%' }} />
                  : <i className="fas fa-server"></i>
                }
                {g.name}
              </button>
            ))}
          </div>
        )}
      </div>

      {selectedGuild && <ServerControlCenter key={selectedGuild.id} guild={selectedGuild} />}

      {selectedGuild && (
        <div className="panel">
          <div className="section-header">
            <div className="section-icon"><i className="fas fa-hand-wave"></i></div>
            <div className="section-title">WELCOME MESSAGES</div>
            <div className="section-desc">{selectedGuild.name.toUpperCase()}</div>
          </div>

          {configLoading || !config ? (
            <div style={{ color: 'var(--text-secondary)', fontSize: 14, padding: '20px 0' }}>
              <i className="fas fa-circle-notch fa-spin"></i> Loading configuration...
            </div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 16, marginTop: 16 }}>
              <label style={{ display: 'flex', alignItems: 'center', gap: 10, cursor: 'pointer' }}>
                <input
                  type="checkbox"
                  checked={config.enabled}
                  onChange={e => setConfig({ ...config, enabled: e.target.checked })}
                  style={{ width: 18, height: 18 }}
                />
                <span style={{ fontSize: 14, fontWeight: 600 }}>Enable welcome messages</span>
              </label>

              <div>
                <label style={labelStyle}>Channel</label>
                <select
                  style={inputStyle}
                  value={config.channel_id || ''}
                  onChange={e => setConfig({ ...config, channel_id: e.target.value })}
                >
                  <option value="">Select a channel...</option>
                  {channels.map(ch => <option key={ch.id} value={ch.id}>#{ch.name}</option>)}
                </select>
              </div>

              <div>
                <label style={labelStyle}>Message</label>
                <textarea
                  style={{ ...inputStyle, resize: 'vertical', fontFamily: 'var(--font-mono)' }}
                  rows={3}
                  maxLength={1000}
                  value={config.message}
                  onChange={e => setConfig({ ...config, message: e.target.value })}
                />
                <div style={{ fontSize: 11, color: 'var(--text-dim)', marginTop: 6, fontFamily: 'var(--font-mono)' }}>
                  Placeholders: {'{user}'} {'{mention}'} {'{server}'} {'{membercount}'}
                </div>
              </div>

              <div>
                <label style={labelStyle}>Image URL (optional)</label>
                <input
                  type="text"
                  style={inputStyle}
                  placeholder="https://..."
                  value={config.image_url}
                  onChange={e => setConfig({ ...config, image_url: e.target.value })}
                />
              </div>

              <div style={{ background: 'var(--bg-input)', border: '1px solid var(--border-dim)', borderRadius: 10, padding: 16 }}>
                <div style={{ fontSize: 11, fontWeight: 700, color: 'var(--text-dim)', marginBottom: 8, letterSpacing: 0.5 }}>PREVIEW</div>
                <div style={{ fontSize: 14, color: 'var(--text-primary)', lineHeight: 1.6 }}>
                  {fillPreview(config.message, selectedGuild.name)}
                </div>
                {config.image_url && (
                  <img src={config.image_url} alt="" style={{ maxWidth: '100%', maxHeight: 200, borderRadius: 8, marginTop: 10 }} onError={e => e.target.style.display = 'none'} />
                )}
              </div>

              <div style={{ display: 'flex', alignItems: 'center', gap: 14 }}>
                <button className="btn-primary" onClick={save} disabled={saving || !config.channel_id}>
                  <i className={saving ? 'fas fa-circle-notch fa-spin' : 'fas fa-save'}></i> {saving ? 'Saving...' : 'Save'}
                </button>
                {result && (
                  <span style={{ fontSize: 13, color: result.type === 'success' ? 'var(--emerald)' : 'var(--red)' }}>
                    <i className={result.type === 'success' ? 'fas fa-check-circle' : 'fas fa-exclamation-circle'}></i> {result.text}
                  </span>
                )}
              </div>
            </div>
          )}
        </div>
      )}

      {selectedGuild && (
        <div className="panel" style={{ marginTop: 20 }}>
          <div className="section-header">
            <div className="section-icon"><i className="fas fa-people-group"></i></div>
            <div className="section-title">ROLE MENUS</div>
            <div className="section-desc">{selectedGuild.name.toUpperCase()}</div>
          </div>

          {rmLoading ? (
            <div style={{ color: 'var(--text-secondary)', fontSize: 14, padding: '20px 0' }}>
              <i className="fas fa-circle-notch fa-spin"></i> Loading role menus...
            </div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 20, marginTop: 16 }}>

              {roleMenus.length === 0 && (
                <div style={{ fontSize: 13, color: 'var(--text-secondary)' }}>No role menus yet — create one below.</div>
              )}

              {roleMenus.map(menu => {
                const draft = roleDraft[menu.id] || { roleId: '', label: '', emoji: '' }
                const usedRoleIds = new Set(menu.roles.map(r => r.role_id))
                const availableRoles = rmRoles.filter(r => !usedRoleIds.has(r.id))
                const previewMenu = { ...menu, ...menuDraft[menu.id], roles: [...menu.roles] }
                const pendingRole = rmRoles.find(role => role.id === draft.roleId)
                if (pendingRole && previewMenu.roles.length < 25) previewMenu.roles.push({ role_id: pendingRole.id, label: (draft.label || '').trim().slice(0, 80) || pendingRole.name, emoji: (draft.emoji || '').trim().slice(0, 32) })
                return (
                  <div key={menu.id} style={{ background: 'var(--bg-input)', border: '1px solid var(--border-dim)', borderRadius: 10, padding: 16 }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
                      <div>
                        <span style={{ fontWeight: 700, fontSize: 14 }}>#{menu.menu_number} — {menu.title}</span>
                        <span style={{ fontSize: 11, color: 'var(--text-dim)', marginLeft: 8 }}>
                          {menu.style} · {menu.roles.length}/25 roles · {menu.posted ? 'posted' : 'draft'}
                        </span>
                      </div>
                      <button className="btn-secondary" style={{ fontSize: 12, padding: '4px 10px' }} disabled={rmBusy} onClick={() => deleteRoleMenu(menu.id)}>
                        <i className="fas fa-trash"></i> Delete
                      </button>
                    </div>

                    <div className="rm-editor">
                      <input aria-label={`Menu ${menu.menu_number} title`} maxLength={256} style={inputStyle} value={previewMenu.title} onChange={event => setMenuDraft(values => ({ ...values, [menu.id]: { ...values[menu.id], title: event.target.value } }))} />
                      <select aria-label={`Menu ${menu.menu_number} style`} style={inputStyle} value={previewMenu.style} onChange={event => setMenuDraft(values => ({ ...values, [menu.id]: { ...values[menu.id], style: event.target.value } }))}>
                        <option value="buttons">Buttons</option><option value="dropdown">Dropdown</option>
                      </select>
                      <textarea aria-label={`Menu ${menu.menu_number} description`} maxLength={1000} style={inputStyle} value={previewMenu.description || ''} onChange={event => setMenuDraft(values => ({ ...values, [menu.id]: { ...values[menu.id], description: event.target.value } }))} />
                      <button type="button" className="btn-secondary" disabled={rmBusy || !menuDraft[menu.id] || !previewMenu.title.trim()} onClick={() => saveMenuDraft(menu.id)}>Save menu changes</button>
                    </div>
                    <RoleMenuPreview menu={previewMenu} />
                    {(pendingRole || menuDraft[menu.id]) && <p className="server-control-muted">Eligibility uses saved menu options.</p>}
                    <MemberPreview key={`${selectedGuild.id}:${menu.id}`} guildId={selectedGuild.id}
                      action="preview.rolemenu" payload={{ menu_id: menu.id }} options={menu.roles} />

                    {menu.roles.length > 0 && (
                      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginTop: 12 }}>
                        {menu.roles.map(r => {
                          const known = rmRoles.find(x => x.id === r.role_id)
                          return (
                            <span key={r.role_id} style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12, background: 'var(--bg-panel)', border: '1px solid var(--border-dim)', borderRadius: 999, padding: '4px 10px' }}>
                              {r.emoji ? <span>{r.emoji}</span> : null}
                              {r.label || known?.name || r.role_id}
                              <i className="fas fa-xmark" style={{ cursor: 'pointer', opacity: 0.6 }} onClick={() => removeRoleFromMenu(menu.id, r.role_id)}></i>
                            </span>
                          )
                        })}
                      </div>
                    )}

                    <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 12 }}>
                      <select
                        style={{ ...inputStyle, width: 'auto', flex: '1 1 160px' }}
                        value={draft.roleId}
                        onChange={e => setRoleDraft({ ...roleDraft, [menu.id]: { ...draft, roleId: e.target.value } })}
                      >
                        <option value="">Add a role...</option>
                        {availableRoles.map(r => <option key={r.id} value={r.id}>@{r.name}</option>)}
                      </select>
                      <input
                        style={{ ...inputStyle, width: 'auto', flex: '1 1 120px' }}
                        placeholder="Label (optional)"
                        maxLength={80}
                        value={draft.label}
                        onChange={e => setRoleDraft({ ...roleDraft, [menu.id]: { ...draft, label: e.target.value } })}
                      />
                      <input
                        style={{ ...inputStyle, width: 'auto', flex: '0 1 90px' }}
                        placeholder="Emoji"
                        maxLength={32}
                        value={draft.emoji}
                        onChange={e => setRoleDraft({ ...roleDraft, [menu.id]: { ...draft, emoji: e.target.value } })}
                      />
                      <button className="btn-secondary" disabled={rmBusy || !draft.roleId} onClick={() => addRoleToMenu(menu.id)}>
                        <i className="fas fa-plus"></i>
                      </button>
                    </div>
                    {availableRoles.length === 0 && rmRoles.length === 0 && (
                      <div style={{ fontSize: 11, color: 'var(--text-dim)', marginTop: 6 }}>
                        No assignable roles found — make sure DTEMPEST's own role is positioned above the roles you want to hand out.
                      </div>
                    )}

                    <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginTop: 12, flexWrap: 'wrap' }}>
                      <select
                        style={{ ...inputStyle, width: 'auto', flex: '1 1 160px' }}
                        value={postDraft[menu.id] || menu.channel_id || ''}
                        onChange={e => setPostDraft({ ...postDraft, [menu.id]: e.target.value })}
                      >
                        <option value="">Select a channel...</option>
                        {rmChannels.map(ch => <option key={ch.id} value={ch.id}>#{ch.name}</option>)}
                      </select>
                      <button className="btn-primary" disabled={rmBusy || !postDraft[menu.id] && !menu.channel_id} onClick={() => postRoleMenu(menu.id)}>
                        <i className="fas fa-paper-plane"></i> {menu.posted ? 'Re-post' : 'Post'}
                      </button>
                    </div>
                  </div>
                )
              })}

              <div style={{ border: '1px dashed var(--border-dim)', borderRadius: 10, padding: 16 }}>
                <div style={{ fontSize: 12, fontWeight: 700, color: 'var(--text-dim)', marginBottom: 10, letterSpacing: 0.5, textTransform: 'uppercase' }}>New role menu</div>
                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                  <input
                    style={{ ...inputStyle, width: 'auto', flex: '1 1 200px' }}
                    placeholder="Title"
                    maxLength={256}
                    value={newMenu.title}
                    onChange={e => setNewMenu({ ...newMenu, title: e.target.value })}
                  />
                  <select
                    style={{ ...inputStyle, width: 'auto', flex: '0 1 140px' }}
                    value={newMenu.style}
                    onChange={e => setNewMenu({ ...newMenu, style: e.target.value })}
                  >
                    <option value="buttons">Buttons</option>
                    <option value="dropdown">Dropdown</option>
                  </select>
                  <button className="btn-primary" disabled={rmBusy || !newMenu.title.trim()} onClick={createRoleMenu}>
                    <i className="fas fa-plus"></i> Create
                  </button>
                </div>
                <input
                  style={{ ...inputStyle, marginTop: 8 }}
                  placeholder="Description (optional)"
                  maxLength={1000}
                  value={newMenu.description}
                  onChange={e => setNewMenu({ ...newMenu, description: e.target.value })}
                />
                <RoleMenuPreview menu={{ ...newMenu, roles: [] }} />
              </div>

              {rmResult && (
                <span style={{ fontSize: 13, color: rmResult.type === 'success' ? 'var(--emerald)' : 'var(--red)' }}>
                  <i className={rmResult.type === 'success' ? 'fas fa-check-circle' : 'fas fa-exclamation-circle'}></i> {rmResult.text}
                </span>
              )}
            </div>
          )}
        </div>
      )}
    </>
  )
}
