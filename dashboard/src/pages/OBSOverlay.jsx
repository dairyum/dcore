import React, { useEffect, useRef, useState } from 'react'
import './SocialApps.css'

export default function OBSOverlay() {
  const secret = useRef(window.location.hash.slice(1))
  const cursor = useRef(null)
  const queue = useRef([])
  const seen = useRef(new Set())
  const card = useRef(null)
  const [active, setActive] = useState(null)
  const [error, setError] = useState('')
  useEffect(() => {
    document.body.classList.add('obs-source')
    document.documentElement.classList.add('obs-source')
    let stopped = false, timer
    const controller = new AbortController()
    async function poll() {
      if (stopped) return
      try {
        if (!secret.current) throw new Error('Create an OBS URL with /social overlay on Discord.')
        if (queue.current.length < 100) {
          const suffix = cursor.current === null ? '' : '?cursor=' + encodeURIComponent(cursor.current)
          const response = await fetch('/api/overlay/events' + suffix, {
            headers: { Authorization: 'Bearer ' + secret.current }, credentials: 'omit', cache: 'no-store', signal: controller.signal,
          })
          const data = await response.json()
          if (!response.ok) {
            if (response.status === 401) secret.current = ''
            throw new Error(data.error || 'Alerts are reconnecting…')
          }
          if (stopped) return
          cursor.current = data.cursor
          for (const event of data.events) {
            if (!seen.current.has(event.id)) { seen.current.add(event.id); queue.current.push(event) }
          }
          // Bound memory; the server cursor still prevents old events from replaying.
          if (seen.current.size > 1000) seen.current = new Set([...seen.current].slice(-500))
          setError('')
        }
      } catch (err) { if (!stopped && err.name !== 'AbortError') setError(err.message) }
      if (!stopped) timer = setTimeout(poll, 3000)
    }
    poll()
    const dequeue = setInterval(() => setActive(value => value || queue.current.shift() || null), 350)
    return () => { stopped = true; controller.abort(); clearTimeout(timer); clearInterval(dequeue); document.body.classList.remove('obs-source'); document.documentElement.classList.remove('obs-source') }
  }, [])
  useEffect(() => {
    if (!active) return
    const element = card.current
    if (element && 'showPopover' in element) { try { element.showPopover() } catch {} }
    const timeout = setTimeout(() => {
      if (element && 'hidePopover' in element) { try { element.hidePopover() } catch {} }
      setActive(null)
    }, 7500)
    return () => clearTimeout(timeout)
  }, [active])
  function close() { try { card.current?.hidePopover?.() } catch {} setActive(null) }
  return <main className="obs-shell" aria-live="polite">
    {error && <p className="obs-error">{error}</p>}
    {active && <section key={active.id} ref={card} popover="manual" className="obs-alert" role="status">
      <img src="/logo.png" alt="" className="obs-mascot" />
      <div className="obs-copy"><span className="obs-kicker">A little support. A big impact.</span>
        <h1>{Number(active.amount).toLocaleString('en-US', { maximumFractionDigits: 12 })} <span>{active.symbol}</span></h1>
        <p>Thank you, <strong>{active.sender}</strong>!</p><small>DCORE tips on Twitch</small>
      </div>
      <button className="obs-close" aria-label="Dismiss alert" onClick={close}>×</button>
      <div className="obs-timer" />
    </section>}
  </main>
}
