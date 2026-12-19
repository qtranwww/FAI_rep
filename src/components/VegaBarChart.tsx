import { useEffect, useRef, useState } from 'react'
import embed, { type Result } from 'vega-embed'
import type { TopLevelSpec } from 'vega-lite'
import type {
  AnalysisSelection,
  CategoryDatum,
  PointerPosition,
} from '../features/workspace/types'

interface VegaBarChartProps {
  data: CategoryDatum[]
  selectionEnabled?: boolean
  selectionMode?: 'category' | 'year'
  onSelectionChange?: (selection: AnalysisSelection | null) => void
  onSelectionStart?: () => void
  onSelectionComplete?: (
    selection: AnalysisSelection | null,
    anchor: PointerPosition,
  ) => void
  valueTitle?: string
  valueFormat?: string
  sortDirection?: 'asc' | 'desc'
}

function categorySelectionFromSignal(value: unknown): AnalysisSelection | null {
  if (!value || typeof value !== 'object') return null
  const candidate = (value as { key?: unknown }).key
  if (!Array.isArray(candidate)) return null
  const categoryKeys = candidate
    .filter((key) => typeof key === 'string' || typeof key === 'number')
    .map(String)
    .filter((key) => key.length > 0)
  return categoryKeys.length > 0 ? { categoryKeys } : null
}

function yearSelectionFromSignal(
  value: unknown,
  data: CategoryDatum[],
): AnalysisSelection | null {
  if (!value || typeof value !== 'object') return null
  const ranges = Object.values(value).filter(
    (candidate): candidate is number[] =>
      Array.isArray(candidate) && candidate.every(Number.isFinite),
  )
  const range = ranges[0]
  const years = data.map((datum) => Number(datum.key)).filter(Number.isFinite)
  if (!range || range.length < 2 || years.length === 0) return null
  const lowerBound = Math.min(range[0], range[1])
  const upperBound = Math.max(range[0], range[1])
  const selectedYears = years.filter(
    (year) => year >= lowerBound && year <= upperBound,
  )
  if (selectedYears.length === 0) return null
  return {
    startYear: Math.min(...selectedYears),
    endYear: Math.max(...selectedYears),
  }
}

export function VegaBarChart({
  data,
  selectionEnabled = false,
  selectionMode = 'category',
  onSelectionChange,
  onSelectionStart,
  onSelectionComplete,
  valueTitle = 'Distinct publications',
  valueFormat = ',d',
  sortDirection = 'desc',
}: VegaBarChartProps) {
  const containerRef = useRef<HTMLDivElement>(null)
  const [error, setError] = useState(false)

  useEffect(() => {
    const container = containerRef.current
    if (!container) return
    let result: Result | undefined
    let disposed = false
    let selecting = false
    let latestSelection: AnalysisSelection | null = null
    const selectionListener = (_name: string, value: unknown) => {
      latestSelection = selectionMode === 'year'
        ? yearSelectionFromSignal(value, data)
        : categorySelectionFromSignal(value)
      onSelectionChange?.(latestSelection)
    }
    const handlePointerDown = () => {
      selecting = true
      onSelectionStart?.()
    }
    const handleClick = (event: MouseEvent) => {
      if (selectionMode === 'year') return
      const anchor = { x: event.clientX, y: event.clientY }
      window.setTimeout(() => {
        if (!disposed) onSelectionComplete?.(latestSelection, anchor)
      }, 0)
    }
    const handlePointerUp = (event: PointerEvent) => {
      if (!selecting || selectionMode !== 'year') return
      selecting = false
      window.setTimeout(() => {
        if (!disposed) {
          onSelectionComplete?.(latestSelection, {
            x: event.clientX,
            y: event.clientY,
          })
        }
      }, 0)
    }
    const hasSeries = data.some((datum) => typeof datum.series === 'string')
    const selectionName = selectionMode === 'year' ? 'yearBrush' : 'categoryPick'
    const spec: TopLevelSpec = {
      $schema: 'https://vega.github.io/schema/vega-lite/v6.json',
      width: 'container',
      height: 280,
      autosize: { type: 'fit', contains: 'padding' },
      data: { values: data.map((datum) => ({ ...datum })) },
      ...(selectionEnabled
        ? {
            params: [
              {
                name: selectionName,
                select: selectionMode === 'year'
                  ? { type: 'interval', encodings: ['x'] }
                  : { type: 'point', fields: ['key'], toggle: 'true' },
              },
            ],
          }
        : {}),
      mark: {
        type: 'bar',
        cornerRadiusEnd: 3,
        cursor: selectionEnabled ? (selectionMode === 'year' ? 'crosshair' : 'pointer') : 'default',
      },
      encoding: selectionMode === 'year' ? {
        color: hasSeries
          ? { field: 'series', type: 'nominal', title: null }
          : selectionEnabled
            ? { condition: { param: selectionName, value: '#315c48' }, value: '#9eb3a8' }
            : { value: '#47745f' },
        x: {
          field: 'key',
          type: 'quantitative',
          title: 'Publication year',
          scale: { zero: false },
          axis: { format: 'd', labelAngle: 0, tickMinStep: 1 },
        },
        y: {
          field: 'value',
          type: 'quantitative',
          title: valueTitle,
          scale: { zero: false },
        },
        tooltip: [
          { field: 'key', type: 'quantitative', title: 'Year', format: 'd' },
          { field: 'value', type: 'quantitative', title: valueTitle, format: valueFormat },
        ],
      } : {
        color: hasSeries
          ? { field: 'series', type: 'nominal', title: null }
          : selectionEnabled
            ? {
              condition: { param: 'categoryPick', value: '#315c48' },
              value: '#9eb3a8',
            }
            : { value: '#47745f' },
        y: {
          field: 'label',
          type: 'nominal',
          title: null,
          sort: sortDirection === 'asc' ? 'x' : '-x',
          axis: { labelLimit: 180 },
        },
        ...(hasSeries
          ? { yOffset: { field: 'series', type: 'nominal' } }
          : {}),
        x: {
          field: 'value',
          type: 'quantitative',
          title: valueTitle,
        },
        tooltip: [
          { field: 'label', type: 'nominal', title: 'Name' },
          ...(hasSeries
            ? [{ field: 'series', type: 'nominal' as const, title: 'Series' }]
            : []),
          {
            field: 'value',
            type: 'quantitative',
            title: valueTitle,
            format: valueFormat,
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
      },
    }

    setError(false)
    container.addEventListener('pointerdown', handlePointerDown)
    container.addEventListener('click', handleClick)
    window.addEventListener('pointerup', handlePointerUp)
    void embed(container, spec, { actions: false, renderer: 'svg' })
      .then((embedResult) => {
        if (disposed) embedResult.finalize()
        else {
          result = embedResult
          if (selectionEnabled) {
            result.view.addSignalListener(selectionName, selectionListener)
          }
        }
      })
      .catch((caughtError: unknown) => {
        console.error('Failed to render the bar chart.', caughtError)
        if (!disposed) setError(true)
      })

    return () => {
      disposed = true
      container.removeEventListener('pointerdown', handlePointerDown)
      container.removeEventListener('click', handleClick)
      window.removeEventListener('pointerup', handlePointerUp)
      if (result && selectionEnabled) {
        result.view.removeSignalListener(selectionName, selectionListener)
      }
      result?.finalize()
    }
  }, [
    data,
    onSelectionChange,
    onSelectionComplete,
    onSelectionStart,
    selectionEnabled,
    selectionMode,
    sortDirection,
    valueFormat,
    valueTitle,
  ])

  if (error) return <p className="chart-error">The chart could not be rendered.</p>
  return <div ref={containerRef} className="vega-chart" />
}
