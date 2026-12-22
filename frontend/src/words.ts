// Every word the board uses for a value from the server.

const COLORS: Record<string, string> = {
  blue: 'Guest staying',
  yellow: 'Left — cleaning',
  green: 'Ready',
  grey: 'Unknown — lock offline',
}

const MARKERS: Record<string, string> = {
  away: 'Away',
  likely_leaving: 'Likely leaving',
  locks_only: 'Locks only',
  awaiting_confirmation: 'Confirm checkout?',
}

const ROOM_TYPES: Record<string, string> = {
  standard: 'Standard',
  deluxe: 'Deluxe',
  suite: 'Suite',
}

const LOCATIONS: Record<string, string> = {
  in_room: 'In the room',
  in_hotel: 'In the hotel',
  out_of_building: 'Out of the building',
  departed: 'Departed',
}

export const COLOR_KEYS = Object.keys(COLORS)
export const LOCATION_KEYS = Object.keys(LOCATIONS)
export const UNKNOWN_LOCATION = 'Location unknown'

/** A value nobody has words for is shown as it is. */
const wordFor = (words: Record<string, string>, value: string) =>
  Object.hasOwn(words, value) ? words[value] : value

export const colorWords = (color: string) => wordFor(COLORS, color)
export const markerLabel = (marker: string) => wordFor(MARKERS, marker)
export const roomTypeWords = (type: string) => wordFor(ROOM_TYPES, type)
export const locationWords = (location: string) =>
  Object.hasOwn(LOCATIONS, location) ? LOCATIONS[location] : UNKNOWN_LOCATION

/** The class that gives an element its status colour; neutral if unknown. */
export const colorClass = (color: string) =>
  Object.hasOwn(COLORS, color) ? `status-${color}` : 'status-other'

export const guestCount = (size: number) => (size === 1 ? '1 guest' : `${size} guests`)
