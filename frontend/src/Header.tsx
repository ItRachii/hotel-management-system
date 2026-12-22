import type { RoomView } from './api'
import { COLOR_KEYS, colorClass, colorWords } from './words'

type Props = {
  rooms: RoomView[]
  connected: boolean
  onSignOut: () => void
}

export function Header({ rooms, connected, onSignOut }: Props) {
  const colors = [...new Set([...COLOR_KEYS, ...rooms.map((room) => room.color)])]
  return (
    <header className="header">
      <h1>Room board</h1>
      <ul className="counts" aria-label="Rooms by status">
        {colors.map((color) => (
          <li key={color} className={colorClass(color)}>
            <span className="swatch" aria-hidden="true" />
            <span>{colorWords(color)}</span>
            <strong>{rooms.filter((room) => room.color === color).length}</strong>
          </li>
        ))}
      </ul>
      <p className="reconnecting" role="status">{connected ? '' : 'Reconnecting…'}</p>
      <button type="button" className="button" onClick={onSignOut}>Sign out</button>
    </header>
  )
}
