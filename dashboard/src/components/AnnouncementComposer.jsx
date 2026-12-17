import React, { useState } from 'react'
import { DiscordMessagePreview } from './DiscordPreview'

export default function AnnouncementComposer({ channels, channelId, onChannel, onUse }) {
  const [points,setPoints]=useState(['','','']), [tone,setTone]=useState('friendly')
  const [busy,setBusy]=useState(false), [draft,setDraft]=useState(null), [error,setError]=useState('')
  async function generate(event) {
    event.preventDefault(); setError(''); setBusy(true)
    try {
      const channel=channels.find(item=>item.id===channelId)
      if(!channel?.guild_id) throw new Error('Choose a channel in a server you manage.')
      const response=await fetch('/api/announcements/draft',{method:'POST',credentials:'include',headers:{'Content-Type':'application/json'},body:JSON.stringify({guild_id:channel.guild_id,points,tone})})
      const result=await response.json()
      if(!response.ok) throw new Error(result.error||'Draft generation failed.')
      setDraft(result.embed)
    } catch(err) { setError(err.message) } finally { setBusy(false) }
  }
  return <details className="announcement-composer"><summary>Write an announcement with AI</summary>
    <p id="announcement-rules">Give three factual points. Review the proposed English announcement before using it. Nothing is sent automatically.</p>
    <form onSubmit={generate}>
      <label>Channel<select aria-label="Announcement channel" required value={channelId} onChange={event=>onChannel(event.target.value)}><option value="">Choose a channel…</option>{channels.map(channel=><option value={channel.id} key={channel.id}>{channel.guild_name?channel.guild_name+' / ':''}#{channel.name}</option>)}</select></label>
      {points.map((point,index)=><label key={index}>Key point {index+1}<textarea aria-label={`Key point ${index+1}`} required maxLength={600} aria-describedby="announcement-rules" value={point} onChange={event=>setPoints(values=>values.map((value,i)=>i===index?event.target.value:value))}/></label>)}
      <label>Tone<select value={tone} onChange={event=>setTone(event.target.value)}><option value="friendly">Friendly</option><option value="formal">Formal</option><option value="concise">Concise</option></select></label>
      <button type="submit" className="btn-primary" disabled={busy}>{busy?'Writing your draft…':draft?'Generate another draft':'Generate announcement'}</button>
    </form>
    <div aria-live="polite">{error&&<p role="alert" className="dp-errors">{error}</p>}{busy&&<p role="status">Preparing an editable draft…</p>}</div>
    {draft&&<section><p>Suggested announcement</p><DiscordMessagePreview embed={draft}/><div className="announcement-actions"><button type="button" className="btn-primary" onClick={()=>onUse(draft)}>Use in editor</button><button type="button" className="btn-secondary" onClick={()=>setDraft(null)}>Discard draft</button></div></section>}
  </details>
}
