import { useEffect, useRef, useState } from 'react'
import embed, { type Result } from 'vega-embed'
import type { TopLevelSpec } from 'vega-lite'
import type {
  PublicationDatum,
  PointerPosition,
  YearSelection,
} from '../features/workspace/types'

interface VegaLineChartProps {
  data: PublicationDatum[]
  selectionEnabled?: boolean
  onSelectionChange?: (selection: YearSelection | null) => void
  onSelectionStart?: () => void
  onSelectionComplete?: (
    selection: YearSelection | null,
    anchor: PointerPosition,
  ) => void
  valueTitle?: string
  valueFormat?: string
}

function selectionFromSignal(
  value: unknown,
  data: PublicationDatum[],
): YearSelection | null {
  if (!value || typeof value !== 'object') {
    return null
  }

  const ranges = Object.values(value).filter(
    (candidate): candidate is number[] =>
      Array.isArray(candidate) && candidate.every(Number.isFinite),
  )
  const range = ranges[0]

  if (!range || range.length < 2) {
    return null
  }

  const years = data.map((datum) => datum.year)

  if (years.length === 0) {
    return null
  }

  const lowerBound = Math.min(range[0], range[1])
  const upperBound = Math.max(range[0], range[1])
  const selectedYears = years.filter(
    (year) => year >= lowerBound && year <= upperBound,
  )

  if (selectedYears.length === 0) {
    return null
  }

  return {
    startYear: Math.min(...selectedYears),
    endYear: Math.max(...selectedYears),
  }
}

export function VegaLineChart({
  data,
  selectionEnabled = false,
  onSelectionChange,
  onSelectionStart,
  onSelectionComplete,
  valueTitle = 'Publications',
  valueFormat = ',d',
}: VegaLineChartProps) {
  const containerRef = useRef<HTMLDivElement>(null)
  const [error, setError] = useState(false)

  useEffect(() => {
    const container = containerRef.current

    if (!container) {
      return
    }

    let result: Result | undefined
    let disposed = false
    let selecting = false
    let latestSelection: YearSelection | null = null
    const selectionListener = (_name: string, value: unknown) => {
      latestSelection = selectionFromSignal(value, data)
      onSelectionChange?.(latestSelection)
    }
    const handlePointerDown = () => {
      selecting = true
      onSelectionStart?.()
    }
    const handlePointerUp = (event: PointerEvent) => {
      if (!selecting) {
        return
      }

      selecting = false
      onSelectionComplete?.(latestSelection, {
        x: event.clientX,
        y: event.clientY,
      })
    }

    const spec: TopLevelSpec = {
      $schema: 'https://vega.github.io/schema/vega-lite/v6.json',
      width: 'container',
      height: 220,
      autosize: { type: 'fit', contains: 'padding' },
      data: { values: data.map((datum) => ({ ...datum })) },
      ...(selectionEnabled
        ? {
            params: [
              {
                name: 'yearBrush',
                select: { type: 'interval', encodings: ['x'] },
              },
            ],
          }
        : {}),
      mark: {
        type: 'line',
        point: { filled: true, size: 96, cursor: 'crosshair' },
        strokeWidth: 2.5,
      },
      encoding: {
        color: data.some((datum) => typeof datum.series === 'string')
          ? { field: 'series', type: 'nominal', title: null }
          : { value: '#376752' },
        x: {
          field: 'year',
          type: 'quantitative',
          title: 'Publication year',
          scale: { zero: false },
          axis: { format: 'd', labelAngle: 0, tickMinStep: 1 },
        },
        y: {
          field: 'publicationCount',
          type: 'quantitative',
          title: valueTitle,
          scale: { zero: false },
        },
        tooltip: [
          { field: 'year', type: 'quantitative', title: 'Year', format: 'd' },
          {
            field: 'publicationCount',
            type: 'quantitative',
            title: valueTitle,
            format: valueFormat,
          },
          ...(data.some((datum) => typeof datum.series === 'string')
            ? [{ field: 'series', type: 'nominal' as const, title: 'Series' }]
            : []),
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

    void embed(container, spec, {
      actions: false,
      renderer: 'svg',
    })
      .then((embedResult) => {
        if (disposed) {
          embedResult.finalize()
          return
        }

        result = embedResult

        if (selectionEnabled) {
          result.view.addSignalListener('yearBrush', selectionListener)
        }
      })
      .catch((caughtError: unknown) => {
        console.error('Failed to render the line chart.', caughtError)

        if (!disposed) {
          setError(true)
        }
      })

    return () => {
      disposed = true
      container.removeEventListener('pointerdown', handlePointerDown)
      window.removeEventListener('pointerup', handlePointerUp)

      if (result && selectionEnabled) {
        result.view.removeSignalListener('yearBrush', selectionListener)
      }

      result?.finalize()
    }
  }, [
    data,
    onSelectionChange,
    onSelectionComplete,
    onSelectionStart,
    selectionEnabled,
    valueFormat,
    valueTitle,
  ])

  if (error) {
    return <p className="chart-error">The chart could not be rendered.</p>
  }

  return <div ref={containerRef} className="vega-chart" />
}
