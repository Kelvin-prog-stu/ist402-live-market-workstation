// REST helpers. Callers pass an AbortSignal so a response for a previous
// selection (symbol, candle, mode) can be cancelled and never shown.

export class ApiError extends Error {
  constructor(status, message, detail = null) {
    super(message)
    this.status = status
    this.detail = detail
  }
}

export async function getJSON(path, { signal } = {}) {
  const res = await fetch(path, { signal, headers: { Accept: 'application/json' } })
  if (!res.ok) {
    let detail = res.statusText
    try {
      detail = (await res.json()).detail || detail
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, `${res.status}: ${detail}`)
  }
  return res.json()
}

export async function postJSON(path, body) {
  const res = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify(body),
  })
  if (!res.ok) {
    let detail = res.statusText
    try {
      detail = (await res.json()).detail || detail
    } catch {
      /* not JSON */
    }
    // A structured detail ({ message, ... }) stays available to the caller on err.detail.
    const text = typeof detail === 'object' && detail ? detail.message || JSON.stringify(detail) : detail
    throw new ApiError(res.status, `${res.status}: ${text}`, detail)
  }
  return res.json()
}

export async function putJSON(path, body) {
  const res = await fetch(path, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify(body),
  })
  if (!res.ok) {
    let detail = res.statusText
    try {
      detail = (await res.json()).detail || detail
    } catch {
      /* not JSON */
    }
    const text = typeof detail === 'object' && detail ? detail.message || JSON.stringify(detail) : detail
    throw new ApiError(res.status, `${res.status}: ${text}`, detail)
  }
  return res.json()
}
