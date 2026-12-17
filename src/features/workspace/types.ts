export interface PublicationDatum {
  year: number
  publicationCount: number
}

export interface CategoryDatum {
  key: string
  label: string
  value: number
}

export interface ScatterDatum {
  key: string
  label: string
  publicationYear: number
  citationCount: number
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

export interface ScatterSelection extends YearSelection {
  minCitations: number
  maxCitations: number
}

export type AnalysisSelection =
  | YearSelection
  | CategorySelection
  | ScatterSelection

export interface PointerPosition {
  x: number
  y: number
}

export interface AnalysisPlan {
  source: string
  toolId?: AnalysisToolId
  dimension: string
  metric: string
  chartType: 'line' | 'bar' | 'scatter'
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
  categoryDomain?: Array<{ key: string; label: string }>
}

export interface AnalysisDiagnostics {
  validation: 'passed'
  rootScopeCount: number
  effectiveScopeCount: number
  sql: string
  parameters: Array<string | number | null>
  modelCalls: number
  agentTrace?: Array<{
    agent: string
    model: string
    sessionId: string | null
    elapsedMs: number
    eventCount: number
  }>
}

export interface EffectiveParameters {
  linkedSelection: AnalysisSelection | null
}

export type AnalysisToolId =
  | 'author_productivity'
  | 'research_fields'
  | 'citation_impact'
  | 'citation_scatter'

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
  data: PublicationDatum[] | CategoryDatum[] | ScatterDatum[]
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
  data: PublicationDatum[] | CategoryDatum[] | ScatterDatum[]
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
  data: CategoryDatum[] | ScatterDatum[]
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
  data: CategoryDatum[] | ScatterDatum[]
  plan: AnalysisPlan
  linkedSelection: AnalysisSelection
  diagnostics: AnalysisDiagnostics
}

export interface FilterAnalysisResponse {
  selection: AnalysisSelection
  children: FilteredChildResponse[]
  diagnostics: {
    childCount: number
    analysisQueryCount: number
    elapsedMs: number
    modelCalls: number
  }
}

export interface HistoryEntry {
  id: number
  type: 'question' | 'success' | 'notice' | 'error'
  message: string
}
