import {
  Handle,
  Position as FlowPosition,
  type Node,
  type NodeProps,
} from '@xyflow/react'
import { useCallback, useMemo, useState, type FormEvent } from 'react'
import { createPortal } from 'react-dom'
import { useAppDispatch, useAppSelector } from '../app/hooks'
import {
  applyFiltering,
  clearSelectionAnchor,
  completeSelection,
  createChildAnalysis,
  deleteChildAnalysis,
  setCurrentSelection,
} from '../features/workspace/workspaceSlice'
import type {
  AnalysisArtifact,
  AnalysisSelection,
  CategoryDatum,
  PointerPosition,
  PublicationDatum,
  ProportionDatum,
  ScatterDatum,
} from '../features/workspace/types'
import { VegaBarChart } from './VegaBarChart'
import { VegaLineChart } from './VegaLineChart'
import { VegaDonutChart } from './VegaDonutChart'
import { VegaScatterChart } from './VegaScatterChart'

export type AnalysisNodeData = { artifact: AnalysisArtifact }
export type AnalysisFlowNode = Node<AnalysisNodeData, 'analysis'>

function encodedValue(
  row: Record<string, string | number | null>,
  field: string | undefined,
) {
  return field ? row[field] : undefined
}

function chartData(artifact: AnalysisArtifact) {
  const result = artifact.result
  if (!result) return artifact.data
  const { encodings, rows } = result
  if (artifact.plan.chartType === 'line') {
    return rows.map((row) => ({
      year: Number(encodedValue(row, encodings.x)),
      publicationCount: encodedValue(row, encodings.y) as number | null,
      ...(encodings.color
        ? { series: String(encodedValue(row, encodings.color)) }
        : {}),
    }))
  }
  if (artifact.plan.chartType === 'scatter') {
    return rows.map((row) => ({
      key: String(encodedValue(row, encodings.key)),
      label: String(encodedValue(row, encodings.label)),
      publicationYear: Number(encodedValue(row, encodings.x)),
      citationCount: Number(encodedValue(row, encodings.y)),
    }))
  }
  const values = rows.map((row) => Number(encodedValue(row, encodings.value)))
  const total = values.reduce((sum, value) => sum + value, 0)
  return rows.map((row, index) => ({
    key: typeof row.markKey === 'string'
      ? row.markKey
      : result.selectionFields.length > 1
      ? JSON.stringify(result.selectionFields.map((field) => row[field]))
      : String(encodedValue(row, encodings.key)),
    label: String(encodedValue(row, encodings.label)),
    value: values[index],
    ...(encodings.color
      ? { series: String(encodedValue(row, encodings.color)) }
      : {}),
    ...(artifact.plan.chartType === 'donut'
      ? { percentage: total === 0 ? 0 : (values[index] * 100) / total }
      : {}),
  }))
}

export function AnalysisNode({ data }: NodeProps<AnalysisFlowNode>) {
  const { artifact } = data
  const renderedData = useMemo(() => chartData(artifact), [artifact])
  const barSelectionField = artifact.result?.selectionFields[0]
  const barSelectionMode = artifact.result?.fields.some(
    (field) =>
      field.id === barSelectionField &&
      field.role === 'dimension' &&
      field.type === 'integer',
  ) ? 'year' : 'category'
  const dispatch = useAppDispatch()
  const [askSelectionKey, setAskSelectionKey] = useState<string | null>(null)
  const [question, setQuestion] = useState('')
  const {
    currentSelection,
    deletingArtifactIds,
    filterStatus,
    root,
    selectionAnchor,
    toolStatus,
  } = useAppSelector((state) => state.workspace)
  const deleting = deletingArtifactIds.includes(artifact.serverArtifactId)
  const handleSelectionChange = useCallback(
    (selection: AnalysisSelection | null) => dispatch(setCurrentSelection(selection)),
    [dispatch],
  )
  const handleSelectionComplete = useCallback(
    (selection: AnalysisSelection | null, anchor: PointerPosition) =>
      dispatch(completeSelection({ selection, anchor })),
    [dispatch],
  )
  const handleSelectionStart = useCallback(
    () => {
      setAskSelectionKey(null)
      setQuestion('')
      dispatch(clearSelectionAnchor())
    },
    [dispatch],
  )

  const selectionKey = currentSelection
    ? JSON.stringify(currentSelection)
    : null
  const askOpen = selectionKey !== null && askSelectionKey === selectionKey
  const selectionLabel = currentSelection
    ? 'categoryKeys' in currentSelection
      ? `${currentSelection.categoryKeys.length} categories`
      : 'minCitations' in currentSelection
        ? 'startYear' in currentSelection
          ? `${currentSelection.startYear}-${currentSelection.endYear}, ${currentSelection.minCitations}-${currentSelection.maxCitations} citations`
          : `${currentSelection.minCitations}-${currentSelection.maxCitations} citations`
      : `${currentSelection.startYear}-${currentSelection.endYear}`
    : ''

  function submitSelectedQuestion(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (
      !root ||
      !currentSelection ||
      !question.trim() ||
      toolStatus === 'loading' ||
      filterStatus === 'loading'
    ) return
    void dispatch(
      createChildAnalysis({
        rootArtifactId: root.serverArtifactId,
        prompt: question,
        selection: currentSelection,
      }),
    )
    setQuestion('')
    setAskSelectionKey(null)
  }

  function filterChildren() {
    if (
      !root ||
      !currentSelection ||
      toolStatus === 'loading' ||
      filterStatus === 'loading'
    ) return
    void dispatch(
      applyFiltering({
        rootArtifactId: root.serverArtifactId,
        selection: currentSelection,
      }),
    )
  }

  function deleteChild() {
    if (
      artifact.kind !== 'child' ||
      deleting ||
      !window.confirm(`Delete ${artifact.id}?`)
    ) return
    void dispatch(deleteChildAnalysis({
      artifactId: artifact.serverArtifactId,
      nodeId: artifact.id,
    }))
  }

  return (
    <>
      <article className="analysis-node">
        {artifact.kind === 'child' ? (
          <>
            <Handle id="target-top" type="target" position={FlowPosition.Top} />
            <Handle id="target-right" type="target" position={FlowPosition.Right} />
            <Handle id="target-bottom" type="target" position={FlowPosition.Bottom} />
            <Handle id="target-left" type="target" position={FlowPosition.Left} />
          </>
        ) : null}
        <header className="analysis-node__header">
          <span>{artifact.id}</span>
          <div className="analysis-node__header-actions nodrag">
            <span className="source-label">{artifact.sourceLabel}</span>
            {artifact.kind === 'child' ? (
              <button
                type="button"
                className="analysis-node__delete"
                aria-label={`Delete ${artifact.id}`}
                title={`Delete ${artifact.id}`}
                disabled={deleting}
                onClick={deleteChild}
              >
                ×
              </button>
            ) : null}
          </div>
        </header>
        <div className="analysis-node__body">
          <h2>{artifact.title}</h2>
          <p>{artifact.description}</p>
          <div className="nodrag nowheel nopan" aria-label={artifact.title}>
            {artifact.plan.chartType === 'line' ? (
              <VegaLineChart
                data={renderedData as PublicationDatum[]}
                selectionEnabled={artifact.kind === 'root'}
                onSelectionChange={handleSelectionChange}
                onSelectionStart={handleSelectionStart}
                onSelectionComplete={handleSelectionComplete}
                valueTitle={artifact.plan.valueTitle}
                valueFormat={artifact.plan.valueFormat}
              />
            ) : artifact.plan.chartType === 'scatter' ? (
              <VegaScatterChart
                data={renderedData as ScatterDatum[]}
                selectionEnabled={artifact.kind === 'root'}
                onSelectionChange={handleSelectionChange}
                onSelectionStart={handleSelectionStart}
                onSelectionComplete={handleSelectionComplete}
              />
            ) : artifact.plan.chartType === 'donut' ? (
              <VegaDonutChart
                data={renderedData as ProportionDatum[]}
                selectionEnabled={artifact.kind === 'root'}
                onSelectionChange={handleSelectionChange}
                onSelectionStart={handleSelectionStart}
                onSelectionComplete={handleSelectionComplete}
              />
            ) : (
              <VegaBarChart
                data={renderedData as CategoryDatum[]}
                selectionEnabled={artifact.kind === 'root'}
                selectionMode={barSelectionMode}
                onSelectionChange={handleSelectionChange}
                onSelectionStart={handleSelectionStart}
                onSelectionComplete={handleSelectionComplete}
                valueTitle={artifact.plan.valueTitle}
                valueFormat={artifact.plan.valueFormat}
                sortDirection={
                  artifact.plan.sort === 'value_asc' ? 'asc' : 'desc'
                }
              />
            )}
          </div>
          <details className="analysis-details nodrag nowheel nopan">
            <summary>Details</summary>
            <dl>
              <div><dt>Source</dt><dd>{artifact.plan.source}</dd></div>
              <div><dt>Dimension</dt><dd>{artifact.plan.dimension}</dd></div>
              <div><dt>Metric</dt><dd>{artifact.plan.metric}</dd></div>
              <div><dt>Root scope</dt><dd>{artifact.diagnostics.rootScopeCount}</dd></div>
              <div><dt>Effective scope</dt><dd>{artifact.diagnostics.effectiveScopeCount}</dd></div>
              <div><dt>Validation</dt><dd>{artifact.diagnostics.validation}</dd></div>
              {artifact.diagnostics.agentDelegations !== undefined ? (
                <div><dt>Agent delegations</dt><dd>{artifact.diagnostics.agentDelegations}</dd></div>
              ) : null}
              {artifact.diagnostics.toolCallCount !== undefined ? (
                <div><dt>Harness tool calls</dt><dd>{artifact.diagnostics.toolCallCount}</dd></div>
              ) : null}
              {artifact.diagnostics.harnessElapsedMs !== undefined ? (
                <div><dt>Harness time</dt><dd>{artifact.diagnostics.harnessElapsedMs} ms</dd></div>
              ) : null}
              {artifact.diagnostics.executionElapsedMs !== undefined ? (
                <div><dt>Execution time</dt><dd>{artifact.diagnostics.executionElapsedMs} ms</dd></div>
              ) : null}
              {artifact.diagnostics.contributingWorkCount !== undefined ? (
                <div><dt>Contributing works</dt><dd>{artifact.diagnostics.contributingWorkCount}</dd></div>
              ) : null}
              {artifact.diagnostics.harnessTrace?.length ? (
                <>
                  <div>
                    <dt>Harness</dt>
                    <dd>{artifact.diagnostics.harnessTrace.map((event) => `${event.actor}:${event.action}`).join(' → ')}</dd>
                  </div>
                </>
              ) : null}
              {artifact.diagnostics.orchestrator ? (
                <>
                  <div>
                    <dt>Model</dt>
                    <dd>{artifact.diagnostics.orchestrator.model}</dd>
                  </div>
                  <div>
                    <dt>OpenCode session</dt>
                    <dd>{artifact.diagnostics.orchestrator.sessionId ?? 'unknown'}</dd>
                  </div>
                </>
              ) : null}
              {artifact.diagnostics.revisionCount !== undefined ? (
                <div><dt>Revisions</dt><dd>{artifact.diagnostics.revisionCount}</dd></div>
              ) : null}
              {artifact.plan.populationConvention ? (
                <div><dt>Convention</dt><dd>{artifact.plan.populationConvention}</dd></div>
              ) : null}
              {artifact.plan.denominatorConvention ? (
                <div><dt>Denominator</dt><dd>{artifact.plan.denominatorConvention}</dd></div>
              ) : null}
              {artifact.plan.operations?.length ? (
                <div><dt>Operations</dt><dd>{artifact.plan.operations.join(' → ')}</dd></div>
              ) : null}
            </dl>
            {artifact.plan.canonicalPlan ? (
              <>
                <span>Canonical plan v{artifact.plan.planVersion ?? 2}</span>
                <code>{JSON.stringify(artifact.plan.canonicalPlan)}</code>
              </>
            ) : null}
            {artifact.diagnostics.validatedIntent ? (
              <>
                <span>Validated intent</span>
                <code>{JSON.stringify(artifact.diagnostics.validatedIntent)}</code>
              </>
            ) : null}
            {artifact.diagnostics.executionEvidence ? (
              <>
                <span>Execution evidence</span>
                <code>{JSON.stringify(artifact.diagnostics.executionEvidence)}</code>
              </>
            ) : null}
            <span>Parameterized SQL</span>
            <code>{artifact.diagnostics.sql}</code>
            <span>Parameters</span>
            <code>{JSON.stringify(artifact.diagnostics.parameters)}</code>
          </details>
        </div>
        {artifact.kind === 'root' ? (
          <>
            <Handle id="source-top" type="source" position={FlowPosition.Top} />
            <Handle id="source-right" type="source" position={FlowPosition.Right} />
            <Handle id="source-bottom" type="source" position={FlowPosition.Bottom} />
            <Handle id="source-left" type="source" position={FlowPosition.Left} />
          </>
        ) : null}
      </article>
      {artifact.kind === 'root' && currentSelection && selectionAnchor
        ? createPortal(
            askOpen ? (
              <form
                className="inline-question question-toolbar"
                onSubmit={submitSelectedQuestion}
                style={{
                  position: 'fixed',
                  left: Math.max(8, Math.min(selectionAnchor.x + 12, window.innerWidth - 408)),
                  top: Math.max(8, Math.min(selectionAnchor.y + 12, window.innerHeight - 112)),
                  zIndex: 3000,
                }}
              >
                <span>{selectionLabel}</span>
                <textarea
                  autoFocus
                  aria-label="Ask question"
                  value={question}
                  onChange={(event) => setQuestion(event.target.value)}
                  placeholder="Enter prompt:"
                />
                <button type="submit" disabled={!question.trim() || toolStatus === 'loading'}>
                  Ask
                </button>
              </form>
            ) : (
              <div
                className="floating-actions"
              style={{
                left: Math.max(8, Math.min(selectionAnchor.x + 12, window.innerWidth - 310)),
                top: Math.max(8, Math.min(selectionAnchor.y + 12, window.innerHeight - 52)),
              }}
            >
              <button
                type="button"
                disabled={toolStatus === 'loading' || filterStatus === 'loading'}
                onClick={() => {
                  setQuestion('')
                  setAskSelectionKey(selectionKey)
                }}
              >
                Ask Question
              </button>
              <button type="button" disabled={toolStatus === 'loading' || filterStatus === 'loading'} onClick={filterChildren}>
                Filtering
              </button>
              </div>
            ),
            document.body,
          )
        : null}
    </>
  )
}
