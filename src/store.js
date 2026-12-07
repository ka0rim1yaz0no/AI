const browserReports = import.meta.env.VITE_BROWSER_REPORTS === 'true'
export const storageLabel = browserReports ? 'Browser storage' : 'Workspace storage'

async function request(path, options = {}) {
  const response = await fetch('/api' + path, {
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    ...options,
  })
  const content = await response.json().catch(() => null)
  if (!response.ok || !content) {
    const error=new Error(content?.error || 'The research server is unavailable. Check the connection and try again.')
    error.status=response.status
    error.retryAfter=Number(response.headers.get('Retry-After'))||0
    throw error
  }
  return content
}

let sessionReady
export async function api(path, options = {}) {
  // Establish one session cookie before any concurrent job or report requests.
  sessionReady ||= request('/status').catch(error=>{sessionReady=undefined;throw error})
  if(path==='/status')return sessionReady
  await sessionReady
  return request(path,options)
}

let dbPromise
function browserDb() {
  if (!dbPromise) dbPromise = new Promise((resolve, reject) => {
    const request = indexedDB.open('AISSISTLY-reports', 1)
    request.onupgradeneeded = () => request.result.createObjectStore('reports', { keyPath: 'id' })
    request.onsuccess = () => resolve(request.result)
    request.onerror = () => { dbPromise = null; reject(request.error) }
  })
  return dbPromise
}
function valueOf(request) {
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result)
    request.onerror = () => reject(request.error)
  })
}
export async function listReports() {
  if (!browserReports) return (await api('/reports')).reports
  const db = await browserDb()
  const items = await valueOf(db.transaction('reports').objectStore('reports').getAll())
  return items.sort((a,b) => b.createdAt.localeCompare(a.createdAt))
}
export async function getReport(id) {
  if (!browserReports) return api('/reports/' + encodeURIComponent(id))
  const db = await browserDb()
  const report = await valueOf(db.transaction('reports').objectStore('reports').get(id))
  if (!report) throw new Error('This report is unavailable in this browser.')
  return report
}
export async function saveSnapshot(data) {
  if (!browserReports) return api('/reports', { method:'POST', body: JSON.stringify(data) })
  const db = await browserDb()
  const transaction = db.transaction('reports', 'readwrite')
  const store = transaction.objectStore('reports')
  const copies = await valueOf(store.getAll())
  const parent = copies.find(r => r.id === data.parentId)
  const id = crypto.randomUUID()
  const series = parent?.series || parent?.id || id
  const version = Math.max(0,...copies.filter(r => (r.series || r.id) === series).map(r => r.version)) + 1
  const result = { ...data, id, series, version, createdAt: new Date().toISOString() }
  store.add(result)
  await new Promise((resolve, reject) => {
    transaction.oncomplete = resolve
    transaction.onerror = () => reject(transaction.error)
    transaction.onabort = () => reject(transaction.error || new Error('Saving failed. Check browser storage space.'))
  })
  return result
}
export function downloadReport(report) {
  const slug = report.title.replace(/[^\p{L}\p{N}-]+/gu, '-').slice(0,60)
  const url = URL.createObjectURL(new Blob([JSON.stringify(report,null,2)], {type:'application/json'}))
  const link = document.createElement('a')
  link.href = url
  link.download = 'AISSISTLY-' + slug + '-v' + report.version + '.json'
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
