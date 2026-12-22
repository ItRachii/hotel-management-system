// Test helpers. Only the two boundaries to the outside are faked: fetch and WebSocket.
import { act, renderHook } from '@testing-library/react'
import type { RoomView, TimelineEntry } from './api'
import { useBoard } from './useBoard'

export function view(overrides: Partial<RoomView> = {}): RoomView {
  const room = overrides.room ?? '101'
  return {
    room,
    floor: Number(room[0]),
    room_type: 'standard',
    color: 'green',
    markers: [],
    booking_status: 'vacant',
    departed_at: null,
    countdown_target_at: null,
    ...overrides,
  }
}

/** All 20 rooms in the order the server sends them: 101 .. 504. */
export function twentyRooms(): RoomView[] {
  return [1, 2, 3, 4, 5].flatMap((floor) =>
    [1, 2, 3, 4].map((n) => view({ room: `${floor}0${n}` })),
  )
}

export class FakeSocket {
  static readonly CONNECTING = 0
  static readonly OPEN = 1
  static readonly CLOSED = 3
  static instances: FakeSocket[] = []

  static get latest(): FakeSocket {
    return FakeSocket.instances[FakeSocket.instances.length - 1]
  }

  readonly url: string
  /** What the client has sent. */
  readonly sent: string[] = []
  readyState = FakeSocket.CONNECTING
  onopen: (() => void) | null = null
  onmessage: ((event: { data: string }) => void) | null = null
  onclose: ((event: { code: number }) => void) | null = null

  constructor(url: string) {
    this.url = url
    FakeSocket.instances.push(this)
  }

  /** Connects and, as the server does, answers the client's token with "ready". */
  open() {
    this.connect()
    if (this.sent.length > 0) this.ready()
  }

  /** Connects, leaving the token unanswered. */
  connect() {
    this.readyState = FakeSocket.OPEN
    this.onopen?.()
  }

  ready() {
    this.onmessage?.({ data: JSON.stringify({ type: 'ready' }) })
  }

  send(data: string) {
    this.sent.push(data)
  }

  push(room: RoomView) {
    this.onmessage?.({ data: JSON.stringify({ type: 'room', room }) })
  }

  /** The other end, or the network, closes the socket. */
  drop(code = 1006) {
    this.readyState = FakeSocket.CLOSED
    this.onclose?.({ code })
  }

  close() {
    if (this.readyState === FakeSocket.CLOSED) return
    this.readyState = FakeSocket.CLOSED
    queueMicrotask(() => this.onclose?.({ code: 1000 }))
  }
}

export interface Call {
  method: string
  path: string
  authorization: string | undefined
  body: string | undefined
}

/** What the fake backend answers; tests change it as they need. */
export const server = {
  rooms: [] as RoomView[],
  timeline: [] as TimelineEntry[],
  loginRole: 'manager',
  /** Paths that fail, with the status they fail with. */
  failures: {} as Record<string, number>,
  calls: [] as Call[],
  /** Requests whose answer has not yet been read. */
  pending: 0,
  count(path: string): number {
    return this.calls.filter((call) => call.path === path).length
  },
}

async function fakeFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const response = respond(path, init)
  if (!response.ok) return response
  server.pending += 1
  const read = response.json.bind(response)
  response.json = () => read().finally(() => { server.pending -= 1 })
  return response
}

/** Lets every request under way finish, and any that its answer starts. */
export async function settle() {
  do {
    await act(() => new Promise<void>((resolve) => setTimeout(resolve, 0)))
  } while (server.pending > 0)
}

function respond(path: string, init: RequestInit): Response {
  const headers = (init.headers ?? {}) as Record<string, string>
  server.calls.push({
    method: init.method ?? 'GET',
    path,
    authorization: headers.Authorization,
    body: typeof init.body === 'string' ? init.body : undefined,
  })
  const status = server.failures[path]
  if (status) return Response.json({ detail: 'RAW SERVER DETAIL' }, { status })
  if (path === '/api/login') {
    return Response.json({ token: 'new-token', role: server.loginRole })
  }
  if (path === '/api/board') return Response.json({ rooms: server.rooms })
  if (path.endsWith('/timeline')) return Response.json(server.timeline)
  return Response.json({})
}

export function installFakes() {
  sessionStorage.clear()
  FakeSocket.instances = []
  server.rooms = twentyRooms()
  server.timeline = []
  server.loginRole = 'manager'
  server.failures = {}
  server.calls = []
  server.pending = 0
  vi.stubGlobal('WebSocket', FakeSocket)
  vi.stubGlobal('fetch', vi.fn(fakeFetch))
}

export function renderBoardHook(rooms: RoomView[]) {
  server.rooms = rooms
  sessionStorage.setItem('session', JSON.stringify({ token: 't', role: 'manager' }))
  const rendered = renderHook(() => useBoard())
  function push(room: RoomView) {
    act(() => {
      const socket = FakeSocket.latest
      if (socket.readyState === FakeSocket.CONNECTING) socket.open()
      socket.push(room)
    })
  }
  /** Connects and waits until the board is loaded and nothing is in flight. */
  async function load() {
    act(() => FakeSocket.latest.open())
    await settle()
  }
  return { ...rendered, push, load }
}
