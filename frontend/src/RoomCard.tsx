import { useEffect, useId, useState } from 'react'
import type { RoomView } from './api'
import { Countdown } from './Countdown'
import { Markers } from './Markers'
import { colorClass, colorWords, markerLabel, roomTypeWords } from './words'

const HIGHLIGHT_MS = 1500

/** For a moment after a colour change, the number of that change; otherwise 0. */
function useJustChanged(color: string): number {
  const [seen, setSeen] = useState(color)
  const [changes, setChanges] = useState(0)
  const [settled, setSettled] = useState(0)
  if (seen !== color) {
    setSeen(color)
    setChanges(changes + 1)
  }
  useEffect(() => {
    if (changes === 0) return
    const timer = setTimeout(() => setSettled(changes), HIGHLIGHT_MS)
    return () => clearTimeout(timer)
  }, [changes])
  return changes > settled ? changes : 0
}

type Props = {
  room: RoomView
  selected?: boolean
  onSelect?: (room: string) => void
}

export function RoomCard({ room, selected = false, onSelect }: Props) {
  const typeId = useId()
  const countdownId = useId()
  const changed = useJustChanged(room.color)
  const target = room.color === 'yellow' ? room.countdown_target_at : null
  const name = [`Room ${room.room}`, colorWords(room.color), ...room.markers.map(markerLabel)]
  const classes = ['card', colorClass(room.color), changed > 0 && 'card-changed',
    // Alternating the animation makes a change during the highlight start it again.
    changed > 0 && changed % 2 === 0 && 'card-changed-again',
    selected && 'card-selected']

  return (
    <button type="button" className={classes.filter(Boolean).join(' ')} data-room={room.room}
      aria-label={name.join(', ')}
      aria-describedby={target ? `${typeId} ${countdownId}` : typeId}
      onClick={() => onSelect?.(room.room)}>
      <span className="card-top">
        <span className="card-number">{room.room}</span>
        <span className="card-type" id={typeId}>{roomTypeWords(room.room_type)}</span>
      </span>
      <span className="status-block">{colorWords(room.color)}</span>
      <span className="card-body">
        {target && <Countdown target={target} id={countdownId} />}
        <Markers markers={room.markers} />
      </span>
    </button>
  )
}
