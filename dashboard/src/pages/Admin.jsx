import { useState, useEffect, useCallback } from 'react';
import { useAuth } from '../hooks/AuthContext';
import { useApi } from '../hooks/useApi';

const FALLBACK_ADMIN_IDS = [1005571216679112775, 1336351686167629967];
const EVENT_TYPES = ['deposit', 'withdraw', 'sweep', 'tip'];

const api = async (path, method = 'GET', body = null) => {
  const opts = { method, credentials: 'include', headers: {} };
  if (body) {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(body);
  }
  const res = await fetch('/api/admin/' + path, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
};

const inputStyle = {
  width: '100%', padding: '10px 12px', background: 'var(--bg-input)',
  border: '1px solid var(--border-dim)', borderRadius: 8,
  color: 'var(--text-primary)', fontFamily: 'var(--font-mono)', fontSize: 13,
};
const labelStyle = { fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--text-dim)', display: 'block', marginBottom: 6, letterSpacing: 1 };

function Field({ label, children }) {
  return (
    <div>
      <label style={labelStyle}>{label}</label>
      {children}
    </div>
  );
}

function AdminGate({ children }) {
  const { user, authenticated, loading, login } = useAuth();
  if (loading) return (
    <div className="panel" style={{ textAlign: 'center', padding: '80px 20px', color: 'var(--text-dim)' }}>
      <i className="fas fa-circle-notch fa-spin" style={{ fontSize: 36, color: 'var(--cyan)', marginBottom: 16, display: 'block' }}></i>
      <span style={{ fontFamily: 'var(--font-mono)', fontSize: 13, letterSpacing: 2 }}>VERIFICANDO ACCESO DE ADMINISTRADOR...</span>
    </div>
  );

  if (!authenticated || !user?.user?.id) return (
    <div style={{ minHeight: '65vh', display: 'flex', alignItems: 'center', justifyContent: 'center', padding: '20px 0' }}>
      <div className="panel" style={{ maxWidth: 520, width: '100%', textAlign: 'center', padding: '54px 36px', position: 'relative', overflow: 'hidden' }}>
        <div style={{ width: 84, height: 84, margin: '0 auto 24px', borderRadius: 24, background: 'linear-gradient(135deg, rgba(88, 101, 242, 0.25), rgba(0, 240, 255, 0.15))', border: '1px solid rgba(88, 101, 242, 0.45)', display: 'flex', alignItems: 'center', justifyContent: 'center', boxShadow: '0 0 35px rgba(88, 101, 242, 0.35)', transform: 'translateZ(10px)' }}>
          <i className="fab fa-discord" style={{ fontSize: 42, color: '#5865f2', filter: 'drop-shadow(0 0 12px rgba(88, 101, 242, 0.7))' }}></i>
        </div>
        <h2 style={{ fontFamily: 'var(--font-display)', fontSize: 24, fontWeight: 900, letterSpacing: 2, color: '#fff', marginBottom: 10 }}>
          PANEL DE ADMINISTRACIÓN — ACCESO REQUERIDO
        </h2>
        <p style={{ color: 'var(--text-secondary)', fontSize: 14, lineHeight: 1.6, marginBottom: 32, maxWidth: 400, marginInline: 'auto' }}>
          Conecta tu cuenta administrativa de Discord para gestionar tokens, transacciones, eventos y métricas globales.
        </p>

        <button onClick={login} className="btn-discord" style={{ width: '100%', justifyContent: 'center', padding: '15px 28px', fontSize: 15 }}>
          <i className="fab fa-discord" style={{ fontSize: 18 }}></i> Iniciar Sesión con Discord
        </button>

        <div style={{ marginTop: 28, borderTop: '1px solid var(--border-dim)', paddingTop: 18 }}>
          <p style={{ fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--text-dim)', letterSpacing: 1.5 }}>
            <i className="fas fa-shield-halved" style={{ color: 'var(--cyan)', marginRight: 6 }}></i>
            PROTEGIDO MEDIANTE OAUTH2 & ROLES DE ADMIN
          </p>
        </div>
      </div>
    </div>
  );

  const uid = Number(user.user.id);
  const isAdmin = user.is_admin === true || FALLBACK_ADMIN_IDS.includes(uid);
  if (!isAdmin) return (
    <div style={{ minHeight: '65vh', display: 'flex', alignItems: 'center', justifyContent: 'center', padding: '20px 0' }}>
      <div className="panel" style={{ maxWidth: 520, width: '100%', textAlign: 'center', padding: '54px 36px', position: 'relative', overflow: 'hidden' }}>
        <div style={{ width: 84, height: 84, margin: '0 auto 24px', borderRadius: 24, background: 'rgba(255, 51, 85, 0.15)', border: '1px solid rgba(255, 51, 85, 0.4)', display: 'flex', alignItems: 'center', justifyContent: 'center', boxShadow: '0 0 35px rgba(255, 51, 85, 0.35)', transform: 'translateZ(10px)' }}>
          <i className="fas fa-user-lock" style={{ fontSize: 38, color: 'var(--red)', filter: 'drop-shadow(0 0 10px rgba(255, 51, 85, 0.6))' }}></i>
        </div>
        <h2 style={{ fontFamily: 'var(--font-display)', fontSize: 24, fontWeight: 900, letterSpacing: 2, color: '#fff', marginBottom: 10 }}>
          PERMISOS INSUFICIENTES
        </h2>
        <p style={{ color: 'var(--text-secondary)', fontSize: 14, lineHeight: 1.6, marginBottom: 20, maxWidth: 420, marginInline: 'auto' }}>
          Tu ID de Discord (<code style={{ color: 'var(--cyan)', fontFamily: 'var(--font-mono)' }}>{user.user.id}</code>) no tiene atribuciones de Administrador en la plataforma.
        </p>
      </div>
    </div>
  );
  return children;
}

function ResultBox({ title, result }) {
  if (!result) return null;
  return (
    <section style={{ marginTop: 24 }}>
      <div className="section-header">
        <div className="section-icon"><i className="fas fa-terminal"></i></div>
        <div className="section-title">RESULT</div>
        <div className="section-desc">{title}</div>
      </div>
      <div className="panel" style={{ background: 'var(--bg-dark)', border: '1px solid var(--border-dim)', fontFamily: 'var(--font-mono)', fontSize: 12, padding: 16, maxHeight: 300, overflow: 'auto' }}>
        <pre style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word', color: result.error ? 'var(--red)' : 'var(--emerald)' }}>
          {JSON.stringify(result, null, 2)}
        </pre>
      </div>
    </section>
  );
}

function Overview() {
  const { data: stats, loading: statsLoading } = useApi('/api/stats');
  const { data: mining } = useApi('/api/mining');
  const [action, setAction] = useState('');
  const [result, setResult] = useState(null);
  const [loading, setLoading] = useState(false);

  const handleAction = async (act) => {
    setAction(act);
    setLoading(true);
    setResult(null);
    try {
      const res = await fetch('/api/admin/' + act, { method: 'POST', headers: { 'Content-Type': 'application/json' }, credentials: 'include' });
      setResult(await res.json());
    } catch (e) { setResult({ error: e.message }); } finally { setLoading(false); }
  };

  const handleCustomAction = async (e) => {
    e.preventDefault();
    const formData = new FormData(e.target);
    const endpoint = formData.get('endpoint');
    const payload = {};
    for (const [key, value] of formData.entries()) if (key !== 'endpoint') payload[key] = value;
    setLoading(true);
    setResult(null);
    try {
      const res = await fetch('/api/admin/' + endpoint, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, credentials: 'include', body: JSON.stringify(payload),
      });
      setResult(await res.json());
    } catch (err) { setResult({ error: err.message }); } finally { setLoading(false); }
  };

  return (
    <>
      <div className="grid-2">
        <div className="panel">
          <div className="panel-title"><i className="fas fa-tachometer-alt"></i> BOT STATS</div>
          {stats && (
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
              {[
                { label: 'Total Users', value: stats.total_users?.toLocaleString() },
                { label: 'Total Transactions', value: stats.total_transactions?.toLocaleString() },
                { label: 'Total Blocks Mined', value: stats.total_blocks?.toLocaleString() },
                { label: 'Active Miners Today', value: stats.active_miners?.toLocaleString() },
                { label: 'NFT Verified', value: stats.nft_verified?.toLocaleString() },
                { label: 'DTEM Price', value: stats.dtem_price ? '$' + stats.dtem_price.toFixed(6) : 'N/A' },
              ].map((s, i) => (
                <div key={i} style={{ background: 'var(--bg-input)', border: '1px solid var(--border-dim)', borderRadius: 8, padding: 16 }}>
                  <div style={{ fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--text-dim)', letterSpacing: 1, marginBottom: 4 }}>{s.label}</div>
                  <div style={{ fontFamily: 'var(--font-display)', fontSize: 18, fontWeight: 800, color: 'var(--cyan)' }}>{s.value}</div>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="panel">
          <div className="panel-title"><i className="fas fa-hammer"></i> MINING STATS</div>
          {mining && (
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
              {[
                { label: 'Total Miners', value: mining.total_miners?.toLocaleString() },
                { label: 'Avg Streak', value: mining.avg_streak + 'd' },
                { label: 'Max Streak', value: mining.max_streak + 'd' },
                { label: 'Total Blocks', value: mining.total_blocks?.toLocaleString() },
              ].map((s, i) => (
                <div key={i} style={{ background: 'var(--bg-input)', border: '1px solid var(--border-dim)', borderRadius: 8, padding: 16 }}>
                  <div style={{ fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--text-dim)', letterSpacing: 1, marginBottom: 4 }}>{s.label}</div>
                  <div style={{ fontFamily: 'var(--font-display)', fontSize: 18, fontWeight: 800, color: 'var(--gold)' }}>{s.value}</div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      <section style={{ marginTop: 24 }}>
        <div className="section-header">
          <div className="section-icon" style={{ background: '#ffd70015', color: 'var(--gold)' }}><i className="fas fa-bolt"></i></div>
          <div className="section-title">ADMIN ACTIONS</div>
          <div className="section-desc">SYSTEM CONTROLS</div>
        </div>
        <div className="grid-2" style={{ gap: 16 }}>
          {[
            { id: 'reload_cogs', label: 'Reload All Cogs', desc: 'Hot reload all Discord bot cogs', icon: 'fas fa-sync', color: 'cyan' },
            { id: 'sync_commands', label: 'Sync Slash Commands', desc: 'Register slash commands with Discord', icon: 'fas fa-slash', color: 'cyan' },
            { id: 'update_prices', label: 'Force Price Update', desc: 'Fetch fresh prices from all APIs', icon: 'fas fa-coins', color: 'emerald' },
            { id: 'clear_cache', label: 'Clear Price Cache', desc: 'Reset cached token prices', icon: 'fas fa-trash', color: 'red' },
            { id: 'backup_db', label: 'Trigger DB Backup', desc: 'Create MongoDB backup snapshot', icon: 'fas fa-database', color: 'purple' },
            { id: 'health_check', label: 'Health Check', desc: 'Check all external API connections', icon: 'fas fa-heartbeat', color: 'magenta' },
            { id: 'broadcast', label: 'Broadcast Message', desc: 'Send announcement to all servers', icon: 'fas fa-bullhorn', color: 'orange' },
            { id: 'cleanup', label: 'Cleanup Old Data', desc: 'Remove expired airdrops, old txs', icon: 'fas fa-broom', color: 'red' },
          ].map(btn => (
            <button key={btn.id} onClick={() => handleAction(btn.id)} disabled={loading} className="btn-secondary"
              style={{ padding: 16, textAlign: 'left', gap: 12, display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
                <div className="stat-icon" style={{ width: 40, height: 40, background: 'var(--' + btn.color + '-glow)', color: 'var(--' + btn.color + ')' }}>
                  <i className={btn.icon}></i>
                </div>
                <div>
                  <div style={{ fontFamily: 'var(--font-display)', fontSize: 13, fontWeight: 700, color: 'var(--text-primary)' }}>{btn.label}</div>
                  <div style={{ fontFamily: 'var(--font-mono)', fontSize: 9, color: 'var(--text-dim)' }}>{btn.desc}</div>
                </div>
              </div>
              {loading && action === btn.id && <i className="fas fa-circle-notch fa-spin" style={{ color: 'var(--cyan)' }}></i>}
            </button>
          ))}
        </div>
      </section>

      <ResultBox title={action.toUpperCase()} result={result} />

      <section style={{ marginTop: 24 }}>
        <div className="section-header">
          <div className="section-icon" style={{ background: '#a855f715', color: 'var(--purple)' }}><i className="fas fa-code"></i></div>
          <div className="section-title">CUSTOM API CALL</div>
          <div className="section-desc">DIRECT ENDPOINT ACCESS</div>
        </div>
        <div className="panel">
          <form onSubmit={handleCustomAction} style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16 }}>
              <Field label="ENDPOINT">
                <input name="endpoint" placeholder="e.g., reload_cogs, tokens, webhooks" style={inputStyle} required />
              </Field>
              <Field label="METHOD">
                <select name="method" style={{ ...inputStyle, fontFamily: 'var(--font-body)' }}>
                  <option value="POST">POST</option>
                  <option value="GET">GET</option>
                  <option value="DELETE">DELETE</option>
                </select>
              </Field>
            </div>
            <Field label="PAYLOAD (JSON)">
              <textarea name="payload" placeholder='{"key": "value"}' rows={4} style={{ ...inputStyle, resize: 'vertical' }} />
            </Field>
            <button type="submit" disabled={loading} className="btn-primary" style={{ width: 'fit-content' }}>
              <i className="fas fa-paper-plane" style={{ marginRight: 8 }}></i> EXECUTE
            </button>
          </form>
        </div>
      </section>
    </>
  );
}

function TokenForm({ initial, onSave, onCancel }) {
  const [form, setForm] = useState(initial || { symbol: '', name: '', emoji: '🪙', blockchain: 'wax', precision: 8, contract: '', coingecko_id: '', price_usd: '' });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  const set = (k) => (e) => setForm(f => ({ ...f, [k]: e.target.value }));

  const submit = async (e) => {
    e.preventDefault();
    setSaving(true);
    setError('');
    try { await onSave(form); } catch (err) { setError(err.message); } finally { setSaving(false); }
  };

  return (
    <form onSubmit={submit} className="panel" style={{ display: 'flex', flexDirection: 'column', gap: 12, marginTop: 16 }}>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(180px,1fr))', gap: 12 }}>
        <Field label="SYMBOL"><input value={form.symbol} onChange={set('symbol')} style={inputStyle} required /></Field>
        <Field label="NAME"><input value={form.name} onChange={set('name')} style={inputStyle} /></Field>
        <Field label="EMOJI"><input value={form.emoji} onChange={set('emoji')} style={inputStyle} /></Field>
        <Field label="BLOCKCHAIN">
          <select value={form.blockchain} onChange={set('blockchain')} style={{ ...inputStyle, fontFamily: 'var(--font-body)' }}>
            {['wax', 'polygon', 'bnb', 'base', 'base-sepolia', 'ethereum', 'banano'].map(c => <option key={c} value={c}>{c}</option>)}
          </select>
        </Field>
        <Field label="PRECISION"><input type="number" min="0" max="18" value={form.precision} onChange={set('precision')} style={inputStyle} /></Field>
        <Field label="CONTRACT (slug/address)"><input value={form.contract || ''} onChange={set('contract')} style={inputStyle} placeholder="e.g., dtem-tempestgame1" /></Field>
        <Field label="COINGECKO ID"><input value={form.coingecko_id || ''} onChange={set('coingecko_id')} style={inputStyle} /></Field>
        <Field label="PRICE USD (override)"><input value={form.price_usd || ''} onChange={set('price_usd')} style={inputStyle} /></Field>
      </div>
      {error && <div style={{ color: 'var(--red)', fontFamily: 'var(--font-mono)', fontSize: 12 }}>{error}</div>}
      <div style={{ display: 'flex', gap: 12 }}>
        <button type="submit" disabled={saving} className="btn-primary" style={{ width: 'fit-content' }}>
          <i className="fas fa-save" style={{ marginRight: 8 }}></i> {initial ? 'SAVE CHANGES' : 'CREATE TOKEN'}
        </button>
        {onCancel && <button type="button" onClick={onCancel} className="btn-secondary"><i className="fas fa-times" style={{ marginRight: 8 }}></i> CANCEL</button>}
      </div>
    </form>
  );
}

function TokensManager() {
  const [tokens, setTokens] = useState([]);
  const [loading, setLoading] = useState(true);
  const [editing, setEditing] = useState(null);
  const [creating, setCreating] = useState(false);
  const [msg, setMsg] = useState(null);

  const load = useCallback(async () => {
    setLoading(true);
    try { const d = await api('tokens'); setTokens(d.tokens || []); } catch (e) { setMsg({ error: e.message }); }
    finally { setLoading(false); }
  }, []);

  useEffect(() => { load(); }, [load]);

  const createToken = async (form) => {
    const body = { ...form };
    if (form.contract_address) body.contract_address = form.contract_address;
    if (form.contract) body.contract = form.contract;
    await api('tokens', 'POST', body);
    setCreating(false);
    setMsg({ status: 'ok', message: 'Token created. Note: the bot reloads tokens on startup.' });
    load();
  };

  const updateToken = async (form) => {
    await api('tokens/' + form._id, 'PUT', form);
    setEditing(null);
    setMsg({ status: 'ok', message: 'Token updated.' });
    load();
  };

  const deleteToken = async (t) => {
    if (!window.confirm(`Delete token ${t.symbol} (${t.blockchain})?`)) return;
    await api('tokens/' + t._id, 'DELETE');
    setMsg({ status: 'ok', message: 'Token deleted.' });
    load();
  };

  return (
    <section>
      <div className="section-header">
        <div className="section-icon" style={{ background: '#00bfff15', color: 'var(--cyan)' }}><i className="fas fa-coins"></i></div>
        <div className="section-title">TOKENS</div>
        <div className="section-desc">MANAGE SUPPORTED TOKENS</div>
      </div>

      <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: 12 }}>
        <button className="btn-primary" onClick={() => setCreating(c => !c)}>
          <i className="fas fa-plus" style={{ marginRight: 8 }}></i> NEW TOKEN
        </button>
      </div>
      {creating && <TokenForm onSave={createToken} onCancel={() => setCreating(false)} />}

      {msg && <div style={{ margin: '12px 0', padding: 12, borderRadius: 8, background: 'var(--bg-input)', border: '1px solid var(--border-dim)', color: msg.error ? 'var(--red)' : 'var(--emerald)', fontFamily: 'var(--font-mono)', fontSize: 12 }}>
        {msg.error || msg.message}
      </div>}

      <div className="panel" style={{ padding: 0, overflow: 'hidden' }}>
        {loading ? (
          <div style={{ textAlign: 'center', padding: 40, color: 'var(--text-dim)' }}><i className="fas fa-circle-notch fa-spin"></i> Loading tokens...</div>
        ) : (
          <div style={{ overflowX: 'auto' }}>
            <table className="explore-table" style={{ minWidth: 720 }}>
              <thead>
                <tr><th>Symbol</th><th>Name</th><th>Chain</th><th>Prec</th><th>Contract</th><th>Actions</th></tr>
              </thead>
              <tbody>
                {tokens.map(t => (
                  <tr key={t._id} className="explore-row">
                    <td className="explore-cell">{t.emoji || ''} <b>{t.symbol}</b></td>
                    <td className="explore-cell">{t.name}</td>
                    <td className="explore-cell">{t.blockchain}</td>
                    <td className="explore-cell">{t.precision}</td>
                    <td className="explore-cell mono-xs">{t.contract || t.contract_address || '—'}</td>
                    <td className="explore-cell">
                      <button className="copy-btn" title="Edit" onClick={() => { setEditing(t); setCreating(false); }}>
                        <i className="fas fa-pen"></i>
                      </button>
                      <button className="copy-btn" title="Delete" onClick={() => deleteToken(t)} style={{ marginLeft: 6 }}>
                        <i className="fas fa-trash" style={{ color: 'var(--red)' }}></i>
                      </button>
                    </td>
                  </tr>
                ))}
                {tokens.length === 0 && (
                  <tr><td colSpan={6} style={{ textAlign: 'center', padding: 24, color: 'var(--text-dim)' }}>No tokens configured</td></tr>
                )}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {editing && (
        <div style={{ marginTop: 16 }}>
          <div className="section-header">
            <div className="section-icon" style={{ background: '#ffd70015', color: 'var(--gold)' }}><i className="fas fa-pen"></i></div>
            <div className="section-title">EDIT {editing.symbol}</div>
            <div className="section-desc">UPDATE TOKEN</div>
          </div>
          <TokenForm initial={editing} onSave={updateToken} onCancel={() => setEditing(null)} />
        </div>
      )}
    </section>
  );
}

function ScamReportsManager() {
  const [status, setStatus] = useState('pending');
  const [reports, setReports] = useState([]);
  const [loading, setLoading] = useState(true);
  const [msg, setMsg] = useState(null);

  const load = useCallback(async (s) => {
    setLoading(true);
    try { const d = await api('scam-reports?status=' + s); setReports(d.reports || []); }
    catch (e) { setMsg({ error: e.message }); }
    finally { setLoading(false); }
  }, []);

  useEffect(() => { load(status); }, [status, load]);

  const approve = async (r) => {
    if (!window.confirm(`Publish report #${r.report_id} against ${r.target_name} on the public site?`)) return;
    try { await api(`scam-reports/${r.report_id}/approve`, 'POST'); setMsg({ status: 'ok', message: `Report #${r.report_id} approved and published.` }); load(status); }
    catch (e) { setMsg({ error: e.message }); }
  };

  const reject = async (r) => {
    try { await api(`scam-reports/${r.report_id}/reject`, 'POST'); setMsg({ status: 'ok', message: `Report #${r.report_id} rejected.` }); load(status); }
    catch (e) { setMsg({ error: e.message }); }
  };

  const remove = async (r) => {
    if (!window.confirm(`Permanently delete report #${r.report_id}? This also unpublishes it from the site if it was approved.`)) return;
    try { await api(`scam-reports/${r.report_id}`, 'DELETE'); setMsg({ status: 'ok', message: `Report #${r.report_id} deleted.` }); load(status); }
    catch (e) { setMsg({ error: e.message }); }
  };

  return (
    <section>
      <div className="section-header">
        <div className="section-icon" style={{ background: '#ff335515', color: 'var(--red)' }}><i className="fas fa-flag"></i></div>
        <div className="section-title">SCAM REPORTS</div>
        <div className="section-desc">REVIEW BEFORE PUBLISHING TO THE PUBLIC SCAMMER LIST</div>
      </div>

      <div className="explore-tabs" style={{ marginBottom: 12 }}>
        {['pending', 'approved', 'rejected', 'all'].map(s => (
          <button key={s} className={`explore-tab${status === s ? ' active' : ''}`} onClick={() => setStatus(s)}>
            {s.charAt(0).toUpperCase() + s.slice(1)}
          </button>
        ))}
      </div>

      {msg && <div style={{ margin: '12px 0', padding: 12, borderRadius: 8, background: 'var(--bg-input)', border: '1px solid var(--border-dim)', color: msg.error ? 'var(--red)' : 'var(--emerald)', fontFamily: 'var(--font-mono)', fontSize: 12 }}>
        {msg.error || msg.message}
      </div>}

      <div className="panel" style={{ padding: 0, overflow: 'hidden' }}>
        {loading ? (
          <div style={{ textAlign: 'center', padding: 40, color: 'var(--text-dim)' }}><i className="fas fa-circle-notch fa-spin"></i> Loading reports...</div>
        ) : (
          <div style={{ overflowX: 'auto' }}>
            <table className="explore-table" style={{ minWidth: 900 }}>
              <thead>
                <tr><th>ID</th><th>Target</th><th>Reason</th><th>Reporter</th><th>Status</th><th>Actions</th></tr>
              </thead>
              <tbody>
                {reports.map(r => (
                  <tr key={r.report_id} className="explore-row">
                    <td className="explore-cell">#{r.report_id}</td>
                    <td className="explore-cell">
                      <b>{r.target_name}</b>
                      <div style={{ fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--text-dim)' }}>{r.target_id}</div>
                    </td>
                    <td className="explore-cell" style={{ maxWidth: 320 }}>{r.reason}</td>
                    <td className="explore-cell">
                      {r.reporter_name}
                      <div style={{ fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--text-dim)' }}>{r.reporter_id}</div>
                    </td>
                    <td className="explore-cell">
                      {(() => {
                        // Raw hex (not var(--x)) — the hex alpha suffix below
                        // only works on a literal hex string, not a var() call.
                        const color = r.status === 'approved' ? '#7fe0b4' : r.status === 'rejected' ? '#f0787f' : '#e6c17a';
                        return (
                          <span style={{
                            fontSize: 11, fontWeight: 700, textTransform: 'uppercase', padding: '3px 8px', borderRadius: 999,
                            color, border: `1px solid ${color}55`, background: `${color}15`,
                          }}>
                            {r.status}
                          </span>
                        );
                      })()}
                    </td>
                    <td className="explore-cell">
                      {r.status === 'pending' && (
                        <>
                          <button className="copy-btn" title="Approve & publish" onClick={() => approve(r)}>
                            <i className="fas fa-check" style={{ color: 'var(--emerald)' }}></i>
                          </button>
                          <button className="copy-btn" title="Reject" onClick={() => reject(r)} style={{ marginLeft: 6 }}>
                            <i className="fas fa-xmark" style={{ color: 'var(--red)' }}></i>
                          </button>
                        </>
                      )}
                      <button className="copy-btn" title="Delete" onClick={() => remove(r)} style={{ marginLeft: 6 }}>
                        <i className="fas fa-trash" style={{ color: 'var(--red)' }}></i>
                      </button>
                    </td>
                  </tr>
                ))}
                {reports.length === 0 && (
                  <tr><td colSpan={6} style={{ textAlign: 'center', padding: 24, color: 'var(--text-dim)' }}>No {status === 'all' ? '' : status} reports</td></tr>
                )}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );
}

function ChangelogForm({ initial, onSave, onCancel }) {
  const [form, setForm] = useState(initial || { title: '', description: '', tag: '' });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  const set = (k) => (e) => setForm(f => ({ ...f, [k]: e.target.value }));

  const submit = async (e) => {
    e.preventDefault();
    setSaving(true);
    setError('');
    try { await onSave(form); } catch (err) { setError(err.message); } finally { setSaving(false); }
  };

  return (
    <form onSubmit={submit} className="panel" style={{ display: 'flex', flexDirection: 'column', gap: 12, marginTop: 16 }}>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(180px,1fr))', gap: 12 }}>
        <Field label="TITLE"><input value={form.title} onChange={set('title')} style={inputStyle} maxLength={256} required /></Field>
        <Field label="TAG (optional)">
          <select value={form.tag || ''} onChange={set('tag')} style={{ ...inputStyle, fontFamily: 'var(--font-body)' }}>
            <option value="">None</option>
            {['Feature', 'Bugfix', 'Update', 'Security', 'Removed'].map(t => <option key={t} value={t}>{t}</option>)}
          </select>
        </Field>
      </div>
      <Field label="DESCRIPTION">
        <textarea value={form.description} onChange={set('description')} rows={4} maxLength={2000} style={{ ...inputStyle, resize: 'vertical' }} required />
      </Field>
      {error && <div style={{ color: 'var(--red)', fontFamily: 'var(--font-mono)', fontSize: 12 }}>{error}</div>}
      <div style={{ display: 'flex', gap: 12 }}>
        <button type="submit" disabled={saving} className="btn-primary" style={{ width: 'fit-content' }}>
          <i className="fas fa-save" style={{ marginRight: 8 }}></i> {initial ? 'SAVE CHANGES' : 'ADD ENTRY'}
        </button>
        {onCancel && <button type="button" onClick={onCancel} className="btn-secondary"><i className="fas fa-times" style={{ marginRight: 8 }}></i> CANCEL</button>}
      </div>
    </form>
  );
}

function ChangelogManager() {
  const [entries, setEntries] = useState([]);
  const [loading, setLoading] = useState(true);
  const [editing, setEditing] = useState(null);
  const [creating, setCreating] = useState(false);
  const [msg, setMsg] = useState(null);

  const load = useCallback(async () => {
    setLoading(true);
    try { const d = await api('changelog'); setEntries(d.entries || []); } catch (e) { setMsg({ error: e.message }); }
    finally { setLoading(false); }
  }, []);

  useEffect(() => { load(); }, [load]);

  const createEntry = async (form) => {
    await api('changelog', 'POST', form);
    setCreating(false);
    setMsg({ status: 'ok', message: 'Changelog entry added.' });
    load();
  };

  const updateEntry = async (form) => {
    await api('changelog/' + form.entry_id, 'PUT', form);
    setEditing(null);
    setMsg({ status: 'ok', message: 'Changelog entry updated.' });
    load();
  };

  const deleteEntry = async (e) => {
    if (!window.confirm(`Delete entry #${e.entry_id} — "${e.title}"?`)) return;
    await api('changelog/' + e.entry_id, 'DELETE');
    setMsg({ status: 'ok', message: 'Changelog entry deleted.' });
    load();
  };

  return (
    <section>
      <div className="section-header">
        <div className="section-icon" style={{ background: '#00bfff15', color: 'var(--cyan)' }}><i className="fas fa-clipboard-list"></i></div>
        <div className="section-title">CHANGELOG</div>
        <div className="section-desc">MANAGE PUBLIC CHANGELOG ENTRIES</div>
      </div>

      <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: 12 }}>
        <button className="btn-primary" onClick={() => { setCreating(c => !c); setEditing(null); }}>
          <i className="fas fa-plus" style={{ marginRight: 8 }}></i> NEW ENTRY
        </button>
      </div>
      {creating && <ChangelogForm onSave={createEntry} onCancel={() => setCreating(false)} />}

      {msg && <div style={{ margin: '12px 0', padding: 12, borderRadius: 8, background: 'var(--bg-input)', border: '1px solid var(--border-dim)', color: msg.error ? 'var(--red)' : 'var(--emerald)', fontFamily: 'var(--font-mono)', fontSize: 12 }}>
        {msg.error || msg.message}
      </div>}

      <div className="panel" style={{ padding: 0, overflow: 'hidden' }}>
        {loading ? (
          <div style={{ textAlign: 'center', padding: 40, color: 'var(--text-dim)' }}><i className="fas fa-circle-notch fa-spin"></i> Loading changelog...</div>
        ) : (
          <div style={{ overflowX: 'auto' }}>
            <table className="explore-table" style={{ minWidth: 720 }}>
              <thead>
                <tr><th>ID</th><th>Title</th><th>Tag</th><th>Date</th><th>Author</th><th>Actions</th></tr>
              </thead>
              <tbody>
                {entries.map(e => (
                  <tr key={e.entry_id} className="explore-row">
                    <td className="explore-cell">#{e.entry_id}</td>
                    <td className="explore-cell"><b>{e.title}</b></td>
                    <td className="explore-cell">{e.tag || '—'}</td>
                    <td className="explore-cell mono-xs">{e.date}</td>
                    <td className="explore-cell">{e.author_name || '—'}</td>
                    <td className="explore-cell">
                      <button className="copy-btn" title="Edit" onClick={() => { setEditing(e); setCreating(false); }}>
                        <i className="fas fa-pen"></i>
                      </button>
                      <button className="copy-btn" title="Delete" onClick={() => deleteEntry(e)} style={{ marginLeft: 6 }}>
                        <i className="fas fa-trash" style={{ color: 'var(--red)' }}></i>
                      </button>
                    </td>
                  </tr>
                ))}
                {entries.length === 0 && (
                  <tr><td colSpan={6} style={{ textAlign: 'center', padding: 24, color: 'var(--text-dim)' }}>No changelog entries yet</td></tr>
                )}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {editing && (
        <div style={{ marginTop: 16 }}>
          <div className="section-header">
            <div className="section-icon" style={{ background: '#ffd70015', color: 'var(--gold)' }}><i className="fas fa-pen"></i></div>
            <div className="section-title">EDIT #{editing.entry_id}</div>
            <div className="section-desc">UPDATE ENTRY</div>
          </div>
          <ChangelogForm initial={editing} onSave={updateEntry} onCancel={() => setEditing(null)} />
        </div>
      )}
    </section>
  );
}

function AirdropsManager() {
  const [airdrops, setAirdrops] = useState([]);
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState({ token: '', amount: '', description: '', status: 'active' });
  const [msg, setMsg] = useState(null);

  const load = useCallback(async () => {
    setLoading(true);
    try { const d = await api('airdrops'); setAirdrops(d.airdrops || []); } catch (e) { setMsg({ error: e.message }); }
    finally { setLoading(false); }
  }, []);

  useEffect(() => { load(); }, [load]);

  const set = (k) => (e) => setForm(f => ({ ...f, [k]: e.target.value }));

  const submit = async (e) => {
    e.preventDefault();
    try {
      await api('airdrops', 'POST', { token: form.token, amount: parseFloat(form.amount), description: form.description, status: form.status });
      setForm({ token: '', amount: '', description: '', status: 'active' });
      setCreating(false);
      setMsg({ status: 'ok', message: 'Airdrop created.' });
      load();
    } catch (err) { setMsg({ error: err.message }); }
  };

  const setStatus = async (a, status) => {
    await api('airdrops/' + a._id, 'PUT', { status });
    setMsg({ status: 'ok', message: `Airdrop marked ${status}.` });
    load();
  };

  const remove = async (a) => {
    if (!window.confirm('Delete this airdrop?')) return;
    await api('airdrops/' + a._id, 'DELETE');
    setMsg({ status: 'ok', message: 'Airdrop deleted.' });
    load();
  };

  return (
    <section>
      <div className="section-header">
        <div className="section-icon" style={{ background: '#00ff8815', color: 'var(--emerald)' }}><i className="fas fa-box-open"></i></div>
        <div className="section-title">AIRDROP</div>
        <div className="section-desc">MANAGE AIRDROPS</div>
      </div>

      <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: 12 }}>
        <button className="btn-primary" onClick={() => setCreating(c => !c)}>
          <i className="fas fa-plus" style={{ marginRight: 8 }}></i> NEW AIRDROP
        </button>
      </div>

      {creating && (
        <form onSubmit={submit} className="panel" style={{ display: 'flex', flexDirection: 'column', gap: 12, marginTop: 16 }}>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(160px,1fr))', gap: 12 }}>
            <Field label="TOKEN"><input value={form.token} onChange={set('token')} style={inputStyle} placeholder="DTEM" required /></Field>
            <Field label="AMOUNT"><input type="number" step="any" value={form.amount} onChange={set('amount')} style={inputStyle} placeholder="100" required /></Field>
            <Field label="STATUS">
              <select value={form.status} onChange={set('status')} style={{ ...inputStyle, fontFamily: 'var(--font-body)' }}>
                <option value="active">active</option><option value="paused">paused</option><option value="ended">ended</option>
              </select>
            </Field>
            <Field label="DESCRIPTION"><input value={form.description} onChange={set('description')} style={inputStyle} /></Field>
          </div>
          <button type="submit" className="btn-primary" style={{ width: 'fit-content' }}><i className="fas fa-save" style={{ marginRight: 8 }}></i> CREATE</button>
        </form>
      )}

      {msg && <div style={{ margin: '12px 0', padding: 12, borderRadius: 8, background: 'var(--bg-input)', border: '1px solid var(--border-dim)', color: msg.error ? 'var(--red)' : 'var(--emerald)', fontFamily: 'var(--font-mono)', fontSize: 12 }}>
        {msg.error || msg.message}
      </div>}

      <div className="panel" style={{ padding: 0, overflow: 'hidden' }}>
        {loading ? (
          <div style={{ textAlign: 'center', padding: 40, color: 'var(--text-dim)' }}><i className="fas fa-circle-notch fa-spin"></i> Loading airdrops...</div>
        ) : (
          <div style={{ overflowX: 'auto' }}>
            <table className="explore-table" style={{ minWidth: 720 }}>
              <thead><tr><th>Token</th><th>Amount</th><th>Status</th><th>Participants</th><th>Created</th><th>Actions</th></tr></thead>
              <tbody>
                {airdrops.map(a => (
                  <tr key={a._id} className="explore-row">
                    <td className="explore-cell"><b>{a.token}</b></td>
                    <td className="explore-cell">{Number(a.amount || 0).toLocaleString()}</td>
                    <td className="explore-cell">
                      <span className={`tx-badge ${a.status === 'active' ? 'tip' : a.status === 'paused' ? 'boost' : 'unknown'}`}>{String(a.status || 'active').toUpperCase()}</span>
                    </td>
                    <td className="explore-cell">{(a.participants || []).length}</td>
                    <td className="explore-cell">{a.created_at ? String(a.created_at).slice(0, 16).replace('T', ' ') : '—'}</td>
                    <td className="explore-cell">
                      <button className="copy-btn" title="Mark active" onClick={() => setStatus(a, 'active')}><i className="fas fa-play" style={{ color: 'var(--emerald)' }}></i></button>
                      <button className="copy-btn" title="Pause" onClick={() => setStatus(a, 'paused')} style={{ marginLeft: 6 }}><i className="fas fa-pause"></i></button>
                      <button className="copy-btn" title="End" onClick={() => setStatus(a, 'ended')} style={{ marginLeft: 6 }}><i className="fas fa-stop" style={{ color: 'var(--gold)' }}></i></button>
                      <button className="copy-btn" title="Delete" onClick={() => remove(a)} style={{ marginLeft: 6 }}><i className="fas fa-trash" style={{ color: 'var(--red)' }}></i></button>
                    </td>
                  </tr>
                ))}
                {airdrops.length === 0 && <tr><td colSpan={6} style={{ textAlign: 'center', padding: 24, color: 'var(--text-dim)' }}>No airdrops configured</td></tr>}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );
}

const DEFAULT_RAIN_FORM = {
  channel_id: '', token: '', amount_per_event: '', winners_count: 1,
  window_minutes: 10, interval_minutes: 60, notify_role_id: '',
  reminder_enabled: false, reminder_minutes_before: '',
};

function fmtMinutes(m) {
  m = Number(m) || 0;
  if (m % 1440 === 0) return `${m / 1440}d`;
  if (m % 60 === 0) return `${m / 60}h`;
  return `${m}m`;
}

function RainSchedulesManager() {
  const [guilds, setGuilds] = useState([]);
  const [guildId, setGuildId] = useState('');
  const [channels, setChannels] = useState([]);
  const [roles, setRoles] = useState([]);
  const [tokens, setTokens] = useState([]);
  const [schedules, setSchedules] = useState([]);
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState(DEFAULT_RAIN_FORM);
  const [msg, setMsg] = useState(null);

  useEffect(() => {
    (async () => {
      try {
        const [g, t] = await Promise.all([api('rain_schedules/guilds'), api('tokens')]);
        setGuilds(g.guilds || []);
        setTokens(t.tokens || []);
        if ((g.guilds || []).length) setGuildId(g.guilds[0].id);
      } catch (e) { setMsg({ error: e.message }); }
    })();
  }, []);

  const loadGuildData = useCallback(async () => {
    if (!guildId) return;
    setLoading(true);
    try {
      const [ch, rl, sc] = await Promise.all([
        api(`rain_schedules/channels?guild_id=${guildId}`),
        api(`rain_schedules/roles?guild_id=${guildId}`),
        api(`rain_schedules?guild_id=${guildId}`),
      ]);
      setChannels(ch.channels || []);
      setRoles(rl.roles || []);
      setSchedules(sc.schedules || []);
    } catch (e) { setMsg({ error: e.message }); }
    finally { setLoading(false); }
  }, [guildId]);

  useEffect(() => { loadGuildData(); }, [loadGuildData]);

  const set = (k) => (e) => {
    const v = e.target.type === 'checkbox' ? e.target.checked : e.target.value;
    setForm(f => ({ ...f, [k]: v }));
  };

  const submit = async (e) => {
    e.preventDefault();
    try {
      const body = {
        guild_id: guildId,
        channel_id: form.channel_id,
        token: form.token,
        amount_per_event: parseFloat(form.amount_per_event),
        winners_count: parseInt(form.winners_count, 10),
        window_minutes: parseInt(form.window_minutes, 10),
        interval_minutes: parseInt(form.interval_minutes, 10),
        notify_role_id: form.notify_role_id || null,
        reminder_enabled: form.reminder_enabled,
        reminder_minutes_before: form.reminder_enabled ? parseInt(form.reminder_minutes_before, 10) : null,
      };
      await api('rain_schedules', 'POST', body);
      setForm(DEFAULT_RAIN_FORM);
      setCreating(false);
      setMsg({ status: 'ok', message: 'Rain schedule created — first round starts within 30s.' });
      loadGuildData();
    } catch (err) { setMsg({ error: err.message }); }
  };

  const toggleActive = async (s) => {
    await api('rain_schedules/' + s.id, 'PUT', { active: !s.active });
    setMsg({ status: 'ok', message: s.active ? 'Schedule paused.' : 'Schedule resumed.' });
    loadGuildData();
  };

  const remove = async (s) => {
    if (!window.confirm('Cancel and delete this rain schedule?')) return;
    await api('rain_schedules/' + s.id, 'DELETE');
    setMsg({ status: 'ok', message: 'Rain schedule deleted.' });
    loadGuildData();
  };

  return (
    <section>
      <div className="section-header">
        <div className="section-icon" style={{ background: '#00d4ff15', color: 'var(--cyan)' }}><i className="fas fa-cloud-showers-heavy"></i></div>
        <div className="section-title">RAIN SCHEDULES</div>
        <div className="section-desc">RECURRING ACTIVITY REWARDS</div>
      </div>

      <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', alignItems: 'flex-end', marginBottom: 16 }}>
        <div style={{ minWidth: 220 }}>
          <Field label="SERVER">
            <select value={guildId} onChange={e => setGuildId(e.target.value)} style={{ ...inputStyle, fontFamily: 'var(--font-body)' }}>
              {guilds.map(g => <option key={g.id} value={g.id}>{g.name}</option>)}
            </select>
          </Field>
        </div>
        <button className="btn-primary" onClick={() => setCreating(c => !c)} disabled={!guildId}>
          <i className="fas fa-plus" style={{ marginRight: 8 }}></i> NEW RAIN SCHEDULE
        </button>
      </div>

      {creating && (
        <form onSubmit={submit} className="panel" style={{ display: 'flex', flexDirection: 'column', gap: 14, marginTop: 16 }}>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(180px,1fr))', gap: 12 }}>
            <Field label="CHANNEL">
              <select value={form.channel_id} onChange={set('channel_id')} style={{ ...inputStyle, fontFamily: 'var(--font-body)' }} required>
                <option value="">Select a channel...</option>
                {channels.map(c => <option key={c.id} value={c.id}>#{c.name}</option>)}
              </select>
            </Field>
            <Field label="TOKEN">
              <select value={form.token} onChange={set('token')} style={{ ...inputStyle, fontFamily: 'var(--font-body)' }} required>
                <option value="">Select a token...</option>
                {tokens.map(t => <option key={t.symbol} value={t.symbol}>{t.symbol}</option>)}
              </select>
            </Field>
            <Field label="POOL PER ROUND"><input type="number" step="any" value={form.amount_per_event} onChange={set('amount_per_event')} style={inputStyle} placeholder="100" required /></Field>
            <Field label="WINNERS (1-10)"><input type="number" min="1" max="10" value={form.winners_count} onChange={set('winners_count')} style={inputStyle} required /></Field>
            <Field label="ACTIVITY WINDOW (min)"><input type="number" min="1" max="120" value={form.window_minutes} onChange={set('window_minutes')} style={inputStyle} required /></Field>
            <Field label="REPEATS EVERY (min)"><input type="number" min="5" max="10080" value={form.interval_minutes} onChange={set('interval_minutes')} style={inputStyle} required /></Field>
            <Field label="NOTIFY ROLE (optional)">
              <select value={form.notify_role_id} onChange={set('notify_role_id')} style={{ ...inputStyle, fontFamily: 'var(--font-body)' }}>
                <option value="">No role ping</option>
                {roles.map(r => <option key={r.id} value={r.id}>@{r.name}</option>)}
              </select>
            </Field>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <input type="checkbox" id="rs-reminder" checked={form.reminder_enabled} onChange={set('reminder_enabled')} style={{ width: 16, height: 16 }} />
            <label htmlFor="rs-reminder" style={{ fontSize: 13, color: 'var(--text-secondary)' }}>Send a reminder before each round ends</label>
            {form.reminder_enabled && (
              <input
                type="number" min="1" max={form.window_minutes || 120}
                value={form.reminder_minutes_before} onChange={set('reminder_minutes_before')}
                style={{ ...inputStyle, width: 90 }} placeholder="min before" required
              />
            )}
          </div>

          <button type="submit" className="btn-primary" style={{ width: 'fit-content' }}><i className="fas fa-save" style={{ marginRight: 8 }}></i> CREATE SCHEDULE</button>
        </form>
      )}

      {msg && <div style={{ margin: '12px 0', padding: 12, borderRadius: 8, background: 'var(--bg-input)', border: '1px solid var(--border-dim)', color: msg.error ? 'var(--red)' : 'var(--emerald)', fontFamily: 'var(--font-mono)', fontSize: 12 }}>
        {msg.error || msg.message}
      </div>}

      <div className="panel" style={{ padding: 0, overflow: 'hidden' }}>
        {loading ? (
          <div style={{ textAlign: 'center', padding: 40, color: 'var(--text-dim)' }}><i className="fas fa-circle-notch fa-spin"></i> Loading schedules...</div>
        ) : (
          <div style={{ overflowX: 'auto' }}>
            <table className="explore-table" style={{ minWidth: 900 }}>
              <thead><tr><th>Channel</th><th>Pool / Round</th><th>Winners</th><th>Window</th><th>Repeats</th><th>Role</th><th>Reminder</th><th>Status</th><th>Runs</th><th>Actions</th></tr></thead>
              <tbody>
                {schedules.map(s => {
                  const channel = channels.find(c => c.id === s.channel_id);
                  const role = roles.find(r => r.id === s.notify_role_id);
                  return (
                    <tr key={s.id} className="explore-row">
                      <td className="explore-cell">{channel ? `#${channel.name}` : s.channel_id}</td>
                      <td className="explore-cell"><b>{s.amount_per_event}</b> {s.token_symbol}</td>
                      <td className="explore-cell">top {s.winners_count}</td>
                      <td className="explore-cell">{fmtMinutes(s.window_minutes)}</td>
                      <td className="explore-cell">{fmtMinutes(s.interval_minutes)}</td>
                      <td className="explore-cell">{role ? `@${role.name}` : '—'}</td>
                      <td className="explore-cell">{s.reminder_enabled ? `${s.reminder_minutes_before}m before` : '—'}</td>
                      <td className="explore-cell">
                        <span className={`tx-badge ${s.active ? 'tip' : 'unknown'}`}>{s.active ? 'ACTIVE' : 'PAUSED'}</span>
                      </td>
                      <td className="explore-cell">{s.total_events_run || 0}</td>
                      <td className="explore-cell">
                        <button className="copy-btn" title={s.active ? 'Pause' : 'Resume'} onClick={() => toggleActive(s)}>
                          <i className={`fas ${s.active ? 'fa-pause' : 'fa-play'}`} style={{ color: s.active ? 'var(--gold)' : 'var(--emerald)' }}></i>
                        </button>
                        <button className="copy-btn" title="Delete" onClick={() => remove(s)} style={{ marginLeft: 6 }}><i className="fas fa-trash" style={{ color: 'var(--red)' }}></i></button>
                      </td>
                    </tr>
                  );
                })}
                {schedules.length === 0 && <tr><td colSpan={10} style={{ textAlign: 'center', padding: 24, color: 'var(--text-dim)' }}>No rain schedules for this server yet</td></tr>}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );
}

const DEFAULT_TIPRAIN_FORM = {
  channel_id: '', token: '', duration_minutes: 10, min_amount: '', max_amount: '',
  total_amount: '', drop_interval_seconds: 15,
};

const TIPRAIN_STATUS_BADGE = { pending: 'boost', running: 'tip', completed: 'tip', failed: 'unknown' };

function TipRainManager() {
  const [guilds, setGuilds] = useState([]);
  const [guildId, setGuildId] = useState('');
  const [channels, setChannels] = useState([]);
  const [tokens, setTokens] = useState([]);
  const [requests, setRequests] = useState([]);
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState(DEFAULT_TIPRAIN_FORM);
  const [msg, setMsg] = useState(null);

  useEffect(() => {
    (async () => {
      try {
        const [g, t] = await Promise.all([api('rain_schedules/guilds'), api('tokens')]);
        setGuilds(g.guilds || []);
        setTokens(t.tokens || []);
        if ((g.guilds || []).length) setGuildId(g.guilds[0].id);
      } catch (e) { setMsg({ error: e.message }); }
    })();
  }, []);

  const loadGuildData = useCallback(async () => {
    if (!guildId) return;
    setLoading(true);
    try {
      const [ch, rq] = await Promise.all([
        api(`rain_schedules/channels?guild_id=${guildId}`),
        api(`tiprain_requests?guild_id=${guildId}`),
      ]);
      setChannels(ch.channels || []);
      setRequests(rq.requests || []);
    } catch (e) { setMsg({ error: e.message }); }
    finally { setLoading(false); }
  }, [guildId]);

  useEffect(() => { loadGuildData(); }, [loadGuildData]);
  useEffect(() => {
    const id = setInterval(loadGuildData, 10000);
    return () => clearInterval(id);
  }, [loadGuildData]);

  const set = (k) => (e) => setForm(f => ({ ...f, [k]: e.target.value }));

  const submit = async (e) => {
    e.preventDefault();
    try {
      const body = {
        guild_id: guildId,
        channel_id: form.channel_id,
        token: form.token,
        duration_minutes: parseFloat(form.duration_minutes),
        min_amount: parseFloat(form.min_amount),
        max_amount: parseFloat(form.max_amount),
        total_amount: parseFloat(form.total_amount),
        drop_interval_seconds: parseFloat(form.drop_interval_seconds),
      };
      await api('tiprain_requests', 'POST', body);
      setForm(DEFAULT_TIPRAIN_FORM);
      setCreating(false);
      setMsg({ status: 'ok', message: 'Rain queued — the bot picks it up within ~15s. Funded from YOUR own balance, same as /tiprain in Discord.' });
      loadGuildData();
    } catch (err) { setMsg({ error: err.message }); }
  };

  const cancel = async (r) => {
    if (!window.confirm('Cancel this queued rain?')) return;
    try {
      await api('tiprain_requests/' + r.id, 'DELETE');
      setMsg({ status: 'ok', message: 'Cancelled.' });
      loadGuildData();
    } catch (err) { setMsg({ error: err.message }); }
  };

  return (
    <section>
      <div className="section-header">
        <div className="section-icon" style={{ background: '#5865f215', color: '#5865f2' }}><i className="fas fa-cloud-rain"></i></div>
        <div className="section-title">TIPRAIN</div>
        <div className="section-desc">CONFIGURE FROM THE WEB</div>
      </div>

      <div className="panel" style={{ borderColor: 'var(--gold)', background: 'rgba(255,193,7,0.06)', fontSize: 13, color: 'var(--text-secondary)' }}>
        <i className="fas fa-circle-info" style={{ color: 'var(--gold)', marginRight: 8 }}></i>
        A rain started here is funded from <b>your own balance</b> (the account you're logged in as), exactly like typing <code className="inline-code">/tiprain</code> in Discord — not the bot's vault. Make sure you have enough of the token before queuing one.
      </div>

      <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', alignItems: 'flex-end', margin: '16px 0' }}>
        <div style={{ minWidth: 220 }}>
          <Field label="SERVER">
            <select value={guildId} onChange={e => setGuildId(e.target.value)} style={{ ...inputStyle, fontFamily: 'var(--font-body)' }}>
              {guilds.map(g => <option key={g.id} value={g.id}>{g.name}</option>)}
            </select>
          </Field>
        </div>
        <button className="btn-primary" onClick={() => setCreating(c => !c)} disabled={!guildId}>
          <i className="fas fa-plus" style={{ marginRight: 8 }}></i> NEW RAIN
        </button>
      </div>

      {creating && (
        <form onSubmit={submit} className="panel" style={{ display: 'flex', flexDirection: 'column', gap: 14, marginTop: 16 }}>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(170px,1fr))', gap: 12 }}>
            <Field label="CHANNEL">
              <select value={form.channel_id} onChange={set('channel_id')} style={{ ...inputStyle, fontFamily: 'var(--font-body)' }} required>
                <option value="">Select a channel...</option>
                {channels.map(c => <option key={c.id} value={c.id}>#{c.name}</option>)}
              </select>
            </Field>
            <Field label="TOKEN">
              <select value={form.token} onChange={set('token')} style={{ ...inputStyle, fontFamily: 'var(--font-body)' }} required>
                <option value="">Select a token...</option>
                {tokens.map(t => <option key={t.symbol} value={t.symbol}>{t.symbol}</option>)}
              </select>
            </Field>
            <Field label="DURATION (min, max 1440)"><input type="number" min="1" max="1440" value={form.duration_minutes} onChange={set('duration_minutes')} style={inputStyle} required /></Field>
            <Field label="DROP EVERY (sec, min 5)"><input type="number" min="5" value={form.drop_interval_seconds} onChange={set('drop_interval_seconds')} style={inputStyle} required /></Field>
            <Field label="MIN PRIZE"><input type="number" step="any" value={form.min_amount} onChange={set('min_amount')} style={inputStyle} placeholder="0.1" required /></Field>
            <Field label="MAX PRIZE"><input type="number" step="any" value={form.max_amount} onChange={set('max_amount')} style={inputStyle} placeholder="1.0" required /></Field>
            <Field label="TOTAL POOL"><input type="number" step="any" value={form.total_amount} onChange={set('total_amount')} style={inputStyle} placeholder="10" required /></Field>
          </div>
          <button type="submit" className="btn-primary" style={{ width: 'fit-content' }}><i className="fas fa-cloud-rain" style={{ marginRight: 8 }}></i> QUEUE RAIN</button>
        </form>
      )}

      {msg && <div style={{ margin: '12px 0', padding: 12, borderRadius: 8, background: 'var(--bg-input)', border: '1px solid var(--border-dim)', color: msg.error ? 'var(--red)' : 'var(--emerald)', fontFamily: 'var(--font-mono)', fontSize: 12 }}>
        {msg.error || msg.message}
      </div>}

      <div className="panel" style={{ padding: 0, overflow: 'hidden' }}>
        {loading ? (
          <div style={{ textAlign: 'center', padding: 40, color: 'var(--text-dim)' }}><i className="fas fa-circle-notch fa-spin"></i> Loading requests...</div>
        ) : (
          <div style={{ overflowX: 'auto' }}>
            <table className="explore-table" style={{ minWidth: 820 }}>
              <thead><tr><th>Channel</th><th>Token</th><th>Pool</th><th>Duration</th><th>Status</th><th>Queued</th><th>Actions</th></tr></thead>
              <tbody>
                {requests.map(r => {
                  const channel = channels.find(c => c.id === r.channel_id);
                  return (
                    <tr key={r.id} className="explore-row">
                      <td className="explore-cell">{channel ? `#${channel.name}` : r.channel_id}</td>
                      <td className="explore-cell"><b>{r.token_symbol}</b></td>
                      <td className="explore-cell">{r.total_amount} ({r.min_amount}-{r.max_amount} ea)</td>
                      <td className="explore-cell">{r.duration_minutes}m</td>
                      <td className="explore-cell">
                        <span className={`tx-badge ${TIPRAIN_STATUS_BADGE[r.status] || 'unknown'}`}>{String(r.status).toUpperCase()}</span>
                        {r.error && <div style={{ fontSize: 11, color: 'var(--red)', marginTop: 4 }}>{r.error}</div>}
                      </td>
                      <td className="explore-cell">{r.created_at ? String(r.created_at).slice(0, 16).replace('T', ' ') : '—'}</td>
                      <td className="explore-cell">
                        {r.status === 'pending' && (
                          <button className="copy-btn" title="Cancel" onClick={() => cancel(r)}><i className="fas fa-trash" style={{ color: 'var(--red)' }}></i></button>
                        )}
                      </td>
                    </tr>
                  );
                })}
                {requests.length === 0 && <tr><td colSpan={7} style={{ textAlign: 'center', padding: 24, color: 'var(--text-dim)' }}>No rain requests for this server yet</td></tr>}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );
}

function GuildConfigManager() {
  const [config, setConfig] = useState(null);
  const [loading, setLoading] = useState(true);
  const [newId, setNewId] = useState('');
  const [listKey, setListKey] = useState('whitelisted');
  const [msg, setMsg] = useState(null);

  const load = useCallback(async () => {
    setLoading(true);
    try { setConfig(await api('guild_config')); } catch (e) { setMsg({ error: e.message }); }
    finally { setLoading(false); }
  }, []);

  useEffect(() => { load(); }, [load]);

  const updateEntry = async (action, guildId, list) => {
    try {
      const d = await api('guild_config/entry', 'POST', { list: list || listKey, action, guild_id: guildId });
      setConfig(d.config);
      setMsg({ status: 'ok', message: `${action} ${guildId} on ${list || listKey}` });
      if (action === 'add') setNewId('');
    } catch (e) { setMsg({ error: e.message }); }
  };

  const saveAll = async () => {
    try {
      const d = await api('guild_config', 'POST', config);
      setConfig(d.config);
      setMsg({ status: 'ok', message: 'Guild config saved. The bot reloads it on startup/join.' });
    } catch (e) { setMsg({ error: e.message }); }
  };

  const setList = (list, value) => setConfig(c => ({ ...c, [list]: value }));

  const IdChips = ({ list }) => {
    const items = config[list] || [];
    if (items.length === 0) return <div style={{ color: 'var(--text-dim)', fontSize: 12 }}>Empty</div>;
    return (
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
        {items.map(id => (
          <span key={id} style={{ display: 'inline-flex', alignItems: 'center', gap: 8, padding: '6px 10px', borderRadius: 8, background: 'var(--bg-input)', border: '1px solid var(--border-dim)', fontFamily: 'var(--font-mono)', fontSize: 12 }}>
            {id}
            <button onClick={() => updateEntry('remove', id, list)} style={{ background: 'none', border: 'none', color: 'var(--red)', cursor: 'pointer' }}><i className="fas fa-times"></i></button>
          </span>
        ))}
      </div>
    );
  };

  return (
    <section>
      <div className="section-header">
        <div className="section-icon" style={{ background: '#a855f715', color: 'var(--purple)' }}><i className="fas fa-server"></i></div>
        <div className="section-title">GUILD CONFIG</div>
        <div className="section-desc">WHITELIST / BLACKLIST</div>
      </div>

      {loading || !config ? (
        <div className="panel" style={{ textAlign: 'center', padding: 40, color: 'var(--text-dim)' }}><i className="fas fa-circle-notch fa-spin"></i> Loading config...</div>
      ) : (
        <div className="panel" style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
          <div>
            <div className="panel-title" style={{ marginBottom: 10 }}><i className="fas fa-check-circle" style={{ color: 'var(--emerald)' }}></i> WHITELISTED GUILDS</div>
            <IdChips list="whitelisted" />
          </div>
          <div>
            <div className="panel-title" style={{ marginBottom: 10 }}><i className="fas fa-ban" style={{ color: 'var(--red)' }}></i> BLACKLISTED GUILDS</div>
            <IdChips list="blacklisted" />
          </div>

          <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', alignItems: 'flex-end' }}>
            <div style={{ flex: 1, minWidth: 200 }}>
              <Field label="GUILD ID">
                <input value={newId} onChange={e => setNewId(e.target.value.replace(/\D/g, ''))} style={inputStyle} placeholder="e.g., 1280704703440879687" />
              </Field>
            </div>
            <div>
              <Field label="LIST">
                <select value={listKey} onChange={e => setListKey(e.target.value)} style={{ ...inputStyle, fontFamily: 'var(--font-body)', width: 150 }}>
                  <option value="whitelisted">Whitelist</option>
                  <option value="blacklisted">Blacklist</option>
                </select>
              </Field>
            </div>
            <button className="btn-primary" onClick={() => newId && updateEntry('add', parseInt(newId, 10))} style={{ width: 'fit-content' }}>
              <i className="fas fa-plus" style={{ marginRight: 8 }}></i> ADD
            </button>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(180px,1fr))', gap: 12 }}>
            <Field label="MINIMUM MEMBERS">
              <input type="number" min="1" value={config.minimum_members || 100}
                onChange={e => setList('minimum_members', parseInt(e.target.value) || 100)} style={inputStyle} />
            </Field>
            <Field label="BYE MESSAGE">
              <input value={config.bye_message || 'BYE BYE'} onChange={e => setList('bye_message', e.target.value)} style={inputStyle} />
            </Field>
          </div>

          <button className="btn-primary" style={{ width: 'fit-content' }} onClick={saveAll}>
            <i className="fas fa-save" style={{ marginRight: 8 }}></i> SAVE CONFIG
          </button>
        </div>
      )}

      {msg && <div style={{ margin: '12px 0', padding: 12, borderRadius: 8, background: 'var(--bg-input)', border: '1px solid var(--border-dim)', color: msg.error ? 'var(--red)' : 'var(--emerald)', fontFamily: 'var(--font-mono)', fontSize: 12 }}>
        {msg.error || msg.message}
      </div>}
    </section>
  );
}

function WebhooksManager() {
  const [config, setConfig] = useState(null);
  const [loading, setLoading] = useState(true);
  const [draft, setDraft] = useState({ label: '', url: '', types: [], enabled: true });
  const [msg, setMsg] = useState(null);

  const load = useCallback(async () => {
    setLoading(true);
    try { setConfig(await api('webhooks')); } catch (e) { setMsg({ error: e.message }); }
    finally { setLoading(false); }
  }, []);

  useEffect(() => { load(); }, [load]);

  const setThreshold = (type) => (e) => setConfig(c => ({ ...c, thresholds: { ...(c.thresholds || {}), [type]: parseFloat(e.target.value) || 0 } }));

  const toggleType = (type) => {
    setDraft(d => ({ ...d, types: d.types.includes(type) ? d.types.filter(t => t !== type) : [...d.types, type] }));
  };

  const addWebhook = (e) => {
    e.preventDefault();
    if (!draft.url.startsWith('https://discord.com/api/webhooks/')) {
      setMsg({ error: 'Invalid Discord webhook URL' });
      return;
    }
    setConfig(c => ({ ...c, webhooks: [...(c.webhooks || []), { ...draft, id: Math.random().toString(16).slice(2), types: draft.types }] }));
    setDraft({ label: '', url: '', types: [], enabled: true });
    setMsg(null);
  };

  const updateWebhook = (id, patch) => {
    setConfig(c => ({ ...c, webhooks: (c.webhooks || []).map(w => w.id === id ? { ...w, ...patch } : w) }));
  };

  const removeWebhook = (id) => {
    setConfig(c => ({ ...c, webhooks: (c.webhooks || []).filter(w => w.id !== id) }));
  };

  const save = async () => {
    try {
      const d = await api('webhooks', 'POST', config);
      setConfig(d.config);
      setMsg({ status: 'ok', message: 'Webhooks saved. The bot picks them up within ~1 minute.' });
    } catch (e) { setMsg({ error: e.message }); }
  };

  const testWebhook = async (url) => {
    try {
      const d = await api('webhooks/test', 'POST', { url });
      setMsg({ status: 'ok', message: d.message || 'Test sent' });
    } catch (e) { setMsg({ error: e.message }); }
  };

  return (
    <section>
      <div className="section-header">
        <div className="section-icon" style={{ background: '#ff335515', color: 'var(--red)' }}><i className="fas fa-paper-plane"></i></div>
        <div className="section-title">EVENT WEBHOOKS</div>
        <div className="section-desc">DEPOSITS · WITHDRAWALS · SWEEPS · TIPS</div>
      </div>

      {loading || !config ? (
        <div className="panel" style={{ textAlign: 'center', padding: 40, color: 'var(--text-dim)' }}><i className="fas fa-circle-notch fa-spin"></i> Loading webhooks...</div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          <div className="panel" style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
            <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontFamily: 'var(--font-mono)', fontSize: 12, cursor: 'pointer' }}>
              <input type="checkbox" checked={!!config.enabled} onChange={e => setConfig(c => ({ ...c, enabled: e.target.checked }))} />
              WEBHOOKS ENABLED
            </label>
          </div>

          <div className="panel">
            <div className="panel-title" style={{ marginBottom: 12 }}><i className="fas fa-sliders-h"></i> THRESHOLDS (min amount to notify)</div>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(150px,1fr))', gap: 12 }}>
              {EVENT_TYPES.map(t => (
                <Field key={t} label={t.toUpperCase()}>
                  <input type="number" step="any" min="0" value={(config.thresholds || {})[t] ?? 0} onChange={setThreshold(t)} style={inputStyle} />
                </Field>
              ))}
            </div>
          </div>

          <div className="panel">
            <div className="panel-title" style={{ marginBottom: 12 }}><i className="fas fa-plus-circle"></i> ADD WEBHOOK</div>
            <form onSubmit={addWebhook} style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(200px,1fr))', gap: 12 }}>
                <Field label="LABEL"><input value={draft.label} onChange={e => setDraft(d => ({ ...d, label: e.target.value }))} style={inputStyle} placeholder="Ops Alerts" /></Field>
                <Field label="DISCORD WEBHOOK URL" >
                  <input value={draft.url} onChange={e => setDraft(d => ({ ...d, url: e.target.value }))} style={inputStyle} placeholder="https://discord.com/api/webhooks/..." required />
                </Field>
              </div>
              <div>
                <label style={labelStyle}>EVENT TYPES</label>
                <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap' }}>
                  {EVENT_TYPES.map(t => (
                    <label key={t} style={{ display: 'flex', alignItems: 'center', gap: 6, fontFamily: 'var(--font-mono)', fontSize: 12, cursor: 'pointer' }}>
                      <input type="checkbox" checked={draft.types.includes(t)} onChange={() => toggleType(t)} />
                      {t.toUpperCase()}
                    </label>
                  ))}
                </div>
              </div>
              <button type="submit" className="btn-primary" style={{ width: 'fit-content' }}><i className="fas fa-plus" style={{ marginRight: 8 }}></i> ADD</button>
            </form>
          </div>

          <div className="panel" style={{ padding: 0, overflow: 'hidden' }}>
            <div style={{ overflowX: 'auto' }}>
              <table className="explore-table" style={{ minWidth: 720 }}>
                <thead><tr><th>Label</th><th>URL</th><th>Types</th><th>Active</th><th>Actions</th></tr></thead>
                <tbody>
                  {(config.webhooks || []).map(w => (
                    <tr key={w.id} className="explore-row">
                      <td className="explore-cell">
                        <input value={w.label || ''} onChange={e => updateWebhook(w.id, { label: e.target.value })}
                          style={{ ...inputStyle, minWidth: 120 }} />
                      </td>
                      <td className="explore-cell mono-xs">
                        <input value={w.url || ''} onChange={e => updateWebhook(w.id, { url: e.target.value })}
                          style={{ ...inputStyle, minWidth: 260 }} />
                      </td>
                      <td className="explore-cell">
                        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                          {EVENT_TYPES.map(t => (
                            <label key={t} style={{ display: 'flex', alignItems: 'center', gap: 4, fontFamily: 'var(--font-mono)', fontSize: 10, cursor: 'pointer' }}>
                              <input type="checkbox" checked={(w.types || []).includes(t)} onChange={e => {
                                const types = e.target.checked ? [...(w.types || []), t] : (w.types || []).filter(x => x !== t);
                                updateWebhook(w.id, { types });
                              }} />
                              {t.slice(0, 4)}
                            </label>
                          ))}
                        </div>
                      </td>
                      <td className="explore-cell">
                        <input type="checkbox" checked={w.enabled !== false} onChange={e => updateWebhook(w.id, { enabled: e.target.checked })} />
                      </td>
                      <td className="explore-cell">
                        <button className="copy-btn" title="Test" onClick={() => testWebhook(w.url)}><i className="fas fa-paper-plane" style={{ color: 'var(--cyan)' }}></i></button>
                        <button className="copy-btn" title="Remove" onClick={() => removeWebhook(w.id)} style={{ marginLeft: 6 }}><i className="fas fa-trash" style={{ color: 'var(--red)' }}></i></button>
                      </td>
                    </tr>
                  ))}
                  {(config.webhooks || []).length === 0 && (
                    <tr><td colSpan={5} style={{ textAlign: 'center', padding: 24, color: 'var(--text-dim)' }}>No webhooks configured</td></tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>

          <button className="btn-primary" style={{ width: 'fit-content' }} onClick={save}>
            <i className="fas fa-save" style={{ marginRight: 8 }}></i> SAVE WEBHOOKS
          </button>
        </div>
      )}

      {msg && <div style={{ margin: '12px 0', padding: 12, borderRadius: 8, background: 'var(--bg-input)', border: '1px solid var(--border-dim)', color: msg.error ? 'var(--red)' : 'var(--emerald)', fontFamily: 'var(--font-mono)', fontSize: 12 }}>
        {msg.error || msg.message}
      </div>}
    </section>
  );
}

const TABS = [
  { id: 'overview', label: 'Overview', icon: 'fas fa-tachometer-alt' },
  { id: 'tokens', label: 'Tokens', icon: 'fas fa-coins' },
  { id: 'airdrops', label: 'Airdrops', icon: 'fas fa-box-open' },
  { id: 'changelog', label: 'Changelog', icon: 'fas fa-clipboard-list' },
  { id: 'scamreports', label: 'Scam Reports', icon: 'fas fa-flag' },
  { id: 'rain', label: 'Rain Schedules', icon: 'fas fa-cloud-showers-heavy' },
  { id: 'tiprain', label: 'TipRain', icon: 'fas fa-cloud-rain' },
  { id: 'guilds', label: 'Guild Config', icon: 'fas fa-server' },
  { id: 'webhooks', label: 'Webhooks', icon: 'fas fa-paper-plane' },
];

export default function Admin() {
  const [tab, setTab] = useState('overview');

  return (
    <AdminGate>
      <div className="admin-page">
        <div className="section-header" style={{ marginTop: 12 }}>
          <div className="section-icon" style={{ background: '#ff335515', color: 'var(--red)' }}>
            <i className="fas fa-shield-alt"></i>
          </div>
          <div className="section-title">ADMIN PANEL</div>
          <div className="section-desc">BOT MANAGEMENT</div>
        </div>

        <div className="explore-tabs" style={{ marginBottom: 20 }}>
          {TABS.map(t => (
            <button key={t.id} className={`explore-tab${tab === t.id ? ' active' : ''}`} onClick={() => setTab(t.id)}>
              <i className={t.icon} /> {t.label}
            </button>
          ))}
        </div>

        {tab === 'overview' && <Overview />}
        {tab === 'tokens' && <TokensManager />}
        {tab === 'airdrops' && <AirdropsManager />}
        {tab === 'changelog' && <ChangelogManager />}
        {tab === 'scamreports' && <ScamReportsManager />}
        {tab === 'rain' && <RainSchedulesManager />}
        {tab === 'tiprain' && <TipRainManager />}
        {tab === 'guilds' && <GuildConfigManager />}
        {tab === 'webhooks' && <WebhooksManager />}
      </div>
    </AdminGate>
  );
}
