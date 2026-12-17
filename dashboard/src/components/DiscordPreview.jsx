import React, { useState } from 'react'
import './DiscordPreview.css'

export const safeURL = value => {
  try { const url = new URL(value); return ['http:', 'https:'].includes(url.protocol) && !url.username && !url.password ? url.href : undefined } catch { return undefined }
}
export function CustomEmoji({ value }) {
  const match = String(value || '').match(/^<(a?):([\w]+):(\d+)>$/)
  return match ? <img className="dp-emoji" alt={`:${match[2]}:`} src={`https://cdn.discordapp.com/emojis/${match[3]}.${match[1] ? 'gif' : 'webp'}?size=32`} /> : <>{value}</>
}
function inline(text, depth = 0) {
  if (depth > 5) return String(text)
  const result = [], pattern = /(`[^`\n]+`|\*\*[^\n]+?\*\*|__[^\n]+?__|~~[^\n]+?~~|\|\|[^\n]+?\|\||\*[^*\n]+\*|_[^_\n]+_|\[[^\]\n]+\]\([^\s)]+\)|<a?:\w+:\d+>|<@!?\d+>|<@&\d+>|<#\d+>|<t:\d+(?::[tTdDfFR])?>|\\[\\*_~`|])/g
  let start = 0, match
  while ((match = pattern.exec(String(text)))) {
    result.push(String(text).slice(start, match.index))
    const token = match[0], key = match.index
    if (token.startsWith('\\')) result.push(token.slice(1))
    else if (token.startsWith('`')) result.push(<code key={key}>{token.slice(1,-1)}</code>)
    else if (token.startsWith('**')) result.push(<strong key={key}>{inline(token.slice(2,-2),depth+1)}</strong>)
    else if (token.startsWith('__')) result.push(<u key={key}>{inline(token.slice(2,-2),depth+1)}</u>)
    else if (token.startsWith('~~')) result.push(<s key={key}>{inline(token.slice(2,-2),depth+1)}</s>)
    else if (token.startsWith('||')) result.push(<Spoiler key={key}>{inline(token.slice(2,-2),depth+1)}</Spoiler>)
    else if (token.startsWith('*') || token.startsWith('_')) result.push(<em key={key}>{inline(token.slice(1,-1),depth+1)}</em>)
    else if (token.startsWith('[')) { const link=token.match(/^\[([^\]]+)\]\((.+)\)$/); result.push(<a key={key} href={safeURL(link[2])} target="_blank" rel="noopener noreferrer">{inline(link[1],depth+1)}</a>) }
    else if (/^<a?:/.test(token)) result.push(<CustomEmoji key={key} value={token} />)
    else if (token.startsWith('<t:')) { const parts=token.slice(1,-1).split(':'); const date=new Date(Number(parts[1])*1000); result.push(Number.isNaN(date.getTime()) ? token : <time key={key} dateTime={date.toISOString()} className="dp-mention">{date.toLocaleString()}</time>) }
    else result.push(<span key={key} className="dp-mention">{token.startsWith('<#') ? '#channel' : token.startsWith('<@&') ? '@role' : '@member'}</span>)
    start = pattern.lastIndex
  }
  result.push(String(text).slice(start)); return result
}
function Spoiler({ children }) { const [open,setOpen]=useState(false); return <button type="button" className={`dp-spoiler ${open?'revealed':''}`} onClick={()=>setOpen(!open)} aria-label={open?'Hide spoiler':'Reveal spoiler'}>{children}</button> }
export function DiscordMarkdown({ text = '', headings = true }) {
  const lines=String(text).split('\n'), blocks=[]
  for(let index=0;index<lines.length;index++) {
    const line=lines[index]
    if(line.startsWith('```')) { const code=[]; const key=index; while(++index<lines.length && !lines[index].startsWith('```')) code.push(lines[index]); blocks.push(<pre key={key}><code>{code.join('\n')}</code></pre>); continue }
    const heading=headings && line.match(/^(#{1,3})\s+(.+)$/)
    if(heading) { const Tag='h'+heading[1].length; blocks.push(<Tag key={index}>{inline(heading[2])}</Tag>); continue }
    if(headings && line.startsWith('-# ')) blocks.push(<div key={index} className="dp-subtext">{inline(line.slice(3))}</div>)
    else if(line.startsWith('> ')) blocks.push(<blockquote key={index}>{inline(line.slice(2))}</blockquote>)
    else if(/^\s*[-*]\s+/.test(line)) blocks.push(<div key={index} className="dp-list-line">• {inline(line.replace(/^\s*[-*]\s+/,''))}</div>)
    else blocks.push(<div key={index} className="dp-line">{line ? inline(line) : <br/>}</div>)
  }
  return <div className="dp-markdown">{blocks}</div>
}
function Media({ url, className }) { return safeURL(url) ? <img key={url} src={url} alt="" className={className} onError={event=>{event.currentTarget.hidden=true}}/> : null }
function Fields({ fields, thumbnail }) {
  const groups=[]
  for(let i=0;i<fields.length;) {
    const field=fields[i]
    if(!field.inline) { groups.push(<div className="dp-field" key={i}><strong>{inline(field.name||'\u200b')}</strong><DiscordMarkdown text={field.value||'\u200b'} headings={false}/></div>); i++; continue }
    const row=[], start=i
    while(i<fields.length && fields[i].inline && row.length<(thumbnail?2:3)) { row.push(fields[i]); i++ }
    groups.push(<div className="dp-field-row" key={start} style={{gridTemplateColumns:`repeat(${row.length},minmax(0,1fr))`}}>{row.map((item,j)=><div className="dp-field" key={j}><strong>{inline(item.name||'\u200b')}</strong><DiscordMarkdown text={item.value||'\u200b'} headings={false}/></div>)}</div>)
  }
  return <div className="dp-fields">{groups}</div>
}
export function DiscordMessagePreview({ embed = {}, content = '', children, mobile = false, theme = 'dark', timestamp = 'Today at 12:00' }) {
  const fields=Array.isArray(embed.fields)?embed.fields:[]
  const filled=embed.title||embed.description||fields.length||embed.author?.name||embed.footer?.text||embed.image?.url||embed.thumbnail?.url
  const color=typeof embed.color==='number'?`#${embed.color.toString(16).padStart(6,'0')}`:'#00f0ff'
  return <div className={`discord-preview dp-${theme} ${mobile?'dp-mobile':''}`} data-testid="discord-preview">
    <img src="/logo.png" alt="" className="dp-avatar"/>
    <div className="dp-message"><div className="dp-message-head"><strong>DCORE</strong><span className="dp-app">APP</span><small>{timestamp}</small></div>
      {content && <div className="dp-content"><DiscordMarkdown text={content}/></div>}
      {filled ? <article className={`dp-embed ${embed.thumbnail?.url?'dp-has-thumbnail':''}`} style={{borderLeftColor:color}}>
        {embed.author?.name && <div className="dp-author"><Media url={embed.author.icon_url} className="dp-author-icon"/>{embed.author.url?<a href={safeURL(embed.author.url)} target="_blank" rel="noopener noreferrer">{embed.author.name}</a>:embed.author.name}</div>}
        {embed.thumbnail?.url && <Media url={embed.thumbnail.url} className="dp-thumbnail"/>}
        {embed.title && <div className="dp-title">{embed.url?<a href={safeURL(embed.url)} target="_blank" rel="noopener noreferrer">{embed.title}</a>:embed.title}</div>}
        {embed.description && <DiscordMarkdown text={embed.description}/>}
        <Fields fields={fields} thumbnail={Boolean(embed.thumbnail?.url)}/>
        {embed.image?.url && <Media url={embed.image.url} className="dp-image"/>}
        {(embed.footer?.text||embed.timestamp) && <footer className="dp-footer"><Media url={embed.footer?.icon_url} className="dp-footer-icon"/>{embed.footer?.text}{embed.timestamp && <span>{embed.footer?.text?' • ':''}{new Date(typeof embed.timestamp==='string'?embed.timestamp:Date.now()).toLocaleString()}</span>}</footer>}
      </article> : !content && <p className="dp-empty">Your message will appear here as you type.</p>}
      {children}
    </div>
  </div>
}
export function embedIssues(embed) {
  const errors=[], fields=Array.isArray(embed.fields)?embed.fields:[]
  let total=(embed.title||'').length+(embed.description||'').length+(embed.author?.name||'').length+(embed.footer?.text||'').length
  for(const [label,value,limit] of [['Title',embed.title,256],['Description',embed.description,4096],['Author',embed.author?.name,256],['Footer',embed.footer?.text,2048]]) if((value||'').length>limit) errors.push(`${label} exceeds ${limit} characters.`)
  if(fields.length>25) errors.push('Discord supports up to 25 fields.')
  for(const field of fields) { total+=(field.name||'\u200b').length+(field.value||'\u200b').length; if((field.name||'').length>256 || (field.value||'').length>1024) errors.push('A field exceeds Discord’s character limit.') }
  if(total>6000) errors.push('Combined embed text exceeds 6,000 characters.')
  return {errors,total}
}
export function RoleMenuPreview({ menu }) {
  const [selected,setSelected]=useState([]), [open,setOpen]=useState(false)
  const roles=(menu.roles||[]).slice(0,25), dropdown=menu.style==='dropdown'
  const note=menu.exclusive ? 'Pick one role from this menu.' :
    dropdown ? 'Pick your roles from the dropdown below, then confirm.' : 'Click a button below to toggle that role on yourself.'
  const toggle=id=>setSelected(values=>values.includes(id)?values.filter(value=>value!==id):menu.exclusive?[id]:[...values,id])
  const embed={title:menu.title||'Role Menu',description:(menu.description?menu.description+'\n\n':'')+'-# '+note,color:0x00F0FF,footer:{text:'DTEMPEST'}}
  return <div className="dp-role-preview"><span className="dp-preview-label">Live preview · clicks stay in this preview</span><DiscordMessagePreview embed={embed}>
    {dropdown ? <div className="dp-select"><button type="button" disabled={!roles.length} onClick={()=>setOpen(!open)} aria-expanded={open}>{selected.length?`${selected.length} selected`:'Select your roles...'} <span>⌄</span></button>
      {open && <div className="dp-options">{roles.map(role=><label key={role.role_id}><input type="checkbox" checked={selected.includes(role.role_id)} onChange={()=>toggle(role.role_id)}/><CustomEmoji value={role.emoji}/>{role.label||role.role_id}</label>)}</div>}</div>
      : <div className="dp-components">{roles.map(role=><button type="button" key={role.role_id} className={selected.includes(role.role_id)?'selected':''} aria-pressed={selected.includes(role.role_id)} onClick={()=>toggle(role.role_id)}><CustomEmoji value={role.emoji}/>{(role.label||role.role_id).slice(0,80)}</button>)}</div>}
  </DiscordMessagePreview></div>
}
