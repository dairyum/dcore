import { useEffect, useRef, useState } from 'react'
import { useParams } from 'react-router-dom'
import { useAuth } from '../hooks/AuthContext'
import './CinemaRoom.css'

let apiPromise
function youtubeAPI() {
  if (window.YT?.Player) return Promise.resolve(window.YT)
  if (!apiPromise) apiPromise = new Promise((resolve, reject) => {
    const previous = window.onYouTubeIframeAPIReady
    window.onYouTubeIframeAPIReady = () => { previous?.(); resolve(window.YT) }
    const script = document.createElement('script')
    script.src = 'https://www.youtube.com/iframe_api'
    script.onerror = () => { apiPromise = null; reject(new Error('YouTube could not load. Try joining playback again.')) }
    document.head.append(script)
  })
  return apiPromise
}
const duration = seconds => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`

export default function CinemaRoom() {
  const { guildId } = useParams()
  const { authenticated, loading, login } = useAuth()
  const [room, setRoom] = useState(null)
  const [error, setError] = useState('')
  const [playerNotice, setPlayerNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const [url, setUrl] = useState('')
  const [joined, setJoined] = useState(false)
  const mount = useRef(null), player = useRef(null), latest = useRef(null), loaded = useRef(null), ready = useRef(false)
  const clock = useRef(performance.now())
  const endpoint = `/api/cinema/${encodeURIComponent(guildId)}`

  function accept(data) {
    latest.current = data
    clock.current = performance.now()
    setRoom(data)
    setError('')
  }
  useEffect(() => {
    if (!authenticated) return
    let cancelled = false, timer
    const controller = new AbortController()
    async function poll() {
      try {
        const response = await fetch(endpoint, { credentials: 'include', signal: controller.signal, cache: 'no-store' })
        const data = await response.json()
        if (!cancelled) {
          if (!response.ok) { setError(data.error || 'Room unavailable.'); latest.current = null; setRoom(null); player.current?.pauseVideo?.() }
          else accept(data)
        }
      } catch (err) { if (!cancelled && err.name !== 'AbortError') { setError('Connection lost. Reconnecting…'); latest.current = null; player.current?.pauseVideo?.() } }
      if (!cancelled) timer = setTimeout(poll, 2000)
    }
    poll()
    return () => { cancelled = true; clearTimeout(timer); controller.abort() }
  }, [endpoint, authenticated])

  useEffect(() => {
    if (!joined) return
    let cancelled = false
    youtubeAPI().then(YT => {
      if (cancelled || !mount.current) return
      const target = document.createElement('div')
      mount.current.replaceChildren(target)
      player.current = new YT.Player(target, {
        width: '100%', height: '100%',
        playerVars: { origin: window.location.origin, playsinline: 1, controls: 1 },
        events: {
          onReady: () => { if (cancelled) return; ready.current = true; player.current.getIframe?.().setAttribute('title', 'YouTube watch party player') },
          onAutoplayBlocked: () => setPlayerNotice('Press Play here to allow playback in your browser.'),
          onError: () => setPlayerNotice('YouTube cannot play this video here. Ask the host to skip it or choose another video.')
        }
      })
    }).catch(err => { if (!cancelled) { setPlayerNotice(err.message); setJoined(false) } })
    const timer = setInterval(() => {
      const state = latest.current, video = state?.current, view = player.current
      if (!ready.current || !view) return
      if (!state || !state.active || !video) { view.pauseVideo?.(); return }
      const offset = Math.min(video.duration, state.position + (state.paused ? 0 : (performance.now() - clock.current) / 1000))
      if (loaded.current !== `${state.session_id}:${video.id}`) {
        loaded.current = `${state.session_id}:${video.id}`
        setPlayerNotice('')
        if (state.paused) view.cueVideoById({ videoId: video.video_id, startSeconds: offset })
        else view.loadVideoById({ videoId: video.video_id, startSeconds: offset })
      } else if (Math.abs((view.getCurrentTime?.() || 0) - offset) > 3) view.seekTo(offset, true)
      if (state.paused) view.pauseVideo()
      else if (view.getPlayerState?.() === 2 || view.getPlayerState?.() === 5) view.playVideo()
    }, 1000)
    return () => { cancelled = true; clearInterval(timer); ready.current = false; loaded.current = null; player.current?.destroy?.(); player.current = null }
  }, [joined])

  async function action(name, extra = {}) {
    if (busy || !room) return
    setBusy(true)
    try {
      const response = await fetch(endpoint, { method: 'POST', credentials: 'include',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: name, session_id: room.session_id, ...extra }) })
      const data = await response.json()
      if (!response.ok) throw new Error(data.error || 'Could not update the room.')
      accept(data)
      if (name === 'add') setUrl('')
    } catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }
  const current = room?.current
  return <main className="cinema-room">
    <header className="cinema-header"><a href="/dashboard" className="cinema-brand"><img src="/logo.png" alt="" width="42" height="42" />DCORE</a><span>Community cinema</span><a href="/commands">Bot commands</a></header>
    <div className="cinema-heading"><div><p>Grab a seat. Bring your next favorite video.</p><h1>Tonight, we watch together.</h1></div><span className="cinema-attendance">● {room?.member_count || 0} in the room</span></div>
    {error && <p className="cinema-error" role="alert">{error}</p>}
    {loading ? <p role="status">Opening the room…</p> : !authenticated ? <section className="cinema-access"><h2>Your seat is waiting</h2><p>Log in with Discord, then join the voice channel where the host started this party.</p><button onClick={login}>Log in with Discord</button></section> : <div className="cinema-layout">
      <section className="cinema-stage" aria-label="Shared player">
        <div className="cinema-screen"><div ref={mount} className="cinema-player" />{!joined && <div className="cinema-curtain"><span aria-hidden="true">▶</span><h2>Your front-row seat</h2><p>Stay in Discord voice. Watch the same moment here.</p><button disabled={!room?.active} onClick={() => setJoined(true)}>Join playback</button><small>Loads the YouTube player. Your browser may ask you to press Play.</small></div>}</div>
        {joined && <button className="cinema-enable" onClick={() => { player.current?.playVideo?.(); setPlayerNotice('') }}>▶ Play here</button>}
        {playerNotice && <p className="cinema-player-notice" role="status">{playerNotice}</p>}
        <div className="cinema-now"><div><p>{room?.paused ? 'Paused together' : 'Now showing'}</p><h2>{current?.title || (room?.active ? 'The next great pick is yours.' : 'The session has ended.')}</h2><p>{current ? `${duration(room.position)} / ${duration(current.duration)}` : 'Add a YouTube video to the queue to begin.'}</p></div>{room?.can_control && room?.active && <div className="cinema-controls"><button disabled={busy} onClick={() => action(room.paused ? 'resume' : 'pause')}>{room.paused ? '▶ Resume' : 'Ⅱ Pause'}</button><button disabled={busy} onClick={() => action('next')}>Next video ▷</button><button disabled={busy} onClick={() => action('stop')}>End party</button></div>}</div>
        <p className="cinema-how">One vote per person. The most-voted video plays next; ties follow queue order. Only the host controls shared playback.</p>
      </section>
      <aside className="cinema-queue"><div className="cinema-queue-heading"><h2>Choose the next scene</h2><span>{room?.queue.length || 0}/50</span></div><p>Add your pick. Let the room decide.</p>
        <form onSubmit={event => { event.preventDefault(); action('add', { url }) }}><label htmlFor="cinema-url">YouTube video link</label><div><input id="cinema-url" type="url" placeholder="https://youtu.be/…" required maxLength="500" value={url} onChange={event => setUrl(event.target.value)} /><button disabled={busy || !room?.active} type="submit">Add</button></div></form>
        <ol>{room?.queue.map((track, index) => <li key={track.id}><img loading="lazy" src={`https://i.ytimg.com/vi/${track.video_id}/mqdefault.jpg`} alt="" width="112" height="63" /><div><small>#{String(index + 1).padStart(2, '0')} · {duration(track.duration)}</small><h3>{track.title}</h3><button aria-pressed={track.voted} disabled={busy || !room.active} onClick={() => action('vote', { item_id: track.id })}>{track.voted ? '✓ Your vote' : '↑ Vote'} <span>{track.votes}</span></button></div></li>)}</ol>
        {room && !room.queue.length && <p className="cinema-empty">No trailers, no waiting list.<br />Add the first video above.</p>}
      </aside>
    </div>}
  </main>
}
