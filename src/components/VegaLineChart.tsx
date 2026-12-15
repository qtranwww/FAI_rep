import { useEffect, useRef, useState } from 'react'
import embed, { type Result } from 'vega-embed'
import type { TopLevelSpec } from 'vega-lite'
import type {
  PublicationDatum,
  YearSelection,
} from '../features/workspace/types'

interface VegaLineChartProps {
  data: PublicationDatum[]
  selectionEnabled?: boolean
  onSelectionChange?: (selection: YearSelection | null) => void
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

  const nearestYear = (value: number) =>
    years.reduce((nearest, year) =>
      Math.abs(year - value) < Math.abs(nearest - value) ? year : nearest,
    )
  const firstYear = nearestYear(range[0])
  const secondYear = nearestYear(range[1])

  return {
    startYear: Math.min(firstYear, secondYear),
    endYear: Math.max(firstYear, secondYear),
  }
}

export function VegaLineChart({
  data,
  selectionEnabled = false,
  onSelectionChange,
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
    const selectionListener = (_name: string, value: unknown) => {
      onSelectionChange?.(selectionFromSignal(value, data))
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
        color: '#376752',
        strokeWidth: 2.5,
      },
      encoding: {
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
          title: 'Publications',
          scale: { zero: false },
        },
        tooltip: [
          { field: 'year', type: 'quantitative', title: 'Year', format: 'd' },
          {
            field: 'publicationCount',
            type: 'quantitative',
            title: 'Publications',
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
        console.error('Failed to render the demo chart.', caughtError)

        if (!disposed) {
          setError(true)
        }
      })

    return () => {
      disposed = true

      if (result && selectionEnabled) {
        result.view.removeSignalListener('yearBrush', selectionListener)
      }

      result?.finalize()
    }
  }, [data, onSelectionChange, selectionEnabled])

  if (error) {
    return <p className="chart-error">The demo chart could not be rendered.</p>
  }

  return <div ref={containerRef} className="vega-chart" />
}
