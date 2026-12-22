import { minutesAndSeconds, useNow } from './time'

/** Time left until a room should be ready, or how long past that it is. */
export function Countdown({ target, id }: { target: string; id?: string }) {
  const remaining = Date.parse(target) - useNow()
  if (Number.isNaN(remaining)) return null
  if (remaining < 0) {
    return (
      <span id={id} className="countdown overdue">
        Overdue by {minutesAndSeconds(remaining)}
      </span>
    )
  }
  return (
    <span id={id} className="countdown">
      <span className="countdown-label">Ready due in</span>{' '}
      <span className="countdown-time">{minutesAndSeconds(remaining)}</span>
    </span>
  )
}
