import type { AnalysisArtifact, Position, YearSelection } from './types'

export const DEMO_PROMPT = 'demo'

const CHILD_PLAN = {
  source: 'demo_publications',
  dimension: 'publication_year',
  metric: 'publication_count',
  chartType: 'line',
  fixedPredicates: [],
  linkedDimension: 'publication_year',
} as const

function normalizePrompt(prompt: string) {
  return prompt.trim().toLowerCase().replace(/[?.!]+$/, '')
}

export function isSupportedDemoPrompt(prompt: string) {
  return normalizePrompt(prompt) === normalizePrompt(DEMO_PROMPT)
}

export function createDemoChild(
  root: AnalysisArtifact,
  prompt: string,
  selection: YearSelection,
  childIndex: number,
): AnalysisArtifact {
  const position = getChildPosition(root.position, childIndex)

  return {
    id: `BM${childIndex + 2}`,
    kind: 'child',
    parentId: root.id,
    title: `${selection.startYear}-${selection.endYear}`,
    description: '[Description]',
    sourceLabel: 'Fixture child analysis',
    prompt,
    plan: { ...CHILD_PLAN, fixedPredicates: [] },
    position,
    linkedSelection: { ...selection },
    data: root.data
      .filter(
        (datum) =>
          datum.year >= selection.startYear && datum.year <= selection.endYear,
      )
      .map((datum) => ({ ...datum })),
  }
}

export function recomputeDemoChild(
  root: AnalysisArtifact,
  child: AnalysisArtifact,
  selection: YearSelection,
): AnalysisArtifact {
  return {
    ...child,
    title: `${selection.startYear}-${selection.endYear}`,
    description: '[Description]',
    linkedSelection: { ...selection },
    data: root.data
      .filter(
        (datum) =>
          datum.year >= selection.startYear && datum.year <= selection.endYear,
      )
      .map((datum) => ({ ...datum })),
  }
}

function getChildPosition(root: Position, childIndex: number): Position {
  const direction = childIndex % 4
  const ring = Math.floor(childIndex / 4) + 1
  const horizontalDistance = 570 * ring
  const verticalDistance = 440 * ring

  switch (direction) {
    case 0:
      return { x: root.x + horizontalDistance, y: root.y }
    case 1:
      return { x: root.x, y: root.y + verticalDistance }
    case 2:
      return { x: root.x - horizontalDistance, y: root.y }
    default:
      return { x: root.x, y: root.y - verticalDistance }
  }
}
