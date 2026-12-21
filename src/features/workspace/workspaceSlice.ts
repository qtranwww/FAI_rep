import {
  createAction,
  createAsyncThunk,
  createSlice,
  type PayloadAction,
} from '@reduxjs/toolkit'
import type {
  AnalysisArtifact,
  AnalysisSelection,
  ChildAnalysisResponse,
  DeleteAnalysisResponse,
  EffectiveParameters,
  FilterAnalysisResponse,
  HistoryEntry,
  PointerPosition,
  Position,
  RootAnalysisResponse,
} from './types'

interface StageProgress {
  agent?: string
  state?: string
}

class AnalysisStreamError extends Error {}

export const setProgressMessage = createAction<string | null>(
  'workspace/setProgressMessage',
)

function stageProgressLabel(progress: StageProgress): string | null {
  if (progress.agent === 'stage-driver' && progress.state === 'finalizing') {
    return 'Saving…'
  }
  if (progress.state !== 'started') return null
  if (progress.agent === 'canvas-planner') return 'Planning…'
  if (progress.agent === 'canvas-executor') return 'Running query…'
  if (progress.agent === 'canvas-visualizer') return 'Choosing chart…'
  if (progress.agent === 'canvas-evaluator') return 'Checking result…'
  return null
}

async function postAnalysisStream<Result>(
  url: string,
  body: unknown,
  onProgress: (progress: StageProgress) => void,
): Promise<Result> {
  const response = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!response.ok) {
    const payload = await response.json().catch(() => ({})) as { message?: string }
    throw new AnalysisStreamError(payload.message ?? 'Analysis failed.')
  }
  if (!response.body) {
    throw new AnalysisStreamError('Analysis stream is unavailable.')
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  while (true) {
    const { done, value } = await reader.read()
    buffer += decoder.decode(value, { stream: !done })
    let boundary = buffer.indexOf('\n\n')
    while (boundary >= 0) {
      const frame = buffer.slice(0, boundary)
      buffer = buffer.slice(boundary + 2)
      boundary = buffer.indexOf('\n\n')
      if (!frame || frame.startsWith(':')) continue
      let eventName = ''
      const dataLines: string[] = []
      for (const line of frame.split('\n')) {
        if (line.startsWith('event:')) eventName = line.slice(6).trim()
        if (line.startsWith('data:')) dataLines.push(line.slice(5).trimStart())
      }
      if (!eventName || dataLines.length === 0) continue
      let payload: unknown
      try {
        payload = JSON.parse(dataLines.join('\n'))
      } catch {
        throw new AnalysisStreamError('Analysis stream returned invalid data.')
      }
      if (eventName === 'progress') {
        onProgress(payload as StageProgress)
      } else if (eventName === 'error') {
        const error = payload as { message?: string }
        throw new AnalysisStreamError(error.message ?? 'Analysis failed.')
      } else if (eventName === 'result') {
        return payload as Result
      }
    }
    if (done) break
  }
  throw new AnalysisStreamError('Analysis stream ended without a result.')
}

export const createRootAnalysis = createAsyncThunk<
  RootAnalysisResponse,
  string,
  { rejectValue: string }
>('workspace/createRootAnalysis', async (prompt, { dispatch, rejectWithValue }) => {
  try {
    return await postAnalysisStream<RootAnalysisResponse>(
      '/api/analyses/root/stream',
      { prompt },
      (progress) => {
        const label = stageProgressLabel(progress)
        if (label) dispatch(setProgressMessage(label))
      },
    )
  } catch (error) {
    return rejectWithValue(
      error instanceof AnalysisStreamError
        ? error.message
        : 'Cannot reach the Flask API. Start the backend and try again.',
    )
  }
})

interface ChildRequest {
  rootArtifactId: string
  prompt: string
  selection: AnalysisSelection | null
}

export const createChildAnalysis = createAsyncThunk<
  ChildAnalysisResponse,
  ChildRequest,
  { rejectValue: string }
>('workspace/createChildAnalysis', async (request, { dispatch, rejectWithValue }) => {
  try {
    return await postAnalysisStream<ChildAnalysisResponse>(
      '/api/analyses/child/stream',
      request,
      (progress) => {
        const label = stageProgressLabel(progress)
        if (label) dispatch(setProgressMessage(label))
      },
    )
  } catch (error) {
    return rejectWithValue(
      error instanceof AnalysisStreamError
        ? error.message
        : 'Cannot reach the Flask API. Start the backend and try again.',
    )
  }
})

interface FilterRequest {
  rootArtifactId: string
  selection: AnalysisSelection
}

export const applyFiltering = createAsyncThunk<
  FilterAnalysisResponse,
  FilterRequest,
  { rejectValue: string }
>('workspace/applyFiltering', async (request, { rejectWithValue }) => {
  try {
    const response = await fetch('/api/analyses/filter', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(request),
    })
    const body = (await response.json()) as FilterAnalysisResponse & {
      message?: string
    }
    if (!response.ok) {
      return rejectWithValue(body.message ?? 'Filtering failed.')
    }
    return body
  } catch {
    return rejectWithValue(
      'Cannot reach the Flask API. Start the backend and try again.',
    )
  }
})

interface DeleteChildRequest {
  artifactId: string
  nodeId: string
}

export const deleteChildAnalysis = createAsyncThunk<
  DeleteAnalysisResponse,
  DeleteChildRequest,
  { rejectValue: string }
>('workspace/deleteChildAnalysis', async (request, { rejectWithValue }) => {
  try {
    const response = await fetch(
      `/api/analyses/${encodeURIComponent(request.artifactId)}`,
      { method: 'DELETE' },
    )
    const body = (await response.json()) as DeleteAnalysisResponse & {
      message?: string
    }
    if (!response.ok) {
      return rejectWithValue(body.message ?? 'Could not delete the BM.')
    }
    return body
  } catch {
    return rejectWithValue(
      'Cannot reach the Flask API. Start the backend and try again.',
    )
  }
})

interface WorkspaceState {
  prompt: string
  root: AnalysisArtifact | null
  children: AnalysisArtifact[]
  currentSelection: AnalysisSelection | null
  lastAppliedFilter: AnalysisSelection | null
  effectiveParameters: Record<string, EffectiveParameters>
  selectionAnchor: PointerPosition | null
  history: HistoryEntry[]
  nextHistoryId: number
  rootStatus: 'idle' | 'loading'
  toolStatus: 'idle' | 'loading'
  filterStatus: 'idle' | 'loading'
  deletingArtifactIds: string[]
  progressMessage: string | null
}

const initialState: WorkspaceState = {
  prompt: '',
  root: null,
  children: [],
  currentSelection: null,
  lastAppliedFilter: null,
  effectiveParameters: {},
  selectionAnchor: null,
  history: [],
  nextHistoryId: 1,
  rootStatus: 'idle',
  toolStatus: 'idle',
  filterStatus: 'idle',
  deletingArtifactIds: [],
  progressMessage: null,
}

function addHistory(
  state: WorkspaceState,
  type: HistoryEntry['type'],
  message: string,
) {
  state.history.push({ id: state.nextHistoryId, type, message })
  state.nextHistoryId += 1
}

function selectionLabel(selection: AnalysisSelection | null): string {
  if (!selection) return 'full Root Scope'
  if ('categoryKeys' in selection) {
    return `${selection.categoryKeys.length} categories`
  }
  if ('minCitations' in selection) {
    const yearLabel = 'startYear' in selection
      ? `${selection.startYear}-${selection.endYear}, `
      : ''
    return `${yearLabel}${selection.minCitations}-${selection.maxCitations} citations`
  }
  return `${selection.startYear}-${selection.endYear}`
}

function getChildPosition(root: Position, childIndex: number): Position {
  const direction = childIndex % 4
  const ring = Math.floor(childIndex / 4) + 1
  const horizontalDistance = 570 * ring
  const verticalDistance = 440 * ring
  if (direction === 0) return { x: root.x + horizontalDistance, y: root.y }
  if (direction === 1) return { x: root.x, y: root.y + verticalDistance }
  if (direction === 2) return { x: root.x - horizontalDistance, y: root.y }
  return { x: root.x, y: root.y - verticalDistance }
}

function childPositionIndex(nodeId: string, fallback: number): number {
  const nodeNumber = Number(nodeId.slice(2))
  return Number.isInteger(nodeNumber) && nodeNumber >= 2
    ? nodeNumber - 2
    : fallback
}

const workspaceSlice = createSlice({
  name: 'workspace',
  initialState,
  reducers: {
    setPrompt(state, action: PayloadAction<string>) {
      state.prompt = action.payload
    },
    setNodePosition(
      state,
      action: PayloadAction<{ nodeId: string; position: Position }>,
    ) {
      const { nodeId, position } = action.payload
      if (state.root?.id === nodeId) {
        state.root.position = position
        return
      }
      const child = state.children.find((artifact) => artifact.id === nodeId)
      if (child) child.position = position
    },
    setCurrentSelection(state, action: PayloadAction<AnalysisSelection | null>) {
      state.currentSelection = action.payload
      if (action.payload === null) state.selectionAnchor = null
    },
    completeSelection(
      state,
      action: PayloadAction<{
        selection: AnalysisSelection | null
        anchor: PointerPosition
      }>,
    ) {
      state.currentSelection = action.payload.selection
      state.selectionAnchor = action.payload.selection
        ? action.payload.anchor
        : null
    },
    clearSelectionAnchor(state) {
      state.selectionAnchor = null
    },
  },
  extraReducers: (builder) => {
    builder
      .addCase(setProgressMessage, (state, action) => {
        state.progressMessage = action.payload
      })
      .addCase(createRootAnalysis.pending, (state, action) => {
        if (state.root || state.rootStatus === 'loading') return
        state.rootStatus = 'loading'
        state.progressMessage = null
        state.prompt = ''
        addHistory(state, 'question', action.meta.arg.trim())
      })
      .addCase(createRootAnalysis.fulfilled, (state, action) => {
        if (state.root) {
          state.rootStatus = 'idle'
          state.progressMessage = null
          return
        }
        state.root = {
          id: 'BM1',
          serverArtifactId: action.payload.artifactId,
          kind: 'root',
          parentId: null,
          title: action.payload.title,
          description: action.payload.description,
          sourceLabel: action.payload.sourceLabel,
          prompt: action.meta.arg.trim(),
          plan: action.payload.plan,
          diagnostics: action.payload.diagnostics,
          position: { x: 120, y: 80 },
          linkedSelection: null,
          data: action.payload.data,
          result: action.payload.result,
          provenance: action.payload.provenance,
        }
        state.rootStatus = 'idle'
        state.progressMessage = null
        addHistory(state, 'success', 'Created BM1 with materialized Root Scope.')
        if (action.payload.adaptationNotice) {
          addHistory(state, 'notice', action.payload.adaptationNotice)
        }
      })
      .addCase(createRootAnalysis.rejected, (state, action) => {
        state.rootStatus = 'idle'
        state.progressMessage = null
        addHistory(state, 'error', action.payload ?? 'Root analysis failed.')
      })
      .addCase(createChildAnalysis.pending, (state, action) => {
        if (state.toolStatus === 'loading') return
        state.toolStatus = 'loading'
        state.progressMessage = null
        state.prompt = ''
        state.selectionAnchor = null
        addHistory(state, 'question', action.meta.arg.prompt.trim())
      })
      .addCase(createChildAnalysis.fulfilled, (state, action) => {
        if (!state.root) {
          state.toolStatus = 'idle'
          state.progressMessage = null
          return
        }
        const child: AnalysisArtifact = {
          id: action.payload.nodeId,
          serverArtifactId: action.payload.artifactId,
          kind: 'child',
          parentId: state.root.id,
          title: action.payload.title,
          description: action.payload.description,
          sourceLabel: action.payload.sourceLabel,
          prompt: action.meta.arg.prompt.trim(),
          plan: action.payload.plan,
          diagnostics: action.payload.diagnostics,
          position: getChildPosition(
            state.root.position,
            childPositionIndex(action.payload.nodeId, state.children.length),
          ),
          linkedSelection: action.payload.linkedSelection,
          data: action.payload.data,
          result: action.payload.result,
        }
        state.children.push(child)
        state.effectiveParameters[child.id] = {
          linkedSelection: child.linkedSelection,
        }
        state.toolStatus = 'idle'
        state.progressMessage = null
        addHistory(state, 'success', `Created ${child.id}; validation passed.`)
        if (action.payload.adaptationNotice) {
          addHistory(state, 'notice', action.payload.adaptationNotice)
        }
      })
      .addCase(createChildAnalysis.rejected, (state, action) => {
        state.toolStatus = 'idle'
        state.progressMessage = null
        addHistory(state, 'error', action.payload ?? 'Child analysis failed.')
      })
      .addCase(applyFiltering.pending, (state, action) => {
        if (state.filterStatus === 'loading') return
        state.filterStatus = 'loading'
        state.selectionAnchor = null
        addHistory(
          state,
          'question',
          `Filtering: ${selectionLabel(action.meta.arg.selection)}`,
        )
      })
      .addCase(applyFiltering.fulfilled, (state, action) => {
        state.filterStatus = 'idle'
        if (
          action.payload.children.length === 0 &&
          action.payload.skipped.length === 0
        ) {
          addHistory(
            state,
            'success',
            action.payload.message ?? 'No child analyses were available; nothing changed.',
          )
          return
        }
        const updates = new Map(
          action.payload.children.map((child) => [child.artifactId, child]),
        )
        state.children = state.children.map((child) => {
          const update = updates.get(child.serverArtifactId)
          if (!update) return child
          state.effectiveParameters[child.id] = {
            linkedSelection: { ...action.payload.selection },
          }
          return {
            ...child,
            title: update.title,
            description: update.description,
            sourceLabel: update.sourceLabel,
            plan: update.plan,
            diagnostics: update.diagnostics,
            linkedSelection: { ...update.linkedSelection },
            data: update.data,
            result: update.result,
          }
        })
        if (action.payload.children.length > 0) {
          state.lastAppliedFilter = { ...action.payload.selection }
        }
        if (action.payload.skipped.length > 0) {
          const skippedNodes = action.payload.skipped
            .map((child) => child.nodeId)
            .join(', ')
          addHistory(
            state,
            'notice',
            `Skipped ${skippedNodes}; they still show their previous numbers.`,
          )
        }
        const diagnostics = action.payload.diagnostics
        addHistory(
          state,
          'success',
          action.payload.message ??
            `Filtered ${diagnostics.childCount} child analyses in ${diagnostics.elapsedMs} ms; agent delegations: ${diagnostics.agentDelegations}; harness tool calls: ${diagnostics.toolCallCount}.`,
        )
      })
      .addCase(applyFiltering.rejected, (state, action) => {
        state.filterStatus = 'idle'
        addHistory(state, 'error', action.payload ?? 'Filtering failed.')
      })
      .addCase(deleteChildAnalysis.pending, (state, action) => {
        const artifactId = action.meta.arg.artifactId
        if (!state.deletingArtifactIds.includes(artifactId)) {
          state.deletingArtifactIds.push(artifactId)
        }
      })
      .addCase(deleteChildAnalysis.fulfilled, (state, action) => {
        state.deletingArtifactIds = state.deletingArtifactIds.filter(
          (artifactId) => artifactId !== action.payload.artifactId,
        )
        state.children = state.children.filter(
          (child) => child.serverArtifactId !== action.payload.artifactId,
        )
        delete state.effectiveParameters[action.payload.nodeId]
        addHistory(state, 'success', `Deleted ${action.payload.nodeId}.`)
      })
      .addCase(deleteChildAnalysis.rejected, (state, action) => {
        state.deletingArtifactIds = state.deletingArtifactIds.filter(
          (artifactId) => artifactId !== action.meta.arg.artifactId,
        )
        addHistory(state, 'error', action.payload ?? 'Could not delete the BM.')
      })
  },
})

export const {
  clearSelectionAnchor,
  completeSelection,
  setCurrentSelection,
  setNodePosition,
  setPrompt,
} = workspaceSlice.actions
export default workspaceSlice.reducer
