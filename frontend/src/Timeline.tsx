import { useEffect, useState } from 'react'
import { api, type RoomView, type TimelineEntry } from './api'
import { clockTime } from './time'
import { colorWords } from './words'

/** What happened in the room, newest first. For managers only. */
export function Timeline({ room }: { room: RoomView }) {
  const [entries, setEntries] = useState<TimelineEntry[] | null>(null)
  const [failed, setFailed] = useState(false)

  // Every pushed update brings a new room object, so the list is loaded again.
  useEffect(() => {
    let current = true
    api.timeline(room.room).then(
      (loaded) => {
        if (!current) return
        setEntries(loaded)
        setFailed(false)
      },
      () => {
        if (current) setFailed(true)
      },
    )
    return () => {
      current = false
    }
  }, [room])

  return (
    <section className="timeline">
      <h3>Activity</h3>
      {failed && <p className="muted">Could not load the activity.</p>}
      {!failed && entries === null && <p className="muted">Loading activity…</p>}
      {!failed && entries?.length === 0 && <p className="muted">No activity yet</p>}
      {entries && entries.length > 0 && (
        <ol>
          {entries.map((entry, index) => (
            // Counted from the oldest, so a key stays with its entry as new ones arrive.
            <li key={entries.length - index}>
              <time dateTime={entry.time}>{clockTime(entry.time)}</time>
              <span>
                {entry.summary}
                {entry.from_color && entry.to_color && (
                  <span className="change">
                    {colorWords(entry.from_color)} → {colorWords(entry.to_color)}
                  </span>
                )}
              </span>
            </li>
          ))}
        </ol>
      )}
    </section>
  )
}
