import type { DragEvent } from 'react'

export function writeDragId(event: DragEvent<HTMLElement>, id: number): void {
  try {
    if (!event.dataTransfer) return
    event.dataTransfer.effectAllowed = 'move'
    event.dataTransfer.setData('text/plain', String(id))
  } catch {
    // Some Chromium builds restrict dataTransfer; the React ref still carries the id.
  }
}

export function readDragId(
  event: DragEvent<HTMLElement>,
  fallback: number | null,
): number | null {
  try {
    const raw = event.dataTransfer?.getData('text/plain')
    if (raw) {
      const parsed = Number(raw)
      if (Number.isFinite(parsed)) return parsed
    }
  } catch {
    // Fall back to the id stored when the drag started.
  }
  return fallback
}

export function allowDragOver(event: DragEvent<HTMLElement>): void {
  event.preventDefault()
  try {
    if (event.dataTransfer) event.dataTransfer.dropEffect = 'move'
  } catch {
    // Ignore browsers that do not let us set dropEffect.
  }
}
