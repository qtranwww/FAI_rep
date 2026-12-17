import {
  createAsyncThunk,
  createSlice,
  type PayloadAction,
} from '@reduxjs/toolkit'
import type {
  AnalysisArtifact,
  AnalysisSelection,
  AnalysisToolId,
  ChildAnalysisResponse,
  EffectiveParameters,
  FilterAnalysisResponse,
  HistoryEntry,
  PointerPosition,
  Position,
  RootAnalysisResponse,
} from './types'

export const createRootAnalysis = createAsyncThunk<
  RootAnalysisResponse,
  string,
  { rejectValue: string }
>('workspace/createRootAnalysis', async (prompt, { rejectWithValue }) => {
  try {
    const response = await fetch('/api/analyses/root', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ prompt }),
    })
    const body = (await response.json()) as RootAnalysisResponse & {
      message?: string
    }
    if (!response.ok) {
      return rejectWithValue(body.message ?? 'Root analysis failed.')
    }
    return body
  } catch {
    return rejectWithValue(
      'Cannot reach the Flask API. Start the backend and try again.',
    )
  }
})

interface ToolRequest {
  rootArtifactId: string
  toolId: AnalysisToolId
  selection: AnalysisSelection | null
}

export const runAnalysisTool = createAsyncThunk<
  ChildAnalysisResponse,
  ToolRequest,
  { rejectValue: string }
>('workspace/runAnalysisTool', async (request, { rejectWithValue }) => {
  try {
    const response = await fetch('/api/analyses/tools', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(request),
    })
    const body = (await response.json()) as ChildAnalysisResponse & {
      message?: string
    }
    if (!response.ok) {
      return rejectWithValue(body.message ?? 'Analysis tool failed.')
    }
    return body
  } catch {
    return rejectWithValue(
      'Cannot reach the Flask API. Start the backend and try again.',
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
>('workspace/createChildAnalysis', async (request, { rejectWithValue }) => {
  try {
    const response = await fetch('/api/analyses/child', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(request),
    })
    const body = (await response.json()) as ChildAnalysisResponse & {
      message?: string
    }
    if (!response.ok) {
      return rejectWithValue(body.message ?? 'Child analysis failed.')
    }
    return body
  } catch {
    return rejectWithValue(
      'Cannot reach the Flask API. Start the backend and try again.',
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
    return `${selection.startYear}-${selection.endYear}, ${selection.minCitations}-${selection.maxCitations} citations`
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
      .addCase(createRootAnalysis.pending, (state, action) => {
        if (state.root || state.rootStatus === 'loading') return
        state.rootStatus = 'loading'
        state.prompt = ''
        addHistory(state, 'question', action.meta.arg.trim())
      })
      .addCase(createRootAnalysis.fulfilled, (state, action) => {
        if (state.root) {
          state.rootStatus = 'idle'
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
          provenance: action.payload.provenance,
        }
        state.rootStatus = 'idle'
        addHistory(state, 'success', 'Created BM1 with materialized Root Scope.')
        if (action.payload.adaptationNotice) {
          addHistory(state, 'notice', action.payload.adaptationNotice)
        }
      })
      .addCase(createRootAnalysis.rejected, (state, action) => {
        state.rootStatus = 'idle'
        addHistory(state, 'error', action.payload ?? 'Root analysis failed.')
      })
      .addCase(runAnalysisTool.pending, (state, action) => {
        if (state.toolStatus === 'loading') return
        state.toolStatus = 'loading'
        state.selectionAnchor = null
        const label =
          action.meta.arg.toolId === 'author_productivity'
            ? 'Authors'
            : 'Research fields'
        const scope = selectionLabel(action.meta.arg.selection)
        addHistory(state, 'question', `Tool Test: ${label} / ${scope}`)
      })
      .addCase(runAnalysisTool.fulfilled, (state, action) => {
        if (!state.root) {
          state.toolStatus = 'idle'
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
          prompt: `Tool: ${action.payload.plan.toolId}`,
          plan: action.payload.plan,
          diagnostics: action.payload.diagnostics,
          position: getChildPosition(state.root.position, state.children.length),
          linkedSelection: action.payload.linkedSelection,
          data: action.payload.data,
        }
        state.children.push(child)
        state.effectiveParameters[child.id] = {
          linkedSelection: child.linkedSelection,
        }
        state.toolStatus = 'idle'
        addHistory(state, 'success', `Created ${child.id}; validation passed.`)
      })
      .addCase(runAnalysisTool.rejected, (state, action) => {
        state.toolStatus = 'idle'
        addHistory(state, 'error', action.payload ?? 'Analysis tool failed.')
      })
      .addCase(createChildAnalysis.pending, (state, action) => {
        if (state.toolStatus === 'loading') return
        state.toolStatus = 'loading'
        state.prompt = ''
        state.selectionAnchor = null
        addHistory(state, 'question', action.meta.arg.prompt.trim())
      })
      .addCase(createChildAnalysis.fulfilled, (state, action) => {
        if (!state.root) {
          state.toolStatus = 'idle'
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
          position: getChildPosition(state.root.position, state.children.length),
          linkedSelection: action.payload.linkedSelection,
          data: action.payload.data,
        }
        state.children.push(child)
        state.effectiveParameters[child.id] = {
          linkedSelection: child.linkedSelection,
        }
        state.toolStatus = 'idle'
        addHistory(state, 'success', `Created ${child.id}; validation passed.`)
        if (action.payload.adaptationNotice) {
          addHistory(state, 'notice', action.payload.adaptationNotice)
        }
      })
      .addCase(createChildAnalysis.rejected, (state, action) => {
        state.toolStatus = 'idle'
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
          }
        })
        state.lastAppliedFilter = { ...action.payload.selection }
        state.filterStatus = 'idle'
        const diagnostics = action.payload.diagnostics
        addHistory(
          state,
          'success',
          `Filtered ${diagnostics.childCount} child analyses in ${diagnostics.elapsedMs} ms; model calls: ${diagnostics.modelCalls}.`,
        )
      })
      .addCase(applyFiltering.rejected, (state, action) => {
        state.filterStatus = 'idle'
        addHistory(state, 'error', action.payload ?? 'Filtering failed.')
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
