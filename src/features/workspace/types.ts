export interface PublicationDatum {
  year: number
  publicationCount: number | null
  series?: string
}

export interface CategoryDatum {
  key: string
  label: string
  value: number
  series?: string
}

export interface ResultField {
  id: string
  type: 'text' | 'integer' | 'number'
  role: 'dimension' | 'label' | 'measure'
}

export interface AnalysisResult {
  schemaVersion: 1
  fields: ResultField[]
  rows: Array<Record<string, string | number | null>>
  encodings: Record<string, string>
  selectionFields: string[]
}

export interface ScatterDatum {
  key: string
  label: string
  publicationYear: number
  citationCount: number
}

export interface ProportionDatum extends CategoryDatum {
  percentage: number
}

export interface Position {
  x: number
  y: number
}

export interface YearSelection {
  startYear: number
  endYear: number
}

export interface CategorySelection {
  categoryKeys: string[]
}

export interface CitationSelection {
  minCitations: number
  maxCitations: number
}

export type ScatterSelection =
  | YearSelection
  | CitationSelection
  | (YearSelection & CitationSelection)

export type AnalysisSelection =
  | CategorySelection
  | ScatterSelection

export interface PointerPosition {
  x: number
  y: number
}

export interface AnalysisPlan {
  planVersion?: number
  canonicalPlan?: Record<string, unknown>
  source: string
  toolId?: string | null
  dimension: string
  metric: string
  chartType: 'line' | 'bar' | 'scatter' | 'donut'
  fixedPredicates: Array<Record<string, unknown>>
  linkedDimension: string | null
  linkedSelection?: AnalysisSelection | null
  sort?: string
  limit?: number | null
  xDimension?: string
  yDimension?: string
  grain?: string
  fieldConvention?: string | null
  populationConvention?: string
  denominatorConvention?: string | null
  unknownCategory?: string
  categoryDomain?: Array<{ key: string; label: string }>
  operations?: string[]
  valueTitle?: string
  valueFormat?: string
}

export interface AnalysisDiagnostics {
  validation: 'passed'
  rootScopeCount: number
  effectiveScopeCount: number
  contributingWorkCount?: number
  sql: string
  parameters: Array<string | number | null>
  agentDelegations?: number
  toolCallCount?: number
  harnessElapsedMs?: number
  stageCount?: number
  executionElapsedMs?: number
  artifactPersistenceMs?: number
  agentTrace?: Array<{
    agent: string
    model: string
    sessionId: string | null
    elapsedMs: number
    eventCount: number
  }>
  orchestrator?: {
    agent: string
    model: string
    sessionId: string | null
    elapsedMs: number
    eventCount: number
    toolCalls: string[]
    stages?: Array<{
      agent: string
      sessionId: string | null
      elapsedMs: number
      eventCount: number
      toolCalls: string[]
    }>
  }
  harnessTrace?: Array<{
    actor: string
    action: string
    ok: boolean
    createdAt: string
  }>
  validatedIntent?: Record<string, unknown>
  revisionCount?: number
  executionEvidence?: Record<string, unknown>
}

export interface EffectiveParameters {
  linkedSelection: AnalysisSelection | null
}

export interface AnalysisArtifact {
  id: string
  serverArtifactId: string
  kind: 'root' | 'child'
  parentId: string | null
  title: string
  description: string
  sourceLabel: string
  prompt: string
  plan: AnalysisPlan
  diagnostics: AnalysisDiagnostics
  position: Position
  linkedSelection: AnalysisSelection | null
  data: PublicationDatum[] | CategoryDatum[] | ScatterDatum[] | ProportionDatum[]
  result?: AnalysisResult
  provenance?: {
    provider: string
    institutionId: string
    institutionRor: string
    fromYear: number
    toYear: number
    completedAt: string | null
    importedWorkCount: number
    sourceFilter: string
  }
}

export interface RootAnalysisResponse {
  artifactId: string
  title: string
  description: string
  sourceLabel: string
  data: PublicationDatum[] | CategoryDatum[] | ScatterDatum[] | ProportionDatum[]
  result?: AnalysisResult
  plan: AnalysisPlan
  diagnostics: AnalysisDiagnostics
  provenance: NonNullable<AnalysisArtifact['provenance']>
  adaptationNotice: string | null
}

export interface ChildAnalysisResponse {
  artifactId: string
  nodeId: string
  parentArtifactId: string
  title: string
  description: string
  sourceLabel: string
  data: PublicationDatum[] | CategoryDatum[] | ScatterDatum[] | ProportionDatum[]
  result?: AnalysisResult
  plan: AnalysisPlan
  linkedSelection: AnalysisSelection | null
  diagnostics: AnalysisDiagnostics
  adaptationNotice: string | null
}

export interface FilteredChildResponse {
  artifactId: string
  nodeId: string
  title: string
  description: string
  sourceLabel: string
  data: PublicationDatum[] | CategoryDatum[] | ScatterDatum[] | ProportionDatum[]
  result?: AnalysisResult
  plan: AnalysisPlan
  linkedSelection: AnalysisSelection
  diagnostics: AnalysisDiagnostics
}

export interface FilterAnalysisResponse {
  selection: AnalysisSelection
  children: FilteredChildResponse[]
  skipped: Array<{
    artifactId: string
    nodeId: string
    reason: string
  }>
  diagnostics: {
    childCount: number
    skippedCount: number
    analysisQueryCount: number
    elapsedMs: number
    agentDelegations: number
    toolCallCount: number
  }
  message?: string
}

export interface DeleteAnalysisResponse {
  artifactId: string
  nodeId: string
  deleted: true
  alreadyDeleted: boolean
}

export interface HistoryEntry {
  id: number
  type: 'question' | 'success' | 'notice' | 'error'
  message: string
}
