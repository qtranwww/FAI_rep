import {
  Handle,
  Position as FlowPosition,
  type Node,
  type NodeProps,
} from '@xyflow/react'
import { useCallback, useState, type FormEvent } from 'react'
import { createPortal } from 'react-dom'
import { useAppDispatch, useAppSelector } from '../app/hooks'
import {
  applyFiltering,
  clearSelectionAnchor,
  completeSelection,
  createChildAnalysis,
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

export function AnalysisNode({ data }: NodeProps<AnalysisFlowNode>) {
  const { artifact } = data
  const dispatch = useAppDispatch()
  const [askSelectionKey, setAskSelectionKey] = useState<string | null>(null)
  const [question, setQuestion] = useState('')
  const {
    currentSelection,
    filterStatus,
    root,
    selectionAnchor,
    toolStatus,
  } = useAppSelector((state) => state.workspace)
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
        ? `${currentSelection.startYear}-${currentSelection.endYear}, ${currentSelection.minCitations}-${currentSelection.maxCitations} citations`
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
          <span className="source-label">{artifact.sourceLabel}</span>
        </header>
        <div className="analysis-node__body">
          <h2>{artifact.title}</h2>
          <p>{artifact.description}</p>
          <div className="nodrag nowheel nopan" aria-label={artifact.title}>
            {artifact.plan.chartType === 'line' ? (
              <VegaLineChart
                data={artifact.data as PublicationDatum[]}
                selectionEnabled={artifact.kind === 'root'}
                onSelectionChange={handleSelectionChange}
                onSelectionStart={handleSelectionStart}
                onSelectionComplete={handleSelectionComplete}
                valueTitle={artifact.plan.valueTitle}
                valueFormat={artifact.plan.valueFormat}
              />
            ) : artifact.plan.chartType === 'scatter' ? (
              <VegaScatterChart
                data={artifact.data as ScatterDatum[]}
                selectionEnabled={artifact.kind === 'root'}
                onSelectionChange={handleSelectionChange}
                onSelectionStart={handleSelectionStart}
                onSelectionComplete={handleSelectionComplete}
              />
            ) : artifact.plan.chartType === 'donut' ? (
              <VegaDonutChart
                data={artifact.data as ProportionDatum[]}
                selectionEnabled={artifact.kind === 'root'}
                onSelectionChange={handleSelectionChange}
                onSelectionStart={handleSelectionStart}
                onSelectionComplete={handleSelectionComplete}
              />
            ) : (
              <VegaBarChart
                data={artifact.data as CategoryDatum[]}
                selectionEnabled={artifact.kind === 'root'}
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
              <div><dt>Model calls</dt><dd>{artifact.diagnostics.modelCalls}</dd></div>
              {artifact.diagnostics.agentTrace?.length ? (
                <>
                  <div>
                    <dt>Agents</dt>
                    <dd>{artifact.diagnostics.agentTrace.map((trace) => trace.agent).join(' → ')}</dd>
                  </div>
                  <div>
                    <dt>Model</dt>
                    <dd>{artifact.diagnostics.agentTrace[0].model}</dd>
                  </div>
                  <div>
                    <dt>OpenCode sessions</dt>
                    <dd>{artifact.diagnostics.agentTrace.map((trace) => trace.sessionId ?? 'unknown').join(', ')}</dd>
                  </div>
                </>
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
