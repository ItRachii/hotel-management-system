import { useEffect, useRef, useState } from 'react'
import { api, ApiError, type Role, type RoomView } from './api'
import { Countdown } from './Countdown'
import { Markers } from './Markers'
import { Timeline } from './Timeline'
import { colorClass, colorWords, guestCount, locationWords, roomTypeWords } from './words'

type Props = {
  room: RoomView
  role: Role
  onClose: () => void
  /** Fetch the board again. */
  onChanged: () => Promise<void>
}

export function RoomPanel({ room, role, onClose, onChanged }: Props) {
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const close = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    close.current?.focus()
  }, [])

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [onClose])

  async function send(action: (room: string) => Promise<unknown>) {
    setBusy(true)
    setMessage('')
    try {
      await action(room.room)
      await onChanged()
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) {
        setMessage('This room no longer needs confirmation')
        await onChanged()
      } else {
        setMessage('That did not work. Try again.')
      }
    }
    setBusy(false)
    // The button that had focus was disabled or has gone: keep the keyboard in the panel.
    if (document.activeElement === document.body) close.current?.focus()
  }

  const manager = role === 'manager'
  return (
    <aside className="panel" role="dialog" aria-label={`Room ${room.room}`}>
      <div className="panel-head">
        <div>
          <h2>Room {room.room}</h2>
          <p className="muted">{roomTypeWords(room.room_type)}</p>
        </div>
        <button type="button" className="button" ref={close} onClick={onClose}>Close</button>
      </div>

      <p className={`panel-status ${colorClass(room.color)}`}>
        <span className="status-block">{colorWords(room.color)}</span>
      </p>
      <Markers markers={room.markers} />
      {room.color === 'yellow' && room.countdown_target_at && (
        <Countdown target={room.countdown_target_at} />
      )}

      {room.markers.includes('awaiting_confirmation') && (
        <div className="actions">
          <button type="button" className="button button-primary" disabled={busy}
            onClick={() => send(api.confirmCheckout)}>
            Confirm checkout
          </button>
          <button type="button" className="button" disabled={busy}
            onClick={() => send(api.stillStaying)}>
            Still staying
          </button>
        </div>
      )}
      <p className="notice" role="status">{message}</p>

      {manager && room.party && (
        <p className="party-line">
          {guestCount(room.party.size)} · {locationWords(room.party.location)}
        </p>
      )}
      {manager && <Timeline room={room} />}
    </aside>
  )
}
