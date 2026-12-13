import { api } from './client'

// Fetch preserves the authorization header; credentials never enter stream URLs.
export async function consumeEvents(after, signal, onEvent, onActivity) {
  const response = await api.eventStream(after, signal)
  if (!response.headers.get('content-type')?.startsWith('text/event-stream') || !response.body) {
    throw new Error('Event stream is unavailable')
  }
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  try {
    onActivity()
    while (!signal.aborted) {
      const { value, done } = await reader.read()
      if (done) return
      if (signal.aborted) return
      onActivity()
      buffer += decoder.decode(value, { stream: true })
      if (buffer.length > 1024 * 1024) throw new Error('Event frame exceeds the safe limit')
      let boundary
      while ((boundary = /\r?\n\r?\n/.exec(buffer))) {
        const block = buffer.slice(0, boundary.index)
        buffer = buffer.slice(boundary.index + boundary[0].length)
        let event = 'message', id = null
        const data = []
        for (const line of block.split(/\r?\n/)) {
          if (line.startsWith(':')) continue
          const colon = line.indexOf(':')
          const key = colon < 0 ? line : line.slice(0, colon)
          const value = colon < 0 ? '' : line.slice(colon + 1).replace(/^ /, '')
          if (key === 'event') event = value
          else if (key === 'id') id = value
          else if (key === 'data') data.push(value)
        }
        if (data.length) await onEvent({ event, id, data: JSON.parse(data.join('\n')) })
        if (signal.aborted) return
      }
    }
  } finally {
    await reader.cancel().catch(() => {})
    reader.releaseLock()
  }
}
