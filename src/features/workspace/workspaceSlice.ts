import {
  createAsyncThunk,
  createSlice,
  type PayloadAction,
} from '@reduxjs/toolkit'
import {
  createDemoChild,
  DEMO_PROMPT,
  isSupportedDemoPrompt,
  recomputeDemoChild,
} from './demoAnalysis'
import type {
  AnalysisArtifact,
  EffectiveParameters,
  HistoryEntry,
  PointerPosition,
  Position,
  RootAnalysisResponse,
  YearSelection,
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

interface WorkspaceState {
  prompt: string
  root: AnalysisArtifact | null
  children: AnalysisArtifact[]
  currentSelection: YearSelection | null
  lastAppliedFilter: YearSelection | null
  effectiveParameters: Record<string, EffectiveParameters>
  selectionAnchor: PointerPosition | null
  pendingSelection: YearSelection | null
  followUpActive: boolean
  history: HistoryEntry[]
  nextHistoryId: number
  rootStatus: 'idle' | 'loading'
}

const initialState: WorkspaceState = {
  prompt: '',
  root: null,
  children: [],
  currentSelection: null,
  lastAppliedFilter: null,
  effectiveParameters: {},
  selectionAnchor: null,
  pendingSelection: null,
  followUpActive: false,
  history: [],
  nextHistoryId: 1,
  rootStatus: 'idle',
}

function addHistory(
  state: WorkspaceState,
  type: HistoryEntry['type'],
  message: string,
) {
  state.history.push({
    id: state.nextHistoryId,
    type,
    message,
  })
  state.nextHistoryId += 1
}

const workspaceSlice = createSlice({
  name: 'workspace',
  initialState,
  reducers: {
    setPrompt(state, action: PayloadAction<string>) {
      state.prompt = action.payload
    },
    submitPrompt(state) {
      const submittedPrompt = state.prompt.trim()

      if (!submittedPrompt) {
        return
      }

      addHistory(state, 'question', submittedPrompt)

      if (!isSupportedDemoPrompt(submittedPrompt)) {
        addHistory(
          state,
          'error',
          `Unsupported demo question. Try: "${DEMO_PROMPT}"`,
        )
        state.prompt = ''
        return
      }

      if (!state.root) {
        addHistory(state, 'error', 'Create the Root analysis first.')
        state.prompt = ''
        return
      }

      if (!state.followUpActive || !state.pendingSelection) {
        addHistory(state, 'error', 'Select years and choose Ask Question.')
        state.prompt = ''
        return
      }

      const selection = { ...state.pendingSelection }
      const child = createDemoChild(
        state.root,
        submittedPrompt,
        selection,
        state.children.length,
      )

      state.children.push(child)
      state.effectiveParameters[child.id] = {
        linkedSelection: { ...selection },
      }
      state.prompt = ''
      state.followUpActive = false
      state.pendingSelection = null
      addHistory(
        state,
        'success',
        `Created ${child.id} for ${selection.startYear}-${selection.endYear}.`,
      )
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

      if (child) {
        child.position = position
      }
    },
    setCurrentSelection(state, action: PayloadAction<YearSelection | null>) {
      const nextSelection = action.payload
      const selectionChanged =
        state.pendingSelection !== null &&
        (nextSelection === null ||
          nextSelection.startYear !== state.pendingSelection.startYear ||
          nextSelection.endYear !== state.pendingSelection.endYear)

      if (state.followUpActive && selectionChanged) {
        state.followUpActive = false
        state.pendingSelection = null
        state.prompt = ''
      }

      if (nextSelection === null || selectionChanged) {
        state.selectionAnchor = null
      }

      state.currentSelection = action.payload
    },
    completeSelection(
      state,
      action: PayloadAction<{
        selection: YearSelection | null
        anchor: PointerPosition
      }>,
    ) {
      const { anchor, selection } = action.payload
      const selectionChanged =
        state.pendingSelection !== null &&
        (selection === null ||
          selection.startYear !== state.pendingSelection.startYear ||
          selection.endYear !== state.pendingSelection.endYear)

      if (state.followUpActive && selectionChanged) {
        state.followUpActive = false
        state.pendingSelection = null
        state.prompt = ''
      }

      state.currentSelection = selection
      state.selectionAnchor = selection ? anchor : null
    },
    clearSelectionAnchor(state) {
      state.selectionAnchor = null
    },
    applyFiltering(state) {
      if (!state.root || !state.currentSelection) {
        return
      }

      const selection = { ...state.currentSelection }
      state.selectionAnchor = null

      if (state.children.length === 0) {
        addHistory(state, 'error', 'No child analyses to filter.')
        return
      }

      const childIds = state.children.map((child) => child.id)
      state.children = state.children.map((child) => {
        const updatedChild = recomputeDemoChild(
          state.root as AnalysisArtifact,
          child,
          selection,
        )

        state.effectiveParameters[child.id] = {
          linkedSelection: { ...selection },
        }

        return updatedChild
      })
      state.lastAppliedFilter = { ...selection }
      addHistory(
        state,
        'success',
        `Filtered ${childIds.join(', ')} to ${selection.startYear}-${selection.endYear}.`,
      )
    },
    beginFollowUp(state) {
      if (!state.root || !state.currentSelection) {
        return
      }

      state.pendingSelection = { ...state.currentSelection }
      state.selectionAnchor = null
      state.followUpActive = true
      state.prompt = ''
    },
  },
  extraReducers: (builder) => {
    builder
      .addCase(createRootAnalysis.pending, (state, action) => {
        if (state.root || state.rootStatus === 'loading') {
          return
        }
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
          kind: 'root',
          parentId: null,
          title: action.payload.title,
          description: action.payload.description,
          sourceLabel: action.payload.sourceLabel,
          prompt: action.meta.arg.trim(),
          plan: action.payload.plan,
          position: { x: 120, y: 80 },
          linkedSelection: null,
          data: action.payload.data,
          provenance: action.payload.provenance,
        }
        state.rootStatus = 'idle'
        addHistory(state, 'success', 'Created BM1 from the OpenAlex snapshot.')
      })
      .addCase(createRootAnalysis.rejected, (state, action) => {
        state.rootStatus = 'idle'
        addHistory(
          state,
          'error',
          action.payload ?? 'Root analysis failed.',
        )
      })
  },
})

export const {
  applyFiltering,
  beginFollowUp,
  clearSelectionAnchor,
  completeSelection,
  setCurrentSelection,
  setNodePosition,
  setPrompt,
  submitPrompt,
} = workspaceSlice.actions
export default workspaceSlice.reducer
