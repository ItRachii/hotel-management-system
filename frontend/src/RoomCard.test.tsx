import { act, render, screen } from '@testing-library/react'
import { RoomCard } from './RoomCard'
import { view } from './test-utils'

beforeEach(() => {
  vi.useFakeTimers()
})

test('room card shows colour in words, markers and countdown', () => {
  vi.setSystemTime('2026-12-22T08:10:00Z')
  render(<RoomCard room={view({ room: '302', color: 'yellow',
    markers: ['awaiting_confirmation'], countdown_target_at: '2026-12-22T08:45:00Z' })} />)
  expect(screen.getByText('302')).toBeVisible()
  expect(screen.getByText(/left — cleaning/i)).toBeVisible()
  expect(screen.getByText('Confirm checkout?')).toBeVisible()
  expect(screen.getByText('35:00')).toBeVisible()
})

test('overdue countdown says so', () => {
  vi.setSystemTime('2026-12-22T09:00:00Z')
  render(<RoomCard room={view({ color: 'yellow', countdown_target_at: '2026-12-22T08:45:00Z' })} />)
  expect(screen.getByText(/overdue by 15:00/i)).toBeVisible()
})

test('countdown ticks each second and becomes overdue', () => {
  vi.setSystemTime('2026-12-22T08:44:59Z')
  render(<RoomCard room={view({ color: 'yellow', countdown_target_at: '2026-12-22T08:45:00Z' })} />)
  expect(screen.getByText('00:01')).toBeVisible()
  act(() => vi.advanceTimersByTime(2000))
  expect(screen.getByText(/overdue by 00:01/i)).toBeVisible()
})

test('all countdowns share one interval, cleared when they are gone', () => {
  const cards = ['101', '102', '103'].map((room) => (
    <RoomCard key={room}
      room={view({ room, color: 'yellow', countdown_target_at: '2026-12-22T08:45:00Z' })} />
  ))
  const { unmount } = render(<>{cards}</>)
  expect(vi.getTimerCount()).toBe(1)
  unmount()
  expect(vi.getTimerCount()).toBe(0)
})

test('every marker has its label and the card is named for assistive technology', () => {
  render(<RoomCard room={view({ room: '302', color: 'yellow',
    markers: ['away', 'likely_leaving', 'locks_only', 'awaiting_confirmation'] })} />)
  for (const label of ['Away', 'Likely leaving', 'Locks only', 'Confirm checkout?']) {
    expect(screen.getByText(label)).toBeVisible()
  }
  expect(screen.getByRole('button')).toHaveAccessibleName(
    'Room 302, Left — cleaning, Away, Likely leaving, Locks only, Confirm checkout?')
})

test.each([
  ['blue', 'Guest staying'],
  ['yellow', 'Left — cleaning'],
  ['green', 'Ready'],
  ['grey', 'Unknown — lock offline'],
] as const)('%s reads "%s"', (color, words) => {
  render(<RoomCard room={view({ color })} />)
  expect(screen.getByText(words)).toBeVisible()
})

test('unknown colour and marker values are shown as they are', () => {
  render(<RoomCard room={view({ color: 'purple' as 'blue', markers: ['smoke'] })} />)
  expect(screen.getByText('purple')).toBeVisible()
  expect(screen.getByText('smoke')).toBeVisible()
})

test('a second change while highlighted starts the highlight again', () => {
  const { rerender } = render(<RoomCard room={view({ color: 'blue' })} />)
  const card = screen.getByRole('button')
  rerender(<RoomCard room={view({ color: 'yellow' })} />)
  const first = card.className
  act(() => vi.advanceTimersByTime(1000))
  rerender(<RoomCard room={view({ color: 'green' })} />)
  // A different animation name is what makes the browser run it from the start.
  expect(card).toHaveClass('card-changed')
  expect(card.className).not.toBe(first.replace('status-yellow', 'status-green'))
  act(() => vi.advanceTimersByTime(1000))
  expect(card).toHaveClass('card-changed')
  act(() => vi.advanceTimersByTime(600))
  expect(card).not.toHaveClass('card-changed')
})

test('a colour change highlights the card for a moment', () => {
  const { rerender } = render(<RoomCard room={view({ color: 'blue' })} />)
  const card = screen.getByRole('button')
  expect(card).not.toHaveClass('card-changed')
  rerender(<RoomCard room={view({ color: 'yellow' })} />)
  expect(card).toHaveClass('card-changed')
  act(() => vi.advanceTimersByTime(1600))
  expect(card).not.toHaveClass('card-changed')
})
