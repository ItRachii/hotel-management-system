import type { RoomView } from './api'
import { RoomCard } from './RoomCard'

type Props = {
  rooms: RoomView[]
  selected?: string | null
  onSelect: (room: string) => void
}

/** One row per floor, the top floor first. */
export function Board({ rooms, selected, onSelect }: Props) {
  const floors = [...new Set(rooms.map((room) => room.floor))].sort((a, b) => b - a)
  return (
    <div className="board">
      {floors.map((floor) => (
        <div key={floor} className="floor" role="group" aria-label={`Floor ${floor}`}>
          <span className="floor-label" aria-hidden="true">
            <span className="floor-word">Floor</span>
            <span className="floor-number">{floor}</span>
          </span>
          {rooms
            .filter((room) => room.floor === floor)
            .sort((a, b) => a.room.localeCompare(b.room))
            .map((room) => (
              <RoomCard key={room.room} room={room} selected={room.room === selected}
                onSelect={onSelect} />
            ))}
        </div>
      ))}
    </div>
  )
}
