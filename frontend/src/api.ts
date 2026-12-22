// The only module that talks to the backend: HTTP, the live socket and the session.

export type Role = 'manager' | 'front_desk'

export type Color = 'blue' | 'yellow' | 'green' | 'grey'

export type RoomView = {
  room: string
  floor: number
  room_type: string
  color: Color
  markers: string[]
  booking_status: string
  departed_at: string | null
  countdown_target_at: string | null
  party?: { size: number; location: string }
}

export type TimelineEntry = {
  time: string
  type: string
  summary: string
  from_color: string | null
  to_color: string | null
}

export type Session = { token: string; role: Role }

export class ApiError extends Error {
  readonly status: number

  constructor(status: number) {
    super(`request failed with status ${status}`)
    this.status = status
  }
}

// --- session ---

const SESSION_KEY = 'session'

export function loadSession(): Session | null {
  try {
    const stored = JSON.parse(sessionStorage.getItem(SESSION_KEY) ?? 'null') as Session | null
    const valid = typeof stored?.token === 'string'
      && (stored.role === 'manager' || stored.role === 'front_desk')
    return valid ? stored : null
  } catch {
    return null
  }
}

export function saveSession(session: Session): void {
  sessionStorage.setItem(SESSION_KEY, JSON.stringify(session))
}

export function clearSession(): void {
  sessionStorage.removeItem(SESSION_KEY)
}

const expiryListeners = new Set<() => void>()

/** Called when the server refuses the token. */
export function onSessionExpired(listener: () => void): () => void {
  expiryListeners.add(listener)
  return () => {
    expiryListeners.delete(listener)
  }
}

function expire(token: string): void {
  // A late refusal of an old token must not end a newer session.
  if (loadSession()?.token !== token) return
  clearSession()
  expiryListeners.forEach((listener) => listener())
}

// --- HTTP ---

async function request<T>(path: string, method: 'GET' | 'POST' = 'GET'): Promise<T> {
  const token = loadSession()?.token ?? ''
  const response = await fetch(path, { method, headers: { Authorization: `Bearer ${token}` } })
  if (response.status === 401) expire(token)
  if (!response.ok) throw new ApiError(response.status)
  return (await response.json()) as T
}

const roomPath = (room: string) => `/api/rooms/${encodeURIComponent(room)}`

// --- live updates ---

const FIRST_DELAY_MS = 1000
const MAX_DELAY_MS = 10_000
const BAD_TOKEN = 4401

export type ConnectionHandlers = {
  /** A full board, fetched at the start and after every (re)connection. */
  onBoard?: (rooms: RoomView[]) => void
  onStatus?: (connected: boolean) => void
}

/** Call it to disconnect. */
export type Connection = (() => void) & { refresh: () => Promise<void> }

type Message = { type?: unknown; room?: Partial<RoomView> }

function parsed(data: unknown): Message | null {
  try {
    return JSON.parse(String(data)) as Message | null
  } catch {
    return null
  }
}

function pushedRoom(message: Message): RoomView | null {
  const room = message.room
  const usable = message.type === 'room' && typeof room?.room === 'string'
      && typeof room.color === 'string' && Array.isArray(room.markers)
  return usable ? (room as RoomView) : null
}

export function mergeRoom(rooms: RoomView[], update: RoomView): RoomView[] {
  return rooms.map((room) => (room.room === update.room ? update : room))
}

function connect(onRoom: (room: RoomView) => void, handlers: ConnectionHandlers = {}): Connection {
  const token = loadSession()?.token ?? ''
  const scheme = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  // The token is not put in the address, which servers write to their logs.
  const url = `${scheme}//${window.location.host}/ws`
  // For each board request under way, the updates pushed since it was made.
  const inFlight = new Set<RoomView[]>()
  let latest: RoomView[] | null = null
  let socket: WebSocket
  let timer: ReturnType<typeof setTimeout> | undefined
  let delay = FIRST_DELAY_MS
  let stopped = false

  async function refresh(): Promise<void> {
    const missed: RoomView[] = []
    inFlight.add(missed)
    latest = missed
    try {
      const { rooms } = await request<{ rooms: RoomView[] }>('/api/board')
      // Only the newest request counts; the snapshot may predate what was pushed.
      if (!stopped && latest === missed) {
        handlers.onBoard?.(missed.reduce(mergeRoom, rooms))
        if (socket.readyState === WebSocket.OPEN) delay = FIRST_DELAY_MS
      }
    } catch {
      // Updates alone cannot repair a missing snapshot: reconnect and fetch again.
      if (!stopped && latest === missed && socket.readyState === WebSocket.OPEN) socket.close()
    } finally {
      inFlight.delete(missed)
    }
  }

  function open(): void {
    socket = new WebSocket(url)
    socket.onopen = () => socket.send(JSON.stringify({ type: 'auth', token }))
    socket.onmessage = (event: MessageEvent) => {
      const message = parsed(event.data)
      // The server is now listening: a board fetched from here on misses nothing.
      if (message?.type === 'ready') {
        handlers.onStatus?.(true)
        void refresh()
        return
      }
      const room = message && pushedRoom(message)
      if (!room) return
      inFlight.forEach((missed) => missed.push(room))
      onRoom(room)
    }
    socket.onclose = (event: CloseEvent) => {
      if (stopped) return
      if (event.code === BAD_TOKEN) {
        stopped = true
        expire(token)
        return
      }
      handlers.onStatus?.(false)
      timer = setTimeout(open, delay)
      delay = Math.min(delay * 2, MAX_DELAY_MS)
    }
  }

  function stop(): void {
    stopped = true
    clearTimeout(timer)
    const last = socket
    // Closing a socket that is still connecting makes the browser log a warning.
    if (last.readyState === WebSocket.CONNECTING) last.onopen = () => last.close()
    else last.close()
  }

  open()
  void refresh()
  return Object.assign(stop, { refresh })
}

export const api = {
  async login(username: string, password: string): Promise<Session> {
    const response = await fetch('/api/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password }),
    })
    if (!response.ok) throw new ApiError(response.status)
    return (await response.json()) as Session
  },
  board: () => request<{ rooms: RoomView[] }>('/api/board').then((board) => board.rooms),
  timeline: (room: string) => request<TimelineEntry[]>(`${roomPath(room)}/timeline`),
  confirmCheckout: (room: string) =>
    request<unknown>(`${roomPath(room)}/confirm-checkout`, 'POST'),
  stillStaying: (room: string) => request<unknown>(`${roomPath(room)}/still-staying`, 'POST'),
  connect,
}
