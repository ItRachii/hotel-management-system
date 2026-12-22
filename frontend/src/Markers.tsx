import { markerLabel } from './words'

export function Markers({ markers }: { markers: string[] }) {
  if (markers.length === 0) return null
  return (
    <span className="markers">
      {markers.map((marker) => (
        <span key={marker}
          className={marker === 'awaiting_confirmation' ? 'marker marker-action' : 'marker'}>
          {markerLabel(marker)}
        </span>
      ))}
    </span>
  )
}
