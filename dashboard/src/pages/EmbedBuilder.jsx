import React, { useState, useCallback, useEffect, useRef } from 'react'
import { useAuth } from '../hooks/AuthContext'
import { useNavigate } from 'react-router-dom'

const DISCORD_COLORS = [
  { name: 'Default', hex: '#000000' },
  { name: 'Aqua', hex: '#1abc9c' },
  { name: 'Dark Aqua', hex: '#11806a' },
  { name: 'Green', hex: '#2ecc71' },
  { name: 'Dark Green', hex: '#1f8b4c' },
  { name: 'Blue', hex: '#3498db' },
  { name: 'Dark Blue', hex: '#206694' },
  { name: 'Purple', hex: '#9b59b6' },
  { name: 'Dark Purple', hex: '#71368a' },
  { name: 'Luminous Vivid Pink', hex: '#e91e63' },
  { name: 'Dark Vivid Pink', hex: '#ad1457' },
  { name: 'Gold', hex: '#f1c40f' },
  { name: 'Dark Gold', hex: '#c27c0e' },
  { name: 'Orange', hex: '#e67e22' },
  { name: 'Dark Orange', hex: '#a84300' },
  { name: 'Red', hex: '#e74c3c' },
  { name: 'Dark Red', hex: '#992d22' },
  { name: 'Cyan', hex: '#00d4ff' },
  { name: 'Magenta', hex: '#ff00aa' },
  { name: 'DTEMPEST', hex: '#0099ff' },
]

const DEFAULT_EMBED = {
  title: '',
  description: '',
  url: '',
  color: 0x0099ff,
  image: { url: '' },
  thumbnail: { url: '' },
  author: { name: '', url: '', icon_url: '' },
  footer: { text: '', icon_url: '' },
  fields: [],
}

function colorIntToHex(c) {
  if (typeof c === 'string') return c.startsWith('#') ? c : `#${c}`
  return `#${(c >>> 0).toString(16).padStart(6, '0')}`
}

function hexToColorInt(h) {
  return parseInt(h.replace('#', ''), 16)
}

function EmbedPreview({ embed, timestamp }) {
  const colorHex = colorIntToHex(embed.color || 0)
  const hasContent = embed.title || embed.description || embed.fields.length > 0 || embed.image?.url || embed.thumbnail?.url || embed.author?.name || embed.footer?.text

  if (!hasContent) {
    return (
      <div className="eb-preview-empty">
        <i className="fas fa-eye"></i>
        <p>Your embed preview will appear here in real-time</p>
      </div>
    )
  }

  return (
    <div className="eb-discord-msg">
      <div className="eb-msg-avatar">
        <div className="eb-avatar-placeholder">DT</div>
      </div>
      <div className="eb-msg-content">
        <div className="eb-msg-header">
          <span className="eb-msg-username">DTEMPEST Bot</span>
          <span className="eb-msg-bot-tag">BOT</span>
          <span className="eb-msg-timestamp">{timestamp}</span>
        </div>
        <div className="eb-embed-wrapper">
          <div className="eb-embed-pill" style={{ backgroundColor: colorHex === '#000000' ? '#000000' : colorHex }} />
          <div className="eb-embed-body">
            {embed.author?.name && (
              <div className="eb-embed-author">
                {embed.author.icon_url && <img src={embed.author.icon_url} alt="" className="eb-embed-author-icon" onError={e => e.target.style.display = 'none'} />}
                {embed.author.url
                  ? <a href={embed.author.url} className="eb-embed-author-name" target="_blank" rel="noopener">{embed.author.name}</a>
                  : <span className="eb-embed-author-name">{embed.author.name}</span>
                }
              </div>
            )}

            {embed.title && (
              <div className="eb-embed-title">
                {embed.url
                  ? <a href={embed.url} className="eb-embed-title-link" target="_blank" rel="noopener">{embed.title}</a>
                  : embed.title
                }
              </div>
            )}

            {embed.description && (
              <div className="eb-embed-description">{embed.description}</div>
            )}

            {embed.thumbnail?.url && (
              <img src={embed.thumbnail.url} alt="" className="eb-embed-thumbnail" onError={e => e.target.style.display = 'none'} />
            )}

            {embed.fields.length > 0 && (
              <div className="eb-embed-fields">
                {embed.fields.map((f, i) => (
                  <div key={i} className={`eb-embed-field${f.inline ? ' eb-field-inline' : ''}`}>
                    <div className="eb-embed-field-name">{f.name || '\u200b'}</div>
                    <div className="eb-embed-field-value">{f.value || '\u200b'}</div>
                  </div>
                ))}
              </div>
            )}

            {embed.image?.url && (
              <div className="eb-embed-image-wrap">
                <img src={embed.image.url} alt="" className="eb-embed-image" onError={e => e.target.style.display = 'none'} />
              </div>
            )}

            {(embed.footer?.text || embed.timestamp) && (
              <div className="eb-embed-footer">
                {embed.footer?.icon_url && <img src={embed.footer.icon_url} alt="" className="eb-embed-footer-icon" onError={e => e.target.style.display = 'none'} />}
                <span className="eb-embed-footer-text">
                  {embed.footer?.text}
                  {embed.footer?.text && embed.timestamp && <span className="eb-embed-footer-sep"> • </span>}
                  {embed.timestamp && <span>{new Date().toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })}</span>}
                </span>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}

function JsonModal({ embed, onClose, onImport }) {
  const [json, setJson] = useState(JSON.stringify(embed, null, 2))
  const [error, setError] = useState('')
  const textareaRef = useRef(null)

  useEffect(() => {
    if (textareaRef.current) textareaRef.current.focus()
  }, [])

  const handleImport = () => {
    try {
      const parsed = JSON.parse(json)
      const normalized = {
        ...DEFAULT_EMBED,
        ...parsed,
        author: { ...DEFAULT_EMBED.author, ...(parsed.author || {}) },
        footer: { ...DEFAULT_EMBED.footer, ...(parsed.footer || {}) },
        image: { ...DEFAULT_EMBED.image, ...(parsed.image || {}) },
        thumbnail: { ...DEFAULT_EMBED.thumbnail, ...(parsed.thumbnail || {}) },
        fields: Array.isArray(parsed.fields) ? parsed.fields.map(f => ({ name: '', value: '', inline: false, ...f })) : [],
      }
      onImport(normalized)
      onClose()
    } catch {
      setError('Invalid JSON format')
    }
  }

  const handleCopy = () => {
    navigator.clipboard.writeText(json)
  }

  return (
    <div className="eb-modal-overlay" onClick={onClose}>
      <div className="eb-modal" onClick={e => e.stopPropagation()}>
        <div className="eb-modal-header">
          <h3><i className="fas fa-code"></i> JSON Editor</h3>
          <button className="eb-modal-close" onClick={onClose}><i className="fas fa-times"></i></button>
        </div>
        <div className="eb-modal-body">
          <textarea
            ref={textareaRef}
            className="eb-json-textarea"
            value={json}
            onChange={e => { setJson(e.target.value); setError('') }}
            spellCheck={false}
          />
          {error && <div className="eb-json-error">{error}</div>}
        </div>
        <div className="eb-modal-footer">
          <button className="btn-secondary eb-btn-sm" onClick={handleCopy}>
            <i className="fas fa-copy"></i> Copy
          </button>
          <button className="btn-primary eb-btn-sm" onClick={handleImport}>
            <i className="fas fa-file-import"></i> Import JSON
          </button>
        </div>
      </div>
    </div>
  )
}

function ChannelSelect({ channels, selected, onChange }) {
  return (
    <div className="eb-channel-select">
      <i className="fas fa-hashtag"></i>
      <select value={selected} onChange={e => onChange(e.target.value)} className="eb-channel-dropdown">
        <option value="">Select a channel...</option>
        {channels.map(ch => (
          <option key={ch.id} value={ch.id}>#{ch.name}</option>
        ))}
      </select>
    </div>
  )
}

export default function EmbedBuilder() {
  const { user, authenticated, loading: authLoading, login } = useAuth()
  const navigate = useNavigate()
  const [embed, setEmbed] = useState({ ...DEFAULT_EMBED, fields: [] })
  const [channelId, setChannelId] = useState('')
  const [guildChannels, setGuildChannels] = useState([])
  const [jsonModalOpen, setJsonModalOpen] = useState(false)
  const [sending, setSending] = useState(false)
  const [result, setResult] = useState(null)
  const [resultType, setResultType] = useState('')
  const [content, setContent] = useState('')
  const [activeSection, setActiveSection] = useState('main')
  const previewTime = new Date().toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit' })

  useEffect(() => {
    if (authenticated) {
      fetch('/api/me', { credentials: 'include' })
        .then(r => r.json())
        .then(data => {
          if (data.authenticated && data.user?.id) {
            return fetch(`/api/embed/channels`, { credentials: 'include' })
          }
        })
        .then(r => r?.ok ? r.json() : { channels: [] })
        .then(d => setGuildChannels(d.channels || []))
        .catch(() => {})
    }
  }, [authenticated])

  const update = useCallback((path, value) => {
    setEmbed(prev => {
      const next = { ...prev }
      const keys = path.split('.')
      let obj = next
      for (let i = 0; i < keys.length - 1; i++) {
        if (typeof obj[keys[i]] !== 'object' || obj[keys[i]] === null) obj[keys[i]] = {}
        else obj[keys[i]] = { ...obj[keys[i]] }
        obj = obj[keys[i]]
      }
      obj[keys[keys.length - 1]] = value
      return next
    })
  }, [])

  const addField = () => {
    setEmbed(prev => ({ ...prev, fields: [...prev.fields, { name: '', value: '', inline: false }] }))
  }

  const removeField = (i) => {
    setEmbed(prev => ({ ...prev, fields: prev.fields.filter((_, idx) => idx !== i) }))
  }

  const updateField = (i, key, val) => {
    setEmbed(prev => {
      const fields = [...prev.fields]
      fields[i] = { ...fields[i], [key]: val }
      return { ...prev, fields }
    })
  }

  const moveField = (i, dir) => {
    const j = i + dir
    if (j < 0 || j >= embed.fields.length) return
    setEmbed(prev => {
      const fields = [...prev.fields]
      ;[fields[i], fields[j]] = [fields[j], fields[i]]
      return { ...prev, fields }
    })
  }

  const resetEmbed = () => {
    setEmbed({ ...DEFAULT_EMBED, fields: [] })
    setContent('')
    setResult(null)
  }

  const handleSend = async () => {
    if (!channelId) {
      setResult('Please select a channel')
      setResultType('error')
      return
    }
    setSending(true)
    setResult(null)
    try {
      const payload = { channel_id: channelId, content: content || undefined }
      if (embed.title || embed.description || embed.fields.length > 0 || embed.image?.url || embed.thumbnail?.url || embed.author?.name || embed.footer?.text) {
        payload.embeds = [embed]
      }
      const res = await fetch('/api/embed', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify(payload),
      })
      const data = await res.json()
      if (res.ok) {
        setResult('Embed sent successfully!')
        setResultType('success')
      } else {
        setResult(data.error || `Error ${res.status}`)
        setResultType('error')
      }
    } catch (err) {
      setResult(err.message)
      setResultType('error')
    } finally {
      setSending(false)
      setTimeout(() => setResult(null), 5000)
    }
  }

  if (authLoading) return (
    <div className="panel" style={{ textAlign: 'center', padding: '80px 20px', color: 'var(--text-dim)' }}>
      <i className="fas fa-circle-notch fa-spin" style={{ fontSize: 36, color: 'var(--cyan)', marginBottom: 16, display: 'block' }}></i>
      <span style={{ fontFamily: 'var(--font-mono)', fontSize: 13, letterSpacing: 2 }}>LOADING EMBED BUILDER...</span>
    </div>
  )

  if (!authenticated) {
    return (
      <div style={{ minHeight: '65vh', display: 'flex', alignItems: 'center', justifyContent: 'center', padding: '20px 0' }}>
        <div className="panel" style={{ maxWidth: 540, width: '100%', textAlign: 'center', padding: '54px 36px', position: 'relative', overflow: 'hidden' }}>
          <div style={{ width: 84, height: 84, margin: '0 auto 24px', borderRadius: 24, background: 'linear-gradient(135deg, rgba(0, 240, 255, 0.2), rgba(168, 85, 247, 0.15))', border: '1px solid rgba(0, 240, 255, 0.4)', display: 'flex', alignItems: 'center', justifyContent: 'center', boxShadow: '0 0 35px rgba(0, 240, 255, 0.35)', transform: 'translateZ(10px)' }}>
            <i className="fas fa-puzzle-piece" style={{ fontSize: 38, color: 'var(--cyan)', filter: 'drop-shadow(0 0 10px rgba(0, 240, 255, 0.6))' }}></i>
          </div>
          <h2 style={{ fontFamily: 'var(--font-display)', fontSize: 24, fontWeight: 900, letterSpacing: 2, color: '#fff', marginBottom: 10 }}>
            EMBED BUILDER — LOGIN REQUIRED
          </h2>
          <p style={{ color: 'var(--text-secondary)', fontSize: 14, lineHeight: 1.6, marginBottom: 32, maxWidth: 420, marginInline: 'auto' }}>
            Inicia sesión con Discord para diseñar y despachar mensajes ricos e interactivos directamente a tus canales del servidor.
          </p>

          <button onClick={login} className="btn-discord" style={{ width: '100%', justifyContent: 'center', padding: '15px 28px', fontSize: 15 }}>
            <i className="fab fa-discord" style={{ fontSize: 18 }}></i> Iniciar Sesión con Discord
          </button>

          <div style={{ marginTop: 28, borderTop: '1px solid var(--border-dim)', paddingTop: 18 }}>
            <p style={{ fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--text-dim)', letterSpacing: 1.5 }}>
              <i className="fas fa-lock" style={{ color: 'var(--emerald)', marginRight: 6 }}></i>
              REQUIERE PERMISOS DE DISCORD OAUTH2
            </p>
          </div>
        </div>
      </div>
    )
  }

  const sections = [
    { id: 'main', icon: 'fas fa-file-alt', label: 'Main' },
    { id: 'author', icon: 'fas fa-user', label: 'Author' },
    { id: 'footer', icon: 'fas fa-shoe-prints', label: 'Footer' },
    { id: 'images', icon: 'fas fa-image', label: 'Images' },
    { id: 'fields', icon: 'fas fa-th-list', label: 'Fields' },
  ]

  return (
    <div className="eb-page">
      <div className="eb-header">
        <div className="eb-header-left">
          <div className="section-icon" style={{ background: '#0099ff15', color: '#0099ff' }}><i className="fas fa-puzzle-piece"></i></div>
          <div>
            <div className="section-title">EMBED BUILDER</div>
            <div className="section-desc">INTERACTIVE DISCORD EMBED DESIGNER</div>
          </div>
        </div>
        <div className="eb-header-actions">
          <button className="btn-secondary eb-btn-sm" onClick={() => setJsonModalOpen(true)}>
            <i className="fas fa-code"></i> JSON
          </button>
          <button className="btn-secondary eb-btn-sm" onClick={resetEmbed}>
            <i className="fas fa-redo"></i> Reset
          </button>
        </div>
      </div>

      <div className="eb-workspace">
        <div className="eb-editor-col">
          <div className="eb-section-tabs">
            {sections.map(s => (
              <button
                key={s.id}
                className={`eb-section-tab${activeSection === s.id ? ' active' : ''}`}
                onClick={() => setActiveSection(s.id)}
              >
                <i className={s.icon}></i> <span>{s.label}</span>
              </button>
            ))}
          </div>

          <div className="eb-editor-panel">
            {activeSection === 'main' && (
              <div className="eb-section-content">
                <div className="eb-field">
                  <label className="eb-label">Content <span className="eb-optional">(message above embed)</span></label>
                  <textarea
                    className="eb-input eb-textarea-sm"
                    value={content}
                    onChange={e => setContent(e.target.value)}
                    placeholder="Optional text content before the embed..."
                    maxLength={2000}
                  />
                </div>

                <div className="eb-field">
                  <label className="eb-label">Title</label>
                  <input
                    type="text"
                    className="eb-input"
                    value={embed.title}
                    onChange={e => update('title', e.target.value)}
                    placeholder="Embed title"
                    maxLength={256}
                  />
                  <span className="eb-char-count">{embed.title.length}/256</span>
                </div>

                <div className="eb-field">
                  <label className="eb-label">Title URL <span className="eb-optional">(optional)</span></label>
                  <input
                    type="url"
                    className="eb-input"
                    value={embed.url}
                    onChange={e => update('url', e.target.value)}
                    placeholder="https://example.com"
                  />
                </div>

                <div className="eb-field">
                  <label className="eb-label">Description</label>
                  <textarea
                    className="eb-input eb-textarea"
                    value={embed.description}
                    onChange={e => update('description', e.target.value)}
                    placeholder="Embed description text..."
                    maxLength={4096}
                    rows={5}
                  />
                  <span className="eb-char-count">{embed.description.length}/4096</span>
                </div>

                <div className="eb-field">
                  <label className="eb-label">Color</label>
                  <div className="eb-color-row">
                    <input
                      type="color"
                      className="eb-color-picker"
                      value={colorIntToHex(embed.color)}
                      onChange={e => update('color', hexToColorInt(e.target.value))}
                    />
                    <input
                      type="text"
                      className="eb-input eb-color-hex"
                      value={colorIntToHex(embed.color)}
                      onChange={e => {
                        const v = e.target.value
                        if (/^#[0-9a-fA-F]{6}$/.test(v)) update('color', hexToColorInt(v))
                      }}
                      maxLength={7}
                    />
                    <div className="eb-color-presets">
                      {DISCORD_COLORS.filter(c => c.hex !== '#000000').slice(0, 12).map(c => (
                        <button
                          key={c.hex}
                          className={`eb-color-swatch${colorIntToHex(embed.color) === c.hex ? ' active' : ''}`}
                          style={{ backgroundColor: c.hex }}
                          onClick={() => update('color', hexToColorInt(c.hex))}
                          title={c.name}
                        />
                      ))}
                    </div>
                  </div>
                </div>

                <div className="eb-field">
                  <label className="eb-label">
                    <input type="checkbox" checked={embed.timestamp || false} onChange={e => update('timestamp', e.target.checked)} className="eb-checkbox" />
                    Include Timestamp
                  </label>
                </div>
              </div>
            )}

            {activeSection === 'author' && (
              <div className="eb-section-content">
                <div className="eb-section-hint">
                  <i className="fas fa-info-circle"></i> Author appears above the title with an optional icon
                </div>
                <div className="eb-field">
                  <label className="eb-label">Author Name</label>
                  <input
                    type="text"
                    className="eb-input"
                    value={embed.author.name}
                    onChange={e => update('author.name', e.target.value)}
                    placeholder="Author name"
                    maxLength={256}
                  />
                </div>
                <div className="eb-field">
                  <label className="eb-label">Author URL <span className="eb-optional">(optional)</span></label>
                  <input
                    type="url"
                    className="eb-input"
                    value={embed.author.url}
                    onChange={e => update('author.url', e.target.value)}
                    placeholder="https://example.com"
                  />
                </div>
                <div className="eb-field">
                  <label className="eb-label">Author Icon URL <span className="eb-optional">(optional)</span></label>
                  <input
                    type="url"
                    className="eb-input"
                    value={embed.author.icon_url}
                    onChange={e => update('author.icon_url', e.target.value)}
                    placeholder="https://example.com/icon.png"
                  />
                </div>
              </div>
            )}

            {activeSection === 'footer' && (
              <div className="eb-section-content">
                <div className="eb-section-hint">
                  <i className="fas fa-info-circle"></i> Footer appears at the bottom of the embed with an optional icon
                </div>
                <div className="eb-field">
                  <label className="eb-label">Footer Text</label>
                  <input
                    type="text"
                    className="eb-input"
                    value={embed.footer.text}
                    onChange={e => update('footer.text', e.target.value)}
                    placeholder="Footer text"
                    maxLength={2048}
                  />
                  <span className="eb-char-count">{embed.footer.text.length}/2048</span>
                </div>
                <div className="eb-field">
                  <label className="eb-label">Footer Icon URL <span className="eb-optional">(optional)</span></label>
                  <input
                    type="url"
                    className="eb-input"
                    value={embed.footer.icon_url}
                    onChange={e => update('footer.icon_url', e.target.value)}
                    placeholder="https://example.com/footer-icon.png"
                  />
                </div>
              </div>
            )}

            {activeSection === 'images' && (
              <div className="eb-section-content">
                <div className="eb-section-hint">
                  <i className="fas fa-info-circle"></i> Image appears at the bottom, thumbnail appears on the right side
                </div>
                <div className="eb-field">
                  <label className="eb-label">Thumbnail URL <span className="eb-optional">(right side)</span></label>
                  <input
                    type="url"
                    className="eb-input"
                    value={embed.thumbnail.url}
                    onChange={e => update('thumbnail.url', e.target.value)}
                    placeholder="https://example.com/thumbnail.png"
                  />
                </div>
                <div className="eb-field">
                  <label className="eb-label">Image URL <span className="eb-optional">(bottom, full width)</span></label>
                  <input
                    type="url"
                    className="eb-input"
                    value={embed.image.url}
                    onChange={e => update('image.url', e.target.value)}
                    placeholder="https://example.com/image.png"
                  />
                </div>
              </div>
            )}

            {activeSection === 'fields' && (
              <div className="eb-section-content">
                <div className="eb-section-hint">
                  <i className="fas fa-info-circle"></i> Fields support inline layout (side by side) — max 25 fields
                </div>

                {embed.fields.length === 0 && (
                  <div className="eb-fields-empty">
                    <i className="fas fa-th-list"></i>
                    <p>No fields added yet</p>
                  </div>
                )}

                {embed.fields.map((f, i) => (
                  <div key={i} className="eb-field-item">
                    <div className="eb-field-item-header">
                      <span className="eb-field-item-num">Field {i + 1}</span>
                      <div className="eb-field-item-actions">
                        <button className="eb-icon-btn" onClick={() => moveField(i, -1)} disabled={i === 0} title="Move up"><i className="fas fa-chevron-up"></i></button>
                        <button className="eb-icon-btn" onClick={() => moveField(i, 1)} disabled={i === embed.fields.length - 1} title="Move down"><i className="fas fa-chevron-down"></i></button>
                        <button className="eb-icon-btn eb-icon-btn-danger" onClick={() => removeField(i)} title="Remove"><i className="fas fa-trash"></i></button>
                      </div>
                    </div>
                    <div className="eb-field-group">
                      <input
                        type="text"
                        className="eb-input"
                        value={f.name}
                        onChange={e => updateField(i, 'name', e.target.value)}
                        placeholder="Field name"
                        maxLength={256}
                      />
                      <textarea
                        className="eb-input eb-textarea-sm"
                        value={f.value}
                        onChange={e => updateField(i, 'value', e.target.value)}
                        placeholder="Field value"
                        maxLength={1024}
                        rows={2}
                      />
                      <label className="eb-inline-toggle">
                        <input type="checkbox" checked={f.inline} onChange={e => updateField(i, 'inline', e.target.checked)} className="eb-checkbox" />
                        <span>Inline</span>
                      </label>
                    </div>
                  </div>
                ))}

                {embed.fields.length < 25 && (
                  <button className="btn-secondary eb-add-field-btn" onClick={addField}>
                    <i className="fas fa-plus"></i> Add Field
                  </button>
                )}
              </div>
            )}
          </div>

          <div className="eb-send-section">
            <ChannelSelect channels={guildChannels} selected={channelId} onChange={setChannelId} />
            <button className="btn-primary eb-send-btn" onClick={handleSend} disabled={sending || !channelId}>
              <i className={sending ? 'fas fa-circle-notch fa-spin' : 'fas fa-paper-plane'}></i>
              {sending ? 'Sending...' : 'Send Embed'}
            </button>
          </div>

          {result && (
            <div className={`eb-result eb-result-${resultType}`}>
              <i className={resultType === 'success' ? 'fas fa-check-circle' : 'fas fa-exclamation-circle'}></i>
              {result}
            </div>
          )}
        </div>

        <div className="eb-preview-col">
          <div className="eb-preview-header">
            <i className="fas fa-eye"></i> LIVE PREVIEW
            <span className="eb-preview-hint">Updates in real-time</span>
          </div>
          <div className="eb-preview-area">
            <div className="eb-discord-chat">
              {content && (
                <div className="eb-discord-msg eb-text-msg">
                  <div className="eb-msg-avatar">
                    <div className="eb-avatar-placeholder">DT</div>
                  </div>
                  <div className="eb-msg-content">
                    <div className="eb-msg-header">
                      <span className="eb-msg-username">DTEMPEST Bot</span>
                      <span className="eb-msg-bot-tag">BOT</span>
                      <span className="eb-msg-timestamp">{previewTime}</span>
                    </div>
                    <div className="eb-text-content">{content}</div>
                  </div>
                </div>
              )}
              <EmbedPreview embed={embed} timestamp={previewTime} />
            </div>
          </div>
        </div>
      </div>

      {jsonModalOpen && (
        <JsonModal
          embed={embed}
          onClose={() => setJsonModalOpen(false)}
          onImport={e => setEmbed(e)}
        />
      )}
    </div>
  )
}
