/** Only enabled in builds published by the local launcher. Vite handles development. */
export function watchBuild() {
  const current = document.querySelector('meta[name="dcore-build"]')?.content
  if (!current) return

  let edited = false
  let busy = false
  const markEdited = () => { edited = true }
  document.addEventListener('input', markEdited, true)
  document.addEventListener('change', markEdited, true)

  async function check() {
    if (busy || document.hidden || !navigator.onLine) return
    busy = true
    try {
      const response = await fetch('/', { cache: 'no-store', credentials: 'omit', signal: AbortSignal.timeout(10000) })
      if (!response.ok) return
      const next = (await response.text()).match(/<meta name="dcore-build" content="([a-f0-9]{32})">/)?.[1]
      if (!next || next === current || document.hidden) return
      clearInterval(timer)
      document.removeEventListener('visibilitychange', check)
      document.removeEventListener('input', markEdited, true)
      document.removeEventListener('change', markEdited, true)
      const sensitive = /^\/(dashboard|admin|server-settings|embed-builder|telegram|verify|cinema|login)(\/|$)/.test(location.pathname)
      if (!edited && !sensitive && !document.querySelector('dialog[open], [role="dialog"], video, audio')) {
        location.reload()
        return
      }
      const button = document.createElement('button')
      button.className = 'dcore-update'
      button.type = 'button'
      button.textContent = 'Update available · Reload'
      button.onclick = () => location.reload()
      document.body.appendChild(button)
    } catch {
      // Stay on the current page while the backend or connection recovers.
    } finally {
      busy = false
    }
  }
  const timer = setInterval(check, 20000)
  document.addEventListener('visibilitychange', check)
}
