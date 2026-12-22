import { useCallback, useState } from 'react'
import type { Role } from './api'
import { Board } from './Board'
import { Header } from './Header'
import { PartyList } from './PartyList'
import { RoomPanel } from './RoomPanel'
import { useBoard } from './useBoard'

export function Dashboard({ role, onSignOut }: { role: Role; onSignOut: () => void }) {
  const { rooms, connected, refresh } = useBoard()
  const [selected, setSelected] = useState<string | null>(null)
  const room = rooms.find((candidate) => candidate.room === selected)
  const manager = role === 'manager'

  const closePanel = useCallback(() => {
    document.querySelector<HTMLElement>(`[data-room="${selected}"]`)?.focus()
    setSelected(null)
  }, [selected])

  return (
    <>
      <Header rooms={rooms} connected={connected} onSignOut={onSignOut} />
      <main className={manager || room ? 'layout has-side' : 'layout'}>
        {rooms.length === 0
          ? <p className="loading">Loading rooms…</p>
          : <Board rooms={rooms} selected={selected} onSelect={setSelected} />}
        {(manager || room) && (
          <div className="side">
            {room && (
              <RoomPanel key={room.room} room={room} role={role} onClose={closePanel}
                onChanged={refresh} />
            )}
            {manager && <PartyList rooms={rooms} />}
          </div>
        )}
      </main>
    </>
  )
}
