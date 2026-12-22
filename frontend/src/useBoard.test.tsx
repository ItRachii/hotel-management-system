import { act, waitFor } from '@testing-library/react'
import { FakeSocket, renderBoardHook, server, twentyRooms, view } from './test-utils'

const colorOf = (rooms: { room: string; color: string }[], room: string) =>
  rooms.find((r) => r.room === room)?.color

const tick = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms))

test('useBoard merges a pushed room update', async () => {
  const { result, push, load } = renderBoardHook(twentyRooms())
  await load()
  expect(result.current.rooms).toHaveLength(20)
  const fetched = server.count('/api/board')
  push(view({ room: '302', color: 'yellow' }))
  expect(result.current.rooms.find(r => r.room === '302')!.color).toBe('yellow')
  expect(server.count('/api/board')).toBe(fetched)
})

test('the socket address follows the page and never carries the token', () => {
  renderBoardHook(twentyRooms())
  expect(FakeSocket.latest.url).toBe(`ws://${window.location.host}/ws`)
})

test('the token is the first thing sent, once the socket is open', () => {
  renderBoardHook(twentyRooms())
  expect(FakeSocket.latest.sent).toEqual([])
  act(() => FakeSocket.latest.connect())
  expect(FakeSocket.latest.sent.map((data) => JSON.parse(data)))
    .toEqual([{ type: 'auth', token: 't' }])
})

test('the board is fetched again only once the server is listening', async () => {
  vi.useFakeTimers()
  const { result } = renderBoardHook(twentyRooms())
  act(() => FakeSocket.latest.open())
  await tick(0)
  act(() => FakeSocket.latest.drop())
  await tick(1000)
  const fetched = server.count('/api/board')
  act(() => FakeSocket.latest.connect())
  await tick(0)
  expect(server.count('/api/board')).toBe(fetched)
  expect(result.current.connected).toBe(false)
  act(() => FakeSocket.latest.ready())
  await tick(0)
  expect(server.count('/api/board')).toBe(fetched + 1)
  expect(result.current.connected).toBe(true)
})

test('a push while the board is still loading survives the older snapshot', async () => {
  const { result, push } = renderBoardHook(twentyRooms())
  push(view({ room: '302', color: 'blue' }))
  expect(result.current.rooms).toHaveLength(0)
  await waitFor(() => expect(result.current.rooms).toHaveLength(20))
  expect(colorOf(result.current.rooms, '302')).toBe('blue')
})

test('reconnecting fetches the board again', async () => {
  vi.useFakeTimers()
  const { result } = renderBoardHook(twentyRooms())
  act(() => FakeSocket.latest.open())
  await tick(0)
  expect(result.current.connected).toBe(true)

  act(() => FakeSocket.latest.drop())
  expect(result.current.connected).toBe(false)
  // Changed while the socket was down: only the refetch can bring it.
  server.rooms = twentyRooms().map((r) => (r.room === '201' ? view({ room: '201', color: 'grey' }) : r))
  const fetched = server.count('/api/board')
  await tick(999)
  expect(FakeSocket.instances).toHaveLength(1)
  await tick(1)
  expect(FakeSocket.instances).toHaveLength(2)
  act(() => FakeSocket.latest.open())
  await tick(0)
  expect(server.count('/api/board')).toBe(fetched + 1)
  expect(colorOf(result.current.rooms, '201')).toBe('grey')
  expect(result.current.connected).toBe(true)
})

test('the wait doubles from 1 s to 10 s and starts over after a success', async () => {
  vi.useFakeTimers()
  renderBoardHook(twentyRooms())
  await tick(0)
  for (const wait of [1000, 2000, 4000, 8000, 10000, 10000]) {
    const sockets = FakeSocket.instances.length
    act(() => FakeSocket.latest.drop(1013))
    await tick(wait - 1)
    expect(FakeSocket.instances).toHaveLength(sockets)
    await tick(1)
    expect(FakeSocket.instances).toHaveLength(sockets + 1)
  }
  act(() => FakeSocket.latest.open())
  await tick(0)
  act(() => FakeSocket.latest.drop())
  await tick(1000)
  expect(FakeSocket.instances).toHaveLength(8)
})

test('a board that fails to load is retried by reconnecting', async () => {
  vi.useFakeTimers()
  server.failures['/api/board'] = 500
  const { result } = renderBoardHook(twentyRooms())
  act(() => FakeSocket.latest.open())
  await tick(0)
  expect(result.current.connected).toBe(false)
  delete server.failures['/api/board']
  await tick(1000)
  act(() => FakeSocket.latest.open())
  await tick(0)
  expect(result.current.rooms).toHaveLength(20)
  expect(result.current.connected).toBe(true)
})

test('the failure of an overtaken board request leaves the socket open', async () => {
  const { result, load } = renderBoardHook(twentyRooms())
  await load()
  const requests: ((response: Response) => void)[] = []
  vi.stubGlobal('fetch', vi.fn(() => new Promise<Response>((resolve) => requests.push(resolve))))
  await act(async () => {
    void result.current.refresh()
    void result.current.refresh()
    requests[0](Response.json({}, { status: 500 }))
  })
  expect(FakeSocket.latest.readyState).toBe(FakeSocket.OPEN)
  await act(async () => requests[1](Response.json({}, { status: 500 })))
  expect(FakeSocket.latest.readyState).toBe(FakeSocket.CLOSED)
  expect(result.current.connected).toBe(false)
})

test('close code 4401 ends the session and does not reconnect', async () => {
  vi.useFakeTimers()
  renderBoardHook(twentyRooms())
  act(() => FakeSocket.latest.drop(4401))
  await tick(60_000)
  expect(FakeSocket.instances).toHaveLength(1)
  expect(sessionStorage.length).toBe(0)
})

test('a socket still connecting at unmount is closed once it opens', async () => {
  vi.useFakeTimers()
  const { unmount } = renderBoardHook(twentyRooms())
  unmount()
  await tick(0)
  const fetched = server.count('/api/board')
  act(() => FakeSocket.latest.open())
  await tick(60_000)
  expect(FakeSocket.latest.readyState).toBe(FakeSocket.CLOSED)
  expect(server.count('/api/board')).toBe(fetched)
  expect(FakeSocket.instances).toHaveLength(1)
})

test('unmounting closes the socket for good', async () => {
  vi.useFakeTimers()
  const { unmount } = renderBoardHook(twentyRooms())
  act(() => FakeSocket.latest.open())
  unmount()
  await tick(60_000)
  expect(FakeSocket.instances).toHaveLength(1)
  expect(FakeSocket.latest.readyState).toBe(FakeSocket.CLOSED)
})
