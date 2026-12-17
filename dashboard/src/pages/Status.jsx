import { useState } from 'react'
import { useApiStatus } from '../hooks/useApi'

const OVERALL_COPY = {
  operational: { label: 'All Systems Operational', icon: 'fa-circle-check' },
  degraded: { label: 'Partial Outage', icon: 'fa-triangle-exclamation' },
  down: { label: 'Major Outage', icon: 'fa-circle-xmark' },
}

const STATUS_COPY = {
  operational: { label: 'Operational', className: 'status-ok' },
  degraded: { label: 'Degraded', className: 'status-warn' },
  down: { label: 'Down', className: 'status-down' },
}

function StatusPill({ status }) {
  const copy = STATUS_COPY[status] || STATUS_COPY.down
  return <span className={`status-pill ${copy.className}`}><i className="fas fa-circle" /> {copy.label}</span>
}

function StatusRow({ item }) {
  return (
    <div className="status-row">
      <span className="status-row-name">{item.name}</span>
      <span className="status-row-detail">{item.detail}</span>
      <StatusPill status={item.status} />
    </div>
  )
}

function StatusGroup({ title, icon, items }) {
  if (!items || items.length === 0) return null
  return (
    <section className="panel status-group">
      <div className="section-header">
        <div className="section-icon"><i className={icon}></i></div>
        <div className="section-title">{title}</div>
      </div>
      <div className="status-rows">
        {items.map((item) => <StatusRow key={item.id} item={item} />)}
      </div>
    </section>
  )
}

function formatDuration(startIso, endIso) {
  const start = new Date(startIso).getTime()
  const end = endIso ? new Date(endIso).getTime() : Date.now()
  const mins = Math.max(1, Math.round((end - start) / 60000))
  if (mins < 60) return `${mins}m`
  const hrs = Math.floor(mins / 60)
  const rem = mins % 60
  return rem ? `${hrs}h ${rem}m` : `${hrs}h`
}

function IncidentItem({ incident }) {
  const resolved = !!incident.resolved_at
  return (
    <div className={`status-incident ${resolved ? 'resolved' : 'ongoing'}`}>
      <div className="status-incident-icon">
        <i className={`fas ${resolved ? 'fa-check' : 'fa-bolt'}`} />
      </div>
      <div className="status-incident-body">
        <div className="status-incident-title">
          {incident.component}
          <span className={`status-pill ${STATUS_COPY[incident.status]?.className || 'status-down'}`}>
            {STATUS_COPY[incident.status]?.label || incident.status}
          </span>
        </div>
        <div className="status-incident-meta">
          {resolved
            ? `Resolved · lasted ${formatDuration(incident.started_at, incident.resolved_at)}`
            : `Ongoing · started ${formatDuration(incident.started_at)} ago`}
        </div>
      </div>
    </div>
  )
}

export default function Status() {
  const { data, loading } = useApiStatus()
  const [copied, setCopied] = useState(false)

  const overall = data?.overall || 'operational'
  const overallCopy = OVERALL_COPY[overall] || OVERALL_COPY.operational
  const updatedAt = data?.updated_at ? new Date(data.updated_at).toLocaleTimeString() : '—'
  const widgetUrl = `${window.location.origin}/status/widget`
  const embedCode = `<iframe src="${widgetUrl}" title="DCORE system status" width="360" height="230" style="border:0;max-width:100%" loading="lazy"></iframe>`

  async function copyEmbedCode() {
    try {
      await navigator.clipboard.writeText(embedCode)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 2000)
    } catch {
      setCopied(false)
    }
  }

  return (
    <>
      <div className="page-hero">
        <h1 className="page-title">ECOSYSTEM STATUS</h1>
        <p className="page-subtitle">
          Live status for bots, blockchain networks and external APIs that power DCORE. Checked automatically, updated every minute.
        </p>
      </div>

      <div className={`status-overall-banner ${overall}`}>
        <i className={`fas ${overallCopy.icon}`}></i>
        <span>{loading && !data ? 'Checking systems...' : overallCopy.label}</span>
        <span className="status-updated">Last checked: {updatedAt}</span>
      </div>

      <StatusGroup title="Bots" icon="fas fa-robot" items={data?.bots} />
      <StatusGroup title="Blockchain Networks" icon="fas fa-link" items={data?.networks} />
      <StatusGroup title="APIs & Services" icon="fas fa-plug" items={data?.apis} />

      <section className="panel status-embed-panel">
        <div>
          <div className="section-title">Embed This Status</div>
          <p>Show live DCORE availability for bots, blockchain networks and services on your own website.</p>
        </div>
        <div className="status-embed-code">
          <code>{embedCode}</code>
          <button className="btn status-embed-copy" onClick={copyEmbedCode}>
            <i className={`fas ${copied ? 'fa-check' : 'fa-copy'}`} /> {copied ? 'Copied' : 'Copy code'}
          </button>
        </div>
      </section>

      <section className="panel status-group">
        <div className="section-header">
          <div className="section-icon"><i className="fas fa-clock-rotate-left"></i></div>
          <div className="section-title">Incident History</div>
        </div>
        {data?.incidents && data.incidents.length > 0 ? (
          <div className="status-incidents-list">
            {data.incidents.map((incident, i) => <IncidentItem key={i} incident={incident} />)}
          </div>
        ) : (
          <p className="status-empty">No incidents recorded — everything has been running smoothly.</p>
        )}
      </section>
    </>
  )
}
