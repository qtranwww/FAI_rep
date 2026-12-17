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
  const yearRange = numericRange(record.publicationYear) ?? ranges[0]
  const citationRange = numericRange(record.citationCount) ?? ranges[1]
  if (!yearRange || !citationRange) return null

  const startYear = Math.ceil(Math.min(yearRange[0], yearRange[1]))
  const endYear = Math.floor(Math.max(yearRange[0], yearRange[1]))
  const minCitations = Math.max(
    0,
    Math.ceil(Math.min(citationRange[0], citationRange[1])),
  )
  const maxCitations = Math.floor(
    Math.max(citationRange[0], citationRange[1]),
  )
  if (startYear > endYear || minCitations > maxCitations) return null
  const selection = { startYear, endYear, minCitations, maxCitations }
  const containsPoint = data.some(
    (datum) =>
      datum.publicationYear >= startYear &&
      datum.publicationYear <= endYear &&
      datum.citationCount >= minCitations &&
      datum.citationCount <= maxCitations,
  )
  return containsPoint ? selection : null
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
    let latestSelection: ScatterSelection | null = null
    const selectionListener = (_name: string, value: unknown) => {
      latestSelection = selectionFromSignal(value, data)
      onSelectionChange?.(latestSelection)
    }
    const handlePointerDown = () => {
      selecting = true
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
                select: { type: 'interval', encodings: ['x', 'y'] },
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
  return <div ref={containerRef} className="vega-chart" />
}
