export interface PublicationDatum {
  year: number
  publicationCount: number
}

export interface Position {
  x: number
  y: number
}

export interface YearSelection {
  startYear: number
  endYear: number
}

export interface PointerPosition {
  x: number
  y: number
}

export interface FixturePredicate {
  field: 'publication_year'
  operator: 'between'
  value: YearSelection
}

export interface AnalysisPlan {
  source: 'demo_publications' | 'works'
  dimension: 'publication_year'
  metric: 'publication_count' | 'distinct_work_count'
  chartType: 'line'
  fixedPredicates: FixturePredicate[]
  linkedDimension: 'publication_year' | null
}

export interface EffectiveParameters {
  linkedSelection: YearSelection | null
}

export interface AnalysisArtifact {
  id: string
  kind: 'root' | 'child'
  parentId: string | null
  title: string
  description: string
  sourceLabel: string
  prompt: string
  plan: AnalysisPlan
  position: Position
  linkedSelection: YearSelection | null
  data: PublicationDatum[]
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
  title: string
  description: string
  sourceLabel: string
  data: PublicationDatum[]
  plan: AnalysisPlan
  provenance: NonNullable<AnalysisArtifact['provenance']>
}

export interface HistoryEntry {
  id: number
  type: 'question' | 'success' | 'error'
  message: string
}
