import type { RoomView } from './api'
import { guestCount, LOCATION_KEYS, locationWords, UNKNOWN_LOCATION } from './words'

/** Every checked-in party, grouped by where it is. For managers only. */
export function PartyList({ rooms }: { rooms: RoomView[] }) {
  const guests = rooms.flatMap(({ room, party }) =>
    party ? [{ room, size: party.size, where: locationWords(party.location) }] : [])
  const groups = [...LOCATION_KEYS.map(locationWords), UNKNOWN_LOCATION]
    .map((where) => ({ where, members: guests.filter((guest) => guest.where === where) }))
    .filter((group) => group.members.length > 0)

  return (
    <section className="parties" aria-labelledby="parties-heading">
      <h2 id="parties-heading">Guests in house</h2>
      {groups.length === 0 && <p className="muted">Nobody is checked in</p>}
      {groups.map(({ where, members }) => (
        <div key={where}>
          <h3>{where}</h3>
          <ul>
            {members.map((guest) => (
              <li key={guest.room}>
                Room {guest.room} · {guestCount(guest.size)} · {guest.where}
              </li>
            ))}
          </ul>
        </div>
      ))}
    </section>
  )
}
