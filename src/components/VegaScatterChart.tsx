import { useEffect, useRef, useState } from 'react'
import embed, { type Result } from 'vega-embed'
import type { TopLevelSpec } from 'vega-lite'
import type {
  PointerPosition,
  ScatterDatum,
  ScatterSelection,
} from '../features/workspace/types'

interface VegaScatterChartProps {
  data: ScatterDatum[]
  selectionEnabled?: boolean
  onSelectionChange?: (selection: ScatterSelection | null) => void
  onSelectionStart?: () => void
  onSelectionComplete?: (
    selection: ScatterSelection | null,
    anchor: PointerPosition,
  ) => void
}

function numericRange(value: unknown): number[] | null {
  return Array.isArray(value) && value.length >= 2 && value.every(Number.isFinite)
    ? value as number[]
    : null
}

function selectionFromSignal(
  value: unknown,
  data: ScatterDatum[],
): ScatterSelection | null {
  if (!value || typeof value !== 'object') return null
  const record = value as Record<string, unknown>
  const ranges = Object.values(record)
    .map(numericRange)
    .filter((range): range is number[] => range !== null)
  const explicitYearRange = numericRange(record.publicationYear)
  const explicitCitationRange = numericRange(record.citationCount)
  const yearRange = explicitYearRange ?? (
    explicitCitationRange ? null : ranges[0]
  )
  const citationRange = explicitCitationRange ?? (
    explicitYearRange ? ranges[1] : ranges.length > 1 ? ranges[1] : null
  )
  if (!yearRange && !citationRange) return null

  const selection: Record<string, number> = {}
  if (yearRange) {
    selection.startYear = Math.ceil(Math.min(yearRange[0], yearRange[1]))
    selection.endYear = Math.floor(Math.max(yearRange[0], yearRange[1]))
    if (selection.startYear > selection.endYear) return null
  }
  if (citationRange) {
    selection.minCitations = Math.max(
      0,
      Math.ceil(Math.min(citationRange[0], citationRange[1])),
    )
    selection.maxCitations = Math.floor(
      Math.max(citationRange[0], citationRange[1]),
    )
    if (selection.minCitations > selection.maxCitations) return null
  }
  const containsPoint = data.some(
    (datum) =>
      (!yearRange || (
        datum.publicationYear >= selection.startYear &&
        datum.publicationYear <= selection.endYear
      )) &&
      (!citationRange || (
        datum.citationCount >= selection.minCitations &&
        datum.citationCount <= selection.maxCitations
      )),
  )
  return containsPoint ? selection as unknown as ScatterSelection : null
}

export function VegaScatterChart({
  data,
  selectionEnabled = false,
  onSelectionChange,
  onSelectionStart,
  onSelectionComplete,
}: VegaScatterChartProps) {
  const containerRef = useRef<HTMLDivElement>(null)
  const [error, setError] = useState(false)

  useEffect(() => {
    const container = containerRef.current
    if (!container) return

    let result: Result | undefined
    let disposed = false
    let selecting = false
    let selectionMode: 'combined' | 'citation' = 'combined'
    let latestSelection: ScatterSelection | null = null
    const selectionListener = (name: string, value: unknown) => {
      if (
        (selectionMode === 'citation' && name !== 'citationBrush') ||
        (selectionMode === 'combined' && name !== 'scatterBrush')
      ) return
      latestSelection = selectionFromSignal(value, data)
      onSelectionChange?.(latestSelection)
    }
    const handlePointerDown = (event: PointerEvent) => {
      selecting = true
      selectionMode = event.shiftKey ? 'citation' : 'combined'
      latestSelection = null
      onSelectionStart?.()
    }
    const handlePointerUp = (event: PointerEvent) => {
      if (!selecting) return
      selecting = false
      onSelectionComplete?.(latestSelection, {
        x: event.clientX,
        y: event.clientY,
      })
    }

    const spec: TopLevelSpec = {
      $schema: 'https://vega.github.io/schema/vega-lite/v6.json',
      width: 'container',
      height: 300,
      autosize: { type: 'fit', contains: 'padding' },
      data: { values: data.map((datum) => ({ ...datum })) },
      ...(selectionEnabled
        ? {
            params: [
              {
                name: 'scatterBrush',
                select: {
                  type: 'interval',
                  encodings: ['x', 'y'],
                  on: '[pointerdown[!event.shiftKey], window:pointerup] > window:pointermove!',
                },
              },
              {
                name: 'citationBrush',
                select: {
                  type: 'interval',
                  encodings: ['y'],
                  on: '[pointerdown[event.shiftKey], window:pointerup] > window:pointermove!',
                },
              },
            ],
          }
        : {}),
      mark: {
        type: 'point',
        filled: true,
        size: 34,
        color: '#376752',
        opacity: 0.5,
        cursor: selectionEnabled ? 'crosshair' : 'default',
      },
      encoding: {
        x: {
          field: 'publicationYear',
          type: 'quantitative',
          title: 'Publication year',
          scale: { zero: false },
          axis: { format: 'd', tickMinStep: 1 },
        },
        y: {
          field: 'citationCount',
          type: 'quantitative',
          title: 'Citations',
          scale: { zero: true },
        },
        tooltip: [
          { field: 'label', type: 'nominal', title: 'Publication' },
          {
            field: 'publicationYear',
            type: 'quantitative',
            title: 'Year',
            format: 'd',
          },
          {
            field: 'citationCount',
            type: 'quantitative',
            title: 'Citations',
            format: ',d',
          },
        ],
      },
      config: {
        background: '#ffffff',
        view: { stroke: null },
        axis: {
          domainColor: '#b9bfba',
          gridColor: '#e8ebe8',
          labelColor: '#59615b',
          titleColor: '#353d37',
          titleFontWeight: 600,
        },
        selection: {
          interval: {
            mark: {
              fill: '#6f907f',
              fillOpacity: 0.16,
              stroke: '#315c48',
              strokeWidth: 1.25,
            },
          },
        },
      },
    }

    setError(false)
    container.addEventListener('pointerdown', handlePointerDown)
    window.addEventListener('pointerup', handlePointerUp)
    void embed(container, spec, { actions: false, renderer: 'canvas' })
      .then((embedResult) => {
        if (disposed) {
          embedResult.finalize()
          return
        }
        result = embedResult
        if (selectionEnabled) {
          result.view.addSignalListener('scatterBrush', selectionListener)
          result.view.addSignalListener('citationBrush', selectionListener)
        }
      })
      .catch((caughtError: unknown) => {
        console.error('Failed to render the scatter chart.', caughtError)
        if (!disposed) setError(true)
      })

    return () => {
      disposed = true
      container.removeEventListener('pointerdown', handlePointerDown)
      window.removeEventListener('pointerup', handlePointerUp)
      if (result && selectionEnabled) {
        result.view.removeSignalListener('scatterBrush', selectionListener)
        result.view.removeSignalListener('citationBrush', selectionListener)
      }
      result?.finalize()
    }
  }, [
    data,
    onSelectionChange,
    onSelectionComplete,
    onSelectionStart,
    selectionEnabled,
  ])

  if (error) return <p className="chart-error">The chart could not be rendered.</p>
  return (
    <div
      ref={containerRef}
      className="vega-chart"
      title={selectionEnabled ? 'Drag to select; Shift+drag selects citations only.' : undefined}
    />
  )
}
