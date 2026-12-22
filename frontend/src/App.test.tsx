import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { Role } from './api'
import App from './App'
import { FakeSocket, server, settle, twentyRooms, view } from './test-utils'

const waiting = view({
  room: '302', color: 'yellow', booking_status: 'checked_in',
  markers: ['awaiting_confirmation'], party: { size: 2, location: 'departed' },
})

function withRoom(room = waiting) {
  server.rooms = twentyRooms().map((r) => (r.room === room.room ? room : r))
}

async function open(role: Role, room = '302') {
  const user = userEvent.setup()
  render(<App initialSession={{ role, token: 't' }} />)
  await user.click(await screen.findByRole('button', { name: new RegExp(`room ${room}`, 'i') }))
  return { user, panel: screen.getByRole('dialog', { name: `Room ${room}` }) }
}

const signedOut = () => screen.findByRole('button', { name: 'Sign in' })

test('front desk gets no party list or timeline', () => {
  render(<App initialSession={{ role: 'front_desk', token: 't' }} />)
  expect(screen.queryByText(/guests in house/i)).toBeNull()
})

test('front desk never asks for the timeline or sees where a party is', async () => {
  // Even if the server were to send a party, the front desk is not shown it.
  withRoom()
  const { panel } = await open('front_desk')
  expect(within(panel).getByRole('button', { name: 'Confirm checkout' })).toBeVisible()
  act(() => {
    FakeSocket.latest.open()
    FakeSocket.latest.push(waiting)
  })
  expect(screen.queryByText(/guests in house/i)).toBeNull()
  expect(screen.queryByText(/departed|2 guests/i)).toBeNull()
  expect(screen.queryByText('Activity')).toBeNull()
  expect(server.calls.filter((c) => c.path.includes('timeline'))).toEqual([])
})

test('manager sees guests in house grouped by where they are', async () => {
  server.rooms = [
    view({ room: '101', color: 'blue', party: { size: 1, location: 'in_room' } }),
    view({ room: '302', color: 'blue', party: { size: 2, location: 'out_of_building' } }),
    view({ room: '303', color: 'blue', party: { size: 3, location: 'on_the_moon' } }),
    view({ room: '304' }),
  ]
  render(<App initialSession={{ role: 'manager', token: 't' }} />)
  const list = await screen.findByRole('region', { name: 'Guests in house' })
  expect(within(list).getAllByRole('listitem').map((li) => li.textContent)).toEqual([
    'Room 101 · 1 guest · In the room',
    'Room 302 · 2 guests · Out of the building',
    'Room 303 · 3 guests · Location unknown',
  ])
  expect(within(list).getAllByRole('heading', { level: 3 }).map((h) => h.textContent))
    .toEqual(['In the room', 'Out of the building', 'Location unknown'])
})

test('manager panel shows the party and the timeline in local time, newest first', async () => {
  withRoom()
  const later = new Date(2026, 11, 22, 14, 5).toISOString()
  const earlier = new Date(2026, 11, 22, 9, 30).toISOString()
  server.timeline = [
    { time: later, type: 'camera.left_building', summary: 'Guests left the building',
      from_color: 'blue', to_color: 'yellow' },
    { time: earlier, type: 'booking.checked_in', summary: 'Guests checked in',
      from_color: null, to_color: null },
  ]
  const { panel } = await open('manager')
  await within(panel).findByText('Guests checked in')
  const entries = within(panel).getAllByRole('listitem').filter((li) => li.querySelector('time'))
  expect(entries[0]).toHaveTextContent('14:05')
  expect(entries[0]).toHaveTextContent('Guests left the building')
  expect(entries[0]).toHaveTextContent('Guest staying → Left — cleaning')
  expect(entries[1]).toHaveTextContent('09:30')
  expect(within(panel).getByText('2 guests · Departed')).toBeVisible()
  expect(server.calls.find((c) => c.path === '/api/rooms/302/timeline')?.authorization)
    .toBe('Bearer t')
})

test('an empty timeline says so, and a push for the room loads it again', async () => {
  const { panel } = await open('manager')
  act(() => FakeSocket.latest.open())
  await settle()
  expect(within(panel).getByText('No activity yet')).toBeVisible()
  const fetched = server.count('/api/board')
  server.timeline = [{ time: '2026-12-22T08:00:00+00:00', type: 'lock.door_opened',
    summary: 'Door was opened', from_color: null, to_color: null }]
  act(() => FakeSocket.latest.push(view({ room: '302' })))
  expect(await within(panel).findByText('Door was opened')).toBeVisible()
  expect(server.count('/api/board')).toBe(fetched)
})

test('no action buttons unless a checkout awaits confirmation', async () => {
  const { panel } = await open('front_desk')
  expect(within(panel).queryByRole('button', { name: 'Confirm checkout' })).toBeNull()
  expect(within(panel).queryByRole('button', { name: 'Still staying' })).toBeNull()
})

test.each([
  ['Confirm checkout', '/api/rooms/302/confirm-checkout'],
  ['Still staying', '/api/rooms/302/still-staying'],
])('%s posts for the room and refreshes the board', async (name, path) => {
  withRoom()
  const { user, panel } = await open('front_desk')
  server.rooms = twentyRooms()
  await user.click(within(panel).getByRole('button', { name }))
  await waitFor(() => expect(within(panel).queryByRole('button', { name })).toBeNull())
  expect(panel).toContainElement(document.activeElement as HTMLElement)
  expect(server.calls.find((c) => c.path === path)).toMatchObject(
    { method: 'POST', authorization: 'Bearer t' })
})

test('the buttons are disabled while the action is in flight', async () => {
  withRoom()
  const { user, panel } = await open('front_desk')
  vi.stubGlobal('fetch', vi.fn(() => new Promise<Response>(() => {})))
  await user.click(within(panel).getByRole('button', { name: 'Confirm checkout' }))
  expect(within(panel).getByRole('button', { name: 'Confirm checkout' })).toBeDisabled()
  expect(within(panel).getByRole('button', { name: 'Still staying' })).toBeDisabled()
})

test.each([
  ['Confirm checkout', '/api/rooms/302/confirm-checkout'],
  ['Still staying', '/api/rooms/302/still-staying'],
])('a 409 from %s says so and refreshes', async (name, path) => {
  withRoom()
  server.failures[path] = 409
  const { user, panel } = await open('front_desk')
  server.rooms = twentyRooms()
  await user.click(within(panel).getByRole('button', { name }))
  expect(await within(panel).findByText('This room no longer needs confirmation')).toBeVisible()
  await waitFor(() => expect(within(panel).queryByRole('button', { name })).toBeNull())
  expect(screen.queryByText(/RAW SERVER DETAIL/)).toBeNull()
})

test('another failure from a button gives a plain message', async () => {
  withRoom()
  server.failures['/api/rooms/302/confirm-checkout'] = 500
  const { user, panel } = await open('front_desk')
  await user.click(within(panel).getByRole('button', { name: 'Confirm checkout' }))
  expect(await within(panel).findByText('That did not work. Try again.')).toBeVisible()
  expect(screen.queryByText(/RAW SERVER DETAIL/)).toBeNull()
})

test('the panel takes focus, and Escape closes it and returns to the card', async () => {
  const { user, panel } = await open('front_desk')
  expect(panel).toContainElement(document.activeElement as HTMLElement)
  await user.keyboard('{Escape}')
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(screen.getByRole('button', { name: /room 302/i })).toHaveFocus()
})

test('the board works from the keyboard alone', async () => {
  const user = userEvent.setup()
  render(<App initialSession={{ role: 'front_desk', token: 't' }} />)
  const card = await screen.findByRole('button', { name: /room 302/i })
  card.focus()
  await user.keyboard('{Enter}')
  expect(screen.getByRole('button', { name: 'Close' })).toHaveFocus()
  await user.keyboard('{Enter}')
  expect(card).toHaveFocus()
})

test('the header counts rooms by colour', async () => {
  withRoom()
  render(<App initialSession={{ role: 'front_desk', token: 't' }} />)
  const counts = await screen.findByRole('list', { name: 'Rooms by status' })
  await waitFor(() => expect(within(counts).getAllByRole('listitem').map((li) => li.textContent))
    .toEqual(['Guest staying0', 'Left — cleaning1', 'Ready19', 'Unknown — lock offline0']))
})

test('loading and reconnecting are announced', async () => {
  render(<App initialSession={{ role: 'front_desk', token: 't' }} />)
  expect(screen.getByText('Loading rooms…')).toBeVisible()
  expect(screen.queryByText('Reconnecting…')).toBeNull()
  act(() => FakeSocket.latest.drop())
  expect(screen.getByText('Reconnecting…')).toBeVisible()
  await screen.findByRole('button', { name: /room 302/i })
  expect(screen.queryByText('Loading rooms…')).toBeNull()
})

test.each(['/api/board', '/api/rooms/302/timeline', '/api/rooms/302/confirm-checkout'])(
  'a 401 from %s returns to login', async (path) => {
    withRoom()
    server.failures[path] = 401
    const user = userEvent.setup()
    render(<App initialSession={{ role: 'manager', token: 't' }} />)
    if (path !== '/api/board') {
      await user.click(await screen.findByRole('button', { name: /room 302/i }))
    }
    if (path.endsWith('confirm-checkout')) {
      await user.click(screen.getByRole('button', { name: 'Confirm checkout' }))
    }
    expect(await signedOut()).toBeVisible()
    expect(sessionStorage.length).toBe(0)
  })

test('close code 4401 returns to login without reconnecting', async () => {
  vi.useFakeTimers()
  render(<App initialSession={{ role: 'manager', token: 't' }} />)
  act(() => FakeSocket.latest.drop(4401))
  await act(() => vi.advanceTimersByTimeAsync(60_000))
  expect(screen.getByRole('button', { name: 'Sign in' })).toBeVisible()
  expect(FakeSocket.instances).toHaveLength(1)
  expect(sessionStorage.length).toBe(0)
})

async function signIn(password: string) {
  const user = userEvent.setup()
  await user.type(screen.getByLabelText('Username'), 'someone')
  await user.type(screen.getByLabelText('Password'), password)
  await user.click(screen.getByRole('button', { name: 'Sign in' }))
}

test('signing in stores the session and shows the board', async () => {
  server.loginRole = 'front_desk'
  render(<App />)
  await signIn('pw-for-test')
  expect(await screen.findByRole('button', { name: /room 302/i })).toBeVisible()
  expect(JSON.parse(sessionStorage.getItem('session')!))
    .toEqual({ token: 'new-token', role: 'front_desk' })
  expect(server.calls[0]).toMatchObject({ method: 'POST', path: '/api/login',
    body: JSON.stringify({ username: 'someone', password: 'pw-for-test' }) })
})

test('a stored session survives a reload', async () => {
  sessionStorage.setItem('session', JSON.stringify({ token: 't', role: 'front_desk' }))
  render(<App />)
  expect(await screen.findByRole('button', { name: /room 302/i })).toBeVisible()
})

test.each([
  [401, 'Wrong username or password'],
  [500, 'Could not sign in. Try again.'],
])('a login answered %i says "%s" and repeats nothing', async (status, message) => {
  server.failures['/api/login'] = status
  const { container } = render(<App />)
  await signIn('pw-for-test')
  expect(await screen.findByText(message)).toBeVisible()
  expect(container.innerHTML).not.toContain('pw-for-test')
  expect(container.innerHTML).not.toContain('RAW SERVER DETAIL')
  expect(screen.getByLabelText('Password')).toHaveValue('')
  expect(sessionStorage.length).toBe(0)
})

test('sign out clears the session and closes the socket', async () => {
  const user = userEvent.setup()
  render(<App initialSession={{ role: 'manager', token: 't' }} />)
  act(() => FakeSocket.latest.open())
  await user.click(screen.getByRole('button', { name: 'Sign out' }))
  expect(await signedOut()).toBeVisible()
  expect(sessionStorage.length).toBe(0)
  expect(FakeSocket.latest.readyState).toBe(FakeSocket.CLOSED)
})

test('unknown values from the server do not break the page', async () => {
  withRoom(view({ room: '302', color: 'purple' as 'blue', markers: ['smoke'], room_type: 'loft',
    party: { size: 2, location: 'on_the_moon' } }))
  const { panel } = await open('manager')
  expect(within(panel).getByText('purple')).toBeVisible()
  expect(within(panel).getByText('smoke')).toBeVisible()
  expect(within(panel).getByText('2 guests · Location unknown')).toBeVisible()
  act(() => {
    FakeSocket.latest.open()
    FakeSocket.latest.onmessage?.({ data: 'not json' })
    FakeSocket.latest.onmessage?.({ data: '{"type":"room","room":{}}' })
  })
  expect(screen.getAllByRole('button', { name: /^room /i })).toHaveLength(20)
  fireEvent.keyDown(document, { key: 'Escape' })
  expect(screen.queryByRole('dialog')).toBeNull()
})

// A manager's board: an occupied room with its party, and its timeline.
function managersBoard() {
  withRoom(view({ room: '302', color: 'blue', booking_status: 'checked_in',
    party: { size: 2, location: 'in_hotel' } }))
  server.timeline = [{ time: '2026-12-22T08:00:00+00:00', type: 'booking.checked_in',
    summary: 'Guests checked in', from_color: null, to_color: null }]
}

function expectNothingOfTheManagers() {
  expect(screen.queryByText(/guests in house/i)).toBeNull()
  expect(screen.queryByText(/2 guests|in the hotel/i)).toBeNull()
  expect(screen.queryByText('Guests checked in')).toBeNull()
  expect(screen.queryByRole('dialog')).toBeNull()
}

test('nothing of a manager is left for the front desk who signs in on the same tab', async () => {
  managersBoard()
  const { user, panel } = await open('manager')
  await within(panel).findByText('Guests checked in')
  expect(screen.getByRole('region', { name: 'Guests in house' })).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Sign out' }))
  server.loginRole = 'front_desk'
  server.rooms = twentyRooms()
  await signIn('pw-for-test')
  await screen.findByRole('button', { name: /room 302/i })
  await settle()
  expectNothingOfTheManagers()
})

// Signing out goes by way of the login form; only a late answer to an earlier
// sign-in swaps one session straight for another.
test('a session that replaces another starts a board of its own', async () => {
  managersBoard()
  const answers: ((response: Response) => void)[] = []
  const backend = fetch
  vi.stubGlobal('fetch', vi.fn((path: string, init?: RequestInit) => path === '/api/login'
    ? new Promise<Response>((resolve) => answers.push(resolve))
    : backend(path, init)))
  const user = userEvent.setup()
  render(<App />)
  await user.type(screen.getByLabelText('Username'), 'someone')
  await user.type(screen.getByLabelText('Password'), 'pw-for-test')
  const form = screen.getByRole('button', { name: 'Sign in' }).closest('form')!
  fireEvent.submit(form)
  fireEvent.submit(form)

  await act(async () => answers[0](Response.json({ token: 'manager-token', role: 'manager' })))
  await user.click(await screen.findByRole('button', { name: /room 302/i }))
  await screen.findByText('Guests checked in')
  const managers = FakeSocket.latest
  act(() => managers.open())
  await settle()

  server.rooms = twentyRooms()
  await act(async () => answers[1](Response.json({ token: 'desk-token', role: 'front_desk' })))
  await settle()
  expectNothingOfTheManagers()
  expect(managers.readyState).toBe(FakeSocket.CLOSED)
  act(() => FakeSocket.latest.connect())
  expect(FakeSocket.latest.sent).toEqual([JSON.stringify({ type: 'auth', token: 'desk-token' })])
})
