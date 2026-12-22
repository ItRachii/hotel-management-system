import { fireEvent, render, screen } from '@testing-library/react'
import { Board } from './Board'
import { twentyRooms } from './test-utils'

test('board lays out 20 rooms with floor 5 first', () => {
  render(<Board rooms={twentyRooms()} onSelect={() => {}} />)
  const cards = screen.getAllByRole('button')
  expect(cards).toHaveLength(20)
  expect(cards[0]).toHaveTextContent('501')
})

test('each floor is a labelled row of four, top floor first', () => {
  render(<Board rooms={twentyRooms()} onSelect={() => {}} />)
  const floors = screen.getAllByRole('group')
  expect(floors.map((f) => f.getAttribute('aria-label'))).toEqual(
    ['Floor 5', 'Floor 4', 'Floor 3', 'Floor 2', 'Floor 1'])
  expect(floors[4]).toHaveTextContent(/101.*102.*103.*104/)
})

test('clicking a card selects its room', () => {
  const onSelect = vi.fn()
  render(<Board rooms={twentyRooms()} onSelect={onSelect} />)
  fireEvent.click(screen.getByRole('button', { name: /room 302/i }))
  expect(onSelect).toHaveBeenCalledWith('302')
})
