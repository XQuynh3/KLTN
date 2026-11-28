export type DemoScenario = {
  id: string
  name: string
  category: string
  description: string
  scope: string
  condition: string
  qualifications: string[]
  unsupported: string[]
  expectedFacts: { id: string; text: string }[]
}
