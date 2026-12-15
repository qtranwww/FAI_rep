import { useCallback, useMemo, type FormEvent, type KeyboardEvent } from 'react'
import {
  Background,
  BackgroundVariant,
  Controls,
  ReactFlow,
  type OnNodesChange,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import {
  AnalysisNode,
  type AnalysisFlowNode,
} from './components/AnalysisNode'
import { useAppDispatch, useAppSelector } from './app/hooks'
import {
  setPrompt,
  setRootPosition,
  submitPrompt,
} from './features/workspace/workspaceSlice'
import './App.css'

const nodeTypes = {
  analysis: AnalysisNode,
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
  const { history, prompt, root } = useAppSelector((state) => state.workspace)
  const inputDisabled = root !== null
  const submitDisabled = inputDisabled || !prompt.trim()

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()

    if (!submitDisabled) {
      dispatch(submitPrompt())
    }
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault()

      if (!submitDisabled) {
        dispatch(submitPrompt())
      }
    }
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

      <form className="prompt" onSubmit={handleSubmit}>
        <div className="prompt__field">
          <textarea
            id="analysis-prompt"
            aria-label="Enter prompt"
            value={prompt}
            onChange={(event) => dispatch(setPrompt(event.target.value))}
            onKeyDown={handleKeyDown}
            placeholder={inputDisabled ? 'Root analysis created.' : 'Enter prompt:'}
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
  const root = useAppSelector((state) => state.workspace.root)
  const nodes = useMemo<AnalysisFlowNode[]>(
    () =>
      root
        ? [
            {
              id: root.id,
              type: 'analysis',
              position: root.position,
              data: { artifact: root },
            },
          ]
        : [],
    [root],
  )

  const handleNodesChange = useCallback<OnNodesChange<AnalysisFlowNode>>(
    (changes) => {
      const positionChange = changes
        .getByType('position')
        .find((change) => change.position)

      if (positionChange?.type === 'position' && positionChange.position) {
        dispatch(setRootPosition(positionChange.position))
      }
    },
    [dispatch],
  )

  return (
    <main className="canvas" aria-label="Analysis canvas">
      <ReactFlow<AnalysisFlowNode>
        nodes={nodes}
        edges={[]}
        nodeTypes={nodeTypes}
        onNodesChange={handleNodesChange}
        minZoom={0.35}
        maxZoom={1.8}
        panOnDrag
        zoomOnDoubleClick={false}
        proOptions={{ hideAttribution: true }}
      >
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
