import {ArrowUpRight} from 'lucide-react'

export function recordDate(value) {
  if (!value) return ''
  const time = new Date(value)
  if (!Number.isFinite(time.getTime())) return ''
  return new Intl.DateTimeFormat('en', {year:'numeric', month:'short', day:'numeric', timeZone:'UTC'}).format(time)
}

export function RecordLink({url, children}) {
  try {
    const link = new URL(url)
    if (['http:', 'https:'].includes(link.protocol) && !link.username && !link.password) {
      return <a href={link.href} target="_blank" rel="noopener noreferrer">{children}<ArrowUpRight size={13} aria-hidden="true"/></a>
    }
  } catch { /* Records without a public URL remain plain text. */ }
  return <span>{children}</span>
}
