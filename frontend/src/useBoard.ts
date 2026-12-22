import { useCallback, useEffect, useRef, useState } from 'react'
import { api, mergeRoom, type Connection, type RoomView } from './api'

/** The rooms, kept up to date. `connected` is false only once the link has been lost. */
export function useBoard(): {
  rooms: RoomView[]
  connected: boolean
  refresh: () => Promise<void>
} {
  const [rooms, setRooms] = useState<RoomView[]>([])
  const [connected, setConnected] = useState(true)
  const connection = useRef<Connection | null>(null)

  useEffect(() => {
    const live = api.connect((room) => setRooms((current) => mergeRoom(current, room)), {
      onBoard: setRooms,
      onStatus: setConnected,
    })
    connection.current = live
    return live
  }, [])

  const refresh = useCallback(() => connection.current?.refresh() ?? Promise.resolve(), [])

  return { rooms, connected, refresh }
}
