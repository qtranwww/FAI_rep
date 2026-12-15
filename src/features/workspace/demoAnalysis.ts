import type { AnalysisArtifact, Position, YearSelection } from './types'

export const DEMO_PROMPT = 'demo'

const DEMO_PUBLICATIONS = [
  { year: 2020, publicationCount: 5120 },
  { year: 2021, publicationCount: 5348 },
  { year: 2022, publicationCount: 5612 },
  { year: 2023, publicationCount: 5870 },
  { year: 2024, publicationCount: 6035 },
  { year: 2025, publicationCount: 6198 },
]

function normalizePrompt(prompt: string) {
  return prompt.trim().toLowerCase().replace(/[?.!]+$/, '')
}

export function isSupportedDemoPrompt(prompt: string) {
  return normalizePrompt(prompt) === normalizePrompt(DEMO_PROMPT)
}

export function createDemoRoot(prompt: string): AnalysisArtifact {
  return {
    id: 'BM1',
    kind: 'root',
    parentId: null,
    title: 'Publications by year',
    description: '[Description]',
    sourceLabel: 'Demo fixture data',
    prompt,
    position: { x: 120, y: 80 },
    linkedSelection: null,
    data: DEMO_PUBLICATIONS.map((datum) => ({ ...datum })),
  }
}

export function createDemoChild(
  root: AnalysisArtifact,
  prompt: string,
  selection: YearSelection,
  childIndex: number,
  existingChildren: AnalysisArtifact[],
): AnalysisArtifact {
  const position = findOpenPosition(root, existingChildren, selection)

  return {
    id: `BM${childIndex + 2}`,
    kind: 'child',
    parentId: root.id,
    title: `${selection.startYear}-${selection.endYear}`,
    description: '[Description]',
    sourceLabel: 'Demo fixture data',
    prompt,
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

function overlaps(first: Position, second: Position) {
  return Math.abs(first.x - second.x) < 560 && Math.abs(first.y - second.y) < 440
}

function findOpenPosition(
  root: AnalysisArtifact,
  children: AnalysisArtifact[],
  selection: YearSelection,
): Position {
  const angles = [0, 60, 90, 120, 180, 240, 270, 300, 30, 150, 210, 330]
  const offset =
    (selection.startYear * 31 + selection.endYear * 17 + children.length * 7) %
    angles.length
  const occupied = [root, ...children].map((artifact) => artifact.position)

  for (const radius of [650, 780, 910]) {
    for (let index = 0; index < angles.length; index += 1) {
      const angle = angles[(index + offset) % angles.length]
      const radians = (angle * Math.PI) / 180
      const candidate = {
        x: Math.max(40, Math.round(root.position.x + Math.cos(radians) * radius)),
        y: Math.max(40, Math.round(root.position.y + Math.sin(radians) * radius)),
      }

      if (!occupied.some((position) => overlaps(candidate, position))) {
        return candidate
      }
    }
  }

  return {
    x: root.position.x + 650,
    y: root.position.y + children.length * 480,
  }
}
