import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type FormEvent,
  type KeyboardEvent,
} from 'react'
import {
  Background,
  BackgroundVariant,
  Controls,
  ReactFlow,
  type Edge,
  type OnNodesChange,
  useNodesInitialized,
  useReactFlow,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import {
  AnalysisNode,
  type AnalysisFlowNode,
} from './components/AnalysisNode'
import { useAppDispatch, useAppSelector } from './app/hooks'
import {
  createRootAnalysis,
  runAnalysisTool,
  setPrompt,
  setNodePosition,
} from './features/workspace/workspaceSlice'
import './App.css'

const nodeTypes = {
  analysis: AnalysisNode,
}

function FitGraph({ nodeCount }: { nodeCount: number }) {
  const nodesInitialized = useNodesInitialized()
  const { fitView } = useReactFlow()

  useEffect(() => {
    if (!nodesInitialized || nodeCount === 0) {
      return
    }

    const frame = window.requestAnimationFrame(() => {
      void fitView({ padding: 0.12, duration: 250, maxZoom: 1 })
    })

    return () => window.cancelAnimationFrame(frame)
  }, [fitView, nodeCount, nodesInitialized])

  return null
}

function SendIcon() {
  return (
    <svg aria-hidden="true" viewBox="0 0 20 20">
      <path d="m5 10 5-5 5 5M10 5v10" />
    </svg>
  )
}

function Sidebar() {
  const dispatch = useAppDispatch()
  const { currentSelection, filterStatus, history, prompt, root, rootStatus, toolStatus } = useAppSelector(
    (state) => state.workspace,
  )
  const [useSelection, setUseSelection] = useState(false)
  const inputDisabled = root !== null || rootStatus === 'loading'
  const submitDisabled = inputDisabled || !prompt.trim()

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()

    if (!submitDisabled) {
      void dispatch(createRootAnalysis(prompt))
    }
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault()

      if (!submitDisabled) {
        void dispatch(createRootAnalysis(prompt))
      }
    }
  }

  function runTool(toolId: 'author_productivity' | 'research_fields') {
    if (!root || toolStatus === 'loading' || filterStatus === 'loading') return
    void dispatch(
      runAnalysisTool({
        rootArtifactId: root.serverArtifactId,
        toolId,
        selection: useSelection ? currentSelection : null,
      }),
    )
  }

  return (
    <aside className="sidebar" aria-label="Chat sidebar">
      <div className="history" aria-label="Chat history" aria-live="polite">
        {history.map((entry) => (
          <div key={entry.id} className={`history-entry ${entry.type}`}>
            {entry.type === 'question' ? (
              <span className="history-entry__label">Question</span>
            ) : null}
            <p>{entry.message}</p>
          </div>
        ))}
      </div>

      {root ? (
        <section className="tool-test" aria-label="Tool Test">
          <div className="tool-test__header">
            <strong>Tool Test</strong>
            <label>
              <input
                type="checkbox"
                checked={useSelection}
                disabled={!currentSelection}
                onChange={(event) => setUseSelection(event.target.checked)}
              />
              {currentSelection
                ? `Use ${currentSelection.startYear}-${currentSelection.endYear}`
                : 'Full Root'}
            </label>
          </div>
          <div className="tool-test__actions">
            <button type="button" disabled={toolStatus === 'loading' || filterStatus === 'loading'} onClick={() => runTool('author_productivity')}>
              FSU authors
            </button>
            <button type="button" disabled={toolStatus === 'loading' || filterStatus === 'loading'} onClick={() => runTool('research_fields')}>
              Research fields
            </button>
          </div>
        </section>
      ) : null}

      <form className="prompt" onSubmit={handleSubmit}>
        <div className="prompt__field">
          <textarea
            id="analysis-prompt"
            aria-label="Enter prompt"
            value={root ? '' : prompt}
            onChange={(event) => dispatch(setPrompt(event.target.value))}
            onKeyDown={handleKeyDown}
            placeholder={
              rootStatus === 'loading'
                ? 'Loading...'
                : inputDisabled
                  ? 'Root created.'
                  : 'Enter prompt:'
            }
            rows={3}
            disabled={inputDisabled}
          />
          <button
            type="submit"
            aria-label="Submit prompt"
            disabled={submitDisabled}
          >
            <SendIcon />
          </button>
        </div>
      </form>
    </aside>
  )
}

function AnalysisCanvas() {
  const dispatch = useAppDispatch()
  const { children, root } = useAppSelector(
    (state) => state.workspace,
  )
  const nodes = useMemo<AnalysisFlowNode[]>(
    () => {
      if (!root) {
        return []
      }

      return [root, ...children].map((artifact) => ({
        id: artifact.id,
        type: 'analysis',
        position: artifact.position,
        data: { artifact },
        zIndex: 0,
      }))
    },
    [children, root],
  )
  const edges = useMemo<Edge[]>(
    () =>
      root
        ? children.map((child) => {
            const deltaX = child.position.x - root.position.x
            const deltaY = child.position.y - root.position.y
            const horizontal = Math.abs(deltaX) >= Math.abs(deltaY)
            const sourceHandle = horizontal
              ? deltaX >= 0
                ? 'source-right'
                : 'source-left'
              : deltaY >= 0
                ? 'source-bottom'
                : 'source-top'
            const targetHandle = horizontal
              ? deltaX >= 0
                ? 'target-left'
                : 'target-right'
              : deltaY >= 0
                ? 'target-top'
                : 'target-bottom'

            return {
              id: `${root.id}-${child.id}`,
              source: root.id,
              sourceHandle,
              target: child.id,
              targetHandle,
              type: 'smoothstep',
            }
          })
        : [],
    [children, root],
  )

  const handleNodesChange = useCallback<OnNodesChange<AnalysisFlowNode>>(
    (changes) => {
      for (const change of changes.getByType('position')) {
        if (change.type === 'position' && change.position) {
          dispatch(
            setNodePosition({ nodeId: change.id, position: change.position }),
          )
        }
      }
    },
    [dispatch],
  )

  return (
    <main className="canvas" aria-label="Analysis canvas">
      <ReactFlow<AnalysisFlowNode>
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        onNodesChange={handleNodesChange}
        minZoom={0.35}
        maxZoom={1.8}
        panOnDrag
        zoomOnDoubleClick={false}
        proOptions={{ hideAttribution: true }}
      >
        <FitGraph nodeCount={nodes.length} />
        <Background
          variant={BackgroundVariant.Dots}
          gap={20}
          size={1.25}
          color="#a4a8a5"
        />
        <Controls position="bottom-right" showInteractive={false} />
      </ReactFlow>
    </main>
  )
}

function App() {
  return (
    <div className="app-shell">
      <Sidebar />
      <AnalysisCanvas />
    </div>
  )
}

export default App
