import { useApiStatus } from '../hooks/useApi'

const STATUS_COPY = {
  operational: { label: 'All Systems Operational', className: 'operational', icon: 'fa-circle-check' },
  degraded: { label: 'Partial Outage', className: 'degraded', icon: 'fa-triangle-exclamation' },
  down: { label: 'Major Outage', className: 'down', icon: 'fa-circle-xmark' },
}

function ComponentCount({ label, items, icon }) {
  const total = items?.length || 0
  const healthy = items?.filter(item => item.status === 'operational').length || 0
  return (
    <div className="status-widget-component">
      <i className={`fas ${icon}`} aria-hidden="true" />
      <span>{label}</span>
      <strong>{total ? `${healthy}/${total}` : '—'}</strong>
    </div>
  )
}

export default function StatusWidget() {
  const { data, loading } = useApiStatus()
  const status = data?.overall
  const copy = STATUS_COPY[status] || { label: 'Checking System Status', className: 'checking', icon: 'fa-spinner fa-spin' }

  return (
    <main className="status-widget-shell">
      <section className={`status-widget-card ${copy.className}`} aria-live="polite">
        <div className="status-widget-header">
          <span className="status-widget-brand">DCORE</span>
          <a href="/status" target="_blank" rel="noopener noreferrer">Full status <i className="fas fa-arrow-up-right-from-square" /></a>
        </div>
        <div className="status-widget-overview">
          <i className={`fas ${copy.icon}`} aria-hidden="true" />
          <span>{loading && !data ? 'Checking System Status' : copy.label}</span>
        </div>
        <div className="status-widget-components">
          <ComponentCount label="Bots" items={data?.bots} icon="fa-robot" />
          <ComponentCount label="Networks" items={data?.networks} icon="fa-link" />
          <ComponentCount label="Services" items={data?.apis} icon="fa-plug" />
        </div>
        <div className="status-widget-footer">
          <span className="status-widget-pulse" /> Live DCORE ecosystem status
        </div>
      </section>
    </main>
  )
}
