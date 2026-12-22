import { useSyncExternalStore } from 'react'

// One clock for every countdown: it runs only while something is showing it.
const listeners = new Set<() => void>()
let timer: ReturnType<typeof setInterval> | undefined
let now = 0

const wholeSecond = () => Math.floor(Date.now() / 1000) * 1000

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  timer ??= setInterval(() => {
    now = wholeSecond()
    listeners.forEach((notify) => notify())
  }, 1000)
  return () => {
    listeners.delete(listener)
    if (listeners.size === 0) {
      clearInterval(timer)
      timer = undefined
    }
  }
}

function snapshot(): number {
  // With the clock stopped the stored time is stale.
  if (timer === undefined) now = wholeSecond()
  return now
}

/** The current time in ms, to the second. */
export const useNow = () => useSyncExternalStore(subscribe, snapshot)

/** mm:ss; minutes go past 59 rather than rolling into hours. */
export function minutesAndSeconds(ms: number): string {
  const total = Math.floor(Math.abs(ms) / 1000)
  const two = (value: number) => String(value).padStart(2, '0')
  return `${two(Math.floor(total / 60))}:${two(total % 60)}`
}

/** 24-hour HH:mm in the browser's own time zone. */
export function clockTime(iso: string): string {
  const time = new Date(iso)
  if (Number.isNaN(time.getTime())) return '--:--'
  return time.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
}
